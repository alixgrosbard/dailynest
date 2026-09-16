"""Strict local conversion of captured Gmail MIME into writer email input.

This module is deliberately an input boundary.  It reads JSON files supplied
by a capture job, decodes textual MIME parts, and returns dictionaries shaped
like the dictionaries produced by ``GmailClient._get_email_details``.  It
does not import Gmail, a database, a model client, a renderer, or a delivery
transport, and it never fetches a URL or attachment.
"""

from __future__ import annotations

import base64
import binascii
import copy
import json
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterable


_HEADER_ALIASES = {
    "subject": ("subject", "Subject"),
    "sender": ("sender", "from", "From"),
    "date": ("date", "Date"),
    "to": ("to", "To"),
}
_CLOCK_ALIASES = ("internal_date", "internalDate", "received_at", "source_timestamp")
_MAILBOX_ALIASES = ("source_mailbox_user_id", "mailbox_user_id", "source_mailbox_id")
_MIME_ALIASES = ("mime_type", "mimeType", "content_type", "Content-Type")
_PARTS_ALIASES = ("parts", "children")
_CONTENT_ALIASES = ("base64_url_content", "base64UrlContent", "data",
                    "base64url", "base64_url", "encoded")
_DECODED_ALIASES = ("content", "text", "decoded", "body_text")
_SCOPE_KEYS = (
    "capture_version", "capture_method", "query", "gmail_date_semantics",
    "timezone", "selection_policy", "candidate_count", "selected_count",
    "omitted_candidate_count", "cap", "max_results_requested",
    "next_page_token", "returned_page_count", "result_size_estimate",
)


class CapturedGmailAdapterError(ValueError):
    """Raised only for an unreadable fixture container, not source errors."""


class _HTMLText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag.casefold() in {"script", "style", "head"}:
            self._skip += 1
            return
        if not self._skip and tag.casefold() in {"p", "div", "li", "br", "tr", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag.casefold() in {"script", "style", "head"} and self._skip:
            self._skip -= 1
        elif not self._skip and tag.casefold() in {"p", "div", "li", "tr", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.count = 0

    def handle_starttag(self, tag, attrs):
        if tag.casefold() == "a" and dict(attrs).get("href"):
            self.count += 1


def _read_json(path: str | Path, label: str) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise CapturedGmailAdapterError(f"cannot read {label} fixture") from exc


def _nonempty_string(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def _header_values(container: dict, field: str) -> list[str]:
    values = []
    for alias in _HEADER_ALIASES[field]:
        value = container.get(alias)
        if isinstance(value, str) and value.strip():
            values.append(value.strip())
    for header in container.get("headers") or []:
        if not isinstance(header, dict):
            continue
        if str(header.get("name") or "").casefold() in {
                alias.casefold() for alias in _HEADER_ALIASES[field]}:
            value = header.get("value")
            if isinstance(value, str) and value.strip():
                values.append(value.strip())
    return values


def _one_header(container: dict, field: str, errors: list[dict], index: int,
                required: bool = True) -> str:
    values = _header_values(container, field)
    unique = list(dict.fromkeys(values))
    if not unique:
        if required:
            errors.append({"code": "missing_header", "field": field,
                           "record_index": index})
        return ""
    if len(unique) > 1:
        errors.append({"code": "ambiguous_header", "field": field,
                       "record_index": index})
        return ""
    return unique[0]


def _parse_sender_date(value: str) -> bool:
    try:
        parsed = parsedate_to_datetime(value)
        return parsed is not None
    except (TypeError, ValueError, OverflowError):
        return False


def _normalize_clock(value, *, epoch_milliseconds=False) -> tuple[datetime | None, str]:
    if epoch_milliseconds and isinstance(value, int) and not isinstance(value, bool):
        if value <= 0:
            return None, ""
        try:
            seconds, milliseconds = divmod(value, 1000)
            instant = (datetime.fromtimestamp(seconds, tz=timezone.utc) +
                       timedelta(milliseconds=milliseconds))
        except (OverflowError, OSError, ValueError):
            return None, ""
        return instant, _format_clock(instant)
    if epoch_milliseconds and isinstance(value, (float, bool)):
        # Gmail internalDate is an integer millisecond clock.  Do not accept
        # a floating-point approximation or boolean as an identity source.
        return None, ""
    if epoch_milliseconds and isinstance(value, str) and value.isdigit():
        return _normalize_clock(int(value), epoch_milliseconds=True)
    raw = _nonempty_string(value)
    if not raw:
        return None, ""
    # Date-only values are not receipt clocks.  Naive date-times are accepted
    # because the existing state canonicalizer treats them as UTC wall time.
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return None, ""
    try:
        instant = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None, ""
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    instant = instant.astimezone(timezone.utc)
    return instant, _format_clock(instant)


def _format_clock(instant: datetime) -> str:
    if instant.microsecond:
        # Preserve the source clock's exact instant.  Gmail's integer
        # internalDate is millisecond precision, while ISO capture wrappers
        # may carry more precision and must not be silently truncated.
        value = instant.isoformat(timespec="microseconds")
        value = value[:-6].rstrip("0").rstrip(".") + value[-6:]
    else:
        value = instant.isoformat(timespec="seconds")
    return value.replace("+00:00", "Z")


def _decode_base64url(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("encoded body is not text")
    if (re.search(r"\s", value) or
            not re.fullmatch(r"[A-Za-z0-9_-]*={0,2}", value)):
        raise ValueError("invalid base64url")
    unpadded = value.rstrip("=")
    padding = len(value) - len(unpadded)
    required_padding = (-len(unpadded)) % 4
    if len(unpadded) % 4 == 1 or (padding and padding != required_padding):
        raise ValueError("invalid base64url")
    try:
        raw = base64.b64decode(unpadded + "=" * required_padding,
                               altchars=b"-_", validate=True)
        return raw.decode("utf-8")
    except (ValueError, UnicodeError, binascii.Error) as exc:
        raise ValueError("invalid base64url") from exc


def _mime_type(part: dict) -> str:
    for key in _MIME_ALIASES:
        value = part.get(key)
        if isinstance(value, str) and value.strip():
            return value.split(";", 1)[0].strip().casefold()
    return ""


def _body_text(part: dict) -> tuple[str, bool]:
    body = part.get("body")
    if not isinstance(body, dict):
        body = {}
    encoded = next((body[key] for key in _CONTENT_ALIASES
                    if key in body and body[key] is not None), None)
    if encoded is not None:
        return _decode_base64url(encoded), True
    for key in _DECODED_ALIASES:
        if key not in body or body[key] is None:
            continue
        if not isinstance(body[key], str):
            raise ValueError("decoded body is not text")
        return body[key], False
    return "", False


def _children(part: dict) -> Iterable[dict]:
    for key in _PARTS_ALIASES:
        if key in part:
            value = part.get(key)
            if not isinstance(value, list):
                return
            yield from (child for child in value if isinstance(child, dict))
            return


def _html_to_text(value: str) -> str:
    # Use the app's normal lightweight converter when installed.  This import
    # is optional and is not a provider or transport dependency.
    try:
        import html2text
        converter = html2text.HTML2Text()
        converter.body_width = 0
        converter.ignore_links = False
        return converter.handle(value).strip()
    except Exception:
        parser = _HTMLText()
        try:
            parser.feed(value)
            return re.sub(r"[ \t]+", " ", "".join(parser.parts)).strip()
        except Exception as exc:
            raise ValueError("unparseable HTML body") from exc


def _url_count(value: str) -> int:
    parser = _Links()
    try:
        parser.feed(value)
        return parser.count
    except Exception:
        return 0


def _plain_url_count(value: str) -> int:
    values = re.findall(r"https?://[^\s<>\"']+", str(value or ""), flags=re.IGNORECASE)
    return len(dict.fromkeys(value.rstrip(".,;:!?)]}") for value in values))


def _source_class(record: dict) -> str:
    for key in ("source_class", "source_classification", "class", "category"):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().casefold()
    reason = str(record.get("selection_reason") or "").strip().casefold()
    match = re.match(r"exclude(?:d)?\s*:\s*([^;]+)", reason)
    return match.group(1).strip() if match else ""


def _exclusion_class(record: dict) -> str:
    reason = str(record.get("selection_reason") or "").strip().casefold()
    if reason.startswith(("exclude:", "excluded:")):
        match = re.match(r"exclude(?:d)?\s*:\s*([^;]+)", reason)
        return match.group(1).strip() if match else "unspecified"
    if record.get("excluded") is True:
        return _source_class(record) or "unspecified"
    return ""


def _manifest_exclusion_class(record: dict, manifest: dict) -> str:
    """Read only explicit manifest exclusion declarations.

    Capture jobs may put the declaration on the record (the preferred shape)
    or in a small top-level ``exclusions`` table.  No exclusion is inferred
    from sender, subject, or body text.
    """
    direct = _exclusion_class(record)
    if direct:
        return direct
    source_id = record.get("id")
    source_class = _source_class(record)
    declared = manifest.get("excluded_source_classes") or []
    if isinstance(declared, (list, tuple, set)) and source_class in {
            str(value).strip().casefold() for value in declared}:
        return source_class or "unspecified"
    exclusions = manifest.get("exclusions") or manifest.get("excluded_records") or []
    if isinstance(exclusions, dict):
        exclusions = [exclusions]
    if isinstance(exclusions, list):
        for item in exclusions:
            if not isinstance(item, dict) or item.get("id") != source_id:
                continue
            value = (item.get("source_class") or item.get("class") or
                     item.get("kind"))
            if isinstance(value, str) and value.strip():
                return value.strip().casefold()
    return ""


def _manifest_record_map(manifest: dict, errors: list[dict]):
    records = manifest.get("per_record")
    if not isinstance(records, list):
        raise CapturedGmailAdapterError("manifest per_record must be a list")
    by_id = {}
    duplicates = set()
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            errors.append({"code": "invalid_manifest_record", "record_index": index})
            continue
        source_id = record.get("id")
        if not isinstance(source_id, str) or not source_id.strip():
            errors.append({"code": "missing_manifest_id", "record_index": index})
            continue
        if source_id in by_id:
            duplicates.add(source_id)
            errors.append({"code": "duplicate_manifest_id", "record_index": index})
        else:
            by_id[source_id] = record
    return by_id, duplicates


def _mime_record_map(responses: list, errors: list[dict]):
    by_id = {}
    duplicates = set()
    for index, record in enumerate(responses):
        if not isinstance(record, dict):
            errors.append({"code": "invalid_mime_record", "record_index": index})
            continue
        source_id = record.get("id")
        if not isinstance(source_id, str) or not source_id.strip():
            errors.append({"code": "missing_mime_id", "record_index": index})
            continue
        if source_id in by_id:
            duplicates.add(source_id)
            errors.append({"code": "duplicate_mime_id", "record_index": index})
        else:
            by_id[source_id] = record
    return by_id, duplicates


def _convert_record(record: dict, manifest_record: dict, index: int,
                    mailbox_user_id: str, errors: list[dict]) -> dict | None:
    payload = record.get("payload")
    if not isinstance(payload, dict):
        errors.append({"code": "missing_payload", "record_index": index})
        return None
    local_errors: list[dict] = []
    subject = _one_header(payload, "subject", local_errors, index)
    sender = _one_header(payload, "sender", local_errors, index)
    sender_date = _one_header(payload, "date", local_errors, index)
    recipient = _one_header(payload, "to", local_errors, index, required=False)
    if sender_date and not _parse_sender_date(sender_date):
        local_errors.append({"code": "unparseable_header", "field": "date",
                             "record_index": index})
    clock_candidates = []
    for key in _CLOCK_ALIASES:
        if key not in record:
            continue
        instant, normalized = _normalize_clock(
            record[key], epoch_milliseconds=key in {"internal_date", "internalDate", "received_at"})
        if not normalized:
            local_errors.append({"code": "unparseable_clock", "field": key,
                                 "record_index": index})
        else:
            clock_candidates.append((instant, normalized))
    if not clock_candidates:
        local_errors.append({"code": "unparseable_clock", "record_index": index})
        clock = ""
    elif len({instant for instant, _normalized in clock_candidates}) != 1:
        local_errors.append({"code": "ambiguous_clock", "record_index": index})
        clock = ""
    else:
        clock = max((normalized for _instant, normalized in clock_candidates), key=len)

    mailbox_candidates = [mailbox_user_id]
    for key in _MAILBOX_ALIASES:
        if key not in record:
            continue
        value = record[key]
        if not isinstance(value, str) or not value.strip():
            local_errors.append({"code": "unparseable_mailbox_identity", "field": key,
                                 "record_index": index})
        else:
            mailbox_candidates.append(value.strip())
    if len(set(mailbox_candidates)) != 1:
        local_errors.append({"code": "ambiguous_mailbox_identity", "record_index": index})

    selected_parts: list[tuple[str, str, str]] = []
    archived_html_parts: list[str] = []
    attachment_count = 0
    inline_image_count = 0
    url_count = 0
    decoded_parts: dict[int, tuple[str, bool]] = {}
    decoded_part_errors: set[int] = set()

    def part_is_attached(part: dict, inherited: bool) -> bool:
        body_meta = part.get("body") if isinstance(part.get("body"), dict) else {}
        headers = {
            str(header.get("name") or "").casefold(): str(header.get("value") or "")
            for header in part.get("headers") or [] if isinstance(header, dict)
        }
        return inherited or bool(
            part.get("filename") or body_meta.get("attachment_id") or
            body_meta.get("attachmentId") or
            headers.get("content-disposition", "").casefold().startswith("attachment"))

    def decode_text_part(part: dict, mime: str) -> tuple[str, bool]:
        key = id(part)
        if key in decoded_parts:
            return decoded_parts[key]
        try:
            decoded = _body_text(part)
        except ValueError as exc:
            if key not in decoded_part_errors:
                local_errors.append({"code": "unparseable_body", "record_index": index,
                                     "mime_type": mime, "reason": str(exc)})
                decoded_part_errors.add(key)
            decoded = ("", False)
        decoded_parts[key] = decoded
        return decoded

    def walk_inventory(part: dict, inherited: bool = False):
        nonlocal attachment_count, inline_image_count, url_count
        mime = _mime_type(part)
        attached = part_is_attached(part, inherited)
        if mime.startswith("image/"):
            inline_image_count += 1
        elif attached and mime and not mime.startswith("multipart/"):
            attachment_count += 1
        elif mime and not mime.startswith("text/") and not mime.startswith("multipart/"):
            attachment_count += 1
        body_meta = part.get("body") if isinstance(part.get("body"), dict) else {}
        if attached and mime.startswith("multipart/") and (
                part.get("filename") or body_meta.get("attachment_id") or
                body_meta.get("attachmentId")):
            attachment_count += 1
        if not attached and mime in {"text/plain", "text/html"}:
            content, _encoded = decode_text_part(part, mime)
            if mime == "text/html":
                if content:
                    archived_html_parts.append(content)
                    url_count += _url_count(content)
            elif content:
                url_count += _plain_url_count(content)
        for child in _children(part):
            walk_inventory(child, attached)

    def walk_body(part: dict, inherited: bool = False):
        mime = _mime_type(part)
        if not mime:
            local_errors.append({"code": "unknown_mime", "record_index": index})
            return []
        if part_is_attached(part, inherited):
            return []
        children = list(_children(part))
        if mime == "multipart/alternative":
            # Pick one complete representation subtree.  Flattening all
            # children before choosing a plain leaf loses distinct body
            # segments when a representation itself is multipart/mixed.
            alternatives = [walk_body(child) for child in children]
            plain = next((group for group in alternatives
                          if any(item[0] == "text/plain" for item in group)), None)
            if plain is not None:
                return plain
            return next((group for group in alternatives if group), [])
        if mime.startswith("multipart/"):
            selected = []
            for child in children:
                selected.extend(walk_body(child))
            return selected
        if mime not in {"text/plain", "text/html"}:
            return []
        body_meta = part.get("body") if isinstance(part.get("body"), dict) else {}
        if children and not any(key in body_meta and body_meta[key] is not None
                                for key in _CONTENT_ALIASES + _DECODED_ALIASES):
            selected = []
            for child in children:
                selected.extend(walk_body(child))
            return selected
        content, _encoded = decode_text_part(part, mime)
        return [(mime, content, str(part.get("part_id") or ""))] if content else []

    walk_inventory(payload)
    selected_parts = walk_body(payload)
    body = "\n\n".join(
        _html_to_text(content) if mime == "text/html" else content
        for mime, content, _part_id in selected_parts)
    # Keep every nonattachment HTML fragment as a source archive, including
    # unselected alternatives.  The writer body may prefer plain text, but
    # that choice must not erase captured HTML links or provenance.
    raw_html = "\n\n".join(archived_html_parts)
    if not body.strip():
        local_errors.append({"code": "missing_body", "record_index": index})
    errors.extend(local_errors)
    if local_errors:
        return None

    completeness = "partial" if attachment_count or inline_image_count or url_count else "complete"
    metadata = {
        "completeness": completeness,
        "attachments": {"present_count": attachment_count,
                         "unfetched_count": attachment_count,
                         "fetch_status": "not_fetched" if attachment_count else "not_present"},
        "inline_images": {"present_count": inline_image_count,
                           "unfetched_count": inline_image_count,
                           "fetch_status": "not_fetched" if inline_image_count else "not_present"},
        "urls": {"present_count": url_count, "unfetched_count": url_count,
                 "fetch_status": "not_fetched" if url_count else "not_present"},
        "source_class": _source_class(manifest_record) or "unclassified",
    }
    source_id = record["id"]
    thread_id = record.get("thread_id", record.get("threadId", source_id))
    thread_id = thread_id if isinstance(thread_id, str) and thread_id.strip() else source_id
    return {
        "id": source_id,
        "gmail_id": source_id,
        "source_email_id": source_id,
        "thread_id": thread_id,
        "threadId": thread_id,
        "received_at": clock,
        "source_timestamp": clock,
        "sender": sender,
        "source_sender": sender,
        "subject": subject,
        "source_subject": subject,
        "to": recipient,
        "date": sender_date,
        "body": body,
        "source_body": body,
        "_source_archive_body": body,
        "raw_html": raw_html,
        "_source_archive_raw_html": raw_html,
        "source_mailbox_user_id": mailbox_user_id,
        "mailbox_user_id": mailbox_user_id,
        "fixture_metadata": metadata,
    }


def adapt_captured_gmail_mime(manifest_path: str | Path,
                              records_path: str | Path, *,
                              mailbox_user_id: str,
                              allowed_source_classes: Iterable[str] = ()) -> dict:
    """Convert captured Gmail MIME JSON into strict, local writer input.

    The returned value is JSON-compatible.  ``report.errors`` is intentionally
    populated instead of hidden when one record is unusable.  Callers must
    treat a non-empty error list as an invalid run and must not silently offer
    the partial ``emails`` list to a writer.
    """
    mailbox = _nonempty_string(mailbox_user_id)
    if not mailbox:
        raise CapturedGmailAdapterError("mailbox_user_id is required")
    manifest = _read_json(manifest_path, "manifest")
    records_doc = _read_json(records_path, "MIME records")
    if not isinstance(manifest, dict):
        raise CapturedGmailAdapterError("manifest fixture must be an object")
    if not isinstance(records_doc, dict) or not isinstance(records_doc.get("responses"), list):
        raise CapturedGmailAdapterError("MIME records fixture must contain responses")
    errors: list[dict] = []
    manifest_by_id, manifest_dupes = _manifest_record_map(manifest, errors)
    mime_by_id, mime_dupes = _mime_record_map(records_doc["responses"], errors)
    manifest_ids = set(manifest_by_id)
    mime_ids = set(mime_by_id)
    for _source_id in sorted(mime_ids - manifest_ids):
        errors.append({"code": "extra_mime_id", "record_index": None})
    for _source_id in sorted(manifest_ids - mime_ids):
        errors.append({"code": "missing_mime_id", "record_index": None})
    id_agreement = (manifest_ids == mime_ids and not manifest_dupes and not mime_dupes)
    allowed = {str(value).strip().casefold() for value in allowed_source_classes
               if str(value).strip()}
    emails = []
    excluded = []
    invalid = 0
    for index, record in enumerate(records_doc["responses"]):
        if not isinstance(record, dict) or not isinstance(record.get("id"), str):
            continue
        source_id = record["id"]
        manifest_record = manifest_by_id.get(source_id)
        if manifest_record is None or source_id in manifest_dupes or source_id in mime_dupes:
            continue
        exclusion = _manifest_exclusion_class(manifest_record, manifest)
        if exclusion:
            if exclusion not in allowed:
                errors.append({"code": "unapproved_exclusion", "record_index": index,
                               "source_class": exclusion})
                invalid += 1
            else:
                excluded.append({"record_index": index, "source_class": exclusion})
            continue
        before = len(errors)
        converted = _convert_record(record, manifest_record, index, mailbox, errors)
        if converted is None:
            invalid += 1
        elif len(errors) == before:
            emails.append(converted)
        else:
            invalid += 1

    scope = {key: copy.deepcopy(manifest[key]) for key in _SCOPE_KEYS if key in manifest}
    for key, value in manifest.items():
        if key in scope or key == "per_record":
            continue
        if any(token in key.casefold() for token in ("boundary", "since", "until", "before", "after")):
            scope[key] = copy.deepcopy(value)
    scope_limitations = []
    omitted = manifest.get("omitted_candidate_count")
    if isinstance(omitted, (int, float)) and omitted > 0:
        scope_limitations.append("omitted_candidates")
    if manifest.get("next_page_token") not in (None, ""):
        scope_limitations.append("next_page_token")
    candidate_count = manifest.get("candidate_count")
    selected_count = manifest.get("selected_count")
    if (isinstance(candidate_count, int) and isinstance(selected_count, int)
            and candidate_count > selected_count + int(omitted or 0)):
        scope_limitations.append("unaccounted_candidates")
    scope_complete = not scope_limitations
    valid_emails = emails
    # A strict boundary never hands a writer a silently partial corpus.  Keep
    # the valid count in the report for accounting, but require the caller to
    # repair the fixture before offering any source input when any error exists.
    if errors:
        emails = []
    partial = any(email["fixture_metadata"]["completeness"] == "partial" for email in valid_emails)
    if excluded or not scope_complete:
        partial = True
    report = {
        "status": "invalid" if errors else "ok",
        "evaluation_ready": False,
        "evaluation_status": "NOT_EVALUATION_READY",
        "evaluation_note": (
            "Generic capture conversion only; requires a separately approved "
            "source-selection manifest for evaluation."),
        "errors": errors,
        "id_agreement": id_agreement,
        "counts": {
            "manifest_candidates": len(manifest.get("per_record") or []),
            "mime_records": len(records_doc["responses"]),
            "offered": len(emails),
            "valid_before_strict_rejection": len(valid_emails),
            "excluded": len(excluded),
            "invalid": invalid,
        },
        "accounting": {
            "candidate_count": manifest.get("candidate_count"),
            "selected_count": manifest.get("selected_count"),
            "omitted_candidate_count": manifest.get("omitted_candidate_count"),
            "manifest_record_count": len(manifest.get("per_record") or []),
            "mime_record_count": len(records_doc["responses"]),
        },
        "excluded": excluded,
        "scope_completeness": {"complete": scope_complete,
                                "limitations": scope_limitations},
        "completeness": "partial" if partial or errors else "complete",
        "limitations": {
            "attachments_fetched": False,
            "inline_images_fetched": False,
            "linked_urls_fetched": False,
        },
    }
    return {"emails": emails, "scope": scope, "report": report}
