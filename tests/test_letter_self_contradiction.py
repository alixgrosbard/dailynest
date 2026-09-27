"""A letter must not argue with itself (2026-08-30).

Felicia's first-ever briefing, caught frozen in review before it sent
(hold 259, 7:01am ET): subject "Your day's clear · Aug 30", opener
"...have no school, camp, or activity rows in this briefing... Nothing
from the girls or Riott landed that belongs on the calendar or the
to-do list." Directly beneath it, three real rendered to-dos — pick up
her daughter's birth certificate at Edgemont, get the school supplies
from the posted lists, review the tablet app — on the weekend school
started.

Two independent defects, pinned here:

1. SUBJECT. The Allison guard (2026-08-25) already refuses "Your day's
   clear" when Today holds a to-do, but asked `iso == today_str`, so an
   UNDATED to-do never matched. Undated is the default shape of a new
   family's backfilled to-dos — exactly the letter the guard exists for.

2. OPENER. The summary is written before the rows are finally assembled,
   so the model can assert emptiness and then emit items. Neither
   existing sibling covered this direction: QUIET_SUMMARY_COHERENCE is
   empty-body/talkative-summary, NARRATIVE_POST_FILTER_GROUNDING is
   full-body/summary-names-a-hidden-row.
"""

import re

import pytest

import digest_sender
from digest_sender import summary_denies_content


# --------------------------------------------------------- opener veto

class TestSummaryDeniesContent:
    FELICIA = (
        "Adaleigh, Paisley, and Riott have no school, camp, or activity "
        "rows in this briefing—today's inbox did not add Edgemont "
        "dates, CTE notes, or forms that need a reply. Nothing from the "
        "girls or Riott landed that belongs on the calendar or the "
        "to-do list.")

    def test_the_real_letter_is_caught(self):
        assert summary_denies_content(self.FELICIA, 3) is True

    def test_same_words_with_an_empty_body_are_fine(self):
        """When the letter really IS empty the opener is honest."""
        assert summary_denies_content(self.FELICIA, 0) is False

    @pytest.mark.parametrize('summary', [
        "Nothing needs you today.",
        "All quiet today. We're watching the inbox.",
        "Nothing on the radar.",
        "Today's clear.",
        "No new items came in overnight.",
        "Today's inbox did not add anything.",
        "Nothing landed that belongs on the calendar.",
    ])
    def test_denial_phrasings(self, summary):
        assert summary_denies_content(summary, 2) is True

    @pytest.mark.parametrize('summary', [
        "A light morning — two things to look at before school.",
        "Picture day is Thursday and the forms are due Friday.",
        "One thing today: sign the field-trip slip.",
        "Busy week: soccer starts Tuesday and the physical is due.",
        "Nothing is more important than the Friday deadline.",
    ])
    def test_ordinary_openers_survive(self, summary):
        """A calm opener is not a denial. False positives here would
        silently strip good writing off every letter."""
        assert summary_denies_content(summary, 3) is False

    def test_empty_and_garbage_are_safe(self):
        assert summary_denies_content('', 3) is False
        assert summary_denies_content(None, 3) is False
        assert summary_denies_content(object(), 3) is False


class TestVetoIsRemovalOnly:
    def test_it_never_invents_text(self):
        """The veto clears the opener; the row-derived fallback writes the
        replacement. Nothing in this module composes prose."""
        import inspect
        src = inspect.getsource(summary_denies_content)
        assert 'return' in src
        # bool-out only: no string building anywhere in the predicate.
        assert '"' not in src.split('"""')[2] or "f'" not in src


# -------------------------------------------------------- subject guard

class TestUndatedTodoBlocksDaysClear:
    def test_guard_counts_undated_todos(self):
        """The shipped predicate must treat a blank deadline as a to-do.

        Pinned at source because the branch sits deep inside
        _v2_subject_lead behind a full render; the one line that was wrong
        is the one worth freezing."""
        import inspect
        src = inspect.getsource(digest_sender.DigestSender._v2_subject_lead)
        assert 'iso == today_str or not iso' in src, (
            'the day-clear honesty check must count UNDATED to-dos; '
            'an undated to-do is still a to-do')

    def test_allison_dated_case_still_covered(self):
        import inspect
        src = inspect.getsource(digest_sender.DigestSender._v2_subject_lead)
        assert 'today_str' in src
