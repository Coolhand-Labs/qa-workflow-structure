package com.example.qademo.listener;

import com.example.qademo.Config;
import com.example.qademo.Coord;
import com.example.qademo.Log;
import com.example.qademo.agent.Run;
import com.fasterxml.jackson.databind.JsonNode;

import java.sql.Connection;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ThreadLocalRandom;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.CountDownLatch;
import java.util.stream.Collectors;

import static com.example.qademo.listener.Dispatch.GENERATING;
import static com.example.qademo.listener.Dispatch.READY;
import static com.example.qademo.listener.Dispatch.REVISING;

/**
 * The poller: the safety net behind the webhooks. See "Triggering and recovery" in the plan.
 *
 * <p>Every listener copy runs it on a schedule, but each poll first takes a
 * Postgres advisory lock, so only one copy sweeps at a time, whichever runtime
 * each copy runs. A sweep looks at every ticket in a working status (Ready for
 * Test Planning, Generating, Revising) and starts work, through the same
 * dispatch and claim as the webhook path, on any ticket that is:
 * <ul>
 *   <li>unclaimed for longer than the state age (its webhook was missed, or
 *       webhooks are off), or
 *   <li>held by an expired claim (its run crashed or hung).
 * </ul>
 * A Revising ticket assigned to a person is left out: they are working on it.
 *
 * <p>Each sweep that finds stuck tickets emails TechOps. A ticket over the
 * failed-attempt cutoff gets no more runs; it is reported once per status
 * window as needing manual attention.
 */
public final class Poller {
    private static final Log log = Log.get("listener.poller");

    static final long POLL_LOCK = 7_100_002;   // advisory lock key; 7_100_001 is the migration lock
    static final List<String> WORKING = List.of(READY, GENERATING, REVISING);
    // A Revising ticket assigned to a person is theirs to work on (see Dispatch.assignedToAPerson).
    public static final String JQL = "project = QA AND status in ("
            + WORKING.stream().map(s -> "\"" + s + "\"").collect(Collectors.joining(", "))
            + ") AND NOT (status = \"" + REVISING + "\" AND assignee is not EMPTY AND assignee != currentUser()) "
            + "ORDER BY updated ASC";

    private Poller() {}

    /** One sweep. Returns a summary for logging and tests. */
    public static Map<String, Object> pollOnce(Dispatch.Context ctx) throws SQLException {
        Config settings = ctx.settings();
        List<String> pickedUp = new ArrayList<>(), cutOff = new ArrayList<>();
        // The lock is held by this transaction and released when it ends (closing
        // the connection ends it too), even if this copy dies mid-sweep.
        try (Connection lockConn = Coord.connect(settings.coordDbUrl())) {
            lockConn.setAutoCommit(false);
            try (Statement st = lockConn.createStatement();
                 ResultSet rs = st.executeQuery("SELECT pg_try_advisory_xact_lock(" + POLL_LOCK + ")")) {
                rs.next();
                if (!rs.getBoolean(1)) return Map.of("swept", false);
            }
            try (Connection conn = ctx.connect()) {
                for (JsonNode issue : ctx.jira().search(JQL, List.of("status"), 100)) {
                    String ticketId = issue.get("id").asText(), key = issue.get("key").asText();
                    String status = issue.get("fields").get("status").get("name").asText();
                    String state = Coord.claimState(conn, ticketId);
                    if (state.equals("live")) continue;   // a run is working on it
                    Instant entered = ctx.jira().statusEnteredAt(key);
                    if (state.equals("none") && Duration.between(entered, Coord.now()).compareTo(settings.stateAge()) < 0) {
                        continue;   // young enough that its webhook may still be handled
                    }
                    String action = Dispatch.handleChange(ctx, ticketId, null, "poller");
                    if (action.startsWith("started")) {
                        String reason = state.equals("expired") ? "its claim expired: the run crashed or hung"
                                                                : "no run had started after " + age(entered) + ": a missed webhook?";
                        pickedUp.add(key + " (" + status + "): " + reason + ". Started a new run.");
                    } else if (action.equals("cutoff") && Coord.recordCutoffAlert(conn, ticketId, key, entered)) {
                        int failures = Coord.failuresSince(conn, ticketId, entered);
                        cutOff.add(key + " (" + status + "): " + failures + " failed attempts "
                                   + "in this status. No more runs will start; it needs manual attention.");
                    }
                }
            }
            lockConn.commit();
        }
        if (!pickedUp.isEmpty() || !cutOff.isEmpty()) alert(settings, pickedUp, cutOff);
        Map<String, Object> summary = Log.fields("swept", true, "picked_up", pickedUp.size(), "cut_off", cutOff.size());
        log.info("poll", summary);
        return summary;
    }

    public static String age(Instant entered) {
        long seconds = Duration.between(entered, Instant.now()).toSeconds();
        return seconds >= 120 ? (seconds / 60) + " min" : seconds + " s";
    }

    public static void alert(Config settings, List<String> pickedUp, List<String> cutOff) {
        Alert alert = alertMessage(pickedUp, cutOff);
        Run.sendEmail(settings, settings.techopsEmail(), alert.subject(), alert.body());
        log.warning("stuck tickets", Log.fields("picked_up", pickedUp, "cut_off", cutOff));
    }

    public record Alert(String subject, String body) {}

    public static Alert alertMessage(List<String> pickedUp, List<String> cutOff) {
        int count = pickedUp.size() + cutOff.size();
        List<String> lines = new ArrayList<>(List.of("The test planning poller found " + count + " stuck ticket(s).", ""));
        if (!pickedUp.isEmpty()) {
            lines.add("Picked up again:");
            pickedUp.forEach(line -> lines.add("- " + line));
            lines.add("");
        }
        if (!cutOff.isEmpty()) {
            lines.add("Needs manual attention:");
            cutOff.forEach(line -> lines.add("- " + line));
            lines.add("");
        }
        return new Alert("Test planning: " + count + " stuck ticket(s)", String.join("\n", lines));
    }

    /** Run the poller in the background for the life of the process. Count down the latch to stop it. */
    public static Thread start(Dispatch.Context ctx, CountDownLatch stop) {
        Thread thread = Thread.ofPlatform().name("poller").daemon(true).unstarted(() -> {
            double interval = ctx.settings().pollIntervalS();
            try {
                // Copies started together would poll in lockstep; a random first
                // delay spreads them out (the lock keeps it safe either way).
                if (stop.await(Math.round(ThreadLocalRandom.current().nextDouble(0.2, 1.0) * interval * 1000), TimeUnit.MILLISECONDS)) return;
                while (stop.getCount() > 0) {
                    try {
                        pollOnce(ctx);
                    } catch (Exception err) {   // Jira or the database down: try again next interval
                        log.warning("poll failed", Log.fields("error", err.getClass().getSimpleName() + ": " + err.getMessage()));
                    }
                    if (stop.await(Math.round(interval * 1000), TimeUnit.MILLISECONDS)) return;
                }
            } catch (InterruptedException err) {
                Thread.currentThread().interrupt();
            }
        });
        thread.start();
        return thread;
    }
}
