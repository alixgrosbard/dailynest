"""Postgres twin of `briefing_state.py`.

Same authoritative source-owned state engine (`briefing_item_state`,
`briefing_schedule_changes`, `briefing_change_claims`), same rules, same
rejection reasons.

Since 2026-10-01 this module holds NO copy of that logic. It used to carry a
hand-translated body of every SQL-touching function, and it fell behind
(the self-contained source-backed amendment path, the amendment identity
origin in Remember state). A second copy of rules like these is a defect
waiting to be written, so now there is one: `briefing_state.py` runs
unchanged against a thin adapter that gives a psycopg2 connection the one
method the shared code uses, `conn.execute(sql, params)`, translating the
`?` placeholders to `%s` and returning dict rows (RealDictCursor rows
support `row['col']`, `row.keys()` and `dict(row)`, exactly what the shared
code reads from a `sqlite3.Row`). The SQL the shared module issues is the
portable subset (`ON CONFLICT ... DO UPDATE / DO NOTHING`, `COALESCE`,
plain selects), so no dialect branch is needed.

Every column this module writes or compares
(`applied_at`/`source_timestamp`/`accepted_at`/etc.) is TEXT on both
backends by design (see `migrations/sql/0044_parent_item_decisions.sql`
and `0045_briefing_schedule_changes.sql`) -- so, unlike most of
`database_pg.py`, there is no datetime-vs-text coercion to do for those
columns. `pending_events.created_at` is a real timestamp on Postgres and
is normalised by `_clock_value` in the shared code.

`ensure_briefing_state_schema` has no twin here on purpose: Postgres schema
comes from Alembic, not from a runtime `CREATE TABLE IF NOT EXISTS`.
"""

import psycopg2.extras

import briefing_state as _shared


class _PgConn:
    """Give a psycopg2 connection the sqlite3-style `execute` that
    `briefing_state` calls. Commit stays the caller's connection commit."""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, params=()):
        cur = self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(sql.replace('?', '%s'), tuple(params))
        return cur

    def commit(self):
        self._conn.commit()


def register_item_source(conn, user_id, kind, item_id, source):
    """Record the original source clock before later mail may revise a row."""
    return _shared.register_item_source(
        _PgConn(conn), user_id, kind, item_id, source)


def apply_state_updates(conn, user_id, updates, current_sources,
                        schedule_only=False):
    """Apply independently validated writer proposals to existing rows."""
    return _shared.apply_state_updates(
        _PgConn(conn), user_id, updates, current_sources,
        schedule_only=schedule_only)


def annotate_sms_candidates(conn, user_id, events, actions):
    """Attach accepted state so the existing pure SMS qualifier can filter."""
    return _shared.annotate_sms_candidates(
        _PgConn(conn), user_id, events, actions)


def build_remember_state(conn, user_id, keep_event=None):
    """Structured accepted state for the writer's Remember context."""
    return _shared.build_remember_state(
        _PgConn(conn), user_id, keep_event=keep_event)
