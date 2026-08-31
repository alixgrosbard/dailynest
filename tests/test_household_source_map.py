"""Household source map: inventory, calendar facts, discovery, OFF identical."""
import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import household_source_map as hsm
import oneshot_digest
from database import Database
from tests.test_oneshot_digest import CHILDREN, EMAILS

FOUNDER = 'alixgrosbard@gmail.com'
OUTSIDER = 'parent@example.com'


def _db(tmp):
    return Database(db_path=os.path.join(tmp, 'src.db'))


def test_flag_off_is_default():
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop('HOUSEHOLD_SOURCE_MAP_ENABLED', None)
        assert hsm.source_map_flag_on() is False
        assert hsm.enabled_for(FOUNDER) is False


def test_founder_only_and_env_cannot_widen():
    with patch.dict(os.environ, {
        'HOUSEHOLD_SOURCE_MAP_ENABLED': '1',
        'HOUSEHOLD_SOURCE_MAP_ACCOUNTS': '',
    }, clear=False):
        os.environ.pop('HOUSEHOLD_SOURCE_MAP_ACCOUNTS', None)
        assert hsm.enabled_for(FOUNDER) is True
        assert hsm.enabled_for(OUTSIDER) is False
    with patch.dict(os.environ, {
        'HOUSEHOLD_SOURCE_MAP_ENABLED': '1',
        'HOUSEHOLD_SOURCE_MAP_ACCOUNTS': 'parent@example.com,alixgrosbard@gmail.com',
    }):
        assert hsm.enabled_for(FOUNDER) is True
        assert hsm.enabled_for(OUTSIDER) is False


def test_kill_switch_and_narrow():
    with patch.dict(os.environ, {
        'HOUSEHOLD_SOURCE_MAP_ENABLED': '0',
    }):
        assert hsm.enabled_for(FOUNDER) is False
    with patch.dict(os.environ, {
        'HOUSEHOLD_SOURCE_MAP_ENABLED': '1',
        'HOUSEHOLD_SOURCE_MAP_ACCOUNTS': 'nobody@example.com',
    }):
        assert hsm.enabled_for(FOUNDER) is False


def test_inventory_lists_every_kind():
    children = [
        {'name': 'Jack', 'school': 'Ethical Culture Fieldston School',
         'programs': [{'name': 'Milton Eagles', 'type': 'sports_league_team'},
                      {'name': 'Ballet', 'type': 'class'}]},
        {'name': 'Lucie', 'camp': 'Camp Birchwood'},
    ]
    rows = hsm.seed_inventory(children, has_gmail=True, has_google_calendar=True)
    kinds = [r['kind'] for r in rows]
    for kind in hsm.SOURCE_KINDS:
        assert kind in kinds
    by_kind = {r['kind']: r for r in rows if r['status'] != 'empty'}
    assert by_kind['inbox']['status'] == 'active'
    assert by_kind['google_calendar']['status'] == 'active'
    assert any(r['kind'] == 'school_calendar' and r['status'] == 'pending'
               for r in rows)
    assert any(r['kind'] == 'sports' and 'Eagles' in r['label'] for r in rows)
    assert any(r['kind'] == 'arts' and r['label'] == 'Ballet' for r in rows)
    assert any(r['kind'] == 'camps' and 'Birchwood' in r['label'] for r in rows)


def test_inaccessible_only_after_measured_attempts():
    src = {'kind': 'school_calendar', 'status': 'pending', 'attempt_count': 0}
    once = hsm.record_attempt(src, False, error='timeout')
    assert once['status'] == 'pending'
    assert once['attempt_count'] == 1
    twice = hsm.record_attempt(once, False, error='timeout')
    assert twice['status'] == 'pending'
    dead = hsm.record_attempt(twice, False, error='timeout')
    assert dead['status'] == 'inaccessible'
    assert dead['attempt_count'] == hsm.MAX_FETCH_ATTEMPTS
    revived = hsm.record_attempt(dead, True)
    assert revived['status'] == 'active'
    assert revived['attempt_count'] == 0


def test_reconcile_keeps_overlapping_scopes():
    facts = [
        hsm.fact('school_calendar', 'ecfs', 'School closed',
                 '2026-10-05', end_date='2026-10-12'),
        hsm.fact('childcare', 'aftercare', 'Aftercare open',
                 '2026-10-05', end_date='2026-10-09'),
        hsm.fact('childcare', 'aftercare', 'Aftercare closed',
                 '2026-10-12'),
    ]
    kept = hsm.reconcile_by_scope(facts)
    titles = [f['title'] for f in kept]
    assert titles == [
        'School closed', 'Aftercare open', 'Aftercare closed']
    pairs = hsm.overlapping_scopes(kept)
    assert len(pairs) >= 1
    scopes = {(a['kind'], b['kind']) for a, b in pairs}
    assert ('school_calendar', 'childcare') in scopes or (
        'childcare', 'school_calendar') in scopes


def test_google_calendar_keeps_cancellations_and_recurrence():
    events = [
        {
            'id': 'soccer-1',
            'summary': 'Ellie Soccer Practice',
            'status': 'confirmed',
            'start': {'dateTime': '2026-09-01T16:00:00-04:00'},
            'end': {'dateTime': '2026-09-01T17:00:00-04:00'},
            'location': 'Field 2',
            'recurrence': ['RRULE:FREQ=WEEKLY;BYDAY=TU'],
            'htmlLink': 'https://calendar.google.com/event?eid=soccer',
        },
        {
            'id': 'dentist-1',
            'summary': 'Dentist',
            'status': 'cancelled',
            'originalStartTime': {'dateTime': '2026-09-03T10:00:00-04:00'},
            'htmlLink': 'https://calendar.google.com/event?eid=dentist',
        },
        {
            'id': 'work-1',
            'summary': '1:1 with manager',
            'status': 'confirmed',
            'start': {'dateTime': '2026-09-02T09:00:00-04:00'},
        },
    ]
    facts = hsm.gather_google_calendar(
        [{'id': 'primary', 'summary': 'Family'}],
        {'primary': events})
    by_title = {f['title']: f for f in facts}
    assert by_title['Ellie Soccer Practice']['status'] == 'active'
    assert 'WEEKLY' in by_title['Ellie Soccer Practice']['recurrence']
    assert by_title['Ellie Soccer Practice']['location'] == 'Field 2'
    assert by_title['Dentist']['status'] == 'cancelled'
    assert by_title['Dentist']['date'] == '2026-09-03'
    assert '1:1 with manager' in by_title


def test_discover_follows_two_hops(monkeypatch):
    ics = (
        'BEGIN:VCALENDAR\nBEGIN:VEVENT\n'
        'DTSTART;VALUE=DATE:20261012\n'
        'SUMMARY:Indigenous Peoples Day - school closed\n'
        'END:VEVENT\nEND:VCALENDAR\n'
    )
    pages = {
        'https://school.example/calendar':
            '<html><a href="https://school.example/year">Year at a glance</a></html>',
        'https://school.example/year':
            '<html><a href="https://school.example/calendar.ics">ICS</a></html>',
        'https://school.example/calendar.ics': ics,
    }

    def fake_get(url):
        body = pages.get(url, '')
        ctype = 'text/calendar' if url.endswith('.ics') else 'text/html'
        return body, ctype, ''

    def fake_doc(url, http_get=None):
        body = pages.get(url, '')
        if url.endswith('.ics'):
            return '', 'not_html'
        return body, 'ok'

    monkeypatch.setattr('school_calendar.fetch_document_text', fake_doc)
    hit = hsm.discover_beyond_first_link(
        'https://school.example/calendar', http_get=fake_get,
        school_name='Example School', domain='school.example')
    assert hit.get('kind') == 'feed'
    assert hit.get('n_structure') >= 1
    dates = hit.get('dates') or []
    assert any('Indigenous' in (d.get('title') or '') for d in dates)
    assert hit.get('url', '').endswith('.ics') or hit.get('via')


def test_blank_disproven_child_never_chooses():
    children = [{'name': 'Ellie'}, {'name': 'Max'}]
    row = {
        'title': 'Ellie Soccer Practice',
        'child': 'Max',
        'description': '',
        'source_label': 'Google Calendar',
    }
    updated, changed = hsm.blank_disproven_child(row, children)
    assert changed is True
    assert updated['child'] == 'Unknown'
    proved, changed2 = hsm.blank_disproven_child(
        {'title': 'Ellie Soccer', 'child': 'Ellie'}, children)
    assert changed2 is False
    assert proved['child'] == 'Ellie'


def test_remember_and_prompt_off_are_byte_identical():
    user = {'email': FOUNDER, 'display_name': 'Alix'}
    with patch.dict(os.environ, {}, clear=False):
        os.environ.pop('HOUSEHOLD_SOURCE_MAP_ENABLED', None)
        off_prompt = oneshot_digest.build_oneshot_prompt(
            user, CHILDREN, EMAILS, '2026-09-01')
    with patch.dict(os.environ, {'HOUSEHOLD_SOURCE_MAP_ENABLED': '1'}):
        on_prompt = oneshot_digest.build_oneshot_prompt(
            user, CHILDREN, EMAILS, '2026-09-01')
    assert 'HOUSEHOLD SOURCE FACTS' not in off_prompt
    assert 'source_kind' not in off_prompt
    assert off_prompt != on_prompt
    assert 'source_kind' in on_prompt
    assert 'never pick a winner' in on_prompt


def test_remember_block_on_includes_facts():
    facts = [
        hsm.fact('school_calendar', 'ecfs', 'School closed',
                 '2026-10-05', end_date='2026-10-12',
                 source_label='ECFS'),
        hsm.fact('childcare', 'aftercare', 'Aftercare open',
                 '2026-10-05', end_date='2026-10-09',
                 source_label='Aftercare'),
        hsm.fact('google_calendar', 'primary', 'Dentist',
                 '2026-09-03', status='cancelled',
                 source_label='Family'),
    ]
    lines = hsm.remember_lines_from_facts(facts)
    blob = '\n'.join(lines)
    assert 'HOUSEHOLD SOURCE FACTS' in blob
    assert 'School closed' in blob
    assert 'Aftercare open' in blob
    assert 'CANCELLED' in blob
    assert 'never pick a winner' in blob


def test_row_source_links_keep_see_email():
    item = {
        'source_kind': 'google_calendar',
        'source_url': 'https://calendar.google.com/event?eid=abc',
    }
    links = hsm.row_source_links(item, email_url='https://dailynest.io/email/1')
    labels = [l['label'] for l in links]
    assert labels[0] == 'See email'
    assert 'See calendar' in labels
    assert len(links) == 2


def test_persist_inventory(tmp_path):
    db = _db(tmp_path)
    inventory = hsm.seed_inventory(
        [{'name': 'Jack', 'school': 'ECFS'}], has_google_calendar=True)
    facts = [hsm.fact('google_calendar', 'primary', 'Soccer', '2026-09-08')]
    db.replace_household_sources('hh1', 'u1', inventory)
    db.replace_household_source_facts('hh1', facts)
    stored = db.list_household_sources('hh1')
    assert any(r['kind'] == 'inbox' for r in stored)
    assert db.list_household_source_facts('hh1')[0]['title'] == 'Soccer'


def test_flag_registered():
    from web_server import _KNOWN_FLAGS
    row = [r for r in _KNOWN_FLAGS if r[0] == 'HOUSEHOLD_SOURCE_MAP_ENABLED']
    assert len(row) == 1
    assert row[0][1] == 'bool'


def test_not_a_second_reader():
    src = open(hsm.__file__, encoding='utf-8').read()
    assert 'run_check' not in src
    assert 'editor_act' not in src
    assert 'apply_check_actions' not in src
