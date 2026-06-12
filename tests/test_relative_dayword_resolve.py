"""Defect 1 (2026-06-12 spot-check, karina.rousou): relative day-words go
stale. Tasks written in a Jun-11 email ("Apply sunblock to child before they
leave home tomorrow", deadline Jun 12) rendered ON Jun 12 still saying
"tomorrow" — wrong by a day for the reader.

Fix: ``_v2_resolve_relative_daywords`` at the render title chokepoint. When a
task/title carries a standalone relative day-word (tomorrow/today/tonight)
AND the row has a resolved date, the word is rewritten to agree with the
render day; when the word is already consistent it's kept verbatim.

Conservative: standalone words only, case-insensitive, never inside
double-quoted names, and rows without a parseable date are untouched.
"""

import datetime

import pytz

from digest_sender import DigestSender

NY = pytz.timezone("America/New_York")

SUNBLOCK = "Apply sunblock to child before they leave home tomorrow"
BATHING_SUIT = "Dress child in bathing suit for school tomorrow"


def _sender(today=datetime.datetime(2026, 6, 12, 7, 0)):
    s = DigestSender(None, "https://dailynest.io", None, user_id=None)
    s._v2_local_now_cache = NY.localize(today)
    return s


# ---- the exact observed shapes -------------------------------------------------

def test_sunblock_tomorrow_rendered_on_deadline_day_becomes_today():
    s = _sender()  # render-today == deadline == Jun 12
    out = s._v2_resolve_relative_daywords(SUNBLOCK, "2026-06-12")
    assert out == "Apply sunblock to child before they leave home today"


def test_bathing_suit_tomorrow_rendered_on_deadline_day_becomes_today():
    s = _sender()
    out = s._v2_resolve_relative_daywords(BATHING_SUIT, "2026-06-12")
    assert out == "Dress child in bathing suit for school today"


def test_day_before_render_keeps_tomorrow():
    # Written Jun 11 for Jun 12, rendered Jun 11: "tomorrow" is correct.
    s = _sender(today=datetime.datetime(2026, 6, 11, 7, 0))
    assert s._v2_resolve_relative_daywords(SUNBLOCK, "2026-06-12") == SUNBLOCK
    assert s._v2_resolve_relative_daywords(BATHING_SUIT, "2026-06-12") == BATHING_SUIT


# ---- the general rule -----------------------------------------------------------

def test_mismatched_word_becomes_concrete_day_name():
    # Row dated Friday Jun 19 (render Fri Jun 12... within 7? Jun 19 is 7 days).
    # Use Monday Jun 15 (3 days out) -> "on Monday".
    s = _sender()
    out = s._v2_resolve_relative_daywords(
        "Send a towel with Elias to school tomorrow", "2026-06-15")
    assert out == "Send a towel with Elias to school on Monday"


def test_far_future_becomes_month_day():
    s = _sender()
    out = s._v2_resolve_relative_daywords(
        "Pack a swimsuit for the trip tomorrow", "2026-06-25")
    assert out == "Pack a swimsuit for the trip on Jun 25"


def test_today_word_consistent_is_kept():
    s = _sender()
    text = "Return the form today"
    assert s._v2_resolve_relative_daywords(text, "2026-06-12") == text


def test_today_word_stale_becomes_tomorrow():
    s = _sender()
    out = s._v2_resolve_relative_daywords("Return the form today", "2026-06-13")
    assert out == "Return the form tomorrow"


def test_tonight_consistent_is_kept():
    s = _sender()
    text = "Concert tickets go on sale tonight"
    assert s._v2_resolve_relative_daywords(text, "2026-06-12") == text


def test_capitalized_word_keeps_capitalization():
    s = _sender()
    out = s._v2_resolve_relative_daywords("Tomorrow is Field Day", "2026-06-12")
    assert out == "Today is Field Day"


# ---- conservatism guards --------------------------------------------------------

def test_no_date_means_no_rewrite():
    s = _sender()
    assert s._v2_resolve_relative_daywords(SUNBLOCK, "") == SUNBLOCK
    assert s._v2_resolve_relative_daywords(SUNBLOCK, None) == SUNBLOCK


def test_unparseable_date_means_no_rewrite():
    s = _sender()
    assert s._v2_resolve_relative_daywords(SUNBLOCK, "soon") == SUNBLOCK


def test_word_inside_quoted_name_untouched():
    s = _sender()
    text = 'Watch the "Tomorrow Land" class video'
    assert s._v2_resolve_relative_daywords(text, "2026-06-12") == text


def test_embedded_word_not_a_match():
    s = _sender()
    text = "Tomorrowland trip forms due"
    assert s._v2_resolve_relative_daywords(text, "2026-06-12") == text


def test_no_dayword_passthrough():
    s = _sender()
    text = "Bring a towel for the picnic"
    assert s._v2_resolve_relative_daywords(text, "2026-06-12") == text


# ---- the render chokepoints actually apply it ------------------------------------

def test_action_row_never_ships_stale_tomorrow():
    # Trailing "tomorrow" is removed by the trailing-date strip; either way
    # the invariant is that the stale word never reaches the reader.
    s = _sender()
    html = s._v2_render_action_row(
        {"task": BATHING_SUIT, "child": "Elias",
         "deadline": "2026-06-12", "_action_id": "", "gmail_id": ""})
    assert "tomorrow" not in html.lower()


def test_action_row_mid_text_tomorrow_becomes_today():
    # Mid-text daywords survive the trailing strip — the resolver must
    # rewrite them.
    s = _sender()
    html = s._v2_render_action_row(
        {"task": "Apply sunblock before they leave home tomorrow morning",
         "child": "Elias", "deadline": "2026-06-12",
         "_action_id": "", "gmail_id": ""})
    assert "home today morning" in html
    assert "tomorrow" not in html.lower()


def test_fold_subline_tomorrow_becomes_today():
    # Fold sub-lines keep FULL task text and bypass the row-title strips —
    # the karina x5 rendered through this path with the stale word intact.
    s = _sender()
    parent = {
        "task": "Camp prep list", "child": "Elias", "deadline": "2026-06-12",
        "_sublines": [
            {"text": BATHING_SUIT,
             "action": {"deadline": "2026-06-12"}},
            {"text": "Send a towel with Elias to school",
             "action": {"deadline": "2026-06-12"}},
        ],
    }
    html = s._v2_sublines_html(parent)
    assert "for school today" in html
    assert "tomorrow" not in html.lower()


def test_event_row_renders_today_not_tomorrow():
    s = _sender()
    html = s._v2_render_event_row(
        {"title": "Picnic at the park tomorrow", "child": "Elias",
         "date": "2026-06-12", "gmail_id": ""})
    assert "tomorrow" not in html.lower()
