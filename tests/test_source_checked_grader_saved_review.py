"""Prove historical v3 responses are stale under the v7 request."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent / "fixtures" / "source_checked_grader"))

from source_checked_grader import PROMPT_VERSION, compare, request_for
from generate_synthetic_bundles import synthetic_bundles


ARTIFACT = Path(__file__).resolve().parent / "fixtures" / "source_checked_grader" / "review_v3_responses.json"


def test_historical_v3_blind_responses_are_rejected_as_stale_under_v11():
    """Keep the raw v3 run as history, never treat it as a v11 review result."""
    saved = json.loads(ARTIFACT.read_text(encoding="utf-8"))
    assert isinstance(saved, dict) and len(saved) == 24

    bundles = synthetic_bundles()
    by_name = {f"{bundle['letter_id'].lower()}.json": bundle for bundle in bundles}
    assert set(saved) <= set(by_name)
    assert all(request_for(bundle)["prompt_version"] == PROMPT_VERSION for bundle in bundles)
    assert PROMPT_VERSION.endswith("-v11")

    for filename, response in saved.items():
        bundle = by_name[filename]
        request = request_for(bundle)
        assert response["bundle_sha256"] != request["bundle_sha256"], filename
        assert response["prompt_sha256"] != request["prompt_sha256"], filename
        report = compare(bundle, response)
        assert report["status"] == "ungraded", filename
        assert not report["cleanliness_claim_allowed"], filename
        assert any("stale" in error or "mismatched" in error for error in report["validation_errors"]), filename
