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
        "letter_id": "letter-1", "family_id": "family one", "split": "evaluation", "subject": "Robotics registration and school forms",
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
    sources = {source["id"]: projected["id"] for source, projected in zip(b["sources"], req["sources"])}
    facts = {fact["id"]: projected["id"] for fact, projected in zip(b["expected_facts"], req["expected_facts"])}
    mapped = []
    for original in findings or []:
        finding = copy.deepcopy(original)
        for key in ("fact_id", "missing_fact_id"):
            if finding.get(key) in facts:
                finding[key] = facts[finding[key]]
        if finding.get("source_id") in sources:
            finding["source_id"] = sources[finding["source_id"]]
        if finding.get("category") == "duplicate" and "row_ids" not in finding:
            rows = [row["row_id"] for row in req["letter_outline"] if any(quote in row["text"] for quote in finding.get("letter_quotes", []))]
            finding["row_ids"] = rows[:2]
        mapped.append(finding)
    return {"model": "fixture-model", "model_version": "v1", "bundle_sha256": req["bundle_sha256"], "prompt_sha256": req["prompt_sha256"], "assessed_categories": sorted(CATEGORIES), "findings": mapped}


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
    assert "delivered_html_for_layout" not in req and "Preview note" in req["inbox_preview_text"]
    assert "<p>" not in json.dumps(req) and req["letter_outline"]
    b["sources"][0]["available_before_send"] = False
    req = request_for(b)
    assert req["sources"] == [] and req["expected_facts"] == []


def test_request_exposes_only_canonical_verified_source_receipt_time():
    b = bundle()
    b["sources"][0]["received_at"] = "2026-09-01T07:00:00-04:00"
    req = request_for(b)
    assert req["sources"][0]["received_at"] == "2026-09-01T07:00:00-04:00"
    assert "available_before_send" not in req["sources"][0]
    assert "complete" not in req["sources"][0]


def test_multiple_real_preheaders_are_ambiguous_and_skip_fold_markers():
    markup = ('<span data-dn-fold style="display:none">Fold marker</span>'
              '<div id="preheader" style="display:none">First real preview</div>'
              '<div class="preheader" style="display:none">Second preview</div>')
    assert inbox_preview_text(markup) == ""


def test_model_request_strips_urls_markup_attributes_comments_scripts_and_hidden_content():
    b = bundle()
    b["delivered_html"] = ('<div style="display:none;max-height:0;overflow:hidden;opacity:0">'
                            'Preview <a href="/unsubscribe?token=SECRET">safe preview words</a></div>'
                            '<p>Visible <a href="https://signed.example/path?token=SECRET">link label</a> '
                            '<a href="//cdn.example/x?sig=SECRET">other label</a> www.example.test/a?token=SECRET '
                            '/unsubscribe?token=SECRET</p><script>JS_SECRET</script><!-- COMMENT_SECRET -->'
                            '<div hidden>HIDDEN_SECRET</div>')
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    b["subject"] = "See https://subject.example/?token=SECRET"
    b["sources"][0]["text"] = '<p>Robotics registration Monday September 7 <a href="/unsubscribe?token=SECRET">details</a>' + '<script>SOURCE_SCRIPT_SECRET</script><!-- SOURCE_COMMENT_SECRET --></p>'
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": "Robotics registration Monday September 7"}]
    req = request_for(b)
    serialized = json.dumps(req)
    for secret in ("SECRET", "JS_SECRET", "COMMENT_SECRET", "HIDDEN_SECRET", "SOURCE_SCRIPT_SECRET", "SOURCE_COMMENT_SECRET", "href", "https://", "/unsubscribe"):
        assert secret not in serialized
    assert "link label" in req["letter_visible_text"]
    assert req["expected_facts"][0]["source_quote"] == "Robotics registration Monday September 7"


def test_url_shaped_text_is_removed_from_subject_letter_preview_source_and_fact_quote():
    b = bundle()
    b["subject"] = "Read example.test/done?token=SUBJECT_SENTINEL"
    b["delivered_html"] = ('<div style="display:none;max-height:0;overflow:hidden;opacity:0">'
                            'www.preview.test/path?key=PREVIEW_SENTINEL ?token=QUERY_SENTINEL</div>'
                            '<p>Robotics registration is Monday September 7. '
                            'https://absolute.test/a?token=ABS_SENTINEL //cdn.test/b?sig=PROTO_SENTINEL '
                            'mailto:parent@example.test tel:+15555550123 example.test/done?token=BODY_SENTINEL</p>')
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    b["sources"][0]["text"] = "Robotics registration is Monday September 7. example.test/source?token=SOURCE_SENTINEL"
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": "Robotics registration is Monday September 7. example.test/source?token=FACT_SENTINEL"}]
    req = request_for(b)
    serialized = json.dumps(req)
    for secret in ("SUBJECT_SENTINEL", "PREVIEW_SENTINEL", "QUERY_SENTINEL", "ABS_SENTINEL", "PROTO_SENTINEL", "BODY_SENTINEL", "SOURCE_SENTINEL", "FACT_SENTINEL", "example.test", "cdn.test", "mailto:", "tel:"):
        assert secret not in serialized


@pytest.mark.parametrize("field", ["id"])
def test_url_like_source_and_fact_ids_are_rejected(field):
    b = bundle()
    b["sources"][0][field] = "https://private.example/?token=secret"
    with pytest.raises(ValueError, match="opaque safe identifier"):
        request_for(b)
    b = bundle(); b["expected_facts"][0][field] = "/unsubscribe?token=secret"
    with pytest.raises(ValueError, match="opaque safe identifier"):
        request_for(b)


def test_source_html_is_projected_once_and_fact_quote_uses_same_projection():
    b = bundle()
    b["sources"][0]["text"] = "<p>Robotics &amp; registration Monday September 7</p>"
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": "Robotics &amp; registration Monday September 7"}]
    req = request_for(b)
    assert req["sources"][0]["text"] == "Robotics & registration Monday September 7"
    assert req["expected_facts"][0]["source_quote"] == req["sources"][0]["text"]
    assert "&amp; registration" not in req["sources"][0]["text"]


def test_arbitrary_source_html_tags_comments_and_attributes_are_not_sent():
    b = bundle()
    b["sources"][0]["text"] = '<!-- SOURCE_COMMENT_SECRET --><h1>Robotics registration Monday September 7</h1><img src="https://private.example/?token=TAG_SECRET">'
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": "Robotics registration Monday September 7"}]
    request = request_for(b)
    serialized = json.dumps(request)
    assert "<h1>" not in serialized and "<img" not in serialized
    assert "SOURCE_COMMENT_SECRET" not in serialized and "TAG_SECRET" not in serialized
    assert request["sources"][0]["text"] == "Robotics registration Monday September 7"
    # Comparison prose is left as text because it is not an HTML tag.
    b["sources"][0]["text"] = "A < B and C > D"
    b["expected_facts"] = []
    assert "A < B and C > D" in request_for(b)["sources"][0]["text"]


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
    with pytest.raises(ValueError, match="too short or not meaningful"):
        request_for(b)


@pytest.mark.parametrize("source_quote", ["Class trip October 12", "Leo October 12"])
def test_date_fallback_rejects_generic_topic_or_short_name(source_quote):
    b = bundle()
    b["sources"][0]["text"] = source_quote
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": source_quote}]
    b["delivered_html"] = "<p>Soccer practice October 12, 2026</p>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    finding = {"category": "wrong_date", "fact_id": "f1", "source_id": "s1", "source_quote": source_quote,
               "letter_quote": "Soccer practice October 12, 2026", "reason": "The event date changed."}
    errors = compare(b, response(b, [finding]))["per_category"]["wrong_date"]["validation_errors"]
    assert any("no distinctive word overlap" in error for error in errors)


def test_quote_only_reviewer_label_matches_sanitized_model_quote():
    b = bundle()
    quote = "Tuesday September 8 https://safe.example/path?token=label-secret"
    b["handchecked_findings"] = [{"category": "wrong_date", "letter_quote": quote}]
    finding = {"category": "wrong_date", "fact_id": "f1", "source_id": "s1", "source_quote": "Monday September 7",
               "letter_quote": "Tuesday September 8", "reason": "The event date changed."}
    b["reviewer_bindings"] = [{"category": "wrong_date", "fact_id": "f1", "letter_quote": finding["letter_quote"], "reason": "Frozen relation."}]
    report = compare(b, response(b, [finding]))
    assert report["status"] == "model_failed"
    assert report["missed_reviewer_labels"] == []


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


def test_same_calendar_date_does_not_link_unrelated_topics_without_binding():
    b = bundle()
    b["sources"][0]["text"] = "Robotics registration is Monday October 12."
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": "Robotics registration is Monday October 12"}]
    b["delivered_html"] = "<p>Bake sale is Tuesday October 12, 2026.</p>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    # Dates alone cannot connect unrelated events, even if the month and day match.
    finding = {"category": "wrong_date", "fact_id": "f1", "source_id": "s1", "source_quote": "Robotics registration is Monday October 12", "letter_quote": "Bake sale is Tuesday October 12, 2026", "reason": "The date is wrong."}
    assert "no distinctive word overlap" in " ".join(compare(b, response(b, [finding]))["per_category"]["wrong_date"]["validation_errors"])


def test_omission_print_check_does_not_flatten_rows_or_ignore_inserted_negation():
    b = bundle()
    b["expected_facts"] = [{"id": "f2", "source_id": "s1", "source_quote": "Return form Friday"}]
    b["sources"][0]["text"] = "Return form Friday."
    finding = {"category": "omission", "missing_fact_id": "f2", "source_id": "s1", "source_quote": "Return form Friday", "reason": "The action is absent."}
    b["delivered_html"] = "<p>Return form</p><p>Friday</p>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    assert not any("already printed" in error for error in compare(b, response(b, [finding]))["per_category"]["omission"]["validation_errors"])
    b["delivered_html"] = "<p>Do not return form Friday.</p>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    assert not any("already printed" in error for error in compare(b, response(b, [finding]))["per_category"]["omission"]["validation_errors"])


@pytest.mark.parametrize("unsafe", [
    "track?t=PRIVATE_SENTINEL", "https%3A%2F%2Fx.test%2Fa%3Ft%3DPRIVATE_SENTINEL",
    "t=PRIVATE_SENTINEL&user=7", "https://x.test/path\n?key=PRIVATE_SENTINEL",
    "track?t=\nPRIVATE_SENTINEL", "x.test/track?key=\nPRIVATE_SENTINEL",
    "localhost:5000/admin?key=PRIVATE_SENTINEL", "https://x.test/track?t=\nPRIVATE_SENTINEL&user=7",
    "https://x.test/path\nPRIVATE_SENTINEL", "ftp://x.test/PRIVATE_SENTINEL", "data:PRIVATE_SENTINEL", "javascript:fetch('PRIVATE_SENTINEL')",
    "private.sentinel@example.test",
])
def test_v5_private_strings_removed_from_every_model_text_surface(unsafe):
    b = bundle()
    safe = "Return the signed library permission slip by Friday."
    b["subject"] = safe + " " + unsafe
    b["delivered_html"] = '<div class="preheader" style="display:none">' + safe + " " + unsafe + '</div><p>' + safe + " " + unsafe + '</p>'
    b["sources"][0]["text"] = safe + " " + unsafe
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": safe + " " + unsafe}]
    payload = json.dumps(request_for(b))
    assert "PRIVATE_SENTINEL" not in payload
    assert "private.sentinel" not in payload
    assert "example.test" not in payload
    assert "Return the signed library permission slip by Friday." in payload


@pytest.mark.parametrize("source, printed", [
    ("Return Maya's blue permission form by Friday", "By Friday return Maya's blue permission form"),
    ("Return the library permission slip by Friday", "No need to return the library permission slip by Friday"),
])
def test_v5_omission_reordering_and_negation(source, printed):
    b = bundle()
    b["sources"][0]["text"] = source
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": source}]
    b["delivered_html"] = '<p>' + printed + '</p>'
    finding = {"category": "omission", "missing_fact_id": "f1", "source_id": "s1", "source_quote": source, "reason": "Probe omission"}
    errors = compare(b, response(b, [finding]))["per_category"]["omission"]["validation_errors"]
    assert any("already printed" in error for error in errors) is (not printed.startswith("No need"))


def test_v5_names_and_common_verbs_do_not_bind_unrelated_facts():
    b = bundle()
    source = "Return Maya's library books on Monday"
    b["kids"] = [{"name": "Maya"}]
    b["sources"][0]["text"] = source
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": source}]
    b["delivered_html"] = "<p>Return Maya's swimming goggles on Tuesday</p>"
    finding = {"category": "wrong_date", "fact_id": "f1", "source_id": "s1", "source_quote": source, "letter_quote": "Return Maya's swimming goggles on Tuesday", "reason": "Probe unrelated fact"}
    assert any("distinctive word overlap" in error for error in compare(b, response(b, [finding]))["per_category"]["wrong_date"]["validation_errors"])


def test_v5_separate_unrelated_rows_cannot_prove_duplicate():
    b = bundle()
    quotes = ["Return library books Friday", "Return swimming goggles Friday"]
    b["delivered_html"] = ''.join('<p>' + q + '</p>' for q in quotes)
    finding = {"category": "duplicate", "letter_quotes": quotes, "reason": "Probe unrelated rows"}
    assert any("independent outline rows" in error for error in compare(b, response(b, [finding]))["per_category"]["duplicate"]["validation_errors"])


def test_v5_numeric_opacity_and_nested_one_brain_row_boundaries():
    from source_checked_grader import letter_outline
    markup = '<p style="opacity:0.00">Hidden sentinel</p><table class="dn-row" data-dn-one-brain-row="1"><tr><td>Return library books<table><tr><td>by Friday</td></tr></table></td></tr></table>'
    assert "Hidden sentinel" not in visible_text(markup)
    outline = letter_outline(markup)
    assert len(outline) == 1
    assert outline[0]["row_type"] == "event"
    assert outline[0]["text"] == "Return library books by Friday"


@pytest.mark.parametrize("category", ["junk", "fake_task"])
def test_v5_subject_letter_only_findings_are_reportable(category):
    b = bundle()
    b["subject"] = "Pay the invented swimming invoice today"
    finding = {"category": category, "letter_quote": b["subject"], "reason": "Unsupported subject content"}
    assert len(compare(b, response(b, [finding]))["evidence_validated_model_findings"]) == 1


@pytest.mark.parametrize("quote", ["Fri", "by Friday", "Monday"])
def test_v5_short_weekday_fact_quotes_are_rejected(quote):
    b = bundle()
    b["sources"][0]["text"] = quote
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": quote}]
    with pytest.raises(ValueError, match="too short or not meaningful"):
        request_for(b)


def test_v5_ambiguous_preheader_prevents_clean_assessment():
    b = bundle()
    b["delivered_html"] += '<div class="preheader" style="display:none">Another plausible preview</div>'
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    req = request_for(b)
    assert req["inbox_preview_ambiguous"] is True
    report = compare(b, response(b))
    assert report["coverage_complete"] is False
    assert report["cleanliness_claim_allowed"] is False


def test_v5_single_topic_fact_requires_explicit_private_binding():
    b = bundle()
    quote = "Maya art Friday"
    b["sources"][0]["text"] = quote
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": quote}]
    b["delivered_html"] = "<p>Maya art next Monday morning</p>"
    finding = {"category": "wrong_date", "fact_id": "f1", "source_id": "s1", "source_quote": quote, "letter_quote": "Maya art next Monday morning", "reason": "Probe one topic"}
    b["kids"] = ["Maya"]
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]
    b["reviewer_bindings"] = [{"category": "wrong_date", "fact_id": "f1", "letter_quote": finding["letter_quote"], "reason": "A fictional reviewer explicitly identifies the same art event."}]
    assert len(compare(b, response(b, [finding]))["evidence_validated_model_findings"]) == 1


def test_v5_duplicate_cannot_link_on_registered_child_and_one_topic():
    b = bundle()
    b["kids"] = [{"name": "Maya"}]
    quotes = ["Maya library books Friday", "Maya library reading Tuesday"]
    b["delivered_html"] = ''.join('<p>' + q + '</p>' for q in quotes)
    finding = {"category": "duplicate", "letter_quotes": quotes, "reason": "Only child and generic location shared"}
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


@pytest.mark.parametrize("url", ["https://x.test/path", "track?t=", "x.test/track?key="])
@pytest.mark.parametrize("wrapper, separator", [("span", "\n"), ("p", "<br>"), ("span", "<br>")])
def test_v5_wrapped_url_secrets_do_not_leak_through_outline_fallback_or_breaks(wrapper, separator, url):
    b = bundle()
    safe = "Return the signed library permission slip by Friday."
    content = safe + " " + url + separator + "PRIVATE_SENTINEL"
    markup = '<' + wrapper + '>' + content + '</' + wrapper + '>'
    b["subject"] = safe + " " + url + "\nPRIVATE_SENTINEL"
    b["delivered_html"] = '<div class="preheader" style="display:none">' + content + '</div>' + markup
    b["sources"][0]["text"] = markup
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": markup}]
    req = request_for(b)
    assert "PRIVATE_SENTINEL" not in json.dumps(req)
    for text in (req["subject"], req["letter_visible_text"], req["inbox_preview_text"], req["sources"][0]["text"], req["expected_facts"][0]["source_quote"], req["letter_outline"][0]["text"]):
        assert text == safe


@pytest.mark.parametrize("negation", ["Don't", "Don’t", "Needn't", "Needn’t", "Shouldn't", "Shouldn’t"])
def test_v5_omission_preserves_straight_and_curly_contraction_negation(negation):
    from source_checked_grader import _printed_in_one_surface
    source = "Return library books Friday"
    assert _printed_in_one_surface(source, [negation + " return library books Friday"]) is False
    assert _printed_in_one_surface(negation + " return library books Friday", [source]) is False
    assert _printed_in_one_surface(negation + " return library books Friday", [negation.replace("’", "'") + " return library books Friday"]) is True
