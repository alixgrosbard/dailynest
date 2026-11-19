"""Maintain mode (founder, 2026-11-18): one switch pauses the internal lanes
that spend the live AI key and send nothing to families.

Every test sets or clears the env var itself, so none depends on a
suite-wide default.
"""
import os
import sys
from datetime import datetime
from unittest.mock import MagicMock

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import maintain_mode  # noqa: E402
import letter_ledger_engine as e  # noqa: E402

QUIET = datetime(2026, 9, 3, 2, 30)


# ---------------------------------------------------------------- the switch

def test_paused_when_unset(monkeypatch):
    monkeypatch.delenv('TEST_LANES_PAUSED', raising=False)
    assert maintain_mode.test_lanes_paused() is True


@pytest.mark.parametrize('value', ['0', 'false', 'FALSE', 'No', 'off',
                                   'OFF', ' off ', ' 0 '])
def test_lanes_run_again_for_off_values(monkeypatch, value):
    monkeypatch.setenv('TEST_LANES_PAUSED', value)
    assert maintain_mode.test_lanes_paused() is False


@pytest.mark.parametrize('value', ['1', 'true', 'yes', 'on', '', 'garbage'])
def test_paused_for_anything_else(monkeypatch, value):
    monkeypatch.setenv('TEST_LANES_PAUSED', value)
    assert maintain_mode.test_lanes_paused() is True


# ------------------------------------------------- the nightly ledger shadow

class _FakeDB:
    def get_user_by_email(self, email):
        return {'id': 'u1', 'email': email}


@pytest.fixture
def shadow_on(monkeypatch, tmp_path):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    monkeypatch.setenv('LETTER_LEDGER_SHADOW_ENABLED', '1')
    monkeypatch.setenv('LETTER_LEDGER_SHADOW_ACCOUNTS', 'fam@example.com')
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path / 'ledger'))
    monkeypatch.setattr(e, 'shadow_scope', lambda: frozenset({'fam@example.com'}))


def test_tick_skips_when_paused_and_calls_nothing(monkeypatch, shadow_on):
    monkeypatch.setenv('TEST_LANES_PAUSED', '1')
    calls = []
    monkeypatch.setattr(e, 'spawn_shadow_day',
                        lambda *a, **k: calls.append(('spawn', a)))
    monkeypatch.setattr(e, 'build_shadow_for',
                        lambda *a, **k: calls.append(('build', a)),
                        raising=False)
    import digest_qa

    def _no_clock(*a, **k):
        calls.append(('clock', a))
        return True, ''
    monkeypatch.setattr(digest_qa, 'quiet_window_state', _no_clock)
    out = e.daily_tick(_FakeDB(), now_utc=QUIET)
    assert out['skipped'] == 'test lanes paused (maintain mode)'
    assert out['ran'] == []
    assert calls == []


def test_tick_unset_is_also_paused(monkeypatch, shadow_on):
    monkeypatch.delenv('TEST_LANES_PAUSED', raising=False)
    spawned = []
    monkeypatch.setattr(e, 'spawn_shadow_day',
                        lambda *a, **k: spawned.append(a))
    out = e.daily_tick(_FakeDB(), now_utc=QUIET)
    assert 'maintain mode' in out['skipped']
    assert spawned == []


def test_tick_runs_as_before_when_not_paused(monkeypatch, shadow_on):
    monkeypatch.setenv('TEST_LANES_PAUSED', '0')
    spawned = []

    def fake(user_id, email, day=None, force=False):
        if not force and not e.claim_day(email, day):
            return None
        spawned.append((email, day))
        return 'thread'
    monkeypatch.setattr(e, 'spawn_shadow_day', fake)
    out = e.daily_tick(_FakeDB(), now_utc=QUIET)
    assert out['ran'] == ['fam@example.com']
    assert spawned == [('fam@example.com', '2026-09-03')]


# ----------------------------------------------------- the QA spot-check route

@pytest.fixture
def qa_route(client, monkeypatch):
    """Drive /admin/qa/spot-check?sync=1 with run_digest_qa captured."""
    import digest_qa
    import llm_client
    import web_server
    monkeypatch.setenv('ADMIN_KEY', 'secret')
    monkeypatch.setattr(digest_qa, 'quiet_window_state',
                        lambda now=None: (True, 'test: open'))
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: MagicMock())
    monkeypatch.setattr(web_server, '_run_all_regression_checks',
                        lambda: ([], 0, 0))
    # A key IS present and a client CAN be built, so only the pause decides.
    sentinel = object()
    monkeypatch.setattr(llm_client, 'active_vendor_key_present', lambda: True)
    monkeypatch.setattr(llm_client, 'make_client', lambda **k: sentinel)
    seen = {}

    def fake_run(db, client_arg, *a, **k):
        seen['client'] = client_arg
        return {'reviewed': 0}
    monkeypatch.setattr(digest_qa, 'run_digest_qa', fake_run)

    def drive():
        resp = client.get('/admin/qa/spot-check?key=secret&sync=1')
        assert resp.status_code == 200, resp.get_data(as_text=True)
        return seen['client']
    return drive, sentinel


def test_qa_route_builds_no_client_when_paused(qa_route, monkeypatch, capsys):
    drive, _sentinel = qa_route
    monkeypatch.setenv('TEST_LANES_PAUSED', '1')
    assert drive() is None
    assert 'AI review paused (maintain mode)' in capsys.readouterr().out


def test_qa_route_builds_the_client_when_not_paused(qa_route, monkeypatch):
    drive, sentinel = qa_route
    monkeypatch.setenv('TEST_LANES_PAUSED', '0')
    assert drive() is sentinel


# ------------------------------------------------ run_digest_qa without a client

class _QaDB:
    def get_active_users(self):
        return [{'id': 'u1', 'email': 'a@e.com',
                 'created_at': '2025-01-01 00:00:00'}]

    def get_user_digest_history(self, uid, limit=10):
        return [{'digest_content': '<html>Small clean digest</html>',
                 'sent_at': '2026-06-05 12:00:00', 'items_extracted': 2}][:limit]

    def get_user_children(self, uid):
        return [{'name': 'Jack', 'camp': ''}]

    def get_week_ahead_events(self, uid):
        return []

    def get_open_action_items(self, uid, horizon_days=61):
        return []


def test_run_digest_qa_none_client_runs_checks_and_stays_quiet():
    import digest_qa
    sent = []
    summary = digest_qa.run_digest_qa(
        _QaDB(), None, lambda s, b: sent.append(s), today_iso='2026-06-06',
        now_utc=datetime(2026, 6, 6, 12, 0, 0))
    assert summary['reviewed'] == 1          # deterministic path still ran
    assert summary['tokens'] == {'input_tokens': 0, 'output_tokens': 0}
    assert summary['sent'] is False and sent == []
    assert summary.get('status') != 'skipped'


# --------------------------------------------------------------- the workflow

def test_letter_facts_live_has_no_schedule_but_can_be_run_by_hand():
    path = os.path.join(ROOT, '.github', 'workflows', 'letter-facts-live.yml')
    with open(path) as fh:
        doc = yaml.safe_load(fh)
    triggers = doc.get('on', doc.get(True))     # YAML reads `on` as True
    assert isinstance(triggers, dict)
    assert 'schedule' not in triggers
    assert 'workflow_dispatch' in triggers
    assert 'facts-live' in doc['jobs']
