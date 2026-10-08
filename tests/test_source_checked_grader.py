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
    b["reviewer_bindings"][0].update(fact_id="f1", letter_quote=finding["letter_quote"])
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
    b["kids"] = [{"name": "Maya"}]
    quote1 = "Robotics club registration is Tuesday September 8"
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
        "ftp://x.test/PRIVATE_SENTINEL", "data:text/plain,PRIVATE_SENTINEL", "javascript:fetch('PRIVATE_SENTINEL')",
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
    continuation = "PRIVATE_SENTINEL" if url != "https://x.test/path" else "Volunteers needed!"
    content = safe + " " + url + separator + continuation
    markup = '<' + wrapper + '>' + content + '</' + wrapper + '>'
    b["subject"] = safe + " " + url + "\n" + continuation
    b["delivered_html"] = '<div class="preheader" style="display:none">' + content + '</div>' + markup
    b["sources"][0]["text"] = markup
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": markup}]
    req = request_for(b)
    if url == "https://x.test/path":
        assert "Volunteers needed!" in json.dumps(req)
        assert "https://x.test/path" not in json.dumps(req)
        return
    assert "PRIVATE_SENTINEL" not in json.dumps(req)
    assert safe in req["subject"]



@pytest.mark.parametrize("negation", ["Don't", "Don’t", "Needn't", "Needn’t", "Shouldn't", "Shouldn’t"])
def test_v5_omission_preserves_straight_and_curly_contraction_negation(negation):
    from source_checked_grader import _printed_in_one_surface
    source = "Return library books Friday"
    assert _printed_in_one_surface(source, [negation + " return library books Friday"]) is False
    assert _printed_in_one_surface(negation + " return library books Friday", [source]) is False
    assert _printed_in_one_surface(negation + " return library books Friday", [negation.replace("’", "'") + " return library books Friday"]) is True


@pytest.mark.parametrize("text, expected", [
    ("RSVP?\nOctober 12 is the deadline", "RSVP? October 12 is the deadline"),
    ("Date:Friday, October 9", "Date:Friday, October 9"),
    ("Field trip?\nPack lunch", "Field trip? Pack lunch"),
    ("Questions?\nPermission slip due\nFriday", "Questions? Permission slip due Friday"),
    ("Dr.Smith said return the form Friday.", "Dr.Smith said return the form Friday."),
    ("Please see Ms.Jones on October 12", "Please see Ms.Jones on October 12"),
    ("Time:3pm Reminder:Bring grades K-5:Art", "Time:3pm Reminder:Bring grades K-5:Art"),
    ("Return library books https://x.test/path by Friday", "Return library books by Friday"),
    ("See /reset/FICTIONAL_SECRET and /pair/FICTIONAL_SECRET before October 12", "See and before October 12"),
    ("See 127.0.0.1/reset/FICTIONAL_SECRET before October 12", "See before October 12"),
    ("See bücher.example/reset/FICTIONAL_SECRET before October 12", "See before October 12"),
    ("See portal.example\n.org/FICTIONAL_SECRET before October 12", "See before October 12"),
    ("Email parent@\nexample.test before October 12", "Email before October 12"),
    ("Email parent\n@example.test before October 12", "Email before October 12"),
])
def test_v6_projection_preserves_adjacent_words_and_dates_everywhere(text, expected):
    b = bundle()
    # Include a meaningful event in the fact quote without changing tested text.
    text = "Library permission reminder. " + text
    expected = "Library permission reminder. " + expected
    b["subject"] = text
    markup = "<span>" + text.replace("\n", "<br>") + "</span>"
    b["delivered_html"] = '<div class="preheader" style="display:none">' + markup + '</div>' + markup
    b["sources"][0]["text"] = markup
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": markup}]
    req = request_for(b)
    for surface in [req["subject"], req["letter_visible_text"], req["inbox_preview_text"], req["letter_outline"][0]["text"], req["sources"][0]["text"], req["expected_facts"][0]["source_quote"]]:
        assert surface == expected
    assert "FICTIONAL_SECRET" not in json.dumps(req)


def test_v6_layered_encoding_is_removed_without_losing_deadline():
    from urllib.parse import quote
    from source_checked_grader import _sanitize_text
    link = "https://x.example/reset/FICTIONAL_SECRET"
    for _ in range(4):
        link = quote(link, safe="")
    assert _sanitize_text("Return library books " + link + " by Friday") == "Return library books by Friday"


def test_v6_uncertain_wrapping_stops_without_erasing_prose():
    from source_checked_grader import _sanitize_text
    text = "Details: x.example/info\nPermission\nslip\ndue\nFriday."
    assert _sanitize_text(text) == "Details: Permission slip due Friday."


@pytest.mark.parametrize("source, printed", [
    ("Do not bring toys Friday", "Bring toys Friday, do not forget!"),
    ("Return form Friday not Monday", "Return form Monday not Friday"),
    ("Payment is not due Friday", "Payment is due Friday. Not required for siblings."),
    ("Return the blue form by Friday", "Return the red form by Monday. Blue team plays Friday."),
    ("Oct 9", "Oct 19 is the event and day 9 is practice"),
])
def test_v6_omission_never_pools_words_dates_or_negation(source, printed):
    from source_checked_grader import _printed_in_one_surface
    assert _printed_in_one_surface(source, [printed]) is False


def test_v6_equivalent_negation_and_explicit_deadline_reordering():
    from source_checked_grader import _printed_in_one_surface
    assert _printed_in_one_surface("Do not bring toys Friday", ["Don't bring toys Friday"]) is True
    assert _printed_in_one_surface("Return the blue form by Friday", ["By Friday return the blue form"]) is True


@pytest.mark.parametrize("quote", ["Tues", "Thurs", "Weds", "next Tuesday", "until Friday", "every Monday"])
def test_v6_weekday_only_quotes_are_not_meaningful_facts(quote):
    b = bundle()
    b["sources"][0]["text"] = quote
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": quote}]
    with pytest.raises(ValueError, match="too short or not meaningful"):
        request_for(b)


@pytest.mark.parametrize("words", ["Remember pack", "Complete turn", "Register pay", "Wear pick", "Tues Sept", "Thurs Weds", "Sept noon", "Maya Carter"])
def test_v6_nondistinctive_words_and_full_names_cannot_link_unrelated_events(words):
    b = bundle()
    source = "Piano recital " + words + " September 9"
    printed = "Soccer game " + words + " September 19"
    b["sources"][0]["text"] = source
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": source}]
    b["delivered_html"] = '<p>' + printed + '</p>'
    finding = {"category": "wrong_date", "fact_id": "f1", "source_id": "s1", "source_quote": source, "letter_quote": printed, "reason": "Unrelated fictional events"}
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


def test_v6_visible_text_outside_rows_reaches_outline_and_omission_check():
    from source_checked_grader import letter_outline, _printed_in_one_surface
    html = '<p>Robotics registration Tuesday</p><div>Return library books Friday</div><table role="presentation"><tr><td>Bring blue goggles Monday</td></tr></table>'
    rows = letter_outline(html)
    assert any("Return library books Friday" == row["text"] for row in rows)
    assert any("Bring blue goggles Monday" == row["text"] for row in rows)
    assert _printed_in_one_surface("Return library books Friday", [row["text"] for row in rows])


@pytest.mark.parametrize("shared", ["remember pack", "tues sept noon", "Maya Carter"])
def test_v6_duplicate_cannot_be_proved_by_date_verbs_or_full_name(shared):
    b = bundle()
    quotes = ["Piano recital " + shared, "Soccer game " + shared]
    b["delivered_html"] = ''.join('<p>' + quote + '</p>' for quote in quotes)
    finding = {"category": "duplicate", "letter_quotes": quotes, "reason": "Unrelated fictional events"}
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


def test_v6_previous_prompt_response_is_stale_without_editing_saved_history():
    b = bundle()
    current = request_for(b)
    old = {key: value for key, value in current.items() if key != "prompt_sha256"}
    old["prompt_version"] = "source-checked-letter-review-v5"
    saved = response(b)
    saved["prompt_sha256"] = digest(old)
    report = compare(b, saved)
    assert "stale or mismatched prompt_sha256" in report["validation_errors"]
    assert report["cleanliness_claim_allowed"] is False


@pytest.mark.parametrize("source, actual", [("2026-10-09", "2026-10-19 day 09"), ("10/9/2026", "10/19/2026 day 9")])
def test_v6_numeric_dates_remain_atomic_for_omission(source, actual):
    from source_checked_grader import _printed_in_one_surface
    assert not _printed_in_one_surface(source, [actual])


@pytest.mark.parametrize("text", ["parent@exam\nple.test", "javascript:fetch(\n'FICTIONAL_SECRET')"])
def test_v6_unresolved_split_email_or_script_blocks_projection(text):
    from source_checked_grader import _sanitize_text
    sanitized = _sanitize_text("Questions? " + text + " thanks")
    assert "FICTIONAL_SECRET" not in sanitized
    assert sanitized.startswith("Questions?")


@pytest.mark.parametrize("text, expected", [
    ("Return library books https://x.example/path\n?key=FICTIONAL_SECRET by Friday October 12", "Return library books by Friday October 12"),
    ("Details https://x.example/path\n&key=FICTIONAL_SECRET by Friday", "Details by Friday"),
    ("Return library books custom://server/FICTIONAL_SECRET by Friday", "Return library books by Friday"),
])
def test_v6_overlapping_link_and_continuation_spans_preserve_deadline_all_surfaces(text, expected):
    b = bundle()
    b["subject"] = text
    markup = '<span>' + text.replace("\n", '<br>') + '</span>'
    b["delivered_html"] = '<div class="preheader" style="display:none">' + markup + '</div>' + markup
    b["sources"][0]["text"] = markup
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": markup}]
    req = request_for(b)
    for surface in [req["subject"], req["letter_visible_text"], req["inbox_preview_text"], req["letter_outline"][0]["text"], req["sources"][0]["text"], req["expected_facts"][0]["source_quote"]]:
        assert surface == expected
    assert "FICTIONAL_SECRET" not in json.dumps(req)


def test_v6_unresolved_opaque_uri_scheme_is_not_sent():
    from source_checked_grader import _sanitize_text
    assert _sanitize_text("See urn:FICTIONAL_SECRET by Friday") == "See by Friday"


@pytest.mark.parametrize("text", [
    "See https://x.test/reset/FICTIONAL_SECRET.Return permission slip Friday.",
    "See /reset/FICTIONAL_SECRET).Return permission slip Friday.",
])
def test_v6_punctuation_that_might_join_secret_path_and_sentence_stops_projection(text):
    from source_checked_grader import _sanitize_text
    with pytest.raises(ValueError, match="boundary is ambiguous"):
        _sanitize_text(text)


def test_v6_email_followed_by_sentence_is_removed_without_losing_prose():
    from source_checked_grader import _sanitize_text
    assert "permission slip Friday" in _sanitize_text("See parent@example.test.Return permission slip Friday.")


def test_v6_ordinary_data_label_preserved_and_real_data_uri_removed():
    from source_checked_grader import _sanitize_text
    assert _sanitize_text("Data:Attendance Return library books Friday") == "Data:Attendance Return library books Friday"
    assert _sanitize_text("See data:text/plain,FICTIONAL_SECRET by Friday") == "See by Friday"


def test_v6_lowercase_unregistered_full_name_needs_independent_content_or_binding():
    b = bundle()
    source = "Piano recital maya carter Tuesday"
    printed = "Soccer game maya carter Wednesday"
    b["sources"][0]["text"] = source
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": source}]
    b["delivered_html"] = '<p>' + printed + '</p>'
    finding = {"category": "wrong_date", "fact_id": "f1", "source_id": "s1", "source_quote": source, "letter_quote": printed, "reason": "Unrelated fictional events"}
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]
    b["reviewer_bindings"] = [{"category": "wrong_date", "fact_id": "f1", "letter_quote": printed, "reason": "Private fictional reviewer relation supplied explicitly"}]
    assert len(compare(b, response(b, [finding]))["evidence_validated_model_findings"]) == 1


def test_v6_adversative_clauses_do_not_hide_exact_printed_obligation():
    from source_checked_grader import _printed_in_one_surface
    assert _printed_in_one_surface("Payment is not due Friday", ["Payment is not due Friday but it is due Friday"])
    assert _printed_in_one_surface("Payment is due Friday", ["Payment is due Friday however it is not due Friday"])
    assert _printed_in_one_surface("Return the blue form by Friday", ["By Friday, return the blue form"])


@pytest.mark.parametrize("path", ["/connect/FICTIONAL_SECRET", "/try/result/FICTIONAL_SECRET", "/_replay/FICTIONAL_SECRET", "/r/FICTIONAL_SECRET"])
def test_v6_signed_relative_path_shapes_preserve_adjacent_dates(path):
    from source_checked_grader import _sanitize_text
    assert _sanitize_text("Return library books " + path + " by October 12") == "Return library books by October 12"
    assert _sanitize_text("Grades K/5 and 3/4 math on October 12") == "Grades K/5 and 3/4 math on October 12"


def test_v6_duplicate_lowercase_unregistered_full_name_does_not_establish_topic():
    b = bundle()
    quotes = ["Piano recital maya carter", "Soccer game maya carter"]
    b["delivered_html"] = ''.join('<p>' + quote + '</p>' for quote in quotes)
    finding = {"category": "duplicate", "letter_quotes": quotes, "reason": "Names alone do not establish the event"}
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


@pytest.mark.parametrize("text", ["Return form.Friday October 9", "Pack lunch.Please bring water Friday.", "Return form.friday October 9", "Pack lunch.please bring water Friday."])
def test_v6_domain_or_sentence_punctuation_preserves_plain_prose(text):
    from source_checked_grader import _sanitize_text
    assert _sanitize_text(text) == text


@pytest.mark.parametrize("text, expected", [
    ("Email:parent@example.test before Friday", "Email: before Friday"),
    ("RSVP(parent@example.test) by Friday", "RSVP() by Friday"),
])
def test_v6_email_removal_preserves_labels_and_parentheses(text, expected):
    from source_checked_grader import _sanitize_text
    assert _sanitize_text(text) == expected


@pytest.mark.parametrize("printed", ["By October 9, return the blue form", "By Oct. 9, return the blue form", "By 2026-10-09, return the blue form"])
def test_v6_leading_calendar_deadline_comma_preserves_same_obligation(printed):
    from source_checked_grader import _printed_in_one_surface
    assert _printed_in_one_surface("Return the blue form by October 9", [printed])
    assert not _printed_in_one_surface("Return the blue form by October 19", [printed])


def test_v6_explicit_calendar_deadline_year_cannot_change_in_reorder():
    from source_checked_grader import _printed_in_one_surface
    assert not _printed_in_one_surface("Return the blue form by 2025-10-09", ["By 2026-10-09, return the blue form"])
    assert _printed_in_one_surface("Return the blue form by 2026-10-09", ["By October 9, 2026, return the blue form"])


@pytest.mark.parametrize("text", [
    "See https://x.test/reset/FICTIONAL_SECRET.return permission slip Friday.",
    "See /connect/FICTIONAL_SECRET).return permission slip Friday.",
])
def test_v6_opaque_private_path_punctuation_boundary_is_withheld(text):
    from source_checked_grader import _sanitize_text
    with pytest.raises(ValueError, match="boundary is ambiguous"):
        _sanitize_text(text)


def test_v6_email_adjacent_to_plain_sentence_preserves_sentence():
    from source_checked_grader import _sanitize_text
    assert "permission slip Friday" in _sanitize_text("See parent@example.test.return permission slip Friday.")


@pytest.mark.parametrize("registry", [None, [], [{}], [{"name": ""}], [{"name": " "}], [" "], "Maya", [123], [{"name": 123}]])
def test_v6_missing_or_invalid_registry_cannot_authorize_relation(registry):
    b = bundle()
    b["kids"] = registry
    source = "Piano recital maya jane carter Tuesday"
    printed = "Soccer game maya jane carter Wednesday"
    b["sources"][0]["text"] = source
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": source}]
    b["delivered_html"] = '<p>' + printed + '</p>'
    finding = {"category": "wrong_date", "fact_id": "f1", "source_id": "s1", "source_quote": source, "letter_quote": printed, "reason": "Unknown names do not prove an event relation"}
    assert request_for(b)["registered_child_names_available"] is False
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


def test_v6_valid_fictional_registry_allows_two_independent_topic_anchors():
    b = bundle()
    b["kids"] = [{"name": "Maya Jane Carter"}]
    source = "Maya Jane Carter robotics fundraiser Tuesday"
    printed = "Maya Jane Carter robotics fundraiser Wednesday"
    b["sources"][0]["text"] = source
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": source}]
    b["delivered_html"] = '<p>' + printed + '</p>'
    finding = {"category": "wrong_date", "fact_id": "f1", "source_id": "s1", "source_quote": source, "letter_quote": printed, "reason": "Two event topic anchors survive name removal"}
    assert request_for(b)["registered_child_names_available"] is True
    assert len(compare(b, response(b, [finding]))["evidence_validated_model_findings"]) == 1


def test_v6_private_binding_must_belong_to_frozen_review_state():
    b = bundle()
    b["reviewer_bindings"] = [{"category": "wrong_date", "fact_id": "f1", "letter_quote": "Tuesday September 8", "reason": "Private fictional reviewer relation"}]
    finding = {"category": "wrong_date", "fact_id": "f1", "source_id": "s1", "source_quote": b["expected_facts"][0]["source_quote"], "letter_quote": "Tuesday September 8", "reason": "Date differs"}
    b["label_state"]["frozen"] = False
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


@pytest.mark.parametrize("registry", [[], [{}], [{"name": ""}], [" "]])
def test_v6_invalid_registry_cannot_authorize_duplicate(registry):
    b = bundle()
    b["kids"] = registry
    quote = "Robotics registration Tuesday September 8"
    b["delivered_html"] = '<p>' + quote + '</p><p>' + quote + '</p>'
    finding = {"category": "duplicate", "letter_quotes": [quote, quote], "reason": "Proposed repeated event without person context"}
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


@pytest.mark.parametrize(("text", "expected"), [
    ("Follow us @OakwoodPTA", "Follow us @OakwoodPTA"),
    ("Lunch@noon", "Lunch@noon"),
    ("Hotel:Marriott Downtown", "Hotel:Marriott Downtown"),
    ("Pastel:blue", "Pastel:blue"),
    ("fee=$5 Due=Oct9", "fee=$5 Due=Oct9"),
    ("Questions?jane@x.example", "Questions?"),
    ("Sign up https://school.example/join\nVolunteers needed!", "Sign up Volunteers needed!"),
])
def test_v7_ordinary_school_email_text_and_link_boundaries(text, expected):
    from source_checked_grader import _sanitize_text
    assert _sanitize_text(text) == expected


def test_v7_newline_ends_a_link_and_preserves_ordinary_following_instructions():
    from source_checked_grader import _sanitize_text
    assert _sanitize_text("Sign up https://school.example/join\nVOLUNTEERS_NEEDED tomorrow") == "Sign up VOLUNTEERS_NEEDED tomorrow"


@pytest.mark.parametrize("quote", ["No school Friday", "Pay $5 by Friday", "Bring $5"])
def test_v7_common_source_fact_phrases_are_meaningful(quote):
    from source_checked_grader import _source_quote_meaningful
    assert _source_quote_meaningful(quote)


@pytest.mark.parametrize("quote", ["Tuesdays", "last Friday", "Wednesday morning", "weekdays", "every Thursday", "until Friday"])
def test_v7_weekday_only_source_quotes_are_not_meaningful(quote):
    from source_checked_grader import _source_quote_meaningful
    assert not _source_quote_meaningful(quote)


@pytest.mark.parametrize("word", [
    "registration", "remembering", "packing", "payment", "pickup", "morning", "afternoon", "Thursdays", "signed",
])
def test_v7_generic_word_inflections_do_not_link_unrelated_events(word):
    b = bundle()
    b["kids"] = ["Maya", "Noah", "Leo"]
    companion = "payment" if word == "registration" else "registration"
    source_quote = "Maya Piano recital " + word + " " + companion + " Tuesday September 8"
    letter_quote = "Maya Soccer fundraiser " + word + " " + companion + " Wednesday September 9"
    b["sources"][0]["text"] = source_quote
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": source_quote}]
    b["delivered_html"] = "<p>" + letter_quote + "</p>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    finding = {"category": "wrong_date", "fact_id": "f1", "source_id": "s1", "source_quote": source_quote, "letter_quote": letter_quote, "reason": "These are unrelated events."}
    assert not compare(b, response(b, [finding]))["evidence_validated_model_findings"]


def test_v7_nested_div_text_is_visible_for_omission_check_and_cancellation_stays_reviewable():
    from source_checked_grader import _printed_in_one_surface, letter_outline
    html = "<div><div>Return library form by Friday</div></div>"
    rows = letter_outline(html)
    assert any("Return library form by Friday" in row["text"] for row in rows)
    assert _printed_in_one_surface("Return library form by Friday", [row["text"] for row in rows])
    assert not _printed_in_one_surface("Bring toys Friday", ["Bring toys Friday is cancelled"])


def test_v7_orphan_nested_div_text_keeps_word_boundaries_in_omission_surface():
    b = bundle()
    source_quote = "Return the blue form Friday"
    b["sources"][0]["text"] = source_quote
    b["expected_facts"] = [{"id": "f1", "source_id": "s1", "source_quote": source_quote}]
    b["delivered_html"] = "<div>Hello<div>Return the blue form</div>Friday</div>"
    b["delivery_provenance"]["html_sha256"] = hashlib.sha256(b["delivered_html"].encode()).hexdigest()
    finding = {"category": "omission", "missing_fact_id": "f1", "source_id": "s1", "source_quote": source_quote, "reason": "Proposed missing form"}
    report = compare(b, response(b, [finding]))
    assert any("already printed" in error for error in report["per_category"]["omission"]["validation_errors"])


@pytest.mark.parametrize("link", [
    "/pair/<tok>", '/pair/"tok"', "/resetSECRET", r"school\example/pair/PRIVATE_VALUE",
    r"school\\example/pair/PRIVATE_VALUE", "school．example/pair/PRIVATE_VALUE",
])
def test_v7_signed_relative_and_obfuscated_hosts_are_removed(link):
    from source_checked_grader import _sanitize_text
    result = _sanitize_text("Return the form " + link + " by Friday")
    assert result == "Return the form by Friday"
    assert "PRIVATE_VALUE" not in result and "tok" not in result


@pytest.mark.parametrize("link", [
    "/pair/abc.return", "/reset/abc.return", "https://school.example/path?t=abc.return",
    'https://school.example/pair/"opaquevalue"',
])
def test_v7_short_or_quoted_signed_tokens_never_leave_a_suffix(link):
    from source_checked_grader import ProjectionAmbiguity, _sanitize_text
    try:
        result = _sanitize_text("Go " + link + " permission slip Friday")
    except ProjectionAmbiguity:
        return
    assert "abc.return" not in result and "opaquevalue" not in result


def test_v7_layered_encoded_link_is_removed_without_decoding_ordinary_percent_text():
    from urllib.parse import quote
    from source_checked_grader import _sanitize_text
    link = "https://school.example/pair/PRIVATE_VALUE"
    link = quote(quote(link, safe=""), safe="")
    assert _sanitize_text("Return the form " + link + " by Friday") == "Return the form by Friday"
    assert _sanitize_text("The ad uses 25%ad copy") == "The ad uses 25%ad copy"


def test_v7_encoded_link_inside_parentheses_and_after_label_keeps_neighbors():
    from urllib.parse import quote
    from source_checked_grader import _sanitize_text
    link = "https://school.example/pair/PRIVATE_VALUE"
    link = quote(quote(link, safe=""), safe="")
    text = "Email jane@\nschool.example then (" + link + ") Pay $5 Friday"
    result = _sanitize_text(text)
    assert result == "Email then ( Pay $5 Friday"
