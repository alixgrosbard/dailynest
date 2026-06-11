"""Regression: tonight's (2026-06-10) production digest rendered extracted
email text with an em-dash ('class size constraints — do not bring siblings').
House rule: NO em-dashes in customer-facing copy (the audience reads them as
AI). Extracted text must pass through the same render chokepoints as titles:
_v2_sanitize_title, the why/description subtitle, and folded sub-lines —
mid-sentence em/en-dashes become ', '.
"""
from digest_sender import DigestSender, _soften_dashes

TONIGHT = ("Note: siblings cannot be accommodated at the party due to "
           "class size constraints — do not bring siblings")


def _sender():
    return DigestSender(None, "https://dailynest.io", None, user_id=None)


# ---- the helper itself ----

def test_tonights_exact_string():
    assert _soften_dashes(TONIGHT) == (
        "Note: siblings cannot be accommodated at the party due to "
        "class size constraints, do not bring siblings")


def test_dash_variants():
    assert _soften_dashes("a — b") == "a, b"
    assert _soften_dashes("a—b") == "a, b"
    assert _soften_dashes("a – b") == "a, b"
    assert _soften_dashes("a -- b") == "a, b"


def test_unspaced_en_dash_range_is_left_alone():
    assert _soften_dashes("Pickup 3–5 PM") == "Pickup 3–5 PM"


def test_em_dash_between_digits_keeps_the_range():
    # Pre-ship fix (2026-06-10): '3—5 PM' -> '3, 5 PM' corrupted ranges.
    assert _soften_dashes("3—5 PM") == "3-5 PM"
    assert _soften_dashes("9:00—11:30 AM") == "9:00-11:30 AM"


def test_range_and_sentence_dash_in_one_string():
    assert _soften_dashes("Pickup runs 3—5 PM — bring a snack") == \
        "Pickup runs 3-5 PM, bring a snack"


def test_leading_and_trailing_dashes_are_stripped_not_comma_d():
    assert _soften_dashes("— do not bring siblings") == "do not bring siblings"
    assert _soften_dashes("Drop-off is optional —") == "Drop-off is optional"


def test_hyphenated_words_untouched():
    assert _soften_dashes("Drop-off is optional") == "Drop-off is optional"


# ---- render chokepoints ----

def test_sanitize_title_replaces_em_dash():
    out = _sender()._v2_sanitize_title(TONIGHT)
    assert "—" not in out
    assert "constraints, do not bring siblings" in out


def test_action_row_render_has_no_em_dash():
    html = _sender()._v2_render_sorted_rows(
        [{"task": TONIGHT, "child": "Family", "deadline": "2026-06-11"}], [])
    assert "—" not in html and "&#8212;" not in html
    assert "constraints, do not bring siblings" in html


def test_event_row_render_has_no_em_dash():
    html = _sender()._v2_render_sorted_rows(
        [], [{"title": "Benny's birthday party — drop-off optional",
              "child": "Jack", "date": "2026-06-11"}])
    assert "—" not in html and "&#8212;" not in html


def test_why_description_subtitle_has_no_em_dash():
    html = DigestSender._v2_why_subtitle(
        {"task": "RSVP for the party",
         "description": "Siblings cannot be accommodated at the party due to "
                        "class size constraints — do not bring siblings."})
    assert "—" not in html and "&#8212;" not in html


def test_folded_sublines_have_no_em_dash():
    s = _sender()
    folded = s._v2_fold_logistics([
        {"task": "Have child wear Knicks gear to Benny's birthday party",
         "child": "Family", "deadline": "2026-06-11", "gmail_id": "g1"},
        {"task": TONIGHT, "child": "Family", "deadline": "2026-06-11",
         "gmail_id": "g1"},
        {"task": "Decide whether to use drop-off option at Benny's birthday party",
         "child": "Jack", "deadline": "2026-06-11", "gmail_id": "g1"},
    ])
    html = s._v2_render_sorted_rows(folded, [])
    assert "—" not in html and "&#8212;" not in html
    assert "constraints, do not bring siblings" in html
