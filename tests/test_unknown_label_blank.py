"""UNKNOWN_LABEL_BLANK_ENABLED — Aug 1 punch list, Fix 3 (allisonrothbart).

item_id 6280410e-f45d-45aa-b6c7-580ce1c8be06, task 'Register child for
Saturday Camp - All About Horses at The Green School (non-refundable, $270
+ $25 gratuity)', child_name stored as the literal string 'Unknown'. Inside
_v2_resolve_pill's Unknown/blank-attribution branch (only reachable when
BLANK_ATTRIBUTION_ENABLED is on), a stored 'Unknown' fell through the SAME
'no program in title' fallback a genuinely blank value uses and rendered a
misleading 'Family' pill for a single-kid paid enrollment.

This flag distinguishes the literal marker 'Unknown' from a truly blank
attribution and a genuinely-asserted 'Family'/'both' value:
  - 'Unknown' + flag ON  -> pill-less (blank)
  - 'Unknown' + flag OFF -> 'Family' (byte-identical to today)
  - ''        (blank)    -> 'Family' fallback UNCHANGED either way (not the
                             bug being fixed here)
  - 'Family' / 'both'    -> 'Family' UNCHANGED always (genuine, never touched)
"""
import shutil
import tempfile
from unittest.mock import MagicMock

import pytest

from database import Database
from digest_sender import DigestSender

NO_ORG_SENDER = "Some Mom <friend@gmail.com>"


@pytest.fixture
def sender():
    d = tempfile.mkdtemp()
    db = Database(db_path=d + "/unknown_blank_test.db")
    uid = db.create_user("unknownblank@example.com", "g-unknownblank", "U User")
    s = DigestSender(gmail_client=MagicMock(), base_url="http://localhost:5000",
                     database=db, user_id=uid)
    yield s
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(autouse=True)
def _clear_flags(monkeypatch):
    for f in ("PROGRAM_PREFIX_ENABLED", "BLANK_ATTRIBUTION_ENABLED",
              "UNKNOWN_PILLLESS_ENFORCED", "UNKNOWN_LABEL_BLANK_ENABLED"):
        monkeypatch.delenv(f, raising=False)


@pytest.fixture
def blank_attribution_on(monkeypatch):
    # Prerequisite chain for the Unknown/blank branch to even run.
    monkeypatch.setenv("PROGRAM_PREFIX_ENABLED", "1")
    monkeypatch.setenv("BLANK_ATTRIBUTION_ENABLED", "1")


@pytest.fixture
def unknown_blank_on(monkeypatch, blank_attribution_on):
    monkeypatch.setenv("UNKNOWN_LABEL_BLANK_ENABLED", "1")


# ------------------------------ flag reader --------------------------------

class TestFlagReader:
    def test_defaults_off(self):
        from digest_sender import _unknown_label_blank_enabled
        assert _unknown_label_blank_enabled() is False

    def test_on_when_set(self, monkeypatch):
        from digest_sender import _unknown_label_blank_enabled
        monkeypatch.setenv("UNKNOWN_LABEL_BLANK_ENABLED", "1")
        assert _unknown_label_blank_enabled() is True


# --------------------------- the reported bug -------------------------------

class TestUnknownRendersBlankWhenFlagOn:
    def test_unknown_action_item_no_org_no_title_hook(self, sender, unknown_blank_on):
        item = {"child_name": "Unknown", "source_sender": NO_ORG_SENDER}
        pill, task = sender._v2_resolve_pill(
            item, "Register child for Saturday Camp - All About Horses "
                  "at The Green School (non-refundable, $270 + $25 gratuity)")
        assert pill is None

    def test_unknown_with_org_but_org_not_in_title(self, sender, unknown_blank_on):
        item = {"child": "Unknown", "source_sender": "Green School <office@greenschool.org>"}
        pill, task = sender._v2_resolve_pill(item, "Register for Saturday Camp")
        assert pill is None


class TestUnknownFallsBackToFamilyWhenFlagOff:
    def test_unknown_renders_family_by_default(self, sender, blank_attribution_on):
        # Prereqs on, new flag OFF -> byte-identical to prior behavior.
        item = {"child_name": "Unknown", "source_sender": NO_ORG_SENDER}
        pill, task = sender._v2_resolve_pill(
            item, "Register child for Saturday Camp - All About Horses")
        assert pill == "Family"

    def test_unknown_renders_family_all_flags_off(self, sender):
        item = {"child_name": "Unknown", "source_sender": NO_ORG_SENDER}
        pill, task = sender._v2_resolve_pill(
            item, "Register child for Saturday Camp - All About Horses")
        # BLANK_ATTRIBUTION_ENABLED itself is off here -> early-return path,
        # which returns the raw value verbatim (unrelated pre-existing
        # behavior, out of scope for this fix).
        assert pill == "Unknown"


# ------------------- genuine Family/blank never regressed -------------------

class TestGenuineFamilyUnaffected:
    def test_parser_asserted_family_stays_family(self, sender, unknown_blank_on):
        item = {"child": "Family", "source_sender": NO_ORG_SENDER}
        pill, task = sender._v2_resolve_pill(item, "All-school field day")
        assert pill == "Family"

    def test_parser_asserted_both_stays_family(self, sender, unknown_blank_on):
        item = {"child": "both", "source_sender": NO_ORG_SENDER}
        pill, task = sender._v2_resolve_pill(item, "Family picnic")
        assert pill == "Family"

    def test_blank_attribution_still_falls_back_to_family(self, sender, unknown_blank_on):
        # A genuinely EMPTY child field is not the literal 'Unknown' marker;
        # this fix is scoped to that exact input value only.
        item = {"child": "", "source_sender": NO_ORG_SENDER}
        pill, task = sender._v2_resolve_pill(item, "Some task with no signal")
        assert pill == "Family"

    def test_named_kid_pill_unaffected(self, sender, unknown_blank_on):
        item = {"child": "Chloe", "source_sender": NO_ORG_SENDER}
        pill, task = sender._v2_resolve_pill(item, "Chloe's registration")
        assert pill == "Chloe"
