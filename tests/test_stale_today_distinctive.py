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


def test_becky_riverside_first_day_not_shadowed_by_welcome_back():
    """Becky 2026-08-28: first day of school was in the letter, then
    deleted because a Riverside welcome-back two days earlier shared
    the school name. The overnight first-day keep would not have saved
    her — this drop is while today's letter is written."""
    s = _s()
    today = _ev('Riverside School: First Day of School', 'Millie')
    past = {'title': 'Riverside School Welcome Back', 'child_name': 'Millie'}
    assert s._v2_today_event_is_stale(today, past) is False


def test_first_day_of_school_never_cancelled_even_by_same_title():
    # A duplicate first-day row for one extra morning is cheaper than
    # a missing first day. Drift protection yields on this class.
    s = _s()
    today = _ev('Riverside School: First Day of School')
    past = {'title': 'Riverside School: First Day of School',
            'child_name': 'Family'}
    assert s._v2_today_event_is_stale(today, past) is False


def test_last_day_of_school_never_cancelled():
    s = _s()
    today = _ev('Breck School: Last Day of School')
    past = {'title': 'Breck School Spring Celebration',
            'child_name': 'Family'}
    assert s._v2_today_event_is_stale(today, past) is False


def test_shared_school_name_is_not_sameness():
    """Picture Day and Welcome Back at the same school are not the
    same event. The school's own name must not be the whole match."""
    s = _s()
    s._render_children_cache = [
        {'name': 'Millie', 'school': 'Riverside School'},
    ]
    today = _ev('Riverside School: Picture Day', 'Millie')
    past = {'title': 'Riverside School Welcome Back', 'child_name': 'Millie'}
    assert s._v2_today_event_is_stale(today, past) is False


def test_shared_school_name_without_roster_still_not_sameness():
    # 'school' itself is a type-word, not evidence. Even with no roster
    # loaded, Riverside Picture Day must not fall to a welcome-back.
    s = _s()
    today = _ev('Riverside School: Picture Day', 'Millie')
    past = {'title': 'Riverside School Welcome Back', 'child_name': 'Millie'}
    assert s._v2_today_event_is_stale(today, past) is False


def test_same_school_event_restatement_still_shadowed():
    s = _s()
    s._render_children_cache = [
        {'name': 'Millie', 'school': 'Riverside School'},
    ]
    today = _ev('Riverside Curriculum Night', 'Millie')
    past = {'title': 'Riverside Curriculum Night', 'child_name': 'Millie'}
    assert s._v2_today_event_is_stale(today, past) is True


def test_two_schools_generic_events_do_not_shadow():
    """Bugbot on PR 219: stripping school names before the distinctive
    guard made two Family-tagged birthday parties at two schools look
    identical ({birthday, party} vs {birthday, party}). School names
    are not evidence of sameness for overlap, but they still keep
    two events apart when they name different schools."""
    s = _s()
    s._render_children_cache = [
        {'name': 'Millie', 'school': 'Riverside School'},
        {'name': 'Jack', 'school': 'Dalton School'},
    ]
    today = _ev('Riverside School Birthday Party', 'Family')
    past = {'title': 'Dalton School Birthday Party', 'child_name': 'Family'}
    assert s._v2_today_event_is_stale(today, past) is False


def test_same_school_different_hosts_do_not_shadow():
    """Bugbot on PR 220: putting school names back into distinctive
    sets made a shared campus token look like shared identity, so
    Celina's party at Riverside would fall to Russell's at Riverside."""
    s = _s()
    s._render_children_cache = [
        {'name': 'Lucie', 'school': 'Riverside School'},
    ]
    today = _ev("Riverside Celina's Birthday Party", 'Lucie')
    past = {'title': "Riverside Russell's Birthday Party",
            'child_name': 'Lucie'}
    assert s._v2_today_event_is_stale(today, past) is False


def test_school_plus_host_long_qualifier_still_kept():
    """Bugbot on PR 220: subtracting the shared campus token from the
    distinctive sets stole a slot from the long-qualifier guard, so
    yesterday's Neuropsychological Adler Party could eat today's
    Adler Party at the same school."""
    s = _s()
    s._render_children_cache = [
        {'name': 'Eddie', 'school': 'Riverside School'},
    ]
    today = _ev('Riverside Adler Party', 'Eddie')
    past = {'title': 'Riverside Neuropsychological Adler Party',
            'child_name': 'Eddie'}
    assert s._v2_today_event_is_stale(today, past) is False
