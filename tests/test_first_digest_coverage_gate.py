"""First-digest camp/school coverage gate (founder directive 2026-08-03).

Graduates digest_qa_checks.check_camp_coverage into digest_safety_gate.py's
pre-send gate, scoped ONLY to a user's actual FIRST digest (identified since
2026-08-04 by the TRUE predicate — no prior digest_history row, threaded as
gate.FIRST_DIGEST_SENTINEL by main._first_send_gate_sentinel; the old
digest_jobs trigger-source proxy is retired — it would silently never fire
once the first real send arrives as scheduled/catch_up under
FIRST_DIGEST_ON_SCHEDULE_ENABLED). Everything else in the gate — every other
check, the catastrophic/major/alert tiers, strict mode, holds, releases,
the ALERT-never-holds rule — is untouched; this file proves the NEW wiring
is additive and narrowly scoped, and that the flag OFF is byte-identical.

House rules under test (same as test_digest_safety_gate.py):
  - fail-open everywhere: an error in the new check path must never block
    a send.
  - default OFF: FIRST_DIGEST_COVERAGE_GATE_ENABLED unset must be a no-op.
  - maps to the EXISTING major tier: no new hold mechanism was invented, so
    (per this codebase's win-back-window default) it only actually HOLDS
    when DIGEST_GATE_STRICT is also on — same as any other major finding.
"""

import json
import os
import shutil
import sys
import tempfile
from datetime import timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import digest_safety_gate as gate
from digest_sender import DigestSender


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


def _healthy_parsed(s):
    """A clean, unrelated digest — no camp mention at all."""
    today = s._v2_now_local()
    near = (today + timedelta(days=2)).strftime('%Y-%m-%d')
    return {
        'summary': 'A quiet week ahead.',
        'events': [
            {'title': 'Soccer Practice', 'date': near, 'child': 'Emma'},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': [],
    }


def _covered_parsed(s):
    """Same shape, but the event actually names Emma's camp."""
    today = s._v2_now_local()
    near = (today + timedelta(days=2)).strftime('%Y-%m-%d')
    return {
        'summary': 'Camp week.',
        'events': [
            {'title': 'Camp Ramapo swim session', 'date': near, 'child': 'Emma'},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': [],
    }


@pytest.fixture
def sent_emails(monkeypatch):
    """Capture all customer sends AND all founder alerts (same idiom as
    test_digest_safety_gate.py)."""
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


def _strict_first_digest_env(monkeypatch):
    """The two envs this feature needs to actually HOLD: the new gate flag,
    plus strict mode (majors only hold under strict — this feature invents
    no new hold mechanism, see module docstring)."""
    monkeypatch.setenv('FIRST_DIGEST_COVERAGE_GATE_ENABLED', '1')
    monkeypatch.setenv('DIGEST_GATE_STRICT', '1')


# ===================================================== (a) zero coverage holds

def test_first_digest_zero_coverage_holds_and_names_kid_and_camp(
        tmp, monkeypatch, sent_emails):
    sends, alerts = sent_emails
    _strict_first_digest_env(monkeypatch)
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', camp='Camp Ramapo')
    parsed = _healthy_parsed(s)          # no mention of Ramapo anywhere
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    result = s.generate_and_send(['parent@example.com'], parsed, email_count=1)

    assert result is True, 'a held digest must not look like a pipeline failure'
    assert sends == [], 'zero-coverage first digest must be held, not sent'
    holds = db.list_held_digests(status='held')
    assert len(holds) == 1
    assert 'Emma' in (holds[0]['reasons'] or '')
    assert 'Camp Ramapo' in (holds[0]['reasons'] or '')
    assert len(alerts) == 1
    assert 'Emma' in alerts[0]['body']
    assert 'Camp Ramapo' in alerts[0]['body']


# ============================================== (b) some coverage -> sends

def test_first_digest_with_coverage_sends_normally(tmp, monkeypatch, sent_emails):
    sends, alerts = sent_emails
    _strict_first_digest_env(monkeypatch)
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', camp='Camp Ramapo')
    parsed = _covered_parsed(s)          # event names the camp
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    result = s.generate_and_send(['parent@example.com'], parsed, email_count=1)

    assert result is True
    assert len(sends) == 1, 'every kid with a camp on file has some coverage -> send'
    assert db.list_held_digests(status='held') == []


# ============================== (c) no camp on file never gates by itself

def test_kid_with_no_camp_on_file_never_gates(tmp, monkeypatch, sent_emails):
    sends, alerts = sent_emails
    _strict_first_digest_env(monkeypatch)
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Jack')             # no camp/school on file at all
    parsed = _healthy_parsed(s)
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    result = s.generate_and_send(['parent@example.com'], parsed, email_count=1)

    assert result is True
    assert len(sends) == 1, 'a kid with nothing on file has nothing to check coverage against'
    assert db.list_held_digests(status='held') == []


# ============================== (d) only a FIRST digest can hold on this

def test_regular_scheduled_digest_with_identical_gap_does_not_hold(
        tmp, monkeypatch, sent_emails):
    sends, alerts = sent_emails
    _strict_first_digest_env(monkeypatch)
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', camp='Camp Ramapo')
    parsed = _healthy_parsed(s)           # identical zero-coverage shape as (a)
    s._first_digest_gate_trigger_source = 'scheduled'   # NOT a first-digest trigger

    result = s.generate_and_send(['parent@example.com'], parsed, email_count=1)

    assert result is True
    assert len(sends) == 1, ('a regular daily send must never be gated on camp '
                             'coverage — this check is first-digest only')
    assert db.list_held_digests(status='held') == []


def test_no_trigger_source_set_behaves_like_a_regular_send(
        tmp, monkeypatch, sent_emails):
    """The default (no attribute set at all) — exactly what every existing
    caller of generate_and_send does today — must never trip this check."""
    sends, alerts = sent_emails
    _strict_first_digest_env(monkeypatch)
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', camp='Camp Ramapo')
    parsed = _healthy_parsed(s)
    # deliberately NOT setting s._first_digest_gate_trigger_source

    result = s.generate_and_send(['parent@example.com'], parsed, email_count=1)

    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held') == []


# ==================================== (e) flag OFF is byte-identical (KEY TEST)

def test_flag_off_is_byte_identical_even_with_first_digest_zero_coverage(
        tmp, monkeypatch, sent_emails):
    """The most important regression test: with the SAME zero-coverage,
    first-digest, strict-mode shape as test (a), leaving
    FIRST_DIGEST_COVERAGE_GATE_ENABLED unset must send normally — this new
    feature must not move a single byte of existing behavior while dark."""
    sends, alerts = sent_emails
    monkeypatch.delenv('FIRST_DIGEST_COVERAGE_GATE_ENABLED', raising=False)
    monkeypatch.setenv('DIGEST_GATE_STRICT', '1')
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', camp='Camp Ramapo')
    parsed = _healthy_parsed(s)
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    result = s.generate_and_send(['parent@example.com'], parsed, email_count=1)

    assert result is True
    assert len(sends) == 1, 'flag OFF must be a complete no-op'
    assert db.list_held_digests(status='held') == []
    assert alerts == []


@pytest.mark.parametrize('v', ['0', 'false', 'no', 'off', ''])
def test_flag_reader_off_values(monkeypatch, v):
    monkeypatch.setenv('FIRST_DIGEST_COVERAGE_GATE_ENABLED', v)
    assert gate.first_digest_coverage_gate_enabled() is False


def test_flag_reader_default_off(monkeypatch):
    monkeypatch.delenv('FIRST_DIGEST_COVERAGE_GATE_ENABLED', raising=False)
    assert gate.first_digest_coverage_gate_enabled() is False


@pytest.mark.parametrize('v', ['1', 'true', 'yes', 'on'])
def test_flag_reader_truthy_values(monkeypatch, v):
    monkeypatch.setenv('FIRST_DIGEST_COVERAGE_GATE_ENABLED', v)
    assert gate.first_digest_coverage_gate_enabled() is True


# ===================================================== (f) fails open on error

def test_children_lookup_error_fails_open(tmp, monkeypatch, sent_emails):
    sends, alerts = sent_emails
    _strict_first_digest_env(monkeypatch)
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', camp='Camp Ramapo')
    parsed = _healthy_parsed(s)
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    def boom(*a, **kw):
        raise RuntimeError('children table exploded')
    monkeypatch.setattr(db, 'get_user_children', boom)

    result = s.generate_and_send(['parent@example.com'], parsed, email_count=1)

    assert result is True
    assert len(sends) == 1, 'an internal error must fail open to a normal send'
    assert db.list_held_digests(status='held') == []


def test_check_function_itself_fails_open_returns_empty(tmp):
    """Unit-level: check_first_digest_camp_coverage never raises out."""
    from database import Database
    db = Database(db_path=os.path.join(tmp, 'unit.db'))
    uid = db.create_user('unit@example.com', 'g-unit', 'Unit')

    def boom(*a, **kw):
        raise RuntimeError('boom')
    db.get_user_children = boom
    assert gate.check_first_digest_camp_coverage(db, uid, {'events': []}) == []


def test_check_function_no_children_returns_empty(tmp):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 'unit2.db'))
    uid = db.create_user('unit2@example.com', 'g-unit2', 'Unit2')
    assert gate.check_first_digest_camp_coverage(db, uid, {'events': []}) == []


def test_check_function_kid_without_camp_never_gates(tmp):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 'unit3.db'))
    uid = db.create_user('unit3@example.com', 'g-unit3', 'Unit3')
    db.add_child(uid, 'Jack')   # no camp field
    assert gate.check_first_digest_camp_coverage(db, uid, {'events': []}) == []


def test_check_function_severity_is_major_and_check_id_namespaced(tmp):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 'unit4.db'))
    uid = db.create_user('unit4@example.com', 'g-unit4', 'Unit4')
    db.add_child(uid, 'Emma', camp='Camp Ramapo')
    findings = gate.check_first_digest_camp_coverage(db, uid, {'events': []})
    assert len(findings) == 1
    assert findings[0].severity == 'major'
    assert findings[0].check_id.startswith('first_digest_')
    assert findings[0].layer == 'pre_send'


# ================================= (g) alert wording differs from a generic hold

def _catastrophic_finding():
    from digest_qa_checks import Finding
    return Finding(check_id='title_explosion', layer='pre_send',
                   severity='catastrophic',
                   message='Same row rendered 5 times in Today.',
                   can_pre_send=True)


def test_first_digest_hold_alert_wording_differs_from_generic_hold(
        tmp, monkeypatch, sent_emails):
    """The generic catastrophic-hold alert reads 'instead of sending it' —
    a system-failure framing. The first-digest hold must NOT use that
    framing; it must read as a new-signup review, per founder directive."""
    sends, alerts = sent_emails
    _strict_first_digest_env(monkeypatch)
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', camp='Camp Ramapo')
    parsed = _healthy_parsed(s)
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    s.generate_and_send(['parent@example.com'], parsed, email_count=1)
    first_digest_alert = alerts[0]

    # A second, independent user hits the plain pre-existing catastrophic path.
    sends.clear()
    alerts.clear()
    monkeypatch.setattr(gate, 'run_checks',
                        lambda html, pd: [_catastrophic_finding()])
    s2, db2, uid2 = _sender_with_db(tmp, email='other@example.com', google_id='g-2')
    parsed2 = _healthy_parsed(s2)
    s2.generate_and_send(['other@example.com'], parsed2, email_count=1)
    generic_alert = alerts[0]

    assert 'instead of sending it' in generic_alert['body']
    assert 'instead of sending it' not in first_digest_alert['body']
    assert "FIRST digest" in first_digest_alert['body']
    assert "FIRST digest" not in generic_alert['body']
    assert 'new-signup quality check' in first_digest_alert['body']
    assert "NEW CUSTOMER'S FIRST digest" in first_digest_alert['subject']
    assert "NEW CUSTOMER'S FIRST digest" not in generic_alert['subject']


# ================================================= win-back default: send+alert

def test_winback_default_first_digest_gap_sends_with_alert_not_hold(
        tmp, monkeypatch, sent_emails):
    """Explicit pin of the documented tradeoff: with the flag ON but
    DIGEST_GATE_STRICT left at its default (OFF, win-back window), this
    maps to the gate's existing MAJOR tier exactly like any other major
    finding — it sends with a founder alert instead of holding. Only
    strict mode (or a future founder decision to escalate this specific
    check like the unfolded_source wall) makes it actually block."""
    sends, alerts = sent_emails
    monkeypatch.setenv('FIRST_DIGEST_COVERAGE_GATE_ENABLED', '1')
    monkeypatch.delenv('DIGEST_GATE_STRICT', raising=False)
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', camp='Camp Ramapo')
    parsed = _healthy_parsed(s)
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    result = s.generate_and_send(['parent@example.com'], parsed, email_count=1)

    assert result is True
    assert len(sends) == 1, 'win-back default: major-tier finding sends, not holds'
    assert db.list_held_digests(status='held') == []
    assert len(alerts) == 1
    assert 'Emma' in alerts[0]['body']


# ======================================== FIRST_DIGEST_SENTINEL (2026-08-04)
# The trigger-source frozenset is retired: the gate now keys on the sentinel
# main._first_send_gate_sentinel threads when the user has no prior
# digest_history row. Raw digest_jobs trigger sources — including the old
# five first-digest ones — must never trip the check on their own.

def test_sentinel_value_is_stable():
    assert gate.FIRST_DIGEST_SENTINEL == 'first_digest'


def test_trigger_source_frozenset_is_gone():
    assert not hasattr(gate, 'FIRST_DIGEST_TRIGGER_SOURCES')


@pytest.mark.parametrize('source', ['onboarding', 'connect_attach',
                                    'billing_success', 'onboarding_no_card',
                                    'initial_scan', 'scheduled', 'catch_up',
                                    'direct', 'manual', 'admin', 'week_ahead',
                                    None])
def test_raw_trigger_sources_never_equal_the_sentinel(source):
    assert source != gate.FIRST_DIGEST_SENTINEL


def test_raw_onboarding_source_no_longer_trips_the_gate(
        tmp, monkeypatch, sent_emails):
    """A raw trigger-source value (the old proxy) with the identical
    zero-coverage shape as test (a) must now send: only the sentinel —
    i.e. the no-prior-digest_history predicate — scopes the check."""
    sends, alerts = sent_emails
    _strict_first_digest_env(monkeypatch)
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', camp='Camp Ramapo')
    parsed = _healthy_parsed(s)
    s._first_digest_gate_trigger_source = 'onboarding'   # raw source, not sentinel

    result = s.generate_and_send(['parent@example.com'], parsed, email_count=1)

    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held') == []


# ============================== main._first_send_gate_sentinel (the predicate)

def test_predicate_sentinel_for_user_with_no_digest_history(tmp, monkeypatch):
    from database import Database
    from main import _first_send_gate_sentinel
    monkeypatch.setenv('FIRST_DIGEST_COVERAGE_GATE_ENABLED', '1')
    db = Database(db_path=os.path.join(tmp, 'pred.db'))
    uid = db.create_user('pred@example.com', 'g-pred', 'Pred')
    assert _first_send_gate_sentinel(db, uid) == gate.FIRST_DIGEST_SENTINEL


def test_predicate_none_after_first_send_recorded(tmp, monkeypatch):
    from database import Database
    from main import _first_send_gate_sentinel
    monkeypatch.setenv('FIRST_DIGEST_COVERAGE_GATE_ENABLED', '1')
    db = Database(db_path=os.path.join(tmp, 'pred2.db'))
    uid = db.create_user('pred2@example.com', 'g-pred2', 'Pred2')
    db.log_digest(email_count=3, items_extracted=2, content='<html>d</html>',
                  user_id=uid)
    assert _first_send_gate_sentinel(db, uid) is None


def test_predicate_none_while_flag_dark(tmp, monkeypatch):
    """Dark flag = zero DB work on a regular send: the predicate returns
    None before touching the connection."""
    from database import Database
    from main import _first_send_gate_sentinel
    monkeypatch.delenv('FIRST_DIGEST_COVERAGE_GATE_ENABLED', raising=False)
    monkeypatch.delenv('FIRST_DIGEST_AI_REVIEW_ENABLED', raising=False)
    db = Database(db_path=os.path.join(tmp, 'pred3.db'))
    uid = db.create_user('pred3@example.com', 'g-pred3', 'Pred3')

    def boom(*a, **kw):
        raise AssertionError('flag dark: the DB must not be touched')
    monkeypatch.setattr(db, '_connection', boom)
    assert _first_send_gate_sentinel(db, uid) is None


def test_predicate_fires_on_first_send_not_on_second_end_to_end(
        tmp, monkeypatch, sent_emails):
    """Spec test 5: with the coverage gate on (strict), the FIRST send for a
    zero-coverage user holds under the new predicate; after that first
    attempt is recorded in digest_history, the identical second send goes
    out normally. Wired the way main.run_digest_for_user wires it: the
    sentinel attribute comes from _first_send_gate_sentinel."""
    from main import _first_send_gate_sentinel
    sends, alerts = sent_emails
    _strict_first_digest_env(monkeypatch)
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', camp='Camp Ramapo')

    # First send: no digest_history row -> sentinel set -> held.
    s._first_digest_gate_trigger_source = _first_send_gate_sentinel(db, uid)
    assert s._first_digest_gate_trigger_source == gate.FIRST_DIGEST_SENTINEL
    result = s.generate_and_send(['parent@example.com'], _healthy_parsed(s),
                                 email_count=1)
    assert result is True
    assert sends == []
    assert len(db.list_held_digests(status='held')) == 1

    # A send lands (say the founder released the hold): digest_history row.
    db.log_digest(email_count=1, items_extracted=1, content='<html>d</html>',
                  user_id=uid)

    # Second send: predicate now returns None -> regular send, no new hold.
    s2 = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                      database=db, user_id=uid)
    _sent2 = _first_send_gate_sentinel(db, uid)
    assert _sent2 is None
    if _sent2:
        s2._first_digest_gate_trigger_source = _sent2
    result2 = s2.generate_and_send(['parent@example.com'],
                                   _healthy_parsed(s2), email_count=1)
    assert result2 is True
    assert len(sends) == 1
    # No NEW hold — the fresh passing render also auto-releases the stale
    # open hold (released_auto), which is the gate's documented behavior.
    assert db.list_held_digests(status='held') == []
