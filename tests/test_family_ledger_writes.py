"""RELATIONSHIP LEDGER — scan-time evidence writes (LEDGER_WRITE_ENABLED).

Offline: the model is a fake returning frozen verdict text (prompt changes
cannot be unit-tested; the live path is proven via the admin endpoints, never
in a test). What IS pinned here, per the spec's non-negotiables:
  * flag OFF (or master off) -> zero writes, zero model calls;
  * an INVITATION classifies 'none' -> writes nothing (frozen verdict);
  * fail-CLOSED: a malformed model response writes ZERO rows;
  * a verdict naming a non-roster kid -> the row is written with kid NULL;
  * a roster kid the email never literally names -> kid NULL (never-guess);
  * low confidence -> nothing stored;
  * an org with an existing enrollment-grade row is never re-asked
    ("one proof, permanent" — the cost control IS the semantics);
  * a personal-gmail sender with no org name in the verdict -> no row.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import smart_scanner as ss
from database import Database


@pytest.fixture(autouse=True)
def _clean_flags(monkeypatch):
    for f in ("LEDGER_ENABLED", "LEDGER_WRITE_ENABLED",
              "LEDGER_MAX_CLASSIFY_PER_RUN", "LEDGER_CLASSIFY_MODEL"):
        monkeypatch.delenv(f, raising=False)
    yield


@pytest.fixture()
def db(tmp_path):
    return Database(str(tmp_path / "ledger_writes.db"))


@pytest.fixture()
def user(db):
    uid = db.create_user("writer@example.com", "google-writer")
    db.add_child(uid, "Lucie")
    db.add_child(uid, "Jack")
    return uid


class _FakeResp:
    def __init__(self, text):
        class _B:
            pass
        b = _B()
        b.text = text
        self.content = [b]


class _FakeClient:
    """Returns canned text per call; records every prompt."""

    def __init__(self, texts):
        self._texts = list(texts)
        self.prompts = []
        outer = self

        class _Messages:
            def create(self, **kwargs):
                outer.prompts.append(kwargs["messages"][0]["content"])
                if not outer._texts:
                    raise RuntimeError("no canned response left")
                return _FakeResp(outer._texts.pop(0))
        self.messages = _Messages()


def _scanner(db, user, texts):
    sc = ss.SmartScanner.__new__(ss.SmartScanner)
    sc.db = db
    sc.user_id = user
    sc.client = _FakeClient(texts)
    return sc


EMAIL = {
    "id": "g-1",
    "sender": "Ramapo <office@ramapocamp.com>",
    "subject": "Your registration is confirmed",
    "body": "Jack is enrolled for Session 2 at Ramapo Country Day Camp.",
    "date": "2026-08-01",
}


def _verdict(kind, org="Ramapo Country Day Camp", kids=None, conf="high"):
    import json
    return json.dumps([{"kind": kind, "org_name": org,
                        "kid_names": kids or [], "confidence": conf}])


class TestFlagGating:
    def test_off_writes_nothing_and_calls_nothing(self, db, user):
        sc = _scanner(db, user, [_verdict("registration")])
        # Neither flag set: the guarded call site never runs the tagger.
        assert ss._ledger_write_enabled() is False
        # Simulate the call-site guard exactly:
        if ss._ledger_write_enabled():
            sc._ledger_tag_evidence([EMAIL])
        assert db.get_ledger_entries_for_user(user) == []
        assert sc.client.prompts == []

    def test_child_flag_without_master_is_off(self, monkeypatch):
        monkeypatch.setenv("LEDGER_WRITE_ENABLED", "1")
        assert ss._ledger_write_enabled() is False
        monkeypatch.setenv("LEDGER_ENABLED", "1")
        assert ss._ledger_write_enabled() is True


class TestWrites:
    def _on(self, monkeypatch):
        monkeypatch.setenv("LEDGER_ENABLED", "1")
        monkeypatch.setenv("LEDGER_WRITE_ENABLED", "1")

    def test_confirmation_writes_registration_with_named_kid(
            self, db, user, monkeypatch):
        self._on(monkeypatch)
        sc = _scanner(db, user, [_verdict("registration", kids=["Jack"])])
        sc._ledger_tag_evidence([EMAIL])
        rows = db.get_ledger_entries_for_user(user)
        assert len(rows) == 1
        assert rows[0]["org_key"] == "d:ramapocamp.com"
        assert rows[0]["evidence_kind"] == "registration"
        assert rows[0]["kid_name"] == "Jack"
        assert rows[0]["evidence_email_id"] == "g-1"
        assert db.family_uses_org(user, "d:ramapocamp.com") is True

    def test_invitation_none_verdict_writes_nothing(self, db, user,
                                                    monkeypatch):
        self._on(monkeypatch)
        promo = dict(EMAIL, id="g-2",
                     sender="hello@theartfarms.com",
                     subject="Register for Summer Camp — spots filling!",
                     body="Limited spots, sign up today")
        sc = _scanner(db, user, [_verdict("none", org="The Art Farm")])
        sc._ledger_tag_evidence([promo])
        assert db.get_ledger_entries_for_user(user) == []

    def test_malformed_response_fails_closed(self, db, user, monkeypatch):
        self._on(monkeypatch)
        sc = _scanner(db, user, ["I believe this is a receipt for camp."])
        sc._ledger_tag_evidence([EMAIL])
        assert db.get_ledger_entries_for_user(user) == []

    def test_api_error_fails_closed_and_does_not_raise(self, db, user,
                                                       monkeypatch):
        self._on(monkeypatch)
        sc = _scanner(db, user, [])  # fake client raises when exhausted
        sc._ledger_tag_evidence([EMAIL])  # must not raise
        assert db.get_ledger_entries_for_user(user) == []

    def test_non_roster_kid_becomes_null(self, db, user, monkeypatch):
        self._on(monkeypatch)
        em = dict(EMAIL, id="g-3",
                  body="Sofia is enrolled for Session 2.")
        sc = _scanner(db, user, [_verdict("registration", kids=["Sofia"])])
        sc._ledger_tag_evidence([em])
        rows = db.get_ledger_entries_for_user(user)
        assert len(rows) == 1
        assert rows[0]["kid_name"] is None

    def test_roster_kid_not_in_text_becomes_null(self, db, user, monkeypatch):
        # The model CLAIMED Lucie but the email never states her name — the
        # literal-match gate drops it to NULL (never-guess).
        self._on(monkeypatch)
        em = dict(EMAIL, id="g-4", body="Payment received - Fall Session.")
        sc = _scanner(db, user, [_verdict("payment", kids=["Lucie"])])
        sc._ledger_tag_evidence([em])
        rows = db.get_ledger_entries_for_user(user)
        assert len(rows) == 1
        assert rows[0]["kid_name"] is None

    def test_low_confidence_not_stored(self, db, user, monkeypatch):
        self._on(monkeypatch)
        sc = _scanner(db, user, [_verdict("payment", conf="low")])
        sc._ledger_tag_evidence([EMAIL])
        assert db.get_ledger_entries_for_user(user) == []

    def test_enrolled_org_never_reasked(self, db, user, monkeypatch):
        # "One proof, permanent" — an org with an enrollment-grade row is
        # excluded from classification entirely (zero model calls).
        self._on(monkeypatch)
        db.add_ledger_evidence(
            user_id=user, org_key="d:ramapocamp.com",
            evidence_kind="payment", org_domain="ramapocamp.com",
            evidence_email_id="g-old")
        sc = _scanner(db, user, [_verdict("registration")])
        sc._ledger_tag_evidence([EMAIL])
        assert sc.client.prompts == []
        assert len(db.get_ledger_entries_for_user(user)) == 1

    def test_personal_sender_no_org_name_writes_nothing(self, db, user,
                                                        monkeypatch):
        # A gmail sender + a verdict with no org name: org_key_for -> None ->
        # no row. The gmail abstain pin at the write path.
        self._on(monkeypatch)
        em = dict(EMAIL, id="g-5", sender="some.parent@gmail.com",
                  subject="Your registration is confirmed",
                  body="You are confirmed.")
        sc = _scanner(db, user, [_verdict("registration", org="")])
        sc._ledger_tag_evidence([em])
        assert db.get_ledger_entries_for_user(user) == []
        assert not any((e.get("org_key") or "").startswith("d:gmail")
                       for e in db.get_ledger_entries_for_user(user))

    def test_square_receipt_keys_by_name_at_write(self, db, user,
                                                  monkeypatch):
        # The Miss Rachel write path end-to-end (offline): a squareup receipt
        # naming the program keys n:dance-rachel, never d:squareup.com.
        self._on(monkeypatch)
        em = {"id": "g-6",
              "sender": "Square Receipts <receipts@squareup.com>",
              "subject": "Receipt from Dance with Miss Rachel",
              "body": "Payment received for Lucie - Fall Session $250",
              "date": "2025-12-04"}
        sc = _scanner(db, user, [_verdict(
            "payment", org="Dance with Miss Rachel", kids=["Lucie"])])
        sc._ledger_tag_evidence([em])
        rows = db.get_ledger_entries_for_user(user)
        assert len(rows) == 1
        assert rows[0]["org_key"] == "n:dance-rachel"
        assert rows[0]["kid_name"] == "Lucie"
        assert db.family_uses_org(user, "n:dance-rachel") is True

    def test_cap_bounds_classified_batch(self, db, user, monkeypatch):
        self._on(monkeypatch)
        monkeypatch.setenv("LEDGER_MAX_CLASSIFY_PER_RUN", "2")
        emails = [dict(EMAIL, id=f"g-c{i}",
                       sender=f"office@camp{i}.com") for i in range(5)]
        import json
        two = json.dumps([
            {"kind": "none", "org_name": "", "kid_names": [],
             "confidence": "low"}] * 2)
        sc = _scanner(db, user, [two])
        sc._ledger_tag_evidence(emails)
        # One batch of exactly 2 was sent; nothing more.
        assert len(sc.client.prompts) == 1
        assert "EMAIL 3" not in sc.client.prompts[0]

    def test_rescan_idempotent(self, db, user, monkeypatch):
        self._on(monkeypatch)
        sc = _scanner(db, user, [_verdict("registration", kids=["Jack"]),
                                 _verdict("registration", kids=["Jack"])])
        sc._ledger_tag_evidence([EMAIL])
        # Second scan of the SAME email: the org is now enrolled, so it is
        # not even re-asked; and were it re-written, the dedup index blocks.
        sc._ledger_tag_evidence([EMAIL])
        assert len(db.get_ledger_entries_for_user(user)) == 1
