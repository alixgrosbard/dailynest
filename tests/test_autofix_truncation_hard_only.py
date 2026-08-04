"""AUTOFIX_TRUNCATION_HARD_ONLY — the truncation auto-fix stops amputating
complete titles.

THE DEFECT. `digest_autofix._trim_truncated_text` acted on every rule of
`eval.text_quality.looks_truncated`, including rule 2, the `_DANGLING`
function-word list. That list contains real title words ("class", "bring",
"wearing", "named"), so a COMPLETE title was cut and given an ellipsis — the
auto-fix manufacturing the exact defect it exists to repair. Live, not
theoretical: 93 `kind='auto_fixed'` truncation firings across 27 accounts in 30
days, and the top finding in the nightly QA spot-check on consecutive nights
("First art…", "End of Summer Literacy…").

THE FIX. Detect broadly, act narrowly. `looks_truncated` is UNCHANGED, so the
safety gate and the QA checks keep flagging what they flagged. The auto-fix, when
the flag is on, additionally requires `has_hard_truncation_evidence` — rules 1
(trailing dash) and 3 (unresolved '-- frag' tail), the two that can only be
produced BY a cut.

Default OFF. The OFF path is proven byte-identical to the pre-change code by
`TestOffIsByteIdentical` below, against a golden generated from git HEAD over a
72,614-node corpus (the assertion is not taken on faith — a previous
byte-identity claim on this branch turned out to be wrong).
"""

import hashlib
import json
import os
import unittest
from pathlib import Path

import digest_autofix
from digest_autofix import _trim_truncated_text, apply_autofixes
from eval.text_quality import has_hard_truncation_evidence, looks_truncated
from tests.fixtures_autofix_truncation_corpus import (build_corpus,
                                                      build_html_corpus)

GOLDEN = Path(__file__).parent / "fixtures" / "autofix_truncation_off_golden.json"

# The four specimens the diagnosis reproduced against the working tree. Every one
# is a complete title that the auto-fix was cutting.
COMPLETE_TITLES = (
    "First art class",
    "End of Summer Literacy Class",
    "Outdoor Spin Class",
    "PYA Tackle Football Mandatory Weigh-In",
    # same class, other _DANGLING words that are ordinary title words
    "Send child dressed for the beach party wearing",
    "Room parent volunteers needed to bring",
    "Third grade supply bin, labeled",
)

# Genuinely cut text — the repair must still fire on these.
REALLY_TRUNCATED = (
    "Send child with a water bottle labeled with their name and class for Fi —",
    "Bring a labeled water bottle to the class picnic -",
    "Field trip permission slip due Friday --",
    "Children's Place free shipping offer -- just mak",
)


class _Flag:
    """Set AUTOFIX_TRUNCATION_HARD_ONLY for a block, restore after."""

    def __init__(self, value):
        self.value = value

    def __enter__(self):
        self.prev = os.environ.get('AUTOFIX_TRUNCATION_HARD_ONLY')
        if self.value is None:
            os.environ.pop('AUTOFIX_TRUNCATION_HARD_ONLY', None)
        else:
            os.environ['AUTOFIX_TRUNCATION_HARD_ONLY'] = self.value
        return self

    def __exit__(self, *exc):
        if self.prev is None:
            os.environ.pop('AUTOFIX_TRUNCATION_HARD_ONLY', None)
        else:
            os.environ['AUTOFIX_TRUNCATION_HARD_ONLY'] = self.prev
        return False


class TestHardEvidencePredicate(unittest.TestCase):
    """The predicate itself: evidence of a cut, never suspicion."""

    def test_trailing_dash_is_evidence(self):
        for t in ("...and class for Fi —", "water bottle -", "slip due --",
                  "note –"):
            self.assertTrue(has_hard_truncation_evidence(t), t)

    def test_unresolved_fragment_tail_is_evidence(self):
        self.assertTrue(has_hard_truncation_evidence(
            "Children's Place free shipping offer -- just mak"))

    def test_dangling_word_is_not_evidence(self):
        for t in COMPLETE_TITLES:
            self.assertFalse(has_hard_truncation_evidence(t), t)
        # even the archetypal suspicious sentence: still not EVIDENCE
        self.assertFalse(has_hard_truncation_evidence(
            "Send child to school with a water bottle and"))

    def test_empty_and_none(self):
        self.assertFalse(has_hard_truncation_evidence(""))
        self.assertFalse(has_hard_truncation_evidence(None))
        self.assertFalse(has_hard_truncation_evidence("   "))

    def test_detector_itself_is_unchanged(self):
        """looks_truncated must stay suspicious — the safety gate and the QA
        checks read it, and blinding them is not the goal."""
        self.assertTrue(looks_truncated("First art class"))
        self.assertTrue(looks_truncated(
            "Send child to school with a water bottle and"))
        self.assertFalse(looks_truncated("Back to School Night"))
        self.assertFalse(looks_truncated("Return the form by 7/14"))


class TestFlagOnDoesNotAmputate(unittest.TestCase):
    """The four reproduced specimens, pinned as must-not-amputate."""

    def test_complete_titles_survive(self):
        with _Flag('1'):
            for t in COMPLETE_TITLES:
                self.assertEqual(_trim_truncated_text(t), t, t)

    def test_complete_titles_survive_end_to_end_html(self):
        with _Flag('1'):
            for t in COMPLETE_TITLES:
                html = f'<div data-dn-src="e1"><span>{t}</span></div>'
                fixed, applied = apply_autofixes(html)
                self.assertIn(t, fixed, t)
                self.assertNotIn('truncation', [a['fix'] for a in applied], t)

    def test_real_truncation_is_still_repaired(self):
        with _Flag('1'):
            for t in REALLY_TRUNCATED:
                out = _trim_truncated_text(t)
                self.assertNotEqual(out, t, t)
                self.assertTrue(out.endswith('…'), out)

    def test_clean_text_untouched_either_way(self):
        for flag in (None, '1'):
            with _Flag(flag):
                for t in ("Back to School Night", "Picture Day",
                          "Soccer practice at 4pm",
                          "Send child to school with a labeled bottle."):
                    self.assertEqual(_trim_truncated_text(t), t, (flag, t))

    def test_truthy_spellings(self):
        for v in ('1', 'true', 'yes', 'on', 'TRUE', 'On'):
            with _Flag(v):
                self.assertEqual(_trim_truncated_text("First art class"),
                                 "First art class", v)

    def test_falsy_spellings_keep_old_behaviour(self):
        for v in (None, '', '0', 'false', 'no', 'off', 'maybe'):
            with _Flag(v):
                self.assertEqual(_trim_truncated_text("First art class"),
                                 "First art…", repr(v))

    def test_layout_whitespace_preserved_when_flag_on(self):
        with _Flag('1'):
            self.assertEqual(_trim_truncated_text("\n   First art class\n  "),
                             "\n   First art class\n  ")

    def test_idempotent_with_flag_on(self):
        with _Flag('1'):
            for t in COMPLETE_TITLES + REALLY_TRUNCATED:
                once = _trim_truncated_text(t)
                self.assertEqual(_trim_truncated_text(once), once, t)

    def test_fails_open_to_no_trim(self):
        """An import/predicate failure must KEEP the text, never delete a word."""
        import eval.text_quality as tq
        real = tq.has_hard_truncation_evidence

        def boom(_t):
            raise RuntimeError("boom")

        tq.has_hard_truncation_evidence = boom
        try:
            with _Flag('1'):
                self.assertEqual(_trim_truncated_text("First art class"),
                                 "First art class")
                self.assertEqual(
                    _trim_truncated_text("Field trip permission slip due --"),
                    "Field trip permission slip due --")
        finally:
            tq.has_hard_truncation_evidence = real


class TestOffIsByteIdentical(unittest.TestCase):
    """OFF must be byte-identical to the pre-change code.

    The golden in tests/fixtures/autofix_truncation_off_golden.json was generated
    by running the git HEAD copy of digest_autofix.py + eval/text_quality.py over
    build_corpus() / build_html_corpus(). This test replays the same deterministic
    corpus through the CURRENT code with the flag off and compares hashes, so any
    drift in either module fails here.
    """

    @classmethod
    def setUpClass(cls):
        with open(GOLDEN) as f:
            cls.golden = json.load(f)
        cls.corpus = [s for s in build_corpus() if s]
        cls.html_corpus = build_html_corpus()

    def test_corpus_shape_matches_the_golden(self):
        self.assertEqual(len(self.corpus), self.golden['corpus_size'])
        self.assertEqual(len(self.html_corpus), self.golden['html_corpus_size'])

    def _run(self, fpt_on):
        prev_fpt = os.environ.get('FACT_PRESERVING_TRUNCATION')
        os.environ['FACT_PRESERVING_TRUNCATION'] = '1' if fpt_on else ''
        try:
            h = hashlib.sha256()
            for s in self.corpus:
                out = _trim_truncated_text(s)
                h.update(repr(s).encode() + b'\x1f' + repr(out).encode() + b'\x1e')
            hh = hashlib.sha256()
            for doc in self.html_corpus:
                fixed, applied = apply_autofixes(doc)
                hh.update(fixed.encode() + b'\x1e'
                          + json.dumps(applied, sort_keys=True).encode())
            return h.hexdigest(), hh.hexdigest()
        finally:
            if prev_fpt is None:
                os.environ.pop('FACT_PRESERVING_TRUNCATION', None)
            else:
                os.environ['FACT_PRESERVING_TRUNCATION'] = prev_fpt

    def test_off_matches_golden_fact_preserving_off(self):
        with _Flag(None):
            text_h, html_h = self._run(fpt_on=False)
        g = self.golden['states']['off']
        self.assertEqual(text_h, g['text_sha256'])
        self.assertEqual(html_h, g['html_sha256'])

    def test_off_matches_golden_fact_preserving_on(self):
        """FACT_PRESERVING_TRUNCATION is ON in prod, so this is the live state."""
        with _Flag(None):
            text_h, html_h = self._run(fpt_on=True)
        g = self.golden['states']['on']
        self.assertEqual(text_h, g['text_sha256'])
        self.assertEqual(html_h, g['html_sha256'])

    def test_explicit_off_spellings_match_golden(self):
        g = self.golden['states']['on']
        for v in ('', '0', 'false', 'off'):
            with _Flag(v):
                text_h, _ = self._run(fpt_on=True)
            self.assertEqual(text_h, g['text_sha256'], repr(v))

    def test_golden_sample_replays_exactly(self):
        """Diagnostic companion to the hashes: the recorded pre-change outputs
        replay verbatim, so a failure names the string instead of a digest."""
        prev = os.environ.get('FACT_PRESERVING_TRUNCATION')
        os.environ['FACT_PRESERVING_TRUNCATION'] = '1'
        try:
            with _Flag(None):
                for src, want in self.golden['states']['on']['changed_sample']:
                    self.assertEqual(_trim_truncated_text(src), want, repr(src))
        finally:
            if prev is None:
                os.environ.pop('FACT_PRESERVING_TRUNCATION', None)
            else:
                os.environ['FACT_PRESERVING_TRUNCATION'] = prev

    def test_flag_on_actually_changes_the_corpus(self):
        """Guard against a gate that silently does nothing: ON must diverge from
        the recorded baseline on thousands of nodes, and every divergence must be
        the auto-fix declining to cut (output == input), never a new cut."""
        prev = os.environ.get('FACT_PRESERVING_TRUNCATION')
        os.environ['FACT_PRESERVING_TRUNCATION'] = '1'
        try:
            with _Flag(None):
                off = [_trim_truncated_text(s) for s in self.corpus]
            with _Flag('1'):
                on = [_trim_truncated_text(s) for s in self.corpus]
            # every divergence is the fixer declining to cut, never a new cut
            rescued = [s for s, a, b in zip(self.corpus, off, on) if a != b]
            self.assertGreater(len(rescued), 1000)
            for s, a, b in zip(self.corpus, off, on):
                if a != b:
                    self.assertEqual(b, s, repr(s))
                    self.assertFalse(has_hard_truncation_evidence(s.strip()),
                                     repr(s))
            new_cuts = [s for s, b in zip(self.corpus, on)
                        if b != s and not has_hard_truncation_evidence(s.strip())]
            self.assertEqual(new_cuts, [])
        finally:
            if prev is None:
                os.environ.pop('FACT_PRESERVING_TRUNCATION', None)
            else:
                os.environ['FACT_PRESERVING_TRUNCATION'] = prev


class TestGateReader(unittest.TestCase):
    def test_reads_env_at_call_time(self):
        with _Flag(None):
            self.assertFalse(digest_autofix._hard_truncation_only_enabled())
            os.environ['AUTOFIX_TRUNCATION_HARD_ONLY'] = 'on'
            self.assertTrue(digest_autofix._hard_truncation_only_enabled())


if __name__ == '__main__':
    unittest.main()
