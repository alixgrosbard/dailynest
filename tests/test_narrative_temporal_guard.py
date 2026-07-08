"""FIX 1 — narrative temporal-accuracy guard (NARRATIVE_TEMPORAL_GUARD,
default OFF).

Sibling of the grounding guard (proper nouns). This one checks TIME phrases.
A real Jul-7-2026 opener said Spencer's appointment is "this week" but the item
is dated Monday July 13 (NEXT week from the send date). When the flag is ON, a
temporal claim tied to a named rendered item whose date contradicts the phrase
vetoes the summary so the deterministic fallback takes over.

Send date in the fixture is Tuesday July 7, 2026 (this week = Mon Jul 6 - Sun
Jul 12; next week starts Mon Jul 13).
"""
import re
from datetime import datetime, date

import pytest

from digest_sender import (DigestSender, _narrative_temporal_veto,
                           _temporal_claim_ok)


@pytest.fixture(autouse=True)
def _clear_flags(monkeypatch):
    monkeypatch.delenv('NARRATIVE_TEMPORAL_GUARD', raising=False)
    monkeypatch.delenv('NARRATIVE_GROUNDING_ENABLED', raising=False)


def _ds():
    ds = DigestSender.__new__(DigestSender)
    ds._v2_now_local = lambda: datetime(2026, 7, 7, 8, 0)  # Tuesday
    ds._v2_evening_actual = lambda: False
    ds._v2_first_name = lambda: ''
    ds._is_sunday_send = False
    return ds


def _text(ds, summary, this_week=None, actions=None, coming_up=None,
          schedule_changes=None):
    html_out = ds._v2_narrative_html(
        {'summary': summary}, schedule_changes or [], actions or [],
        this_week or [], coming_up or [], state=None)
    return re.sub(r'<[^>]+>', '', html_out).strip()


# ---- _temporal_claim_ok primitive -----------------------------------------

def test_claim_ok_today():
    send = date(2026, 7, 7)
    assert _temporal_claim_ok('today', date(2026, 7, 7), send) is True
    assert _temporal_claim_ok('today', date(2026, 7, 8), send) is False


def test_claim_ok_tomorrow():
    send = date(2026, 7, 7)
    assert _temporal_claim_ok('tomorrow', date(2026, 7, 8), send) is True
    assert _temporal_claim_ok('tomorrow', date(2026, 7, 7), send) is False


def test_claim_ok_this_week_boundaries():
    send = date(2026, 7, 7)  # Tue; week Mon Jul 6 - Sun Jul 12
    assert _temporal_claim_ok('this week', date(2026, 7, 6), send) is True
    assert _temporal_claim_ok('this week', date(2026, 7, 12), send) is True
    assert _temporal_claim_ok('this week', date(2026, 7, 13), send) is False


def test_claim_ok_next_week():
    send = date(2026, 7, 7)
    assert _temporal_claim_ok('next week', date(2026, 7, 13), send) is True
    assert _temporal_claim_ok('next week', date(2026, 7, 12), send) is False


def test_claim_ok_weekday_next_occurrence():
    send = date(2026, 7, 7)  # Tuesday
    # "on monday" -> next Monday is Jul 13.
    assert _temporal_claim_ok('on monday', date(2026, 7, 13), send) is True
    assert _temporal_claim_ok('on monday', date(2026, 7, 6), send) is False


# ---- _narrative_temporal_veto ---------------------------------------------

def test_spencer_this_week_but_next_monday_vetoed():
    # The exact real shape: "this week" + Spencer's item dated next Monday.
    send = date(2026, 7, 7)
    sentence = "Spencer has a doctor's appointment this week to prepare for."
    items = ([], [], [{'title': 'Doctor appointment', 'child': 'Spencer',
                       'date': '2026-07-13'}], [])
    assert _narrative_temporal_veto(sentence, items, send,
                                    kid_names={'Spencer'}) is True


def test_true_this_week_kept():
    send = date(2026, 7, 7)
    sentence = "Spencer has a doctor's appointment this week to prepare for."
    items = ([], [], [{'title': 'Doctor appointment', 'child': 'Spencer',
                       'date': '2026-07-09'}], [])
    assert _narrative_temporal_veto(sentence, items, send,
                                    kid_names={'Spencer'}) is False


def test_tomorrow_false_vetoed():
    send = date(2026, 7, 7)
    sentence = "Jack's soccer game is tomorrow at the field."
    items = ([], [], [{'title': 'Soccer game', 'child': 'Jack',
                       'date': '2026-07-13'}], [])
    assert _narrative_temporal_veto(sentence, items, send,
                                    kid_names={'Jack'}) is True


def test_tomorrow_true_kept():
    send = date(2026, 7, 7)
    sentence = "Jack's soccer game is tomorrow at the field."
    items = ([], [], [{'title': 'Soccer game', 'child': 'Jack',
                       'date': '2026-07-08'}], [])
    assert _narrative_temporal_veto(sentence, items, send,
                                    kid_names={'Jack'}) is False


def test_no_temporal_words_untouched():
    send = date(2026, 7, 7)
    sentence = "Spencer has a doctor's appointment to prepare for."
    items = ([], [], [{'title': 'Doctor appointment', 'child': 'Spencer',
                       'date': '2026-07-13'}], [])
    assert _narrative_temporal_veto(sentence, items, send,
                                    kid_names={'Spencer'}) is False


def test_unmatched_claim_left_alone():
    # "this week" but no item token/kid appears in the sentence -> not false.
    send = date(2026, 7, 7)
    sentence = "A few things are on the calendar this week to keep in mind."
    items = ([], [], [{'title': 'Soccer game', 'child': 'Jack',
                       'date': '2026-07-13'}], [])
    assert _narrative_temporal_veto(sentence, items, send,
                                    kid_names={'Jack'}) is False


# ---- end-to-end through _v2_narrative_html --------------------------------

def test_e2e_spencer_vetoed_when_on():
    ds = _ds()
    summary = "Spencer has an appointment this week that you will want to prepare for."
    items = [{'title': 'Spencer appointment', 'child': 'Spencer',
              'date': '2026-07-13'}]
    import os
    os.environ['NARRATIVE_TEMPORAL_GUARD'] = '1'
    try:
        out = _text(ds, summary, this_week=items)
    finally:
        del os.environ['NARRATIVE_TEMPORAL_GUARD']
    assert 'this week' not in out or 'radar this week' in out
    # The AI opener was dropped; deterministic fallback took over.
    assert out != summary


def test_e2e_flag_off_byte_identical():
    ds = _ds()
    summary = "Spencer has an appointment this week that you will want to prepare for."
    items = [{'title': 'Spencer appointment', 'child': 'Spencer',
              'date': '2026-07-13'}]
    out = _text(ds, summary, this_week=items)
    assert out == summary


def test_e2e_true_claim_kept_when_on(monkeypatch):
    monkeypatch.setenv('NARRATIVE_TEMPORAL_GUARD', '1')
    ds = _ds()
    summary = "Spencer has an appointment this week that you will want to prepare for."
    items = [{'title': 'Spencer appointment', 'child': 'Spencer',
              'date': '2026-07-09'}]
    out = _text(ds, summary, this_week=items)
    assert out == summary


def test_veto_failopen_on_bad_item():
    send = date(2026, 7, 7)
    sentence = "Spencer's appointment is this week."
    # Non-dict item -> fail-open, returns False (kept).
    items = ([], [], [42], [])
    assert _narrative_temporal_veto(sentence, items, send,
                                    kid_names={'Spencer'}) is False
