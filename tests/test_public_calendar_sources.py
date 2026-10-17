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


def test_lookup_folds_names_to_the_right_school():
    acres = pcs.entries()['walnut-acres']
    kids = pcs.entries()['walnut-acres-childrens-center']
    assert pcs.lookup('Walnut Acres') == acres
    assert pcs.lookup('Walnut Acres Elementary School') == acres
    assert pcs.lookup("Walnut Acres Children's Center") == kids
    assert pcs.lookup('Little Acres') == kids
    assert kids['url'] != acres['url']
    assert pcs.lookup('Pace Academy Atlanta') is None
    assert pcs.lookup('P.S. 87') is None
    assert pcs.lookup('PS 87') == pcs.entries()['ps-87']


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
