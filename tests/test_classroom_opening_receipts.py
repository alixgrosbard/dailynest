"""Durable delivery receipts for once-only classroom openings."""

import sqlite3

import pytest

from classroom_opening import receipt_marker
from database import Database


KEY_A = "a" * 64
KEY_B = "b" * 64


@pytest.fixture
def db(tmp_path):
    return Database(str(tmp_path / "receipts.db"))


def _log(db, user_id, *keys):
    content = "<html>" + "".join(receipt_marker(key) for key in keys) + "</html>"
    return db.log_digest(1, len(keys), content, user_id=user_id)


def test_log_digest_records_only_requested_receipts_for_same_user(db):
    _log(db, "parent-a", KEY_A)

    assert db.get_classroom_opening_receipts(
        "parent-a", [KEY_A, KEY_B]) == {KEY_A}
    assert db.get_classroom_opening_receipts("parent-b", [KEY_A]) == set()


def test_duplicate_delivery_receipts_are_idempotent(db):
    _log(db, "parent-a", KEY_A)
    _log(db, "parent-a", KEY_A)

    assert db.get_classroom_opening_receipts("parent-a", [KEY_A]) == {KEY_A}
    with db._connection() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM classroom_opening_receipts"
        ).fetchone()[0]
    assert count == 1


def test_history_cleanup_does_not_remove_delivery_receipts(db):
    history_id = _log(db, "parent-a", KEY_A)
    with db._connection() as conn:
        conn.execute(
            "UPDATE digest_history SET sent_at = datetime('now', '-60 days') "
            "WHERE id = ?", (history_id,))

    db.cleanup_old_records(days=30, user_id="parent-a")

    assert db.get_classroom_opening_receipts("parent-a", [KEY_A]) == {KEY_A}
    assert db.get_user_digest_history("parent-a") == []


def test_receipt_failure_rolls_back_digest_history(db):
    with db._connection() as conn:
        conn.execute(
            "CREATE TRIGGER reject_classroom_receipt BEFORE INSERT ON "
            "classroom_opening_receipts BEGIN SELECT RAISE(ABORT, 'receipt failed'); END"
        )

    with pytest.raises(sqlite3.IntegrityError, match="receipt failed"):
        _log(db, "parent-a", KEY_A)

    with db._connection() as conn:
        count = conn.execute("SELECT COUNT(*) FROM digest_history").fetchone()[0]
    assert count == 0


def test_receipt_lookup_is_bounded_and_ignores_invalid_keys(db):
    _log(db, "parent-a", KEY_A)

    assert db.get_classroom_opening_receipts(
        "parent-a", [KEY_A, KEY_A, "not-a-key", "B" * 64]) == {KEY_A}
    assert db.get_classroom_opening_receipts("parent-a", []) == set()


def test_account_deletion_removes_classroom_receipts(db):
    uid = db.create_user('delete@example.com', 'g-delete', 'Delete')
    _log(db, uid, KEY_A)
    assert db.delete_user(uid) is True
    assert db.get_classroom_opening_receipts(uid, [KEY_A]) == set()
