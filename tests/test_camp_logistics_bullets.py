"""Tests for the consolidated-camp-row bullet render (CAMP_LOGISTICS_BULLETS).

When event_consolidation folds a camp first-day's many distinct logistics
sentences (bus pickup, packing list, app setup, office number...) into ONE
survivor row, its description body would otherwise render as a run-on wall.
With CAMP_LOGISTICS_BULLETS=on, the body of a CAMP row that carries multiple
distinct logistics lines renders as a scannable bullet list instead.

The flag is default-OFF and fail-open: off, non-camp, single-line, or any
error -> the existing one-paragraph <div>, byte-identical to prior prod.
"""
import pytest

from digest_sender import DigestSender, _split_camp_logistics


# A multi-sentence folded camp body, modeled on the founder's real Jun 29
# Maplewood first-day row.
_CAMP_WALL = (
    "Send child to camp on first day with 1 large labeled Ziploc bag. "
    "Bus 13: pick-up 8:00 AM at 79th St. & Columbus. "
    "Set up and save the Maplewood Communication Portal app. "
    "Store camp office number 555-867-5309."
)

_CAMP_SENDER = "office@maplewoodcamp.com"
_SCHOOL_SENDER = "news@example-school.org"


def _camp_item(why):
    return {"_why": why, "source_sender": _CAMP_SENDER,
            "title": "Maplewood Country Day Camp"}


def test_multi_sentence_camp_renders_bullets_when_flag_on(monkeypatch):
    monkeypatch.setenv("CAMP_LOGISTICS_BULLETS", "1")
    html = DigestSender._v2_why_subtitle(_camp_item(_CAMP_WALL))
    assert "<ul" in html
    # Four distinct logistics sentences -> four bullets.
    assert html.count("<li") == 4
    assert "Bus 13: pick-up 8:00 AM at 79th St. &amp; Columbus." in html
    assert "555-867-5309" in html
    # The abbreviation '79th St.' must NOT over-split into its own bullet.
    assert html.count("<li") == 4


def test_flag_off_renders_paragraph(monkeypatch):
    monkeypatch.delenv("CAMP_LOGISTICS_BULLETS", raising=False)
    html = DigestSender._v2_why_subtitle(_camp_item(_CAMP_WALL))
    assert "<ul" not in html
    assert "<li" not in html
    assert html.startswith("<div")
    # The full body still renders, just as one paragraph (byte-identical path).
    assert "555-867-5309" in html


def test_single_sentence_camp_stays_paragraph(monkeypatch):
    monkeypatch.setenv("CAMP_LOGISTICS_BULLETS", "1")
    html = DigestSender._v2_why_subtitle(
        _camp_item("Send child to camp on the first day with a labeled bag."))
    assert "<ul" not in html
    assert "<li" not in html
    assert html.startswith("<div")


def test_non_camp_multi_sentence_unchanged(monkeypatch):
    monkeypatch.setenv("CAMP_LOGISTICS_BULLETS", "1")
    item = {"_why": _CAMP_WALL, "source_sender": _SCHOOL_SENDER,
            "title": "PTA Newsletter"}
    html = DigestSender._v2_why_subtitle(item)
    assert "<ul" not in html
    assert "<li" not in html
    assert html.startswith("<div")


def test_fail_open_on_malformed_item(monkeypatch):
    monkeypatch.setenv("CAMP_LOGISTICS_BULLETS", "1")
    # _why is a real multi-sentence string so the render path runs, but the
    # item lacks/has malformed fields the camp check would inspect. Must never
    # raise; falls back to the paragraph render.
    bad = {"_why": _CAMP_WALL, "source_sender": None, "title": None,
           "activity_type": object()}
    html = DigestSender._v2_why_subtitle(bad)
    assert isinstance(html, str)
    # No camp signal resolvable -> paragraph, never an exception.
    assert "<ul" not in html
    assert html.startswith("<div")


def test_split_heuristic_newline_boundary():
    # event_consolidation._fold_description joins folded facets with '\n';
    # newline is the most reliable subline boundary.
    lines = _split_camp_logistics("Pack a bathing suit\nBring a labeled bag\n")
    assert lines == ["Pack a bathing suit", "Bring a labeled bag"]


def test_split_heuristic_dedups_and_drops_empties():
    lines = _split_camp_logistics("Same line.\n\nSame line.\nNew line.")
    assert lines == ["Same line.", "New line."]


def test_split_heuristic_does_not_oversplit_abbreviations():
    lines = _split_camp_logistics(
        "Bus 13: pick-up 8:00 AM at 79th St. & Columbus. Set up the app.")
    assert lines == [
        "Bus 13: pick-up 8:00 AM at 79th St. & Columbus.",
        "Set up the app.",
    ]


def test_activity_type_camp_triggers_bullets(monkeypatch):
    # Spec says camp = activity_type=='camp' OR _looks_like_camp. A row whose
    # title names a camp also qualifies via is_camp_title.
    monkeypatch.setenv("CAMP_LOGISTICS_BULLETS", "1")
    item = {"_why": _CAMP_WALL, "source_sender": "info@example.com",
            "title": "Maplewood Day Camp"}
    html = DigestSender._v2_why_subtitle(item)
    assert "<ul" in html
    assert html.count("<li") == 4
