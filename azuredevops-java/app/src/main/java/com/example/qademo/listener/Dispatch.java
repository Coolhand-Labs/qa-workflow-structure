package com.example.qademo.listener;

import com.example.qademo.Config;
import com.example.qademo.Coord;
import com.example.qademo.Log;
import com.example.qademo.agent.Feedback;
import com.example.qademo.agent.Improvement;
import com.example.qademo.agent.Llm;
import com.example.qademo.agent.Run;
import com.example.qademo.tickets.Comment;
import com.example.qademo.tickets.StatusChange;
import com.example.qademo.ado.AzureDevOps;
import com.example.qademo.tickets.TicketSystem;
import com.example.qademo.tickets.TicketError;
import com.example.qademo.tickets.Ticket;
import com.example.qademo.listener.Webhook.StatusPair;

import java.sql.Connection;
import java.sql.SQLException;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ExecutorService;

/**
 * Decide what a webhook means and start work. Shared by the webhook path and the poller.
 *
 * <p>The webhook body is only a hint that a ticket changed: the ticket is
 * re-read from Azure DevOps before anything happens, so a stale, duplicate or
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
        private TicketSystem tickets;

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

        /** Created on first use. Tests replace it with a fake through the constructor below. */
        public synchronized TicketSystem tickets() {
            if (tickets == null) {
                if (settings.adoOrgUrl().isEmpty() || settings.adoPat().isEmpty()) {
                    throw new TicketError("ADO_ORG_URL and ADO_PAT must be set in .env");
                }
                tickets = new AzureDevOps(settings.adoOrgUrl(), settings.adoProject(), settings.adoPat());
            }
            return tickets;
        }

        public Context(Config settings, Llm llm, ExecutorService executor, TicketSystem tickets) {
            this(settings, llm, executor);
            this.tickets = tickets;
        }

        public Connection connect() throws SQLException {
            return Coord.connect(settings.coordDbUrl());
        }
    }

    /**
     * Returns what happened, for logging and tests.
     *
     * <p>statusChange (from the webhook body) is only a hint. Whether Pass Review or Fail Review just happened is
     * read from the ticket's status history, so any delivery for the ticket, or the poller, records it. Azure DevOps
     * can deliver events late and out of order: an earlier event (say, an assignee change) may be handled after
     * the story is already in Revising, and the revise run it starts may finish before the Fail Review event
     * arrives. Each review is recorded once (see Coord.recordReview).
     */
    public static String handleChange(Context ctx, String ticketRef, StatusPair statusChange, String trigger) throws SQLException {
        Ticket ticket = ctx.tickets().getTicket(ticketRef);

        if (ticket.status().equals(PASSED) || ticket.status().equals(REVISING)) {
            StatusChange latest = ctx.tickets().statusHistory(ticket.key()).getLast();
            if (IN_REVIEW.equals(latest.fromStatus()) && ticket.status().equals(latest.toStatus())) {
                // Pass Review, or Fail Review (which then falls through to start the revise run).
                String recorded = recordReview(ctx, ticket, ticket.status().equals(PASSED) ? "pass" : "fail", latest.at());
                if (ticket.status().equals(PASSED)) return recorded;
            }
        }

        if (List.of(READY, GENERATING, REVISING).contains(ticket.status())) return startRun(ctx, ticket, trigger);
        return "nothing to do";
    }

    static String recordReview(Context ctx, Ticket ticket, String outcome, Instant windowStart) throws SQLException {
        Integer version;
        try (Connection conn = ctx.connect()) {
            version = Coord.recordReview(conn, ticket.id(), outcome, windowStart);
        }
        if (version == null) return outcome + " already recorded";
        log.info("review " + outcome, Log.fields("ticket", ticket.key(), "version", version));
        // Reporting to Coolhand reads Azure DevOps and calls an outside service, so it runs off the webhook's path.
        int v = version;
        ctx.executor().submit(() -> reportReview(ctx, ticket, v, outcome));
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
                Feedback.Rounds rounds = Feedback.reviewRounds(ctx.tickets().statusHistory(ticket.key()), ctx.tickets().comments(ticket.key()),
                                                              ctx.tickets().username());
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
     * <p>Fail Review unassigns the ticket (a process rule clears Assigned To on entering Revising), and the agent
     * never assigns itself, so anyone assigned in Revising took it on after the review. Unassigning it hands it
     * back: that change starts the revise run.
     */
    static boolean assignedToAPerson(Context ctx, Ticket ticket) {
        return ticket.status().equals(REVISING) && ticket.assignee() != null;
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
            Instant entered = ctx.tickets().statusEnteredAt(ticket.key());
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
            Ticket fresh = ctx.tickets().getTicket(ticket.key());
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
            // The listener makes this move itself: about 3 seconds.
            ctx.tickets().transition(ticket.key(), "Begin Generation");
            ticket = ctx.tickets().getTicket(ticket.key());
        }
        Ticket started = ticket;
        ctx.executor().submit(() -> Run.runAgent(ctx, started, runId));
        return "started " + mode + " run";
    }
}
