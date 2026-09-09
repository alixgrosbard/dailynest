"""Passive change summaries derived from rows that actually rendered."""

from __future__ import annotations

import base64
import html
import json
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from urllib.parse import urlparse


_MARKER = "dn-briefing-snapshot:"
_SNAPSHOT_RE = re.compile(r"<!--dn-briefing-snapshot:([A-Za-z0-9_-]+)-->")
_CHANGES_RE = re.compile(
    r'<div data-dn-briefing-changes="1".*?<!--dn-briefing-changes-end-->',
    re.DOTALL)
_FIELDS = (
    ("date", ("date", "event_date")),
    ("time", ("time", "start_time", "event_time")),
    ("end time", ("end_time",)),
    ("location", ("location", "venue")),
    ("status", ("_state_status", "status", "event_status",
                "cancellation_status")),
    ("deadline", ("deadline", "due_date", "due")),
    ("prep", ("prep", "preparation", "items_to_bring", "bring")),
)


def _text(value):
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(str(part).strip() for part in value if str(part).strip())
    return str(value).strip()


def _first(item, names):
    for name in names:
        value = _text(item.get(name))
        if value:
            return value
    return ""


def _stable_id(kind, item):
    names = ("event_id", "_state_item_id", "_ledger_id", "item_id", "canonical_event_id",
             "occurrence_id", "id") \
        if kind == "event" else ("action_id", "_action_id", "_state_item_id", "item_id",
                                  "_ledger_id", "canonical_action_id", "id")
    return _first(item, names)


def build_snapshot(rendered_items, rendered_at):
    """Copy stable identity and parent-visible values from final rows."""
    candidates = []
    for kind, item in rendered_items or []:
        if kind not in ("event", "action") or not isinstance(item, dict):
            continue
        row_id = _stable_id(kind, item)
        child = _first(item, ("child", "child_name", "kid"))
        household = _first(item, ("household_id",))
        if not row_id:
            continue
        identity = ":".join((kind, row_id, household)) if household \
            else ":".join((kind, row_id))
        values = {label: _first(item, names) for label, names in _FIELDS}
        # Ledger and persisted event rows carry one full datetime.  The row
        # renderer shows its calendar date and clock separately, so the
        # snapshot does too.
        event_datetime = values.get("date", "") if kind == "event" else ""
        if event_datetime:
            values["date"], values["time"] = normalize_event_date_time(
                event_datetime, values.get("time"))
        raw_status = values.get("status", "").lower()
        cancelled = item.get("cancelled") or item.get("canceled") or \
            raw_status in ("cancelled", "canceled")
        if cancelled:
            values["status"] = "canceled"
        elif raw_status == "completed":
            values["status"] = "completed"
        else:
            values["status"] = "active"
        candidates.append({
            "identity": identity,
            "kind": kind,
            "title": _first(item, ("title", "task", "name")) or
                     ("Event" if kind == "event" else "To do"),
            "child": child,
            "source_email_id": _first(item, ("source_email_id", "gmail_id")),
            "source_url": _first(item, ("_briefing_source_url",)),
            "source_clock": _first(item, (
                "source_timestamp", "source_updated_at", "source_received_at",
                "email_date", "source_date")),
            "values": values,
        })
    counts = {}
    for row in candidates:
        counts[row["identity"]] = counts.get(row["identity"], 0) + 1
    items = [row for row in candidates if counts[row["identity"]] == 1]
    return {"version": 1, "rendered_at": _text(rendered_at), "items": items}


def embed_snapshot(content, snapshot):
    content = strip_snapshot(content)
    raw = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
    token = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    marker = f"<!--{_MARKER}{token}-->"
    if "</body>" in (content or "").lower():
        pos = content.lower().rfind("</body>")
        return content[:pos] + marker + content[pos:]
    return (content or "") + marker


def strip_snapshot(content):
    return _SNAPSHOT_RE.sub("", content or "")


def strip_changes_html(content):
    return _CHANGES_RE.sub("", content or "", count=1)


def strip_changes_text(content):
    return re.sub(
        r'^(?:What changed since yesterday|Since your last briefing)\n'
        r'(?:  .*\n)+\n', '', content or '', count=1)


def extract_snapshot(content):
    matches = _SNAPSHOT_RE.findall(content or "")
    if not matches:
        return None
    try:
        token = matches[-1]
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        value = json.loads(raw.decode())
        if value.get("version") != 1 or not isinstance(value.get("items"), list):
            return None
        return value
    except (ValueError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
        return None


def load_last_delivered_snapshot(db, user_id):
    """Return only the latest exactly delivered history row's snapshot."""
    if not db or not user_id:
        return None
    try:
        with db._connection() as conn:
            row = conn.execute(
                """SELECT h.digest_content, h.sent_at FROM digest_history h
                   WHERE h.user_id = ? AND h.resend_message_id IS NOT NULL
                     AND EXISTS (SELECT 1 FROM email_events e
                       WHERE e.event_type = 'email.delivered'
                         AND (e.user_id IS NULL OR e.user_id = h.user_id)
                         AND (e.digest_history_id IS NULL OR
                              CAST(e.digest_history_id AS TEXT) = CAST(h.id AS TEXT))
                         AND e.resend_message_id = h.resend_message_id)
                   ORDER BY h.sent_at DESC, h.id DESC LIMIT 1""",
                (user_id,),
            ).fetchone()
        if not row:
            return None
        try:
            content = row["digest_content"]
        except (TypeError, KeyError):
            content = row[0]
        snapshot = extract_snapshot(content)
        if snapshot:
            try:
                sent_at = row["sent_at"]
                stamp = datetime.fromisoformat(str(sent_at).replace("Z", "+00:00"))
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=timezone.utc)
                snapshot["rendered_at"] = stamp.astimezone(
                    ZoneInfo("America/New_York")).isoformat()
            except (TypeError, KeyError, ValueError):
                pass
        return snapshot
    except Exception as exc:
        print(f"[briefing-changes] baseline unavailable (non-fatal): {exc}")
        return None


def compare_snapshots(current, previous):
    if not current or not previous:
        return []
    old_by_id = {row.get("identity"): row for row in previous.get("items", [])}
    changes = []
    for row in current.get("items", []):
        old = old_by_id.get(row.get("identity"))
        if not old:
            continue
        current_clock = _parse_iso(row.get("source_clock"))
        old_clock = _parse_iso(old.get("source_clock"))
        if current_clock and old_clock and current_clock < old_clock:
            continue
        if row.get("child") and old.get("child") and row.get("child") != old.get("child"):
            continue
        field_changes = []
        for field, _ in _FIELDS:
            before = _normal_value(field, (old.get("values") or {}).get(field))
            after = _normal_value(field, (row.get("values") or {}).get(field))
            if before and after and before != after:
                field_changes.append({"field": field, "current": after, "old": before})
        if field_changes:
            changes.append({key: row.get(key, "") for key in (
                "identity", "kind", "title", "child", "source_email_id"
            )} | {"changes": field_changes})
    return changes


def _parse_iso(value):
    try:
        parsed = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _datetime_has_clock(value):
    return bool(re.search(r'(?:T|\s)\d{1,2}:\d{2}', _text(value)))


def _parse_event_datetime(value):
    raw = _text(value).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def normalize_event_date_time(date_value, time_value=""):
    """Return the calendar day and display clock a one-brain row shows."""
    raw_date = _text(date_value)
    parsed = _parse_event_datetime(raw_date)
    day = parsed.strftime("%Y-%m-%d") if parsed else raw_date[:10]
    raw_time = _text(time_value)
    if not raw_time and parsed and _datetime_has_clock(raw_date):
        raw_time = parsed.strftime("%-I:%M %p")
    return day, _normal_value("time", raw_time)


def event_start_for_calendar(date_value, time_value=""):
    """Combine split writer fields without changing an existing datetime."""
    raw_date = _text(date_value)
    if _datetime_has_clock(raw_date) or not _text(time_value):
        return raw_date
    day, clock = normalize_event_date_time(raw_date, time_value)
    try:
        parsed_clock = datetime.strptime(clock, "%I:%M %p")
        return f'{day} {parsed_clock.strftime("%H:%M:%S")}'
    except ValueError:
        return raw_date


def _normal_value(field, value):
    value = _text(value)
    if field == "date":
        return value[:10]
    if field in ("time", "end time"):
        for fmt in ("%I:%M %p", "%I %p", "%H:%M", "%H:%M:%S"):
            try:
                parsed = datetime.strptime(value.upper(), fmt)
                return parsed.strftime("%-I:%M %p")
            except ValueError:
                continue
    return value


def changes_heading(current, previous=None):
    current_dt = _parse_iso((current or {}).get("rendered_at"))
    previous_dt = _parse_iso((previous or {}).get("rendered_at"))
    et = ZoneInfo("America/New_York")
    if (current_dt and previous_dt
            and previous_dt.astimezone(et).date()
            == current_dt.astimezone(et).date() - timedelta(days=1)):
        return "What changed since yesterday"
    return "Since your last briefing"


def _display_change_value(field, value, current):
    if field not in ("date", "deadline"):
        return value
    try:
        parsed = datetime.strptime(value[:10], "%Y-%m-%d")
        current_dt = _parse_iso((current or {}).get("rendered_at"))
        fmt = "%a, %b %-d" if current_dt and parsed.year == current_dt.year \
            else "%a, %b %-d, %Y"
        return parsed.strftime(fmt)
    except (TypeError, ValueError):
        return value


def _sentences(change, current=None):
    labels = {"date": "Date", "time": "Time", "end time": "End time",
              "location": "Location", "status": "Status",
              "deadline": "Deadline", "prep": "What to bring"}
    return " ".join(
        f'{labels.get(part["field"], part["field"].title())} is now '
        f'{_display_change_value(part["field"], part["current"], current)}. '
        f'It was {_display_change_value(part["field"], part["old"], current)}.'
        for part in change.get("changes", []))


def render_changes_text(changes, current, previous=None):
    if not changes:
        return ""
    lines = [changes_heading(current, previous)]
    for change in changes:
        kid = change.get("child")
        label = change.get("title") or "Update"
        lines.append(f'  {label}{f" ({kid})" if kid else ""}: {_sentences(change, current)}')
    return "\n".join(lines) + "\n\n"


def _safe_source_url(value, base_url):
    try:
        parsed, base = urlparse(value or ""), urlparse(base_url or "")
        if parsed.scheme in ("http", "https") and parsed.netloc == base.netloc:
            return value
    except Exception:
        pass
    return ""


def render_changes_html(changes, current, base_url, previous=None):
    if not changes:
        return ""
    rows = []
    current_by_id = {r.get("identity"): r for r in current.get("items", [])}
    for change in changes:
        row = current_by_id.get(change.get("identity"), {})
        url = _safe_source_url(row.get("source_url"), base_url)
        source = (f' <a href="{html.escape(url, quote=True)}" style="color:#4A7AE5;'
                  'text-decoration:none;font-weight:700;">See email</a>') if url else ""
        kid = html.escape(change.get("child") or "")
        rows.append(
            '<div style="margin:10px 0 0;font-family:Nunito,Arial,sans-serif;'
            'font-size:14px;line-height:1.5;color:#2A2A33;">'
            f'<strong>{html.escape(change.get("title") or "Update")}</strong>'
            f'{f" · {kid}" if kid else ""}<br>{html.escape(_sentences(change, current))}{source}</div>')
    return (
        '<div data-dn-briefing-changes="1" style="margin:24px 0 28px;padding:18px;'
        'background:#FDF8F3;border:1px solid #E4DCD0;border-radius:12px;">'
        '<div style="font-family:Nunito,Arial,sans-serif;font-size:12px;font-weight:800;'
        'color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;">'
        f'{html.escape(changes_heading(current, previous))}</div>{"".join(rows)}</div>'
        '<!--dn-briefing-changes-end-->')
