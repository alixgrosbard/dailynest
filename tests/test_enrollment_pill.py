"""ENROLLMENT_PILL — name the kid when stored enrollment says who.

Every fixture below is a REAL row from a digest DELIVERED 2026-07-29 07:00 ET
(pulled from digest_history stored HTML via /admin/last-digest-html). The
observed label is in each test name/comment. The household enrollment values are
fixture PREMISES — this worktree has no prod DB — chosen to state the condition
the founder named: "the household has exactly one kid enrolled in that program".

The defect: a row naming a PROGRAM / VENUE / DIVISION / GRADE rendered 'Family'
or with NO pill. The same program even got DIFFERENT labels inside one digest
(Ramapo: 3 blank + 1 Family), because the outcome depended on which fallback
branch of _v2_resolve_pill the row reached.
"""
import shutil
import tempfile
from unittest.mock import MagicMock

import pytest

from database import Database
from digest_sender import DigestSender


# --------------------------------------------------------------------------
# Households (fixture premises; kid names as reported in the founder audit)
# --------------------------------------------------------------------------

def _mk(email, kids):
    """kids: list of dicts with name + enrollment fields."""
    d = tempfile.mkdtemp()
    db = Database(db_path=d + "/enroll_test.db")
    uid = db.create_user(email, "g-" + email, email.split("@")[0])
    for k in kids:
        db.add_child(
            user_id=uid, name=k["name"], school=k.get("school", ""),
            class_identifier=k.get("class_identifier", ""),
            keywords=k.get("keywords", []),
        )
        fields = {f: k[f] for f in ("camp", "activities", "current_grade",
                                    "programs", "class_identifier")
                  if f in k}
        if fields:
            kid_row = [c for c in db.get_user_children(uid)
                       if c["name"] == k["name"]][0]
            db.update_child(kid_row["id"], **fields)
    s = DigestSender(gmail_client=MagicMock(), base_url="http://localhost:5000",
                     database=db, user_id=uid)
    return s, d


@pytest.fixture
def laurajill():
    # PPAC rows + a Precision Gymnastics action. Two kids; only Nora does
    # theater at Plymouth Performing Arts Center and only Nora does gymnastics.
    s, d = _mk("laurajill.altman@example.com", [
        {"name": "Nora", "school": "Plymouth Elementary",
         "activities": ["Plymouth Performing Arts Center", "Precision Gymnastics"]},
        {"name": "Beau", "school": "Plymouth Elementary",
         "activities": ["Plymouth Youth Soccer"]},
    ])
    yield s
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def heather():
    # Spring Lake Day Camp: Charles in Junior Camp / Preschool, Luca in Senior
    # Camp. Charles entering Kindergarten.
    s, d = _mk("heather.n.soffer@example.com", [
        {"name": "Charles", "school": "Spring Lake School",
         "camp": "Spring Lake Day Camp",
         "activities": ["Junior Camp", "Preschool"],
         "current_grade": "kindergarten"},
        {"name": "Luca", "school": "Spring Lake School",
         "camp": "Spring Lake Day Camp",
         "activities": ["Senior Camp"],
         "current_grade": "3rd"},
    ])
    yield s
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def anne():
    # Both kids at Camp Ramapo -> theme days belong to BOTH.
    s, d = _mk("anne.s.bruder@example.com", [
        {"name": "Caroline", "school": "Ridgewood Day School",
         "camp": "Camp Ramapo"},
        {"name": "Teddy", "school": "Ridgewood Day School",
         "camp": "Camp Ramapo"},
    ])
    yield s
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(autouse=True)
def _clear_flags(monkeypatch):
    for f in ("PROGRAM_PREFIX_ENABLED", "BLANK_ATTRIBUTION_ENABLED",
              "UNKNOWN_PILLLESS_ENFORCED", "PILL_EVIDENCE_BAR",
              "ENROLLMENT_PILL_ENABLED"):
        monkeypatch.delenv(f, raising=False)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("ENROLLMENT_PILL_ENABLED", "1")


@pytest.fixture
def prod_like(monkeypatch):
    """The other pill flags as production appears to run them. PROGRAM_PREFIX +
    BLANK_ATTRIBUTION are ON per the flag-state memory note; UNKNOWN_PILLLESS is
    inferred from the delivered bytes themselves (rows rendered with NO pill AND
    an 'Org: ' title prefix can only come from the 2b org-forced branch)."""
    monkeypatch.setenv("PROGRAM_PREFIX_ENABLED", "1")
    monkeypatch.setenv("BLANK_ATTRIBUTION_ENABLED", "1")
    monkeypatch.setenv("UNKNOWN_PILLLESS_ENFORCED", "1")


PPAC = "Plymouth Performing Arts Center <boxoffice@plymouthpac.org>"
RAMAPO = "Ramapo Camp Office <office@ramapocamp.com>"
SPRINGLAKE = "Spring Lake Day Camp <info@springlakedaycamp.com>"
GYM = "Precision Gymnastics <team@precisiongymnastics.com>"
SCHOOL = "Spring Lake School <nurse@springlakeschool.org>"


# ======================================================================
# 1. FLAG OFF = byte-identical (the pin)
# ======================================================================

class TestFlagOffByteIdentical:
    ROWS = [
        ("Plymouth Performing Arts Center: Honk JR, Camp Performance", PPAC, ""),
        ("Wizard of Oz Young Performers Edition Performance", PPAC, "Family"),
        ("Review Precision Gymnastics fall recreational schedule and register",
         GYM, "Family"),
    ]

    @pytest.mark.parametrize("title,sender,child", ROWS)
    def test_off_matches_no_flag_baseline(self, laurajill, title, sender, child):
        item = {"child": child, "source_sender": sender}
        assert laurajill._v2_resolve_pill(dict(item), title) == (
            child or "Family", title)

    @pytest.mark.parametrize("title,sender,child", ROWS)
    def test_off_matches_prod_like_baseline(self, laurajill, prod_like,
                                            title, sender, child):
        """With PROGRAM_PREFIX+BLANK_ATTRIBUTION on and the new flag OFF, the
        resolver returns exactly what it returned before this change."""
        item = {"child": child, "source_sender": sender}
        pill, out_title = laurajill._v2_resolve_pill(dict(item), title)
        assert out_title == title
        # blank child + org already in title -> pill-less (pre-existing CHANGE 2)
        # 'Family' -> Family (pre-existing family:genuine / catch-all chain)
        assert pill in (None, "Family")
        assert pill != "Nora"

    def test_off_shadow_logs_would_name(self, laurajill, capsys):
        laurajill._v2_resolve_pill(
            {"child": "Family", "source_sender": PPAC},
            "Wizard of Oz Young Performers Edition Performance")
        out = capsys.readouterr().out
        assert "would-name 'Nora'" in out


# ======================================================================
# 2. The real defect rows, flag ON
# ======================================================================

class TestLaurajillPPAC:
    @pytest.mark.parametrize("title", [
        "Plymouth Performing Arts Center: Honk JR, Camp Performance",
        "Plymouth Performing Arts Center: Xanadu JR, Camp Performance",
    ])
    def test_blank_pplac_rows_become_the_enrolled_kid(self, laurajill, on, title):
        pill, out = laurajill._v2_resolve_pill(
            {"child": "", "source_sender": PPAC}, title)
        assert pill == "Nora"
        assert out == title

    def test_jungle_book_row_without_org_prefix(self, laurajill, on):
        # Delivered blank. The org is not in the title; the SENDER carries it.
        pill, _ = laurajill._v2_resolve_pill(
            {"child": "", "source_sender": PPAC},
            "Jungle Book Kids, Camp Performance")
        assert pill == "Nora"

    def test_wizard_of_oz_family_becomes_the_enrolled_kid(self, laurajill, on):
        pill, _ = laurajill._v2_resolve_pill(
            {"child": "Family", "source_sender": PPAC},
            "Wizard of Oz Young Performers Edition Performance")
        assert pill == "Nora"

    def test_precision_gymnastics_action_family_becomes_kid(self, laurajill, on):
        pill, _ = laurajill._v2_resolve_pill(
            {"child_name": "Family", "source_sender": GYM},
            "Review Precision Gymnastics fall recreational schedule and register")
        assert pill == "Nora"


class TestHeatherDivisions:
    def test_junior_camp_narrows_to_the_junior_camper(self, heather, on):
        # Both kids attend Spring Lake; only Charles is in Junior Camp.
        pill, _ = heather._v2_resolve_pill(
            {"child_name": "Family", "source_sender": SPRINGLAKE},
            "No stuffed animals or toys to Junior Camp")
        assert pill == "Charles"

    def test_preschool_location_narrows_to_the_preschooler(self, heather, on):
        pill, _ = heather._v2_resolve_pill(
            {"child": "", "source_sender": SPRINGLAKE},
            "Spring Lake Day Camp: Summer Camp 2026 End Date (Preschool Location)")
        assert pill == "Charles"

    def test_kindergarten_grade_row_resolves_by_grade(self, heather, on):
        # No program token at all; the GRADE in the headline maps to one kid.
        pill, _ = heather._v2_resolve_pill(
            {"child_name": "Family", "source_sender": SCHOOL},
            "Review Kindergarten 2026 transition schedule attachment "
            "and arrange pickup")
        assert pill == "Charles"

    def test_shared_camp_row_keeps_both_kids(self, heather, on):
        # Already-correct multi-kid pill must survive untouched.
        pill, _ = heather._v2_resolve_pill(
            {"child_name": "Charles,Luca", "source_sender": SPRINGLAKE},
            "Spring Lake Day Camp: Last day of camp")
        assert pill == "Charles,Luca"


class TestAnneRamapoThemeDays:
    ROWS = [
        ("Ramapo Camp Office: Superhero Day", ""),
        ("Ramapo Camp Office: Camouflage Day", ""),
        ("Ramapo Camp Office: Week 7 Theme Day: Tie-Dye Day", ""),
        ("Week 8 Theme Day: Ramapo Green Out", "Family"),
    ]

    @pytest.mark.parametrize("title,child", ROWS)
    def test_theme_days_name_both_enrolled_kids(self, anne, on, title, child):
        pill, _ = anne._v2_resolve_pill(
            {"child": child, "source_sender": RAMAPO}, title)
        assert pill == "Caroline,Teddy"

    def test_all_four_rows_get_the_SAME_label(self, anne, on):
        """Determinism: the defect was one program, four rows, three different
        labels inside one digest."""
        labels = {anne._v2_resolve_pill(
            {"child": child, "source_sender": RAMAPO}, title)[0]
            for title, child in self.ROWS}
        assert labels == {"Caroline,Teddy"}


# ======================================================================
# 3. Must NOT regress — correct labels in the same sample
# ======================================================================

class TestCorrectFamilyStaysFamily:
    def test_family_funday_stays_family(self, laurajill, on):
        pill, _ = laurajill._v2_resolve_pill(
            {"child": "Family", "source_sender": "A Parent <parent@example.com>"},
            "Family Funday at Dan & Neha's")
        assert pill == "Family"

    def test_plural_children_stays_family(self, heather, on):
        # Even though 'Central Synagogue' is a registered activity for one kid,
        # the row says "children" -> whole household.
        s = heather
        kid = [c for c in s.db.get_user_children(s.user_id)
               if c["name"] == "Charles"][0]
        s.db.update_child(kid["id"], activities=["Central Synagogue"])
        s._enrollment_ctx_cache = None
        pill, _ = s._v2_resolve_pill(
            {"child": "Family",
             "source_sender": "Central Synagogue <info@centralsynagogue.org>"},
            "Register children to participate in Central Synagogue's "
            "High Holy Days")
        assert pill == "Family"

    def test_kids_night_on_broadway_stays_family(self, laurajill, on):
        pill, _ = laurajill._v2_resolve_pill(
            {"child": "Family", "source_sender": "Broadway <news@broadway.com>"},
            "Watch for tickets to go on sale for Kids' Night on Broadway")
        assert pill == "Family"


class TestGenuinelyUnknowableStaysBlank:
    """A school-wide health notice is genuinely unknowable. children.school is
    DELIBERATELY not a match source, so the shared school sender proves nothing.
    """

    @pytest.mark.parametrize("title", [
        "Monitor your child for pertussis symptoms",
        "Contact your healthcare provider",
    ])
    def test_school_health_notice_gets_no_kid(self, heather, on, prod_like, title):
        pill, _ = heather._v2_resolve_pill(
            {"child": "Unknown", "source_sender": SCHOOL}, title)
        assert pill is None

    def test_resolver_returns_none_for_school_only_match(self, heather, on):
        from enrollment_attribution import resolve_enrolled_kids
        children, profiles, bindings = heather._v2_enrollment_context()
        assert resolve_enrolled_kids(
            {"source_sender": SCHOOL}, children, profiles=profiles,
            corrected_bindings=bindings, current_label="Unknown",
            headline="Monitor your child for pertussis symptoms") is None


class TestNamedKidFloor:
    def test_never_overrides_a_named_kid(self, heather, on):
        pill, _ = heather._v2_resolve_pill(
            {"child_name": "Luca", "source_sender": SPRINGLAKE},
            "No stuffed animals or toys to Junior Camp")
        assert pill == "Luca"


class TestNoMatchUnchanged:
    def test_program_matching_no_kid_is_unchanged(self, laurajill, on, prod_like):
        item = {"child": "Family", "source_sender":
                "Chuck E Cheese <deals@chuckecheese.com>"}
        assert laurajill._v2_resolve_pill(dict(item), "Two free tokens")[0] \
            == "Family"

    def test_unknown_with_no_program_match_unchanged(self, laurajill, on,
                                                     prod_like):
        item = {"child": "Unknown", "source_sender": "a@b.com"}
        pill, _ = laurajill._v2_resolve_pill(dict(item), "Bring a water bottle")
        assert pill == "Family"      # pre-existing family:no-org-residual


# ======================================================================
# 4. Unit level — the resolver's own contract
# ======================================================================

class TestResolverUnit:
    def _kids(self):
        return [
            {"name": "Nora Altman", "camp": "Camp Ramapo",
             "activities": ["Plymouth Performing Arts Center"]},
            {"name": "Beau Altman", "camp": "Camp Ramapo"},
        ]

    def test_two_enrolled_kids_comma_joined_in_roster_order(self):
        from enrollment_attribution import resolve_enrolled_kids
        r = resolve_enrolled_kids({"source_sender": RAMAPO}, self._kids(),
                                  current_label="", headline="Superhero Day")
        assert r["label"] == "Nora,Beau"
        assert r["source"] == "enrolled_program"

    def test_one_enrolled_kid_returns_first_name_only(self):
        from enrollment_attribution import resolve_enrolled_kids
        r = resolve_enrolled_kids({"source_sender": PPAC}, self._kids(),
                                  current_label="Family",
                                  headline="Honk JR, Camp Performance")
        assert r["label"] == "Nora"

    def test_all_generic_program_name_never_matches(self):
        from enrollment_attribution import resolve_enrolled_kids
        kids = [{"name": "Nora", "camp": "Summer Camp"}, {"name": "Beau"}]
        assert resolve_enrolled_kids(
            {"source_sender": "Summer Camp <hi@summercamp.com>"}, kids,
            current_label="", headline="Camp starts Monday") is None

    def test_user_binding_wins_first(self):
        from enrollment_attribution import resolve_enrolled_kids
        r = resolve_enrolled_kids(
            {"source_sender": "Office <a@ramapocamp.com>"}, self._kids(),
            corrected_bindings={"ramapocamp.com": {"Beau"}},
            current_label="", headline="Superhero Day")
        assert r["label"] == "Beau"
        assert r["source"] == "user_binding"

    def test_no_children_returns_none(self):
        from enrollment_attribution import resolve_enrolled_kids
        assert resolve_enrolled_kids({"source_sender": PPAC}, [],
                                     current_label="") is None

    def test_never_raises_on_garbage(self):
        from enrollment_attribution import resolve_enrolled_kids
        assert resolve_enrolled_kids(None, None) is None
        assert resolve_enrolled_kids({"source_sender": 5}, [{"name": 7}],
                                     current_label="") is None

    def test_program_naming_no_kid_returns_none(self):
        from enrollment_attribution import resolve_enrolled_kids
        assert resolve_enrolled_kids(
            {"source_sender": "Lego <deals@lego.com>"}, self._kids(),
            current_label="Family", headline="New sets 20% off") is None

    def test_same_sender_same_answer_regardless_of_row_kind(self):
        from enrollment_attribution import resolve_enrolled_kids
        kids = self._kids()
        a = resolve_enrolled_kids({"source_sender": RAMAPO, "title": "x"}, kids,
                                  current_label="", headline="Superhero Day")
        b = resolve_enrolled_kids({"source_sender": RAMAPO, "task": "y"}, kids,
                                  current_label="Family",
                                  headline="Camouflage Day")
        assert a["label"] == b["label"]


# ======================================================================
# 5. Admin preview force (the R2 before/after on a real user, no env flip)
# ======================================================================

class TestPreviewForce:
    def test_force_attribute_acts_like_the_flag(self, anne):
        anne._force_enrollment_pill = True
        pill, _ = anne._v2_resolve_pill(
            {"child": "Family", "source_sender": RAMAPO},
            "Week 8 Theme Day: Ramapo Green Out")
        assert pill == "Caroline,Teddy"

    def test_force_default_absent_is_off(self, anne):
        assert getattr(anne, "_force_enrollment_pill", False) is False
        pill, _ = anne._v2_resolve_pill(
            {"child": "Family", "source_sender": RAMAPO},
            "Week 8 Theme Day: Ramapo Green Out")
        assert pill == "Family"

    def test_run_digest_for_user_accepts_the_kwarg(self):
        import inspect
        from main import run_digest_for_user
        assert 'force_enrollment_pill' in inspect.signature(
            run_digest_for_user).parameters
