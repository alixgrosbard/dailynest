"""/admin/attribution-retro-sweep — retroactive source-coherence / collective /
title-names-both attribution sweep over STORED rows.

Applies the same three parse-time rules that shipped this week to VISIBLE stored
rows (hidden_at IS NULL, dismissed_at IS NULL, future-or-undated):

  1. SOURCE COHERENCE  — one resolved kid across a source's rows adopts onto the
     source's Unknown/Family/blank rows (apply_source_attribution_coherence).
     Anchor: nehaleelaruch's Volleyball email — 'Volleyball Class at JCC' (Family)
     alongside 'Volleyball ... Lyla Ruch' rows -> the Family row adopts Lyla.
  2. COLLECTIVE PHRASES — a source collective phrase ('the girls'/'the kids')
     expands a single/generic tag to the full roster (apply_collective_kids_expansion).
  3. TITLE-NAMES-BOTH  — a title literally naming 2+ registered kids becomes
     those named kids. A sibling NOT in the headline is replaced, not kept
     (Meg Sawyer: Eddie on Charlie+Louie -> Charlie,Louie). A named kid on
     a subset tag still expands (Lyla on Bodie+Lyla -> Bodie,Lyla).

Attribution only: adopt/expand/replace child_name from the headline, never
mutate a title, never hide, never change a date. Key-gated (404). Dry
changes nothing. Execute applies + logs an attribution_corrections row per
move. Idempotent.
"""
import json
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


@pytest.fixture
def admin_key(monkeypatch):
    key = 'test-admin-key-only'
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


# Future date used for every dated row so they pass the future-or-undated gate.
_FUTURE = '2027-07-15 00:00:00'
_FUTURE_DEADLINE = '2027-07-15'
_PAST = '2020-01-01 00:00:00'


def _mk_user(db, uid, email, hh_id=None):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, timezone, household_id) "
            "VALUES (?,?,?,?,?)",
            (uid, email, 'g-' + uid, 'America/New_York', hh_id))
        conn.commit()


def _ev(db, uid, eid, title, child, subj='', desc='', gm='gm-e',
        start=_FUTURE, hidden=False, dismissed=False):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO pending_events (event_id, user_id, title, description, "
            "start_time, child_name, source_subject, source_email_id, "
            "hidden_at, dismissed_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (eid, uid, title, desc, start, child, subj, gm,
             '2026-01-01' if hidden else None,
             '2026-01-01' if dismissed else None))
        conn.commit()


def _ac(db, uid, iid, task, child, subj='', gm='gm-a',
        deadline=_FUTURE_DEADLINE, hidden=False, dismissed=False):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO action_items (item_id, user_id, task, child_name, "
            "deadline, source_subject, source_email_id, hidden_at, dismissed_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (iid, uid, task, child, deadline, subj, gm,
             '2026-01-01' if hidden else None,
             '2026-01-01' if dismissed else None))
        conn.commit()


@pytest.fixture
def seeded_db(db_path):
    """A single 2-kid household (Neha: Bodie + Lyla) with all rule shapes."""
    from database import Database
    db = Database(db_path)
    uid = 'uid-neha'
    _mk_user(db, uid, 'neha@x.com')
    db.add_child(uid, 'Bodie')
    db.add_child(uid, 'Lyla')

    # ---- Rule 1: SOURCE COHERENCE ----
    # One source resolves exactly Lyla (two 'Lyla Ruch' rows); the generic JCC
    # class row adopts Lyla. Source names no other kid, not all-school.
    _ev(db, uid, 'r1-class', 'Volleyball Class - Tuesdays at JCC', 'Family',
        subj='Volleyball at Marlene Meyerson JCC', gm='src-volleyball')
    _ev(db, uid, 'r1-begin', 'Volleyball Class (7-9 Years) begins - Lyla Ruch',
        'Lyla', subj='Volleyball at Marlene Meyerson JCC', gm='src-volleyball')
    _ev(db, uid, 'r1-end', 'Volleyball Class (7-9 Years) ends - Lyla Ruch',
        'Lyla', subj='Volleyball at Marlene Meyerson JCC', gm='src-volleyball')

    # ---- Rule 1 GUARD: two kids resolved in one source -> left entirely alone.
    _ev(db, uid, 'r1g-b', 'Swim lesson for Bodie', 'Bodie',
        subj='Pool schedule', gm='src-twokid')
    _ev(db, uid, 'r1g-l', 'Swim lesson for Lyla', 'Lyla',
        subj='Pool schedule', gm='src-twokid')
    _ev(db, uid, 'r1g-gen', 'Bring a towel to the pool', 'Family',
        subj='Pool schedule', gm='src-twokid')

    # ---- Rule 1 GUARD: no kid resolved anywhere -> untouched (Southampton).
    _ev(db, uid, 'r1n-a', 'Watch for transportation details for your child',
        'Family', subj='Southampton transport', gm='src-notransport')
    _ev(db, uid, 'r1n-b', 'Save the transport email address to prevent spam',
        'Unknown', subj='Southampton transport', gm='src-notransport')

    # ---- Rule 1 GUARD: all-school row in a single-kid source stays Family.
    _ev(db, uid, 'r1as-kid', "Lyla's class picture day", 'Lyla',
        subj='School news', gm='src-allschool')
    _ev(db, uid, 'r1as-gen', 'All School Field Day', 'Family',
        subj='School news', gm='src-allschool')

    # ---- Rule 3: TITLE-NAMES-BOTH ----
    # Title names both kids, tagged to one -> expand to the named set.
    _ac(db, uid, 'r3-med', 'Submit medical form for Bodie and Lyla to camp',
        'Lyla', subj='Camp forms', gm='src-med')

    # ---- Rule 3 GUARD: title names ONE kid only -> untouched.
    _ac(db, uid, 'r3g-one', "Pay Lyla's tuition balance", 'Lyla',
        subj='Tuition', gm='src-tuition')

    return db_path, uid


@pytest.fixture
def client(seeded_db, admin_key):
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _kid(db_path, table, idcol, idval):
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            f"SELECT child_name FROM {table} WHERE {idcol}=?", (idval,)).fetchone()
    return r['child_name'] if r else None


def _dry(client, admin_key, user='neha@x.com'):
    r = client.get(f'/admin/attribution-retro-sweep?key={admin_key}&user={user}')
    assert r.status_code == 200
    return json.loads(r.data)


def _moves_by_id(body):
    out = {}
    for res in body['results']:
        for mv in res['moves']:
            out[mv['id']] = mv
    return out


# ----- auth -----

def test_404_without_key(client):
    assert client.get(
        '/admin/attribution-retro-sweep?user=neha@x.com').status_code == 404


def test_404_wrong_key(client):
    assert client.get(
        '/admin/attribution-retro-sweep?key=wrong&user=neha@x.com'
    ).status_code == 404


def test_400_without_user(client, admin_key):
    assert client.get(
        f'/admin/attribution-retro-sweep?key={admin_key}').status_code == 400


# ----- rule 1: source coherence -----

def test_rule1_generic_row_adopts_resolved_kid(client, admin_key):
    body = _dry(client, admin_key)
    assert body['dry_run'] is True
    assert body['correction_source'] == 'retro_coherence'
    mv = _moves_by_id(body)
    assert 'r1-class' in mv
    assert mv['r1-class']['before_kid'] == 'Family'
    assert mv['r1-class']['after_kid'] == 'Lyla'
    assert mv['r1-class']['rule'] == 'source_coherence'


def test_rule1_two_kid_source_untouched(client, admin_key):
    mv = _moves_by_id(_dry(client, admin_key))
    # The generic 'towel' row in a source that resolves BOTH Bodie and Lyla is
    # never adopted (the source legitimately splits).
    assert 'r1g-gen' not in mv


def test_rule1_no_resolved_kid_untouched(client, admin_key):
    mv = _moves_by_id(_dry(client, admin_key))
    assert 'r1n-a' not in mv
    assert 'r1n-b' not in mv


def test_rule1_all_school_row_stays_family(client, admin_key):
    mv = _moves_by_id(_dry(client, admin_key))
    # 'All School Field Day' in a Lyla-resolved source must NOT adopt Lyla.
    assert 'r1as-gen' not in mv


# ----- rule 3: title-names-both -----

def test_rule3_title_names_both_expands(client, admin_key):
    mv = _moves_by_id(_dry(client, admin_key))
    assert 'r3-med' in mv
    assert mv['r3-med']['before_kid'] == 'Lyla'
    # Roster order: Bodie was added first.
    assert mv['r3-med']['after_kid'] == 'Bodie,Lyla'
    assert mv['r3-med']['rule'] == 'title_names_both'


def test_rule3_single_named_kid_untouched(client, admin_key):
    mv = _moves_by_id(_dry(client, admin_key))
    assert 'r3g-one' not in mv


def test_rule3_wrong_sibling_is_replaced_not_kept(db_path, admin_key):
    """Meg Sawyer: title names Charlie+Louie, pill Eddie -> Charlie,Louie.

    The old additive-keep would have written Eddie,Charlie,Louie.
    """
    from database import Database
    db = Database(db_path)
    uid = 'uid-meg-sawyer'
    _mk_user(db, uid, 'meg-sawyer@x.com')
    db.add_child(uid, 'Charlie')
    db.add_child(uid, 'Louie')
    db.add_child(uid, 'Eddie')
    _ac(db, uid, 'sawyer',
        'Register Charlie and/or Louie for ECFS fall after school programs',
        'Eddie', subj='Sawyer after school', gm='src-sawyer')

    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    c = web_server.app.test_client()
    body = json.loads(
        c.get(f'/admin/attribution-retro-sweep?key={admin_key}'
              '&user=meg-sawyer@x.com').data)
    mv = _moves_by_id(body)
    assert 'sawyer' in mv
    assert mv['sawyer']['before_kid'] == 'Eddie'
    assert mv['sawyer']['after_kid'] == 'Charlie,Louie'
    assert 'Eddie' not in mv['sawyer']['after_kid']
    assert mv['sawyer']['rule'] == 'title_names_both'


# ----- dry mutates nothing -----

def test_dry_changes_nothing(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    _dry(client, admin_key)
    assert _kid(db_path, 'pending_events', 'event_id', 'r1-class') == 'Family'
    assert _kid(db_path, 'action_items', 'item_id', 'r3-med') == 'Lyla'


# ----- execute applies + logs -----

def test_execute_applies_and_logs(client, admin_key, seeded_db):
    db_path, uid = seeded_db
    r = client.get(
        f'/admin/attribution-retro-sweep?key={admin_key}&user=neha@x.com&execute=1')
    assert r.status_code == 200
    body = json.loads(r.data)
    assert body['execute'] is True
    # Both moves applied.
    assert _kid(db_path, 'pending_events', 'event_id', 'r1-class') == 'Lyla'
    assert _kid(db_path, 'action_items', 'item_id', 'r3-med') == 'Bodie,Lyla'
    # Guards stayed put.
    assert _kid(db_path, 'pending_events', 'event_id', 'r1g-gen') == 'Family'
    assert _kid(db_path, 'pending_events', 'event_id', 'r1as-gen') == 'Family'
    assert _kid(db_path, 'action_items', 'item_id', 'r3g-one') == 'Lyla'
    # One attribution_corrections row per move, field_changed=child_name.
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM attribution_corrections WHERE user_id=? "
            "ORDER BY item_id", (uid,)).fetchall()
    by_item = {r['item_id']: r for r in rows}
    assert 'r1-class' in by_item
    assert by_item['r1-class']['field_changed'] == 'child_name'
    assert by_item['r1-class']['from_value'] == 'Family'
    assert by_item['r1-class']['to_value'] == 'Lyla'
    assert by_item['r3-med']['from_value'] == 'Lyla'
    assert by_item['r3-med']['to_value'] == 'Bodie,Lyla'
    assert by_item['r1-class']['sender_lock_applied'] == 0


def test_execute_is_idempotent(client, admin_key, seeded_db):
    db_path, uid = seeded_db
    # First execute applies the moves.
    client.get(
        f'/admin/attribution-retro-sweep?key={admin_key}&user=neha@x.com&execute=1')
    # Second run finds nothing new (rows already correct).
    r2 = client.get(
        f'/admin/attribution-retro-sweep?key={admin_key}&user=neha@x.com&execute=1')
    body2 = json.loads(r2.data)
    assert body2['total_proposed_moves'] == 0
    # No new corrections logged.
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        n = conn.execute(
            "SELECT count(*) FROM attribution_corrections WHERE user_id=?",
            (uid,)).fetchone()[0]
    # Only the two moves from the first run.
    assert n == 2


# ----- hidden / dismissed / past rows never touched -----

def test_hidden_and_dismissed_rows_never_touched(db_path, admin_key):
    from database import Database
    db = Database(db_path)
    uid = 'uid-h'
    _mk_user(db, uid, 'h@x.com')
    db.add_child(uid, 'Bodie')
    db.add_child(uid, 'Lyla')
    # A perfect rule-1 source, but the generic row is HIDDEN -> must stay put.
    _ev(db, uid, 'h-resolved', 'Volleyball - Lyla Ruch', 'Lyla',
        subj='Volleyball at JCC', gm='src-h')
    _ev(db, uid, 'h-hidden', 'Volleyball Class at JCC', 'Family',
        subj='Volleyball at JCC', gm='src-h', hidden=True)
    # A perfect rule-3 action, but DISMISSED -> must stay put.
    _ac(db, uid, 'h-dismissed', 'Form for Bodie and Lyla', 'Lyla',
        subj='Forms', gm='src-hd', dismissed=True)
    # A perfect rule-3 action, but PAST deadline -> must stay put.
    _ac(db, uid, 'h-past', 'Form for Bodie and Lyla', 'Lyla',
        subj='Forms', gm='src-hp', deadline='2020-01-01')

    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    c = web_server.app.test_client()
    r = c.get(
        f'/admin/attribution-retro-sweep?key={admin_key}&user=h@x.com&execute=1')
    body = json.loads(r.data)
    ids = {mv['id'] for res in body['results'] for mv in res['moves']}
    assert 'h-hidden' not in ids
    assert 'h-dismissed' not in ids
    assert 'h-past' not in ids
    assert _kid(db_path, 'pending_events', 'event_id', 'h-hidden') == 'Family'
    assert _kid(db_path, 'action_items', 'item_id', 'h-dismissed') == 'Lyla'
    assert _kid(db_path, 'action_items', 'item_id', 'h-past') == 'Lyla'


# ----- undated (TBD) rows ARE swept -----

def test_undated_tbd_rows_are_in_scope(db_path, admin_key):
    from database import Database
    db = Database(db_path)
    uid = 'uid-tbd'
    _mk_user(db, uid, 'tbd@x.com')
    db.add_child(uid, 'Bodie')
    db.add_child(uid, 'Lyla')
    _ev(db, uid, 'tbd-resolved', 'Party - Lyla Ruch', 'Lyla',
        subj='Party', gm='src-tbd', start='TBD')
    _ev(db, uid, 'tbd-generic', 'Party at the JCC', 'Family',
        subj='Party', gm='src-tbd', start='TBD')

    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    c = web_server.app.test_client()
    body = json.loads(c.get(
        f'/admin/attribution-retro-sweep?key={admin_key}&user=tbd@x.com').data)
    ids = {mv['id'] for res in body['results'] for mv in res['moves']}
    assert 'tbd-generic' in ids


# ----- single-kid household is a no-op -----

def test_single_kid_household_noop(db_path, admin_key):
    from database import Database
    db = Database(db_path)
    uid = 'uid-solo'
    _mk_user(db, uid, 'solo@x.com')
    db.add_child(uid, 'Bodie')
    _ac(db, uid, 'solo-a', 'Form for Bodie and Charlie', 'Family',
        subj='Forms', gm='src-solo')

    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    c = web_server.app.test_client()
    body = json.loads(c.get(
        f'/admin/attribution-retro-sweep?key={admin_key}&user=solo@x.com').data)
    assert body['total_proposed_moves'] == 0


# ----- 3+ kid household: collective 'the girls' is a no-op, 'the kids' expands -----

def test_three_kid_household_gendered_collective_noop(db_path, admin_key):
    from database import Database
    db = Database(db_path)
    uid = 'uid-3k'
    _mk_user(db, uid, '3k@x.com')
    db.add_child(uid, 'Ari')
    db.add_child(uid, 'Levi')
    db.add_child(uid, 'Mia')
    # 'the girls' in a 3-kid household is NOT provably all kids -> no expansion.
    _ac(db, uid, '3k-girls', 'Dahlia to babysit the girls', 'Ari',
        subj='Sitter for the girls this weekend', gm='src-girls')
    # 'the kids' means ALL kids in any 2+-kid household -> expands to the roster.
    _ac(db, uid, '3k-kids', 'Dahlia to babysit the kids', 'Ari',
        subj='Sitter for the kids this weekend', gm='src-kids')

    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    c = web_server.app.test_client()
    body = json.loads(c.get(
        f'/admin/attribution-retro-sweep?key={admin_key}&user=3k@x.com').data)
    mv = {m['id']: m for res in body['results'] for m in res['moves']}
    assert '3k-girls' not in mv                       # gendered -> no-op in 3-kid
    assert '3k-kids' in mv
    assert mv['3k-kids']['after_kid'] == 'Ari,Levi,Mia'
    assert mv['3k-kids']['rule'] == 'collective_kids'


# ----- rule 2: collective phrase in a 2-kid household -----

def test_rule2_collective_phrase_expands_two_kid(db_path, admin_key):
    from database import Database
    db = Database(db_path)
    uid = 'uid-2k'
    _mk_user(db, uid, '2k@x.com')
    db.add_child(uid, 'Bodie')
    db.add_child(uid, 'Lyla')
    # 'the girls' in a 2-kid household counts as all kids.
    _ac(db, uid, '2k-girls', 'Sitter to watch the girls', 'Lyla',
        subj='Babysitter for the girls Saturday', gm='src-2k')

    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    c = web_server.app.test_client()
    body = json.loads(c.get(
        f'/admin/attribution-retro-sweep?key={admin_key}&user=2k@x.com').data)
    mv = {m['id']: m for res in body['results'] for m in res['moves']}
    assert '2k-girls' in mv
    assert mv['2k-girls']['after_kid'] == 'Bodie,Lyla'
    assert mv['2k-girls']['rule'] == 'collective_kids'


# ----- user=all sweeps every household -----

def test_user_all_sweeps_multiple(db_path, admin_key):
    from database import Database
    db = Database(db_path)
    for tag in ('a', 'b'):
        uid = f'uid-all-{tag}'
        _mk_user(db, uid, f'{tag}@x.com')
        db.add_child(uid, 'Bodie')
        db.add_child(uid, 'Lyla')
        _ev(db, uid, f'{tag}-res', 'Class - Lyla Ruch', 'Lyla',
            subj='Class at JCC', gm=f'src-{tag}')
        _ev(db, uid, f'{tag}-gen', 'Class at JCC', 'Family',
            subj='Class at JCC', gm=f'src-{tag}')

    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    c = web_server.app.test_client()
    body = json.loads(c.get(
        f'/admin/attribution-retro-sweep?key={admin_key}&user=all&execute=1').data)
    assert body['scope'] == 'all'
    assert body['users_with_moves'] == 2
    assert _kid(db_path, 'pending_events', 'event_id', 'a-gen') == 'Lyla'
    assert _kid(db_path, 'pending_events', 'event_id', 'b-gen') == 'Lyla'
