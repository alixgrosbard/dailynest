"""Lossless, read-only, typed memory input for the existing briefing writer."""

import hashlib
import json
import re
import sqlite3
from datetime import date, datetime
from typing import Any, Dict


# Memory is model input. New database columns must not silently become visible.
_FIELD_ALLOWLIST = (
    "description", "urgency", "item_type", "source_subject", "all_day",
    "end_time", "confirmed", "confirmed_at", "calendar_event_id",
    "linked_event_id", "source_series_key", "provenance_json", "date_stripped",
    "date_resolved", "date_span_ok", "activity_type", "priority",
    "parent_actionable", "start_time", "deadline", "series_key_evidence",
    "event_group_id", "memory_type", "school_calendar_audience", "date_authority",
    "attribution_evidence", "hidden_at", "hidden_reason", "user_unhidden_at",
    "user_unhidden_source", "dismissed_at", "done_at",
)
_DECISION_ALLOWLIST = (
    "decision_id", "item_kind", "item_id", "scope", "source_email_id",
    "event_group_id", "source_series_key", "series_subject_child",
    "decision_action", "title_normalized", "old_child", "new_child",
    "old_date", "new_date", "created_at", "undone_at",
)
_TARGET_ALLOWLIST = (
    "item_kind", "item_id", "old_dismissed_at", "applied_dismissed_at",
    "old_child", "applied_child", "baseline_dismiss_signal_id",
)


def _table_exists(conn, table):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _columns(conn, table):
    if not _table_exists(conn, table):
        return set()
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def _rows(conn, table, user_id):
    columns = _columns(conn, table)
    if not columns or "user_id" not in columns:
        return []
    return [dict(row) for row in conn.execute(
        f"SELECT * FROM {table} WHERE user_id=?", (user_id,))]


def _pick(row, *names, default=None):
    for name in names:
        if name in row and row[name] not in (None, ""):
            return row[name]
    return default


def _truthy(value):
    return value is True or value == 1 or str(value).strip().lower() in {"1", "true", "yes"}


def _json_object(value):
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _source(row, state=None):
    """Return source fields, with accepted state taking precedence."""
    has_state = state is not None
    state = state or {}
    source_id = state.get("source_email_id") if has_state and "source_email_id" in state else None
    if not has_state or "source_email_id" not in state:
        source_id = _pick(row, "source_email_id", "source_id", "gmail_id", "email_id")
    timestamp = state.get("source_timestamp") if has_state and "source_timestamp" in state else None
    if not has_state or "source_timestamp" not in state:
        timestamp = _pick(row, "source_timestamp")
    # created_at is never a source clock fallback: reparses happen later.
    proof = _pick(row, "evidence_quote", "source_quote")
    provenance = _json_object(_pick(state, "provenance_json", default=None))
    # A source ID or quote in an item row is not validation. Keep accepted
    # update provenance as metadata while grading the whole fact conservatively.
    mailbox = _pick(row, "source_mailbox_user_id", "mailbox_user_id",
                    "account_user_id", default="")
    original_source_id = _pick(row, "source_email_id", "source_id", "gmail_id", "email_id")
    # briefing_item_state has no persisted mailbox binding. Even an equal
    # Gmail ID is ambiguous across paired mailboxes, so state-backed sources
    # never inherit the row mailbox.
    accepted_mailbox = "" if has_state else str(mailbox or "")
    result = {
        "source_mailbox_user_id": accepted_mailbox,
        "mailbox_user_id": accepted_mailbox,
        "source_id": str(source_id or ""),
        "source_timestamp": timestamp,
        "evidence_status": "legacy_unverified",
    }
    if has_state:
        result["original_source"] = {
            "source_id": str(original_source_id or ""),
            "source_mailbox_user_id": str(mailbox or ""),
        }
    if provenance:
        # This is provenance of an accepted update, not proof that every
        # displayed field is source-verified.  Keep the distinction explicit.
        result["accepted_update_provenance"] = provenance
    if proof and not has_state:
        result["evidence_quote"] = proof
    elif proof and has_state:
        result["original_source"]["evidence_quote"] = proof
    return result


def _parse_date_time(value, *, all_day=False, date_stripped=False):
    """Parse stored ISO values without treating date-only as midnight."""
    if date_stripped or value in (None, ""):
        return None, None
    raw = str(value).strip()
    if not raw:
        return None, None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            return date.fromisoformat(raw).isoformat(), None
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None, None
    # No user timezone is available, so keep the stored wall-clock. The raw
    # value, including any explicit offset, remains in the typed fields.
    if all_day:
        return parsed.date().isoformat(), None
    return parsed.date().isoformat(), parsed.strftime("%H:%M")


def _typed_decision(row, target_item_id=None):
    result = {key: row[key] for key in _DECISION_ALLOWLIST if key in row}
    if target_item_id is not None:
        result["target_item_id"] = str(target_item_id)
    return result


def _parent_decisions(conn, user_id):
    """Project active occurrence and series decisions through real targets."""
    columns = _columns(conn, "parent_item_decisions")
    if not columns or "user_id" not in columns:
        return {}
    order = "sequence_id" if "sequence_id" in columns else "rowid"
    rows = [dict(row) for row in conn.execute(
        f"SELECT * FROM parent_item_decisions WHERE user_id=? ORDER BY {order}", (user_id,))]
    occurrence_latest, series_latest = {}, {}
    for row in rows:
        kind, item_id = str(row.get("item_kind") or ""), str(row.get("item_id") or "")
        if not kind or not item_id:
            continue
        if row.get("undone_at"):
            continue
        if row.get("scope", "occurrence") == "series":
            key = (str(row.get("source_series_key") or ""),
                   str(row.get("series_subject_child") or "").strip().casefold())
            series_latest[key] = row
        else:
            occurrence_latest[(kind, item_id)] = row
    by_item = {}
    for key, row in occurrence_latest.items():
        by_item[key] = [_typed_decision(row)]

    target_by_decision = {}
    target_columns = _columns(conn, "parent_decision_targets")
    if target_columns and "decision_id" in target_columns and rows:
        target_rows = [dict(row) for row in conn.execute(
            "SELECT t.* FROM parent_decision_targets t "
            "JOIN parent_item_decisions d ON d.decision_id=t.decision_id "
            "WHERE d.user_id=?", (user_id,))]
        for target in target_rows:
            target_by_decision.setdefault(str(target.get("decision_id") or ""), []).append(target)
    for row in series_latest.values():
        if row.get("undone_at"):
            continue
        decision_id = str(row.get("decision_id") or "")
        for target in target_by_decision.get(decision_id, []):
            kind, item_id = str(target.get("item_kind") or ""), str(target.get("item_id") or "")
            if not kind or not item_id:
                continue
            decision = _typed_decision(row, item_id)
            decision["target"] = {key: target[key] for key in _TARGET_ALLOWLIST if key in target}
            by_item.setdefault((kind, item_id), []).append(decision)
    return by_item


def _state_value(state, row, name, *, default=None):
    # State columns are authoritative, including NULL for a deliberate clear.
    return state[name] if name in state else row.get(name, default)


def read_memory_snapshot(conn, user_id: str, as_of: str) -> Dict[str, Any]:
    """Read every scoped event/action without title deduplication or caps."""
    required = {"pending_events", "action_items", "briefing_item_state",
                "parent_item_decisions", "parent_decision_targets"}
    present = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    missing = required - present
    if missing:
        raise ValueError("missing briefing memory tables: " + ", ".join(sorted(missing)))
    required_columns = {
        "pending_events": {"user_id", "event_id"},
        "action_items": {"user_id", "item_id"},
        "briefing_item_state": {"user_id", "item_kind", "item_id"},
        "parent_item_decisions": {"user_id", "decision_id", "item_kind", "item_id"},
        "parent_decision_targets": {"decision_id", "item_kind", "item_id"},
    }
    bad_schema = {table: sorted(cols - _columns(conn, table))
                  for table, cols in required_columns.items()
                  if cols - _columns(conn, table)}
    if bad_schema:
        raise ValueError("missing briefing memory columns: " + "; ".join(
            f"{table} ({', '.join(cols)})" for table, cols in sorted(bad_schema.items())))
    original_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    started_transaction = False
    try:
        # Keep parent decisions, accepted state, and item rows in one read
        # snapshot.  Respect a caller-owned transaction and never commit it.
        if not conn.in_transaction:
            conn.execute("BEGIN")
            started_transaction = True
        decisions = _parent_decisions(conn, user_id)
        state_rows = _rows(conn, "briefing_item_state", user_id)
        states = {(str(row.get("item_kind")), str(row.get("item_id"))): row for row in state_rows}
        facts = []
        for table, kind, id_names, value_names in (
            ("pending_events", "event", ("event_id", "id"), ("title", "summary")),
            ("action_items", "action", ("item_id", "id"), ("task", "title", "summary")),
        ):
            for row in _rows(conn, table, user_id):
                item_id = str(_pick(row, *id_names, default=""))
                if not item_id:
                    continue
                state = states.get((kind, item_id))
                date_stripped = _truthy(row.get("date_stripped"))
                raw_date = _pick(row, "start_time", "deadline", "date", default=None)
                fact_date, fact_time = _parse_date_time(
                    raw_date, all_day=_truthy(row.get("all_day")), date_stripped=date_stripped)
                revision = _state_value(state or {}, row, "revision", default=1)
                try:
                    revision = int(1 if revision is None or revision == "" else revision)
                except (TypeError, ValueError):
                    revision = 1
                actual_state = {key: _state_value(state or {}, row, key) for key in (
                    "canceled", "linked_event_id", "source_series_key", "source_email_id",
                    "source_timestamp", "applied_at", "revision", "provenance_json")
                    if key in (state or {}) or key in row}
                fields = {key: row[key] for key in _FIELD_ALLOWLIST if key in row}
                for key in ("linked_event_id", "source_series_key", "provenance_json"):
                    if key in (state or {}):
                        fields[key] = state[key]
                if "revision" in (state or {}):
                    fields["revision"] = revision
                ref = "mem_" + hashlib.sha256(
                    f"{user_id}\x1f{kind}\x1f{item_id}".encode()).hexdigest()[:24]
                canceled = _truthy(_state_value(state or {}, row, "canceled", default=False))
                hidden = row.get("hidden_at") and not row.get("user_unhidden_at")
                status = ("canceled" if canceled else
                          ("done" if _truthy(row.get("done")) else
                           ("dismissed" if row.get("dismissed_at") else
                            ("hidden" if hidden else "active"))))
                facts.append({
                    "memory_ref": ref, "kind": kind, "item_id": item_id,
                    "revision": revision, "title": _pick(row, *value_names, default=""),
                    "child": _pick(row, "child_name", "child"), "date": fact_date,
                    "time": fact_time, "date_stripped": date_stripped, "status": status,
                    "fields": fields,
                    "state": {key: actual_state[key] for key in (
                        "canceled", "linked_event_id", "source_series_key", "source_email_id",
                        "source_timestamp", "applied_at", "revision", "provenance_json")
                        if key in actual_state},
                    "source": _source(row, state),
                    "parent_decision": decisions.get((kind, item_id), []),
                    "relationships": [],
                })
    finally:
        if started_transaction:
            conn.rollback()
        conn.row_factory = original_factory

    facts.sort(key=lambda item: (str(item.get("date") or ""), item["item_id"], item["memory_ref"]))
    eligible = [fact["memory_ref"] for fact in facts]
    manifest = {"eligible_refs": eligible, "supplied_refs": eligible,
                "pending_refs": [], "as_of": as_of}
    manifest["input_digest"] = hashlib.sha256(json.dumps(
        {"facts": facts, "manifest": manifest}, sort_keys=True, default=str,
        separators=(",", ":")).encode()).hexdigest()
    return {"schema_version": 1, "owner_id": str(user_id), "as_of": as_of,
            "facts": facts, "manifest": manifest}


def memory_prompt(snapshot: Dict[str, Any]) -> str:
    return json.dumps(snapshot, sort_keys=True, default=str, separators=(",", ":"))
