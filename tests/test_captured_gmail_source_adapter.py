import copy
import json
from pathlib import Path

import pytest

from captured_gmail_source_adapter import adapt_captured_gmail_mime


def _write_fixture(tmp_path, manifest, responses, roster=None):
    manifest_path = tmp_path / "manifest.json"
    records_path = tmp_path / "records.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    records_path.write_text(json.dumps({"responses": responses}), encoding="utf-8")
    roster_path = None
    if roster is not None:
        roster_path = tmp_path / "roster.json"
        roster_path.write_text(json.dumps(roster), encoding="utf-8")
    return manifest_path, records_path, roster_path


def _part(mime_type, *, content=None, data=None, filename="", **body):
    payload_body = dict(body)
    if content is not None:
        payload_body["content"] = content
    if data is not None:
        payload_body["base64_url_content"] = data
    return {
        "mime_type": mime_type,
        "filename": filename,
        "headers": [],
        "parts": [],
        "body": payload_body,
    }


def _message(message_id="msg-1", *, parts=None, headers=None, internal_date="1760000000000"):
    if headers is None:
        headers = [
            {"name": "From", "value": "School <school@example.test>"},
            {"name": "Subject", "value": "A school update"},
            {"name": "Date", "value": "Wed, 08 Oct 2025 12:00:00 +0000"},
            {"name": "To", "value": "parent@example.test"},
        ]
    return {
        "id": message_id,
        "thread_id": "thread-1",
        "internal_date": internal_date,
        "payload": {
            "mime_type": "multipart/mixed" if len(parts or []) != 1 else parts[0]["mime_type"],
            "headers": headers,
            "parts": parts or [],
            "body": {},
        },
    }


def _manifest(messages, *, query="after:1", exclusions=None):
    rows = []
    for message in messages:
        rows.append({
            "id": message["id"],
            "thread_id": message.get("thread_id", "thread-1"),
            "email_ts": "2025-10-08T12:00:00Z",
            "subject": "manifest subject",
            "selection_reason": "bounded exact-window candidate; relevance pending",
            **({"source_class": "marketing", "selection_reason": "excluded:marketing"}
               if message.get("excluded") else {}),
        })
    result = {
        "capture_version": "2",
        "query": query,
        "gmail_date_semantics": "internalDate is the receipt clock",
        "timezone": "America/New_York",
        "selection_policy": "exact supplied selection",
        "candidate_count": len(rows),
        "selected_count": len(rows),
        "omitted_candidate_count": 0,
        "cap": 100,
        "per_record": rows,
    }
    if exclusions is not None:
        result["exclusions"] = exclusions
    return result


def test_nested_multipart_prefers_one_plain_text_and_html_only_fallback(tmp_path):
    nested = {
        "mime_type": "multipart/related",
        "filename": "",
        "headers": [],
        "body": {},
        "parts": [{
            "mime_type": "multipart/alternative",
            "filename": "",
            "headers": [],
            "body": {},
            "parts": [
                _part("text/plain", data="UGxhaW4gZXZlbnQ="),
                _part("text/html", content="<p>HTML duplicate event</p>"),
            ],
        }],
    }
    html_only = _message("msg-2", parts=[_part("text/html", content="<p>HTML only event</p>")])
    first = _message("msg-1", parts=[nested])
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([first, html_only]), [first, html_only])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")

    assert result["report"]["errors"] == []
    assert [row["body"] for row in result["emails"]] == [
        "Plain event", "HTML only event"]
    assert "HTML duplicate event" not in result["emails"][0]["body"]


def test_attachments_and_inline_images_are_metadata_only(tmp_path):
    message = _message("msg-1", parts=[
        _part("text/plain", content="Visible text"),
        _part("application/pdf", filename="schedule.pdf", attachment_id="a1",
              base64_url_content="bm90IHRleHQ="),
        _part("image/jpeg", filename="pixel.jpg", attachment_id="i1",
              base64_url_content="/9j/4AAQ"),
    ])
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([message]), [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")
    email = result["emails"][0]

    assert email["body"] == "Visible text"
    assert "not text" not in email["body"]
    assert email["fixture_metadata"]["attachments"]["unfetched_count"] == 1
    assert email["fixture_metadata"]["inline_images"]["unfetched_count"] == 1
    assert email["fixture_metadata"]["completeness"] == "partial"


def test_text_attachment_is_not_promoted_to_email_body(tmp_path):
    message = _message("msg-1", parts=[
        _part("text/plain", content="Visible text"),
        _part("text/plain", filename="notes.txt", attachment_id="a1",
              base64_url_content="U2Vuc2l0aXZlIGF0dGFjaG1lbnQ="),
    ])
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([message]), [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")

    assert result["emails"][0]["body"] == "Visible text"
    assert result["emails"][0]["fixture_metadata"]["attachments"]["present_count"] == 1


def test_multipart_mixed_preserves_independent_body_segments_once(tmp_path):
    alternative = {
        "mime_type": "multipart/alternative", "filename": "", "headers": [],
        "body": {}, "parts": [
            _part("text/plain", content="Alternative body"),
            _part("text/html", content="Alternative HTML duplicate"),
        ],
    }
    message = _message("msg-1", parts=[
        _part("text/plain", content="First body"), alternative,
        _part("text/plain", content="Third body"),
    ])
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([message]), [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")

    assert result["emails"][0]["body"] == "First body\n\nAlternative body\n\nThird body"
    assert "Alternative HTML duplicate" not in result["emails"][0]["body"]


def test_alternative_prefers_whole_plain_subtree_without_losing_siblings(tmp_path):
    plain_subtree = {
        "mime_type": "multipart/mixed", "filename": "", "headers": [],
        "body": {}, "parts": [
            _part("text/plain", content="Plain segment one"),
            _part("text/plain", content="Plain segment two"),
        ],
    }
    alternative = {
        "mime_type": "multipart/alternative", "filename": "", "headers": [],
        "body": {}, "parts": [
            plain_subtree,
            _part("text/html", content="HTML alternative"),
        ],
    }
    message = _message("msg-1", parts=[alternative])
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([message]), [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")

    assert result["emails"][0]["body"] == "Plain segment one\n\nPlain segment two"
    assert "HTML alternative" not in result["emails"][0]["body"]


def test_attached_multipart_and_all_children_are_excluded_from_body(tmp_path):
    attached = {
        "mime_type": "multipart/mixed", "filename": "archive.eml",
        "headers": [], "body": {"attachment_id": "archive-1"},
        "parts": [_part("text/plain", content="Attached child must not appear")],
    }
    message = _message("msg-1", parts=[
        _part("text/plain", content="Real body"), attached,
    ])
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([message]), [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")

    assert result["emails"][0]["body"] == "Real body"
    assert "Attached child" not in result["emails"][0]["body"]
    assert result["emails"][0]["fixture_metadata"]["attachments"]["present_count"] >= 1


def test_plaintext_urls_are_counted_as_unfetched_limits(tmp_path):
    message = _message("msg-1", parts=[_part(
        "text/plain", content="See https://school.example/a and https://school.example/b")])
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([message]), [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")
    urls = result["emails"][0]["fixture_metadata"]["urls"]

    assert urls["present_count"] == 2
    assert urls["unfetched_count"] == 2
    assert result["report"]["limitations"]["linked_urls_fetched"] is False


def test_unselected_html_urls_and_full_html_archive_are_retained(tmp_path):
    html = '<p>HTML sibling <a href="https://school.example/calendar">calendar</a></p>'
    alternative = {
        "mime_type": "multipart/alternative", "filename": "", "headers": [],
        "body": {}, "parts": [
            _part("text/plain", content="Plain body"), _part("text/html", content=html)
        ],
    }
    message = _message("msg-1", parts=[alternative])
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([message]), [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")
    email = result["emails"][0]

    assert email["body"] == "Plain body"
    assert email["raw_html"] == html
    assert email["fixture_metadata"]["urls"]["present_count"] == 1


def test_multiple_html_body_parts_are_archived_and_inventoried(tmp_path):
    first = '<a href="https://school.example/one">one</a>'
    second = '<a href="https://school.example/two">two</a>'
    message = _message("msg-1", parts=[
        _part("text/html", content=first), _part("text/html", content=second)
    ])
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([message]), [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")
    email = result["emails"][0]

    assert first in email["raw_html"] and second in email["raw_html"]
    assert email["fixture_metadata"]["urls"]["present_count"] == 2


def test_attached_html_is_not_body_or_html_archive(tmp_path):
    attached = _part("text/html", filename="attached.html", attachment_id="a1",
                      content="Attached HTML must not be trusted")
    message = _message("msg-1", parts=[
        _part("text/plain", content="Real body"), attached
    ])
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([message]), [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")
    email = result["emails"][0]

    assert email["body"] == "Real body"
    assert "Attached HTML" not in email["raw_html"]


def test_invalid_base64_is_visible_and_not_replaced_by_content(tmp_path):
    message = _message("msg-1", parts=[
        _part("text/plain", content="would be unsafe fallback", data="not-base64!")
    ])
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([message]), [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")

    assert result["emails"] == []
    assert any(error["code"] == "unparseable_body" for error in result["report"]["errors"])


def test_standard_base64_alphabet_is_not_accepted_as_base64url(tmp_path):
    message = _message("msg-1", parts=[
        _part("text/plain", data="YWJ+")
    ])
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([message]), [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")

    assert result["emails"] == []
    assert any(error["code"] == "unparseable_body"
               for error in result["report"]["errors"])


def test_missing_mime_type_is_visible(tmp_path):
    message = _message("msg-1", parts=[_part("text/plain", content="Body")])
    message["payload"]["parts"][0].pop("mime_type")
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([message]), [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")

    assert result["emails"] == []
    assert any(error["code"] == "unknown_mime" for error in result["report"]["errors"])


def test_manifest_and_mime_ids_must_be_unique_and_exactly_agree(tmp_path):
    first = _message("msg-1", parts=[_part("text/plain", content="One")])
    second = _message("msg-2", parts=[_part("text/plain", content="Two")])
    manifest = _manifest([first, second])
    manifest["per_record"].append(dict(manifest["per_record"][0]))
    extra = _message("msg-extra", parts=[_part("text/plain", content="Extra")])
    manifest_path, records_path, _ = _write_fixture(
        tmp_path, manifest, [first, second, extra])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")
    codes = {error["code"] for error in result["report"]["errors"]}

    assert "duplicate_manifest_id" in codes
    assert "extra_mime_id" in codes
    assert result["report"]["id_agreement"] is False
    assert result["emails"] == []


def test_any_invalid_record_rejects_the_partial_writer_corpus(tmp_path):
    good = _message("msg-1", parts=[_part("text/plain", content="Good")])
    bad = _message("msg-2", parts=[_part("text/plain", data="broken!")])
    manifest_path, records_path, _ = _write_fixture(
        tmp_path, _manifest([good, bad]), [good, bad])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")

    assert result["report"]["status"] == "invalid"
    assert result["report"]["counts"]["valid_before_strict_rejection"] == 1
    assert result["emails"] == []


def test_required_headers_clock_and_provider_aliases_are_normalized(tmp_path):
    message = _message("provider-123", parts=[_part("text/plain", content="Body")])
    original = copy.deepcopy(message)
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([message]), [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-xyz")
    email = result["emails"][0]

    assert email["id"] == email["gmail_id"] == email["source_email_id"] == "provider-123"
    assert email["source_mailbox_user_id"] == email["mailbox_user_id"] == "mailbox-xyz"
    assert email["source_timestamp"] == email["received_at"] == "2025-10-09T08:53:20Z"
    assert email["subject"] == email["source_subject"]
    assert email["sender"] == email["source_sender"]
    assert email["source_body"] == email["body"] == "Body"
    assert message == original


def test_conflicting_mailbox_and_clock_aliases_are_visible(tmp_path):
    message = _message("provider-123", parts=[_part("text/plain", content="Body")])
    message.update({
        "source_timestamp": "2025-10-09T08:53:20.001Z",
        "mailbox_user_id": "other-mailbox",
    })
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([message]), [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-xyz")
    codes = {error["code"] for error in result["report"]["errors"]}

    assert "ambiguous_mailbox_identity" in codes
    assert "ambiguous_clock" in codes
    assert result["emails"] == []


def test_invalid_date_only_clock_is_visible(tmp_path):
    message = _message("msg-1", parts=[_part("text/plain", content="Body")])
    message["source_timestamp"] = "2025-10-09"
    message.pop("internal_date")
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([message]), [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")

    assert any(error["code"] == "unparseable_clock" for error in result["report"]["errors"])


def test_internal_date_float_is_rejected_instead_of_rounded(tmp_path):
    message = _message("msg-1", parts=[_part("text/plain", content="Body")])
    message["internal_date"] = 1760000000000.0
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([message]), [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")

    assert result["emails"] == []
    assert any(error["code"] == "unparseable_clock"
               for error in result["report"]["errors"])


def test_iso_clock_preserves_fractional_precision(tmp_path):
    message = _message("msg-1", parts=[_part("text/plain", content="Body")])
    message.pop("internal_date")
    message["source_timestamp"] = "2025-10-09T08:53:20.123456Z"
    manifest_path, records_path, _ = _write_fixture(tmp_path, _manifest([message]), [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")

    assert result["emails"][0]["source_timestamp"] == "2025-10-09T08:53:20.123456Z"


def test_missing_or_ambiguous_identity_is_visible(tmp_path):
    missing = _message("msg-1", parts=[_part("text/plain", content="Body")], headers=[])
    ambiguous = _message("msg-2", parts=[_part("text/plain", content="Body")], headers=[
        {"name": "From", "value": "one@example.test"},
        {"name": "From", "value": "two@example.test"},
        {"name": "Subject", "value": "Subject"},
        {"name": "Date", "value": "not a date"},
    ])
    manifest_path, records_path, _ = _write_fixture(
        tmp_path, _manifest([missing, ambiguous]), [missing, ambiguous])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")
    codes = {error["code"] for error in result["report"]["errors"]}

    assert "missing_header" in codes
    assert "ambiguous_header" in codes
    assert "unparseable_header" in codes


def test_allowed_exclusion_is_accounted_for_without_being_offered(tmp_path):
    kept = _message("msg-1", parts=[_part("text/plain", content="Kept")])
    excluded = _message("msg-2", parts=[_part("text/plain", content="Excluded")])
    excluded["excluded"] = True
    manifest_path, records_path, _ = _write_fixture(
        tmp_path, _manifest([kept, excluded]), [kept, excluded])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1",
        allowed_source_classes={"marketing"})

    assert [email["id"] for email in result["emails"]] == ["msg-1"]
    assert result["report"]["counts"]["manifest_candidates"] == 2
    assert result["report"]["counts"]["mime_records"] == 2
    assert result["report"]["counts"]["offered"] == 1
    assert result["report"]["counts"]["excluded"] == 1
    assert result["report"]["counts"]["invalid"] == 0
    assert result["report"]["accounting"]["candidate_count"] == 2
    assert result["report"]["excluded"][0]["source_class"] == "marketing"


def test_scope_and_fetch_boundaries_are_copied_verbatim_and_output_is_json_safe(tmp_path):
    message = _message("msg-1", parts=[_part("text/plain", content="Body")])
    manifest = _manifest([message], query="after:123 before:456 -label:foo")
    manifest.update({"max_results_requested": 7, "next_page_token": None,
                     "returned_page_count": 2})
    manifest_path, records_path, _ = _write_fixture(tmp_path, manifest, [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")
    json.dumps(result)

    assert result["scope"]["query"] == "after:123 before:456 -label:foo"
    assert result["scope"]["gmail_date_semantics"] == manifest["gmail_date_semantics"]
    assert result["scope"]["timezone"] == manifest["timezone"]
    assert result["scope"]["max_results_requested"] == 7
    assert result["report"]["evaluation_status"] == "NOT_EVALUATION_READY"


def test_omitted_candidates_or_open_page_token_make_scope_incomplete(tmp_path):
    message = _message("msg-1", parts=[_part("text/plain", content="Body")])
    manifest = _manifest([message])
    manifest.update({"candidate_count": 3, "selected_count": 1,
                     "omitted_candidate_count": 2, "next_page_token": "page-2"})
    manifest_path, records_path, _ = _write_fixture(tmp_path, manifest, [message])

    result = adapt_captured_gmail_mime(
        manifest_path, records_path, mailbox_user_id="mailbox-1")

    assert result["report"]["completeness"] == "partial"
    assert result["report"]["scope_completeness"]["complete"] is False
    assert set(result["report"]["scope_completeness"]["limitations"]) == {
        "omitted_candidates", "next_page_token"
    }
