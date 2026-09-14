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


def test_verified_title_quote_keeps_fact_when_model_paraphrase_is_unsupported():
    item = source(1, "School update: Field Day is September 15")
    op = add_fact(item.source_id, title="Outdoor celebration", child="",
                  date="2026-09-15")
    op["evidence_quotes"]["title"] = "School update: Field Day"
    valid, errors = validate_writer_response([op], [item],
                                             {"as_of": "2026-09-07"})
    assert errors == []
    assert valid[0]["fact"]["title"] == "School update: Field Day"
    assert valid[0]["validation_corrected_fields"] == ["title"]


def test_unsupported_optional_fact_field_is_removed_without_rejecting_fact():
    item = source(1, "Field Day is September 15")
    op = add_fact(item.source_id, title="Field Day", child="")
    op["fact"]["fields"] = {"instruction": "Bring a camera"}
    op["evidence_quotes"]["instruction"] = "Field Day"
    valid, errors = validate_writer_response([op], [item])
    assert errors == []
    assert valid[0]["fact"]["fields"] == {}
    assert "instruction" in valid[0]["validation_removed_fields"]


def test_literal_title_fallback_is_idempotent_and_does_not_complete_source(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "School update: Field Day is September 15")
    journal.journal_sources([item])
    op = add_fact(item.source_id, title="Outdoor celebration", child="",
                  date="2026-09-15")
    op["evidence_quotes"]["title"] = "School update: Field Day"
    journal.claim_batch(1, NOW)
    first = apply_writer_response(journal, [op], [item], NOW,
                                  writer_model="m", prompt_version="p",
                                  schema_version="s")
    assert first["applied"] == 1
    assert journal.queue_status(item.source_id) == "pending"
    journal.claim_batch(1, NOW.replace(hour=13))
    second = apply_writer_response(journal, [op], [item], NOW.replace(hour=13),
                                   writer_model="m", prompt_version="p",
                                   schema_version="s")
    assert second["applied"] == 0
    assert len(journal.fact_rows()) == 1


def test_fallback_stays_pending_until_clean_title_correction_completes_source(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "School update: Field Day is September 15")
    journal.journal_sources([item])
    fallback = add_fact(item.source_id, title="Outdoor celebration", child="",
                        date="2026-09-15")
    fallback["evidence_quotes"]["title"] = "School update: Field Day"
    journal.claim_batch(1, NOW)
    first = apply_writer_response(journal, [fallback], [item], NOW,
                                  writer_model="m", prompt_version="p",
                                  schema_version="s")
    assert first["applied"] == 1
    assert journal.queue_status(item.source_id) == "pending"
    fact_id = first["applied_operations"][0]["fact_id"]
    correction = {
        "operation": "correct_field", "source_ids": [item.source_id],
        "fact_id": fact_id, "field": "title",
        "value": "School update: Field Day",
        "evidence_quotes": {"title": "School update: Field Day"},
        "source_complete": True,
    }
    journal.claim_batch(1, NOW.replace(hour=13))
    second = apply_writer_response(journal, [correction], [item],
                                   NOW.replace(hour=13), writer_model="m",
                                   prompt_version="p", schema_version="s")
    assert second["rejected"] == 0
    assert journal.queue_status(item.source_id) == "completed"
    assert journal.fact_rows()[0]["title"] == "School update: Field Day"


def test_malformed_source_ids_do_not_crash_valid_neighbor_batch(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "Field Day September 15")
    journal.journal_sources([item])
    journal.claim_batch(2, NOW)
    good = add_fact(item.source_id, title="Field Day", child="", date="2026-09-15")
    malformed = {"operation": "no_relevant_kid_fact",
                 "source_ids": [{"not": "an id"}], "reason": "bad"}
    result = apply_writer_response(journal, [good, malformed], [item], NOW,
                                   writer_model="m", prompt_version="p",
                                   schema_version="s")
    assert result["applied"] == 1
    assert result["rejected"] == 1
    assert journal.queue_status(item.source_id) == "completed"


def test_declared_bare_temporary_ids_resolve_in_relationships(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "Soccer September 15. Bring cleats.")
    journal.journal_sources([item])
    journal.claim_batch(1, NOW)
    event = add_fact(item.source_id, title="Soccer", child="", date="2026-09-15")
    event["temp_id"] = "tmp_event"
    prep = add_fact(item.source_id, title="Bring cleats", child="", date="2026-09-15")
    prep["temp_id"] = "tmp_prep"
    relation = {
        "operation": "relate_fact", "source_ids": [item.source_id],
        "from_fact_id": "tmp_prep", "to_fact_id": "tmp_event",
        "relationship_type": "preparation",
        "evidence_quotes": {"relationship": "Bring cleats"},
    }
    result = apply_writer_response(journal, [event, prep, relation], [item], NOW,
                                   writer_model="m", prompt_version="p",
                                   schema_version="s")
    assert result["rejected"] == 0
    assert len(journal.relationship_rows()) == 1
    journal.claim_batch(1, NOW.replace(hour=13))
    replay = apply_writer_response(journal, [event, prep, relation], [item],
                                   NOW.replace(hour=13), writer_model="m",
                                   prompt_version="p", schema_version="s")
    assert replay["applied"] == 0
    assert len(journal.fact_rows()) == 2
    assert len(journal.relationship_rows()) == 1


def test_abbreviated_month_dot_binds_year_from_context():
    item = source(1, "Party: Sat. Sep. 19")
    op = add_fact(item.source_id, title="Party", child="", date="2026-09-19")
    op["evidence_quotes"]["date"] = "Sat. Sep. 19"
    valid, errors = validate_writer_response([op], [item],
                                             {"as_of": "2026-09-07"})
    assert errors == []
    assert valid[0]["occurrences"][0]["date"] == "2026-09-19"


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
    merge["occurrence_map"] = {
        journal.occurrence_rows(facts[1]["fact_id"])[0]["occurrence_id"]:
        journal.occurrence_rows(facts[0]["fact_id"])[0]["occurrence_id"]}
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
    assert errors == []
    assert valid[0]["fact"]["title"] == "Soccer"
    assert valid[0]["fact"]["child"] is None
    assert valid[0]["validation_corrected_fields"] == ["title"]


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
             "occurrence_map": {
                 journal.occurrence_rows(second)[0]["occurrence_id"]:
                 journal.occurrence_rows(first)[0]["occurrence_id"]},
             "evidence_quotes": {"merge": "Soccer sign-up"},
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
    assert [row["fact_id"] for row in payload["inactive_graph"]["facts"]] == ["old"]
    assert payload["contract"]["evidence_record"]["source_field"] == "body|title"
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
    item = source(1, "ECFS 2nd Grade Families: half day September 10")
    op = add_fact(item.source_id, title="2nd Grade half day", child="Lucie",
                  date="2026-09-10")
    op["evidence_quotes"]["title"] = "2nd Grade Families: half day"
    op["evidence_quotes"]["child"] = {
        "source_id": item.source_id, "quote": "ECFS 2nd Grade",
        "basis": "household_school_grade_match",
    }
    valid, errors = validate_writer_response([op], [item], household_context={
        "children": [{"name": "Lucie", "grade": "2", "school": "ECFS"}]})
    assert errors == []
    assert valid[0]["fact"]["child"] == "Lucie"


def test_typed_evidence_requires_full_date_time_child_and_location_values():
    item = source(1, "September 18, 2026 at 4 PM for Ann at North Campus")
    op = add_fact(item.source_id, title="September 18, 2026", child="Anna",
                  date="2030-09-08")
    op["evidence_quotes"] = {
        "title": "September 18, 2026", "child": "Ann",
        "date": "September 18, 2026", "time": "4 PM",
        "location": "North",
    }
    op["occurrences"][0].update(time="16:30", location="North Campus West")
    valid, errors = validate_writer_response([op], [item], household_context={
        "as_of": "2026-09-07",
    })
    assert errors == []
    assert valid[0]["fact"]["child"] is None
    occurrence_quotes = valid[0]["occurrences"][0]["evidence_quotes"]
    assert valid[0]["occurrences"][0] == {
        "date": None, "time": None, "location": None, "evidence_quotes": {
            "date": occurrence_quotes["date"],
            "time": occurrence_quotes["time"],
            "location": occurrence_quotes["location"],
        }}
    assert set(valid[0]["validation_removed_fields"]) == {
        "child", "date", "location", "time"}


def test_yearless_date_uses_as_of_year_and_malformed_date_does_not_crash_batch():
    item = source(1, "Field Day is September 8")
    good = add_fact(item.source_id, title="Field Day", child="", date="2026-09-08")
    malformed = add_fact(item.source_id, title="Field Day", child="", date="2026-99-99")
    valid, errors = validate_writer_response(
        [good, malformed], [item], household_context={"as_of": "2026-09-07"})
    assert len(valid) == 2
    assert valid[0]["occurrences"][0]["date"] == "2026-09-08"
    assert valid[1]["occurrences"][0]["date"] is None
    assert "date" in valid[1]["validation_removed_fields"]
    assert errors == []


def test_yearless_date_cannot_claim_a_year_outside_context():
    item = source(1, "Field Day is September 8")
    op = add_fact(item.source_id, title="Field Day", child="", date="2030-09-08")
    valid, errors = validate_writer_response(
        [op], [item], household_context={"as_of": "2026-09-07"})
    assert errors == []
    assert valid[0]["occurrences"][0]["date"] is None


def test_date_year_must_bind_to_the_same_month_day_and_invalid_copy_is_stripped():
    item = source(1, "September 8, 2026; September 10, 2030; typo 2026-99-99")
    wrong_year = add_fact(item.source_id, title="September 8", child="",
                          date="2030-09-08")
    wrong_year["evidence_quotes"]["title"] = "September 8"
    invalid = add_fact(item.source_id, title="typo", child="", date="2026-99-99")
    invalid["evidence_quotes"]["title"] = "typo"
    invalid["evidence_quotes"]["date"] = "2026-99-99"
    valid, errors = validate_writer_response([wrong_year, invalid], [item])
    assert errors == []
    assert [op["occurrences"][0]["date"] for op in valid] == [None, None]


def test_typed_date_and_time_formats_fail_closed_without_losing_valid_forms():
    item = source(1, "ISO 2026-09-08; September 8th, 2026; starts 9:30pm; typo tomorrow whenever")
    for date_quote in ("2026-09-08", "September 8th, 2026"):
        op = add_fact(item.source_id, title="ISO", child="", date="2026-09-08")
        op["evidence_quotes"]["date"] = date_quote
        valid, errors = validate_writer_response([op], [item])
        assert errors == []
        assert valid[0]["occurrences"][0]["date"] == "2026-09-08"
    op = add_fact(item.source_id, title="ISO", child="", date="2026-09-08")
    op["occurrences"][0]["date"] = "tomorrow"
    op["evidence_quotes"]["date"] = "tomorrow"
    op["occurrences"][0]["time"] = "whenever"
    op["evidence_quotes"]["time"] = "whenever"
    valid, errors = validate_writer_response([op], [item])
    assert errors == []
    assert valid[0]["occurrences"][0]["date"] is None
    assert valid[0]["occurrences"][0]["time"] is None


def test_time_am_pm_must_match_the_submitted_24_hour_value():
    item = source(1, "Morning 09:30 PM typo; actual starts 9:30pm")
    wrong = add_fact(item.source_id, title="Morning", child="", date="2026-09-08")
    wrong["occurrences"][0]["time"] = "09:30"
    wrong["evidence_quotes"]["time"] = "09:30 PM"
    right = add_fact(item.source_id, title="actual starts", child="", date="2026-09-08")
    right["occurrences"][0]["time"] = "21:30"
    right["evidence_quotes"]["time"] = "9:30pm"
    valid, errors = validate_writer_response([wrong, right], [item])
    assert errors == []
    assert valid[0]["occurrences"][0]["time"] is None
    assert valid[1]["occurrences"][0]["time"] == "21:30"


def test_calendar_iso_datetime_normalizes_to_household_timezone():
    item = source(1, '{"summary":"Late event","start":{"dateTime":"2026-09-08T00:30:00Z"}}')
    op = add_fact(item.source_id, title="Late event", child="", date="2026-09-07")
    iso = "2026-09-08T00:30:00Z"
    op["evidence_quotes"]["date"] = iso
    op["evidence_quotes"]["time"] = iso
    op["occurrences"][0]["time"] = "20:30"
    valid, errors = validate_writer_response([op], [item], {
        "timezone": "America/New_York", "as_of": "2026-09-07"})
    assert errors == []
    assert valid[0]["occurrences"][0]["date"] == "2026-09-07"
    assert valid[0]["occurrences"][0]["time"] == "20:30"
    wrong = add_fact(item.source_id, title="Late event", child="", date="2026-09-08")
    wrong["evidence_quotes"]["date"] = iso
    wrong["evidence_quotes"]["time"] = iso
    wrong["occurrences"][0]["time"] = "00:30"
    valid, errors = validate_writer_response([wrong], [item], {
        "timezone": "America/New_York", "as_of": "2026-09-07"})
    assert errors == []
    assert valid[0]["occurrences"][0]["date"] is None
    assert valid[0]["occurrences"][0]["time"] is None


def test_time_with_plain_iso_seconds_preserves_minutes():
    item = source(1, "Starts 16:30:00")
    op = add_fact(item.source_id, title="Starts", child="", date="2026-09-08")
    op["occurrences"][0]["time"] = "16:30"
    op["evidence_quotes"]["time"] = "16:30:00"
    valid, errors = validate_writer_response([op], [item])
    assert errors == []
    assert valid[0]["occurrences"][0]["time"] == "16:30"


def test_contextual_child_requires_matching_school_grade_and_unique_roster():
    item = source(1, "OtherSchool 2nd Grade Families: half day September 10")
    op = add_fact(item.source_id, title="2nd Grade half day", child="Lucie",
                  date="2026-09-10")
    op["evidence_quotes"]["title"] = "2nd Grade Families: half day"
    op["evidence_quotes"]["child"] = {
        "source_id": item.source_id, "quote": "OtherSchool 2nd Grade",
        "basis": "household_school_grade_match",
    }
    context = {"as_of": "2026-09-07", "children": [
        {"name": "Lucie", "current_grade": "2", "school": "ECFS"},
    ]}
    valid, errors = validate_writer_response([op], [item], context)
    assert errors == []
    assert valid[0]["fact"]["child"] is None
    assert "child" in valid[0]["validation_removed_fields"]

    twins = {"as_of": "2026-09-07", "children": [
        {"name": "Lucie", "current_grade": "2", "school": "ECFS"},
        {"name": "Vivi", "current_grade": "2", "school": "ECFS"},
    ]}
    item2 = source(2, "ECFS 2nd Grade Families: half day September 10")
    op2 = add_fact(item2.source_id, title="2nd Grade half day", child="Lucie",
                   date="2026-09-10")
    op2["evidence_quotes"]["title"] = "2nd Grade Families: half day"
    op2["evidence_quotes"]["child"] = {
        "source_id": item2.source_id, "quote": "ECFS 2nd Grade",
        "basis": "household_school_grade_match",
    }
    valid, errors = validate_writer_response([op2], [item2], twins)
    assert errors == []
    assert valid[0]["fact"]["child"] is None


def test_contextual_child_rejects_grade_zero_and_child_name_as_basis():
    context = {"as_of": "2026-09-07", "children": [
        {"name": "Lucie", "current_grade": "0", "school": "ECFS"},
    ]}
    for number, body, quote in (
            (1, "ECFS 0 Grade update September 10", "ECFS 0 Grade"),
            (2, "Lucie update September 10", "Lucie")):
        item = source(number, body)
        op = add_fact(item.source_id, title="update", child="Lucie",
                      date="2026-09-10")
        op["evidence_quotes"]["title"] = "update"
        op["evidence_quotes"]["child"] = {
            "source_id": item.source_id, "quote": quote,
            "basis": "household_school_grade_match",
        }
        valid, errors = validate_writer_response([op], [item], context)
        assert errors == []
        assert valid[0]["fact"]["child"] is None


def test_contextual_child_requires_an_explicit_grade_phrase_and_current_year():
    context = {"as_of": "2026-09-07", "school_year": "2026-2027", "children": [
        {"name": "Lucie", "current_grade": "2", "school": "ECFS"},
    ]}
    for number, body, quote in (
            (1, "ECFS notice September 2", "ECFS notice September 2"),
            (2, "ECFS 2nd Grade 2025 notice", "ECFS 2nd Grade 2025")):
        item = source(number, body)
        op = add_fact(item.source_id, title="notice", child="Lucie",
                      date="2026-09-10")
        op["evidence_quotes"]["title"] = "notice"
        op["evidence_quotes"]["child"] = {
            "source_id": item.source_id, "quote": quote,
            "basis": "household_school_grade_match"}
        valid, errors = validate_writer_response([op], [item], context)
        assert errors == []
        assert valid[0]["fact"]["child"] is None


def test_contextual_child_uses_roster_school_year_not_old_source_timestamp():
    context = {"as_of": "2026-09-07", "school_year": "2026-27", "children": [
        {"name": "Lucie", "current_grade": "2", "school": "ECFS",
         "school_year": "2026-27"},
    ]}
    cases = (
        ("ECFS 2nd Grade 2025", False),
        ("ECFS 2nd Grade 2025-26", False),
        ("ECFS 2nd Grade 2026-27", True),
    )
    for number, (quote, accepted) in enumerate(cases, 1):
        item = source(number, f"{quote} notice September 10")
        item = SourceEnvelope(**{**item.__dict__,
            "observed_at": datetime(2025, 9, 1, tzinfo=timezone.utc)})
        op = add_fact(item.source_id, title="notice", child="Lucie",
                      date="2026-09-10")
        op["evidence_quotes"]["title"] = "notice"
        op["evidence_quotes"]["child"] = {
            "source_id": item.source_id, "quote": quote,
            "basis": "household_school_grade_match"}
        valid, errors = validate_writer_response([op], [item], context)
        assert errors == []
        assert (valid[0]["fact"]["child"] == "Lucie") is accepted


def test_correct_field_requires_typed_value_support():
    item = source(1, "Correction: Field Day is September 18, 2026 at 4 PM")
    correction = {
        "operation": "correct_field", "source_ids": [item.source_id],
        "fact_id": "fact", "field": "time", "value": "16:30",
        "evidence_quotes": {"time": "4 PM"},
    }
    valid, errors = validate_writer_response([correction], [item], {
        "as_of": "2026-09-07",
    })
    assert valid == []
    assert errors[0]["reason"] == "submitted value not supported by quote"


def test_evidence_can_explicitly_select_source_title_but_cannot_mix_fields():
    item = source(1, "Body says nothing dated", title="Field Day September 10")
    op = add_fact(item.source_id, title="Field Day", child="", date="2026-09-10")
    op["evidence_quotes"] = {
        "title": {"source_id": item.source_id, "source_field": "title",
                  "quote": "Field Day"},
        "date": {"source_id": item.source_id, "source_field": "title",
                 "quote": "September 10"},
    }
    valid, errors = validate_writer_response([op], [item], {"as_of": "2026-09-07"})
    assert errors == []
    assert valid[0]["evidence_quotes"]["date"]["source_field"] == "title"
    op["evidence_quotes"]["date"]["quote"] = "Field Day Body says"
    valid, errors = validate_writer_response([op], [item], {"as_of": "2026-09-07"})
    assert errors == []
    assert valid[0]["occurrences"][0]["date"] is None
    assert "date" in valid[0]["validation_removed_fields"]


def test_replayed_partial_decision_keeps_source_pending(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "Field Day September 15. Bring shoes.")
    journal.journal_sources([item])
    op = add_fact(item.source_id, title="Field Day", child="", date="2026-09-15")
    op["source_complete"] = False
    for when in (NOW, NOW.replace(hour=13)):
        journal.requeue_source(item.source_id)
        journal.claim_batch(1, when)
        apply_writer_response(journal, [op], [item], when, writer_model="m",
                              prompt_version="p", schema_version="s",
                              household_context={"as_of": "2026-09-07"})
        assert journal.queue_status(item.source_id) == "pending"


def test_string_source_complete_does_not_complete_source(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "Field Day September 15")
    journal.journal_sources([item])
    journal.claim_batch(1, NOW)
    op = add_fact(item.source_id, title="Field Day", child="", date="2026-09-15")
    op["source_complete"] = "false"
    apply_writer_response(journal, [op], [item], NOW, writer_model="m",
                          prompt_version="p", schema_version="s")
    assert journal.queue_status(item.source_id) == "pending"


def test_source_completes_only_after_every_operation_succeeds_cleanly(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "Field Day September 15. Soccer September 16.")
    journal.journal_sources([item])
    journal.claim_batch(1, NOW)
    good = add_fact(item.source_id, title="Field Day", child="", date="2026-09-15")
    good["source_complete"] = True
    stripped = add_fact(item.source_id, title="Soccer", child="", date="2030-09-16")
    stripped["evidence_quotes"]["date"] = "September 16"
    stripped["source_complete"] = True
    result = apply_writer_response(journal, [good, stripped], [item], NOW,
                                   writer_model="m", prompt_version="p",
                                   schema_version="s")
    assert result["rejected"] == 0
    assert journal.queue_status(item.source_id) == "pending"


def test_later_apply_failure_prevents_earlier_terminal_completion(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "Field Day September 15")
    journal.journal_sources([item])
    journal.claim_batch(1, NOW)
    good = add_fact(item.source_id, title="Field Day", child="", date="2026-09-15")
    good["source_complete"] = True
    bad = {"operation": "resolve_fact", "source_ids": [item.source_id],
           "fact_id": "missing", "evidence_quotes": {
               "resolution": "Field Day"}, "source_complete": True}
    result = apply_writer_response(journal, [good, bad], [item], NOW,
                                   writer_model="m", prompt_version="p",
                                   schema_version="s")
    assert result["rejected"] == 1
    assert journal.queue_status(item.source_id) == "pending"


def test_defer_source_never_completes_even_with_true_coverage(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    item = source(1, "Needs another source")
    journal.journal_sources([item])
    journal.claim_batch(1, NOW)
    defer = {"operation": "defer_source", "source_ids": [item.source_id],
             "reason": "waiting", "evidence_quotes": {},
             "source_complete": True}
    apply_writer_response(journal, [defer], [item], NOW, writer_model="m",
                          prompt_version="p", schema_version="s")
    assert journal.queue_status(item.source_id) == "pending"


def test_quote_source_must_be_declared_by_operation():
    declared = source(1, "Unsubscribe")
    evidence = source(2, "Field Day September 15")
    op = add_fact(declared.source_id, title="Field Day", child="", date="2026-09-15")
    op["evidence_quotes"] = {
        "title": {"source_id": evidence.source_id, "quote": "Field Day"},
        "date": {"source_id": evidence.source_id, "quote": "September 15"},
    }
    valid, errors = validate_writer_response([op], [declared, evidence])
    assert valid == []
    assert errors[0]["reason"] == "fact title quote not found"


def test_reserved_custom_field_cannot_override_fact_title_validation():
    item = source(1, "Real title September 15")
    op = add_fact(item.source_id, title="Invented title", child="", date="2026-09-15")
    op["evidence_quotes"]["title"] = "Real title"
    op["fact"]["fields"] = {"title": "Real title"}
    valid, errors = validate_writer_response([op], [item])
    assert valid == []
    assert errors[0]["reason"] == "reserved fact field"


def test_add_occurrence_rejects_id_collision_and_records_field_evidence(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    first = source(1, "Soccer September 8")
    later = source(2, "Soccer September 15 at 4:30 PM")
    journal.journal_sources([first, later])
    journal.claim_batch(2, NOW)
    apply_writer_response(journal, [add_fact(first.source_id, title="Soccer", child="",
                                             date="2026-09-08")], [first], NOW,
                          writer_model="m", prompt_version="p", schema_version="s",
                          household_context={"as_of": "2026-09-07"})
    fact_id = journal.fact_rows()[0]["fact_id"]
    existing_id = journal.occurrence_rows(fact_id)[0]["occurrence_id"]
    collision = {"operation": "add_occurrence", "source_ids": [later.source_id],
                 "fact_id": fact_id, "occurrence": {"occurrence_id": existing_id,
                 "date": "2026-09-15", "time": "16:30", "location": None},
                 "evidence_quotes": {"date": "September 15", "time": "4:30 PM"},
                 "source_complete": True}
    result = apply_writer_response(journal, [collision], [later], NOW,
                                   writer_model="m", prompt_version="p",
                                   schema_version="s",
                                   household_context={"as_of": "2026-09-07"})
    assert result["rejected"] == 1
    assert journal.queue_status(later.source_id) == "pending"
    collision["occurrence"]["occurrence_id"] = "new-occurrence"
    result = apply_writer_response(journal, [collision], [later], NOW,
                                   writer_model="m", prompt_version="p",
                                   schema_version="s",
                                   household_context={"as_of": "2026-09-07"})
    evidence = journal.evidence_rows(fact_id)
    assert {(row["field_name"], row["occurrence_id"]) for row in evidence} >= {
        ("date", "new-occurrence"), ("time", "new-occurrence")}


def test_reused_fact_id_cannot_silently_drop_a_new_occurrence(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    first = source(1, "Field Day September 10")
    later = source(2, "Field Day September 12")
    journal.journal_sources([first, later])
    journal.claim_batch(2, NOW)
    initial = add_fact(first.source_id, title="Field Day", child="", date="2026-09-10")
    apply_writer_response(journal, [initial], [first], NOW, writer_model="m",
                          prompt_version="p", schema_version="s")
    replay = add_fact(later.source_id, title="Field Day", child="", date="2026-09-12")
    replay["fact_id"] = journal.fact_rows()[0]["fact_id"]
    result = apply_writer_response(journal, [replay], [later], NOW,
                                   writer_model="m", prompt_version="p",
                                   schema_version="s")
    assert result["rejected"] == 1
    assert journal.queue_status(later.source_id) == "pending"
    assert [row["date"] for row in journal.occurrence_rows(
        journal.fact_rows()[0]["fact_id"])] == ["2026-09-10"]


def test_merge_requires_mapping_for_every_alias_occurrence(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    one = source(1, "Soccer September 8")
    two = source(2, "Soccer practice September 8 and September 15")
    journal.journal_sources([one, two])
    journal.claim_batch(2, NOW)
    first = add_fact(one.source_id, title="Soccer", child="", date="2026-09-08")
    alias = add_fact(two.source_id, title="Soccer practice", child="", date="2026-09-08")
    alias["occurrences"].append({"date": "2026-09-15", "time": None,
                                 "location": None,
                                 "evidence_quotes": {"date": "September 15"}})
    apply_writer_response(journal, [first, alias], [one, two], NOW,
                          writer_model="m", prompt_version="p", schema_version="s",
                          household_context={"as_of": "2026-09-07"})
    facts = {row["title"]: row for row in journal.fact_rows()}
    target_occ = journal.occurrence_rows(facts["Soccer"]["fact_id"])[0]
    alias_occs = journal.occurrence_rows(facts["Soccer practice"]["fact_id"])
    merge = {"operation": "merge_true_duplicate", "source_ids": [two.source_id],
             "fact_id": facts["Soccer practice"]["fact_id"],
             "merged_into": facts["Soccer"]["fact_id"],
             "occurrence_map": {alias_occs[0]["occurrence_id"]:
                                target_occ["occurrence_id"]},
             "evidence_quotes": {"merge": "Soccer"}}
    result = apply_writer_response(journal, [merge], [two], NOW,
                                   writer_model="m", prompt_version="p",
                                   schema_version="s")
    assert result["rejected"] == 1
    assert journal.queue_status(two.source_id) == "pending"


def test_merge_rejects_conflicting_child_and_custom_fields(tmp_path):
    journal = Journal(tmp_path / "j.sqlite")
    one = source(1, "Alice soccer September 8 red team")
    two = source(2, "Bob soccer practice September 8 blue team")
    journal.journal_sources([one, two])
    journal.claim_batch(2, NOW)
    first = add_fact(one.source_id, title="soccer", child="Alice", date="2026-09-08")
    first["fact"]["fields"] = {"team": "red"}
    first["evidence_quotes"].update(child="Alice", team="red")
    alias = add_fact(two.source_id, title="soccer practice", child="Bob",
                     date="2026-09-08")
    alias["fact"]["fields"] = {"team": "blue"}
    alias["evidence_quotes"].update(child="Bob", team="blue")
    apply_writer_response(journal, [first, alias], [one, two], NOW,
                          writer_model="m", prompt_version="p", schema_version="s")
    facts = {row["title"]: row for row in journal.fact_rows()}
    merge = {"operation": "merge_true_duplicate", "source_ids": [two.source_id],
             "fact_id": facts["soccer practice"]["fact_id"],
             "merged_into": facts["soccer"]["fact_id"],
             "occurrence_map": {
                 journal.occurrence_rows(facts["soccer practice"]["fact_id"])[0]["occurrence_id"]:
                 journal.occurrence_rows(facts["soccer"]["fact_id"])[0]["occurrence_id"]},
             "evidence_quotes": {"merge": "soccer practice"},
             "source_complete": True}
    result = apply_writer_response(journal, [merge], [two], NOW,
                                   writer_model="m", prompt_version="p",
                                   schema_version="s")
    assert result["rejected"] == 1
    assert journal.queue_status(two.source_id) == "pending"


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
