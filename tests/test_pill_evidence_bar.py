"""PILL_EVIDENCE_BAR — render bar in DigestSender._v2_resolve_pill.

When the flag is ON and an item carries attribution_evidence='inferred', the
resolver demotes it to the SAME pill-less + org-forced-title path the Unknown
branch uses (a pill is a claim requiring evidence). Grounded evidence classes
(named_in_source / single_kid_household / enrolled_program / user_binding) and
NULL/legacy evidence keep the pill. When the flag is OFF, behavior is unchanged
(byte-identical), but the resolver shadow-counts what a flip would demote.

The bar composes with UNKNOWN_PILLLESS_ENFORCED (it reuses that branch's
org-force machinery) — so it requires all four flags to actively demote.
"""
import shutil
import tempfile
from unittest.mock import MagicMock

import pytest

from database import Database
from digest_sender import DigestSender

CAMP_SENDER = "Camp Wildwood <camp@campwildwood.org>"


@pytest.fixture
def sender():
    d = tempfile.mkdtemp()
    db = Database(db_path=d + "/evbar_test.db")
    uid = db.create_user("evbar@example.com", "g-evbar", "Ev User")
    s = DigestSender(gmail_client=MagicMock(), base_url="http://localhost:5000",
                     database=db, user_id=uid)
    yield s
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(autouse=True)
def _clear_flags(monkeypatch):
    for f in ("PROGRAM_PREFIX_ENABLED", "BLANK_ATTRIBUTION_ENABLED",
              "UNKNOWN_PILLLESS_ENFORCED", "PILL_EVIDENCE_BAR"):
        monkeypatch.delenv(f, raising=False)


@pytest.fixture
def prereqs_on(monkeypatch):
    # Everything the bar needs EXCEPT the bar flag itself.
    monkeypatch.setenv("PROGRAM_PREFIX_ENABLED", "1")
    monkeypatch.setenv("BLANK_ATTRIBUTION_ENABLED", "1")
    monkeypatch.setenv("UNKNOWN_PILLLESS_ENFORCED", "1")


@pytest.fixture
def bar_on(monkeypatch, prereqs_on):
    monkeypatch.setenv("PILL_EVIDENCE_BAR", "1")


# ------------------------------ flag reader --------------------------------

class TestFlagReader:
    def test_defaults_off(self, monkeypatch):
        from digest_sender import _pill_evidence_bar_enabled
        assert _pill_evidence_bar_enabled() is False

    def test_off_without_prereq_even_if_env_set(self, monkeypatch):
        from digest_sender import _pill_evidence_bar_enabled
        monkeypatch.setenv("PILL_EVIDENCE_BAR", "1")
        # Prereq (UNKNOWN_PILLLESS_ENFORCED chain) not set -> still off.
        assert _pill_evidence_bar_enabled() is False

    def test_on_with_all_prereqs(self, bar_on):
        from digest_sender import _pill_evidence_bar_enabled
        assert _pill_evidence_bar_enabled() is True


# ------------------------- bar ON: demotes inferred ------------------------

class TestBarDemotesInferred:
    def test_inferred_kid_demoted_to_pillless_org_title(self, sender, bar_on):
        item = {"child": "Jack", "source_sender": CAMP_SENDER,
                "_attribution_evidence": "inferred"}
        pill, title = sender._v2_resolve_pill(item, "order duffel bag")
        assert pill is None
        assert title == "Camp Wildwood: order duffel bag"

    def test_inferred_kid_kept_when_no_org_extractable(self, sender, bar_on):
        # No org -> can't carry the who -> keep the pill rather than orphan it.
        item = {"child": "Jack", "source_sender": "friend@gmail.com",
                "_attribution_evidence": "inferred"}
        pill, title = sender._v2_resolve_pill(item, "playdate Saturday")
        assert pill == "Jack"
        assert title == "playdate Saturday"

    def test_db_column_key_also_read(self, sender, bar_on):
        # DB-loaded coming_up rows carry 'attribution_evidence' (no underscore).
        item = {"child": "Jack", "source_sender": CAMP_SENDER,
                "attribution_evidence": "inferred"}
        pill, title = sender._v2_resolve_pill(item, "order duffel bag")
        assert pill is None
        assert title == "Camp Wildwood: order duffel bag"


# --------------------- bar ON: grounded evidence keeps pill ----------------

class TestBarKeepsGrounded:
    @pytest.mark.parametrize("ev", [
        "named_in_source", "single_kid_household",
        "enrolled_program", "user_binding",
    ])
    def test_grounded_evidence_keeps_pill(self, sender, bar_on, ev):
        item = {"child": "Jack", "source_sender": CAMP_SENDER,
                "_attribution_evidence": ev}
        pill, title = sender._v2_resolve_pill(item, "order duffel bag")
        assert pill == "Jack"
        assert title == "order duffel bag"

    def test_null_legacy_evidence_keeps_pill(self, sender, bar_on):
        # No evidence stamp at all (legacy row) -> grandfathered, pill kept.
        item = {"child": "Jack", "source_sender": CAMP_SENDER}
        pill, title = sender._v2_resolve_pill(item, "order duffel bag")
        assert pill == "Jack"
        assert title == "order duffel bag"

    def test_multi_kid_enrolled_program_keeps_both_pills(self, sender, bar_on):
        item = {"child": "Jack,Lucie", "source_sender": CAMP_SENDER,
                "_attribution_evidence": "enrolled_program"}
        pill, title = sender._v2_resolve_pill(item, "Camp Closed Monday")
        assert pill == "Jack,Lucie"


# --------------------------- bar OFF: unchanged ----------------------------

class TestBarOffUnchanged:
    def test_inferred_pill_unchanged_when_bar_off(self, sender, prereqs_on):
        # Prereqs on, bar OFF -> inferred pill still renders (byte-identical).
        item = {"child": "Jack", "source_sender": CAMP_SENDER,
                "_attribution_evidence": "inferred"}
        pill, title = sender._v2_resolve_pill(item, "order duffel bag")
        assert pill == "Jack"
        assert title == "order duffel bag"

    def test_inferred_pill_unchanged_all_flags_off(self, sender):
        # Even the resolver's new behavior is gated behind BLANK_ATTRIBUTION.
        item = {"child": "Jack", "source_sender": CAMP_SENDER,
                "_attribution_evidence": "inferred"}
        pill, title = sender._v2_resolve_pill(item, "order duffel bag")
        assert pill == "Jack"
        assert title == "order duffel bag"


# ----------------------- shadow counter (bar OFF) --------------------------

class TestShadowCounter:
    def test_shadow_logs_would_demote_when_off(self, sender, capsys):
        # All flags off: an inferred pill logs a would-demote line + a DB event.
        item = {"child": "Jack", "source_sender": CAMP_SENDER,
                "_attribution_evidence": "inferred"}
        sender._v2_resolve_pill(item, "order duffel bag")
        out = capsys.readouterr().out
        assert "would-demote inferred pill" in out
        events = sender.db.get_quality_events(sender.user_id) \
            if hasattr(sender.db, 'get_quality_events') else None
        # Best-effort DB assertion: the detail was logged.
        if events is not None:
            assert any(e.get('detail') == 'would-demote:inferred' for e in events)

    def test_no_shadow_for_grounded_evidence(self, sender, capsys):
        item = {"child": "Jack", "source_sender": CAMP_SENDER,
                "_attribution_evidence": "named_in_source"}
        sender._v2_resolve_pill(item, "order duffel bag")
        assert "would-demote" not in capsys.readouterr().out

    def test_no_shadow_when_bar_on(self, sender, bar_on, capsys):
        # Bar ON -> it actually demotes, so it must NOT also shadow-log.
        item = {"child": "Jack", "source_sender": CAMP_SENDER,
                "_attribution_evidence": "inferred"}
        sender._v2_resolve_pill(item, "order duffel bag")
        assert "would-demote" not in capsys.readouterr().out
