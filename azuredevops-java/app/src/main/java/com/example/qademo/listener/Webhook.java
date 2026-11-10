package com.example.qademo.listener;

import com.example.qademo.Json;
import com.fasterxml.jackson.databind.JsonNode;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;

/**
 * Verify and parse Azure DevOps service hook deliveries (workitem.created, workitem.updated).
 *
 * <p>Azure DevOps webhooks can't sign their bodies, so bootstrap gives each subscription a custom header,
 * {@code X-QA-Demo-Secret: <the shared secret>}, sent over the tunnel's HTTPS. Anything without the right secret is
 * rejected before it is parsed. The comparison takes the same time whatever the header holds.
 *
 * <p>The parsed event is only a hint that a ticket changed. Before acting, the listener re-reads the work item from
 * Azure DevOps, so a stale or replayed delivery can't trigger the wrong work.
 */
public final class Webhook {
    public static final String SECRET_HEADER = "X-QA-Demo-Secret";

    private Webhook() {}

    public static boolean secretValid(byte[] secret, String header) {
        if (header == null || header.isEmpty()) return false;
        return MessageDigest.isEqual(secret, header.strip().getBytes(StandardCharsets.UTF_8));
    }

    /** A status change: (from, to). */
    public record StatusPair(String from, String to) {}

    /**
     * event: workitem.created or workitem.updated. status: the work item's state as of the delivery.
     * statusChange: (from, to) when the state changed, else null. assigneeChanged: a person may have handed a
     * Revising ticket back to the agent. actor: unique name of whoever made the change.
     */
    public record Event(String event, String ticketId, String ticketKey, String status, StatusPair statusChange,
                        boolean assigneeChanged, String actor) {}

    public static Event parseEvent(byte[] body) {
        JsonNode data = Json.parse(new String(body, StandardCharsets.UTF_8));
        String event = data.path("eventType").asText("");
        JsonNode resource = data.path("resource");
        if (event.equals("workitem.created")) {
            String id = resource.path("id").asText(null);
            return new Event(event, id, id, Json.text(resource.path("fields"), "System.State"), null, false,
                             resource.path("fields").path("System.CreatedBy").path("uniqueName").asText(null));
        }
        // workitem.updated: resource.fields holds only what changed, as {oldValue, newValue}; resource.revision is the
        // work item after the change.
        String id = resource.path("workItemId").asText(null);
        JsonNode changed = resource.path("fields");
        StatusPair change = null;
        JsonNode state = changed.get("System.State");
        if (state != null && state.isObject()) change = new StatusPair(Json.text(state, "oldValue"), Json.text(state, "newValue"));
        String status = Json.text(resource.path("revision").path("fields"), "System.State");
        if (status == null && change != null) status = change.to();
        return new Event(event, id, id, status, change, changed.has("System.AssignedTo"),
                         resource.path("revisedBy").path("uniqueName").asText(null));
    }
}
