"""First-digest camp and school coverage checks for Digest 2.0.

The check runs only on a user's actual first digest, identified by the absence
of digest history and threaded through ``FIRST_DIGEST_SENTINEL``. Findings are
recorded for the daily quality report and never park a customer's letter.
The feature remains fail-open and off by default.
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

    def fake_alert(subject, body, recipient=None, **kwargs):
        alerts.append({'subject': subject, 'body': body})

    import email_service, notifications
    monkeypatch.setattr(email_service, 'send_email', fake_send)
    monkeypatch.setattr(notifications, 'send_alert_email', fake_alert)
    return sends, alerts


def _first_digest_env(monkeypatch):
    monkeypatch.setenv('FIRST_DIGEST_COVERAGE_GATE_ENABLED', '1')


# ============================================= (a) zero coverage is recorded

def test_first_digest_zero_coverage_records_and_sends(
        tmp, monkeypatch, sent_emails):
    sends, alerts = sent_emails
    _first_digest_env(monkeypatch)
    s, db, uid = _sender_with_db(tmp)
    db.add_child(uid, 'Emma', camp='Camp Ramapo')
    s._first_digest_gate_trigger_source = gate.FIRST_DIGEST_SENTINEL

    result = s.generate_and_send(
        ['parent@example.com'], _healthy_parsed(s), email_count=1)

    assert result is True
    assert len(sends) == 1
    assert db.list_held_digests(status='held') == []
    assert alerts == []
    with db._connection() as conn:
        row = conn.execute(
            "SELECT detail, severity FROM digest_quality_events "
            "WHERE user_id=? AND kind='flagged' ORDER BY id DESC LIMIT 1",
            (uid,),
        ).fetchone()
    assert row == ('first_digest_camp_coverage_missing', 'major')



# ============================================== (b) some coverage -> sends

def test_first_digest_with_coverage_sends_normally(tmp, monkeypatch, sent_emails):
    sends, alerts = sent_emails
    _first_digest_env(monkeypatch)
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
    _first_digest_env(monkeypatch)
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
    _first_digest_env(monkeypatch)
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
    _first_digest_env(monkeypatch)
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
    first-digest shape as test (a), leaving
    FIRST_DIGEST_COVERAGE_GATE_ENABLED unset must send normally — this new
    feature must not move a single byte of existing behavior while dark."""
    sends, alerts = sent_emails
    monkeypatch.delenv('FIRST_DIGEST_COVERAGE_GATE_ENABLED', raising=False)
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
    _first_digest_env(monkeypatch)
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




# ================================================= win-back default: send+alert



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
    _first_digest_env(monkeypatch)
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
