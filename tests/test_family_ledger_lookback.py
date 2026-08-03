"""RELATIONSHIP LEDGER — twelve-month lookback orchestration (offline).

Injected search/hydrate/llm runners, real temp Database: no Gmail, no
Anthropic. Pins: dry-run touches nothing and consumes no claim; execute is
exactly-once per user; candidates exclude orgs already enrollment-proven;
writes are fail-closed and never-guess; the query heuristic stays in this
module (recall heuristic, not the rule)."""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import family_ledger_lookback as flb
from database import Database


@pytest.fixture()
def db(tmp_path):
    return Database(str(tmp_path / "ledger_lookback.db"))


@pytest.fixture()
def user(db):
    uid = db.create_user("lookback@example.com", "google-lookback")
    db.add_child(uid, "Lucie")
    return uid


MSGS = [
    {"id": "m-1", "sender": "Square Receipts <receipts@squareup.com>",
     "subject": "Receipt from Dance with Miss Rachel",
     "date": "2025-12-04", "snippet": "Payment received"},
    {"id": "m-2", "sender": "Ramapo <office@ramapocamp.com>",
     "subject": "Your registration is confirmed", "date": "2026-05-01",
     "snippet": "confirmed"},
    {"id": "m-3", "sender": "hello@theartfarms.com",
     "subject": "Register for Summer Camp — spots filling!",
     "date": "2026-06-01", "snippet": "spots"},
]

BODIES = {
    "m-1": "Payment received for Lucie - Fall Session $250",
    "m-2": "You are confirmed for Session 2.",
    "m-3": "Limited spots, sign up today!",
}

VERDICTS = [
    {"kind": "payment", "org_name": "Dance with Miss Rachel",
     "kid_names": ["Lucie"], "confidence": "high"},
    {"kind": "registration", "org_name": "Ramapo Country Day Camp",
     "kid_names": [], "confidence": "high"},
    {"kind": "none", "org_name": "The Art Farm", "kid_names": [],
     "confidence": "high"},
]


def _search(query, cap):
    assert query == flb.LOOKBACK_QUERY
    return MSGS[:cap]


def _hydrate(ids):
    return {i: BODIES.get(i, "") for i in ids}


def _llm(prompt):
    n = prompt.count("EMAIL ")
    return json.dumps(VERDICTS[:n])


class TestDryRun:
    def test_dry_run_touches_nothing(self, db, user):
        rep = flb.lookback_for_user(
            db, user, execute=False, search_runner=_search,
            hydrate_runner=_hydrate, llm_call=_llm)
        assert rep["executed"] is False
        assert rep["messages_matched"] == 3
        assert len(rep["candidates"]) == 3
        assert db.get_ledger_entries_for_user(user) == []
        # Claim untouched -> a later execute still claims.
        assert db.claim_code_test_send(flb.claim_key(user), user) is True

    def test_enrolled_org_excluded_from_candidates(self, db, user):
        db.add_ledger_evidence(
            user_id=user, org_key="d:ramapocamp.com",
            evidence_kind="payment", org_domain="ramapocamp.com",
            evidence_email_id="g-old")
        rep = flb.lookback_for_user(db, user, execute=False,
                                    search_runner=_search)
        ids = [c["gmail_id"] for c in rep["candidates"]]
        assert "m-2" not in ids
        assert rep["already_covered"] == 1


class TestExecute:
    def test_execute_writes_and_is_exactly_once(self, db, user):
        rep = flb.lookback_for_user(
            db, user, execute=True, search_runner=_search,
            hydrate_runner=_hydrate, llm_call=_llm)
        assert rep["executed"] is True
        assert rep["rows_written"] == 2
        entries = db.get_ledger_entries_for_user(user)
        keys = {e["org_key"] for e in entries}
        # The Miss Rachel row: name-keyed, Lucie bound, payment.
        assert "n:dance-rachel" in keys
        rachel = next(e for e in entries if e["org_key"] == "n:dance-rachel")
        assert rachel["evidence_kind"] == "payment"
        assert rachel["kid_name"] == "Lucie"
        assert rachel["source"] == "lookback"
        # Ramapo: domain-keyed, kid NULL (email never names her).
        assert "d:ramapocamp.com" in keys
        # Art Farm: 'none' verdict -> NO row (the negative case).
        assert not any("artfarm" in k for k in keys)
        assert db.family_uses_org(user, "d:theartfarms.com") is False

        # Exactly-once: a second execute is skipped.
        rep2 = flb.lookback_for_user(
            db, user, execute=True, search_runner=_search,
            hydrate_runner=_hydrate, llm_call=_llm)
        assert rep2["executed"] is False
        assert rep2.get("skipped_reason") == "already_done"
        assert len(db.get_ledger_entries_for_user(user)) == 2

    def test_malformed_model_response_fails_closed(self, db, user):
        rep = flb.lookback_for_user(
            db, user, execute=True, search_runner=_search,
            hydrate_runner=_hydrate,
            llm_call=lambda p: "not json at all")
        assert rep["executed"] is True
        assert rep["rows_written"] == 0
        assert db.get_ledger_entries_for_user(user) == []

    def test_personal_sender_without_org_name_writes_nothing(self, db, user):
        msgs = [{"id": "m-p", "sender": "some.parent@gmail.com",
                 "subject": "Payment received", "date": "", "snippet": ""}]
        verd = json.dumps([{"kind": "payment", "org_name": "",
                            "kid_names": [], "confidence": "high"}])
        rep = flb.lookback_for_user(
            db, user, execute=True,
            search_runner=lambda q, c: msgs,
            hydrate_runner=lambda ids: {"m-p": "Payment received. Thanks!"},
            llm_call=lambda p: verd)
        assert rep["rows_written"] == 0
        assert db.get_ledger_entries_for_user(user) == []

    def test_no_llm_no_writes(self, db, user):
        rep = flb.lookback_for_user(
            db, user, execute=True, search_runner=_search,
            hydrate_runner=_hydrate, llm_call=None)
        assert rep["rows_written"] == 0
        assert rep.get("classify_error") == "no llm_call supplied"
        assert db.get_ledger_entries_for_user(user) == []

    def test_search_failure_fails_open_to_empty_report(self, db, user):
        def boom(q, c):
            raise RuntimeError("gmail 503")
        rep = flb.lookback_for_user(db, user, execute=False,
                                    search_runner=boom)
        assert rep["messages_matched"] == 0
        assert "search_error" in rep


class TestQueryHeuristic:
    def test_query_terms_match_spec(self):
        q = flb.LOOKBACK_QUERY
        for term in ("receipt", "confirmation", "registration", "invoice",
                     "enrolled", "waiver", '"is registered"',
                     '"payment received"', '"order confirmation"'):
            assert term in q
        assert "newer_than:365d" in q

    def test_caps(self):
        assert flb.MAX_MESSAGES == 150
