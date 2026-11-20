"""The claim against a real Postgres: exactly one winner, expiry, takeover.

Uses its own database (coord_test) next to the demo's, so it never touches
demo data. Run by `make test` with the stack up.
"""

import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import psycopg
import pytest

from app import coord
from app.db.migrate import migrate

BASE_URL = os.environ.get("COORD_DB_URL", "")


@pytest.fixture(scope="module")
def test_db_url():
    try:
        with psycopg.connect(BASE_URL, autocommit=True, connect_timeout=3) as conn:
            if not conn.execute("SELECT 1 FROM pg_database WHERE datname = 'coord_test'").fetchone():
                conn.execute("CREATE DATABASE coord_test")
    except psycopg.Error as err:
        pytest.skip(f"coordination database not reachable: {err}")
    url = BASE_URL.rsplit("/", 1)[0] + "/coord_test"
    migrate(url)
    return url


@pytest.fixture
def conn(test_db_url):
    with coord.connect(test_db_url) as c:
        c.execute("TRUNCATE claims, runs, failed_attempts, plan_versions, cutoff_alerts")
        yield c


def test_exactly_one_of_many_concurrent_claimers_wins(test_db_url, conn):
    def attempt(i):
        with coord.connect(test_db_url) as c:
            return coord.claim(c, "T1", "QA-1", uuid.uuid4(), f"listener-{i % 2}", timedelta(minutes=15)).won

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(attempt, range(20)))
    assert results.count(True) == 1


def test_live_claim_blocks_others(conn):
    assert coord.claim(conn, "T2", "QA-2", uuid.uuid4(), "a", timedelta(minutes=15)).won
    assert not coord.claim(conn, "T2", "QA-2", uuid.uuid4(), "b", timedelta(minutes=15)).won


def test_released_claim_can_be_reclaimed_without_a_failure(conn):
    first = uuid.uuid4()
    coord.claim(conn, "T3", "QA-3", first, "a", timedelta(minutes=15))
    coord.release(conn, "T3", first)
    result = coord.claim(conn, "T3", "QA-3", uuid.uuid4(), "b", timedelta(minutes=15))
    assert result.won and result.took_over_expired_run is None
    assert coord.failures_since(conn, "T3", coord.now() - timedelta(hours=1)) == 0


def test_expired_claim_is_taken_over_and_counted_as_a_failure(conn):
    stuck = uuid.uuid4()
    coord.claim(conn, "T4", "QA-4", stuck, "a", timedelta(seconds=1))
    time.sleep(1.2)
    result = coord.claim(conn, "T4", "QA-4", uuid.uuid4(), "b", timedelta(minutes=15))
    assert result.won and result.took_over_expired_run == stuck
    assert coord.failures_since(conn, "T4", coord.now() - timedelta(hours=1)) == 1
    assert not coord.holds_claim(conn, "T4", stuck)


def test_failures_only_count_in_the_current_status_window(conn):
    coord.record_failure(conn, "T5", "QA-5", uuid.uuid4(), "late_finish")
    window_start = coord.now()
    time.sleep(0.05)
    coord.record_failure(conn, "T5", "QA-5", uuid.uuid4(), "expired_claim")
    assert coord.failures_since(conn, "T5", window_start) == 1


def test_plan_versions_and_review(conn):
    run = uuid.uuid4()
    coord.claim(conn, "T6", "QA-6", run, "a", timedelta(minutes=15))
    coord.start_run(conn, run, "T6", "QA-6", "generate", "webhook", coord.now(), "a")
    assert coord.next_plan_version(conn, "T6") == 1
    coord.record_plan_version(conn, "T6", "QA-6", 1, run, "10001")
    assert coord.next_plan_version(conn, "T6") == 2
    assert coord.latest_plan_version(conn, "T6") == (1, "10001")
    # Fail Review with no comments leaves v1 in review; the next review (a new window) replaces the outcome.
    t0 = coord.now()
    assert coord.record_review(conn, "T6", "fail", t0) == 1
    assert coord.record_review(conn, "T6", "fail", t0) is None      # the same review seen again: recorded once
    assert coord.record_review(conn, "T6", "pass", t0 + timedelta(minutes=5)) == 1
    coord.record_plan_version(conn, "T6", "QA-6", 2, run, "10002")
    # A late delivery of v1's Pass Review window, after v2 exists, must not touch v2.
    assert coord.record_review(conn, "T6", "pass", t0 + timedelta(minutes=5)) is None
    assert coord.record_review(conn, "T6", "fail", t0 + timedelta(minutes=9)) == 2
    outcomes = conn.execute("SELECT version, review_outcome FROM plan_versions WHERE ticket_id = 'T6' ORDER BY version").fetchall()
    assert outcomes == [(1, "pass"), (2, "fail")]
    assert coord.record_review(conn, "T-none", "pass", t0) is None


def test_one_failure_per_run_and_late_finish_wins(conn):
    run, start = uuid.uuid4(), coord.now()
    coord.record_failure(conn, "T7", "QA-7", run, "expired_claim")   # the server taking over
    coord.record_failure(conn, "T7", "QA-7", run, "late_finish")     # the slow run itself, later
    coord.record_failure(conn, "T7", "QA-7", run, "expired_claim")   # a duplicate takeover record
    assert coord.failures_since(conn, "T7", start - timedelta(seconds=1)) == 1
    assert conn.execute("SELECT kind FROM failed_attempts WHERE run_id = %s", (run,)).fetchone()[0] == "late_finish"


def test_claim_state(conn):
    assert coord.claim_state(conn, "T8") == "none"
    run = uuid.uuid4()
    coord.claim(conn, "T8", "QA-8", run, "a", timedelta(minutes=15))
    assert coord.claim_state(conn, "T8") == "live"
    conn.execute("UPDATE claims SET expires_at = now() - interval '1 second' WHERE ticket_id = 'T8'")
    assert coord.claim_state(conn, "T8") == "expired"
    coord.release(conn, "T8", run)
    assert coord.claim_state(conn, "T8") == "none"


def test_cutoff_alert_sent_once_per_window(conn):
    window = coord.now()
    assert coord.record_cutoff_alert(conn, "T9", "QA-9", window)
    assert not coord.record_cutoff_alert(conn, "T9", "QA-9", window)
    assert coord.record_cutoff_alert(conn, "T9", "QA-9", window + timedelta(minutes=5))
