"""STALE_SHADOW_GUARD — a first day of school must never be shadowed
by an older row from the same school (2026-08-28).

Becky Katz Davis's morning letter, on her children's actual first day at
Riverside, did not contain the first day of school. `_v2_today_event_is_stale`
matched 'Riverside School: First Day of School' against a recent past row,
'Riverside School: Welcome Back event (Kona Ice Truck)', on the school's own
name alone (the 40% word-overlap floor). Nothing about the two events is
alike.

The fix has two parts, both gated by the same flag:
1. Strip a shared 'Institution: ' title prefix from both sides before
   comparing (letter_ledger.strip_shared_prefix, reused not reimplemented).
2. A floor: a registered kid's own first/last day of school is never
   shadowed, whatever the overlap says (oneshot_digest._is_first_last_day_of_school).

See docs/plans/2026-08-28-first-day-shadowed-out.md for the full diagnosis.
"""
import pytest

from digest_sender import DigestSender


def _s():
    return DigestSender.__new__(DigestSender)


def _ev(title, child='Family'):
    return {'title': title, 'child': child, 'child_name': child}


def _past(title, child='Family'):
    return {'title': title, 'child_name': child}


# The real Becky pair.
TODAY_TITLE = 'Riverside School: First Day of School'
PAST_TITLE = 'Riverside School: Welcome Back event (Kona Ice Truck)'


def test_flag_off_reproduces_the_bug(monkeypatch):
    """OFF is byte-identical to today's (buggy) behavior — proves the flag
    actually gates the fix, not just a no-op."""
    monkeypatch.delenv('STALE_SHADOW_GUARD', raising=False)
    s = _s()
    assert s._v2_today_event_is_stale(_ev(TODAY_TITLE), _past(PAST_TITLE)) is True


def test_flag_on_the_real_first_day_survives(monkeypatch):
    monkeypatch.setenv('STALE_SHADOW_GUARD', '1')
    s = _s()
    assert s._v2_today_event_is_stale(_ev(TODAY_TITLE), _past(PAST_TITLE)) is False


def test_flag_on_picture_day_survives(monkeypatch):
    monkeypatch.setenv('STALE_SHADOW_GUARD', '1')
    s = _s()
    today = _ev('Riverside School: Picture Day')
    assert s._v2_today_event_is_stale(today, _past(PAST_TITLE)) is False


def test_flag_on_field_day_survives(monkeypatch):
    monkeypatch.setenv('STALE_SHADOW_GUARD', '1')
    s = _s()
    today = _ev('Riverside School: Field Day')
    assert s._v2_today_event_is_stale(today, _past(PAST_TITLE)) is False


def test_flag_on_genuine_restatement_still_shadowed(monkeypatch):
    """The rule must not become a no-op: a real re-extraction of the SAME
    event (same school prefix, same remaining words) is still caught."""
    monkeypatch.setenv('STALE_SHADOW_GUARD', '1')
    s = _s()
    today = _ev('Riverside School: Welcome Back event (Kona Ice Truck)')
    past = _past('Riverside School: Welcome Back Event - Kona Ice Truck')
    assert s._v2_today_event_is_stale(today, past) is True


def test_flag_on_genuine_restatement_no_prefix_still_shadowed(monkeypatch):
    monkeypatch.setenv('STALE_SHADOW_GUARD', '1')
    s = _s()
    today = _ev('Doctor Appointment', 'Jack')
    past = _past('Doctor Appointment', 'Jack')
    assert s._v2_today_event_is_stale(today, past) is True


def test_flag_on_floor_saves_no_colon_first_day(monkeypatch):
    """The prefix strip alone cannot save a title with no 'Institution: '
    lead — the floor (part 2) is what saves it."""
    monkeypatch.setenv('STALE_SHADOW_GUARD', '1')
    s = _s()
    today = _ev('First Day of School - Riverside')
    past = _past('Riverside School Welcome Back')
    assert s._v2_today_event_is_stale(today, past) is False


# Every case pinned in tests/test_stale_today_distinctive.py, re-run with
# the flag ON — none may flip. That file itself stays untouched and runs
# with the flag unset, pinning the OFF path.
_EXISTING_PINNED_CASES = [
    pytest.param(
        "Celina's 4th Birthday Party", 'Lucie',
        "Russell's 7th Birthday Party", 'Lucie', False,
        id='gabe_celina_different_birthdays',
    ),
    pytest.param(
        "Gabe's Birthday Celebration", 'Jack',
        "Mia's 7th Birthday Party", 'Jack', False,
        id='gabe_vs_unrelated_party',
    ),
    pytest.param(
        "Gabe's Birthday Celebration", 'Jack',
        "Gabe's Birthday Celebration", 'Jack', True,
        id='genuine_restale_same_event',
    ),
    pytest.param(
        'Doctor Appointment', 'Jack',
        'Doctor Appointment', 'Jack', True,
        id='generic_placeholder_still_shadowed',
    ),
    pytest.param(
        'Future Stars: Basketball Camp', 'Jack',
        'Future Stars: Basketball Camp first day', 'Jack', False,
        id='camp_first_day_does_not_shadow_session',
    ),
    pytest.param(
        'Saltaire Camp: Swim Team Party', 'Louie',
        'Saltaire Camp Week 8 begins — Louie', 'Louie', False,
        id='camp_week_begins_does_not_shadow_swim_party',
    ),
    pytest.param(
        'Saltaire Camp: Wild Animal Rescue Visit', 'Louie',
        'Saltaire Camp Week 8 begins — Louie', 'Louie', False,
        id='camp_week_begins_does_not_shadow_wild_animal',
    ),
    pytest.param(
        'Evaluation with Keren Adler, Ph.D.', 'Eddie',
        'Neuropsychological Re-Evaluation with Dr. Keren Adler', 'Eddie', False,
        id='reeval_does_not_shadow_session',
    ),
    pytest.param(
        'Evaluation with Keren Adler, Ph.D.', 'Eddie',
        'Neuropsychological Evaluation with Dr. Keren Adler', 'Eddie', False,
        id='long_qualifier_eval_does_not_shadow_session',
    ),
    pytest.param(
        'Evaluation with Keren Adler', 'Eddie',
        'Evaluation with Keren Adler', 'Eddie', True,
        id='same_eval_restatement_still_shadowed',
    ),
]


@pytest.mark.parametrize(
    'today_title,today_kid,past_title,past_kid,expected',
    _EXISTING_PINNED_CASES,
)
def test_flag_on_existing_pinned_cases_unchanged(
        monkeypatch, today_title, today_kid, past_title, past_kid, expected):
    monkeypatch.setenv('STALE_SHADOW_GUARD', '1')
    s = _s()
    today = _ev(today_title, today_kid)
    past = _past(past_title, past_kid)
    assert s._v2_today_event_is_stale(today, past) is expected
