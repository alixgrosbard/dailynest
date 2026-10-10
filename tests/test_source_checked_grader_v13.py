"""Cancellation polarity and bounded versus-normalization regressions."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "source_checked_grader"))

import source_checked_grader as grader  # noqa: E402
from test_source_checked_grader import compare, response  # noqa: E402
from test_source_checked_grader_review_83bffd3b import _duplicate_case, _source_letter_case  # noqa: E402


STATUS_CONFLICTS = [
    ("Soccer practice is not canceled Thursday", "No soccer practice Thursday"),
    ("Early dismissal is not canceled Friday", "No early dismissal Friday"),
    ("No change to Friday early dismissal", "Friday early dismissal is canceled"),
    ("No changes to Thursday soccer practice", "Thursday soccer practice is canceled"),
    ("Not required: Thursday after school program", "Thursday after school program is canceled"),
]


@pytest.mark.parametrize("source, letter", STATUS_CONFLICTS)
@pytest.mark.parametrize("reverse", [False, True])
def test_change_not_first_rejects_cancellation_polarity_conflicts(source, letter, reverse):
    if reverse:
        source, letter = letter, source
    bundle, finding = _source_letter_case(source, letter)
    finding["category"] = "change_not_first"
    report = compare(bundle, response(bundle, [finding]))
    assert not report["evidence_validated_model_findings"]


@pytest.mark.parametrize("first, second", STATUS_CONFLICTS)
def test_duplicate_rejects_different_cancellation_polarity(first, second):
    bundle, finding = _duplicate_case(first, second)
    report = compare(bundle, response(bundle, [finding]))
    assert not report["evidence_validated_model_findings"]


@pytest.mark.parametrize("cancelled", ["canceled", "cancelled"])
def test_direct_no_event_matches_explicit_cancellation(cancelled):
    source = "No Thursday after school program"
    letter = f"Thursday after school program is {cancelled}"
    for source_text, letter_text in ((source, letter), (letter, source)):
        bundle, finding = _source_letter_case(source_text, letter_text)
        finding["category"] = "change_not_first"
        assert len(compare(bundle, response(bundle, [finding]))["evidence_validated_model_findings"]) == 1


def test_child_speaker_framing_does_not_change_cancellation_polarity():
    assert grader._cancellation_status("Owen says: Soccer practice is not canceled Thursday") == "not_canceled"
    assert grader._cancellation_status("Owen says: No soccer practice Thursday") == "canceled"
    assert grader._cancellation_status("Owen says: No changes to Thursday soccer practice") is None
    assert grader._cancellation_status("Owen says: Not required: Thursday after school program") is None


def test_vs_variants_normalize_only_as_whole_words():
    assert grader._event_phrase("Science fair vs. library event") == "Science fair against library event"
    assert grader._event_phrase("Science fair vsfoo library event") == "Science fair vsfoo library event"


@pytest.mark.parametrize("separator", ["vs", "vs.", "versus"])
@pytest.mark.parametrize("kind", ["wrong_date", "duplicate"])
def test_opponent_event_wording_matches_against_the_eagles(separator, kind):
    source = f"Soccer {separator} the Eagles October 9"
    letter = "Soccer against the Eagles October 12" if kind == "wrong_date" else "Soccer against the Eagles October 9"
    if kind == "wrong_date":
        bundle, finding = _source_letter_case(source, letter)
    else:
        bundle, finding = _duplicate_case(source, letter)
    report = compare(bundle, response(bundle, [finding]))
    assert len(report["evidence_validated_model_findings"]) == 1


@pytest.mark.parametrize("text", [
    "Soccer practice isn't canceled Thursday",
    "Soccer practice isn’t canceled Thursday",
    "Soccer practice won't be canceled Thursday",
    "Soccer practice won’t be canceled Thursday",
    "There is no cancellation of Thursday soccer practice",
])
def test_explicit_not_canceled_and_no_cancellation_have_opposite_status(text):
    assert grader._cancellation_status(text) == "not_canceled"
    assert grader._typed_markers(text) != grader._typed_markers("No soccer practice Thursday")


def test_direct_no_event_and_canceled_event_share_status_in_duplicate_check():
    bundle, finding = _duplicate_case(
        "No Thursday after school program October 9",
        "Thursday after school program is canceled October 9",
    )
    assert len(compare(bundle, response(bundle, [finding]))["evidence_validated_model_findings"]) == 1
