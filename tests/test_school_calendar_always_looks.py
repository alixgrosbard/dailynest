"""Every family's letter looks up their school's published calendar.

Founder 2026-09-09, after Emily Arsenault's first letter (one kid,
August, Keewaydin Elementary, Minneapolis) carried almost no school
dates: "We need a PR for making sure it always looks for school
calendar." Three things were wrong and each has a pin here:

1. The stored-calendar spine was a founder-only rollout flag, so a year
   on file reached nobody else. SPINE and FLEET are now kill switches
   (unset = ON, every family).
2. Nothing on a family's build ever LOOKED for a calendar; discovery was
   an admin URL. `ensure_calendars_for_user` runs on a live build for
   every registered school with no active year on file, under a budget,
   once per school per REFRESH_AFTER_DAYS, and a published page whose
   model-read dates pass `page_dates_trustworthy` is stored active with
   one note to the founder. Thin or odd pages are parked for a person
   exactly as before. Set SCHOOL_CALENDAR_LOOKUP=0 to go back.
3. A stored year only ever reached the writer as a Remember line it
   could drop. It now rides the letter as rows (same shape as the preset
   merge), stamped rather than doubled when the letter already has the
   day.

Plus the year Emily needed today: a DISTRICT preset (Minneapolis Public
Schools 2026-27) that stands in for any school in the district when the
typed school proves district membership (explicit district name or a listed
school) and the family's inbox or timezone supports that identity, never on
the school name alone.

Offline: sqlite on tmp, fake HTTP, fake model. No network.
"""
import json
import os
import sys
import tempfile
import shutil

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
import school_calendar as sc
from database import Database

TODAY = '2026-09-09'
FAMILY = 'mn.family@example.com'
MN_CTX = {'timezone': 'America/Chicago', 'sender_domains': {'mpls.k12.mn.us'},
          'email': FAMILY}
NY_CTX = {'timezone': 'America/New_York', 'sender_domains': set(),
          'email': 'ny.family@example.com'}
MPS = sc.PRESETS['mps-2026-27']

STORED = [
    {'date': '2026-09-15', 'title': 'First day of school', 'kind': 'first_last_day'},
    {'date': '2026-09-21', 'title': 'Yom Kippur - school closed', 'kind': 'no_school'},
    {'date': '2026-10-09', 'title': 'Professional development - no classes',
     'kind': 'pd_day'},
    {'date': '2026-12-21', 'end_date': '2027-01-01', 'title': 'Winter break',
     'kind': 'no_school'},
]

PAGE_DATES = [
    {'date': '2026-09-08', 'title': 'First day of school', 'kind': 'first_last_day'},
    {'date': '2026-10-12', 'title': 'Indigenous Peoples Day - school closed',
     'kind': 'no_school'},
    {'date': '2026-11-25', 'end_date': '2026-11-27',
     'title': 'Thanksgiving recess - school closed', 'kind': 'no_school'},
    {'date': '2027-01-18', 'title': 'MLK Day - school closed', 'kind': 'no_school'},
    {'date': '2027-03-12', 'title': 'Parent-teacher conferences', 'kind': 'conference'},
]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in ('SCHOOL_CALENDAR_SPINE', 'SCHOOL_CALENDAR_FLEET',
              'SCHOOL_CALENDAR_LOOKUP', 'SCHOOL_CALENDAR_ACCOUNTS',
              'SCHOOL_CALENDAR_LOOKUP_SECONDS'):
        monkeypatch.delenv(k, raising=False)


def _db(tmp, name='looks.db'):
    return Database(db_path=os.path.join(tmp, name))


def _family(db, email=FAMILY, tz='America/Chicago', kids=(('August', 'Keewaydin Elementary'),)):
    uid = db.create_user(email, 'g-' + email, 'Parent')
    with db._connection() as conn:
        conn.execute('UPDATE users SET timezone = ? WHERE id = ?', (tz, uid))
        conn.commit()
    for name, school in kids:
        db.add_child(uid, name, school=school)
    children = [c for c in db.get_user_children(uid) if c.get('name')]
    return uid, children


def _fake_claude(dates):
    def _call(_prompt):
        return json.dumps({'dates': dates})
    return _call


def _html_everywhere(_url):
    return '<html><body>not a feed</body></html>', 'text/html', ''


def _nothing_anywhere(_url):
    return '', 'text/html', 'http_404'


# ---------------------------------------------------------------------------
# 1. The district preset for Emily's school
# ---------------------------------------------------------------------------

def test_mps_preset_is_a_district_preset_with_proof_requirements():
    assert sc.preset_is_district(MPS)
    assert sc.preset_is_generic(MPS)
    assert MPS['timezone'] == 'America/Chicago'
    assert 'mpls.k12.mn.us' in MPS['domains']
    # Only dates read off the published calendar; each a structure kind.
    kinds = {d['kind'] for d in MPS['dates']}
    assert kinds <= sc.STRUCTURE_KINDS
    dates = {d['date'] for d in MPS['dates']}
    assert {'2026-09-21', '2026-10-14', '2026-11-13', '2027-06-11'} <= dates


def test_keewaydin_with_district_mail_in_the_district_timezone_gets_the_year():
    assert sc.preset_for_school('Keewaydin Elementary', user_ctx=MN_CTX) is MPS


def test_keewaydin_typed_by_a_new_york_family_gets_nothing():
    assert sc.preset_for_school('Keewaydin Elementary', user_ctx=NY_CTX) is None
    assert sc.preset_for_school('Keewaydin Elementary', user_ctx=None) is None


def test_district_mail_never_proves_membership_of_an_unlisted_school():
    # The family gets district mail, but typed a school the preset does
    # not list and lives in another timezone: not proof.
    ctx = dict(MN_CTX, timezone='America/New_York')
    assert sc.preset_for_school('Lincoln Elementary', user_ctx=ctx) is None
    # Timezone still describes the family, not this school's district.
    assert sc.preset_for_school('Lincoln Elementary', user_ctx=MN_CTX) is None


def test_explicit_district_name_is_proof_in_the_district_timezone():
    ctx = {'timezone': 'America/Chicago', 'sender_domains': set(), 'email': ''}
    assert sc.preset_for_school('Lake Harriet Elementary Minneapolis Public Schools', user_ctx=ctx) is MPS
    ny = {'timezone': 'America/New_York', 'sender_domains': set(), 'email': ''}
    assert sc.preset_for_school('Lake Harriet Elementary Minneapolis Public Schools', user_ctx=ny) is None


def test_the_school_name_alone_never_matches_a_district():
    # A one-word school in the district's timezone with no district mail
    # and no place word must not inherit Minneapolis.
    ctx = {'timezone': 'America/Chicago', 'sender_domains': set(), 'email': ''}
    assert sc.preset_for_school('Lincoln Elementary', user_ctx=ctx) is None
    assert sc.preset_for_school('Keewaydin Elementary', user_ctx=None) is None


def test_mps_days_land_in_the_letter_under_august():
    """The shared list is not copied. A fetched copy still names August."""
    children = [{'name': 'August', 'school': 'Keewaydin Elementary'}]
    parsed = sc.merge_published_school_days(
        {'events': []}, children, TODAY, user_ctx=MN_CTX)
    assert parsed['events'] == []
    d = tempfile.mkdtemp()
    try:
        db = _db(d)
        uid, _kids = _family(db)
        sc.apply_dates(
            db, 'Minneapolis Public Schools', 'Minneapolis Public Schools',
            [row for row in MPS['dates']
             if row['date'] in ('2026-09-21', '2026-10-15')],
            source='web', feed_url=MPS['source_url'], user_id=uid)
        parsed = sc.merge_stored_school_days(
            db, uid, {'events': []}, children, TODAY)
        rows = {e['date']: e for e in parsed['events']}
        assert '2026-09-21' in rows
        assert rows['2026-09-21']['child'] == 'August'
        assert rows['2026-09-21']['_school_calendar'] is True
        assert '2027-04-05' not in rows
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_two_kids_in_the_district_make_the_day_a_family_day():
    children = [{'name': 'August', 'school': 'Keewaydin Elementary'},
                {'name': 'June', 'school': 'Lake Harriet Elementary Minneapolis Public Schools'}]
    parsed = sc.merge_published_school_days(
        {'events': []}, children, TODAY, user_ctx=MN_CTX)
    assert parsed['events'] == []
    d = tempfile.mkdtemp()
    try:
        db = _db(d, 'two-kids.db')
        uid, _kids = _family(
            db, kids=(('August', 'Keewaydin Elementary'),
                      ('June', 'Lake Harriet Elementary Minneapolis Public Schools')))
        sc.apply_dates(
            db, 'Minneapolis Public Schools', 'Minneapolis Public Schools',
            [{'date': '2026-09-21', 'title': 'No school (Yom Kippur)',
              'kind': 'no_school'}],
            source='web', feed_url=MPS['source_url'], user_id=uid)
        parsed = sc.merge_stored_school_days(
            db, uid, {'events': []}, children, TODAY)
        row = next(e for e in parsed['events'] if e['date'] == '2026-09-21')
        assert row['child'] == 'Family'
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_district_row_stands_in_for_the_school_in_find_calendar():
    d = tempfile.mkdtemp()
    try:
        db = _db(d)
        uid, children = _family(db)
        sc.apply_dates(
            db, 'Minneapolis Public Schools', 'Minneapolis Public Schools',
            [{'date': '2026-09-21', 'title': 'No school (Yom Kippur)',
              'kind': 'no_school'}],
            source='web', feed_url=MPS['source_url'], user_id=uid)
        ctx = sc.user_context(db, uid)
        row = sc.find_calendar(db, 'Keewaydin Elementary', user_ctx=ctx)
        assert row is not None
        assert row['school_key'] == 'minneapolis-public-schools'
        ny_uid, _ny_kids = _family(
            db, email='ny.keewaydin@example.com', tz='America/New_York',
            kids=(('Sam', 'Keewaydin Elementary'),))
        assert sc.find_calendar(
            db, 'Keewaydin Elementary',
            user_ctx=sc.user_context(db, ny_uid)) is None
        assert sc.find_calendar(db, 'Keewaydin Elementary') is None
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_a_lookup_marker_row_does_not_shadow_the_district_year():
    """A lookup that found nothing for 'keewaydin' leaves an inactive
    marker under the school's own key; the district's active year must
    still be the calendar the family reads."""
    d = tempfile.mkdtemp()
    try:
        db = _db(d)
        uid, children = _family(db)
        sc.apply_dates(
            db, 'Minneapolis Public Schools', 'Minneapolis Public Schools',
            [{'date': '2026-09-21', 'title': 'No school (Yom Kippur)',
              'kind': 'no_school'}],
            source='web', feed_url=MPS['source_url'], user_id=uid)
        cid = db.upsert_school_calendar(
            school_key='keewaydin', school_name='Keewaydin Elementary',
            status='error', user_id=uid)
        db.touch_school_calendar(cid, status='error', last_error='lookup_nothing',
                                 fetched=True)
        row = sc.find_calendar(
            db, 'Keewaydin Elementary', user_ctx=sc.user_context(db, uid))
        assert row['school_key'] == 'minneapolis-public-schools'
        # A second account's own marker is what that account reads.
        # It never resolves to the first account's district year.
        ny_uid, _ny_kids = _family(
            db, email='ny.marker@example.com', tz='America/New_York',
            kids=(('Sam', 'Keewaydin Elementary'),))
        ny_cid = db.upsert_school_calendar(
            school_key='keewaydin', school_name='Keewaydin Elementary',
            status='error', user_id=ny_uid)
        db.touch_school_calendar(
            ny_cid, status='error', last_error='lookup_nothing', fetched=True)
        row = sc.find_calendar(
            db, 'Keewaydin Elementary', user_ctx=sc.user_context(db, ny_uid))
        assert row['school_key'] == 'keewaydin'
        assert row['status'] == 'error'
        assert row['id'] == ny_cid
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------------------
# 2. Stored days ride the letter as rows
# ---------------------------------------------------------------------------

def test_stored_days_ride_the_letter_as_rows_even_when_the_writer_drops_them():
    d = tempfile.mkdtemp()
    try:
        db = _db(d)
        uid, children = _family(
            db, kids=(('Gabe', 'Hannah Senesh Community Day School'),))
        sc.apply_dates(db, 'Hannah Senesh Community Day School',
                       'Hannah Senesh Community Day School', list(STORED),
                       source='web', feed_url='https://www.hannahsenesh.org/calendar', user_id=uid)
        parsed = oneshot_digest.recover_published_school_days(
            {'events': []}, children, TODAY, user_ctx=None,
            db=db, user_id=uid, user_email=FAMILY)
        rows = {e['date']: e for e in parsed['events']}
        assert '2026-09-21' in rows and '2026-10-09' in rows
        yk = rows['2026-09-21']
        assert yk['child'] == 'Gabe'
        assert yk['_school_calendar'] is True
        assert yk['source'] == 'school_calendar'
        assert yk['source_url'] == 'https://www.hannahsenesh.org/calendar'
        assert yk['gmail_id'] == ''
        # Winter break starts past the 60-day horizon from Sept 9.
        assert '2026-12-21' not in rows
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_stored_days_stay_out_when_the_spine_is_killed(monkeypatch):
    d = tempfile.mkdtemp()
    try:
        db = _db(d)
        uid, children = _family(
            db, kids=(('Gabe', 'Hannah Senesh Community Day School'),))
        sc.apply_dates(db, 'Hannah Senesh Community Day School',
                       'Hannah Senesh Community Day School', list(STORED),
                       source='web', user_id=uid)
        monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '0')
        parsed = oneshot_digest.recover_published_school_days(
            {'events': []}, children, TODAY, user_ctx=None,
            db=db, user_id=uid, user_email=FAMILY)
        assert parsed['events'] == []
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_a_stored_day_already_in_the_letter_is_stamped_not_doubled():
    d = tempfile.mkdtemp()
    try:
        db = _db(d)
        uid, children = _family(
            db, kids=(('Gabe', 'Hannah Senesh Community Day School'),))
        sc.apply_dates(db, 'Hannah Senesh Community Day School',
                       'Hannah Senesh Community Day School', list(STORED),
                       source='web', user_id=uid)
        letter = {'events': [{
            'title': 'Yom Kippur, no school',
            'date': '2026-09-21',
            'child': 'Gabe',
            'gmail_id': 'abc',
            'location': 'Hannah Senesh Community Day School',
        }]}
        parsed = sc.merge_stored_school_days(db, uid, letter, children, TODAY)
        on_day = [e for e in parsed['events'] if e['date'] == '2026-09-21']
        assert len(on_day) == 1
        assert on_day[0]['gmail_id'] == 'abc'
        assert on_day[0]['_school_calendar'] is True
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_the_stored_merge_never_touches_an_errored_letter():
    parsed = sc.merge_stored_school_days(None, 'u', {'error': 'x'}, [], TODAY)
    assert parsed == {'error': 'x'}


# ---------------------------------------------------------------------------
# 3. The lookup on a live build
# ---------------------------------------------------------------------------

def _dalton(db):
    return _family(db, email='ny.dalton@example.com', tz='America/New_York',
                   kids=(('Sam', 'The Dalton School'),))


def _fake_doc(url, http_get=None):
    if 'academic-calendar' in url:
        return ('Academic calendar 2026-27. Labor Day, school closed. '
                'Thanksgiving recess. Winter recess. Conferences.', 'ok')
    return '', 'skip'


def test_lookup_stores_a_trustworthy_page_and_tells_the_founder(monkeypatch):
    d = tempfile.mkdtemp()
    try:
        db = _db(d)
        uid, children = _dalton(db)
        monkeypatch.setattr(sc, 'fetch_document_text', _fake_doc)
        monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [])
        notes = []
        summary = sc.ensure_calendars_for_user(
            db, uid, 'ny.dalton@example.com', children, as_of=TODAY,
            http_get=_html_everywhere, claude_call=_fake_claude(PAGE_DATES),
            notify=lambda subject, body: notes.append((subject, body)))
        assert summary['enabled'] is True
        assert summary['looked'] == 1
        assert summary['stored'] == 1
        assert summary['outcomes'] == {sc.school_key('The Dalton School'): 'found_html'}
        cal = db.get_school_calendar_by_key(sc.school_key('The Dalton School'), uid)
        assert cal['status'] == 'active'
        assert cal['source'] == 'web'
        assert cal['feed_url'] == 'https://www.dalton.org/academic-calendar'
        rows = db.get_school_calendar_events(cal['id'])
        assert any('Thanksgiving' in r['title'] for r in rows)
        assert len(notes) == 1
        subject, body = notes[0]
        assert 'The Dalton School' in subject
        assert 'https://www.dalton.org/academic-calendar' in body
        assert '2026-10-12' in body
        # The family's letter now carries the year as rows with the link.
        parsed = oneshot_digest.recover_published_school_days(
            {'events': []}, children, TODAY, user_ctx=None,
            db=db, user_id=uid, user_email='ny.dalton@example.com')
        row = next(e for e in parsed['events'] if e['date'] == '2026-10-12')
        assert row['child'] == 'Sam'
        assert row['source_url'] == 'https://www.dalton.org/academic-calendar'
        # A second build does not crawl the site again.
        again = sc.ensure_calendars_for_user(
            db, uid, 'ny.dalton@example.com', children, as_of=TODAY,
            http_get=_nothing_anywhere, claude_call=_fake_claude([]),
            notify=lambda *_a: notes.append('again'))
        assert again['looked'] == 0 and again['skipped'] == 1
        assert len(notes) == 1
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_lookup_parks_a_thin_page_for_a_person_and_does_not_retry_tomorrow(monkeypatch):
    d = tempfile.mkdtemp()
    try:
        db = _db(d)
        uid, children = _dalton(db)
        monkeypatch.setattr(sc, 'fetch_document_text', _fake_doc)
        monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [])
        notes = []
        thin = PAGE_DATES[:2]
        summary = sc.ensure_calendars_for_user(
            db, uid, 'ny.dalton@example.com', children, as_of=TODAY,
            http_get=_html_everywhere, claude_call=_fake_claude(thin),
            notify=lambda *_a: notes.append(_a))
        assert summary['looked'] == 1 and summary['stored'] == 0
        cal = db.get_school_calendar_by_key(sc.school_key('The Dalton School'), uid)
        assert cal['status'] == 'needs_user'
        assert cal['last_fetched_at']
        assert notes == []
        parsed = oneshot_digest.recover_published_school_days(
            {'events': []}, children, TODAY, user_ctx=None,
            db=db, user_id=uid, user_email='ny.dalton@example.com')
        assert parsed['events'] == []
        again = sc.ensure_calendars_for_user(
            db, uid, 'ny.dalton@example.com', children, as_of=TODAY,
            http_get=_html_everywhere, claude_call=_fake_claude(PAGE_DATES))
        assert again['looked'] == 0 and again['skipped'] == 1
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_lookup_that_finds_nothing_leaves_a_marker_and_waits(monkeypatch):
    d = tempfile.mkdtemp()
    try:
        db = _db(d)
        uid, children = _dalton(db)
        monkeypatch.setattr(sc, 'fetch_document_text', lambda *_a, **_k: ('', 'http_404'))
        monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [])
        calls = []

        def _get(url):
            calls.append(url)
            return _nothing_anywhere(url)

        summary = sc.ensure_calendars_for_user(
            db, uid, 'ny.dalton@example.com', children, as_of=TODAY,
            http_get=_get, claude_call=_fake_claude([]))
        assert summary['looked'] == 1 and summary['stored'] == 0
        assert calls, 'the site was probed'
        cal = db.get_school_calendar_by_key(sc.school_key('The Dalton School'), uid)
        assert cal['status'] == 'error'
        assert cal['last_error'] == 'lookup_nothing'
        n = len(calls)
        again = sc.ensure_calendars_for_user(
            db, uid, 'ny.dalton@example.com', children, as_of=TODAY,
            http_get=_get, claude_call=_fake_claude([]))
        assert again['looked'] == 0 and again['skipped'] == 1
        assert len(calls) == n
        # And the marker never reads as coverage.
        rows = db.school_calendar_coverage()
        match = [r for r in rows if r['school_key'] == cal['school_key']]
        assert match and match[0]['covered'] is False
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_lookup_skips_a_school_whose_year_is_on_file(monkeypatch):
    d = tempfile.mkdtemp()
    try:
        db = _db(d)
        uid, children = _family(db, email='ecfs@example.com', tz='America/New_York',
                                kids=(('Jack', 'ECFS'),))
        sc.apply_dates(
            db, 'ECFS', 'Ethical Culture Fieldston School',
            [{'date': '2026-09-21', 'title': 'Yom Kippur - school closed',
              'kind': 'no_school'}],
            source='web', feed_url='https://www.ecfs.org/ecfs-short-calendar/',
            user_id=uid)
        calls = []

        def _get(url):
            calls.append(url)
            return _nothing_anywhere(url)

        summary = sc.ensure_calendars_for_user(
            db, uid, 'ecfs@example.com', children, as_of=TODAY, http_get=_get)
        assert summary['looked'] == 0 and summary['skipped'] == 1
        assert calls == []
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_lookup_respects_the_kill_switch(monkeypatch):
    d = tempfile.mkdtemp()
    try:
        db = _db(d)
        uid, children = _dalton(db)
        calls = []
        monkeypatch.setenv('SCHOOL_CALENDAR_LOOKUP', '0')
        summary = sc.ensure_calendars_for_user(
            db, uid, 'ny.dalton@example.com', children, as_of=TODAY,
            http_get=lambda u: calls.append(u) or _nothing_anywhere(u))
        assert summary['enabled'] is False
        assert summary['looked'] == 0 and calls == []
        assert db.get_school_calendar_by_key(sc.school_key('The Dalton School'), uid) is None
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_lookup_stops_at_its_budget(monkeypatch):
    d = tempfile.mkdtemp()
    try:
        db = _db(d)
        uid, children = _family(
            db, email='two@example.com', tz='America/New_York',
            kids=(('Sam', 'The Dalton School'), ('Ava', 'The Brearley School')))
        monkeypatch.setattr(sc, 'fetch_document_text', lambda *_a, **_k: ('', 'skip'))
        monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [])
        ticks = {'t': 0.0}

        def _clock():
            return ticks['t']

        calls = []

        def _get(url):
            calls.append(url)
            ticks['t'] += 40.0      # every fetch costs 40 "seconds"
            return _nothing_anywhere(url)

        summary = sc.ensure_calendars_for_user(
            db, uid, 'two@example.com', children, as_of=TODAY,
            http_get=_get, claude_call=_fake_claude([]),
            budget_seconds=60, clock=_clock)
        assert summary['budget_hit'] is True
        # The first school got a couple of fetches; the second never started.
        assert summary['looked'] == 1
        assert len(calls) <= 3
        both = {sc.school_key('The Dalton School'), sc.school_key('The Brearley School')}
        assert len(both & set(summary['outcomes'])) == 1
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_lookup_budget_env_is_clamped(monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_LOOKUP_SECONDS', '5')
    assert sc.lookup_budget_seconds() == 15
    monkeypatch.setenv('SCHOOL_CALENDAR_LOOKUP_SECONDS', '9999')
    assert sc.lookup_budget_seconds() == 300
    monkeypatch.setenv('SCHOOL_CALENDAR_LOOKUP_SECONDS', 'soon')
    assert sc.lookup_budget_seconds() == 90
    monkeypatch.delenv('SCHOOL_CALENDAR_LOOKUP_SECONDS')
    assert sc.lookup_budget_seconds() == 90


def test_page_dates_trustworthy_rules():
    assert sc.page_dates_trustworthy(PAGE_DATES, as_of=TODAY) is True
    assert sc.page_dates_trustworthy(PAGE_DATES[:2], as_of=TODAY) is False
    assert sc.page_dates_trustworthy([], as_of=TODAY) is False
    outside = PAGE_DATES + [{'date': '2025-09-01', 'title': 'Old first day',
                             'kind': 'first_last_day'}]
    assert sc.page_dates_trustworthy(outside, as_of=TODAY) is False
    doubled = PAGE_DATES + [dict(PAGE_DATES[1])]
    assert sc.page_dates_trustworthy(doubled, as_of=TODAY) is False
    flood = [{'date': '2026-09-%02d' % (1 + i % 28), 'title': 'Game %s' % i,
              'kind': 'no_school'} for i in range(81)]
    assert sc.page_dates_trustworthy(flood, as_of=TODAY) is False
    bad_end = PAGE_DATES + [{'date': '2026-11-02', 'end_date': '2026-10-30',
                             'title': 'Backwards', 'kind': 'no_school'}]
    assert sc.page_dates_trustworthy(bad_end, as_of=TODAY) is False


def test_admin_discover_still_parks_pages_unless_told_to_apply(monkeypatch):
    d = tempfile.mkdtemp()
    try:
        db = _db(d)
        uid, _children = _dalton(db)
        monkeypatch.setattr(sc, 'fetch_document_text', _fake_doc)
        monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [])
        parked = sc.discover_school(
            db, 'The Dalton School', domain='dalton.org', user_id=uid,
            execute=True, http_get=_html_everywhere,
            claude_call=_fake_claude(PAGE_DATES), as_of=TODAY)
        assert parked['outcome'] == 'found_html'
        assert parked['stored'] is False
        assert parked['reason'] == 'needs_user'

        applied = sc.discover_school(
            db, 'The Dalton School', domain='dalton.org', user_id=uid,
            execute=True, apply_pages=True, http_get=_html_everywhere,
            claude_call=_fake_claude(PAGE_DATES), as_of=TODAY)
        assert applied['stored'] is True
        assert applied['reason'] == 'applied_page'
        assert applied['calendar']['status'] == 'active'
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_a_missed_refresh_waits_before_trying_the_page_again():
    d = tempfile.mkdtemp()
    try:
        db = _db(d)
        uid, children = _dalton(db)
        sc.apply_dates(db, 'The Dalton School', 'The Dalton School', PAGE_DATES,
                       source='web', feed_url='https://www.dalton.org/academic-calendar', user_id=uid)
        with db._connection() as conn:
            conn.execute("UPDATE school_calendars SET last_fetched_at = '2026-08-01 00:00:00'")
            conn.commit()
        calls = []

        def _get(url):
            calls.append(url)
            return _html_everywhere(url)

        first = sc.refresh_for_user(db, uid, http_get=_get, as_of=TODAY)
        assert first['errors'] == 1 and len(calls) == 1
        cal = db.get_school_calendar_by_key(sc.school_key('The Dalton School'), uid)
        assert cal['status'] == 'active'
        assert str(cal['last_fetched_at']) >= '2026-09-09'   # text or datetime
        second = sc.refresh_for_user(db, uid, http_get=_get, as_of=TODAY)
        assert second['skipped'] == 1 and len(calls) == 1
        # The stored year is untouched by the miss.
        assert len(db.get_school_calendar_events(cal['id'])) == len(PAGE_DATES)
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------------------
# 4. The engine hook
# ---------------------------------------------------------------------------

def test_the_engine_looks_only_on_a_live_build(monkeypatch):
    seen = []

    def _fake(db, uid, email, children, as_of=None):
        seen.append((uid, email, as_of))
        return {'looked': 1, 'stored': 0, 'budget_hit': False}

    monkeypatch.setattr(sc, 'ensure_calendars_for_user', _fake)
    assert oneshot_digest.look_for_school_calendars(
        None, 'u1', FAMILY, [], TODAY, persist=False) is None
    assert oneshot_digest.look_for_school_calendars(
        None, 'u1', FAMILY, [], TODAY, persist=True, strict_shadow=True) is None
    assert seen == []
    out = oneshot_digest.look_for_school_calendars(
        None, 'u1', FAMILY, [], TODAY, persist=True)
    assert out['looked'] == 1
    assert seen == [('u1', FAMILY, TODAY)]


def test_the_engine_hook_never_raises(monkeypatch):
    def _boom(*_a, **_k):
        raise RuntimeError('site down')

    monkeypatch.setattr(sc, 'ensure_calendars_for_user', _boom)
    assert oneshot_digest.look_for_school_calendars(
        None, 'u1', FAMILY, [], TODAY, persist=True) is None


def test_the_first_letter_path_looks_before_it_gathers(monkeypatch):
    """run_oneshot_deep_scan (the May-1 first letter) seeds presets and
    looks for the school's year BEFORE the gather, so the Remember block
    and the rows both carry it."""
    order = []
    monkeypatch.setattr(oneshot_digest, 'look_for_school_calendars',
                        lambda *a, **k: order.append('look'))
    monkeypatch.setattr(oneshot_digest, 'gather_may1_emails',
                        lambda *a, **k: order.append('gather') or [])
    monkeypatch.setattr(oneshot_digest, '_claim_once', lambda *a, **k: True)
    d = tempfile.mkdtemp()
    try:
        db = _db(d)
        uid, _children = _family(db)
        parsed = oneshot_digest.run_oneshot_deep_scan(
            db, uid, model='test-model', persist=False, as_of=TODAY, check=False)
        assert order[:2] == ['look', 'gather']
        # No mail and no fetch, so the shared district list stays out.
        assert not any(
            e.get('_school_calendar') for e in parsed.get('events') or [])
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------------------
# 5. The school's site, read off the family's inbox
# ---------------------------------------------------------------------------

def test_inbox_school_domain_finds_the_district_and_ignores_personal_mail():
    inbox = {'gmail.com', 'amazon.com', 'mpls.k12.mn.us', 'mail.mpls.k12.mn.us',
             'substack.com', 'yahoo.com'}
    assert sc.inbox_school_domain(inbox, 'Keewaydin Elementary') == 'mpls.k12.mn.us'
    assert sc.inbox_school_domain({'gmail.com', 'amazon.com'}, 'Keewaydin Elementary') == ''
    assert sc.inbox_school_domain(set(), 'Keewaydin Elementary') == ''


def test_inbox_school_domain_prefers_the_schools_own_name():
    inbox = {'hopkinsschools.org', 'hannahsenesh.org', 'gmail.com'}
    assert sc.inbox_school_domain(inbox, 'Hannah Senesh Community Day School') == 'hannahsenesh.org'
    assert sc.inbox_school_domain(inbox, 'Eisenhower Elementary') == 'hopkinsschools.org'


def test_lookup_does_not_probe_an_unproven_district_from_family_mail(monkeypatch):
    d = tempfile.mkdtemp()
    try:
        db = _db(d)
        uid, children = _family(
            db, email='mn2@example.com',
            kids=(('Nora', 'Lake Harriet Elementary'),))
        monkeypatch.setattr(sc, 'sender_domains_for_user',
                            lambda *_a, **_k: {'mpls.k12.mn.us', 'gmail.com'})
        monkeypatch.setattr(sc, 'fetch_document_text', lambda *_a, **_k: ('', 'skip'))
        monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [])
        probed = []

        def _get(url):
            probed.append(url)
            return _nothing_anywhere(url)

        summary = sc.ensure_calendars_for_user(
            db, uid, 'mn2@example.com', children, as_of=TODAY,
            http_get=_get, claude_call=_fake_claude([]))
        assert summary['looked'] == 1
        assert probed == []
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------------------
# 6. Page rows made safe before they are stored
# ---------------------------------------------------------------------------

def test_clean_page_dates_names_the_closure_and_drops_the_service():
    rows = [
        {'date': '2026-09-21', 'title': 'Yom Kippur', 'kind': 'no_school'},
        {'date': '2026-09-21', 'title': 'Yom Kippur morning service tickets',
         'kind': 'no_school'},
        {'date': '2026-10-14', 'title': 'Conferences - no school', 'kind': 'conference'},
        {'date': '2026-09-08', 'title': 'First day of school', 'kind': 'first_last_day'},
        {'date': '2026-10-30', 'title': 'Fall festival', 'kind': 'event'},
    ]
    out = sc.clean_page_dates(rows)
    titles = [r['title'] for r in out]
    assert 'Yom Kippur - school closed' in titles
    assert not any('service' in t for t in titles)
    assert 'Conferences - no school' in titles          # already says so
    assert 'First day of school' in titles               # not a closure
    assert 'Fall festival' in titles                     # events pass through


def test_the_lookup_stores_the_cleaned_titles(monkeypatch):
    d = tempfile.mkdtemp()
    try:
        db = _db(d)
        uid, children = _dalton(db)
        monkeypatch.setattr(sc, 'fetch_document_text', _fake_doc)
        monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [])
        bare = [{'date': '2026-09-21', 'title': 'Yom Kippur', 'kind': 'no_school'},
                {'date': '2026-11-26', 'title': 'Thanksgiving', 'kind': 'no_school'},
                {'date': '2027-01-18', 'title': 'MLK Day', 'kind': 'no_school'},
                {'date': '2026-09-21', 'title': 'Yom Kippur yizkor service',
                 'kind': 'no_school'}]
        notes = []
        summary = sc.ensure_calendars_for_user(
            db, uid, 'ny.dalton@example.com', children, as_of=TODAY,
            http_get=_html_everywhere, claude_call=_fake_claude(bare),
            notify=lambda s, b: notes.append(b))
        assert summary['stored'] == 1
        cal = db.get_school_calendar_by_key(sc.school_key('The Dalton School'), uid)
        titles = {r['title'] for r in db.get_school_calendar_events(cal['id'])}
        assert 'Yom Kippur - school closed' in titles
        assert not any('yizkor' in t.lower() for t in titles)
        assert 'Yom Kippur - school closed' in notes[0]
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_minneapolis_sites_are_known():
    assert sc.guess_domain('Keewaydin Elementary') == 'mpls.k12.mn.us'
    assert 'mpls.k12.mn.us' in sc.SCHOOL_CALENDAR_PAGES
    assert any(u.endswith('.pdf') for u in sc.SCHOOL_CALENDAR_PAGES['mpls.k12.mn.us'])
