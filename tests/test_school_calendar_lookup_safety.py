"""School identity, source semantics, and lookup deadline regressions. Offline."""
import json
import os
import sys
import time
from datetime import timedelta

import pytest

import school_calendar as sc
from database import Database


@pytest.fixture(autouse=True)
def enable_lookup(monkeypatch):
    for key in ('SCHOOL_CALENDAR_SPINE', 'SCHOOL_CALENDAR_FLEET',
                'SCHOOL_CALENDAR_LOOKUP', 'SCHOOL_CALENDAR_ACCOUNTS'):
        monkeypatch.delenv(key, raising=False)


ICS = '''BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260921
SUMMARY:School closed
UID:closure
END:VEVENT
END:VCALENDAR
'''


def test_unrelated_school_domain_is_not_assigned_to_roster_school():
    assert sc.inbox_school_domain({'unrelatedschool.org'}, 'Maple Hollow Elementary') == ''
    assert sc.inbox_school_domain({'maple.org'}, 'Maple Hollow Elementary') == ''
    assert sc.inbox_school_domain({'mail.maplehollowschool.org'}, 'Maple Hollow Elementary') == 'maplehollowschool.org'
    assert sc.inbox_school_domain({'maplehollowschool.org', 'maplehollowacademy.edu'}, 'Maple Hollow Elementary') == ''


@pytest.mark.parametrize('email', ['parent@example.com', 'emily.arsenault@gmail.com'])
def test_family_district_mail_does_not_override_private_or_unknown_school(email, monkeypatch):
    monkeypatch.setitem(sc.PRESETS, "breck-test", {
        "school_name": "Breck School", "school_key": "breck-school",
        "domains": ("breckschool.org",)})
    ctx = {'email': email, 'timezone': 'America/Chicago',
           'sender_domains': {'mpls.k12.mn.us', 'breckschool.org'}}
    assert sc.preset_for_school('Breck School', ctx)['school_name'] == 'Breck School'
    assert sc.preset_for_school('Maple Hollow Elementary', ctx) is None
    assert sc.preset_for_school('Keewaydin Elementary', ctx)['school_name'] == 'Minneapolis Public Schools'


@pytest.mark.parametrize('title,kind', [
    ('12:00 dismissal', 'half_day'),
    ('Parent-teacher conferences', 'conference'),
    ('Professional development', 'pd_day'),
])
def test_page_rows_do_not_invent_full_day_closures(title, kind):
    assert sc.clean_page_dates([{'title': title, 'kind': kind}])[0]['title'] == title


@pytest.mark.parametrize('text,allowed', [
    ('Another school: https://unrelatedschool.org/calendar.ics', False),
    ('Maple Hollow Elementary newsletter: Other school https://unrelatedschool.org/calendar.ics', False),
    ('<a href="https://calendar.google.com/calendar/ical/other/basic.ics">Other School</a> Maple Hollow Elementary', False),
    ('<a href="https://calendar.google.com/calendar/ical/maple/basic.ics">Maple Hollow Elementary calendar</a>', True),
    ('https://maplehollowschool.org/calendar.ics', True),
])
def test_email_calendar_requires_link_specific_school_association(tmp_path, monkeypatch, text, allowed):
    db = Database(db_path=str(tmp_path / 'calendar.db'))
    monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *a, **k: [('email', text)])
    requested = []
    def fetch(url):
        requested.append(url)
        return (ICS, 'text/calendar', '') if url.endswith('.ics') else ('', '', 'http_404')
    result = sc.discover_school(db, 'Maple Hollow Elementary', user_id=1,
                                execute=True, http_get=fetch, scan_pdfs=False)
    assert result['stored'] is allowed
    assert bool(requested) is allowed
    assert bool(db.get_school_calendar_by_key('maple-hollow', 1)) is allowed


@pytest.mark.parametrize('call', ['http_get', 'claude_call'])
def test_deadline_rejects_a_result_that_arrives_after_budget(call):
    ticks = [0.0]
    def late(_):
        ticks[0] = 2.0
        return (ICS, 'text/calendar', '') if call == 'http_get' else json.dumps({'dates': []})
    deadline = sc._Deadline(1, http_get=late, claude_call=late, clock=lambda: ticks[0])
    result = getattr(deadline, call)('input')
    assert deadline.hit is True
    expected = ('', '', 'lookup_deadline') if call == 'http_get' else ''
    assert result == expected


def test_isolated_discovery_kills_and_reaps_a_stalled_worker(tmp_path):
    """A hanging transport/model cannot survive and later alter state."""
    pidfile = tmp_path / 'worker.pid'
    marker = tmp_path / 'late-write'
    command = [sys.executable, '-c',
               'import os,time,pathlib; '
               'pathlib.Path(%r).write_text(str(os.getpid())); '
               'time.sleep(1.5); pathlib.Path(%r).write_text("late")' %
               (str(pidfile), str(marker))]
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        sc._run_discovery_process({}, 0.3, command=command)
    assert time.monotonic() - started < 1.2
    pid = int(pidfile.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    assert not marker.exists()



def test_live_lookup_worker_preserves_all_dates_and_parent_stores_them(tmp_path, monkeypatch):
    db = Database(db_path=str(tmp_path / 'worker.db'))
    uid = db.create_user('worker@example.com', 'worker', 'Parent')
    db.add_child(uid, 'Sam', school='Maple Hollow Elementary')
    monkeypatch.setattr(sc, 'sender_domains_for_user', lambda *a: {'maplehollowschool.org'})
    monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *a: [])
    feed = 'BEGIN:VCALENDAR\nVERSION:2.0\n' + ''.join(
        'BEGIN:VEVENT\nDTSTART;VALUE=DATE:202609%02d\nSUMMARY:School closed %s\nUID:day%s\nEND:VEVENT\n' %
        (day, day, day) for day in range(12, 24)) + 'END:VCALENDAR\n'
    command = [sys.executable, '-c',
               'import school_calendar as sc; '
               'sc._resolve_host=lambda h: ["93.184.216.34"]; '
               'sc._default_http_get=lambda url, **kw: (%r,"text/calendar",""); '
               'sc._discovery_worker()' % feed]
    run = sc._run_discovery_process
    monkeypatch.setattr(sc, '_run_discovery_process',
                        lambda payload, seconds: run(payload, seconds, command=command))
    notes = []
    result = sc.ensure_calendars_for_user(
        db, uid, 'worker@example.com', db.get_user_children(uid),
        as_of='2026-09-11', budget_seconds=5, notify=lambda *args: notes.append(args))
    assert result['stored'] == 1
    assert result['budget_hit'] is False
    cal = db.get_school_calendar_by_key('maple-hollow', uid)
    events = db.get_school_calendar_events(cal['id'])
    assert len(events) == 12
    assert {row['date'] for row in events} == {'2026-09-%02d' % d for d in range(12, 24)}
    assert len(notes) == 1
    assert '2026-09-23' in notes[0][1]


def test_late_feed_is_never_stored_or_notified(tmp_path, monkeypatch):
    db = Database(db_path=str(tmp_path / 'late.db'))
    uid = db.create_user('late@example.com', 'late', 'Parent')
    db.add_child(uid, 'Sam', school='The Dalton School')
    monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *a, **k: [])
    ticks = [0.0]
    def fetch(url):
        ticks[0] = 2.0
        return ICS, 'text/calendar', ''
    notes = []
    result = sc.ensure_calendars_for_user(
        db, uid, 'late@example.com', db.get_user_children(uid),
        as_of='2026-09-11', budget_seconds=1, clock=lambda: ticks[0],
        http_get=fetch, claude_call=lambda _: '', notify=lambda *args: notes.append(args))
    assert result['stored'] == 0 and result['budget_hit'] is True
    cal = db.get_school_calendar_by_key('dalton', uid)
    assert cal['status'] == 'error'
    assert db.get_school_calendar_events(cal['id']) == []
    assert notes == []


def test_same_day_closures_keep_both_schools_and_sources(tmp_path):
    db = Database(db_path=str(tmp_path / 'schools.db'))
    uid = db.create_user('schools@example.com', 'schools', 'Parent')
    for child, school, url in [('Alice', 'North Academy', 'https://north.example/calendar'),
                               ('Bob', 'South Academy', 'https://south.example/calendar')]:
        db.add_child(uid, child, school=school)
        sc.apply_dates(db, school, school,
                       [{'date': '2026-09-21', 'title': 'Professional development - no school',
                         'kind': 'pd_day'}], source='web', feed_url=url, user_id=uid)
    result = sc.merge_stored_school_days(db, uid, {'events': []}, db.get_user_children(uid), '2026-09-11')
    assert {(e['child'], e['source_url']) for e in result['events']} == {
        ('Alice', 'https://north.example/calendar'), ('Bob', 'https://south.example/calendar')}


def test_grade_specific_school_day_excludes_kindergarten_sibling(tmp_path):
    db = Database(db_path=str(tmp_path / 'grades.db'))
    uid = db.create_user('grades@example.com', 'grades', 'Parent')
    db.add_child(uid, 'Alice', school='South Academy')
    db.add_child(uid, 'Bob', school='South Academy')
    children = [{'name': 'Alice', 'school': 'South Academy', 'current_grade': '2'},
                {'name': 'Bob', 'school': 'South Academy', 'current_grade': 'K'}]
    sc.apply_dates(db, 'South Academy', 'South Academy',
                   [{'date': '2026-09-15', 'title': 'First day of school (grades 1-12)',
                     'kind': 'first_last_day'},
                    {'date': '2026-09-16', 'title': 'First day of school (kindergarten)',
                     'kind': 'first_last_day'}], source='web', user_id=uid)
    result = sc.merge_stored_school_days(db, uid, {'events': []}, children, '2026-09-11')
    assert [(e['date'], e['child']) for e in result['events']] == [
        ('2026-09-15', 'Alice'), ('2026-09-16', 'Bob')]


def test_pdf_transport_caps_body_and_closes_response(monkeypatch):
    import requests
    import link_fetcher
    monkeypatch.setattr(link_fetcher, 'MAX_BYTES', 4)
    class Response:
        status_code = 200
        headers = {'Content-Type': 'application/pdf'}
        closed = False
        def __enter__(self):
            return self
        def __exit__(self, *args):
            self.closed = True
        def iter_content(self, chunk_size):
            yield b'123'
            yield b'456'
            raise AssertionError('must stop after the cap')
    response = Response()
    def get(url, **kwargs):
        assert kwargs['stream'] is True
        assert 0 < kwargs['timeout'] <= 1
        return response
    monkeypatch.setattr(requests, 'get', get)
    with pytest.raises(ValueError, match='too_large'):
        sc._Deadline(1).pdf_http_get('https://school.example/calendar.pdf')
    assert response.closed is True


def test_calendar_model_uses_remaining_timeout_without_provider_retries(monkeypatch):
    from types import SimpleNamespace
    received = []
    def client(**kwargs):
        received.append(kwargs)
        return SimpleNamespace(messages=SimpleNamespace(create=lambda **kwargs: 'response'))
    monkeypatch.setattr(sc.llm_client, 'make_client', client)
    monkeypatch.setattr(sc.llm_client, 'response_text', lambda value: '{}')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('XAI_TIMEOUT_SECONDS', '300')
    assert sc._Deadline(0.5).claude_call('extract') == '{}'
    assert len(received) == 1
    assert 0 < received[0]['timeout'] <= 0.5
    assert received[0]['max_retries'] == 0


def test_shared_school_closure_is_not_reinserted_for_subset_of_family(tmp_path):
    db = Database(db_path=str(tmp_path / 'shared.db'))
    uid = db.create_user('shared@example.com', 'shared', 'Parent')
    for name, school in [('Alice', 'North Academy'), ('Ann', 'North Academy'), ('Bob', 'South Academy')]:
        db.add_child(uid, name, school=school)
    sc.apply_dates(db, 'North Academy', 'North Academy',
                   [{'date': '2026-09-21', 'title': 'School closed', 'kind': 'no_school'}], source='web', user_id=uid)
    children = db.get_user_children(uid)
    first = sc.merge_stored_school_days(db, uid, {'events': []}, children, '2026-09-11')
    twice = sc.merge_stored_school_days(db, uid, first, children, '2026-09-11')
    assert len(twice['events']) == 1


def test_mps_first_days_use_each_childs_grade(tmp_path):
    children = [{'name': 'Alice', 'school': 'Keewaydin Elementary', 'current_grade': '2'},
                {'name': 'Bob', 'school': 'Keewaydin Elementary', 'current_grade': 'K'}]
    db = Database(db_path=str(tmp_path / 'grades.db'))
    uid = db.create_user('grades@example.com', 'grades', 'Parent')
    db.update_user(uid, timezone='America/Chicago')
    db.add_child(uid, 'Alice', school='Keewaydin Elementary')
    db.add_child(uid, 'Bob', school='Keewaydin Elementary')
    sc.apply_dates(
        db, 'Minneapolis Public Schools', 'Minneapolis Public Schools',
        [row for row in sc.PRESETS['mps-2026-27']['dates']
         if row.get('kind') == 'first_last_day'],
        source='web',
        feed_url=sc.PRESETS['mps-2026-27']['source_url'],
        user_id=uid)
    result = sc.merge_stored_school_days(
        db, uid, {'events': []}, children, '2026-09-01')
    first_days = [e for e in result['events']
                  if e.get('_school_calendar_kind') == 'first_last_day']
    assert {(e['date'], e['child']) for e in first_days} == {
        ('2026-09-08', 'Alice'), ('2026-09-10', 'Bob')}


@pytest.mark.parametrize('title', ['Parent-teacher conferences 4-7 pm', 'Half day - dismissal 11-12'])
def test_calendar_time_ranges_are_not_grade_restrictions(title):
    assert sc._eligible_school_kids([{'name': 'Alice', 'current_grade': '2'}], title) == ['Alice']


def test_city_name_is_not_public_district_enrollment():
    ctx = {'timezone': 'America/Chicago', 'sender_domains': {'mpls.k12.mn.us'}}
    assert sc.preset_for_school('Minnehaha Academy Minneapolis', ctx) is None
    assert sc.preset_for_school('Unknown School Minneapolis', ctx) is None
    assert sc.preset_for_school('Lake Harriet Elementary Minneapolis Public Schools', ctx) is sc.PRESETS['mps-2026-27']


def test_persisted_calendar_row_uses_its_exact_published_source(tmp_path, monkeypatch):
    import oneshot_digest as od
    from digest_sender import DigestSender
    db = Database(db_path=str(tmp_path / 'source-roundtrip.db'))
    uid = db.create_user('source-roundtrip@example.com', 'source-roundtrip', 'Parent')
    db.add_child(uid, 'Sam', school='North Academy')
    sc.apply_dates(db, 'North Academy', 'North Academy',
                   [{'date': '2026-09-21', 'title': 'School closed', 'kind': 'no_school'}],
                   source='web', feed_url='https://north.example/calendar', user_id=uid)
    letter = sc.merge_stored_school_days(
        db, uid, {'events': []}, db.get_user_children(uid), '2026-09-11')
    persisted = od.persist_one_brain_letter(db, uid, letter, 'https://dailynest.example')
    row = db.get_pending_event(persisted['events'][0]['event_id'])
    assert row['child_name'] == 'Sam'
    sender = DigestSender(gmail_client=None, database=db, user_id=uid,
                          base_url='https://dailynest.example')
    assert sender._v2_source_url(row.get('source_email_id') or '',
                                 row['source_subject'], item=row) == \
        'https://north.example/calendar'
    assert sender._v2_source_link_label(row) == 'See source'

    # The pending-event table does not retain source_url; normal recovery
    # restores it from the matching school's current calendar.
    row = dict(row, date=row['start_time'], child=row['child_name'])
    recovered = sc.merge_stored_school_days(
        db, uid, {'events': [row]}, db.get_user_children(uid), '2026-09-11')
    assert len(recovered['events']) == 1
    restored = recovered['events'][0]
    assert sender._v2_source_url(restored.get('source_email_id') or '',
                                 restored['source_subject'], item=restored) == \
        'https://north.example/calendar'
    html = sender._v2_one_brain_row(restored, 'event')
    assert '>See source</a>' in html
    assert html.index('+Calendar') < html.index('See source') < html.index('Hide')
    from bs4 import BeautifulSoup
    from datetime import datetime
    monkeypatch.setattr(sender, '_v2_now_local', lambda: datetime(2026, 9, 20))
    for variant in ('prod', 'new'):
        sender._render_variant = variant
        for rendered in (
                sender._v2_render_event_row(restored),
                sender._v2_render_schedule_changes_block([restored])):
            links = BeautifulSoup(rendered, 'html.parser').find_all(
                'a', string='See source')
            assert len(links) == 1
            assert links[0]['href'] == 'https://north.example/calendar'


def test_verified_ecfs_preset_resolves_real_prefixed_family_row(tmp_path):
    from digest_sender import DigestSender
    db = Database(db_path=str(tmp_path / 'ecfs-source.db'))
    uid = db.create_user('ecfs-source@example.com', 'ecfs-source', 'Parent')
    db.add_child(uid, 'Casey', school='Ethical Culture Fieldston School')
    db.add_child(uid, 'Morgan', school='Ethical Culture Fieldston School')
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web', user_id=uid)
    sender = DigestSender(None, 'https://dailynest.example', db, user_id=uid)
    row = {
        'title': 'Ethical Culture Fieldston School: Yom Kippur — school closed',
        'date': '2026-09-21', 'child': 'Family',
        'location': 'Ethical Culture Fieldston School',
        'source': 'school_calendar', '_school_calendar': True,
        '_school_calendar_key': 'ethical-culture-fieldston',
        '_school_calendar_children': ['Casey', 'Morgan'],
        'source_subject': 'published school calendar',
    }

    assert sender._v2_source_url('', row['source_subject'], item=row) == \
        'https://www.ecfs.org/ecfs-short-calendar/'

    wrong_audience = dict(row, _school_calendar_children=['Casey'])
    assert sender._v2_source_url('', row['source_subject'], item=wrong_audience) == ''
    wrong_title = dict(row, title='Ethical Culture Fieldston School: Soccer practice')
    assert sender._v2_source_url('', row['source_subject'], item=wrong_title) == ''


@pytest.mark.parametrize(('preset_key', 'child_school', 'expected_url'), [
    (
        'mps-2026-27',
        'Keewaydin Elementary',
        'https://resources.finalsite.net/images/v1773169079/mplsk12mnus/'
        'ge5clwh0shgydwvthwbs/SYCalendar-English-2026-27.pdf',
    ),
    (
        'cobb-harrison-high-2026-27',
        'Harrison High School',
        'https://media.cobbk12.org/media/WWWCobb/medialib/'
        '2026-27-year-at-a-glance.59da33112275.pdf',
    ),
    (
        'cobb-lost-mountain-middle-2026-27',
        'Lost Mountain Middle School',
        'https://media.cobbk12.org/media/WWWCobb/medialib/'
        '2026-27-year-at-a-glance.59da33112275.pdf',
    ),
    (
        'fwisd-waverly-park-2026-27',
        'Waverly Park',
        'https://resources.finalsite.net/images/v1789593116/fwisdorg/'
        'jucfh8l7efkl4n1nio8g/Calendar-2026-2027_Traditional-English.pdf',
    ),
    (
        'hopkins-eisenhower-2026-27',
        'Eisenhower Elementary Hopkins',
        'https://www.hopkinsschools.org/fs/resource-manager/view/'
        'b207b195-c695-41e7-869b-0cd2d6158af3',
    ),
])
def test_verified_preset_source_resolves_from_stored_row_and_renders_exact_href(
        tmp_path, preset_key, child_school, expected_url):
    from bs4 import BeautifulSoup
    from digest_sender import DigestSender

    preset = sc.PRESETS[preset_key]
    db = Database(db_path=str(tmp_path / f'{preset_key}.db'))
    uid = db.create_user(f'{preset_key}@example.com', preset_key, 'Parent')
    db.update_user(uid, timezone=preset['timezone'])
    db.add_child(uid, 'Casey', school=child_school)
    sc.apply_dates(
        db,
        preset['school_key'],
        preset['school_name'],
        list(preset['dates']),
        source='preset', user_id=uid)
    stored_calendar = db.get_school_calendar_by_key(preset['school_key'], uid)
    assert all(
        sc.published_source_url(stored_calendar, published) == expected_url
        for published in preset['dates']
    )
    published = preset['dates'][0]
    item = {
        'title': f"{preset['school_name']}: {published['title']}",
        'date': published['date'],
        'end_date': published.get('end_date'),
        'child': 'Casey',
        'location': preset['school_name'],
        'source': 'school_calendar',
        '_school_calendar': True,
        '_school_calendar_key': preset['school_key'],
        '_school_calendar_children': ['Casey'],
        'source_subject': 'published school calendar',
    }
    sender = DigestSender(None, 'https://dailynest.example', db, user_id=uid)

    assert sender._v2_source_url('', item['source_subject'], item=item) == expected_url
    rendered = sender._v2_one_brain_row(item, 'event')
    links = BeautifulSoup(rendered, 'html.parser').find_all('a', string='See source')
    assert len(links) == 1
    assert links[0]['href'] == expected_url


def test_published_closure_title_equivalence_is_strict_and_source_only():
    assert sc._published_closure_titles_match(
        'MEA, no school', 'MEA - school closed')
    assert not sc._published_closure_titles_match(
        'MEA, no school', 'MEA - delayed opening')
    assert not sc._published_closure_titles_match(
        'MEA, no school', 'Yom Kippur - school closed')
    assert not sc._published_closure_titles_match(
        'MEA, no school', 'MEA - school closed for a different campus')
    assert sc._structure_titles_match(
        'MEA, no school', 'MEA - school closed') is False


def test_mea_closure_equivalence_resolves_source_but_rejects_scope_changes(tmp_path):
    from digest_sender import DigestSender
    preset = sc.PRESETS['hopkins-eisenhower-2026-27']
    db = Database(db_path=str(tmp_path / 'mea-source.db'))
    uid = db.create_user('mea@example.com', 'mea', 'Parent')
    db.update_user(uid, timezone=preset['timezone'])
    db.add_child(uid, 'Casey', school='Eisenhower Elementary Hopkins')
    sc.apply_dates(db, preset['school_key'], preset['school_name'],
                   list(preset['dates']), source='preset', user_id=uid)
    item = {
        'title': 'MEA - school closed', 'date': '2026-10-15',
        'end_date': '2026-10-16', 'child': 'Casey',
        '_school_calendar_key': preset['school_key'],
        'source_subject': 'published school calendar',
    }
    sender = DigestSender(None, 'https://dailynest.example', db, user_id=uid)
    expected = preset['source_url']
    assert sender._v2_source_url('', item['source_subject'], item=item) == expected
    assert sender._v2_source_url('', item['source_subject'], item=dict(
        item, title='MEA - delayed opening')) == ''
    assert sender._v2_source_url('', item['source_subject'], item=dict(
        item, date='2026-10-20', end_date='2026-10-21')) == ''
    assert sender._v2_source_url('', item['source_subject'], item=dict(
        item, _school_calendar_key='other-school')) == ''
    assert sender._v2_source_url('', item['source_subject'], item=dict(
        item, child='Other')) == ''


def test_calendar_source_allows_contained_day_but_rejects_extended_range(tmp_path):
    from digest_sender import DigestSender
    db = Database(db_path=str(tmp_path / 'range-source.db'))
    uid = db.create_user('range-source@example.com', 'range-source', 'Parent')
    db.add_child(uid, 'Sam', school='North Academy')
    sender = DigestSender(None, 'https://dailynest.example', db, user_id=uid)
    span_start = sender._v2_now_local().date() + timedelta(days=60)
    span_end = span_start + timedelta(days=4)
    contained_day = span_start + timedelta(days=1)
    sc.apply_dates(db, 'North Academy', 'North Academy', [{
        'date': span_start.isoformat(), 'end_date': span_end.isoformat(),
        'title': 'Winter break, no school', 'kind': 'no_school',
    }], source='web', feed_url='https://north.example/calendar?view=family&term=fall', user_id=uid)
    row = {
        'title': 'North Academy: Winter break, school closed',
        'date': contained_day.isoformat(), 'child': 'Sam',
        'location': 'North Academy',
        'source': 'school_calendar', '_school_calendar': True,
        '_school_calendar_key': 'north-academy',
        '_school_calendar_children': ['Sam'],
        'source_subject': 'published school calendar',
        'end_time': '3:00 PM',
    }
    expected = 'https://north.example/calendar?view=family&term=fall'
    assert sender._v2_source_url('', row['source_subject'], item=row) == expected
    one_brain = sender._v2_one_brain_row(row, 'event')
    assert 'See source' in one_brain
    assert 'calendar?view=family&amp;term=fall' in one_brain
    plain = sender._generate_text_one_brain({
        'events': [row], 'action_items': [], '_one_brain_two_layer': True})
    assert 'See source: ' + expected in plain
    sender._render_variant = 'new'
    fallback = sender._v2_render_event_row(row)
    assert 'See source' in fallback
    assert 'calendar?view=family&amp;term=fall' in fallback

    extended = dict(
        row,
        date=(span_start - timedelta(days=1)).isoformat(),
        end_date=(span_end + timedelta(days=1)).isoformat(),
    )
    assert sender._v2_source_url('', row['source_subject'], item=extended) == ''


def test_raw_url_is_never_enough_and_texted_rows_have_no_source_control(tmp_path):
    from digest_sender import DigestSender
    db = Database(db_path=str(tmp_path / 'unbound-source.db'))
    uid = db.create_user('unbound-source@example.com', 'unbound-source', 'Parent')
    sender = DigestSender(None, 'https://dailynest.example', db, user_id=uid)
    unbound = {
        'title': 'School closed', 'date': '2026-09-21',
        'source': 'school_calendar', '_school_calendar': True,
        'source_subject': 'published school calendar',
        'source_url': 'https://attacker.example/not-proof',
    }
    assert sender._v2_source_url('', unbound['source_subject'], item=unbound) == ''

    texted = {
        'title': 'Bring soccer cleats', 'date': '2026-09-22',
        'source_email_id': 'sms-SM123', 'source_kind': 'text',
    }
    one_brain = sender._v2_one_brain_row(texted, 'event')
    sender._render_variant = 'new'
    fallback = sender._v2_render_event_row(texted)
    plain = sender._generate_text_one_brain({
        'events': [texted], 'action_items': [], '_one_brain_two_layer': True})
    for rendered in (one_brain, fallback, plain):
        assert 'See email' not in rendered
        assert 'See source' not in rendered


def test_same_day_title_does_not_cross_school_or_audience(tmp_path):
    from digest_sender import DigestSender
    db = Database(db_path=str(tmp_path / 'cross-school-source.db'))
    uid = db.create_user('cross-school@example.com', 'cross-school', 'Parent')
    db.add_child(uid, 'Casey', school='North Academy')
    db.add_child(uid, 'Morgan', school='South Academy')
    published = [{'date': '2026-09-21', 'title': 'School closed',
                  'kind': 'no_school'}]
    sc.apply_dates(db, 'North Academy', 'North Academy', published,
                   source='web', feed_url='https://north.example/calendar', user_id=uid)
    sc.apply_dates(db, 'South Academy', 'South Academy', published,
                   source='web', feed_url='https://south.example/calendar', user_id=uid)
    sender = DigestSender(None, 'https://dailynest.example', db, user_id=uid)
    north = {
        'title': 'North Academy: School closed', 'date': '2026-09-21',
        'child': 'Casey', 'location': 'North Academy',
        'source': 'school_calendar', '_school_calendar': True,
        '_school_calendar_key': 'north-academy',
        '_school_calendar_children': ['Casey'],
        'source_subject': 'published school calendar',
    }
    assert sender._v2_source_url('', north['source_subject'], item=north) == \
        'https://north.example/calendar'
    crossed = dict(north, location='South Academy',
                   _school_calendar_key='south-academy')
    assert sender._v2_source_url('', north['source_subject'], item=crossed) == ''


@pytest.mark.parametrize('unsafe', [
    'javascript:alert(1)',
    'https://user:password@north.example/calendar',
    'http://127.0.0.1/calendar',
    'http://[fd00::1]/calendar',
    'https://north.example/"calendar"',
])
def test_unsafe_stored_calendar_url_never_renders(tmp_path, unsafe):
    from digest_sender import DigestSender
    db = Database(db_path=str(tmp_path / 'unsafe-source.db'))
    uid = db.create_user('unsafe-source@example.com', 'unsafe-source', 'Parent')
    db.add_child(uid, 'Casey', school='North Academy')
    sc.apply_dates(db, 'North Academy', 'North Academy', [{
        'date': '2026-09-21', 'title': 'School closed', 'kind': 'no_school',
    }], source='web', feed_url=unsafe, user_id=uid)
    sender = DigestSender(None, 'https://dailynest.example', db, user_id=uid)
    row = {
        'title': 'North Academy: School closed', 'date': '2026-09-21',
        'child': 'Casey', 'location': 'North Academy',
        'source': 'school_calendar', '_school_calendar': True,
        '_school_calendar_key': 'north-academy',
        '_school_calendar_children': ['Casey'],
        'source_subject': 'published school calendar',
    }
    assert sender._v2_source_url('', row['source_subject'], item=row) == ''


def test_verified_source_url_renders_when_refresh_feed_is_blank(tmp_path):
    from bs4 import BeautifulSoup
    from digest_sender import DigestSender

    db = Database(db_path=str(tmp_path / 'independent-source.db'))
    uid = db.create_user('source-url@example.com', 'source-url', 'Parent')
    db.add_child(uid, 'Casey', school='Walnut Acres Elementary')
    sc.apply_dates(
        db, 'walnut-acres', 'Walnut Acres Elementary', [{
            'date': '2026-11-11', 'title': 'Veterans Day', 'kind': 'no_school',
        }], source='web', feed_url='', user_id=uid)
    source_url = 'https://www.mdusd.org/fs/resource-manager/view/calendar.pdf'
    db.upsert_school_calendar(
        'walnut-acres', 'Walnut Acres Elementary', source='web',
        source_url=source_url, user_id=uid)

    calendar = db.get_school_calendar_by_key('walnut-acres', uid)
    row = {
        'title': 'Walnut Acres Elementary: Veterans Day',
        'date': '2026-11-11', 'child': 'Casey',
        'location': 'Walnut Acres Elementary',
        'source': 'school_calendar', '_school_calendar': True,
        '_school_calendar_key': 'walnut-acres',
        '_school_calendar_children': ['Casey'],
        'source_subject': 'published school calendar',
    }
    assert calendar['feed_url'] == ''
    assert calendar['source_url'] == source_url
    assert sc.published_source_url(calendar, {
        'date': '2026-11-11', 'title': 'Veterans Day',
    }) == source_url
    sender = DigestSender(None, 'https://dailynest.example', db, user_id=uid)
    assert sender._v2_source_url('', row['source_subject'], item=row) == source_url
    rendered = sender._v2_one_brain_row(row, 'event')
    links = BeautifulSoup(rendered, 'html.parser').find_all(
        'a', string='See source')
    assert len(links) == 1
    assert links[0]['href'] == source_url
    wrong_date = dict(row, date='2026-11-12')
    assert sender._v2_source_url('', row['source_subject'], item=wrong_date) == ''
    wrong_school = dict(row, _school_calendar_key='other-school')
    assert sender._v2_source_url('', row['source_subject'], item=wrong_school) == ''


@pytest.mark.parametrize('unsafe', [
    'javascript:alert(1)',
    'https://user:password@example.com/calendar',
    'http://127.0.0.1/calendar',
    'https://example.com/"calendar"',
])
def test_unsafe_source_url_is_rejected_at_calendar_write(tmp_path, unsafe):
    db = Database(db_path=str(tmp_path / 'unsafe-source-url.db'))
    uid = db.create_user('unsafe@example.com', 'unsafe', 'Parent')
    db.upsert_school_calendar(
        'untrusted-school', 'Untrusted School', source='web',
        source_url=unsafe, user_id=uid)
    calendar = db.get_school_calendar_by_key('untrusted-school', uid)
    assert calendar['source_url'] == ''


def test_blank_feed_source_url_does_not_trigger_refresh(tmp_path):
    db = Database(db_path=str(tmp_path / 'refresh-source-url.db'))
    uid = db.create_user('refresh-source-url@example.com', 'refresh-source-url', 'Parent')
    db.add_child(uid, 'Casey', school='North Academy')
    sc.apply_dates(
        db, 'North Academy', 'North Academy', [{
            'date': '2026-11-11', 'title': 'School closed', 'kind': 'no_school',
        }], source='web', feed_url='', user_id=uid)
    db.upsert_school_calendar(
        'north-academy', 'North Academy',
        source='web',
        source_url='https://north.example/calendar.pdf', user_id=uid)
    calls = []

    def fake_get(url):
        calls.append(url)
        return ICS, 'text/calendar', ''

    result = sc.refresh_for_user(db, uid, http_get=fake_get,
                                as_of='2026-11-11')
    assert result == {'refreshed': 0, 'skipped': 1, 'errors': 0}
    assert calls == []


@pytest.mark.sqlite_only("checks the SQLite boot migration (PRAGMA table_info); Alembic owns the Postgres schema")
def test_source_url_migration_preserves_existing_calendar_events(tmp_path):
    import sqlite3

    db_path = tmp_path / 'legacy-calendar.db'
    conn = sqlite3.connect(db_path)
    conn.executescript('''
      CREATE TABLE school_calendars (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        school_key TEXT NOT NULL UNIQUE,
        school_name TEXT,
        feed_url TEXT,
        source TEXT,
        status TEXT,
        last_fetched_at TIMESTAMP,
        last_error TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
      );
      CREATE TABLE school_calendar_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        calendar_id INTEGER NOT NULL,
        date TEXT NOT NULL,
        end_date TEXT,
        title TEXT NOT NULL,
        kind TEXT,
        raw_uid TEXT,
        UNIQUE(calendar_id, date, title)
      );
    ''')
    conn.execute(
        "INSERT INTO school_calendars "
        "(school_key, school_name, feed_url, source, status) "
        "VALUES ('legacy-school', 'Legacy School', '', 'web', 'active')")
    conn.execute(
        "INSERT INTO school_calendar_events "
        "(calendar_id, date, title, kind) VALUES (1, '2026-11-11', 'Closure', 'no_school')")
    conn.commit()
    conn.close()

    db = Database(db_path=str(db_path))
    with db._connection() as check:
        columns = {row[1] for row in check.execute(
            'PRAGMA table_info(school_calendars)')}
        event = check.execute(
            'SELECT date, title, kind FROM school_calendar_events '
            'WHERE calendar_id = 1').fetchone()
    assert 'source_url' in columns
    assert tuple(event) == ('2026-11-11', 'Closure', 'no_school')


def test_feed_change_clears_stale_source_url(tmp_path):
    db = Database(db_path=str(tmp_path / 'source-url-invalidation.db'))
    uid = db.create_user('invalidation@example.com', 'invalidation', 'Parent')
    db.upsert_school_calendar(
        'north-academy', 'North Academy', source='web',
        feed_url='https://north.example/old.ics',
        source_url='https://north.example/old-calendar.pdf', user_id=uid)
    db.upsert_school_calendar(
        'north-academy', 'North Academy', source='web',
        feed_url='https://north.example/new.ics', user_id=uid)
    calendar = db.get_school_calendar_by_key('north-academy', uid)
    assert calendar['feed_url'] == 'https://north.example/new.ics'
    assert calendar['source_url'] == ''


def test_same_feed_preserves_source_url_and_invalid_new_url_does_not_replace_it(
        tmp_path):
    db = Database(db_path=str(tmp_path / 'source-url-preserve.db'))
    uid = db.create_user('preserve@example.com', 'g-preserve', 'Parent')
    feed = 'https://north.example/calendar.ics'
    source = 'https://north.example/calendar.pdf'
    db.upsert_school_calendar(
        'north-academy', 'North Academy', source='web', feed_url=feed,
        source_url=source, user_id=uid)
    db.upsert_school_calendar(
        'north-academy', 'North Academy', source='web', feed_url=feed,
        source_url='javascript:alert(1)', user_id=uid)
    calendar = db.get_school_calendar_by_key('north-academy', uid)
    assert calendar['feed_url'] == feed
    assert calendar['source_url'] == source
