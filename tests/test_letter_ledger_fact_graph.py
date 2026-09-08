from datetime import datetime, timedelta, timezone
import json

from letter_ledger_journal import Journal
from letter_ledger_sources import SourceEnvelope, stable_source_id
from letter_ledger_writer import (
    apply_writer_response, build_writer_prompt, replay_no_fact_decisions,
    validate_writer_response,
)


NOW = datetime(2026, 9, 7, 12, tzinfo=timezone.utc)


def source(number, body, title="School update"):
    family = f"thread-{number}"
    return SourceEnvelope(
        source_id=stable_source_id(family, "gmail", str(number), body),
        source_family_id=family, parent_source_id=None,
        household_id="hh", account_user_id="u", kind="gmail",
        observed_at=NOW, source_date=None, title=title, body=body,
        gmail_id=f"m{number}", thread_id=family,
        source_url=f"https://mail.google.com/mail/u/0/#inbox/m{number}",
        content_digest="", extraction_status="extracted",
        extractor_version="gmail-v1", metadata={},
    )


def add_fact(source_id, *, title="First day of school", child="Mecca",
             date="2026-09-10", operation="add_fact"):
    day = int(date.rsplit("-", 1)[-1])
    return {
        "operation": operation,
        "source_ids": [source_id],
        "evidence_quotes": {"title": title, "child": child,
                            "date": f"September {day}"},
        "fact": {"fact_type": "event", "title": title, "child": child},
        "occurrences": [{"date": date, "time": None, "location": None}],
        "source_complete": True,
    }


def test_unaddressed_or_invalid_source_stays_pending(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    first = source(1, "First day of school is September 10 for Mecca")
    second = source(2, "Picture retake is October 4")
    journal.journal_sources([first, second])
    journal.claim_batch(40, NOW)
    response = [add_fact(first.source_id)]
    result = apply_writer_response(
        journal, response, [first, second], NOW,
        writer_model="model", prompt_version="p1", schema_version="s1")
    assert result["applied"] == 1
    assert journal.queue_status(first.source_id) == "completed"
    assert journal.queue_status(second.source_id) == "pending"
    assert json.loads(journal.decision_rows()[0]["linked_fact_ids"])
    assert json.loads(journal.decision_rows()[0]["linked_occurrence_ids"])

    bad = add_fact(second.source_id)
    bad["evidence_quotes"]["title"] = "Quote not present"
    result = apply_writer_response(
        journal, [bad], [second], NOW, writer_model="model",
        prompt_version="p1", schema_version="s1")
    assert result["rejected"] == 1
    assert journal.queue_status(second.source_id) == "pending"


def test_one_invalid_operation_keeps_source_replayable_after_valid_fact(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "Field Day is September 15")
    journal.journal_sources([item])
    journal.claim_batch(1, NOW)
    good = add_fact(item.source_id, title="Field Day", child="",
                    date="2026-09-15")
    bad = add_fact(item.source_id, title="Picture Day", child="",
                   date="2026-09-15")
    result = apply_writer_response(
        journal, [good, bad], [item], NOW, writer_model="m",
        prompt_version="p", schema_version="s")
    assert result["applied"] == 1
    assert result["rejected"] == 1
    assert journal.queue_status(item.source_id) == "pending"
    assert [row["title"] for row in journal.fact_rows()] == ["Field Day"]


def test_no_relevant_decision_is_versioned_and_replayable(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "Nordstrom sale")
    journal.journal_sources([item])
    journal.claim_batch(1, NOW)
    payload = {"operation": "no_relevant_kid_fact", "source_ids": [item.source_id],
               "evidence_quotes": {}, "reason": "adult shopping"}
    apply_writer_response(journal, [payload], [item], NOW,
                          writer_model="m", prompt_version="p1",
                          schema_version="s1")
    decision = journal.decision_rows()[0]
    assert decision["writer_model"] == "m"
    assert decision["prompt_version"] == "p1"
    assert json.loads(decision["payload"])["reason"] == "adult shopping"
    assert replay_no_fact_decisions(journal, "p1", "s1") == 0
    assert replay_no_fact_decisions(journal, "p2", "s1") == 1
    assert journal.queue_status(item.source_id) == "pending"
    journal.claim_batch(1, NOW)
    apply_writer_response(journal, [payload], [item], NOW,
                          writer_model="m", prompt_version="p2",
                          schema_version="s1")
    assert replay_no_fact_decisions(journal, "p2", "s1") == 0


def test_quote_verified_correction_preserves_prior_value(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    first = source(1, "First day of school is September 10 for Mecca")
    newer = source(2, "Correction: First day of school is September 11 for Mecca")
    journal.journal_sources([first, newer])
    journal.claim_batch(1, NOW)
    apply_writer_response(journal, [add_fact(first.source_id)], [first], NOW,
                          writer_model="m", prompt_version="p", schema_version="s")
    fact = journal.fact_rows()[0]
    journal.claim_batch(1, NOW)
    correction = {
        "operation": "correct_field", "source_ids": [newer.source_id],
        "fact_id": fact["fact_id"], "field": "date", "value": "2026-09-11",
        "evidence_quotes": {"date": "September 11"},
    }
    apply_writer_response(journal, [correction], [newer], NOW,
                          writer_model="m", prompt_version="p", schema_version="s")
    evidence = journal.evidence_rows(fact["fact_id"], "date")
    assert evidence[-1]["prior_value"] == "2026-09-10"
    assert journal.occurrence_rows(fact["fact_id"])[0]["date"] == "2026-09-11"


def test_unsupported_child_is_blank_and_code_does_not_replace_it(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "Field Day is September 15")
    journal.journal_sources([item])
    journal.claim_batch(1, NOW)
    op = add_fact(item.source_id, title="Field Day", child="Mecca", date="2026-09-15")
    op["evidence_quotes"].pop("child")
    apply_writer_response(journal, [op], [item], NOW,
                          writer_model="m", prompt_version="p", schema_version="s")
    assert journal.fact_rows()[0]["child"] is None


def test_relationship_targets_exact_occurrence(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    event = source(1, "Rising Ballers first class September 8 at 4:30 PM")
    prep = source(2, "Pack water bottle and sneakers for Rising Ballers September 8")
    journal.journal_sources([event, prep])
    journal.claim_batch(2, NOW)
    apply_writer_response(journal, [
        add_fact(event.source_id, title="Rising Ballers", child="", date="2026-09-08"),
        {**add_fact(prep.source_id, title="Pack water bottle and sneakers", child="", date="2026-09-08"),
         "fact": {"fact_type": "requirement", "title": "Pack water bottle and sneakers", "child": ""}},
    ], [event, prep], NOW, writer_model="m", prompt_version="p", schema_version="s")
    facts = journal.fact_rows()
    event_fact = next(f for f in facts if f["title"] == "Rising Ballers")
    prep_fact = next(f for f in facts if f["title"].startswith("Pack"))
    occurrence = journal.occurrence_rows(event_fact["fact_id"])[0]
    relation = {
        "operation": "relate_fact", "source_ids": [prep.source_id],
        "from_fact_id": prep_fact["fact_id"], "to_fact_id": event_fact["fact_id"],
        "to_occurrence_id": occurrence["occurrence_id"],
        "relationship_type": "requirement",
        "evidence_quotes": {"relationship": "for Rising Ballers September 8"},
    }
    apply_writer_response(journal, [relation], [prep], NOW,
                          writer_model="m", prompt_version="p", schema_version="s")
    assert journal.relationship_rows()[0]["to_occurrence_id"] == occurrence["occurrence_id"]


def test_only_explicit_merge_creates_inspectable_alias(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    one = source(1, "Fall soccer registration opens September 9")
    two = source(2, "Register for fall soccer on September 9")
    journal.journal_sources([one, two])
    journal.claim_batch(2, NOW)
    apply_writer_response(journal, [
        add_fact(one.source_id, title="Fall soccer registration", child="", date="2026-09-09"),
        add_fact(two.source_id, title="Register for fall soccer", child="", date="2026-09-09"),
    ], [one, two], NOW, writer_model="m", prompt_version="p", schema_version="s")
    facts = journal.fact_rows()
    assert len(facts) == 2
    merge = {
        "operation": "merge_true_duplicate", "source_ids": [two.source_id],
        "fact_id": facts[1]["fact_id"], "merged_into": facts[0]["fact_id"],
        "evidence_quotes": {"merge": "Register for fall soccer on September 9"},
    }
    apply_writer_response(journal, [merge], [two], NOW,
                          writer_model="m", prompt_version="p", schema_version="s")
    assert journal.alias_rows() == [{
        "alias_fact_id": facts[1]["fact_id"],
        "merged_into": facts[0]["fact_id"],
        "decision_id": journal.alias_rows()[0]["decision_id"],
        "created_at": journal.alias_rows()[0]["created_at"],
    }]


def test_unrelated_real_quotes_do_not_support_wrong_claim_values(tmp_path):
    item = source(1, "Soccer for Alice on September 8")
    op = add_fact(item.source_id, title="Brain surgery for Bob", child="Bob",
                  date="2030-12-25")
    op["evidence_quotes"] = {
        "title": {"source_id": item.source_id, "quote": "Soccer"},
        "child": {"source_id": item.source_id, "quote": "Alice"},
        "date": {"source_id": item.source_id, "quote": "September 8"},
    }
    valid, errors = validate_writer_response([op], [item])
    assert valid == []
    assert errors[0]["reason"] == "submitted value not supported by quote"


def test_each_occurrence_must_prove_its_own_date():
    item = source(1, "Soccer is September 8. Piano is September 9.")
    op = add_fact(item.source_id, title="Soccer", child="", date="2026-09-08")
    op["occurrences"][0]["evidence_quotes"] = {"date": "September 8"}
    op["occurrences"].append({
        "date": "2026-09-30", "time": None, "location": None,
        "evidence_quotes": {"date": "September 9"},
    })
    valid, errors = validate_writer_response([op], [item])
    assert errors == []
    assert valid[0]["occurrences"][0]["date"] == "2026-09-08"
    assert valid[0]["occurrences"][1]["date"] is None
    assert "date" in valid[0]["validation_removed_fields"]


def test_each_evidence_quote_is_stored_against_its_actual_source(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    footer = source(1, "Unsubscribe")
    actual = source(2, "Fall soccer registration opens September 9")
    journal.journal_sources([footer, actual])
    journal.claim_batch(2, NOW)
    op = add_fact(actual.source_id, title="Fall soccer registration", child="",
                  date="2026-09-09")
    op["source_ids"] = [footer.source_id, actual.source_id]
    op["evidence_quotes"] = {
        "title": {"source_id": actual.source_id,
                  "quote": "Fall soccer registration"},
        "date": {"source_id": actual.source_id, "quote": "September 9"},
    }
    op["source_complete"] = True
    apply_writer_response(journal, [op], [footer, actual], NOW,
                          writer_model="m", prompt_version="p", schema_version="s")
    fact_id = journal.fact_rows()[0]["fact_id"]
    evidence = journal.evidence_rows(fact_id)
    assert {row["source_id"] for row in evidence} == {actual.source_id}
    assert all(row["quote"] in actual.body for row in evidence)


def test_repeated_add_on_later_run_is_idempotent(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "Field Day is September 15")
    journal.journal_sources([item])
    op = add_fact(item.source_id, title="Field Day", child="", date="2026-09-15")
    op["source_complete"] = True
    for when in (NOW, NOW.replace(hour=13)):
        journal.requeue_source(item.source_id)
        journal.claim_batch(1, when)
        result = apply_writer_response(journal, [op], [item], when,
                                       writer_model="m", prompt_version="p",
                                       schema_version="s")
        assert result["rejected"] == 0
    assert len(journal.fact_rows()) == 1
    assert len(journal.decision_rows()) == 1


def test_ambiguous_occurrence_correction_is_rejected_and_replayable(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "Soccer September 8 and September 15")
    journal.journal_sources([item])
    journal.claim_batch(1, NOW)
    op = add_fact(item.source_id, title="Soccer", child="", date="2026-09-08")
    op["occurrences"].append({
        "date": "2026-09-15", "time": None, "location": None,
        "evidence_quotes": {"date": "September 15"},
    })
    op["source_complete"] = True
    apply_writer_response(journal, [op], [item], NOW, writer_model="m",
                          prompt_version="p", schema_version="s")
    fact_id = journal.fact_rows()[0]["fact_id"]
    journal.requeue_source(item.source_id)
    journal.claim_batch(1, NOW)
    correction = {"operation": "correct_field", "source_ids": [item.source_id],
                  "fact_id": fact_id, "field": "date", "value": "2026-09-16",
                  "evidence_quotes": {"date": "September 15"},
                  "source_complete": True}
    result = apply_writer_response(journal, [correction], [item], NOW,
                                   writer_model="m", prompt_version="p",
                                   schema_version="s")
    assert result["rejected"] == 1
    assert journal.queue_status(item.source_id) == "pending"
    assert {row["date"] for row in journal.occurrence_rows(fact_id)} == {
        "2026-09-08", "2026-09-15"}


def test_positive_fact_does_not_complete_source_without_writer_coverage(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "Field Day September 15. Bring purple sneakers.")
    journal.journal_sources([item])
    journal.claim_batch(1, NOW)
    op = add_fact(item.source_id, title="Field Day", child="", date="2026-09-15")
    op["source_complete"] = False
    apply_writer_response(journal, [op], [item], NOW, writer_model="m",
                          prompt_version="p", schema_version="s")
    assert journal.queue_status(item.source_id) == "pending"
    assert [row["title"] for row in journal.fact_rows()] == ["Field Day"]


def test_temporary_ids_resolve_for_same_response_relationship(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "Soccer September 15. Bring purple sneakers for soccer.")
    journal.journal_sources([item])
    journal.claim_batch(1, NOW)
    event = add_fact(item.source_id, title="Soccer", child="", date="2026-09-15")
    event["temp_id"] = "new_event"
    prep = add_fact(item.source_id, title="Bring purple sneakers", child="",
                    date="2026-09-15")
    prep["fact"]["fact_type"] = "requirement"
    prep["temp_id"] = "new_prep"
    relation = {"operation": "relate_fact", "source_ids": [item.source_id],
                "from_fact_id": "$new_prep", "to_fact_id": "$new_event",
                "to_occurrence_id": "$new_event:0",
                "relationship_type": "requirement",
                "evidence_quotes": {"relationship": "for soccer"},
                "source_complete": True}
    result = apply_writer_response(journal, [event, prep, relation], [item], NOW,
                                   writer_model="m", prompt_version="p",
                                   schema_version="s")
    assert result["rejected"] == 0
    assert len(journal.relationship_rows()) == 1


def test_merge_cycle_is_rejected(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "Soccer registration September 15")
    other = source(2, "Soccer sign-up September 15")
    journal.journal_sources([item, other])
    journal.claim_batch(2, NOW)
    apply_writer_response(journal, [
        add_fact(item.source_id, title="Soccer registration", child="", date="2026-09-15"),
        add_fact(other.source_id, title="Soccer sign-up", child="", date="2026-09-15"),
    ], [item, other], NOW, writer_model="m", prompt_version="p", schema_version="s")
    first, second = [row["fact_id"] for row in journal.fact_rows()]
    merge = {"operation": "merge_true_duplicate", "source_ids": [other.source_id],
             "fact_id": second, "merged_into": first,
             "occurrence_map": {}, "evidence_quotes": {"merge": "Soccer sign-up"},
             "source_complete": True}
    apply_writer_response(journal, [merge], [other], NOW, writer_model="m",
                          prompt_version="p", schema_version="s")
    reverse = {**merge, "fact_id": first, "merged_into": second}
    result = apply_writer_response(journal, [reverse], [other], NOW,
                                   writer_model="m", prompt_version="p",
                                   schema_version="s")
    assert result["rejected"] == 1
    assert journal.alias_rows()[0]["merged_into"] == first


def test_writer_prompt_has_household_and_time_context_but_only_open_graph():
    item = source(1, "Dear 2nd Grade Families: half day September 10")
    graph = {"facts": [
        {"fact_id": "open", "visibility": "show", "title": "Half day"},
        {"fact_id": "old", "visibility": "resolved", "title": "Old event"},
    ], "occurrences": [], "relationships": [], "household_context": {
        "as_of": "2026-09-07", "timezone": "America/New_York",
        "children": [{"name": "Lucie", "grade": "2", "school": "ECFS"}],
    }}
    payload = json.loads(build_writer_prompt([item], graph, "p", "s"))
    assert payload["household_context"]["children"][0]["name"] == "Lucie"
    assert [row["fact_id"] for row in payload["open_graph"]["facts"]] == ["open"]
    schemas = payload["contract"]["schemas"]
    assert schemas["add_fact"]["temp_id"] == "temporary response-local id"
    assert schemas["add_fact"]["source_complete"] is True
    assert "add_occurrence" in schemas
    assert "cancel_occurrence" in schemas


def test_no_fact_replays_when_writer_model_changes(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "Nothing relevant")
    journal.journal_sources([item])
    journal.claim_batch(1, NOW)
    operation = {"operation": "no_relevant_kid_fact",
                 "source_ids": [item.source_id], "reason": "adult only",
                 "evidence_quotes": {}}
    apply_writer_response(journal, [operation], [item], NOW,
                          writer_model="old", prompt_version="p",
                          schema_version="s")
    assert replay_no_fact_decisions(journal, "p", "s", "old") == 0
    assert replay_no_fact_decisions(journal, "p", "s", "new") == 1


def test_merge_requires_and_applies_occurrence_relationship_mapping(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    first_source = source(1, "Soccer September 15")
    second_source = source(2, "Soccer practice September 15")
    prep_source = source(3, "Bring sneakers for soccer")
    journal.journal_sources([first_source, second_source, prep_source])
    journal.claim_batch(3, NOW)
    apply_writer_response(journal, [
        add_fact(first_source.source_id, title="Soccer", child="", date="2026-09-15"),
        add_fact(second_source.source_id, title="Soccer practice", child="", date="2026-09-15"),
        {**add_fact(prep_source.source_id, title="Bring sneakers", child="",
                    date="2026-09-15"),
         "fact": {"fact_type": "requirement", "title": "Bring sneakers", "child": ""}},
    ], [first_source, second_source, prep_source], NOW, writer_model="m",
       prompt_version="p", schema_version="s")
    facts = {row["title"]: row["fact_id"] for row in journal.fact_rows()}
    first_occ = journal.occurrence_rows(facts["Soccer"])[0]["occurrence_id"]
    second_occ = journal.occurrence_rows(facts["Soccer practice"])[0]["occurrence_id"]
    prep_occ = journal.occurrence_rows(facts["Bring sneakers"])[0]["occurrence_id"]
    relation = {"operation": "relate_fact", "source_ids": [prep_source.source_id],
                "from_fact_id": facts["Bring sneakers"],
                "from_occurrence_id": prep_occ,
                "to_fact_id": facts["Soccer practice"],
                "to_occurrence_id": second_occ, "relationship_type": "requirement",
                "evidence_quotes": {"relationship": "for soccer"}}
    apply_writer_response(journal, [relation], [prep_source], NOW,
                          writer_model="m", prompt_version="p", schema_version="s")
    merge = {"operation": "merge_true_duplicate",
             "source_ids": [second_source.source_id],
             "fact_id": facts["Soccer practice"], "merged_into": facts["Soccer"],
             "occurrence_map": {second_occ: first_occ},
             "evidence_quotes": {"merge": "Soccer practice"}}
    result = apply_writer_response(journal, [merge], [second_source], NOW,
                                   writer_model="m", prompt_version="p",
                                   schema_version="s")
    assert result["rejected"] == 0
    saved = journal.relationship_rows()[0]
    assert saved["to_fact_id"] == facts["Soccer"]
    assert saved["to_occurrence_id"] == first_occ


def test_writer_can_verify_unique_grade_match_without_literal_child_name():
    item = source(1, "Dear 2nd Grade Families: half day September 10")
    op = add_fact(item.source_id, title="2nd Grade half day", child="Lucie",
                  date="2026-09-10")
    op["evidence_quotes"]["title"] = "2nd Grade Families: half day"
    op["evidence_quotes"]["child"] = {
        "source_id": item.source_id, "quote": "2nd Grade",
        "basis": "unique_grade_match",
    }
    valid, errors = validate_writer_response([op], [item], household_context={
        "children": [{"name": "Lucie", "grade": "2", "school": "ECFS"}]})
    assert errors == []
    assert valid[0]["fact"]["child"] == "Lucie"


def test_later_occurrence_and_single_instance_cancellation_are_durable(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    original = source(1, "Soccer September 8")
    update = source(2, "Soccer also meets September 15")
    cancel = source(3, "Soccer September 15 is cancelled")
    journal.journal_sources([original, update, cancel])
    journal.claim_batch(3, NOW)
    apply_writer_response(journal, [add_fact(
        original.source_id, title="Soccer", child="", date="2026-09-08")],
        [original], NOW, writer_model="m", prompt_version="p", schema_version="s")
    fact_id = journal.fact_rows()[0]["fact_id"]
    add_later = {"operation": "add_occurrence", "source_ids": [update.source_id],
                 "fact_id": fact_id,
                 "occurrence": {"date": "2026-09-15", "time": None,
                                "location": None, "recurrence_rule": None},
                 "evidence_quotes": {"date": "September 15"},
                 "source_complete": True}
    apply_writer_response(journal, [add_later], [update], NOW,
                          writer_model="m", prompt_version="p", schema_version="s")
    later = next(row for row in journal.occurrence_rows(fact_id)
                 if row["date"] == "2026-09-15")
    cancel_one = {"operation": "cancel_occurrence", "source_ids": [cancel.source_id],
                  "fact_id": fact_id, "occurrence_id": later["occurrence_id"],
                  "evidence_quotes": {"cancellation": "September 15 is cancelled"},
                  "source_complete": True}
    apply_writer_response(journal, [cancel_one], [cancel], NOW,
                          writer_model="m", prompt_version="p", schema_version="s")
    rows = journal.occurrence_rows(fact_id)
    assert next(row for row in rows if row["date"] == "2026-09-08")["status"] == "active"
    assert next(row for row in rows if row["date"] == "2026-09-15")["status"] == "cancelled"


def test_older_source_cannot_undo_newer_field_value(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    current = source(1, "Field Day is September 15")
    stale = source(2, "Old notice: Field Day is September 10")
    stale = SourceEnvelope(**{**stale.__dict__,
        "observed_at": NOW - timedelta(days=3)})
    journal.journal_sources([current, stale])
    journal.claim_batch(2, NOW)
    apply_writer_response(journal, [add_fact(
        current.source_id, title="Field Day", child="", date="2026-09-15")],
        [current], NOW, writer_model="m", prompt_version="p", schema_version="s")
    fact_id = journal.fact_rows()[0]["fact_id"]
    occurrence_id = journal.occurrence_rows(fact_id)[0]["occurrence_id"]
    correction = {"operation": "correct_field", "source_ids": [stale.source_id],
                  "fact_id": fact_id, "occurrence_id": occurrence_id,
                  "field": "date", "value": "2026-09-10",
                  "evidence_quotes": {"date": "September 10"},
                  "source_complete": True}
    result = apply_writer_response(journal, [correction], [stale], NOW,
                                   writer_model="m", prompt_version="p",
                                   schema_version="s")
    assert result["rejected"] == 1
    assert journal.occurrence_rows(fact_id)[0]["date"] == "2026-09-15"
