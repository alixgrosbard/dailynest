import importlib.util
from pathlib import Path
from types import SimpleNamespace

import link_fetcher


_SPEC = importlib.util.spec_from_file_location(
    "gmail_client_real_extraction_coverage",
    Path(__file__).parents[1] / "gmail_client.py",
)
gmail_client = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(gmail_client)


class _Request:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


class _Messages:
    def __init__(self, message):
        self.message = message

    def get(self, **_kwargs):
        return _Request(self.message)


class _Service:
    def __init__(self, message):
        self.message = message

    def users(self):
        return SimpleNamespace(messages=lambda: _Messages(self.message))


def _client(monkeypatch, payload):
    client = gmail_client.GmailClient.__new__(gmail_client.GmailClient)
    client.service = _Service({
        "threadId": "thread-1",
        "snippet": "snippet",
        "payload": payload,
    })
    monkeypatch.setattr(client, "_extract_body", lambda _payload: "Email body")
    monkeypatch.setattr(client, "_extract_ics_attachments", lambda *_args: "")
    monkeypatch.setattr(client, "_extract_docx_attachments", lambda *_args: "")
    monkeypatch.setattr(client, "_extract_image_attachments", lambda *_args: "")
    monkeypatch.setattr(client, "_extract_raw_html", lambda _payload: "")
    return client


def test_xlsx_truncation_is_reported_as_partial_without_changing_legacy_body(monkeypatch):
    payload = {"mimeType": "multipart/mixed", "parts": [{
        "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "filename": "schedule.xlsx", "body": {"attachmentId": "sheet-1"},
    }]}
    client = _client(monkeypatch, payload)
    monkeypatch.setattr(client, "_extract_pdf_text_with_status", lambda *_args: {
        "text": "", "parts": 0, "errored": 0, "empty": 0,
        "ocred": 0, "empty_filenames": [],
    })
    xlsx = "[schedule.xlsx]\n[Sheet: Fall]\nrow\n[truncated after 100 rows]"
    monkeypatch.setattr(client, "_extract_xlsx_attachments", lambda *_args: xlsx)

    legacy = client._get_email_details("m1")
    detailed = client._get_email_details("m1", include_source_parts=True)

    assert detailed["body"] == legacy["body"]
    part = next(p for p in detailed["source_parts"] if p["title"] == "schedule.xlsx")
    assert part["metadata"] == {
        "representation": "extracted_text",
        "original_source_archived": False,
        "coverage": "partial",
        "extraction_limits": {"max_rows_per_sheet": 100},
    }


def test_mixed_pdf_success_does_not_claim_complete_coverage(monkeypatch):
    payload = {"mimeType": "multipart/mixed", "parts": [
        {"mimeType": "application/pdf", "filename": "good.pdf", "body": {"attachmentId": "a"}},
        {"mimeType": "application/pdf", "filename": "missing.pdf", "body": {"attachmentId": "b"}},
    ]}
    client = _client(monkeypatch, payload)
    monkeypatch.setattr(client, "_extract_pdf_text_with_status", lambda *_args: {
        "text": "[good.pdf]\nField day is Friday", "parts": 2,
        "errored": 1, "empty": 0, "ocred": 0, "empty_filenames": [],
    })
    monkeypatch.setattr(client, "_extract_xlsx_attachments", lambda *_args: "")

    detailed = client._get_email_details("m2", include_source_parts=True)
    good = next(p for p in detailed["source_parts"] if p["title"] == "good.pdf")
    missing = next(p for p in detailed["source_parts"] if p["title"] == "missing.pdf")

    assert good["metadata"]["coverage"] == "unknown"
    assert good["metadata"]["original_source_archived"] is False
    assert good["metadata"]["extraction_limits"] == {
        "max_ocr_pages": 6, "max_ocr_images": 8,
    }
    assert missing["extraction_status"] == "failed"
    assert missing["metadata"]["coverage"] == "unknown"


def test_link_parts_keep_only_their_own_text_and_report_known_caps(monkeypatch):
    payload = {"mimeType": "text/html", "headers": []}
    client = _client(monkeypatch, payload)
    monkeypatch.setattr(client, "_extract_pdf_text_with_status", lambda *_args: {
        "text": "", "parts": 0, "errored": 0, "empty": 0,
        "ocred": 0, "empty_filenames": [],
    })
    monkeypatch.setattr(client, "_extract_xlsx_attachments", lambda *_args: "")
    monkeypatch.setattr(client, "_extract_raw_html", lambda _payload: "<a href='https://camp.org/a.pdf'>A</a>")
    monkeypatch.setattr(link_fetcher, "_camp_link_fetch_enabled", lambda: True)
    monkeypatch.setattr(link_fetcher, "fetch_linked_camp_content", lambda *_args, **_kwargs: (
        "\naggregate A only",
        [
            {"url": "https://camp.org/a.pdf", "reason": "direct_file", "chars": 60_000,
             "text": "A" * 60_000, "coverage": "partial"},
            {"url": "https://camp.org/b.pdf", "reason": "duplicate", "chars": 0},
            {"url": "https://camp.org/c.pdf", "reason": "fetch_error", "chars": 0},
            {"url": "https://camp.org/details", "reason": "web_page", "chars": 25},
        ],
    ))

    detailed = client._get_email_details("m3", include_source_parts=True)
    by_url = {p["source_url"]: p for p in detailed["source_parts"] if p["source_url"]}

    assert by_url["https://camp.org/a.pdf"]["body"] == "A" * 60_000
    assert by_url["https://camp.org/a.pdf"]["metadata"]["coverage"] == "partial"
    assert by_url["https://camp.org/a.pdf"]["metadata"]["extraction_limits"] == {
        "max_pdf_pages": 50, "max_text_chars": 60_000,
    }
    assert by_url["https://camp.org/b.pdf"]["body"] == ""
    assert by_url["https://camp.org/c.pdf"]["body"] == ""
    missing_text = by_url["https://camp.org/details"]
    assert missing_text["body"] == ""
    assert missing_text["extraction_status"] == "failed"
    assert missing_text["metadata"]["extraction_limits"] == {
        "max_text_chars": 60_000,
    }


def test_unfetched_html_links_are_one_inventory_not_thousands_of_sources(monkeypatch):
    payload = {"mimeType": "text/html", "headers": []}
    client = _client(monkeypatch, payload)
    monkeypatch.setattr(client, "_extract_pdf_text_with_status", lambda *_args: {
        "text": "", "parts": 0, "errored": 0, "empty": 0,
        "ocred": 0, "empty_filenames": [],
    })
    monkeypatch.setattr(client, "_extract_xlsx_attachments", lambda *_args: "")
    monkeypatch.setattr(
        client, "_extract_raw_html",
        lambda _payload: "".join(
            f"<a href='https://tracking.example/{index}'>pixel</a>"
            for index in range(500)))
    monkeypatch.setattr(link_fetcher, "_camp_link_fetch_enabled", lambda: False)

    detailed = client._get_email_details("m4", include_source_parts=True)

    assert not [part for part in detailed["source_parts"]
                if part["kind"] == "linked_page"]
    inventory = detailed["source_link_inventory"]
    assert inventory["unfetched_count"] == 500
    assert inventory["unfetched_urls"][0] == "https://tracking.example/0"
    assert inventory["unfetched_urls"][499] == "https://tracking.example/499"
