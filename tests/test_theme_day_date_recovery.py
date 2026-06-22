"""Theme-day date recovery (claude_parser.recover_theme_day_dates).

Anchor (founder, 2026-06-22): "Ramapo Water Day (Week 3)" rendered as TWO rows —
Lucie on Wed 7/15 (correct per the parent guide) and Jack on Thu 7/16 (wrong, a
drifted per-kid extraction). The guide is the authority for a theme day's date;
snapping Jack's copy to 7/15 lets the same-camp-same-date merge collapse it into
one row with both kids.

Pure function over an in-memory all_results dict — no LLM, no DB, no network.
"""

from claude_parser import recover_theme_day_dates


def _guide_ev(title, date, kid, sender='office@ramapocamp.com'):
    """A guide-corroborated theme-day event (the authority)."""
    return {'title': title, 'date': date, 'start_time': date,
            'child': kid, 'child_name': kid, 'source_sender': sender,
            'activity_type': 'camp', '_recovered_from': 'camp_guide'}


def _drifted_ev(title, date, kid, sender='office@ramapocamp.com'):
    """A general-parser theme-day copy on a (possibly drifted) date."""
    return {'title': title, 'date': date, 'start_time': date,
            'child': kid, 'child_name': kid, 'source_sender': sender,
            'activity_type': 'camp'}


def test_drifted_copy_snaps_to_guide_date():
    """The anchor case: Jack's 7/16 Water Day snaps to the guide's 7/15."""
    res = {'events': [
        _guide_ev('Water Day', '2026-07-15', 'Lucie'),
        _drifted_ev('Water Day (Week 3)', '2026-07-16', 'Jack'),
    ]}
    corrected = recover_theme_day_dates(res)
    assert len(corrected) == 1
    jack = next(e for e in res['events'] if e['child'] == 'Jack')
    assert jack['date'] == '2026-07-15'
    assert jack['start_time'] == '2026-07-15'
    assert jack['_theme_day_date_recovered']['from'] == '2026-07-16'
    assert jack['_theme_day_date_recovered']['to'] == '2026-07-15'


def test_authority_event_is_untouched():
    res = {'events': [
        _guide_ev('Water Day', '2026-07-15', 'Lucie'),
        _drifted_ev('Water Day (Week 3)', '2026-07-16', 'Jack'),
    ]}
    recover_theme_day_dates(res)
    lucie = next(e for e in res['events'] if e['child'] == 'Lucie')
    assert lucie['date'] == '2026-07-15'
    assert '_theme_day_date_recovered' not in lucie


def test_correct_copy_is_left_alone():
    """A copy already on the guide date is not 'corrected' (no churn)."""
    res = {'events': [
        _guide_ev('Water Day', '2026-07-15', 'Lucie'),
        _drifted_ev('Water Day (Week 3)', '2026-07-15', 'Jack'),
    ]}
    assert recover_theme_day_dates(res) == []


def test_never_crosses_camps():
    """A different camp's Water Day (different domain) is NOT snapped to Ramapo's."""
    res = {'events': [
        _guide_ev('Water Day', '2026-07-15', 'Lucie', sender='office@ramapocamp.com'),
        _drifted_ev('Water Day', '2026-07-20', 'Jack', sender='info@pinecovecamp.com'),
    ]}
    corrected = recover_theme_day_dates(res)
    assert corrected == []
    jack = next(e for e in res['events'] if e['child'] == 'Jack')
    assert jack['date'] == '2026-07-20'  # untouched


def test_ambiguous_two_guide_dates_skips():
    """A camp with TWO distinct Water Days (different weeks) is left untouched
    rather than guessed — the single-authoritative guard."""
    res = {'events': [
        _guide_ev('Water Day (Week 3)', '2026-07-15', 'Lucie'),
        _guide_ev('Water Day (Week 6)', '2026-08-05', 'Lucie'),
        _drifted_ev('Water Day', '2026-07-16', 'Jack'),
    ]}
    assert recover_theme_day_dates(res) == []


def test_no_guide_authority_no_correction():
    """Two drifted copies with NO guide-corroborated authority -> nothing snapped
    (conservative: never invent an authority)."""
    res = {'events': [
        _drifted_ev('Water Day', '2026-07-15', 'Lucie'),
        _drifted_ev('Water Day (Week 3)', '2026-07-16', 'Jack'),
    ]}
    assert recover_theme_day_dates(res) == []


def test_no_domain_falls_back_to_global_unambiguous():
    """A drifted copy with no sender domain snaps to a globally-unambiguous guide
    date for that phrase."""
    res = {'events': [
        _guide_ev('Water Day', '2026-07-15', 'Lucie'),
        {'title': 'Water Day (Week 3)', 'date': '2026-07-16',
         'start_time': '2026-07-16', 'child': 'Jack', 'child_name': 'Jack',
         'activity_type': 'camp'},  # no source_sender
    ]}
    corrected = recover_theme_day_dates(res)
    assert len(corrected) == 1
    assert corrected[0]['date'] == '2026-07-15'


def test_non_theme_day_events_ignored():
    res = {'events': [
        _guide_ev('Water Day', '2026-07-15', 'Lucie'),
        _drifted_ev('First Day of Camp', '2026-06-29', 'Jack'),
    ]}
    corrected = recover_theme_day_dates(res)
    assert corrected == []


def test_empty_and_missing_events_safe():
    assert recover_theme_day_dates({}) == []
    assert recover_theme_day_dates({'events': []}) == []
