"""The truncation auto-fix acts only on hard evidence of a cut.

THE DEFECT. `digest_autofix._trim_truncated_text` acted on every rule of
`eval.text_quality.looks_truncated`, including rule 2, the `_DANGLING`
function-word list. That list contains real title words ("class", "bring",
"wearing", "named"), so a COMPLETE title was cut and given an ellipsis — the
auto-fix manufacturing the exact defect it exists to repair. Live, not
theoretical: 93 `kind='auto_fixed'` truncation firings across 27 accounts in 30
days, and the top finding in the nightly QA spot-check on consecutive nights
("First art…", "End of Summer Literacy…").

THE FIX. Detect broadly, act narrowly. `looks_truncated` is UNCHANGED, so the
safety gate and the QA checks keep flagging what they flagged. The auto-fix
additionally requires `has_hard_truncation_evidence` — rules 1 (trailing dash)
and 3 (unresolved '-- frag' tail), the two that can only be produced BY a cut.

Shipped 2026-08-03 behind AUTOFIX_TRUNCATION_HARD_ONLY, ON in prod since, made
permanent 2026-09-06: the flag and the looser OFF path are gone. The former
OFF-path golden (`fixtures/autofix_truncation_off_golden.json`) was deleted with
it; the corpus test below pins the invariant that replaced it — the fixer never
cuts a node that carries no hard evidence.
"""

import unittest

from digest_autofix import _trim_truncated_text, apply_autofixes
from eval.text_quality import has_hard_truncation_evidence, looks_truncated
from tests.fixtures_autofix_truncation_corpus import (build_corpus,
                                                      build_html_corpus)

# The specimens the diagnosis reproduced against the working tree. Every one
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


class TestFixerDoesNotAmputate(unittest.TestCase):
    """The reproduced specimens, pinned as must-not-amputate."""

    def test_complete_titles_survive(self):
        for t in COMPLETE_TITLES:
            self.assertEqual(_trim_truncated_text(t), t, t)

    def test_complete_titles_survive_end_to_end_html(self):
        for t in COMPLETE_TITLES:
            html = f'<div data-dn-src="e1"><span>{t}</span></div>'
            fixed, applied = apply_autofixes(html)
            self.assertIn(t, fixed, t)
            self.assertNotIn('truncation', [a['fix'] for a in applied], t)

    def test_real_truncation_is_still_repaired(self):
        for t in REALLY_TRUNCATED:
            out = _trim_truncated_text(t)
            self.assertNotEqual(out, t, t)
            self.assertTrue(out.endswith('…'), out)

    def test_clean_text_untouched(self):
        for t in ("Back to School Night", "Picture Day",
                  "Soccer practice at 4pm",
                  "Send child to school with a labeled bottle."):
            self.assertEqual(_trim_truncated_text(t), t, t)

    def test_layout_whitespace_preserved(self):
        self.assertEqual(_trim_truncated_text("\n   First art class\n  "),
                         "\n   First art class\n  ")

    def test_idempotent(self):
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
            self.assertEqual(_trim_truncated_text("First art class"),
                             "First art class")
            self.assertEqual(
                _trim_truncated_text("Field trip permission slip due --"),
                "Field trip permission slip due --")
        finally:
            tq.has_hard_truncation_evidence = real


class TestCorpusNeverCutsWithoutEvidence(unittest.TestCase):
    """Over the same 70k-node deterministic corpus the old OFF-path golden
    was generated from: every node the fixer changes carries hard evidence,
    and the fixer still fires on thousands of genuinely cut nodes."""

    @classmethod
    def setUpClass(cls):
        cls.corpus = [s for s in build_corpus() if s]

    def test_every_cut_has_hard_evidence(self):
        cut = 0
        for s in self.corpus:
            out = _trim_truncated_text(s)
            if out != s:
                cut += 1
                self.assertTrue(has_hard_truncation_evidence(s.strip()),
                                repr(s))
        self.assertGreater(cut, 100)

    def test_suspicious_but_unevidenced_nodes_are_kept(self):
        kept = 0
        for s in self.corpus:
            core = s.strip()
            if looks_truncated(core) and not has_hard_truncation_evidence(core):
                self.assertEqual(_trim_truncated_text(s), s, repr(s))
                kept += 1
        self.assertGreater(kept, 1000)


if __name__ == '__main__':
    unittest.main()
