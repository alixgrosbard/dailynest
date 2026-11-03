import json
import os

import public_calendar_sources as pcs
import school_calendar as sc
from database import Database

EXPECTED = {
    'ethical-culture-fieldston': (
        'https://www.ecfs.org/ecfs-short-calendar/', 'html'),
    'brownstone': (
        'https://www.brownstoneschool.org/_files/ugd/'
        'd1c2a7_10440bdaf50b48b3ae453d0a70a22e31.pdf', 'pdf'),
    'pace-academy': ('https://www.paceacademy.org/calendar', 'html'),
    'ps-87': ('https://www.ps87.info/school-calendar', 'html'),
    'greenwich-country-day-school': (
        'https://www.gcds.net/userfiles/gcdsmvc/Document/'
        'GCDSCalendar_SchoolYear26_27_Feb19.pdf', 'pdf'),
    'scarsdale': (
        'https://www.scarsdaleschools.org/page/page_calendar?calID=132235',
        'html'),
    'walnut-acres-childrens-center': (
        'https://walnutacreschildrenscenter.org/parents/important-dates',
        'html'),
    'walnut-acres': ('https://walnutacres.mdusd.org/calendar1', 'html'),
    'horace-mann': ('https://www.horacemann.org/calendar/page_148.ics', 'ics'),
    'germantown-academy': ('https://www.germantownacademy.org/calendar', 'html'),
    'heritage-preparatory': (
        'https://www.heritageprep.org/academics/academic-calendar', 'html'),
    'heritage': (
        'https://www.heritageprep.org/academics/academic-calendar', 'html'),
    'manhasset-public-schools': (
        'https://www.manhassetschools.org/district-info/calendar', 'html'),
    'hannah-senesh-community-day-school': (
        'https://cdn.sanity.io/files/41r29cki/production/'
        '8345a41bb813063ffc6e170d381390b58e901928.pdf', 'pdf'),
    'harpeth-hall': (
        'https://resources.finalsite.net/images/v1782242779/harpeth/'
        'harpeth/harpeth/dljytuld30p1mwkuheei/2026-2027SchoolCalendar.pdf',
        'pdf'),
    'hyman-fine': (
        'https://files-backend.assets.thrillshare.com/documents/asset/'
        'uploaded_file/3035/Aps/d90debde-e904-4181-97ee-b19d0fa686e2/'
        '2026-27-District-Academic-and-Events-Calendar.pdf', 'pdf'),
    'el-monte-city-school-district': (
        'https://4.files.edl.io/4ce1/05/19/26/'
        '225636-866dfb78-31e1-49ba-bc05-661cd3b3e8d5.pdf', 'pdf'),
    'holy-nativity-episcopal': ('https://www.hnes.us/calendar.cfm', 'html'),
}
FORBIDDEN = {'events', 'dates', 'user_id', 'account_id', 'school', 'name',
             'samples', 'title', 'date'}


def _all_keys(value, found):
    if isinstance(value, dict):
        for k, v in value.items():
            found.add(k)
            _all_keys(v, found)
    elif isinstance(value, list):
        for v in value:
            _all_keys(v, found)
    return found


def test_entries_are_exactly_the_nine_addresses():
    data = pcs.entries()
    assert set(data) == set(EXPECTED)
    for key, (url, parser) in EXPECTED.items():
        assert data[key] == {'url': url, 'parser': parser}


def test_entries_carry_no_account_or_event_data():
    data = pcs.entries()
    for row in data.values():
        assert set(row) == {'url', 'parser'}
    json_keys = _all_keys(json.loads(json.dumps(data)), set())
    assert not (json_keys & FORBIDDEN)
    assert 'user_id' not in json_keys


def test_ps87_is_the_school_page_not_a_district_or_handbook():
    url = pcs.entries()['ps-87']['url']
    assert url == 'https://www.ps87.info/school-calendar'
    assert 'schools.nyc.gov' not in url
    assert '7eea00_25fce2d4a1914e56b1e60aeeb50298e7.pdf' not in url


def test_a_typed_school_name_is_that_school_only():
    acres = pcs.entries()['walnut-acres']
    kids = pcs.entries()['walnut-acres-childrens-center']
    brown = pcs.entries()['brownstone']
    assert pcs.lookup('Walnut Acres') == acres
    assert pcs.lookup("Walnut Acres Children's Center") == kids
    assert pcs.lookup('The Brownstone School') == brown
    assert kids['url'] != acres['url']
    assert pcs.lookup('Pace Academy Atlanta') is None
    assert pcs.lookup('P.S. 87') is None
    assert pcs.lookup('PS 87') == pcs.entries()['ps-87']


def test_a_lookalike_name_is_not_enough():
    """Dropping Elementary used to hand one school another school's days."""
    assert pcs.lookup('Brownstone Elementary') is None
    assert pcs.lookup('Riverside Elementary') is None
    assert pcs.lookup('Little Acres') is None
    assert pcs.lookup('Walnut Acres Elementary School') is None
    assert pcs.lookup('Scarsdale High School') is None
    assert pcs.lookup('Brownstone Elementary', 'brownstone') is None
    assert pcs.lookup(
        'Riverside Elementary', 'ethical-culture-fieldston') is None
    assert pcs.lookup(
        'Riverside Elementary', sender_domains=('riverside.org',)) is None


def test_mail_from_that_schools_own_site_is_the_second_proof():
    brown = pcs.entries()['brownstone']
    kids = pcs.entries()['walnut-acres-childrens-center']
    scars = pcs.entries()['scarsdale']
    assert pcs.lookup(
        'Brownstone Elementary',
        sender_domains=('brownstoneschool.org',)) == brown
    assert pcs.lookup(
        'Brownstone Elementary',
        sender_domains=('www.brownstoneschool.org',)) == brown
    assert pcs.lookup(
        'Brownstone Elementary',
        sender_domains=('mail.brownstoneschool.org',)) == brown
    assert pcs.lookup(
        'Brownstone Elementary',
        sender_domains=('mdusd.org', 'schools.nyc.gov')) is None
    assert pcs.lookup(
        'Little Acres',
        sender_domains=('walnutacreschildrenscenter.org',)) == kids
    assert pcs.lookup(
        'Little Acres',
        sender_domains=('walnutacres.mdusd.org',)) is None
    assert pcs.lookup(
        'Scarsdale High School',
        sender_domains=('scarsdaleschools.org',)) == scars


def test_school_calendar_delegates_to_the_registry():
    assert sc.public_calendar_source('Fieldston') == pcs.lookup('Fieldston')
    assert sc.public_calendar_source('Fieldston')['url'].startswith('https://')


def _discover(tmp_path, monkeypatch=None):
    db = Database(db_path=os.path.join(str(tmp_path), 'pub.db'))
    seen = []

    def fake_get(url, *a, **k):
        seen.append(url)
        return '<html></html>', 'text/html', None

    sc.discover_school(
        db, 'Pace Academy', execute=False, http_get=fake_get, scan_pdfs=True)
    return seen


def test_discover_fetches_the_registry_url_without_a_domain(tmp_path):
    assert 'https://www.paceacademy.org/calendar' in _discover(tmp_path)


def test_discover_rejects_a_dict_that_carries_data(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, 'public_calendar_source', lambda *a, **k: {
        'url': 'https://example.com/cal', 'parser': 'html',
        'events': [{'title': 'leaked'}], 'user_id': 'other'})
    assert 'https://example.com/cal' not in _discover(tmp_path)


BROWN_PDF = (
    'https://www.brownstoneschool.org/_files/ugd/'
    'd1c2a7_10440bdaf50b48b3ae453d0a70a22e31.pdf')
KIDS_PAGE = 'https://walnutacreschildrenscenter.org/parents/important-dates'


def _seen_for(tmp_path, school, sender=None, name='look'):
    db = Database(db_path=os.path.join(str(tmp_path), name + '.db'))
    uid = None
    if sender:
        uid = db.create_user(name + '@example.com', 'g-' + name, name)
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO processed_emails "
                "(user_id, email_id, subject, sender) "
                "VALUES (?, 'msg1', 'newsletter', ?)",
                (uid, sender))
            conn.commit()
    seen = []

    def fake_get(url, *a, **k):
        seen.append(url)
        return '<html></html>', 'text/html', None

    sc.discover_school(
        db, school, user_id=uid, execute=False,
        http_get=fake_get, scan_pdfs=True)
    return seen


def test_a_lookalike_name_does_not_fetch_another_schools_calendar(tmp_path):
    brown = _seen_for(tmp_path, 'Brownstone Elementary', name='brown')
    assert not any('brownstoneschool.org' in u for u in brown)
    little = _seen_for(tmp_path, 'Little Acres', name='little')
    assert KIDS_PAGE not in little
    assert not any('walnutacreschildrenscenter.org' in u for u in little)


def test_mail_from_the_school_site_fetches_that_calendar(tmp_path):
    seen = _seen_for(
        tmp_path, 'Brownstone Elementary',
        sender='office@brownstoneschool.org', name='proved')
    assert BROWN_PDF in seen


def _lookup_on(monkeypatch):
    for key in ('SCHOOL_CALENDAR_SPINE', 'SCHOOL_CALENDAR_FLEET',
                'SCHOOL_CALENDAR_LOOKUP', 'SCHOOL_CALENDAR_ACCOUNTS',
                'SCHOOL_CALENDAR_LOOKUP_SECONDS'):
        monkeypatch.delenv(key, raising=False)


def _brown_family(tmp_path, name, sender=None):
    db = Database(db_path=os.path.join(str(tmp_path), name + '.db'))
    uid = db.create_user(name + '@example.com', 'g-' + name, name)
    db.add_child(uid, 'Sam', school='Brownstone Elementary')
    if sender:
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO processed_emails "
                "(user_id, email_id, subject, sender) "
                "VALUES (?, 'msg1', 'newsletter', ?)",
                (uid, sender))
            conn.commit()
    return db, uid


def test_ensure_does_not_use_a_guessed_listed_school(tmp_path, monkeypatch):
    """The live lookup used to pass the guess and skip the proof check."""
    _lookup_on(monkeypatch)
    db, uid = _brown_family(tmp_path, 'guess')
    seen = []

    def fake_get(url, *a, **k):
        seen.append(url)
        return '<html></html>', 'text/html', None

    summary = sc.ensure_calendars_for_user(
        db, uid, 'guess@example.com',
        [{'name': 'Sam', 'school': 'Brownstone Elementary'}],
        http_get=fake_get)
    assert summary['enabled'] is True
    assert summary['looked'] == 1
    assert not any('brownstoneschool.org' in (u or '') for u in seen)
    stored = db.list_school_calendars(uid) or []
    assert not any(
        'brownstoneschool.org' in (
            (row.get('feed_url') or '') + (row.get('source_url') or ''))
        for row in stored)


def test_ensure_fetches_when_this_inbox_has_the_school(tmp_path, monkeypatch):
    _lookup_on(monkeypatch)
    db, uid = _brown_family(
        tmp_path, 'inbox', sender='office@brownstoneschool.org')
    seen = []

    def fake_get(url, *a, **k):
        seen.append(url)
        return '<html></html>', 'text/html', None

    sc.ensure_calendars_for_user(
        db, uid, 'inbox@example.com',
        [{'name': 'Sam', 'school': 'Brownstone Elementary'}],
        http_get=fake_get)
    assert BROWN_PDF in seen


def test_worker_gets_proof_and_not_the_guess(tmp_path, monkeypatch):
    _lookup_on(monkeypatch)
    captured = []

    def capture(payload, seconds):
        captured.append(payload)
        return {'outcome': 'nothing', 'stored': False}

    monkeypatch.setattr(sc, '_run_discovery_process', capture)
    db, uid = _brown_family(tmp_path, 'worker')
    sc.ensure_calendars_for_user(
        db, uid, 'worker@example.com',
        [{'name': 'Sam', 'school': 'Brownstone Elementary'}])
    assert captured[0]['domain'] is None
    assert captured[0]['sender_domains'] == []

    captured.clear()
    proved, proved_id = _brown_family(
        tmp_path, 'worker-mail', sender='office@brownstoneschool.org')
    sc.ensure_calendars_for_user(
        proved, proved_id, 'worker-mail@example.com',
        [{'name': 'Sam', 'school': 'Brownstone Elementary'}])
    assert captured[0]['domain'] == 'brownstoneschool.org'
    assert 'brownstoneschool.org' in captured[0]['sender_domains']


def test_worker_shaped_discover_honors_passed_proof(tmp_path):
    seen = []

    def fake_get(url, *a, **k):
        seen.append(url)
        return '<html></html>', 'text/html', None

    sc.discover_school(
        None, 'Brownstone Elementary', domain='brownstoneschool.org',
        sender_domains=(), http_get=fake_get, scan_pdfs=True)
    assert not any('brownstoneschool.org' in (u or '') for u in seen)
    seen.clear()
    sc.discover_school(
        None, 'Brownstone Elementary', domain=None,
        sender_domains=('brownstoneschool.org',),
        http_get=fake_get, scan_pdfs=True)
    assert BROWN_PDF in seen


def test_older_name_map_needs_this_accounts_proof():
    """Folding Elementary off must not fetch another school's site."""
    assert pcs.guessed_host_needs_proof('Dalton Elementary', 'dalton.org') is True
    assert pcs.guessed_host_needs_proof('The Dalton School', 'dalton.org') is False
    assert pcs.guessed_host_needs_proof('Dalton', 'dalton.org') is False
    assert pcs.guessed_host_needs_proof(
        'Trinity Elementary', 'trinityschoolnyc.org') is True
    assert pcs.guessed_host_needs_proof(
        'Trinity School', 'trinityschoolnyc.org') is False
    assert pcs.guessed_host_needs_proof(
        'Keewaydin Elementary', 'mpls.k12.mn.us') is False
    assert pcs.guessed_host_needs_proof(
        'Riverside Elementary', 'ada-only.example') is False


def _family(tmp_path, name, school, sender=None):
    db = Database(db_path=os.path.join(str(tmp_path), name + '.db'))
    uid = db.create_user(name + '@example.com', 'g-' + name, name)
    db.add_child(uid, 'Sam', school=school)
    if sender:
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO processed_emails "
                "(user_id, email_id, subject, sender) "
                "VALUES (?, 'msg1', 'newsletter', ?)",
                (uid, sender))
            conn.commit()
    return db, uid


def test_ensure_does_not_fetch_a_lookalike_elementary(tmp_path, monkeypatch):
    _lookup_on(monkeypatch)

    def check(school, host):
        db, uid = _family(tmp_path, school.split()[0].lower(), school)
        seen = []

        def fake_get(url, *a, **k):
            seen.append(url)
            return '<html></html>', 'text/html', None

        sc.ensure_calendars_for_user(
            db, uid, uid + '@example.com',
            [{'name': 'Sam', 'school': school}],
            http_get=fake_get)
        assert not any(host in (u or '') for u in seen)

    check('Dalton Elementary', 'dalton.org')
    check('Trinity Elementary', 'trinityschoolnyc.org')


def test_ensure_fetches_the_school_the_parent_typed(tmp_path, monkeypatch):
    _lookup_on(monkeypatch)
    db, uid = _family(tmp_path, 'dalton', 'The Dalton School')
    seen = []

    def fake_get(url, *a, **k):
        seen.append(url)
        return '<html></html>', 'text/html', None

    sc.ensure_calendars_for_user(
        db, uid, 'dalton@example.com',
        [{'name': 'Sam', 'school': 'The Dalton School'}],
        http_get=fake_get)
    assert any('dalton.org' in (u or '') for u in seen)


def test_a_lookalike_does_not_fetch_a_listed_schools_page(tmp_path, monkeypatch):
    """Folding Elementary off a preset school must not fetch its page."""
    _lookup_on(monkeypatch)
    school = 'Ethical Culture Fieldston Elementary'
    db, uid = _family(tmp_path, 'fieldston-elem', school)
    seen = []

    def fake_get(url, *a, **k):
        seen.append(url)
        return '<html></html>', 'text/html', None

    sc.ensure_calendars_for_user(
        db, uid, 'fieldston-elem@example.com',
        [{'name': 'Sam', 'school': school}],
        http_get=fake_get)
    assert not any('ecfs.org' in (u or '') for u in seen)


def test_typing_the_school_fetches_its_page(tmp_path, monkeypatch):
    _lookup_on(monkeypatch)
    school = 'Ethical Culture Fieldston School'
    db, uid = _family(tmp_path, 'fieldston', school)
    seen = []

    def fake_get(url, *a, **k):
        seen.append(url)
        return '<html></html>', 'text/html', None

    sc.ensure_calendars_for_user(
        db, uid, 'fieldston@example.com',
        [{'name': 'Sam', 'school': school}],
        http_get=fake_get)
    assert any('ecfs.org' in (u or '') for u in seen)


def test_mail_from_the_site_lets_a_preset_lookalike_fetch(tmp_path, monkeypatch):
    _lookup_on(monkeypatch)
    school = 'Ethical Culture Fieldston Elementary'
    db, uid = _family(
        tmp_path, 'fieldston-mail', school, sender='office@ecfs.org')
    seen = []

    def fake_get(url, *a, **k):
        seen.append(url)
        return '<html></html>', 'text/html', None

    sc.ensure_calendars_for_user(
        db, uid, 'fieldston-mail@example.com',
        [{'name': 'Sam', 'school': school}],
        http_get=fake_get)
    assert any('ecfs.org' in (u or '') for u in seen)


def test_mail_from_the_site_lets_a_lookalike_name_fetch(tmp_path, monkeypatch):
    _lookup_on(monkeypatch)
    db, uid = _family(
        tmp_path, 'dalton-mail', 'Dalton Elementary',
        sender='office@dalton.org')
    seen = []

    def fake_get(url, *a, **k):
        seen.append(url)
        return '<html></html>', 'text/html', None

    sc.ensure_calendars_for_user(
        db, uid, 'dalton-mail@example.com',
        [{'name': 'Sam', 'school': 'Dalton Elementary'}],
        http_get=fake_get)
    assert any('dalton.org' in (u or '') for u in seen)


def test_plain_heritage_needs_mail_from_heritage_prep():
    """There are Heritage schools in many states. "Heritage" alone gets
    the Atlanta school's page only with mail from heritageprep.org."""
    assert pcs.lookup('Heritage') is None
    assert pcs.lookup('Heritage', sender_domains=('heritageprep.org',))[
        'url'].startswith('https://www.heritageprep.org/')
    assert pcs.lookup('Heritage Preparatory School')['parser'] == 'html'


def test_new_schools_answer_to_their_typed_names():
    for typed, key in (('Germantown Academy', 'germantown-academy'),
                       ('Manhasset Public Schools', 'manhasset-public-schools'),
                       ('Hannah Senesh Community Day School',
                        'hannah-senesh-community-day-school'),
                       ('Harpeth Hall', 'harpeth-hall'),
                       ('Hyman fine elementary school', 'hyman-fine'),
                       ('El Monte City School District',
                        'el-monte-city-school-district'),
                       ('Holy Nativity Episcopal School',
                        'holy-nativity-episcopal')):
        assert pcs.lookup(typed) == pcs.entries()[key], typed
    # A lookalike name with no mail from the school's site gets nothing.
    assert pcs.lookup('Hyman Fine Middle School') is None
