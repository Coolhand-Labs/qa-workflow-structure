package com.example.qademo.ado;

import com.example.qademo.Json;
import com.example.qademo.Py;
import com.example.qademo.tickets.Comment;
import com.example.qademo.tickets.StatusChange;
import com.example.qademo.tickets.Ticket;
import com.example.qademo.tickets.TicketError;
import com.example.qademo.tickets.TicketSystem;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.IOException;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Azure DevOps Services implementation of the ticketing boundary (REST API 7.1).
 *
 * <p>Authenticates with a personal access token, so the agent acts as the token's owner. Azure DevOps Services only
 * has real Microsoft accounts, so the agent can't have a demo account of its own. Instead every comment it posts
 * starts with {@link #AGENT_MARKER}, which is how its comments are told apart from people's, and it never assigns
 * itself: while it works, ownership shows in the Agent Run Id field and the state.
 *
 * <p>Tickets are User Story work items. The key people see is the work item ID.
 */
public class AzureDevOps implements TicketSystem {
    static final String API = "api-version=7.1";
    static final String COMMENTS_API = "api-version=7.1-preview.4";
    /** First line of every comment the agent posts. */
    public static final String AGENT_MARKER = "🤖 **QA test plan agent**";
    private static final Set<Integer> OK = Set.of(200, 201, 204);

    /** The visibility fields bootstrap adds to the User Story type (ado/process.json), by the names the agent uses. */
    static final Map<String, String> FIELDS = Map.of(
            "test_plan_version", "Custom.TestPlanVersion",
            "critic_blockers_unresolved", "Custom.CriticBlockersUnresolved",
            "agent_run_id", "Custom.AgentRunId",
            "agent_started_at", "Custom.AgentStartedAt",
            "agent_finished_at", "Custom.AgentFinishedAt",
            "failed_attempt_count", "Custom.FailedAttemptCount");

    /** A transition verb: the states it starts from, and the state it moves to. */
    public record Transition(Set<String> from, String to) {}

    /** The Jira workflow's transitions as Azure DevOps state changes. People make the others by changing State. */
    public static final Map<String, Transition> TRANSITIONS = Map.of(
            "Start Test Planning", new Transition(Set.of("New"), "Ready for Test Planning"),
            "Begin Generation", new Transition(Set.of("Ready for Test Planning"), "Generating"),
            "Submit for Review", new Transition(Set.of("Generating"), "In Review"),
            "Pass Review", new Transition(Set.of("In Review"), "Ready for Development"),
            "Fail Review", new Transition(Set.of("In Review"), "Revising"),
            "Resubmit for Review", new Transition(Set.of("Revising"), "In Review"));

    // The poller's query: working statuses, leaving out Revising tickets a person is assigned to.
    public static final String WORKING_WIQL = "SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project "
            + "AND [System.WorkItemType] = 'User Story' "
            + "AND [System.State] IN ('Ready for Test Planning', 'Generating', 'Revising') "
            + "AND ([System.State] <> 'Revising' OR [System.AssignedTo] = '') "
            + "ORDER BY [System.ChangedDate] ASC";

    private final String orgUrl;
    private final String projectPath;
    private final String auth;
    private final Duration timeout;
    private final HttpClient http;

    public AzureDevOps(String orgUrl, String project, String pat) {
        this(orgUrl, project, pat, Duration.ofSeconds(60));
    }

    public AzureDevOps(String orgUrl, String project, String pat, Duration timeout) {
        this.orgUrl = orgUrl.replaceAll("/+$", "");
        this.projectPath = this.orgUrl + "/" + URLEncoder.encode(project, StandardCharsets.UTF_8).replace("+", "%20");
        this.auth = "Basic " + Base64.getEncoder().encodeToString((":" + pat).getBytes(StandardCharsets.UTF_8));
        this.timeout = timeout;
        this.http = HttpClient.newBuilder().connectTimeout(timeout).followRedirects(HttpClient.Redirect.NORMAL).build();
    }

    // -- HTTP --------------------------------------------------------------

    private HttpResponse<byte[]> send(String method, String url, byte[] data, String contentType) {
        HttpRequest.Builder req = HttpRequest.newBuilder(URI.create(url)).timeout(timeout)
                .header("Authorization", auth).header("Accept", "application/json")
                .method(method, data == null ? HttpRequest.BodyPublishers.noBody() : HttpRequest.BodyPublishers.ofByteArray(data));
        if (contentType != null) req.header("Content-Type", contentType);
        HttpResponse<byte[]> resp;
        try {
            resp = http.send(req.build(), HttpResponse.BodyHandlers.ofByteArray());
        } catch (IOException err) {
            throw new TicketError(method + " " + url + ": " + err, err);
        } catch (InterruptedException err) {
            Thread.currentThread().interrupt();
            throw new TicketError(method + " " + url + ": interrupted", err);
        }
        if (!OK.contains(resp.statusCode())) {
            String text = new String(resp.body(), StandardCharsets.UTF_8);
            // A 203 or a sign-in page means the token was refused.
            throw new TicketError(method + " " + url + " returned " + resp.statusCode() + ": "
                                  + text.substring(0, Math.min(300, text.length())));
        }
        return resp;
    }

    private JsonNode json(String method, String url, Object body, String contentType) {
        byte[] data = body == null ? null : Json.write(body).getBytes(StandardCharsets.UTF_8);
        String text = new String(send(method, url, data, body == null ? null : contentType).body(), StandardCharsets.UTF_8);
        if (text.startsWith("<")) throw new TicketError(method + " " + url + ": got a web page, not JSON (is ADO_PAT valid?)");
        return Py.strip(text).isEmpty() ? null : Json.parse(text);
    }

    private JsonNode get(String url) {
        return json("GET", url, null, null);
    }

    private JsonNode patch(String id, ArrayNode operations) {
        return json("PATCH", projectPath + "/_apis/wit/workitems/" + id + "?" + API, operations, "application/json-patch+json");
    }

    // -- Reads -------------------------------------------------------------

    @Override
    public Ticket getTicket(String id) {
        return ticket(get(projectPath + "/_apis/wit/workitems/" + id + "?" + API));
    }

    static Ticket ticket(JsonNode item) {
        JsonNode fields = item.get("fields");
        String description = Html.toText(Json.text(fields, "System.Description"));
        String criteria = Html.toText(Json.text(fields, "Microsoft.VSTS.Common.AcceptanceCriteria"));
        // A person may use the Acceptance Criteria field instead of writing them in the description.
        if (!criteria.isEmpty() && !description.toLowerCase().contains("acceptance criteria")) {
            description = (description.isEmpty() ? "" : description + "\n\n") + "Acceptance criteria:\n" + criteria;
        }
        String tags = Json.text(fields, "System.Tags");
        List<String> labels = tags == null ? List.of()
                : Arrays.stream(tags.split(";")).map(String::strip).filter(t -> !t.isEmpty()).toList();
        JsonNode assignee = fields.get("System.AssignedTo");
        String id = item.get("id").asText();
        String summary = Json.text(fields, "System.Title");
        return new Ticket(id, id, summary == null ? "" : summary, description, Json.text(fields, "System.State"), labels,
                          assignee == null || assignee.isNull() ? null : Json.text(assignee, "uniqueName"));
    }

    @Override
    public List<StatusChange> statusHistory(String id) {
        List<StatusChange> changes = new ArrayList<>();
        String url = projectPath + "/_apis/wit/workitems/" + id + "/updates?$top=200&" + API;
        for (JsonNode update : get(url).get("value")) {   // oldest first
            JsonNode fields = update.path("fields");
            JsonNode state = fields.get("System.State");
            if (state == null) continue;
            Instant at = parseTime(fields.path("System.ChangedDate").path("newValue").asText(
                    update.path("revisedDate").asText()));
            String from = Json.text(state, "oldValue"), to = Json.text(state, "newValue");
            // The first update creates the item: "created in this status".
            changes.add(changes.isEmpty() && from == null ? new StatusChange(at, null, to) : new StatusChange(at, from, to));
        }
        if (changes.isEmpty()) throw new TicketError("work item " + id + " has no state history");
        return changes;
    }

    @Override
    public String attachment(String attachmentId) {
        return new String(send("GET", orgUrl + "/_apis/wit/attachments/" + attachmentId + "?" + API, null, null).body(),
                          StandardCharsets.UTF_8);
    }

    @Override
    public List<Comment> comments(String id) {
        JsonNode data = get(projectPath + "/_apis/wit/workItems/" + id + "/comments?$top=200&" + COMMENTS_API);
        List<Comment> out = new ArrayList<>();
        for (JsonNode c : data.path("comments")) {
            if (c.path("isDeleted").asBoolean(false)) continue;
            String text = Json.text(c, "text");
            text = text == null ? "" : text;
            boolean markdown = "markdown".equalsIgnoreCase(c.path("format").asText(""));
            // Azure DevOps stores some characters (the marker's emoji) as HTML entities, even in Markdown.
            String body = markdown ? Py.strip(Html.unescape(text)) : Html.toText(text);
            // The marker is the first line, whether the comment comes back as Markdown or rendered HTML.
            String firstLine = body.split("\n", 2)[0];
            boolean byAgent = firstLine.replace("*", "").strip().equals(AGENT_MARKER.replace("*", "").strip());
            if (byAgent) body = body.contains("\n") ? Py.strip(body.split("\n", 2)[1]) : "";
            JsonNode author = c.path("createdBy");
            out.add(new Comment(byAgent ? AGENT : author.path("uniqueName").asText(author.path("displayName").asText("")),
                                parseTime(c.get("createdDate").asText()), body));
        }
        out.sort(Comparator.comparing(Comment::created));
        return out;
    }

    @Override
    public List<Found> searchWorking(int limit) {
        JsonNode result = json("POST", projectPath + "/_apis/wit/wiql?$top=" + limit + "&" + API,
                               Map.of("query", WORKING_WIQL), "application/json");
        List<Found> out = new ArrayList<>();
        for (JsonNode ref : result.path("workItems")) {
            Ticket t = getTicket(ref.get("id").asText());
            out.add(new Found(t.id(), t.key(), t.status()));
        }
        return out;
    }

    // -- Writes ------------------------------------------------------------

    @Override
    public void addComment(String id, String markdown) {
        json("POST", projectPath + "/_apis/wit/workItems/" + id + "/comments?format=markdown&" + COMMENTS_API,
             Map.of("text", AGENT_MARKER + "\n\n" + markdown), "application/json");
    }

    @Override
    public String attach(String id, String filename, byte[] content) {
        JsonNode upload = json0("POST", projectPath + "/_apis/wit/attachments?fileName="
                                        + URLEncoder.encode(filename, StandardCharsets.UTF_8) + "&" + API, content);
        ArrayNode ops = Json.array();
        ObjectNode relation = Json.object().put("rel", "AttachedFile").put("url", upload.get("url").asText());
        relation.putObject("attributes").put("comment", "Test plan " + filename);
        ops.addObject().put("op", "add").put("path", "/relations/-").set("value", relation);
        patch(id, ops);
        return upload.get("id").asText();
    }

    private JsonNode json0(String method, String url, byte[] content) {
        return Json.parse(new String(send(method, url, content, "application/octet-stream").body(), StandardCharsets.UTF_8));
    }

    @Override
    public String attachmentLink(String attachmentId, String filename) {
        return orgUrl + "/_apis/wit/attachments/" + attachmentId + "?fileName="
               + URLEncoder.encode(filename, StandardCharsets.UTF_8) + "&download=false&" + API;
    }

    @Override
    public void setFields(String id, Map<String, Object> values) {
        ArrayNode ops = Json.array();
        values.forEach((name, v) -> {
            String ref = FIELDS.get(name);
            if (ref == null) throw new IllegalArgumentException("unknown field " + name);
            ObjectNode op = ops.addObject().put("op", "add").put("path", "/fields/" + ref);
            if (v instanceof Integer n) op.put("value", n);
            else if (v instanceof Instant t) op.put("value", t.toString());
            else op.put("value", String.valueOf(v));
        });
        patch(id, ops);
    }

    @Override
    public void transition(String id, String verb) {
        Transition t = TRANSITIONS.get(verb);
        if (t == null) throw new IllegalArgumentException("unknown transition " + verb);
        JsonNode item = get(projectPath + "/_apis/wit/workitems/" + id + "?fields=System.State&" + API);
        String state = Json.text(item.get("fields"), "System.State");
        if (!t.from().contains(state)) {
            throw new TicketError(id + ": transition " + Py.repr(verb) + " isn't available from " + Py.repr(state));
        }
        // The rev test makes the move atomic: if someone changed the item since it was read, it fails.
        ArrayNode ops = Json.array();
        ops.addObject().put("op", "test").put("path", "/rev").put("value", item.get("rev").asInt());
        ops.addObject().put("op", "add").put("path", "/fields/System.State").put("value", t.to());
        patch(id, ops);
    }

    static Instant parseTime(String value) {
        return OffsetDateTime.parse(value).toInstant();
    }

    /** Azure DevOps stores descriptions and comments as HTML; the agent works with plain text. */
    public static final class Html {
        private static final Pattern ENTITY = Pattern.compile("&(#\\d+|#x[0-9a-fA-F]+|[a-z]+);");

        private Html() {}

        public static String toText(String html) {
            if (html == null) return "";
            String s = html.replace("\r\n", "\n");
            if (!s.contains("<")) return unescape(Py.strip(s));
            s = s.replaceAll("\n", " ");
            s = s.replaceAll("(?i)<br\\s*/?>", "\n");
            s = s.replaceAll("(?i)<li[^>]*>", "* ");
            s = s.replaceAll("(?i)</(p|div|li|h[1-6]|ul|ol|tr|pre|blockquote)>", "\n");
            s = s.replaceAll("(?i)<(p|ul|ol|h[1-6]|blockquote)[^>]*>", "\n");
            s = s.replaceAll("<[^>]+>", "");
            s = unescape(s);
            List<String> lines = new ArrayList<>();
            for (String line : s.split("\n", -1)) lines.add(line.stripTrailing().replace(' ', ' ').stripTrailing());
            return Py.strip(String.join("\n", lines).replaceAll("\n{3,}", "\n\n"));
        }

        public static String unescape(String s) {
            Matcher m = ENTITY.matcher(s);
            StringBuilder out = new StringBuilder();
            while (m.find()) {
                String e = m.group(1), r;
                if (e.startsWith("#x")) r = new String(Character.toChars(Integer.parseInt(e.substring(2), 16)));
                else if (e.startsWith("#")) r = new String(Character.toChars(Integer.parseInt(e.substring(1))));
                else r = switch (e) {
                    case "amp" -> "&";
                    case "lt" -> "<";
                    case "gt" -> ">";
                    case "quot" -> "\"";
                    case "apos" -> "'";
                    case "nbsp" -> " ";
                    default -> m.group(0);
                };
                m.appendReplacement(out, Matcher.quoteReplacement(r));
            }
            m.appendTail(out);
            return out.toString();
        }
    }
}
