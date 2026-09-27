def _source():
    return {
        "gmail_id": "mail-1",
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-16 09:00:00",
        "subject": "Pickup policy",
        "body": "Pickup policy: Call Maya at the side door.",
    }


def test_memory_prompt_preserves_source_logistics_and_memory_identity():
    import re
    import oneshot_digest

    prompt = oneshot_digest.build_oneshot_prompt(
        {"email": "synthetic@example.com"}, [{"name": "Jack"}],
        [_source()], "2026-09-16", one_brain_override=True,
        memory_snapshot={"owner_id": "u1", "facts": [],
                         "manifest": {"supplied_refs": []}},
    )
    prompt = re.sub(r"\s+", " ", prompt)

    assert "photo request as an action" in prompt
    assert "source-backed kid logistics" in prompt
    assert '"item_id": "exact stored item_id or empty"' in prompt
    assert '"memory_ref": "exact typed memory_ref or empty"' in prompt
    assert '"memory_revision": int' in prompt
    assert not re.search(
        r'Skip\s+"if interested",\s+optional,\s+donate,\s+photos\.', prompt)


def test_memory_prompt_requires_complete_source_obligation_accounting():
    import re
    import oneshot_digest

    prompt = oneshot_digest.build_oneshot_prompt(
        {"email": "synthetic@example.com"}, [{"name": "Jack"}],
        [_source()], "2026-09-16", one_brain_override=True,
        memory_snapshot={"owner_id": "u1", "facts": [],
                         "manifest": {"supplied_refs": []}},
    )
    prompt = re.sub(r"\s+", " ", prompt)

    assert "each distinct household-relevant future obligation" in prompt
    assert "separate deadlines and registration steps" in prompt
    assert "school-day equipment" in prompt
    assert "contact routing" in prompt
    assert "completed confirmations" in prompt
    assert "useful background" in prompt
    assert "concise source-bound event, action, or context proposal" in prompt
    assert "standing weekday pickup or drop-off instruction is context" in prompt
    assert "school is closed that day" in prompt
    assert "Surface practical standing instructions" in prompt
    assert "same response_ref as a new_context_proposals entry" in prompt
    assert "optional services explicitly optional" in prompt


def test_standing_weekday_pickup_cannot_override_same_school_closure():
    import pytest
    from oneshot_digest import _reject_standing_pickup_on_closed_day

    pickup = {
        "title": "School pickup", "date": "2026-09-21 15:10",
        "source_sender": "Teacher <teacher@example.edu>",
        "source_evidence": {"date": "Mondays"},
    }
    closure = {
        "title": "School closed", "date": "2026-09-21",
        "source_sender": "Office <office@example.edu>",
    }
    with pytest.raises(ValueError, match="standing pickup conflicts"):
        _reject_standing_pickup_on_closed_day(
            {"events": [pickup, closure]})

    # A different school or a date explicitly supported by the source
    # cannot be rejected by this narrow weekday-only guard.
    _reject_standing_pickup_on_closed_day({
        "events": [pickup, {**closure,
                            "source_sender": "office@other.edu"}]})
    _reject_standing_pickup_on_closed_day({
        "events": [{**pickup, "source_evidence":
                    {"date": "September 21, 2026"}}, closure]})


def test_new_context_keeps_only_fields_with_strict_source_evidence():
    from briefing_memory import validate_new_context_proposals

    source = _source()
    proposal = {
        "response_ref": "pickup-context",
        "reason": "The current source confirms the pickup instruction.",
        "fields": {"title": "Pickup plan", "instructions": "Call Maya"},
        "source_email_id": source["gmail_id"],
        "source_mailbox_user_id": source["source_mailbox_user_id"],
        "source_timestamp": source["source_timestamp"],
        "evidence_quote": "Call Maya at the side door.",
        "field_quotes": {"instructions": "Call Maya at the side door."},
    }
    result = validate_new_context_proposals(
        {"owner_id": "u1", "facts": [], "manifest": {}}, [proposal],
        [source],
        {"pickup-context": {"context_id": "ctx-1", "decision_key": "key-1"}},
        build_id="build-1", acceptance_time="2026-09-16 12:00:00",
    )

    assert result["rejected"] == []
    assert result["validated"][0]["fields"] == {"instructions": "Call Maya"}
    assert set(result["validated"][0]["evidence_records"]) == {"instructions"}


def test_new_context_rejects_when_no_factual_field_has_source_evidence():
    from briefing_memory import validate_new_context_proposals

    source = _source()
    proposal = {
        "response_ref": "unsupported-context",
        "reason": "The source supports this context.",
        "fields": {"title": "Not in the source"},
        "source_email_id": source["gmail_id"],
        "source_mailbox_user_id": source["source_mailbox_user_id"],
        "source_timestamp": source["source_timestamp"],
        "evidence_quote": "Call Maya at the side door.",
        "field_quotes": {"title": "Not in the source"},
    }
    result = validate_new_context_proposals(
        {"owner_id": "u1", "facts": [], "manifest": {}}, [proposal],
        [source],
        {"unsupported-context": {"context_id": "ctx-2", "decision_key": "key-2"}},
        build_id="build-1", acceptance_time="2026-09-16 12:00:00",
    )

    assert result["validated"] == []
    assert result["rejected"][0]["reason"] == "invalid_evidence_records"


def test_memory_rows_keep_stored_fields_when_model_paraphrases_without_new_mail():
    import oneshot_digest

    fact = {
        "memory_ref": "mem-event", "kind": "event", "item_id": "event-1",
        "revision": 3, "title": "School trip", "child": "Jack",
        "date": "2026-09-20", "time": "09:00", "status": "active",
        "fields": {"description": "Bring the signed form."},
        "source": {"source_id": "mail-1", "source_mailbox_user_id": "mailbox-a"},
    }
    parsed = {"events": [{
        "source_kind": "memory", "_memory_ref": "mem-event",
        "_memory_revision": 3, "_state_item_id": "event-1",
        "title": "Model paraphrase", "date": "2026-09-21",
        "time": "10:00", "child": "Jack", "description": "Wrong detail",
    }], "action_items": []}

    oneshot_digest._bind_typed_memory_rows(parsed, {"facts": [fact]})

    row = parsed["events"][0]
    assert row["title"] == "School trip"
    assert row["date"] == "2026-09-20"
    assert row["time"] == "09:00"
    assert row["description"] == "Bring the signed form."


def test_stored_receipt_round_trip_survives_memory_replay_without_model_proof():
    import oneshot_digest
    from briefing_state import _source_receipt_for_item
    from current_engine_memory_replay import _source_coverage, _trusted_source_receipts

    source = dict(_source(), sender="school@example.com")
    source["_source_receipt"] = {
        "kind": "event", "item_id": "event-1",
        "source_email_id": "mail-1", "source_mailbox_user_id": "mailbox-a",
        "source_subject": source["subject"],
        "source_sender": source["sender"],
        "source_quote": "Call Maya at the side door.",
    }
    target = {"title": "Pickup", "start_time": "2026-09-20T09:00:00",
              "child_name": "Jack", "source_email_id": "mail-1"}
    receipt = _source_receipt_for_item(target, "event", "event-1", source)
    receipt["description"] = "Call Maya at the side door."
    assert receipt["source_mailbox_user_id"] == "mailbox-a"

    parsed = {"events": [{
        "source_kind": "memory", "_memory_ref": "mem-event",
        "_memory_revision": 3, "_state_item_id": "event-1",
        "title": "Model wording", "date": "2026-09-21", "time": "10:00",
        "description": "Model detail",
    }], "action_items": []}
    fact = {"memory_ref": "mem-event", "kind": "event", "item_id": "event-1",
            "revision": 3, "title": "Pickup", "child": "Jack",
            "date": "2026-09-20", "time": "09:00", "status": "active",
            "fields": {}, "source": {"source_id": "mail-1",
            "source_mailbox_user_id": "mailbox-a", "stored_receipt": receipt}}

    snapshot = {"facts": [fact]}
    oneshot_digest._bind_typed_memory_rows(parsed, snapshot)
    # Receipts are trusted only through the pre-provider memory snapshot;
    # the row cannot vouch for its own receipt.
    assert _trusted_source_receipts(parsed, [source]) == []
    receipts = _trusted_source_receipts(
        parsed, [source], memory_snapshot=snapshot)
    coverage = _source_coverage(parsed, [source], receipts)

    assert coverage["status"] == "complete"
    assert coverage["missing"] == []
    assert receipts[0]["source_id"] == "mail-1"
    assert parsed["events"][0]["description"] == "Call Maya at the side door."


def test_receipt_cannot_attach_to_different_persisted_item_content():
    from briefing_state import _source_receipt_for_item

    source = dict(_source(), sender="school@example.com")
    source["_source_receipt"] = {
        "kind": "event", "item_id": "event-1", "source_email_id": "mail-1",
        "source_mailbox_user_id": "mailbox-a", "source_subject": source["subject"],
        "source_sender": source["sender"],
        "source_quote": "Call Maya at the side door.", "title": "Other event",
    }
    target = {"title": "Pickup", "start_time": "2026-09-20T09:00:00",
              "child_name": "Jack", "source_email_id": "mail-1"}

    assert _source_receipt_for_item(target, "event", "event-1", source) is None


def test_post_persist_state_receipts_round_trip_event_and_action(temp_db):
    import copy
    import json
    import oneshot_digest
    from briefing_memory import read_memory_snapshot
    from current_engine_memory_replay import _source_coverage, _trusted_source_receipts

    user_id = temp_db.create_user("receipt@example.com", "receipt-google")
    source = {
        "gmail_id": "mail-receipt", "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-16 09:00:00", "subject": "Family plan",
        "sender": "school@example.com",
        "body": "Pickup is at 9 AM. Bring the signed form.",
    }
    temp_db.add_pending_event(
        event_id="event-receipt", title="Pickup", start_time="2026-09-20 09:00:00",
        description="Pickup is at 9 AM.", child_name="Jack",
        source_email_id=source["gmail_id"], source_mailbox_user_id="mailbox-a",
        source_subject=source["subject"], user_id=user_id)
    temp_db.add_action_item(
        item_id="action-receipt", task="Bring the signed form", user_id=user_id,
        deadline="2026-09-20", child_name="Jack",
        source_email_id=source["gmail_id"], source_mailbox_user_id="mailbox-a",
        source_subject=source["subject"])
    proof = oneshot_digest._SOURCE_QUOTE_PROOF
    parsed = {"events": [{
        "event_id": "event-receipt", "title": "Pickup", "date": "2026-09-20",
        "time": "09:00", "child": "Jack", "source_kind": "email",
        "source_email_id": source["gmail_id"], "gmail_id": source["gmail_id"],
        "source_mailbox_user_id": "mailbox-a", "source_subject": source["subject"],
        "source_sender": source["sender"],
        "description": "Pickup is at 9 AM.",
        "source_quote": "Pickup is at 9 AM.", "_source_binding_ref": source["gmail_id"],
        "_source_quote_proof": proof,
        "_source_quote_proof_source": (source["gmail_id"], source["subject"],
                                        source["sender"], "mailbox-a"),
    }], "action_items": [{
        "_action_id": "action-receipt", "task": "Bring the signed form",
        "deadline": "2026-09-20", "child": "Jack", "source_kind": "email",
        "description": "Bring the signed form.",
        "source_email_id": source["gmail_id"], "gmail_id": source["gmail_id"],
        "source_mailbox_user_id": "mailbox-a", "source_subject": source["subject"],
        "source_sender": source["sender"],
        "source_quote": "Bring the signed form.", "_source_binding_ref": source["gmail_id"],
        "_source_quote_proof": proof,
        "_source_quote_proof_source": (source["gmail_id"], source["subject"],
                                        source["sender"], "mailbox-a"),
    }]}

    oneshot_digest.apply_writer_state_updates(
        temp_db, user_id, parsed, [source], apply_updates=False,
        memory_receipts=True)
    with temp_db._connection() as conn:
        snapshot = read_memory_snapshot(conn, user_id, "2026-09-17")
        state_rows = conn.execute(
            "SELECT item_kind, provenance_json FROM briefing_item_state "
            "WHERE user_id=? ORDER BY item_kind", (user_id,)).fetchall()
    assert len(state_rows) == 2
    assert all('"source_receipt"' in row[1] for row in state_rows), state_rows

    day_two = {"events": [{
        "source_kind": "memory", "_memory_ref": next(
            f["memory_ref"] for f in snapshot["facts"] if f["kind"] == "event"),
        "_memory_revision": next(
            f["revision"] for f in snapshot["facts"] if f["kind"] == "event"),
        "_state_item_id": "event-receipt", "title": "Model event",
        "date": "2026-09-21", "time": "10:00",
    }], "action_items": [{
        "source_kind": "memory", "_memory_ref": next(
            f["memory_ref"] for f in snapshot["facts"] if f["kind"] == "action"),
        "_memory_revision": next(
            f["revision"] for f in snapshot["facts"] if f["kind"] == "action"),
        "_state_item_id": "action-receipt", "task": "Model action",
        "deadline": "2026-09-21",
        "description": "Model action detail",
    }]}
    oneshot_digest._bind_typed_memory_rows(day_two, snapshot)
    json.dumps(day_two)
    receipts = _trusted_source_receipts(
        day_two, [source], memory_snapshot=snapshot)
    coverage = _source_coverage(day_two, [source], receipts)
    assert coverage["status"] == "complete"
    assert len(receipts) == 2
    assert day_two["action_items"][0]["description"] == "Bring the signed form."
    copied_pregraded = copy.deepcopy(day_two)
    assert (copied_pregraded["action_items"][0]["_memory_receipt_proof"] is not
            oneshot_digest._STORED_MEMORY_RECEIPT_PROOF)
    oneshot_digest._bind_typed_memory_rows(copied_pregraded, snapshot)
    assert (copied_pregraded["action_items"][0]["_memory_receipt_proof"] is
            oneshot_digest._STORED_MEMORY_RECEIPT_PROOF)

    # Action controls do not store a sender column. Reusing the exact action
    # must keep the sender proved by the immutable memory receipt.
    day_two["action_items"][0]["_state_id_accepted"] = True
    persisted = oneshot_digest.persist_one_brain_letter(
        temp_db, user_id, day_two, "https://dailynest.io")
    assert persisted["action_items"][0]["source_sender"] == source["sender"]
    assert _source_coverage(
        persisted, [source], _trusted_source_receipts(
            persisted, [source], memory_snapshot=snapshot))["status"] == "complete"
    # A later control fold can clear an action sender because the action table
    # has no sender column. Restore it only from the already bound receipt.
    sender_cleared = {"events": day_two["events"], "action_items": [
        dict(day_two["action_items"][0])]}
    sender_cleared["action_items"][0]["source_sender"] = ""
    restored = oneshot_digest.persist_one_brain_letter(
        temp_db, user_id, sender_cleared, "https://dailynest.io")
    assert restored["action_items"][0]["source_sender"] == source["sender"]
    assert _source_coverage(restored, [source], _trusted_source_receipts(
        restored, [source], memory_snapshot=snapshot))["status"] == "complete"
    changed_subject = {"events": day_two["events"], "action_items": [
        dict(sender_cleared["action_items"][0])]}
    changed_subject["action_items"][0]["source_subject"] = "Different source"
    mismatched = oneshot_digest.persist_one_brain_letter(
        temp_db, user_id, changed_subject, "https://dailynest.io")
    assert mismatched["action_items"][0]["source_sender"] == ""
    copied = copy.deepcopy(day_two)
    copied["action_items"][0]["_memory_receipt_proof"] = "claimed-proof"
    unproved = oneshot_digest.persist_one_brain_letter(
        temp_db, user_id, copied, "https://dailynest.io")
    assert unproved["action_items"][0]["source_sender"] == ""


def test_dense_memory_chunks_keep_full_window_source_refs(monkeypatch):
    from current_engine_memory_replay import (
        _ProviderDouble, _source_coverage, _trusted_source_receipts)
    from oneshot_digest import _brief_gathered
    from oneshot_source_binding import build_registry

    monkeypatch.setenv("BRIEF_CHUNK_WORKERS", "1")
    user = {"email": "synthetic-proof@example.com",
            "timezone": "America/New_York"}
    phrases = (
        "Bring the form tomorrow.", "Pay the class deposit.",
        "Sign the permission slip.", "Buy new running shoes.",
        "Email the volunteer coordinator.")
    sources = [{
        "gmail_id": f"mail-{index}", "source_mailbox_user_id": "test-mailbox",
        "subject": f"Notice {index}", "sender": "synthetic@example.com",
        "source_timestamp": "2026-09-16 09:00:00",
        "body": phrase + " Other school details." * 300,
    } for index, phrase in enumerate(phrases)]

    def payload(attempt, _call):
        chunk = sources[(attempt - 1) * 2:attempt * 2]
        registry = build_registry(chunk, user["email"],
                                  mailbox_user_id="test-user")
        groups = []
        for entry in registry.entries:
            index = int(entry.root_gmail_id.rsplit("-", 1)[1])
            groups.append({
                "source_ref": entry.source_ref, "events": [],
                "action_items": [{
                    "task": phrases[index], "description": phrases[index],
                    "deadline": None, "child": "Sam", "urgency": "medium",
                    "source_quote": phrases[index],
                    "source_evidence": {"identity": phrases[index],
                                        "date": "", "time": ""},
                }],
            })
        return {
            "summary": "Synthetic", "events": [], "action_items": [],
            "source_groups": groups, "schedule_changes": [],
            "items_to_bring": [], "coming_up": [], "ignored_email_nums": [],
            "memory_decisions": {"reviewed_refs": [], "mutations": []},
            "new_context_proposals": [],
        }

    client = _ProviderDouble(payload)
    snapshot = {"facts": []}
    parsed = _brief_gathered(
        user, [{"name": "Sam"}], sources, "2026-09-16", client,
        "grok-4.6", "test-user", remember_block="",
        caller="synthetic-source-rebase", one_brain=True,
        require_all=True, memory_snapshot=snapshot)
    receipts = _trusted_source_receipts(
        parsed, sources, memory_snapshot=snapshot)
    assert len(client.calls) == 3
    assert len(parsed["action_items"]) == len(receipts) == 5
    assert _source_coverage(parsed, sources, receipts)["status"] == "complete"


def test_receipt_registration_stays_off_for_ordinary_calls(temp_db):
    import oneshot_digest

    user_id = temp_db.create_user("ordinary@example.com", "ordinary-google")
    source = {"gmail_id": "mail-ordinary", "source_mailbox_user_id": "mailbox-a",
              "source_timestamp": "2026-09-16 09:00:00", "subject": "Plan",
              "sender": "school@example.com", "body": "Pickup is at 9 AM."}
    temp_db.add_pending_event(
        event_id="ordinary-event", title="Pickup", start_time="2026-09-20 09:00:00",
        child_name="Jack", source_email_id=source["gmail_id"],
        source_mailbox_user_id="mailbox-a", source_subject="Plan", user_id=user_id)
    proof = oneshot_digest._SOURCE_QUOTE_PROOF
    row = {"event_id": "ordinary-event", "title": "Pickup", "date": "2026-09-20",
           "time": "09:00", "source_email_id": source["gmail_id"],
           "gmail_id": source["gmail_id"], "source_mailbox_user_id": "mailbox-a",
           "source_subject": "Plan", "source_sender": source["sender"],
           "source_quote": "Pickup is at 9 AM.", "_source_binding_ref": source["gmail_id"],
           "_source_quote_proof": proof,
           "_source_quote_proof_source": (source["gmail_id"], "Plan",
                                           source["sender"], "mailbox-a")}
    oneshot_digest.apply_writer_state_updates(
        temp_db, user_id, {"events": [row], "action_items": []}, [source],
        apply_updates=False)
    with temp_db._connection() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM briefing_item_state WHERE user_id=?",
            (user_id,)).fetchone()[0]
    assert count == 0


def test_original_source_receipt_accepts_a_matching_display_time_range():
    from briefing_state import _source_receipt_for_item

    source = {
        "gmail_id": "mail-range", "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-16 09:00:00", "subject": "Open house",
        "sender": "school@example.com",
        "body": "Open house runs from 6:00pm to 8:00pm.",
        "_source_receipt": {
            "kind": "event", "item_id": "event-range",
            "source_email_id": "mail-range",
            "source_mailbox_user_id": "mailbox-a",
            "source_subject": "Open house",
            "source_sender": "school@example.com",
            "source_quote": "Open house runs from 6:00pm to 8:00pm.",
            "title": "Open house", "date": "2026-09-20",
            "time": "6:00pm–8:00pm", "child": "Jack",
        },
    }
    target = {
        "title": "Open house", "start_time": "2026-09-20 18:00:00",
        "child_name": "Jack", "description": "",
    }
    assert _source_receipt_for_item(
        target, "event", "event-range", source)["time"] == "18:00"
    source["_source_receipt"]["time"] = "7:00pm–8:00pm"
    assert _source_receipt_for_item(target, "event", "event-range", source) is None


def test_saved_memory_items_generate_exact_signed_urls_and_fail_closed(temp_db, monkeypatch):
    from urllib.parse import parse_qs, urlparse

    import digest_sender
    from source_email_links import verify_item_email_token

    monkeypatch.setenv("SECRET_KEY", "task-only-link-secret")
    owner = temp_db.create_user("link-owner@example.com", "link-owner-google")
    partner = temp_db.create_user("link-partner@example.com", "link-partner-google")
    outsider = temp_db.create_user("link-outsider@example.com", "link-outsider-google")
    temp_db.update_user(partner, household_id=temp_db.get_user(owner)["household_id"],
                        role="partner")
    source = "a" * 32
    event_id = "event-link-proof"
    action_id = "action-link-proof"
    temp_db.add_pending_event(
        event_id=event_id, title="School pickup", start_time="2026-09-20 09:00:00",
        child_name="Jack", source_email_id=source,
        source_mailbox_user_id=partner, source_subject="Pickup plan", user_id=owner)
    temp_db.add_action_item(
        item_id=action_id, task="Bring the form", user_id=owner,
        deadline="2026-09-20", child_name="Jack", source_email_id=source,
        source_mailbox_user_id=partner, source_subject="Pickup plan")
    sender = digest_sender.DigestSender(None, "https://dailynest.test", temp_db, owner)
    event = temp_db.get_pending_event(event_id)
    action = temp_db.get_action_item(action_id)
    event_url = sender._v2_source_url(source, item=event)
    action_url = sender._v2_source_url(source, item=action)

    for kind, item_id, url in (("event", event_id, event_url),
                               ("action", action_id, action_url)):
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        assert parsed.path.endswith(f"/email/item/{kind}/{item_id}")
        assert verify_item_email_token(owner, kind, item_id, source,
                                       query["t"][0])
        tampered = query["t"][0][:-1] + (
            "0" if query["t"][0][-1] != "0" else "1")
        assert not verify_item_email_token(owner, kind, item_id, source, tampered)

    wrong_owner = digest_sender.DigestSender(
        None, "https://dailynest.test", temp_db, outsider)
    assert wrong_owner._v2_source_url(source, item=event) == ""
    assert wrong_owner._v2_source_url(source, item=action) == ""
    with temp_db._connection() as conn:
        conn.execute("UPDATE pending_events SET source_mailbox_user_id=? "
                     "WHERE event_id=?", (outsider, event_id))
        conn.execute("UPDATE action_items SET source_mailbox_user_id=? "
                     "WHERE item_id=?", (outsider, action_id))
    assert sender._v2_source_url(source, item=temp_db.get_pending_event(event_id)) == ""
    assert sender._v2_source_url(source, item=temp_db.get_action_item(action_id)) == ""
