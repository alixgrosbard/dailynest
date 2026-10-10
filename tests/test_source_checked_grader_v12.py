"""Regression tests for bounded event identity and status matching."""
import collections
import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "source_checked_grader"))

from source_checked_grader import compare, request_for  # noqa: E402
from test_source_checked_grader import bundle, response  # noqa: E402
from test_source_checked_grader_challenges import _case_response  # noqa: E402
from test_source_checked_grader_review_83bffd3b import _duplicate_case, _source_letter_case  # noqa: E402
from generate_synthetic_bundles import synthetic_bundles  # noqa: E402


DISTINCT_EVENT_PAIRS = [
    ("Field trip", "Field trip payment due"),
    ("Zoo field trip", "Zoo field trip permission slip due"),
    ("Picture day", "Picture day makeup day"),
    ("Picture day", "Picture day order forms due"),
    ("Spelling bee", "Spelling bee practice"),
    ("Book fair", "Book fair pickup"),
    ("Science fair", "Science fair judging"),
    ("Science fair", "Science fair awards"),
    ("Robotics club", "Robotics club orientation"),
    ("Robotics club", "Robotics club waitlist"),
    ("Robotics club", "Robotics club fundraiser"),
    ("Gala dinner", "Gala dinner auction"),
    ("School festival", "School festival cleanup"),
    ("Talent show", "Talent show auditions"),
    ("Swim meet", "Swim meet warmup"),
    ("Bake sale", "Bake sale drop-off"),
    ("Field day", "Field day backup date"),
    ("Soccer practice", "Soccer practice called off"),
    ("Soccer game", "Soccer game moved"),
    ("Soccer tryouts", "Soccer tryouts callbacks"),
    ("Parent conference", "Parent conference booking opens"),
    ("Parent conference", "Parent conference schedule released"),
    ("Early dismissal", "Early dismissal pickup changes"),
    ("Book fair", "Book fair last day"),
    ("Soccer game", "No soccer game"),
    ("Pizza Day", "Taco Day"),
    ("Bronx Zoo field trip", "Queens Zoo field trip"),
]
UNKNOWN_EVENT_PAIRS = [("Robotics club", f"Robotics club {word}") for word in (
    "glorp", "zibble", "flarn", "zorp", "moggle", "plonk", "snarp", "blurg", "quux", "thwim")]


@pytest.mark.parametrize("left, right", DISTINCT_EVENT_PAIRS + UNKNOWN_EVENT_PAIRS)
@pytest.mark.parametrize("kind", ["wrong_date", "duplicate"])
def test_different_subevents_and_unknown_suffixes_do_not_match(left, right, kind):
    if kind == "wrong_date":
        b, finding = _source_letter_case(f"{left} October 9", f"{right} October 23")
    else:
        b, finding = _duplicate_case(f"{left} October 9", f"{right} October 9")
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


SAFE_RELATION_PAIRS = [
    ("Zoo field trip", "Bronx Zoo field trip"),
    ("Flu shot clinic in the gym", "Flu shot clinic"),
    ("Book fair opens", "Book fair"),
    ("Blue robotics club", "Blue robotics"),
    ("Blue robotics workshop", "Blue robotics workshops"),
    ("Soccer practice cancelled", "Soccer practice canceled"),
]


@pytest.mark.parametrize("left, right", SAFE_RELATION_PAIRS)
@pytest.mark.parametrize("kind", ["wrong_date", "duplicate"])
def test_known_place_location_plural_and_open_start_extras_remain_safe(left, right, kind):
    if kind == "wrong_date":
        b, finding = _source_letter_case(f"{left} October 9", f"{right} October 23")
    else:
        b, finding = _duplicate_case(f"{left} October 9", f"{right} October 9")
    assert len(compare(b, response(b, [finding]))["evidence_validated_model_findings"]) == 1


@pytest.mark.parametrize("letter", [
    "Robotics club at fundraiser October 23",
    "Robotics club in competition October 23",
])
@pytest.mark.parametrize("kind", ["wrong_date", "duplicate"])
def test_prepositions_do_not_make_event_words_safe_locations(letter, kind):
    if kind == "wrong_date":
        b, finding = _source_letter_case("Robotics club October 9", letter)
    else:
        b, finding = _duplicate_case("Robotics club October 9", letter)
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


def test_repeated_source_quote_does_not_inherit_the_first_events_context():
    b = bundle()
    source_text = "Science fair opens October 9. Robotics club opens October 9."
    b["sources"][0]["text"] = source_text
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": "opens October 9"}]
    b["delivered_html"] = "<p>Robotics club opens October 12</p>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    finding = {"category": "wrong_date", "fact_id": "f1", "source_id": "s1",
               "source_quote": "opens October 9", "letter_quote": "Robotics club opens October 12",
               "reason": "The date changed."}
    report = compare(b, response(b, [finding]))
    assert not report["evidence_validated_model_findings"]


def test_cropped_quote_cannot_hide_subevent_when_locations_also_change():
    source = "Robotics club October 9 in the library"
    full_row = "Robotics club October 12 fundraiser in the gym"
    b, finding = _source_letter_case(source, full_row)
    finding["letter_quote"] = "Robotics club October 12"
    b["reviewer_bindings"] = [{"category": "wrong_date", "fact_id": "f1",
                               "letter_quote": finding["letter_quote"], "reason": "Frozen relation."}]
    report = compare(b, response(b, [finding]))
    assert not report["evidence_validated_model_findings"]


@pytest.mark.parametrize("source, letter", [
    ("Book fair opens October 9 in the library; volunteers are welcome", "Book fair October 23"),
    ("School is closed Friday September 11 for staff training; the earlier open notice was wrong.",
     "School is closed Saturday September 12 for staff training."),
])
def test_only_clear_incidental_terminal_clauses_are_removed(source, letter):
    b, finding = _source_letter_case(source, letter)
    assert len(compare(b, response(b, [finding]))["evidence_validated_model_findings"]) == 1


@pytest.mark.parametrize("tail", [
    "; fundraiser", "; volunteers are welcome at the fundraiser",
    "; permission slip due", "; earlier open notice was wrong; permission slip due",
    " in the gym fundraiser", " at the library orientation",
])
def test_event_phrase_extraction_does_not_drop_real_suffixes(tail):
    b, finding = _source_letter_case("Robotics club October 9", f"Robotics club October 23{tail}")
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


def test_source_person_framing_does_not_hide_wrong_child():
    source = "School notice for Noah: Bring the blue instrument folder to band on September 22."
    letter = "Owen should bring the blue instrument folder to band on September 22."
    b, finding = _source_letter_case("for Noah: Bring the blue instrument folder to band on September 22.", letter)
    b["sources"][0]["text"] = source
    finding["category"] = "wrong_kid"
    report = compare(b, response(b, [finding]))
    assert len(report["evidence_validated_model_findings"]) == 1


@pytest.mark.parametrize("source, letter", [
    ("Robotics club October 9", "Robotics club fundraiser October 23"),
    ("Pizza Day October 9", "Taco Day October 23"),
    ("Soccer game October 9", "Soccer game glorp October 23"),
])
def test_frozen_binding_cannot_hide_competing_event_words(source, letter):
    b, finding = _source_letter_case(source, letter)
    b["reviewer_bindings"] = [{"category": "wrong_date", "fact_id": "f1",
                               "letter_quote": finding["letter_quote"], "reason": "Frozen relation."}]
    report = compare(b, response(b, [finding]))
    assert report["status"] == "ungraded"
    assert not report["evidence_validated_model_findings"]


@pytest.mark.parametrize("source, letter, should_match", [
    ("No Thursday after school program", "Thursday after school program is canceled", True),
    ("No Thursday after school program", "Thursday after school program is cancelled", True),
    ("Thursday after school program is cancelled", "Thursday after school program is canceled", True),
    ("Thursday after school program", "Thursday after school program is canceled", False),
    ("No Thursday after school program", "Thursday after school program", False),
    ("No Thursday after school program fundraiser", "Thursday after school program is canceled", False),
])
def test_leading_no_and_cancel_variants_for_change_not_first(source, letter, should_match):
    b, finding = _source_letter_case(source, letter)
    finding["category"] = "change_not_first"
    report = compare(b, response(b, [finding]))
    assert bool(report["evidence_validated_model_findings"]) is should_match


def test_all_35_frozen_fictional_gold_cases_keep_their_expected_statuses():
    counts = collections.Counter(compare(case, _case_response(case))["status"]
                                 for case in synthetic_bundles())
    assert counts == {"model_failed": 21, "model_clean": 14}
