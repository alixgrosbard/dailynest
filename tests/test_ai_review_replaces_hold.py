"""AI_REVIEW_REPLACES_HOLD (founder directive 2026-08-16): "I want every
digest to go through an AI review. The system looks carefully at each one.
It's not parked for ME to review."

The respec of PR 26's dropped SEND_HOLD_CHECK_GATE. That gate read
_check_flags, which only the 2.0 engine populates — on a 1.0 digest the
field is empty, empty read as "clean", and the manual-review hold would
have been silently disabled fleet-wide. This keys on POSITIVE EVIDENCE the
pre-render AI review ran for THIS send.

Pins (founder 2026-08-16: cut the waiting room from the process):
  - flag OFF (default) = byte-identical: the park fires even when the
    reviewed marker is set, and the gate never consumes the stash on a
    non-first send;
  - flag ON = the manual-review park is SKIPPED and the digest sends.
    Look-and-fix still runs. Nobody sits in the waiting room. A leftover
    hold does not park and does not ding the founder. Duplicate-row and
    slightly-fat safety-gate findings (title_explosion / size_warn) send
    too (Betty 2026-08-17). A clipped / truncated-hero letter still holds
    on 1.0. Digest 2.0 live-path accounts never hold — fix and send;
  - the marker still records that the review ran (hide/flag leftovers
    stamp it; a real hold leftover does not) — it is no longer what
    skips the park;
  - the review blocker class: a bare-list JSON reply carrying a real
    finding must read as unreadable, never as "ran clean";
  - on a non-first send the gate consumes leftover findings quietly
    (consume-only, no model call) so they cannot expire in the stash
    and cannot alert;
  - PRESEND_REVIEW_MODEL overrides the reviewer model for the pre-send
    review only (default stays digest_spotcheck.REVIEW_MODEL).
"""

import os
import shutil
import sys
import tempfile
import uuid
from datetime import timedelta
from unittest import mock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import digest_safety_gate as gate
from digest_qa_checks import Finding
from digest_sender import DigestSender
from digest_spotcheck import REVIEW_MODEL


# ---------------------------------------------------------------- fakes

class _FakeMsg:
    def __init__(self, text, in_tok=1000, out_tok=200):
        self.content = [type("B", (), {"text": text})()]
        self.usage = type("U", (), {"input_tokens": in_tok,
                                    "output_tokens": out_tok})()


class _FakeClient:
    """Stands in for anthropic.Anthropic(). Records every create() call."""
    def __init__(self, text="", raise_exc=None):
        self._text = text
        self._raise = raise_exc
        self.calls = []
        self.messages = self

    @property
    def last_kwargs(self):
        return self.calls[-1] if self.calls else None

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self._raise:
            raise self._raise
        return _FakeMsg(self._text)


_ONE_FINDING = ('{"findings": [{"message": '
                '"The digest says the day is clear but Emma has a dated '
                'soccer item in the inventory.", '
                '"action": "flag_only", "kind": "event", '
                '"title": "Soccer Practice", "kid": "Emma"}]}')


# ---------------------------------------------------------------- fixtures

@pytest.fixture
def tmp():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(autouse=True)
def _clean_env_and_stash(monkeypatch):
    for var in ('SEND_HOLD_FOR_REVIEW_ENABLED', 'AI_REVIEW_REPLACES_HOLD',
                'AI_REVIEW_ALL_DIGESTS_ENABLED',
                'FIRST_DIGEST_AI_REVIEW_ENABLED',
                'FIRST_DIGEST_AI_AUTOFIX_ENABLED',
                'PRESEND_REVIEW_MODEL', 'DIGEST_GATE_STRICT',
                'ONESHOT_DIGEST_ENABLED', 'ONESHOT_QA_REPORT_ENABLED'):
        monkeypatch.delenv(var, raising=False)
    with gate._FIRST_DIGEST_AI_STASH_LOCK:
        gate._FIRST_DIGEST_AI_STASH.clear()
    yield
    with gate._FIRST_DIGEST_AI_STASH_LOCK:
        gate._FIRST_DIGEST_AI_STASH.clear()


@pytest.fixture
def sent_emails(monkeypatch):
    """Capture customer sends AND founder alerts (same idiom as
    test_first_digest_ai_review.py)."""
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


def _sender_with_real_db(tmp, email='parent@example.com', google_id='g-1'):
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


def _sender_with_mock_db(first=False):
    """The test_send_hold_review.py park harness."""
    s = DigestSender(None, "https://dailynest.io", mock.MagicMock(),
                     user_id="u-hold")
    s.db.get_user.return_value = {'email': 'hold@example.com'}
    s.db.create_held_digest.return_value = 77
    s.db.get_user_digest_history.return_value = [] if first else [{'id': 1}]
    s.db.list_held_digests.return_value = []
    return s


PARSED_MOCK = {'summary': 'x', 'events': [
    {'title': 'Swim meet', 'date': '2026-08-20', 'child': 'Lucie'}],
    'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    'reminders': [], 'coming_up': []}


def _leftover_finding(msg='Wrong kid on the picnic row.'):
    return Finding(check_id='first_digest_ai_review', layer='pre_send',
                   severity='major', message=msg, user='u@example.com',
                   bucket='novel', can_pre_send=True)


def _park_leftover_finding(msg='This briefing is for the wrong family.'):
    f = _leftover_finding(msg)
    return gate._mark_leftover(f, park=True, action='hold')


def test_mark_leftover_stamps_frozen_finding():
    """Finding is frozen — a normal setattr is swallowed. The stamp
    must still stick so hold leftovers park."""
    f = _leftover_finding('This briefing is for the wrong family.')
    gate._mark_leftover(f, park=True, action='hold')
    assert getattr(f, '_park_for_review', False) is True
    assert gate._leftover_parks_for_review(f) is True
    g = _leftover_finding('Could not hide the picnic row.')
    gate._mark_leftover(g, park=False, action='hide')
    assert gate._leftover_parks_for_review(g) is False


# ------------------------------------------------------------ flag readers

def test_flag_default_off():
    assert gate.ai_review_replaces_hold_enabled() is False


@pytest.mark.parametrize('v', ['1', 'true', 'yes', 'on'])
def test_flag_truthy(monkeypatch, v):
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', v)
    assert gate.ai_review_replaces_hold_enabled() is True


@pytest.mark.parametrize('v', ['0', 'false', 'no', 'off', ''])
def test_flag_falsy(monkeypatch, v):
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', v)
    assert gate.ai_review_replaces_hold_enabled() is False


def test_oneshot_never_holds_live_path_only(monkeypatch):
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    assert gate.oneshot_never_holds('bettyojones@gmail.com') is True
    assert gate.oneshot_never_holds('parent@example.com') is False
    monkeypatch.delenv('ONESHOT_DIGEST_ENABLED', raising=False)
    assert gate.oneshot_never_holds('bettyojones@gmail.com') is False


def test_presend_review_model_default():
    assert gate.presend_review_model() == REVIEW_MODEL


def test_presend_review_model_override(monkeypatch):
    monkeypatch.setenv('PRESEND_REVIEW_MODEL', 'claude-opus-4-7')
    assert gate.presend_review_model() == 'claude-opus-4-7'


# ------------------------------------------- park interplay (send-hold)

def test_flag_off_marker_set_still_parks(monkeypatch):
    """OFF = byte-identical: even a reviewed digest parks."""
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    s = _sender_with_mock_db()
    s._presend_ai_review_completed = True
    result = s.generate_and_send(['hold@example.com'], PARSED_MOCK, 3)
    assert result is True
    assert s.db.create_held_digest.called


def test_flag_on_no_marker_sends(tmp, monkeypatch, sent_emails):
    """The waiting room is cut. No review marker still sends."""
    sends, _alerts = sent_emails
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    s, db, uid = _sender_with_real_db(tmp)
    result = s.generate_and_send(['parent@example.com'], _parsed(s), 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []


def test_flag_on_oneshot_live_sends_without_1_0_marker(
        tmp, monkeypatch, sent_emails):
    """2.0 families already had their own check. They must not park
    every day just because the 1.0 review never ran."""
    sends, _alerts = sent_emails
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    s, db, uid = _sender_with_real_db(tmp)
    s._oneshot_path = True
    parsed = _parsed(s)
    parsed['_check_verdict'] = 'clean'
    result = s.generate_and_send(['parent@example.com'], parsed, 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []


def test_flag_on_oneshot_severe_sends(tmp, monkeypatch, sent_emails):
    """2.0 severe is not a founder waiting room. Send."""
    sends, _alerts = sent_emails
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    s, db, uid = _sender_with_real_db(tmp)
    s._oneshot_path = True
    parsed = _parsed(s)
    parsed['_check_verdict'] = 'severe'
    result = s.generate_and_send(['parent@example.com'], parsed, 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []


def test_flag_off_oneshot_live_skips_waiting_room(
        tmp, monkeypatch, sent_emails):
    """2.0 never sits in the waiting room, even with AI_REVIEW off."""
    sends, _alerts = sent_emails
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    s, db, uid = _sender_with_real_db(tmp)
    s._oneshot_path = True
    result = s.generate_and_send(['parent@example.com'], _parsed(s), 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []


def test_oneshot_live_helper_skips_even_on_severe():
    """A 2.0 severe check is not a founder queue. Broken letters still
    hold via the safety gate (empty / clipped / truncated hero)."""
    s = DigestSender(None, "https://dailynest.io", mock.MagicMock(),
                     user_id="u-2")
    s._oneshot_path = True
    assert s._oneshot_live_skips_manual_park({}) is True
    assert s._oneshot_live_skips_manual_park(
        {'_check_verdict': 'clean'}) is True
    assert s._oneshot_live_skips_manual_park(
        {'_check_verdict': 'fixable'}) is True
    assert s._oneshot_live_skips_manual_park(
        {'_check_verdict': 'severe'}) is True
    s._oneshot_read_only = True
    assert s._oneshot_live_skips_manual_park(
        {'_check_verdict': 'clean'}) is True
    s._oneshot_path = False
    assert s._oneshot_live_skips_manual_park(
        {'_check_verdict': 'clean'}) is False


def test_oneshot_lede_strip_does_not_park(monkeypatch):
    """2.0: take out the calm sentence. Never park. No AI_REVIEW flag."""
    import oneshot_digest as od
    parsed = {
        'summary': 'Today looks like a quiet one. Enjoy the downtime!',
        'events': [], 'coming_up': [], 'items_to_bring': [],
        'action_items': [{
            'task': 'Cancel KSD spot (fee $100)',
            'deadline': '2026-08-16',
        }],
    }
    assert od.maybe_strip_oneshot_lede(parsed, today_iso='2026-08-16') is True
    assert 'quiet' not in (parsed.get('summary') or '').lower()
    assert 'downtime' not in (parsed.get('summary') or '').lower()


def test_oneshot_lede_strip_runs_without_ai_review_flag(monkeypatch):
    """2.0 always strips a calm lede. The 1.0 flag is not the gate."""
    import oneshot_digest as od
    parsed = {
        'summary': 'Today looks like a quiet one. Enjoy the downtime!',
        'events': [], 'coming_up': [], 'items_to_bring': [],
        'action_items': [{'task': 'Fee $100', 'deadline': '2026-08-16'}],
    }
    assert od.maybe_strip_oneshot_lede(parsed, today_iso='2026-08-16') is True
    assert 'quiet one' not in parsed['summary']


def test_oneshot_lede_strip_failed_does_not_hold(monkeypatch):
    """If the sentence will not come out, 2.0 still does not park."""
    import oneshot_digest as od
    monkeypatch.setattr(gate, 'strip_calm_lede',
                        lambda _pd, force=False: False)
    parsed = {
        'summary': 'Today looks like a quiet one. Enjoy the downtime!',
        'events': [],
        'action_items': [{'task': 'Fee $100', 'deadline': '2026-08-16'}],
    }
    assert od.maybe_strip_oneshot_lede(parsed, today_iso='2026-08-16') is False
    assert parsed.get('_check_verdict') is None
    s = DigestSender(None, "https://dailynest.io", mock.MagicMock(),
                     user_id="u-2")
    s._oneshot_path = True
    parsed['_check_verdict'] = 'clean'
    assert s._oneshot_live_skips_manual_park(parsed) is True


def test_flag_on_oneshot_shadow_sends(tmp, monkeypatch, sent_emails):
    """A 2.0 shadow is not a family waiting-room park either."""
    sends, _alerts = sent_emails
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    s, db, uid = _sender_with_real_db(tmp)
    s._oneshot_path = True
    s._oneshot_read_only = True
    parsed = _parsed(s)
    parsed['_check_verdict'] = 'clean'
    result = s.generate_and_send(['parent@example.com'], parsed, 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []


def test_flag_on_reviewed_skips_park_and_sends(tmp, monkeypatch, sent_emails):
    """ON + reviewed marker: no park, the digest sends immediately."""
    sends, alerts = sent_emails
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    s, db, uid = _sender_with_real_db(tmp)
    s._presend_ai_review_completed = True
    result = s.generate_and_send(['parent@example.com'], _parsed(s), 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []


def test_flag_on_reviewed_but_hold_flag_off_sends_normally(
        tmp, monkeypatch, sent_emails):
    """SEND_HOLD off entirely: the skip logic is inert, normal send."""
    sends, alerts = sent_emails
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    s, db, uid = _sender_with_real_db(tmp)
    s._presend_ai_review_completed = True
    result = s.generate_and_send(['parent@example.com'], _parsed(s), 3)
    assert result is True
    assert len(sends) == 1


# ------------------------------------------------- marker stamping rules

def _run_prerender(tmp, monkeypatch, client):
    monkeypatch.setenv('FIRST_DIGEST_AI_REVIEW_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_AUTOFIX_ENABLED', '1')
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    monkeypatch.setattr(gate, '_build_first_digest_review_client',
                        lambda: client)
    s, db, uid = _sender_with_real_db(tmp)
    parsed = _parsed(s)
    gate.run_first_digest_review_with_autofix(
        db, uid, s, parsed, 3, user_email='parent@example.com')
    return s, db, uid


def test_marker_set_on_clean_review(tmp, monkeypatch):
    s, db, uid = _run_prerender(tmp, monkeypatch,
                                _FakeClient('{"findings": []}'))
    assert getattr(s, '_presend_ai_review_completed', False) is True
    # The stash was written (empty leftovers = ran clean).
    with gate._FIRST_DIGEST_AI_STASH_LOCK:
        assert uid in gate._FIRST_DIGEST_AI_STASH


def test_marker_set_when_flag_only_leftovers(tmp, monkeypatch):
    """Hide/flag leftovers still stamp the marker and send. Parking them
    just emails the founder (Anne / Josh, 2026-08-16)."""
    s, db, uid = _run_prerender(tmp, monkeypatch, _FakeClient(_ONE_FINDING))
    assert getattr(s, '_presend_ai_review_completed', False) is True
    carried = getattr(s, '_presend_ai_leftovers', None)
    assert carried and len(carried) == 1
    assert gate._leftover_parks_for_review(carried[0]) is False


def test_marker_not_set_when_hold_leftover(tmp, monkeypatch):
    """A leftover HOLD (wrong family) does not earn the skip."""
    hold = ('{"findings": [{"message": "This briefing is for the wrong '
            'family.", "action": "hold"}]}')
    s, db, uid = _run_prerender(tmp, monkeypatch, _FakeClient(hold))
    assert getattr(s, '_presend_ai_review_completed', False) is False
    carried = getattr(s, '_presend_ai_leftovers', None)
    assert carried and any(gate._leftover_parks_for_review(f)
                           for f in carried)


@pytest.mark.parametrize('reply', [
    '[]',                                              # bare empty list
    ('[{"message": "Wrong kid on the soccer row", '
     '"action": "flag_only"}]'),                       # bare list, REAL finding
    '"I could not review this digest"',                # bare string
    '{"notes": "wrong kid on row 2"}',                 # dict, no findings key
    '{"findings": "wrong kid on row 2"}',              # findings not a list
])
def test_marker_not_set_on_wrong_shape_reply(tmp, monkeypatch, reply):
    """Review finding 1 (BLOCKER): valid JSON of the wrong shape used to
    fall through as ZERO findings — a send authorization that could
    discard a real wrong-kid finding. Wrong shape = unreadable = park."""
    s, db, uid = _run_prerender(tmp, monkeypatch, _FakeClient(reply))
    assert getattr(s, '_presend_ai_review_completed', False) is False


def test_marker_not_set_on_call_failure(tmp, monkeypatch):
    """Brownout: no model verdict = not reviewed = the digest will park."""
    s, db, uid = _run_prerender(
        tmp, monkeypatch, _FakeClient(raise_exc=RuntimeError('spend cap')))
    assert getattr(s, '_presend_ai_review_completed', False) is False


def test_marker_not_set_on_unreadable_verdict(tmp, monkeypatch):
    """The model replied but we could not read what it found — that is not
    a completed review (parse_failed marker from digest_spotcheck)."""
    s, db, uid = _run_prerender(
        tmp, monkeypatch, _FakeClient('utter garbage, not JSON'))
    assert getattr(s, '_presend_ai_review_completed', False) is False


def test_marker_not_set_when_no_client(tmp, monkeypatch):
    monkeypatch.setenv('FIRST_DIGEST_AI_REVIEW_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_AUTOFIX_ENABLED', '1')
    monkeypatch.setattr(gate, '_build_first_digest_review_client',
                        lambda: None)
    s, db, uid = _sender_with_real_db(tmp)
    gate.run_first_digest_review_with_autofix(
        db, uid, s, _parsed(s), 3, user_email='parent@example.com')
    assert getattr(s, '_presend_ai_review_completed', False) is False


def test_model_override_reaches_the_call(tmp, monkeypatch):
    monkeypatch.setenv('PRESEND_REVIEW_MODEL', 'claude-opus-4-7')
    client = _FakeClient('{"findings": []}')
    _run_prerender(tmp, monkeypatch, client)
    assert client.last_kwargs['model'] == 'claude-opus-4-7'
    # Opus-class models must not receive the temperature kwarg.
    assert 'temperature' not in client.last_kwargs


def test_model_default_reaches_the_call(tmp, monkeypatch):
    client = _FakeClient('{"findings": []}')
    _run_prerender(tmp, monkeypatch, client)
    assert client.last_kwargs['model'] == REVIEW_MODEL


# ------------------------------- gate consumption on NON-first sends

def test_leftovers_flow_to_gate_on_regular_send(tmp, monkeypatch,
                                                sent_emails):
    """Flag ON: hide/flag leftovers are consumed quietly — send, no
    founder alert. Parking them was the noisy class."""
    sends, alerts = sent_emails
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    s, db, uid = _sender_with_real_db(tmp)
    gate.stash_first_digest_ai_findings(
        uid, [_leftover_finding('Wrong kid on the picnic row.')])
    result = gate.evaluate_and_act(
        db=db, user_id=uid, html='<div>digest</div>', text_body='digest',
        subject='Today', parsed_data=_parsed(s),
        recipients=['parent@example.com'])
    assert result['action'] == 'send'
    ids = [f.check_id for f in result['findings']]
    assert 'presend_ai_review' not in ids
    assert 'first_digest_ai_review' not in ids
    assert alerts == []
    with gate._FIRST_DIGEST_AI_STASH_LOCK:
        assert uid not in gate._FIRST_DIGEST_AI_STASH


def test_hold_leftovers_do_not_alert_on_regular_send(tmp, monkeypatch,
                                                     sent_emails):
    """A leftover HOLD is consumed quietly. Nobody works it."""
    sends, alerts = sent_emails
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    s, db, uid = _sender_with_real_db(tmp)
    gate.stash_first_digest_ai_findings(
        uid, [_park_leftover_finding('This briefing is for the wrong family.')])
    result = gate.evaluate_and_act(
        db=db, user_id=uid, html='<div>digest</div>', text_body='digest',
        subject='Today', parsed_data=_parsed(s),
        recipients=['parent@example.com'])
    assert result['action'] == 'send'
    ids = [f.check_id for f in result['findings']]
    assert 'presend_ai_review' not in ids
    assert alerts == []
    with gate._FIRST_DIGEST_AI_STASH_LOCK:
        assert uid not in gate._FIRST_DIGEST_AI_STASH


def test_leftovers_do_not_hold_under_strict(tmp, monkeypatch, sent_emails):
    """Leftovers are not a waiting-room hold, even in strict mode."""
    sends, alerts = sent_emails
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    monkeypatch.setenv('DIGEST_GATE_STRICT', '1')
    s, db, uid = _sender_with_real_db(tmp)
    gate.stash_first_digest_ai_findings(uid, [_park_leftover_finding()])
    result = gate.evaluate_and_act(
        db=db, user_id=uid, html='<div>digest</div>', text_body='digest',
        subject='Today', parsed_data=_parsed(s),
        recipients=['parent@example.com'])
    assert result['action'] == 'send'


def test_clean_stash_consumed_no_alert(tmp, monkeypatch, sent_emails):
    sends, alerts = sent_emails
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    s, db, uid = _sender_with_real_db(tmp)
    gate.stash_first_digest_ai_findings(uid, [])
    result = gate.evaluate_and_act(
        db=db, user_id=uid, html='<div>digest</div>', text_body='digest',
        subject='Today', parsed_data=_parsed(s),
        recipients=['parent@example.com'])
    assert result['action'] == 'send'
    assert alerts == []
    with gate._FIRST_DIGEST_AI_STASH_LOCK:
        assert uid not in gate._FIRST_DIGEST_AI_STASH


def test_flag_off_stash_not_consumed_on_regular_send(tmp, monkeypatch,
                                                     sent_emails):
    """OFF = byte-identical: the pre-2026-08-16 behavior (stash ignored on
    non-first sends) is preserved."""
    sends, alerts = sent_emails
    s, db, uid = _sender_with_real_db(tmp)
    gate.stash_first_digest_ai_findings(uid, [_leftover_finding()])
    result = gate.evaluate_and_act(
        db=db, user_id=uid, html='<div>digest</div>', text_body='digest',
        subject='Today', parsed_data=_parsed(s),
        recipients=['parent@example.com'])
    assert result['action'] == 'send'
    assert 'presend_ai_review' not in [f.check_id for f in result['findings']]
    assert alerts == []
    with gate._FIRST_DIGEST_AI_STASH_LOCK:
        assert uid in gate._FIRST_DIGEST_AI_STASH


def test_first_digest_branch_consumes_quietly(tmp, monkeypatch, sent_emails):
    """A FIRST digest still consumes via the first-digest branch, never
    the presend one, and leftovers do not become findings."""
    sends, alerts = sent_emails
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_REVIEW_ENABLED', '1')
    s, db, uid = _sender_with_real_db(tmp)
    gate.stash_first_digest_ai_findings(uid, [_park_leftover_finding()])
    result = gate.evaluate_and_act(
        db=db, user_id=uid, html='<div>digest</div>', text_body='digest',
        subject='Today', parsed_data=_parsed(s),
        recipients=['parent@example.com'],
        trigger_source=gate.FIRST_DIGEST_SENTINEL)
    ids = [f.check_id for f in result['findings']]
    assert 'first_digest_ai_review' not in ids
    assert 'presend_ai_review' not in ids


def test_gate_disabled_still_sends(tmp, monkeypatch, sent_emails):
    """Waiting room is cut even if the safety gate is off."""
    sends, _alerts = sent_emails
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    monkeypatch.setenv('DIGEST_SAFETY_GATE_ENABLED', '0')
    s, db, uid = _sender_with_real_db(tmp)
    s._presend_ai_review_completed = True
    result = s.generate_and_send(['parent@example.com'], _parsed(s), 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []


def test_sender_carried_leftovers_beat_the_stash(tmp, monkeypatch,
                                                 sent_emails):
    """Review finding 4: the gate prefers THIS run's leftovers off the
    sender over the shared per-user stash (which a racing same-user run
    could have overwritten), and pops the stale stash copy."""
    sends, alerts = sent_emails
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    s, db, uid = _sender_with_real_db(tmp)
    # A racing run's stale copy sits in the stash...
    gate.stash_first_digest_ai_findings(
        uid, [_leftover_finding('STALE finding from another run.')])
    # ...but THIS run carries a hold leftover.
    result = gate.evaluate_and_act(
        db=db, user_id=uid, html='<div>digest</div>', text_body='digest',
        subject='Today', parsed_data=_parsed(s),
        recipients=['parent@example.com'],
        presend_ai_leftovers=[_park_leftover_finding('THIS run finding.')])
    assert result['action'] == 'send'
    msgs = [f.message for f in result['findings']
            if f.check_id == 'presend_ai_review']
    assert msgs == []
    # The stale stash copy was popped so it cannot alert a second time.
    with gate._FIRST_DIGEST_AI_STASH_LOCK:
        assert uid not in gate._FIRST_DIGEST_AI_STASH


# ------------------------------------------------ end-to-end (reviewed)

def test_end_to_end_reviewed_clean_sends_without_park(tmp, monkeypatch,
                                                      sent_emails):
    """The full loop main.py drives: pre-render review runs clean ->
    marker stamped -> gate consumes the empty stash -> park skipped ->
    customer send goes out. Zero human involvement."""
    sends, alerts = sent_emails
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    monkeypatch.setenv('AI_REVIEW_ALL_DIGESTS_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_REVIEW_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_AUTOFIX_ENABLED', '1')
    monkeypatch.setattr(gate, '_build_first_digest_review_client',
                        lambda: _FakeClient('{"findings": []}'))
    s, db, uid = _sender_with_real_db(tmp)
    parsed = _parsed(s)
    assert gate.should_run_pre_render_review(None) is True
    gate.run_first_digest_review_with_autofix(
        db, uid, s, parsed, 3, user_email='parent@example.com')
    result = s.generate_and_send(['parent@example.com'], parsed, 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []


def test_end_to_end_brownout_sends(tmp, monkeypatch, sent_emails):
    """The review could not run. The waiting room is still cut. Send."""
    sends, alerts = sent_emails
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    monkeypatch.setenv('AI_REVIEW_ALL_DIGESTS_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_REVIEW_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_AUTOFIX_ENABLED', '1')
    monkeypatch.setattr(
        gate, '_build_first_digest_review_client',
        lambda: _FakeClient(raise_exc=RuntimeError('spend cap')))
    s, db, uid = _sender_with_real_db(tmp)
    parsed = _parsed(s)
    gate.run_first_digest_review_with_autofix(
        db, uid, s, parsed, 3, user_email='parent@example.com')
    result = s.generate_and_send(['parent@example.com'], parsed, 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []


def test_end_to_end_flag_only_leftovers_send_without_park(
        tmp, monkeypatch, sent_emails):
    """The review found something it could not hide -> look-and-fix
    already ran, so send. Do not park. Do not ding the founder about
    the leftover (Anne / Josh, 2026-08-16)."""
    sends, alerts = sent_emails
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    monkeypatch.setenv('AI_REVIEW_ALL_DIGESTS_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_REVIEW_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_AUTOFIX_ENABLED', '1')
    monkeypatch.setattr(gate, '_build_first_digest_review_client',
                        lambda: _FakeClient(_ONE_FINDING))
    s, db, uid = _sender_with_real_db(tmp)
    parsed = _parsed(s)
    gate.run_first_digest_review_with_autofix(
        db, uid, s, parsed, 3, user_email='parent@example.com')
    result = s.generate_and_send(['parent@example.com'], parsed, 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []
    assert not any('dated soccer item' in a['body'] for a in alerts)


# ---------------------------------------------- look and fix (hide #N / hold)


def _persist_event(db, uid, parsed, title, child, date):
    eid = db.add_pending_event(
        event_id=str(uuid.uuid4()), title=title, start_time=date,
        all_day=True, child_name=child, user_id=uid)
    ev = {'title': title, 'child': child, 'date': date, 'event_id': eid}
    parsed['events'].append(ev)
    return eid, ev


def _persist_action(db, uid, parsed, task, child, deadline):
    aid = db.add_action_item(
        item_id=str(uuid.uuid4()), task=task, user_id=uid,
        deadline=deadline, urgency='low', child_name=child,
        source_email_id='', item_type='action')
    item = {'task': task, 'child': child, 'deadline': deadline,
            '_action_id': aid}
    parsed['action_items'].append(item)
    return aid, item


def test_off_prompt_has_no_line_numbers_or_hold(monkeypatch):
    from digest_spotcheck import (
        FIRST_DIGEST_RUBRIC, _LOOK_AND_FIX_ADDENDUM, review_first_digest,
    )
    client = _FakeClient('{"findings": []}')
    parsed = {'events': [{'title': 'Picnic', 'date': '2026-08-20',
                          'child': 'Emma'}],
              'action_items': [], 'coming_up': [], 'items_to_bring': []}
    review_first_digest(client, 'digest text', [], parsed_data=parsed)
    prompt = client.calls[0]['messages'][0]['content']
    assert FIRST_DIGEST_RUBRIC in prompt
    assert _LOOK_AND_FIX_ADDENDUM not in prompt
    assert '#1 EVENT' not in prompt
    assert parsed['events'][0].get('_fd_line') is None


def test_on_prompt_numbers_lines_and_teaches_hold(monkeypatch):
    from digest_spotcheck import _LOOK_AND_FIX_ADDENDUM, review_first_digest
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    client = _FakeClient('{"findings": []}')
    parsed = {'events': [{'title': 'Picnic', 'date': '2026-08-20',
                          'child': 'Emma'}],
              'action_items': [], 'coming_up': [], 'items_to_bring': []}
    review_first_digest(client, 'digest text', [], parsed_data=parsed)
    prompt = client.calls[0]['messages'][0]['content']
    assert _LOOK_AND_FIX_ADDENDUM in prompt
    assert '#1 EVENT' in prompt
    assert parsed['events'][0]['_fd_line'] == 1
    assert 'do NOT hold' in prompt
    assert 'wrong family' in prompt


def test_hide_by_line_takes_one_twin(tmp, monkeypatch):
    """Two same-title rows. Hide #2. The other copy stays."""
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_REVIEW_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_AUTOFIX_ENABLED', '1')
    s, db, uid = _sender_with_real_db(tmp)
    parsed = _parsed(s)
    parsed['events'] = []
    eid_keep, ev_keep = _persist_event(
        db, uid, parsed, 'OWSC July Newsletter', 'Family', '2026-08-15')
    eid_twin, ev_twin = _persist_event(
        db, uid, parsed, 'OWSC July Newsletter', 'Family', '2026-08-16')
    ev_keep['_fd_line'] = 1
    ev_twin['_fd_line'] = 2
    f = _leftover_finding('The July newsletter is listed twice.')
    v = {'message': f.message, 'action': 'hide', 'kind': 'event',
         'title': 'OWSC July Newsletter', 'line': 2, 'date': '', 'kid': ''}
    applied, leftover = gate.apply_first_digest_fixes(
        db, uid, [f], [v], parsed, children=[])
    assert leftover == []
    assert applied[0]['action'] == 'hide'
    assert ev_keep in parsed['events']
    assert ev_twin not in parsed['events']
    with db._connection() as conn:
        keep = conn.execute(
            'SELECT hidden_at FROM pending_events WHERE event_id = ?',
            (eid_keep,)).fetchone()
        twin = conn.execute(
            'SELECT hidden_at, hidden_reason FROM pending_events '
            'WHERE event_id = ?', (eid_twin,)).fetchone()
    assert keep[0] is None
    assert twin[0] is not None
    assert twin[1] == 'first_digest_ai_review'


def test_off_hide_by_line_does_not_guess_a_twin(tmp, monkeypatch):
    """Flag OFF: a line number is ignored, same-title twins stay
    ambiguous, nothing is hidden."""
    s, db, uid = _sender_with_real_db(tmp)
    parsed = _parsed(s)
    parsed['events'] = []
    eid_a, ev_a = _persist_event(
        db, uid, parsed, 'OWSC July Newsletter', 'Family', '2026-08-15')
    eid_b, ev_b = _persist_event(
        db, uid, parsed, 'OWSC July Newsletter', 'Family', '2026-08-16')
    ev_a['_fd_line'] = 1
    ev_b['_fd_line'] = 2
    f = _leftover_finding('twice')
    v = {'message': f.message, 'action': 'hide', 'kind': 'event',
         'title': 'OWSC July Newsletter', 'line': 2, 'date': '', 'kid': ''}
    applied, leftover = gate.apply_first_digest_fixes(
        db, uid, [f], [v], parsed, children=[])
    assert applied == []
    assert leftover == [f]
    assert ev_a in parsed['events'] and ev_b in parsed['events']
    with db._connection() as conn:
        n = conn.execute(
            'SELECT count(*) FROM pending_events '
            'WHERE hidden_at IS NOT NULL').fetchone()[0]
    assert n == 0
    assert eid_a and eid_b


def test_hide_both_twins_keeps_one(tmp, monkeypatch):
    """Hide #1 and hide #2 of the same title. The last copy stays."""
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    s, db, uid = _sender_with_real_db(tmp)
    parsed = _parsed(s)
    parsed['events'] = []
    eid_a, ev_a = _persist_event(
        db, uid, parsed, 'OWSC July Newsletter', 'Family', '2026-08-15')
    eid_b, ev_b = _persist_event(
        db, uid, parsed, 'OWSC July Newsletter', 'Family', '2026-08-16')
    ev_a['_fd_line'] = 1
    ev_b['_fd_line'] = 2
    f1 = _leftover_finding('duplicate newsletter')
    f2 = _leftover_finding('the other copy')
    v1 = {'message': f1.message, 'action': 'hide', 'kind': 'event',
          'title': 'OWSC July Newsletter', 'line': 1, 'date': '', 'kid': ''}
    v2 = {'message': f2.message, 'action': 'hide', 'kind': 'event',
          'title': 'OWSC July Newsletter', 'line': 2, 'date': '', 'kid': ''}
    applied, leftover = gate.apply_first_digest_fixes(
        db, uid, [f1, f2], [v1, v2], parsed, children=[])
    assert leftover == []
    assert len(applied) == 1
    assert applied[0]['action'] == 'hide'
    assert len(parsed['events']) == 1
    with db._connection() as conn:
        hidden = conn.execute(
            'SELECT count(*) FROM pending_events '
            'WHERE hidden_at IS NOT NULL').fetchone()[0]
        visible = conn.execute(
            'SELECT count(*) FROM pending_events '
            'WHERE hidden_at IS NULL').fetchone()[0]
    assert hidden == 1
    assert visible == 1
    assert eid_a and eid_b


def test_serious_hold_verdict_sends(tmp, monkeypatch, sent_emails):
    """A leftover HOLD does not park. Nobody works the waiting room."""
    sends, _alerts = sent_emails
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    monkeypatch.setenv('AI_REVIEW_ALL_DIGESTS_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_REVIEW_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_AUTOFIX_ENABLED', '1')
    hold = ('{"findings": [{"message": "This briefing is for the wrong '
            'family.", "action": "hold"}]}')
    monkeypatch.setattr(gate, '_build_first_digest_review_client',
                        lambda: _FakeClient(hold))
    s, db, uid = _sender_with_real_db(tmp)
    parsed = _parsed(s)
    gate.run_first_digest_review_with_autofix(
        db, uid, s, parsed, 3, user_email='parent@example.com')
    assert getattr(s, '_presend_ai_review_completed', False) is False
    result = s.generate_and_send(['parent@example.com'], parsed, 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []


def test_lede_floor_strips_and_sends(tmp, monkeypatch, sent_emails):
    """Opening says enjoy the downtime; a $100 cancel is due today.
    Strip the calm sentence and send. Do not park."""
    sends, _alerts = sent_emails
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    monkeypatch.setenv('AI_REVIEW_ALL_DIGESTS_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_REVIEW_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_AUTOFIX_ENABLED', '1')
    monkeypatch.setattr(gate, '_build_first_digest_review_client',
                        lambda: _FakeClient('{"findings": []}'))
    s, db, uid = _sender_with_real_db(tmp)
    today = s._v2_now_local().strftime('%Y-%m-%d')
    parsed = {
        'summary': 'Today looks like a quiet one. Enjoy the downtime!',
        'events': [], 'coming_up': [], 'items_to_bring': [],
        'schedule_changes': [], 'action_items': [],
    }
    _persist_action(
        db, uid, parsed,
        'Cancel KSD spot before August 15 (cancellation fee $100; '
        'no refunds starting August 16)',
        'Family', today)
    gate.run_first_digest_review_with_autofix(
        db, uid, s, parsed, 3, user_email='betty@example.com')
    assert 'quiet' not in (parsed.get('summary') or '').lower()
    assert 'downtime' not in (parsed.get('summary') or '').lower()
    assert getattr(s, '_presend_ai_review_completed', False) is True
    result = s.generate_and_send(['betty@example.com'], parsed, 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []


def test_lede_hold_verdict_is_stripped_not_parked(
        tmp, monkeypatch, sent_emails):
    """Model says hold for the relax-over-$100 case. We strip and send."""
    sends, _alerts = sent_emails
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    monkeypatch.setenv('AI_REVIEW_ALL_DIGESTS_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_REVIEW_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_AUTOFIX_ENABLED', '1')
    hold = ('{"findings": [{"message": "Opening says enjoy the downtime '
            'over a $100 cancel due today.", "action": "hold"}]}')
    monkeypatch.setattr(gate, '_build_first_digest_review_client',
                        lambda: _FakeClient(hold))
    s, db, uid = _sender_with_real_db(tmp)
    today = s._v2_now_local().strftime('%Y-%m-%d')
    parsed = {
        'summary': 'Today looks like a quiet one. Enjoy the downtime!',
        'events': [], 'coming_up': [], 'items_to_bring': [],
        'schedule_changes': [], 'action_items': [],
    }
    _persist_action(
        db, uid, parsed,
        'Cancel KSD spot (cancellation fee $100; no refunds)',
        'Family', today)
    gate.run_first_digest_review_with_autofix(
        db, uid, s, parsed, 3, user_email='betty@example.com')
    assert getattr(s, '_presend_ai_review_completed', False) is True
    result = s.generate_and_send(['betty@example.com'], parsed, 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []


def test_lede_strip_failed_still_sends(tmp, monkeypatch, sent_emails):
    """If the calm sentence cannot be removed, still send. No waiting room."""
    sends, _alerts = sent_emails
    monkeypatch.setenv('SEND_HOLD_FOR_REVIEW_ENABLED', '1')
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    monkeypatch.setenv('AI_REVIEW_ALL_DIGESTS_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_REVIEW_ENABLED', '1')
    monkeypatch.setenv('FIRST_DIGEST_AI_AUTOFIX_ENABLED', '1')
    monkeypatch.setattr(gate, '_build_first_digest_review_client',
                        lambda: _FakeClient('{"findings": []}'))
    monkeypatch.setattr(gate, 'strip_calm_lede', lambda _pd: False)
    s, db, uid = _sender_with_real_db(tmp)
    today = s._v2_now_local().strftime('%Y-%m-%d')
    parsed = {
        'summary': 'Today looks like a quiet one. Enjoy the downtime!',
        'events': [], 'coming_up': [], 'items_to_bring': [],
        'schedule_changes': [], 'action_items': [],
    }
    _persist_action(
        db, uid, parsed,
        'Cancel KSD spot (fee $100)',
        'Family', today)
    gate.run_first_digest_review_with_autofix(
        db, uid, s, parsed, 3, user_email='betty@example.com')
    assert getattr(s, '_presend_ai_review_completed', False) is False
    result = s.generate_and_send(['betty@example.com'], parsed, 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []


def test_strip_calm_lede_keeps_the_useful_sentence(monkeypatch):
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    parsed = {
        'summary': 'Today looks like a quiet one. Soccer is at 3.',
    }
    assert gate.strip_calm_lede(parsed) is True
    assert parsed['summary'] == 'Soccer is at 3.'


def test_strip_calm_lede_off_does_not_touch(monkeypatch):
    parsed = {
        'summary': 'Today looks like a quiet one. Enjoy the downtime!',
    }
    assert gate.strip_calm_lede(parsed) is False
    assert 'quiet one' in parsed['summary']


def test_lede_floor_off_does_not_hold(tmp, monkeypatch):
    parsed = {
        'summary': 'Today looks like a quiet one. Enjoy the downtime!',
        'events': [], 'action_items': [{
            'task': 'Cancel KSD spot (fee $100)', 'deadline': '2026-08-16',
        }],
    }
    assert gate.lede_contradicts_urgent(
        'enjoy the downtime', parsed, today='2026-08-16') is False


def test_off_hold_action_is_flag_only(monkeypatch):
    from digest_spotcheck import review_first_digest
    client = _FakeClient(
        '{"findings": [{"message": "Opening fights the list.", '
        '"action": "hold"}]}')
    _f, verdicts, _u = review_first_digest(
        client, 'digest', [], parsed_data={'events': [], 'action_items': []})
    assert verdicts[0]['action'] == 'flag_only'


def _explosion():
    return Finding(
        check_id='title_explosion', layer='pre_send',
        severity='catastrophic',
        message=('The row "submit overdue health enrollment to breck school" '
                 'appears 3 times in one section on the same date — an '
                 'unfolded duplicate explosion.'),
        can_pre_send=True)


def _size_warn():
    return Finding(
        check_id='size_warn', layer='pre_send', severity='major',
        message='Final HTML is 71,568 bytes — past the renderer\'s own budget.',
        can_pre_send=True)


def _clipped():
    return Finding(
        check_id='gmail_clip', layer='pre_send', severity='catastrophic',
        message='Final HTML is past the hard-fit ceiling.',
        can_pre_send=True)


def test_flag_off_title_explosion_still_holds(tmp, monkeypatch, sent_emails):
    """OFF = byte-identical: the safety gate still parks an explosion."""
    sends, alerts = sent_emails
    s, db, uid = _sender_with_real_db(tmp)
    monkeypatch.setattr(gate, 'run_checks', lambda html, pd: [_explosion()])
    result = s.generate_and_send(['parent@example.com'], _parsed(s), 3)
    assert result is True
    assert sends == []
    assert len(db.list_held_digests(status='held', limit=10)) == 1
    assert alerts and 'HELD a digest' in alerts[0]['subject']


def test_flag_on_title_explosion_sends_quietly(tmp, monkeypatch, sent_emails):
    """Betty 2026-08-17: three copies of one to-do is not a founder queue."""
    sends, alerts = sent_emails
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    s, db, uid = _sender_with_real_db(tmp)
    monkeypatch.setattr(
        gate, 'run_checks', lambda html, pd: [_explosion(), _size_warn()])
    result = s.generate_and_send(['parent@example.com'], _parsed(s), 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []
    assert alerts == []


def test_flag_on_gmail_clip_still_holds(tmp, monkeypatch, sent_emails):
    """1.0: a letter that will arrive cut off still stops, even when
    2.0 is on for other families."""
    sends, alerts = sent_emails
    monkeypatch.setenv('AI_REVIEW_REPLACES_HOLD', '1')
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    s, db, uid = _sender_with_real_db(tmp)
    monkeypatch.setattr(gate, 'run_checks', lambda html, pd: [_clipped()])
    result = s.generate_and_send(['parent@example.com'], _parsed(s), 3)
    assert result is True
    assert sends == []
    assert len(db.list_held_digests(status='held', limit=10)) == 1
    assert alerts and 'HELD a digest' in alerts[0]['subject']


def test_oneshot_live_title_explosion_sends_without_ai_review_flag(
        tmp, monkeypatch, sent_emails):
    """Betty 2026-08-19: 2.0 does not wait on AI_REVIEW_REPLACES_HOLD
    to send a duplicate/fat letter."""
    sends, alerts = sent_emails
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    s, db, uid = _sender_with_real_db(tmp, email='bettyojones@gmail.com')
    monkeypatch.setattr(
        gate, 'run_checks', lambda html, pd: [_explosion(), _size_warn()])
    result = s.generate_and_send(['bettyojones@gmail.com'], _parsed(s), 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []
    assert alerts == []


def test_oneshot_live_gmail_clip_sends(
        tmp, monkeypatch, sent_emails):
    """2.0 never waits. Hide what we can, then send. No founder tap."""
    sends, alerts = sent_emails
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    s, db, uid = _sender_with_real_db(tmp, email='bettyojones@gmail.com')
    db.create_held_digest(
        user_id=uid, user_email='bettyojones@gmail.com',
        reasons='["gmail_clip leftover"]', html='<div>old</div>',
        subject='Yesterday')
    monkeypatch.setattr(gate, 'run_checks', lambda html, pd: [_clipped()])
    result = s.generate_and_send(['bettyojones@gmail.com'], _parsed(s), 3)
    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held', limit=10) == []
    assert alerts == []
