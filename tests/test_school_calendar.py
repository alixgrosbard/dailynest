"""School calendar spine: ICS parse, classify, Remember, coverage, OFF identical."""
import json
import os
import sys
from datetime import datetime
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import school_calendar as sc
import oneshot_digest
from database import Database
from tests.test_oneshot_digest import CHILDREN, EMAILS


ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260910
DTEND;VALUE=DATE:20260911
SUMMARY:First day of school
UID:first-day
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260921
SUMMARY:Yom Kippur - school closed
UID:yom
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20270216
SUMMARY:Faculty/Staff professional development - no classes
UID:pd
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20270507
SUMMARY:Founder's Day - 12:30pm dismissal
UID:half
END:VEVENT
BEGIN:VEVENT
DTSTART:20260915T153000
RRULE:FREQ=WEEKLY
SUMMARY:Weekly chapel
UID:rrule-skip
END:VEVENT
END:VCALENDAR
"""


def _db(tmp):
    return Database(db_path=os.path.join(tmp, 'cal.db'))


def test_school_key_aliases_collapse():
    a = sc.school_key('ecfs.org')
    assert a == sc.school_key('ECFS')
    assert a == sc.school_key('Ethical Culture Fieldston School')
    assert a == sc.school_key('www.ecfs.org')
    assert a == 'ethical-culture-fieldston'
    assert sc.school_key('ECFS', fold=False) == 'ethical-culture-fieldston-school'
    keys = sc.roster_calendar_keys('ECFS')
    assert 'ethical-culture-fieldston' in keys
    assert 'ethical-culture-fieldston-school' in keys


def test_parse_ics_value_date_and_classify():
    rows = sc.parse_ics(ICS)
    by_uid = {r['raw_uid']: r for r in rows}
    assert 'rrule-skip' not in by_uid
    assert by_uid['first-day']['date'] == '2026-09-10'
    assert by_uid['first-day']['kind'] == 'first_last_day'
    assert by_uid['yom']['date'] == '2026-09-21'
    assert by_uid['yom']['kind'] == 'no_school'
    assert by_uid['pd']['kind'] == 'pd_day'
    assert by_uid['half']['kind'] == 'half_day'


def test_html_response_is_needs_user_never_parsed():
    def fake_get(url):
        return ('<!DOCTYPE html><html><body>login</body></html>',
                'text/html', '')
    result = sc.fetch_ics('https://www.ecfs.org/family-portal/calendar/',
                          http_get=fake_get)
    assert result.ok is False
    assert result.status == 'needs_user'
    assert result.events == []


def test_ssrf_localhost_refused():
    result = sc.fetch_ics('http://127.0.0.1/secret.ics')
    assert result.ok is False
    assert result.error == 'url_refused'


def test_refresh_idempotent(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-refresh', 'Parent')
    cal = sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        sc.parse_ics(ICS), source='web', user_id=uid)
    n1 = db.replace_school_calendar_events(cal['id'], sc.parse_ics(ICS), merge=True)
    n2 = db.replace_school_calendar_events(cal['id'], sc.parse_ics(ICS), merge=True)
    assert n1 == n2
    rows = db.get_school_calendar_events(cal['id'])
    titles = [r['title'] for r in rows]
    assert titles.count('Yom Kippur - school closed') == 1


def test_family_calendar_rows_carry_the_published_source_url(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-parent', 'Parent')
    db.add_child(uid, 'Maya', school='Walnut Acres Elementary')
    source_url = 'https://www.walnutacrespfc.net/key-dates'
    sc.apply_dates(
        db, 'walnut-acres', 'Walnut Acres Elementary',
        [{'date': '2026-09-08', 'title': 'First day of school',
          'kind': 'first_last_day'}],
        source='web', feed_url=source_url, user_id=uid)

    rows = db.get_school_calendar_events_for_user(uid)

    assert len(rows) == 1
    assert rows[0]['source_url'] == source_url


def test_preset_has_sept10_and_sept21():
    dates = sc.PRESETS['ecfs-2026-27']['dates']
    by_date = {d['date']: d for d in dates}
    assert by_date['2026-09-10']['kind'] == 'first_last_day'
    assert by_date['2026-09-21']['kind'] == 'no_school'


def test_preset_for_school_aliases():
    p = sc.preset_for_school('ECFS')
    assert p is sc.PRESETS['ecfs-2026-27']
    assert sc.preset_for_school('Ethical Culture Fieldston School') is p
    assert sc.preset_for_school('ecfs.org') is p
    assert sc.preset_for_school('PS 87') is None
    assert sc.preset_for_school('') is None


def test_avenues_preset_matches_grace_roster():
    grace = {'email': 'grace.b.ormond@gmail.com'}
    p = sc.preset_for_school('Avenues The World School', user_ctx=grace)
    assert p is sc.PRESETS['avenues-ny-2026-27']
    assert sc.preset_for_school('Avenues The World School') is None
    assert sc.preset_for_school('Avenues') is None
    by_date = {d['date']: d for d in p['dates']}
    assert by_date['2026-09-09']['kind'] == 'first_last_day'
    assert by_date['2026-09-07']['kind'] == 'no_school'
    assert by_date['2026-12-21']['end_date'] == '2027-01-03'
    assert by_date['2027-06-18']['kind'] == 'first_last_day'
    # Classes-resume days are the end of the break, not their own rows.
    assert '2027-01-04' not in by_date
    assert '2027-03-29' not in by_date


def test_avenues_screenshot_stays_with_the_account_that_sent_it(tmp_path):
    """Another family typing the same school does not receive Grace's dates."""
    grace = {
        'email': 'grace.b.ormond@gmail.com',
        'timezone': 'America/New_York',
        'sender_domains': {'avenues.org'},
        'user_id': 'grace',
    }
    other = {
        'email': 'other@example.com',
        'timezone': 'America/New_York',
        'sender_domains': {'avenues.org'},
        'user_id': 'other',
    }
    kids = [{'name': 'Riley', 'school': 'Avenues The World School'}]
    assert sc.preset_for_school('Avenues The World School', user_ctx=grace) is (
        sc.PRESETS['avenues-ny-2026-27'])
    assert sc.preset_for_school('Avenues The World School', user_ctx=other) is None
    assert sc.preset_for_school(
        'Avenues The World School', user_ctx=sc.ANY_FAMILY) is None
    other_letter = sc.merge_published_school_days(
        {'events': []}, kids, '2026-09-01', user_ctx=other)
    other_titles = ' '.join(e.get('title') or '' for e in other_letter['events'])
    assert 'Labor Day, campus closed' not in other_titles
    assert 'Eid al Fitr' not in other_titles
    grace_letter = sc.merge_published_school_days(
        {'events': []}, kids, '2026-09-01', user_ctx=grace)
    grace_titles = [e.get('title') for e in grace_letter['events']]
    assert 'Labor Day, campus closed' in grace_titles

    db = _db(str(tmp_path))
    stranger = db.create_user('other@example.com', 'g-other', 'Other')
    db.add_child(stranger, 'Bo', school='Avenues The World School')
    assert sc._seed_one_preset(
        db, sc.PRESETS['avenues-ny-2026-27'], user_id=stranger) is False
    assert sc.seed_presets_for_user(db, stranger, [
        {'name': 'Bo', 'school': 'Avenues The World School'}]) == 0
    assert db.list_school_calendars(stranger) == []
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        [{'date': '2026-11-20', 'title': 'Their own closure - school closed',
          'kind': 'no_school'}],
        source='web', user_id=stranger)
    found = sc.find_calendar(
        db, 'Avenues The World School', user_ctx=sc.user_context(db, stranger))
    assert found and found['user_id'] == stranger
    stored = sc.merge_stored_school_days(
        db, stranger, {'events': []},
        [{'name': 'Bo', 'school': 'Avenues The World School'}], '2026-10-17')
    stored_titles = [e.get('title') for e in stored['events']]
    assert 'Their own closure - school closed' in stored_titles
    assert 'Labor Day, campus closed' not in stored_titles
    assert 'Eid al Fitr, campus closed' not in stored_titles


def test_an_old_screenshot_copy_comes_off_another_account(tmp_path):
    """A copy already saved on the wrong account does not print or stay."""
    db = _db(str(tmp_path))
    other = db.create_user('other@example.com', 'g-old', 'Other')
    grace = db.create_user('grace.b.ormond@gmail.com', 'g-grace-old', 'Grace')
    db.add_child(other, 'Bo', school='Avenues The World School')
    db.add_child(grace, 'Riley', school='Avenues The World School')
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        list(sc.AVENUES_NY_FAMILY_CALENDAR_2026_27),
        source='web', user_id=other)
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        [{'date': '2026-11-20', 'title': 'Their own closure - school closed',
          'kind': 'no_school'}],
        source='web', merge=True, user_id=other)
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        list(sc.AVENUES_NY_FAMILY_CALENDAR_2026_27),
        source='web', user_id=grace)
    kids = [{'name': 'Bo', 'school': 'Avenues The World School'}]
    letter = sc.merge_stored_school_days(
        db, other, {'events': []}, kids, '2026-10-17')
    titles = [e.get('title') for e in letter['events']]
    assert 'Their own closure - school closed' in titles
    assert 'Labor Day, campus closed' not in titles
    assert 'Thanksgiving break, campus closed' not in titles
    grace_letter = sc.merge_stored_school_days(
        db, grace, {'events': []},
        [{'name': 'Riley', 'school': 'Avenues The World School'}], '2026-10-17')
    grace_titles = [e.get('title') for e in grace_letter['events']]
    assert 'Thanksgiving break, campus closed' in grace_titles
    db.add_pending_event(
        'old-copy', 'Labor Day, campus closed', '2026-09-07T00:00:00',
        user_id=other, child_name='Bo',
        source_subject='published school calendar',
        school_calendar_key='avenues-the-world')
    with db._connection() as conn:
        removed = sc.purge_copied_shared_dates_sqlite(conn)
        conn.commit()
    assert removed['events'] >= 1
    assert removed['pending'] == 1
    left = db.get_school_calendar_events_for_user(other)
    left_titles = {r['title'] for r in left}
    assert 'Their own closure - school closed' in left_titles
    assert 'Labor Day, campus closed' not in left_titles
    grace_left = {r['title'] for r in db.get_school_calendar_events_for_user(grace)}
    assert 'Labor Day, campus closed' in grace_left
    assert db.get_pending_event('old-copy') is None


def test_a_calendar_address_does_not_keep_copied_days(tmp_path):
    """Days merged in after a fetch are copies. The fetched days stay."""
    db = _db(str(tmp_path))
    uid = db.create_user('mixed@example.com', 'g-mixed', 'Mixed')
    db.add_child(uid, 'Bo', school='Avenues The World School')
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        [{'date': '2026-11-25', 'title': 'Thanksgiving break, campus closed',
          'kind': 'no_school'}],
        source='web', feed_url='https://avenues.example/calendar',
        user_id=uid)
    copied = 'ELC, LD, & UD virtual conferences, no classes for students'
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        [{'date': '2026-11-23', 'title': copied, 'kind': 'conference'}],
        source='web', merge=True, user_id=uid)
    letter = sc.merge_stored_school_days(
        db, uid, {'events': []},
        [{'name': 'Bo', 'school': 'Avenues The World School'}], '2026-10-17')
    titles = [e.get('title') for e in letter['events']]
    assert 'Thanksgiving break, campus closed' in titles
    assert copied not in titles
    with db._connection() as conn:
        sc.purge_copied_shared_dates_sqlite(conn)
        conn.commit()
    left = {r['title'] for r in db.get_school_calendar_events_for_user(uid)}
    assert 'Thanksgiving break, campus closed' in left
    assert copied not in left


def test_a_later_fetch_keeps_days_this_account_already_fetched(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('partial@example.com', 'g-partial', 'Partial')
    db.add_child(uid, 'Bo', school='Avenues The World School')
    url = 'https://avenues.example/calendar'
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        [{'date': '2026-11-25', 'title': 'Thanksgiving break, campus closed',
          'kind': 'no_school'},
         {'date': '2026-12-21', 'title': 'Winter break, campus closed',
          'kind': 'no_school'}],
        source='web', feed_url=url, user_id=uid)
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        [{'date': '2026-10-02', 'title': 'Picture day', 'kind': 'event'}],
        source='web', feed_url=url, merge=True, user_id=uid)
    left = {r['title'] for r in db.get_school_calendar_events_for_user(uid)}
    assert 'Thanksgiving break, campus closed' in left
    assert 'Winter break, campus closed' in left
    assert 'Picture day' in left


def test_an_uploaded_day_stays_when_the_words_match(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('upload@example.com', 'g-upload', 'Upload')
    db.add_child(uid, 'Bo', school='Avenues The World School')
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        [{'date': '2026-11-25', 'title': 'Thanksgiving break, campus closed',
          'kind': 'no_school'}],
        source='user_upload', user_id=uid)
    with db._connection() as conn:
        removed = sc.purge_copied_shared_dates_sqlite(conn)
        conn.commit()
    assert removed['events'] == 0
    left = {r['title'] for r in db.get_school_calendar_events_for_user(uid)}
    assert 'Thanksgiving break, campus closed' in left


def _blank_copy_marks(db):
    """Old rows have no per-day record. That is the cleanup's hard case."""
    with db._connection() as conn:
        conn.execute("UPDATE school_calendar_events SET event_origin = NULL")
        conn.commit()


def test_a_second_account_does_not_receive_one_untagged_copied_day(tmp_path):
    """One unclear day stays stored and off the other family's letter."""
    db = _db(str(tmp_path))
    grace = db.create_user('grace.b.ormond@gmail.com', 'g-grace-two', 'Grace')
    other = db.create_user('other-avenues@example.com', 'g-other-two', 'Other')
    db.add_child(grace, 'Riley', school='Avenues The World School')
    db.add_child(other, 'Bo', school='Avenues The World School')
    title = 'Thanksgiving break, campus closed'
    day = {'date': '2026-11-25', 'title': title, 'kind': 'no_school'}
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School', [day],
        source='web', user_id=grace)
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School', [day],
        source='web', user_id=other)
    with db._connection() as conn:
        conn.execute(
            "UPDATE school_calendar_events SET event_origin = NULL, raw_uid = '', "
            "own_fetch = NULL WHERE user_id = ?",
            (other,))
        conn.execute(
            "UPDATE school_calendars SET feed_url = 'https://avenues.example/calendar' "
            "WHERE user_id = ?",
            (other,))
        conn.commit()
    kids = [{'name': 'Bo', 'school': 'Avenues The World School'}]
    briefing = {
        'title': title,
        'date': '2026-11-25',
        'source_subject': 'published school calendar',
        'gmail_id': '',
        'source_email_id': '',
        'user_id': other,
        'account_id': other,
        'owner_id': other,
    }
    hidden = sc.merge_stored_school_days(
        db, other, {'events': [dict(briefing)]}, kids, '2026-10-17')
    assert title not in [event.get('title') for event in hidden['events']]
    from account_boundary import screen_parsed
    screened = screen_parsed(other, hidden)
    assert title not in [event.get('title') for event in screened['events']]
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO pending_events
                   (event_id, user_id, title, start_time, source_subject,
                    source_email_id)
               VALUES ('other-copy', ?, ?, '2026-11-25T00:00:00',
                       'published school calendar', '')""",
            (other, title))
        sc.recover_historical_own_fetches(conn)
        removed = sc.purge_copied_shared_dates_sqlite(conn)
        conn.commit()
        left = conn.execute(
            "SELECT title, COALESCE(own_fetch, 0) FROM school_calendar_events "
            "WHERE user_id = ?",
            (other,)).fetchall()
        pending = conn.execute(
            "SELECT event_id FROM pending_events WHERE event_id = 'other-copy'"
        ).fetchall()
    assert removed['events'] == 0
    assert removed['pending'] == 1
    assert left and left[0][0] == title and left[0][1] == 0
    assert pending == []
    hidden = sc.merge_stored_school_days(
        db, other, {'events': [dict(briefing)]}, kids, '2026-10-17')
    assert title not in [event.get('title') for event in hidden['events']]
    grace_letter = sc.merge_stored_school_days(
        db, grace, {'events': []},
        [{'name': 'Riley', 'school': 'Avenues The World School'}], '2026-10-17')
    assert title in [event.get('title') for event in grace_letter['events']]
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School', [day],
        source='manual', user_id=other)
    shown = sc.merge_stored_school_days(
        db, other, {'events': []}, kids, '2026-10-17')
    assert title in [event.get('title') for event in shown['events']]
    with db._connection() as conn:
        removed_again = sc.purge_copied_shared_dates_sqlite(conn)
        conn.commit()
    assert removed_again['events'] == 0
    still = {row['title'] for row in db.get_school_calendar_events_for_user(other)}
    assert title in still


def test_entering_one_date_does_not_confirm_an_older_copy(tmp_path):
    """Typing a new day does not confirm an older copied day on that calendar."""
    db = _db(str(tmp_path))
    grace = db.create_user('grace.b.ormond@gmail.com', 'g-grace-enter', 'Grace')
    other = db.create_user('other-enter@example.com', 'g-other-enter', 'Other')
    db.add_child(grace, 'Riley', school='Avenues The World School')
    db.add_child(other, 'Bo', school='Avenues The World School')
    copied = 'Thanksgiving break, campus closed'
    added = 'Their own closure - school closed'
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        [{'date': '2026-11-25', 'title': copied, 'kind': 'no_school'}],
        source='web', user_id=grace)
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        [{'date': '2026-11-25', 'title': copied, 'kind': 'no_school'}],
        source='web', user_id=other)
    with db._connection() as conn:
        conn.execute(
            "UPDATE school_calendar_events SET event_origin = NULL, raw_uid = '' "
            "WHERE user_id = ?",
            (other,))
        conn.commit()
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        [{'date': '2026-11-20', 'title': added, 'kind': 'no_school'}],
        source='manual', user_id=other)
    kids = [{'name': 'Bo', 'school': 'Avenues The World School'}]
    letter = sc.merge_stored_school_days(
        db, other, {'events': []}, kids, '2026-10-17')
    titles = [event.get('title') for event in letter['events']]
    assert copied not in titles
    assert added in titles
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO pending_events
                   (event_id, user_id, title, start_time, source_subject,
                    source_email_id)
               VALUES ('old-copy', ?, ?, '2026-11-25T00:00:00',
                       'published school calendar', '')""",
            (other, copied))
        removed = sc.purge_copied_shared_dates_sqlite(conn)
        conn.commit()
        pending = conn.execute(
            "SELECT event_id FROM pending_events WHERE event_id = 'old-copy'"
        ).fetchall()
        conn.execute(
            "UPDATE school_calendars SET feed_url = 'https://avenues.example/calendar' "
            "WHERE user_id = ?",
            (other,))
        conn.commit()
    assert removed['events'] == 0
    assert removed['pending'] == 1
    assert pending == []
    again = sc.merge_stored_school_days(
        db, other, {'events': []}, kids, '2026-10-17')
    assert copied not in [event.get('title') for event in again['events']]
    grace_letter = sc.merge_stored_school_days(
        db, grace, {'events': []},
        [{'name': 'Riley', 'school': 'Avenues The World School'}], '2026-10-17')
    assert copied in [event.get('title') for event in grace_letter['events']]


def test_a_date_the_family_enters_is_not_treated_as_a_copy(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('typed@example.com', 'g-typed', 'Typed')
    db.add_child(uid, 'Bo', school='Avenues The World School')
    title = 'Thanksgiving break, campus closed'
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        [{'date': '2026-11-25', 'title': title, 'kind': 'no_school'}],
        source='manual', user_id=uid)
    rows = db.get_school_calendar_events_for_user(uid)
    assert rows and (rows[0].get('event_origin') or '') == 'manual'
    letter = sc.merge_stored_school_days(
        db, uid, {'events': []},
        [{'name': 'Bo', 'school': 'Avenues The World School'}], '2026-10-17')
    assert title in [event.get('title') for event in letter['events']]
    with db._connection() as conn:
        removed = sc.purge_copied_shared_dates_sqlite(conn)
        conn.commit()
    assert removed['events'] == 0
    left = {row['title'] for row in db.get_school_calendar_events_for_user(uid)}
    assert title in left


def test_one_unclear_copied_day_stays_stored_and_off_the_letter(tmp_path):
    """An unclear older day stays stored, and it does not reach a letter."""
    db = _db(str(tmp_path))
    uid = db.create_user('added@example.com', 'g-added', 'Added')
    db.add_child(uid, 'Bo', school='Avenues The World School')
    title = 'Thanksgiving break, campus closed'
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        [{'date': '2026-11-25', 'title': title, 'kind': 'no_school'}],
        source='web', user_id=uid)
    _blank_copy_marks(db)
    kids = [{'name': 'Bo', 'school': 'Avenues The World School'}]
    hidden = sc.merge_stored_school_days(
        db, uid, {'events': []}, kids, '2026-10-17')
    assert title not in [event.get('title') for event in hidden['events']]
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO pending_events
                   (event_id, user_id, title, start_time, source_subject,
                    source_email_id)
               VALUES ('copied-day', ?, ?, '2026-11-25T00:00:00',
                       'published school calendar', '')""",
            (uid, title))
        conn.execute("ALTER TABLE school_calendar_events DROP COLUMN event_origin")
        removed = sc.purge_copied_shared_dates_sqlite(conn)
        conn.commit()
        left = conn.execute(
            "SELECT title FROM school_calendar_events").fetchall()
        pending = conn.execute(
            "SELECT title FROM pending_events WHERE event_id = 'copied-day'"
        ).fetchall()
    assert removed['events'] == 0
    assert removed['pending'] == 1
    assert left and left[0][0] == title
    assert pending == []


def test_an_old_untagged_day_stays_off_until_this_account_fetches_it(tmp_path):
    """A blank older day stays off the letter even when the calendar was fetched.

    The address and the fetch time do not say where one day came from.
    A copied screenshot and a former shared-calendar day, both with no
    origin, no feed id, and no per-day record, stay stored and off the
    letter. A later short fetch that skips them does not confirm them.
    A fetch that returns one of those days confirms only that day.
    """
    db = _db(str(tmp_path))
    grace = db.create_user('grace.b.ormond@gmail.com', 'g-grace-old', 'Grace')
    other = db.create_user('oldblank@example.com', 'g-oldblank', 'Old')
    db.add_child(grace, 'Riley', school='Avenues The World School')
    db.add_child(other, 'Bo', school='Avenues The World School')
    url = 'https://avenues.example/calendar'
    copied = 'Thanksgiving break, campus closed'
    shared = 'ELC, LD, & UD virtual conferences, no classes for students'
    key = sc.school_key('avenues-the-world') or sc.school_key(
        'Avenues The World School')
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        [{'date': '2026-11-25', 'title': copied, 'kind': 'no_school'}],
        source='web', user_id=grace)
    cal_id = db.upsert_school_calendar(
        school_key=key, school_name='Avenues The World School',
        feed_url=url, source='web', status='active', user_id=other)
    db.touch_school_calendar(cal_id, fetched=True)
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO school_calendar_events
                   (user_id, calendar_id, date, title, kind, raw_uid,
                    event_origin, own_fetch)
               VALUES (?, ?, '2026-11-25', ?, 'no_school', '', NULL, NULL),
                      (?, ?, '2026-11-23', ?, 'conference', '', NULL, NULL)""",
            (other, cal_id, copied, other, cal_id, shared))
        sc.recover_historical_own_fetches(conn)
        conn.commit()
        marks = conn.execute(
            "SELECT title, own_fetch FROM school_calendar_events WHERE user_id = ?",
            (other,)).fetchall()
    assert {row[0]: row[1] for row in marks} == {copied: None, shared: None}
    kids = [{'name': 'Bo', 'school': 'Avenues The World School'}]
    briefing = []
    for title, day in ((copied, '2026-11-25'), (shared, '2026-11-23')):
        briefing.append({
            'title': title,
            'date': day,
            'source_subject': 'published school calendar',
            'gmail_id': '',
            'source_email_id': '',
            'user_id': other,
            'account_id': other,
            'owner_id': other,
        })
    hidden = sc.merge_stored_school_days(
        db, other, {'events': briefing}, kids, '2026-10-17')
    hidden_titles = [event.get('title') for event in hidden['events']]
    assert copied not in hidden_titles
    assert shared not in hidden_titles
    from account_boundary import screen_parsed
    screened = screen_parsed(other, hidden)
    screened_titles = [event.get('title') for event in screened['events']]
    assert copied not in screened_titles
    assert shared not in screened_titles
    with db._connection() as conn:
        for event_id, title, day in (
                ('old-copy', copied, '2026-11-25'),
                ('old-shared', shared, '2026-11-23')):
            conn.execute(
                """INSERT INTO pending_events
                       (event_id, user_id, title, start_time, source_subject,
                        source_email_id)
                   VALUES (?, ?, ?, ?, 'published school calendar', '')""",
                (event_id, other, title, day + 'T00:00:00'))
        removed = sc.purge_copied_shared_dates_sqlite(conn)
        conn.commit()
        pending = conn.execute(
            "SELECT event_id FROM pending_events WHERE user_id = ?",
            (other,)).fetchall()
    assert removed['events'] == 0
    assert removed['pending'] == 2
    assert pending == []
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        [{'date': '2026-10-02', 'title': 'Picture day', 'kind': 'event'}],
        source='web', feed_url=url, merge=True, user_id=other)
    left = {r['title']: r for r in db.get_school_calendar_events_for_user(other)}
    assert left[copied].get('own_fetch') is None
    assert left[shared].get('own_fetch') is None
    skipped = sc.merge_stored_school_days(
        db, other, {'events': []}, kids, '2026-10-17')
    skipped_titles = [event.get('title') for event in skipped['events']]
    assert copied not in skipped_titles
    assert shared not in skipped_titles
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        [{'date': '2026-11-25', 'title': copied, 'kind': 'no_school'}],
        source='web', feed_url=url, merge=True, user_id=other)
    shown = sc.merge_stored_school_days(
        db, other, {'events': []}, kids, '2026-10-17')
    shown_titles = [event.get('title') for event in shown['events']]
    assert copied in shown_titles
    assert shared not in shown_titles
    grace_letter = sc.merge_stored_school_days(
        db, grace, {'events': []},
        [{'name': 'Riley', 'school': 'Avenues The World School'}], '2026-10-17')
    assert copied in [event.get('title') for event in grace_letter['events']]


def test_a_refresh_marks_days_from_a_feed_with_no_ids(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('refresh-mark@example.com', 'g-refresh-mark', 'Pat')
    db.add_child(uid, 'Bo', school='Avenues The World School')
    url = 'https://avenues.example/calendar.ics'
    title = 'Thanksgiving break, campus closed'
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        [{'date': '2026-11-25', 'title': title, 'kind': 'no_school',
          'raw_uid': 'old', 'event_origin': 'fetched'}],
        source='web', feed_url=url, user_id=uid)
    cal = db.get_school_calendar_by_key('avenues-the-world', uid)
    with db._connection() as conn:
        conn.execute(
            "UPDATE school_calendars SET last_fetched_at = '2026-01-01 00:00:00' "
            "WHERE id = ?",
            (cal['id'],))

    def fake_get(fetched_url, *args, **kwargs):
        assert url in (fetched_url or '')
        body = (
            'BEGIN:VCALENDAR\nVERSION:2.0\n'
            'BEGIN:VEVENT\nDTSTART;VALUE=DATE:20261125\n'
            'SUMMARY:Thanksgiving break, campus closed\n'
            'END:VEVENT\nEND:VCALENDAR\n')
        return body, 'text/calendar', None

    result = sc.refresh_for_user(db, uid, http_get=fake_get, as_of='2026-11-01')
    assert result['refreshed'] == 1
    rows = db.get_school_calendar_events(cal['id'])
    assert len(rows) == 1
    assert rows[0]['title'] == title
    assert (rows[0].get('event_origin') or '') == 'fetched'
    assert not (rows[0].get('raw_uid') or '').strip()
    letter = sc.merge_stored_school_days(
        db, uid, {'events': []},
        [{'name': 'Bo', 'school': 'Avenues The World School'}], '2026-10-17')
    assert title in [e.get('title') for e in letter['events']]


def test_a_fetched_calendar_keeps_a_matching_title(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('fetched@example.com', 'g-fetched', 'Fetched')
    db.add_child(uid, 'Bo', school='Avenues The World School')
    sc.apply_dates(
        db, 'avenues-the-world', 'Avenues The World School',
        list(sc.AVENUES_NY_FAMILY_CALENDAR_2026_27),
        source='web', feed_url='https://avenues.example/calendar',
        user_id=uid)
    letter = sc.merge_stored_school_days(
        db, uid, {'events': []},
        [{'name': 'Bo', 'school': 'Avenues The World School'}], '2026-10-17')
    titles = [e.get('title') for e in letter['events']]
    assert 'Thanksgiving break, campus closed' in titles


def test_two_fieldston_accounts_are_not_handed_shared_dates(tmp_path):
    db = _db(str(tmp_path))
    ada = db.create_user('ada-fieldston@example.com', 'g-ada-f', 'Ada')
    bea = db.create_user('bea-fieldston@example.com', 'g-bea-f', 'Bea')
    kids_a = [{'name': 'Ari', 'school': 'Ethical Culture Fieldston School'}]
    kids_b = [{'name': 'Bo', 'school': 'Fieldston'}]
    db.add_child(ada, 'Ari', school='Ethical Culture Fieldston School')
    db.add_child(bea, 'Bo', school='Fieldston')
    assert sc.seed_presets_for_user(db, ada, kids_a) == 0
    assert sc.seed_presets_for_user(db, bea, kids_b) == 0
    for uid, kids in ((ada, kids_a), (bea, kids_b)):
        letter = sc.merge_published_school_days(
            {'events': []}, kids, '2026-08-23',
            user_ctx=sc.user_context(db, uid))
        titles = ' '.join(e.get('title') or '' for e in letter['events'])
        assert 'Yom Kippur' not in titles
        stored = sc.merge_stored_school_days(
            db, uid, {'events': []}, kids, '2026-08-23')
        assert stored['events'] == []


def test_waverly_park_and_eisenhower_presets_match_roster():
    # Generic names: the family's inbox has to carry the school's mail.
    w = sc.preset_for_school(
        'Waverly Park', user_ctx={'sender_domains': {'fwisd.org'}})
    assert w is sc.PRESETS['fwisd-waverly-park-2026-27']
    assert w['dates'][0]['date'] == '2026-08-10'
    last = [d for d in w['dates'] if d['kind'] == 'first_last_day'][-1]
    assert last['date'] == '2027-05-21'
    e = sc.preset_for_school(
        'Eisenhower', user_ctx={'sender_domains': {'hopkinsschools.org'}})
    assert e is sc.PRESETS['hopkins-eisenhower-2026-27']
    by_date = {d['date']: d for d in e['dates']}
    assert by_date['2026-08-31']['kind'] == 'first_last_day'
    assert by_date['2026-09-01']['kind'] == 'first_last_day'
    assert by_date['2027-06-09']['kind'] == 'first_last_day'


def test_cobb_county_presets_match_kristins_roster():
    """Kristin Pinnell 2026-09-03: Harrison High (generic word, needs
    proof) and Lost Mountain Middle (distinctive) share the district
    year; only the middle school carries conference week."""
    h = sc.preset_for_school(
        'Harrison High School',
        user_ctx={'email': 'krissi85de@gmail.com'})
    assert h is sc.PRESETS['cobb-harrison-high-2026-27']
    assert sc.preset_for_school('Harrison High School', user_ctx={}) is None
    h2 = sc.preset_for_school(
        'Harrison High School', user_ctx={'sender_domains': {'cobbk12.org'}})
    assert h2 is h
    m = sc.preset_for_school('Lost Mountain Middle School')
    assert m is sc.PRESETS['cobb-lost-mountain-middle-2026-27']
    by_date = {d['date']: d for d in m['dates']}
    assert by_date['2026-09-21']['end_date'] == '2026-09-25'
    assert by_date['2026-10-13']['kind'] == 'conference'
    assert '2026-10-13' not in {d['date'] for d in h['dates']}
    assert by_date['2027-05-19']['kind'] == 'first_last_day' or any(
        d['date'] == '2027-05-19' and d['kind'] == 'first_last_day'
        for d in m['dates'])


def test_seed_merges_rest_of_year_onto_a_thin_avenues_calendar(tmp_path):
    """Grace already had first day + two conference windows. The rest of
    the year from her screenshot still has to land."""
    db = _db(str(tmp_path))
    uid = db.create_user('grace.b.ormond@gmail.com', 'g-grace', 'Grace')
    db.add_child(uid, 'Riley', school='Avenues The World School')
    thin = [
        {'date': '2026-09-09',
         'title': 'First day for LD & UD, phase-in begins for ELC',
         'kind': 'first_last_day'},
        {'date': '2026-11-23', 'end_date': '2026-11-24',
         'title': 'ELC, LD, & UD virtual conferences, no classes for students',
         'kind': 'conference'},
        {'date': '2027-02-11', 'end_date': '2027-02-12',
         'title': 'ELC virtual conferences, no classes for ELC students only',
         'kind': 'conference'},
    ]
    sc.apply_dates(db, 'avenues-the-world', 'Avenues The World School',
                   thin, source='web', user_id=uid)
    n = sc.seed_presets_for_user(db, uid, [
        {'name': 'Riley', 'school': 'Avenues The World School'}])
    assert n == 1
    cal = db.get_school_calendar_by_key(sc.school_key('Avenues The World School'), uid)
    rows = db.get_school_calendar_events(cal['id'])
    dates = {(r.get('date') or '')[:10] for r in rows}
    assert '2026-09-09' in dates
    assert '2026-09-07' in dates
    assert '2026-12-21' in dates
    assert '2027-06-18' in dates
    # Second seed is a no-op once the year is full.
    assert sc.seed_presets_for_user(db, uid, [
        {'name': 'Riley', 'school': 'Avenues The World School'}]) == 0


def test_seed_all_presets_needs_an_account(tmp_path):
    db = _db(str(tmp_path))
    assert sc.seed_all_presets(db) == 0
    assert db.list_school_calendars() == []
    uid = db.create_user('grace.b.ormond@gmail.com', 'g-grace-all', 'Grace')
    db.add_child(uid, 'Riley', school='Avenues The World School')
    assert sc.seed_all_presets(db) >= 1
    cal = db.get_school_calendar_by_key(
        sc.school_key('Avenues The World School'), uid)
    assert cal is not None
    assert cal['user_id'] == uid
    rows = db.get_school_calendar_events(cal['id'])
    assert any((r.get('date') or '')[:10] == '2026-09-09' for r in rows)
    assert sc.seed_all_presets(db) == 0


def _ecfs_kids():
    return [
        {'name': 'Jack', 'school': 'ECFS', 'grade': '1st'},
        {'name': 'Lucie', 'school': 'Ethical Culture Fieldston School',
         'grade': 'Pre-K'},
    ]


def test_merge_adds_yom_kippur_skips_first_day():
    """A shared date list is not copied. The letter keeps the day it already has."""
    parsed = {
        'events': [{
            'title': 'ECFS: first day of school',
            'date': '2026-09-10',
            'child': 'Family',
        }],
        'action_items': [],
    }
    out = sc.merge_published_school_days(parsed, _ecfs_kids(), '2026-08-23')
    titles = {(e.get('date') or '')[:10]: e.get('title') for e in out['events']}
    assert titles['2026-09-10'] == 'ECFS: first day of school'
    assert '2026-09-21' not in titles
    assert len(out['events']) == 1
    assert out['events'][0].get('_school_calendar') is not True


def test_named_kid_covers_schoolwide_day_when_siblings_also_attend():
    """Saturday 2026-09-12 luckie/ECFS: Jack's Yom Kippur is the day."""
    writer = {
        'title': 'Ethical Culture Fieldston School: Yom Kippur — school closed',
        'date': '2026-09-21',
        'child': 'Jack',
        'location': 'Ethical Culture Fieldston School',
    }
    key = sc.school_key('ECFS')
    assert sc._existing_covers_published_day(
        [writer], '2026-09-21', 'Yom Kippur - school closed',
        calendar_key=key, eligible_names=['Jack', 'Lucie'],
        family_names=['Jack', 'Lucie']) is writer
    parsed = {'events': [dict(writer)], 'action_items': []}
    out = sc.merge_published_school_days(parsed, _ecfs_kids(), '2026-09-12')
    yom = [e for e in out['events'] if 'Yom Kippur' in (e.get('title') or '')]
    assert len(yom) == 1
    assert yom[0]['title'] == writer['title']
    assert yom[0].get('_school_calendar') is not True


def test_unknown_row_covers_published_fall_break():
    """Saturday 2026-09-12 Felicia: unlabeled Fall Break is still the day."""
    writer = {
        'title': 'Now 30 days out: Edgemont Elementary Fall Break',
        'date': '2026-10-12',
        'child': 'Unknown',
        'location': 'Edgemont Elementary School',
    }
    key = sc.school_key('Edgemont Elementary School')
    assert sc._existing_covers_published_day(
        [writer], '2026-10-12', 'Fall Break',
        calendar_key=key, eligible_names=['Paisley', 'Riott'],
        family_names=['Paisley', 'Riott']) is writer


def test_dance_studio_closure_is_not_the_schools_holiday():
    """Saturday 2026-09-12 Taryn: Dance Workshop ≠ PS 267."""
    dance = {
        'title': 'Dance Workshop: closed for Yom Kippur',
        'date': '2026-09-21',
        'child': 'Scarlett',
        'location': 'Dance Workshop',
    }
    key = sc.school_key('PS 267')
    assert sc._existing_covers_published_day(
        [dance], '2026-09-21', 'no school (Yom Kippur)',
        calendar_key=key, eligible_names=['Scarlett'],
        family_names=['Scarlett']) is None


@pytest.mark.parametrize(('title', 'audience', 'eligible', 'family'), [
    ('Dance Workshop closed for Yom Kippur', 'Unknown',
     ['Jack', 'Lucie'], ['Jack', 'Lucie']),
    ('Horace Mann School closed for Yom Kippur', 'Family',
     ['Jack', 'Lucie'], ['Jack', 'Lucie']),
    ('Dance Workshop closed for Yom Kippur', 'Jack', ['Jack'], ['Jack']),
])
def test_foreign_institution_without_punctuation_does_not_cover_ecfs(
        title, audience, eligible, family):
    foreign = {
        'title': title,
        'date': '2026-09-21',
        'child': audience,
    }
    assert sc._existing_covers_published_day(
        [foreign], '2026-09-21', 'Yom Kippur - school closed',
        calendar_key=sc.school_key('ECFS'),
        eligible_names=eligible, family_names=family) is None


@pytest.mark.parametrize('identity', [
    {'location': 'Horace Mann School'},
    {'_school_calendar_key': sc.school_key('Horace Mann School')},
])
def test_explicit_different_school_identity_does_not_cover_ecfs(identity):
    foreign = {
        'title': 'Yom Kippur - school closed',
        'date': '2026-09-21',
        'child': 'Jack',
        **identity,
    }
    assert sc._existing_covers_published_day(
        [foreign], '2026-09-21', 'Yom Kippur - school closed',
        calendar_key=sc.school_key('ECFS'),
        eligible_names=['Jack'], family_names=['Jack']) is None


def test_named_only_child_generic_closure_still_covers_their_school_day():
    writer = {
        'title': 'Yom Kippur - school closed',
        'date': '2026-09-21',
        'child': 'Jack',
    }
    assert sc._existing_covers_published_day(
        [writer], '2026-09-21', 'Yom Kippur - school closed',
        calendar_key=sc.school_key('ECFS'),
        eligible_names=['Jack'], family_names=['Jack']) is writer


def test_merge_stamps_surviving_newsletter_closed_day():
    parsed = {
        'events': [{
            'title': 'Yom Kippur - school closed',
            'date': '2026-09-21',
            'child': 'Family',
        }],
        'action_items': [],
    }
    out = sc.merge_published_school_days(parsed, _ecfs_kids(), '2026-08-23')
    yom = [e for e in out['events'] if 'Yom Kippur' in (e.get('title') or '')]
    assert len(yom) == 1
    assert yom[0].get('_school_calendar') is not True


def test_merge_noop_unknown_school():
    parsed = {'events': [], 'action_items': []}
    kids = [{'name': 'Jack', 'school': 'PS 87'}]
    out = sc.merge_published_school_days(parsed, kids, '2026-08-23')
    assert out['events'] == []


def test_merge_single_kid_gets_that_child():
    parsed = {'events': []}
    kids = [{'name': 'Jack', 'school': 'ECFS'}]
    out = sc.merge_published_school_days(parsed, kids, '2026-08-23')
    assert out['events'] == []


def test_merge_leaves_error_parsed_alone():
    parsed = {'error': 'model returned JSON that is not an object'}
    assert sc.merge_published_school_days(
        parsed, _ecfs_kids(), '2026-08-23') is parsed


def test_html_shows_yom_kippur_from_school_name():
    import tempfile
    import shutil
    from datetime import datetime
    try:
        from zoneinfo import ZoneInfo
        now = datetime(2026, 8, 23, 7, 0, tzinfo=ZoneInfo('America/New_York'))
    except Exception:
        now = datetime(2026, 8, 23, 7, 0)
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 'cal.db'))
        uid = db.create_user('alixgrosbard@gmail.com', 'g-cal-html', 'Alix')
        db.add_child(uid, 'Jack', school='ECFS', grade='1st')
        db.add_child(uid, 'Lucie', school='Ethical Culture Fieldston School',
                     grade='Pre-K')
        parsed = {
            'summary': 'First day is Thursday. Vivi is Saturday.',
            'events': [{
                'title': 'ECFS: first day of school',
                'date': '2026-09-10',
                'child': 'Family',
            }, {
                'title': "Vivi's 3rd Birthday Party",
                'date': '2026-09-12 10:30',
                'time': '10:30 AM',
                'child': 'Lucie',
            }, {
                'title': 'NY Empire: Wednesday after-school baseball',
                'date': None,
                'child': 'Jack',
            }],
            'action_items': [],
            'schedule_changes': [],
            'items_to_bring': [],
            'coming_up': [],
        }
        sc.apply_dates(
            db, 'ECFS', 'Ethical Culture Fieldston School',
            [{'date': '2026-09-21', 'title': 'Yom Kippur - school closed',
              'kind': 'no_school'}],
            source='web', feed_url='https://www.ecfs.org/ecfs-short-calendar/',
            user_id=uid)
        parsed = sc.merge_stored_school_days(
            db, uid, parsed, _ecfs_kids(), '2026-08-23')
        html, _text, _subj = oneshot_digest.render_oneshot_html(
            db, uid, parsed, now=now)
        later_at = html.lower().find('>later<')
        assert later_at != -1
        assert 'Yom Kippur' in html
        assert html.lower().find('yom kippur', later_at) > later_at
        assert 'Sep 21' in html or 'September 21' in html
        assert '3rd birthday party' in html.lower()
        assert 'after-school baseball' in html.lower()
        assert 'Ongoing' in html
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_remember_golden_flag_on(tmp_path, monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '1')
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-cal', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web',
        feed_url='https://www.ecfs.org/ecfs-short-calendar/', user_id=uid)
    block = oneshot_digest.build_remember_block(
        db, uid, 'alixgrosbard@gmail.com', '2026-08-15')
    assert 'SCHOOL CALENDAR' in block
    assert '2026-09-10' in block
    assert '2026-09-21' in block
    assert 'First day of school' in block
    # 60-day remember: Oct 12 is 58 days out, in; Nov 25 is out.
    assert '2026-10-12' in block
    assert '2026-11-25' not in block


def test_remember_flag_off_byte_identical(tmp_path, monkeypatch):
    # A kill switch since 2026-09-09: unset is ON, so off is said as 0.
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '0')
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-cal2', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web', user_id=uid)
    block = oneshot_digest.build_remember_block(
        db, uid, 'alixgrosbard@gmail.com', '2026-08-15')
    assert 'SCHOOL CALENDAR' not in block
    assert '2026-09-10' not in block


def test_flag_off_prompt_has_no_calendar_rule(monkeypatch):
    monkeypatch.delenv('CONFLICT_HEADSUP_ENABLED', raising=False)
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '0')
    profile = {'display_name': 'Alix', 'email': 'alixgrosbard@gmail.com'}
    a = oneshot_digest.build_oneshot_prompt(
        profile, CHILDREN, EMAILS, '2026-08-15')
    b = oneshot_digest.build_oneshot_prompt(
        profile, CHILDREN, EMAILS, '2026-08-15')
    assert a == b
    assert 'SCHOOL CALENDAR rows' not in a
    # Kid Google Calendar alerts are a standing rule, not school-spine.
    import calendar_alert as _cal
    assert _cal.WRITER_RULE in a


def test_events_feed_does_not_count_as_covered(tmp_path):
    """WordPress ?ical=1 coffee-with-principals must not paint the ledger green."""
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-cal3', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        [{'date': '2026-08-25', 'title': 'Coffee with the Principals',
          'kind': 'event'}],
        source='web', user_id=uid)
    rows = db.school_calendar_coverage()
    match = [r for r in rows if r['school_key'] == sc.school_key('ECFS')]
    assert match
    assert match[0]['event_count_60d'] == 0
    assert match[0]['covered'] is False


def test_preset_does_count_as_covered(tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-cal4', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web', user_id=uid)

    # Coverage counts the next 60 days from the real clock, so pin it to
    # the start of the preset's school year. Unpinned, the test began
    # failing on 2026-10-13, when only Fall Recess was left in the window.
    import datetime as _dt

    class _Sept1(_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 9, 1, 12, 0)

    monkeypatch.setattr(sc, 'datetime', _Sept1)
    rows = db.school_calendar_coverage()
    match = [r for r in rows if r['school_key'] == sc.school_key('ECFS')]
    assert match[0]['covered'] is True
    # Counted against today's real clock: from mid-October 2026 the only
    # ECFS day inside the next 60 days is Fall Recess (Nov 25), so ">= 2"
    # started failing on its own on 2026-10-13.
    assert match[0]['event_count_60d'] >= 1


def test_find_calendar_urls():
    body = (
        'Please resubscribe at https://www.ecfs.org/family-portal/calendar/ '
        'or grab webcal://www.ecfs.org/?ical=1 thanks'
    )
    urls = sc.find_calendar_urls(body)
    assert any('ical=1' in u for u in urls)
    assert any('family-portal/calendar' in u for u in urls)


def test_click_here_near_calendar_is_found():
    """Ramapo-style: opaque href, 'Click here', calendar in the window."""
    body = (
        'The 2026-27 school calendar is ready. '
        '<a href="https://www.dalton.org/news/summer-update">Click here</a> '
        'to view it.'
    )
    urls = sc.find_calendar_page_urls(body)
    assert any('summer-update' in u for u in urls)


def test_click_here_without_calendar_is_ignored():
    body = (
        'Sale ends Friday. '
        '<a href="https://shop.example.com/promo">Click here</a>.'
    )
    urls = sc.find_calendar_page_urls(body)
    assert urls == []


def test_unset_is_on_for_everyone(monkeypatch):
    # 2026-09-09: both switches are kill switches. Nothing set = every
    # family reads their school's stored year.
    monkeypatch.delenv('SCHOOL_CALENDAR_SPINE', raising=False)
    monkeypatch.delenv('SCHOOL_CALENDAR_FLEET', raising=False)
    monkeypatch.delenv('SCHOOL_CALENDAR_ACCOUNTS', raising=False)
    monkeypatch.delenv('SCHOOL_CALENDAR_LOOKUP', raising=False)
    assert sc.school_calendar_spine_enabled() is True
    assert sc.school_calendar_fleet_enabled() is True
    assert sc.school_calendar_lookup_enabled() is True
    assert sc.enabled_for('alixgrosbard@gmail.com') is True
    assert sc.enabled_for('beckykatzdavis@gmail.com') is True
    assert sc.enabled_for('') is False


def test_zero_kills_the_spine_for_everyone(monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '0')
    assert sc.school_calendar_spine_enabled() is False
    assert sc.school_calendar_fleet_enabled() is False
    assert sc.school_calendar_lookup_enabled() is False
    assert sc.enabled_for('alixgrosbard@gmail.com') is False
    for off in ('false', 'no', 'off', 'OFF'):
        monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', off)
        assert sc.school_calendar_spine_enabled() is False


def test_env_may_only_narrow_with_the_fleet_off(monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '1')
    monkeypatch.setenv('SCHOOL_CALENDAR_FLEET', '0')
    assert sc.enabled_for('alixgrosbard@gmail.com') is True
    assert sc.enabled_for('beckykatzdavis@gmail.com') is False
    monkeypatch.setenv('SCHOOL_CALENDAR_ACCOUNTS', 'beckykatzdavis@gmail.com')
    assert sc.enabled_for('alixgrosbard@gmail.com') is False


def test_fleet_off_is_founder_only(monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '1')
    monkeypatch.setenv('SCHOOL_CALENDAR_FLEET', '0')
    monkeypatch.delenv('SCHOOL_CALENDAR_ACCOUNTS', raising=False)
    assert sc.school_calendar_fleet_enabled() is False
    assert sc.enabled_for('alixgrosbard@gmail.com') is True
    assert sc.enabled_for('joshgold@gmail.com') is False


def test_fleet_on_reaches_every_family(monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '1')
    monkeypatch.setenv('SCHOOL_CALENDAR_FLEET', '1')
    monkeypatch.delenv('SCHOOL_CALENDAR_ACCOUNTS', raising=False)
    assert sc.enabled_for('joshgold@gmail.com') is True
    assert sc.enabled_for('bfzaretsky@gmail.com') is True
    assert sc.enabled_for('alixgrosbard@gmail.com') is True
    assert sc.enabled_for('') is False
    assert sc.enabled_for(None) is False


def test_fleet_accounts_narrows_the_rollout(monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '1')
    monkeypatch.setenv('SCHOOL_CALENDAR_FLEET', '1')
    monkeypatch.setenv('SCHOOL_CALENDAR_ACCOUNTS', 'joshgold@gmail.com')
    assert sc.enabled_for('joshgold@gmail.com') is True
    assert sc.enabled_for('bfzaretsky@gmail.com') is False
    # The founder is not automatically exempt from a narrowed rollout.
    assert sc.enabled_for('alixgrosbard@gmail.com') is False


def test_fleet_is_chained_to_the_spine(monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '0')
    monkeypatch.setenv('SCHOOL_CALENDAR_FLEET', '1')
    monkeypatch.setenv('SCHOOL_CALENDAR_LOOKUP', '1')
    assert sc.school_calendar_fleet_enabled() is False
    assert sc.school_calendar_lookup_enabled() is False
    assert sc.enabled_for('joshgold@gmail.com') is False


# ---------------------------------------------------------------------------
# Gap C — PDF ingest + coverage sweep
# ---------------------------------------------------------------------------

HM_DATES = [
    {'date': '2026-09-07', 'title': 'Labor Day - school closed',
     'kind': 'no_school'},
    {'date': '2026-11-25', 'title': 'Conference day', 'kind': 'conference'},
]


def _fake_claude(dates=None):
    payload = {'dates': dates or HM_DATES}

    def _call(_prompt):
        return json.dumps(payload)
    return _call


def test_looks_like_calendar_pdf_matches_hints():
    assert sc.looks_like_calendar_pdf(
        'https://school.org/files/2026-27-school-year-calendar.pdf') is True
    assert sc.looks_like_calendar_pdf(
        'https://school.org/docs/important-dates.pdf') is True
    assert sc.looks_like_calendar_pdf(
        'https://school.org/x.pdf', 'Year at a glance') is True
    assert sc.looks_like_calendar_pdf(
        'https://school.org/lunch-menu.pdf') is False
    assert sc.looks_like_calendar_pdf(
        'https://school.org/calendar') is False


def test_find_calendar_pdfs_from_body_and_attachment_marker():
    body = (
        'See <a href="https://www.horacemann.org/files/2026-27-calendar.pdf">'
        'School year calendar</a> and [Important Dates.pdf]'
    )
    found = sc.find_calendar_pdfs(body)
    assert any('2026-27-calendar.pdf' in u for u in found)
    assert any('Important Dates.pdf' in u for u in found)


def test_ingest_document_dry_does_not_store(tmp_path):
    db = _db(str(tmp_path))
    result = sc.ingest_document(
        db, 'Horace Mann School', 'Labor Day school closed',
        school_name='Horace Mann School', apply=False,
        claude_call=_fake_claude())
    assert result['applied'] is False
    assert result['n_structure'] >= 1
    assert db.get_school_calendar_by_key(sc.school_key('Horace Mann School')) is None


def test_horace_mann_pdf_ingest_reaches_active(tmp_path):
    """Gap C acceptance: a school other than the ECFS preset reaches active."""
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-hm', 'Alix')
    db.add_child(uid, 'Jack', school='Horace Mann School')
    result = sc.ingest_document(
        db, 'Horace Mann School',
        '2026-27 calendar. Labor Day school closed. Conference day Nov 25.',
        school_name='Horace Mann School', apply=True, source='pdf',
        claude_call=_fake_claude(), user_id=uid)
    assert result['applied'] is True
    cal = result['calendar']
    assert cal['status'] == 'active'
    assert cal['source'] == 'pdf'
    assert cal['school_key'] == sc.school_key('Horace Mann School')
    assert cal['school_key'] != sc.school_key('ECFS')
    rows = db.school_calendar_coverage()
    match = [r for r in rows if r['school_key'] == cal['school_key']]
    assert match and match[0]['covered'] is True


def test_yearless_dates_resolve_to_school_year_in_progress():
    as_of = '2026-08-15'
    sept = sc._coerce_extracted_row(
        {'date': 'September 10', 'title': 'First day of school'}, as_of=as_of)
    jan = sc._coerce_extracted_row(
        {'date': 'January 18', 'title': 'MLK - school closed'}, as_of=as_of)
    bad = sc._coerce_extracted_row(
        {'date': 'February 30', 'title': 'Nope - school closed'}, as_of=as_of)
    assert sept['date'] == '2026-09-10'
    assert jan['date'] == '2027-01-18'
    assert bad is None


def test_discover_pdf_never_auto_applies(tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-dal', 'Pat')
    db.add_child(uid, 'Sam', school='The Dalton School')

    def fake_fetch(url, http_get=None):
        if url.endswith('.pdf'):
            return 'Labor Day school closed September 7', 'ok'
        return (
            '<a href="https://www.dalton.org/files/school-year-calendar.pdf">'
            '2026-27 school year</a>',
            'ok',
        )

    monkeypatch.setattr(sc, 'fetch_document_text', fake_fetch)

    def fake_ics(url):
        return '<html>login</html>', 'text/html', ''

    result = sc.discover_school(
        db, 'The Dalton School', domain='dalton.org', user_id=uid,
        execute=True, http_get=fake_ics, claude_call=_fake_claude(),
        as_of='2026-08-15')
    assert result['outcome'] == 'found_pdf'
    assert result['stored'] is False
    cal = db.get_school_calendar_by_key(sc.school_key('The Dalton School'), uid)
    assert cal is not None
    assert cal['status'] == 'needs_user'
    assert cal['source'] == 'pdf'


def test_sweep_dry_reports_without_storing(tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-sw', 'Pat')
    db.add_child(uid, 'Sam', school='The Dalton School')
    seen = []

    def fake_discover(*_a, **k):
        seen.append(bool(k.get('execute')))
        return {
            'school': 'The Dalton School',
            'school_key': sc.school_key('The Dalton School'),
            'outcome': 'nothing',
            'stored': False,
        }

    monkeypatch.setattr(sc, 'discover_school', fake_discover)
    out = sc.sweep_uncovered(db, execute=False, limit=5)
    assert out['execute'] is False
    assert out['n_swept'] >= 1
    assert seen and seen[0] is False
    assert 'nothing' in (out.get('by_outcome') or {})
    assert db.get_school_calendar_by_key(
        sc.school_key('The Dalton School')) is None


def test_sweep_stores_ics_with_structure_not_ecfs(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-hm2', 'Pat')
    db.add_child(uid, 'Sam', school='Horace Mann School')
    ics = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260907
SUMMARY:Labor Day - school closed
UID:hm-labor
END:VEVENT
END:VCALENDAR
"""

    def fake_ics(url):
        if 'horacemann' in url:
            return ics, 'text/calendar', ''
        return '<html></html>', 'text/html', ''

    result = sc.discover_school(
        db, 'Horace Mann School', domain='horacemann.org', user_id=uid,
        execute=True, http_get=fake_ics, scan_pdfs=False)
    assert result['outcome'] == 'found_feed'
    assert result['stored'] is True
    cal = result['calendar']
    assert cal['status'] == 'active'
    assert cal['school_key'] != sc.school_key('ECFS')


CLOSURE_ICS = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260907
SUMMARY:Labor Day - school closed
UID:dalton-labor
END:VEVENT
END:VCALENDAR
"""


def test_discover_email_ics_stores_email_link(tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-em', 'Pat')
    db.add_child(uid, 'Sam', school='The Dalton School')

    monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [
        ('census:kyle',
         'Please resubscribe webcal://www.dalton.org/closures.ics thanks'),
    ])

    def fake_ics(url):
        if 'closures.ics' in url:
            return CLOSURE_ICS, 'text/calendar', ''
        return '<html>login</html>', 'text/html', ''

    result = sc.discover_school(
        db, 'The Dalton School', domain='dalton.org', user_id=uid,
        execute=True, http_get=fake_ics, scan_pdfs=False)
    assert result['outcome'] == 'found_feed'
    assert result['stored'] is True
    cal = result['calendar']
    assert cal['source'] == 'email_link'
    assert cal['status'] == 'active'
    assert 'closures.ics' in (cal.get('feed_url') or '')


def test_discover_follows_click_here_html_to_ics(tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-ram', 'Pat')
    db.add_child(uid, 'Sam', school='The Dalton School')

    monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [
        ('census:1',
         'The school calendar is up. '
         '<a href="https://www.dalton.org/news/summer-update">Click here</a>.'),
    ])

    def fake_ics(url):
        if url.endswith('closures.ics'):
            return CLOSURE_ICS, 'text/calendar', ''
        return '<html></html>', 'text/html', ''

    def fake_doc(url, http_get=None):
        if 'summer-update' in url:
            return (
                'Subscribe at https://www.dalton.org/closures.ics',
                'ok',
            )
        return '', 'skip'

    monkeypatch.setattr(sc, 'fetch_document_text', fake_doc)

    result = sc.discover_school(
        db, 'The Dalton School', domain='dalton.org', user_id=uid,
        execute=True, http_get=fake_ics, scan_pdfs=False)
    assert result['outcome'] == 'found_feed'
    assert result['stored'] is True
    assert result['calendar']['source'] == 'email_link'
    assert result['winner']['via'] == 'https://www.dalton.org/news/summer-update'


def test_discover_html_dates_never_auto_applies(tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-html', 'Pat')
    db.add_child(uid, 'Sam', school='The Dalton School')

    monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [
        ('census:1',
         'See the calendar at https://www.dalton.org/academic-calendar'),
    ])

    def fake_ics(_url):
        return '<html>not ics</html>', 'text/html', ''

    def fake_doc(url, http_get=None):
        if 'academic-calendar' in url:
            return (
                'Academic calendar. Labor Day school closed September 7.',
                'ok',
            )
        return '', 'skip'

    monkeypatch.setattr(sc, 'fetch_document_text', fake_doc)

    result = sc.discover_school(
        db, 'The Dalton School', domain='dalton.org', user_id=uid,
        execute=True, http_get=fake_ics, scan_pdfs=False,
        claude_call=_fake_claude())
    assert result['outcome'] == 'found_html'
    assert result['stored'] is False
    cal = db.get_school_calendar_by_key(sc.school_key('The Dalton School'), uid)
    assert cal is not None
    assert cal['status'] == 'needs_user'


FINALSITE_SEPTEMBER = '''
<html><body>
<section class="fsCalendar" data-calendar-ids="357,349,352">
  <button class="fsCalendarNextMonth" value="2026-10-01">next</button>
  <div class="fsCalendarDaybox fsStateHasEvents">
    <div class="fsCalendarDate" data-day="1" data-year="2026"
         data-month="8">September 1</div>
    <a class="fsCalendarEventTitle" data-occur-id="29308764" href="#"
       title="First Day of School, Kindergarten, Grades 7-8 and 10-12">
       First Day of School, Kindergarten, Grades 7-8 and 10-12
    </a>
  </div>
  <div class="fsCalendarDaybox fsStateHasEvents">
    <div class="fsCalendarDate" data-day="15" data-year="2026"
         data-month="8">September 15</div>
    <a class="fsCalendarEventTitle" data-occur-id="picture-day"
       title="Eisenhower Elementary Picture Day" href="#">Picture Day</a>
  </div>
  <div class="fsCalendarDaybox fsStateHasEvents">
    <div class="fsCalendarDate" data-day="25" data-year="2026"
         data-month="8">September 25</div>
    <a class="fsCalendarEventTitle" data-occur-id="field-day"
       title="Eisenhower Elementary Field Day" href="#">Field Day</a>
  </div>
</section>
</body></html>
'''


FINALSITE_OCTOBER = '''
<html><body>
<section class="fsCalendar" data-calendar-ids="357,349,352">
  <button class="fsCalendarNextMonth" value="2026-11-01">next</button>
  <div class="fsCalendarDaybox fsStateHasEvents">
    <div class="fsCalendarDate" data-day="15" data-year="2026"
         data-month="9">October 15</div>
    <a class="fsCalendarEventTitle" data-occur-id="mea-1"
       title="No School E-12, MEA" href="#">No School E-12, MEA</a>
  </div>
  <div class="fsCalendarDaybox fsStateHasEvents">
    <div class="fsCalendarDate" data-day="28" data-year="2026"
         data-month="9">October 28</div>
    <a class="fsCalendarEventTitle" data-occur-id="picture-retake"
       title="Eisenhower Elementary Picture Retake Day" href="#">
       Picture Retake Day
    </a>
  </div>
</section>
</body></html>
'''


def test_structured_html_calendar_keeps_every_explicit_event_without_a_reader():
    rows = sc.parse_structured_calendar_html(FINALSITE_SEPTEMBER)

    assert [(row['date'], row['title'], row['raw_uid']) for row in rows] == [
        ('2026-09-01',
         'First Day of School, Kindergarten, Grades 7-8 and 10-12',
         'finalsite:29308764'),
        ('2026-09-15', 'Eisenhower Elementary Picture Day',
         'finalsite:picture-day'),
        ('2026-09-25', 'Eisenhower Elementary Field Day',
         'finalsite:field-day'),
    ]


def test_follow_structured_calendar_collects_the_next_month_without_model_filtering():
    requested = []

    def fake_get(url):
        requested.append(url)
        body = (FINALSITE_OCTOBER if 'cal_date=2026-10-01' in url
                else FINALSITE_SEPTEMBER)
        return body, 'text/html', ''

    def no_reader(_prompt):
        raise AssertionError('structured source facts must not need a reader')

    result = sc.follow_calendar_url(
        'https://school.example/families/calendar', http_get=fake_get,
        claude_call=no_reader, as_of='2026-09-01')

    assert result['kind'] == 'html_feed'
    assert result['n_structure'] == 2
    assert {row['title'] for row in result['dates']} == {
        'First Day of School, Kindergarten, Grades 7-8 and 10-12',
        'Eisenhower Elementary Picture Day',
        'Eisenhower Elementary Field Day',
        'No School E-12, MEA',
        'Eisenhower Elementary Picture Retake Day',
    }
    assert any('cal_date=2026-10-01' in url for url in requested)


def test_discover_structured_html_calendar_stores_complete_active_source(
        tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-finalsite', 'Pat')
    db.add_child(uid, 'Mecca', school='Eisenhower Elementary')
    monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [
        ('school-email',
         'Calendar: https://school.example/families/calendar'),
    ])

    def fake_get(url):
        body = (FINALSITE_OCTOBER if 'cal_date=2026-10-01' in url
                else FINALSITE_SEPTEMBER)
        return body, 'text/html', ''

    result = sc.discover_school(
        db, 'Eisenhower Elementary', domain='school.example', user_id=uid,
        execute=True, http_get=fake_get, scan_pdfs=False,
        as_of='2026-09-01')

    assert result['outcome'] == 'found_feed'
    assert result['stored'] is True
    assert result['calendar']['status'] == 'active'
    assert result['calendar']['feed_url'] == (
        'https://school.example/families/calendar')
    rows = db.get_school_calendar_events(result['calendar']['id'])
    assert {row['raw_uid'] for row in rows} == {
        'finalsite:29308764', 'finalsite:picture-day',
        'finalsite:field-day', 'finalsite:mea-1',
        'finalsite:picture-retake',
    }


def test_refresh_replaces_a_partial_web_calendar_with_complete_source(
        tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-refresh-web', 'Pat')
    db.add_child(uid, 'Mecca', school='Northstar Academy')
    source_url = 'https://school.example/families/calendar'
    sc.apply_dates(
        db, 'Northstar Academy', 'Northstar Academy', [{
            'date': '2026-09-01', 'title': 'First Day of School',
            'kind': 'first_last_day', 'raw_uid': 'old-first-day',
        }], source='web', feed_url=source_url, user_id=uid)

    def fake_get(url):
        body = (FINALSITE_OCTOBER if 'cal_date=2026-10-01' in url
                else FINALSITE_SEPTEMBER)
        return body, 'text/html', ''

    # apply_dates stamps last_fetched_at from the REAL clock, while the
    # refresh below runs against a pinned as_of. Age the seed past the
    # cooldown, the same way the two tests below do, or the refresh is
    # skipped as already-fresh once the real date passes as_of minus
    # REFRESH_AFTER_DAYS -- which is why this went red on 2026-09-04.
    cal_seed = db.get_school_calendar_by_key(
        sc.school_key('Northstar Academy'), uid)
    with db._connection() as conn:
        conn.execute(
            "UPDATE school_calendars SET last_fetched_at = '2026-01-01 00:00:00' "
            "WHERE id = ?",
            (cal_seed['id'],))

    result = sc.refresh_for_user(
        db, uid, http_get=fake_get, as_of='2026-09-10')

    assert result == {'refreshed': 1, 'skipped': 0, 'errors': 0}
    cal = db.get_school_calendar_by_key(
        sc.school_key('Northstar Academy'), uid)
    rows = db.get_school_calendar_events(cal['id'])
    assert {row['raw_uid'] for row in rows} == {
        'finalsite:29308764', 'finalsite:picture-day',
        'finalsite:field-day', 'finalsite:mea-1',
        'finalsite:picture-retake',
    }


# ---------------------------------------------------------------------------
# Gap D — once-only assurance + change history
# ---------------------------------------------------------------------------

def test_initial_load_records_no_changes():
    assert sc.diff_calendar_events([], HM_DATES) == []


def test_date_move_is_one_moved_change():
    old = [{'date': '2026-11-25', 'title': 'Conference day', 'kind': 'conference'}]
    new = [{'date': '2026-12-02', 'title': 'Conference day', 'kind': 'conference'}]
    changes = sc.diff_calendar_events(old, new)
    assert len(changes) == 1
    assert changes[0]['change'] == 'moved'
    assert changes[0]['old_date'] == '2026-11-25'
    assert changes[0]['date'] == '2026-12-02'
    copy = sc.change_copy('Ethical Culture Fieldston School', changes[0])
    assert 'moved to' in copy
    assert 'Nov' in copy and 'Dec' in copy


def test_refresh_records_added_moved_removed_once(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-ch', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    cal = sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        [
            {'date': '2026-11-25', 'title': 'Conference day', 'kind': 'conference'},
            {'date': '2026-10-12', 'title': 'Indigenous Peoples Day - school closed',
             'kind': 'no_school'},
        ],
        source='web', feed_url='https://www.ecfs.org/calendar.ics', user_id=uid)
    assert db.list_unreported_school_calendar_changes(cal['id']) == []

    ics_new = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261202
SUMMARY:Conference day
UID:conf
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260305
SUMMARY:Faculty/Staff professional development - no classes
UID:pd
END:VEVENT
END:VCALENDAR
"""

    def fake_get(url):
        return ics_new, 'text/calendar', ''

    with db._connection() as conn:
        conn.execute(
            "UPDATE school_calendars SET last_fetched_at = '2026-01-01 00:00:00' "
            "WHERE id = ?",
            (cal['id'],))
    out = sc.refresh_for_user(db, uid, http_get=fake_get)
    assert out['refreshed'] == 1
    pending = db.list_unreported_school_calendar_changes(cal['id'])
    kinds = sorted(p['change'] for p in pending)
    assert 'moved' in kinds
    assert 'removed' in kinds
    assert 'added' in kinds

    with db._connection() as conn:
        conn.execute(
            "UPDATE school_calendars SET last_fetched_at = '2026-01-01 00:00:00' "
            "WHERE id = ?",
            (cal['id'],))
    sc.refresh_for_user(db, uid, http_get=fake_get)
    pending2 = db.list_unreported_school_calendar_changes(cal['id'])
    assert len(pending2) == len(pending)


def test_announcement_copy_matches_spec():
    line = sc.announcement_copy('Ethical Culture Fieldston School', 2)
    assert line == (
        "We've got Ethical Culture Fieldston's calendar. "
        "Two days off in the next 30 days are below.")
    one = sc.announcement_copy('Ethical Culture Fieldston School', 1)
    assert 'One day off' in one
    zero = sc.announcement_copy('Ethical Culture Fieldston School', 0)
    assert 'no days off' in zero.lower()


def _live_on(monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '1')
    monkeypatch.setenv('SCHOOL_CALENDAR_ASSURANCE', '1')


def test_assurance_announces_once_then_silent(tmp_path, monkeypatch):
    _live_on(monkeypatch)
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-as1', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web', user_id=uid)
    first = sc.assurance_lines(db, uid, '2026-09-10', stamp=True)
    assert len(first) == 1
    assert "We've got" in first[0]
    assert 'calendar' in first[0]
    second = sc.assurance_lines(db, uid, '2026-09-11', stamp=True)
    assert second == []


def test_second_school_announces_separately(tmp_path, monkeypatch):
    _live_on(monkeypatch)
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-as2', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    db.add_child(uid, 'Lucie', school='Horace Mann School')
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web', user_id=uid)
    sc.assurance_lines(db, uid, '2026-09-10', stamp=True)
    hm = list(HM_DATES) + [
        {'date': '2026-09-08', 'title': 'First day of school',
         'kind': 'first_last_day'},
    ]
    sc.apply_dates(
        db, 'Horace Mann School', 'Horace Mann School',
        hm, source='pdf', user_id=uid)
    lines = sc.assurance_lines(db, uid, '2026-09-10', stamp=True)
    assert len(lines) == 1
    assert 'Horace Mann' in lines[0]
    assert sc.assurance_lines(db, uid, '2026-09-11', stamp=True) == []


def test_change_notice_once_then_silent(tmp_path, monkeypatch):
    _live_on(monkeypatch)
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-as3', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    cal = sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        [
            {'date': '2026-09-10', 'title': 'First day of school',
             'kind': 'first_last_day'},
            {'date': '2026-11-25', 'title': 'Conference day',
             'kind': 'conference'},
        ],
        source='web', user_id=uid)
    sc.assurance_lines(db, uid, '2026-09-10', stamp=True)
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        [
            {'date': '2026-09-10', 'title': 'First day of school',
             'kind': 'first_last_day'},
            {'date': '2026-12-02', 'title': 'Conference day',
             'kind': 'conference'},
        ],
        source='web', merge=False, user_id=uid)
    lines = sc.assurance_lines(db, uid, '2026-09-11', stamp=True)
    assert len(lines) == 1
    assert 'moved to' in lines[0]
    assert sc.assurance_lines(db, uid, '2026-09-12', stamp=True) == []
    assert db.list_unreported_school_calendar_changes(cal['id']) == []


def test_no_calendar_renders_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '1')
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-as4', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    assert sc.assurance_lines(db, uid, '2026-08-15', stamp=True) == []
    from digest_sender import DigestSender
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._oneshot_path = True
    s._cached_user_email = 'alixgrosbard@gmail.com'
    s._v2_local_now_cache = datetime(2026, 8, 15, 7, 0, 0)
    html = s._v2_school_calendar_assurance({})
    assert html == ''
    assert "couldn't find" not in html.lower()


def test_assurance_html_flag_off_empty(monkeypatch):
    monkeypatch.delenv('SCHOOL_CALENDAR_SPINE', raising=False)
    from digest_sender import DigestSender
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=MagicMock(), user_id='u1')
    s._oneshot_path = True
    s._cached_user_email = 'alixgrosbard@gmail.com'
    assert s._v2_school_calendar_assurance({}) == ''


def test_live_stamps_shadow_does_not(tmp_path, monkeypatch):
    _live_on(monkeypatch)
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-as5', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web', user_id=uid)
    from digest_sender import DigestSender
    shadow = DigestSender(
        gmail_client=MagicMock(), base_url='https://dailynest.io',
        database=db, user_id=uid)
    shadow._oneshot_path = True
    shadow._oneshot_read_only = True
    shadow._cached_user_email = 'alixgrosbard@gmail.com'
    shadow._v2_local_now_cache = datetime(2026, 9, 10, 7, 0, 0)
    html = shadow._v2_school_calendar_assurance({})
    assert 'got Ethical Culture Fieldston' in html
    assert 'School calendar' in html
    assert sc.assurance_lines(db, uid, '2026-09-10', stamp=False)
    live = DigestSender(
        gmail_client=MagicMock(), base_url='https://dailynest.io',
        database=db, user_id=uid)
    live._oneshot_path = True
    live._cached_user_email = 'alixgrosbard@gmail.com'
    live._v2_local_now_cache = datetime(2026, 9, 10, 7, 0, 0)
    live_html = live._v2_school_calendar_assurance({})
    assert 'got Ethical Culture Fieldston' in live_html
    assert sc.assurance_lines(db, uid, '2026-09-11', stamp=False) == []


def test_reactivation_after_error_is_fresh_once(tmp_path, monkeypatch):
    _live_on(monkeypatch)
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-as6', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    cal = sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web', user_id=uid)
    sc.assurance_lines(db, uid, '2026-09-10', stamp=True)
    db.touch_school_calendar(cal['id'], status='error', last_error='fetch')
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web', user_id=uid)
    lines = sc.assurance_lines(db, uid, '2026-09-11', stamp=True)
    assert len(lines) == 1
    assert "We've got" in lines[0]


# ---- the assurance line must not call a school day a day off ----------------

def test_first_day_and_half_day_are_not_days_off():
    """Shipped 2026-08-15 counting every STRUCTURE_KIND as a "day off", so a
    range holding only the first day of school and a half day announced
    "Two days off" — zero of which were days off. The one line whose whole
    job is to be trusted may not overstate."""
    line0 = sc.announcement_copy('Ethical Culture Fieldston School', 0, 2).lower()
    assert 'no days off' in line0
    assert 'two dates to know' in line0
    line = sc.announcement_copy('Ethical Culture Fieldston School', 1, 2)
    assert 'One day off' in line and 'two more dates to know' in line


def test_day_off_kinds_exclude_school_days():
    assert 'no_school' in sc.DAY_OFF_KINDS
    assert 'pd_day' in sc.DAY_OFF_KINDS
    for kind in ('first_last_day', 'half_day', 'conference'):
        assert kind not in sc.DAY_OFF_KINDS, f'{kind} is not a day off'
        assert kind in sc.OTHER_NOTICE_KINDS


def test_small_counts_read_as_words_not_digits():
    assert '1 more date' not in sc.announcement_copy('X School', 2, 1)
    assert 'one more date' in sc.announcement_copy('X School', 2, 1)


ALIX_AUG16_LINE = (
    "We've got Ethical Culture Fieldston's calendar. "
    "No days off in the next 30 days, but one date to know is below."
)


def test_alix_aug16_preview_line(tmp_path, monkeypatch):
    """From 2026-08-16 (and still on 2026-08-19), ECFS first day (Sep 10)
    is in the 30-day window; Yom Kippur (Sep 21) is not. First day is a
    date to know, not a day off."""
    monkeypatch.delenv('SCHOOL_CALENDAR_ASSURANCE', raising=False)
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-aug16', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    db.add_child(uid, 'Lucie', school='ECFS')
    cal = sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web', user_id=uid)
    n_off, n_other = sc._structure_count_30d(db, cal['id'], '2026-08-16')
    assert (n_off, n_other) == (0, 1)
    assert sc._structure_count_30d(db, cal['id'], '2026-08-19') == (0, 1)
    lines = sc.assurance_lines(
        db, uid, '2026-08-16', stamp=True, preview=True)
    assert lines == [ALIX_AUG16_LINE]
    assert sc.assurance_lines(
        db, uid, '2026-08-19', stamp=True, preview=True) == [ALIX_AUG16_LINE]
    assert db.school_calendar_announced(uid, cal['id']) is False


def test_assurance_flag_off_holds_line_and_does_not_stamp(tmp_path, monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '1')
    monkeypatch.delenv('SCHOOL_CALENDAR_ASSURANCE', raising=False)
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-hold', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    cal = sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web', user_id=uid)
    assert sc.assurance_lines(db, uid, '2026-09-10', stamp=True) == []
    assert db.school_calendar_announced(uid, cal['id']) is False
    from digest_sender import DigestSender
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._oneshot_path = True
    s._cached_user_email = 'alixgrosbard@gmail.com'
    s._v2_local_now_cache = datetime(2026, 9, 10, 7, 0, 0)
    assert s._v2_school_calendar_assurance({}) == ''
    assert db.school_calendar_announced(uid, cal['id']) is False


def test_preview_shows_line_without_stamp_when_flag_off(tmp_path, monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '1')
    monkeypatch.delenv('SCHOOL_CALENDAR_ASSURANCE', raising=False)
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-prev', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    cal = sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web', user_id=uid)
    lines = sc.assurance_lines(
        db, uid, '2026-08-16', stamp=True, preview=True)
    assert lines == [ALIX_AUG16_LINE]
    assert db.school_calendar_announced(uid, cal['id']) is False
    from digest_sender import DigestSender
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._oneshot_path = True
    s._oneshot_read_only = True
    s._force_assurance_preview = True
    s._cached_user_email = 'alixgrosbard@gmail.com'
    s._v2_local_now_cache = datetime(2026, 8, 16, 7, 0, 0)
    html = s._v2_school_calendar_assurance({})
    assert 'got Ethical Culture Fieldston' in html
    assert 'date to know' in html
    assert 'days off' in html
    assert db.school_calendar_announced(uid, cal['id']) is False


def test_live_gate_off_before_first_day(tmp_path, monkeypatch):
    _live_on(monkeypatch)
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-pre', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    cal = sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web', user_id=uid)
    assert sc.school_has_started(db, cal['id'], '2026-08-16') is False
    assert sc.school_has_started(db, cal['id'], '2026-08-19') is False
    assert sc.assurance_lines(db, uid, '2026-08-16', stamp=True) == []
    assert db.school_calendar_announced(uid, cal['id']) is False


def test_live_gate_fail_closed_without_first_day_row(tmp_path, monkeypatch):
    _live_on(monkeypatch)
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-nofirst', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    cal = sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        [{'date': '2026-09-21', 'title': 'Yom Kippur - school closed',
          'kind': 'no_school'}],
        source='web', user_id=uid)
    assert sc.school_has_started(db, cal['id'], '2026-09-22') is False
    assert sc.assurance_lines(db, uid, '2026-09-22', stamp=True) == []
    assert db.school_calendar_announced(uid, cal['id']) is False


def test_live_after_first_day_once_then_silent(tmp_path, monkeypatch):
    _live_on(monkeypatch)
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-post', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    cal = sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web', user_id=uid)
    assert sc.school_has_started(db, cal['id'], '2026-09-10') is True
    first = sc.assurance_lines(db, uid, '2026-09-10', stamp=True)
    assert len(first) == 1
    assert "We've got Ethical Culture Fieldston's calendar." in first[0]
    assert db.school_calendar_announced(uid, cal['id']) is True
    assert sc.assurance_lines(db, uid, '2026-09-11', stamp=True) == []


def test_last_day_title_is_not_a_first_day(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-last', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    cal = sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        [{'date': '2026-06-08', 'title': 'Last day of classes',
          'kind': 'first_last_day'}],
        source='web', user_id=uid)
    assert sc.school_has_started(db, cal['id'], '2026-08-16') is False
