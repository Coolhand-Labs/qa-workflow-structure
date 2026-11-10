"""Apply the coordination database's SQL migrations in order.

Every listener copy runs this on startup. A Postgres advisory lock makes
the copies take turns, so each migration is applied exactly once.
"""

import logging
import pathlib

import psycopg

MIGRATIONS = pathlib.Path(__file__).resolve().parents[2] / "shared" / "db" / "migrations"   # shared with azuredevops-java/
MIGRATION_LOCK = 7_100_001  # arbitrary, fixed advisory lock key

log = logging.getLogger(__name__)


def migrate(conninfo):
    with psycopg.connect(conninfo, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK,))
        try:
            conn.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
                                name text PRIMARY KEY,
                                applied_at timestamptz NOT NULL DEFAULT now())""")
            applied = {row[0] for row in conn.execute("SELECT name FROM schema_migrations")}
            for path in sorted(MIGRATIONS.glob("*.sql")):
                if path.name in applied:
                    continue
                with conn.transaction():
                    conn.execute(path.read_text())
                    conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
                log.info("applied migration %s", path.name)
            return sorted(applied | {p.name for p in MIGRATIONS.glob("*.sql")})
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (MIGRATION_LOCK,))
