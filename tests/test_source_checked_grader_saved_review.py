"""Replay independent blind-review responses as a regression check.

These saved responses check request hashing, evidence validation, scoring, and
aggregation. They are not an accuracy claim. The review artifact does not
expose a separately verified model version, so this replay makes no such claim.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "source_checked_grader"))

from source_checked_grader import aggregate, compare, request_for
from generate_synthetic_bundles import synthetic_bundles


ARTIFACT = Path(__file__).resolve().parent / "fixtures" / "source_checked_grader" / "review_v3_responses.json"


def test_saved_blind_review_responses_replay_against_exact_frozen_requests():
    """Check the saved independent review as regression data, not AI accuracy."""
    saved = json.loads(ARTIFACT.read_text(encoding="utf-8"))
    assert isinstance(saved, dict)

    bundles = synthetic_bundles()
    expected_names = {f"{bundle['letter_id'].lower()}.json" for bundle in bundles}
    assert set(saved) == expected_names

    reports = []
    for bundle in bundles:
        filename = f"{bundle['letter_id'].lower()}.json"
        request = request_for(bundle)
        response = saved[filename]
        assert response["bundle_sha256"] == request["bundle_sha256"], filename
        assert response["prompt_sha256"] == request["prompt_sha256"], filename
        reports.append(compare(bundle, response))

    summary = aggregate(reports, bundles)
    assert summary["assessment_type"] == "model_proposed_unadjudicated"
    assert summary["letters_total"] == 24
    assert summary["fully_assessed"] == 24
    assert summary["model_clean"] == 8
    assert summary["model_failed"] == 15
    assert summary["reviewer_disagrees"] == 1
    assert summary["family_split_overlap_prevents_evaluation"] is True
    assert summary["model_finding_rate"] is None
    assert summary["model_clean_rate"] is None
    assert summary["by_split"]["dev"]["model_finding_rate"] is None
    assert summary["by_split"]["evaluation"]["model_finding_rate"] is None

