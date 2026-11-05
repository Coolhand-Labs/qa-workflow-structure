package com.example.qademo.jira;

import com.example.qademo.Json;
import com.example.qademo.Py;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

/**
 * Jira Data Center implementation of the Jira boundary (REST API v2).
 *
 * <p>Authenticates as the agent's service account with its personal access
 * token. Standard library HTTP only.
 */
public class DataCenterJira {
    // Jira DC sends e.g. 2026-10-21T14:31:09.552+0000
    static final DateTimeFormatter JIRA_TIME = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss.SSSZ");
    private static final Set<Integer> OK = Set.of(200, 201, 204);

    private final String baseUrl;
    private final String token;
    private final Duration timeout;
    private final HttpClient http;
    private Map<String, String> fieldIds;
    private String username;

    public DataCenterJira(String baseUrl, String token) {
        this(baseUrl, token, Duration.ofSeconds(60));
    }

    public DataCenterJira(String baseUrl, String token, Duration timeout) {
        this.baseUrl = baseUrl.replaceAll("/+$", "");
        this.token = token;
        this.timeout = timeout;
        this.http = HttpClient.newBuilder().connectTimeout(timeout).build();
    }

    public static Instant parseJiraTime(String value) {
        return OffsetDateTime.parse(value, JIRA_TIME).toInstant();
    }

    public static String formatJiraTime(Instant value) {
        return JIRA_TIME.format(value.atOffset(ZoneOffset.UTC));
    }

    // -- HTTP --------------------------------------------------------------

    private JsonNode request(String method, String path, Object body) {
        return request(method, path, body == null ? null : Json.write(body).getBytes(StandardCharsets.UTF_8),
                       body == null ? null : "application/json");
    }

    private JsonNode request(String method, String path, byte[] data, String contentType) {
        HttpRequest.Builder req = HttpRequest.newBuilder(URI.create(baseUrl + path)).timeout(timeout)
                .header("Authorization", "Bearer " + token).header("X-Atlassian-Token", "no-check")
                .header("Accept", "application/json")
                .method(method, data == null ? HttpRequest.BodyPublishers.noBody() : HttpRequest.BodyPublishers.ofByteArray(data));
        if (contentType != null) req.header("Content-Type", contentType);
        HttpResponse<String> resp;
        try {
            resp = http.send(req.build(), HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8));
        } catch (IOException err) {
            throw new JiraError(method + " " + path + ": " + err, err);
        } catch (InterruptedException err) {
            Thread.currentThread().interrupt();
            throw new JiraError(method + " " + path + ": interrupted", err);
        }
        String text = resp.body();
        if (!OK.contains(resp.statusCode())) {
            throw new JiraError(method + " " + path + " returned " + resp.statusCode() + ": "
                                + text.substring(0, Math.min(300, text.length())));
        }
        return Py.strip(text).isEmpty() ? null : Json.parse(text);
    }

    // -- Reads -------------------------------------------------------------

    public synchronized String username() {
        if (username == null) username = request("GET", "/rest/api/2/myself", null).get("name").asText();
        return username;
    }

    public Ticket getTicket(String keyOrId) {
        JsonNode issue = request("GET", "/rest/api/2/issue/" + keyOrId + "?fields=summary,description,status,labels,assignee", null);
        JsonNode fields = issue.get("fields");
        String summary = Json.text(fields, "summary");
        String description = Json.text(fields, "description");
        JsonNode assignee = fields.get("assignee");
        return new Ticket(issue.get("id").asText(), issue.get("key").asText(), summary == null ? "" : summary,
                          description == null ? "" : description, fields.get("status").get("name").asText(),
                          Json.strings(fields.get("labels")),
                          assignee == null || assignee.isNull() ? null : Json.text(assignee, "name"));
    }

    /**
     * Every status change, oldest first, starting with the ticket's creation.
     *
     * <p>Read from Jira rather than tracked by the agent, so it stays correct
     * when someone moves a ticket by hand.
     */
    public List<StatusChange> statusHistory(String keyOrId) {
        JsonNode issue = request("GET", "/rest/api/2/issue/" + keyOrId + "?fields=status,created&expand=changelog", null);
        List<StatusChange> changes = new ArrayList<>();
        changes.add(new StatusChange(parseJiraTime(issue.get("fields").get("created").asText()), null, null));
        for (JsonNode history : issue.get("changelog").get("histories")) {   // oldest first
            for (JsonNode item : history.get("items")) {
                if ("status".equals(Json.text(item, "field"))) {
                    changes.add(new StatusChange(parseJiraTime(history.get("created").asText()),
                                                 Json.text(item, "fromString"), Json.text(item, "toString")));
                }
            }
        }
        // The first entry stands for "created in this status".
        String firstStatus = changes.size() > 1 ? changes.get(1).fromStatus()
                                                : issue.get("fields").get("status").get("name").asText();
        changes.set(0, new StatusChange(changes.get(0).at(), null, firstStatus));
        return changes;
    }

    /** When the ticket entered its current status (the start of its status window). */
    public Instant statusEnteredAt(String keyOrId) {
        List<StatusChange> history = statusHistory(keyOrId);
        return history.getLast().at();
    }

    public String attachment(String attachmentId) {
        JsonNode meta = request("GET", "/rest/api/2/attachment/" + attachmentId, null);
        String path = URI.create(meta.get("content").asText()).getRawPath();
        HttpRequest req = HttpRequest.newBuilder(URI.create(baseUrl + path)).timeout(timeout)
                .header("Authorization", "Bearer " + token).GET().build();
        try {
            return http.send(req, HttpResponse.BodyHandlers.ofString(StandardCharsets.UTF_8)).body();
        } catch (IOException err) {
            throw new JiraError("GET attachment " + attachmentId + ": " + err, err);
        } catch (InterruptedException err) {
            Thread.currentThread().interrupt();
            throw new JiraError("GET attachment " + attachmentId + ": interrupted", err);
        }
    }

    public List<Comment> comments(String keyOrId) {
        JsonNode data = request("GET", "/rest/api/2/issue/" + keyOrId + "/comment?maxResults=1000", null);
        List<Comment> out = new ArrayList<>();
        for (JsonNode c : data.get("comments")) {
            out.add(new Comment(c.get("author").get("name").asText(), parseJiraTime(c.get("created").asText()),
                                c.get("body").asText()));
        }
        return out;
    }

    public List<JsonNode> search(String jql, List<String> fields, int limit) {
        JsonNode data = request("POST", "/rest/api/2/search",
                                Map.of("jql", jql, "fields", fields, "maxResults", limit));
        List<JsonNode> out = new ArrayList<>();
        data.get("issues").forEach(out::add);
        return out;
    }

    // -- Writes ------------------------------------------------------------

    public void addComment(String keyOrId, String body) {
        request("POST", "/rest/api/2/issue/" + keyOrId + "/comment", Map.of("body", body));
    }

    public String attach(String keyOrId, String filename, byte[] content) {
        String boundary = UUID.randomUUID().toString().replace("-", "");
        ByteArrayOutputStream payload = new ByteArrayOutputStream();
        payload.writeBytes(("--" + boundary + "\r\nContent-Disposition: form-data; name=\"file\"; filename=\"" + filename
                            + "\"\r\nContent-Type: text/markdown\r\n\r\n").getBytes(StandardCharsets.UTF_8));
        payload.writeBytes(content);
        payload.writeBytes(("\r\n--" + boundary + "--\r\n").getBytes(StandardCharsets.UTF_8));
        JsonNode result = request("POST", "/rest/api/2/issue/" + keyOrId + "/attachments", payload.toByteArray(),
                                  "multipart/form-data; boundary=" + boundary);
        return result.get(0).get("id").asText();
    }

    /** Set custom fields by name, e.g. {"test_plan_version": 2}. Instants are sent in Jira's time format. */
    public void setFields(String keyOrId, Map<String, Object> values) {
        Map<String, String> ids = customFieldIds();
        Map<String, Object> fields = new HashMap<>();
        values.forEach((name, v) -> fields.put(ids.get(name), v instanceof Instant t ? formatJiraTime(t) : v));
        request("PUT", "/rest/api/2/issue/" + keyOrId, Map.of("fields", fields));
    }

    /** Assign the ticket to a user, or unassign it with null. */
    public void assign(String keyOrId, String username) {
        ObjectNode body = Json.object();
        if (username == null) body.putNull("name"); else body.put("name", username);
        request("PUT", "/rest/api/2/issue/" + keyOrId + "/assignee", body);
    }

    public void transition(String keyOrId, String name) {
        JsonNode available = request("GET", "/rest/api/2/issue/" + keyOrId + "/transitions", null).get("transitions");
        JsonNode match = null;
        List<String> names = new ArrayList<>();
        for (JsonNode t : available) {
            names.add(t.get("name").asText());
            if (match == null && name.equals(t.get("name").asText())) match = t;
        }
        if (match == null) {
            throw new JiraError(keyOrId + ": transition " + Py.repr(name) + " isn't available (available: " + Py.repr(names) + ")");
        }
        request("POST", "/rest/api/2/issue/" + keyOrId + "/transitions", Map.of("transition", Map.of("id", match.get("id").asText())));
    }

    private synchronized Map<String, String> customFieldIds() {
        if (fieldIds == null) {
            Map<String, String> ids = new HashMap<>();
            for (JsonNode f : request("GET", "/rest/api/2/field", null)) {
                if (f.path("custom").asBoolean(false)) ids.put(f.get("name").asText(), f.get("id").asText());
            }
            fieldIds = ids;
        }
        return fieldIds;
    }
}
