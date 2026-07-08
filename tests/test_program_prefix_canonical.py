"""FIX 3 wiring — _v2_prefix_program canonicalizes an org variant to the user's
detected-camp canonical name when CONTENT_QUALITY_FIXES is on.

Proves the DB-backed path end-to-end: a sender whose extracted org name is a
fuzzy variant of the detected camp gets the canonical prefix; the flag OFF and
the no-detected-camp cases pass through with the raw org.
"""

import shutil
import tempfile
from unittest.mock import MagicMock

import pytest

from database import Database
from digest_sender import DigestSender

RAMAPO_CANON = "Ramapo Country Day Camp"
# Sender whose display name is a VARIANT of the canonical camp name.
VARIANT_SENDER = "Ramapo Camp <info-camp@ramapocamp.com>"


@pytest.fixture
def sender_with_camp():
    d = tempfile.mkdtemp()
    db = Database(db_path=d + "/canon_test.db")
    uid = db.create_user("canon@example.com", "g-canon", "Canon User")
    db.upsert_detected_camp(uid, "ramapocamp.com", camp_name=RAMAPO_CANON,
                            confidence=0.9)
    s = DigestSender(gmail_client=MagicMock(), base_url="http://localhost:5000",
                     database=db, user_id=uid)
    yield s
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture(autouse=True)
def _clear_flags(monkeypatch):
    for k in ("PROGRAM_PREFIX_ENABLED", "CONTENT_QUALITY_FIXES"):
        monkeypatch.delenv(k, raising=False)


def _item():
    # A generic camp title with no org token, so the prefix is the only source
    # of the program name. Use a display-name org so _v2_extract_org_name returns
    # 'Ramapo Camp' without needing the domain-guess flag.
    return {"source_sender": VARIANT_SENDER}


def test_variant_normalized_to_canonical(sender_with_camp, monkeypatch):
    monkeypatch.setenv("PROGRAM_PREFIX_ENABLED", "1")
    monkeypatch.setenv("CONTENT_QUALITY_FIXES", "1")
    out = sender_with_camp._v2_prefix_program(
        "Order duffel bag", "Order duffel bag", _item())
    assert out == f"{RAMAPO_CANON}: Order duffel bag"


def test_flag_off_keeps_raw_org(sender_with_camp, monkeypatch):
    monkeypatch.setenv("PROGRAM_PREFIX_ENABLED", "1")
    # CONTENT_QUALITY_FIXES unset -> no canonicalization, raw extracted org.
    out = sender_with_camp._v2_prefix_program(
        "Order duffel bag", "Order duffel bag", _item())
    assert out == "Ramapo Camp: Order duffel bag"


def test_no_detected_camp_keeps_raw_org(monkeypatch):
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=d + "/nocanon_test.db")
        uid = db.create_user("nocanon@example.com", "g-nocanon", "No Canon")
        s = DigestSender(gmail_client=MagicMock(),
                         base_url="http://localhost:5000",
                         database=db, user_id=uid)
        monkeypatch.setenv("PROGRAM_PREFIX_ENABLED", "1")
        monkeypatch.setenv("CONTENT_QUALITY_FIXES", "1")
        out = s._v2_prefix_program(
            "Order duffel bag", "Order duffel bag", _item())
        assert out == "Ramapo Camp: Order duffel bag"
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_detected_camp_names_cached(sender_with_camp):
    # First call populates the cache; result is stable.
    names1 = sender_with_camp._detected_camp_names()
    assert names1 == [RAMAPO_CANON]
    assert sender_with_camp._detected_camp_names() == names1
