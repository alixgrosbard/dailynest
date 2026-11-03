"""/admin/retro-replay — the READ-ONLY family_noise retroactivity report.

Every content filter runs at PARSE time and never re-judges a stored row, so a
fix repairs nothing already hidden. This endpoint reports which currently-hidden
`family_noise` rows the CURRENT rules would no longer hide. It has NO execute
path by construction; un-hiding is a founder decision made on this output.

What is pinned here:
  - a row whose attribution has since improved lands in would_keep
  - each would_keep row says whether it was a hard-fence 'keep' or an
    'unsure' that production would still send to the residue AI pass
  - the response states the two accuracy caveats in every reply: action_items
    stores no sender (so the sender-keyed rules no-op on to-do rows), and
    still_family_attributed also covers rows that never got a kid's name
  - the four exclusion reasons, each on its own specimen
  - the parent-decision-final guard lives in SQL: a dismissed row and a
    user-unhidden row never reach the per-row logic (they are not even scanned)
  - reason=grade_mismatch is refused and points at the existing sweep
  - &execute=1 is refused and writes nothing
  - flag OFF 404s like any other admin route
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


UID = 'uid-retro'
EMAIL = 'parent@example.test'
HIDDEN_AT = '2026-06-23 09:00:00'
FUTURE = '2099-12-08 00:00:00'
PAST = '2020-01-05 00:00:00'


@pytest.fixture
def admin_key(monkeypatch):
    key = 'test-admin-key-retro'
    monkeypatch.setenv('ADMIN_KEY', key)
    monkeypatch.setenv('RETRO_REPLAY_ENABLED', '1')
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


def _ev(db, eid, title, child, when_=FUTURE, reason='family_noise',
        hidden_at=HIDDEN_AT, dismissed=None, unhidden=None, desc='',
        sender='office@school.org', subject=None, activity_type=None):
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO pending_events
               (event_id, user_id, title, child_name, description, start_time,
                hidden_at, hidden_reason, dismissed_at, user_unhidden_at,
                source_sender, source_subject, activity_type)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (eid, UID, title, child, desc, when_, hidden_at, reason, dismissed,
             unhidden, sender, subject if subject is not None else title,
             activity_type))
        conn.commit()


def _ac(db, iid, task, child, deadline='2099-12-08', reason='family_noise',
        dismissed=None, unhidden=None):
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO action_items
               (item_id, user_id, task, child_name, deadline, hidden_at,
                hidden_reason, dismissed_at, user_unhidden_at, source_subject)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (iid, UID, task, child, deadline, HIDDEN_AT, reason, dismissed,
             unhidden, task))
        conn.commit()


@pytest.fixture
def seeded_db(db_path):
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO users (id, email, google_id, timezone, is_active) "
            "VALUES (?,?,?,?,1)", (UID, EMAIL, 'g', 'America/New_York'))
        cur.execute(
            "INSERT INTO children (id, user_id, name, school) VALUES (?,?,?,?)",
            ('k-1', UID, 'Rosie', 'Maple Lower School'))
        conn.commit()

    # FLIPS TO KEEP: attribution has since improved to a registered kid, plain
    # school logistics, future-dated, no promo language, no festival signals.
    _ev(db, 'keep-1', 'Bring a labeled water bottle for field day', 'Rosie')
    # A second survivor on the ACTION table (proves the aliased shape works).
    _ac(db, 'keep-2', 'Return the signed swim consent form', 'Rosie')
    # STILL FAMILY-ATTRIBUTED: the hide's own precondition still holds.
    _ev(db, 'excl-family', 'Community potluck sign-up', 'Family')
    _ev(db, 'excl-unknown', 'Spring session begins', 'Unknown')
    # PAST-DATED.
    _ev(db, 'excl-past', 'Bring a labeled water bottle for field day', 'Rosie',
        when_=PAST)
    # ENTERTAINMENT FESTIVAL: two distinct signal types, no kid/school context.
    _ev(db, 'excl-fest', 'Flog Gnaw Carnival: presale passes', 'Rosie',
        desc='General admission and VIP passes on presale now.',
        sender='noreply@tickets.test', subject='Carnival presale')
    # DETERMINISTIC DROP: registration-promo language in the title.
    _ev(db, 'excl-det', 'Now booking fall studio sessions', 'Rosie')
    # PARENT DECISIONS ARE FINAL — neither of these may be scanned at all.
    _ev(db, 'parent-dismissed', 'Bring a labeled bottle for field day', 'Rosie',
        dismissed='2026-06-24 10:00:00')
    _ev(db, 'parent-unhidden', 'Bring a labeled bottle for picnic day', 'Rosie',
        unhidden='2026-06-25 10:00:00')
    _ac(db, 'parent-dismissed-a', 'Return the signed form', 'Rosie',
        dismissed='2026-06-24 10:00:00')
    _ac(db, 'parent-unhidden-a', 'Return the picnic form', 'Rosie',
        unhidden='2026-06-25 10:00:00')
    # A DIFFERENT hidden_reason — out of scope by construction.
    _ev(db, 'other-reason', 'Class V potluck', 'Rosie', reason='grade_mismatch')
    # NOT hidden at all.
    _ev(db, 'not-hidden', 'Visible already', 'Rosie', hidden_at=None,
        reason=None)
    # A name that reads like a kid but is not registered.
    _ev(db, 'unregistered-kid', 'Bring a labeled water bottle', 'Margo')
    return db_path


@pytest.fixture
def client(seeded_db, admin_key):
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _get(client, admin_key, qs='&reason=family_noise', expect=200):
    r = client.get(f'/admin/retro-replay?key={admin_key}{qs}')
    assert r.status_code == expect, r.data
    return json.loads(r.data)


def _ids(bucket):
    return {row['id'] for row in bucket}


def _by_id(bucket):
    return {row['id']: row for row in bucket}


def _snapshot(db_path):
    with neutral_connect_path(db_path) as conn:
        evs = conn.execute(
            "SELECT event_id, hidden_at, hidden_reason, dismissed_at, "
            "user_unhidden_at, child_name FROM pending_events "
            "ORDER BY event_id").fetchall()
        acs = conn.execute(
            "SELECT item_id, hidden_at, hidden_reason, dismissed_at, "
            "user_unhidden_at, child_name FROM action_items "
            "ORDER BY item_id").fetchall()
    return list(evs), list(acs)


# --- the report ------------------------------------------------------------

def test_row_with_improved_attribution_flips_to_keep(client, admin_key):
    out = _get(client, admin_key)
    assert out['dry_run'] is True
    assert out['reason'] == 'family_noise'
    keep = _ids(out['would_keep'])
    assert 'keep-1' in keep
    assert 'keep-2' in keep, 'the action_items arm must survive the alias shape'
    assert out['counts']['would_keep'] == len(out['would_keep'])


def test_still_family_attributed_excluded(client, admin_key):
    out = _get(client, admin_key)
    excl = _by_id(out['excluded'])
    assert excl['excl-family']['excluded_reason'] == 'still_family_attributed'
    assert excl['excl-unknown']['excluded_reason'] == 'still_family_attributed'
    assert out['counts']['still_family_attributed'] == 2


def test_past_dated_excluded_and_include_past_widens(client, admin_key):
    out = _get(client, admin_key)
    assert _by_id(out['excluded'])['excl-past']['excluded_reason'] == 'past_dated'
    assert out['counts']['past_dated'] == 1
    wide = _get(client, admin_key, '&reason=family_noise&include_past=1')
    assert wide['counts']['past_dated'] == 0
    assert 'excl-past' in _ids(wide['would_keep'])


def test_entertainment_festival_excluded(client, admin_key):
    out = _get(client, admin_key)
    assert _by_id(out['excluded'])['excl-fest']['excluded_reason'] == \
        'entertainment_festival'
    assert out['counts']['entertainment_festival'] == 1


def test_deterministic_drop_excluded(client, admin_key):
    out = _get(client, admin_key)
    assert _by_id(out['excluded'])['excl-det']['excluded_reason'] == \
        'deterministic_drop'
    assert out['counts']['deterministic_drop'] == 1


def test_kid_is_registered_distinguishes_unknown_names(client, admin_key):
    out = _get(client, admin_key)
    rows = _by_id(out['would_keep'])
    assert rows['keep-1']['kid_is_registered'] is True
    assert rows['unregistered-kid']['kid_is_registered'] is False


def test_founder_line_hint_is_advisory(client, admin_key):
    out = _get(client, admin_key)
    rows = _by_id(out['would_keep'])
    assert rows['keep-1']['founder_line_hint'] == 'logistics'
    # The hint reads description + subject, which the title-only deterministic
    # promo drop never sees, so a survivor can still be flagged.
    assert set(r['founder_line_hint'] for r in out['would_keep']) <= {
        'open_invitation', 'logistics', 'unclassified'}


def test_hint_flags_open_invitation_in_the_description(client, admin_key,
                                                      seeded_db):
    from database import Database
    _ev(Database(seeded_db), 'promo-desc', 'Summer session', 'Rosie',
        desc='Spots are filling fast, reserve your spot today.')
    out = _get(client, admin_key)
    assert _by_id(out['would_keep'])['promo-desc']['founder_line_hint'] == \
        'open_invitation'


def test_would_keep_rows_carry_their_deterministic_verdict(client, admin_key):
    """'keep' (a hard fence matched) and 'unsure' (passed the deterministic
    drops but production would still route it to the residue AI pass) are both
    would_keep members. Reporting them as one number overstates the report's
    confidence, so each row says which it is."""
    out = _get(client, admin_key)
    rows = _by_id(out['would_keep'])
    # 'field day' is an all-school title → hard fence → definitely kept.
    assert rows['keep-1']['deterministic_verdict'] == 'keep'
    # A plain consent-form to-do matches no fence and no drop → still AI-judged.
    assert rows['keep-2']['deterministic_verdict'] == 'unsure'
    assert {r['deterministic_verdict'] for r in out['would_keep']} <= {
        'keep', 'unsure'}, 'a dropped row must never reach would_keep'


def test_verdict_counts_split_would_keep_and_always_appear(client, admin_key):
    out = _get(client, admin_key)
    c = out['counts']
    assert c['would_keep_keep'] + c['would_keep_unsure'] == c['would_keep']
    assert c['would_keep_keep'] >= 1 and c['would_keep_unsure'] >= 1, \
        'the fixtures must contain both kinds or this pins nothing'
    for k in ('would_keep_keep', 'would_keep_unsure'):
        assert k in _get(client, admin_key,
                         '&reason=family_noise&user=nobody@example.test')['counts']


def test_action_items_sender_gap_is_stated_in_every_response(client, admin_key):
    """action_items has no source_sender column, so the sender-keyed rules
    no-op on to-do rows while applying normally to events. The note must be
    present even on a run that surfaced no action_items at all."""
    out = _get(client, admin_key)
    note = out['action_items_note']
    assert 'no stored sender' in note
    assert 'marketing-domain' in note and 'camp-sender' in note
    empty = _get(client, admin_key,
                 '&reason=family_noise&user=nobody@example.test')
    assert empty['counts']['scanned'] == 0
    assert empty['action_items_note'] == note
    # And on the arm where it actually bites.
    assert any(r['kind'] == 'action' for r in out['would_keep'])
    assert all(r['source_sender'] == '' for r in out['would_keep']
               if r['kind'] == 'action')


def test_still_family_attributed_note_covers_the_never_named_case(
        client, admin_key):
    """The bucket also holds rows that never got a kid's name, not only rows
    labeled Family. The label must not read as 'definitely attributed'."""
    out = _get(client, admin_key)
    note = out['still_family_attributed_note']
    assert 'never got' in note
    assert 'does not mean attribution regressed' in note.lower()
    # The rows themselves still carry the real value, which is what makes this
    # a labeling fix rather than a data fix.
    excl = _by_id(out['excluded'])
    assert excl['excl-unknown']['child_name'] == 'Unknown'
    assert excl['excl-family']['child_name'] == 'Family'


def test_note_explains_the_two_verdicts(client, admin_key):
    note = _get(client, admin_key)['note']
    assert 'deterministic_verdict' in note
    assert 'residue' in note


def test_non_iso_date_is_not_treated_as_past(client, admin_key, seeded_db):
    """past_dated is a string compare on a YYYY-MM-DD prefix. A stored date in
    another shape sorts below every real date, so it used to land in past_dated
    for the wrong reason."""
    from database import Database
    _ev(Database(seeded_db), 'odd-date', 'Bring a labeled water bottle',
        'Rosie', when_='Friday, June 12')
    out = _get(client, admin_key)
    assert 'odd-date' not in {r['id'] for r in out['excluded']
                              if r['excluded_reason'] == 'past_dated'}
    assert 'odd-date' in _ids(out['would_keep'])
    # A real ISO past date still excludes.
    assert _by_id(out['excluded'])['excl-past']['excluded_reason'] == 'past_dated'


def test_by_account_and_scanned_counts(client, admin_key):
    out = _get(client, admin_key)
    assert out['by_account'] == [
        {'user': EMAIL, 'would_keep': out['counts']['would_keep'],
         'excluded': len(out['excluded'])}]
    assert out['counts']['scanned'] == (
        out['counts']['would_keep'] + len(out['excluded']))


def test_user_filter_scopes_to_one_account(client, admin_key):
    out = _get(client, admin_key, f'&reason=family_noise&user={EMAIL}')
    assert out['user'] == EMAIL
    assert out['counts']['scanned'] > 0
    none = _get(client, admin_key, '&reason=family_noise&user=nobody@example.test')
    assert none['counts']['scanned'] == 0
    assert none['by_account'] == []


# --- parent decisions are final, enforced in SQL ---------------------------

def test_parent_touched_rows_are_never_scanned(client, admin_key):
    out = _get(client, admin_key)
    seen = _ids(out['would_keep']) | _ids(out['excluded'])
    for rid in ('parent-dismissed', 'parent-unhidden', 'parent-dismissed-a',
                'parent-unhidden-a'):
        assert rid not in seen, f'{rid} reached the per-row logic'


def test_other_reasons_and_visible_rows_are_out_of_scope(client, admin_key):
    out = _get(client, admin_key)
    seen = _ids(out['would_keep']) | _ids(out['excluded'])
    assert 'other-reason' not in seen
    assert 'not-hidden' not in seen


# --- refusals ---------------------------------------------------------------

def test_grade_mismatch_is_refused_and_points_at_the_existing_sweep(
        client, admin_key):
    out = _get(client, admin_key, '&reason=grade_mismatch', expect=400)
    assert 'grade-rescue-sweep' in out['error']
    assert 'regrade' in out['error']


def test_missing_or_unknown_reason_is_refused(client, admin_key):
    assert _get(client, admin_key, '', expect=400)
    assert _get(client, admin_key, '&reason=judge_relevance', expect=400)


def test_execute_is_refused_and_writes_nothing(client, admin_key, seeded_db):
    before = _snapshot(seeded_db)
    out = _get(client, admin_key, '&reason=family_noise&execute=1', expect=400)
    assert out['error'] == 'family_noise is report-only, no execute path exists'
    assert _snapshot(seeded_db) == before


@pytest.mark.sqlite_only("traces SQL by patching database.sqlite3.connect, which only exists on the SQLite backend")
def test_no_execute_code_path_exists_in_the_route(client, admin_key, seeded_db,
                                                  monkeypatch):
    """The report itself must not reach any write. Any UPDATE/DELETE/INSERT
    issued while the endpoint runs fails the test."""
    import database as _dbmod
    real_connect = _dbmod.sqlite3.connect
    writes = []

    def _trace(sql):
        if str(sql).strip()[:6].upper() in ('UPDATE', 'DELETE', 'INSERT'):
            writes.append(str(sql)[:80])

    def _connect(*a, **kw):
        conn = real_connect(*a, **kw)
        conn.set_trace_callback(_trace)
        return conn

    monkeypatch.setattr(_dbmod.sqlite3, 'connect', _connect)
    before = _snapshot(seeded_db)
    for qs in ('&reason=family_noise',
               '&reason=family_noise&include_past=1',
               '&reason=family_noise&limit=2',
               f'&reason=family_noise&user={EMAIL}',
               '&reason=family_noise&user=nobody@example.test',
               '&reason=family_noise&include_past=1&limit=3'):
        _get(client, admin_key, qs)
    _get(client, admin_key, '&reason=family_noise&execute=1', expect=400)
    assert writes == []
    assert _snapshot(seeded_db) == before


def test_row_cap_is_a_safety_valve(client, admin_key):
    out = _get(client, admin_key, '&reason=family_noise&limit=2')
    assert out['row_cap'] == 2
    assert out['counts']['scanned'] == 2
    assert out['capped'] is True
    assert _get(client, admin_key)['capped'] is False


# --- gates ------------------------------------------------------------------

def test_flag_off_404s(client, admin_key, monkeypatch):
    monkeypatch.delenv('RETRO_REPLAY_ENABLED', raising=False)
    r = client.get(f'/admin/retro-replay?key={admin_key}&reason=family_noise')
    assert r.status_code == 404
    monkeypatch.setenv('RETRO_REPLAY_ENABLED', '0')
    r = client.get(f'/admin/retro-replay?key={admin_key}&reason=family_noise')
    assert r.status_code == 404


def test_bad_key_and_empty_key_404(client, admin_key, monkeypatch):
    r = client.get('/admin/retro-replay?key=wrong&reason=family_noise')
    assert r.status_code == 404
    monkeypatch.setenv('ADMIN_KEY', '')
    r = client.get('/admin/retro-replay?key=&reason=family_noise')
    assert r.status_code == 404


def test_flag_is_registered(client):
    import web_server
    assert 'RETRO_REPLAY_ENABLED' in {n for n, _k, _c in web_server._KNOWN_FLAGS}
