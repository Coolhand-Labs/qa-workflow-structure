package com.example.qademo.listener;

import com.example.qademo.Config;
import com.example.qademo.Coord;
import com.example.qademo.Log;
import com.example.qademo.agent.Feedback;
import com.example.qademo.agent.Improvement;
import com.example.qademo.agent.Llm;
import com.example.qademo.agent.Run;
import com.example.qademo.jira.Comment;
import com.example.qademo.jira.DataCenterJira;
import com.example.qademo.jira.JiraError;
import com.example.qademo.jira.Ticket;
import com.example.qademo.listener.Webhook.StatusPair;

import java.io.IOException;
import java.sql.Connection;
import java.sql.SQLException;
import java.time.Instant;
import java.util.List;
import java.util.Objects;
import java.util.UUID;
import java.util.concurrent.ExecutorService;

/**
 * Decide what a webhook means and start work. Shared by the webhook path and the poller.
 *
 * <p>The webhook body is only a hint that a ticket changed: the ticket is
 * re-read from Jira before anything happens, so a stale, duplicate or
 * replayed delivery can't start the wrong work. Starting work always goes
 * through the atomic claim, so duplicates on any number of listener copies
 * start at most one run.
 */
public final class Dispatch {
    private static final Log log = Log.get("listener.dispatch");

    public static final String READY = "Ready for Test Planning", GENERATING = "Generating", IN_REVIEW = "In Review",
                               REVISING = "Revising", PASSED = "Ready for Development";

    private Dispatch() {}

    public static final class Context {
        private final Config settings;
        private final Llm llm;
        private final ExecutorService executor;
        private DataCenterJira jira;

        public Context(Config settings, Llm llm, ExecutorService executor) {
            this.settings = settings;
            this.llm = llm;
            this.executor = executor;
        }

        public Config settings() {
            return settings;
        }

        public Llm llm() {
            return llm;
        }

        public ExecutorService executor() {
            return executor;
        }

        /** Created on first use: on a first start the listener comes up before bootstrap has created the agent's token. */
        public synchronized DataCenterJira jira() {
            if (jira == null) {
                try {
                    jira = new DataCenterJira(settings.jiraUrl(), settings.agentToken());
                } catch (IOException err) {
                    throw new JiraError("no agent token yet (run bootstrap): " + err.getMessage(), err);
                }
            }
            return jira;
        }

        public Connection connect() throws SQLException {
            return Coord.connect(settings.coordDbUrl());
        }
    }

    /** Returns what happened, for logging and tests. */
    public static String handleChange(Context ctx, String ticketRef, StatusPair statusChange, String trigger) throws SQLException {
        Ticket ticket = ctx.jira().getTicket(ticketRef);

        if (new StatusPair(IN_REVIEW, PASSED).equals(statusChange) && ticket.status().equals(PASSED)) {
            return recordReview(ctx, ticket, "pass");
        }
        if (new StatusPair(IN_REVIEW, REVISING).equals(statusChange) && ticket.status().equals(REVISING)) {
            // Fail Review: record the outcome, then fall through to start the revise run.
            recordReview(ctx, ticket, "fail");
        }

        if (List.of(READY, GENERATING, REVISING).contains(ticket.status())) return startRun(ctx, ticket, trigger);
        return "nothing to do";
    }

    static String recordReview(Context ctx, Ticket ticket, String outcome) throws SQLException {
        Integer version;
        try (Connection conn = ctx.connect()) {
            version = Coord.recordReview(conn, ticket.id(), outcome);
        }
        log.info("review " + outcome, Log.fields("ticket", ticket.key(), "version", version));
        if (version != null) {
            // Reporting to Coolhand reads Jira and calls an outside service, so it
            // runs off the webhook's path.
            int v = version;
            ctx.executor().submit(() -> reportReview(ctx, ticket, v, outcome));
        }
        return "recorded " + outcome;
    }

    /** Send the review outcome, and for a fail the round's review comments, to Coolhand. */
    static void reportReview(Context ctx, Ticket ticket, int version, String outcome) {
        try {
            String requestId;
            try (Connection conn = ctx.connect()) {
                requestId = Coord.planVersionTrace(conn, ticket.id(), version);
            }
            List<Comment> comments = List.of();
            if (outcome.equals("fail")) {
                Feedback.Rounds rounds = Feedback.reviewRounds(ctx.jira().statusHistory(ticket.key()), ctx.jira().comments(ticket.key()),
                                                              ctx.jira().username());
                comments = rounds.current() != null ? rounds.current().comments() : List.of();
            }
            Improvement.reportReview(requestId, outcome, ticket.key(), version, comments);
        } catch (Exception err) {   // the improvement layer must never break the review flow
            log.warning("couldn't report the review to Coolhand", Log.fields("ticket", ticket.key(), "error", String.valueOf(err.getMessage())));
        }
    }

    /**
     * A person assigned to a Revising ticket means to work on it, so the agent leaves it alone.
     *
     * <p>Fail Review unassigns the ticket (a workflow post-function), so anyone
     * assigned in Revising took it on after the review. Unassigning it hands
     * it back: that change starts the revise run.
     */
    static boolean assignedToAPerson(Context ctx, Ticket ticket) {
        return ticket.status().equals(REVISING) && ticket.assignee() != null && !Objects.equals(ticket.assignee(), ctx.jira().username());
    }

    /** Claim the ticket and start a generate run (Ready, Generating) or a revise run (Revising). */
    static String startRun(Context ctx, Ticket ticket, String trigger) throws SQLException {
        Config settings = ctx.settings();
        String mode = ticket.status().equals(REVISING) ? "revise" : "generate";
        if (assignedToAPerson(ctx, ticket)) {
            log.info("assigned to a person; not starting a run", Log.fields("ticket", ticket.key(), "assignee", ticket.assignee()));
            return "assigned to a person";
        }
        UUID runId;
        Coord.ClaimResult claim;
        try (Connection conn = ctx.connect()) {
            Instant entered = ctx.jira().statusEnteredAt(ticket.key());
            int failures = Coord.failuresSince(conn, ticket.id(), entered);
            if (failures > settings.failedAttemptLimit()) {
                log.warning("failed-attempt cutoff reached; not starting a run", Log.fields("ticket", ticket.key(), "failures", failures));
                return "cutoff";
            }
            runId = UUID.randomUUID();
            claim = Coord.claim(conn, ticket.id(), ticket.key(), runId, settings.instanceId(), settings.claimExpiry());
            if (!claim.won()) return "already claimed";
            // The ticket was read before the claim. If another run finished and
            // released its claim in between, the ticket may have moved on (for
            // example to In Review), so check again before doing any work.
            Ticket fresh = ctx.jira().getTicket(ticket.key());
            if (!fresh.status().equals(ticket.status()) || assignedToAPerson(ctx, fresh)) {
                Coord.release(conn, ticket.id(), runId);
                log.info("ticket changed before the run started; claim released", Log.fields(
                        "ticket", ticket.key(), "was", ticket.status(), "now", fresh.status(), "assignee", fresh.assignee()));
                return "ticket changed; not starting";
            }
            ticket = fresh;
            Coord.startRun(conn, runId, ticket.id(), ticket.key(), mode, trigger, entered, settings.instanceId());
            if (claim.tookOverExpiredRun() != null) Run.mirrorFailures(ctx, conn, ticket);
        }

        log.info("claimed", Log.fields("ticket", ticket.key(), "run_id", runId.toString(), "trigger", trigger, "mode", mode,
                                       "status", ticket.status(),
                                       "took_over", claim.tookOverExpiredRun() == null ? "" : claim.tookOverExpiredRun().toString()));
        if (ticket.status().equals(READY)) {
            // The listener makes this move itself (no Jira Automation): about 3 seconds.
            ctx.jira().transition(ticket.key(), "Begin Generation");
            ticket = ctx.jira().getTicket(ticket.key());
        }
        Ticket started = ticket;
        ctx.executor().submit(() -> Run.runAgent(ctx, started, runId));
        return "started " + mode + " run";
    }
}
