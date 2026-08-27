"""ONESHOT_CLAUDE_CHECK — Claude grades the Grok letter (default OFF).

Grok writes. Claude checks. Claude may hide recoverably. Grok still
cannot hide. Every 2.0 family when the flag is on; env, if set, is the
only list (narrow rollback). Fail-open if Anthropic is missing — the
letter still sends.
"""
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import llm_client
import oneshot_digest
from tests.test_oneshot_digest import CANNED_JSON, EMAILS, _mock_client, _mock_db


FOUNDER = 'alixgrosbard@gmail.com'
FRANCES = 'francesmfontaine@gmail.com'
FRIENDLY = 'jpkafenbaum@gmail.com'
OUTSIDER = 'outsider@example.com'
PICTURE = 'Picture day — wear uniform'


def _db(email=FOUNDER):
    db = _mock_db(user={'id': 'u1', 'email': email, 'display_name': 'Alix'})
    db.add_action_item.side_effect = lambda **kw: 'a-' + kw['task'][:8]
    db.add_pending_event.side_effect = lambda **kw: 'e-' + kw['title'][:8]
    db.is_action_done.return_value = False
    db.is_action_dismissed.return_value = False
    db.is_event_dismissed.return_value = False
    db.log_quality_event = MagicMock()
    db.claim_code_test_send.return_value = True
    return db


@pytest.fixture(autouse=True)
def _clear_claude_check(monkeypatch):
    monkeypatch.delenv('ONESHOT_CLAUDE_CHECK', raising=False)
    monkeypatch.delenv('ONESHOT_CLAUDE_CHECK_ACCOUNTS', raising=False)
    monkeypatch.delenv('ONESHOT_CLAUDE_CHECK_MODEL', raising=False)


def test_flag_default_off():
    assert oneshot_digest.claude_check_enabled() is False
    assert oneshot_digest.claude_check_for(FOUNDER) is False
    assert oneshot_digest.claude_check_for(FRANCES) is False
    assert oneshot_digest.claude_check_for(FRIENDLY) is False
    assert oneshot_digest.claude_check_for(OUTSIDER) is False


def test_every_2_0_family_when_on(monkeypatch):
    monkeypatch.setenv('ONESHOT_CLAUDE_CHECK', '1')
    assert oneshot_digest.claude_check_for(FOUNDER) is True
    assert oneshot_digest.claude_check_for(FRANCES) is True
    assert oneshot_digest.claude_check_for(FRIENDLY) is True
    assert oneshot_digest.claude_check_for(OUTSIDER) is True
    assert oneshot_digest.claude_check_for('courtney.glickman@gmail.com') is True


def test_env_narrows_to_named_list(monkeypatch):
    monkeypatch.setenv('ONESHOT_CLAUDE_CHECK', '1')
    monkeypatch.setenv(
        'ONESHOT_CLAUDE_CHECK_ACCOUNTS',
        f'{OUTSIDER},{FOUNDER}')
    assert oneshot_digest.claude_check_for(OUTSIDER) is True
    assert oneshot_digest.claude_check_for(FOUNDER) is True
    monkeypatch.setenv('ONESHOT_CLAUDE_CHECK_ACCOUNTS', FOUNDER)
    assert oneshot_digest.claude_check_for(OUTSIDER) is False
    assert oneshot_digest.claude_check_for(FRANCES) is False
    assert oneshot_digest.claude_check_for(FRIENDLY) is False
    assert oneshot_digest.claude_check_for(FOUNDER) is True


def test_make_check_client_never_uses_xai_base_url(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('XAI_API_KEY', 'xai-test-key')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-test')
    captured = {}

    def _anthropic(**kwargs):
        captured.update(kwargs)
        return MagicMock()

    with patch('anthropic.Anthropic', side_effect=_anthropic):
        client = llm_client.make_check_client(timeout=9)
    assert captured['api_key'] == 'sk-ant-test'
    assert 'base_url' not in captured
    assert captured['timeout'] == 9
    assert not isinstance(client, llm_client._RemapClient)


def test_fail_open_without_anthropic_key_letter_still_sends(monkeypatch):
    monkeypatch.setenv('ONESHOT_CLAUDE_CHECK', '1')
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    db = _db()
    client = _mock_client(CANNED_JSON)
    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=EMAILS, persist=False,
        check=True, as_of='2026-08-14')
    assert 'error' not in out
    titles = [e['title'] for e in out.get('events') or []]
    assert PICTURE in titles


def _run_claude(db, monkeypatch, findings, persist=True,
                first_double_check=False, check=True):
    monkeypatch.setenv('ONESHOT_CLAUDE_CHECK', '1')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-test')
    sentinel = object()
    monkeypatch.setattr(llm_client, 'make_check_client',
                        lambda **k: sentinel)
    monkeypatch.setattr(
        oneshot_digest, 'run_check', lambda *a, **k: list(findings))
    client = _mock_client(CANNED_JSON)
    return oneshot_digest.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=EMAILS, persist=persist,
        check=check, first_double_check=first_double_check,
        as_of='2026-08-14'), sentinel


def test_claude_hide_allowed_not_grok_safe_flags(monkeypatch):
    findings = [{
        'title': PICTURE, 'reason': 'looks like an ad',
        'cls': 'marketing', 'action': 'hide', 'kind': 'event', 'idx': 0,
    }]
    db = _db()
    out, _sentinel = _run_claude(db, monkeypatch, findings, persist=True)
    assert 'error' not in out
    titles = [e['title'] for e in out.get('events') or []]
    assert PICTURE not in titles
    assert db.mark_event_hidden.called
    hidden_titles = [t for (_k, _id, t) in out.get('_hidden_by_check') or []]
    assert PICTURE in hidden_titles
    assert out.get('_check_vendor') == 'claude'


def test_last_copy_still_protected():
    parsed = {
        'events': [
            {'title': 'Book fair', 'date': '2026-08-25'},
            {'title': 'Book fair', 'date': '2026-08-25'},
        ],
        'action_items': [],
    }
    flags = [
        {'action': 'hide', 'kind': 'event', 'idx': 0, 'title': 'Book fair',
         'cls': 'marketing', 'reason': 'ad'},
        {'action': 'hide', 'kind': 'event', 'idx': 1, 'title': 'Book fair',
         'cls': 'marketing', 'reason': 'ad'},
    ]
    oneshot_digest.apply_check_actions(parsed, flags)
    assert parsed['events'][0].get('_check_hidden')
    assert not parsed['events'][1].get('_check_hidden')


def test_store_floor_still_protected_unless_store_ok():
    parsed = {
        'events': [],
        'action_items': [{
            'task': 'Reply to Erica about Friday',
            'deadline': '2026-08-21',
            'child': 'Benji',
            '_conserved': True,
        }],
    }
    oneshot_digest.apply_check_actions(parsed, [{
        'action': 'hide', 'kind': 'action', 'idx': 0,
        'title': 'Reply to Erica about Friday', 'cls': 'marketing',
    }])
    assert not parsed['action_items'][0].get('_check_hidden')

    oneshot_digest.apply_check_actions(parsed, [{
        'action': 'hide', 'kind': 'action', 'idx': 0,
        'title': 'Reply to Erica about Friday', 'cls': 'marketing',
        'store_ok': True,
    }])
    assert parsed['action_items'][0].get('_check_hidden')


def test_first_double_check_still_runs_alongside_claude_check(monkeypatch):
    monkeypatch.setenv('ONESHOT_CLAUDE_CHECK', '1')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-test')
    sentinel = object()
    seen = {'deep': False, 'check_client': None}

    def _fake_dc(db, parsed, children, today_iso, client, model, **kw):
        seen['deep'] = True
        return []

    def _fake_check(*a, **k):
        seen['check_client'] = k.get('client') or (a[3] if len(a) > 3 else None)
        return []

    monkeypatch.setattr(llm_client, 'make_check_client',
                        lambda **k: sentinel)
    monkeypatch.setattr(oneshot_digest, 'run_check',
                        lambda *a, **k: [])
    monkeypatch.setattr(oneshot_digest, 'run_first_send_double_check',
                        _fake_dc)
    db = _db()
    client = _mock_client(CANNED_JSON)
    out = oneshot_digest.run_oneshot_digest(
        db, 'u1', days=2, client=client, emails=EMAILS, persist=False,
        check=True, first_double_check=True, as_of='2026-08-14')
    assert 'error' not in out
    assert seen['deep'] is True


def test_flag_registered():
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / 'web_server.py'
    text = src.read_text()
    assert "('ONESHOT_CLAUDE_CHECK', 'bool', None)" in text
    import web_server
    names = [n for (n, _k, _c) in web_server._KNOWN_FLAGS]
    assert 'ONESHOT_CLAUDE_CHECK' in names


def test_numeric_grade_does_not_crash_the_checker():
    """Regression, 2026-08-26: `children.grade` is a NUMBER for most
    families (Jack is 1). The roster builder called a text-only method on
    it, run_check raised, and because run_check fails open the second
    reader silently checked NOTHING for every family with a numeric
    grade. Found by the dress rehearsal reading the live logs.
    """
    client = MagicMock()
    msg = MagicMock()
    msg.content = [MagicMock(text='{"flag": [{"kind": "event", "idx": 0, '
                                  '"title": "X", "cls": "duplicate", '
                                  '"reason": "twin", "keep": null}]}')]
    client.messages.create.return_value = msg

    children = [
        {'name': 'Jack', 'grade': 1, 'school': 'ECFS'},
        {'name': 'Lucie', 'grade': 'Pre-K', 'school': 'ECFS'},
        {'name': 'Nameless', 'grade': None, 'school': None},
    ]
    parsed = {'summary': '', 'events': [{'title': 'X', 'child': 'Jack',
                                         'date': '2026-08-26'}],
              'action_items': []}

    flags = oneshot_digest.run_check(
        parsed, children, '2026-08-26', client, 'model', user_id='u1',
        force_rubric=True)

    assert flags, 'the checker must actually return findings'
    prompt = client.messages.create.call_args.kwargs['messages'][0]['content']
    assert 'Jack — grade 1 — school ECFS' in prompt
    assert 'Lucie — grade Pre-K — school ECFS' in prompt
