from datetime import datetime, timezone
import json

from letter_ledger_journal import Journal
from letter_ledger_sources import SourceEnvelope, stable_source_id
from letter_ledger_writer import (
    apply_writer_response, replay_no_fact_decisions, validate_writer_response,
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
        "occurrences": [{"date": date, "time": "08:00", "location": "ECFS"}],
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
