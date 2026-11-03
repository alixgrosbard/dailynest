"""Regressions for explicit not-yet/not-been cancellation wording."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "source_checked_grader"))

import source_checked_grader as grader  # noqa: E402
from test_source_checked_grader import compare, response  # noqa: E402
from test_source_checked_grader_review_83bffd3b import _duplicate_case, _source_letter_case  # noqa: E402


@pytest.mark.parametrize("text", [
    "The game has not been canceled",
    "Practice will not be canceled",
    "The game has not yet been canceled",
])
def test_extended_not_canceled_phrases_have_opposite_status(text):
    assert grader._cancellation_status(text) == "not_canceled"


STATUS_PAIRS = [
    ("Soccer practice has not been canceled Thursday October 9",
     "No soccer practice Thursday October 9"),
    ("Early dismissal has not yet been canceled Friday October 9",
     "No early dismissal Friday October 9"),
    ("Soccer practice will not be canceled Thursday October 9",
     "Soccer practice is canceled Thursday October 9"),
]


@pytest.mark.parametrize("source, letter", STATUS_PAIRS)
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("category", ["change_not_first", "wrong_date"])
def test_extended_not_canceled_conflicts_in_source_findings(source, letter, reverse, category):
    if reverse:
        source, letter = letter, source
    bundle, finding = _source_letter_case(source, letter)
    finding["category"] = category
    assert not compare(bundle, response(bundle, [finding]))["evidence_validated_model_findings"]


@pytest.mark.parametrize("first, second", STATUS_PAIRS)
@pytest.mark.parametrize("reverse", [False, True])
def test_extended_not_canceled_conflicts_in_duplicate_rows(first, second, reverse):
    if reverse:
        first, second = second, first
    bundle, finding = _duplicate_case(first, second)
    assert not compare(bundle, response(bundle, [finding]))["evidence_validated_model_findings"]
