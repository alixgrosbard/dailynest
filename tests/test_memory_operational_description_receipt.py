"""Contract tests for source-backed operational descriptions in memory."""

from database import Database
from briefing_memory import read_memory_snapshot
import oneshot_digest


def _db(tmp_path):
    db = Database(str(tmp_path / "description-receipt.db"))
    owner = db.create_user("verifier@example.com", "verifier-google")
    db.add_child(owner, "Maya")
    return db, owner


def _source(description):
    body = (
        "Pickup is virtual after 3 PM; in-person option requires office "
        "confirmation by September 16."
    )
    return {
        "gmail_id": "mail-1",
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-15 08:00:00",
        "subject": "Pickup update",
        "sender": "school@example.test",
        "body": body,
        "_source_receipt": {
            "kind": "event",
            "item_id": "event-1",
            "source_email_id": "mail-1",
            "source_mailbox_user_id": "mailbox-a",
            "source_subject": "Pickup update",
            "source_sender": "school@example.test",
            "source_quote": "Pickup is virtual after 3 PM",
            "title": "Pickup arrangement",
            "date": "2026-09-16",
            "time": "15:00",
            "child": "Maya",
            "description": description,
        },
    }


def _persist(tmp_path, description):
    db, owner = _db(tmp_path)
    source = _source(description)
    db.add_pending_event(
        event_id="event-1", title="Pickup arrangement",
        start_time="2026-09-16 15:00", description=description,
        child_name="Maya", source_email_id="mail-1",
        source_mailbox_user_id="mailbox-a", source_subject="Pickup update",
        user_id=owner,
    )
    parsed = {"events": [{
        "event_id": "event-1",
        "title": "Pickup arrangement",
        "date": "2026-09-16",
        "time": "3:00 PM",
        "child": "Maya",
        "description": description,
        "source_email_id": "mail-1",
        "gmail_id": "mail-1",
        "source_mailbox_user_id": "mailbox-a",
        "source_subject": "Pickup update",
        "source_sender": "school@example.test",
        "source_quote": "Pickup is virtual after 3 PM",
        "_source_binding_ref": "source-ref",
        "_source_quote_proof": oneshot_digest._SOURCE_QUOTE_PROOF,
        "_source_quote_proof_source": (
            "mail-1", "Pickup update", "school@example.test", "mailbox-a"),
    }]}
    oneshot_digest.apply_writer_state_updates(
        db, owner, parsed, [source], apply_updates=False, memory_receipts=True)
    with db._connection() as conn:
        return read_memory_snapshot(conn, owner, "2026-09-16")


def test_literal_operational_description_is_retained_in_memory_receipt(tmp_path):
    description = (
        "Pickup is virtual after 3 PM; in-person option requires office "
        "confirmation by September 16."
    )
    snapshot = _persist(tmp_path, description)

    fact = next(fact for fact in snapshot["facts"]
                if fact["item_id"] == "event-1")
    assert fact["source"]["stored_receipt"]["description"] == description


def test_paraphrased_operational_description_is_excluded_from_receipt(tmp_path):
    snapshot = _persist(
        tmp_path,
        "Pickup happens online later, but office approval may be needed.",
    )

    fact = next(fact for fact in snapshot["facts"]
                if fact["item_id"] == "event-1")
    assert "description" not in fact["fields"]
    assert "description" not in fact["source"]["stored_receipt"]
