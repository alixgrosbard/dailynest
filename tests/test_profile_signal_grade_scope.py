"""Grade-scoped sibling resolution — step 4 of the profile-signal kid
resolver (attribution_rules, flag PROFILE_SIGNAL_GRADE_SCOPE_ENABLED,
default OFF, only reachable when PROFILE_SIGNAL_KID_RESOLUTION_ENABLED is
also on).

THE CLASS: siblings at the SAME school (the founder household — Jack grade 1
and Lucie Pre-K, both ECFS) make every sender-based store abstain BY DESIGN,
so a kid-specific email's profile signal lands Unknown and is dropped. The
tie-breaker is in the email itself: "Dear 1S Families ... first grade" is
Jack's; the Pre-K phase-in is Lucie's.

Founder attribution law pinned throughout: blank beats a guessed label. The
resolver ABSTAINS on any ambiguity — no grade token, several distinct grade
tokens, gap-1 sibling grades (the staleness guard: with stored grades that
close, an off-by-one-year data error could flip the answer), unknown or
not-enrolled candidate grades, rising-grade language, a token matching no
candidate. Fill-only: a unique steps-1-3 resolution (incl. a user-corrected
binding) is NEVER overridden, and a user-corrected MULTI-kid binding is
never grade-scoped.
"""
import json
import os
import shutil
import sys
import tempfile
import types
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import attribution_rules as ar
from attribution_rules import (
    resolve_profile_signal_kid,
    resolve_profile_signal_kid_with_db,
)
from database import Database

ECFS = "Ethical Culture Fieldston School"
ECFS_SENDER = "Ethical Culture Fieldston School <lowerschool@ecfs.org>"
ECFS_ACRONYM_SENDER = "ECFS <communications@ecfs.org>"

RESOLUTION_FLAG = "PROFILE_SIGNAL_KID_RESOLUTION_ENABLED"
GRADE_FLAG = "PROFILE_SIGNAL_GRADE_SCOPE_ENABLED"

# The founder shape: same school, grades 2 apart (1 and pre-K/-1).
KIDS = [
    {"name": "Jack", "school": ECFS, "grade": 1},
    {"name": "Lucie", "school": ECFS, "grade": -1},
]

SHUGAR_TEXT = ("Welcome back! Classroom assignments for the new year\n"
               "Dear 1S Families, we are so glad to welcome your family "
               "back. Your child's first grade teacher this year is "
               "Sarah Shugar.")

PREK_TEXT = ("Pre-K Group A Transition 2026 Schedule\n"
             "Dear Pre-Kindergarten Families, attached is the transition "
             "schedule for your Pre-Kindergarten student. Your child is "
             "in GROUP A.")


@pytest.fixture(autouse=True)
def _flags_off(monkeypatch):
    monkeypatch.delenv(RESOLUTION_FLAG, raising=False)
    monkeypatch.delenv(GRADE_FLAG, raising=False)


@pytest.fixture
def grade_on(monkeypatch):
    monkeypatch.setenv(GRADE_FLAG, "1")


def _resolve(email_text=None, signal=None, children=None, **kw):
    return resolve_profile_signal_kid(
        ECFS_ACRONYM_SENDER, children or KIDS, learned_school=ECFS,
        email_text=email_text, signal=signal, **kw)


# ============================ the flag reader ==============================

def test_flag_reads_env_at_call_time(monkeypatch):
    monkeypatch.delenv(GRADE_FLAG, raising=False)
    assert ar.profile_signal_grade_scope_enabled() is False
    monkeypatch.setenv(GRADE_FLAG, "garbage")
    assert ar.profile_signal_grade_scope_enabled() is False
    monkeypatch.setenv(GRADE_FLAG, "on")
    assert ar.profile_signal_grade_scope_enabled() is True


def test_grade_scope_is_a_registered_provenance_source():
    assert "grade_scope" in ar.PROFILE_RESOLUTION_SOURCES


# ================== flag OFF = byte-identical abstain ======================

def test_flag_off_sibling_tie_still_abstains_with_a_perfect_token():
    kid, source, reason = _resolve(email_text=SHUGAR_TEXT,
                                   signal={"grade": "1st", "classroom": "1S"})
    assert (kid, source, reason) == (None, None, "multi_kid_school")


# ======================= the two founder anchors ===========================

def test_shugar_first_grade_resolves_jack(grade_on):
    kid, source, detail = _resolve(email_text=SHUGAR_TEXT)
    assert (kid, source) == ("Jack", "grade_scope")
    assert "grade_rank=1" in detail


def test_prek_phase_in_resolves_lucie(grade_on):
    kid, source, detail = _resolve(email_text=PREK_TEXT)
    assert (kid, source) == ("Lucie", "grade_scope")
    assert "grade_rank=-1" in detail


def test_signal_fields_alone_resolve_without_email_text(grade_on):
    # The model's own extracted grade/classroom carry the token even when
    # the body's mention isn't shaped for the text detectors.
    kid, source, _ = _resolve(signal={"grade": "1st", "classroom": "1S"})
    assert (kid, source) == ("Jack", "grade_scope")
    kid, source, _ = _resolve(signal={"grade": "Pre-K"})
    assert (kid, source) == ("Lucie", "grade_scope")


def test_classroom_code_in_greeting_resolves(grade_on):
    kid, source, _ = _resolve(email_text="Dear 1S Families, a quick note.")
    assert (kid, source) == ("Jack", "grade_scope")


def test_registry_grades_as_labels_also_work(grade_on):
    kids = [{"name": "Jack", "school": ECFS, "grade": "1st grade"},
            {"name": "Lucie", "school": ECFS, "grade": "Pre-K"}]
    kid, source, _ = _resolve(email_text=SHUGAR_TEXT, children=kids)
    assert (kid, source) == ("Jack", "grade_scope")


# =================== the staleness guard, both halves ======================

def test_year_stale_grades_still_resolve_the_right_kid(grade_on):
    # Stored grades one year behind reality (Jack truly 2nd, Lucie truly K):
    # the +1 reading catches both without ever flipping to the sibling.
    kid, _, _ = _resolve(email_text="A note for our second grade families.")
    assert kid == "Jack"
    kid, _, _ = _resolve(email_text="Kindergarten pickup is at the gate.")
    assert kid == "Lucie"


def test_gap_one_grades_always_abstain(grade_on):
    # K + 1st: an off-by-one-year error could flip the answer, so grade
    # scope structurally never fires (no token matches uniquely under BOTH
    # the stored and stored+1 readings).
    kids = [{"name": "Ava", "school": ECFS, "grade": 0},
            {"name": "Ben", "school": ECFS, "grade": 1}]
    for text in ("A note for our first grade families.",
                 "Kindergarten pickup is at the gate.",
                 "A note for our second grade families."):
        kid, _, reason = _resolve(email_text=text, children=kids)
        assert kid is None and reason == "multi_kid_school", text


def test_twins_same_grade_abstain(grade_on):
    kids = [{"name": "Ava", "school": ECFS, "grade": 1},
            {"name": "Ben", "school": ECFS, "grade": 1}]
    assert _resolve(email_text=SHUGAR_TEXT, children=kids)[0] is None


def test_unknown_or_not_enrolled_candidate_grade_abstains(grade_on):
    no_grade = [{"name": "Jack", "school": ECFS, "grade": 1},
                {"name": "Lucie", "school": ECFS}]
    assert _resolve(email_text=SHUGAR_TEXT, children=no_grade)[0] is None
    not_enrolled = [{"name": "Jack", "school": ECFS, "grade": 1},
                    {"name": "Spencer", "school": ECFS, "grade": -3}]
    assert _resolve(email_text=SHUGAR_TEXT, children=not_enrolled)[0] is None


# ========================= token-side abstains =============================

def test_no_grade_token_abstains(grade_on):
    kid, _, reason = _resolve(email_text="Picture day is on Friday.")
    assert kid is None and reason == "multi_kid_school"


def test_multiple_distinct_grades_abstain(grade_on):
    # The whole-school newsletter shape: names BOTH siblings' grades.
    kid, _, _ = _resolve(email_text="Pre-K pickup is at noon; first grade "
                                    "dismissal stays at 3pm.")
    assert kid is None


def test_signal_contradicting_body_abstains(grade_on):
    kid, _, _ = _resolve(email_text=PREK_TEXT, signal={"grade": "1st"})
    assert kid is None


def test_token_matching_neither_kid_abstains(grade_on):
    kid, _, _ = _resolve(email_text="A note for our fifth grade families.")
    assert kid is None


def test_rising_grade_language_abstains(grade_on):
    # Spring mail about NEXT year's grade: "rising first graders" is the
    # current pre-K/K kid, not the current first grader — never resolve.
    for text in ("An update for our rising first graders and families.",
                 "Families entering first grade should attend.",
                 "First grade placements will be shared for next year."):
        kid, _, _ = _resolve(email_text=text)
        assert kid is None, text


def test_k_initial_and_5k_and_3d_are_not_grade_tokens(grade_on):
    for text in ("Signed, K. Rowling",
                 "Join the PTA 5K Fun Run on Saturday!",
                 "The 3D printing club meets Tuesday.",
                 "The 4H club fair is next Saturday."):
        kid, _, _ = _resolve(email_text=text)
        assert kid is None, text


def test_classroom_code_needs_its_context_word(grade_on):
    # A bare "1S" in prose is too risky — only "1S Families / class / room".
    assert _resolve(email_text="Order form 1S must be returned.")[0] is None


# ============ range/span rejection (principal review, 2026-07-30) ==========
# School-footer boilerplate emits a LONE token because only one end of a
# range is a detectable grade — and the masthead is on EVERY email, so a
# sibling tie would scope to the youngest off boilerplate alone. A grade
# token joined to another grade/number by a range connector describes the
# SCHOOL or a band, never one child.

def test_school_footer_prek_through_12_abstains(grade_on):
    kid, _, _ = _resolve(email_text="Ethical Culture Fieldston School is a "
                                    "Pre-K through 12 school.")
    assert kid is None


def test_school_footer_prek_dash_8_abstains(grade_on):
    kid, _, _ = _resolve(email_text="ECFS, a PreK-8 independent school.")
    assert kid is None


def test_school_footer_prek_endash_12_abstains(grade_on):
    kid, _, _ = _resolve(email_text="A Pre-K–12 school in the Bronx.")
    assert kid is None


def test_grade_band_3_to_5_abstains_even_when_it_would_match(grade_on):
    # Kids where rank 3 WOULD uniquely match — the band must still abstain.
    kids = [{"name": "Maya", "school": ECFS, "grade": 3},
            {"name": "Lucie", "school": ECFS, "grade": -1}]
    kid, _, _ = _resolve(email_text="Grade 3-5 families please note the "
                                    "gym schedule.", children=kids)
    assert kid is None
    kid, _, _ = _resolve(email_text="A reminder for grades 2 to 5.",
                         children=kids)
    assert kid is None


def test_spelled_range_through_abstains(grade_on):
    kid, _, _ = _resolve(email_text="Aftercare serves kindergarten through "
                                    "5th grade.")
    assert kid is None


def test_range_rejection_spares_a_real_token_in_the_same_email(grade_on):
    # The rejection must nuke ONLY the ranged token: the masthead's span is
    # ignored while the genuine "first grade" greeting still resolves.
    kid, source, _ = _resolve(
        email_text="Dear first grade families, picture day is Friday.\n\n"
                   "Ethical Culture Fieldston School, a PreK-8 "
                   "independent school.")
    assert (kid, source) == ("Jack", "grade_scope")


def test_range_shaped_signal_grade_field_abstains(grade_on):
    # The model can leak the masthead into the signal's own grade field;
    # "PreK-8" must not parse as pre-k.
    assert _resolve(signal={"grade": "PreK-8"})[0] is None
    assert _resolve(signal={"grade": "Pre-K through 12"})[0] is None
    # ...while a clean signal grade still resolves.
    assert _resolve(signal={"grade": "Pre-K"})[0] == "Lucie"


# =================== never overrides, never widens scope ===================

def test_unique_user_binding_wins_even_when_token_disagrees(grade_on):
    # Fill-only: the user's correction resolved it, grade scope never runs.
    kid, source, _ = resolve_profile_signal_kid(
        ECFS_SENDER, KIDS, corrected_bindings={"ecfs.org": {"Lucie"}},
        email_text=SHUGAR_TEXT)
    assert (kid, source) == ("Lucie", "sender_binding")


def test_multi_kid_user_binding_is_never_grade_scoped(grade_on):
    # A user bound this sender to BOTH kids — that abstain is itself a user
    # statement; grade scope must not second-guess it.
    kid, _, reason = resolve_profile_signal_kid(
        ECFS_SENDER, KIDS,
        corrected_bindings={"ecfs.org": {"Jack", "Lucie"}},
        email_text=SHUGAR_TEXT, signal={"grade": "1st"})
    assert kid is None and reason == "multi_kid_binding"


def test_no_match_sender_is_not_grade_scoped(grade_on):
    # Grade scope only breaks a SCHOOL-store tie; a sender no store links to
    # any kid stays unresolved no matter what grade the text names.
    kid, _, reason = resolve_profile_signal_kid(
        "Newsletter <hi@randomthing.com>", KIDS, email_text=SHUGAR_TEXT)
    assert kid is None and reason == "no_match"


def test_with_db_wrapper_passes_the_new_args_through(grade_on):
    broken = MagicMock()
    broken.get_user_corrected_bindings.side_effect = RuntimeError("boom")
    broken.get_learned_sender.side_effect = RuntimeError("boom")
    # Both stores fail open; the sender NAMES the school, both kids match ->
    # multi_kid_school_name -> grade scope resolves via the passed text.
    kid, source, _ = resolve_profile_signal_kid_with_db(
        broken, "u1", ECFS_SENDER, KIDS, email_text=SHUGAR_TEXT)
    assert (kid, source) == ("Jack", "grade_scope")


# ============== production entry point (the parser merge gate) =============

@pytest.fixture
def db():
    d = tempfile.mkdtemp()
    database = Database(db_path=d + "/grade_scope.db")
    yield database
    shutil.rmtree(d, ignore_errors=True)


def _user(db, kids):
    uid = db.create_user("gsx@example.com", "g-gsx", "Grade Parent")
    for name, school, grade in kids:
        db.add_child(uid, name, school=school, grade=grade)
    return uid


def _parser(db, uid, children, monkeypatch, signals):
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
    "body": ("Dear 1S Families, we are so glad to welcome your family "
             "back. Your child's first grade teacher this year is "
             "Sarah Shugar."),
    "date": "Mon, 1 Sep 2025 08:00:00 -0400",
}

SHUGAR_SIGNAL = {"child": "Unknown", "teacher": "Sarah Shugar",
                 "classroom": "1S", "grade": "1st", "source_email_num": 1}


def _founder_household(db):
    uid = _user(db, [("Jack", ECFS, 1), ("Lucie", ECFS, -1)])
    db.upsert_learned_sender(uid, "ecfs.org", f"school:{ECFS}")
    return uid


def test_entry_point_grade_scope_off_drops_exactly_as_today(db, monkeypatch):
    # Resolution ON, grade scope OFF: the sibling tie still drops the
    # signal — byte-identical to before this change existed.
    monkeypatch.setenv(RESOLUTION_FLAG, "1")
    uid = _founder_household(db)
    p = _parser(db, uid, db.get_user_children(uid), monkeypatch,
                [SHUGAR_SIGNAL])
    assert p.parse_emails([dict(SHUGAR_EMAIL)])["kid_profile_signals"] == []


def test_entry_point_both_flags_resolve_jack_with_provenance(db, monkeypatch):
    monkeypatch.setenv(RESOLUTION_FLAG, "1")
    monkeypatch.setenv(GRADE_FLAG, "1")
    uid = _founder_household(db)
    p = _parser(db, uid, db.get_user_children(uid), monkeypatch,
                [SHUGAR_SIGNAL])
    sigs = p.parse_emails([dict(SHUGAR_EMAIL)])["kid_profile_signals"]
    assert len(sigs) == 1
    assert sigs[0]["child"] == "Jack"
    assert sigs[0]["teacher"] == "Sarah Shugar"
    assert sigs[0]["kid_resolution_source"] == "grade_scope"
    assert "grade_rank=1" in sigs[0]["kid_resolution_detail"]


def test_entry_point_prek_email_resolves_lucie(db, monkeypatch):
    monkeypatch.setenv(RESOLUTION_FLAG, "1")
    monkeypatch.setenv(GRADE_FLAG, "1")
    uid = _founder_household(db)
    email = {
        "id": "g-prek-1", "threadId": "t-prek",
        "sender": ECFS_ACRONYM_SENDER,
        "subject": "Pre-K Group A Transition 2026 Schedule",
        "body": ("Dear Pre-Kindergarten Families, attached is the "
                 "transition schedule for your Pre-Kindergarten student. "
                 "Your child is in GROUP A."),
        "date": "Thu, 16 Jul 2026 10:00:00 -0400",
    }
    signal = {"child": "Unknown", "grade": "Pre-K", "source_email_num": 1}
    p = _parser(db, uid, db.get_user_children(uid), monkeypatch, [signal])
    sigs = p.parse_emails([email])["kid_profile_signals"]
    assert len(sigs) == 1
    assert sigs[0]["child"] == "Lucie"
    assert sigs[0]["kid_resolution_source"] == "grade_scope"


def test_entry_point_no_registered_grades_still_drops(db, monkeypatch):
    # Same household WITHOUT grades: the guard can't verify uniqueness, so
    # both flags on still abstain (blank beats a guessed label).
    monkeypatch.setenv(RESOLUTION_FLAG, "1")
    monkeypatch.setenv(GRADE_FLAG, "1")
    uid = _user(db, [("Jack", ECFS, None), ("Lucie", ECFS, None)])
    db.upsert_learned_sender(uid, "ecfs.org", f"school:{ECFS}")
    p = _parser(db, uid, db.get_user_children(uid), monkeypatch,
                [SHUGAR_SIGNAL])
    assert p.parse_emails([dict(SHUGAR_EMAIL)])["kid_profile_signals"] == []
