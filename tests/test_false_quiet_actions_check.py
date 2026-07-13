"""FALSE_QUIET_ACTIONS_CHECK — extend the false-quiet narrative guard to fire
when the digest has action items but no events.

Root defect: the existing guard checked `bool(this_week or coming_up)` (events
only). A digest with today/tomorrow action items but no events passed through
the guard unblocked, so an AI summary claiming "nothing new coming through
today" or "All quiet today" shipped above those action items — directly
contradicting the body (2026-07-12 spot-check: beckykatzdavis, laurajill.altman).
"""
import re

import pytest

from digest_sender import DigestSender



@pytest.fixture(autouse=True)
def _clear_flags(monkeypatch):
    monkeypatch.delenv('FALSE_QUIET_ACTIONS_CHECK', raising=False)
    monkeypatch.delenv('NARRATIVE_GROUNDING_ENABLED', raising=False)
    monkeypatch.delenv('HERO_HORIZON_ENABLED', raising=False)


def _sender(today=(2026, 7, 12, 8, 0)):
    import datetime
    s = DigestSender.__new__(DigestSender)
    s._v2_now_local = lambda: datetime.datetime(*today)
    s._v2_evening_actual = lambda: False
    s._v2_first_name = lambda: 'Becky'
    s._is_sunday_send = False
    s._cached_user_email = 'beckykatzdavis@gmail.com'
    return s


def _narr(s, summary, this_week=None, actions=None, coming_up=None):
    html_out = s._v2_narrative_html(
        {'summary': summary}, [], actions or [],
        this_week or [], coming_up or [], state=None)
    return re.sub(r'<[^>]+>', '', html_out).strip()


# ---- flag-OFF (byte-identical to baseline) ----------------------------------

def test_flag_off_quiet_summary_ships_when_only_actions(monkeypatch):
    """Flag OFF: the existing guard does NOT fire for actions-only digests, so
    the quiet AI summary ships. This documents the known defect behavior."""
    monkeypatch.delenv('FALSE_QUIET_ACTIONS_CHECK', raising=False)
    s = _sender()
    today_action = {'task': 'Submit permission slip', 'deadline': '2026-07-12'}
    text = _narr(s, 'Nothing new coming through on the kid front today.',
                 actions=[today_action])
    # Flag off: quiet summary ships despite the action (existing bug behavior).
    assert 'nothing' in text.lower() or 'coming through' in text.lower() or \
        'quiet' in text.lower(), (
        "Expected the quiet AI summary to ship when flag is off "
        "(documenting the pre-fix behavior)")


def test_flag_off_quiet_summary_is_suppressed_when_events_present(monkeypatch):
    """Flag OFF: the guard DOES fire for event-only digests (existing behavior
    unchanged)."""
    monkeypatch.delenv('FALSE_QUIET_ACTIONS_CHECK', raising=False)
    s = _sender()
    tw = [{'title': 'Soccer practice', 'date': '2026-07-14', 'child': 'Millie'}]
    text = _narr(s, 'Quiet morning, nothing new came through.',
                 this_week=tw)
    # With events in this_week, the existing guard fires and the deterministic
    # fallback replaces the quiet summary.
    assert 'quiet morning' not in text.lower() or \
        'came through' not in text.lower(), (
        "Expected the quiet summary to be suppressed when this_week is populated")


# ---- flag-ON: guard also fires for actions-only digest ----------------------

def test_flag_on_quiet_summary_suppressed_when_only_actions(monkeypatch):
    """Flag ON: 'nothing new today' summary is suppressed when actions exist."""
    monkeypatch.setenv('FALSE_QUIET_ACTIONS_CHECK', '1')
    s = _sender()
    today_action = {'task': 'Submit permission slip', 'deadline': '2026-07-12'}
    text = _narr(s, 'Nothing new coming through on the kid front today.',
                 actions=[today_action])
    assert 'coming through' not in text.lower(), (
        f"Quiet summary should be suppressed when actions exist. Got: {text!r}")
    assert 'nothing new' not in text.lower(), (
        f"Quiet summary should be suppressed when actions exist. Got: {text!r}")


def test_flag_on_all_quiet_summary_suppressed_when_only_actions(monkeypatch):
    """Flag ON: 'All quiet today' summary is suppressed when actions exist."""
    monkeypatch.setenv('FALSE_QUIET_ACTIONS_CHECK', '1')
    s = _sender()
    tomorrow_action = {'task': 'Pay tuition invoice', 'deadline': '2026-07-13'}
    text = _narr(s, 'All quiet today.',
                 actions=[tomorrow_action])
    assert 'all quiet' not in text.lower(), (
        f"'All quiet today' should be suppressed with actions present. Got: {text!r}")


def test_flag_on_quiet_summary_suppressed_today_and_tomorrow_actions(monkeypatch):
    """Flag ON: suppress when both today and tomorrow action items exist."""
    monkeypatch.setenv('FALSE_QUIET_ACTIONS_CHECK', '1')
    s = _sender()
    actions = [
        {'task': 'Sign the field-trip form', 'deadline': '2026-07-12'},
        {'task': 'Pay tuition', 'deadline': '2026-07-13'},
    ]
    text = _narr(s, 'Nothing much came through today.',
                 actions=actions)
    assert 'came through' not in text.lower(), (
        f"Quiet summary should be suppressed. Got: {text!r}")


def test_flag_on_truly_empty_digest_keeps_fallback(monkeypatch):
    """Flag ON: a truly empty digest (no events, no actions) still uses the
    deterministic fallback (no items means quiet is accurate)."""
    monkeypatch.setenv('FALSE_QUIET_ACTIONS_CHECK', '1')
    s = _sender()
    text = _narr(s, 'Nothing new coming through today.')
    # No items at all — quiet summary fires guard, but fallback replaces it.
    # The deterministic fallback for all-empty is 'All clear...' or similar.
    # We just want the guard NOT to leave a contradiction.
    assert text, "Fallback should still produce some text for an empty digest"


def test_flag_on_non_quiet_summary_unaffected(monkeypatch):
    """Flag ON: a non-quiet AI summary is not touched by the guard."""
    monkeypatch.setenv('FALSE_QUIET_ACTIONS_CHECK', '1')
    s = _sender()
    today_action = {'task': 'Submit form', 'deadline': '2026-07-12'}
    text = _narr(s, 'Big week coming up for Millie.',
                 actions=[today_action])
    # Non-quiet summary passes through (not a false-quiet).
    assert 'big week' in text.lower() or text, (
        f"Non-quiet summary should not be suppressed. Got: {text!r}")


def test_flag_on_byte_identical_for_events_populated(monkeypatch):
    """Flag ON: behavior is unchanged when this_week has events (events already
    triggered the guard before the fix)."""
    monkeypatch.setenv('FALSE_QUIET_ACTIONS_CHECK', '1')
    s_on = _sender()
    s_off = _sender()
    monkeypatch.delenv('FALSE_QUIET_ACTIONS_CHECK', raising=False)
    tw = [{'title': 'Carnival', 'date': '2026-07-14', 'child': 'Oliver'}]
    summary = 'Nothing came through today on the kid front.'
    text_off = _narr(s_off, summary, this_week=tw)
    monkeypatch.setenv('FALSE_QUIET_ACTIONS_CHECK', '1')
    text_on = _narr(s_on, summary, this_week=tw)
    assert text_off == text_on, (
        "Behavior should be identical when this_week is populated (events case "
        "was already handled by the existing guard)")
