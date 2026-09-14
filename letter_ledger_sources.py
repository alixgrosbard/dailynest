"""Source contracts for the no-send Letter Ledger household journal.

This module exposes evidence envelopes only.  It deliberately contains no
classification, child selection, row creation, or delivery behavior.
"""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import inspect
import json
import re
from html.parser import HTMLParser
from typing import Any, Dict, Iterable, List, Optional
from email.utils import parsedate_to_datetime
from urllib.parse import quote


SOURCE_KINDS = {
    "gmail", "attachment", "invitation_card", "ics", "ics_event", "linked_page",
    "google_calendar", "published_calendar", "source_segment",
}


def utc_iso(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_utc(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def content_digest(body: str) -> str:
    return hashlib.sha256((body or "").encode("utf-8")).hexdigest()


def split_extracted_chunks(text: str, fallback: str):
    """Split the existing ``[filename]`` extraction format by source."""
    text = (text or "").strip()
    if not text:
        return []
    matches = list(re.finditer(
        r"(?mi)^\[([^\]\n]+\.(?:pdf|ics|docx|xlsx|xls|png|jpe?g|gif|webp))\]\s*\n?",
        text))
    if not matches:
        return [(fallback, text)]
    chunks = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        value = text[match.end():end].strip()
        if value:
            chunks.append((match.group(1).strip() or fallback, value))
    return chunks or [(fallback, text)]


def ics_event_inventory(raw_text, parent_locator):
    """Preserve VEVENT records, including cancellations and exceptions."""
    unfolded = re.sub(r"\r?\n[ \t]", "", str(raw_text or ""))
    events = []
    for index, match in enumerate(re.finditer(
            r"(?ms)^BEGIN:VEVENT\r?\n(.*?)^END:VEVENT\s*$", unfolded)):
        raw = "BEGIN:VEVENT\n" + match.group(1).rstrip() + "\nEND:VEVENT"
        fields = {}
        for line in raw.splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                fields[key.split(";", 1)[0].upper()] = value.strip()
        events.append({
            "locator": f"{parent_locator}:event:{index}",
            "parent_locator": parent_locator,
            "uid": fields.get("UID"),
            "recurrence_id": fields.get("RECURRENCE-ID"),
            "recurrence_rule": fields.get("RRULE"),
            "excluded_dates": fields.get("EXDATE"),
            "status": fields.get("STATUS") or "CONFIRMED",
            "summary": fields.get("SUMMARY") or "Calendar event",
            "raw": raw,
        })
    return events


def mime_source_inventory(payload):
    """Return one inspectable record for every supported MIME child."""
    found = []

    def walk(part, position="0"):
        if not isinstance(part, dict):
            return
        mime = (part.get("mimeType") or "").casefold()
        filename = part.get("filename") or ""
        lower = filename.casefold()
        kind = None
        if mime == "text/calendar" and not filename:
            kind = "invitation_card"
            filename = "invitation card"
        elif lower.endswith(".ics") or mime in {"text/calendar", "application/ics"}:
            kind = "ics"
            filename = filename or "invite.ics"
        elif (lower.endswith((".pdf", ".docx", ".xlsx"))
              or mime == "application/pdf"
              or "wordprocessingml" in mime or "spreadsheetml" in mime
              or mime.startswith("image/")):
            kind = "attachment"
            filename = filename or mime or "unnamed image"
        if kind:
            body = part.get("body") or {}
            found.append({"kind": kind, "locator": body.get("attachmentId") or position,
                          "title": filename, "mime_type": mime})
        for index, child in enumerate(part.get("parts") or []):
            walk(child, f"{position}.{index}")

    walk(payload)
    return found


def html_link_inventory(raw_html, limit=None):
    class Links(HTMLParser):
        def __init__(self):
            super().__init__()
            self.values = []

        def handle_starttag(self, tag, attrs):
            if tag.casefold() != "a":
                return
            values = dict(attrs)
            href = str(values.get("href") or "").strip()
            if href.startswith(("http://", "https://")):
                self.values.append(href)

    parser = Links()
    try:
        parser.feed(raw_html or "")
    except Exception:
        return []
    values = list(dict.fromkeys(parser.values))
    return values[:limit] if limit is not None else values


def stable_source_id(source_family_id: str, kind: str, revision: str,
                     body: str) -> str:
    value = "\x1f".join((source_family_id, kind, revision,
                         content_digest(body)))
    return "src_" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


@dataclass(frozen=True)
class ExtractedSource:
    kind: str
    locator: str
    title: str
    body: str
    extraction_status: str = "extracted"
    extractor_version: str = "unknown"
    source_url: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SourceEnvelope:
    source_id: str
    source_family_id: str
    parent_source_id: Optional[str]
    household_id: str
    account_user_id: str
    kind: str
    observed_at: datetime
    source_date: Optional[datetime]
    title: str
    body: str
    gmail_id: Optional[str]
    thread_id: Optional[str]
    source_url: Optional[str]
    content_digest: str
    extraction_status: str
    extractor_version: str
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        if self.kind not in SOURCE_KINDS:
            raise ValueError(f"unsupported source kind: {self.kind}")
        if not self.content_digest:
            object.__setattr__(self, "content_digest", content_digest(self.body))

    def to_record(self) -> Dict[str, Any]:
        result = asdict(self)
        result["observed_at"] = utc_iso(self.observed_at)
        result["source_date"] = utc_iso(self.source_date)
        result["metadata"] = json.dumps(self.metadata, sort_keys=True)
        return result

    def to_writer_record(self) -> Dict[str, Any]:
        """Keep source-admission audit data out of the editorial prompt."""
        result = self.to_record()
        metadata = dict(self.metadata)
        metadata.pop("source_link_inventory", None)
        result["metadata"] = json.dumps(metadata, sort_keys=True)
        return result

    @classmethod
    def from_record(cls, row: Dict[str, Any]):
        values = dict(row)
        values["observed_at"] = parse_utc(values["observed_at"])
        values["source_date"] = parse_utc(values.get("source_date"))
        metadata = values.get("metadata") or "{}"
        values["metadata"] = (json.loads(metadata)
                              if isinstance(metadata, str) else metadata)
        return cls(**values)


def segment_source(parent: SourceEnvelope, max_body_chars: int) -> List[SourceEnvelope]:
    """Create durable, non-overlapping children whose cores exactly reassemble parent."""
    if max_body_chars <= 0:
        raise ValueError("max_body_chars must be positive")
    body = parent.body or ""
    if len(body) <= max_body_chars:
        return []
    spans = []
    start = 0
    while start < len(body):
        hard_end = min(len(body), start + max_body_chars)
        end = hard_end
        if hard_end < len(body):
            boundary = body.rfind("\n\n", start + 1, hard_end + 1)
            if boundary > start:
                end = boundary + 2
        spans.append((start, end))
        start = end
    result = []
    for index, (start, end) in enumerate(spans):
        value = body[start:end]
        revision = f"{parent.source_id}:{start}:{end}"
        family = f"{parent.source_family_id}:segment:{parent.source_id}"
        result.append(SourceEnvelope(
            source_id=stable_source_id(family, "source_segment", revision, value),
            source_family_id=family, parent_source_id=parent.source_id,
            household_id=parent.household_id,
            account_user_id=parent.account_user_id, kind="source_segment",
            observed_at=parent.observed_at, source_date=parent.source_date,
            title=parent.title,
            body=value, gmail_id=parent.gmail_id, thread_id=parent.thread_id,
            source_url=None, content_digest=content_digest(value),
            extraction_status="extracted", extractor_version="lossless-segment-v1",
            metadata={"parent_source_id": parent.source_id,
                      "parent_content_digest": parent.content_digest,
                      "core_start": start, "core_end": end,
                      "segment_index": index, "segment_count": len(spans),
                      "overlap_chars": 0, "source_completeness": "unverified"}))
    return result


def child_envelopes(parent: SourceEnvelope,
                    parts: Iterable[ExtractedSource]) -> List[SourceEnvelope]:
    children = []
    by_locator = {}

    def build(part, actual_parent):
        family = (f"{parent.source_family_id}:{actual_parent.source_id}:"
                  f"{part.kind}:{part.locator}")
        child = SourceEnvelope(
            source_id=stable_source_id(family, part.kind, part.locator,
                                       part.body),
            source_family_id=family,
            parent_source_id=actual_parent.source_id,
            household_id=parent.household_id,
            account_user_id=parent.account_user_id,
            kind=part.kind,
            observed_at=parent.observed_at,
            source_date=parent.source_date,
            title=part.title,
            body=part.body,
            gmail_id=parent.gmail_id,
            thread_id=parent.thread_id,
            source_url=part.source_url,
            content_digest=content_digest(part.body),
            extraction_status=part.extraction_status,
            extractor_version=part.extractor_version,
            metadata=part.metadata,
        )
        children.append(child)
        by_locator[part.locator] = child

    parts = list(parts)
    for part in parts:
        if not part.metadata.get("parent_locator"):
            build(part, parent)
    for part in parts:
        parent_locator = part.metadata.get("parent_locator")
        if parent_locator:
            build(part, by_locator.get(parent_locator, parent))
    return children


def is_urgent(source: SourceEnvelope, now: datetime) -> bool:
    if source.source_date is None:
        return False
    start = now - timedelta(days=1)
    return start <= source.source_date <= now + timedelta(days=14)


@dataclass(frozen=True)
class IntakeResult:
    sources: List[SourceEnvelope]
    accounts_attempted: List[str]
    unsupported: List[Dict[str, str]] = field(default_factory=list)
    excluded: List[Dict[str, str]] = field(default_factory=list)
    completed_gmail_accounts: List[str] = field(default_factory=list)
    intake_complete: bool = True
    stop_reason: Optional[str] = None


def is_google_summary_email(email):
    sender = _normal_header(email.get("sender"))
    subject = _normal_header(email.get("subject"))
    return ("google" in sender and any(term in subject for term in (
        "summary", "your day", "daily agenda", "weekly agenda")))


def _normal_header(value):
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


class GmailMailbox:
    """Uncapped, paginated root-source iterator over one Gmail account."""
    def __init__(self, gmail_client):
        self.gmail_client = gmail_client

    def set_request_timeout(self, seconds):
        """Use the underlying HTTP transport's cancellation timeout."""
        transport = getattr(self.gmail_client.service, "_http", None)
        if transport is not None and seconds:
            transport.timeout = float(seconds)

    def iter_email_details(self, since: datetime, include_source_parts=True,
                           until: Optional[datetime] = None, checkpoint=None,
                           emit_checkpoint=False, retry_ids=None):
        """Yield details with a restartable position attached to each item.

        The position is deliberately advanced by the caller only after the
        yielded source has been durably journaled.
        """
        until = until or datetime.now(timezone.utc)
        query = f"after:{int(since.timestamp())} before:{int(until.timestamp())}"
        state = checkpoint or {}
        page_token = state.get("page_token")
        item_index = int(state.get("item_index") or 0)
        saved_page_ids = state.get("page_ids")
        for retry_id in retry_ids or state.get("retry_message_ids") or []:
            try:
                details = self.gmail_client._get_email_details(
                    retry_id, include_source_parts=include_source_parts)
                value = details or {"id": str(retry_id),
                                   "_detail_error": "detail_fetch_failed"}
            except Exception as error:
                value = {"id": str(retry_id),
                         "_detail_error": f"detail_fetch_{type(error).__name__}"}
            value["_retry_message_id"] = str(retry_id)
            yield value
        restarted = False
        while True:
            try:
                response = self.gmail_client.service.users().messages().list(
                    userId="me", q=query, maxResults=200,
                    pageToken=page_token).execute()
            except Exception:
                # Gmail tokens can expire. Replaying from the fixed window is
                # safe because source IDs and journal inserts are idempotent.
                if page_token and not restarted:
                    page_token, item_index, restarted = None, 0, True
                    continue
                raise
            messages = response.get("messages") or []
            page_ids = [str(message.get("id") or "") for message in messages]
            if saved_page_ids is not None and page_ids != list(saved_page_ids):
                # A changed page invalidates positional offsets. Replay the
                # fixed window from the beginning; inserts are idempotent.
                page_token, item_index, saved_page_ids = None, 0, None
                restarted = True
                continue
            for index, message in enumerate(messages):
                if index < item_index:
                    continue
                try:
                    details = self.gmail_client._get_email_details(
                        message["id"], include_source_parts=include_source_parts)
                except Exception as error:
                    value = {"id": str(message["id"]),
                             "_detail_error": f"detail_fetch_{type(error).__name__}"}
                    if emit_checkpoint:
                        value["_scan_checkpoint"] = {"page_token": page_token,
                            "item_index": index + 1, "scan_since": utc_iso(since),
                            "scan_until": utc_iso(until), "page_ids": page_ids}
                    yield value
                    continue
                if details:
                    if emit_checkpoint:
                        details["_scan_checkpoint"] = {"page_token": page_token,
                            "item_index": index + 1, "scan_since": utc_iso(since),
                            "scan_until": utc_iso(until), "page_ids": page_ids}
                    yield details
                else:
                    value = {"id": str(message["id"]),
                             "_detail_error": "detail_fetch_failed"}
                    if emit_checkpoint:
                        value["_scan_checkpoint"] = {"page_token": page_token,
                            "item_index": index + 1, "scan_since": utc_iso(since),
                            "scan_until": utc_iso(until), "page_ids": page_ids}
                    yield value
            page_token = response.get("nextPageToken")
            item_index = 0
            saved_page_ids = None
            if not page_token:
                break


class GoogleCalendarMailbox:
    """Read-only Calendar iterator. It exposes no mutation method."""
    READ_SCOPES = (
        "https://www.googleapis.com/auth/calendar",
        "https://www.googleapis.com/auth/calendar.readonly",
        "https://www.googleapis.com/auth/calendar.events",
        "https://www.googleapis.com/auth/calendar.events.readonly",
    )
    LIST_SCOPES = (
        "https://www.googleapis.com/auth/calendar",
        "https://www.googleapis.com/auth/calendar.readonly",
        "https://www.googleapis.com/auth/calendar.calendarlist",
        "https://www.googleapis.com/auth/calendar.calendarlist.readonly",
    )

    def __init__(self, credentials, scopes):
        self.credentials = credentials
        self.request_timeout_seconds = None
        if isinstance(scopes, str):
            raw = scopes.strip()
            if raw.startswith("["):
                try:
                    scopes = json.loads(raw)
                except ValueError:
                    scopes = re.split(r"[\s,]+", raw)
            else:
                scopes = re.split(r"[\s,]+", raw)
        self.scopes = set(scopes or [])

    def set_request_timeout(self, seconds):
        self.request_timeout_seconds = float(seconds) if seconds else None

    def can_read_events(self):
        return self.credentials is not None and bool(
            self.scopes.intersection(self.READ_SCOPES))

    def iter_events(self, since: datetime, until: datetime):
        from googleapiclient.discovery import build
        service = build("calendar", "v3", credentials=self.credentials)
        transport = getattr(service, "_http", None)
        if transport is not None and self.request_timeout_seconds:
            transport.timeout = self.request_timeout_seconds
        if not self.scopes.intersection(self.LIST_SCOPES):
            calendars = [{"id": "primary"}]
            yield from self._iter_calendar_events(service, calendars, since, until)
            return
        calendar_token = None
        while True:
            response = service.calendarList().list(
                pageToken=calendar_token).execute()
            yield from self._iter_calendar_events(
                service, response.get("items") or [], since, until)
            calendar_token = response.get("nextPageToken")
            if not calendar_token:
                break

    @staticmethod
    def _iter_calendar_events(service, calendars, since, until):
        for calendar in calendars:
            event_token = None
            while True:
                events = service.events().list(
                    calendarId=calendar["id"], timeMin=utc_iso(since),
                    timeMax=utc_iso(until), singleEvents=True, showDeleted=True,
                    pageToken=event_token).execute()
                for event in events.get("items") or []:
                    item = dict(event)
                    item["calendar_id"] = calendar["id"]
                    item["start"] = ((event.get("start") or {}).get("dateTime")
                                     or (event.get("start") or {}).get("date"))
                    yield item
                event_token = events.get("nextPageToken")
                if not event_token:
                    break


def _email_observed_at(value: str, fallback: datetime) -> datetime:
    try:
        parsed = parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return fallback


def collect_household_sources(reader, household_id: str, since: datetime,
                              gmail_factory, now: Optional[datetime] = None,
                              calendar_factory=None,
                              since_for_account=None,
                              on_sources=None,
                              should_stop=None,
                              scan_state_for_account=None,
                              on_checkpoint=None,
                              on_account_complete=None,
                              provider_timeout_seconds=None) -> IntakeResult:
    """Collect every accessible account without imposing a model-batch cap.

    Adapters are injected so this module owns no OAuth persistence and tests can
    prove pagination and read-only behavior without a network.
    """
    now = now or datetime.now(timezone.utc)
    sources: List[SourceEnvelope] = []
    accounts = []
    unsupported = []
    excluded = []
    completed_gmail_accounts = []
    intake_complete = True
    stop_reason = None
    for member in reader.household_members(household_id):
        if should_stop and should_stop():
            intake_complete = False
            stop_reason = "intake_budget"
            break
        user_id = str(member["id"])
        accounts.append(user_id)
        try:
            mailbox = gmail_factory(member)
        except Exception as error:
            mailbox = None
            unsupported.append({"user_id": user_id, "kind": "gmail",
                                "reason": type(error).__name__})
        account_since = (since_for_account(user_id)
                         if since_for_account else since)
        scan_state = (scan_state_for_account(user_id)
                      if scan_state_for_account else None) or {}
        scan_until = parse_utc(scan_state.get("scan_until")) or now
        account_since = parse_utc(scan_state.get("scan_since")) or account_since
        retry_ids = [str(value) for value in scan_state.get("retry_message_ids") or []]
        # A retry means the prior high-water was not trustworthy. Once the
        # exact failures are replayed, scan through this run's fresh high-water
        # so newly arrived mail cannot be postponed forever.
        if retry_ids:
            scan_until = now
            scan_state = dict(scan_state)
            scan_state.update({"scan_until": utc_iso(now), "page_token": None,
                               "item_index": 0, "page_ids": None})
        if mailbox is None:
            iterator = iter(())
        else:
            if provider_timeout_seconds and hasattr(mailbox, "set_request_timeout"):
                mailbox.set_request_timeout(provider_timeout_seconds)
            parameters = inspect.signature(mailbox.iter_email_details).parameters
            kwargs = {"since": account_since, "include_source_parts": True}
            if "until" in parameters:
                kwargs["until"] = scan_until
            if "checkpoint" in parameters:
                kwargs["checkpoint"] = scan_state
            if "emit_checkpoint" in parameters:
                kwargs["emit_checkpoint"] = True
            if "retry_ids" in parameters:
                kwargs["retry_ids"] = retry_ids
            iterator = iter(mailbox.iter_email_details(**kwargs))
        gmail_incomplete = mailbox is None
        while True:
            if should_stop and should_stop():
                gmail_incomplete = True
                intake_complete = False
                stop_reason = "intake_budget"
                break
            try:
                email = next(iterator)
            except StopIteration:
                break
            except Exception as error:
                gmail_incomplete = True
                unsupported.append({"user_id": user_id, "kind": "gmail",
                                    "reason": type(error).__name__})
                break
            excluded_reason = None
            if is_google_summary_email(email):
                excluded_reason = "google_summary"
                excluded.append({"user_id": user_id,
                                 "kind": "google_summary",
                                 "source_id": str(email.get("id") or "")})
            else:
                try:
                    from letter_ledger_engine import is_own_letter
                    if is_own_letter(email):
                        excluded_reason = "dailynest_letter"
                        excluded.append({"user_id": user_id,
                                         "kind": "dailynest_letter",
                                         "source_id": str(email.get("id") or "")})
                except ImportError:
                    pass
            message_id = str(email.get("id") or "")
            if not message_id:
                gmail_incomplete = True
                unsupported.append({"user_id": user_id, "kind": "gmail",
                                    "reason": "missing_message_id"})
                continue
            thread_id = str(email.get("threadId") or message_id)
            body = email.get("source_body", email.get("body") or "")
            observed = _email_observed_at(email.get("date") or "", now)
            family = f"gmail:{user_id}:{thread_id}"
            revision = (f"{message_id}:detail-failed"
                        if email.get("_detail_error") else message_id)
            root = SourceEnvelope(
                source_id=stable_source_id(family, "gmail", revision, body),
                source_family_id=family,
                parent_source_id=None,
                household_id=household_id,
                account_user_id=user_id,
                kind="gmail",
                observed_at=observed,
                source_date=None,
                title=email.get("subject") or "Email",
                body=body,
                gmail_id=message_id,
                thread_id=thread_id,
                source_url=("https://mail.google.com/mail/u/?authuser=" +
                            quote(str(member.get("email") or ""), safe="") +
                            "#all/" + quote(message_id, safe="")),
                content_digest=content_digest(body),
                extraction_status=(
                    "failed" if email.get("_detail_error") else
                    ("excluded" if excluded_reason else "extracted")),
                extractor_version="gmail-body-v1",
                metadata={"sender": email.get("sender") or "",
                          **({"source_link_inventory": email.get(
                              "source_link_inventory")}
                             if email.get("source_link_inventory") else {}),
                          **({"excluded_reason": excluded_reason}
                             if excluded_reason else {}),
                          **({"retry_reason": email.get("_detail_error")}
                             if email.get("_detail_error") else {})},
            )
            sources.append(root)
            emitted = [root]
            retry_id = email.get("_retry_message_id")
            if retry_id and not email.get("_detail_error"):
                retry_ids = [value for value in retry_ids if value != str(retry_id)]
            elif email.get("_detail_error") and message_id not in retry_ids:
                retry_ids.append(message_id)
            checkpoint = email.get("_scan_checkpoint") or dict(scan_state)
            checkpoint["retry_message_ids"] = retry_ids
            if excluded_reason or email.get("_detail_error"):
                if email.get("_detail_error"):
                    gmail_incomplete = True
                if on_sources:
                    on_sources(emitted)
                if on_checkpoint:
                    on_checkpoint(user_id, checkpoint)
                continue
            extracted = []
            for item in email.get("source_parts") or []:
                extracted.append(ExtractedSource(
                    kind=item["kind"],
                    locator=item.get("locator") or item.get("title") or "part",
                    title=item.get("title") or "Extracted source",
                    body=item.get("body") or "",
                    extraction_status=item.get("extraction_status") or "failed",
                    extractor_version=item.get("extractor_version") or "unknown",
                    source_url=item.get("source_url"),
                    metadata=item.get("metadata") or {},
                ))
            children = child_envelopes(root, extracted)
            sources.extend(children)
            emitted.extend(children)
            if on_sources:
                on_sources(emitted)
            if on_checkpoint:
                on_checkpoint(user_id, checkpoint)
        if not gmail_incomplete:
            completed_gmail_accounts.append(user_id)
            if on_account_complete:
                on_account_complete(user_id, scan_until)

        if stop_reason:
            break

        if calendar_factory is not None:
            if should_stop and should_stop():
                intake_complete = False
                stop_reason = "intake_budget"
                break
            calendar_error = False
            try:
                calendar = calendar_factory(member)
            except Exception as error:
                calendar = None
                calendar_error = True
                unsupported.append({"user_id": user_id,
                                    "kind": "google_calendar",
                                    "reason": type(error).__name__})
            if calendar is None:
                if not calendar_error:
                    unsupported.append({"user_id": user_id,
                                        "kind": "google_calendar"})
            elif not calendar.can_read_events():
                unsupported.append({"user_id": user_id,
                                    "kind": "google_calendar"})
            else:
                try:
                    if provider_timeout_seconds and hasattr(calendar, "set_request_timeout"):
                        calendar.set_request_timeout(provider_timeout_seconds)
                    if should_stop and should_stop():
                        intake_complete = False
                        stop_reason = "intake_budget"
                        break
                    for event in calendar.iter_events(
                            since=since, until=now + timedelta(days=365)):
                        if should_stop and should_stop():
                            intake_complete = False
                            stop_reason = "intake_budget"
                            break
                        event_id = str(event["id"])
                        updated = str(event.get("updated") or event_id)
                        body = json.dumps(event, sort_keys=True, default=str)
                        calendar_id = str(event.get("calendar_id") or "primary")
                        family = f"gcal:{user_id}:{calendar_id}:{event_id}"
                        item = SourceEnvelope(
                            source_id=stable_source_id(
                                family, "google_calendar", updated, body),
                            source_family_id=family, parent_source_id=None,
                            household_id=household_id, account_user_id=user_id,
                            kind="google_calendar",
                            observed_at=parse_utc(event.get("updated")) or now,
                            source_date=parse_utc(event.get("start")),
                            title=event.get("summary") or "Calendar event",
                            body=body, gmail_id=None, thread_id=None,
                            source_url=event.get("htmlLink"),
                            content_digest=content_digest(body),
                            extraction_status="extracted",
                            extractor_version="google-calendar-api-v1",
                            metadata={"calendar_id": event.get("calendar_id")})
                        sources.append(item)
                        if on_sources:
                            on_sources([item])
                except Exception as error:
                    unsupported.append({"user_id": user_id,
                                        "kind": "google_calendar",
                                        "reason": type(error).__name__})
        if stop_reason:
            break
    calendar_reader = getattr(reader, "published_calendars", None)
    if calendar_reader is not None and not stop_reason:
        if should_stop and should_stop():
            intake_complete = False
            stop_reason = "intake_budget"
        else:
            try:
                published = calendar_reader(household_id) or []
            except Exception as error:
                published = []
                unsupported.append({"user_id": "household",
                                    "kind": "published_calendar",
                                    "reason": type(error).__name__})
            for calendar in published:
                if should_stop and should_stop():
                    intake_complete = False
                    stop_reason = "intake_budget"
                    break
                events = calendar.get("events") or []
                body = json.dumps(events, sort_keys=True, default=str)
                family = f"published-calendar:{calendar['id']}"
                revision = str(calendar.get("last_fetched_at") or
                               content_digest(body))
                source_url = calendar.get("feed_url") or calendar.get("source")
                sources.append(SourceEnvelope(
                    source_id=stable_source_id(
                        family, "published_calendar", revision, body),
                    source_family_id=family, parent_source_id=None,
                    household_id=household_id, account_user_id="household",
                    kind="published_calendar", observed_at=now,
                    source_date=None, title=calendar.get("school_name") or
                    "Published calendar", body=body, gmail_id=None,
                    thread_id=None, source_url=(source_url if str(
                        source_url or "").startswith(("http://", "https://")) else None),
                    content_digest=content_digest(body),
                    extraction_status=("extracted" if events else "failed"),
                    extractor_version="stored-school-calendar-v1",
                    metadata={"calendar_id": calendar["id"],
                              "status": calendar.get("status"),
                              "authority": "derived_cache",
                              "original_source_archived": False,
                              "coverage": "unknown"},
                ))
    return IntakeResult(sources=sources, accounts_attempted=accounts,
                        unsupported=unsupported, excluded=excluded,
                        completed_gmail_accounts=completed_gmail_accounts,
                        intake_complete=intake_complete,
                        stop_reason=stop_reason)
