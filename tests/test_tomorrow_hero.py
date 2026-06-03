"""Single-item 'Tomorrow' hero must name the EVENT, not just the kid.

Live bug (Anne Bruder, 2026-06-02): the body headline read "Tomorrow: Sam." —
the old code did f"Tomorrow: {kid}" for a single tomorrow item, throwing away
the title and printing just the kid's name (says nothing about WHAT). The fix
mirrors the single-item TODAY path: lead with the title; fall back to
"{kid}'s day" / "1 item".
"""
from datetime import datetime
from digest_sender import DigestSender, DIGEST_STATE_TOMORROW_POPULATED


def _ds():
    ds = DigestSender.__new__(DigestSender)
    ds._v2_now_local = lambda: datetime(2026, 6, 2, 9, 0)   # today = Jun 2
    ds._v2_marquee_time_aware = lambda: False
    ds._v2_first_name = lambda: ''
    return ds


def _hero(this_week, actions=None):
    coral, _ = _ds()._v2_compose_daily_headline(
        [], actions or [], this_week, state=DIGEST_STATE_TOMORROW_POPULATED)
    return coral


def test_single_tomorrow_leads_with_event():
    assert _hero([{'title': 'Field Day', 'child': 'Sam', 'date': '2026-06-03'}]) == 'Tomorrow: Field Day'


def test_single_tomorrow_strips_kid_prefix():
    assert _hero([{'title': 'Sam -- Soccer Practice', 'child': 'Sam', 'date': '2026-06-03'}]) == 'Tomorrow: Soccer Practice'


def test_single_tomorrow_empty_title_falls_back_to_kid_day():
    assert _hero([{'title': '', 'child': 'Sam', 'date': '2026-06-03'}]) == "Tomorrow: Sam's day"


def test_single_tomorrow_family_empty_title_falls_back_to_one_item():
    assert _hero([{'title': '', 'child': 'Family', 'date': '2026-06-03'}]) == 'Tomorrow: 1 item'


def test_single_tomorrow_action_leads_with_task():
    assert _hero([], actions=[{'task': 'Bring permission slip', 'child': 'Sam', 'deadline': '2026-06-03'}]) == 'Tomorrow: Bring permission slip'


def test_two_tomorrow_items_use_count():
    assert _hero([
        {'title': 'Field Day', 'child': 'Sam', 'date': '2026-06-03'},
        {'title': 'Recital', 'child': 'Lou', 'date': '2026-06-03'},
    ]) == 'Tomorrow: 2 items'
