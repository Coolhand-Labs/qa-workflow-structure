package com.example.qademo.listener;

import com.example.qademo.Json;
import com.fasterxml.jackson.databind.JsonNode;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.util.HexFormat;

/**
 * Verify and parse Jira webhook deliveries.
 *
 * <p>Jira signs each delivery with the shared secret bootstrap set on the
 * webhook: {@code X-Hub-Signature: sha256=<hex HMAC of the raw body>}. Anything
 * unsigned or wrongly signed is rejected before it is parsed.
 *
 * <p>The parsed event is only a hint that a ticket changed. Before acting, the
 * listener re-reads the ticket from Jira, so a stale or replayed delivery
 * can't trigger the wrong work.
 */
public final class Webhook {
    private Webhook() {}

    public static boolean signatureValid(byte[] secret, byte[] body, String header) {
        if (header == null || header.isEmpty()) return false;
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret, "HmacSHA256"));
            String expected = "sha256=" + HexFormat.of().formatHex(mac.doFinal(body));
            return MessageDigest.isEqual(header.getBytes(StandardCharsets.UTF_8), expected.getBytes(StandardCharsets.UTF_8));
        } catch (GeneralSecurityException err) {
            throw new IllegalStateException(err);
        }
    }

    /** A status change: (from, to). */
    public record StatusPair(String from, String to) {}

    /**
     * event: e.g. jira:issue_updated. status: the ticket's status as of the delivery.
     * statusChange: (from, to) when the status changed, else null. assigneeChanged: a person
     * may have handed a Revising ticket back to the agent. actor: username of whoever made the change.
     */
    public record Event(String event, String ticketId, String ticketKey, String status, StatusPair statusChange,
                        boolean assigneeChanged, String actor) {}

    public static Event parseEvent(byte[] body) {
        JsonNode data = Json.parse(new String(body, StandardCharsets.UTF_8));
        JsonNode issue = orEmpty(data.get("issue"));
        JsonNode fields = orEmpty(issue.get("fields"));
        JsonNode items = orEmpty(orEmpty(data.get("changelog")).get("items"));
        StatusPair change = null;
        boolean assigneeChanged = false;
        for (JsonNode item : items) {
            String field = Json.text(item, "field");
            if (change == null && "status".equals(field)) change = new StatusPair(Json.text(item, "fromString"), Json.text(item, "toString"));
            if ("assignee".equals(field)) assigneeChanged = true;
        }
        String event = Json.text(data, "webhookEvent");
        return new Event(event == null ? "" : event, Json.text(issue, "id"), Json.text(issue, "key"),
                         Json.text(orEmpty(fields.get("status")), "name"), change, assigneeChanged,
                         Json.text(orEmpty(data.get("user")), "name"));
    }

    /** Python's `x or {}`: a missing, null or empty value reads as an empty object. */
    private static JsonNode orEmpty(JsonNode node) {
        return node == null || node.isNull() || node.isEmpty() ? Json.object() : node;
    }
}
