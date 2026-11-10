package com.example.qademo;

import com.example.qademo.agent.Run;
import com.example.qademo.db.Migrate;
import com.example.qademo.listener.Dispatch;
import com.example.qademo.tickets.Ticket;
import com.example.qademo.tickets.TicketSystem;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.io.UncheckedIOException;
import java.lang.reflect.Proxy;
import java.nio.file.NoSuchFileException;
import java.sql.Connection;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assumptions.assumeTrue;

/**
 * The claim against a real Postgres: exactly one winner, expiry, takeover.
 * The same cases as tests/integration/test_claims.py, for the Java runtime.
 *
 * <p>Uses its own database (coord_test_java) next to the demo's, so it never
 * touches demo data or the Python tests' database. Run by `make test` with the stack up.
 */
class CoordTest {
    static String testDbUrl;
    Connection conn;

    @BeforeAll
    static void createDatabase() throws SQLException {
        String base = System.getenv().getOrDefault("COORD_DB_URL", "");
        assumeTrue(!base.isEmpty(), "COORD_DB_URL not set");
        try (Connection c = Coord.connect(base, 3); Statement st = c.createStatement()) {
            try (ResultSet rs = st.executeQuery("SELECT 1 FROM pg_database WHERE datname = 'coord_test_java'")) {
                if (!rs.next()) st.execute("CREATE DATABASE coord_test_java");
            }
        } catch (SQLException err) {
            assumeTrue(false, "coordination database not reachable: " + err.getMessage());
        }
        testDbUrl = base.substring(0, base.lastIndexOf('/')) + "/coord_test_java";
        Migrate.migrate(testDbUrl);
    }

    @BeforeEach
    void truncate() throws SQLException {
        conn = Coord.connect(testDbUrl);
        execute("TRUNCATE claims, runs, failed_attempts, plan_versions, cutoff_alerts");
    }

    @AfterEach
    void close() throws SQLException {
        conn.close();
    }

    void execute(String sql) throws SQLException {
        try (Statement st = conn.createStatement()) {
            st.execute(sql);
        }
    }

    static final Duration FIFTEEN_MINUTES = Duration.ofMinutes(15);

    @Test
    void exactlyOneOfManyConcurrentClaimersWins() throws Exception {
        try (ExecutorService pool = Executors.newFixedThreadPool(20)) {
            List<Future<Boolean>> results = new ArrayList<>();
            for (int i = 0; i < 20; i++) {
                int n = i;
                results.add(pool.submit(() -> {
                    try (Connection c = Coord.connect(testDbUrl)) {
                        return Coord.claim(c, "T1", "QA-1", UUID.randomUUID(), "listener-" + (n % 2), FIFTEEN_MINUTES).won();
                    }
                }));
            }
            int won = 0;
            for (Future<Boolean> r : results) if (r.get()) won++;
            assertEquals(1, won);
        }
    }

    @Test
    void liveClaimBlocksOthers() throws SQLException {
        assertTrue(Coord.claim(conn, "T2", "QA-2", UUID.randomUUID(), "a", FIFTEEN_MINUTES).won());
        assertFalse(Coord.claim(conn, "T2", "QA-2", UUID.randomUUID(), "b", FIFTEEN_MINUTES).won());
    }

    @Test
    void releasedClaimCanBeReclaimedWithoutAFailure() throws SQLException {
        UUID first = UUID.randomUUID();
        Coord.claim(conn, "T3", "QA-3", first, "a", FIFTEEN_MINUTES);
        Coord.release(conn, "T3", first);
        Coord.ClaimResult result = Coord.claim(conn, "T3", "QA-3", UUID.randomUUID(), "b", FIFTEEN_MINUTES);
        assertTrue(result.won());
        assertNull(result.tookOverExpiredRun());
        assertEquals(0, Coord.failuresSince(conn, "T3", Coord.now().minus(Duration.ofHours(1))));
    }

    @Test
    void expiredClaimIsTakenOverAndCountedAsAFailure() throws Exception {
        UUID stuck = UUID.randomUUID();
        Coord.claim(conn, "T4", "QA-4", stuck, "a", Duration.ofSeconds(1));
        Thread.sleep(1200);
        Coord.ClaimResult result = Coord.claim(conn, "T4", "QA-4", UUID.randomUUID(), "b", FIFTEEN_MINUTES);
        assertTrue(result.won());
        assertEquals(stuck, result.tookOverExpiredRun());
        assertEquals(1, Coord.failuresSince(conn, "T4", Coord.now().minus(Duration.ofHours(1))));
        assertFalse(Coord.holdsClaim(conn, "T4", stuck));
    }

    @Test
    void failuresOnlyCountInTheCurrentStatusWindow() throws Exception {
        Coord.recordFailure(conn, "T5", "QA-5", UUID.randomUUID(), "late_finish");
        Instant windowStart = Coord.now();
        Thread.sleep(50);
        Coord.recordFailure(conn, "T5", "QA-5", UUID.randomUUID(), "expired_claim");
        assertEquals(1, Coord.failuresSince(conn, "T5", windowStart));
    }

    @Test
    void planVersionsAndReview() throws SQLException {
        UUID run = UUID.randomUUID();
        Coord.claim(conn, "T6", "QA-6", run, "a", FIFTEEN_MINUTES);
        Coord.startRun(conn, run, "T6", "QA-6", "generate", "webhook", Coord.now(), "a");
        assertEquals(1, Coord.nextPlanVersion(conn, "T6"));
        Coord.recordPlanVersion(conn, "T6", "QA-6", 1, run, "10001", null);
        assertEquals(2, Coord.nextPlanVersion(conn, "T6"));
        assertEquals(new Coord.PlanVersion(1, "10001"), Coord.latestPlanVersion(conn, "T6"));
        // Fail Review with no comments leaves v1 in review; the next review (a new window) replaces the outcome.
        Instant t0 = Coord.now();
        assertEquals(1, Coord.recordReview(conn, "T6", "fail", t0));
        assertNull(Coord.recordReview(conn, "T6", "fail", t0));   // the same review seen again: recorded once
        assertEquals(1, Coord.recordReview(conn, "T6", "pass", t0.plusSeconds(300)));
        Coord.recordPlanVersion(conn, "T6", "QA-6", 2, run, "10002", "req_1");
        // A late delivery of v1's Pass Review window, after v2 exists, must not touch v2.
        assertNull(Coord.recordReview(conn, "T6", "pass", t0.plusSeconds(300)));
        assertEquals(2, Coord.recordReview(conn, "T6", "fail", t0.plusSeconds(540)));
        List<String> outcomes = new ArrayList<>();
        try (Statement st = conn.createStatement();
             ResultSet rs = st.executeQuery("SELECT version, review_outcome FROM plan_versions WHERE ticket_id = 'T6' ORDER BY version")) {
            while (rs.next()) outcomes.add(rs.getInt(1) + ":" + rs.getString(2));
        }
        assertEquals(List.of("1:pass", "2:fail"), outcomes);
        assertEquals("req_1", Coord.planVersionTrace(conn, "T6", 2));
        assertNull(Coord.recordReview(conn, "T-none", "pass", t0));
    }

    @Test
    void oneFailurePerRunAndLateFinishWins() throws SQLException {
        UUID run = UUID.randomUUID();
        Instant start = Coord.now();
        Coord.recordFailure(conn, "T7", "QA-7", run, "expired_claim");   // the server taking over
        Coord.recordFailure(conn, "T7", "QA-7", run, "late_finish");     // the slow run itself, later
        Coord.recordFailure(conn, "T7", "QA-7", run, "expired_claim");   // a duplicate takeover record
        assertEquals(1, Coord.failuresSince(conn, "T7", start.minusSeconds(1)));
        try (Statement st = conn.createStatement();
             ResultSet rs = st.executeQuery("SELECT kind FROM failed_attempts WHERE run_id = '" + run + "'")) {
            rs.next();
            assertEquals("late_finish", rs.getString(1));
        }
    }

    @Test
    void claimState() throws SQLException {
        assertEquals("none", Coord.claimState(conn, "T8"));
        UUID run = UUID.randomUUID();
        Coord.claim(conn, "T8", "QA-8", run, "a", FIFTEEN_MINUTES);
        assertEquals("live", Coord.claimState(conn, "T8"));
        execute("UPDATE claims SET expires_at = now() - interval '1 second' WHERE ticket_id = 'T8'");
        assertEquals("expired", Coord.claimState(conn, "T8"));
        Coord.release(conn, "T8", run);
        assertEquals("none", Coord.claimState(conn, "T8"));
    }

    @Test
    void cutoffAlertSentOncePerWindow() throws SQLException {
        Instant window = Coord.now();
        assertTrue(Coord.recordCutoffAlert(conn, "T9", "QA-9", window));
        assertFalse(Coord.recordCutoffAlert(conn, "T9", "QA-9", window));
        assertTrue(Coord.recordCutoffAlert(conn, "T9", "QA-9", window.plus(Duration.ofMinutes(5))));
    }

    /**
     * A run that dies with an Error, not an Exception, is still logged and recorded, and keeps its claim.
     * Found Nov 10, 2026: a class that couldn't load the shared prompts killed the run thread with nothing
     * logged and no outcome recorded, and the ticket sat in Generating until the claim expired.
     */
    @Test
    void runThatDiesWithAnErrorIsRecordedAndKeepsItsClaim() throws SQLException {
        UUID run = UUID.randomUUID();
        Coord.claim(conn, "T10", "QA-10", run, "a", FIFTEEN_MINUTES);
        Coord.startRun(conn, run, "T10", "QA-10", "generate", "webhook", Coord.now(), "a");
        TicketSystem tickets = (TicketSystem) Proxy.newProxyInstance(TicketSystem.class.getClassLoader(),
                new Class<?>[] {TicketSystem.class}, (proxy, method, args) -> {
                    throw new ExceptionInInitializerError(new UncheckedIOException(
                            new NoSuchFileException("/srv/shared/agent/agent.json")));
                });
        Dispatch.Context ctx = new Dispatch.Context(Config.load(Map.of("COORD_DB_URL", testDbUrl)), null, null, tickets);
        Ticket ticket = new Ticket("T10", "QA-10", "A story", "", "Generating");

        assertEquals("error", Run.runAgent(ctx, ticket, run));
        try (Statement st = conn.createStatement();
             ResultSet rs = st.executeQuery("SELECT outcome, finished_at IS NOT NULL FROM runs WHERE run_id = '" + run + "'")) {
            rs.next();
            assertEquals("error", rs.getString(1));
            assertTrue(rs.getBoolean(2));
        }
        // The claim stays, so its expiry records the failure, as for any crash.
        assertTrue(Coord.holdsClaim(conn, "T10", run));
    }
}
