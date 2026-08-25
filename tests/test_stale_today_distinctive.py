"""Stale-today filter must not shadow DIFFERENT named events (2026-06-07).

P0: Gabe's and Celina's birthday parties (today) vanished from the founder's
digest. The stale-today filter (_v2_today_event_is_stale) matched them against a
recent PAST birthday party on the generic words {birthday, party} (>=40% overlap)
and dropped them as "stale duplicates" — then told the today-safety-net to skip
rescuing them. Same generic-token over-match we fixed in event_consolidation this
morning: two events that share only generic words but have DISJOINT distinctive
tokens (the host's name) are DIFFERENT events and must not shadow each other.
"""
from digest_sender import DigestSender


def _s():
    return DigestSender.__new__(DigestSender)


def _ev(title, child='Family'):
    return {'title': title, 'child': child, 'child_name': child}


def test_different_birthday_parties_do_not_shadow():
    s = _s()
    today = _ev("Celina's 4th Birthday Party", 'Lucie')
    past = {'title': "Russell's 7th Birthday Party", 'child_name': 'Lucie'}
    assert s._v2_today_event_is_stale(today, past) is False


def test_gabe_vs_unrelated_party_not_stale():
    s = _s()
    today = _ev("Gabe's Birthday Celebration", 'Jack')
    past = {'title': "Mia's 7th Birthday Party", 'child_name': 'Jack'}
    assert s._v2_today_event_is_stale(today, past) is False


def test_genuine_restale_same_event_still_caught():
    # A real re-extraction of the SAME event (shared distinctive token) is still
    # shadowed — the drift protection must keep working.
    s = _s()
    today = _ev("Gabe's Birthday Celebration", 'Jack')
    past = {'title': "Gabe's Birthday Celebration", 'child_name': 'Jack'}
    assert s._v2_today_event_is_stale(today, past) is True


def test_generic_placeholder_still_shadowed():
    # When neither side has a distinctive token (pure generic), the overlap rule
    # still governs (drift of a vague "Appointment" is still caught).
    s = _s()
    today = _ev("Doctor Appointment", 'Jack')
    past = {'title': "Doctor Appointment", 'child_name': 'Jack'}
    assert s._v2_today_event_is_stale(today, past) is True


def test_camp_first_day_does_not_shadow_todays_session():
    """Alix 2026-08-25: yesterday's Future Stars first-day row ate
    today's camp session. Same camp, new day — keep it."""
    s = _s()
    today = _ev('Future Stars: Basketball Camp', 'Jack')
    past = {'title': 'Future Stars: Basketball Camp first day',
            'child_name': 'Jack'}
    assert s._v2_today_event_is_stale(today, past) is False


def test_camp_week_begins_does_not_shadow_todays_named_session():
    """Meg 2026-08-25: 'Saltaire Camp Week 8 begins' ate today's
    Swim Team Party and Wild Animal Rescue."""
    s = _s()
    past = {'title': 'Saltaire Camp Week 8 begins — Louie',
            'child_name': 'Louie'}
    assert s._v2_today_event_is_stale(
        _ev('Saltaire Camp: Swim Team Party', 'Louie'), past) is False
    assert s._v2_today_event_is_stale(
        _ev('Saltaire Camp: Wild Animal Rescue Visit', 'Louie'), past) is False


def test_reeval_does_not_shadow_todays_session():
    """Meg 2026-08-25: yesterday's Adler re-eval ate today's evaluation.
    Subject said the eval was today; Today showed only the payment."""
    s = _s()
    today = _ev('Evaluation with Keren Adler, Ph.D.', 'Eddie')
    past = {'title': 'Neuropsychological Re-Evaluation with Dr. Keren Adler',
            'child_name': 'Eddie'}
    assert s._v2_today_event_is_stale(today, past) is False


def test_long_qualifier_eval_does_not_shadow_todays_session():
    """Same 2-day Adler eval if yesterday omitted the Re- hyphen."""
    s = _s()
    today = _ev('Evaluation with Keren Adler, Ph.D.', 'Eddie')
    past = {'title': 'Neuropsychological Evaluation with Dr. Keren Adler',
            'child_name': 'Eddie'}
    assert s._v2_today_event_is_stale(today, past) is False


def test_same_eval_restatement_still_shadowed():
    s = _s()
    today = _ev('Evaluation with Keren Adler', 'Eddie')
    past = {'title': 'Evaluation with Keren Adler', 'child_name': 'Eddie'}
    assert s._v2_today_event_is_stale(today, past) is True
