"""Same bug on a second family starts one agent, then goes quiet."""
import os
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import letter_outage_pager as pager
import oneshot_digest

_REAL_FETCH_AGENT_RUN = pager.fetch_agent_run


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    monkeypatch.delenv('CURSOR_API_KEY', raising=False)
    monkeypatch.delenv('CURSOR_OUTAGE_WEBHOOK_URL', raising=False)
    monkeypatch.delenv('CURSOR_OUTAGE_WEBHOOK_KEY', raising=False)
    monkeypatch.delenv('LETTER_OUTAGE_MAX_AGENTS', raising=False)
    monkeypatch.delenv('LETTER_OUTAGE_MAX_MINUTES', raising=False)
    monkeypatch.setattr(
        pager, 'fetch_agent_run',
        lambda *a, **k: {'missing': True, 'agent_id': (a[0] if a else '')})


def _at(hour_utc, minute=0):
    return datetime(2026, 9, 12, hour_utc, minute, tzinfo=timezone.utc)


def _et(day, hour, minute=0):
    return datetime(2026, 9, day, hour, minute, tzinfo=pager.ET).astimezone(
        timezone.utc)


def _ack(decision):
    """Model a durable founder outbox enqueue for direct pager tests."""
    assert pager.acknowledge_alert(decision) is True
    return decision


def test_signature_strips_people_and_ids():
    a = pager.error_signature(
        'Bind failed for amy@example.com id 9ecb4b42-ae08-49ae-b672-b4c223456092')
    b = pager.error_signature(
        'Bind failed for ben@other.com id 11111111-2222-3333-4444-555555555555')
    assert a == b
    assert 'amy' not in a
    assert 'example.com' not in a


def test_prompt_does_not_carry_names_or_urls():
    body = (
        "UniquenessError: Jack's field trip "
        "https://mail.google.com/mail/u/0/#inbox/abc "
        "for lucie@school.edu")
    prompt = pager._agent_prompt(
        pager.error_category(body), 3, now=_at(8),
        error_cls=pager.error_class(body))
    assert 'Jack' not in prompt
    assert 'lucie' not in prompt
    assert 'mail.google.com' not in prompt
    assert 'Category: source_bind' in prompt
    assert 'UniquenessError' in prompt


def test_same_family_retry_does_not_mail_again():
    first = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised',
        now=_at(8))
    _ack(first)
    retry = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised',
        now=_at(8, 12))
    assert first['email'] is True
    assert retry['email'] is False
    assert retry['families'] == 1


def test_first_family_emails_and_does_not_start_agent(monkeypatch):
    started = []
    monkeypatch.setattr(pager, 'start_agent', lambda *a, **k: started.append(1))
    out = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised',
        now=_at(8))
    assert out['email'] is True
    assert out['copy'] == 'action'
    assert out['paged'] is False
    assert started == []


def test_second_family_starts_agent_once(monkeypatch):
    calls = []

    def fake_start(category, families, now=None, idempotency_key=None,
                   error_cls='', agent_id=None):
        calls.append((category, families, idempotency_key))
        return {
            'url': 'https://cursor.com/agents/bc-test',
            'agent_id': agent_id or 'bc-test',
            'run_id': 'run-1',
        }

    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(pager, 'start_agent', fake_start)
    monkeypatch.setattr(
        pager, 'fetch_agent_run',
        lambda *a, **k: {
            'missing': False,
            'agent_id': a[0] if a else 'bc-test',
            'url': 'https://cursor.com/agents/' + (a[0] if a else 'bc-test'),
            'run_id': 'run-1',
            'run_status': 'RUNNING',
        })
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised',
        now=_at(8)))
    second = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised',
        now=_at(8, 5))
    assert second['email'] is True
    assert second['copy'] == 'agent'
    assert second['paged'] is True
    assert second['families'] == 2
    assert len(calls) == 1
    _ack(second)
    third = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for cam@example.com',
        'Source bind uniqueness raised',
        now=_at(8, 10))
    assert third['email'] is False
    assert third['paged'] is True
    assert len(calls) == 1


def test_no_key_still_stops_the_email_storm():
    first = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised',
        now=_at(8))
    _ack(first)
    second = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised',
        now=_at(8, 5))
    _ack(second)
    third = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for cam@example.com',
        'Source bind uniqueness raised',
        now=_at(8, 10))
    assert first['email'] is True
    assert second['email'] is True
    assert second['paged'] is False
    assert third['email'] is False


def test_different_bugs_stay_separate(monkeypatch):
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(
        pager, 'start_agent',
        lambda *a, **k: 'https://cursor.com/agents/bc-test')
    a = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised',
        now=_at(8))
    b = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Writer returned empty JSON',
        now=_at(8, 1))
    assert a['copy'] == 'action'
    assert b['copy'] == 'action'
    assert b['paged'] is False


def test_shadow_failures_do_not_page(monkeypatch):
    started = []
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(pager, 'start_agent', lambda *a, **k: started.append(1))
    pager.note_failclosed(
        'DailyNest: 2.0 shadow failed for amy@example.com',
        'Source bind uniqueness raised',
        now=_at(8))
    out = pager.note_failclosed(
        'DailyNest: 2.0 shadow failed for ben@example.com',
        'Source bind uniqueness raised',
        now=_at(8, 5))
    assert out['email'] is True
    assert started == []


def test_kill_switch_off_never_starts(monkeypatch):
    monkeypatch.setenv('LETTER_OUTAGE_PAGER_ENABLED', '0')
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    started = []
    monkeypatch.setattr(pager, 'start_agent', lambda *a, **k: started.append(1) or 'x')
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised',
        now=_at(8)))
    out = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised',
        now=_at(8, 5))
    assert started == []
    assert out['paged'] is False


def test_cursor_api_payload(monkeypatch):
    seen = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        seen['url'] = url
        seen['headers'] = headers
        seen['json'] = json
        seen['timeout'] = timeout
        resp = MagicMock()
        resp.content = b'{}'
        resp.json.return_value = {
            'agent': {
                'id': 'bc-1',
                'url': 'https://cursor.com/agents/bc-1',
            },
            'run': {'id': 'run-1', 'status': 'CREATING'},
        }
        resp.raise_for_status.return_value = None
        return resp

    monkeypatch.setenv('CURSOR_API_KEY', 'secret-key')
    monkeypatch.setattr(pager.requests, 'post', fake_post)
    got = pager.start_agent('source_bind', 4, now=_at(8),
                            idempotency_key='dn-letter-outage-test',
                            agent_id='bc-aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa')
    assert got['url'] == 'https://cursor.com/agents/bc-1'
    assert got['agent_id'] == 'bc-1'
    assert got['run_id'] == 'run-1'
    assert seen['url'] == pager.CURSOR_AGENTS_URL
    assert seen['headers']['Authorization'] == 'Bearer secret-key'
    assert seen['headers']['Idempotency-Key'] == 'dn-letter-outage-test'
    assert seen['timeout'] == 8
    prompt = seen['json']['prompt']['text']
    assert '4 families' in prompt
    assert 'Category: source_bind' in prompt
    assert 'amy@' not in prompt
    assert 'Error signature' not in prompt
    assert seen['json']['autoCreatePR'] is True
    assert seen['json']['repos'][0]['startingRef'] == 'main'
    assert seen['json']['agentId'] == 'bc-aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'


def test_minutes_until_7am_wave():
    # 8:00 UTC Saturday = 4:00am ET. Next heavy hour is 11:00 UTC.
    assert pager.minutes_until_next_heavy(_at(8)) == 180
    assert pager.minutes_until_next_heavy(_at(11, 15)) == 0


def test_maybe_alert_pages_then_goes_quiet(monkeypatch):
    sent = []
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(
        pager, 'start_agent',
        lambda *a, **k: 'https://cursor.com/agents/bc-test')
    monkeypatch.setattr(
        'notifications.send_alert_email',
        lambda *a, **k: (sent.append(a) or {'status': 'submitted', 'durable': True}))
    assert oneshot_digest.maybe_alert_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised') is True
    assert oneshot_digest.maybe_alert_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised') is True
    assert oneshot_digest.maybe_alert_failclosed(
        'DailyNest: 2.0 digest failed closed for cam@example.com',
        'Source bind uniqueness raised') is False
    assert len(sent) == 2
    assert sent[0][0].startswith('Action needed:')
    assert sent[1][0] == "An agent started looking at this morning's letters"
    assert 'https://cursor.com/agents/bc-test' in sent[1][1]


def test_lost_response_does_not_launch_again(monkeypatch):
    calls = []

    def fake_start(*a, **k):
        calls.append(1)
        return None

    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(pager, 'start_agent', fake_start)
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised',
        now=_at(8)))
    second = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised',
        now=_at(8, 5))
    _ack(second)
    still_grace = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for cam@example.com',
        'Source bind uniqueness raised',
        now=_at(8, 6))
    after_grace = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for dan@example.com',
        'Source bind uniqueness raised',
        now=_at(8, 10))
    _ack(after_grace)
    quiet = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for eve@example.com',
        'Source bind uniqueness raised',
        now=_at(8, 12))
    assert second['email'] is True
    assert second['paged'] is False
    assert still_grace['email'] is False
    assert after_grace['email'] is True
    assert after_grace['copy'] == 'stuck'
    assert after_grace['status'] == 'uncertain'
    assert quiet['email'] is False
    assert len(calls) == 1


def test_daily_cap_blocks_a_third_category_after_first_finishes(monkeypatch):
    calls = []

    def fake_start(*a, **k):
        calls.append(1)
        return 'https://cursor.com/agents/bc-test'

    def finished(*a, **k):
        aid = a[0] if a else 'bc-test'
        return {
            'missing': False,
            'agent_id': aid,
            'url': 'https://cursor.com/agents/' + str(aid),
            'run_id': 'run-1',
            'run_status': 'FINISHED',
        }

    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setenv('LETTER_OUTAGE_MAX_AGENTS', '2')
    monkeypatch.setattr(pager, 'start_agent', fake_start)
    monkeypatch.setattr(pager, 'fetch_agent_run', finished)
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for a@example.com',
        'Source bind uniqueness raised', now=_at(8))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for b@example.com',
        'Source bind uniqueness raised', now=_at(8, 1))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for extra@example.com',
        'Source bind uniqueness raised', now=_at(8, 2))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for c@example.com',
        'Writer returned empty JSON', now=_at(8, 3))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for d@example.com',
        'Writer returned empty JSON', now=_at(8, 4))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for e@example.com',
        'Totally other failure', now=_at(8, 5))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for f@example.com',
        'Totally other failure', now=_at(8, 6))
    assert len(calls) == 2


def test_coparents_in_one_household_do_not_launch(monkeypatch):
    started = []
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(pager, 'start_agent', lambda *a, **k: started.append(1))
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised',
        now=_at(8), household_id='hh-1'))
    out = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for dad@example.com',
        'Source bind uniqueness raised',
        now=_at(8, 5), household_id='hh-1')
    assert out['families'] == 1
    assert out['email'] is False
    assert started == []


def test_variable_details_still_one_source_bind_incident():
    assert pager.error_category(
        'Source bind uniqueness raised on row 12') == 'source_bind'
    assert pager.error_category(
        'Source bind uniqueness raised on row 99') == 'source_bind'


def test_flag_is_registered():
    import web_server
    assert ('LETTER_OUTAGE_PAGER_ENABLED', 'killsw', None) in web_server._KNOWN_FLAGS


def test_readiness_needs_an_api_key_to_be_operational(monkeypatch):
    assert pager.readiness()['operational'] is False
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    ready = pager.readiness()
    assert ready['operational'] is True
    assert ready['can_status_and_stop'] is True
    assert 'cancel' in ready['stop']
    assert ready['probed'] is False


def test_probe_is_a_list_get_and_never_launches(monkeypatch):
    seen = {}

    def fake_get(url, headers=None, params=None, timeout=None):
        seen['url'] = url
        seen['params'] = params
        seen['method'] = 'GET'
        resp = MagicMock()
        resp.status_code = 200
        resp.content = b'{"items":[]}'
        resp.json.return_value = {'items': []}
        resp.raise_for_status.return_value = None
        return resp

    posted = []
    monkeypatch.setenv('CURSOR_API_KEY', 'secret-key')
    monkeypatch.setattr(pager.requests, 'get', fake_get)
    monkeypatch.setattr(
        pager.requests, 'post', lambda *a, **k: posted.append(1))
    ready = pager.readiness(probe=True)
    assert ready['probed'] is True
    assert ready['api_reachable'] is True
    assert ready['operational'] is True
    assert seen['url'] == pager.CURSOR_AGENTS_URL
    assert seen['params'] == {'limit': 1}
    assert posted == []


def test_probe_without_a_key_is_not_operational():
    assert pager.probe_cursor_api() == {'ok': False, 'reason': 'no_api_key'}
    assert pager.readiness(probe=True)['operational'] is False


def test_running_helper_stays_quiet(monkeypatch):
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(
        pager, 'start_agent',
        lambda *a, **k: {
            'url': 'https://cursor.com/agents/bc-live',
            'agent_id': 'bc-live',
            'run_id': 'run-1',
        })
    monkeypatch.setattr(
        pager, 'fetch_agent_run',
        lambda *a, **k: {
            'missing': False,
            'agent_id': 'bc-live',
            'url': 'https://cursor.com/agents/bc-live',
            'run_id': 'run-1',
            'run_status': 'RUNNING',
        })
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised', now=_at(8)))
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised', now=_at(8, 5)))
    third = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for cam@example.com',
        'Source bind uniqueness raised', now=_at(8, 10))
    assert third['email'] is False
    assert third['status'] == 'running'


def test_finished_helper_escalates_if_letters_still_fail(monkeypatch):
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(
        pager, 'start_agent',
        lambda *a, **k: {
            'url': 'https://cursor.com/agents/bc-done',
            'agent_id': 'bc-done',
            'run_id': 'run-1',
        })
    monkeypatch.setattr(
        pager, 'fetch_agent_run',
        lambda *a, **k: {
            'missing': False,
            'agent_id': 'bc-done',
            'url': 'https://cursor.com/agents/bc-done',
            'run_id': 'run-1',
            'run_status': 'FINISHED',
        })
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised', now=_at(8)))
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised', now=_at(8, 5)))
    again = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for cam@example.com',
        'Source bind uniqueness raised', now=_at(8, 20))
    _ack(again)
    quiet = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for dan@example.com',
        'Source bind uniqueness raised', now=_at(8, 21))
    assert again['email'] is True
    assert again['copy'] == 'stuck'
    assert again['status'] == 'finished'
    assert quiet['email'] is False


def test_stalled_run_is_cancelled_once(monkeypatch):
    cancelled = []
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setenv('LETTER_OUTAGE_MAX_MINUTES', '15')
    monkeypatch.setattr(
        pager, 'start_agent',
        lambda *a, **k: {
            'url': 'https://cursor.com/agents/bc-slow',
            'agent_id': 'bc-slow',
            'run_id': 'run-1',
        })
    monkeypatch.setattr(
        pager, 'fetch_agent_run',
        lambda *a, **k: {
            'missing': False,
            'agent_id': 'bc-slow',
            'url': 'https://cursor.com/agents/bc-slow',
            'run_id': 'run-1',
            'run_status': 'RUNNING',
        })
    monkeypatch.setattr(
        pager, 'cancel_run',
        lambda *a, **k: cancelled.append(a) or True)
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised', now=_at(8)))
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised', now=_at(8, 5)))
    later = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for cam@example.com',
        'Source bind uniqueness raised', now=_at(8, 25))
    assert later['email'] is True
    assert later['copy'] == 'stuck'
    assert later['status'] == 'stalled'
    assert len(cancelled) == 1


def test_overlapping_incident_does_not_start_a_second_agent(monkeypatch):
    calls = []
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(
        pager, 'start_agent',
        lambda *a, **k: calls.append(1) or {
            'url': 'https://cursor.com/agents/bc-live',
            'agent_id': 'bc-live',
            'run_id': 'run-1',
        })
    monkeypatch.setattr(
        pager, 'fetch_agent_run',
        lambda *a, **k: {
            'missing': False,
            'agent_id': 'bc-live',
            'url': 'https://cursor.com/agents/bc-live',
            'run_id': 'run-1',
            'run_status': 'RUNNING',
        })
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised', now=_at(8))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised', now=_at(8, 1))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for cam@example.com',
        'Writer returned empty JSON', now=_at(8, 2))
    other = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for dan@example.com',
        'Writer returned empty JSON', now=_at(8, 3))
    assert len(calls) == 1
    assert other['paged'] is False


def test_lost_create_attaches_when_status_finds_the_agent(monkeypatch):
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(pager, 'start_agent', lambda *a, **k: None)
    monkeypatch.setattr(
        pager, 'fetch_agent_run',
        lambda *a, **k: {
            'missing': False,
            'agent_id': a[0] if a else 'bc-found',
            'url': 'https://cursor.com/agents/' + (a[0] if a else 'bc-found'),
            'run_id': 'run-9',
            'run_status': 'RUNNING',
        })
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised', now=_at(8)))
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised', now=_at(8, 5)))
    third = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for cam@example.com',
        'Source bind uniqueness raised', now=_at(8, 10))
    assert third['email'] is False
    assert third['status'] == 'running'
    expected = pager.client_agent_id('2026-09-12', 'source_bind')
    assert third['agent_url'] == f'https://cursor.com/agents/{expected}'


def test_cancel_payload(monkeypatch):
    seen = {}

    def fake_post(url, headers=None, json=None, timeout=None):
        seen['url'] = url
        seen['headers'] = headers
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status.return_value = None
        return resp

    monkeypatch.setenv('CURSOR_API_KEY', 'secret-key')
    monkeypatch.setattr(pager.requests, 'post', fake_post)
    assert pager.cancel_run('bc-1', 'run-1') is True
    assert seen['url'] == (
        'https://api.cursor.com/v1/agents/bc-1/runs/run-1/cancel')
    assert seen['headers']['Authorization'] == 'Bearer secret-key'


def test_status_payload(monkeypatch):
    seen = []

    def fake_get(url, headers=None, params=None, timeout=None):
        seen.append(url)
        resp = MagicMock()
        resp.status_code = 200
        resp.content = b'{}'
        if url.endswith('/bc-1'):
            resp.json.return_value = {
                'id': 'bc-1',
                'url': 'https://cursor.com/agents/bc-1',
                'latestRunId': 'run-1',
            }
        else:
            resp.json.return_value = {
                'id': 'run-1',
                'status': 'RUNNING',
            }
        resp.raise_for_status.return_value = None
        return resp

    monkeypatch.setenv('CURSOR_API_KEY', 'secret-key')
    monkeypatch.setattr(pager, 'fetch_agent_run', _REAL_FETCH_AGENT_RUN)
    monkeypatch.setattr(pager.requests, 'get', fake_get)
    got = pager.fetch_agent_run('bc-1')
    assert got['run_status'] == 'RUNNING'
    assert got['run_id'] == 'run-1'
    assert seen == [
        'https://api.cursor.com/v1/agents/bc-1',
        'https://api.cursor.com/v1/agents/bc-1/runs/run-1',
    ]


def test_stuck_email_does_not_say_the_letters_are_fixed():
    subject, body = oneshot_digest._helper_stuck_failclosed_email(
        {'families': 3, 'status': 'uncertain'}, 'raw error')
    assert subject == "Action needed: this morning's letters are still failing"
    assert 'never got a link' in body
    assert 'Jack' not in body
    assert 'raw error' not in body


def test_name_matcher_is_gone():
    assert not hasattr(pager, 'find_named_outage_agent')


def test_watchdog_sweep_calls_letter_outage_sweep():
    import inspect
    from web_server import run_watchdog_sweep
    src = inspect.getsource(run_watchdog_sweep)
    assert 'sweep_active_incidents' in src


def test_sweep_stops_helper_without_another_failed_letter(monkeypatch):
    cancelled = []
    emails = []
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setenv('LETTER_OUTAGE_MAX_MINUTES', '15')
    monkeypatch.setattr(
        pager, 'start_agent',
        lambda *a, **k: {
            'url': 'https://cursor.com/agents/bc-live',
            'agent_id': 'bc-live',
            'run_id': 'run-1',
        })
    monkeypatch.setattr(
        pager, 'fetch_agent_run',
        lambda *a, **k: {
            'missing': False,
            'agent_id': a[0],
            'url': 'https://cursor.com/agents/' + a[0],
            'run_id': 'run-1',
            'run_status': 'RUNNING',
        })
    monkeypatch.setattr(
        pager, 'cancel_run',
        lambda *a, **k: cancelled.append(a) or True)
    monkeypatch.setattr(
        pager, '_notify_stuck', lambda d: emails.append(d) or pager.acknowledge_alert(d) or True)
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised', now=_at(8)))
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised', now=_at(8, 1)))
    out = pager.sweep_active_incidents(now=_at(8, 20))
    assert cancelled == [('bc-live', 'run-1')]
    assert out['cancelled'] == 1
    assert out['emails'] == 1
    assert emails[0]['copy'] == 'stuck'
    assert emails[0]['status'] == 'stalled'


def test_sweep_finished_helper_does_not_email_when_letters_stopped(monkeypatch):
    emails = []
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(
        pager, 'start_agent',
        lambda *a, **k: {
            'url': 'https://cursor.com/agents/bc-done',
            'agent_id': 'bc-done',
            'run_id': 'run-1',
        })
    monkeypatch.setattr(
        pager, 'fetch_agent_run',
        lambda *a, **k: {
            'missing': False,
            'agent_id': a[0],
            'url': 'https://cursor.com/agents/' + a[0],
            'run_id': 'run-1',
            'run_status': 'FINISHED',
        })
    monkeypatch.setattr(
        pager, '_notify_stuck', lambda d: emails.append(d) or pager.acknowledge_alert(d) or True)
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised', now=_at(8)))
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised', now=_at(8, 1)))
    out = pager.sweep_active_incidents(now=_at(8, 10))
    assert emails == []
    assert out['emails'] == 0


def test_sweep_uncertain_after_grace_emails_stuck(monkeypatch):
    emails = []
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(pager, 'start_agent', lambda *a, **k: None)
    monkeypatch.setattr(
        pager, '_notify_stuck', lambda d: emails.append(d) or pager.acknowledge_alert(d) or True)
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised', now=_at(8)))
    _ack(pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised', now=_at(8, 1)))
    out = pager.sweep_active_incidents(now=_at(8, 5))
    assert out['emails'] == 1
    assert emails[0]['copy'] == 'stuck'
    assert emails[0]['status'] == 'uncertain'


def test_uncertain_status_blocks_other_category(monkeypatch):
    calls = []
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(
        pager, 'start_agent',
        lambda *a, **k: calls.append(1) or None)
    monkeypatch.setattr(pager, 'fetch_agent_run', lambda *a, **k: None)
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised', now=_at(8))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised', now=_at(8, 1))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for cam@example.com',
        'Writer returned empty JSON', now=_at(8, 5))
    other = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for dan@example.com',
        'Writer returned empty JSON', now=_at(8, 6))
    assert len(calls) == 1
    assert other['paged'] is False


def test_confirmed_missing_lets_other_category_start(monkeypatch):
    calls = []
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')

    def fake_start(category, *a, **k):
        calls.append(category)
        if category == 'source_bind':
            return None
        return {
            'url': 'https://cursor.com/agents/bc-2',
            'agent_id': 'bc-2',
            'run_id': 'r2',
        }

    monkeypatch.setattr(pager, 'start_agent', fake_start)
    monkeypatch.setattr(pager, '_notify_stuck', lambda d: pager.acknowledge_alert(d) or True)
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised', now=_at(8))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised', now=_at(8, 1))
    pager.sweep_active_incidents(now=_at(8, 5))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for cam@example.com',
        'Writer returned empty JSON', now=_at(8, 6))
    other = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for dan@example.com',
        'Writer returned empty JSON', now=_at(8, 7))
    assert calls == ['source_bind', 'schema']
    assert other['paged'] is True


def test_wrong_agent_id_is_not_attached(monkeypatch):
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(pager, 'start_agent', lambda *a, **k: None)
    monkeypatch.setattr(
        pager, 'fetch_agent_run',
        lambda *a, **k: {
            'missing': False,
            'agent_id': 'bc-someone-else',
            'url': 'https://cursor.com/agents/bc-someone-else',
            'run_id': 'run-9',
            'run_status': 'RUNNING',
        })
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised', now=_at(8))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised', now=_at(8, 1))
    third = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for cam@example.com',
        'Source bind uniqueness raised', now=_at(8, 10))
    assert third['status'] != 'running'
    assert 'bc-someone-else' not in (third.get('agent_url') or '')
    other = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for dan@example.com',
        'Writer returned empty JSON', now=_at(8, 11))
    blocked = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for eve@example.com',
        'Writer returned empty JSON', now=_at(8, 12))
    assert other['paged'] is False
    assert blocked['paged'] is False


def test_failed_cancel_still_blocks_other_category(monkeypatch):
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setenv('LETTER_OUTAGE_MAX_MINUTES', '15')
    monkeypatch.setattr(
        pager, 'start_agent',
        lambda *a, **k: {
            'url': 'https://cursor.com/agents/bc-live',
            'agent_id': 'bc-live',
            'run_id': 'run-1',
        })
    monkeypatch.setattr(
        pager, 'fetch_agent_run',
        lambda *a, **k: {
            'missing': False,
            'agent_id': a[0],
            'url': 'https://cursor.com/agents/' + a[0],
            'run_id': 'run-1',
            'run_status': 'RUNNING',
        })
    monkeypatch.setattr(pager, 'cancel_run', lambda *a, **k: False)
    monkeypatch.setattr(pager, '_notify_stuck', lambda d: pager.acknowledge_alert(d) or True)
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised', now=_at(8))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised', now=_at(8, 1))
    pager.sweep_active_incidents(now=_at(8, 20))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for cam@example.com',
        'Writer returned empty JSON', now=_at(8, 21))
    other = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for dan@example.com',
        'Writer returned empty JSON', now=_at(8, 22))
    assert other['paged'] is False


def _running_launch(monkeypatch):
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(
        pager, 'start_agent',
        lambda *a, **k: {
            'url': 'https://cursor.com/agents/bc-live',
            'agent_id': 'bc-live',
            'run_id': 'run-1',
        })
    monkeypatch.setattr(
        pager, 'fetch_agent_run',
        lambda *a, **k: {
            'missing': False,
            'agent_id': a[0],
            'url': 'https://cursor.com/agents/' + a[0],
            'run_id': 'run-1',
            'run_status': 'RUNNING',
        })


def test_late_night_helper_is_watched_after_midnight(monkeypatch):
    cancelled = []
    _running_launch(monkeypatch)
    monkeypatch.setattr(
        pager, 'cancel_run',
        lambda *a, **k: cancelled.append(a) or True)
    monkeypatch.setattr(pager, '_notify_stuck', lambda d: pager.acknowledge_alert(d) or True)
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised', now=_et(12, 23, 50))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised',
        now=_et(12, 23, 51))
    nxt = _et(13, 0, 10)
    out = pager.sweep_active_incidents(now=nxt)
    assert out['checked'] == 1
    assert cancelled == []
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for cam@example.com',
        'Writer returned empty JSON', now=_et(13, 0, 11))
    other = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for dan@example.com',
        'Writer returned empty JSON', now=_et(13, 0, 12))
    assert other['paged'] is False
    later = pager.sweep_active_incidents(
        now=_et(12, 23, 51) + timedelta(minutes=50))
    assert later['cancelled'] == 1
    assert cancelled == [('bc-live', 'run-1')]


def test_kill_switch_off_still_cancels_a_running_helper(monkeypatch):
    cancelled = []
    started = []

    def fake_start(*a, **k):
        started.append(1)
        return {
            'url': 'https://cursor.com/agents/bc-live',
            'agent_id': 'bc-live',
            'run_id': 'run-1',
        }

    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setenv('LETTER_OUTAGE_MAX_MINUTES', '15')
    monkeypatch.setattr(pager, 'start_agent', fake_start)
    monkeypatch.setattr(
        pager, 'fetch_agent_run',
        lambda *a, **k: {
            'missing': False,
            'agent_id': a[0],
            'url': 'https://cursor.com/agents/' + a[0],
            'run_id': 'run-1',
            'run_status': 'RUNNING',
        })
    monkeypatch.setattr(
        pager, 'cancel_run',
        lambda *a, **k: cancelled.append(a) or True)
    monkeypatch.setattr(pager, '_notify_stuck', lambda d: pager.acknowledge_alert(d) or True)
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised', now=_at(8))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised', now=_at(8, 1))
    assert started == [1]
    monkeypatch.setenv('LETTER_OUTAGE_PAGER_ENABLED', '0')
    out = pager.sweep_active_incidents(now=_at(8, 20))
    assert out.get('skipped') != 'off'
    assert cancelled == [('bc-live', 'run-1')]
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for cam@example.com',
        'Writer returned empty JSON', now=_at(8, 21))
    blocked = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for dan@example.com',
        'Writer returned empty JSON', now=_at(8, 22))
    assert started == [1]
    assert blocked['paged'] is False
