"""FIX 2 — narrative grounding guard (NARRATIVE_GROUNDING_ENABLED, default OFF).

The narrative opening comes from parsed_data['summary'] (parse-time LLM text).
A real Jul-2026 digest opened "...book Mermaid Inna on GigSalad" while the
rendered item said "Mermaid Entertainment" (quote from "Sultana Taj"). When the
flag is ON, a multi-word proper noun in the summary that is absent from the
rendered items vetoes the summary so the deterministic fallback takes over.
"""
import re

import pytest

from digest_sender import DigestSender, _extract_multiword_proper_nouns


@pytest.fixture(autouse=True)
def _clear_flag(monkeypatch):
    monkeypatch.delenv('NARRATIVE_GROUNDING_ENABLED', raising=False)


def _ds():
    from datetime import datetime
    ds = DigestSender.__new__(DigestSender)
    ds._v2_now_local = lambda: datetime(2026, 7, 4, 8, 0)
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


# ---- proper-noun extractor -------------------------------------------------

def test_extractor_pulls_multiword_nouns():
    got = _extract_multiword_proper_nouns(
        "Sultana Taj booked Mermaid Inna on GigSalad.")
    assert got == ['Sultana Taj', 'Mermaid Inna']  # GigSalad is single-word


def test_extractor_drops_calendar_words():
    assert _extract_multiword_proper_nouns("Camp Yavneh starts Monday.") \
        == ['Camp Yavneh']


def test_extractor_ignores_single_word_and_lowercase():
    assert _extract_multiword_proper_nouns("Today is quiet at Yavneh.") == []


def test_extractor_respects_exclude():
    # Sam is a kid name; "Sam Field" collapses to nothing multi-word.
    assert _extract_multiword_proper_nouns(
        "Sam Field has practice.", exclude=['Sam']) == []


# ---- guard behavior --------------------------------------------------------

def test_mismatched_multiword_noun_vetoed(monkeypatch):
    monkeypatch.setenv('NARRATIVE_GROUNDING_ENABLED', '1')
    ds = _ds()
    summary = "Sultana Taj wants you to book Mermaid Inna for Saturday."
    items = [{'title': 'Mermaid Entertainment', 'child': 'Sam',
              'date': '2026-07-11'}]
    out = _text(ds, summary, this_week=items)
    assert 'Mermaid Inna' not in out
    # Deterministic fallback took over (this_week populated, morning).
    assert 'radar this week' in out


def test_matching_noun_kept(monkeypatch):
    monkeypatch.setenv('NARRATIVE_GROUNDING_ENABLED', '1')
    ds = _ds()
    summary = "Camp Yavneh sent the summer packing list to review."
    items = [{'title': 'Camp Yavneh packing list', 'child': 'Sam',
              'date': '2026-07-11'}]
    out = _text(ds, summary, this_week=items)
    assert out == summary


def test_single_word_mismatch_kept(monkeypatch):
    monkeypatch.setenv('NARRATIVE_GROUNDING_ENABLED', '1')
    ds = _ds()
    # "Yavneh" is a single-word proper noun absent from items -> NOT gated.
    summary = "Yavneh sent a note about the upcoming summer picnic plans."
    items = [{'title': 'Pizza night', 'child': 'Sam', 'date': '2026-07-11'}]
    out = _text(ds, summary, this_week=items)
    assert out == summary


def test_flag_off_leaves_summary_unchanged(monkeypatch):
    monkeypatch.delenv('NARRATIVE_GROUNDING_ENABLED', raising=False)
    ds = _ds()
    summary = "Sultana Taj wants you to book Mermaid Inna for Saturday."
    items = [{'title': 'Mermaid Entertainment', 'child': 'Sam',
              'date': '2026-07-11'}]
    out = _text(ds, summary, this_week=items)
    assert out == summary


def test_exception_path_keeps_summary(monkeypatch):
    monkeypatch.setenv('NARRATIVE_GROUNDING_ENABLED', '1')
    ds = _ds()
    summary = "Mermaid Inna is booked for the class party on Saturday."
    # A non-dict item makes the guard's _it.get(...) raise -> fail-open (kept),
    # and because the summary is valid length it never reaches the else branch.
    out = _text(ds, summary, schedule_changes=[42],
                this_week=[{'title': 'x', 'date': '2026-07-11'}])
    assert out == summary
