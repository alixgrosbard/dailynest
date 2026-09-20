from briefing_memory import validate_new_context_proposals
from oneshot_digest import (
    _SOURCE_QUOTE_PROOF,
    _derive_verified_pre_event_deadlines,
    _stamp_implied_action_deadlines,
)


def test_childcare_registration_rsvp_does_not_guess_event_day_as_deadline():
    parsed = {
        "events": [{
            "title": "Childcare registration event",
            "date": "2026-09-24",
        }],
        "action_items": [{
            "task": "RSVP for childcare registration",
            "deadline": None,
        }],
    }

    _stamp_implied_action_deadlines(parsed)

    assert parsed["action_items"][0]["deadline"] is None


def test_verified_two_day_childcare_cutoff_precedes_event_day():
    parsed = {
        "events": [{"title": "Childcare registration event",
                    "date": "2026-09-24"}],
        "action_items": [{
            "task": "RSVP for childcare registration",
            "deadline": "2026-09-24",
            "related_event_date": "2026-09-24",
            "source_quote": "Register at least two days before the event.",
            "source_evidence": {"date": "Thursday 9/24"},
            "_source_quote_proof": _SOURCE_QUOTE_PROOF,
        }],
    }

    _derive_verified_pre_event_deadlines(parsed)

    assert parsed["action_items"][0]["deadline"] == "2026-09-22"


def test_date_only_childcare_evidence_clears_event_day_guess():
    parsed = {
        "events": [{"title": "Childcare registration event",
                    "date": "2026-09-24"}],
        "action_items": [{
            "task": "RSVP for childcare",
            "deadline": "2026-09-24",
            "related_event_date": "2026-09-24",
            "source_quote": "",
            "source_evidence": {
                "identity": "RSVP for childcare",
                "date": "Thursday 9/24",
            },
            "_source_quote_proof": _SOURCE_QUOTE_PROOF,
        }],
    }

    _derive_verified_pre_event_deadlines(parsed)

    assert parsed["action_items"][0]["deadline"] is None


def test_context_type_without_a_factual_field_is_not_admitted():
    source = {
        "gmail_id": "mail-1",
        "source_mailbox_user_id": "mailbox-1",
        "source_timestamp": "2026-09-13 09:00:00",
        "body": "The program is Pre-K.",
    }
    proposal = {
        "response_ref": "generic-only",
        "reason": "Remember this.",
        "fields": {"context_type": "policy"},
        "source_email_id": "mail-1",
        "source_mailbox_user_id": "mailbox-1",
        "source_timestamp": "2026-09-13 09:00:00",
        "evidence_quote": source["body"],
    }

    result = validate_new_context_proposals(
        {"owner_id": "owner-1"}, [proposal], [source],
        {"generic-only": {"context_id": "ctx-1",
                           "decision_key": "decision-1",
                           "owner_id": "owner-1", "kind": "context",
                           "revision": 0, "status": "active",
                           "lifecycle_status": "active"}},
        build_id="build-1", acceptance_time="2026-09-15 12:00:00")

    assert result["validated"] == []
    assert result["rejected"][0]["reason"] == "invalid_evidence_records"


def test_paraphrased_pickup_keeps_exact_source_words():
    source = {
        "gmail_id": "mail-2",
        "source_mailbox_user_id": "mailbox-2",
        "source_timestamp": "2026-09-13 09:00:00",
        "body": "Aunt Maya may pick up Jack at the side door on Mondays.",
    }
    quote = source["body"]
    proposal = {
        "response_ref": "pickup",
        "reason": "Remember pickup.",
        "fields": {"context_type": "pickup", "instructions":
                    "Maya handles Monday pickup."},
        "source_email_id": "mail-2",
        "source_mailbox_user_id": "mailbox-2",
        "source_timestamp": source["source_timestamp"],
        "evidence_quote": quote,
        "evidence_records": {"instructions": quote},
    }
    result = validate_new_context_proposals(
        {"owner_id": "owner-2"}, [proposal], [source],
        {"pickup": {"context_id": "ctx-2", "decision_key": "decision-2",
                     "owner_id": "owner-2", "kind": "context", "revision": 0,
                     "status": "active", "lifecycle_status": "active"}},
        build_id="build-2", acceptance_time="2026-09-15 12:00:00")

    assert result["validated"][0]["fields"]["instructions"] == quote
