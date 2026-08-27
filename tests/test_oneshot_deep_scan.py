"""May 1 / 120-day-floor lookback + first-send double-check (Digest 2.0).

Offline — injected emails, mocked Anthropic, no Gmail.
See docs/DIGEST_THAT_WORKS_2026-08-14.md (signup deep scan).
"""

import sys
from datetime import date
from inspect import signature
from unittest.mock import MagicMock, patch

sys.path.insert(0, __import__('os').path.dirname(
    __import__('os').path.dirname(__import__('os').path.abspath(__file__))))

import oneshot_digest
from tests.test_oneshot_digest import (
    CANNED_JSON, CHILDREN, _mock_client, _mock_db,
)
from tests.test_oneshot_cutover import _cutover_db


AS_OF = '2026-08-15'

RECENT = {
    'gmail_id': 'g-recent',
    'sender': 'PS 87 <news@ps87.org>',
    'subject': 'Picture Day',
    'date': 'Mon, 10 Aug 2026 08:00:00 -0400',
    'body': 'Picture day is Friday August 21. Wear uniforms.',
}
OLD_REG = {
    'gmail_id': 'g-reg',
    'sender': 'Gymnastics <hello@iclasspro.com>',
    'subject': 'Fall gymnastics registration confirmed',
    'date': 'Tue, 5 May 2026 09:00:00 -0400',
    'body': 'Lucie is enrolled for September. First class September 2.',
}
OLD_NEWS = {
    'gmail_id': 'g-news',
    'sender': 'School <blast@ps87.org>',
    'subject': 'Weekly blast — cafeteria menu',
    'date': 'Wed, 6 May 2026 09:00:00 -0400',
    'body': 'Pizza Wednesday. Have a great week.',
}


# ---------------------------------------------------------------- lookback math

def test_lookback_august_uses_120_day_floor():
    # May 1 → Aug 15 is 106 days; floor is 120 (back through April).
    assert oneshot_digest.lookback_days_to_may1('2026-08-15') == 120
    assert oneshot_digest.lookback_hours_to_may1('2026-08-15') == 120 * 24


def test_lookback_june_uses_120_day_floor():
    assert oneshot_digest.lookback_days_to_may1('2026-06-15') == 120


def test_lookback_december_reaches_may1():
    days = oneshot_digest.lookback_days_to_may1('2026-12-15')
    assert days == (date(2026, 12, 15) - date(2026, 5, 1)).days
    assert days > 120


def test_lookback_march_uses_last_may1():
    days = oneshot_digest.lookback_days_to_may1('2027-03-15')
    assert days == (date(2027, 3, 15) - date(2026, 5, 1)).days


def test_lookback_on_may1_still_has_floor():
    assert oneshot_digest.lookback_days_to_may1('2026-05-01') == 120


def test_lookback_accepts_date_objects():
    assert oneshot_digest.lookback_days_to_may1(date(2026, 8, 15)) == 120


# ---------------------------------------------------------------- two-tier filter

def test_select_lookback_keeps_recent_and_old_registration():
    kept = oneshot_digest.select_lookback_emails(
        [RECENT, OLD_REG, OLD_NEWS], as_of=AS_OF)
    ids = [e['gmail_id'] for e in kept]
    assert 'g-recent' in ids
    assert 'g-reg' in ids
    assert 'g-news' not in ids


def test_enrollment_mail_detects_platforms():
    assert oneshot_digest._is_enrollment_mail(OLD_REG) is True
    assert oneshot_digest._is_enrollment_mail(OLD_NEWS) is False
    assert oneshot_digest._is_enrollment_mail(RECENT) is False


def test_union_parsed_dedupes_same_title_and_date():
    a = {
        'summary': 'One.',
        'events': [{'title': 'Gymnastics start', 'date': '2026-09-02',
                    'child': 'Lucie'}],
        'action_items': [],
    }
    b = {
        'summary': 'Two.',
        'events': [{'title': 'Gymnastics start', 'date': '2026-09-02',
                    'child': 'Lucie'},
                   {'title': 'Picture day', 'date': '2026-08-21',
                    'child': 'Jack'}],
        'action_items': [{'task': 'Sign slip', 'deadline': '2026-08-19'}],
    }
    merged = oneshot_digest._union_parsed([a, b])
    assert len(merged['events']) == 2
    assert len(merged['action_items']) == 1
    assert 'One.' in merged['summary']


# ---------------------------------------------------------------- deep scan

def test_deep_scan_persists_and_skips_gmail_when_emails_injected():
    db = _cutover_db()
    db.claim_code_test_send.return_value = True
    client = _mock_client(CANNED_JSON)
    parsed = oneshot_digest.run_oneshot_deep_scan(
        db, 'u1', client=client, emails=[RECENT, OLD_REG, OLD_NEWS],
        persist=True, as_of=AS_OF, force=True)
    assert parsed.get('error') is None
    assert parsed.get('skipped') is None
    assert parsed['_lookback_days'] == 120
    assert parsed['_email_count'] == 2  # news dropped
    assert db.add_pending_event.called
    assert db.add_action_item.called


def test_deep_scan_already_claimed_skips():
    db = _cutover_db()
    db.claim_code_test_send.return_value = False
    parsed = oneshot_digest.run_oneshot_deep_scan(
        db, 'u1', client=_mock_client(CANNED_JSON),
        emails=[RECENT], persist=True, as_of=AS_OF, force=False)
    assert parsed.get('skipped') == oneshot_digest.DEEP_SCAN_CLAIM_ALREADY
    assert db.add_pending_event.called is False


def test_deep_scan_runs_check_and_lookback_double_check():
    db = _cutover_db()
    db.claim_code_test_send.return_value = True
    client = _mock_client(CANNED_JSON)
    hide = [{'title': 'School potluck', 'reason': 'wrong kid'}]
    with patch.object(oneshot_digest, 'run_check', return_value=[]), \
         patch.object(oneshot_digest, 'run_lookback_double_check',
                      return_value=hide) as dbl:
        parsed = oneshot_digest.run_oneshot_deep_scan(
            db, 'u1', client=client, emails=[RECENT, OLD_REG],
            persist=True, as_of=AS_OF, force=True)
    assert dbl.called
    assert parsed['_check_flags'] == hide


def test_deep_scan_claude_fail_open_does_not_run_grok_check(monkeypatch):
    monkeypatch.setenv('ONESHOT_CLAUDE_CHECK', '1')
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    db = _cutover_db()
    db.claim_code_test_send.return_value = True
    client = _mock_client(CANNED_JSON)
    with patch.object(oneshot_digest, 'run_check') as rc, \
         patch.object(oneshot_digest, 'run_lookback_double_check') as dbl:
        parsed = oneshot_digest.run_oneshot_deep_scan(
            db, 'u1', client=client, emails=[RECENT, OLD_REG],
            persist=True, as_of=AS_OF, force=True)
    assert parsed.get('error') is None
    assert rc.called is False
    assert dbl.called is False
    assert parsed.get('_check_vendor') != 'claude'


def test_deep_scan_claude_applies_relabel(monkeypatch):
    import llm_client
    monkeypatch.setenv('ONESHOT_CLAUDE_CHECK', '1')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-ant-test')
    sentinel = object()
    monkeypatch.setattr(llm_client, 'make_check_client', lambda **k: sentinel)
    findings = [{
        'action': 'relabel', 'kind': 'event', 'idx': 0,
        'title': 'Picture day — wear uniform', 'cls': 'wrong_kid',
        'reason': 'no evidence for this kid',
    }]
    db = _cutover_db()
    db.claim_code_test_send.return_value = True
    client = _mock_client(CANNED_JSON)
    with patch.object(oneshot_digest, 'run_check', return_value=findings), \
         patch.object(oneshot_digest, 'run_lookback_double_check',
                      return_value=[]):
        parsed = oneshot_digest.run_oneshot_deep_scan(
            db, 'u1', client=client, emails=[RECENT, OLD_REG],
            persist=True, as_of=AS_OF, force=True)
    assert parsed.get('_check_vendor') == 'claude'
    row = (parsed.get('events') or [None])[0]
    assert row is not None
    assert row.get('child') == ''
    assert row.get('_check_relabelled')
    assert parsed.get('_check_actions', {}).get('relabel') == 1


def test_deep_scan_strips_foreign_org_prefix_before_persist():
    # Bugbot on dce87bf: May-1 persist skipped the camp/school strip.
    from tests.test_foreign_org_prefix import CHILDREN as ALIX_KIDS
    db = _cutover_db()
    db.claim_code_test_send.return_value = True
    db.get_user_children.return_value = ALIX_KIDS
    mixed = {
        'summary': '',
        'events': [{
            'title': 'Ramapo Country Day Camp: ECFS Welcome Picnic',
            'date': '2026-09-08', 'child': 'Lucie',
        }],
        'action_items': [],
        'schedule_changes': [],
        'items_to_bring': [],
        'coming_up': [],
    }
    client = _mock_client(CANNED_JSON)
    with patch.object(oneshot_digest, '_brief_chunk', return_value=mixed):
        parsed = oneshot_digest.run_oneshot_deep_scan(
            db, 'u1', client=client, emails=[RECENT, OLD_REG],
            persist=True, as_of=AS_OF, force=True, check=False)
    assert parsed.get('error') is None
    titles = [e.get('title') for e in (parsed.get('events') or [])]
    assert 'ECFS Welcome Picnic' in titles
    assert not any(
        (t or '').startswith('Ramapo') for t in titles)
    stored = [c.kwargs.get('title') for c in db.add_pending_event.call_args_list]
    assert 'ECFS Welcome Picnic' in stored
    assert not any((t or '').startswith('Ramapo') for t in stored)


def test_maybe_spawn_cutover_only_on_live_path(monkeypatch):
    monkeypatch.delenv('ONESHOT_DIGEST_ENABLED', raising=False)
    with patch.object(oneshot_digest, 'spawn_cutover_deep_scan') as spawn:
        assert oneshot_digest.maybe_spawn_cutover_deep_scan(
            'u1', 'alixgrosbard@gmail.com') is False
        assert spawn.called is False
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    with patch.object(oneshot_digest, 'spawn_cutover_deep_scan') as spawn:
        assert oneshot_digest.maybe_spawn_cutover_deep_scan(
            'u1', 'alixgrosbard@gmail.com') is True
        assert spawn.called is True
        assert oneshot_digest.maybe_spawn_cutover_deep_scan(
            'u1', 'stranger@example.com') is False


# ---------------------------------------------------------------- first-send double-check

def test_first_two_review_model_defaults_to_opus(monkeypatch):
    monkeypatch.delenv('FIRST_TWO_REVIEW_MODEL', raising=False)
    assert oneshot_digest.first_two_review_model() == 'claude-opus-4-7'
    monkeypatch.setenv('FIRST_TWO_REVIEW_MODEL', 'claude-sonnet-4-6')
    assert oneshot_digest.first_two_review_model() == 'claude-sonnet-4-6'


def test_deep_review_runs_on_letter_1_and_2_not_3():
    db = _cutover_db()
    parsed = {
        'events': [{'title': 'Gymnastics', 'date': '2026-09-02',
                    'child': 'Lucie'}],
        'action_items': [],
    }
    client = MagicMock()
    alerts = []

    def _alert(subject, body, recipient=None):
        alerts.append(subject)

    with patch.object(oneshot_digest, '_hide_flags_from_first_digest_review',
                      return_value=[{'title': 'Gymnastics',
                                     'reason': 'hide'}]) as hide, \
            patch('notifications.send_alert_email', _alert):
        db.get_user_digest_history.return_value = []
        first = oneshot_digest.run_first_send_double_check(
            db, parsed, CHILDREN, AS_OF, client, 'claude-sonnet-4-6',
            user_id='u1', user_email='alixgrosbard@gmail.com')
        db.get_user_digest_history.return_value = [{'sent_at': '2026-08-14'}]
        second = oneshot_digest.run_first_send_double_check(
            db, parsed, CHILDREN, AS_OF, client, 'claude-sonnet-4-6',
            user_id='u1', user_email='alixgrosbard@gmail.com')
        db.get_user_digest_history.return_value = [
            {'sent_at': '2026-08-15'}, {'sent_at': '2026-08-14'}]
        third = oneshot_digest.run_first_send_double_check(
            db, parsed, CHILDREN, AS_OF, client, 'claude-sonnet-4-6',
            user_id='u1', user_email='alixgrosbard@gmail.com')
    assert first[0]['title'] == 'Gymnastics'
    assert second[0]['title'] == 'Gymnastics'
    assert third == []
    assert hide.call_count == 2
    assert any('letter 1' in s for s in alerts)
    assert any('letter 2' in s for s in alerts)
    assert not any('letter 3' in s for s in alerts)


def test_deep_review_emails_alix_when_clean():
    db = _cutover_db()
    db.get_user_digest_history.return_value = []
    parsed = {'events': [], 'action_items': []}
    client = MagicMock()
    alerts = []

    def _alert(subject, body, recipient=None):
        alerts.append((subject, body))

    with patch.object(oneshot_digest, '_hide_flags_from_first_digest_review',
                      return_value=[]) as hide, \
            patch('notifications.send_alert_email', _alert):
        flags = oneshot_digest.run_first_send_double_check(
            db, parsed, CHILDREN, AS_OF, client, 'claude-opus-4-7',
            user_id='u1', user_email='alixgrosbard@gmail.com')
    assert flags == []
    assert hide.called
    assert alerts, 'clean letters still email Alix'
    assert 'clean' in alerts[0][0]


def test_deep_review_parse_failed_is_not_emailed_as_clean():
    """Truncated / unreadable reply used to mail 'clean'. Same brownout
    as call_failed: the pass did not finish."""
    db = _cutover_db()
    db.get_user_digest_history.return_value = []
    parsed = {'events': [], 'action_items': []}
    client = MagicMock()
    alerts = []

    def _alert(subject, body, recipient=None):
        alerts.append(subject)

    def _hide(parsed_arg, *a, **k):
        parsed_arg['_double_check_usage'] = {'parse_failed': True}
        parsed_arg['_double_check_findings'] = []
        return []

    with patch.object(oneshot_digest, '_hide_flags_from_first_digest_review',
                      side_effect=_hide), \
            patch('notifications.send_alert_email', _alert):
        flags = oneshot_digest.run_first_send_double_check(
            db, parsed, CHILDREN, AS_OF, client, 'claude-opus-4-7',
            user_id='u1', user_email='alixgrosbard@gmail.com')
    assert flags == []
    assert alerts and 'could not run' in alerts[0]
    assert 'clean' not in alerts[0]


def test_deep_review_crash_is_not_emailed_as_clean():
    db = _cutover_db()
    db.get_user_digest_history.return_value = []
    parsed = {'events': [{'title': 'Gymnastics', 'date': '2026-09-02',
                          'child': 'Lucie'}],
              'action_items': []}
    client = MagicMock()
    alerts = []

    def _alert(subject, body, recipient=None):
        alerts.append(subject)

    with patch('digest_spotcheck.review_first_digest',
               side_effect=RuntimeError('boom')), \
            patch('notifications.send_alert_email', _alert):
        flags = oneshot_digest.run_first_send_double_check(
            db, parsed, CHILDREN, AS_OF, client, 'claude-opus-4-7',
            user_id='u1', user_email='alixgrosbard@gmail.com')
    assert flags == []
    assert (parsed.get('_double_check_usage') or {}).get('call_failed')
    assert alerts and 'could not run' in alerts[0]
    assert 'clean' not in alerts[0]


def test_graded_first_letter_still_gets_the_deep_review():
    """Dual-trial ships with parsed=. That used to skip the extra-careful
    read, so letter 1 never got it."""
    db = _cutover_db()
    db.get_user_digest_history.return_value = []
    extra = [{'title': 'School potluck', 'reason': 'wrong kid'}]
    graded = {
        'events': [
            {'title': 'Picture day', 'date': '2026-08-21', 'child': 'Jack',
             'gmail_id': 'm1'},
        ],
        'action_items': [],
        '_check_flags': [],
        '_email_count': 3,
    }
    with patch.object(oneshot_digest, 'run_first_send_double_check',
                      return_value=extra) as dbl:
        parsed = oneshot_digest.run_oneshot_digest(
            db, 'u1', persist=True, parsed=graded, as_of=AS_OF,
            first_double_check=True, check=False)
    assert dbl.called
    assert extra[0] in (parsed.get('_check_flags') or [])


def test_run_oneshot_digest_first_double_check_adds_hide_flags():
    db = _cutover_db()
    db.claim_code_test_send.return_value = True
    extra = [{'title': 'School potluck', 'reason': 'wrong kid'}]
    with patch.object(oneshot_digest, 'run_first_send_double_check',
                      return_value=extra) as dbl:
        parsed = oneshot_digest.run_oneshot_digest(
            db, 'u1', days=2, client=_mock_client(CANNED_JSON),
            emails=[RECENT], persist=True, as_of=AS_OF,
            first_double_check=True, check=False)
    assert dbl.called
    assert extra[0] in (parsed.get('_check_flags') or [])


def test_daily_engine_default_window_is_two_days():
    """The morning send is still 2 days of new mail. May 1 is the one-time sweep."""
    assert signature(oneshot_digest.run_oneshot_digest).parameters['days'].default == 2
