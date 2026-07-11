"""FIX 3 — org-name canonicalization against detected-camp names.

canonicalize_org normalizes a fuzzy org label ('Ramapo Camp', 'World Famous
Ramapo Carnival') to the user's canonical detected-camp name ('Ramapo Country
Day Camp') when the org's distinctive tokens are a subset of exactly ONE
detected camp. Two-camp ambiguity and non-camp orgs pass through untouched.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from org_canonical import canonicalize_org

RAMAPO = "Ramapo Country Day Camp"


class TestCanonicalize:
    def test_variant_normalized(self):
        assert canonicalize_org("Ramapo Camp", [RAMAPO]) == RAMAPO

    def test_carnival_variant_normalized(self):
        # 'World Famous Ramapo Carnival' -> distinctive token {'ramapo'} ⊂
        # {'ramapo'} of the detected camp.
        assert canonicalize_org(
            "World Famous Ramapo Carnival", [RAMAPO]) == RAMAPO

    def test_exact_canonical_is_noop(self):
        assert canonicalize_org(RAMAPO, [RAMAPO]) == RAMAPO

    def test_two_camp_ambiguity_untouched(self):
        # 'Ramapo' is a distinctive token of BOTH detected camps -> ambiguous.
        camps = ["Ramapo Country Day Camp", "Ramapo Sports Academy"]
        assert canonicalize_org("Ramapo Camp", camps) == "Ramapo Camp"

    def test_non_camp_org_untouched(self):
        # Elite Gymnastics shares no distinctive token with the detected camp.
        assert canonicalize_org(
            "Elite Gymnastics", [RAMAPO]) == "Elite Gymnastics"

    def test_no_detected_camps_noop(self):
        assert canonicalize_org("Ramapo Camp", []) == "Ramapo Camp"
        assert canonicalize_org("Ramapo Camp", None) == "Ramapo Camp"

    def test_all_generic_org_noop(self):
        # 'Summer Camp' has no distinctive token -> nothing to match on.
        assert canonicalize_org("Summer Camp", [RAMAPO]) == "Summer Camp"

    def test_empty_org_noop(self):
        assert canonicalize_org("", [RAMAPO]) == ""
        assert canonicalize_org(None, [RAMAPO]) is None

    def test_partial_multi_token_subset_matches(self):
        # 'Wildwood Camp' distinctive {'wildwood'} ⊂ {'wildwood'} of the camp.
        camps = ["Camp Wildwood Adventures"]
        assert canonicalize_org("Wildwood Camp", camps) == "Camp Wildwood Adventures"

    def test_org_superset_not_matched(self):
        # org has MORE distinctive tokens than the detected camp -> not a subset,
        # so it's not treated as a variant (conservative).
        camps = ["Ramapo Camp"]
        assert canonicalize_org(
            "Ramapo Wilderness Expedition Camp", camps) == \
            "Ramapo Wilderness Expedition Camp"

    def test_two_camps_one_matches(self):
        camps = ["Ramapo Country Day Camp", "Elite Gymnastics"]
        assert canonicalize_org("Ramapo Camp", camps) == "Ramapo Country Day Camp"


class TestSourceVerification:
    """The org-label fabrication fix: a stored canonical must be verifiable
    against THIS email's sender before it can label the row. The founder's ECFS
    incident is the anchor."""

    ECFS_SENDER = "Summer at ECFS <summercamp@ecfs.org>"

    def test_person_named_canonical_never_wins(self):
        # The exact founder shape: a detected camp named a PERSON ('Erik
        # Landgren at ECFS'). The sender ('Summer at ECFS <summercamp@ecfs.org>')
        # names no Erik Landgren, so the canonical must NOT be applied. The org
        # falls back to what the caller extracted ('Summer at ECFS').
        camps = ["Erik Landgren at ECFS"]
        assert canonicalize_org(
            "Summer at ECFS", camps, source_sender=self.ECFS_SENDER) \
            == "Summer at ECFS"

    def test_matching_canonical_still_canonicalizes(self):
        # A canonical whose tokens ARE in the sender still wins. 'Ramapo Country
        # Day Camp' has distinctive token 'ramapo', present in the domain.
        camps = ["Ramapo Country Day Camp"]
        sender = "Ramapo Camp Office <office@ramapocamp.com>"
        assert canonicalize_org("Ramapo Camp", camps, source_sender=sender) \
            == "Ramapo Country Day Camp"

    def test_verified_by_display_name(self):
        # Canonical whose only distinctive token ('wildwood') is present in the
        # display name (not the domain) still verifies and wins.
        camps = ["Wildwood Day Camp"]
        sender = "Camp Wildwood <hello@cw-mail.campminder.com>"
        assert canonicalize_org("Wildwood Camp", camps, source_sender=sender) \
            == "Wildwood Day Camp"

    def test_none_sender_keeps_legacy_behavior(self):
        # source_sender=None (default) => no verification, legacy behavior.
        camps = ["Erik Landgren at ECFS"]
        assert canonicalize_org("Summer at ECFS", camps) == "Erik Landgren at ECFS"

    def test_bare_address_sender_verifies_on_domain(self):
        camps = ["Ramapo Country Day Camp"]
        assert canonicalize_org(
            "Ramapo Camp", camps, source_sender="office@ramapocamp.com") \
            == "Ramapo Country Day Camp"

    def test_partial_person_canonical_blocked(self):
        # 'Jodi Pfeffer at JCC' — sender is the JCC but names no Jodi Pfeffer.
        camps = ["Jodi Pfeffer at JCC"]
        sender = "JCC Camps <camps@jccmanhattan.org>"
        # org extracted from sender would be 'JCC Camps'; distinctive {'jcc'} ⊂
        # {'jodi','pfeffer','jcc'} but 'jodi'/'pfeffer' aren't in the sender.
        assert canonicalize_org("JCC Camps", camps, source_sender=sender) \
            == "JCC Camps"
