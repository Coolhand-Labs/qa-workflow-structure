package com.example.qademo.tickets;

import java.util.List;

/** A work item as the agent sees it. key is what people call it (the work item ID); assignee is null when unassigned. */
public record Ticket(String id, String key, String summary, String description, String status,
                     List<String> labels, String assignee) {

    public Ticket(String id, String key, String summary, String description, String status) {
        this(id, key, summary, description, status, List.of(), null);
    }
}
