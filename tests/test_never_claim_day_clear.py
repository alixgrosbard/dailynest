"""NEVER_CLAIM_DAY_CLEAR — never tell a parent the day is clear.

Default OFF = byte-identical. ON replaces the empty-day "Your day's
clear" subject (and the matching 1.0 quiet heroes / "found 0 things"
footer). Permanent kill switch.

Anchor: Allison Grant, Resend HTML 2026-08-29 `2958af6b`. Gmail subject
"Your day's clear · Aug 29", hero "Your daily briefing.", receipt
"We read 34 school emails since yesterday.", zero rows. The HTML did
NOT contain "All quiet today" or "found 0 things" — those were only in
the plain-text fallback. Grade the HTML, then also pin the text part
so it cannot re-introduce the lie.
"""
import datetime as _dt
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from digest_sender import (
    DigestSender,
    never_claim_day_clear_enabled,
    _is_clear_claim_text,
    _subject_is_canned_clear_claim,
    _strip_clear_claim_sentences,
    STATIC_DIGEST_HEADLINE_TEXT,
    DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW,
)

ALLISON = 'allisonmgrant4@gmail.com'
# Saturday so weekday-named subjects are stable.
NOW = _dt.datetime(2026, 6, 13, 8, 0)
LATER = '2026-06-16'

_BANNED = (
    "your day's clear",
    "today's clear",
    "tomorrow's clear",
    'all quiet',
    'all clear',
    'nothing needs you',
    'found 0 things',
    'all quiet today',
    'nothing on the radar',
    'enjoy the quiet',
)


@pytest.fixture(autouse=True)
def _isolate_flags(monkeypatch):
    monkeypatch.delenv('NEVER_CLAIM_DAY_CLEAR', raising=False)
    monkeypatch.setenv('SUBJECT_VOICE_ENABLED', 'off')


def _allison_parsed():
    return {
        'events': [],
        'action_items': [],
        'schedule_changes': [],
        'items_to_bring': [],
        'summary': '',
    }


def _sender(email=ALLISON, now=NOW, oneshot=True):
    s = DigestSender(None, 'https://dailynest.io', None, user_id=None)
    s._cached_user_email = email
    s._use_v2_layout = True
    s._oneshot_path = oneshot
    s._v2_local_now_cache = now
    s._v2_now_local = lambda: now
    s._v2_digest_state = None
    return s


def _render(sender, parsed, email_count):
    html = sender._generate_html_v2(parsed, email_count)
    subj = sender._generate_subject_v2(parsed)
    stamped = sender._thread_unique_subject(subj)
    text = sender._generate_text(parsed, email_count)
    return subj, stamped, html, text


def _hay(subj, stamped, html, text):
    return ' '.join([subj or '', stamped or '', html or '', text or '']).lower()


def test_flag_off_by_default():
    assert never_claim_day_clear_enabled() is False


def test_flag_on(monkeypatch):
    monkeypatch.setenv('NEVER_CLAIM_DAY_CLEAR', '1')
    assert never_claim_day_clear_enabled() is True


def test_allison_shape_off_still_claims_clear():
    """The live defect: zero rows + we-read-N still says the day is clear."""
    s = _sender()
    subj, stamped, html, text = _render(s, _allison_parsed(), 34)
    assert "your day's clear" in subj.lower()
    assert "your day's clear" in stamped.lower()
    # What Gmail showed in the body (Resend HTML), not the text dump.
    assert 'Your daily briefing' in html
    assert 'We read 34 school emails since yesterday.' in html
    assert "your day's clear" not in html.lower()
    # The text fallback is a different renderer — it may still dump
    # "found 0 things". That is not the letter. Pin that it exists OFF
    # so ON can prove it went away.
    assert 'found 0 things' in text.lower() or 'all quiet today' in text.lower()


def test_allison_shape_on_never_claims_clear(monkeypatch):
    monkeypatch.setenv('NEVER_CLAIM_DAY_CLEAR', '1')
    s = _sender()
    subj, stamped, html, text = _render(s, _allison_parsed(), 34)
    hay = _hay(subj, stamped, html, text)
    for phrase in _BANNED:
        assert phrase not in hay, f'{phrase!r} still in {subj!r} / html / text'
    assert _is_clear_claim_text(subj) is False
    assert _is_clear_claim_text(stamped) is False
    assert 'briefing' in subj.lower()
    assert 'clear' not in subj.lower()
    assert 'Your daily briefing' in html
    assert 'We read 34 school emails since yesterday.' in html
    assert 'found 0 things' not in text.lower()


def test_allison_shape_on_is_not_mistaken_for_a_broken_blank(monkeypatch):
    """The honest proof line is the whole quiet-day explanation when the
    clear-day copy is stripped. The blank-letter gate must still send it."""
    import digest_safety_gate

    monkeypatch.setenv('NEVER_CLAIM_DAY_CLEAR', '1')
    _subj, _stamped, html, _text = _render(
        _sender(), _allison_parsed(), 34)

    assert 'We read 34 school emails since yesterday.' in html
    assert digest_safety_gate.check_empty_letter(
        html, _allison_parsed()) == []


def test_allowlisted_receipt_copy_is_also_a_valid_quiet_explanation(
        monkeypatch):
    """The receipt-line experiment uses shorter honest copy. Import its real
    renderer so that variant cannot silently become a blank-letter hold."""
    import digest_safety_gate

    monkeypatch.setenv('NEVER_CLAIM_DAY_CLEAR', '1')
    monkeypatch.setenv('RECEIPT_LINE_ENABLED', '1')
    sender = _sender(email='alixgrosbard@gmail.com')
    proof = sender._v2_proof_line_html(
        47, has_items=False, need_you_count=0)
    html = ('<h1>Your daily briefing.</h1>' + proof
            + '<a href="/unsubscribe">Unsubscribe</a>')

    assert 'We read 47 emails.' in proof
    assert digest_safety_gate.check_empty_letter(
        html, _allison_parsed()) == []


def test_zero_emails_fetched_is_not_clear(monkeypatch):
    monkeypatch.setenv('NEVER_CLAIM_DAY_CLEAR', '1')
    s = _sender()
    subj, stamped, html, text = _render(s, _allison_parsed(), 0)
    hay = _hay(subj, stamped, html, text)
    for phrase in _BANNED:
        assert phrase not in hay, f'{phrase!r} still in {subj!r}'
    assert 'clear' not in subj.lower()
    # Receipt omits when N=0 (already honest). Do not invent a count.
    assert 'We read 0' not in html


def test_future_todos_on_not_days_clear(monkeypatch):
    """ypearse / tyrrell class: Later / On your list rows, no today event.
    OFF still says the day is clear (events-only lead). ON must not."""
    monkeypatch.setenv('NEVER_CLAIM_DAY_CLEAR', '1')
    s = _sender()
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Submit camp medical forms', 'deadline': LATER,
             'urgency': 'high', 'child': 'Family'},
            {'task': 'Pay spring dues', 'deadline': '2026-06-30',
             'urgency': 'low', 'child': 'Family'},
        ],
        'schedule_changes': [],
        'items_to_bring': [],
        'summary': '',
    }
    subj, stamped, html, text = _render(s, parsed, 12)
    assert 'camp medical forms' not in subj.lower()
    assert "your day's clear" not in subj.lower()
    assert 'clear' not in subj.lower()
    assert _is_clear_claim_text(subj) is False
    assert _is_clear_claim_text(stamped) is False
    hay = _hay(subj, stamped, html, text)
    assert "your day's clear" not in hay


def test_off_future_todos_still_days_clear():
    """OFF is byte-identical to the historical events-only empty fallback."""
    s = _sender()
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Submit camp medical forms', 'deadline': LATER,
             'urgency': 'high', 'child': 'Family'},
        ],
        'schedule_changes': [],
        'items_to_bring': [],
        'summary': '',
    }
    subj, stamped, html, text = _render(s, parsed, 12)
    assert subj == "Your day's clear"


def test_empty_day_off_matches_historical_fallback():
    s = _sender(oneshot=False)
    parsed = _allison_parsed()
    subj, stamped, html, text = _render(s, parsed, 0)
    assert 'clear' in subj.lower() or 'quiet' in subj.lower()


def test_oneshot_empty_hero_stays_briefing_on(monkeypatch):
    monkeypatch.setenv('NEVER_CLAIM_DAY_CLEAR', '1')
    s = _sender()
    _subj, _stamped, html, _text = _render(s, _allison_parsed(), 34)
    assert STATIC_DIGEST_HEADLINE_TEXT in html
    assert "Today's clear" not in html
    assert 'All quiet' not in html


def test_v1_empty_hero_on_is_static(monkeypatch):
    """1.0 empty-state coral used to say All clear / Today's clear."""
    monkeypatch.setenv('NEVER_CLAIM_DAY_CLEAR', '1')
    s = _sender(oneshot=False)
    s._force_static_digest_body = False
    coral, _closer = s._v2_compose_daily_headline(
        [], [], [],
        state=DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW,
        parsed_data=_allison_parsed(),
        coming_up=[],
    )
    assert coral == STATIC_DIGEST_HEADLINE_TEXT
    assert 'clear' not in coral.lower()
    assert 'quiet' not in coral.lower()


def test_flag_is_registered():
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / 'web_server.py'
    text = src.read_text()
    assert "('NEVER_CLAIM_DAY_CLEAR', 'bool', None)" in text
    assert 'permanent kill switch' in text.lower() or 'NEVER_CLAIM_DAY_CLEAR' in text


def test_clear_claim_detector():
    assert _is_clear_claim_text("Your day's clear") is True
    assert _is_clear_claim_text("Your Saturday briefing") is False
    assert _is_clear_claim_text('We read 34 school emails since yesterday.') is False
    assert _is_clear_claim_text('DailyNest found 0 things for you today.') is True


def test_canned_subject_not_a_named_row():
    """Bugbot: Quiet Day / All Clear as a real event keep their subject."""
    assert _subject_is_canned_clear_claim("Your day's clear") is True
    assert _subject_is_canned_clear_claim("Your day's clear · Aug 29") is True
    assert _subject_is_canned_clear_claim('DailyNest: Quiet day.') is True
    assert _subject_is_canned_clear_claim('DailyNest | Aug 29 | All quiet') is True
    assert _subject_is_canned_clear_claim('Quiet Day at ECFS') is False
    assert _subject_is_canned_clear_claim('Quiet Day · Aug 30') is False
    assert _subject_is_canned_clear_claim('All Clear from the nurse') is False
    assert _subject_is_canned_clear_claim('Today: Quiet Day + 3 more') is False


def test_radar_intro_keeps_the_useful_half():
    """Bugbot: Quiet morning + this-week rows must not lose the radar line."""
    kept = _strip_clear_claim_sentences(
        "Quiet morning. Here's what's still on the radar this week.")
    assert kept == "Here's what's still on the radar this week."
    assert _strip_clear_claim_sentences(
        "All clear. Nothing new, nothing on the calendar.") == ''


def test_named_quiet_day_subject_survives_seatbelt(monkeypatch):
    monkeypatch.setenv('NEVER_CLAIM_DAY_CLEAR', '1')
    s = _sender()
    assert s._neutralize_clear_claim_subject('Quiet Day at ECFS') == (
        'Quiet Day at ECFS')
    assert s._neutralize_clear_claim_subject("Your day's clear") != (
        "Your day's clear")


def test_this_week_narrative_keeps_radar_line(monkeypatch):
    """1.0 radar intro: drop 'Quiet morning', keep the this-week sentence."""
    monkeypatch.setenv('NEVER_CLAIM_DAY_CLEAR', '1')
    s = _sender(oneshot=False)
    html = s._v2_narrative_html(
        {'summary': ''}, [], [],
        [{'title': 'Picture Day', 'date': LATER, 'child': 'Jack'}],
        [],
    )
    assert 'still on the radar this week' in html.lower()
    assert 'quiet morning' not in html.lower()
