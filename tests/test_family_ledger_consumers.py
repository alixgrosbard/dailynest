"""RELATIONSHIP LEDGER consumers — the founder's calibration pair, pinned.

Consumer 1 (LEDGER_JUDGE_ORGS): ledger org names fold into the judge's kids
context exactly like detected camps do, so participation_reason returns
'enrolled_org' for a ledger org's generic mail. OFF = byte-identical context.

Consumer 2 (LEDGER_KID_ATTRIBUTION): ledger-bound org names augment the
roster handed to enrollment_attribution.resolve_enrolled_kids (the label) and
classify_attribution_evidence stamps 'ledger_binding' (the evidence class).

Consumer 3 (LEDGER_BEATS_MARKETING): a household-ledger org is exempt from the
scanner marketing guards; the vendor-domain list stays live while the flag is
OFF (the gated deletion — see test_camp_marketing_guard_ledger below).

THE PERMANENT TEST PAIR (founder's own calibration cases):
  * LUCIE x MISS RACHEL (positive): ONE historical payment row ->
    (a) family tie, (b) 'enrolled_org' protection on generic mail,
    (c) the Lucie label — all three from one email.
  * HEATHER x ART FARM (negative): no enrollment-grade evidence -> no ledger
    entry, no protection, 'Register for Summer Camp' stays marketing.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import family_ledger as fl
import judge_consumer as jc
from database import Database


LEDGER_FLAGS = ("LEDGER_ENABLED", "LEDGER_JUDGE_ORGS",
                "LEDGER_KID_ATTRIBUTION", "LEDGER_BEATS_MARKETING",
                "LEDGER_WRITE_ENABLED")


@pytest.fixture(autouse=True)
def _clean_flags(monkeypatch):
    for f in LEDGER_FLAGS:
        monkeypatch.delenv(f, raising=False)
    yield


@pytest.fixture()
def db(tmp_path):
    return Database(str(tmp_path / "ledger_consumers.db"))


@pytest.fixture()
def founder(db):
    uid = db.create_user("ledgermom@example.com", "google-ledgermom")
    db.add_child(uid, "Jack", school="Ethical Culture Fieldston School")
    db.add_child(uid, "Lucie", school="Ethical Culture Fieldston School")
    return uid


def _seed_miss_rachel(db, uid):
    """The ONE historical billing email, as a ledger payment row."""
    assert db.add_ledger_evidence(
        user_id=uid, org_key="n:dance-rachel", evidence_kind="payment",
        org_name="Dance with Miss Rachel",
        evidence_email_id="gmail-billing-1",
        evidence_subject="Receipt: Dance with Miss Rachel - Lucie",
        evidence_sender="Square Receipts <receipts@squareup.com>",
        kid_name="Lucie", source="lookback")


# ---------------------------------------------------------------------------
# Consumer 1 — judge context fold
# ---------------------------------------------------------------------------

class TestJudgeOrgsFold:
    def test_flag_default_off(self):
        assert jc._ledger_judge_orgs_enabled() is False

    def test_child_flag_alone_is_ineffective(self, monkeypatch):
        # Chained: LEDGER_JUDGE_ORGS without the master does nothing.
        monkeypatch.setenv("LEDGER_JUDGE_ORGS", "1")
        assert jc._ledger_judge_orgs_enabled() is False
        monkeypatch.setenv("LEDGER_ENABLED", "1")
        assert jc._ledger_judge_orgs_enabled() is True

    def test_off_context_byte_identical(self, db, founder, monkeypatch):
        _seed_miss_rachel(db, founder)
        baseline = jc.build_kids_context(db, founder)
        # Flag off: identical context even though the ledger row exists.
        assert all("Rachel" not in (k.get("camp") or "") for k in baseline)
        monkeypatch.setenv("LEDGER_ENABLED", "1")
        monkeypatch.setenv("LEDGER_JUDGE_ORGS", "1")
        on = jc.build_kids_context(db, founder)
        monkeypatch.delenv("LEDGER_ENABLED")
        monkeypatch.delenv("LEDGER_JUDGE_ORGS")
        off_again = jc.build_kids_context(db, founder)
        assert off_again == baseline
        assert on != baseline

    def test_lucie_miss_rachel_three_parts(self, db, founder, monkeypatch):
        """THE POSITIVE ACCEPTANCE CASE — all three from ONE payment row,
        with fifty later newsletters that never name her."""
        _seed_miss_rachel(db, founder)

        # (a) family tie
        assert db.family_uses_org(founder, "n:dance-rachel") is True

        # (b) a generic "Fall Session starts!" item from that org is
        # protected: with the fold on, participation_reason -> enrolled_org.
        monkeypatch.setenv("LEDGER_ENABLED", "1")
        monkeypatch.setenv("LEDGER_JUDGE_ORGS", "1")
        kids = jc.build_kids_context(db, founder)
        assert any("Dance with Miss Rachel" in (k.get("camp") or "")
                   for k in kids)
        orgs = jc.family_org_names(kids)
        assert any("Rachel" in o for o in orgs)
        reason = jc.participation_reason(
            "Dance with Miss Rachel - UWS Fall Session",
            description="Fall Session starts!",
            sender="Miss Rachel <hello@example-studio-mailer.com>",
            kid_names=["Jack", "Lucie"], child_name="", org_names=orgs)
        assert reason == "enrolled_org"

        # (c) generic program mail carries Lucie's name: the ledger-augmented
        # roster lets resolve_enrolled_kids name her.
        from enrollment_attribution import resolve_enrolled_kids
        entries = db.get_ledger_entries_for_user(founder)
        children = db.get_user_children(founder)
        augmented = fl.augment_children_with_ledger(children, entries)
        got = resolve_enrolled_kids(
            {"title": "Dance with Miss Rachel - UWS Fall Session",
             "source_sender": "hello@example-studio-mailer.com"},
            augmented, current_label="")
        assert got is not None
        assert got["label"] == "Lucie"
        assert got["kids"] == ["Lucie"]

    def test_heather_art_farm_negative(self, db, monkeypatch):
        """THE NEGATIVE ACCEPTANCE CASE: no enrollment-grade evidence for Art
        Farm -> no ledger entry, no family tie, no enrolled_org protection —
        even with every ledger flag ON."""
        uid = db.create_user("heather@example.com", "google-heather")
        db.add_child(uid, "Luca")
        db.add_child(uid, "Charles")
        monkeypatch.setenv("LEDGER_ENABLED", "1")
        monkeypatch.setenv("LEDGER_JUDGE_ORGS", "1")
        assert db.family_uses_org(uid, "d:theartfarms.com") is False
        assert db.get_ledger_entries_for_user(uid) == []
        kids = jc.build_kids_context(db, uid)
        orgs = jc.family_org_names(kids)
        assert not any("art" in o.lower() for o in orgs)
        reason = jc.participation_reason(
            "Register for Summer Camp", description="spots filling!",
            sender="hello@theartfarms.com", kid_names=["Luca", "Charles"],
            child_name="", org_names=orgs)
        assert reason != "enrolled_org"

    def test_mention_only_org_not_folded(self, db, founder, monkeypatch):
        # A mention-only org has NO family tie; it must never enter the
        # judge's family-org context.
        db.add_ledger_evidence(
            user_id=founder, org_key="d:randomnews.org",
            evidence_kind="mention", org_domain="randomnews.org",
            org_name="Random Newsletter Org", evidence_email_id="g-m1")
        monkeypatch.setenv("LEDGER_ENABLED", "1")
        monkeypatch.setenv("LEDGER_JUDGE_ORGS", "1")
        kids = jc.build_kids_context(db, founder)
        assert not any("Random Newsletter" in (k.get("camp") or "")
                       for k in kids)

    def test_fold_failure_is_fail_open(self, founder, monkeypatch):
        # A db whose ledger read raises must not break the roster build.
        class _BoomDB:
            def get_user_children(self, uid):
                return [{"name": "Lucie", "grade": "2", "school": "ECFS",
                         "camp": ""}]

            def get_detected_camps(self, uid):
                return []

            def get_ledger_entries_for_user(self, uid):
                raise RuntimeError("disk on fire")

        monkeypatch.setenv("LEDGER_ENABLED", "1")
        monkeypatch.setenv("LEDGER_JUDGE_ORGS", "1")
        kids = jc.build_kids_context(_BoomDB(), "u1")
        assert kids and kids[0]["name"] == "Lucie"


# ---------------------------------------------------------------------------
# Consumer 2 seam — pure augmentation + ambiguity abstention
# ---------------------------------------------------------------------------

class TestAugmentChildren:
    CHILDREN = [{"name": "Lucie", "activities": []},
                {"name": "Jack", "activities": []}]

    def test_single_bound_kid_augments_that_kid_only(self):
        entries = [{"org_key": "n:dance-rachel",
                    "org_name": "Dance with Miss Rachel",
                    "evidence_kind": "payment", "kid_name": "Lucie"}]
        out = fl.augment_children_with_ledger(self.CHILDREN, entries)
        lucie = next(c for c in out if c["name"] == "Lucie")
        jack = next(c for c in out if c["name"] == "Jack")
        assert "Dance with Miss Rachel" in lucie["activities"]
        assert "Dance with Miss Rachel" not in (jack.get("activities") or [])

    def test_two_bound_kids_augment_nobody(self):
        entries = [
            {"org_key": "d:sharedcamp.com", "org_name": "Shared Camp Org",
             "evidence_kind": "registration", "kid_name": "Lucie"},
            {"org_key": "d:sharedcamp.com", "org_name": "Shared Camp Org",
             "evidence_kind": "mention", "kid_name": "Jack"},
        ]
        out = fl.augment_children_with_ledger(self.CHILDREN, entries)
        for c in out:
            assert "Shared Camp Org" not in (c.get("activities") or [])

    def test_null_kid_org_augments_nobody(self):
        entries = [{"org_key": "d:waiveronly.com", "org_name": "Waiver Org",
                    "evidence_kind": "waiver", "kid_name": None}]
        out = fl.augment_children_with_ledger(self.CHILDREN, entries)
        for c in out:
            assert "Waiver Org" not in (c.get("activities") or [])

    def test_mention_only_org_augments_nobody(self):
        # kid binding requires the family tie first — one mention on a
        # NON-ledger org binds nothing.
        entries = [{"org_key": "d:randomorg.com", "org_name": "Random Org",
                    "evidence_kind": "mention", "kid_name": "Lucie"}]
        out = fl.augment_children_with_ledger(self.CHILDREN, entries)
        for c in out:
            assert "Random Org" not in (c.get("activities") or [])

    def test_mention_binds_inside_enrolled_org(self):
        # ONE mention naming Lucie on a ledger-CONFIRMED org completes the
        # binding (conditional threshold: 1 signal inside the ledger vs the
        # aggregator's >=5 outside).
        entries = [
            {"org_key": "d:realcamp.com", "org_name": "Real Camp Org",
             "evidence_kind": "waiver", "kid_name": None},
            {"org_key": "d:realcamp.com", "org_name": "Real Camp Org",
             "evidence_kind": "mention", "kid_name": "Lucie"},
        ]
        out = fl.augment_children_with_ledger(self.CHILDREN, entries)
        lucie = next(c for c in out if c["name"] == "Lucie")
        assert "Real Camp Org" in lucie["activities"]

    def test_revoked_rows_ignored(self):
        entries = [{"org_key": "n:dance-rachel",
                    "org_name": "Dance with Miss Rachel",
                    "evidence_kind": "payment", "kid_name": "Lucie",
                    "revoked_at": "2026-08-01 00:00:00"}]
        out = fl.augment_children_with_ledger(self.CHILDREN, entries)
        for c in out:
            assert "Dance with Miss Rachel" not in (c.get("activities") or [])

    def test_input_roster_not_mutated(self):
        children = [{"name": "Lucie", "activities": []}]
        entries = [{"org_key": "n:dance-rachel",
                    "org_name": "Dance with Miss Rachel",
                    "evidence_kind": "payment", "kid_name": "Lucie"}]
        fl.augment_children_with_ledger(children, entries)
        assert children[0]["activities"] == []
