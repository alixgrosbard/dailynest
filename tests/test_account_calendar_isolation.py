"""Two accounts at the same school never see each other's calendar days.

Also: a letter that already contains another account's item is refused,
an old shared calendar is copied onto each family that could see it,
and a grading answer or a marketing subject line cannot cross accounts.
"""
import os
import sqlite3
from pathlib import Path

import pytest

import school_calendar as sc
from account_boundary import ForeignAccountItem, screen_items
from database import Database


THANKSGIVING = {
    'date': '2026-11-26',
    'title': 'Thanksgiving - school closed',
    'kind': 'no_school',
}
RIVER_DAY = {
    'date': '2026-10-09',
    'title': 'Riverside only for account A',
    'kind': 'no_school',
}


def _db(tmp, name='iso.db'):
    return Database(db_path=os.path.join(str(tmp), name))


def test_two_accounts_at_riverside_do_not_share_days(tmp_path):
    db = _db(tmp_path)
    ada = db.create_user('ada@example.com', 'g-ada', 'Ada')
    bea = db.create_user('bea@example.com', 'g-bea', 'Bea')
    db.add_child(ada, 'Ari', school='Riverside Elementary')
    db.add_child(bea, 'Bo', school='Riverside Elementary School')
    sc.apply_dates(
        db, 'Riverside Elementary', 'Riverside Elementary',
        [RIVER_DAY], source='web', user_id=ada)
    sc.apply_dates(
        db, 'Riverside Elementary School', 'Riverside Elementary School',
        [THANKSGIVING], source='web', user_id=bea)

    ada_ctx = sc.user_context(db, ada)
    bea_ctx = sc.user_context(db, bea)
    ada_cal = sc.find_calendar(db, 'Riverside Elementary', user_ctx=ada_ctx)
    bea_cal = sc.find_calendar(db, 'Riverside Elementary School', user_ctx=bea_ctx)
    assert ada_cal and bea_cal
    assert ada_cal['id'] != bea_cal['id']
    assert ada_cal['user_id'] == ada
    assert bea_cal['user_id'] == bea

    ada_titles = {
        row['title'] for row in db.get_school_calendar_events_for_user(ada)}
    bea_titles = {
        row['title'] for row in db.get_school_calendar_events_for_user(bea)}
    assert 'Riverside only for account A' in ada_titles
    assert 'Riverside only for account A' not in bea_titles
    assert 'Thanksgiving - school closed' in bea_titles
    assert 'Thanksgiving - school closed' not in ada_titles

    parsed = sc.merge_stored_school_days(
        db, bea, {'events': []},
        [{'name': 'Bo', 'school': 'Riverside Elementary School'}],
        '2026-10-01')
    titles = [ev.get('title') for ev in parsed.get('events') or []]
    assert 'Riverside only for account A' not in titles
    assert all(ev.get('account_id') == bea for ev in parsed.get('events') or [])


def test_preset_and_discovery_stay_on_the_account(tmp_path):
    db = _db(tmp_path, 'preset.db')
    ada = db.create_user('ada-preset@example.com', 'g-ada-p', 'Ada')
    bea = db.create_user('bea-preset@example.com', 'g-bea-p', 'Bea')
    db.add_child(ada, 'Ari', school='Avenues The World School')
    db.add_child(bea, 'Bo', school='Avenues The World School')
    assert sc.seed_all_presets(db) >= 1
    ada_ids = {row['id'] for row in db.list_school_calendars(ada)}
    bea_ids = {row['id'] for row in db.list_school_calendars(bea)}
    assert ada_ids and bea_ids
    assert ada_ids.isdisjoint(bea_ids)
    assert sc.seed_all_presets(Database(db_path=os.path.join(str(tmp_path), 'empty.db'))) == 0

    result = sc.discover_school(
        db, 'Riverside Elementary', domain='riverside.example',
        execute=True, http_get=lambda url: ('not a calendar', 'text/plain', ''))
    assert result.get('stored') is False
    assert db.list_school_calendars(ada)
    assert 'Riverside only for account A' not in {
        row['title'] for row in db.get_school_calendar_events_for_user(bea)}


def test_old_shared_calendar_is_copied_onto_each_family(tmp_path):
    path = os.path.join(str(tmp_path), 'old.db')
    first = Database(db_path=path)
    ada = first.create_user('ada-old@example.com', 'g-ada-old', 'Ada')
    bea = first.create_user('bea-old@example.com', 'g-bea-old', 'Bea')
    first.add_child(ada, 'Ari', school='Riverside Elementary')
    first.add_child(bea, 'Bo', school='Riverside Elementary School')
    del first

    conn = sqlite3.connect(path)
    conn.execute('DROP TABLE school_calendar_events')
    conn.execute('DROP TABLE school_calendar_changes')
    conn.execute('DROP TABLE school_calendars')
    conn.execute("""
        CREATE TABLE school_calendars (
            id INTEGER PRIMARY KEY,
            school_key TEXT UNIQUE,
            school_name TEXT,
            feed_url TEXT,
            source TEXT,
            status TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE school_calendar_events (
            id INTEGER PRIMARY KEY,
            calendar_id INTEGER,
            date TEXT,
            title TEXT,
            kind TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE school_calendar_changes (
            id INTEGER PRIMARY KEY,
            calendar_id INTEGER,
            date TEXT,
            old_date TEXT,
            title TEXT,
            change TEXT,
            detected_at TIMESTAMP,
            reported_at TIMESTAMP
        )
    """)
    conn.execute(
        "INSERT INTO school_calendars (id, school_key, school_name, source, status) "
        "VALUES (7, 'riverside', 'Riverside Elementary', 'web', 'active')")
    conn.execute(
        "INSERT INTO school_calendar_events (id, calendar_id, date, title, kind) "
        "VALUES (1, 7, '2026-10-09', 'Shared day before the split', 'no_school')")
    conn.commit()
    conn.close()
    Database._initialized_dbs.discard(str(Path(path).resolve()))

    db = Database(db_path=path)
    ada_rows = db.get_school_calendar_events_for_user(ada)
    bea_rows = db.get_school_calendar_events_for_user(bea)
    assert [row['title'] for row in ada_rows] == ['Shared day before the split']
    assert [row['title'] for row in bea_rows] == ['Shared day before the split']
    assert ada_rows[0]['calendar_id'] != bea_rows[0]['calendar_id']
    assert db.get_school_calendar_by_key('riverside', ada)['user_id'] == ada
    assert db.get_school_calendar_by_key('riverside', bea)['user_id'] == bea


def test_send_guard_leaves_an_untagged_row_alone():
    """A row built for this letter names no account. Screening it must
    not write an account onto the row, or the next letter that reuses
    the same row looks like it belongs to someone else."""
    row = {'title': 'Bring a water bottle', 'child': 'Jack'}
    first = screen_items('ada', [row])
    assert first == [row]
    assert 'account_id' not in row
    assert screen_items('bea', [row]) == [row]


def test_send_guard_refuses_another_accounts_item():
    alerts = []

    def _alert(recipient, surface, count):
        alerts.append((recipient, surface, count))

    with pytest.raises(ForeignAccountItem):
        screen_items(
            'bea',
            [
                {'title': 'Her own form', 'account_id': 'bea'},
                {'title': 'Ada picnic', 'user_id': 'ada'},
            ],
            surface='letter',
            alert=_alert,
        )
    assert alerts == [('bea', 'letter', 1)]


def test_marketing_samples_are_not_stored(tmp_path):
    db = _db(tmp_path, 'mkt.db')
    db.upsert_learned_marketing_sender(
        'museum.example', status='active', reason='blast',
        sample_subjects='Family A subject line')
    with db._connection() as conn:
        stored = conn.execute(
            "SELECT sample_subjects FROM learned_marketing_senders "
            "WHERE domain = 'museum.example'").fetchone()[0]
    assert stored == ''
