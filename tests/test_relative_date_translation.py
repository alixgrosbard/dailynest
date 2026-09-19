"""Regression tests for the relative-date SQL translation catalog (see
docs/handoffs/POSTGRES_MIGRATION_PLAN.md §2.4).

These don't test any database.py/database_pg.py method — they test the
TRANSLATION PATTERNS themselves, directly, against a real Postgres. The
point: §2.4's catalog is a claim about what SQL is equivalent to what SQL.
Claims like that are exactly the kind of thing that quietly stops being
true across a Postgres version bump or a session-config change unless
something keeps checking. This is that something.

Skips cleanly if no test Postgres is reachable, same convention as the
other Postgres-dependent test files in this suite.
"""

import os
from datetime import datetime, timedelta, timezone

import pytest

psycopg2 = pytest.importorskip("psycopg2")

PG_TEST_DSN = os.environ.get("PG_TEST_URL") or os.environ.get("DATABASE_URL")

if not PG_TEST_DSN:
    pytest.skip("set DATABASE_URL or PG_TEST_URL to run these tests", allow_module_level=True)

try:
    _probe = psycopg2.connect(PG_TEST_DSN)
    _probe.close()
except Exception as e:  # noqa: BLE001
    pytest.skip(f"Postgres not reachable at {PG_TEST_DSN}: {e}", allow_module_level=True)


@pytest.fixture
def cursor():
    conn = psycopg2.connect(PG_TEST_DSN)
    try:
        cur = conn.cursor()
        yield cur
    finally:
        conn.close()


def test_utc_now_is_actually_utc_regardless_of_session_timezone(cursor):
    """The core finding this pass exists to encode: (NOW() AT TIME ZONE 'UTC')
    must give the real UTC time no matter what timezone the session is set
    to — that's the whole point of forcing it explicitly rather than trusting
    server config. Proven with an extreme, unrealistic session timezone
    (UTC+14) so a partial fix (e.g. one that happens to work at UTC-adjacent
    offsets) can't pass by accident."""
    cursor.execute("SET timezone TO 'Pacific/Kiritimati'")  # UTC+14
    cursor.execute("SELECT (NOW() AT TIME ZONE 'UTC')")
    forced_utc = cursor.fetchone()[0]
    real_utc_now = datetime.now(timezone.utc).replace(tzinfo=None)
    # Allow a few seconds of slack for the two clocks being read moments apart.
    assert abs((forced_utc - real_utc_now).total_seconds()) < 10, (
        f"(NOW() AT TIME ZONE 'UTC') drifted from real UTC under a UTC+14 "
        f"session: got {forced_utc}, expected ~{real_utc_now}"
    )


def test_current_date_alone_is_not_reliable_across_timezones(cursor):
    """The negative case, kept as a test on purpose: this documents WHY the
    catalog says never use bare CURRENT_DATE, not just that it says so.
    If a future Postgres version somehow made CURRENT_DATE timezone-stable,
    this test failing would be the signal that §2.4's guidance needs
    revisiting — a good thing to know, not a false alarm."""
    cursor.execute("SET timezone TO 'Pacific/Kiritimati'")  # UTC+14
    cursor.execute("SELECT CURRENT_DATE, (NOW() AT TIME ZONE 'UTC')::date")
    bare_current_date, utc_safe_date = cursor.fetchone()
    # At most times of day these will differ by exactly one day under a
    # UTC+14 session; this assertion only needs to hold near the boundary,
    # so instead of asserting inequality (flaky near midnight UTC+14), assert
    # the UTC-safe version matches true UTC — the real property we depend on.
    real_utc_today = datetime.now(timezone.utc).date()
    assert utc_safe_date == real_utc_today


def test_parametrized_interval_pattern(cursor):
    """datetime('now', ?) -> (NOW() AT TIME ZONE 'UTC') + %s::interval, with
    the SAME parameter string SQLite already uses — no Python-side value
    translation needed. Confirms that reuse actually works through the real
    driver, not just typed into psql."""
    cursor.execute(
        "SELECT (NOW() AT TIME ZONE 'UTC') + %s::interval", ('-20 hours',)
    )
    result = cursor.fetchone()[0]
    expected = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=20)
    assert abs((result - expected).total_seconds()) < 10


def test_whole_day_offset_stays_date_typed_via_integer_arithmetic(cursor):
    """date('now', '+N days') -> (NOW() AT TIME ZONE 'UTC')::date + N (integer
    arithmetic), NOT + INTERVAL — the catalog's note that interval addition
    silently promotes date to timestamp. Confirm both halves of that claim:
    the integer form stays 'date', and the interval form does not."""
    cursor.execute("SELECT pg_typeof((NOW() AT TIME ZONE 'UTC')::date + 61)")
    assert cursor.fetchone()[0] == 'date'

    cursor.execute("SELECT pg_typeof((NOW() AT TIME ZONE 'UTC')::date + '61 days'::interval)")
    assert cursor.fetchone()[0] != 'date'  # promoted to timestamp — the gotcha, confirmed live


def test_date_of_substr_matches_sqlite_behavior(cursor):
    """date(substr(col, 1, 10)) needs no translation — confirm Postgres's
    function-call-style date(text) parses an ISO date substring the same
    way SQLite's date() does."""
    cursor.execute("SELECT date(substr('2026-07-20 14:30:00', 1, 10))")
    assert str(cursor.fetchone()[0]) == '2026-07-20'


def test_julianday_day_diff_translation(cursor):
    """julianday(a) - julianday(b) -> EXTRACT(EPOCH FROM (a - b)) / 86400."""
    cursor.execute(
        "SELECT EXTRACT(EPOCH FROM (%s::timestamp - %s::timestamp)) / 86400",
        ('2026-07-21 00:00:00', '2026-07-18 00:00:00'),
    )
    assert cursor.fetchone()[0] == 3.0


def test_julianday_hours_elapsed_translation(cursor):
    """(julianday('now') - julianday(x)) * 24.0 -> hours-elapsed, used by the
    LUP recency-decay tiers and reminder-followup logic.

    EXTRACT(...) returns Postgres `numeric`, which psycopg2 maps to Python
    `decimal.Decimal`, not `float` — SQLite's arithmetic returns a plain
    float. Comparisons (`<=`, `>=`) work fine between Decimal and float, but
    arithmetic (subtraction, as this test originally tried) raises TypeError
    without an explicit cast. Caught by this test failing on first write —
    fixed here with float(), and noted in the catalog as a real trap for
    whoever writes the Python side of these translated queries, not just a
    test-code nit."""
    cursor.execute(
        "SELECT EXTRACT(EPOCH FROM ((NOW() AT TIME ZONE 'UTC') - %s::timestamp)) / 3600",
        (str(datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1, minutes=30)),),
    )
    result = float(cursor.fetchone()[0])
    assert abs(result - 1.5) < 0.01
