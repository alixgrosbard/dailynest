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
    _lede_is_canned_count,
    _lede_or_summary_claims_quiet,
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


CAVANAUGH_LEDE = (
    "No major items found in recent emails. Enjoy the quiet!"
)
OPEN_HOUSE = {
    'title': 'Fall Open House at Forestwood Middle School',
    'date': '2026-08-25',
}


def test_lede_claims_quiet_catches_betty_and_founder_phrases():
    assert _lede_claims_quiet(BETTY_LEDE)
    assert _lede_claims_quiet('Nothing on your plate today. Relax.')
    assert _lede_claims_quiet("It's a lighter day — enjoy the downtime.")
    assert _lede_claims_quiet('All clear. Nothing pressing.')
    assert _lede_claims_quiet('Enjoy the quiet.')
    assert not _lede_claims_quiet('Cancel the KSD spot before the fee hits.')
    assert not _lede_claims_quiet('Picture day is Friday. Pack the uniform.')


def test_lede_claims_quiet_catches_canned_empty_fallback():
    assert _lede_claims_quiet(CAVANAUGH_LEDE)
    assert _lede_claims_quiet('No major items found in recent emails.')
    assert _lede_claims_quiet('No school emails found. Enjoy the quiet!')
    assert _lede_or_summary_claims_quiet(
        'No major items found in recent emails.', CAVANAUGH_LEDE)


def test_lists_have_today_items_actions_and_events():
    assert _lists_have_today_items(
        actions=[BETTY_CANCEL], today_str='2026-08-15')
    assert _lists_have_today_items(
        this_week=[{'title': 'Soccer', 'date': '2026-08-15'}],
        today_str='2026-08-15')
    assert not _lists_have_today_items(
        actions=[{'task': 'Pay camp', 'deadline': '2026-08-16'}],
        today_str='2026-08-15')


def test_lists_have_today_items_coming_up_tonight():
    assert _lists_have_today_items(
        coming_up=[OPEN_HOUSE], today_str='2026-08-25')
    assert not _lists_have_today_items(
        coming_up=[OPEN_HOUSE], today_str='2026-08-24')


def test_lists_have_today_items_survives_malformed_rows():
    """A row that is not a dict must be SKIPPED, never raised on.

    This veto runs inside the narrative renderer. An AttributeError here
    does not just lose the veto -- it takes the whole morning send down for
    that household. The guards exist; this pins them, because nothing else
    in the suite would notice if they were refactored away.
    """
    for kwargs in (
            {'actions': [42]},
            {'this_week': ['junk']},
            {'coming_up': [None]},
            {'schedule_changes': [42]},
            {'parsed_data': {'action_items': [42]}},
            {'parsed_data': {'events': [None]}},
            {'parsed_data': {'coming_up': ['junk']}},
            {'parsed_data': {'schedule_changes': [42]}},
            {'parsed_data': 'not-a-dict'},
    ):
        assert _lists_have_today_items(today_str='2026-08-15', **kwargs) \
            is False, kwargs


def test_a_readable_today_row_beside_junk_still_vetoes():
    """Skipping garbage must not skip the real row sitting next to it."""
    assert _lists_have_today_items(
        actions=[42, BETTY_CANCEL], today_str='2026-08-15')
    assert _lists_have_today_items(
        parsed_data={'events': ['junk', {'title': 'Soccer',
                                         'date': '2026-08-15'}]},
        today_str='2026-08-15')


def test_malformed_row_does_not_crash_the_narrative_render():
    """The end-to-end shape: one bad row, the letter still gets written."""
    out = _narr(_sender(), BETTY_LEDE, actions=[42, BETTY_CANCEL])
    assert isinstance(out, str)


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


def test_canned_quiet_lede_cut_over_coming_up_tonight():
    """Cavanaugh 2026-08-25: parser-empty canned opener over tonight's
    open house sitting in Coming Up. The form stays; the lie comes off."""
    s = _sender(today=(2026, 8, 25, 8, 0))
    text = _narr(s, CAVANAUGH_LEDE, coming_up=[OPEN_HOUSE])
    low = text.lower()
    assert 'quiet' not in low
    assert 'no major items' not in low


def test_canned_quiet_first_sentence_cut_over_coming_up_pile():
    """First-sentence split used to drop 'Enjoy the quiet' and miss."""
    s = _sender(today=(2026, 8, 25, 8, 0))
    text = _narr(
        s, CAVANAUGH_LEDE,
        coming_up=[{'title': 'Soccer tryouts', 'date': '2026-09-10'}])
    low = text.lower()
    assert 'quiet' not in low
    assert 'no major items' not in low


def test_empty_summary_over_tonight_coming_up_does_not_say_quiet_morning():
    s = _sender(today=(2026, 8, 25, 8, 0))
    text = _narr(s, '', coming_up=[OPEN_HOUSE])
    low = text.lower()
    assert 'quiet' not in low
    assert 'all clear' not in low


def test_oneshot_strips_canned_quiet_over_tonight_coming_up():
    import oneshot_digest as od
    parsed = {
        'summary': CAVANAUGH_LEDE,
        'events': [], 'action_items': [], 'items_to_bring': [],
        'coming_up': [OPEN_HOUSE],
    }
    assert od.maybe_strip_oneshot_lede(parsed, today_iso='2026-08-25') is True
    low = (parsed.get('summary') or '').lower()
    assert 'quiet' not in low
    assert 'no major items' not in low


def test_oneshot_keeps_canned_quiet_when_letter_is_empty():
    import oneshot_digest as od
    parsed = {
        'summary': CAVANAUGH_LEDE,
        'events': [], 'action_items': [], 'items_to_bring': [],
        'coming_up': [],
    }
    assert od.maybe_strip_oneshot_lede(parsed, today_iso='2026-08-25') is False
    assert 'quiet' in parsed['summary'].lower()


AMY_LEDE = "Today's digest includes: 1 upcoming event(s)."


def test_lede_is_canned_count_catches_parser_fallback():
    assert _lede_is_canned_count(AMY_LEDE)
    assert _lede_is_canned_count(
        "Today's digest includes: 2 upcoming event(s).")
    assert not _lede_is_canned_count(
        'Lonestar ATX first practice is Monday.')


def test_canned_count_lede_not_shipped_over_coming_up_pile():
    """Amy Cherie 2026-08-25: robot count over a full letter."""
    s = _sender(today=(2026, 8, 25, 8, 0))
    coming = [
        {'title': 'Lonestar ATX: First practice', 'date': '2026-08-31'},
        {'title': 'Dress code reminder', 'date': '2026-09-02'},
        {'title': 'Camp enrollment Feb 2027', 'date': '2027-02-01'},
    ]
    text = _narr(s, AMY_LEDE, coming_up=coming)
    low = text.lower()
    assert "today's digest includes" not in low
    assert 'event(s)' not in low


def test_real_summary_over_coming_up_still_kept():
    s = _sender(today=(2026, 8, 25, 8, 0))
    text = _narr(
        s, 'Lonestar ATX first practice is Monday.',
        coming_up=[{'title': 'Lonestar ATX: First practice',
                    'date': '2026-08-31'}])
    assert 'lonestar' in text.lower()
