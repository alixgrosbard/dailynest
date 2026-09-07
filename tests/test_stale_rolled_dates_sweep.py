"""A summer email must not still be sitting on this week's Monday.

The parser fix (claude_parser._enforce_weekday_sanity, capped drift) stops
NEW rows. These tests pin the retro half: stale_rolled_dates.assess and the
/admin/stale-rolled-dates drawer that undates what is already in the store.

THE ANCHOR is a real row, so it is written here literally rather than
relative to today: a customer's only dated to-do, "Let school know if Bodey
will not attend Monday's field trip", deadline 2026-09-07 (Labor Day, her
preschool closed), off Gmail message 19f94b0b725ebbe7 -- which decodes to
2026-07-24. Nothing in the judgment reads today's clock, so these stay true
whenever they run.

Every negative case is a row that must KEEP its date: a genuine far-off
event that does not sit on the weekday it names, an ordinary next-week roll,
a multi-weekday subject, an id we cannot read, and a row a person wrote.
"""

import json
import os
import sqlite3
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import stale_rolled_dates as srd


# --------------------------------------------------------------------------
# The anchor, verbatim
# --------------------------------------------------------------------------
ANCHOR_ID = '4c8fb510-93a7-48c0-bce2-579b9a649966'
ANCHOR_GMAIL = '19f94b0b725ebbe7'
ANCHOR_TASK = "Let school know if Bodey will not attend Monday's field trip"
ANCHOR_SUBJECT = '(New) Classroom Chat from Joyful Beginnings Child Care, LLC'
ANCHOR_DEADLINE = '2026-09-07'          # Labor Day, a Monday
ANCHOR_RECEIVED = '2026-07-24'          # decoded from ANCHOR_GMAIL
ANCHOR_DRIFT = 45


def _gid(d, hour=15):
    """Mint a Gmail message id whose first 11 hex digits decode to `d`.

    Real ids are 16 lowercase hex digits; the timestamp is the first 11 and
    the tail is noise, so the tail here is noise too.
    """
    ms = int(datetime(d.year, d.month, d.day, hour, tzinfo=timezone.utc)
             .timestamp() * 1000)
    return f'{ms:011x}' + 'ebbe7'


CAP = srd.drift_cap_days()


# --------------------------------------------------------------------------
# The cap is the parser's, not a copy
# --------------------------------------------------------------------------
def test_cap_is_imported_from_the_parser_not_redeclared():
    from claude_parser import ClaudeParser
    assert CAP == ClaudeParser._WEEKDAY_SANITY_MAX_DRIFT_DAYS
    assert CAP == 10


def test_an_unreadable_cap_refuses_rather_than_guessing(monkeypatch):
    import claude_parser
    monkeypatch.delattr(claude_parser.ClaudeParser,
                        '_WEEKDAY_SANITY_MAX_DRIFT_DAYS', raising=True)
    with pytest.raises(srd.CapUnavailable):
        srd.drift_cap_days()


# --------------------------------------------------------------------------
# Reading the received date off the id
# --------------------------------------------------------------------------
def test_the_anchor_id_decodes_to_the_day_it_arrived():
    assert srd.received_date(ANCHOR_GMAIL) == date(2026, 7, 24)


def test_minted_ids_round_trip():
    for d in (date(2026, 1, 1), date(2026, 7, 24), date(2026, 9, 6)):
        assert srd.received_date(_gid(d)) == d


def test_an_id_we_cannot_read_is_unknown():
    for bad in (None, '', '   ', 'not-a-hex-id', 'sms:19f94b0b725',
                'calendar-alert-7', '19f94b0b',          # too short
                '19f94b0b725ebbeZ'):                     # not hex
        assert srd.received_date(bad) is None, bad


def test_an_implausible_timestamp_is_unknown():
    assert srd.received_date('0000000ffff') is None      # 1970
    assert srd.received_date('7fffffffffff') is None     # year 6053
    far = date.today() + timedelta(days=400)
    assert srd.received_date(_gid(far)) is None


# --------------------------------------------------------------------------
# assess() — the judgment
# --------------------------------------------------------------------------
def _action(**kw):
    row = {
        'item_id': kw.pop('item_id', 'row-1'),
        'task': kw.pop('task', ANCHOR_TASK),
        'date': kw.pop('date', ANCHOR_DEADLINE),
        'source_email_id': kw.pop('source_email_id', ANCHOR_GMAIL),
        'source_subject': kw.pop('source_subject', ANCHOR_SUBJECT),
    }
    row.update(kw)
    return row


def test_her_row_is_flagged_with_the_right_received_date_and_drift():
    got = srd.assess(_action(), CAP)
    assert got['verdict'] == srd.ACT_VERDICT
    assert got['received'] == ANCHOR_RECEIVED
    assert got['stored'] == ANCHOR_DEADLINE
    assert got['stored_weekday'] == 'Monday'
    assert got['weekday'] == 'monday'
    assert got['drift_days'] == ANCHOR_DRIFT


def test_a_genuine_far_off_row_not_sitting_on_its_weekday_is_left_alone():
    """An old email announcing a real future event. It names a weekday, but
    the stored date is a Wednesday -- so the override is not what put it
    there and its date is not ours to take."""
    got = srd.assess(_action(
        task='Fall Festival — sign up to bring a dish for Saturday',
        date='2026-09-09',                               # a Wednesday
        source_email_id=_gid(date(2026, 7, 1))), CAP)
    assert got['verdict'] == 'date_not_on_mentioned_weekday'


def test_a_far_off_row_with_no_weekday_at_all_is_left_alone():
    got = srd.assess(_action(
        task='Return the signed field trip permission slip',
        date='2026-09-07',
        source_email_id=_gid(date(2026, 7, 1))), CAP)
    assert got['verdict'] == 'no_single_weekday'


def test_the_ordinary_next_week_roll_is_inside_the_cap():
    """Received Monday 31 August, a "practice Monday" reminder meaning next
    week: 7 days of drift, exactly what the override is for."""
    got = srd.assess(_action(
        task='Bring shin guards to Monday practice',
        date='2026-09-07',
        source_email_id=_gid(date(2026, 8, 31))), CAP)
    assert got['verdict'] == 'within_cap'
    assert got['drift_days'] == 7


def test_a_nudge_plus_a_roll_sits_on_the_cap_and_is_left_alone():
    got = srd.assess(_action(
        task='Bring shin guards to Monday practice',
        date='2026-09-07',
        source_email_id=_gid(date(2026, 8, 28))), CAP)
    assert got['drift_days'] == CAP
    assert got['verdict'] == 'within_cap'


def test_one_day_past_the_cap_is_flagged():
    got = srd.assess(_action(
        task='Bring shin guards to Monday practice',
        date='2026-09-07',
        source_email_id=_gid(date(2026, 8, 27))), CAP)
    assert got['drift_days'] == CAP + 1
    assert got['verdict'] == srd.ACT_VERDICT


def test_a_multi_weekday_subject_is_not_flagged():
    """The school calendar dump. Two weekdays means the validator never
    overrode anything, so there is nothing here to undo."""
    got = srd.assess(_action(
        task='Picture Day',
        source_subject='Week ahead: Monday no school, Friday early dismissal',
        date='2026-09-07',
        source_email_id=_gid(date(2026, 7, 1))), CAP)
    assert got['verdict'] == 'no_single_weekday'
    assert got['weekdays_seen'] == ['friday', 'monday']


def test_a_second_weekday_in_the_description_vetoes():
    got = srd.assess(_action(
        task="Monday's field trip permission",
        description='Buses leave Friday if it rains.',
        source_subject='Classroom Chat',
        date='2026-09-07',
        source_email_id=_gid(date(2026, 7, 1))), CAP)
    assert got['verdict'] == 'no_single_weekday'


def test_a_weekday_only_in_the_description_is_not_ours_to_act_on():
    """The validator reads the title/task and (conditionally) the subject.
    It never reads the description, so a weekday found only there cannot be
    what moved this row."""
    got = srd.assess(_action(
        task='Fall Festival',
        description='Join us Monday for the Fall Festival.',
        source_subject='Classroom Chat',
        date='2026-09-07',
        source_email_id=_gid(date(2026, 7, 1))), CAP)
    assert got['verdict'] == 'weekday_only_in_description'


def test_the_subject_is_not_evidence_when_the_email_produced_several_rows():
    """The other half of the parser fix: one 'Monday' in a shared subject
    must not speak for every row that email produced."""
    row = _action(task='Upper School Picture Day',
                  source_subject='Monday reminder from the front office',
                  date='2026-09-07',
                  source_email_id=_gid(date(2026, 7, 1)))
    assert srd.assess(row, CAP, subject_is_evidence=True)['verdict'] == \
        srd.ACT_VERDICT
    assert srd.assess(row, CAP, subject_is_evidence=False)['verdict'] == \
        'no_single_weekday'


def test_an_unreadable_gmail_id_is_never_swept():
    for bad in ('sms:19f94b0b725', 'not-a-hex-id', '19f94b0b', '0000000ffff'):
        got = srd.assess(_action(source_email_id=bad), CAP)
        assert got['verdict'] == 'unreadable_source_id', bad


def test_a_row_with_no_source_id_is_never_swept():
    got = srd.assess(_action(source_email_id=''), CAP)
    assert got['verdict'] == 'no_source_id'


def test_a_row_whose_words_spell_out_the_stored_date_keeps_it():
    """"Monday September 7" is a date the sender gave us, not one the
    override invented, however far out it is."""
    for text in ('Monday September 7 field trip — send a bagged lunch',
                 'Field trip Monday, Sept 7th',
                 'Monday 9/7 field trip'):
        got = srd.assess(_action(task=text,
                                 source_email_id=_gid(date(2026, 7, 1))), CAP)
        assert got['verdict'] == 'stored_date_named_in_text', text


def test_a_curated_row_is_never_touched():
    got = srd.assess(_action(source_sender='admin manual add'), CAP)
    assert got['verdict'] == 'curated'


def test_a_date_before_the_email_arrived_is_not_this_class():
    """Negative drift is some other defect, not the roll-forward."""
    got = srd.assess(_action(date='2026-09-07',
                             source_email_id=_gid(date(2026, 12, 1))), CAP)
    assert got['drift_days'] < 0
    assert got['verdict'] == 'within_cap'


# --------------------------------------------------------------------------
# The drawer
# --------------------------------------------------------------------------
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


def _mk_user(db, uid, email):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, timezone) "
            "VALUES (?,?,?,?)",
            (uid, email, 'g-' + uid, 'America/New_York'))
        conn.commit()


def _ac(db, uid, iid, task, deadline, gm, subject='', dismissed=False,
        done=False, hidden=False):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO action_items (item_id, user_id, task, deadline, "
            "source_email_id, source_subject, dismissed_at, done, hidden_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (iid, uid, task, deadline, gm, subject,
             '2026-01-01 00:00:00' if dismissed else None,
             1 if done else 0,
             '2026-01-01 00:00:00' if hidden else None))
        conn.commit()


def _ev(db, uid, eid, title, start, gm, subject='', sender=None,
        description=None):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO pending_events (event_id, user_id, title, "
            "description, start_time, source_email_id, source_subject, "
            "source_sender) VALUES (?,?,?,?,?,?,?,?)",
            (eid, uid, title, description, start, gm, subject, sender))
        conn.commit()


UID = 'uid-anchor'
EMAIL = 'parent@example.com'


@pytest.fixture
def seeded_db(db_path):
    from database import Database
    db = Database(db_path)
    _mk_user(db, UID, EMAIL)

    # The anchor.
    _ac(db, UID, ANCHOR_ID, ANCHOR_TASK, ANCHOR_DEADLINE, ANCHOR_GMAIL,
        subject=ANCHOR_SUBJECT)
    # An ordinary next-week roll.
    _ac(db, UID, 'row-inside-cap', 'Bring shin guards to Monday practice',
        '2026-09-07', _gid(date(2026, 8, 31)))
    # A real future event that does not sit on the weekday it names.
    _ac(db, UID, 'row-off-weekday',
        'Fall Festival — sign up to bring a dish for Saturday',
        '2026-09-09', _gid(date(2026, 7, 1)))
    # Two weekdays in the subject.
    _ac(db, UID, 'row-multi-weekday', 'Picture Day', '2026-09-07',
        _gid(date(2026, 7, 1)),
        subject='Week ahead: Monday no school, Friday early dismissal')
    # An id we cannot read.
    _ac(db, UID, 'row-bad-id', "Monday's field trip", '2026-09-07',
        'sms:not-a-gmail-id')
    # Already out of scope: dismissed, done, hidden.
    _ac(db, UID, 'row-dismissed', "Monday's field trip", '2026-09-07',
        ANCHOR_GMAIL, dismissed=True)
    _ac(db, UID, 'row-done', "Monday's field trip", '2026-09-07',
        ANCHOR_GMAIL, done=True)
    _ac(db, UID, 'row-hidden', "Monday's field trip", '2026-09-07',
        ANCHOR_GMAIL, hidden=True)
    # A row a person wrote, with the same shape as the anchor.
    _ev(db, UID, 'row-curated', "Monday's field trip", '2026-09-07',
        _gid(date(2026, 7, 2)), subject='Hand-curated for first briefing',
        sender='admin manual add')
    # An event that IS the class, so both tables are proven.
    _ev(db, UID, 'row-stale-event', "Monday's class picnic", '2026-09-07',
        _gid(date(2026, 7, 3)), subject='Classroom Chat')

    return db_path


@pytest.fixture
def wired(seeded_db, admin_key):
    import importlib
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def _get(client, admin_key, **kw):
    q = '&'.join(f'{k}={v}' for k, v in kw.items())
    r = client.get(f'/admin/stale-rolled-dates?key={admin_key}&{q}')
    return r, (json.loads(r.data) if r.data else {})


def _stored(db_path, table, id_col, row_id):
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            f"SELECT * FROM {table} WHERE {id_col}=?", (row_id,)).fetchone()
    return dict(r) if r else None


# ----------------------------- the door ---------------------------------

def test_404_without_key(wired):
    assert wired.get(
        f'/admin/stale-rolled-dates?user={EMAIL}').status_code == 404


def test_404_with_wrong_key(wired):
    assert wired.get(
        f'/admin/stale-rolled-dates?key=nope&user={EMAIL}').status_code == 404


def test_404_when_admin_key_env_unset(wired, monkeypatch):
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    assert wired.get(
        f'/admin/stale-rolled-dates?key=&user={EMAIL}').status_code == 404


def test_400_without_user_or_all_users(wired, admin_key):
    r, body = _get(wired, admin_key)
    assert r.status_code == 400
    assert 'all_users' in body['error']


def test_400_with_user_and_all_users_together(wired, admin_key):
    r, _ = _get(wired, admin_key, user=EMAIL, all_users=1)
    assert r.status_code == 400


def test_404_unknown_user(wired, admin_key):
    r, _ = _get(wired, admin_key, user='nobody@example.com')
    assert r.status_code == 404


def test_an_unreadable_cap_refuses_the_whole_sweep(wired, admin_key,
                                                   monkeypatch):
    monkeypatch.setattr(
        srd, 'drift_cap_days',
        lambda: (_ for _ in ()).throw(srd.CapUnavailable('parser gone')))
    r, body = _get(wired, admin_key, user=EMAIL)
    assert r.status_code == 500
    assert 'parser gone' in body['error']


# ----------------------------- the dry run --------------------------------

def test_dry_run_flags_her_row_and_nothing_else_from_that_table(
        wired, admin_key):
    _, body = _get(wired, admin_key, user=EMAIL)
    assert body['dry_run'] is True
    assert body['cap_days'] == CAP
    actions = [c for c in body['candidates'] if c['kind'] == 'action']
    assert [c['id'] for c in actions] == [ANCHOR_ID]
    got = actions[0]
    assert got['text'] == ANCHOR_TASK
    assert got['stored'] == ANCHOR_DEADLINE
    assert got['stored_weekday'] == 'Monday'
    assert got['received'] == ANCHOR_RECEIVED
    assert got['drift_days'] == ANCHOR_DRIFT
    assert got['user'] == EMAIL


def test_dry_run_reads_both_tables(wired, admin_key):
    _, body = _get(wired, admin_key, user=EMAIL)
    assert sorted(c['id'] for c in body['candidates']) == sorted(
        [ANCHOR_ID, 'row-stale-event'])


def test_dry_run_never_flags_the_rows_that_must_keep_their_date(
        wired, admin_key):
    _, body = _get(wired, admin_key, user=EMAIL)
    flagged = {c['id'] for c in body['candidates']}
    for keep in ('row-inside-cap', 'row-off-weekday', 'row-multi-weekday',
                 'row-bad-id', 'row-curated', 'row-dismissed', 'row-done',
                 'row-hidden'):
        assert keep not in flagged, keep


def test_dry_run_shows_the_boundary_it_spared(wired, admin_key):
    _, body = _get(wired, admin_key, user=EMAIL)
    near = {n['id']: n for n in body['near_misses']}
    assert 'row-inside-cap' in near
    assert near['row-inside-cap']['drift_days'] == 7
    assert body['skipped_counts'].get('within_cap') == 1
    assert body['skipped_counts'].get('curated') == 1


def test_dry_run_writes_nothing(wired, admin_key, seeded_db):
    _, body = _get(wired, admin_key, user=EMAIL)
    assert body['matched'] == 2
    assert body['undated'] == 0
    assert _stored(seeded_db, 'action_items', 'item_id',
                   ANCHOR_ID)['deadline'] == ANCHOR_DEADLINE
    assert _stored(seeded_db, 'pending_events', 'event_id',
                   'row-stale-event')['start_time'] == '2026-09-07'


# ----------------------------- execute ------------------------------------

def test_execute_undates_and_keeps_the_row(wired, admin_key, seeded_db):
    _, body = _get(wired, admin_key, user=EMAIL, execute=1)
    assert body['dry_run'] is False
    assert body['undated'] == 2
    assert body['refused'] == []

    row = _stored(seeded_db, 'action_items', 'item_id', ANCHOR_ID)
    assert row is not None, 'the row must survive; this is an undate'
    assert row['task'] == ANCHOR_TASK
    assert not row['deadline']
    assert row['dismissed_at'] is None
    assert row['hidden_at'] is None
    # An undated to-do only renders when parent_actionable is 1.
    assert str(row['parent_actionable']) == '1'
    # Reversible: the original date is stashed, not destroyed.
    assert row['demoted_deadline'] == ANCHOR_DEADLINE

    ev = _stored(seeded_db, 'pending_events', 'event_id', 'row-stale-event')
    assert ev['title'] == "Monday's class picnic"
    assert not ev['start_time']
    assert ev['demoted_start_time'] == '2026-09-07'


def test_execute_leaves_every_other_row_exactly_as_it_was(
        wired, admin_key, seeded_db):
    _get(wired, admin_key, user=EMAIL, execute=1)
    for iid, deadline in (('row-inside-cap', '2026-09-07'),
                          ('row-off-weekday', '2026-09-09'),
                          ('row-multi-weekday', '2026-09-07'),
                          ('row-bad-id', '2026-09-07'),
                          ('row-dismissed', '2026-09-07'),
                          ('row-done', '2026-09-07'),
                          ('row-hidden', '2026-09-07')):
        assert _stored(seeded_db, 'action_items', 'item_id',
                       iid)['deadline'] == deadline, iid
    curated = _stored(seeded_db, 'pending_events', 'event_id', 'row-curated')
    assert curated['start_time'] == '2026-09-07'


def test_execute_is_reversible(wired, admin_key, seeded_db):
    _get(wired, admin_key, user=EMAIL, execute=1)
    from database import Database
    db = Database(seeded_db)
    assert db.restore_action_date(UID, ANCHOR_ID) is True
    assert _stored(seeded_db, 'action_items', 'item_id',
                   ANCHOR_ID)['deadline'] == ANCHOR_DEADLINE


def test_execute_leaves_an_audit_trail(wired, admin_key, seeded_db):
    _get(wired, admin_key, user=EMAIL, execute=1)
    from database import Database
    db = Database(seeded_db)
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM editor_actions WHERE action=?",
            ('stale_rolled_date_undate',)).fetchall()]
    assert len(rows) == 2
    anchor = [r for r in rows if r['item_id'] == ANCHOR_ID][0]
    assert anchor['from_value'] == ANCHOR_DEADLINE
    assert anchor['to_value'] is None
    assert anchor['reason_class'] == 'stale_weekday_rollforward'


def test_a_rerun_after_execute_finds_nothing(wired, admin_key):
    _get(wired, admin_key, user=EMAIL, execute=1)
    _, body = _get(wired, admin_key, user=EMAIL)
    assert body['matched'] == 0


def test_the_window_bounds_what_is_looked_at(wired, admin_key, seeded_db):
    """Rows are seeded with today's created_at, so a 60-day default sees
    them and a window that predates them does not."""
    from database import Database
    db = Database(seeded_db)
    with db._connection() as conn:
        conn.execute("UPDATE action_items SET created_at = ? "
                     "WHERE item_id = ?",
                     ('2020-01-01 00:00:00', ANCHOR_ID))
        conn.commit()
    _, body = _get(wired, admin_key, user=EMAIL)
    assert ANCHOR_ID not in {c['id'] for c in body['candidates']}
    _, wide = _get(wired, admin_key, user=EMAIL, days=3650)
    assert ANCHOR_ID in {c['id'] for c in wide['candidates']}


def test_all_users_sees_the_same_row(wired, admin_key):
    _, body = _get(wired, admin_key, all_users=1)
    assert body['scope'] == 'all users'
    assert ANCHOR_ID in {c['id'] for c in body['candidates']}
    assert body['per_user'][EMAIL] == 2
