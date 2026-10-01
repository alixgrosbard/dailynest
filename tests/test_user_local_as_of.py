"""Parent-local anchor day for the two durable read-filters (USER_LOCAL_AS_OF).

THE DEFECT. `Database.get_week_ahead_events` and `Database.get_open_action_items`
anchor their date windows on SQLite's `date('now')`, which on Render is the
SERVER's UTC day. UTC is never BEHIND a US timezone, so between the UTC rollover
in a parent's zone (20:00 ET in August, 19:00 ET once EST starts 2026-11-01) and
her local midnight, `date('now')` is already TOMORROW and every event/to-do dated
TODAY is filtered out in SQL. That happens BEFORE the renderer, so the renderer's
correct per-user bucketing cannot rescue it, and it produces no Hidden-footer
entry because the row is never selected. Silent loss, one-directional: the skew
can only drop, never add.

WHY THESE TESTS EXIST AT ALL. The boundary used to be observable only by running
the pipeline between 20:00 ET and local midnight — i.e. untestable in practice.
The `as_of` parameter plus `_user_local_as_of(tz, now=...)` make the skew
injectable, so the November scenario is a deterministic assertion instead of a
stakeout.

WHAT IS PINNED HERE:
  1. `as_of=None` (every existing call site) selects EXACTLY the same rows as the
     pre-change SQL, which is frozen verbatim in this file.
  2. An `as_of` one day behind the server date INCLUDES an item dated that local
     day, which the server date drops.
  3. The 2026-11-01 DST scenario: 19:00 ET with the server already on the next
     UTC date.
  4. Flag OFF at the call sites -> `as_of=None` -> byte-identical.
  5. `as_of` is a BOUND parameter and a malformed value fails OPEN (falls back to
     the server day) instead of NULLing the comparison and dropping everything.
"""
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

import main
import time_utils


UTC = timezone.utc


def _d(n):
    return (date.today() + timedelta(days=n)).isoformat()


def _mk_user(db, email='as-of@x.com'):
    return db.create_user(email, 'g-' + uuid.uuid4().hex[:8], 'As Of')


# --------------------------------------------------------------------------
# 1. as_of=None is byte-identical to the pre-change SQL
# --------------------------------------------------------------------------

# Frozen verbatim from database.py BEFORE the as_of parameter existed.
_LEGACY_EVENTS_SQL = """SELECT event_id FROM pending_events
   WHERE user_id = ?
   AND (start_time >= date('now') OR end_time >= date('now'))
   AND start_time < date('now', '+61 days')
   AND dismissed_at IS NULL
   AND hidden_at IS NULL
   ORDER BY start_time ASC"""

_LEGACY_ACTIONS_SQL = """SELECT item_id FROM action_items
   WHERE user_id = ?
     AND (done IS NULL OR done = 0)
     AND dismissed_at IS NULL
     AND hidden_at IS NULL
     AND (
       (deadline IS NOT NULL AND deadline != ''
        AND date(substr(deadline, 1, 10)) IS NOT NULL
        AND date(substr(deadline, 1, 10)) >= date('now', ?)
        AND date(substr(deadline, 1, 10)) <= date('now', ?))
       OR
       ((deadline IS NULL OR deadline = ''
         OR date(substr(deadline, 1, 10)) IS NULL)
        AND date(substr(created_at, 1, 10)) >= date('now', ?))
     )
   ORDER BY
     CASE WHEN deadline IS NOT NULL
               AND date(substr(deadline, 1, 10)) IS NOT NULL
          THEN 0 ELSE 1 END ASC,
     date(substr(deadline, 1, 10)) ASC,
     created_at DESC"""


def _legacy_ids(db, sql, params):
    import sqlite3
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(sql, params)
        return [r[0] for r in cur.fetchall()]


def _seed_events(db, uid):
    ids = {}
    for label, start in (
        ('yesterday', _d(-1)),
        ('today', _d(0)),
        ('tomorrow', _d(1)),
        ('in_30', _d(30)),
        ('beyond_horizon', _d(400)),
    ):
        eid = str(uuid.uuid4())
        db.add_pending_event(event_id=eid, title=f'Event {label}',
                             start_time=start, user_id=uid,
                             source_email_id='e-' + label)
        ids[label] = eid
    return ids


def _seed_actions(db, uid):
    ids = {}
    for label, deadline in (
        ('yesterday', _d(-1)),
        ('today', _d(0)),
        ('tomorrow', _d(1)),
        ('in_30', _d(30)),
        ('beyond_horizon', _d(400)),
    ):
        iid = str(uuid.uuid4())
        db.add_action_item(item_id=iid, task=f'Task {label}', user_id=uid,
                           deadline=deadline, source_email_id='a-' + label)
        ids[label] = iid
    return ids


@pytest.mark.sqlite_only("runs the legacy SQLite date('now', ..) SQL as the oracle for the new query")
def test_events_default_as_of_matches_legacy_sql(temp_db):
    uid = _mk_user(temp_db)
    _seed_events(temp_db, uid)
    new = [e['event_id'] for e in temp_db.get_week_ahead_events(uid)]
    legacy = _legacy_ids(temp_db, _LEGACY_EVENTS_SQL, (uid,))
    assert new == legacy
    # And it is a real window, not an accidental empty-vs-empty match.
    assert new


def test_events_explicit_none_is_the_same_as_omitting_it(temp_db):
    uid = _mk_user(temp_db)
    _seed_events(temp_db, uid)
    assert ([e['event_id'] for e in temp_db.get_week_ahead_events(uid)]
            == [e['event_id'] for e in temp_db.get_week_ahead_events(uid, as_of=None)])


@pytest.mark.sqlite_only("runs the legacy SQLite date('now', ..) SQL as the oracle for the new query")
def test_actions_default_as_of_matches_legacy_sql(temp_db):
    uid = _mk_user(temp_db)
    _seed_actions(temp_db, uid)
    new = [a['item_id'] for a in temp_db.get_open_action_items(uid)]
    legacy = _legacy_ids(temp_db, _LEGACY_ACTIONS_SQL,
                         (uid, '-0 days', '+61 days', '-30 days'))
    assert new == legacy
    assert new


def test_actions_explicit_none_is_the_same_as_omitting_it(temp_db):
    uid = _mk_user(temp_db)
    _seed_actions(temp_db, uid)
    assert ([a['item_id'] for a in temp_db.get_open_action_items(uid)]
            == [a['item_id'] for a in temp_db.get_open_action_items(uid, as_of=None)])


# --------------------------------------------------------------------------
# 2. as_of one day behind the server date rescues the parent's TODAY
# --------------------------------------------------------------------------

def test_event_dated_the_parents_today_is_dropped_by_the_server_day(temp_db):
    """The live defect, stated as data: server day = parent day + 1."""
    uid = _mk_user(temp_db)
    ids = _seed_events(temp_db, uid)
    server = [e['event_id'] for e in temp_db.get_week_ahead_events(uid)]
    assert ids['yesterday'] not in server  # <- the parent's TODAY, silently gone


def test_event_dated_the_parents_today_survives_with_as_of(temp_db):
    uid = _mk_user(temp_db)
    ids = _seed_events(temp_db, uid)
    local = [e['event_id'] for e in temp_db.get_week_ahead_events(uid, as_of=_d(-1))]
    assert ids['yesterday'] in local
    # Nothing else changes shape: the later rows are all still there.
    for label in ('today', 'tomorrow', 'in_30'):
        assert ids[label] in local
    assert ids['beyond_horizon'] not in local


def test_todo_due_the_parents_today_is_dropped_by_the_server_day(temp_db):
    """get_open_action_items runs overdue_grace_days=0 by founder rule, so
    nothing absorbs a one-day skew: a to-do due TODAY reads as overdue."""
    uid = _mk_user(temp_db)
    ids = _seed_actions(temp_db, uid)
    server = [a['item_id'] for a in temp_db.get_open_action_items(uid)]
    assert ids['yesterday'] not in server


def test_todo_due_the_parents_today_survives_with_as_of(temp_db):
    uid = _mk_user(temp_db)
    ids = _seed_actions(temp_db, uid)
    local = [a['item_id'] for a in temp_db.get_open_action_items(uid, as_of=_d(-1))]
    assert ids['yesterday'] in local
    for label in ('today', 'tomorrow', 'in_30'):
        assert ids[label] in local


def test_as_of_only_adds_never_removes_within_the_window(temp_db):
    """The skew is one-directional, and so is the fix: an anchor one day
    earlier is a strict superset of the server-day result."""
    uid = _mk_user(temp_db)
    _seed_events(temp_db, uid)
    server = set(e['event_id'] for e in temp_db.get_week_ahead_events(uid))
    local = set(e['event_id'] for e in temp_db.get_week_ahead_events(uid, as_of=_d(-1)))
    assert server <= local


# --------------------------------------------------------------------------
# 3. The 2026-11-01 DST scenario, deterministically
# --------------------------------------------------------------------------

# 19:00 America/New_York on 2026-11-01 (EST, UTC-5) == 00:00 UTC on 2026-11-02.
DST_SEND_UTC = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)


def test_dst_shift_puts_the_7pm_et_cohort_past_the_utc_rollover():
    """Today (EDT, UTC-4) a 7 PM ET send is 23:00 UTC — same day, safe. From
    2026-11-01 (EST, UTC-5) the identical send is 00:00 UTC the NEXT day, and
    the whole 7 PM ET cohort crosses the line with no deploy."""
    aug = datetime(2026, 8, 2, 23, 0, tzinfo=UTC)   # 19:00 EDT
    assert time_utils.today_iso('America/New_York', now=aug) == '2026-08-02'
    assert aug.date().isoformat() == '2026-08-02'   # server agrees: no skew

    assert time_utils.today_iso('America/New_York', now=DST_SEND_UTC) == '2026-11-01'
    assert DST_SEND_UTC.date().isoformat() == '2026-11-02'  # server is a day ahead


def test_dst_evening_send_keeps_todays_items(temp_db, monkeypatch):
    """Full shape of the November failure: an event and a to-do dated the
    parent's 2026-11-01, read with the server already on 2026-11-02."""
    uid = _mk_user(temp_db)
    eid, iid = str(uuid.uuid4()), str(uuid.uuid4())
    temp_db.add_pending_event(event_id=eid, title='Sunday soccer makeup',
                              start_time='2026-11-01', user_id=uid,
                              source_email_id='e-dst')
    temp_db.add_action_item(item_id=iid, task='Bring the costume tonight',
                            user_id=uid, deadline='2026-11-01',
                            source_email_id='a-dst')

    server_day = DST_SEND_UTC.date().isoformat()          # 2026-11-02
    monkeypatch.setenv('USER_LOCAL_AS_OF', '1')
    parent_day = main._user_local_as_of('America/New_York', now=DST_SEND_UTC)
    assert parent_day == '2026-11-01'

    dropped_ev = [e['event_id'] for e in temp_db.get_week_ahead_events(uid, as_of=server_day)]
    dropped_td = [a['item_id'] for a in temp_db.get_open_action_items(uid, as_of=server_day)]
    assert eid not in dropped_ev
    assert iid not in dropped_td

    kept_ev = [e['event_id'] for e in temp_db.get_week_ahead_events(uid, as_of=parent_day)]
    kept_td = [a['item_id'] for a in temp_db.get_open_action_items(uid, as_of=parent_day)]
    assert eid in kept_ev
    assert iid in kept_td


def test_west_coast_evening_send_is_the_same_class():
    """7 PM PT is 02:00 UTC the next day year-round — this is not an ET-only
    defect, it is every US zone once the send is late enough."""
    pt_send = datetime(2026, 8, 3, 2, 0, tzinfo=UTC)  # 19:00 PDT on Aug 2
    assert time_utils.today_iso('America/Los_Angeles', now=pt_send) == '2026-08-02'
    assert pt_send.date().isoformat() == '2026-08-03'


# --------------------------------------------------------------------------
# 4. Flag OFF at the call sites = byte-identical
# --------------------------------------------------------------------------

def test_flag_off_yields_no_as_of(monkeypatch):
    monkeypatch.delenv('USER_LOCAL_AS_OF', raising=False)
    assert main._user_local_as_of('America/New_York', now=DST_SEND_UTC) is None
    for off in ('', '0', 'false', 'no', 'off', 'maybe'):
        monkeypatch.setenv('USER_LOCAL_AS_OF', off)
        assert main._user_local_as_of('America/New_York', now=DST_SEND_UTC) is None


def test_flag_on_yields_the_parent_local_day(monkeypatch):
    for on in ('1', 'true', 'YES', 'On'):
        monkeypatch.setenv('USER_LOCAL_AS_OF', on)
        assert main._user_local_as_of('America/New_York',
                                      now=DST_SEND_UTC) == '2026-11-01'


def test_flag_is_read_at_call_time(monkeypatch):
    """A Render env flip must take effect on the next digest, no redeploy."""
    monkeypatch.delenv('USER_LOCAL_AS_OF', raising=False)
    assert main._user_local_as_of('America/New_York', now=DST_SEND_UTC) is None
    monkeypatch.setenv('USER_LOCAL_AS_OF', '1')
    assert main._user_local_as_of('America/New_York', now=DST_SEND_UTC) == '2026-11-01'
    monkeypatch.setenv('USER_LOCAL_AS_OF', '0')
    assert main._user_local_as_of('America/New_York', now=DST_SEND_UTC) is None


def test_flag_off_call_site_result_equals_default_getter(temp_db, monkeypatch):
    """End-to-end OFF check: what the call site passes (None) selects exactly
    what the parameterless getter selects."""
    monkeypatch.delenv('USER_LOCAL_AS_OF', raising=False)
    uid = _mk_user(temp_db)
    _seed_events(temp_db, uid)
    _seed_actions(temp_db, uid)
    as_of = main._user_local_as_of('America/Los_Angeles')
    assert as_of is None
    assert ([e['event_id'] for e in temp_db.get_week_ahead_events(uid, as_of=as_of)]
            == [e['event_id'] for e in temp_db.get_week_ahead_events(uid)])
    assert ([a['item_id'] for a in temp_db.get_open_action_items(uid, as_of=as_of)]
            == [a['item_id'] for a in temp_db.get_open_action_items(uid)])


def test_user_local_as_of_fails_open_on_a_broken_timezone(monkeypatch):
    """Never raise into the pipeline, and never invent a day: an unusable tz
    leaves the caller on the server-clock default."""
    monkeypatch.setenv('USER_LOCAL_AS_OF', '1')
    # time_utils falls back to the injected instant when the tz is unknown,
    # which is the legacy server-day behavior — not an exception, not a guess.
    assert main._user_local_as_of('Not/AZone', now=DST_SEND_UTC) == '2026-11-02'
    monkeypatch.setattr(main, 'today_iso',
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom')))
    assert main._user_local_as_of('America/New_York') is None


# --------------------------------------------------------------------------
# 5. as_of is bound, validated, and fails OPEN
# --------------------------------------------------------------------------

@pytest.mark.parametrize('bad', [
    '', '   ', 'TBD', '2026-08', 'garbage', 'now', '+1 day',
    '2026-13-01', '2026-02-31', 'yyyy-mm-dd', 0, [], {},
    # Far-future years overflow SQLite's date arithmetic: date('9999-11-01',
    # '+61 days') is NULL (past 9999-12-31), which NULLs the upper bound and
    # drops the ENTIRE result set — measured: as_of='9999-10-31' returns rows,
    # '9999-11-01' returns zero. SQLite-only (Postgres computes 10000-01-01
    # fine); normalize_as_of clamps the year on both backends for parity.
    '9999-11-01', '9999-12-31', '9001-01-01', '1899-12-31',
])
def test_malformed_as_of_falls_back_to_the_server_day(temp_db, bad):
    """A bad value must NOT become a NULL comparison — in SQL that would make
    every predicate NULL and drop the entire result set, i.e. turn a
    date-skew bug into a total blackout."""
    uid = _mk_user(temp_db)
    _seed_events(temp_db, uid)
    _seed_actions(temp_db, uid)
    assert ([e['event_id'] for e in temp_db.get_week_ahead_events(uid, as_of=bad)]
            == [e['event_id'] for e in temp_db.get_week_ahead_events(uid)])
    assert ([a['item_id'] for a in temp_db.get_open_action_items(uid, as_of=bad)]
            == [a['item_id'] for a in temp_db.get_open_action_items(uid)])


def test_normalize_as_of_accepts_the_shapes_callers_actually_produce():
    assert time_utils.normalize_as_of('2026-11-01') == '2026-11-01'
    assert time_utils.normalize_as_of('2026-11-01T19:00:00-04:00') == '2026-11-01'
    assert time_utils.normalize_as_of(date(2026, 11, 1)) == '2026-11-01'
    assert time_utils.normalize_as_of(datetime(2026, 11, 1, 19, 0)) == '2026-11-01'
    assert time_utils.normalize_as_of(None) is None
    # Year-clamp boundaries: inside passes, outside falls back (see the
    # far-future cases in the malformed parametrize above).
    assert time_utils.normalize_as_of('9000-12-31') == '9000-12-31'
    assert time_utils.normalize_as_of('1900-01-01') == '1900-01-01'
    assert time_utils.normalize_as_of('9001-01-01') is None


@pytest.mark.parametrize('hostile', [
    "2026-11-01'; DROP TABLE pending_events;--",
    "' OR 1=1 --",
    "2026-11-01') OR ('1'='1",
    "now'); DELETE FROM action_items WHERE ('1'='1",
])
def test_as_of_has_no_sql_injection_surface(temp_db, hostile):
    """as_of is a BOUND parameter, never interpolated. Even if validation were
    bypassed, nothing here can execute — and the tables must survive."""
    uid = _mk_user(temp_db)
    ids = _seed_events(temp_db, uid)
    aids = _seed_actions(temp_db, uid)
    temp_db.get_week_ahead_events(uid, as_of=hostile)
    temp_db.get_open_action_items(uid, as_of=hostile)
    # Both tables still hold every seeded row.
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute('SELECT count(*) FROM pending_events WHERE user_id = ?', (uid,))
        assert cur.fetchone()[0] == len(ids)
        cur.execute('SELECT count(*) FROM action_items WHERE user_id = ?', (uid,))
        assert cur.fetchone()[0] == len(aids)


def test_as_of_is_not_interpolated_into_the_sql_text():
    """Source-level guard: if someone later f-strings the anchor into the
    query, this fails before it can reach production."""
    import inspect
    import database
    for fn in (database.Database.get_week_ahead_events,
               database.Database.get_open_action_items):
        src = inspect.getsource(fn)
        assert '%s' % '{_as_of}' not in src
        assert 'f"""SELECT' not in src and "f'''SELECT" not in src
        assert 'COALESCE(?' in src


# --------------------------------------------------------------------------
# 6. The LAST-RESORT Today safety net is anchored too (review fix 1)
# --------------------------------------------------------------------------
# _v2_today_safety_net's contract: "a stored, ACTIVE, today-dated event or
# action must never be missing from Today." It compares against a PARENT-LOCAL
# today_str, but its durable reads used the getters' server-day default — so in
# the evening window the SQL lower bound was already tomorrow and the net
# force-added nothing (0/0/0), structurally blind in exactly the window the
# flag exists for. Reproduced and pinned against the REAL Database.

def _net_sender(db, uid):
    from digest_sender import DigestSender
    s = DigestSender.__new__(DigestSender)
    s.db = db
    s.user_id = uid
    return s


_NET_EMPTY = ([], [], [], [], [], [], [])


def _seed_parents_today(temp_db, uid):
    """One event + one to-do dated the PARENT's today = server day - 1."""
    eid, iid = str(uuid.uuid4()), str(uuid.uuid4())
    temp_db.add_pending_event(event_id=eid, title='Evening recital',
                              start_time=_d(-1), user_id=uid,
                              source_email_id='e-net')
    temp_db.add_action_item(item_id=iid, task='Bring the recital costume',
                            user_id=uid, deadline=_d(-1),
                            source_email_id='a-net')
    return eid, iid


def test_safety_net_blind_in_evening_window_with_flag_off(temp_db, monkeypatch):
    """The defect, pinned: flag OFF, server a day ahead -> net rescues nothing."""
    monkeypatch.delenv('USER_LOCAL_AS_OF', raising=False)
    uid = _mk_user(temp_db, 'net-off@x.com')
    _seed_parents_today(temp_db, uid)
    s = _net_sender(temp_db, uid)
    te, ta, added = s._v2_today_safety_net(_d(-1), [], [], _NET_EMPTY)
    assert added == 0 and te == [] and ta == []


def test_safety_net_rescues_in_evening_window_with_flag_on(temp_db, monkeypatch):
    monkeypatch.setenv('USER_LOCAL_AS_OF', '1')
    uid = _mk_user(temp_db, 'net-on@x.com')
    _seed_parents_today(temp_db, uid)
    s = _net_sender(temp_db, uid)
    te, ta, added = s._v2_today_safety_net(_d(-1), [], [], _NET_EMPTY)
    assert added == 2
    assert [e['title'] for e in te] == ['Evening recital']
    assert [a['task'] for a in ta] == ['Bring the recital costume']


def test_safety_net_flag_on_is_noop_outside_the_window(temp_db, monkeypatch):
    """When parent day == server day (most of the day), ON changes nothing:
    the anchor equals the default and the same rows come back."""
    monkeypatch.setenv('USER_LOCAL_AS_OF', '1')
    uid = _mk_user(temp_db, 'net-same@x.com')
    eid = str(uuid.uuid4())
    temp_db.add_pending_event(event_id=eid, title='Same-day event',
                              start_time=_d(0), user_id=uid,
                              source_email_id='e-same')
    s = _net_sender(temp_db, uid)
    te, _ta, added = s._v2_today_safety_net(_d(0), [], [], _NET_EMPTY)
    assert added == 1 and te[0]['title'] == 'Same-day event'


def test_safety_net_flag_off_keeps_legacy_call_shape(monkeypatch):
    """OFF must call the getters WITHOUT the as_of kwarg — duck-typed doubles
    (and the pre-change contract) depend on the exact legacy shape."""
    monkeypatch.delenv('USER_LOCAL_AS_OF', raising=False)

    class LegacyOnlyDB:
        def get_week_ahead_events(self, uid):  # no as_of on purpose
            return [{'event_id': 'x', 'title': 'Legacy event',
                     'child_name': 'Family', 'start_time': '2026-08-02'}]

        def get_open_action_items(self, uid):  # no as_of on purpose
            return []

        def get_user_children(self, uid):
            return []

    s = _net_sender(LegacyOnlyDB(), 'u1')
    te, _ta, added = s._v2_today_safety_net('2026-08-02', [], [], _NET_EMPTY)
    assert added == 1 and te[0]['title'] == 'Legacy event'


# --------------------------------------------------------------------------
# 7. Signature parity with the Postgres twin
# --------------------------------------------------------------------------

def test_postgres_twin_accepts_as_of():
    """The digest call sites pass as_of=; a backend cutover with only the
    SQLite side updated would TypeError on every digest."""
    import inspect
    import database
    import database_pg
    for name in ('get_week_ahead_events', 'get_open_action_items'):
        lite = inspect.signature(getattr(database.Database, name)).parameters
        pg = inspect.signature(getattr(database_pg.PostgresDatabase, name)).parameters
        assert 'as_of' in lite and 'as_of' in pg
        assert lite['as_of'].default is None and pg['as_of'].default is None
