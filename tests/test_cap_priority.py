"""Task #4 — cap-coverage on heavy inboxes (digest_sender).

Two stacked trimming systems (count-caps + byte ladder) never ranked by
IMPORTANCE and, at the count-cap overflow, dropped items with NO signpost
(the overflow link was retired to '' on 2026-06-05). This suite pins the fix,
which ships behind CAP_PRIORITY_ENABLED (default-OFF, founder-first):

  * _v2_item_priority — one general importance key for events AND to-dos.
  * _v2_keep_by_priority — keep-set by rank, display chronologically.
  * _v2_overflow_link — restored "+N more ... See your full week -> /history"
    signpost on a POSITIVE count (flag ON); '' on zero and '' when flag OFF.
  * _v2_enforce_final_byte_budget — trims LOWEST priority first when ON;
    byte-identical (farthest-date-first + camp reserve) when OFF.
  * the undated 'Ongoing' ordering uses the generalized key ALWAYS (it is
    already live under todo_surface) and still leads with money/medical.
"""
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import DigestSender, _cap_priority_enabled


@pytest.fixture(autouse=True)
def _clean_flag(monkeypatch):
    """Default the env flag OFF for every test so allowlist/env behavior is
    deterministic regardless of the CI shell's environment."""
    monkeypatch.delenv('CAP_PRIORITY_ENABLED', raising=False)
    yield


def _sender(email='someone@notallowlisted.com'):
    ds = DigestSender.__new__(DigestSender)  # bypass __init__ — pure-logic test
    ds._cached_user_email = email
    ds.base_url = 'https://dailynest.io'
    ds._v2_now_local = lambda: datetime(2026, 7, 1)
    return ds


# --------------------------------------------------------------------------
# The flag gate
# --------------------------------------------------------------------------

def test_gate_default_off_for_non_allowlisted():
    assert _cap_priority_enabled('nobody@example.com') is False


def test_gate_on_for_founder_allowlist():
    assert _cap_priority_enabled('alixgrosbard@gmail.com') is True


def test_gate_env_truthy_enables_fleet(monkeypatch):
    monkeypatch.setenv('CAP_PRIORITY_ENABLED', 'true')
    assert _cap_priority_enabled('nobody@example.com') is True


def test_gate_env_off_value_kills_even_founder(monkeypatch):
    monkeypatch.setenv('CAP_PRIORITY_ENABLED', 'off')
    assert _cap_priority_enabled('alixgrosbard@gmail.com') is False


def test_instance_shim_reads_cached_email():
    assert _sender('alixgrosbard@gmail.com')._cap_priority_on() is True
    assert _sender('nobody@example.com')._cap_priority_on() is False


# --------------------------------------------------------------------------
# _v2_item_priority — tiering + date-proximity tiebreak
# --------------------------------------------------------------------------

def test_priority_tier_order_events_and_actions():
    s = _sender()
    money = s._v2_item_priority({'task': 'Pay the $450 camp balance'})
    medical = s._v2_item_priority({'task': 'Submit the health form'})
    registration = s._v2_item_priority({'task': 'Register before the deadline'})
    forms = s._v2_item_priority({'task': 'Return the permission slip'})
    rsvp = s._v2_item_priority({'task': "RSVP to Mia's birthday party"})
    camp_start = s._v2_item_priority({'title': 'First day of camp'})
    other = s._v2_item_priority({'title': 'Wear red white and blue'})
    # LOWER tuple sorts first = more important
    assert money < medical < registration < forms < rsvp < camp_start < other


def test_priority_reads_event_title_when_no_task():
    s = _sender()
    # An EVENT (title, no task) still ranks by content — a tuition event beats
    # a generic theme-day event.
    tuition = s._v2_item_priority({'title': 'Fall tuition payment due'})
    themeday = s._v2_item_priority({'title': 'Pajama Day'})
    assert tuition < themeday


def test_priority_date_proximity_is_the_tiebreak():
    s = _sender()
    sooner = s._v2_item_priority({'task': 'Pay balance', 'deadline': '2026-07-03'})
    later = s._v2_item_priority({'task': 'Pay balance', 'deadline': '2026-07-30'})
    assert sooner < later  # same tier, sooner survives


def test_priority_fail_open_lowest_tier_on_garbage():
    s = _sender()
    # Non-dict / missing fields must not raise — returns the lowest sentinel.
    key = s._v2_item_priority({})
    assert key == (-10, '9999-99-99', 2, 1)


# --------------------------------------------------------------------------
# _v2_keep_by_priority — keep-set by rank, display chronologically
# --------------------------------------------------------------------------

def test_keep_by_priority_selects_important_and_renders_chronologically():
    s = _sender()
    # 3 slots. Two trivial theme-days dated EARLIEST, plus a far tuition +
    # medical form. Plain [:3] chronological would keep the two theme-days and
    # drop the money/medical items. Priority keep must retain money+medical.
    items = [
        {'task': 'Wear green today', 'deadline': '2026-07-02'},
        {'task': 'Bring a hat', 'deadline': '2026-07-03'},
        {'task': 'Pay the $600 tuition balance', 'deadline': '2026-07-10'},
        {'task': 'Submit health form', 'deadline': '2026-07-08'},
    ]
    kept = s._v2_keep_by_priority(items, 3)
    assert len(kept) == 3
    tasks = [k['task'] for k in kept]
    assert 'Pay the $600 tuition balance' in tasks
    assert 'Submit health form' in tasks
    # survivors are displayed in chronological (deadline) order
    deadlines = [k['deadline'] for k in kept]
    assert deadlines == sorted(deadlines)


def test_keep_by_priority_noop_when_under_cap():
    s = _sender()
    items = [{'task': 'a', 'deadline': '2026-07-02'}]
    assert s._v2_keep_by_priority(items, 8) == items


# --------------------------------------------------------------------------
# _v2_overflow_link — restored signpost, gated
# --------------------------------------------------------------------------

def test_overflow_link_positive_count_when_flag_on():
    s = _sender('alixgrosbard@gmail.com')  # allowlist -> flag on
    html = s._v2_overflow_link(3)
    assert '+3 more this week' in html
    assert '/history' in html
    assert 'See your full week' in html


def test_overflow_link_zero_count_is_empty_even_when_on():
    s = _sender('alixgrosbard@gmail.com')
    assert s._v2_overflow_link(0) == ''
    assert s._v2_overflow_link(-5) == ''


def test_overflow_link_empty_when_flag_off():
    s = _sender('nobody@example.com')  # not allowlisted, env unset
    assert s._v2_overflow_link(9) == ''


# --------------------------------------------------------------------------
# Undated 'Ongoing' ordering (uses the general key ALWAYS) still leads money
# --------------------------------------------------------------------------

def test_undated_ongoing_orders_money_medical_first():
    s = _sender()
    undated = [
        {'task': 'Find a safe place for the forms'},
        {'task': 'Submit the health form'},
        {'task': 'Pay the outstanding $200 balance'},
        {'task': 'Contact the office if interested'},
    ]
    ordered = [a for _, a in sorted(
        enumerate(undated), key=lambda ia: (s._v2_item_priority(ia[1]), ia[0]))]
    tasks = [a['task'] for a in ordered]
    assert tasks[0] == 'Pay the outstanding $200 balance'   # money leads
    assert tasks[1] == 'Submit the health form'             # medical next
    assert tasks[-1] in (
        'Find a safe place for the forms', 'Contact the office if interested')


# --------------------------------------------------------------------------
# Byte-ladder trim order — lowest priority first (ON) vs farthest-date (OFF)
# --------------------------------------------------------------------------

def _byte_ladder_case(s):
    """Two far-future rows: a low-priority theme-day (sooner) and a
    high-priority tuition payment (later). Budget forces exactly one trim."""
    pad = 'p' * 90000
    money_row = '<tr><td>MONEY-ROW</td></tr>' + 'M' * 2000
    other_row = '<tr><td>OTHER-ROW</td></tr>' + 'O' * 2000
    html_out = pad + money_row + other_row
    la_rows = [
        ('2026-07-20', other_row, None,
         s._v2_item_priority({'title': 'Wear pajamas theme day', 'date': '2026-07-20'})),
        ('2026-07-21', money_row, None,
         s._v2_item_priority({'title': 'Tuition balance payment due',
                              'deadline': '2026-07-21'})),
    ]
    return html_out, la_rows


def test_byte_ladder_on_trims_lowest_priority_first():
    s = _sender('alixgrosbard@gmail.com')  # flag on
    html_out, la_rows = _byte_ladder_case(s)
    out = s._v2_enforce_final_byte_budget(html_out, la_rows, budget=92500)
    assert 'MONEY-ROW' in out            # high priority survives
    assert 'OTHER-ROW' not in out        # low priority trimmed
    assert 'more coming up' in out       # signposted, not silently dropped


def test_byte_ladder_off_is_farthest_date_first():
    s = _sender('nobody@example.com')  # flag off -> legacy date-order
    html_out, la_rows = _byte_ladder_case(s)
    out = s._v2_enforce_final_byte_budget(html_out, la_rows, budget=92500)
    # Legacy trims the FARTHEST date first (money row is 07-21, farther than
    # the 07-20 theme day) — proving OFF keeps the old date-only behavior.
    assert 'MONEY-ROW' not in out
    assert 'OTHER-ROW' in out


def test_byte_ladder_under_budget_is_untouched():
    s = _sender('alixgrosbard@gmail.com')
    html_out, la_rows = _byte_ladder_case(s)
    # Budget above the size -> returned verbatim (no trim, no signpost).
    big = len(html_out.encode('utf-8')) + 1000
    out = s._v2_enforce_final_byte_budget(html_out, la_rows, budget=big)
    assert out == html_out
