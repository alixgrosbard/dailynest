"""FIRST_TWO_DIGESTS_AI_REVIEW (founder, 2026-08-25): a smart checker
reads a family's first two letters. Alix is not in the loop.

Pins:
  - kill switch unset = ON: 1st and 2nd sent letters are in scope;
    the 3rd is not. Set 0 to skip;
  - a 1.0→2.0 move is in scope for the first two 2.0 mornings even when
    the family already has a pile of 1.0 letters (the Erin hole);
  - look-and-fix runs on a single flip (the older first-digest flags may
    stay dark);
  - the review client is the referee (never Grok grading Grok);
  - no founder email with the letter body / READ IT / parent calendar;
  - if the checker cannot run, the letter does not send (catch-up retries);
  - the daily scoreboard line is counts only (no parent email).
"""

import os
import shutil
import sys
import tempfile
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import digest_safety_gate as gate
import first_two_ai as fta
from digest_sender import DigestSender


class _FakeMsg:
    def __init__(self, text, in_tok=1000, out_tok=200):
        self.content = [type("B", (), {"text": text})()]
        self.usage = type("U", (), {"input_tokens": in_tok,
                                    "output_tokens": out_tok})()
        self.stop_reason = "end_turn"


class _FakeClient:
    def __init__(self, text="", raise_exc=None):
        self._text = text
        self._raise = raise_exc
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self._raise:
            raise self._raise
        return _FakeMsg(self._text)


@pytest.fixture
def tmp():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(autouse=True)
def _clean_env_and_stash(monkeypatch):
    for var in ('FIRST_TWO_DIGESTS_AI_REVIEW',
                'FIRST_DIGEST_AI_REVIEW_ENABLED',
                'FIRST_DIGEST_AI_AUTOFIX_ENABLED',
                'AI_REVIEW_ALL_DIGESTS_ENABLED',
                'AI_REVIEW_REPLACES_HOLD',
                'PRESEND_REVIEW_MODEL',
                'ONESHOT_QA_REPORT_ENABLED'):
        monkeypatch.delenv(var, raising=False)
    with gate._FIRST_DIGEST_AI_STASH_LOCK:
        gate._FIRST_DIGEST_AI_STASH.clear()
    yield
    with gate._FIRST_DIGEST_AI_STASH_LOCK:
        gate._FIRST_DIGEST_AI_STASH.clear()


@pytest.fixture
def sent_emails(monkeypatch):
    sends, alerts = [], []

    def fake_send(*a, **k):
        sends.append({'args': a, 'kwargs': k})
        return True

    def fake_alert(subject, body, recipient=None):
        alerts.append({'subject': subject, 'body': body})

    import email_service
    import notifications
    monkeypatch.setattr(email_service, 'send_email', fake_send)
    monkeypatch.setattr(notifications, 'send_alert_email', fake_alert)
    return sends, alerts


def _sender(tmp, email='newparent@example.com', google_id='g-ft'):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user(email, google_id, 'New Parent')
    s = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                     database=db, user_id=uid)
    return s, db, uid


def _parsed(s):
    near = (s._v2_now_local() + timedelta(days=2)).strftime('%Y-%m-%d')
    return {
        'summary': 'A quiet week ahead.',
        'events': [
            {'title': 'Soccer Practice', 'date': near, 'child': 'Emma'},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': [],
    }


def _insert_history(db, user_id, sent_at, subject='DailyNest'):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO digest_history "
            "(user_id, sent_at, subject, email_count, items_extracted) "
            "VALUES (?, ?, ?, 1, 1)",
            (user_id, sent_at, subject),
        )


def _set_live_at(db, user_id, live_at):
    with db._connection() as conn:
        conn.execute(
            "UPDATE users SET oneshot_live_at = ? WHERE id = ?",
            (live_at, user_id),
        )


# --------------------------------------------------- flag + scope

def test_flag_on_by_default_killswitch(monkeypatch):
    monkeypatch.delenv('FIRST_TWO_DIGESTS_AI_REVIEW', raising=False)
    assert fta.enabled() is True
    monkeypatch.setenv('FIRST_TWO_DIGESTS_AI_REVIEW', '0')
    assert fta.enabled() is False
    monkeypatch.setenv('FIRST_TWO_DIGESTS_AI_REVIEW', '1')
    assert fta.enabled() is True


def test_off_new_family_not_in_scope(tmp, monkeypatch):
    monkeypatch.setenv('FIRST_TWO_DIGESTS_AI_REVIEW', '0')
    _s, db, uid = _sender(tmp)
    assert fta.in_scope(db, uid) is False


def test_on_first_two_then_out(tmp, monkeypatch):
    monkeypatch.setenv('FIRST_TWO_DIGESTS_AI_REVIEW', '1')
    _s, db, uid = _sender(tmp)
    assert fta.in_scope(db, uid) is True
    _insert_history(db, uid, '2026-08-20 12:00:00')
    assert fta.in_scope(db, uid) is True
    _insert_history(db, uid, '2026-08-21 12:00:00')
    assert fta.in_scope(db, uid) is False


def test_cutover_first_two_2_0_even_with_old_1_0_pile(tmp, monkeypatch):
    """Erin hole: lots of 1.0 letters, then a 2.0 move. First two 2.0
    mornings still get the checker."""
    monkeypatch.setenv('FIRST_TWO_DIGESTS_AI_REVIEW', '1')
    _s, db, uid = _sender(tmp)
    for day in ('01', '02', '03'):
        _insert_history(db, uid, f'2026-08-{day} 12:00:00')
    assert fta.in_scope(db, uid) is False
    _set_live_at(db, uid, '2026-08-20 08:00:00')
    assert fta.in_scope(db, uid) is True
    _insert_history(db, uid, '2026-08-20 11:00:00')
    assert fta.in_scope(db, uid) is True
    _insert_history(db, uid, '2026-08-21 11:00:00')
    assert fta.in_scope(db, uid) is False


def test_scope_fail_open_on_db_error():
    class _Boom:
        def get_user_digest_history(self, *a, **k):
            raise RuntimeError('boom')
    assert fta.in_scope(_Boom(), 'u1') is False
    assert fta.in_scope(None, 'u1') is False


# ------------------------------------------ single-flip look-and-fix

def test_should_run_on_first_two_without_old_first_digest_flags(monkeypatch):
    monkeypatch.setenv('FIRST_TWO_DIGESTS_AI_REVIEW', '1')
    assert gate.should_run_pre_render_review(None, first_two=True) is True
    assert gate.should_run_pre_render_review(None, first_two=False) is False
    monkeypatch.delenv('FIRST_TWO_DIGESTS_AI_REVIEW', raising=False)
    assert gate.should_run_pre_render_review(None, first_two=True) is True
    monkeypatch.setenv('FIRST_TWO_DIGESTS_AI_REVIEW', '0')
    assert gate.should_run_pre_render_review(None, first_two=True) is False


def test_old_first_digest_gating_unchanged_when_first_two_off(monkeypatch):
    monkeypatch.setenv('FIRST_DIGEST_AI_REVIEW_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_AUTOFIX_ENABLED', '1')
    assert gate.should_run_pre_render_review(
        gate.FIRST_DIGEST_SENTINEL) is True
    assert gate.should_run_pre_render_review(None) is False


def test_flag_is_registered_in_admin_flags():
    import web_server
    reg = {name: (kind, chain) for name, kind, chain
           in web_server._KNOWN_FLAGS}
    assert reg.get('FIRST_TWO_DIGESTS_AI_REVIEW') == ('killsw', None)


# ------------------------------------------ send path

def test_off_still_sends(tmp, sent_emails):
    sends, alerts = sent_emails
    s, db, uid = _sender(tmp)
    assert s.generate_and_send(['newparent@example.com'], _parsed(s), 3) is True
    assert len(sends) == 1
    assert alerts == []


def test_on_clean_review_sends_without_founder_letter(tmp, monkeypatch,
                                                      sent_emails):
    sends, alerts = sent_emails
    monkeypatch.setenv('FIRST_TWO_DIGESTS_AI_REVIEW', '1')
    monkeypatch.setenv('PRESEND_REVIEW_MODEL', 'claude-opus-4-7')
    client = _FakeClient('{"findings": []}')
    monkeypatch.setattr(gate, '_build_first_digest_review_client',
                        lambda: client)
    s, db, uid = _sender(tmp)
    parsed = _parsed(s)
    assert fta.in_scope(db, uid) is True
    gate.run_first_digest_review_with_autofix(
        db, uid, s, parsed, 3, user_email='newparent@example.com',
        fail_closed=True)
    assert getattr(s, '_first_two_ai_block_send', False) is False
    assert s.generate_and_send(['newparent@example.com'], parsed, 3) is True
    assert len(sends) == 1
    blob = ' '.join(
        (a.get('subject') or '') + ' ' + (a.get('body') or '')
        for a in alerts)
    assert 'READ IT' not in blob
    assert 'Hand review' not in blob
    assert '<html' not in blob.lower()
    assert client.calls and client.calls[0].get('model') == 'claude-opus-4-7'
    kinds = [e.get('detail') for e in
             (db.get_quality_events_for_days(
                 _nearby_days(), ['first_two_ai']) or [])]
    assert 'reviewed' in kinds


def _nearby_days():
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    return [(now + timedelta(days=d)).strftime('%Y-%m-%d')
            for d in range(-1, 2)]


def test_call_failed_does_not_send(tmp, monkeypatch, sent_emails):
    sends, alerts = sent_emails
    monkeypatch.setenv('FIRST_TWO_DIGESTS_AI_REVIEW', '1')
    monkeypatch.setattr(
        gate, '_build_first_digest_review_client',
        lambda: _FakeClient(raise_exc=RuntimeError('outage')))
    s, db, uid = _sender(tmp)
    parsed = _parsed(s)
    gate.run_first_digest_review_with_autofix(
        db, uid, s, parsed, 3, user_email='newparent@example.com',
        fail_closed=True)
    assert getattr(s, '_first_two_ai_block_send', False) is True
    assert s.generate_and_send(['newparent@example.com'], parsed, 3) is False
    assert sends == []
    blob = ' '.join(
        (a.get('subject') or '') + ' ' + (a.get('body') or '')
        for a in alerts)
    assert 'READ IT' not in blob
    assert '<html' not in blob.lower()
    kinds = [e.get('detail') for e in
             (db.get_quality_events_for_days(
                 _nearby_days(), ['first_two_ai']) or [])]
    assert 'call_failed' in kinds


def test_unarmed_does_not_block_new_family_letter(tmp, monkeypatch,
                                                  sent_emails):
    """No second-brain key: first-two is on but unarmed. The letter
    still ships (same as the referee self-disarm). A dump-block only
    fires when the checker existed and then failed."""
    sends, _alerts = sent_emails
    monkeypatch.setenv('FIRST_TWO_DIGESTS_AI_REVIEW', '1')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('XAI_API_KEY', 'xai-test')
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    monkeypatch.delenv('REFEREE_VENDOR', raising=False)
    s, db, uid = _sender(tmp)
    parsed = _parsed(s)
    gate.run_first_digest_review_with_autofix(
        db, uid, s, parsed, 3, user_email='newparent@example.com',
        fail_closed=True)
    assert getattr(s, '_first_two_ai_block_send', False) is False
    assert s.generate_and_send(['newparent@example.com'], parsed, 3) is True
    assert len(sends) == 1


def test_scoreboard_counts_only_no_parent_email():
    class _DB:
        def get_quality_events_for_days(self, days, kinds):
            return [
                {'detail': 'reviewed', 'user_email': 'secret.parent@x.com'},
                {'detail': 'reviewed', 'user_email': 'other@x.com'},
                {'detail': 'call_failed', 'user_email': 'secret.parent@x.com'},
            ]
    line = fta.scoreboard_lines(_DB())
    assert 'First-two AI:' in line
    assert '2 letters cleaned' in line
    assert '1 waiting on a retry' in line
    assert '@' not in line
    assert 'secret' not in line


def test_review_client_is_openai_referee_when_grok_writes(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-test')
    monkeypatch.setenv('XAI_API_KEY', 'xai-test')
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    monkeypatch.delenv('REFEREE_VENDOR', raising=False)
    client = gate._build_first_digest_review_client()
    from llm_client import OpenAIRefereeClient
    assert isinstance(client, OpenAIRefereeClient)
    assert gate._first_digest_review_model(client).startswith('gpt-')


def test_review_client_none_when_grok_writes_without_second_brain(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('XAI_API_KEY', 'xai-test')
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    monkeypatch.delenv('REFEREE_VENDOR', raising=False)
    assert gate._build_first_digest_review_client() is None


def test_review_client_never_picks_grok_for_first_two(monkeypatch):
    """Anthropic is writing; OpenAI missing so referee_vendor would
    pick Grok. First-two look-and-fix must not use Grok."""
    from llm_client import _RemapClient

    class _Inner:
        messages = None

    grok_client = _RemapClient(_Inner())
    monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-test')
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    monkeypatch.setattr(
        'llm_client.make_referee_client',
        lambda timeout=120.0, max_retries=None: (grok_client, 'grok-4.6'))
    monkeypatch.setattr(
        'llm_client.referee_vendor', lambda: ('grok', 'grok-4.6'))
    captured = {}

    class _FakeAnthropic:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    import sys
    monkeypatch.setitem(
        sys.modules, 'anthropic',
        type('M', (), {'Anthropic': _FakeAnthropic})())
    client = gate._build_first_digest_review_client()
    assert client is not grok_client
    assert not isinstance(client, _RemapClient)
    assert captured.get('max_retries') == 0
    assert captured.get('timeout') == 60.0
