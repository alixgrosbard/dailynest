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
                    "date": "2026-09-24", "source_email_id": "mail-quote",
                    "gmail_id": "mail-quote",
                    "source_mailbox_user_id": "mailbox-quote"}],
        "action_items": [{
            "task": "RSVP for childcare registration",
            "deadline": "2026-09-24",
            "related_event_date": "2026-09-24",
            "source_email_id": "mail-quote",
            "gmail_id": "mail-quote",
            "source_mailbox_user_id": "mailbox-quote",
            "source_quote": "Register at least two days before the event.",
            "source_evidence": {"date": "Thursday 9/24"},
            "_source_quote_proof": _SOURCE_QUOTE_PROOF,
        }],
    }

    _derive_verified_pre_event_deadlines(parsed, [{
        "gmail_id": "mail-quote", "source_mailbox_user_id": "mailbox-quote",
        "body": "Register at least two days before the event.",
    }])

    assert parsed["action_items"][0]["deadline"] == "2026-09-22"


def test_bound_original_source_supplies_interval_when_model_evidence_has_date_only():
    parsed = {
        "events": [{"title": "Childcare registration event",
                    "date": "2026-09-24", "source_email_id": "mail-bound",
                    "gmail_id": "mail-bound",
                    "source_mailbox_user_id": "mailbox-bound"}],
        "action_items": [{
            "task": "RSVP for childcare",
            "deadline": "2026-09-24",
            "related_event_date": "2026-09-24",
            "source_email_id": "mail-bound",
            "gmail_id": "mail-bound",
            "source_mailbox_user_id": "mailbox-bound",
            "source_quote": "",
            "source_evidence": {"identity": "RSVP for childcare",
                                 "date": "Thursday 9/24"},
            "_source_quote_proof": _SOURCE_QUOTE_PROOF,
        }],
    }
    sources = [{
        "gmail_id": "mail-bound",
        "source_mailbox_user_id": "mailbox-bound",
        "body": ("See https://school.example.org/forms/childcare.v2 for details, "
                 "Submit the childcare signup at least two days prior to the event."),
    }]

    _derive_verified_pre_event_deadlines(parsed, sources)

    assert parsed["action_items"][0]["deadline"] == "2026-09-22"


def test_date_only_evidence_binds_unique_source_event_with_clock():
    parsed = {
        "events": [
            {"title": "School pickup", "date": "2026-09-21",
             "source_email_id": "mail-clock", "gmail_id": "mail-clock",
             "source_mailbox_user_id": "mailbox-clock"},
            {"title": "Open School Night", "date": "2026-09-24 18:00",
             "source_email_id": "mail-clock", "gmail_id": "mail-clock",
             "source_mailbox_user_id": "mailbox-clock"},
            {"title": "School meeting", "date": "2026-09-26 11:30",
             "source_email_id": "mail-clock", "gmail_id": "mail-clock",
             "source_mailbox_user_id": "mailbox-clock"},
        ],
        "action_items": [{
            "task": "RSVP for childcare",
            "deadline": "2026-09-24",
            "related_event_date": None,
            "source_email_id": "mail-clock", "gmail_id": "mail-clock",
            "source_mailbox_user_id": "mailbox-clock", "source_quote": "",
            "source_evidence": {"identity": "RSVP for childcare",
                                 "date": "Thursday 9/24"},
            "_source_quote_proof": _SOURCE_QUOTE_PROOF,
        }],
    }
    _derive_verified_pre_event_deadlines(parsed, [{
        "gmail_id": "mail-clock", "source_mailbox_user_id": "mailbox-clock",
        "body": "Childcare registration is due at least two days prior to the event.",
    }])

    assert parsed["action_items"][0]["deadline"] == "2026-09-22"


def test_generic_school_overlap_cannot_choose_unrelated_event_without_date_evidence():
    parsed = {
        "events": [{"title": "School closure", "date": "2026-09-21",
                    "source_email_id": "mail-generic", "gmail_id": "mail-generic",
                    "source_mailbox_user_id": "mailbox-generic"}],
        "action_items": [{
            "task": "RSVP for childcare at school",
            "deadline": "2026-09-24",
            "related_event_date": None,
            "source_email_id": "mail-generic", "gmail_id": "mail-generic",
            "source_mailbox_user_id": "mailbox-generic", "source_quote": "",
            "source_evidence": {"identity": "RSVP for childcare"},
            "_source_quote_proof": _SOURCE_QUOTE_PROOF,
        }],
    }
    _derive_verified_pre_event_deadlines(parsed, [{
        "gmail_id": "mail-generic", "source_mailbox_user_id": "mailbox-generic",
        "body": "Childcare registration is due at least two days prior to the event.",
    }])

    assert parsed["action_items"][0]["deadline"] is None


def test_bound_source_interval_is_fail_closed_for_wrong_source_or_ambiguity():
    def row():
        return {
            "task": "RSVP for childcare", "deadline": "2026-09-24",
            "related_event_date": "2026-09-24", "source_email_id": "mail-bound",
            "gmail_id": "mail-bound", "source_mailbox_user_id": "mailbox-bound",
            "source_quote": "", "source_evidence": {"date": "Thursday 9/24"},
            "_source_quote_proof": _SOURCE_QUOTE_PROOF,
        }
    parsed = {"events": [{"title": "Childcare registration event",
                           "date": "2026-09-24"}], "action_items": [row()]}
    wrong_source = [{"gmail_id": "other", "source_mailbox_user_id": "mailbox-bound",
                     "body": "Submit at least two business days before the event."}]
    _derive_verified_pre_event_deadlines(parsed, wrong_source)
    assert parsed["action_items"][0]["deadline"] is None

    parsed = {"events": [{"title": "Childcare registration event",
                           "date": "2026-09-24"}], "action_items": [row()]}
    ambiguous = [{"gmail_id": "mail-bound", "source_mailbox_user_id": "mailbox-bound",
                  "body": "Submit at least two days prior to the event."},
                 {"gmail_id": "mail-bound", "source_mailbox_user_id": "mailbox-bound",
                  "body": "Submit at least three days prior to the event."}]
    _derive_verified_pre_event_deadlines(parsed, ambiguous)
    assert parsed["action_items"][0]["deadline"] is None


def test_other_rsvp_interval_cannot_supply_childcare_cutoff():
    parsed = {
        "events": [{"title": "Childcare registration event",
                    "date": "2026-09-24"}],
        "action_items": [{
            "task": "RSVP for childcare",
            "deadline": "2026-09-24",
            "related_event_date": "2026-09-24",
            "source_email_id": "mail-mixed",
            "gmail_id": "mail-mixed",
            "source_mailbox_user_id": "mailbox-mixed",
            "source_quote": "",
            "source_evidence": {"identity": "RSVP for childcare",
                                 "date": "Thursday 9/24"},
            "_source_quote_proof": _SOURCE_QUOTE_PROOF,
        }],
    }
    sources = [{
        "gmail_id": "mail-mixed",
        "source_mailbox_user_id": "mailbox-mixed",
        "body": ("Homecoming RSVP is due at least two days prior to the event. "
                 "Childcare RSVP is listed for Thursday 9/24."),
    }]

    _derive_verified_pre_event_deadlines(parsed, sources)

    assert parsed["action_items"][0]["deadline"] is None


def test_url_terminal_period_keeps_unrelated_interval_in_separate_sentence():
    parsed = {
        "events": [{"title": "Childcare registration event",
                    "date": "2026-09-24", "source_email_id": "mail-url",
                    "gmail_id": "mail-url",
                    "source_mailbox_user_id": "mailbox-url"}],
        "action_items": [{
            "task": "RSVP for childcare",
            "deadline": "2026-09-24",
            "related_event_date": "2026-09-24",
            "source_email_id": "mail-url", "gmail_id": "mail-url",
            "source_mailbox_user_id": "mailbox-url", "source_quote": "",
            "source_evidence": {"date": "Thursday 9/24"},
            "_source_quote_proof": _SOURCE_QUOTE_PROOF,
        }],
    }
    _derive_verified_pre_event_deadlines(parsed, [{
        "gmail_id": "mail-url", "source_mailbox_user_id": "mailbox-url",
        "body": ("Childcare details at https://school.example/forms. "
                 "Homecoming RSVP is at least two days prior to the event."),
    }])

    assert parsed["action_items"][0]["deadline"] is None


def test_model_related_date_must_match_bound_event_date():
    parsed = {
        "events": [{"title": "Childcare registration event",
                    "date": "2026-09-25", "source_email_id": "mail-date",
                    "gmail_id": "mail-date",
                    "source_mailbox_user_id": "mailbox-date"}],
        "action_items": [{
            "task": "RSVP for childcare",
            "deadline": "2026-09-24",
            "related_event_date": "2026-09-24",
            "source_email_id": "mail-date", "gmail_id": "mail-date",
            "source_mailbox_user_id": "mailbox-date", "source_quote": "",
            "source_evidence": {"date": "Thursday 9/24"},
            "_source_quote_proof": _SOURCE_QUOTE_PROOF,
        }],
    }
    sources = [{"gmail_id": "mail-date",
                "source_mailbox_user_id": "mailbox-date",
                "body": "Childcare signup is at least two days prior to the event."}]

    _derive_verified_pre_event_deadlines(parsed, sources)

    assert parsed["action_items"][0]["deadline"] is None

def test_date_only_childcare_evidence_clears_event_day_guess():
    parsed = {
        "events": [{"title": "Childcare registration event",
                    "date": "2026-09-24"}],
        "action_items": [{
            "task": "RSVP for childcare",
            "deadline": "2026-09-24",
            "related_event_date": "2026-09-24",
            "source_email_id": "mail-date-only",
            "gmail_id": "mail-date-only",
            "source_mailbox_user_id": "mail-date-only",
            "source_quote": "",
            "source_evidence": {
                "identity": "RSVP for childcare",
                "date": "Thursday 9/24",
            },
            "_source_quote_proof": _SOURCE_QUOTE_PROOF,
        }],
    }

    _derive_verified_pre_event_deadlines(parsed, [{
        "gmail_id": "mail-date-only",
        "source_mailbox_user_id": "mail-date-only",
        "body": "RSVP for childcare is listed for Thursday 9/24.",
    }])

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
