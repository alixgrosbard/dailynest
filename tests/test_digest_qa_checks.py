"""
Tests for digest_qa_checks — the deterministic (no-LLM) gate + coverage
checks behind the daily Digest Spot-Check QA email.

Every function here is pure: it takes already-extracted structured input
and returns a list of Finding objects. No DB, no Anthropic. The send-path
"graduation seam" lives in the Finding.can_pre_send flag.
"""

import pytest

from digest_qa_checks import (
    Finding,
    check_clip_size,
    check_uneven_distribution,
    CLIP_HTML_WARN_BYTES,
    GMAIL_CLIP_ENCODED_BYTES,
    GMAIL_CLIP_HTML_BYTES,
    HARD_FIT_CEILING,
    FINAL_BYTE_BUDGET,
)


class TestRenderConstantsStayBelowClipLine:
    """The 2026-08-04 fix derived GMAIL_CLIP_HTML_BYTES correctly but left the
    RENDER-side trim thresholds (FINAL_BYTE_BUDGET, HARD_FIT_CEILING) as
    independent hardcoded literals — the same class of bug, just not yet
    fixed for the renderer. This pins the invariant at the code level so the
    two families of constants can never drift apart again the way
    95_000/100_000 drifted from 74_200."""

    def test_ordering_invariant(self):
        assert FINAL_BYTE_BUDGET < HARD_FIT_CEILING <= GMAIL_CLIP_HTML_BYTES

    def test_final_budget_has_real_headroom_under_hard_fit_ceiling(self):
        # "Comfortably below", not just barely under — tiers 1-3 should
        # resolve the overwhelming majority of over-budget digests before
        # the expensive tier 4/5 last resort ever fires.
        assert HARD_FIT_CEILING - FINAL_BYTE_BUDGET >= 5_000

    def test_hard_fit_ceiling_derived_from_encoded_limit_not_hardcoded(self):
        # Guards against someone reintroducing an independent literal:
        # HARD_FIT_CEILING must always be expressible as
        # GMAIL_CLIP_ENCODED_BYTES divided by some inflation factor in the
        # measured 1.34-1.43 range.
        implied_inflation = GMAIL_CLIP_ENCODED_BYTES / HARD_FIT_CEILING
        # +0.01 tolerance for int() truncation when deriving the ceiling.
        assert 1.34 <= implied_inflation <= 1.44


class TestClipSize:
    def test_flags_oversized_digest(self):
        html = "x" * (CLIP_HTML_WARN_BYTES + 5_000)
        findings = check_clip_size(html, user="becky@example.com")
        assert len(findings) == 1
        f = findings[0]
        assert f.check_id == "clip_size"
        assert f.layer == "gate"
        assert f.user == "becky@example.com"

    def test_passes_small_digest(self):
        assert check_clip_size("x" * 1_000, user="jp@example.com") == []

    def test_flags_below_raw_gmail_limit_due_to_encoding_inflation(self):
        # 85KB of HTML is UNDER Gmail's raw ~102KB clip, but transfer-encoding
        # (base64/quoted-printable) inflates it ~30% on the wire, so it WILL
        # clip. The old 102KB-on-HTML check missed exactly this case.
        html = "x" * 85_000
        assert len(check_clip_size(html)) == 1

    def test_counts_utf8_bytes_not_characters(self):
        # "✓" is 3 bytes in UTF-8 — a string well under the char count can
        # still blow the byte budget.
        html = "✓" * (CLIP_HTML_WARN_BYTES // 2)  # ~1.5x the byte budget
        findings = check_clip_size(html)
        assert len(findings) == 1


class TestUnevenDistribution:
    # With a household baseline, the strong signal is: a kid who NORMALLY gets
    # mail suddenly gets none while a sibling dominates. That distinguishes a
    # real mis-attribution from "Leo just had a quiet day".
    def test_flags_when_a_normally_active_kid_gets_nothing(self):
        findings = check_uneven_distribution(
            {"Maya": 9, "Leo": 0},
            registered_kids=["Maya", "Leo"],
            user="parent@example.com",
            baseline_counts={"Maya": 5, "Leo": 4},  # Leo normally ~44% of items
        )
        assert len(findings) == 1
        f = findings[0]
        assert f.check_id == "uneven_distribution"
        assert f.layer == "gate"
        assert "Maya" in f.message
        assert "Leo" in f.message

    def test_no_flag_when_starved_kid_normally_gets_nothing(self):
        # Leo's baseline is ~0 too, so today's 0 is normal, not a bug.
        assert check_uneven_distribution(
            {"Maya": 9, "Leo": 0},
            registered_kids=["Maya", "Leo"],
            baseline_counts={"Maya": 9, "Leo": 0},
        ) == []

    def test_balanced_household_is_clean(self):
        assert check_uneven_distribution(
            {"Maya": 5, "Leo": 5}, registered_kids=["Maya", "Leo"],
            baseline_counts={"Maya": 5, "Leo": 5},
        ) == []

    def test_single_kid_household_never_flags(self):
        assert check_uneven_distribution(
            {"Maya": 12}, registered_kids=["Maya"],
        ) == []

    # Without a baseline, only the extreme single-snapshot case fires, so a
    # fresh deploy doesn't cry wolf on normal day-to-day variance.
    def test_no_baseline_ignores_small_skew(self):
        # 4-0 is 100% but only 4 items and no history -> stay quiet.
        assert check_uneven_distribution(
            {"Maya": 4, "Leo": 0}, registered_kids=["Maya", "Leo"],
        ) == []

    def test_no_baseline_flags_only_strong_skew(self):
        findings = check_uneven_distribution(
            {"Maya": 9, "Leo": 0}, registered_kids=["Maya", "Leo"],
        )
        assert len(findings) == 1
        assert "Leo" in findings[0].message

    def test_matches_kid_names_case_insensitively(self):
        # Renderer emits lowercase; roster is title-case. Must still line up.
        findings = check_uneven_distribution(
            {"maya": 9, "leo": 0},
            registered_kids=["Maya", "Leo"],
            baseline_counts={"Maya": 5, "Leo": 4},
        )
        assert len(findings) == 1

    def test_ignores_family_and_unknown_buckets(self):
        assert check_uneven_distribution(
            {"Maya": 4, "Leo": 4, "Family": 20},
            registered_kids=["Maya", "Leo"],
            baseline_counts={"Maya": 4, "Leo": 4},
        ) == []
