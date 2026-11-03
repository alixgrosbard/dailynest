"""/admin/unforge-keeps — clearing the FORGED "the parent kept this" credential.

`user_unhidden_at` is read as authoritative at a dozen-plus call sites, worst
of all by `database.get_user_unhidden_topics`, the recovered-veto for the
born-hide pass: a stamp there permanently instructs the pipeline never to bury
anything resembling that title again. Two bulk admin operations stamped 1,746
rows (1,049 events + 697 actions, 47 accounts) in three seconds on 2026-08-03.

What is pinned here:
  - scope is an EXPLICIT second-bucket allowlist: a row ONE SECOND either side
    of a listed bucket is never a candidate and is never written
  - a genuine parent keep on a different day is untouched
  - &execute=1 clears user_unhidden_at and PROVABLY leaves hidden_at,
    hidden_reason, dismissed_at and resurrected_from untouched — no row is
    hidden by the call
  - BUT the legal-boilerplate class DOES leave the digest on the next send,
    because two unflagged live read-filters exempt a row on the keep stamp
    alone. The dry run counts it; clearing such a row provably drops it from
    get_open_action_items with hidden_at still NULL (so not in the Hidden
    footer either). This is the claim an earlier draft got wrong.
  - dry-run (the default) writes nothing at all
  - the undo record shares the clear's transaction: a failed audit write rolls
    the clear back with it rather than losing the undo
  - bounded + resumable: &limit caps the write, `remaining` is honest, and
    repeated calls drain the batch
  - flag OFF 404s, bad/empty admin key 404s
  - the flag is registered in _KNOWN_FLAGS
"""
import datetime as _dtmod
import json
import os
import sqlite3
from tests.neutral_db import connect_path as neutral_connect_path
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


UID_A = 'uid-forge-a'
UID_B = 'uid-forge-b'
EMAIL_A = 'a-parent@example.test'
EMAIL_B = 'b-parent@example.test'

# The three real buckets, copied here on purpose: if someone edits the module
# constant, these tests should notice.
B1 = '2026-08-03 00:27:02'
B2 = '2026-08-03 00:53:28'
B3 = '2026-08-03 00:53:29'

HIDDEN_AT = '2026-06-23 09:00:00'


@pytest.fixture
def admin_key(monkeypatch):
    key = 'test-admin-key-unforge'
    monkeypatch.setenv('ADMIN_KEY', key)
    monkeypatch.setenv('UNFORGE_KEEPS_ENABLED', '1')
    return key


@pytest.fixture
def db_path(monkeypatch):
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    monkeypatch.setenv('DATABASE_PATH', path)
    yield path
    try:
        os.unlink(path)
    except OSError:
        pass


def _ev(db, eid, title, unhidden, uid=UID_A, hidden_at=HIDDEN_AT,
        reason='judge_relevance', dismissed=None, resurrected=None):
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO pending_events
               (event_id, user_id, title, child_name, description, start_time,
                hidden_at, hidden_reason, dismissed_at, user_unhidden_at,
                resurrected_from)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (eid, uid, title, 'Rosie', '', '2099-12-08 00:00:00', hidden_at,
             reason, dismissed, unhidden, resurrected))
        conn.commit()


def _ac(db, iid, task, unhidden, uid=UID_A, hidden_at=HIDDEN_AT,
        reason='judge_relevance', dismissed=None, resurrected=None,
        deadline='2099-12-08'):
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO action_items
               (item_id, user_id, task, child_name, deadline, hidden_at,
                hidden_reason, dismissed_at, user_unhidden_at,
                resurrected_from)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (iid, uid, task, 'Rosie', deadline, hidden_at, reason,
             dismissed, unhidden, resurrected))
        conn.commit()


@pytest.fixture
def seeded_db(db_path):
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        cur = conn.cursor()
        for uid, email in ((UID_A, EMAIL_A), (UID_B, EMAIL_B)):
            cur.execute(
                "INSERT INTO users (id, email, google_id, timezone, is_active) "
                "VALUES (?,?,?,?,1)", (uid, email, 'g-' + uid,
                                       'America/New_York'))
        conn.commit()

    # --- IN SCOPE: the three forged buckets, both tables, two accounts. ------
    # Microseconds, the shape datetime.now() actually writes.
    _ev(db, 'f-e1', 'Field day water bottle', B1 + '.123456')
    _ev(db, 'f-e2', 'Picture day forms', B3 + '.900001', uid=UID_B)
    _ac(db, 'f-a1', 'Return the swim consent form', B1 + '.123456')
    _ac(db, 'f-a2', 'Pay the bus invoice', B3 + '.900002', uid=UID_B)
    # Bucket 2 measured 39 events + 0 actions — an events-only bucket.
    _ev(db, 'f-e3', 'Early dismissal Friday', B2)
    # No microseconds, and the ISO 'T' separator variant of the same second.
    _ev(db, 'f-e4', 'Spring concert', B3)
    _ac(db, 'f-a3', 'Sign the trip slip', B3.replace(' ', 'T'))
    # A forged row that is ALSO dismissed: still in scope (clearing the stamp
    # changes nothing a parent can see), and dismissed_at must survive.
    _ev(db, 'f-e5', 'Cancelled practice', B1, dismissed='2026-08-04 08:00:00')
    # A forged row carrying resurrected_from — that column must survive too.
    _ev(db, 'f-e6', 'Camp packing list', B1, resurrected='marketing_sender')

    # --- OUT OF SCOPE ------------------------------------------------------
    # ONE SECOND either side of each bucket. These are the whole safety story.
    _ev(db, 'edge-before-1', 'Real keep 00:27:01', '2026-08-03 00:27:01.999999')
    _ev(db, 'edge-after-1', 'Real keep 00:27:03', '2026-08-03 00:27:03.000001')
    _ev(db, 'edge-before-2', 'Real keep 00:53:27', '2026-08-03 00:53:27')
    _ev(db, 'edge-after-3', 'Real keep 00:53:30', '2026-08-03 00:53:30')
    _ac(db, 'edge-after-3a', 'Real keep action 00:53:30', '2026-08-03 00:53:30')
    # A genuine parent keep on the SAME DAY but a different second. A
    # date-scoped sweep would eat this; the allowlist must not.
    _ev(db, 'same-day-real', 'A parent tapped Add', '2026-08-03 14:22:10')
    # Genuine keeps on other days.
    _ev(db, 'other-day', 'Kept 2026-08-05', '2026-08-05 00:27:02')
    _ac(db, 'other-day-a', 'Kept 2026-07-30', '2026-07-30 00:53:29')
    # Never kept at all.
    _ev(db, 'never-kept', 'Still hidden', None)
    _ac(db, 'never-kept-a', 'Still hidden todo', None)
    return db_path


@pytest.fixture
def client(seeded_db, admin_key):
    # Deliberately NOT importlib.reload(web_server): a reload re-runs the boot
    # hook, spawning a second scheduler + boot-lane daemon thread against
    # whatever DATABASE_PATH is current — the documented flake class in
    # tests/conftest.py's own header. Nothing here needs it: the route reads
    # ADMIN_KEY, UNFORGE_KEEPS_ENABLED and DATABASE_PATH at call time.
    import web_server
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


IN_SCOPE = {'f-e1', 'f-e2', 'f-e3', 'f-e4', 'f-e5', 'f-e6',
            'f-a1', 'f-a2', 'f-a3'}
OUT_OF_SCOPE = {'edge-before-1', 'edge-after-1', 'edge-before-2',
                'edge-after-3', 'edge-after-3a', 'same-day-real', 'other-day',
                'other-day-a', 'never-kept', 'never-kept-a'}


def _get(client, admin_key, qs='', expect=200):
    r = client.get(f'/admin/unforge-keeps?key={admin_key}{qs}')
    assert r.status_code == expect, r.data
    return json.loads(r.data)


def _ids(bucket):
    return {row['id'] for row in bucket}


def _full_state(db_path):
    """Every column this endpoint could possibly touch, for both tables."""
    with neutral_connect_path(db_path) as conn:
        evs = conn.execute(
            "SELECT event_id, hidden_at, hidden_reason, dismissed_at, "
            "user_unhidden_at, resurrected_from, title, child_name, start_time "
            "FROM pending_events ORDER BY event_id").fetchall()
        acs = conn.execute(
            "SELECT item_id, hidden_at, hidden_reason, dismissed_at, "
            "user_unhidden_at, resurrected_from, task, child_name, deadline "
            "FROM action_items ORDER BY item_id").fetchall()
    return list(evs), list(acs)


def _stamps(db_path):
    with neutral_connect_path(db_path) as conn:
        out = {}
        for rid, v in conn.execute(
                "SELECT event_id, user_unhidden_at FROM pending_events"):
            out[rid] = v
        for rid, v in conn.execute(
                "SELECT item_id, user_unhidden_at FROM action_items"):
            out[rid] = v
    return out


# --- the allowlist ----------------------------------------------------------

def test_only_the_three_buckets_are_candidates(client, admin_key):
    out = _get(client, admin_key)
    assert out['dry_run'] is True
    assert _ids(out['candidates']) == IN_SCOPE
    assert _ids(out['candidates']) & OUT_OF_SCOPE == set()


def test_a_row_one_second_outside_a_bucket_is_rejected(client, admin_key,
                                                       seeded_db):
    """The single property the allowlist exists to buy."""
    out = _get(client, admin_key)
    seen = _ids(out['candidates'])
    for rid in ('edge-before-1', 'edge-after-1', 'edge-before-2',
                'edge-after-3', 'edge-after-3a'):
        assert rid not in seen, f'{rid} is one second outside a bucket'
    before = _stamps(seeded_db)
    _get(client, admin_key, '&execute=1')
    after = _stamps(seeded_db)
    for rid in ('edge-before-1', 'edge-after-1', 'edge-before-2',
                'edge-after-3', 'edge-after-3a'):
        assert after[rid] == before[rid] and after[rid] is not None


def test_a_real_keep_on_the_same_day_survives(client, admin_key, seeded_db):
    """A date-scoped sweep would destroy this row. The allowlist must not."""
    assert 'same-day-real' not in _ids(_get(client, admin_key)['candidates'])
    _get(client, admin_key, '&execute=1')
    assert _stamps(seeded_db)['same-day-real'] == '2026-08-03 14:22:10'


def test_keeps_on_other_days_survive(client, admin_key, seeded_db):
    _get(client, admin_key, '&execute=1')
    st = _stamps(seeded_db)
    assert st['other-day'] == '2026-08-05 00:27:02'
    assert st['other-day-a'] == '2026-07-30 00:53:29'


def test_iso_t_separator_matches_the_same_second(client, admin_key):
    """A stamp written '...T00:53:29' is the same second as '... 00:53:29'."""
    assert 'f-a3' in _ids(_get(client, admin_key)['candidates'])


def test_bucket_constant_is_the_measured_batch(client):
    import web_server
    assert web_server._FORGED_KEEP_BUCKETS == (B1, B2, B3)


# --- counts -----------------------------------------------------------------

def test_counts_and_per_bucket_per_account_breakdown(client, admin_key):
    out = _get(client, admin_key)
    assert out['counts'] == {'total': 9, 'events': 6, 'actions': 3,
                             'accounts': 2}
    assert out['by_bucket'][B1] == {'events': 3, 'actions': 1, 'total': 4,
                                    'accounts': 1}
    assert out['by_bucket'][B2] == {'events': 1, 'actions': 0, 'total': 1,
                                    'accounts': 1}
    assert out['by_bucket'][B3] == {'events': 2, 'actions': 2, 'total': 4,
                                    'accounts': 2}
    by_acct = {a['user']: a for a in out['by_account']}
    assert by_acct[EMAIL_A] == {'user': EMAIL_A, 'events': 5, 'actions': 2,
                                'total': 7}
    assert by_acct[EMAIL_B] == {'user': EMAIL_B, 'events': 1, 'actions': 1,
                                'total': 2}
    assert sum(a['total'] for a in out['by_account']) == out['counts']['total']


def test_every_candidate_reports_the_review_fields(client, admin_key):
    out = _get(client, admin_key)
    row = [c for c in out['candidates'] if c['id'] == 'f-e1'][0]
    assert row['user'] == EMAIL_A
    assert row['kind'] == 'event'
    assert row['title'] == 'Field day water bottle'
    assert row['hidden_at'] == HIDDEN_AT
    assert row['hidden_reason'] == 'judge_relevance'
    assert row['bucket'] == B1
    assert row['user_unhidden_at'].startswith(B1)
    assert 'dismissed_at' in row


def test_response_states_the_write_without_overclaiming_visibility(client,
                                                                   admin_key):
    """The first draft of this endpoint said "every row is exactly as visible
    after it as before". That is FALSE for the legal-boilerplate class (see
    below), so the claim must not reappear."""
    out = _get(client, admin_key)
    w = out['what_execute_does']
    assert 'user_unhidden_at = NULL' in w
    assert 'NO ROW IS HIDDEN' in w
    assert 'exactly as visible' not in w
    assert 'exactly as visible' not in out['downstream_note']
    assert 'allowlist' in out['scope_note']
    # The immediate-effect carve-out has to be stated, not buried.
    imm = out['immediate_effect_note']
    assert 'NEXT SEND' in imm
    assert 'NOT in the Hidden footer' in imm
    assert 'legal_boilerplate_visible' in imm


# --- dry run writes nothing -------------------------------------------------

def test_dry_run_writes_nothing(client, admin_key, seeded_db):
    before = _full_state(seeded_db)
    for qs in ('', '&limit=2', '&execute=0', '&execute=no'):
        out = _get(client, admin_key, qs)
        assert out['dry_run'] is True
        assert 'cleared' not in out
    assert _full_state(seeded_db) == before


@pytest.mark.sqlite_only("traces or breaks SQL by patching database.sqlite3.connect, which only exists on the SQLite backend")
def test_dry_run_issues_no_write_sql(client, admin_key, seeded_db, monkeypatch):
    import database as _dbmod
    real_connect = _dbmod.sqlite3.connect
    writes = []

    def _trace(sql):
        if str(sql).strip()[:6].upper() in ('UPDATE', 'DELETE', 'INSERT'):
            writes.append(str(sql)[:100])

    def _connect(*a, **kw):
        conn = real_connect(*a, **kw)
        conn.set_trace_callback(_trace)
        return conn

    monkeypatch.setattr(_dbmod.sqlite3, 'connect', _connect)
    _get(client, admin_key)
    _get(client, admin_key, '&limit=3')
    assert writes == []


# --- execute ----------------------------------------------------------------

def test_execute_clears_only_user_unhidden_at(client, admin_key, seeded_db):
    """The load-bearing assertion: hidden_at, hidden_reason, dismissed_at and
    resurrected_from are provably identical before and after."""
    def _others(path):
        with neutral_connect_path(path) as conn:
            e = conn.execute(
                "SELECT event_id, hidden_at, hidden_reason, dismissed_at, "
                "resurrected_from, title FROM pending_events "
                "ORDER BY event_id").fetchall()
            a = conn.execute(
                "SELECT item_id, hidden_at, hidden_reason, dismissed_at, "
                "resurrected_from, task FROM action_items "
                "ORDER BY item_id").fetchall()
        return list(e), list(a)

    before_others = _others(seeded_db)
    before_stamps = _stamps(seeded_db)
    out = _get(client, admin_key, '&execute=1')
    assert out['dry_run'] is False
    assert out['cleared'] == 9
    assert out['chunk_errors'] == 0

    assert _others(seeded_db) == before_others, \
        'execute wrote a column other than user_unhidden_at'
    after = _stamps(seeded_db)
    for rid in IN_SCOPE:
        assert after[rid] is None, f'{rid} keep stamp not cleared'
    for rid in OUT_OF_SCOPE:
        assert after[rid] == before_stamps[rid], f'{rid} was touched'


def test_a_dismissed_forged_row_keeps_its_dismissal(client, admin_key,
                                                    seeded_db):
    _get(client, admin_key, '&execute=1')
    with neutral_connect_path(seeded_db) as conn:
        row = conn.execute(
            "SELECT dismissed_at, hidden_at, user_unhidden_at "
            "FROM pending_events WHERE event_id='f-e5'").fetchone()
    assert row[0] == '2026-08-04 08:00:00'
    assert row[1] == HIDDEN_AT
    assert row[2] is None


def test_execute_is_idempotent(client, admin_key, seeded_db):
    assert _get(client, admin_key, '&execute=1')['cleared'] == 9
    second = _get(client, admin_key, '&execute=1')
    assert second['cleared'] == 0
    assert second['counts']['total'] == 0
    assert second['candidates'] == []


def test_cleared_rows_stay_exactly_as_visible_as_before(client, admin_key,
                                                        seeded_db):
    """A reader will assume this re-hides things. It must not: a row that was
    VISIBLE (hidden_at NULL) before is still visible after."""
    from database import Database
    db = Database(seeded_db)
    _ev(db, 'f-visible', 'Already visible, forged stamp', B1, hidden_at=None,
        reason=None)
    _get(client, admin_key, '&execute=1')
    with neutral_connect_path(seeded_db) as conn:
        row = conn.execute(
            "SELECT hidden_at, hidden_reason, user_unhidden_at "
            "FROM pending_events WHERE event_id='f-visible'").fetchone()
    assert row[0] is None and row[1] is None
    assert row[2] is None


# --- the one class that leaves the digest immediately -----------------------
#
# database.get_week_ahead_events (~:8086) and get_open_action_items (~:8717)
# both carry an UNFLAGGED, LIVE read-filter that exempts a row on the keep
# stamp alone:
#     if row.get('user_unhidden_at') or not is_legal_boilerplate_task(...)
# so for a row whose title/task trips that detector, clearing the stamp removes
# it from the NEXT SEND with hidden_at still NULL -- which also keeps it out of
# the Hidden footer. Measured 0 on the real 2026-08-03 batch; these tests exist
# so the next batch cannot be executed blind.

LEGAL_TASK = 'Opt out of the arbitration agreement'
LEGAL_TITLE = 'Abide by all copyright notices, trademark rules'
# get_open_action_items only returns to-dos inside its 61-day horizon, so the
# reproduction needs a real near-term deadline, not the far-future sentinel the
# rest of these fixtures use.
SOON = (_dtmod.date.today() + _dtmod.timedelta(days=10)).isoformat()


def test_the_batch_under_test_has_no_boilerplate_rows(client, admin_key):
    """The baseline: the main fixture is clean, exactly like the real batch."""
    out = _get(client, admin_key)
    lb = out['legal_boilerplate']
    assert lb['check'] == 'ok'
    assert lb['matched'] == 0 and lb['visible'] == 0
    assert all(c['legal_boilerplate'] is False for c in out['candidates'])


def test_a_boilerplate_row_is_counted_flagged_and_sampled(client, admin_key,
                                                          seeded_db):
    from database import Database
    db = Database(seeded_db)
    # Visible (hidden_at NULL) -- the realistic shape of a forged keep.
    _ac(db, 'legal-visible', LEGAL_TASK, B1, hidden_at=None, reason=None,
        deadline=SOON)
    # Still hidden: matched, but not part of the number that decides.
    _ev(db, 'legal-hidden', LEGAL_TITLE, B1)
    out = _get(client, admin_key)
    lb = out['legal_boilerplate']
    assert lb['matched'] == 2
    assert lb['visible'] == 1, 'only the rendering row is the decision number'
    flags = {c['id']: c['legal_boilerplate'] for c in out['candidates']}
    assert flags['legal-visible'] is True
    assert flags['legal-hidden'] is True
    assert flags['f-e1'] is False
    sample = {s['id']: s for s in lb['sample']}
    assert sample['legal-visible']['currently_visible'] is True
    assert sample['legal-hidden']['currently_visible'] is False


def test_clearing_a_boilerplate_keep_drops_it_from_the_next_send(
        client, admin_key, seeded_db):
    """The reviewer's reproduction, pinned. Before the clear the row is
    returned by get_open_action_items; after, it is not -- with hidden_at,
    hidden_reason and dismissed_at all still NULL, so it is not in the Hidden
    footer either. This is the behaviour the response must not deny."""
    from database import Database
    db = Database(seeded_db)
    _ac(db, 'legal-visible', LEGAL_TASK, B1, hidden_at=None, reason=None,
        deadline=SOON)

    before = {r['item_id'] for r in db.get_open_action_items(UID_A)}
    assert 'legal-visible' in before, 'the keep stamp is what makes it render'

    _get(client, admin_key, '&execute=1')

    after = {r['item_id'] for r in db.get_open_action_items(UID_A)}
    assert 'legal-visible' not in after
    with neutral_connect_path(seeded_db) as conn:
        row = conn.execute(
            "SELECT hidden_at, hidden_reason, dismissed_at, user_unhidden_at "
            "FROM action_items WHERE item_id='legal-visible'").fetchone()
    assert row[:3] == (None, None, None), \
        'nothing was hidden -- which is exactly why it is not in the footer'
    assert row[3] is None


def test_the_boilerplate_count_is_not_capped_by_limit(client, admin_key,
                                                      seeded_db):
    """The number that decides must be the whole population's, or a small
    &limit would print a comforting zero."""
    from database import Database
    db = Database(seeded_db)
    _ac(db, 'legal-visible', LEGAL_TASK, B3, hidden_at=None, reason=None,
        deadline=SOON)
    out = _get(client, admin_key, '&limit=1')
    assert out['capped'] is True
    assert out['legal_boilerplate']['matched'] == 1
    assert out['legal_boilerplate']['visible'] == 1


def test_the_check_fails_open_and_says_so(client, admin_key, seeded_db,
                                          monkeypatch):
    """A detector that cannot run must report 'unavailable', never a zero that
    reads as a clean bill of health."""
    import family_filters
    monkeypatch.delattr(family_filters, 'is_legal_boilerplate_task')
    out = _get(client, admin_key)
    assert out['legal_boilerplate']['check'].startswith('unavailable')
    assert out['legal_boilerplate']['matched'] == 0
    assert 'NOT a clean bill of health' in out['legal_boilerplate']['note']
    assert all(c['legal_boilerplate'] is None for c in out['candidates'])
    # And it is still a working endpoint, not a 500.
    assert out['counts']['total'] == 9


def test_a_raising_detector_does_not_break_the_dry_run(client, admin_key,
                                                       monkeypatch):
    import family_filters

    def _boom(_text):
        raise RuntimeError('detector exploded')

    monkeypatch.setattr(family_filters, 'is_legal_boilerplate_task', _boom)
    out = _get(client, admin_key)
    assert out['counts']['total'] == 9
    assert out['legal_boilerplate']['matched'] == 0


# --- reversibility ----------------------------------------------------------

def test_every_clear_writes_a_reversible_editor_actions_row(client, admin_key,
                                                            seeded_db):
    out = _get(client, admin_key, '&execute=1')
    with neutral_connect_path(seeded_db) as conn:
        rows = conn.execute(
            "SELECT item_kind, item_id, from_value, to_value, reason_class "
            "FROM editor_actions WHERE action='unforge_keep_stamp' "
            "ORDER BY item_id").fetchall()
    assert {r[1] for r in rows} == IN_SCOPE
    assert all(r[3] is None for r in rows), 'to_value must record the NULL'
    by_id = {r[1]: r for r in rows}
    assert by_id['f-e1'][2].startswith(B1), 'from_value is the exact old stamp'
    assert by_id['f-e1'][4] == B1, 'reason_class carries the bucket'
    assert by_id['f-a1'][0] == 'action'
    assert out['undo']['audit_table'].endswith("'unforge_keep_stamp'")


@pytest.mark.sqlite_only("traces or breaks SQL by patching database.sqlite3.connect, which only exists on the SQLite backend")
def test_a_failed_audit_write_rolls_the_clear_back_with_it(client, admin_key,
                                                           seeded_db,
                                                           monkeypatch):
    """The undo record and the write it undoes commit together or not at all.
    A fail-soft audit would leave rows cleared with no way back while the
    response still hands over undo SQL claiming full restoration."""
    import database as _dbmod
    real_connect = _dbmod.sqlite3.connect
    # A toggle rather than monkeypatch.undo(): undo() also reverts the
    # admin_key fixture's setenv, which 404s the clean re-run below.
    boom = [True]

    class _Cur:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def execute(self, sql, *a, **kw):
            if boom[0] and 'INSERT INTO editor_actions' in str(sql):
                raise sqlite3.OperationalError('audit table exploded')
            return self._inner.execute(sql, *a, **kw)

    class _Conn:
        def __init__(self, inner):
            object.__setattr__(self, '_inner', inner)

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def __setattr__(self, name, value):
            # row_factory et al must reach the REAL connection, or the scan
            # queries come back as tuples and the test fails for the wrong
            # reason.
            setattr(self._inner, name, value)

        def cursor(self):
            return _Cur(self._inner.cursor())

        # Special methods are looked up on the TYPE, so __getattr__ never sees
        # them; `with sqlite3.connect(...)` elsewhere in the process needs
        # these explicitly.
        def __enter__(self):
            self._inner.__enter__()
            return self

        def __exit__(self, *exc):
            return self._inner.__exit__(*exc)

    def _connect(*a, **kw):
        return _Conn(real_connect(*a, **kw))

    before_stamps = _stamps(seeded_db)
    before_state = _full_state(seeded_db)
    monkeypatch.setattr(_dbmod.sqlite3, 'connect', _connect)
    out = _get(client, admin_key, '&execute=1')

    assert out['cleared'] == 0, 'nothing may count as cleared'
    assert out['chunk_errors'] == 1
    assert 'no undo record was lost' in out['chunk_errors_note']
    assert all(c['cleared'] is False for c in out['candidates'])
    # The rows are untouched: still forged, still in the population.
    assert _stamps(seeded_db) == before_stamps
    assert _full_state(seeded_db) == before_state
    with neutral_connect_path(seeded_db) as conn:
        n = conn.execute("SELECT count(*) FROM editor_actions "
                         "WHERE action='unforge_keep_stamp'").fetchone()[0]
    assert n == 0
    # And a clean re-run still clears everything: the rows never left the
    # population, so the failure cost nothing but a retry.
    boom[0] = False
    assert _get(client, admin_key, '&execute=1')['cleared'] == 9


@pytest.mark.sqlite_only("traces or breaks SQL by patching database.sqlite3.connect, which only exists on the SQLite backend")
def test_the_audit_costs_one_connection_per_chunk_not_per_row(client,
                                                              admin_key,
                                                              monkeypatch):
    """~1,750 connect/commit cycles in one request on the single gunicorn
    worker was the other half of the fail-soft audit problem."""
    import database as _dbmod
    real_connect = _dbmod.sqlite3.connect
    opened = []

    def _connect(*a, **kw):
        opened.append(1)
        return real_connect(*a, **kw)

    monkeypatch.setattr(_dbmod.sqlite3, 'connect', _connect)
    out = _get(client, admin_key, '&execute=1')
    assert out['cleared'] == 9
    # 9 rows, chunk size 200 -> one scan connection + one write connection.
    assert len(opened) <= 4, f'{len(opened)} connections opened'


def test_the_undo_sql_restores_the_batch(client, admin_key, seeded_db):
    before = _stamps(seeded_db)
    out = _get(client, admin_key, '&execute=1')
    with neutral_connect_path(seeded_db) as conn:
        conn.execute(out['undo']['events'])
        conn.execute(out['undo']['actions'])
        conn.commit()
    after = _stamps(seeded_db)
    for rid in IN_SCOPE:
        assert after[rid] == before[rid], f'{rid} not restored by the undo SQL'
    for rid in OUT_OF_SCOPE:
        assert after[rid] == before[rid]


# --- bounded + resumable ----------------------------------------------------

def test_limit_bounds_the_write_and_remaining_is_honest(client, admin_key,
                                                        seeded_db):
    out = _get(client, admin_key, '&limit=4')
    assert out['row_cap'] == 4
    assert len(out['candidates']) == 4
    assert out['capped'] is True
    assert out['counts']['total'] == 9
    assert out['remaining'] == 5

    ran = _get(client, admin_key, '&limit=4&execute=1')
    assert ran['cleared'] == 4
    still = {k for k, v in _stamps(seeded_db).items()
             if k in IN_SCOPE and v is not None}
    assert len(still) == 5


def test_repeated_capped_calls_drain_the_batch(client, admin_key, seeded_db):
    total = 0
    for _ in range(5):
        out = _get(client, admin_key, '&limit=4&execute=1')
        total += out['cleared']
        if out['counts']['total'] == 0:
            break
    assert total == 9
    assert all(v is None for k, v in _stamps(seeded_db).items()
               if k in IN_SCOPE)


def test_limit_is_clamped_and_a_bad_limit_is_refused(client, admin_key):
    import web_server
    assert _get(client, admin_key, '&limit=999999')['row_cap'] == \
        web_server._UNFORGE_KEEPS_MAX_LIMIT
    assert _get(client, admin_key, '&limit=0')['row_cap'] == 1
    assert _get(client, admin_key, '&limit=abc', expect=400)


def test_default_limit_covers_the_whole_measured_batch(client, admin_key):
    """1,746 rows were forged; the default must show them in one dry run."""
    import web_server
    assert web_server._UNFORGE_KEEPS_DEFAULT_LIMIT >= 1746
    assert _get(client, admin_key)['row_cap'] == \
        web_server._UNFORGE_KEEPS_DEFAULT_LIMIT


# --- gates ------------------------------------------------------------------

def test_flag_off_404s(client, admin_key, monkeypatch, seeded_db):
    before = _full_state(seeded_db)
    monkeypatch.delenv('UNFORGE_KEEPS_ENABLED', raising=False)
    assert client.get(
        f'/admin/unforge-keeps?key={admin_key}').status_code == 404
    assert client.get(
        f'/admin/unforge-keeps?key={admin_key}&execute=1').status_code == 404
    monkeypatch.setenv('UNFORGE_KEEPS_ENABLED', '0')
    assert client.get(
        f'/admin/unforge-keeps?key={admin_key}&execute=1').status_code == 404
    assert _full_state(seeded_db) == before


def test_bad_key_and_empty_key_404(client, admin_key, monkeypatch, seeded_db):
    before = _full_state(seeded_db)
    assert client.get(
        '/admin/unforge-keeps?key=wrong&execute=1').status_code == 404
    monkeypatch.setenv('ADMIN_KEY', '')
    assert client.get('/admin/unforge-keeps?key=&execute=1').status_code == 404
    assert _full_state(seeded_db) == before


def test_flags_are_registered(client):
    import web_server
    names = {n for n, _k, _c in web_server._KNOWN_FLAGS}
    assert 'UNFORGE_KEEPS_ENABLED' in names
    assert 'KEEP_PROVENANCE_VETO_ENABLED' in names
