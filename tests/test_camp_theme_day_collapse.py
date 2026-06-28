"""CAMP_THEME_DAY_COLLAPSE (default-OFF): a whole-camp theme day parsed into two
rows on adjacent dates (per-kid drifted relative dates: 'Water Day (Week 3)' ->
Lucie 7/15 AND Jack 7/16) collapses to one row. Render-time consolidation; no
guessed date is persisted. Identical kid-stripped title + same camp + within 1
day. Distinct weeks and far-apart dates stay separate; flag-off is byte-identical.
"""
import os
import event_consolidation as ec


def _row(title, date, child):
    return {'title': title, 'date': date, 'child': child,
            'source_sender': 'Ramapo Country Day Camp <office@ramapocamp.com>',
            'activity_type': 'camp'}


def _on():
    os.environ['CAMP_THEME_DAY_COLLAPSE'] = '1'


def _off():
    os.environ['CAMP_THEME_DAY_COLLAPSE'] = '0'


def test_identical_theme_adjacent_dates_merge():
    _on()
    a = _row('Water Day (Week 3)', '2026-07-15', 'Lucie')
    b = _row('Water Day (Week 3)', '2026-07-16', 'Jack')
    assert ec._same_event(a, b) is True


def test_different_week_does_not_merge():
    _on()
    a = _row('Water Day (Week 3)', '2026-07-15', 'Lucie')
    c = _row('Water Day (Week 4)', '2026-07-22', 'Jack')
    assert ec._same_event(a, c) is False


def test_far_apart_dates_do_not_merge():
    _on()
    a = _row('Water Day (Week 3)', '2026-07-15', 'Lucie')
    d = _row('Water Day (Week 3)', '2026-07-19', 'Jack')  # 4 days
    assert ec._same_event(a, d) is False


def test_different_camp_does_not_merge():
    _on()
    a = _row('Water Day (Week 3)', '2026-07-15', 'Lucie')
    e = dict(_row('Water Day (Week 3)', '2026-07-16', 'Jack'),
             source_sender='Other Camp <office@othercamp.com>')
    assert ec._same_event(a, e) is False


def test_fanout_value_both_kids_still_merges():
    # With SHARED_CAMP_FANOUT on, both rows say 'Lucie,Jack' (same value) but
    # different dates -> still one theme day.
    _on()
    a = _row('Water Day (Week 3)', '2026-07-15', 'Lucie,Jack')
    b = _row('Water Day (Week 3)', '2026-07-16', 'Lucie,Jack')
    assert ec._same_event(a, b) is True


def test_flag_off_is_byte_identical_legacy():
    _off()
    a = _row('Water Day (Week 3)', '2026-07-15', 'Lucie')
    b = _row('Water Day (Week 3)', '2026-07-16', 'Jack')
    assert ec._same_event(a, b) is False  # different dates -> legacy split
