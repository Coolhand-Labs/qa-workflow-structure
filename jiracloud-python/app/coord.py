"""Coordination database operations: claims, runs, failed attempts, plan versions.

The claim is the lock that keeps two runs from working the same ticket, on
any number of listener copies. It is one conditional statement, so
Postgres guarantees exactly one winner. See "Atomic claim" in the plan.
"""

import os
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import psycopg
from psycopg.conninfo import make_conninfo

# In Azure the database takes Microsoft Entra sign-ins only, so there is no
# password: the agent's managed identity (AKS workload identity) gets a token
# for Azure Database for PostgreSQL and uses it as the password. Tokens last
# about an hour; azure-identity caches and renews them, so each new connection
# asks for one. Locally (tests) COORD_DB_URL carries an ordinary password.
ENTRA_SCOPE = "https://ossrdbms-aad.database.windows.net/.default"
_credential = None
_credential_lock = threading.Lock()


def _entra_token() -> str:
    global _credential
    with _credential_lock:
        if _credential is None:
            from azure.identity import DefaultAzureCredential
            _credential = DefaultAzureCredential()
    return _credential.get_token(ENTRA_SCOPE).token


def conninfo(url: str) -> str:
    """COORD_DB_URL, plus a fresh Entra token as the password when COORD_DB_AUTH=entra."""
    if os.environ.get("COORD_DB_AUTH") == "entra":
        return make_conninfo(url, password=_entra_token())
    return url


def connect(url: str) -> psycopg.Connection:
    return psycopg.connect(conninfo(url), autocommit=True, connect_timeout=5)


@dataclass(frozen=True)
class ClaimResult:
    won: bool
    took_over_expired_run: uuid.UUID | None = None  # a run that crashed or hung and never released


CLAIM_SQL = """
WITH previous AS (
    SELECT run_id, released_at FROM claims WHERE ticket_id = %(ticket_id)s
),
claimed AS (
    INSERT INTO claims (ticket_id, ticket_key, run_id, claimed_by, claimed_at, expires_at)
    VALUES (%(ticket_id)s, %(ticket_key)s, %(run_id)s, %(instance)s, now(), now() + %(expiry)s)
    ON CONFLICT (ticket_id) DO UPDATE
        SET ticket_key = EXCLUDED.ticket_key, run_id = EXCLUDED.run_id, claimed_by = EXCLUDED.claimed_by,
            claimed_at = EXCLUDED.claimed_at, expires_at = EXCLUDED.expires_at, released_at = NULL
        WHERE claims.released_at IS NOT NULL OR claims.expires_at < now()
    RETURNING run_id
)
SELECT (SELECT run_id FROM claimed), (SELECT run_id FROM previous), (SELECT released_at FROM previous)
"""


def claim(conn, ticket_id: str, ticket_key: str, run_id: uuid.UUID, instance: str, expiry: timedelta) -> ClaimResult:
    """Claim a ticket if nobody holds a live claim on it.

    Takes over a claim that was released or has expired. Taking over an
    expired, unreleased claim records an expired-claim failure for the run
    that held it.
    """
    won, previous_run, previous_released = conn.execute(CLAIM_SQL, {
        "ticket_id": ticket_id, "ticket_key": ticket_key, "run_id": run_id,
        "instance": instance, "expiry": expiry,
    }).fetchone()
    if won is None:
        return ClaimResult(won=False)
    if previous_run is not None and previous_released is None:
        record_failure(conn, ticket_id, ticket_key, previous_run, "expired_claim")
        conn.execute("UPDATE runs SET outcome = 'expired' WHERE run_id = %s AND finished_at IS NULL", (previous_run,))
        return ClaimResult(won=True, took_over_expired_run=previous_run)
    return ClaimResult(won=True)


def holds_claim(conn, ticket_id: str, run_id: uuid.UUID) -> bool:
    """True while this run still owns the ticket. Checked before every write to Jira."""
    row = conn.execute("SELECT 1 FROM claims WHERE ticket_id = %s AND run_id = %s AND released_at IS NULL",
                       (ticket_id, run_id)).fetchone()
    return row is not None


def claim_state(conn, ticket_id: str) -> str:
    """'live', 'expired' (never released, past expiry: the run crashed or hung), or 'none' (released or never claimed)."""
    row = conn.execute("""SELECT CASE WHEN released_at IS NOT NULL THEN 'none'
                                      WHEN expires_at < now() THEN 'expired' ELSE 'live' END
                          FROM claims WHERE ticket_id = %s""", (ticket_id,)).fetchone()
    return row[0] if row else "none"


def record_cutoff_alert(conn, ticket_id, ticket_key, window_start) -> bool:
    """True the first time a ticket is reported as cut off in this status window."""
    row = conn.execute("""INSERT INTO cutoff_alerts (ticket_id, ticket_key, window_start) VALUES (%s, %s, %s)
                          ON CONFLICT DO NOTHING RETURNING 1""", (ticket_id, ticket_key, window_start)).fetchone()
    return row is not None


def release(conn, ticket_id: str, run_id: uuid.UUID) -> None:
    conn.execute("UPDATE claims SET released_at = now() WHERE ticket_id = %s AND run_id = %s AND released_at IS NULL",
                 (ticket_id, run_id))


def start_run(conn, run_id, ticket_id, ticket_key, mode, trigger, status_entered_at, instance) -> None:
    conn.execute("""INSERT INTO runs (run_id, ticket_id, ticket_key, mode, trigger, status_entered_at, claimed_by, claimed_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, now())""",
                 (run_id, ticket_id, ticket_key, mode, trigger, status_entered_at, instance))


def finish_run(conn, run_id, outcome: str) -> None:
    conn.execute("UPDATE runs SET finished_at = now(), outcome = %s WHERE run_id = %s", (outcome, run_id))


def record_failure(conn, ticket_id, ticket_key, run_id, kind: str) -> None:
    """One failed attempt per run: a late finish replaces the expired claim recorded for the same run."""
    conn.execute("""INSERT INTO failed_attempts (ticket_id, ticket_key, run_id, kind) VALUES (%s, %s, %s, %s)
                    ON CONFLICT (run_id) DO UPDATE SET kind = EXCLUDED.kind WHERE EXCLUDED.kind = 'late_finish'""",
                 (ticket_id, ticket_key, run_id, kind))


def failures_since(conn, ticket_id: str, since: datetime) -> int:
    """Failed attempts in the current status window (since the ticket entered its status)."""
    return conn.execute("SELECT count(*) FROM failed_attempts WHERE ticket_id = %s AND occurred_at >= %s",
                        (ticket_id, since)).fetchone()[0]


def next_plan_version(conn, ticket_id: str) -> int:
    return conn.execute("SELECT coalesce(max(version), 0) + 1 FROM plan_versions WHERE ticket_id = %s",
                        (ticket_id,)).fetchone()[0]


def record_plan_version(conn, ticket_id, ticket_key, version, run_id, attachment_id, request_id=None) -> None:
    """request_id: the Anthropic request ID of the call that wrote the plan, which Coolhand matches feedback on."""
    conn.execute("""INSERT INTO plan_versions (ticket_id, ticket_key, version, run_id, attachment_id, coolhand_trace_id)
                    VALUES (%s, %s, %s, %s, %s, %s)""", (ticket_id, ticket_key, version, run_id, attachment_id, request_id))


def plan_version_trace(conn, ticket_id: str, version: int) -> str | None:
    row = conn.execute("SELECT coolhand_trace_id FROM plan_versions WHERE ticket_id = %s AND version = %s",
                       (ticket_id, version)).fetchone()
    return row[0] if row else None


def latest_plan_version(conn, ticket_id: str) -> tuple[int, str] | None:
    """(version, attachment_id) of the newest plan posted for a ticket, or None."""
    return conn.execute("""SELECT version, attachment_id FROM plan_versions WHERE ticket_id = %s
                           ORDER BY version DESC LIMIT 1""", (ticket_id,)).fetchone()


def record_review(conn, ticket_id: str, outcome: str, window_start: datetime) -> int | None:
    """Record pass or fail on the latest plan version; returns its version, or None if there was nothing to record.

    window_start is when the ticket entered Ready for Development or Revising
    (from its status history). Each review is recorded once, on the version
    that was in review: seeing the same window again (a duplicate webhook,
    another event for the ticket, the poller, even after the revise run has
    posted the next version) records nothing. A version can be reviewed more than once: Fail
    Review with no comments leaves the same version in review, and the next
    Pass Review or Fail Review, a new window, replaces the outcome.
    """
    row = conn.execute("""UPDATE plan_versions SET review_outcome = %s, reviewed_at = now(), review_window_at = %s
                          WHERE ticket_id = %s AND version = (
                              SELECT max(version) FROM plan_versions WHERE ticket_id = %s)
                            AND NOT EXISTS (SELECT 1 FROM plan_versions
                                            WHERE ticket_id = %s AND review_window_at = %s)
                          RETURNING version""", (outcome, window_start, ticket_id, ticket_id, ticket_id, window_start)).fetchone()
    return row[0] if row else None


def now() -> datetime:
    return datetime.now(timezone.utc)
