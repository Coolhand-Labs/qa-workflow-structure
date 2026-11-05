package com.example.qademo;

import com.example.qademo.agent.Feedback;
import com.example.qademo.agent.Generate;
import com.example.qademo.agent.Improvement;
import com.example.qademo.agent.Llm;
import com.example.qademo.agent.Plan;
import com.example.qademo.agent.Run;
import com.example.qademo.agent.StubLlm;
import com.example.qademo.jira.Comment;
import com.example.qademo.jira.DataCenterJira;
import com.example.qademo.jira.StatusChange;
import com.example.qademo.jira.Ticket;
import com.example.qademo.listener.Poller;
import com.example.qademo.listener.Webhook;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.Test;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;

/**
 * The Java runtime matches tests/parity/cases.json, the contract both runtimes share.
 *
 * <p>The cases are built from the Python runtime by tests/parity/build_cases.py,
 * and tests/unit/test_parity.py checks the Python code against the same file.
 * Together they make the two runtimes send Claude, Jira and Coolhand the same thing.
 */
class ParityTest {
    static final JsonNode CASES = Json.parse(Shared.read(Shared.ROOT.resolve("tests/parity/cases.json")));

    // -- What reaches Claude ---------------------------------------------------

    @Test
    void referenceMaterialIsTheSame() throws Exception {
        String reference = Generate.referenceMaterial();
        assertEquals(CASES.at("/reference_material/sha256").asText(), sha256(reference));
        assertEquals(CASES.at("/reference_material/length").asInt(), reference.codePointCount(0, reference.length()));
    }

    @Test
    void metadataLabelAndSchemas() {
        assertEquals(CASES.get("metadata_block").asText(), Llm.METADATA_BLOCK);
        assertEquals(CASES.at("/schemas/sections"), Llm.withMetadata(Generate.SECTIONS_SCHEMA));
        assertEquals(CASES.at("/schemas/revision"), Llm.withMetadata(Generate.REVISION_SCHEMA));
        assertEquals(CASES.at("/schemas/critic"), Llm.withMetadata(Generate.CRITIC_SCHEMA));
    }

    /** The stub model, recording every request as the real model would receive it. */
    static class Recorder implements Llm {
        final StubLlm stub = new StubLlm();
        final List<ObjectNode> requests = new ArrayList<>();

        @Override
        public Answer complete(Request request) {
            ObjectNode r = Json.object();
            r.put("purpose", request.purpose());
            r.put("system", request.system());
            r.put("reference_sha256", sha256(request.reference()));
            r.put("task", request.task());
            r.set("schema", Llm.withMetadata(request.schema()));
            requests.add(r);
            return new Answer(stub.complete(request).json(), "req_stub_" + requests.size());
        }
    }

    @Test
    void stubRunsSendTheSameRequestsAndGetTheSameResults() {
        for (JsonNode c : CASES.get("runs")) {
            Ticket ticket = ticket(c.get("ticket"));
            Recorder model = new Recorder();
            int step = c.get("clock_step").asInt();
            int[] tick = {0};
            Generate.Result result = Generate.generatePlan(ticket, model, c.get("max_iterations").asInt(),
                    c.get("time_budget_s").asDouble(), () -> (tick[0]++) * step, revision(c.get("revision")));
            String where = ticket.key();
            assertEquals(c.get("requests").size(), model.requests.size(), where + ": number of model calls");
            for (int i = 0; i < model.requests.size(); i++) {
                assertEquals(c.get("requests").get(i), model.requests.get(i), where + ": request " + i);
            }
            assertEquals(c.get("result"), resultJson(result), where + ": result");
        }
    }

    // -- What reaches Jira -----------------------------------------------------

    @Test
    void acceptanceCriteriaAndStructuralChecks() {
        for (JsonNode c : CASES.at("/plan/acceptance_criteria")) {
            assertEquals(Json.strings(c.get("criteria")), Plan.acceptanceCriteria(c.get("description").asText()), c.get("description").asText());
        }
        for (JsonNode c : CASES.at("/plan/structural")) {
            List<Plan.Finding> findings = Plan.structuralFindings(stringMap(c.get("sections")), Json.strings(c.get("criteria")));
            assertEquals(c.get("findings"), Json.MAPPER.valueToTree(findings), c.get("name").asText());
        }
        for (JsonNode c : CASES.at("/plan/actor_names")) {
            assertEquals(Json.strings(c.get("names")), Plan.actorNames(c.get("section").asText()));
        }
    }

    @Test
    void assembleAndParsePlans() {
        for (JsonNode c : CASES.at("/plan/assemble")) {
            String markdown = Plan.assemble(c.get("ticket_key").asText(), c.get("summary").asText(), c.get("version").asInt(),
                    c.get("generated_at").asText(), stringMap(c.get("sections")), findings(c.get("blockers")),
                    findings(c.get("minors")), Json.strings(c.get("policy_conflicts")));
            assertEquals(c.get("markdown").asText(), markdown);
            assertEquals(stringMap(c.get("parsed")), Plan.parsePlan(markdown));
        }
        JsonNode missing = CASES.at("/plan/parse_plan_missing");
        var err = assertThrows(IllegalArgumentException.class, () -> Plan.parsePlan(missing.get("markdown").asText()));
        assertEquals(missing.get("error").asText(), err.getMessage());
    }

    @Test
    void announcementsAndMessages() {
        for (JsonNode c : CASES.get("announcements")) {
            JsonNode r = c.get("result");
            Generate.Result result = new Generate.Result(stringMap(r.get("sections")), findings(r.get("blockers")), List.of(),
                    r.get("iterations").asInt(), r.get("missing_criteria").asBoolean(), responses(r.get("responses")),
                    Json.text(r, "request_id"), Json.strings(r.get("policy_conflicts")));
            Generate.Revision rev = c.get("revision").isNull() ? null
                    : new Generate.Revision(Map.of(), c.at("/revision/version").asInt(), comments(c.at("/revision/comments")), List.of());
            assertEquals(c.get("text").asText(), Run.announcement(c.get("version").asInt(), c.get("filename").asText(), result, rev));
        }
        assertEquals(CASES.at("/messages/missing_criteria").asText(), Run.MISSING_CRITERIA_COMMENT);
        assertEquals(CASES.at("/messages/no_feedback_v2").asText(), Run.noFeedbackComment(2));
    }

    @Test
    void reviewRounds() {
        for (JsonNode c : CASES.get("review_rounds")) {
            List<StatusChange> history = new ArrayList<>();
            for (JsonNode h : c.get("history")) history.add(new StatusChange(instant(h.get("at")), Json.text(h, "from"), Json.text(h, "to")));
            Feedback.Rounds rounds = Feedback.reviewRounds(history, comments(c.get("comments")), c.get("agent").asText());
            String where = c.get("name").asText();
            if (c.get("current").isNull()) assertNull(rounds.current(), where);
            else assertEquals(round(c.get("current")), rounds.current(), where);
            List<Feedback.Round> earlier = new ArrayList<>();
            c.get("earlier").forEach(r -> earlier.add(round(r)));
            assertEquals(earlier, rounds.earlier(), where);
        }
    }

    @Test
    void pollerQueryAndAlerts() {
        JsonNode p = CASES.get("poller");
        assertEquals(p.get("jql").asText(), Poller.JQL);
        Poller.Alert first = Poller.alertMessage(
                List.of("QA-1 (Generating): its claim expired: the run crashed or hung. Started a new run."),
                List.of("QA-2 (Revising): 4 failed attempts in this status. No more runs will start; it needs manual attention."));
        Poller.Alert second = Poller.alertMessage(
                List.of("QA-3 (Ready for Test Planning): no run had started after 16 min: a missed webhook? Started a new run."), List.of());
        int i = 0;
        for (Poller.Alert alert : List.of(first, second)) {
            JsonNode expected = p.get("alerts").get(i++);
            assertEquals(expected.get("to").asText(), "techops@example.com");
            assertEquals(expected.get("subject").asText(), alert.subject());
            assertEquals(expected.get("body").asText(), alert.body());
        }
        for (JsonNode a : p.get("ages")) {
            assertEquals(a.get("text").asText(), Poller.age(Instant.now().minusSeconds(a.get("seconds").asLong())));
        }
    }

    @Test
    void jiraTimes() {
        for (JsonNode c : CASES.get("jira_time")) {
            Instant parsed = DataCenterJira.parseJiraTime(c.get("text").asText());
            assertEquals(instant(c.get("iso")), parsed);
            // The agent only ever writes UTC times, so formatting is compared there.
            if (c.get("text").asText().endsWith("+0000")) assertEquals(c.get("formatted").asText(), DataCenterJira.formatJiraTime(parsed));
        }
    }

    // -- Webhooks and Coolhand -------------------------------------------------

    @Test
    void webhookParsingAndSignatures() {
        for (JsonNode c : CASES.at("/webhooks/events")) {
            Webhook.Event e = Webhook.parseEvent(c.get("body").asText().getBytes(StandardCharsets.UTF_8));
            Map<String, Object> actual = new LinkedHashMap<>();
            actual.put("event", e.event());
            actual.put("ticket_id", e.ticketId());
            actual.put("ticket_key", e.ticketKey());
            actual.put("status", e.status());
            actual.put("status_change", e.statusChange() == null ? null : List.of(e.statusChange().from(), e.statusChange().to()));
            actual.put("assignee_changed", e.assigneeChanged());
            actual.put("actor", e.actor());
            assertEquals(c.get("event"), Json.MAPPER.valueToTree(actual));
        }
        JsonNode s = CASES.at("/webhooks/signature");
        byte[] secret = s.get("secret").asText().getBytes(StandardCharsets.UTF_8), body = s.get("body").asText().getBytes(StandardCharsets.UTF_8);
        for (JsonNode h : s.get("headers")) {
            assertEquals(h.get("valid").asBoolean(), Webhook.signatureValid(secret, body, Json.text(h, "header")), String.valueOf(h));
        }
    }

    @Test
    void reviewFeedbackForCoolhand() {
        for (JsonNode c : CASES.get("feedback")) {
            if (c.get("feedback").isNull()) continue;   // no request ID: nothing is sent (checked by the Python cases)
            Map<String, Object> feedback = Improvement.reviewFeedback(c.get("request_id").asText(), c.get("outcome").asText(),
                    c.get("ticket_key").asText(), c.get("version").asInt(), comments(c.get("comments")));
            assertEquals(c.get("feedback"), Json.MAPPER.valueToTree(feedback));
        }
        assertEquals(Improvement.WORKLOAD.get("name").asText(), Llm.METADATA.get("agent").asText());
    }

    // -- Helpers ---------------------------------------------------------------

    static String sha256(String text) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception err) {
            throw new IllegalStateException(err);
        }
    }

    static Instant instant(JsonNode iso) {
        return OffsetDateTime.parse(iso.asText()).toInstant();
    }

    static Ticket ticket(JsonNode t) {
        return new Ticket(t.get("id").asText(), t.get("key").asText(), t.get("summary").asText(), t.get("description").asText(),
                          t.get("status").asText(), Json.strings(t.get("labels")), Json.text(t, "assignee"));
    }

    static Map<String, String> stringMap(JsonNode node) {
        Map<String, String> out = new LinkedHashMap<>();
        node.fields().forEachRemaining(e -> out.put(e.getKey(), e.getValue().asText()));
        return out;
    }

    static List<Plan.Finding> findings(JsonNode array) {
        List<Plan.Finding> out = new ArrayList<>();
        for (JsonNode f : array) {
            out.add(new Plan.Finding(f.get("check").asText(), f.get("severity").asText(), f.get("section").asText(), f.get("finding").asText()));
        }
        return out;
    }

    static List<Comment> comments(JsonNode array) {
        List<Comment> out = new ArrayList<>();
        for (JsonNode c : array) out.add(new Comment(c.get("author").asText(), instant(c.get("created")), c.get("body").asText()));
        return out;
    }

    static List<Map<String, String>> responses(JsonNode array) {
        List<Map<String, String>> out = new ArrayList<>();
        for (JsonNode r : array) out.add(stringMap(r));
        return out;
    }

    static Generate.Revision revision(JsonNode v) {
        if (v == null || v.isNull()) return null;
        List<Feedback.Round> earlier = new ArrayList<>();
        for (JsonNode r : v.get("earlier_rounds")) earlier.add(round(r));
        return new Generate.Revision(stringMap(v.get("sections")), v.get("version").asInt(), comments(v.get("comments")), earlier);
    }

    static Feedback.Round round(JsonNode r) {
        return new Feedback.Round(comments(r.get("comments")), comments(r.get("responses")));
    }

    static JsonNode resultJson(Generate.Result r) {
        ObjectNode out = Json.object();
        out.set("sections", Json.MAPPER.valueToTree(r.sections()));
        out.set("blockers", Json.MAPPER.valueToTree(r.blockers()));
        out.set("minors", Json.MAPPER.valueToTree(r.minors()));
        out.put("iterations", r.iterations());
        out.put("missing_criteria", r.missingCriteria());
        out.set("responses", Json.MAPPER.valueToTree(r.responses()));
        out.put("request_id", r.requestId());
        out.set("policy_conflicts", Json.MAPPER.valueToTree(r.policyConflicts()));
        return out;
    }
}
