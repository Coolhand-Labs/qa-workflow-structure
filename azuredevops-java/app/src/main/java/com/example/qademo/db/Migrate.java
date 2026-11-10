package com.example.qademo.db;

import com.example.qademo.Coord;
import com.example.qademo.Log;
import com.example.qademo.Shared;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.List;
import java.util.Set;
import java.util.TreeSet;
import java.util.stream.Stream;

/**
 * Apply the coordination database's SQL migrations (shared/db/migrations/) in order.
 *
 * <p>Every listener copy runs this on startup, whichever runtime it is. A
 * Postgres advisory lock makes the copies take turns, so each migration is
 * applied exactly once; the schema_migrations table is the Python runtime's,
 * so switching runtimes never reapplies anything.
 */
public final class Migrate {
    public static final Path MIGRATIONS = Shared.SHARED_DIR.resolve("db/migrations");
    static final long MIGRATION_LOCK = 7_100_001;   // arbitrary, fixed advisory lock key
    private static final Log log = Log.get("app.db.migrate");

    private Migrate() {}

    public static List<String> migrate(String conninfo) throws SQLException {
        try (Connection conn = Coord.connect(conninfo, 10)) {
            execute(conn, "SELECT pg_advisory_lock(" + MIGRATION_LOCK + ")");
            try {
                execute(conn, """
                        CREATE TABLE IF NOT EXISTS schema_migrations (
                            name text PRIMARY KEY,
                            applied_at timestamptz NOT NULL DEFAULT now())""");
                Set<String> applied = new TreeSet<>();
                try (Statement st = conn.createStatement(); ResultSet rs = st.executeQuery("SELECT name FROM schema_migrations")) {
                    while (rs.next()) applied.add(rs.getString(1));
                }
                List<Path> files = migrationFiles();
                for (Path path : files) {
                    String name = path.getFileName().toString();
                    if (applied.contains(name)) continue;
                    conn.setAutoCommit(false);
                    try {
                        execute(conn, Shared.read(path));
                        try (PreparedStatement st = conn.prepareStatement("INSERT INTO schema_migrations (name) VALUES (?)")) {
                            st.setString(1, name);
                            st.executeUpdate();
                        }
                        conn.commit();
                    } catch (SQLException err) {
                        conn.rollback();
                        throw err;
                    } finally {
                        conn.setAutoCommit(true);
                    }
                    log.info("applied migration " + name);
                }
                files.forEach(p -> applied.add(p.getFileName().toString()));
                return List.copyOf(applied);
            } finally {
                execute(conn, "SELECT pg_advisory_unlock(" + MIGRATION_LOCK + ")");
            }
        }
    }

    private static List<Path> migrationFiles() {
        try (Stream<Path> files = Files.list(MIGRATIONS)) {
            return files.filter(p -> p.getFileName().toString().endsWith(".sql"))
                        .sorted((a, b) -> a.getFileName().toString().compareTo(b.getFileName().toString())).toList();
        } catch (IOException err) {
            throw new UncheckedIOException(err);
        }
    }

    private static void execute(Connection conn, String sql) throws SQLException {
        try (Statement st = conn.createStatement()) {
            st.execute(sql);
        }
    }
}
