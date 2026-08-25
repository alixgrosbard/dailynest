"""First-digest AI quality review + auto-fix (founder directive 2026-08-04,
three rounds the same night):

  1. "an extra layer of AI quality check before the first Digest goes out -
     this will set a good foundation" — digest_spotcheck.review_first_digest
     wired into digest_safety_gate's FIRST_DIGEST_SENTINEL branch behind
     FIRST_DIGEST_AI_REVIEW_ENABLED (default OFF, independent of the
     deterministic coverage flag).
  2. Expanded: the Morgan-anchored rubric (wrong campus, wrong grade,
     sibling mix-ups, district-wide dumps, marketing, adult-only, dupes)
     with structured DISPOSITIONS (hide / reattribute / flag_only),
     auto-applied pre-render behind FIRST_DIGEST_AI_AUTOFIX_ENABLED
     (chained), the real render after mutation being the rerender.
  3. Revised never-guess: a specific-kid reattribution is allowed ONLY with
     cited evidence, verified MECHANICALLY (_fd_verify_kid_evidence:
     evidence literally in the item/source text; maps to exactly one roster
     kid via school or name/nickname; that kid is the proposed one). Any
     failure downgrades to Family. Anchor case: "Load cash into
     MySchoolBucks lunch account for Johnson Elementary" labelled Harrison,
     Cash the only Johnson Elementary kid -> moves to Cash.

House rules under test:
  - flags OFF = byte-identical: no API call, no client construction, ever.
  - NOT a first digest = no AI call even with the flags on.
  - TOTAL fail-open: no client, exception, garbage JSON, empty response —
    all resolve to zero findings and a normal send.
  - findings map to the EXISTING major tier and are clamped so an AI
    opinion alone can never be 'catastrophic'.
  - hard cap: ONE model call per first digest across the pre-render pass +
    the gate (the stash hand-off), two only if the pre-pass crashes.
  - review on + autofix off = ZERO mutations.
  - hides are the recoverable hide (Hidden-footer surface), never deletes.
"""

import os
import shutil
import sys
import tempfile
import uuid
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import digest_safety_gate as gate
from digest_sender import DigestSender
from digest_spotcheck import FIRST_DIGEST_RUBRIC, review_first_digest


# ---------------------------------------------------------------- fakes

class _FakeMsg:
    def __init__(self, text, in_tok=1000, out_tok=200, stop_reason="end_turn"):
        self.content = [type("B", (), {"text": text})()]
        self.usage = type("U", (), {"input_tokens": in_tok,
                                    "output_tokens": out_tok})()
        self.stop_reason = stop_reason


class _FakeClient:
    """Stands in for anthropic.Anthropic(). Records every create() call."""
    def __init__(self, text="", raise_exc=None, stop_reason="end_turn"):
        self._text = text
        self._raise = raise_exc
        self._stop_reason = stop_reason
        self.calls = []
        self.messages = self

    @property
    def last_kwargs(self):
        return self.calls[-1] if self.calls else None

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self._raise:
            raise self._raise
        return _FakeMsg(self._text, stop_reason=self._stop_reason)


_ONE_FINDING = ('{"findings": [{"message": '
                '"Emma\'s items all mention Johnson Elementary, but they are '
                'labelled with her middle-school brother.", '
                '"action": "flag_only", "kind": "event", '
                '"title": "Soccer Practice", "kid": "Emma"}]}')


# ---------------------------------------------------------------- fixtures

@pytest.fixture
def tmp():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _sender_with_db(tmp, email='parent@example.com', google_id='g-1'):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user(email, google_id, 'Test Parent')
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


def _persist_action(db, uid, parsed, task, child, deadline=None,
                    source_subject='', source_sender=''):
    """Persist an action item the way main.py does (row + '_action_id'
    written back into parsed_data) so the applier has a recoverable row."""
    aid = db.add_action_item(
        item_id=str(uuid.uuid4()), task=task, user_id=uid,
        deadline=deadline, urgency='low', child_name=child,
        source_email_id='', source_subject=source_subject,
        item_type='action')
    item = {'task': task, 'child': child, 'deadline': deadline,
            'source_subject': source_subject,
            'source_sender': source_sender, '_action_id': aid}
    parsed['action_items'].append(item)
    return aid, item


def _persist_event(db, uid, parsed, title, child, date,
                   source_subject='', source_sender=''):
    eid = db.add_pending_event(
        event_id=str(uuid.uuid4()), title=title, start_time=date,
        all_day=True, child_name=child, user_id=uid,
        source_subject=source_subject, source_sender=source_sender)
    ev = {'title': title, 'child': child, 'date': date,
          'source_subject': source_subject,
          'source_sender': source_sender, 'event_id': eid}
    parsed['events'].append(ev)
    return eid, ev


@pytest.fixture
def sent_emails(monkeypatch):
    """Capture customer sends AND founder alerts (same idiom as
    test_first_digest_coverage_gate.py)."""
    sends, alerts = [], []

    def fake_send(to, subject, html_body, text_body=None, **kw):
        sends.append({'to': to, 'subject': subject, 'html': html_body})
        return {'id': 'fake-resend-id'}

    def fake_alert(subject, body, recipient=None):
        alerts.append({'subject': subject, 'body': body})

    import email_service, notifications
    monkeypatch.setattr(email_service, 'send_email', fake_send)
    monkeypatch.setattr(notifications, 'send_alert_email', fake_alert)
    return sends, alerts


def _inject_client(monkeypatch, client):
    monkeypatch.setattr(gate, '_build_first_digest_review_client',
                        lambda: client)
    return client


def _ai_env(monkeypatch, strict=False, autofix=False):
    monkeypatch.setenv('FIRST_DIGEST_AI_REVIEW_ENABLED', '1')
    # AI flag INDEPENDENT of the deterministic coverage flag: leave it dark
    # in these tests so any finding provably came from the AI path.
    monkeypatch.delenv('FIRST_DIGEST_COVERAGE_GATE_ENABLED', raising=False)
    if autofix:
        monkeypatch.setenv('FIRST_DIGEST_AI_AUTOFIX_ENABLED', '1')
    else:
        monkeypatch.delenv('FIRST_DIGEST_AI_AUTOFIX_ENABLED', raising=False)
    if strict:
        monkeypatch.setenv('DIGEST_GATE_STRICT', '1')
    else:
        monkeypatch.delenv('DIGEST_GATE_STRICT', raising=False)


def _clear_stash():
    with gate._FIRST_DIGEST_AI_STASH_LOCK:
        gate._FIRST_DIGEST_AI_STASH.clear()


@pytest.fixture(autouse=True)
def clean_stash():
    _clear_stash()
    yield
    _clear_stash()


# =========================================== (1) flag OFF is byte-identical

def test_flag_off_no_api_call_and_normal_send(tmp, monkeypatch, sent_emails):
    sends, alerts = sent_emails
    monkeypatch.delenv('FIRST_DIGEST_AI_REVIEW_ENABLED', raising=False)
    monkeypatch.delenv('FIRST_DIGEST_AI_AUTOFIX_ENABLED', raising=False)
    monkeypatch.delenv('FIRST_DIGEST_COVERAGE_GATE_ENABLED', raising=False)
    monkeypatch.setenv('DIGEST_GATE_STRICT', '1')

    def boom():
        raise AssertionError('flag OFF: the client must never be built')
    monkeypatch.setattr(gate, '_build_first_digest_review_client', boom)

    s, db, uid = _sender_with_db(tmp)
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL
    result = s.generate_and_send(['parent@example.com'], _parsed(s),
                                 email_count=1)
    assert result is True
    assert len(sends) == 1, 'flag OFF must be a complete no-op'
    assert db.list_held_digests(status='held') == []
    assert alerts == []


@pytest.mark.parametrize('v', ['0', 'false', 'no', 'off', ''])
def test_flag_reader_off_values(monkeypatch, v):
    monkeypatch.setenv('FIRST_DIGEST_AI_REVIEW_ENABLED', v)
    monkeypatch.setenv('FIRST_DIGEST_AI_AUTOFIX_ENABLED', v)
    assert gate.first_digest_ai_review_enabled() is False
    assert gate.first_digest_ai_autofix_enabled() is False


def test_flag_reader_default_off(monkeypatch):
    monkeypatch.delenv('FIRST_DIGEST_AI_REVIEW_ENABLED', raising=False)
    monkeypatch.delenv('FIRST_DIGEST_AI_AUTOFIX_ENABLED', raising=False)
    assert gate.first_digest_ai_review_enabled() is False
    assert gate.first_digest_ai_autofix_enabled() is False


@pytest.mark.parametrize('v', ['1', 'true', 'yes', 'on'])
def test_flag_reader_truthy_values(monkeypatch, v):
    monkeypatch.setenv('FIRST_DIGEST_AI_REVIEW_ENABLED', v)
    monkeypatch.setenv('FIRST_DIGEST_AI_AUTOFIX_ENABLED', v)
    assert gate.first_digest_ai_review_enabled() is True
    assert gate.first_digest_ai_autofix_enabled() is True


# ================== (2) flag ON + first digest + model findings -> majors

def test_findings_land_as_majors_and_hold_under_strict(
        tmp, monkeypatch, sent_emails):
    sends, alerts = sent_emails
    _ai_env(monkeypatch, strict=True)
    _inject_client(monkeypatch, _FakeClient(_ONE_FINDING))
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', school='Johnson Elementary')
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    result = s.generate_and_send(['parent@example.com'], _parsed(s),
                                 email_count=1)

    assert result is True, 'a held digest must not look like a pipeline failure'
    assert sends == [], 'strict mode: an AI major must hold like any major'
    holds = db.list_held_digests(status='held')
    assert len(holds) == 1
    assert 'Johnson Elementary' in (holds[0]['reasons'] or '')
    # Rides the existing first-digest alert wording (check_id namespace).
    assert len(alerts) == 1
    assert "NEW CUSTOMER'S FIRST digest" in alerts[0]['subject']
    assert 'new-signup quality check' in alerts[0]['body']
    assert 'Johnson Elementary' in alerts[0]['body']


def test_findings_send_plus_alert_in_winback_default(
        tmp, monkeypatch, sent_emails):
    """Non-strict (the win-back default): an AI major SENDS with a founder
    alert — exactly the tier the deterministic coverage check uses."""
    sends, alerts = sent_emails
    _ai_env(monkeypatch, strict=False)
    _inject_client(monkeypatch, _FakeClient(_ONE_FINDING))
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', school='Johnson Elementary')
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    result = s.generate_and_send(['parent@example.com'], _parsed(s),
                                 email_count=1)

    assert result is True
    assert len(sends) == 1, 'win-back default: major-tier finding sends'
    assert db.list_held_digests(status='held') == []
    assert len(alerts) == 1
    assert 'Johnson Elementary' in alerts[0]['body']


def test_clean_model_verdict_sends_normally(tmp, monkeypatch, sent_emails):
    sends, alerts = sent_emails
    _ai_env(monkeypatch, strict=True)
    _inject_client(monkeypatch, _FakeClient('{"findings": []}'))
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', school='Johnson Elementary')
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    result = s.generate_and_send(['parent@example.com'], _parsed(s),
                                 email_count=1)
    assert result is True
    assert len(sends) == 1
    assert alerts == []


# ============================= (3) NOT a first digest -> no AI call at all

@pytest.mark.parametrize('source', ['scheduled', None])
def test_regular_send_never_calls_the_model_even_with_flag_on(
        tmp, monkeypatch, sent_emails, source):
    sends, alerts = sent_emails
    _ai_env(monkeypatch, strict=True, autofix=True)

    def boom():
        raise AssertionError('not a first digest: client must never be built')
    monkeypatch.setattr(gate, '_build_first_digest_review_client', boom)

    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', school='Johnson Elementary')
    if source is not None:
        s._first_digest_gate_trigger_source = source

    result = s.generate_and_send(['parent@example.com'], _parsed(s),
                                 email_count=1)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held') == []


# ================================ (4) every failure mode -> send proceeds

def _run_first_digest(tmp, monkeypatch, sent_emails):
    sends, alerts = sent_emails
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', school='Johnson Elementary')
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL
    result = s.generate_and_send(['parent@example.com'], _parsed(s),
                                 email_count=1)
    return result, sends, alerts, db


def test_no_client_fails_open(tmp, monkeypatch, sent_emails):
    _ai_env(monkeypatch, strict=True)
    monkeypatch.setattr(gate, '_build_first_digest_review_client',
                        lambda: None)   # no API key
    result, sends, alerts, db = _run_first_digest(tmp, monkeypatch, sent_emails)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held') == []
    assert alerts == []


def test_api_exception_fails_open(tmp, monkeypatch, sent_emails):
    _ai_env(monkeypatch, strict=True)
    _inject_client(monkeypatch,
                   _FakeClient(raise_exc=RuntimeError('API down')))
    result, sends, alerts, db = _run_first_digest(tmp, monkeypatch, sent_emails)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held') == []


def test_garbage_json_fails_open(tmp, monkeypatch, sent_emails):
    _ai_env(monkeypatch, strict=True)
    _inject_client(monkeypatch, _FakeClient("sorry, I can't do that"))
    result, sends, alerts, db = _run_first_digest(tmp, monkeypatch, sent_emails)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held') == []


def test_empty_response_fails_open(tmp, monkeypatch, sent_emails):
    _ai_env(monkeypatch, strict=True)
    _inject_client(monkeypatch, _FakeClient(''))
    result, sends, alerts, db = _run_first_digest(tmp, monkeypatch, sent_emails)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held') == []


def test_client_builder_itself_raising_fails_open(tmp, monkeypatch, sent_emails):
    _ai_env(monkeypatch, strict=True)

    def boom():
        raise RuntimeError('SDK import exploded')
    monkeypatch.setattr(gate, '_build_first_digest_review_client', boom)
    result, sends, alerts, db = _run_first_digest(tmp, monkeypatch, sent_emails)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held') == []


def test_check_function_never_raises_unit_level():
    class _BoomDB:
        def record_claude_call(self, *a, **kw):
            raise RuntimeError('db down')
    findings = gate.check_first_digest_ai_review(
        _BoomDB(), 'u-1', None, [], user_email='x@e.com')
    assert findings == []       # no text -> skip, and nothing raised


def test_autofix_runner_fails_open_on_dry_run_crash(tmp, monkeypatch,
                                                    sent_emails):
    """A crash in the pre-render pass must leave parsed_data untouched and
    the real send unharmed (the gate then makes its own single call)."""
    sends, alerts = sent_emails
    _ai_env(monkeypatch, strict=False, autofix=True)
    client = _inject_client(monkeypatch, _FakeClient('{"findings": []}'))
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', school='Johnson Elementary')
    parsed = _parsed(s)
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    class _BoomSender:
        def generate_and_send(self, *a, **kw):
            raise RuntimeError('render exploded')

    gate.run_first_digest_review_with_autofix(db, uid, _BoomSender(), parsed,
                                              1, user_email='x@e.com')
    assert parsed == _parsed(s), 'crash must leave parsed_data untouched'
    # No stash -> the gate falls back to its own single call on the real send.
    result = s.generate_and_send(['parent@example.com'], parsed, email_count=1)
    assert result is True
    assert len(sends) == 1
    assert len(client.calls) == 1, 'gate fallback = exactly one call'


# ============================ (5) prompt carries kids, sources, digest text

def test_prompt_includes_kid_profiles_and_digest_text():
    client = _FakeClient('{"findings": []}')
    children = [
        {'name': 'Emma', 'school': 'Johnson Elementary', 'grade': '3',
         'camp': 'Camp Ramapo'},
        {'name': 'Noah', 'school': 'Lincoln Middle School'},
    ]
    review_first_digest(client, 'UNIQUE_DIGEST_BODY_123', children,
                        user='x@e.com')
    prompt = client.last_kwargs['messages'][0]['content']
    for needle in ('Emma', 'Johnson Elementary', 'Camp Ramapo', 'grade: 3',
                   'Noah', 'Lincoln Middle School', 'UNIQUE_DIGEST_BODY_123'):
        assert needle in prompt
    assert FIRST_DIGEST_RUBRIC in prompt


def test_rubric_keeps_lookback_dates_and_school_forms():
    assert 'last 30 days' in FIRST_DIGEST_RUBRIC
    assert 'sports physical' in FIRST_DIGEST_RUBRIC
    assert 'attendance policy' in FIRST_DIGEST_RUBRIC
    assert 'dates rendered in the past' not in FIRST_DIGEST_RUBRIC


def test_prompt_includes_item_inventory_with_sources():
    client = _FakeClient('{"findings": []}')
    parsed = {
        'events': [{'title': 'WGES Spirit Shop', 'child': 'Harrison',
                    'date': '2026-08-10',
                    'source_sender': 'news@carrollisd.net',
                    'source_subject': 'Dragon Digest district news'}],
        'action_items': [{'task': 'Return the permission slip',
                          'child': 'Cash', 'deadline': '2026-08-12',
                          'source_sender': 'teacher@johnson.k12.tx.us',
                          'source_subject': 'Field trip Friday'}],
    }
    review_first_digest(client, 'BODY', [], parsed_data=parsed)
    prompt = client.last_kwargs['messages'][0]['content']
    for needle in ('WGES Spirit Shop', 'news@carrollisd.net',
                   'Dragon Digest district news',
                   'Return the permission slip',
                   'teacher@johnson.k12.tx.us', 'Field trip Friday'):
        assert needle in prompt


def test_prompt_tolerates_no_children():
    client = _FakeClient('{"findings": []}')
    review_first_digest(client, 'BODY', [])
    assert '(no kid profiles on file)' in client.last_kwargs['messages'][0]['content']


def test_gate_passes_rendered_text_and_children_through(
        tmp, monkeypatch, sent_emails):
    """End-to-end: the prompt the gate sends carries the kid's profile and
    the RENDERED digest text (the text_body evaluate_and_act already has —
    never a re-render)."""
    _ai_env(monkeypatch, strict=False)
    client = _inject_client(monkeypatch, _FakeClient('{"findings": []}'))
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', school='Johnson Elementary', camp='Camp Ramapo')
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    s.generate_and_send(['parent@example.com'], _parsed(s), email_count=1)

    assert len(client.calls) == 1
    prompt = client.last_kwargs['messages'][0]['content']
    assert 'Emma' in prompt
    assert 'Johnson Elementary' in prompt
    assert 'Camp Ramapo' in prompt
    assert 'Soccer Practice' in prompt      # the rendered digest content


# =============================== (6) severity: always major, never worse

def test_model_severity_is_ignored_and_clamped_to_major():
    text = ('{"findings": ['
            '{"severity": "catastrophic", "message": "very bad thing"},'
            '{"severity": "low", "message": "small thing"},'
            '{"message": "no severity offered"}'
            ']}')
    findings, verdicts, _ = review_first_digest(_FakeClient(text), 'digest', [])
    assert len(findings) == 3 and len(verdicts) == 3
    assert all(f.severity == 'major' for f in findings)
    assert all(f.check_id == 'first_digest_ai_review' for f in findings)
    assert all(f.layer == 'pre_send' for f in findings)


def test_check_level_clamp_belt_and_braces(monkeypatch):
    """Even if review_first_digest ever regressed and emitted a
    catastrophic, the gate-side check re-clamps to major."""
    from digest_qa_checks import Finding
    bad = Finding(check_id='first_digest_ai_review', layer='pre_send',
                  severity='catastrophic', message='m', can_pre_send=True)
    monkeypatch.setattr(gate, '_build_first_digest_review_client',
                        lambda: object())
    import digest_spotcheck
    monkeypatch.setattr(
        digest_spotcheck, 'review_first_digest',
        lambda *a, **kw: ([bad], [{}], {'input_tokens': 1,
                                        'output_tokens': 1}))

    class _DB:
        def record_claude_call(self, *a, **kw):
            pass
    findings = gate.check_first_digest_ai_review(_DB(), 'u-1', 'text', [])
    assert len(findings) == 1
    assert findings[0].severity == 'major'


def test_finding_ids_ride_the_first_digest_namespace():
    """check_id starts with 'first_digest_' so _is_first_digest_hold picks
    the new-signup alert wording — same namespace as the coverage check."""
    findings, _, _ = review_first_digest(_FakeClient(_ONE_FINDING), 'd', [])
    assert findings and findings[0].check_id.startswith('first_digest_')
    assert gate._is_first_digest_hold(findings) is True


# ======================================= (7) exactly one call per evaluation

def test_exactly_one_model_call_per_evaluation(tmp, monkeypatch, sent_emails):
    _ai_env(monkeypatch, strict=False)
    client = _inject_client(monkeypatch, _FakeClient(_ONE_FINDING))
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', school='Johnson Elementary')
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    s.generate_and_send(['parent@example.com'], _parsed(s), email_count=1)

    assert len(client.calls) == 1, 'ONE call per first digest, never retries'


def test_one_call_total_across_prepass_and_gate(tmp, monkeypatch, sent_emails):
    """The hard cap with autofix ON: the pre-render pass makes THE call and
    stashes; the gate's evaluation consumes the stash and must NOT call the
    model again during the real send."""
    sends, alerts = sent_emails
    _ai_env(monkeypatch, strict=False, autofix=True)
    client = _inject_client(monkeypatch, _FakeClient('{"findings": []}'))
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', school='Johnson Elementary')
    parsed = _parsed(s)
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    gate.run_first_digest_review_with_autofix(db, uid, s, parsed, 1,
                                              user_email='parent@example.com')
    assert len(client.calls) == 1

    result = s.generate_and_send(['parent@example.com'], parsed, email_count=1)
    assert result is True
    assert len(sends) == 1
    assert len(client.calls) == 1, ('the gate must consume the stash, '
                                    'never make a second model call')


def test_real_client_builder_disables_sdk_retries(monkeypatch):
    """The production builder must construct the client with max_retries=0
    (the SDK default is 2 silent retries — that would break the one-call
    budget) and a bounded timeout. Intercept the constructor to check."""
    captured = {}

    class _FakeAnthropicModule:
        @staticmethod
        def Anthropic(**kwargs):
            captured.update(kwargs)
            return object()

    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)
    monkeypatch.delenv('XAI_API_KEY', raising=False)
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key')
    monkeypatch.setitem(sys.modules, 'anthropic', _FakeAnthropicModule)
    client = gate._build_first_digest_review_client()
    assert client is not None
    assert captured['max_retries'] == 0
    assert captured['timeout'] == 60.0


def test_real_client_builder_returns_none_without_key(monkeypatch):
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    monkeypatch.delenv('XAI_API_KEY', raising=False)
    monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)
    assert gate._build_first_digest_review_client() is None


# =========================== unit level: review_first_digest call mechanics

def test_temperature_pinned_and_tokens_bounded():
    client = _FakeClient('{"findings": []}')
    review_first_digest(client, 'digest', [])
    assert client.last_kwargs['temperature'] == 0.0
    # 8192, not 4096: prod replies were overflowing the old cap daily and
    # a truncated reply is an unread verdict (2026-08-17).
    assert client.last_kwargs['max_tokens'] == 8192
    assert client.last_kwargs['model'] == 'claude-sonnet-4-6'


def test_usage_returned_and_zero_on_failure():
    _, _, usage = review_first_digest(_FakeClient('{"findings": []}'), 'd', [])
    assert usage == {'input_tokens': 1000, 'output_tokens': 200}
    # A FAILED call additionally carries the call_failed marker (2026-08-14
    # brownout fix) so callers can tell "ran clean" from "could not run".
    _, _, usage = review_first_digest(
        _FakeClient(raise_exc=RuntimeError('down')), 'd', [])
    assert usage == {'input_tokens': 0, 'output_tokens': 0,
                     'call_failed': True}


def test_truncated_reply_is_marked_unreadable():
    """stop_reason == max_tokens: even if the sliced JSON happens to parse
    (cut after a complete finding), the tail findings are silently gone —
    a partially-read verdict must not count as a completed review."""
    findings, verdicts, usage = review_first_digest(
        _FakeClient('{"findings": []}', stop_reason='max_tokens'), 'd', [])
    assert findings == [] and verdicts == []
    assert usage.get('parse_failed') is True


def test_markdown_fenced_json_tolerated():
    text = ('```json\n{"findings": [{"message": "a real problem"}]}\n```')
    findings, verdicts, _ = review_first_digest(_FakeClient(text), 'd', [])
    assert len(findings) == 1 and len(verdicts) == 1
    assert verdicts[0]['action'] == 'flag_only'


def test_usage_recorded_to_claude_calls(tmp, monkeypatch, sent_emails):
    _ai_env(monkeypatch, strict=False)
    _inject_client(monkeypatch, _FakeClient('{"findings": []}'))
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', school='Johnson Elementary')
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    s.generate_and_send(['parent@example.com'], _parsed(s), email_count=1)

    with db._connection() as conn:
        row = conn.execute(
            "SELECT caller, input_tokens, output_tokens FROM claude_calls "
            "WHERE caller = 'first_digest_ai_review'").fetchone()
    assert row is not None
    assert row[1] == 1000 and row[2] == 200


# ================== independence: predicate fires on the AI flag alone

def test_sentinel_predicate_fires_with_only_ai_flag_on(tmp, monkeypatch):
    """The first-digest flags are independent: with the deterministic
    coverage flag DARK and only the AI flag on, main's predicate must still
    thread the sentinel (else the AI review could never run)."""
    from database import Database
    from main import _first_send_gate_sentinel
    monkeypatch.delenv('FIRST_DIGEST_COVERAGE_GATE_ENABLED', raising=False)
    monkeypatch.setenv('FIRST_DIGEST_AI_REVIEW_ENABLED', '1')
    db = Database(db_path=os.path.join(tmp, 'pred.db'))
    uid = db.create_user('pred@example.com', 'g-pred', 'Pred')
    assert _first_send_gate_sentinel(db, uid) == gate.FIRST_DIGEST_SENTINEL


def test_sentinel_predicate_none_with_both_flags_dark(tmp, monkeypatch):
    from database import Database
    from main import _first_send_gate_sentinel
    monkeypatch.delenv('FIRST_DIGEST_COVERAGE_GATE_ENABLED', raising=False)
    monkeypatch.delenv('FIRST_DIGEST_AI_REVIEW_ENABLED', raising=False)
    db = Database(db_path=os.path.join(tmp, 'pred2.db'))
    uid = db.create_user('pred2@example.com', 'g-pred2', 'Pred2')

    def boom(*a, **kw):
        raise AssertionError('both flags dark: the DB must not be touched')
    monkeypatch.setattr(db, '_connection', boom)
    assert _first_send_gate_sentinel(db, uid) is None


def test_ai_flag_alone_never_runs_deterministic_coverage(
        tmp, monkeypatch, sent_emails):
    """Independence, other direction: AI flag on + coverage flag dark, a
    zero-coverage kid (Emma has a camp, digest doesn't mention it) must NOT
    trip the deterministic coverage check — only the AI verdict counts."""
    sends, alerts = sent_emails
    _ai_env(monkeypatch, strict=True)
    _inject_client(monkeypatch, _FakeClient('{"findings": []}'))
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', camp='Camp Ramapo')   # digest never mentions it
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    result = s.generate_and_send(['parent@example.com'], _parsed(s),
                                 email_count=1)
    assert result is True
    assert len(sends) == 1, ('coverage flag dark: its zero-coverage major '
                             'must not fire off the AI flag')
    assert db.list_held_digests(status='held') == []


# ===================== never-guess: parse-time downgrade (no evidence)

def test_specific_kid_without_evidence_downgraded_to_family_at_parse():
    text = ('{"findings": [{"message": "This looks like the other sibling\'s",'
            ' "action": "reattribute", "to": "Riley",'
            ' "kind": "event", "title": "PTO Meeting", "kid": "Jordan"}]}')
    findings, verdicts, _ = review_first_digest(_FakeClient(text), 'd', [])
    assert len(verdicts) == 1
    assert verdicts[0]['action'] == 'reattribute'
    assert verdicts[0]['to'] == 'Family', ('an evidence-less specific-kid '
                                           'proposal lands on Family')


def test_specific_kid_with_evidence_carried_through_at_parse():
    text = ('{"findings": [{"message": "Lunch account is for Johnson Elementary",'
            ' "action": "reattribute", "to": "Cash",'
            ' "evidence": "Johnson Elementary",'
            ' "kind": "action", "title": "Load cash into MySchoolBucks", '
            '"kid": "Harrison"}]}')
    findings, verdicts, _ = review_first_digest(_FakeClient(text), 'd', [])
    assert verdicts[0]['to'] == 'Cash'
    assert verdicts[0]['evidence'] == 'Johnson Elementary'


# ===================== _fd_verify_kid_evidence: the three mechanical checks

_CASH = {'name': 'Cash', 'school': 'Johnson Elementary School'}
_HARRISON = {'name': 'Harrison', 'school': 'Carroll Middle School'}
_LUNCH_ITEM = {
    'task': 'Load cash into MySchoolBucks lunch account for Johnson Elementary',
    'child': 'Harrison',
    'source_subject': 'MySchoolBucks reminder',
    'source_sender': 'no-reply@myschoolbucks.com',
}


def test_verify_anchor_case_school_evidence_passes():
    """The founder's anchor case: 'Johnson Elementary' is literally in the
    item, exactly one kid (Cash) attends it, and Cash is the proposal."""
    got = gate._fd_verify_kid_evidence(
        _LUNCH_ITEM, [_CASH, _HARRISON], 'Johnson Elementary', 'Cash')
    assert got == 'Cash'


def test_verify_evidence_absent_from_item_fails():
    item = dict(_LUNCH_ITEM,
                task='Load lunch account balance')   # no school named
    got = gate._fd_verify_kid_evidence(
        item, [_CASH, _HARRISON], 'Johnson Elementary', 'Cash')
    assert got is None


def test_verify_two_siblings_same_school_ambiguous_fails():
    twin = {'name': 'Sloane', 'school': 'Johnson Elementary School'}
    got = gate._fd_verify_kid_evidence(
        _LUNCH_ITEM, [_CASH, twin, _HARRISON], 'Johnson Elementary', 'Cash')
    assert got is None


def test_verify_zero_kid_match_fails():
    got = gate._fd_verify_kid_evidence(
        _LUNCH_ITEM, [_HARRISON], 'Johnson Elementary', 'Cash')
    assert got is None


def test_verify_evidence_for_a_different_kid_fails():
    """Evidence pointing at Cash can never relabel to Harrison."""
    got = gate._fd_verify_kid_evidence(
        _LUNCH_ITEM, [_CASH, _HARRISON], 'Johnson Elementary', 'Harrison')
    assert got is None


def test_verify_kid_name_evidence_path():
    """Evidence can be the kid's own name appearing in the item text."""
    item = {'task': 'Sign Harrison up for the band trip',
            'child': '', 'source_subject': 'Band trip forms',
            'source_sender': 'band@carrollisd.net'}
    got = gate._fd_verify_kid_evidence(
        item, [_CASH, _HARRISON], 'Harrison', 'Harrison')
    assert got == 'Harrison'


def test_verify_generic_school_word_alone_fails():
    """dn-principal review, 2026-08-05: 'elementary' alone must not verify
    against ANY elementary school — it's shared by countless schools and
    carries zero identifying power on its own."""
    item = {'title': 'Elementary Spring Fundraiser Night',
            'description': 'Join us for a fun elementary community night.'}
    children = [{'name': 'Ari', 'school': 'Martin Elementary'},
                {'name': 'Priya', 'school': 'Central Middle School'}]
    got = gate._fd_verify_kid_evidence(item, children, 'elementary', 'Ari')
    assert got is None


def test_verify_character_substring_not_a_word_match():
    """'art' is a character-substring of 'Martin' but not a real word
    match — this must never verify against Sam just because his school's
    name happens to contain those letters."""
    item = {'title': 'Art supplies needed for class project'}
    children = [{'name': 'Sam', 'school': 'Martin Elementary'},
                {'name': 'Lee', 'school': 'Central Middle School'}]
    got = gate._fd_verify_kid_evidence(item, children, 'art', 'Sam')
    assert got is None


def test_verify_generic_word_via_sender_domain_fails():
    """The same generic-word gap, reached through source_sender instead of
    the title — evidence appearing only inside a marketing domain like
    'shop-elementary-rewards.com' must not verify either."""
    item = {'source_sender': 'deals@shop-elementary-rewards.com'}
    children = [{'name': 'Ari', 'school': 'Martin Elementary'},
                {'name': 'Priya', 'school': 'Central Middle School'}]
    got = gate._fd_verify_kid_evidence(item, children, 'elementary', 'Ari')
    assert got is None


def test_verify_distinctive_word_still_passes_alongside_generic_ones():
    """The fix must not overcorrect: a genuinely distinctive shared word
    ('johnson') still verifies even though the evidence ALSO contains
    generic words ('elementary')."""
    item = {'task': 'Register for Johnson Elementary PTO',
            'source_sender': 'jes@my.carrollisd.net'}
    children = [{'name': 'Harrison', 'school': 'Carroll Middle School'},
                {'name': 'Cash', 'school': 'Johnson Elementary School'}]
    got = gate._fd_verify_kid_evidence(
        item, children, 'Johnson Elementary', 'Cash')
    assert got == 'Cash'


def test_verify_returns_canonical_roster_name():
    got = gate._fd_verify_kid_evidence(
        _LUNCH_ITEM, [_CASH, _HARRISON], 'Johnson Elementary', 'cash')
    assert got == 'Cash', 'roster capitalization wins over the model string'


def test_verify_never_raises_on_garbage():
    assert gate._fd_verify_kid_evidence(None, None, None, None) is None
    assert gate._fd_verify_kid_evidence({}, [{'name': None}], 'x', 'y') is None


# ============================== autofix: apply_first_digest_fixes end-to-end

def _cash_household(tmp):
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Harrison', school='Carroll Middle School')
    db.add_child(uid, 'Cash', school='Johnson Elementary School')
    return s, db, uid


def _action_row(db, aid):
    with db._connection() as conn:
        return conn.execute(
            'SELECT child_name, hidden_at, hidden_reason FROM action_items '
            'WHERE item_id = ?', (aid,)).fetchone()


def test_cash_case_end_to_end_with_autofix(tmp, monkeypatch, sent_emails):
    """The full anchor case: pre-render pass reviews, verifies the evidence,
    relabels the DB row AND parsed_data to Cash; the real send renders
    post-fix; the gate consumes the empty leftover stash (no alert, no
    hold, no second call)."""
    sends, alerts = sent_emails
    _ai_env(monkeypatch, strict=True, autofix=True)
    s, db, uid = _cash_household(tmp)
    parsed = _parsed(s)
    parsed['events'] = []           # keep only the anchor item
    near = (s._v2_now_local() + timedelta(days=2)).strftime('%Y-%m-%d')
    aid, item = _persist_action(
        db, uid, parsed,
        'Load cash into MySchoolBucks lunch account for Johnson Elementary',
        'Harrison', deadline=near,
        source_subject='MySchoolBucks reminder',
        source_sender='no-reply@myschoolbucks.com')
    verdict = ('{"findings": [{"message": "The lunch-account task is for '
               'Johnson Elementary, which is Cash\'s school, not '
               'Harrison\'s.", "action": "reattribute", "to": "Cash", '
               '"evidence": "Johnson Elementary", "kind": "action", '
               '"title": "Load cash into MySchoolBucks lunch account for '
               'Johnson Elementary", "kid": "Harrison"}]}')
    client = _inject_client(monkeypatch, _FakeClient(verdict))
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    gate.run_first_digest_review_with_autofix(db, uid, s, parsed, 1,
                                              user_email='parent@example.com')

    row = _action_row(db, aid)
    assert row[0] == 'Cash', 'DB row relabeled to the verified kid'
    assert row[1] is None, 'reattribution must not hide the row'
    assert item['child'] == 'Cash', 'in-memory mirror relabeled too'

    result = s.generate_and_send(['parent@example.com'], parsed, email_count=1)
    assert result is True
    assert len(sends) == 1, 'fixed digest sends even in strict mode'
    assert db.list_held_digests(status='held') == []
    assert alerts == [], 'an applied fix is not a finding — no alert'
    assert len(client.calls) == 1, 'one model call total'
    # The applied fix is on the quality-event trail.
    with db._connection() as conn:
        n = conn.execute(
            "SELECT count(*) FROM digest_quality_events WHERE "
            "kind='auto_fixed' AND detail='first_digest_ai_reattribute_kid'"
        ).fetchone()[0]
    assert n == 1


def test_unverifiable_evidence_applies_family_not_the_kid(
        tmp, monkeypatch, sent_emails):
    """Evidence that fails mechanical verification (cited words not in the
    item) downgrades the APPLICATION to Family — never the proposed kid."""
    _ai_env(monkeypatch, strict=False, autofix=True)
    s, db, uid = _cash_household(tmp)
    parsed = _parsed(s)
    parsed['events'] = []
    near = (s._v2_now_local() + timedelta(days=2)).strftime('%Y-%m-%d')
    aid, item = _persist_action(db, uid, parsed,
                                'Load lunch account balance', 'Harrison',
                                deadline=near)
    verdict = ('{"findings": [{"message": "Wrong kid on the lunch task.", '
               '"action": "reattribute", "to": "Cash", '
               '"evidence": "Johnson Elementary", "kind": "action", '
               '"title": "Load lunch account balance", "kid": "Harrison"}]}')
    _inject_client(monkeypatch, _FakeClient(verdict))

    gate.run_first_digest_review_with_autofix(db, uid, s, parsed, 1,
                                              user_email='parent@example.com')

    row = _action_row(db, aid)
    assert row[0] == 'Family', 'failed verification lands on Family'
    assert item['child'] == 'Family'


def test_hide_is_recoverable_and_leaves_the_render(tmp, monkeypatch,
                                                   sent_emails):
    """A hide disposition uses the recoverable hide (hidden_reason set,
    surfaces in get_hidden_items_for_user_since — the Hidden footer read),
    and the rerendered digest no longer shows the item."""
    sends, alerts = sent_emails
    _ai_env(monkeypatch, strict=True, autofix=True)
    s, db, uid = _cash_household(tmp)
    parsed = _parsed(s)
    parsed['events'] = []
    near = (s._v2_now_local() + timedelta(days=2)).strftime('%Y-%m-%d')
    eid, ev = _persist_event(
        db, uid, parsed, 'Sunglass Hut Back to School Sale', 'Harrison',
        near, source_subject='50% off shades!',
        source_sender='deals@sunglasshut.com')
    verdict = ('{"findings": [{"message": "A retail promotion is showing as '
               'one of Harrison\'s school items.", "action": "hide", '
               '"kind": "event", "title": "Sunglass Hut Back to School '
               'Sale", "kid": "Harrison"}]}')
    client = _inject_client(monkeypatch, _FakeClient(verdict))
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    gate.run_first_digest_review_with_autofix(db, uid, s, parsed, 1,
                                              user_email='parent@example.com')

    with db._connection() as conn:
        row = conn.execute(
            'SELECT hidden_at, hidden_reason FROM pending_events '
            'WHERE event_id = ?', (eid,)).fetchone()
    assert row[0] is not None, 'row hidden, not deleted'
    assert row[1] == 'first_digest_ai_review'
    assert ev not in parsed['events'], 'dropped from the in-memory mirror'
    # Recoverable surface: the Hidden-footer read includes this reason.
    from datetime import datetime as _dt
    hidden = db.get_hidden_items_for_user_since(
        uid, (_dt.now() - timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S'))
    hidden_titles = [h.get('title') for h in (hidden.get('events') or [])]
    assert 'Sunglass Hut Back to School Sale' in hidden_titles

    result = s.generate_and_send(['parent@example.com'], parsed, email_count=1)
    assert result is True
    assert len(sends) == 1
    assert 'Sunglass Hut Back to School Sale' not in (
        sends[0]['html'].split('Hidden')[0]), (
        'the hidden promo must not render as a normal digest row')
    assert len(client.calls) == 1
    assert db.list_held_digests(status='held') == []


def test_autofix_off_means_zero_mutations(tmp, monkeypatch, sent_emails):
    """Review ON + autofix OFF: findings flow as majors (send+alert in the
    win-back default) and NOTHING is mutated — no hide, no relabel."""
    sends, alerts = sent_emails
    _ai_env(monkeypatch, strict=False, autofix=False)
    s, db, uid = _cash_household(tmp)
    parsed = _parsed(s)
    parsed['events'] = []
    near = (s._v2_now_local() + timedelta(days=2)).strftime('%Y-%m-%d')
    aid, item = _persist_action(
        db, uid, parsed,
        'Load cash into MySchoolBucks lunch account for Johnson Elementary',
        'Harrison', deadline=near)
    verdict = ('{"findings": [{"message": "The lunch-account task is for '
               'Johnson Elementary, Cash\'s school.", '
               '"action": "reattribute", "to": "Cash", '
               '"evidence": "Johnson Elementary", "kind": "action", '
               '"title": "Load cash into MySchoolBucks lunch account for '
               'Johnson Elementary", "kid": "Harrison"}]}')
    client = _inject_client(monkeypatch, _FakeClient(verdict))
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    result = s.generate_and_send(['parent@example.com'], parsed, email_count=1)

    assert result is True
    assert len(sends) == 1
    row = _action_row(db, aid)
    assert row[0] == 'Harrison', 'autofix OFF: the DB row must not move'
    assert row[1] is None
    assert item['child'] == 'Harrison', 'autofix OFF: parsed_data untouched'
    assert len(alerts) == 1, 'the finding still reaches the founder'
    assert len(client.calls) == 1


def test_flag_only_leftovers_do_not_alert_with_autofix_on(
        tmp, monkeypatch, sent_emails):
    """With autofix ON, a flag_only leftover is not a founder ping.
    Look-and-fix already ran; send without the leftover alert."""
    sends, alerts = sent_emails
    _ai_env(monkeypatch, strict=False, autofix=True)
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    s, db, uid = _cash_household(tmp)
    parsed = _parsed(s)
    verdict = ('{"findings": [{"message": "The digest says the day is clear '
               'but both kids have school on file.", '
               '"action": "flag_only", "kind": "", "title": "", "kid": ""}]}')
    client = _inject_client(monkeypatch, _FakeClient(verdict))
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    gate.run_first_digest_review_with_autofix(db, uid, s, parsed, 1,
                                              user_email='parent@example.com')
    result = s.generate_and_send(['parent@example.com'], parsed, email_count=1)

    assert result is True
    assert len(sends) == 1
    assert not any('day is clear' in a['body'] for a in alerts)
    assert len(client.calls) == 1, 'stash consumed — no second call'


def test_stale_stash_is_ignored():
    gate.stash_first_digest_ai_findings('u-1', [])
    with gate._FIRST_DIGEST_AI_STASH_LOCK:
        ts, findings = gate._FIRST_DIGEST_AI_STASH['u-1']
        gate._FIRST_DIGEST_AI_STASH['u-1'] = (
            ts - gate._FIRST_DIGEST_AI_STASH_TTL_SECONDS - 1, findings)
    assert gate.consume_first_digest_ai_findings('u-1') is None
    assert gate.consume_first_digest_ai_findings('u-1') is None  # popped


# ===================== _fd_find_item: ambiguity must fail, never guess

def test_find_item_same_title_disambiguated_by_date():
    """dn-redteam, 2026-08-05: a recurring activity ('Piano Recital') can
    legitimately appear twice — once today (correctly attributed), once
    in coming_up (genuinely ambiguous). The proposed fix's own cited date
    must land it on the RIGHT row, not the first title match."""
    parsed = {
        'events': [{'title': 'Piano Recital', 'child': 'Emma',
                    'date': '2026-08-05', 'event_id': 'today-recital'}],
        'coming_up': [{'title': 'Piano Recital', 'child': 'Noah',
                       'date': '2026-09-12', 'event_id': 'later-recital'}],
        'action_items': [], 'items_to_bring': [],
    }
    # The fix targets the coming_up one specifically, by its own date.
    lst, idx, pid = gate._fd_find_item(
        parsed, 'event', 'Piano Recital', date='2026-09-12', kid='Noah')
    assert pid == 'later-recital'
    assert lst[idx]['child'] == 'Noah'


def test_find_item_disambiguates_via_start_time_not_just_date():
    """dn-redteam, 2026-08-05: coming_up rows carry their date as
    'start_time' (db.get_week_ahead_events()'s real column), not 'date' —
    the same schema fact digest_sender.py's own fallback exists for. The
    model's cited date must still be able to disambiguate a coming_up
    item even though the row has no 'date' key at all."""
    parsed = {
        'events': [{'title': 'Piano Recital', 'child': 'Emma',
                    'date': '2026-08-05', 'event_id': 'today-recital'}],
        'coming_up': [{'title': 'Piano Recital', 'child': 'Noah',
                       'start_time': '2026-09-12',
                       'event_id': 'later-recital'}],
        'action_items': [], 'items_to_bring': [],
    }
    lst, idx, pid = gate._fd_find_item(
        parsed, 'event', 'Piano Recital', date='2026-09-12', kid='Noah')
    assert pid == 'later-recital'
    assert lst[idx]['child'] == 'Noah'


def test_find_item_same_title_no_disambiguator_fails_safe():
    """Without a date or kid that narrows it to exactly one row, a
    same-titled ambiguity must return NO match at all — never a guess
    that could corrupt the correct occurrence while leaving the wrong
    one untouched."""
    parsed = {
        'events': [{'title': 'Piano Recital', 'child': 'Emma',
                    'date': '2026-08-05', 'event_id': 'today-recital'}],
        'coming_up': [{'title': 'Piano Recital', 'child': 'Noah',
                       'date': '2026-09-12', 'event_id': 'later-recital'}],
        'action_items': [], 'items_to_bring': [],
    }
    lst, idx, pid = gate._fd_find_item(parsed, 'event', 'Piano Recital')
    assert (lst, idx, pid) == (None, None, None)


def test_apply_fixes_same_title_ambiguity_touches_neither_row(tmp):
    """End-to-end: a reattribute-to-Family verdict for the ambiguous
    'Piano Recital' with no date must NOT corrupt Emma's correctly-
    attributed same-titled item elsewhere in the digest — it must land in
    leftover (flag_only path), and BOTH rows must be untouched."""
    from digest_qa_checks import Finding
    parsed = {
        'events': [{'title': 'Piano Recital', 'child': 'Emma',
                    'date': '2026-08-05', 'event_id': 'today-recital'}],
        'coming_up': [{'title': 'Piano Recital', 'child': 'Noah',
                       'date': '2026-09-12', 'event_id': 'later-recital'}],
        'action_items': [], 'items_to_bring': [],
    }
    f = Finding(check_id='first_digest_ai_review', layer='pre_send',
                severity='major', message='m', can_pre_send=True)
    v = {'message': 'm', 'action': 'reattribute', 'to': 'Family',
         'evidence': '', 'kind': 'event', 'title': 'Piano Recital',
         'date': '', 'kid': ''}
    from database import Database
    db = Database(db_path=os.path.join(tmp, 'ambiguity.db'))
    applied, leftover = gate.apply_first_digest_fixes(
        db, 'irrelevant-uid', [f], [v], parsed, children=[])
    assert applied == []
    assert leftover == [f]
    assert parsed['events'][0]['child'] == 'Emma', (
        'the correctly-labeled row must survive untouched')
    assert parsed['coming_up'][0]['child'] == 'Noah', (
        'the ambiguous row is also untouched -- flagged, not guessed at')


def test_unmatched_title_becomes_leftover_finding(tmp, monkeypatch):
    """A verdict whose title matches nothing in parsed_data can't be
    applied — its finding flows to the gate instead."""
    from digest_qa_checks import Finding
    _ai_env(monkeypatch, autofix=True)
    s, db, uid = _cash_household(tmp)
    parsed = _parsed(s)
    f = Finding(check_id='first_digest_ai_review', layer='pre_send',
                severity='major', message='m', can_pre_send=True)
    v = {'message': 'm', 'action': 'hide', 'to': '', 'evidence': '',
         'kind': 'event', 'title': 'Nonexistent Item Title', 'kid': ''}
    applied, leftover = gate.apply_first_digest_fixes(
        db, uid, [f], [v], parsed, children=[])
    assert applied == []
    assert leftover == [f]


def _hide_finding(title, kind='action'):
    from digest_qa_checks import Finding
    f = Finding(check_id='first_digest_ai_review', layer='pre_send',
                severity='major', message='m', can_pre_send=True)
    v = {'message': 'm', 'action': 'hide', 'to': '', 'evidence': '',
         'kind': kind, 'title': title, 'kid': ''}
    return f, v


def test_school_initials_gray_middle_is_gms():
    assert gate._fd_school_initials('Gray Middle School') == 'GMS'
    assert gate._fd_school_initials('Johnson Elementary School') == 'JES'
    assert gate._fd_school_initials('The School') == ''


def test_hide_of_sports_physical_is_skipped(tmp):
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Oscar', school='Gray Middle School')
    parsed = _parsed(s)
    parsed['events'] = []
    near = (s._v2_now_local() + timedelta(days=2)).strftime('%Y-%m-%d')
    aid, item = _persist_action(
        db, uid, parsed,
        'Submit sports physical to Gray Middle School', 'Oscar', near)
    f, v = _hide_finding('Submit sports physical to Gray Middle School')
    applied, leftover = gate.apply_first_digest_fixes(
        db, uid, [f], [v], parsed,
        children=db.get_user_children(uid))
    assert applied == []
    assert leftover == []
    assert item in parsed['action_items']
    row = _action_row(db, aid)
    assert row[1] is None, 'school form must stay visible'


def test_duplicate_sports_physical_hide_keeps_one(tmp):
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Oscar', school='Gray Middle School')
    parsed = _parsed(s)
    parsed['events'] = []
    near = (s._v2_now_local() + timedelta(days=2)).strftime('%Y-%m-%d')
    later = (s._v2_now_local() + timedelta(days=5)).strftime('%Y-%m-%d')
    aid1, item1 = _persist_action(
        db, uid, parsed,
        'Submit sports physical to Gray Middle School', 'Oscar', near)
    aid2, item2 = _persist_action(
        db, uid, parsed,
        'Submit KHSAA sports physical to GMS', 'Oscar', later)
    assert aid1 != aid2, 'two forms must be two rows, not a fuzzy fold'
    children = db.get_user_children(uid)
    f1, v1 = _hide_finding('Submit sports physical to Gray Middle School')
    f2, v2 = _hide_finding('Submit KHSAA sports physical to GMS')
    applied, leftover = gate.apply_first_digest_fixes(
        db, uid, [f1, f2], [v1, v2], parsed, children=children)
    assert leftover == []
    assert item1 in parsed['action_items']
    assert item2 not in parsed['action_items']
    assert _action_row(db, aid1)[1] is None
    assert _action_row(db, aid2)[1] is not None
    assert len(applied) == 1
    assert applied[0]['action'] == 'hide'


def test_hide_of_measles_and_first_day_of_art_is_skipped(tmp):
    s, db, uid = _sender_with_db(tmp)
    parsed = _parsed(s)
    parsed['events'] = []
    past = (s._v2_now_local() - timedelta(days=10)).strftime('%Y-%m-%d')
    e1, ev1 = _persist_event(
        db, uid, parsed, 'Measles Exposure Alert – OC Sites', 'Oscar', past)
    e2, ev2 = _persist_event(
        db, uid, parsed, 'First day of art', 'Oscar', past)
    f1, v1 = _hide_finding('Measles Exposure Alert – OC Sites', kind='event')
    f2, v2 = _hide_finding('First day of art', kind='event')
    applied, leftover = gate.apply_first_digest_fixes(
        db, uid, [f1, f2], [v1, v2], parsed, children=[])
    assert applied == []
    assert leftover == []
    assert ev1 in parsed['events']
    assert ev2 in parsed['events']


def test_marketing_hide_still_applies_with_school_on_file(tmp):
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Oscar', school='Gray Middle School')
    parsed = _parsed(s)
    parsed['events'] = []
    near = (s._v2_now_local() + timedelta(days=2)).strftime('%Y-%m-%d')
    eid, ev = _persist_event(
        db, uid, parsed,
        'We took our house manager with us on vac', 'Oscar', near)
    f, v = _hide_finding('We took our house manager with us on vac',
                         kind='event')
    applied, leftover = gate.apply_first_digest_fixes(
        db, uid, [f], [v], parsed,
        children=db.get_user_children(uid))
    assert leftover == []
    assert len(applied) == 1
    assert ev not in parsed['events']
    with db._connection() as conn:
        row = conn.execute(
            'SELECT hidden_at FROM pending_events WHERE event_id = ?',
            (eid,)).fetchone()
    assert row[0] is not None
