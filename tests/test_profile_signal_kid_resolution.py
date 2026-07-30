"""September class audit GAP 1a — teacher/school/grade signals from emails
that never name the kid must still reach the per-kid MEMORY.

Measured failure (founder's real Sept-2025 corpus, 2026-07-29): a welcome-back
email naming teacher "Sarah Shugar" parsed correctly
(teacher_signal_extracted=True) but never wrote
(teacher_signal_would_write=False) because the mail-merged body never names
the kid, so the no-fabrication rule emits child="Unknown" and every persist
gate drops it.

The fix resolves the kid for the WRITE path only, from stores we already
keep, and records HOW. Never invents a name; 0 or 2+ candidates abstain.
DISPLAY is untouched and pinned here.

FACT CORRECTION (2026-07-30, prod kid_profiles verified): Sarah Shugar
teaches JACK (grade 1, classroom 1S), not Lucie -- earlier versions of these
fixtures had it backwards. And in the founder's REAL household both kids
attend ECFS, so on the actual Shugar email this resolver ABSTAINS by design
(multi_kid_school; pinned in test_flag_on_two_kids_same_school_still_drops).
The single-kid-at-ECFS fixtures below prove the MECHANISM, not the founder's
own outcome; grade-scoped resolution is the proposed (unbuilt) follow-up for
multi-kid-same-school households.

Flag: PROFILE_SIGNAL_KID_RESOLUTION_ENABLED (default OFF).
"""
import json
import shutil
import tempfile
import types
from unittest.mock import MagicMock

import pytest

from attribution_rules import (
    PROFILE_SIGNAL_UNRESOLVED_CHILD,
    profile_signal_child_is_unresolved,
    profile_signal_resolution_enabled,
    resolve_profile_signal_kid,
    resolve_profile_signal_kid_with_db,
)
from database import Database

ECFS = "Ethical Culture Fieldston School"
ECFS_SENDER = "Ethical Culture Fieldston School <lowerschool@ecfs.org>"
# The real-world hard case: the sender's display name is an ACRONYM, so the
# school name never appears in the sender string. Only a stored binding can
# resolve it.
ECFS_ACRONYM_SENDER = "ECFS <communications@ecfs.org>"


@pytest.fixture(autouse=True)
def _flag_off(monkeypatch):
    monkeypatch.delenv("PROFILE_SIGNAL_KID_RESOLUTION_ENABLED", raising=False)


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv("PROFILE_SIGNAL_KID_RESOLUTION_ENABLED", "1")


@pytest.fixture
def db():
    d = tempfile.mkdtemp()
    database = Database(db_path=d + "/profile_resolution.db")
    yield database
    shutil.rmtree(d, ignore_errors=True)


def _user(db, kids):
    """Create a user with kids = [(name, school), ...]."""
    uid = db.create_user("gap1a@example.com", "g-gap1a", "Gap Parent")
    for name, school in kids:
        db.add_child(uid, name, school=school)
    return uid


def _correction_binding(db, uid, domain, kid):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO sender_kid_bindings (user_id, domain, kid_name, source) "
            "VALUES (?, ?, ?, 'correction')", (uid, domain, kid))
        conn.commit()


# ============================ the flag reader ==============================

class TestFlag:
    def test_defaults_off(self):
        assert profile_signal_resolution_enabled() is False

    def test_on(self, flag_on):
        assert profile_signal_resolution_enabled() is True

    @pytest.mark.parametrize("val", ["1", "true", "YES", "on"])
    def test_truthy_spellings(self, monkeypatch, val):
        monkeypatch.setenv("PROFILE_SIGNAL_KID_RESOLUTION_ENABLED", val)
        assert profile_signal_resolution_enabled() is True

    @pytest.mark.parametrize("val", ["0", "", "false", "no"])
    def test_falsy_spellings(self, monkeypatch, val):
        monkeypatch.setenv("PROFILE_SIGNAL_KID_RESOLUTION_ENABLED", val)
        assert profile_signal_resolution_enabled() is False


class TestUnresolvedChild:
    @pytest.mark.parametrize("v", ["Family", "unknown", "BOTH", "", "  ", None])
    def test_unresolved_values(self, v):
        assert profile_signal_child_is_unresolved(v) is True

    @pytest.mark.parametrize("v", ["Lucie", "Jack", "Lucie,Jack"])
    def test_named_values(self, v):
        assert profile_signal_child_is_unresolved(v) is False

    def test_gate_set_matches_the_persist_loops(self):
        assert PROFILE_SIGNAL_UNRESOLVED_CHILD == frozenset(
            {'', 'family', 'unknown', 'both'})


# ===================== the resolver (pure, no DB, no env) ==================

class TestResolverSingleMatch:
    def test_school_name_in_sender_resolves(self):
        kid, source, detail = resolve_profile_signal_kid(
            ECFS_SENDER, [{"name": "Lucie", "school": ECFS}])
        assert kid == "Lucie"
        assert source == "sender_school_name"
        assert ECFS in detail

    def test_learned_school_binding_resolves_acronym_sender(self):
        kid, source, detail = resolve_profile_signal_kid(
            ECFS_ACRONYM_SENDER, [{"name": "Lucie", "school": ECFS}],
            learned_school=ECFS)
        assert kid == "Lucie"
        assert source == "learned_school_binding"
        assert "ecfs.org" in detail

    def test_corrected_binding_resolves_and_wins(self):
        # Binding says Jack even though the sender names Lucie's school:
        # the parent's own correction is the strongest signal we have.
        kid, source, detail = resolve_profile_signal_kid(
            ECFS_SENDER,
            [{"name": "Lucie", "school": ECFS}, {"name": "Jack", "school": "PS 87"}],
            corrected_bindings={"ecfs.org": {"Jack"}})
        assert kid == "Jack"
        assert source == "sender_binding"
        assert "ecfs.org" in detail

    def test_returned_kid_is_the_registered_spelling(self):
        kid, source, _ = resolve_profile_signal_kid(
            ECFS_SENDER, [{"name": "Lucie", "school": ECFS}],
            corrected_bindings={"ecfs.org": {"lucie"}})
        assert kid == "Lucie"
        assert source == "sender_binding"


class TestResolverAbstains:
    def test_two_kids_same_school_abstains(self):
        kid, source, reason = resolve_profile_signal_kid(
            ECFS_SENDER,
            [{"name": "Lucie", "school": ECFS}, {"name": "Bodie", "school": ECFS}],
            learned_school=ECFS)
        assert kid is None and source is None
        assert reason == "multi_kid_school"

    def test_two_kids_bound_to_one_domain_abstains(self):
        kid, source, reason = resolve_profile_signal_kid(
            ECFS_SENDER,
            [{"name": "Lucie", "school": ECFS}, {"name": "Jack", "school": "PS 87"}],
            corrected_bindings={"ecfs.org": {"Lucie", "Jack"}})
        assert kid is None and reason == "multi_kid_binding"

    def test_unrelated_sender_abstains(self):
        kid, source, reason = resolve_profile_signal_kid(
            "Brownstone School <news@brownstoneschool.org>",
            [{"name": "Lucie", "school": ECFS}])
        assert kid is None and reason == "no_match"

    def test_single_kid_household_alone_is_not_enough(self):
        # The no-fabrication rule explicitly bans inferring the only kid.
        # A random sender with no school/binding link resolves to nobody.
        kid, source, reason = resolve_profile_signal_kid(
            "Some Newsletter <hello@randomthing.com>",
            [{"name": "Lucie", "school": ECFS}])
        assert kid is None and reason == "no_match"

    def test_no_sender_abstains(self):
        assert resolve_profile_signal_kid(
            "", [{"name": "Lucie", "school": ECFS}])[2] == "no_sender"

    def test_no_registered_kids_abstains(self):
        assert resolve_profile_signal_kid(ECFS_SENDER, [])[2] == "no_registered_kids"

    def test_binding_naming_an_unregistered_kid_abstains(self):
        kid, _, reason = resolve_profile_signal_kid(
            "Random <x@random.com>", [{"name": "Lucie", "school": ECFS}],
            corrected_bindings={"random.com": {"Cousin Sam"}})
        assert kid is None and reason == "no_match"


class TestResolverWithDb:
    def test_learned_school_binding_read_from_db(self, db):
        uid = _user(db, [("Lucie", ECFS)])
        db.upsert_learned_sender(uid, "ecfs.org", f"school:{ECFS}")
        kid, source, _ = resolve_profile_signal_kid_with_db(
            db, uid, ECFS_ACRONYM_SENDER, db.get_user_children(uid))
        assert (kid, source) == ("Lucie", "learned_school_binding")

    def test_corrected_binding_read_from_db(self, db):
        uid = _user(db, [("Lucie", ECFS), ("Jack", "PS 87")])
        _correction_binding(db, uid, "hisawyer.com", "Jack")
        kid, source, _ = resolve_profile_signal_kid_with_db(
            db, uid, "Sawyer <no-reply@hisawyer.com>", db.get_user_children(uid))
        assert (kid, source) == ("Jack", "sender_binding")

    def test_auto_binding_is_not_trusted(self, db):
        # source='auto' rows are themselves inferences, so they cannot
        # authorize a memory write (same rule as get_user_corrected_bindings).
        uid = _user(db, [("Lucie", ECFS), ("Jack", "PS 87")])
        db.auto_bind_sender_from_signals(uid, "hisawyer.com", "Jack", 9)
        kid, _, reason = resolve_profile_signal_kid_with_db(
            db, uid, "Sawyer <no-reply@hisawyer.com>", db.get_user_children(uid))
        assert kid is None and reason == "no_match"

    def test_fail_open_on_broken_db(self):
        broken = MagicMock()
        broken.get_user_corrected_bindings.side_effect = RuntimeError("boom")
        broken.get_learned_sender.side_effect = RuntimeError("boom")
        kid, source, _ = resolve_profile_signal_kid_with_db(
            broken, "u1", ECFS_SENDER, [{"name": "Lucie", "school": ECFS}])
        # Both stores failed; falls through to the sender-name rule, never raises.
        assert (kid, source) == ("Lucie", "sender_school_name")

    def test_no_db_abstains(self):
        assert resolve_profile_signal_kid_with_db(
            None, "u1", ECFS_SENDER, [{"name": "Lucie", "school": ECFS}]
        ) == (None, None, "no_db")


# ================= the parser merge (the layer that dropped it) ============

def _resp(payload):
    r = MagicMock()
    r.content = [types.SimpleNamespace(text=json.dumps(payload))]
    return r


def _parser(db, uid, children, monkeypatch, signals):
    """ClaudeParser whose batch pass returns exactly `signals`."""
    from claude_parser import ClaudeParser
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    p = ClaudeParser(user_name="Alix", known_children=children,
                     user_id=uid, db=db)
    monkeypatch.setattr(p, "_parse_batch", lambda batch: {
        "events": [], "action_items": [], "schedule_changes": [],
        "items_to_bring": [], "entities": [], "class_life": [],
        "media_links": [], "notable_announcements": [],
        "kid_profile_signals": [dict(s) for s in signals],
    })
    return p


SHUGAR_EMAIL = {
    "id": "g-shugar-1",
    "threadId": "t-shugar",
    "sender": ECFS_ACRONYM_SENDER,
    "subject": "Welcome back! Classroom assignments for the new year",
    "body": ("We are so glad to welcome your family back. Your child's "
             "teacher this year is Sarah Shugar, and the classroom is 1S."),
    "date": "Mon, 1 Sep 2025 08:00:00 -0400",
}

SHUGAR_SIGNAL = {"child": "Unknown", "teacher": "Sarah Shugar",
                 "classroom": "1S", "grade": "1st", "source_email_num": 1}


class TestParserMergeGate:
    def test_flag_off_drops_the_signal_exactly_as_before(self, db, monkeypatch):
        uid = _user(db, [("Jack", ECFS)])
        db.upsert_learned_sender(uid, "ecfs.org", f"school:{ECFS}")
        p = _parser(db, uid, db.get_user_children(uid), monkeypatch,
                    [SHUGAR_SIGNAL])
        out = p.parse_emails([dict(SHUGAR_EMAIL)])
        assert out["kid_profile_signals"] == []

    def test_flag_on_resolves_and_keeps_provenance(self, db, monkeypatch, flag_on):
        uid = _user(db, [("Jack", ECFS)])
        db.upsert_learned_sender(uid, "ecfs.org", f"school:{ECFS}")
        p = _parser(db, uid, db.get_user_children(uid), monkeypatch,
                    [SHUGAR_SIGNAL])
        sigs = p.parse_emails([dict(SHUGAR_EMAIL)])["kid_profile_signals"]
        assert len(sigs) == 1
        assert sigs[0]["child"] == "Jack"
        assert sigs[0]["teacher"] == "Sarah Shugar"
        assert sigs[0]["kid_resolution_source"] == "learned_school_binding"
        assert "ecfs.org" in sigs[0]["kid_resolution_detail"]

    def test_flag_on_two_kids_same_school_still_drops(self, db, monkeypatch,
                                                     flag_on):
        # The founder's REAL household shape: Jack AND Lucie both at ECFS.
        # The actual Shugar email abstains here by design (multi_kid_school).
        uid = _user(db, [("Jack", ECFS), ("Lucie", ECFS)])
        db.upsert_learned_sender(uid, "ecfs.org", f"school:{ECFS}")
        p = _parser(db, uid, db.get_user_children(uid), monkeypatch,
                    [SHUGAR_SIGNAL])
        assert p.parse_emails([dict(SHUGAR_EMAIL)])["kid_profile_signals"] == []

    def test_flag_on_no_match_still_drops(self, db, monkeypatch, flag_on):
        uid = _user(db, [("Lucie", ECFS)])
        email = dict(SHUGAR_EMAIL, sender="Newsletter <hi@somewhereelse.com>")
        p = _parser(db, uid, db.get_user_children(uid), monkeypatch,
                    [SHUGAR_SIGNAL])
        assert p.parse_emails([email])["kid_profile_signals"] == []

    def test_named_kid_path_unchanged(self, db, monkeypatch, flag_on):
        uid = _user(db, [("Lucie", ECFS), ("Bodie", ECFS)])
        p = _parser(db, uid, db.get_user_children(uid), monkeypatch,
                    [dict(SHUGAR_SIGNAL, child="Bodie")])
        sigs = p.parse_emails([dict(SHUGAR_EMAIL)])["kid_profile_signals"]
        assert len(sigs) == 1
        assert sigs[0]["child"] == "Bodie"
        assert sigs[0]["kid_resolution_source"] == "kid_named"

    def test_resolution_error_is_non_fatal(self, db, monkeypatch, flag_on):
        uid = _user(db, [("Lucie", ECFS)])
        p = _parser(db, uid, db.get_user_children(uid), monkeypatch,
                    [SHUGAR_SIGNAL])
        monkeypatch.setattr(
            "attribution_rules.resolve_profile_signal_kid_with_db",
            MagicMock(side_effect=RuntimeError("boom")))
        # Drops the signal (today's behavior) instead of raising.
        assert p.parse_emails([dict(SHUGAR_EMAIL)])["kid_profile_signals"] == []


# ========================= the DB write (provenance) =======================

class TestProfileProvenanceWrite:
    def test_insert_records_provenance(self, db):
        uid = _user(db, [("Jack", ECFS)])
        db.update_kid_profile(uid, "Jack", teacher="Sarah Shugar",
                              resolution_source="learned_school_binding",
                              resolution_detail="domain=ecfs.org")
        prof = db.get_kid_profile(uid, "Jack")
        assert prof["current_teacher"] == "Sarah Shugar"
        assert prof["last_resolution_source"] == "learned_school_binding"
        assert prof["last_resolution_detail"] == "domain=ecfs.org"

    def test_update_records_latest_provenance(self, db):
        uid = _user(db, [("Jack", ECFS)])
        db.update_kid_profile(uid, "Jack", teacher="Old Teacher",
                              resolution_source="kid_named")
        db.update_kid_profile(uid, "Jack", teacher="Sarah Shugar",
                              resolution_source="sender_binding",
                              resolution_detail="domain=ecfs.org")
        prof = db.get_kid_profile(uid, "Jack")
        assert prof["current_teacher"] == "Sarah Shugar"
        assert prof["last_resolution_source"] == "sender_binding"

    def test_omitted_provenance_is_backward_compatible(self, db):
        uid = _user(db, [("Jack", ECFS)])
        db.update_kid_profile(uid, "Jack", teacher="Sarah Shugar")
        prof = db.get_kid_profile(uid, "Jack")
        assert prof["current_teacher"] == "Sarah Shugar"
        assert prof["last_resolution_source"] is None


# ============ DISPLAY is untouched: no fabricated kid on the screen ========

class TestDisplayUnchanged:
    """PIN. The founder's standing decision ('blank beats a wrong claim')
    is a RENDER rule. Resolving a kid for the memory write must not leak a
    kid name onto an item's pill."""

    @pytest.fixture
    def sender(self, db):
        from digest_sender import DigestSender
        uid = _user(db, [("Lucie", ECFS)])
        return DigestSender(gmail_client=MagicMock(),
                            base_url="http://localhost:5000",
                            database=db, user_id=uid)

    @pytest.fixture
    def pillless_on(self, monkeypatch):
        # The blank-attribution rule's full prereq chain (CHANGE 1 -> 2 -> 2b).
        monkeypatch.setenv("PROGRAM_PREFIX_ENABLED", "1")
        monkeypatch.setenv("BLANK_ATTRIBUTION_ENABLED", "1")
        monkeypatch.setenv("UNKNOWN_PILLLESS_ENFORCED", "1")

    def test_unknown_item_from_school_sender_renders_pill_less(
            self, sender, pillless_on, flag_on):
        item = {"child": "Unknown", "source_sender": ECFS_SENDER}
        pill, _title = sender._v2_resolve_pill(item, "picture day forms due")
        assert pill is None

    def test_resolution_flag_does_not_change_the_pill(self, sender,
                                                      pillless_on, flag_on):
        item = {"child": "Unknown", "source_sender": ECFS_SENDER}
        with_flag = sender._v2_resolve_pill(dict(item), "picture day forms due")
        import os
        os.environ.pop("PROFILE_SIGNAL_KID_RESOLUTION_ENABLED", None)
        without_flag = sender._v2_resolve_pill(dict(item),
                                               "picture day forms due")
        assert with_flag == without_flag

    def test_parser_resolution_never_touches_event_items(self, db, monkeypatch,
                                                         flag_on):
        """The resolver runs on kid_profile_signals only — an Unknown EVENT
        from the same school sender stays Unknown."""
        from claude_parser import ClaudeParser
        uid = _user(db, [("Jack", ECFS)])
        db.upsert_learned_sender(uid, "ecfs.org", f"school:{ECFS}")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
        p = ClaudeParser(user_name="Alix",
                         known_children=db.get_user_children(uid),
                         user_id=uid, db=db)
        merged = {
            "events": [], "action_items": [], "schedule_changes": [],
            "items_to_bring": [], "entities": [], "class_life": [],
            "media_links": [], "notable_announcements": [],
            "kid_profile_signals": [dict(SHUGAR_SIGNAL)],
        }
        monkeypatch.setattr(p, "_parse_batch", lambda batch: {
            k: [dict(i) for i in v] for k, v in merged.items()})
        out = p.parse_emails([dict(SHUGAR_EMAIL)])
        assert out["events"] == []
        assert out["kid_profile_signals"][0]["child"] == "Jack"


# =============== both persist loops forward the provenance ================

class TestBothPersistLoops:
    """M1/M2 guard: the fix must not be one layer off. Both
    kid_profile_signals persist loops in main.py (live digest + initial scan)
    have to forward the provenance to db.update_kid_profile."""

    def test_main_forwards_provenance_in_both_loops(self):
        import main as _main
        src = open(_main.__file__.replace('.pyc', '.py')).read()
        assert src.count(
            "resolution_source=(sig.get('kid_resolution_source') or None)") == 2
        assert src.count(
            "resolution_detail=(sig.get('kid_resolution_detail') or None)") == 2


# ================== ACCEPTANCE ARTIFACT: the Shugar case ==================

class TestShugarAcceptanceArtifact:
    """End-to-end reproduction of the measured failure: parse the real-shaped
    welcome-back email, run the SAME persist call main.py makes, and read the
    profile row back.

    NOTE (2026-07-30 fact correction): Shugar teaches JACK, and this fixture
    is a SINGLE-kid-at-ECFS household — the mechanism proof. The founder's
    real household has both kids at ECFS, where this resolver abstains by
    design (see test_flag_on_two_kids_same_school_still_drops)."""

    def _run_pipeline(self, db, uid, monkeypatch):
        p = _parser(db, uid, db.get_user_children(uid), monkeypatch,
                    [SHUGAR_SIGNAL])
        parsed = p.parse_emails([dict(SHUGAR_EMAIL)])
        written = []
        # Byte-for-byte the persist loop's gate + call (main.py:4007 / :4596).
        for sig in parsed.get('kid_profile_signals', []) or []:
            kid = (sig.get('child') or '').strip()
            if not kid or kid.lower() in ('family', 'unknown', 'both', ''):
                continue
            activities = sig.get('activities') or []
            pid = db.update_kid_profile(
                user_id=uid, child_name=kid, school=sig.get('school'),
                teacher=sig.get('teacher'), grade=sig.get('grade'),
                classroom=sig.get('classroom'),
                activities=activities if activities else None,
                source_email_id=(sig.get('gmail_id') or None),
                resolution_source=(sig.get('kid_resolution_source') or None),
                resolution_detail=(sig.get('kid_resolution_detail') or None),
            )
            if pid:
                written.append(kid)
        return parsed, written

    def test_before_the_flag_nothing_is_remembered(self, db, monkeypatch):
        uid = _user(db, [("Jack", ECFS)])
        db.upsert_learned_sender(uid, "ecfs.org", f"school:{ECFS}")
        parsed, written = self._run_pipeline(db, uid, monkeypatch)
        assert parsed["kid_profile_signals"] == []
        assert written == []
        assert db.get_kid_profile(uid, "Jack") is None

    def test_after_the_flag_the_teacher_is_remembered_with_provenance(
            self, db, monkeypatch, flag_on, capsys):
        uid = _user(db, [("Jack", ECFS)])
        db.upsert_learned_sender(uid, "ecfs.org", f"school:{ECFS}")
        parsed, written = self._run_pipeline(db, uid, monkeypatch)
        assert written == ["Jack"]
        prof = db.get_kid_profile(uid, "Jack")
        assert prof["current_teacher"] == "Sarah Shugar"
        assert prof["current_classroom"] == "1S"
        assert prof["last_resolution_source"] == "learned_school_binding"
        assert "ecfs.org" in prof["last_resolution_detail"]
        assert prof["last_source_email_id"] == "g-shugar-1"
        # The artifact the report quotes.
        print("\n[artifact] kid_profiles row after the Shugar email: "
              f"child={prof['child_name']!r} "
              f"teacher={prof['current_teacher']!r} "
              f"classroom={prof['current_classroom']!r} "
              f"resolution={prof['last_resolution_source']!r} "
              f"detail={prof['last_resolution_detail']!r}")

    def test_audit_harness_scores_would_write_true(self, db, monkeypatch,
                                                   flag_on):
        """The measurement mirrors the code (M6/M7 lesson): the same signal
        that scored teacher_signal_would_write=False now scores True, via the
        SAME resolver the parser uses."""
        from september_class_audit import score_email_class
        uid = _user(db, [("Jack", ECFS)])
        db.upsert_learned_sender(uid, "ecfs.org", f"school:{ECFS}")
        children = db.get_user_children(uid)
        signal = dict(SHUGAR_SIGNAL, gmail_id="g-shugar-1",
                      source_sender=ECFS_ACRONYM_SENDER)
        extracted = {"events": [], "action_items": [], "schedule_changes": [],
                     "items_to_bring": [], "kid_profile_signals": [signal]}
        demands = {"teacher_names": ["Sarah Shugar"], "kid_named_in_body": False}

        def resolve(sig):
            return resolve_profile_signal_kid_with_db(
                db, uid, sig.get("source_sender") or "", children)[0]

        before = score_email_class("welcome_back", demands, extracted, True)
        after = score_email_class("welcome_back", demands, extracted, True,
                                  resolve_kid=resolve)
        assert before["detail"]["teacher_signal_extracted"] is True
        assert before["detail"]["teacher_signal_would_write"] is False
        assert before["verdict"] == "EXTRACTED_PARTIAL"
        assert after["detail"]["teacher_signal_would_write"] is True
        assert after["detail"]["teacher_signal_kid_resolved"] is True
        assert after["verdict"] == "EXTRACTED_FULL"
