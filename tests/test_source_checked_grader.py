import copy
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from source_checked_grader import (  # noqa: E402
    CATEGORIES, aggregate, compare, digest, inbox_preview_text, request_for, visible_text,
)


def bundle():
    html = "<html><body><div style='display:none;overflow:hidden;line-height:1;max-height:0px;max-width:0;opacity:0.0;font-size:1px'>Preview note</div><p>Robotics registration is Tuesday September 8.</p><p>Bring Maya's blue permission form to class.</p></body></html>"
    return {
        "letter_id": "letter-1", "family_id": "family one", "split": "evaluation",
        "sent_at": "2026-09-01T08:00:00-04:00", "timezone": "America/New_York",
        "delivered_html": html,
        "delivery_provenance": {"provider": "Resend", "resend_id": "synthetic-id", "html_sha256": hashlib.sha256(html.encode()).hexdigest()},
        "sources": [{"id": "s1", "text": "Robotics registration is Monday September 7. Return Maya's blue permission form to class by Friday.", "available_before_send": True, "complete": True, "received_at": "2026-09-01T07:00:00-04:00"}],
        "expected_facts": [{"id": "f1", "source_id": "s1", "source_quote": "Monday September 7", "private_label": "wrong date"}, {"id": "f2", "source_id": "s1", "source_quote": "Return Maya's blue permission form to class by Friday"}],
        "coverage": {"complete": True, "missing": [], "candidate_universe_known": True, "category_coverage": {c: True for c in CATEGORIES}},
        "label_state": {"reviewer": "reviewer-1", "version": "v1", "frozen_at": "2026-09-02T12:00:00Z", "frozen": True},
        "handchecked_findings": [],
    }


def response(b, findings=None):
    req = request_for(b)
    return {"model": "fixture-model", "model_version": "v1", "bundle_sha256": req["bundle_sha256"], "prompt_sha256": req["prompt_sha256"], "assessed_categories": sorted(CATEGORIES), "findings": findings or []}


def test_html_visibility_and_preview_markers():
    markup = '<div hidden><div id="preheader" style="display:none">fake preview</div>invisible</div><div id="preheader" style="display:none">Real preview<br>line</div><span data-dn-fold style="display:none">marker</span><p>Visible &amp;amp;</p><script>attack</script><!-- hidden -->'
    assert visible_text(markup) == "Visible &amp;"
    assert inbox_preview_text(markup) == "Real preview line"
    nested = '<div style="display:none"><div>x</div>still hidden</div><p>visible</p>'
    assert visible_text(nested) == "visible"
    hidden_markup = '<p hidden>hidden attr</p><p aria-hidden="true">aria hidden</p><p style="opacity:0">zero opacity</p><p style="font-size:0pt">zero size</p><p style="mso-hide:all">office hidden</p><p>Shown &amp;lt;b&amp;gt;</p>'
    assert visible_text(hidden_markup) == "Shown &lt;b&gt;"
    assert visible_text('<div hidden><div>nested hidden</div>still hidden</div><p>shown</p>') == "shown"


def test_request_whitelists_private_fact_fields_and_filters_unavailable_sources():
    b = bundle()
    b["expected_facts"][0]["expected_value"] = "should never leave bundle"
    req = request_for(b)
    assert set(req["expected_facts"][0]) == {"id", "source_id", "source_quote"}
    assert "should never leave bundle" not in str(req)
    assert "handchecked_findings" not in req and "reviewer_bindings" not in req
    assert "delivered_html_for_layout" in req and "Preview note" in req["inbox_preview_text"]
    b["sources"][0]["available_before_send"] = False
    req = request_for(b)
    assert req["sources"] == [] and req["expected_facts"] == []


def test_preview_selects_only_first_real_preheader_and_skips_fold_markers():
    markup = ('<span data-dn-fold style="display:none">Fold marker</span>'
              '<div id="preheader" style="display:none">First real preview</div>'
              '<div class="preheader" style="display:none">Second preview</div>')
    assert inbox_preview_text(markup) == "First real preview"


def test_clean_requires_complete_frozen_review_and_all_evidence():
    b = bundle()
    r = compare(b, response(b))
    assert r["status"] == "model_clean"
    assert r["prompt_version"]
    for change in ("missing", "emptyfacts", "labels", "delivery", "source"):
        partial = copy.deepcopy(b)
        if change == "missing": partial["coverage"]["missing"] = ["source gap"]
        if change == "emptyfacts": partial["expected_facts"] = []
        if change == "labels": partial.pop("label_state")
        if change == "delivery": partial.pop("delivery_provenance")
        if change == "source": partial["sources"][0].pop("received_at")
        assert compare(partial, response(partial))["status"] != "model_clean", change


def test_source_quote_overlap_excludes_dates_and_requires_binding_for_unrelated_words():
    b = bundle()
    finding = {"category": "wrong_date", "fact_id": "f1", "source_id": "s1", "source_quote": b["expected_facts"][0]["source_quote"], "letter_quote": "Tuesday September 8", "reason": "Date differs."}
    r = compare(b, response(b, [finding]))
    assert r["status"] == "ungraded"
    b["reviewer_bindings"] = [{"category": "wrong_date", "fact_id": "f1", "letter_quote": finding["letter_quote"], "reason": finding["reason"]}]
    assert len(compare(b, response(b, [finding]))["evidence_validated_model_findings"]) == 1
    b["expected_facts"][0]["source_quote"] = "Monday"
    b["reviewer_bindings"][0]["reason"] = "Frozen reviewer verified the relation."
    finding["source_quote"] = "Monday"
    finding["reason"] = "The date differs in the letter."
    short_source = compare(b, response(b, [finding]))
    assert len(short_source["evidence_validated_model_findings"]) == 1


def test_letter_only_duplicate_quotes_and_dedup_ignore_rephrased_reason():
    b = bundle()
    quote1 = "Robotics registration is Tuesday September 8"
    b["delivered_html"] = f"<p>{quote1}</p><p>{quote1}</p>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    finding = {"category": "duplicate", "letter_quotes": [quote1, quote1], "reason": "Repeated content."}
    b["handchecked_findings"] = [{"category": "duplicate", "letter_quotes": [quote1, quote1]}]
    r = response(b, [finding, {**finding, "reason": "Same evidence, new words."}])
    report = compare(b, r)
    assert report["deduplicated_finding_count"] == 1
    assert report["status"] == "model_failed"


def test_letter_only_findings_can_be_reported_without_source_coverage_but_never_clean():
    b = bundle()
    b["sources"] = []
    b["expected_facts"] = []
    b["coverage"]["complete"] = False
    b["coverage"]["candidate_universe_known"] = False
    b["coverage"]["missing"] = ["source set unavailable"]
    b["delivered_html"] = "<p>Internal draft text should not reach a family.</p>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    finding = {"category": "internal_wording", "letter_quote": "Internal draft text should not reach a family", "reason": "This is internal wording."}
    report = compare(b, response(b, [finding]))
    assert len(report["evidence_validated_model_findings"]) == 1
    assert report["status"] == "model_failed_partial"
    assert report["cleanliness_claim_allowed"] is False


def test_invalid_finding_does_not_discard_separate_evidence_validated_failure():
    b = bundle()
    valid = {"category": "wrong_date", "fact_id": "f1", "source_id": "s1", "source_quote": "Monday September 7", "letter_quote": "Tuesday September 8", "reason": "The date changed."}
    b["reviewer_bindings"] = [{"category": "wrong_date", "fact_id": "f1", "letter_quote": valid["letter_quote"], "reason": "Frozen relation checked."}]
    invalid = {"category": "junk", "letter_quote": "not in the delivered letter", "reason": "Unsupported claim."}
    report = compare(b, response(b, [valid, invalid]))
    assert report["status"] == "ungraded"
    assert len(report["evidence_validated_model_findings"]) == 1
    assert report["per_category"]["junk"]["validation_errors"]


@pytest.mark.parametrize("quote", ["e", " ", "x" * 11])
def test_letter_quotes_below_twelve_nonspace_characters_are_rejected(quote):
    b = bundle()
    b["delivered_html"] = f"<p>{quote}</p>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    finding = {"category": "junk", "letter_quote": quote, "reason": "A short sample."}
    report = compare(b, response(b, [finding]))
    assert report["status"] == "ungraded"
    assert report["evidence_validated_model_findings"] == []


def test_invalid_prompt_hash_makes_every_category_ungraded():
    b = bundle()
    res = response(b); res["prompt_sha256"] = "wrong"
    report = compare(b, res)
    assert report["status"] == "ungraded"
    assert all(item["status"] == "ungraded" for item in report["per_category"].values())


def test_omission_quote_is_substring_not_whole_surface():
    b = bundle()
    b["handchecked_findings"] = []
    finding = {"category": "omission", "missing_fact_id": "f2", "source_id": "s1", "source_quote": b["expected_facts"][1]["source_quote"], "reason": "The form request is absent."}
    b["delivered_html"] = "<p>Earlier: Return Maya's blue permission form to class by Friday. Thanks.</p>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    assert "cannot call it omitted" in " ".join(compare(b, response(b, [finding]))["per_category"]["omission"]["validation_errors"])


def test_legacy_frozen_omission_label_fact_id_matches_model_missing_fact_id():
    b = bundle()
    b["handchecked_findings"] = [{"category": "omission", "fact_id": "f2"}]
    b["delivered_html"] = "<p>Bring your lunch and arrive by 8.</p>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    finding = {"category": "omission", "missing_fact_id": "f2", "source_id": "s1", "source_quote": b["expected_facts"][1]["source_quote"], "reason": "The required form request is absent."}
    report = compare(b, response(b, [finding]))
    assert report["status"] == "model_failed"
    assert report["missed_reviewer_labels"] == []


def test_reviewer_missed_error_is_nonclean_and_partial_disagreement_ungraded():
    b = bundle()
    b["handchecked_findings"] = [{"category": "wrong_date", "fact_id": "f1"}]
    r = compare(b, response(b))
    assert r["status"] == "reviewer_disagrees"
    assert r["cleanliness_claim_allowed"] is False
    b["coverage"]["missing"] = ["another source"]
    assert compare(b, response(b))["status"] == "ungraded"


def test_category_coverage_is_local_while_case_stays_partial():
    b = bundle()
    b["coverage"]["category_coverage"]["omission"] = False
    finding = {"category": "wrong_date", "fact_id": "f1", "source_id": "s1", "source_quote": "Monday September 7", "letter_quote": "Tuesday September 8", "reason": "The date changed."}
    b["reviewer_bindings"] = [{"category": "wrong_date", "fact_id": "f1", "letter_quote": finding["letter_quote"], "reason": "Frozen relation checked."}]
    report = compare(b, response(b, [finding]))
    assert report["per_category"]["wrong_date"]["status"] == "model_failed"
    assert report["per_category"]["omission"]["status"] == "ungraded"
    assert report["status"] == "model_failed_partial"


def test_reviewer_disagreement_is_nonclean_but_not_a_model_finding():
    b = bundle()
    b["handchecked_findings"] = [{"category": "wrong_date", "fact_id": "f1"}]
    report = compare(b, response(b))
    assert report["status"] == "reviewer_disagrees"
    assert report["missed_reviewer_labels"] == [["wrong_date", "f1"]]
    assert report["model_only_labels"] == []
    summary = aggregate([report], [b])
    assert summary["fully_assessed"] == 1
    assert summary["model_clean_rate"] == 0
    assert summary["model_finding_rate"] == 0
    assert summary["model_failed"] == 0
    assert summary["reviewer_disagrees"] == 1
    assert summary["non_clean"] == 1


def test_model_only_label_has_no_repeated_category_prefix():
    b = bundle()
    finding = {"category": "wrong_date", "fact_id": "f1", "source_id": "s1", "source_quote": "Monday September 7", "letter_quote": "Tuesday September 8", "reason": "The date changed."}
    b["reviewer_bindings"] = [{"category": "wrong_date", "fact_id": "f1", "letter_quote": finding["letter_quote"], "reason": "Frozen relation checked."}]
    report = compare(b, response(b, [finding]))
    assert report["model_only_labels"] == [["wrong_date", "f1"]]


def test_aggregate_recomputes_report_and_normalizes_family_overlap():
    b = bundle(); r = compare(b, response(b))
    forged = copy.deepcopy(r); forged["status"] = "model_partial"
    try:
        aggregate([forged], [b])
    except ValueError as exc:
        assert "edited or is stale" in str(exc)
    else:
        raise AssertionError("tampered report accepted")
    b2 = copy.deepcopy(b); b2["letter_id"] = "letter-2"; b2["family_id"] = " FAMILY   ONE "; b2["split"] = "dev"
    r2 = compare(b2, response(b2))
    summary = aggregate([r, r2], [b, b2])
    assert summary["family_split_overlap_prevents_evaluation"]
    assert summary["model_clean_rate"] is None
    assert summary["letters_total"] == 2 and summary["status_counts_reconcile"]


def test_invalid_identity_and_unknown_status_do_not_disappear():
    b = bundle(); bad = copy.deepcopy(b); bad.pop("family_id")
    report = compare(bad, {})
    assert report["status"] == "ungraded"
    try:
        aggregate([report], [bad])
    except ValueError as exc:
        assert "family_id" in str(exc)
    else:
        raise AssertionError("invalid identity aggregated")
    r = compare(b, response(b)); r["status"] = "unknown"
    try:
        aggregate([r], [b])
    except ValueError as exc:
        assert "unknown report status" in str(exc)
    else:
        raise AssertionError("unknown status accepted")


def test_malformed_raw_response_is_reproducible_in_aggregate():
    b = bundle()
    report = compare(b, ["malformed"])
    assert report["raw_response"] == ["malformed"]
    assert aggregate([report], [b])["ungraded"] == 1


def test_empty_html_and_unknown_timezone_cannot_pass_as_clean():
    for key, value in (("delivered_html", "  "), ("timezone", "Mars/Olympus")):
        b = bundle(); b[key] = value
        report = compare(b, {})
        assert report["status"] == "ungraded"


def test_cli_bad_split_exits_two_without_traceback():
    b = bundle(); b["split"] = "test"
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "bundle.json"
        output = Path(directory) / "request.json"
        source.write_text(json.dumps(b), encoding="utf-8")
        result = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "source_checked_grader.py"), "request", str(source), str(output)], capture_output=True, text=True, check=False)
    assert result.returncode == 2
    assert "Traceback" not in result.stderr
    assert "split must be dev or evaluation" in result.stderr


def test_zero_denominator_reports_null_rates():
    b = bundle()
    report = compare(b, ["bad response"])
    summary = aggregate([report], [b])
    assert summary["fully_assessed"] == 0
    assert summary["model_clean_rate"] is None
    assert summary["model_finding_rate"] is None
