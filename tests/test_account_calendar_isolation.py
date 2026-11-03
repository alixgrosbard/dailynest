"""Two accounts at the same school never see each other's calendar days.

Also: a letter or dashboard that contains another account's item is
refused, an old shared calendar is quarantined and each account fetches
its own copy, and a marketing subject line cannot cross accounts.
"""
import os
import sqlite3
from datetime import datetime, time, timedelta
from pathlib import Path
from unittest.mock import MagicMock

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
    'date': '2026-11-20',
    'title': 'Riverside only for account A',
    'kind': 'no_school',
}


def _db(tmp, name='iso.db'):
    return Database(db_path=os.path.join(str(tmp), name))


def _letter(db, user_id, children, today='2026-10-17'):
    """Body, plain text, and subject of the morning letter, together.

    The subject is part of what she sees in the inbox, so a leaked title
    has to be absent from all three.
    """
    from datetime import datetime
    import oneshot_digest
    parsed = sc.merge_stored_school_days(
        db, user_id, {'events': []}, children, today)
    html, text, subject = oneshot_digest.render_oneshot_html(
        db, user_id, parsed, now=datetime(2026, 10, 17, 7, 0))
    return '\n'.join([html or '', text or '', subject or ''])


# The dashboard shows the next seven days by the real clock. These tests'
# items are dated Oct 20, 2026, so the clock is held on the day the tests
# were written; without it they fail once that day is past.
DASHBOARD_NOW = (2026, 10, 18, 10, 0)


def _held_clock():
    import datetime as _datetime_mod
    from unittest.mock import patch

    class _HeldClock(_datetime_mod.datetime):
        @classmethod
        def now(cls, tz=None):
            held = cls(*DASHBOARD_NOW)
            return held if tz is None else held.replace(tzinfo=tz)

    from contextlib import ExitStack
    import web_server as _ws
    stack = ExitStack()
    stack.enter_context(patch.object(_datetime_mod, 'datetime', _HeldClock))
    # web_server bound `datetime` at import; hold that name too.
    stack.enter_context(patch.object(_ws, 'datetime', _HeldClock))
    return stack


def _dashboard(db, user_id):
    from web_server import _build_on_deck_items
    with _held_clock():
        items = _build_on_deck_items(db, user_id)
    return ' '.join((item.get('item_text') or '') for item in items)


def _next_day_event_time(hour=15):
    tomorrow = datetime.now().date() + timedelta(days=1)
    return datetime.combine(tomorrow, time(hour=hour)).isoformat()


def _dashboard_page(db, user_id, monkeypatch):
    """The real dashboard page, v3 and the home layout, as HTML."""
    import web_server as ws
    from database import Database
    from flask import session
    db.update_user(
        user_id, onboarding_complete=1, grandfathered=1, is_active=1)
    path = str(db.db_path)
    orig = Database.__init__

    def patched(self, db_path=None):
        orig(self, db_path=path)

    monkeypatch.setattr(Database, '__init__', patched)
    pages = []
    for query in ('/dashboard', '/dashboard?home_v4=1'):
        with ws.app.test_request_context(query), _held_clock():
            session['user_id'] = user_id
            page = ws.dashboard()
        if hasattr(page, 'get_data'):
            page = page.get_data(as_text=True)
        pages.append(page or '')
    return '\n'.join(pages)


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

    db.add_pending_event(
        'ada-picnic', 'Riverside only for account A',
        _next_day_event_time(), user_id=ada, child_name='Ari')
    db.add_pending_event(
        'bea-snack', 'Bea snack duty',
        _next_day_event_time(), user_id=bea, child_name='Bo')
    ada_kids = [{'name': 'Ari', 'school': 'Riverside Elementary'}]
    bea_kids = [{'name': 'Bo', 'school': 'Riverside Elementary School'}]
    ada_letter = _letter(db, ada, ada_kids)
    bea_letter = _letter(db, bea, bea_kids)
    dashboard = _dashboard(db, bea)
    assert 'Riverside only for account A' in ada_letter
    assert 'Thanksgiving - school closed' in bea_letter
    assert 'Riverside only for account A' not in bea_letter
    assert 'Thanksgiving - school closed' not in ada_letter
    assert 'Riverside only for account A' not in dashboard
    assert 'Bea snack duty' in dashboard


def test_preset_and_discovery_stay_on_the_account(tmp_path):
    db = _db(tmp_path, 'preset.db')
    ada = db.create_user('grace.b.ormond@gmail.com', 'g-ada-p', 'Grace')
    bea = db.create_user('bea-preset@example.com', 'g-bea-p', 'Bea')
    db.add_child(ada, 'Ari', school='Avenues The World School')
    db.add_child(bea, 'Bo', school='Avenues The World School')
    assert sc.seed_all_presets(db) >= 1
    ada_ids = {row['id'] for row in db.list_school_calendars(ada)}
    bea_ids = {row['id'] for row in db.list_school_calendars(bea)}
    assert ada_ids
    assert not bea_ids
    assert sc.seed_all_presets(Database(db_path=os.path.join(str(tmp_path), 'empty.db'))) == 0

    sc.apply_dates(
        db, 'Avenues The World School', 'Avenues The World School',
        [{'date': '2026-11-20', 'title': 'Ada only preset extra',
          'kind': 'no_school'}],
        source='web', user_id=ada)
    db.add_pending_event(
        'ada-extra', 'Ada only preset extra',
        _next_day_event_time(), user_id=ada, child_name='Ari')
    ics = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261201
SUMMARY:Ada only discovered closure - school closed
UID:ada-discovered
END:VEVENT
END:VCALENDAR
"""

    def fake_ics(url):
        if 'ada-only.example' in (url or ''):
            return ics, 'text/calendar', ''
        return '<html></html>', 'text/html', ''

    result = sc.discover_school(
        db, 'Avenues The World School', domain='ada-only.example', user_id=ada,
        execute=True, http_get=fake_ics, scan_pdfs=False)
    assert result.get('stored') is True
    ada_kids = [{'name': 'Ari', 'school': 'Avenues The World School'}]
    bea_kids = [{'name': 'Bo', 'school': 'Avenues The World School'}]
    ada_letter = _letter(db, ada, ada_kids)
    bea_letter = _letter(db, bea, bea_kids)
    dashboard = _dashboard(db, bea)
    assert 'Ada only preset extra' in ada_letter
    assert 'Ada only discovered closure - school closed' in ada_letter
    assert 'Ada only preset extra' not in bea_letter
    assert 'Ada only discovered closure' not in bea_letter
    assert 'Ada only preset extra' not in dashboard
    assert 'Ada only discovered closure' not in dashboard


def test_rebuilding_an_old_calendar_keeps_the_address_list_version(tmp_path):
    """Startup must not drop the column that remembers which address list was used."""
    path = os.path.join(str(tmp_path), 'version.db')
    first = Database(db_path=path)
    uid = first.create_user('ada-ver@example.com', 'g-ada-ver', 'Ada')
    del first
    Database._initialized_dbs.discard(str(Path(path).resolve()))
    conn = sqlite3.connect(path)
    conn.execute('DROP TABLE school_calendars')
    conn.execute("""
        CREATE TABLE school_calendars (
            id INTEGER PRIMARY KEY,
            school_key TEXT UNIQUE,
            school_name TEXT,
            feed_url TEXT,
            source_url TEXT,
            source TEXT,
            status TEXT,
            registry_version INTEGER
        )
    """)
    conn.execute(
        "INSERT INTO school_calendars "
        "(id, school_key, school_name, feed_url, source, status, registry_version) "
        "VALUES (3, 'riverside', 'Riverside', "
        "'https://riverside.example/calendar.ics', 'web', 'active', 1)")
    conn.commit()
    conn.close()
    db = Database(db_path=path)
    db.upsert_school_calendar(
        school_key='riverside', school_name='Riverside',
        feed_url='https://riverside.example/calendar.ics',
        source='web', user_id=uid, registry_version=1)
    with db._connection() as conn:
        columns = {row[1] for row in conn.execute(
            'PRAGMA table_info(school_calendars)')}
    assert 'registry_version' in columns
    saved = db.get_school_calendar_by_key('riverside', uid)
    assert saved['registry_version'] == 1


def test_a_lookalike_does_not_inherit_a_shared_calendar_address():
    from school_calendar_ownership import QUARANTINE_OWNER, plan_owned_copies
    calendar = {
        'id': 1,
        'school_key': 'ecfs.org',
        'school_name': 'Ethical Culture Fieldston School',
        'feed_url': 'https://www.ecfs.org/ecfs-short-calendar/',
        'source_url': '',
        'source': 'web',
        'status': 'active',
    }
    children = [
        {'user_id': 'ada', 'school': 'Ethical Culture Fieldston Elementary'},
        {'user_id': 'bea', 'school': 'Ethical Culture Fieldston School'},
    ]
    planned = plan_owned_copies([calendar], [], [], [], children, {})
    shells = {
        row['user_id']: row for row in planned['calendars']
        if row['user_id'] != QUARANTINE_OWNER}
    assert not shells['ada'].get('feed_url')
    assert shells['ada'].get('url_proven') is False
    assert 'ecfs.org' in shells['bea']['feed_url']
    assert shells['bea'].get('url_proven') is True
    proved = plan_owned_copies(
        [calendar], [], [], [], children, {},
        sender_domains_by_user={'ada': {'ecfs.org'}})
    ada = next(
        row for row in proved['calendars'] if row['user_id'] == 'ada')
    assert 'ecfs.org' in ada['feed_url']
    assert ada.get('url_proven') is True


def test_postgres_replacement_marks_the_day_this_account_fetched(monkeypatch):
    from school_calendar_ownership import _store_replacements_postgres
    seen = []

    class Conn:
        def execute(self, stmt, params=None):
            seen.append((str(stmt), params))

    def fake_fetch(url, http_get=None):
        return sc.FetchResult(True, events=[{
            'date': '2026-11-25',
            'end_date': None,
            'title': 'Thanksgiving break, campus closed',
            'kind': 'no_school',
            'raw_uid': '',
        }])

    monkeypatch.setattr(sc, 'fetch_ics', fake_fetch)
    stored = _store_replacements_postgres(Conn(), [{
        'id': 9,
        'user_id': 'ada',
        'feed_url': 'https://avenues.example/calendar.ics',
        'url_proven': True,
    }])
    assert stored == 1
    sql = '\n'.join(text for text, _params in seen)
    assert 'ADD COLUMN IF NOT EXISTS event_origin' in sql
    assert "'fetched'" in sql


def test_old_shared_calendar_is_quarantined_and_fetched(tmp_path, monkeypatch):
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
        "INSERT INTO school_calendars "
        "(id, school_key, school_name, feed_url, source, status) "
        "VALUES (7, 'riverside', 'Riverside Elementary', "
        "'https://calendars.example/riverside.ics', 'web', 'active')")
    conn.execute(
        "INSERT INTO school_calendar_events (id, calendar_id, date, title, kind) "
        "VALUES (1, 7, '2026-11-20', 'Leaked picnic from the shared calendar', "
        "'no_school')")
    conn.execute(
        "INSERT INTO school_calendar_changes "
        "(id, calendar_id, date, title, change, reported_at) "
        "VALUES (1, 7, '2026-11-20', 'Leaked picnic from the shared calendar', "
        "'added', NULL)")
    conn.execute(
        """INSERT INTO pending_events
               (event_id, user_id, title, start_time, source_subject,
                school_calendar_key, source_email_id)
           VALUES ('leak-a', ?, 'Leaked picnic from the shared calendar',
                   ?, 'published school calendar',
                   'riverside', '')""",
        (ada, _next_day_event_time()))
    conn.execute(
        """INSERT INTO pending_events
               (event_id, user_id, title, start_time, source_subject,
                school_calendar_key, source_email_id)
           VALUES ('leak-b', ?, 'Leaked picnic from the shared calendar',
                   ?, 'published school calendar',
                   'riverside', '')""",
        (bea, _next_day_event_time()))
    conn.execute(
        """INSERT INTO pending_events
               (event_id, user_id, title, start_time, source_subject,
                source_email_id)
           VALUES ('bea-mail', ?, 'Bea email reminder',
                   ?, 'class note', 'msg-1')""",
        (bea, _next_day_event_time(hour=16)))
    conn.commit()
    conn.close()
    Database._initialized_dbs.discard(str(Path(path).resolve()))

    calls = []

    def fake_fetch(url, http_get=None):
        calls.append(url)
        return sc.FetchResult(True, events=[{
            'date': '2026-11-20',
            'end_date': None,
            'title': 'Fetched for this family',
            'kind': 'no_school',
            'raw_uid': 'fresh',
        }])

    monkeypatch.setattr(sc, 'fetch_ics', fake_fetch)
    db = Database(db_path=path)
    ada_titles = {
        row['title'] for row in db.get_school_calendar_events_for_user(ada)}
    bea_titles = {
        row['title'] for row in db.get_school_calendar_events_for_user(bea)}
    assert 'Leaked picnic from the shared calendar' not in ada_titles
    assert 'Leaked picnic from the shared calendar' not in bea_titles
    assert 'Fetched for this family' in ada_titles
    assert 'Fetched for this family' not in bea_titles
    assert calls == ['https://calendars.example/riverside.ics']
    with db._connection() as conn:
        quarantined = conn.execute(
            "SELECT title FROM school_calendar_events WHERE user_id = ?",
            ('__quarantine__',)).fetchall()
        pending = {
            row[0] for row in conn.execute(
                "SELECT title FROM pending_events").fetchall()}
    assert [row[0] for row in quarantined] == [
        'Leaked picnic from the shared calendar']
    assert 'Leaked picnic from the shared calendar' not in pending
    assert 'Bea email reminder' in pending
    ada_kids = [{'name': 'Ari', 'school': 'Riverside Elementary'}]
    bea_kids = [{'name': 'Bo', 'school': 'Riverside Elementary School'}]
    ada_letter = _letter(db, ada, ada_kids)
    bea_letter = _letter(db, bea, bea_kids)
    dashboard = _dashboard(db, bea)
    page = _dashboard_page(db, bea, monkeypatch)
    assert 'Fetched for this family' in ada_letter
    assert 'Fetched for this family' not in bea_letter
    assert 'Leaked picnic from the shared calendar' not in ada_letter
    assert 'Leaked picnic from the shared calendar' not in bea_letter
    assert 'Leaked picnic from the shared calendar' not in dashboard
    assert 'Leaked picnic from the shared calendar' not in page
    assert 'Bea email reminder' in dashboard
    assert 'Bea email reminder' in page
    with db._connection() as conn:
        ada_ids = {row[0] for row in conn.execute(
            "SELECT id FROM school_calendar_events WHERE user_id = ?",
            (ada,))}
        bea_ids = {row[0] for row in conn.execute(
            "SELECT id FROM school_calendar_events WHERE user_id = ?",
            (bea,))}
    assert ada_ids
    assert ada_ids.isdisjoint(bea_ids)


def test_send_guard_refuses_a_row_with_no_owner(capsys):
    row = {'title': 'Bring a water bottle', 'child': 'Jack'}
    with pytest.raises(ForeignAccountItem):
        screen_items('ada', [row], surface='letter')
    assert 'account_id' not in row
    assert '[account-boundary]' in capsys.readouterr().out


def test_send_guard_refuses_mixed_and_conflicting_owners(capsys):
    with pytest.raises(ForeignAccountItem):
        screen_items('bea', [{'title': 'ok', 'account_id': 'bea'}, 'nope'])
    with pytest.raises(ForeignAccountItem):
        screen_items(
            'bea',
            [{'title': 'split', 'account_id': 'bea', 'user_id': 'ada'}],
            surface='letter')
    assert '[account-boundary]' in capsys.readouterr().out


def test_live_send_blocks_when_a_row_has_no_owner(tmp_path, monkeypatch, capsys):
    db = _db(tmp_path, 'send.db')
    ada = db.create_user('ada-send@example.com', 'g-ada-s', 'Ada')
    db.log_digest(1, 1, 'prior digest', user_id=ada)
    sent = []

    def _fake_send(*args, **kwargs):
        sent.append(kwargs or args)
        return {'id': 'should-not-send'}

    import email_service
    monkeypatch.setattr(email_service, 'send_email', _fake_send)
    from digest_sender import DigestSender
    sender = DigestSender(MagicMock(), 'https://dailynest.io', db, user_id=ada)
    row = {'title': 'Bring a water bottle', 'child': 'Ari', 'date': '2026-10-18'}
    with pytest.raises(ForeignAccountItem):
        sender.generate_and_send(
            ['ada-send@example.com'],
            {'events': [row], '_ownership_unproven': True},
            1)
    assert sent == []
    assert 'account_id' not in row
    assert 'user_id' not in row
    assert '[account-boundary]' in capsys.readouterr().out


def test_freeze_and_release_block_a_row_with_no_owner(tmp_path, monkeypatch, capsys):
    """A parked letter is a letter. A missing or foreign owner is logged
    and never reaches the mail provider, on the way in or the way out.
    """
    import json
    from digest_sender import DigestSender
    from oneshot_format import stamp_live_format
    import email_service
    import web_server

    db = _db(tmp_path, 'freeze.db')
    ada = db.create_user('ada-freeze@example.com', 'g-ada-z', 'Ada')
    db.log_digest(1, 1, 'prior digest', user_id=ada)
    sent = []

    def _fake_send(*args, **kwargs):
        sent.append(kwargs or args)
        return {'id': 'should-not-send'}

    monkeypatch.setattr(email_service, 'send_email', _fake_send)
    sender = DigestSender(MagicMock(), 'https://dailynest.io', db, user_id=ada)
    sender._oneshot_path = True
    stamp_live_format(sender)
    sender._freeze_park = {'release_at': '2026-10-18T11:00:00+00:00'}
    missing = {'title': 'Bring a water bottle', 'child': 'Ari',
               'date': '2026-10-18'}
    with pytest.raises(ForeignAccountItem):
        sender.generate_and_send(
            ['ada-freeze@example.com'],
            {'events': [missing], '_ownership_unproven': True},
            1)
    assert sent == []
    assert db.get_open_hold_for_user(ada) is None
    assert 'account_id' not in missing

    foreign = {'title': 'Ada picnic', 'user_id': 'someone-else',
               'date': '2026-10-18'}
    with pytest.raises(ForeignAccountItem):
        sender.generate_and_send(
            ['ada-freeze@example.com'],
            {'events': [foreign], '_ownership_unproven': True},
            1)
    assert sent == []
    assert db.get_open_hold_for_user(ada) is None

    bare = db.create_held_digest(
        ada, 'ada-freeze@example.com',
        'first_letter_freeze|' + json.dumps(
            {'release_at': '2026-10-18T11:00:00+00:00'}),
        '<html><body>Leaked picnic from the shared calendar</body></html>',
        subject='Leaked picnic from the shared calendar',
        text_body='Leaked picnic from the shared calendar',
        recipients=json.dumps(['ada-freeze@example.com']))
    missing_proof = web_server._claim_and_release_held_digest(
        db, db.get_held_digest(bare), ['ada-freeze@example.com'])
    assert missing_proof['sent'] == []
    assert db.get_held_digest(bare)['status'] == 'held'

    forged = db.create_held_digest(
        ada, 'ada-freeze@example.com',
        'first_letter_freeze|' + json.dumps({
            'release_at': '2026-10-18T11:00:00+00:00',
            'account_ownership': {
                'recipient': ada, 'rows': 1, 'owners': [ada],
            },
        }),
        '<html><body>Leaked picnic from the shared calendar</body></html>',
        subject='Leaked picnic from the shared calendar',
        text_body='Leaked picnic from the shared calendar',
        recipients=json.dumps(['ada-freeze@example.com']))
    db.set_app_state('parked_rows:%s' % forged, json.dumps({
        'parsed': {'events': [{
            'title': 'Leaked picnic from the shared calendar',
            'user_id': 'someone-else',
        }]},
    }))
    foreign_rows = web_server._claim_and_release_held_digest(
        db, db.get_held_digest(forged), ['ada-freeze@example.com'])
    assert foreign_rows['sent'] == []
    assert sent == []
    assert db.get_held_digest(forged)['status'] == 'held'
    assert '[account-boundary]' in capsys.readouterr().out


def test_live_send_blocks_another_accounts_row(tmp_path, monkeypatch, capsys):
    db = _db(tmp_path, 'send-foreign.db')
    ada = db.create_user('ada-foreign@example.com', 'g-ada-f', 'Ada')
    db.log_digest(1, 1, 'prior digest', user_id=ada)
    sent = []

    def _fake_send(*args, **kwargs):
        sent.append(kwargs or args)
        return {'id': 'should-not-send'}

    import email_service
    monkeypatch.setattr(email_service, 'send_email', _fake_send)
    from digest_sender import DigestSender
    sender = DigestSender(MagicMock(), 'https://dailynest.io', db, user_id=ada)
    with pytest.raises(ForeignAccountItem):
        sender.generate_and_send(
            ['ada-foreign@example.com'],
            {'events': [{
                'title': 'Ada picnic',
                'user_id': 'someone-else',
                'date': '2026-10-18',
            }], '_ownership_unproven': True},
            1)
    assert sent == []
    assert '[account-boundary]' in capsys.readouterr().out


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
    ada = db.create_user('ada-mkt@example.com', 'g-ada-m', 'Ada')
    bea = db.create_user('bea-mkt@example.com', 'g-bea-m', 'Bea')
    db.upsert_learned_marketing_sender(
        'museum.example', status='active', reason='blast',
        sample_subjects='Family A subject line', user_id=ada)
    assert db.get_active_marketing_domains(ada) == {'museum.example'}
    assert db.get_active_marketing_domains(bea) == set()
    assert db.get_active_marketing_domains() == set()
    with db._connection() as conn:
        stored = conn.execute(
            "SELECT sample_subjects FROM learned_marketing_senders "
            "WHERE domain = 'museum.example' AND user_id = ?",
            (ada,)).fetchone()[0]
    assert stored == ''


def test_copy_ids_are_assigned_above_the_originals(tmp_path):
    from school_calendar_ownership import _assign_fresh_ids, _swap_sqlite
    rows = [{'id': 1}, {'id': None}, {'id': 2}]
    _assign_fresh_ids(rows)
    assert [row['id'] for row in rows] == [1, 3, 2]

    db = _db(tmp_path, 'ids.db')
    planned = {
        'calendars': [{
            'id': 1, 'user_id': '__quarantine__', 'school_key': 'riverside',
            'school_name': 'Riverside', 'feed_url': '', 'source_url': '',
            'source': 'web', 'status': 'active', 'last_fetched_at': None,
            'last_error': None, 'created_at': None,
        }],
        'events': [
            {'id': 1, 'user_id': '__quarantine__', 'calendar_id': 1,
             'date': '2026-11-01', 'end_date': None, 'title': 'First',
             'kind': 'no_school', 'raw_uid': ''},
            {'id': None, 'user_id': '__quarantine__', 'calendar_id': 1,
             'date': '2026-11-02', 'end_date': None, 'title': 'Copy',
             'kind': 'no_school', 'raw_uid': ''},
            {'id': 2, 'user_id': '__quarantine__', 'calendar_id': 1,
             'date': '2026-11-03', 'end_date': None, 'title': 'Second',
             'kind': 'no_school', 'raw_uid': ''},
        ],
        'changes': [
            {'id': 1, 'user_id': '__quarantine__', 'calendar_id': 1,
             'date': '2026-11-01', 'old_date': None, 'title': 'First',
             'change': 'added', 'detected_at': None, 'reported_at': None},
            {'id': None, 'user_id': '__quarantine__', 'calendar_id': 1,
             'date': '2026-11-02', 'old_date': None, 'title': 'Copy',
             'change': 'added', 'detected_at': None, 'reported_at': None},
            {'id': 2, 'user_id': '__quarantine__', 'calendar_id': 1,
             'date': '2026-11-03', 'old_date': None, 'title': 'Second',
             'change': 'added', 'detected_at': None, 'reported_at': None},
        ],
        'announcements': [],
    }
    with db._connection() as conn:
        _swap_sqlite(conn, planned)
        event_ids = [row[0] for row in conn.execute(
            'SELECT id FROM school_calendar_events ORDER BY date')]
        change_ids = [row[0] for row in conn.execute(
            'SELECT id FROM school_calendar_changes ORDER BY date')]
    assert event_ids == [1, 3, 2]
    assert change_ids == [1, 3, 2]


def test_approve_fetches_each_family_separately(tmp_path, monkeypatch):
    import school_calendar_review as review
    db = _db(tmp_path, 'approve.db')
    ada = db.create_user('ada-ap@example.com', 'g-ada-ap', 'Ada')
    bea = db.create_user('bea-ap@example.com', 'g-bea-ap', 'Bea')
    proposal = {
        'id': 'p-approve',
        'kind': 'calendar',
        'status': 'pending',
        'school': 'Riverside Elementary',
        'school_key': 'riverside',
        'families': ['ada-ap@example.com', 'bea-ap@example.com'],
        'source_url': 'https://riverside.example/calendar.ics',
        'n_structure': 1,
        'days_off': [],
        'zip_ok': False,
        'discovery': {'_candidate': {
            'url': 'https://riverside.example/calendar.ics',
            'origin': 'web',
            'dates': [{
                'date': '2026-11-01',
                'title': 'Proposal copy must not be saved',
                'kind': 'no_school',
            }],
        }},
    }
    db.add_child(ada, 'Ari', school='Riverside Elementary')
    db.add_child(bea, 'Bo', school='Riverside Elementary')
    monkeypatch.setattr(review, 'load', lambda pid: dict(proposal))
    monkeypatch.setattr(review, 'save', lambda saved: None)
    calls = []

    def follow(url, **kwargs):
        calls.append(url)
        return {'dates': [{
            'date': '2026-11-20',
            'title': 'Own fetch %s' % len(calls),
            'kind': 'no_school',
        }]}

    monkeypatch.setattr(sc, 'follow_calendar_url', follow)
    ok, msg = review.approve(db, 'p-approve', as_of=__import__('datetime').date(2026, 10, 17))
    assert ok, msg
    assert calls == [
        'https://riverside.example/calendar.ics',
        'https://riverside.example/calendar.ics',
    ]
    ada_titles = {
        row['title'] for row in db.get_school_calendar_events_for_user(ada)}
    bea_titles = {
        row['title'] for row in db.get_school_calendar_events_for_user(bea)}
    assert ada_titles == {'Own fetch 1'}
    assert bea_titles == {'Own fetch 2'}
    assert 'Proposal copy must not be saved' not in ada_titles
    assert 'Proposal copy must not be saved' not in bea_titles
    ada_letter = _letter(
        db, ada, [{'name': 'Ari', 'school': 'Riverside Elementary'}])
    bea_letter = _letter(
        db, bea, [{'name': 'Bo', 'school': 'Riverside Elementary'}])
    assert 'Own fetch 1' in ada_letter
    assert 'Own fetch 2' in bea_letter
    assert 'Own fetch 1' not in bea_letter
    assert 'Own fetch 2' not in ada_letter
    assert 'Proposal copy must not be saved' not in ada_letter
    assert 'Proposal copy must not be saved' not in bea_letter


def test_two_fieldston_accounts_fetch_the_same_public_url_and_keep_their_own_days(
        tmp_path):
    import public_calendar_sources as pcs
    db = _db(tmp_path, 'fieldston.db')
    ada = db.create_user('ada-fs@example.com', 'g-ada-fs', 'Ada')
    bea = db.create_user('bea-fs@example.com', 'g-bea-fs', 'Bea')
    db.add_child(ada, 'Ari', school='Ethical Culture Fieldston School')
    db.add_child(bea, 'Bo', school='Fieldston')
    public_title = 'Fieldston public closure - school closed'
    ics = (
        'BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\n'
        'SUMMARY:%s\nDTSTART;VALUE=DATE:20261201\n'
        'END:VEVENT\nEND:VCALENDAR\n' % public_title)
    target = 'https://www.ecfs.org/ecfs-short-calendar'

    def fake_get(url, *a, **k):
        if url.rstrip('/') == target.rstrip('/'):
            return ics, 'text/calendar', None
        return '<html></html>', 'text/html', None

    for uid, school in ((ada, 'Ethical Culture Fieldston School'),
                        (bea, 'Fieldston')):
        sc.discover_school(
            db, school, user_id=uid, execute=True,
            http_get=fake_get, scan_pdfs=True)

    ada_rows = db.get_school_calendar_events_for_user(ada)
    bea_rows = db.get_school_calendar_events_for_user(bea)

    def _pairs(rows):
        return {(r['title'], str(r['date'])[:10]) for r in rows}

    assert _pairs(ada_rows) == _pairs(bea_rows)
    assert (public_title, '2026-12-01') in _pairs(ada_rows)
    ada_cal = sc.find_calendar(
        db, 'Ethical Culture Fieldston School', user_ctx=sc.user_context(db, ada))
    bea_cal = sc.find_calendar(
        db, 'Fieldston', user_ctx=sc.user_context(db, bea))
    assert ada_cal and bea_cal
    assert ada_cal['id'] != bea_cal['id']
    assert ada_cal['user_id'] == ada and bea_cal['user_id'] == bea
    assert ada != bea
    assert ada_cal['registry_version'] == 1
    assert bea_cal['registry_version'] == 1
    assert ada_cal['source_url'].rstrip('/') == target.rstrip('/')
    assert bea_cal['source_url'].rstrip('/') == target.rstrip('/')

    only = 'Ada only fieldston upload'
    sc.apply_dates(
        db, 'Ethical Culture Fieldston School',
        'Ethical Culture Fieldston School',
        [{'date': '2026-11-20', 'title': only, 'kind': 'no_school'}],
        source='web', merge=True, user_id=ada)
    ada_titles = {r['title'] for r in db.get_school_calendar_events_for_user(ada)}
    bea_titles = {r['title'] for r in db.get_school_calendar_events_for_user(bea)}
    assert only in ada_titles and only not in bea_titles
    ada_letter = _letter(db, ada, [
        {'name': 'Ari', 'school': 'Ethical Culture Fieldston School'}])
    bea_letter = _letter(db, bea, [{'name': 'Bo', 'school': 'Fieldston'}])
    assert only in ada_letter
    assert only not in bea_letter
    assert only not in _dashboard(db, bea)
    assert public_title in ada_letter and public_title in bea_letter
    for row in pcs.entries().values():
        assert 'title' not in row and 'date' not in row


def test_a_dropped_foreign_mailbox_refuses_the_send():
    """Dropping the foreign row is not enough. The letter must refuse."""
    from account_boundary import (
        ACCOUNT_ISOLATION_REFUSAL, carry_source_owner,
        refusal_for_foreign_mailbox)
    parsed = {'events': [
        {'title': 'spelling test'},
        {'title': 'grandparents', 'source_mailbox_user_id': '',
         '_source_mailbox_user_id_claim': 'someone-else-entirely'},
    ]}
    carry_source_owner('me', parsed)
    assert [r['title'] for r in parsed['events']] == ['spelling test']
    refused = refusal_for_foreign_mailbox(parsed)
    assert refused['error_code'] == ACCOUNT_ISOLATION_REFUSAL
    assert refused['error']
    assert 'events' not in refused and 'action_items' not in refused
    assert 'grandparents' not in refused['error']
    assert refusal_for_foreign_mailbox({'events': [{'title': 'mine'}]}) is None


def test_carry_source_owner_drops_only_unverified_foreign_claims(capsys):
    import account_boundary
    from account_boundary import carry_source_owner
    before = account_boundary.DROPPED_FOREIGN_MAILBOX
    parsed = {'events': [
        {'title': 'spelling test'},
        {'title': 'grandparents', 'source_mailbox_user_id': '',
         '_source_mailbox_user_id_claim': 'someone-else-entirely'},
        {'title': 'mine', 'source_mailbox_user_id': 'me',
         '_source_mailbox_user_id_claim': 'someone-else-entirely'},
        {'title': 'partner', 'source_mailbox_user_id': 'partner'},
    ]}
    carry_source_owner('me', parsed)
    titles = [r['title'] for r in parsed['events']]
    assert titles == ['spelling test', 'mine', 'partner']
    spelling = parsed['events'][0]
    assert spelling['user_id'] == spelling['account_id'] == spelling['owner_id'] == 'me'
    assert account_boundary.DROPPED_FOREIGN_MAILBOX == before + 1
    logged = capsys.readouterr().out
    assert '[account-boundary] dropped 1 row(s) recipient=me' in logged
    assert 'grandparents' not in logged
    assert 'someone-else-entirely' not in logged
    quiet = {'events': [
        {'title': 'kept', '_source_mailbox_user_id_claim': 'someone-else-entirely'},
    ]}
    carry_source_owner('', quiet)
    assert [r['title'] for r in quiet['events']] == ['kept']
    assert account_boundary.DROPPED_FOREIGN_MAILBOX == before + 1
    assert 'kept' not in capsys.readouterr().out
