package com.example.qademo;

import java.net.URI;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Duration;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.Properties;
import java.util.UUID;

/**
 * Coordination database operations: claims, runs, failed attempts, plan versions.
 *
 * <p>The claim is the lock that keeps two runs from working the same ticket, on
 * any number of listener copies. It is one conditional statement, so
 * Postgres guarantees exactly one winner. See "Atomic claim" in the plan.
 * The SQL is the Python runtime's, statement for statement.
 */
public final class Coord {
    private Coord() {}

    /** COORD_DB_URL is a libpq URL (postgresql://user:password@host:port/db), shared with the Python runtime. */
    public static Connection connect(String conninfo) throws SQLException {
        return connect(conninfo, 5);
    }

    public static Connection connect(String conninfo, int connectTimeoutS) throws SQLException {
        URI uri = URI.create(conninfo);
        Properties props = new Properties();
        if (uri.getRawUserInfo() != null) {
            String[] user = uri.getRawUserInfo().split(":", 2);
            props.setProperty("user", URLDecoder.decode(user[0], StandardCharsets.UTF_8));
            if (user.length > 1) props.setProperty("password", URLDecoder.decode(user[1], StandardCharsets.UTF_8));
        }
        props.setProperty("connectTimeout", String.valueOf(connectTimeoutS));
        int port = uri.getPort() == -1 ? 5432 : uri.getPort();
        Connection conn = DriverManager.getConnection("jdbc:postgresql://" + uri.getHost() + ":" + port + uri.getRawPath(), props);
        conn.setAutoCommit(true);
        return conn;
    }

    /** tookOverExpiredRun: a run that crashed or hung and never released. */
    public record ClaimResult(boolean won, UUID tookOverExpiredRun) {}

    static final String CLAIM_SQL = """
            WITH previous AS (
                SELECT run_id, released_at FROM claims WHERE ticket_id = ?
            ),
            claimed AS (
                INSERT INTO claims (ticket_id, ticket_key, run_id, claimed_by, claimed_at, expires_at)
                VALUES (?, ?, ?, ?, now(), now() + make_interval(secs => ?))
                ON CONFLICT (ticket_id) DO UPDATE
                    SET ticket_key = EXCLUDED.ticket_key, run_id = EXCLUDED.run_id, claimed_by = EXCLUDED.claimed_by,
                        claimed_at = EXCLUDED.claimed_at, expires_at = EXCLUDED.expires_at, released_at = NULL
                    WHERE claims.released_at IS NOT NULL OR claims.expires_at < now()
                RETURNING run_id
            )
            SELECT (SELECT run_id FROM claimed), (SELECT run_id FROM previous), (SELECT released_at FROM previous)
            """;

    /**
     * Claim a ticket if nobody holds a live claim on it.
     *
     * <p>Takes over a claim that was released or has expired. Taking over an
     * expired, unreleased claim records an expired-claim failure for the run
     * that held it.
     */
    public static ClaimResult claim(Connection conn, String ticketId, String ticketKey, UUID runId, String instance,
                                    Duration expiry) throws SQLException {
        UUID won, previousRun;
        Object previousReleased;
        try (PreparedStatement st = conn.prepareStatement(CLAIM_SQL)) {
            st.setString(1, ticketId);
            st.setString(2, ticketId);
            st.setString(3, ticketKey);
            st.setObject(4, runId);
            st.setString(5, instance);
            st.setDouble(6, expiry.toMillis() / 1000.0);
            try (ResultSet rs = st.executeQuery()) {
                rs.next();
                won = rs.getObject(1, UUID.class);
                previousRun = rs.getObject(2, UUID.class);
                previousReleased = rs.getObject(3);
            }
        }
        if (won == null) return new ClaimResult(false, null);
        if (previousRun != null && previousReleased == null) {
            recordFailure(conn, ticketId, ticketKey, previousRun, "expired_claim");
            update(conn, "UPDATE runs SET outcome = 'expired' WHERE run_id = ? AND finished_at IS NULL", previousRun);
            return new ClaimResult(true, previousRun);
        }
        return new ClaimResult(true, null);
    }

    /** True while this run still owns the ticket. Checked before every write to the ticket. */
    public static boolean holdsClaim(Connection conn, String ticketId, UUID runId) throws SQLException {
        try (PreparedStatement st = conn.prepareStatement(
                "SELECT 1 FROM claims WHERE ticket_id = ? AND run_id = ? AND released_at IS NULL")) {
            st.setString(1, ticketId);
            st.setObject(2, runId);
            try (ResultSet rs = st.executeQuery()) {
                return rs.next();
            }
        }
    }

    /** "live", "expired" (never released, past expiry: the run crashed or hung), or "none" (released or never claimed). */
    public static String claimState(Connection conn, String ticketId) throws SQLException {
        try (PreparedStatement st = conn.prepareStatement("""
                SELECT CASE WHEN released_at IS NOT NULL THEN 'none'
                            WHEN expires_at < now() THEN 'expired' ELSE 'live' END
                FROM claims WHERE ticket_id = ?""")) {
            st.setString(1, ticketId);
            try (ResultSet rs = st.executeQuery()) {
                return rs.next() ? rs.getString(1) : "none";
            }
        }
    }

    /** True the first time a ticket is reported as cut off in this status window. */
    public static boolean recordCutoffAlert(Connection conn, String ticketId, String ticketKey, Instant windowStart) throws SQLException {
        try (PreparedStatement st = conn.prepareStatement("""
                INSERT INTO cutoff_alerts (ticket_id, ticket_key, window_start) VALUES (?, ?, ?)
                ON CONFLICT DO NOTHING RETURNING 1""")) {
            st.setString(1, ticketId);
            st.setString(2, ticketKey);
            st.setObject(3, utc(windowStart));
            try (ResultSet rs = st.executeQuery()) {
                return rs.next();
            }
        }
    }

    public static void release(Connection conn, String ticketId, UUID runId) throws SQLException {
        update(conn, "UPDATE claims SET released_at = now() WHERE ticket_id = ? AND run_id = ? AND released_at IS NULL", ticketId, runId);
    }

    public static void startRun(Connection conn, UUID runId, String ticketId, String ticketKey, String mode, String trigger,
                                Instant statusEnteredAt, String instance) throws SQLException {
        update(conn, """
                INSERT INTO runs (run_id, ticket_id, ticket_key, mode, trigger, status_entered_at, claimed_by, claimed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, now())""", runId, ticketId, ticketKey, mode, trigger, utc(statusEnteredAt), instance);
    }

    public static void finishRun(Connection conn, UUID runId, String outcome) throws SQLException {
        update(conn, "UPDATE runs SET finished_at = now(), outcome = ? WHERE run_id = ?", outcome, runId);
    }

    /** One failed attempt per run: a late finish replaces the expired claim recorded for the same run. */
    public static void recordFailure(Connection conn, String ticketId, String ticketKey, UUID runId, String kind) throws SQLException {
        update(conn, """
                INSERT INTO failed_attempts (ticket_id, ticket_key, run_id, kind) VALUES (?, ?, ?, ?)
                ON CONFLICT (run_id) DO UPDATE SET kind = EXCLUDED.kind WHERE EXCLUDED.kind = 'late_finish'""",
               ticketId, ticketKey, runId, kind);
    }

    /** Failed attempts in the current status window (since the ticket entered its status). */
    public static int failuresSince(Connection conn, String ticketId, Instant since) throws SQLException {
        try (PreparedStatement st = conn.prepareStatement(
                "SELECT count(*) FROM failed_attempts WHERE ticket_id = ? AND occurred_at >= ?")) {
            st.setString(1, ticketId);
            st.setObject(2, utc(since));
            try (ResultSet rs = st.executeQuery()) {
                rs.next();
                return rs.getInt(1);
            }
        }
    }

    public static int nextPlanVersion(Connection conn, String ticketId) throws SQLException {
        try (PreparedStatement st = conn.prepareStatement(
                "SELECT coalesce(max(version), 0) + 1 FROM plan_versions WHERE ticket_id = ?")) {
            st.setString(1, ticketId);
            try (ResultSet rs = st.executeQuery()) {
                rs.next();
                return rs.getInt(1);
            }
        }
    }

    /** requestId: the Anthropic request ID of the call that wrote the plan, which Coolhand matches feedback on. */
    public static void recordPlanVersion(Connection conn, String ticketId, String ticketKey, int version, UUID runId,
                                         String attachmentId, String requestId) throws SQLException {
        update(conn, """
                INSERT INTO plan_versions (ticket_id, ticket_key, version, run_id, attachment_id, coolhand_trace_id)
                VALUES (?, ?, ?, ?, ?, ?)""", ticketId, ticketKey, version, runId, attachmentId, requestId);
    }

    public static String planVersionTrace(Connection conn, String ticketId, int version) throws SQLException {
        try (PreparedStatement st = conn.prepareStatement(
                "SELECT coolhand_trace_id FROM plan_versions WHERE ticket_id = ? AND version = ?")) {
            st.setString(1, ticketId);
            st.setInt(2, version);
            try (ResultSet rs = st.executeQuery()) {
                return rs.next() ? rs.getString(1) : null;
            }
        }
    }

    public record PlanVersion(int version, String attachmentId) {}

    /** The newest plan posted for a ticket, or null. */
    public static PlanVersion latestPlanVersion(Connection conn, String ticketId) throws SQLException {
        try (PreparedStatement st = conn.prepareStatement("""
                SELECT version, attachment_id FROM plan_versions WHERE ticket_id = ?
                ORDER BY version DESC LIMIT 1""")) {
            st.setString(1, ticketId);
            try (ResultSet rs = st.executeQuery()) {
                return rs.next() ? new PlanVersion(rs.getInt(1), rs.getString(2)) : null;
            }
        }
    }

    /**
     * Record pass or fail on the latest plan version; returns its version, or null if there was nothing to record.
     *
     * <p>windowStart is when the ticket entered Ready for Development or Revising (from its status history). Each
     * review is recorded once, on the version that was in review: seeing the same window again (a duplicate webhook,
     * another event for the ticket, the poller, even after the revise run has posted the next version) records nothing. A version can be reviewed more than once: Fail Review with no comments leaves
     * the same version in review, and the next Pass Review or Fail Review, a new window, replaces the outcome.
     */
    public static Integer recordReview(Connection conn, String ticketId, String outcome, Instant windowStart) throws SQLException {
        try (PreparedStatement st = conn.prepareStatement("""
                UPDATE plan_versions SET review_outcome = ?, reviewed_at = now(), review_window_at = ?
                WHERE ticket_id = ? AND version = (
                    SELECT max(version) FROM plan_versions WHERE ticket_id = ?)
                  AND NOT EXISTS (SELECT 1 FROM plan_versions WHERE ticket_id = ? AND review_window_at = ?)
                RETURNING version""")) {
            st.setString(1, outcome);
            st.setObject(2, utc(windowStart));
            st.setString(3, ticketId);
            st.setString(4, ticketId);
            st.setString(5, ticketId);
            st.setObject(6, utc(windowStart));
            try (ResultSet rs = st.executeQuery()) {
                return rs.next() ? rs.getInt(1) : null;
            }
        }
    }

    public static Instant now() {
        return Instant.now();
    }

    private static OffsetDateTime utc(Instant value) {
        return value.atOffset(ZoneOffset.UTC);
    }

    private static void update(Connection conn, String sql, Object... params) throws SQLException {
        try (PreparedStatement st = conn.prepareStatement(sql)) {
            for (int i = 0; i < params.length; i++) st.setObject(i + 1, params[i]);
            st.executeUpdate();
        }
    }
}
