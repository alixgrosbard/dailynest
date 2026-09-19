"""THE RELATIONSHIP LEDGER — foundation tests (build spec section 8).

Covers org identity (the gmail abstain pin — the single most dangerous
failure mode), the binary evidence semantics (one payment beats fifty
mentions), the COALESCE dedup index (NULL-kid rows can't duplicate on
re-seed), revocation, the never-guess kid gate, and the fail-CLOSED
classifier parser. Everything here is offline: pure functions + a temp
SQLite Database. No Gmail, no Anthropic, no env flags required (the pure
module reads no env at all).
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import family_ledger as fl
from database import Database
from family_ledger_seed import seed_ledger_for_user
from sender_utils import PERSONAL_EMAIL_DOMAINS, PLATFORM_DENYLIST


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def db(tmp_path):
    return Database(str(tmp_path / "ledger_test.db"))


@pytest.fixture()
def user(db):
    uid = db.create_user("ledger.parent@example.com", "google-ledger-1")
    return uid


# ---------------------------------------------------------------------------
# org identity — pure, no fixtures
# ---------------------------------------------------------------------------

class TestOrgKeyFor:
    def test_square_receipt_keys_by_name_never_squareup(self):
        # The Miss Rachel specimen: hint tokens {dance, rachel} share nothing
        # with the squareup sender, so the org keys by NAME.
        got = fl.org_key_for("Square Receipts <receipts@squareup.com>",
                             "Dance with Miss Rachel")
        assert got is not None
        org_key, org_domain, org_name = got
        assert org_key == "n:dance-rachel"
        assert org_domain is None
        assert org_name == "Dance with Miss Rachel"
        assert "squareup" not in org_key

    def test_gmail_abstain_pin_pt_specimen(self):
        # THE GMAIL ABSTAIN PIN (the single most dangerous failure mode):
        # the founder's school mail arrives from other parents' personal
        # gmails with the org only in the subject. The Ledger must abstain
        # ENTIRELY — no domain key (freemail would bind every personal sender
        # in the inbox) and no name key ("P+T Weekly Announcements" carries
        # only email-genre words, no org identity; a key minted from it would
        # name-match every newsletter). That case belongs to the North Star's
        # school zero-miss tier, not to the Ledger.
        assert fl.org_key_for("some.parent@gmail.com", None) is None
        assert fl.org_key_for("Some Parent <some.parent@gmail.com>",
                              "P+T Weekly Announcements") is None

    def test_every_personal_domain_never_domain_keys(self):
        for dom in sorted(PERSONAL_EMAIL_DOMAINS):
            got = fl.org_key_for(f"someone@{dom}", None)
            assert got is None, f"personal domain {dom} produced {got}"
            got2 = fl.org_key_for(f"someone@{dom}", "Ramapo Country Day Camp")
            # A name hint may name-key, but NEVER domain-key a freemail.
            assert got2 is None or got2[0].startswith("n:"), (
                f"personal domain {dom} produced a domain key: {got2}")

    def test_platform_domains_never_domain_key(self):
        for dom in sorted(PLATFORM_DENYLIST):
            got = fl.org_key_for(f"no-reply@{dom}", None)
            assert got is None, f"platform domain {dom} produced {got}"

    def test_real_org_domain_keys_by_domain(self):
        got = fl.org_key_for("Ramapo <office@ramapocamp.com>",
                             "Ramapo Country Day Camp")
        assert got is not None
        org_key, org_domain, org_name = got
        assert org_key == "d:ramapocamp.com"
        assert org_domain == "ramapocamp.com"
        assert org_name == "Ramapo Country Day Camp"

    def test_routing_subdomain_collapses_to_root(self):
        got = fl.org_key_for("news@mg.brownstoneschool.org", None)
        assert got is not None
        assert got[0] == "d:brownstoneschool.org"

    def test_all_generic_name_yields_nothing(self):
        # 'Summer Camp' has zero distinctive tokens; a personal sender plus an
        # all-generic hint identifies no org at all -> no row.
        assert fl.org_key_for("mom@gmail.com", "Summer Camp") is None

    def test_no_sender_no_hint_is_none(self):
        assert fl.org_key_for("", None) is None
        assert fl.org_key_for(None, "") is None


class TestRegistrableRoot:
    def test_basic(self):
        assert fl.registrable_root("ramapocamp.com") == "ramapocamp.com"
        assert fl.registrable_root("events.ramapocamp.com") == "ramapocamp.com"

    def test_multi_tld_kept(self):
        assert fl.registrable_root("school.k12.ny.us") == "school.k12.ny.us"

    def test_empty(self):
        assert fl.registrable_root("") == ""
        assert fl.registrable_root(None) == ""


class TestLedgerOrgsForEmail:
    ENTRIES = [
        {"org_key": "n:dance-rachel", "org_domain": None,
         "org_name": "Dance with Miss Rachel", "evidence_kind": "payment"},
        {"org_key": "d:ramapocamp.com", "org_domain": "ramapocamp.com",
         "org_name": "Ramapo Country Day Camp",
         "evidence_kind": "registration"},
    ]

    def test_name_match_requires_full_subset(self):
        # Both distinctive tokens present -> match.
        hit = fl.ledger_orgs_for_email(
            self.ENTRIES, "studio@example-mailer.com",
            "Dance with Miss Rachel - UWS Fall Session", "")
        assert any(e["org_key"] == "n:dance-rachel" for e in hit)
        # Only 'rachel' present -> NO match (an unrelated Rachel).
        miss = fl.ledger_orgs_for_email(
            self.ENTRIES, "friend@gmail.com", "Rachel's birthday party", "")
        assert not any(e["org_key"] == "n:dance-rachel" for e in miss)

    def test_domain_match_on_registrable_root(self):
        hit = fl.ledger_orgs_for_email(
            self.ENTRIES, "Ramapo Office <office@events.ramapocamp.com>",
            "Superhero Day", "")
        assert any(e["org_key"] == "d:ramapocamp.com" for e in hit)

    def test_unrelated_email_matches_nothing(self):
        assert fl.ledger_orgs_for_email(
            self.ENTRIES, "hello@theartfarms.com",
            "Register for Summer Camp", "") == []

    def test_all_generic_org_name_never_drives_match(self):
        entries = [{"org_key": "n:x", "org_domain": None,
                    "org_name": "Summer Camp", "evidence_kind": "payment"}]
        assert fl.ledger_orgs_for_email(
            entries, "any@sender.com", "Summer Camp starts Monday", "") == []


# ---------------------------------------------------------------------------
# semantics — DB-backed
# ---------------------------------------------------------------------------

class TestLedgerSemantics:
    def test_one_payment_row_proves_family_tie(self, db, user):
        assert db.family_uses_org(user, "n:dance-rachel") is False
        ok = db.add_ledger_evidence(
            user_id=user, org_key="n:dance-rachel", evidence_kind="payment",
            org_name="Dance with Miss Rachel", evidence_email_id="g-1",
            evidence_subject="Receipt from Dance with Miss Rachel",
            kid_name="Lucie", source="scan")
        assert ok is True
        assert db.family_uses_org(user, "n:dance-rachel") is True

    def test_fifty_mentions_prove_nothing(self, db, user):
        for i in range(50):
            db.add_ledger_evidence(
                user_id=user, org_key="d:newsletterorg.com",
                evidence_kind="mention", org_domain="newsletterorg.com",
                evidence_email_id=f"g-m{i}", kid_name=None)
        assert db.family_uses_org(user, "d:newsletterorg.com") is False
        # Pure counterpart agrees.
        entries = db.get_ledger_entries_for_user(user)
        assert fl.family_uses_org_entries(
            entries, "d:newsletterorg.com") is False

    def test_parent_signed_waiver_null_kid_never_family(self, db, user):
        # Third acceptance case: a waiver naming only the parent proves the
        # FAMILY tie with kid_name NULL — and NULL means unlabeled, never the
        # string 'Family'.
        db.add_ledger_evidence(
            user_id=user, org_key="d:littlegym.net", evidence_kind="waiver",
            org_domain="littlegym.net", evidence_email_id="g-w1",
            kid_name=None)
        assert db.family_uses_org(user, "d:littlegym.net") is True
        assert db.ledger_kid_for_org(user, "d:littlegym.net") is None
        for e in db.get_ledger_entries_for_user(user):
            assert (e.get("kid_name") or "") not in (
                "Family", "Both", "Unknown")

    def test_single_bound_kid_resolves_two_abstain(self, db, user):
        db.add_ledger_evidence(
            user_id=user, org_key="n:dance-rachel", evidence_kind="payment",
            evidence_email_id="g-1", kid_name="Lucie")
        assert db.ledger_kid_for_org(user, "n:dance-rachel") == "Lucie"
        # A second kid bound -> ambiguity abstains.
        db.add_ledger_evidence(
            user_id=user, org_key="n:dance-rachel", evidence_kind="mention",
            evidence_email_id="g-2", kid_name="Jack")
        assert db.ledger_kid_for_org(user, "n:dance-rachel") is None

    def test_revoked_row_stops_counting(self, db, user):
        db.add_ledger_evidence(
            user_id=user, org_key="d:quitcamp.com",
            evidence_kind="registration", org_domain="quitcamp.com",
            evidence_email_id="g-r1")
        assert db.family_uses_org(user, "d:quitcamp.com") is True
        entry = db.get_ledger_entries_for_user(user)[0]
        assert db.revoke_ledger_entry(entry["id"], "family quit") is True
        assert db.family_uses_org(user, "d:quitcamp.com") is False
        # The row is preserved (never deleted), visible with include_revoked.
        allrows = db.get_ledger_entries_for_user(user, include_revoked=True)
        assert any(r.get("revoked_at") for r in allrows)
        # Double-revoke is a no-op.
        assert db.revoke_ledger_entry(entry["id"], "again") is False

    def test_null_kid_dedup_via_coalesce_index(self, db, user):
        # SQLite UNIQUE treats NULLs as distinct; the COALESCE expression
        # index must still block the duplicate NULL-kid row.
        first = db.add_ledger_evidence(
            user_id=user, org_key="d:dedup.org", evidence_kind="waiver",
            org_domain="dedup.org", evidence_email_id=None, kid_name=None)
        second = db.add_ledger_evidence(
            user_id=user, org_key="d:dedup.org", evidence_kind="waiver",
            org_domain="dedup.org", evidence_email_id=None, kid_name=None)
        assert first is True
        assert second is False
        rows = [e for e in db.get_ledger_entries_for_user(user)
                if e["org_key"] == "d:dedup.org"]
        assert len(rows) == 1


# ---------------------------------------------------------------------------
# free seeding — dry-run default, idempotent execute
# ---------------------------------------------------------------------------

class TestFreeSeeding:
    def _arrange(self, db, user):
        db.add_child(user, "Lucie", school="Ethical Culture Fieldston School")
        db.upsert_detected_camp(
            user, "ramapocamp.com", camp_name="Ramapo Country Day Camp",
            confidence=0.9)

    def test_dry_run_writes_nothing(self, db, user):
        self._arrange(db, user)
        rep = seed_ledger_for_user(db, user, execute=False)
        assert rep["executed"] is False
        assert rep["candidates"] >= 2
        assert rep["inserted"] == 0
        assert db.get_ledger_entries_for_user(user) == []

    def test_execute_seeds_expected_kinds(self, db, user):
        self._arrange(db, user)
        rep = seed_ledger_for_user(db, user, execute=True)
        assert rep["inserted"] >= 2
        entries = db.get_ledger_entries_for_user(user)
        camp = [e for e in entries if e["org_key"] == "d:ramapocamp.com"]
        assert camp and camp[0]["evidence_kind"] == "registration"
        assert camp[0]["source"] == "camp_detection"
        assert camp[0]["kid_name"] is None
        school = [e for e in entries if e["evidence_kind"] == "assignment"]
        assert school and school[0]["kid_name"] == "Lucie"
        assert school[0]["org_key"].startswith("n:")

    def test_reseed_is_idempotent(self, db, user):
        self._arrange(db, user)
        seed_ledger_for_user(db, user, execute=True)
        n1 = len(db.get_ledger_entries_for_user(user))
        rep2 = seed_ledger_for_user(db, user, execute=True)
        assert rep2["inserted"] == 0
        assert rep2["skipped_existing"] == rep2["candidates"]
        assert len(db.get_ledger_entries_for_user(user)) == n1

    def test_dismissed_camp_not_seeded(self, db, user):
        db.upsert_detected_camp(user, "parkedcamp.com", camp_name="Parked")
        db.dismiss_detected_camp(user, "parkedcamp.com")
        rep = seed_ledger_for_user(db, user, execute=True)
        assert not any("parkedcamp" in (r.get("org_key") or "")
                       for r in rep["rows"])

    def test_heather_art_farm_negative_absent_from_seed(self, db, user):
        # HEATHER x ART FARM: she never paid them, they were never detected as
        # her camp — nothing seeds them, family_uses_org stays False.
        self._arrange(db, user)
        seed_ledger_for_user(db, user, execute=True)
        assert db.family_uses_org(user, "d:theartfarms.com") is False
        assert not any("artfarm" in (e.get("org_key") or "")
                       for e in db.get_ledger_entries_for_user(user))

    def test_correction_binding_seeds_mention_not_enrollment(self, db, user):
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO sender_kid_bindings "
                "(user_id, domain, kid_name, source) "
                "VALUES (?, 'dancestudio.com', 'Lucie', 'correction')",
                (user,))
            conn.commit()
        seed_ledger_for_user(db, user, execute=True)
        rows = [e for e in db.get_ledger_entries_for_user(user)
                if e["org_key"] == "d:dancestudio.com"]
        assert rows and rows[0]["evidence_kind"] == "mention"
        # A correction binds the KID; it does not prove money moved.
        assert db.family_uses_org(user, "d:dancestudio.com") is False

    def test_correction_on_personal_domain_abstains(self, db, user):
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO sender_kid_bindings "
                "(user_id, domain, kid_name, source) "
                "VALUES (?, 'gmail.com', 'Lucie', 'correction')",
                (user,))
            conn.commit()
        seed_ledger_for_user(db, user, execute=True)
        assert not any("gmail" in (e.get("org_key") or "")
                       for e in db.get_ledger_entries_for_user(user))


# ---------------------------------------------------------------------------
# household union reads
# ---------------------------------------------------------------------------

class TestHouseholdReads:
    def test_coparent_receipt_informs_both(self, db):
        dad = db.create_user("dad@example.com", "google-dad")
        mom = db.create_user("mom@example.com", "google-mom")
        with db._connection() as conn:
            conn.execute(
                "UPDATE users SET household_id = 'hh-1' "
                "WHERE id IN (?, ?)", (dad, mom))
            conn.commit()
        db.add_ledger_evidence(
            user_id=dad, org_key="d:ramapocamp.com",
            evidence_kind="payment", org_domain="ramapocamp.com",
            evidence_email_id="g-dad-1")
        # Mom's reads see Dad's receipt.
        assert db.family_uses_org(mom, "d:ramapocamp.com") is True
        assert any(e["org_key"] == "d:ramapocamp.com"
                   for e in db.get_ledger_entries_for_user(mom))


# ---------------------------------------------------------------------------
# never-guess kid gate + classifier fail-closed parsing
# ---------------------------------------------------------------------------

class TestKidNameGate:
    CHILDREN = [{"name": "Lucie Grosbard"}, {"name": "Jack Grosbard"}]

    def test_literal_match_confirms(self):
        got = fl.kid_names_confirmed_in_text(
            ["Lucie"], self.CHILDREN,
            "Receipt for Lucie's fall session enrollment")
        assert got == ["Lucie Grosbard"]

    def test_non_roster_name_dropped(self):
        assert fl.kid_names_confirmed_in_text(
            ["Sofia"], self.CHILDREN, "Receipt for Sofia's enrollment") == []

    def test_roster_name_not_in_text_dropped(self):
        # The model claimed Lucie but the email never says her name -> NULL.
        assert fl.kid_names_confirmed_in_text(
            ["Lucie"], self.CHILDREN, "Payment received - Fall Session") == []

    def test_word_bounded_not_substring(self):
        assert fl.kid_names_confirmed_in_text(
            ["Jack"], self.CHILDREN, "the jackrabbit class schedule") == []


class TestClassifierParser:
    def test_valid_batch_parses(self):
        text = ('[{"kind":"registration","org_name":"Ramapo",'
                '"kid_names":["Jack"],"confidence":"high"},'
                '{"kind":"none","org_name":"","kid_names":[],'
                '"confidence":"low"}]')
        got = fl.parse_classifier_verdicts(text, 2)
        assert len(got) == 2
        assert got[0]["kind"] == "registration"
        assert got[1]["kind"] == "none"

    def test_malformed_json_fails_closed(self):
        assert fl.parse_classifier_verdicts("I think it's a receipt", 1) == []
        assert fl.parse_classifier_verdicts('{"kind":"payment"}', 1) == []

    def test_wrong_length_fails_closed(self):
        text = '[{"kind":"payment","org_name":"X","kid_names":[],"confidence":"high"}]'
        assert fl.parse_classifier_verdicts(text, 2) == []

    def test_unknown_kind_voids_batch(self):
        text = ('[{"kind":"vibes","org_name":"X","kid_names":[],'
                '"confidence":"high"}]')
        assert fl.parse_classifier_verdicts(text, 1) == []

    def test_mention_is_not_a_classifier_kind(self):
        # The classifier never produces 'mention' (that channel is the free
        # deterministic extract_kid_signals) — a model that returns it is
        # off-contract and the batch is voided.
        text = ('[{"kind":"mention","org_name":"X","kid_names":[],'
                '"confidence":"high"}]')
        assert fl.parse_classifier_verdicts(text, 1) == []

    def test_classify_evidence_failed_llm_yields_all_none(self):
        def boom(_prompt):
            raise RuntimeError("api down")
        emails = [{"sender": "a@b.com", "subject": "s", "body": "b"}] * 3
        got = fl.classify_evidence(emails, boom, batch_size=2)
        assert len(got) == 3
        assert all(v["kind"] == "none" for v in got)

    def test_classify_evidence_happy_path(self):
        def fake_llm(prompt):
            assert "EMAIL 1" in prompt
            return ('[{"kind":"payment","org_name":"Dance with Miss Rachel",'
                    '"kid_names":["Lucie"],"confidence":"high"}]')
        emails = [{"sender": "receipts@squareup.com",
                   "subject": "Receipt", "body": "Lucie - Fall Session $250"}]
        got = fl.classify_evidence(emails, fake_llm)
        assert got[0]["kind"] == "payment"
        assert got[0]["org_name"] == "Dance with Miss Rachel"


class TestStrengthConstants:
    def test_fixed_per_kind(self):
        assert fl.KIND_STRENGTH["payment"] == 1.0
        assert fl.KIND_STRENGTH["registration"] == 1.0
        assert fl.KIND_STRENGTH["waiver"] == 0.9
        assert fl.KIND_STRENGTH["assignment"] == 0.9
        assert fl.KIND_STRENGTH["mention"] == 0.2

    def test_enrollment_grade_set(self):
        assert fl.ENROLLMENT_GRADE_KINDS == {
            "payment", "registration", "waiver", "assignment"}


class TestParseEvidenceDate:
    """smart_scanner.py and family_ledger_lookback.py both used to pass a
    Gmail message's raw Date header straight into evidence_date. SQLite's
    dynamic typing stored it silently; found 2026-08-11 as 140 rows a
    Postgres rehearsal backfill couldn't insert -- a real TIMESTAMP column
    rejects the trailing zone-name suffix ('(UTC)', '(EDT)', ...) that
    RFC 2822 allows."""

    def test_parses_the_four_real_failing_specimens(self):
        cases = {
            "Sun, 02 Aug 2026 18:37:48 +0000 (UTC)": "2026-08-02T18:37:48+00:00",
            "Tue, 28 Jul 2026 21:17:45 -0500 (CDT)": "2026-07-28T21:17:45-05:00",
            "Mon, 3 Aug 2026 13:31:57 -0400 (EDT)": "2026-08-03T13:31:57-04:00",
            "Sat, 8 Aug 2026 01:52:27 +0000 (GMT)": "2026-08-08T01:52:27+00:00",
        }
        for raw, expected in cases.items():
            assert fl.parse_evidence_date(raw) == expected

    def test_none_and_empty_stay_none(self):
        assert fl.parse_evidence_date(None) is None
        assert fl.parse_evidence_date("") is None

    def test_garbage_fails_closed_not_raises(self):
        assert fl.parse_evidence_date("not a date at all") is None
        assert fl.parse_evidence_date(12345) is None
        assert fl.parse_evidence_date({"not": "a string"}) is None
        assert "mention" not in fl.ENROLLMENT_GRADE_KINDS
