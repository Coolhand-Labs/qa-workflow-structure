package com.example.qademo.tickets;

import java.time.Instant;
import java.util.List;
import java.util.Map;

/**
 * The single ticketing-system boundary: every read and write the listener, poller and agent make goes through here.
 *
 * <p>Claude never touches the ticketing system; our code does every call. This demo's implementation is
 * {@link com.example.qademo.ado.AzureDevOps}. The workflow vocabulary stays the same as in the Jira demo: statuses
 * (Ready for Test Planning, Generating, In Review, Revising, Ready for Development) and Title Case transition verbs.
 * Azure DevOps has no named transitions, so the implementation maps each verb to a state change.
 */
public interface TicketSystem {
    /** Author of the agent's own comments, as {@link #comments} reports them. */
    String AGENT = "qa-test-plan-agent";

    /** The agent's name, compared with comment authors to tell its comments from people's. */
    default String username() {
        return AGENT;
    }

    Ticket getTicket(String id);

    /** Every status change, oldest first, starting with the ticket's creation (fromStatus null). */
    List<StatusChange> statusHistory(String id);

    /** When the ticket entered its current status (the start of its status window). */
    default Instant statusEnteredAt(String id) {
        return statusHistory(id).getLast().at();
    }

    /** The text of an attachment the agent posted earlier (a plan version). */
    String attachment(String attachmentId);

    /** Comments oldest first. The agent's own comments have author {@link #AGENT}. */
    List<Comment> comments(String id);

    /** Post a Markdown comment as the agent. */
    void addComment(String id, String markdown);

    /** Attach a file; returns the attachment's ID. */
    String attach(String id, String filename, byte[] content);

    /** A link people can open to read an attachment. */
    String attachmentLink(String attachmentId, String filename);

    /** Set the agent's visibility fields by name, e.g. {"test_plan_version": 2}. */
    void setFields(String id, Map<String, Object> values);

    /** Make a transition by its verb (e.g. "Submit for Review"). Fails if the ticket isn't in a state it starts from. */
    void transition(String id, String verb);

    /** A ticket found by {@link #searchWorking}. */
    record Found(String id, String key, String status) {}

    /**
     * Every ticket in a working status (Ready for Test Planning, Generating, Revising), least recently changed first,
     * leaving out Revising tickets a person is assigned to. Used by the poller.
     */
    List<Found> searchWorking(int limit);
}
