"""/admin/grade-rescue-sweep &mode=regrade — the grade-mismatch REPAIR.

Every content filter in this product runs at PARSE time and never re-judges a
stored row, so the founder-authorised grade correction fixed the rule going
forward and repaired nothing already hidden. This endpoint replays the LIVE
guard against CURRENT grades and un-hides what it would now keep.

ACCEPTANCE ANCHOR (spec §6): after mode=regrade&execute=1, event
`3c9815e1-a995` ("Nightingale-Bamford Class V: First Day of Middle School",
hidden while Devon was recorded in grade 4, Devon now correctly in grade 5) has
hidden_at IS NULL.

What is pinned here:
  - mode=rescue (the default) is byte-identical to the pre-change endpoint
  - the candidate test is COMPUTED from current grades, not a pasted list
  - layer (a) guard replay, (b) age-shape keyed off the age fix's flag,
    (c) the judge's adult-audience rule (three real "Senior Aqua Aerobics" rows)
  - the judge layer's FAIL-OPEN claim, exercised through the real judge_entity
  - dry-run writes nothing, twice
  - dismissed rows and other hidden_reasons are never touched
  - a judge_restore_log row is written BEFORE the clear, one per repair
"""
import importlib
import json
import os
import sqlite3
from tests.neutral_db import connect_path as neutral_connect_path
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


UID = 'uid-regrade'
EMAIL = 'parent@x.com'
HIDDEN_AT = '2026-06-23 09:00:00'
FUTURE = '2026-12-08 00:00:00'
PAST = '2026-01-05 00:00:00'
ANCHOR_ID = '3c9815e1-a995'
ANCHOR_TITLE = 'Nightingale-Bamford Class V: First Day of Middle School'


@pytest.fixture
def admin_key(monkeypatch):
    key = 'test-admin-key-regrade'
    monkeypatch.setenv('ADMIN_KEY', key)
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


def _ev(db, eid, title, child, when_=FUTURE, reason='grade_mismatch',
        hidden_at=HIDDEN_AT, dismissed=None, desc=''):
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO pending_events
               (event_id, user_id, title, child_name, description, start_time,
                hidden_at, hidden_reason, dismissed_at, source_sender,
                source_subject)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (eid, UID, title, child, desc, when_, hidden_at, reason, dismissed,
             'office@school.org', title))
        conn.commit()


def _ac(db, iid, task, child, deadline='2026-12-08', reason='grade_mismatch',
        dismissed=None):
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO action_items
               (item_id, user_id, task, child_name, deadline, hidden_at,
                hidden_reason, dismissed_at, source_subject)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (iid, UID, task, child, deadline, HIDDEN_AT, reason, dismissed,
             task))
        conn.commit()


@pytest.fixture
def seeded_db(db_path):
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO users (id, email, google_id, timezone) VALUES (?,?,?,?)",
            (UID, EMAIL, 'g', 'America/New_York'))
        # Devon was advanced 4 -> 5 AFTER the anchor row was hidden.
        cur.execute(
            "INSERT INTO children (id, user_id, name, school, grade, "
            "current_grade, grade_advanced_at) VALUES (?,?,?,?,?,?,?)",
            ('k-devon', UID, 'Devon', 'Nightingale-Bamford', 5, '5th grade',
             '2026-07-01 00:00:00'))
        cur.execute(
            "INSERT INTO children (id, user_id, name, school, grade, "
            "current_grade) VALUES (?,?,?,?,?,?)",
            ('k-jay', UID, 'Jay', 'Foo High School', 9, '9th grade'))
        cur.execute(
            "INSERT INTO children (id, user_id, name, school, grade, "
            "current_grade) VALUES (?,?,?,?,?,?)",
            ('k-mia', UID, 'Mia', 'Foo Lower School', 3, '3rd grade'))
        cur.execute(
            "INSERT INTO children (id, user_id, name, school, grade, "
            "current_grade) VALUES (?,?,?,?,?,?)",
            ('k-lucie', UID, 'Lucie', 'Nightingale-Bamford', -1, 'pre-k'))
        conn.commit()

    # THE ANCHOR — hidden under grade 4, keeps under grade 5.
    _ev(db, ANCHOR_ID, ANCHOR_TITLE, 'Devon')
    # An ACTION on the same class.
    _ac(db, 'a-anchor', 'Class V: return the middle school forms', 'Devon')
    # THREE real adult-audience rows: "Senior" reads as a high-school token.
    for i, day in enumerate(('2026-12-01', '2026-12-02', '2026-12-03')):
        _ev(db, f'aqua-{i}', 'Senior Aqua Aerobics', 'Jay',
            when_=f'{day} 00:00:00')
    # AGE-SHAPED rows: "2-4" are ages, not grades (Mia is in 3rd, so the guard
    # keeps them today on the accidental "3rd grade" expansion).
    for i, day in enumerate(('2026-12-04', '2026-12-05', '2026-12-06')):
        _ev(db, f'age-{i}', 'Ages 2-4 Art Class', 'Mia', when_=f'{day} 00:00:00')
    # The guard STILL hides this one.
    _ev(db, 'still-hidden', '7th Grade Band Concert', 'Mia')
    # A DISMISSED row that would otherwise qualify — never touchable.
    _ev(db, 'dismissed', 'Class V Museum Trip', 'Devon',
        when_='2026-12-09 00:00:00', dismissed='2026-06-24 10:00:00')
    _ac(db, 'a-dismissed', 'Class V: sign the trip slip', 'Devon',
        dismissed='2026-06-24 10:00:00')
    # A different hidden_reason — out of scope by construction.
    _ev(db, 'other-reason', 'Class V Potluck', 'Devon',
        when_='2026-12-10 00:00:00', reason='family_noise')
    # PAST-dated but otherwise qualifying.
    _ev(db, 'past', 'Class V Welcome Breakfast', 'Devon', when_=PAST)
    # SIBLING-RESCUE row: pre-K names Lucie's grade, attributed to Devon.
    _ev(db, 'sib', 'Pre-K Phase-In Schedule', 'Devon',
        when_='2026-12-11 00:00:00')
    return db_path


def _fake_judge(entity, kids, user_id, client, model):
    """Deterministic stand-in for the real judge: aqua aerobics is adult."""
    if 'aqua' in (entity.get('title') or '').lower():
        return {'relevance': 'drop', 'audience': 'adult',
                'reasoning': 'adult-audience aquatics class'}
    return {'relevance': 'show', 'audience': 'kid', 'reasoning': ''}


@pytest.fixture
def client(seeded_db, admin_key, monkeypatch):
    import web_server
    importlib.reload(web_server)
    monkeypatch.setattr(web_server, '_grade_regrade_judge', _fake_judge)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _get(client, admin_key, qs=''):
    r = client.get(f'/admin/grade-rescue-sweep?key={admin_key}{qs}')
    assert r.status_code == 200, r.data
    return json.loads(r.data)


def _row(db_path, table, idcol, idval):
    with neutral_connect_path(db_path) as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            f"SELECT hidden_at, hidden_reason, dismissed_at, child_name "
            f"FROM {table} WHERE {idcol}=?", (idval,)).fetchone()
    return dict(r) if r else None


def _snapshot(db_path):
    with neutral_connect_path(db_path) as conn:
        evs = conn.execute(
            "SELECT event_id, hidden_at, hidden_reason, dismissed_at, "
            "child_name FROM pending_events ORDER BY event_id").fetchall()
        acs = conn.execute(
            "SELECT item_id, hidden_at, hidden_reason, dismissed_at, "
            "child_name FROM action_items ORDER BY item_id").fetchall()
    return list(evs), list(acs)


def _restore_log(db_path, batch_id=None):
    with neutral_connect_path(db_path) as conn:
        conn.row_factory = sqlite3.Row
        try:
            if batch_id:
                rows = conn.execute(
                    "SELECT * FROM judge_restore_log WHERE batch_id=?",
                    (batch_id,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM judge_restore_log").fetchall()
        except sqlite3.OperationalError:       # no such table (SQLite)
            return []
        except Exception as exc:               # noqa: BLE001
            # ... and Postgres's UndefinedTable: the log table is created by
            # the endpoint the first time it writes, so before that it is absent.
            if type(exc).__name__ != 'UndefinedTable':
                raise
            return []
    return [dict(r) for r in rows]


def _ids(rows):
    return {r['id'] for r in rows}


def _excluded_by(body, reason):
    return [r for r in body['regrade']['excluded']
            if r.get('excluded_by') == reason]


# ------------------------------------------------------------------ auth/args

def test_404_without_key(client):
    assert client.get('/admin/grade-rescue-sweep').status_code == 404


def test_400_on_unknown_mode(client, admin_key):
    r = client.get(f'/admin/grade-rescue-sweep?key={admin_key}&mode=nope')
    assert r.status_code == 400


# ------------------------------------------- mode=rescue is unchanged (inert)

def test_mode_rescue_response_shape_is_the_historical_one(client, admin_key):
    body = _get(client, admin_key, '&mode=rescue')
    assert set(body.keys()) == {'dry_run', 'users_affected', 'total_repairs',
                                'report'}


def test_default_mode_is_rescue(client, admin_key):
    assert _get(client, admin_key) == _get(client, admin_key, '&mode=rescue')


def test_rescue_still_reattributes_the_sibling_row(client, admin_key, seeded_db):
    body = _get(client, admin_key, '&mode=rescue&execute=1')
    assert body['total_repairs'] == 1
    rep = body['report'][0]['repairs'][0]
    assert rep['id'] == 'sib' and rep['new_child'] == 'Lucie'
    assert _row(seeded_db, 'pending_events', 'event_id', 'sib')['hidden_at'] is None


def test_rescue_never_touches_the_regrade_only_anchor(client, admin_key,
                                                      seeded_db):
    _get(client, admin_key, '&mode=rescue&execute=1')
    anchor = _row(seeded_db, 'pending_events', 'event_id', ANCHOR_ID)
    assert anchor['hidden_at'] == HIDDEN_AT
    assert anchor['hidden_reason'] == 'grade_mismatch'


# ------------------------------------------------- layer (a): the guard replay

def test_anchor_qualifies_on_the_guard_replay(client, admin_key):
    body = _get(client, admin_key, '&mode=regrade')
    q = body['regrade']['qualifying']
    hit = [r for r in q if r['id'] == ANCHOR_ID]
    assert hit, [r['id'] for r in q]
    assert hit[0]['kid'] == 'Devon'
    assert hit[0]['event_date'] == '2026-12-08'
    assert hit[0]['hidden_at'] == HIDDEN_AT
    # founder-readable both directions
    assert hit[0]['why_hidden_then']['inferred_grade_at_hide'] == '4th grade'
    why = hit[0]['why_qualifies_now']
    assert 'school_level_match' in why and 'Devon is now 5th grade' in why


def test_guard_still_hides_is_excluded(client, admin_key):
    body = _get(client, admin_key, '&mode=regrade')
    assert _ids(_excluded_by(body, 'guard_still_hides')) == {'still-hidden'}
    assert body['regrade']['counts']['excluded_guard_still_hides'] == 1


def test_candidate_set_is_recomputed_from_CURRENT_grades(client, admin_key,
                                                         seeded_db):
    """No pasted list: put Devon back in grade 4 and the anchor stops
    qualifying, with no code change anywhere."""
    with neutral_connect_path(seeded_db) as conn:
        conn.execute("UPDATE children SET grade=4, current_grade='4th grade' "
                     "WHERE id='k-devon'")
        conn.commit()
    body = _get(client, admin_key, '&mode=regrade')
    assert ANCHOR_ID not in _ids(body['regrade']['qualifying'])
    assert ANCHOR_ID in _ids(_excluded_by(body, 'guard_still_hides'))


def test_action_items_are_in_scope(client, admin_key):
    body = _get(client, admin_key, '&mode=regrade')
    hit = [r for r in body['regrade']['qualifying'] if r['id'] == 'a-anchor']
    assert hit and hit[0]['kind'] == 'action'


def test_past_dated_excluded_unless_include_past(client, admin_key):
    body = _get(client, admin_key, '&mode=regrade')
    assert _ids(_excluded_by(body, 'past_dated')) == {'past'}
    wide = _get(client, admin_key, '&mode=regrade&include_past=1')
    assert 'past' in _ids(wide['regrade']['qualifying'])


# --------------------------------------------- layer (b): age-shaped titles

def test_age_shaped_rows_excluded_while_the_age_fix_is_off(client, admin_key):
    body = _get(client, admin_key, '&mode=regrade')
    assert body['regrade']['age_fix_flag_on'] is False
    assert _ids(_excluded_by(body, 'age_shaped_pending_fix')) == {
        'age-0', 'age-1', 'age-2'}
    assert body['regrade']['counts']['excluded_age_shaped_pending_fix'] == 3


def test_flipping_the_age_fix_flag_includes_them_with_no_code_change(
        seeded_db, admin_key, monkeypatch):
    """Same code, one env flip. The layer is keyed off the age fix's own flag,
    so it self-retires the moment that fix ships."""
    monkeypatch.setenv('GRADE_AGE_VETO_ENABLED', '1')
    import web_server
    importlib.reload(web_server)
    monkeypatch.setattr(web_server, '_grade_regrade_judge', _fake_judge)
    web_server.app.config['TESTING'] = True
    c = web_server.app.test_client()
    body = _get(c, admin_key, '&mode=regrade')
    assert body['regrade']['age_fix_flag_on'] is True
    assert not _excluded_by(body, 'age_shaped_pending_fix')
    assert {'age-0', 'age-1', 'age-2'} <= _ids(body['regrade']['qualifying'])


# ------------------------------------------------- layer (c): the judge

def test_the_three_aqua_rows_are_excluded_by_the_judge(client, admin_key):
    body = _get(client, admin_key, '&mode=regrade')
    assert _ids(_excluded_by(body, 'judge')) == {'aqua-0', 'aqua-1', 'aqua-2'}
    assert body['regrade']['counts']['excluded_judge'] == 3


def test_judge_excluded_rows_stay_hidden_on_execute(client, admin_key,
                                                    seeded_db):
    _get(client, admin_key, '&mode=regrade&execute=1')
    for i in range(3):
        row = _row(seeded_db, 'pending_events', 'event_id', f'aqua-{i}')
        assert row['hidden_at'] == HIDDEN_AT
        assert row['hidden_reason'] == 'grade_mismatch'


def test_judge_failure_FAILS_OPEN_and_keeps_the_candidate(
        seeded_db, admin_key, monkeypatch):
    """Verifies the spec's fail-open claim through the REAL judge_entity:
    every exception is caught and parse_judge_response("") returns the
    conservative show/kid verdict, so a model hiccup lets a candidate through
    to the founder's review instead of dropping it from a repair whose whole
    purpose is restoring content."""
    import judgment_layer as jl

    def _boom(*a, **kw):
        raise RuntimeError('model unavailable')

    monkeypatch.setattr(jl, '_judge_model_text', _boom)
    # sanity: the fail-open verdict really is show/kid
    v = jl.judge_entity({'title': 'Senior Aqua Aerobics'}, [], None, 'm')
    assert v['relevance'] == 'show' and v['audience'] == 'kid'

    import web_server
    importlib.reload(web_server)          # NO judge stub — the real path runs
    web_server.app.config['TESTING'] = True
    c = web_server.app.test_client()
    body = _get(c, admin_key, '&mode=regrade')
    assert not _excluded_by(body, 'judge')
    assert {'aqua-0', 'aqua-1', 'aqua-2'} <= _ids(body['regrade']['qualifying'])


# ------------------------------------------------------------- dry run is inert

def test_dry_run_twice_changes_nothing(client, admin_key, seeded_db):
    before = _snapshot(seeded_db)
    b1 = _get(client, admin_key, '&mode=regrade')
    b2 = _get(client, admin_key, '&mode=regrade')
    assert b1['dry_run'] is True and b2['dry_run'] is True
    assert _snapshot(seeded_db) == before
    assert _restore_log(seeded_db) == []
    assert (b1['regrade']['counts']['candidates']
            == b2['regrade']['counts']['candidates'])
    assert b1['regrade']['counts']['repaired'] == 0


def test_dry_run_is_the_default_for_regrade(client, admin_key, seeded_db):
    body = _get(client, admin_key, '&mode=regrade')
    assert body['dry_run'] is True
    assert _row(seeded_db, 'pending_events', 'event_id',
                ANCHOR_ID)['hidden_at'] == HIDDEN_AT


# ------------------------------------------------------------------ the repair

def test_ACCEPTANCE_anchor_is_unhidden_after_execute(client, admin_key,
                                                     seeded_db):
    body = _get(client, admin_key, '&mode=regrade&execute=1')
    assert body['dry_run'] is False
    row = _row(seeded_db, 'pending_events', 'event_id', ANCHOR_ID)
    assert row['hidden_at'] is None
    assert row['hidden_reason'] is None
    assert row['dismissed_at'] is None
    assert body['regrade']['counts']['repaired'] >= 1


def test_execute_leaves_attribution_alone(client, admin_key, seeded_db):
    _get(client, admin_key, '&mode=regrade&execute=1')
    assert _row(seeded_db, 'pending_events', 'event_id',
                ANCHOR_ID)['child_name'] == 'Devon'
    # the sibling row is un-hidden by the guard's own rescue verdict, but
    # regrade does NOT rewrite child_name — that is mode=rescue's job.
    assert _row(seeded_db, 'pending_events', 'event_id',
                'sib')['child_name'] == 'Devon'


def test_every_repair_has_a_restore_log_row_written_before_the_clear(
        client, admin_key, seeded_db):
    body = _get(client, admin_key, '&mode=regrade&execute=1')
    batch = body['regrade']['batch_id']
    assert batch.startswith('grade_regrade_')
    log = _restore_log(seeded_db, batch)
    assert len(log) == body['regrade']['counts']['repaired']
    assert len(log) == body['regrade']['log_written']
    by_id = {r['id']: r for r in log}
    assert ANCHOR_ID in by_id
    # the PRIOR state was captured, i.e. the log was written before the clear
    assert by_id[ANCHOR_ID]['prior_hidden_at'] == HIDDEN_AT
    assert by_id[ANCHOR_ID]['prior_hidden_reason'] == 'grade_mismatch'
    assert by_id[ANCHOR_ID]['prior_dismissed_at'] in ('None', None)
    assert by_id[ANCHOR_ID]['user_id'] == UID
    assert _row(seeded_db, 'pending_events', 'event_id',
                ANCHOR_ID)['hidden_at'] is None


def test_rerun_after_execute_is_idempotent(client, admin_key, seeded_db):
    first = _get(client, admin_key, '&mode=regrade&execute=1')
    after = _snapshot(seeded_db)
    second = _get(client, admin_key, '&mode=regrade&execute=1')
    assert second['regrade']['counts']['repaired'] == 0
    assert _snapshot(seeded_db) == after
    assert len(_restore_log(seeded_db)) == first['regrade']['counts']['repaired']


# ------------------------------------------------------- what must never move

def test_dismissed_rows_are_never_touched(client, admin_key, seeded_db):
    body = _get(client, admin_key, '&mode=regrade&execute=1')
    ids = _ids(body['regrade']['qualifying']) | _ids(body['regrade']['excluded'])
    assert 'dismissed' not in ids and 'a-dismissed' not in ids
    ev = _row(seeded_db, 'pending_events', 'event_id', 'dismissed')
    assert ev['hidden_at'] == HIDDEN_AT and ev['dismissed_at'] is not None
    ac = _row(seeded_db, 'action_items', 'item_id', 'a-dismissed')
    assert ac['hidden_at'] == HIDDEN_AT and ac['dismissed_at'] is not None


def test_other_hidden_reasons_are_out_of_scope(client, admin_key, seeded_db):
    body = _get(client, admin_key, '&mode=regrade&execute=1')
    ids = _ids(body['regrade']['qualifying']) | _ids(body['regrade']['excluded'])
    assert 'other-reason' not in ids
    row = _row(seeded_db, 'pending_events', 'event_id', 'other-reason')
    assert row['hidden_at'] == HIDDEN_AT and row['hidden_reason'] == 'family_noise'


def test_user_scoping_still_works(client, admin_key, seeded_db):
    body = _get(client, admin_key, '&mode=regrade&user=nobody@example.com')
    assert body['regrade']['counts']['scanned'] == 0
    assert _row(seeded_db, 'pending_events', 'event_id',
                ANCHOR_ID)['hidden_at'] == HIDDEN_AT


def test_mode_both_runs_rescue_first_then_regrade(client, admin_key, seeded_db):
    body = _get(client, admin_key, '&mode=both&execute=1')
    assert body['rescue']['total_repairs'] == 1          # the sibling row
    assert _row(seeded_db, 'pending_events', 'event_id',
                'sib')['child_name'] == 'Lucie'
    assert ANCHOR_ID in _ids(body['regrade']['qualifying'])
    assert _row(seeded_db, 'pending_events', 'event_id',
                ANCHOR_ID)['hidden_at'] is None
