"""Quiet / relax / nothing-on-your-plate lede must never sit above Today rows.

Anchor: bettyojones 2026-08-15 opened "Today looks like a quiet one...
enjoy the downtime!" over "Cancel KSD spot before August 15 (fee $100)".
Founder 2026-08-16: same class still shipping, including on 2.0 (Becky).
Unconditional — a lying lede is never the right product.
"""
import re
from datetime import datetime

import pytest

from digest_sender import (
    DigestSender,
    DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW,
    DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW,
    _lede_claims_quiet,
    _lists_have_today_items,
)


@pytest.fixture(autouse=True)
def _clear_flags(monkeypatch):
    monkeypatch.delenv('FALSE_QUIET_ACTIONS_CHECK', raising=False)
    monkeypatch.delenv('NARRATIVE_GROUNDING_ENABLED', raising=False)
    monkeypatch.setenv('HERO_HORIZON_ENABLED', '0')
    monkeypatch.delenv('STATIC_DIGEST_BODY_ENABLED', raising=False)


def _sender(today=(2026, 8, 15, 7, 0)):
    s = DigestSender.__new__(DigestSender)
    s._v2_now_local = lambda: datetime(*today)
    s._v2_evening_actual = lambda: False
    s._v2_first_name = lambda: 'Betty'
    s._v2_marquee_time_aware = lambda: False
    s._is_sunday_send = False
    s._cached_user_email = 'bettyojones@gmail.com'
    return s


def _strip(html_out):
    return re.sub(r'<[^>]+>', '', html_out or '').strip()


def _narr(s, summary, this_week=None, actions=None, coming_up=None,
          state=None, schedule_changes=None):
    return _strip(s._v2_narrative_html(
        {'summary': summary}, schedule_changes or [], actions or [],
        this_week or [], coming_up or [], state=state))


BETTY_LEDE = (
    "Today looks like a quiet one for the family... Nothing else pressing "
    "this weekend, so enjoy the downtime!"
)
BETTY_CANCEL = {
    'task': 'Cancel KSD spot before August 15 if needed '
            '(cancellation fee $100; no refunds at all starting August 16)',
    'deadline': '2026-08-15',
}


def test_lede_claims_quiet_catches_betty_and_founder_phrases():
    assert _lede_claims_quiet(BETTY_LEDE)
    assert _lede_claims_quiet('Nothing on your plate today. Relax.')
    assert _lede_claims_quiet("It's a lighter day — enjoy the downtime.")
    assert _lede_claims_quiet('All clear. Nothing pressing.')
    assert not _lede_claims_quiet('Cancel the KSD spot before the fee hits.')
    assert not _lede_claims_quiet('Picture day is Friday. Pack the uniform.')


def test_lists_have_today_items_actions_and_events():
    assert _lists_have_today_items(
        actions=[BETTY_CANCEL], today_str='2026-08-15')
    assert _lists_have_today_items(
        this_week=[{'title': 'Soccer', 'date': '2026-08-15'}],
        today_str='2026-08-15')
    assert not _lists_have_today_items(
        actions=[{'task': 'Pay camp', 'deadline': '2026-08-16'}],
        today_str='2026-08-15')


def test_lists_have_today_items_survives_malformed_rows():
    """A non-dict row must not crash the veto — the render path around it
    fails open on rows it cannot read (regression: the first cut raised
    AttributeError on schedule_changes=[42], which broke
    test_narrative_grounding's pinned exception path and would have taken
    down the whole digest send)."""
    assert not _lists_have_today_items(
        actions=[42], this_week=[None], schedule_changes=[42],
        today_str='2026-08-15')
    assert not _lists_have_today_items(
        today_str='2026-08-15',
        parsed_data={'action_items': ['x'], 'events': [7],
                     'coming_up': [None], 'schedule_changes': [42]})
    # A readable today row still vetoes even with junk beside it.
    assert _lists_have_today_items(
        actions=[42, BETTY_CANCEL], schedule_changes=[None],
        today_str='2026-08-15')


def test_betty_quiet_lede_cut_over_today_action():
    text = _narr(_sender(), BETTY_LEDE, actions=[BETTY_CANCEL])
    low = text.lower()
    assert 'quiet' not in low
    assert 'downtime' not in low
    assert 'nothing else pressing' not in low
    assert 'relax' not in low


def test_relax_today_cut_over_today_event():
    s = _sender()
    text = _narr(
        s, 'Nothing on your plate today. Relax.',
        this_week=[{'title': 'First day of art', 'date': '2026-08-15',
                    'child': 'Mary'}])
    low = text.lower()
    assert 'plate' not in low
    assert 'relax' not in low


def test_empty_state_copy_skipped_when_today_has_rows():
    s = _sender()
    text = _narr(
        s, '',
        actions=[BETTY_CANCEL],
        state=DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW)
    low = text.lower()
    assert 'nothing on the radar' not in low
    assert 'quiet morning' not in low


def test_empty_state_hero_skipped_when_today_has_rows():
    s = _sender()
    coral, _ = s._v2_compose_daily_headline(
        [], [BETTY_CANCEL], [],
        state=DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW)
    assert 'all clear' not in coral.lower()
    assert 'today' in coral.lower() or 'calendar' in coral.lower() or \
        'cancel' in coral.lower() or 'ksd' in coral.lower()


def test_empty_state_hero_untouched_when_today_is_empty():
    s = _sender()
    coral, _ = s._v2_compose_daily_headline(
        [], [], [],
        state=DIGEST_STATE_TODAY_EMPTY_WITH_TOMORROW)
    assert coral == "Today's clear, Betty"


def test_genuinely_empty_day_may_still_say_quiet():
    s = _sender()
    text = _narr(
        s, '',
        state=DIGEST_STATE_TODAY_EMPTY_NO_TOMORROW)
    assert text == "Nothing on the radar."


def test_non_quiet_summary_over_today_items_kept():
    s = _sender()
    text = _narr(
        s, 'Cancel the KSD spot today before the fee hits.',
        actions=[BETTY_CANCEL])
    assert 'ksd' in text.lower()
    assert 'fee' in text.lower()
