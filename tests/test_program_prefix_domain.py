"""Program-prefix DOMAIN derivation (safe-or-nothing).

_v2_extract_org_name used to return '' for person-signed / bare-address mail
("David Cohen <dcohen@templesholom.com>"). It now derives the REAL program from
the sender DOMAIN, in priority order:

  1. REGISTERED-ORG MATCH (LIVE) — the family's own school/camp/program names,
     keyed on domain token overlap. Emits the exact name the family typed.
  2. CURATED MAP (LIVE) — a small, hand-verified domain -> name table.
  3. HEURISTIC SINGLE TOKEN (DARK by default, PROGRAM_PREFIX_DOMAIN_GUESS_ENABLED)
     — title-case an opaque single-word domain; '' for run-together multiword.

CRITICAL: never emit a mangled name. If no source is confident, return ''
(today's behavior). These tests pin both the wins AND the must-be-'' cases.
"""

import shutil
import tempfile
from unittest.mock import MagicMock

import pytest

from database import Database
from digest_sender import DigestSender


def _make(children=None, env=None, monkeypatch=None):
    d = tempfile.mkdtemp()
    db = Database(db_path=d + "/progpfx_domain.db")
    uid = db.create_user("dompfx@example.com", "g-dompfx", "Dom User")
    for kid in (children or []):
        db.add_child(uid, kid["name"], school=kid.get("school"),
                     camp=kid.get("camp"), programs=kid.get("programs"))
    s = DigestSender(gmail_client=MagicMock(), base_url="http://localhost:5000",
                     database=db, user_id=uid)
    return s, d


@pytest.fixture(autouse=True)
def _flags(monkeypatch):
    # Master flag ON (matches production); heuristic sub-flag OFF.
    monkeypatch.setenv("PROGRAM_PREFIX_ENABLED", "1")
    monkeypatch.delenv("PROGRAM_PREFIX_DOMAIN_GUESS_ENABLED", raising=False)
    monkeypatch.delenv("BLANK_ATTRIBUTION_ENABLED", raising=False)


# --------------------------------------------------------------------------
# Approach 1 — registered-org match (LIVE)
# --------------------------------------------------------------------------
class TestRegisteredMatch:
    def test_person_signed_domain_matches_registered_camp(self):
        # The family registered "Temple Sholom"; person-signed mail from
        # templesholom.com gets the clean registered name, not "Templesholom".
        s, d = _make(children=[{"name": "Maya",
                                "programs": [{"name": "Temple Sholom",
                                              "type": "day_camp"}]}])
        try:
            out = s._v2_extract_org_name("David Cohen <dcohen@templesholom.com>")
            assert out == "Temple Sholom"
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_registered_camp_field(self):
        s, d = _make(children=[{"name": "Jack", "camp": "Camp Ramaquois"}])
        try:
            out = s._v2_extract_org_name("Beth <beth@ramaquois.com>")
            # "ramaquois" is contained in the squashed registered "Camp
            # Ramaquois" -> high-confidence match.
            assert out == "Camp Ramaquois"
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_bare_address_matches_registered(self):
        # Bare address (no display name) used to be a hard '' — now derives.
        s, d = _make(children=[{"name": "Jack",
                                "programs": [{"name": "Temple Sholom",
                                              "type": "day_camp"}]}])
        try:
            assert s._v2_extract_org_name("office@templesholom.com") == "Temple Sholom"
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_acronym_domain_matches_multiword_registered(self):
        s, d = _make(children=[{"name": "Lyla",
                                "school": "Greenwich Country Day School"}])
        try:
            out = s._v2_extract_org_name("Ms. Reed <reed@gcds.org>")
            assert out == "Greenwich Country Day School"
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_bulk_subdomain_stripped_before_match(self):
        s, d = _make(children=[{"name": "Jack",
                                "programs": [{"name": "Temple Sholom",
                                              "type": "day_camp"}]}])
        try:
            assert s._v2_extract_org_name(
                "Dana Levy <person@news.templesholom.com>") == "Temple Sholom"
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_no_registration_no_match_returns_blank(self):
        # Person-signed, domain matches NO registered org, doesn't cleanly
        # derive -> '' (NOT a mangled string). The core safety case.
        s, d = _make(children=[{"name": "Jack", "camp": "Camp Wildwood"}])
        try:
            assert s._v2_extract_org_name(
                "David Cohen <dcohen@templesholom.com>") == ""
        finally:
            shutil.rmtree(d, ignore_errors=True)


# --------------------------------------------------------------------------
# Approach 2 — curated map (LIVE)
# --------------------------------------------------------------------------
class TestCuratedMap:
    def test_curated_domain_resolves(self):
        s, d = _make()
        try:
            assert s._v2_extract_org_name(
                "Leader <leader@girlscouts.org>") == "Girl Scouts"
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_curated_with_subdomain(self):
        s, d = _make()
        try:
            assert s._v2_extract_org_name(
                "Coach <coach@news.littleleague.org>") == "Little League"
        finally:
            shutil.rmtree(d, ignore_errors=True)


# --------------------------------------------------------------------------
# Approach 3 — heuristic single token (DARK by default)
# --------------------------------------------------------------------------
class TestHeuristicSingleToken:
    def test_dark_by_default_opaque_domain_returns_blank(self):
        # Master flag on, sub-flag OFF -> heuristic does not fire.
        s, d = _make()
        try:
            assert s._v2_extract_org_name("Beth <beth@ramaquois.com>") == ""
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_opaque_single_word_when_enabled(self, monkeypatch):
        monkeypatch.setenv("PROGRAM_PREFIX_DOMAIN_GUESS_ENABLED", "1")
        s, d = _make()
        try:
            assert s._v2_extract_org_name(
                "Beth <beth@ramaquois.com>") == "Ramaquois"
        finally:
            shutil.rmtree(d, ignore_errors=True)

    @pytest.mark.parametrize("sender", [
        "David Cohen <dcohen@templesholom.com>",    # contains "temple"
        "Admin <a@greenwichschools.org>",           # contains "school"/"green"
        "X <x@cshnyc.org>",                          # acronym, no vowels
        "Y <y@elitegymnastics.com>",                 # contains "gym"
    ])
    def test_run_together_multiword_returns_blank_even_enabled(
            self, monkeypatch, sender):
        # The mangle-failure cases: each must stay '' even with the heuristic ON.
        monkeypatch.setenv("PROGRAM_PREFIX_DOMAIN_GUESS_ENABLED", "1")
        s, d = _make()
        try:
            assert s._v2_extract_org_name(sender) == ""
        finally:
            shutil.rmtree(d, ignore_errors=True)


# --------------------------------------------------------------------------
# Existing display-name path unchanged
# --------------------------------------------------------------------------
class TestDisplayNamePathUnchanged:
    def test_org_token_display_name_still_wins(self):
        s, d = _make()
        try:
            assert s._v2_extract_org_name(
                "Packer Summer Camp <camp@packer.org>") == "Packer Summer Camp"
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_generic_sender_still_blank(self):
        s, d = _make(children=[{"name": "Jack",
                                "programs": [{"name": "Temple Sholom",
                                              "type": "day_camp"}]}])
        try:
            # noreply@ is filtered before any domain derivation.
            assert s._v2_extract_org_name(
                "noreply@templesholom.com") == ""
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_flag_off_person_signed_stays_blank(self, monkeypatch):
        # One-switch rollback: PROGRAM_PREFIX_ENABLED off -> byte-identical old
        # behavior (person-signed / domain derivation -> '').
        monkeypatch.delenv("PROGRAM_PREFIX_ENABLED", raising=False)
        s, d = _make(children=[{"name": "Jack",
                                "programs": [{"name": "Temple Sholom",
                                              "type": "day_camp"}]}])
        try:
            assert s._v2_extract_org_name(
                "David Cohen <dcohen@templesholom.com>") == ""
        finally:
            shutil.rmtree(d, ignore_errors=True)
