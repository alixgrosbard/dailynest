"""NARRATIVE_POST_FILTER_GROUNDING — the NON-empty sibling of
QUIET_SUMMARY_COHERENCE.

Anchor (2026-07-11, jpkafenbaum digest): the AI summary was written and
grounding-checked at parse time, then the judge hid "Bug Safari Week at NY Kids
Club Summer Camp" (pending_events, hidden_reason judge_relevance) at digest
time. The sent digest's intro sold "Bug Safari Week ... on Monday" as the
highlight while the body carried no such item.

The fix (default OFF): after every hide has run and the survivor lists are
final, re-check the summary against what actually shipped. If a MULTI-word
proper noun in the summary survives only in a HIDDEN item (case-insensitive
substring of a hidden item's title/task text, but not of any surviving rendered
item), clear parsed_data['summary'] so the renderer's deterministic fallback
takes over. Items are never touched. Flag OFF = byte-identical. Fail-open.
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import digest_sender as ds


class FlagGate(unittest.TestCase):
    def test_flag_default_off(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('NARRATIVE_POST_FILTER_GROUNDING', None)
            self.assertFalse(ds._narrative_post_filter_grounding_enabled())

    def test_flag_truthy_values(self):
        for v in ('1', 'true', 'yes', 'on', 'ON', 'True'):
            with mock.patch.dict(
                    os.environ, {'NARRATIVE_POST_FILTER_GROUNDING': v}):
                self.assertTrue(ds._narrative_post_filter_grounding_enabled())

    def test_flag_off_values(self):
        for v in ('0', 'false', 'off', 'no', ''):
            with mock.patch.dict(
                    os.environ, {'NARRATIVE_POST_FILTER_GROUNDING': v}):
                self.assertFalse(ds._narrative_post_filter_grounding_enabled())


class ShouldClearDecision(unittest.TestCase):
    """The pure grounding decision used by the pipeline call site."""

    def test_noun_survives_only_in_hidden_item_clears(self):
        # The anchor case: "Bug Safari Week" is in the hidden item and in no
        # surviving row -> the summary is ungrounded, clear it.
        summary = "Bug Safari Week kicks off Monday at NY Kids Club."
        survivors = ["Swim lessons at the Y", "Permission slip for the zoo"]
        hidden = ["Bug Safari Week at NY Kids Club Summer Camp"]
        self.assertTrue(
            ds._post_filter_grounding_should_clear(summary, survivors, hidden))

    def test_noun_present_in_a_survivor_keeps(self):
        # Same summary, but the highlighted program is actually a surviving row
        # -> the intro is grounded, leave it.
        summary = "Bug Safari Week kicks off Monday at NY Kids Club."
        survivors = ["Bug Safari Week at NY Kids Club Summer Camp",
                     "Swim lessons at the Y"]
        hidden = ["Bug Safari Week at NY Kids Club Summer Camp"]
        self.assertFalse(
            ds._post_filter_grounding_should_clear(summary, survivors, hidden))

    def test_no_hidden_items_keeps(self):
        summary = "Bug Safari Week kicks off Monday at NY Kids Club."
        survivors = ["Swim lessons at the Y"]
        hidden = []
        self.assertFalse(
            ds._post_filter_grounding_should_clear(summary, survivors, hidden))

    def test_no_multiword_proper_noun_keeps(self):
        # A calm, program-free opener names nothing to ground.
        summary = "A quiet week ahead."
        survivors = ["Swim lessons"]
        hidden = ["Some hidden promo about a sale"]
        self.assertFalse(
            ds._post_filter_grounding_should_clear(summary, survivors, hidden))

    def test_case_insensitive_match(self):
        summary = "camp yavneh starts monday."  # lowercased -> no proper noun
        # Even if the model lowercased it, no multi-word Capitalized run exists,
        # so nothing to gate on -> keep.
        self.assertFalse(
            ds._post_filter_grounding_should_clear(
                summary, [], ["Camp Yavneh session"]))
        # Properly capitalized summary vs. differently-cased hidden text still
        # matches via the lower() haystack.
        self.assertTrue(
            ds._post_filter_grounding_should_clear(
                "Camp Yavneh starts Monday.", [], ["camp yavneh session"]))

    def test_kid_name_excluded_from_gate(self):
        # "Bug Safari" is hidden; the multi-word run "Emma Bug" would be a false
        # positive if the kid name weren't excluded. Exclude 'Emma' so only real
        # program nouns gate.
        summary = "Emma Bug Safari is on Monday."
        survivors = []
        hidden = ["Bug Safari at camp"]
        # Without excluding the kid name, "Emma Bug Safari" is one run and is not
        # a substring of the hidden text -> would keep. With exclusion, the run
        # splits into "Bug Safari", which IS only in hidden -> clears.
        self.assertTrue(
            ds._post_filter_grounding_should_clear(
                summary, survivors, hidden, exclude=['Emma']))


class FailOpen(unittest.TestCase):
    def test_extractor_exception_keeps_summary(self):
        # If the noun extractor raises, the pipeline call site's try/except
        # leaves the summary untouched. Simulate the extractor blowing up and
        # confirm the decision helper propagates (so the caller's guard catches
        # it) rather than silently returning True.
        with mock.patch.object(
                ds, '_extract_multiword_proper_nouns',
                side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                ds._post_filter_grounding_should_clear(
                    "Bug Safari Week Monday.", [], ["Bug Safari Week camp"])

    def test_none_inputs_do_not_raise(self):
        # Empty/None survivor and hidden lists are handled without error.
        self.assertFalse(
            ds._post_filter_grounding_should_clear("A quiet day.", None, None))


if __name__ == '__main__':
    unittest.main()
