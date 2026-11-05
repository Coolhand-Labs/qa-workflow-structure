package com.example.qademo.jira;

import java.util.List;

/** A Jira issue as the agent sees it. assignee is the Jira username, or null when unassigned. */
public record Ticket(String id, String key, String summary, String description, String status,
                     List<String> labels, String assignee) {

    public Ticket(String id, String key, String summary, String description, String status) {
        this(id, key, summary, description, status, List.of(), null);
    }
}
