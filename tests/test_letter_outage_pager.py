"""Same bug on a second family starts one agent, then goes quiet."""
import os
import sys
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import letter_outage_pager as pager
import oneshot_digest


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    monkeypatch.delenv('CURSOR_API_KEY', raising=False)
    monkeypatch.delenv('CURSOR_OUTAGE_WEBHOOK_URL', raising=False)
    monkeypatch.delenv('CURSOR_OUTAGE_WEBHOOK_KEY', raising=False)
    monkeypatch.delenv('LETTER_OUTAGE_MAX_AGENTS', raising=False)


def _at(hour_utc, minute=0):
    return datetime(2026, 9, 12, hour_utc, minute, tzinfo=timezone.utc)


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
                   error_cls=''):
        calls.append((category, families, idempotency_key))
        return 'https://cursor.com/agents/bc-test'

    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(pager, 'start_agent', fake_start)
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised',
        now=_at(8))
    second = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised',
        now=_at(8, 5))
    assert second['email'] is True
    assert second['copy'] == 'agent'
    assert second['paged'] is True
    assert second['families'] == 2
    assert len(calls) == 1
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
    second = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised',
        now=_at(8, 5))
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
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised',
        now=_at(8))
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
            }
        }
        resp.raise_for_status.return_value = None
        return resp

    monkeypatch.setenv('CURSOR_API_KEY', 'secret-key')
    monkeypatch.setattr(pager.requests, 'post', fake_post)
    url = pager.start_agent('source_bind', 4, now=_at(8),
                            idempotency_key='dn-letter-outage-test')
    assert url == 'https://cursor.com/agents/bc-1'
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
        lambda *a, **k: sent.append(a))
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
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised',
        now=_at(8))
    second = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for ben@example.com',
        'Source bind uniqueness raised',
        now=_at(8, 5))
    third = pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for cam@example.com',
        'Source bind uniqueness raised',
        now=_at(8, 10))
    assert second['email'] is True
    assert second['paged'] is False
    assert third['email'] is False
    assert len(calls) == 1


def test_daily_cap_blocks_a_third_category(monkeypatch):
    calls = []

    def fake_start(*a, **k):
        calls.append(1)
        return 'https://cursor.com/agents/bc-test'

    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setenv('LETTER_OUTAGE_MAX_AGENTS', '2')
    monkeypatch.setattr(pager, 'start_agent', fake_start)
    bugs = [
        ('Source bind uniqueness raised', 'a', 'b'),
        ('Writer returned empty JSON', 'c', 'd'),
        ('Totally other failure', 'e', 'f'),
    ]
    for body, one, two in bugs:
        pager.note_failclosed(
            f'DailyNest: 2.0 digest failed closed for {one}@example.com',
            body, now=_at(8))
        pager.note_failclosed(
            f'DailyNest: 2.0 digest failed closed for {two}@example.com',
            body, now=_at(8, 1))
    assert len(calls) == 2


def test_coparents_in_one_household_do_not_launch(monkeypatch):
    started = []
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(pager, 'start_agent', lambda *a, **k: started.append(1))
    pager.note_failclosed(
        'DailyNest: 2.0 digest failed closed for amy@example.com',
        'Source bind uniqueness raised',
        now=_at(8), household_id='hh-1')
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
