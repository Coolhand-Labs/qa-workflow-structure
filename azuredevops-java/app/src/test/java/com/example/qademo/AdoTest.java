package com.example.qademo;

import com.example.qademo.ado.AzureDevOps;
import com.example.qademo.ado.AzureDevOps.Html;
import com.example.qademo.agent.Plan;
import com.example.qademo.listener.Webhook;
import com.example.qademo.tickets.Comment;
import com.example.qademo.tickets.StatusChange;
import com.example.qademo.tickets.TicketSystem;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** The Azure DevOps side: service hook payloads, HTML text, comment authorship, transitions, against a fake server. */
class AdoTest {
    // -- Webhooks --------------------------------------------------------------

    static final String UPDATED = """
            {"eventType": "workitem.updated",
             "resource": {"id": 7, "workItemId": 42, "rev": 7,
                          "revisedBy": {"displayName": "Demo Reviewer", "uniqueName": "reviewer@example.com"},
                          "fields": {"System.State": {"oldValue": "In Review", "newValue": "Revising"},
                                     "System.AssignedTo": {"oldValue": "Demo Reviewer <reviewer@example.com>"}},
                          "revision": {"id": 42, "rev": 7, "fields": {"System.State": "Revising"}}}}""";

    @Test
    void parsesAStateChange() {
        Webhook.Event e = Webhook.parseEvent(UPDATED.getBytes(StandardCharsets.UTF_8));
        assertEquals("workitem.updated", e.event());
        assertEquals("42", e.ticketId());
        assertEquals("Revising", e.status());
        assertEquals(new Webhook.StatusPair("In Review", "Revising"), e.statusChange());
        assertTrue(e.assigneeChanged());
        assertEquals("reviewer@example.com", e.actor());
    }

    @Test
    void parsesAFieldEditAndACreation() {
        String edit = """
                {"eventType": "workitem.updated", "resource": {"workItemId": 42,
                 "fields": {"Custom.AgentRunId": {"newValue": "abc"}},
                 "revision": {"fields": {"System.State": "Generating"}}}}""";
        Webhook.Event e = Webhook.parseEvent(edit.getBytes(StandardCharsets.UTF_8));
        assertNull(e.statusChange());
        assertFalse(e.assigneeChanged());
        assertEquals("Generating", e.status());

        String created = """
                {"eventType": "workitem.created", "resource": {"id": 43, "fields": {"System.State": "New"}}}""";
        Webhook.Event c = Webhook.parseEvent(created.getBytes(StandardCharsets.UTF_8));
        assertEquals("43", c.ticketId());
        assertEquals("New", c.status());
    }

    @Test
    void secretMustMatch() {
        byte[] secret = "s3cret".getBytes(StandardCharsets.UTF_8);
        assertTrue(Webhook.secretValid(secret, "s3cret"));
        assertFalse(Webhook.secretValid(secret, "s3cret2"));
        assertFalse(Webhook.secretValid(secret, ""));
        assertFalse(Webhook.secretValid(secret, null));
    }

    // -- HTML ------------------------------------------------------------------

    @Test
    void storyDescriptionsSurviveTheHtmlRoundTrip() {
        // How bootstrap writes a story: one <div> per line, blank lines as <div><br></div>.
        String html = "<div>As a patient, I want &quot;A &amp; B&quot;.</div><div><br></div><div>Acceptance criteria:</div>"
                      + "<div>* First thing.</div><div>* Second &lt;thing&gt;.</div>";
        String text = Html.toText(html);
        assertEquals("As a patient, I want \"A & B\".\n\nAcceptance criteria:\n* First thing.\n* Second <thing>.", text);
        assertEquals(List.of("First thing.", "Second <thing>."), Plan.acceptanceCriteria(text));
    }

    @Test
    void htmlListsAndParagraphsBecomeLines() {
        assertEquals("Fix the actors.\n\n* Add a minor.\n* Remove S3.",
                     Html.toText("<p>Fix the actors.</p><ul><li>Add a minor.</li><li>Remove S3.</li></ul>"));
        assertEquals("plain text", Html.toText("plain text"));
        assertEquals("", Html.toText(null));
    }

    // -- The client, against a fake Azure DevOps -------------------------------

    HttpServer server;
    final Map<String, String> responses = new ConcurrentHashMap<>();
    final List<String> requests = new ArrayList<>();
    AzureDevOps ado;

    @BeforeEach
    void startFake() throws Exception {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/", exchange -> {
            String key = exchange.getRequestMethod() + " " + exchange.getRequestURI().getPath();
            String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
            synchronized (requests) {
                requests.add(key + " " + body);
            }
            String answer = responses.getOrDefault(key, "{}");
            byte[] bytes = answer.getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", "application/json");
            exchange.sendResponseHeaders(200, bytes.length);
            exchange.getResponseBody().write(bytes);
            exchange.close();
        });
        server.start();
        ado = new AzureDevOps("http://127.0.0.1:" + server.getAddress().getPort() + "/org", "QA Demo", "pat");
    }

    @AfterEach
    void stopFake() {
        server.stop(0);
    }

    @Test
    void readsATicket() {
        responses.put("GET /org/QA Demo/_apis/wit/workitems/42", """
                {"id": 42, "rev": 3, "fields": {"System.Title": "Cancel a visit", "System.State": "Generating",
                 "System.Description": "<div>Story.</div>", "System.Tags": "demo; seed",
                 "System.AssignedTo": {"displayName": "Demo Reviewer", "uniqueName": "reviewer@example.com"}}}""");
        var t = ado.getTicket("42");
        assertEquals("42", t.key());
        assertEquals("Cancel a visit", t.summary());
        assertEquals("Story.", t.description());
        assertEquals(List.of("demo", "seed"), t.labels());
        assertEquals("reviewer@example.com", t.assignee());
    }

    @Test
    void statusHistoryFromUpdates() {
        responses.put("GET /org/QA Demo/_apis/wit/workitems/42/updates", """
                {"value": [
                  {"rev": 1, "fields": {"System.State": {"newValue": "New"},
                                        "System.ChangedDate": {"newValue": "2026-10-21T12:00:00Z"}}},
                  {"rev": 2, "fields": {"System.Title": {"newValue": "x"},
                                        "System.ChangedDate": {"newValue": "2026-10-21T12:01:00Z"}}},
                  {"rev": 3, "fields": {"System.State": {"oldValue": "New", "newValue": "Ready for Test Planning"},
                                        "System.ChangedDate": {"newValue": "2026-10-21T12:02:00.5Z"}}}]}""");
        List<StatusChange> h = ado.statusHistory("42");
        assertEquals(2, h.size());
        assertNull(h.get(0).fromStatus());
        assertEquals("New", h.get(0).toStatus());
        assertEquals("Ready for Test Planning", h.get(1).toStatus());
        assertEquals("2026-10-21T12:02:00.500Z", h.get(1).at().toString());
        assertEquals(h.get(1).at(), ado.statusEnteredAt("42"));
    }

    @Test
    void agentCommentsAreRecognisedByTheirMarker() {
        responses.put("GET /org/QA Demo/_apis/wit/workItems/42/comments", """
                {"comments": [
                  {"text": "<div>Please add a minor.</div>", "createdDate": "2026-10-21T12:05:00Z",
                   "createdBy": {"displayName": "Demo Reviewer", "uniqueName": "reviewer@example.com"}},
                  {"text": "&#129302; **QA test plan agent**\\n\\nTest plan version 1 is attached.", "format": "markdown",
                   "createdDate": "2026-10-21T12:03:00Z", "createdBy": {"uniqueName": "owner@example.com"}},
                  {"text": "<p>🤖 <strong>QA test plan agent</strong></p><p>Rendered.</p>",
                   "createdDate": "2026-10-21T12:04:00Z", "createdBy": {"uniqueName": "owner@example.com"}}]}""");
        List<Comment> comments = ado.comments("42");
        assertEquals(List.of(TicketSystem.AGENT, TicketSystem.AGENT, "reviewer@example.com"),
                     comments.stream().map(Comment::author).toList());
        assertEquals("Test plan version 1 is attached.", comments.get(0).body());
        assertEquals("Rendered.", comments.get(1).body());
        assertEquals("Please add a minor.", comments.get(2).body());
    }

    @Test
    void postsCommentsWithTheMarker() {
        ado.addComment("42", "Hello.");
        assertTrue(requests.getFirst().startsWith("POST /org/QA Demo/_apis/wit/workItems/42/comments "));
        assertTrue(requests.getFirst().contains(Json.write(AzureDevOps.AGENT_MARKER + "\n\nHello.")));
    }

    @Test
    void transitionsMoveTheStateWithARevisionCheck() {
        responses.put("GET /org/QA Demo/_apis/wit/workitems/42", """
                {"id": 42, "rev": 5, "fields": {"System.State": "Generating"}}""");
        ado.transition("42", "Submit for Review");
        String patch = requests.getLast();
        assertTrue(patch.startsWith("PATCH /org/QA Demo/_apis/wit/workitems/42 "), patch);
        assertTrue(patch.contains("{\"op\":\"test\",\"path\":\"/rev\",\"value\":5}"), patch);
        assertTrue(patch.contains("\"value\":\"In Review\""), patch);

        var err = assertThrows(RuntimeException.class, () -> ado.transition("42", "Pass Review"));
        assertTrue(err.getMessage().contains("isn't available from 'Generating'"), err.getMessage());
    }

    @Test
    void setsFieldsByTheirReferenceNames() {
        ado.setFields("42", Map.of("test_plan_version", 2));
        assertTrue(requests.getLast().contains("{\"op\":\"add\",\"path\":\"/fields/Custom.TestPlanVersion\",\"value\":2}"),
                   requests.getLast());
    }

    @Test
    void everyWorkflowVerbIsMapped() {
        assertEquals(List.of("Begin Generation", "Fail Review", "Pass Review", "Resubmit for Review", "Start Test Planning",
                             "Submit for Review"),
                     AzureDevOps.TRANSITIONS.keySet().stream().sorted().toList());
    }
}
