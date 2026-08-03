"""ITEM-1 REPLAY — /admin/judge/replay-hidden-actions.

After the judge over-drop incident, ~585 ACTION rows remain hidden with reason
'judge_relevance' and NO deterministic participation signal. Sampling showed
~60% real / 40% junk, so they were never blanket-restored: this endpoint feeds
each one through the LIVE judge (the railed prompt once
JUDGE_RELEVANCE_RAILS_ENABLED is on) and, on &execute=1, un-hides the keeps.

Pinned here:
  * the population predicate (hidden_reason='judge_relevance', hidden_at set,
    dismissed_at NULL, done=0, ACTIONS only — never events, never other
    reasons, never other users when scoped),
  * dry-run writes NOTHING,
  * execute un-hides ONLY the keeps (drop + error rows stay hidden),
  * the five write-guards re-checked in the UPDATE's WHERE — a row dismissed
    MID-JOB (after the judge said keep, before the write) is never resurrected,
  * the past-deadline policy: every row is judged and reported, but a keep
    whose deadline already passed is LEFT HIDDEN unless &include_past=1 (the
    "Needs you" block renders up to 3 days past deadline —
    digest_sender.py:12164 -> get_open_decisions grace=3 — so a blanket
    un-hide could resurface stale tasks as overdue),
  * the job-token poll idiom (model calls are backgrounded — 1 gunicorn worker),
  * fail-closed on a missing/wrong ADMIN_KEY,
  * execute refused (409) while the rails flag is off, &force=1 override,
  * resumability: un-hidden keeps leave the predicate; population_remaining is
    RE-QUERIED from the DB, never trusted from the loop counters.

The judge model call is faked at judgment_layer._judge_model_text — the single
model-call point the endpoint is required to use — so these tests cover the
plumbing; verdict quality is proven by the dry-run A/B on real mail.
"""
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


UID = 'uid-replay'
UID2 = 'uid-replay-other'

# Dynamic dates so this file never rots into the latent-hardcoded-date class.
FUTURE_DL = (date.today() + timedelta(days=120)).isoformat()
PAST_DL = (date.today() - timedelta(days=30)).isoformat()

# (item_id, task, child, hidden_at, deadline) — the in-population rows for
# UID. Titles drive the fake judge: JUNK -> drop, BOOM -> raise, COMPRESSME ->
# compress, MIDDISMISS -> dismisses its own row mid-judge when
# TEST_MID_DISMISS=1 (then says show), anything else -> show.
POPULATION = [
    ('r1', 'Register Sawyer for Precision Gymnastics Beginner Girls Class',
     'Sawyer', '2026-07-01 00:00:00', FUTURE_DL),
    ('r2', 'Sign Eleanor up for Fall After School Classes at ECFS',
     'Eleanor', '2026-07-02 00:00:00', FUTURE_DL),
    ('r3', 'COMPRESSME Pack sunscreen for camp week',
     'Sawyer', '2026-07-03 00:00:00', FUTURE_DL),
    ('j1', 'JUNK Renew your rooftop bar membership',
     'Family', '2026-07-04 00:00:00', FUTURE_DL),
    ('j2', 'JUNK RSVP to meet the mayoral candidate',
     'Family', '2026-07-05 00:00:00', FUTURE_DL),
    ('e1', 'BOOM Confirm the tutoring session',
     'Eleanor', '2026-07-06 00:00:00', FUTURE_DL),
    ('mid', 'MIDDISMISS Sign Sawyer up for the camp bus',
     'Sawyer', '2026-07-07 00:00:00', FUTURE_DL),
    # A KEEP whose deadline already passed: judged, reported, but only
    # un-hidden with &include_past=1.
    ('rpast', 'Return the signed permission slip for the aquarium trip',
     'Eleanor', '2026-07-08 00:00:00', PAST_DL),
]
KEEP_IDS = {'r1', 'r2', 'r3', 'mid', 'rpast'}   # show/compress under the fake
STILL_RELEVANT_KEEPS = {'r1', 'r2', 'r3', 'mid'}
PAST_KEEPS = {'rpast'}
DROP_IDS = {'j1', 'j2'}
ERROR_IDS = {'e1'}

HIDDEN_AT = '2026-07-20 00:00:00'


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


@pytest.fixture
def seeded_db(db_path):
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO users (id, email, google_id, timezone) VALUES (?,?,?,?)",
            (UID, 'parent@x.com', 'g1', 'America/New_York'))
        cur.execute(
            "INSERT INTO users (id, email, google_id, timezone) VALUES (?,?,?,?)",
            (UID2, 'neighbor@x.com', 'g2', 'America/New_York'))
        for kid_id, nm in (('k1', 'Eleanor'), ('k2', 'Sawyer')):
            cur.execute(
                "INSERT INTO children (id, user_id, name, school, camp) "
                "VALUES (?,?,?,?,?)", (kid_id, UID, nm, 'ECFS', ''))
        conn.commit()

    def _ac(iid, task, child, uid=UID, reason='judge_relevance',
            hidden_at=HIDDEN_AT, dismissed=None, done=0, deadline=FUTURE_DL):
        with db._connection() as conn:
            conn.execute(
                """INSERT INTO action_items
                   (item_id, user_id, task, child_name, deadline, hidden_at,
                    hidden_reason, dismissed_at, done)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (iid, uid, task, child, deadline,
                 hidden_at, reason, dismissed, done))
            conn.commit()

    for iid, task, child, hat, dl in POPULATION:
        _ac(iid, task, child, hidden_at=hat, deadline=dl)

    # OUT OF THE POPULATION — must never be examined, never be touched:
    #  - a parent dismissal on a judge_relevance hide (dismissal is absolute)
    _ac('x-dismissed', 'Register Sawyer for the swim meet', 'Sawyer',
        dismissed='2026-07-21 00:00:00')
    #  - a completed task (done=1)
    _ac('x-done', 'Register Eleanor for the art show', 'Eleanor', done=1)
    #  - another machine reason
    _ac('x-mkt', 'Register for the toy-store sale', 'Family',
        reason='marketing_sender')
    #  - a ':topic_rematch' child reason (born-hide, out of scope)
    _ac('x-rematch', 'Register Sawyer for the cookout', 'Sawyer',
        reason='judge_relevance:topic_rematch')
    #  - a row nobody hid
    _ac('x-visible', 'Register Sawyer for soccer', 'Sawyer',
        reason=None, hidden_at=None)
    #  - another user's in-population row (scope tests)
    _ac('other-u', 'Register the neighbor kid for chess', 'Family', uid=UID2)
    #  - an EVENT hidden with judge_relevance: this replay is ACTIONS only
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO pending_events
               (event_id, user_id, title, child_name, start_time, hidden_at,
                hidden_reason)
               VALUES (?,?,?,?,?,?,?)""",
            ('x-event', UID, 'Gymnastics Class', 'Sawyer',
             '2026-12-08 00:00:00', HIDDEN_AT, 'judge_relevance'))
        conn.commit()
    return db_path, UID


@pytest.fixture
def fake_judge(monkeypatch, db_path):
    """Patch the SINGLE model-call point. Never touches the network. The
    MIDDISMISS branch simulates a parent dismissing the row between the judge
    verdict and the un-hide write (only when TEST_MID_DISMISS=1, so the plain
    fixtures stay side-effect free)."""
    import judgment_layer

    def _fake(client, model, user_message, caller, user_id=None, kids=None):
        m = re.search(r'^  title: (.*)$', user_message, re.MULTILINE)
        title = m.group(1) if m else ''
        if 'BOOM' in title:
            raise RuntimeError('simulated API failure')
        if 'MIDDISMISS' in title and os.environ.get('TEST_MID_DISMISS') == '1':
            conn = sqlite3.connect(os.environ['DATABASE_PATH'])
            conn.execute(
                "UPDATE action_items SET dismissed_at='2026-08-03 00:00:00' "
                "WHERE item_id='mid'")
            conn.commit()
            conn.close()
        if 'JUNK' in title:
            return ('{"relevance": "drop", "audience": "parent", "kids": [], '
                    '"self_sufficient": true, "reasoning": "adult junk"}')
        if 'COMPRESSME' in title:
            return ('{"relevance": "compress", "audience": "kid", "kids": [], '
                    '"self_sufficient": true, "reasoning": "minor but real"}')
        return ('{"relevance": "show", "audience": "kid", "kids": [], '
                '"self_sufficient": true, "reasoning": "real kid task"}')

    monkeypatch.setattr(judgment_layer, '_judge_model_text', _fake)
    return _fake


@pytest.fixture
def client(seeded_db, admin_key, fake_judge, monkeypatch):
    import importlib
    import web_server
    # The client is never used (the model call is faked above), but the thread
    # constructs it, so a placeholder key must exist.
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key-never-used')
    monkeypatch.setenv('JUDGE_RELEVANCE_RAILS_ENABLED', '1')
    monkeypatch.delenv('JUDGE_VERDICT_CACHE_ENABLED', raising=False)
    monkeypatch.delenv('JUDGE_HAIKU_SHADOW_ENABLED', raising=False)
    monkeypatch.delenv('TEST_MID_DISMISS', raising=False)
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _state(db_path, idval, table='action_items', idcol='item_id'):
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            f"SELECT hidden_at, hidden_reason, dismissed_at, user_unhidden_at "
            f"FROM {table} WHERE {idcol}=?", (idval,)).fetchone()
    return dict(r) if r else None


def _poll(client, admin_key, url):
    r = client.get(url)
    assert r.status_code == 202, r.data
    token = json.loads(r.data)['job']
    for _ in range(400):
        p = client.get(
            f'/admin/judge/replay-hidden-actions?key={admin_key}&job={token}')
        assert p.status_code == 200
        body = json.loads(p.data)
        if body.get('status') != 'running':
            return body
        time.sleep(0.02)
    raise AssertionError('job never finished')


# ---------------------------------------------------------------------- auth

def test_404_without_key(client):
    assert client.get('/admin/judge/replay-hidden-actions').status_code == 404


def test_404_wrong_key(client):
    assert client.get(
        '/admin/judge/replay-hidden-actions?key=wrong&execute=1'
    ).status_code == 404


def test_unknown_job_token_404s(client, admin_key):
    assert client.get(
        f'/admin/judge/replay-hidden-actions?key={admin_key}&job=nope'
    ).status_code == 404


def test_404_on_unknown_email(client, admin_key):
    assert client.get(
        f'/admin/judge/replay-hidden-actions?key={admin_key}&user=nobody@x.com'
    ).status_code == 404


# ----------------------------------------------------------------- predicate

def test_dry_run_examines_exactly_the_population(client, admin_key):
    body = _poll(client, admin_key,
                 f'/admin/judge/replay-hidden-actions?key={admin_key}'
                 f'&user=parent@x.com')
    assert body['status'] == 'done'
    assert body['examined'] == len(POPULATION)
    ids = {row['id'] for row in body['rows']}
    assert ids == {p[0] for p in POPULATION}
    for out in ('x-dismissed', 'x-done', 'x-mkt', 'x-rematch', 'x-visible',
                'x-event', 'other-u'):
        assert out not in ids, out


def test_kickoff_reports_the_population_count(client, admin_key):
    r = client.get(f'/admin/judge/replay-hidden-actions?key={admin_key}'
                   f'&user=parent@x.com')
    assert r.status_code == 202
    assert json.loads(r.data)['population_at_start'] == len(POPULATION)


def test_fleet_scope_includes_every_user(client, admin_key):
    body = _poll(client, admin_key,
                 f'/admin/judge/replay-hidden-actions?key={admin_key}')
    assert body['examined'] == len(POPULATION) + 1     # + the neighbor's row
    assert 'other-u' in {row['id'] for row in body['rows']}
    assert 'neighbor@x.com' in body['per_user']


def test_limit_caps_the_run_oldest_first(client, admin_key):
    body = _poll(client, admin_key,
                 f'/admin/judge/replay-hidden-actions?key={admin_key}'
                 f'&user=parent@x.com&limit=2')
    assert body['examined'] == 2
    assert {row['id'] for row in body['rows']} == {'r1', 'r2'}


# ------------------------------------------------------------------- dry run

def test_dry_run_is_the_default_and_writes_nothing(client, admin_key,
                                                   seeded_db):
    db_path, _ = seeded_db
    body = _poll(client, admin_key,
                 f'/admin/judge/replay-hidden-actions?key={admin_key}'
                 f'&user=parent@x.com')
    assert body['dry_run'] is True and body['execute'] is False
    assert body['will_unhide'] == len(STILL_RELEVANT_KEEPS)
    assert 'unhide_result' not in body
    for iid, *_ in POPULATION:
        st = _state(db_path, iid)
        assert st['hidden_at'] is not None, iid
        assert st['hidden_reason'] == 'judge_relevance', iid
        assert st['user_unhidden_at'] is None, iid


def test_dry_run_reports_verdict_per_row(client, admin_key):
    body = _poll(client, admin_key,
                 f'/admin/judge/replay-hidden-actions?key={admin_key}'
                 f'&user=parent@x.com')
    by_id = {row['id']: row for row in body['rows']}
    assert by_id['r1']['verdict'] == 'show' and by_id['r1']['keep'] is True
    assert by_id['r3']['verdict'] == 'compress' and by_id['r3']['keep'] is True
    assert by_id['j1']['verdict'] == 'drop' and by_id['j1']['keep'] is False
    assert by_id['e1']['verdict'] == 'error' and by_id['e1']['keep'] is False
    assert by_id['r1']['user'] == 'parent@x.com'
    assert by_id['r1']['reason']
    assert by_id['r1']['past_deadline'] is False
    assert by_id['rpast']['past_deadline'] is True
    assert by_id['rpast']['keep'] is True
    assert body['keep'] == len(KEEP_IDS)
    assert body['keep_still_relevant'] == len(STILL_RELEVANT_KEEPS)
    assert body['keep_past_deadline'] == len(PAST_KEEPS)
    assert body['drop'] == len(DROP_IDS)
    assert body['errors'] == len(ERROR_IDS)
    assert body['per_user']['parent@x.com'] == {
        'examined': len(POPULATION), 'keep': len(KEEP_IDS),
        'keep_past_deadline': len(PAST_KEEPS),
        'drop': len(DROP_IDS), 'errors': len(ERROR_IDS)}


# ------------------------------------------------------------------- execute

def test_execute_unhides_only_the_keeps(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    body = _poll(client, admin_key,
                 f'/admin/judge/replay-hidden-actions?key={admin_key}'
                 f'&user=parent@x.com&execute=1')
    assert body['status'] == 'done'
    assert body['unhidden'] == len(STILL_RELEVANT_KEEPS)
    for iid in STILL_RELEVANT_KEEPS:
        st = _state(db_path, iid)
        assert st['hidden_at'] is None, iid
        assert st['hidden_reason'] is None, iid
        assert st['user_unhidden_at'] is not None, iid
    for iid in DROP_IDS | ERROR_IDS | PAST_KEEPS:
        st = _state(db_path, iid)
        assert st['hidden_at'] is not None, iid
        assert st['hidden_reason'] == 'judge_relevance', iid
        assert st['user_unhidden_at'] is None, iid


def test_execute_never_touches_out_of_population_rows(client, admin_key,
                                                      seeded_db):
    db_path, _ = seeded_db
    _poll(client, admin_key,
          f'/admin/judge/replay-hidden-actions?key={admin_key}'
          f'&user=parent@x.com&execute=1')
    for iid, reason in (('x-mkt', 'marketing_sender'),
                        ('x-rematch', 'judge_relevance:topic_rematch')):
        st = _state(db_path, iid)
        assert st['hidden_at'] is not None and st['hidden_reason'] == reason
    st = _state(db_path, 'x-dismissed')
    assert st['hidden_at'] is not None and st['dismissed_at'] is not None
    st = _state(db_path, 'x-done')
    assert st['hidden_at'] is not None
    st = _state(db_path, 'other-u')            # other user: out of &user scope
    assert st['hidden_at'] is not None
    st = _state(db_path, 'x-event', table='pending_events', idcol='event_id')
    assert st['hidden_at'] is not None         # events are out of scope


def test_row_dismissed_mid_job_is_not_unhidden(client, admin_key, seeded_db,
                                               monkeypatch):
    """The judge says keep, but the parent dismissed the row while the job ran.
    The write guard (dismissed_at IS NULL re-checked in the UPDATE's WHERE)
    must win the race — a dismissal is absolute."""
    db_path, _ = seeded_db
    monkeypatch.setenv('TEST_MID_DISMISS', '1')
    body = _poll(client, admin_key,
                 f'/admin/judge/replay-hidden-actions?key={admin_key}'
                 f'&user=parent@x.com&execute=1')
    by_id = {row['id']: row for row in body['rows']}
    assert by_id['mid']['keep'] is True        # the judge DID say keep
    st = _state(db_path, 'mid')
    assert st['dismissed_at'] is not None
    assert st['hidden_at'] is not None         # …but the guard refused the write
    assert st['user_unhidden_at'] is None
    assert body['unhide_result']['skipped_dismissed'] == 1
    assert body['unhidden'] == len(STILL_RELEVANT_KEEPS) - 1


def test_execute_refused_while_rails_are_off(client, admin_key, monkeypatch,
                                             seeded_db):
    db_path, _ = seeded_db
    monkeypatch.delenv('JUDGE_RELEVANCE_RAILS_ENABLED', raising=False)
    r = client.get(f'/admin/judge/replay-hidden-actions?key={admin_key}'
                   f'&user=parent@x.com&execute=1')
    assert r.status_code == 409
    assert _state(db_path, 'r1')['hidden_at'] is not None


def test_force_overrides_the_rails_gate(client, admin_key, monkeypatch,
                                        seeded_db):
    db_path, _ = seeded_db
    monkeypatch.delenv('JUDGE_RELEVANCE_RAILS_ENABLED', raising=False)
    body = _poll(client, admin_key,
                 f'/admin/judge/replay-hidden-actions?key={admin_key}'
                 f'&user=parent@x.com&execute=1&force=1')
    assert body['unhidden'] == len(STILL_RELEVANT_KEEPS)
    assert _state(db_path, 'r1')['hidden_at'] is None


def test_dry_run_is_allowed_while_rails_are_off(client, admin_key, monkeypatch):
    monkeypatch.delenv('JUDGE_RELEVANCE_RAILS_ENABLED', raising=False)
    body = _poll(client, admin_key,
                 f'/admin/judge/replay-hidden-actions?key={admin_key}'
                 f'&user=parent@x.com')
    assert body['dry_run'] is True
    assert body['rails_enabled'] is False


# --------------------------------------------- completion + resumability

def test_population_remaining_is_requeried_from_the_db(client, admin_key,
                                                       seeded_db):
    """Gotcha #1: completion is verified against the DB, never a job's own
    summary."""
    db_path, uid = seeded_db
    body = _poll(client, admin_key,
                 f'/admin/judge/replay-hidden-actions?key={admin_key}'
                 f'&user=parent@x.com&execute=1')
    from database import Database
    direct = Database(db_path).count_hidden_judge_relevance_actions(user_id=uid)
    assert body['population_remaining'] == direct == \
        len(DROP_IDS) + len(ERROR_IDS) + len(PAST_KEEPS)


def test_rerun_resumes_cleanly(client, admin_key):
    """Un-hidden keeps leave the predicate; drop / error / withheld
    past-deadline rows remain and are simply re-examined. A second execute
    writes nothing new."""
    remaining = len(DROP_IDS) + len(ERROR_IDS) + len(PAST_KEEPS)
    first = _poll(client, admin_key,
                  f'/admin/judge/replay-hidden-actions?key={admin_key}'
                  f'&user=parent@x.com&execute=1')
    assert first['unhidden'] == len(STILL_RELEVANT_KEEPS)
    second = _poll(client, admin_key,
                   f'/admin/judge/replay-hidden-actions?key={admin_key}'
                   f'&user=parent@x.com&execute=1')
    assert second['population_at_start'] == remaining
    assert second['examined'] == remaining
    assert second['unhidden'] == 0
    assert second['population_remaining'] == remaining


# ------------------------------------------------- past-deadline policy

def test_past_deadline_keep_is_reported_but_left_hidden(client, admin_key,
                                                        seeded_db):
    """Never silent in either direction: the judge's keep verdict IS reported,
    the row is listed with past_deadline=True, and the policy note says why it
    was not un-hidden — but the default execute must not resurface a task
    whose deadline passed (the Needs-you block renders up to 3 days past)."""
    db_path, _ = seeded_db
    body = _poll(client, admin_key,
                 f'/admin/judge/replay-hidden-actions?key={admin_key}'
                 f'&user=parent@x.com&execute=1')
    assert body['keep_past_deadline'] == len(PAST_KEEPS)
    by_id = {row['id']: row for row in body['rows']}
    assert by_id['rpast']['keep'] is True
    assert by_id['rpast']['past_deadline'] is True
    assert 'include_past' in body['past_deadline_policy']
    st = _state(db_path, 'rpast')
    assert st['hidden_at'] is not None
    assert st['user_unhidden_at'] is None


def test_include_past_unhides_past_deadline_keeps(client, admin_key,
                                                  seeded_db):
    db_path, _ = seeded_db
    body = _poll(client, admin_key,
                 f'/admin/judge/replay-hidden-actions?key={admin_key}'
                 f'&user=parent@x.com&execute=1&include_past=1')
    assert body['include_past'] is True
    assert body['unhidden'] == len(KEEP_IDS)
    st = _state(db_path, 'rpast')
    assert st['hidden_at'] is None
    assert st['user_unhidden_at'] is not None
    # Drops and errors still stay hidden — include_past widens KEEPS only.
    for iid in DROP_IDS | ERROR_IDS:
        assert _state(db_path, iid)['hidden_at'] is not None, iid


# ------------------------------------------- the store-level guard itself

def test_db_guard_refuses_bad_rows_even_if_asked_directly(seeded_db):
    """The route only ever passes judge-kept population rows, but every guard
    lives in the UPDATE's own WHERE so a bad caller cannot get through."""
    db_path, uid = seeded_db
    from database import Database
    db = Database(db_path)
    res = db.unhide_judge_replay_actions([
        {'id': 'x-dismissed', 'user_id': uid, 'title': 'dis'},
        {'id': 'x-done', 'user_id': uid, 'title': 'done'},
        {'id': 'x-mkt', 'user_id': uid, 'title': 'mkt'},
        {'id': 'x-rematch', 'user_id': uid, 'title': 'rm'},
        {'id': 'x-visible', 'user_id': uid, 'title': 'vis'},
        {'id': 'nope', 'user_id': uid, 'title': 'gone'},
        {'id': 'r1', 'user_id': 'other-user', 'title': 'wrong user'},
    ])
    assert res['unhidden'] == 0
    assert res['skipped_dismissed'] == 1
    assert res['skipped_done'] == 1
    assert res['skipped_wrong_reason'] == 2       # x-mkt + x-rematch
    assert res['skipped_already_clear'] == 1      # x-visible
    assert res['skipped_not_found'] == 2          # missing id + wrong user
    assert _state(db_path, 'r1')['hidden_at'] is not None
