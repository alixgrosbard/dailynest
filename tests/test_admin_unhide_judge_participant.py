"""PART 2 of the participant floor — the judge over-drop REMEDIATION.

The merged JUDGE_PARTICIPANT_FLOOR only protects future sends. 1,740 rows were
already hidden with reason 'judge_relevance' across 49 users (incident
2026-08-02). These two endpoints measure and then reverse the subset the floor
would now keep:

  /admin/judge-participant/shadow    read-only measurement, changes nothing
  /admin/unhide-judge-participant    dry-run by default, &execute=1 to un-hide

Every title seeded below is a REAL production row from the incident triage —
the ten confirmed casualties and the three confirmed-correct drops. Both
directions are pinned, plus the four things that must never be touched no matter
what the detector says: a marketing_sender hide, a parent dismissal, any other
hidden_reason, and a row nobody has hidden at all.
"""
import json
import os
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


# The ten REAL casualties (title, child_name, description, sender).
CASUALTIES = [
    ('c1', '4-5YO PreSchool (Co-ed) Gymnastics Class at Precision Gymnastics',
     'Eleanor', 'Your class schedule for the session.',
     'info@precisiongymnastics.com'),
    ('c2', 'Red/White Olympic Finale & Song Fest! (Week 8)', 'Sawyer',
     'Join us for the finale on Friday afternoon.', 'news@daycamp.org'),
    ('c3', 'Junior Camper Cookout #2', 'Sawyer',
     'Junior campers cookout at the pavilion.', 'news@daycamp.org'),
    ('c4', 'Cheers and Tears - Last Day of Camp (Week 8 End)', 'Sawyer',
     'Our last day together. Pickup at noon.', 'news@daycamp.org'),
    ('c5', "Under the Sea Camp / Crazy Carnival Camp / Maui's Mystical Camp / "
     'Mermaid & Pirate Camp - The Little Gym of Spring House',
     'Eleanor', 'Camp themes by week.', 'springhouse@thelittlegym.com'),
    ('c6', 'Flag Football League Season Start', 'Family',
     'First games kick off this weekend.', 'commissioner@youthflagfootball.org'),
    ('c7', 'Fall After School Classes Begin at ECFS Fieldston Lower', 'Eleanor',
     'After school classes begin the week of September 8.',
     'afterschool@ecfs.org'),
    ('c8', '2026 Fall Sunday Club League - Single-A Majors', 'Family',
     'Sunday club league games begin in the fall.', 'league@sundayclub.org'),
    ('c9', 'Week Start - Explorers: Woodworking NORY-lympics', 'Family',
     'This week the Explorers group does woodworking.', 'hello@nory.co'),
    ('c10', 'Masters Week End: Digital Media Innovation', 'Family',
     'Masters group wraps up digital media this week.', 'hello@nory.co'),
]

# The three REAL rows that were CORRECTLY hidden. They must stay hidden.
CORRECT_DROPS = [
    ('j1', 'Meet Susan Skerritt Mayoral Candidate', 'Family',
     'Meet the candidate for mayor at a neighborhood reception.',
     'campaign@skerrittformayor.com'),
    ('j2', "Raebo's Rooftop Bar & Grille Summerfest 2.0", 'Family',
     'Live music, drinks and food on the rooftop all evening.',
     'events@raebos.com'),
    ('j3', 'AM: Budget vote, Hegseth showdown and a crypto breakthrough',
     'Family', 'Your morning briefing: the budget vote, a school funding '
     'fight, and markets.', 'newsletter@newsdigest.com'),
]

FUTURE = '2026-12-08 00:00:00'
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
    uid = 'uid-participant'
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO users (id, email, google_id, timezone) VALUES (?,?,?,?)",
            (uid, 'parent@x.com', 'g', 'America/New_York'))
        for kid_id, nm, school, camp in (
                ('k1', 'Eleanor', 'ECFS Fieldston Lower', ''),
                ('k2', 'Sawyer', '', 'Riverside Day Camp'),
                ('k3', 'Nora', '', 'The Little Gym of Spring House')):
            cur.execute(
                "INSERT INTO children (id, user_id, name, school, camp) "
                "VALUES (?,?,?,?,?)", (kid_id, uid, nm, school, camp))
        conn.commit()

    def _ev(eid, title, child, desc, sender, reason='judge_relevance',
            dt=FUTURE, dismissed=None, hidden_at=HIDDEN_AT):
        with db._connection() as conn:
            conn.execute(
                """INSERT INTO pending_events
                   (event_id, user_id, title, child_name, description,
                    source_sender, start_time, hidden_at, hidden_reason,
                    dismissed_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (eid, uid, title, child, desc, sender, dt,
                 hidden_at if reason else None, reason, dismissed))
            conn.commit()

    def _ac(iid, task, child, reason='judge_relevance', dl='2026-12-08',
            dismissed=None):
        with db._connection() as conn:
            conn.execute(
                """INSERT INTO action_items
                   (item_id, user_id, task, child_name, deadline, hidden_at,
                    hidden_reason, dismissed_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (iid, uid, task, child, dl, HIDDEN_AT, reason, dismissed))
            conn.commit()

    for eid, title, child, desc, sender in CASUALTIES:
        _ev(eid, title, child, desc, sender)
    for eid, title, child, desc, sender in CORRECT_DROPS:
        _ev(eid, title, child, desc, sender)

    # An ACTION casualty — action_items carries the same hidden_reason.
    _ac('a-camp', 'Sign Sawyer up for the camp bus each Friday', 'Sawyer')
    # An ACTION that is genuine junk.
    _ac('a-junk', 'Renew your rooftop bar membership', 'Family')

    # MUST NEVER BE TOUCHED, whatever the detector says. Every one of these
    # titles DOES carry a participation signal, so what stops it is the guard,
    # not a missing signal. (Titles differ only because pending_events has a
    # unique (user, date, title) dedup index.)
    #  - a marketing_sender hide
    _ev('x-mkt', 'Junior Camper Cookout #3', 'Sawyer', 'At the pavilion.',
        'news@daycamp.org', reason='marketing_sender')
    #  - a parent dismissal on a signal-carrying judge_relevance row
    _ev('x-dismissed', 'Flag Football League Practice Start', 'Sawyer',
        'First practice this weekend.', 'commissioner@youthflagfootball.org',
        dismissed='2026-07-21 00:00:00')
    #  - a dismissed ACTION
    _ac('x-dismissed-a', 'Pack Sawyer a snack for camp', 'Sawyer',
        dismissed='2026-07-21 00:00:00')
    #  - some other machine reason
    _ev('x-family-noise', 'Junior Camper Cookout #4', 'Sawyer',
        'At the pavilion.', 'news@daycamp.org', reason='family_noise')
    #  - a ':topic_rematch' child reason (born-hide, out of scope)
    _ev('x-rematch', 'Junior Camper Cookout #5', 'Sawyer', 'At the pavilion.',
        'news@daycamp.org', reason='judge_relevance:topic_rematch')
    #  - a row nobody hid
    _ev('x-visible', 'Junior Camper Cookout #6', 'Sawyer', 'At the pavilion.',
        'news@daycamp.org', reason=None, hidden_at=None)
    #  - a PAST-dated signal carrier (skipped unless &include_past=1)
    _ev('x-past', 'Junior Camper Cookout #7', 'Sawyer', 'At the pavilion.',
        'news@daycamp.org', dt='2026-01-05 00:00:00')
    return db_path, uid


@pytest.fixture
def client(seeded_db, admin_key, monkeypatch):
    import importlib
    import web_server
    monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', '1')
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _state(db_path, table, idcol, idval):
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            f"SELECT hidden_at, hidden_reason, dismissed_at, user_unhidden_at "
            f"FROM {table} WHERE {idcol}=?", (idval,)).fetchone()
    return dict(r) if r else None


def _poll(client, admin_key, url):
    """Kick off a backgrounded run and poll its job token until done."""
    r = client.get(url)
    assert r.status_code == 202, r.data
    token = json.loads(r.data)['job']
    for _ in range(200):
        p = client.get(
            f'/admin/unhide-judge-participant?key={admin_key}&job={token}')
        assert p.status_code == 200
        body = json.loads(p.data)
        if body.get('status') != 'running':
            return body
        time.sleep(0.02)
    raise AssertionError('job never finished')


# ---------------------------------------------------------------------- auth

def test_shadow_404_without_key(client):
    assert client.get('/admin/judge-participant/shadow').status_code == 404


def test_shadow_404_wrong_key(client):
    assert client.get(
        '/admin/judge-participant/shadow?key=wrong').status_code == 404


def test_unhide_404_without_key(client):
    assert client.get('/admin/unhide-judge-participant').status_code == 404


def test_unhide_404_wrong_key(client):
    assert client.get(
        '/admin/unhide-judge-participant?key=wrong&execute=1').status_code == 404


# -------------------------------------------------------------------- shadow

def test_shadow_reports_every_casualty(client, admin_key):
    r = client.get(f'/admin/judge-participant/shadow?key={admin_key}'
                   f'&days=365&limit=2000&email=parent@x.com')
    assert r.status_code == 200
    body = json.loads(r.data)
    ids = {row['id'] for row in body['would_keep']}
    for eid, title, _c, _d, _s in CASUALTIES:
        assert eid in ids, f'casualty not rescued: {title}'
    assert 'a-camp' in ids            # the ACTION casualty
    assert body['would_keep_count'] == len(ids)
    assert body['by_kind']['action'] >= 1


def test_shadow_leaves_the_genuine_junk_out(client, admin_key):
    r = client.get(f'/admin/judge-participant/shadow?key={admin_key}'
                   f'&days=365&limit=2000&email=parent@x.com')
    ids = {row['id'] for row in json.loads(r.data)['would_keep']}
    for jid, title, _c, _d, _s in CORRECT_DROPS:
        assert jid not in ids, f'genuine junk would be resurrected: {title}'
    assert 'a-junk' not in ids


def test_shadow_never_sees_out_of_scope_reasons(client, admin_key):
    r = client.get(f'/admin/judge-participant/shadow?key={admin_key}'
                   f'&days=365&limit=2000&email=parent@x.com')
    ids = {row['id'] for row in json.loads(r.data)['would_keep']}
    for bad in ('x-mkt', 'x-dismissed', 'x-dismissed-a', 'x-family-noise',
                'x-rematch', 'x-visible'):
        assert bad not in ids, bad


def test_shadow_names_the_signal_that_saved_each_row(client, admin_key):
    r = client.get(f'/admin/judge-participant/shadow?key={admin_key}'
                   f'&days=365&limit=2000&email=parent@x.com')
    body = json.loads(r.data)
    by_id = {row['id']: row['reason'] for row in body['would_keep']}
    assert by_id['c1'] == 'attributed_kid'      # row is tagged Eleanor
    assert by_id['c9']                          # unattributed, weak signal
    assert sum(body['by_signal'].values()) == body['would_keep_count']


def test_shadow_skips_past_dated_unless_asked(client, admin_key):
    r = client.get(f'/admin/judge-participant/shadow?key={admin_key}'
                   f'&days=365&limit=2000&email=parent@x.com')
    body = json.loads(r.data)
    assert 'x-past' not in {row['id'] for row in body['would_keep']}
    assert body['skipped_past'] >= 1
    r2 = client.get(f'/admin/judge-participant/shadow?key={admin_key}'
                    f'&days=365&limit=2000&email=parent@x.com&include_past=1')
    assert 'x-past' in {row['id'] for row in json.loads(r2.data)['would_keep']}


def test_shadow_changes_nothing(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    client.get(f'/admin/judge-participant/shadow?key={admin_key}'
               f'&days=365&limit=2000')
    for eid, *_ in CASUALTIES:
        st = _state(db_path, 'pending_events', 'event_id', eid)
        assert st['hidden_at'] is not None
        assert st['user_unhidden_at'] is None
    assert _state(db_path, 'action_items', 'item_id',
                  'a-camp')['hidden_at'] is not None


def test_shadow_404_on_unknown_email(client, admin_key):
    r = client.get(
        f'/admin/judge-participant/shadow?key={admin_key}&email=nobody@x.com')
    assert r.status_code == 404


# ------------------------------------------------- coverage self-reporting
# The founder reads "recovered N" and believes it is complete. A run that
# quietly stopped short of the incident window has to say so in its own output.

def test_days_defaults_to_60_not_30(client, admin_key):
    """The incident opened 2026-06-28. A 30-day default silently misses the
    first days of casualties."""
    body = json.loads(client.get(
        f'/admin/judge-participant/shadow?key={admin_key}').data)
    assert body['days'] == 60
    d = _poll(client, admin_key,
              f'/admin/unhide-judge-participant?key={admin_key}')
    assert d['days'] == 60


def test_shadow_echoes_the_window_it_actually_covered(client, admin_key):
    from database import judge_hide_window_start
    body = json.loads(client.get(
        f'/admin/judge-participant/shadow?key={admin_key}&days=45').data)
    # Same shared helper the query uses, so the stated window cannot drift
    # from the applied one (compare to the minute; the second may tick over).
    assert body['covered_since'][:16] == judge_hide_window_start(45)[:16]


def test_unhide_echoes_the_window_in_both_dry_and_execute(client, admin_key):
    for suffix in ('', '&execute=1'):
        body = _poll(client, admin_key,
                     f'/admin/unhide-judge-participant?key={admin_key}'
                     f'&days=365&limit=2000&email=parent@x.com{suffix}')
        assert body['covered_since']
        assert body['oldest_hidden_at']
        assert body['covers_oldest_hidden_row'] is True


def test_a_run_that_under_covers_says_so(client, admin_key, seeded_db):
    """Every seeded hide is stamped 2026-07-20. A 1-day window cannot reach
    it, and the response has to make that visible rather than reporting a
    confident zero."""
    body = json.loads(client.get(
        f'/admin/judge-participant/shadow?key={admin_key}'
        f'&days=1&email=parent@x.com').data)
    assert body['scanned'] == 0
    assert body['would_keep_count'] == 0
    assert body['oldest_hidden_at'][:10] == '2026-07-20'
    assert body['oldest_hidden_at'] < body['covered_since']
    assert body['covers_oldest_hidden_row'] is False


def test_oldest_hidden_at_ignores_the_window_and_the_junk_rows(seeded_db):
    """It reports the oldest judge_relevance hide that EXISTS — never a
    dismissed row, never another reason."""
    db_path, uid = seeded_db
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        conn.execute("UPDATE pending_events SET hidden_at='2026-06-28 09:00:00' "
                     "WHERE event_id='c1'")
        conn.execute("UPDATE pending_events SET hidden_at='2026-06-01 09:00:00' "
                     "WHERE event_id IN ('x-mkt','x-dismissed')")
        conn.commit()
    assert db.get_oldest_judge_relevance_hidden_at(
        user_id=uid) == '2026-06-28 09:00:00'
    assert db.get_oldest_judge_relevance_hidden_at() == '2026-06-28 09:00:00'


def test_oldest_hidden_at_is_empty_when_there_are_none(db_path):
    from database import Database
    assert Database(db_path).get_oldest_judge_relevance_hidden_at() == ''


def test_window_helper_is_fail_safe(monkeypatch):
    """A bad days value returns '' and the row query then scans nothing,
    rather than silently falling back to all of history."""
    from database import judge_hide_window_start
    assert judge_hide_window_start('not-a-number') == ''
    assert judge_hide_window_start(0)             # clamped to >=1, still valid


# ------------------------------------------------------------------- dry run

def test_dry_run_is_the_default_and_writes_nothing(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    body = _poll(client, admin_key,
                 f'/admin/unhide-judge-participant?key={admin_key}'
                 f'&days=365&limit=2000&email=parent@x.com')
    assert body['dry_run'] is True
    assert body['execute'] is False
    assert body['will_unhide'] == body['candidates'] >= 11
    for eid, *_ in CASUALTIES:
        assert _state(db_path, 'pending_events', 'event_id',
                      eid)['hidden_at'] is not None


def test_dry_run_matches_the_shadow_exactly(client, admin_key):
    """One selector feeds both, so the measurement is of the remediation
    itself, not of a mirror of it."""
    s = json.loads(client.get(
        f'/admin/judge-participant/shadow?key={admin_key}'
        f'&days=365&limit=2000&email=parent@x.com').data)
    d = _poll(client, admin_key,
              f'/admin/unhide-judge-participant?key={admin_key}'
              f'&days=365&limit=2000&email=parent@x.com')
    assert d['candidates'] == s['would_keep_count']
    assert {r['id'] for r in d['rows']} == {r['id'] for r in s['would_keep']}


# ------------------------------------------------------------------- execute

def test_execute_restores_every_casualty(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    body = _poll(client, admin_key,
                 f'/admin/unhide-judge-participant?key={admin_key}'
                 f'&days=365&limit=2000&email=parent@x.com&execute=1')
    assert body['status'] == 'done'
    assert body['unhidden'] == body['candidates']
    for eid, title, _c, _d, _s in CASUALTIES:
        st = _state(db_path, 'pending_events', 'event_id', eid)
        assert st['hidden_at'] is None, title
        assert st['hidden_reason'] is None, title
        assert st['user_unhidden_at'] is not None, title
    ac = _state(db_path, 'action_items', 'item_id', 'a-camp')
    assert ac['hidden_at'] is None and ac['user_unhidden_at'] is not None


def test_execute_leaves_the_genuine_junk_hidden(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    _poll(client, admin_key,
          f'/admin/unhide-judge-participant?key={admin_key}'
          f'&days=365&limit=2000&email=parent@x.com&execute=1')
    for jid, title, _c, _d, _s in CORRECT_DROPS:
        st = _state(db_path, 'pending_events', 'event_id', jid)
        assert st['hidden_at'] is not None, title
        assert st['hidden_reason'] == 'judge_relevance', title
        assert st['user_unhidden_at'] is None, title
    aj = _state(db_path, 'action_items', 'item_id', 'a-junk')
    assert aj['hidden_at'] is not None


def test_execute_never_touches_marketing_dismissed_or_other_reasons(
        client, admin_key, seeded_db):
    db_path, _ = seeded_db
    _poll(client, admin_key,
          f'/admin/unhide-judge-participant?key={admin_key}'
          f'&days=365&limit=2000&email=parent@x.com&execute=1&include_past=1')
    for eid, reason in (('x-mkt', 'marketing_sender'),
                        ('x-family-noise', 'family_noise'),
                        ('x-rematch', 'judge_relevance:topic_rematch')):
        st = _state(db_path, 'pending_events', 'event_id', eid)
        assert st['hidden_at'] is not None, eid
        assert st['hidden_reason'] == reason, eid
        assert st['user_unhidden_at'] is None, eid
    for tbl, col, rid in (('pending_events', 'event_id', 'x-dismissed'),
                          ('action_items', 'item_id', 'x-dismissed-a')):
        st = _state(db_path, tbl, col, rid)
        assert st['dismissed_at'] is not None, rid
        assert st['hidden_at'] is not None, rid
        assert st['user_unhidden_at'] is None, rid


def test_execute_skips_past_dated_by_default(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    body = _poll(client, admin_key,
                 f'/admin/unhide-judge-participant?key={admin_key}'
                 f'&days=365&limit=2000&email=parent@x.com&execute=1')
    assert body['skipped_past'] >= 1
    assert _state(db_path, 'pending_events', 'event_id',
                  'x-past')['hidden_at'] is not None


def test_execute_is_idempotent(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    first = _poll(client, admin_key,
                  f'/admin/unhide-judge-participant?key={admin_key}'
                  f'&days=365&limit=2000&email=parent@x.com&execute=1')
    second = _poll(client, admin_key,
                   f'/admin/unhide-judge-participant?key={admin_key}'
                   f'&days=365&limit=2000&email=parent@x.com&execute=1')
    assert first['unhidden'] >= 11
    # the rows are no longer hidden, so the second pass finds nothing to do
    assert second['candidates'] == 0
    assert second['unhidden'] == 0


def test_execute_refused_while_the_flag_is_off(client, admin_key, monkeypatch,
                                               seeded_db):
    db_path, _ = seeded_db
    import web_server
    monkeypatch.delenv('JUDGE_PARTICIPANT_FLOOR', raising=False)
    r = client.get(f'/admin/unhide-judge-participant?key={admin_key}'
                   f'&days=365&email=parent@x.com&execute=1')
    assert r.status_code == 409
    assert _state(db_path, 'pending_events', 'event_id',
                  'c1')['hidden_at'] is not None
    assert web_server is not None


def test_force_overrides_the_flag_gate(client, admin_key, monkeypatch,
                                       seeded_db):
    db_path, _ = seeded_db
    monkeypatch.delenv('JUDGE_PARTICIPANT_FLOOR', raising=False)
    body = _poll(client, admin_key,
                 f'/admin/unhide-judge-participant?key={admin_key}'
                 f'&days=365&limit=2000&email=parent@x.com&execute=1&force=1')
    assert body['unhidden'] >= 11
    assert _state(db_path, 'pending_events', 'event_id',
                  'c1')['hidden_at'] is None


def test_dry_run_is_allowed_while_the_flag_is_off(client, admin_key, monkeypatch):
    monkeypatch.delenv('JUDGE_PARTICIPANT_FLOOR', raising=False)
    body = _poll(client, admin_key,
                 f'/admin/unhide-judge-participant?key={admin_key}'
                 f'&days=365&limit=2000&email=parent@x.com')
    assert body['dry_run'] is True and body['candidates'] >= 11


def test_unknown_job_token_404s(client, admin_key):
    assert client.get(
        f'/admin/unhide-judge-participant?key={admin_key}'
        f'&job=nope').status_code == 404


# ------------------------------------------------- the store-level guard itself

def test_db_guard_refuses_a_wrong_reason_even_if_asked_directly(seeded_db):
    """The route only ever passes signal-carrying judge_relevance rows, but the
    guard is in the UPDATE's own WHERE so a bad caller cannot get through."""
    db_path, uid = seeded_db
    from database import Database
    db = Database(db_path)
    res = db.unhide_judge_relevance_rows([
        {'kind': 'event', 'id': 'x-mkt', 'user_id': uid, 'title': 'mkt'},
        {'kind': 'event', 'id': 'x-dismissed', 'user_id': uid, 'title': 'dis'},
        {'kind': 'event', 'id': 'x-rematch', 'user_id': uid, 'title': 'rm'},
        {'kind': 'event', 'id': 'nope', 'user_id': uid, 'title': 'gone'},
        {'kind': 'event', 'id': 'c1', 'user_id': 'other-user', 'title': 'c1'},
    ])
    assert res['unhidden'] == 0
    assert res['skipped_wrong_reason'] == 2      # marketing_sender + rematch
    assert res['skipped_dismissed'] == 1
    assert res['skipped_not_found'] == 2         # missing id + wrong user
    assert _state(db_path, 'pending_events', 'event_id',
                  'c1')['hidden_at'] is not None


def test_db_helper_returns_action_rows(seeded_db):
    """Regression: action_items has no source_sender column, so the earlier
    SELECT raised and this helper silently returned EVENTS ONLY."""
    db_path, uid = seeded_db
    from database import Database
    rows = Database(db_path).get_hidden_judge_relevance_rows(
        days=365, limit=500, user_id=uid)
    kinds = {r['kind'] for r in rows}
    assert 'action' in kinds and 'event' in kinds
    a = next(r for r in rows if r['id'] == 'a-camp')
    assert a['description'] == a['title']         # parity with _entity_in
    assert a['date'] == '2026-12-08'
