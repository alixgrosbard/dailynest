"""Lossless, read-only, typed memory input for the existing briefing writer."""

import hashlib
import json
import re
import sqlite3
from datetime import date, datetime
from typing import Any, Dict

from briefing_state import (
    _clock_value,
    _normalized_schedule_value,
    _source_quote_in_body,
    _source_clock,
)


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
_CONTEXT_PARENT_ALLOWLIST = (
    "decision_id", "context_id", "decision_action",
    "prior_lifecycle_status", "applied_lifecycle_status",
        "prior_revision", "applied_revision", "applied_at",
    )

_CONTEXT_FIELD_ALLOWLIST = frozenset({
    "context_type", "title", "name", "description", "instructions",
    "policy", "contact", "audience", "school", "program", "child",
})
_CONTEXT_SUBSTANTIVE_FIELDS = frozenset({
    "title", "name", "policy", "instructions", "contact", "description", "school",
})
_CONTEXT_STATUSES = frozenset({"active", "inactive", "hidden", "resolved"})


class MemoryReceiptConflict(ValueError):
    """A receipt identity was reused with different input."""


def _is_sqlite(conn):
    return isinstance(conn, sqlite3.Connection)


def _execute(conn, sql, params=()):
    """Execute a memory query against the owning SQLite connection."""
    return conn.execute(sql, params)


def _table_exists(conn, table):
    return _execute(
        conn, "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,)
    ).fetchone() is not None


def _columns(conn, table):
    if not _table_exists(conn, table):
        return set()
    return {row[1] for row in _execute(conn, f"PRAGMA table_info({table})")}


def _rows(conn, table, user_id):
    columns = _columns(conn, table)
    if not columns or "user_id" not in columns:
        return []
    return [dict(row) for row in _execute(
        conn, f"SELECT * FROM {table} WHERE user_id=?", (user_id,)).fetchall()]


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
    rows = [dict(row) for row in _execute(
        conn, f"SELECT * FROM parent_item_decisions WHERE user_id=? ORDER BY {order}",
        (user_id,)).fetchall()]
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
        target_rows = [dict(row) for row in _execute(conn,
            "SELECT t.* FROM parent_decision_targets t "
            "JOIN parent_item_decisions d ON d.decision_id=t.decision_id "
            "WHERE d.user_id=?", (user_id,)).fetchall()]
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


def _context_parent_decisions(conn, user_id):
    """Project active parent Hide choices for exact context identities."""
    columns = _columns(conn, "briefing_context_parent_decisions")
    required = {"user_id", "decision_id", "context_id", "decision_action",
                "sequence_id", "prior_lifecycle_status",
                "applied_lifecycle_status", "prior_revision",
                "applied_revision", "applied_at", "undone_at"}
    if not columns or not required <= columns:
        return {}
    rows = _execute(
        conn,
        "SELECT * FROM briefing_context_parent_decisions "
        "WHERE user_id=? AND undone_at IS NULL ORDER BY sequence_id",
        (user_id,),
    ).fetchall()
    by_context = {}
    for raw in rows:
        row = dict(raw)
        context_id = str(row.get("context_id") or "").strip()
        if not context_id or row.get("decision_action") != "hide":
            continue
        decision = {key: row[key] for key in _CONTEXT_PARENT_ALLOWLIST
                    if key in row}
        decision["item_kind"] = "context"
        decision["item_id"] = context_id
        by_context.setdefault(context_id, []).append(decision)
    return by_context


def _state_value(state, row, name, *, default=None):
    # State columns are authoritative, including NULL for a deliberate clear.
    return state[name] if name in state else row.get(name, default)


def _context_evidence_record_is_valid(value, record):
    """Grade one factual field without trusting stored status labels."""
    source_id = str(record.get("source_email_id") or "").strip()
    mailbox = str(record.get("source_mailbox_user_id") or "").strip()
    source_clock = _source_clock(record.get("source_timestamp"))
    source_version = str(record.get("source_version") or "").strip().lower()
    quote = str(record.get("evidence_quote") or "").strip()
    return (
        record.get("evidence_status") == "verified"
        and isinstance(value, str) and value.strip()
        and record.get("value") == value
        and source_id and mailbox and source_clock
        and re.fullmatch(r"[0-9a-f]{64}", source_version)
        and quote and _source_quote_is_present({"body": quote}, quote)
        and _normalized_quote(value) in _normalized_quote(quote)
    )


def _context_facts(conn, user_id):
    """Project private context rows into the same typed fact shape."""
    if not _table_exists(conn, "briefing_context_facts"):
        return []
    facts = []
    parent_decisions = _context_parent_decisions(conn, user_id)
    for row in _rows(conn, "briefing_context_facts", user_id):
        context_id = str(row.get("context_id") or "").strip()
        if not context_id:
            continue
        fields = _json_object(row.get("accepted_fields_json"))
        evidence = _json_object(row.get("evidence_records_json"))
        relationships = row.get("relationships_json")
        try:
            relationships = json.loads(relationships or "[]")
        except (TypeError, ValueError):
            relationships = []
        if not isinstance(relationships, list):
            relationships = []
        projected_evidence = {}
        factual_evidence = []
        for field, value in fields.items():
            if field == "context_type":
                projected_evidence[field] = {
                    "value": value, "evidence_status": "metadata"}
                continue
            record = evidence.get(field)
            if not isinstance(record, dict):
                record = {"value": value, "evidence_status": "unavailable"}
            else:
                record = dict(record)
                if not _context_evidence_record_is_valid(value, record):
                    record["evidence_status"] = "unavailable"
            projected_evidence[field] = record
            factual_evidence.append((value, record))
        evidence_status = ("verified" if factual_evidence and all(
            item is not None and _context_evidence_record_is_valid(*item)
            for item in factual_evidence) else "unavailable")
        revision = row.get("revision", 0)
        try:
            revision = int(revision)
        except (TypeError, ValueError):
            revision = 0
        ref = "mem_" + hashlib.sha256(
            f"{user_id}\x1fcontext\x1f{context_id}".encode()).hexdigest()[:24]
        # Context type is metadata, never a fabricated customer-facing title.
        title = _pick(fields, "title", "name", default="")
        facts.append({
            "memory_ref": ref,
            "kind": "context",
            "item_id": context_id,
            "revision": revision,
            "title": title,
            "child": fields.get("child"),
            "date": None,
            "time": None,
            "date_stripped": False,
            "status": str(row.get("lifecycle_status") or "active"),
            "fields": fields,
            "state": {"revision": revision,
                      "source_email_id": row.get("source_email_id"),
                      "source_timestamp": row.get("source_timestamp"),
                      "applied_at": row.get("updated_at"),
                      "originating_build_id": row.get("originating_build_id")},
            "source": {
                "source_mailbox_user_id": str(row.get("source_mailbox_user_id") or ""),
                "mailbox_user_id": str(row.get("source_mailbox_user_id") or ""),
                "source_id": str(row.get("source_email_id") or ""),
                "source_timestamp": row.get("source_timestamp"),
                "source_version": row.get("source_version"),
                "evidence_status": evidence_status,
                "evidence_records": projected_evidence,
            },
            "evidence_records": projected_evidence,
            "parent_decision": parent_decisions.get(context_id, []),
            "relationships": relationships,
        })
    return facts


def read_memory_snapshot(conn, user_id: str, as_of: str) -> Dict[str, Any]:
    """Read every scoped event/action without title deduplication or caps."""
    required = {"pending_events", "action_items", "briefing_item_state",
                "parent_item_decisions", "parent_decision_targets",
                "briefing_context_facts"}
    present = {row[0] for row in _execute(
        conn, "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    missing = required - present
    if missing:
        raise ValueError("missing briefing memory tables: " + ", ".join(sorted(missing)))
    required_columns = {
        "pending_events": {"user_id", "event_id"},
        "action_items": {"user_id", "item_id"},
        "briefing_item_state": {"user_id", "item_kind", "item_id"},
        "parent_item_decisions": {"user_id", "decision_id", "item_kind", "item_id"},
        "parent_decision_targets": {"decision_id", "item_kind", "item_id"},
        "briefing_context_facts": {"user_id", "context_id", "revision",
                                    "accepted_fields_json", "source_mailbox_user_id",
                                    "source_email_id", "source_timestamp",
                                    "source_version",
                                    "evidence_records_json", "lifecycle_status",
                                    "originating_build_id"},
    }
    bad_schema = {table: sorted(cols - _columns(conn, table))
                  for table, cols in required_columns.items()
                  if cols - _columns(conn, table)}
    if bad_schema:
        raise ValueError("missing briefing memory columns: " + "; ".join(
            f"{table} ({', '.join(cols)})" for table, cols in sorted(bad_schema.items())))
    original_factory = getattr(conn, "row_factory", None)
    if _is_sqlite(conn):
        conn.row_factory = sqlite3.Row
    started_transaction = False
    try:
        # Keep parent decisions, accepted state, and item rows in one read
        # snapshot.  Respect a caller-owned transaction and never commit it.
        if not conn.in_transaction:
            _execute(conn, "BEGIN")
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
                stored_receipt = {}
                try:
                    provenance = json.loads(
                        str(actual_state.get("provenance_json") or "{}"))
                    candidate_receipt = provenance.get("source_receipt")
                    if (isinstance(candidate_receipt, dict) and
                            str(candidate_receipt.get("kind") or "") == kind and
                            str(candidate_receipt.get("item_id") or "") == item_id and
                            str(candidate_receipt.get("source_email_id") or "") ==
                            str(actual_state.get("source_email_id") or
                                row.get("source_email_id") or "") and
                            str(candidate_receipt.get("source_mailbox_user_id") or "") and
                            (not str(row.get("source_mailbox_user_id") or "") or
                             str(candidate_receipt.get("source_mailbox_user_id")) ==
                             str(row.get("source_mailbox_user_id"))) and
                            str(candidate_receipt.get("source_timestamp") or "") ==
                            str(actual_state.get("source_timestamp") or "") and
                            candidate_receipt.get("revision") == revision):
                        stored_receipt = candidate_receipt
                except (TypeError, ValueError, json.JSONDecodeError):
                    stored_receipt = {}
                fields = {key: row[key] for key in _FIELD_ALLOWLIST if key in row}
                # A valid source receipt may prove the action identity while
                # deliberately omitting an editorial description. Do not
                # carry that unverified description into trusted day-two
                # memory beside the receipt.
                if (kind in {"event", "action"} and stored_receipt and
                        "description" not in stored_receipt):
                    fields.pop("description", None)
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
                source = _source(row, state)
                if stored_receipt:
                    expected_title = _pick(row, *value_names, default="")
                    expected_deadline = fact_date if kind == "action" else ""
                    title_mismatch = (
                        str(stored_receipt.get("title") or "") !=
                        str(expected_title or "") if kind == "event" else
                        str(stored_receipt.get("task") or "") !=
                        str(expected_title or ""))
                    date_mismatch = (kind == "event" and (
                        str(stored_receipt.get("date") or "") !=
                        str(fact_date or "") or
                        str(stored_receipt.get("time") or "") !=
                        str(fact_time or "")))
                    child_mismatch = (
                        str(stored_receipt.get("child") or "") !=
                        str(row.get("child_name") or row.get("child") or ""))
                    description_mismatch = (
                        kind == "event" and
                        "description" in stored_receipt and
                        str(stored_receipt.get("description") or "") !=
                        str(row.get("description") or ""))
                    deadline_mismatch = (kind == "action" and
                        str(stored_receipt.get("deadline") or "") !=
                        str(expected_deadline or ""))
                    if (title_mismatch or date_mismatch or child_mismatch or
                            description_mismatch or deadline_mismatch):
                        stored_receipt = {}
                if stored_receipt:
                    source["stored_receipt"] = stored_receipt
                    source["source_mailbox_user_id"] = str(
                        stored_receipt.get("source_mailbox_user_id") or "")
                    source["mailbox_user_id"] = source["source_mailbox_user_id"]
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
                    "source": source,
                    "parent_decision": decisions.get((kind, item_id), []),
                    "relationships": [],
                })
        facts.extend(_context_facts(conn, user_id))
    finally:
        if started_transaction:
            conn.rollback()
        if _is_sqlite(conn):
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


def _fetchone_dict(cursor):
    row = cursor.fetchone()
    if row is None:
        return None
    if isinstance(row, dict):
        return dict(row)
    columns = [item[0] for item in (cursor.description or [])]
    return dict(zip(columns, row))


def _context_source(decision, current_sources, *, allow_field_quote_fallback=False):
    source_id = str(decision.get("source_email_id") or
                    decision.get("source_id") or decision.get("email_id") or
                    decision.get("gmail_id") or "").strip()
    mailbox = str(decision.get("source_mailbox_user_id") or
                  decision.get("mailbox_user_id") or
                  decision.get("source_mailbox_id") or "").strip()
    if not source_id or not mailbox:
        return None, "source_binding_required"
    matches = []
    for source in current_sources or []:
        if not isinstance(source, dict):
            continue
        candidate_id, candidate_mailbox = _context_source_identity(source)
        stamp = _context_source_clock(source)
        if candidate_id == source_id and candidate_mailbox == mailbox:
            matches.append((source, stamp))
    if len(matches) != 1:
        return None, "ambiguous_source" if len(matches) > 1 else "source_not_current"
    source, stamp = matches[0]
    if not stamp:
        return None, "source_clock_required"
    claimed = _source_clock(decision.get("source_timestamp"))
    if not claimed or claimed != stamp:
        return None, "source_timestamp_mismatch"
    quote = str(decision.get("evidence_quote") or
                decision.get("source_quote") or "").strip()
    if (allow_field_quote_fallback and
            not _source_quote_is_present(source, quote)):
        # A proposal can carry an inexact summary quote alongside exact
        # field-specific quotes. Use only words present in this same frozen
        # source; _context_evidence still checks every accepted field.
        fields = decision.get("fields")
        supplied = decision.get("evidence_records") or decision.get("field_quotes")
        if isinstance(fields, dict) and isinstance(supplied, dict):
            for field in fields:
                if field == "context_type":
                    continue
                raw = supplied.get(field)
                candidate = (raw.get("evidence_quote")
                             if isinstance(raw, dict) else raw)
                if (isinstance(candidate, str) and candidate.strip() and
                        _source_quote_is_present(source, candidate)):
                    quote = candidate.strip()
                    break
    if not quote or not _source_quote_is_present(source, quote):
        return None, "source_quote_not_found"
    source_version = _context_source_version(source)
    return (source, stamp, quote, source_version), None


def _context_source_version(source):
    """Return the canonical source-content digest used by memory bindings."""
    if not isinstance(source, dict):
        return ""
    return hashlib.sha256(json.dumps({
        "subject": source.get("subject"), "body": source.get("body"),
    }, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


def _context_source_identity(source):
    """Normalize every supported source identity alias once."""
    return (
        str(source.get("gmail_id") or source.get("id") or
            source.get("source_email_id") or source.get("email_id") or "").strip(),
        str(source.get("source_mailbox_user_id") or
            source.get("mailbox_user_id") or source.get("source_mailbox_id") or "").strip(),
    )


def _context_source_clock(source):
    """Canonical current-source clock with one shared field precedence."""
    if not isinstance(source, dict):
        return ""
    for field in ("source_timestamp", "date", "received_at"):
        value = source.get(field)
        if value not in (None, ""):
            return _source_clock(value)
    return ""


def _context_fields(decision):
    values = decision.get("fields")
    if values is None:
        values = decision.get("accepted_fields")
    if not isinstance(values, dict) or not values:
        return None, "fields_required"
    unknown = sorted(set(values) - _CONTEXT_FIELD_ALLOWLIST)
    if unknown:
        return None, "unsupported_field"
    for field, value in values.items():
        if not isinstance(value, str) or not value.strip():
            return None, "invalid_field_type"
    return {str(k): str(v).strip() for k, v in values.items()}, None


def _context_evidence(fields, decision, source, *, allow_partial=False):
    supplied = decision.get("evidence_records") or decision.get("field_quotes")
    if supplied is None:
        supplied = {field: source[2] for field in fields
                    if field not in {"context_type"}}
    if not isinstance(supplied, dict):
        return None
    result = {}
    for field, value in fields.items():
        if field == "context_type":
            # Classification metadata is not source proof.
            result[field] = {"value": value, "evidence_status": "metadata"}
            continue
        raw = supplied.get(field)
        quote = raw.get("evidence_quote") if isinstance(raw, dict) else raw
        quote_is_source_backed = (
            isinstance(quote, str) and quote.strip() and
            _source_quote_is_present(source[0], quote))
        if (not quote_is_source_backed or
                _normalized_quote(value) not in _normalized_quote(quote)):
            if (field in _CONTEXT_SUBSTANTIVE_FIELDS and
                    quote_is_source_backed):
                # Preserve the source's exact words when the model's
                # paraphrase is unsupported. Never accept a quote from a
                # different source or manufacture a replacement sentence.
                value = quote.strip()
            elif allow_partial:
                continue
            else:
                return None
        if not isinstance(value, str) or not value.strip():
            if allow_partial:
                continue
            return None
        result[field] = {"value": value,
                         "source_mailbox_user_id": _context_source_identity(source[0])[1],
                         "source_email_id": _context_source_identity(source[0])[0],
                         "source_timestamp": source[1],
                         "source_version": source[3],
                         "evidence_quote": quote.strip(),
                         "evidence_status": "verified"}
    # Classification alone is not a durable fact. Require at least one
    # source-proven field before admitting a context row.
    if not any(field in _CONTEXT_SUBSTANTIVE_FIELDS for field in result):
        return None
    return result


def _memory_fingerprint(decision, source, acceptance_time):
    # The receipt stores only the digest, never source bodies or evidence text.
    decision_material = dict(decision)
    # These are server-owned, not model-owned, input fields.
    for key in ("accepted_at", "applied_at", "acceptance_time"):
        decision_material.pop(key, None)
    material = {
        "decision": decision_material,
        "acceptance_time": acceptance_time,
        "source": {
            "id": _context_source_identity(source[0])[0],
            "mailbox": _context_source_identity(source[0])[1],
            "timestamp": source[1],
            "version": source[3],
        } if source else None,
    }
    return hashlib.sha256(json.dumps(
        material, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


def _event_snapshot_projection(fact):
    """Project the parent-controlled event values used by the write guard."""
    fields = fact.get("fields") or {}
    return {
        "start_time": _normalized_schedule_value(
            "start_time", fields.get("start_time")),
        "end_time": _normalized_schedule_value(
            "end_time", fields.get("end_time")),
        "child": str(fact.get("child") or "").strip().casefold(),
        "date_stripped": bool(fact.get("date_stripped")),
        "status": str(fact.get("status") or "active").strip().casefold(),
    }


def _event_current_projection(target, state):
    """Project the locked authoritative event row and item state."""
    def value(row, key, default=None):
        try:
            return row[key] if key in row.keys() else default
        except AttributeError:
            return default

    canceled = _truthy(value(state or {}, "canceled", False))
    hidden = bool(value(target, "hidden_at") and
                  not value(target, "user_unhidden_at"))
    status = ("canceled" if canceled else
              ("done" if _truthy(value(target, "done", False)) else
               ("dismissed" if value(target, "dismissed_at") else
                ("hidden" if hidden else "active"))))
    return {
        "start_time": _normalized_schedule_value(
            "start_time", value(target, "start_time")),
        "end_time": _normalized_schedule_value(
            "end_time", value(target, "end_time")),
        "child": str(value(target, "child_name", value(target, "child", "")) or
                     "").strip().casefold(),
        "date_stripped": _truthy(value(target, "date_stripped", False)),
        "status": status,
    }


def _locked_event_authority(conn, owner, item_id):
    """Lock and reread the event and item state plus parent decisions.

    The event row is the serialization point for this private bridge. Parent
    decisions are reread after that lock, but are deliberately not locked here.
    """
    target = _fetchone_dict(_execute(
        conn, "SELECT * FROM pending_events WHERE user_id=? AND event_id=?",
        (owner, item_id)))
    state = _fetchone_dict(_execute(
        conn, "SELECT * FROM briefing_item_state WHERE user_id=? "
        "AND item_kind='event' AND item_id=?", (owner, item_id)))
    parents = _parent_decisions(conn, owner).get(("event", item_id), [])
    return target, state, parents


def _event_rejection(raw, reason):
    return {"memory_ref": str(raw.get("memory_ref") or "").strip(),
            "item_id": str(raw.get("item_id") or "").strip(),
            "reason": reason}


def _apply_event_memory_decision(conn, owner, snapshot, raw, current_sources,
                                 build, acceptance_time):
    """Apply one source-proven event schedule proposal through state authority.

    ``None`` means the caller should continue with the context-only path. The
    returned pair is either ``("rejected", record)``, ``("reused", record)``
    or ``("applied", record)``.
    """
    kind = str(raw.get("kind") or "").strip()
    if kind != "event":
        return None
    ref = str(raw.get("memory_ref") or "").strip()
    item_id = str(raw.get("item_id") or "").strip()
    decision_key = str(raw.get("decision_key") or ref or item_id).strip()
    if not decision_key:
        return "rejected", _event_rejection(raw, "decision_key_required")
    if raw.get("owner_id") is not None and str(raw.get("owner_id")) != owner:
        return "rejected", _event_rejection(raw, "wrong_owner")
    source, source_error = _context_source(raw, current_sources)
    if source_error:
        return "rejected", _event_rejection(raw, source_error)
    # Receipt identity is checked before snapshot revision or parent-state
    # checks, so an identical retry reuses the original result after a later
    # writer or parent action has changed the live row.
    fingerprint = _memory_fingerprint(raw, source, acceptance_time)
    receipt = _fetchone_dict(_execute(
        conn, "SELECT input_fingerprint, result_json FROM briefing_memory_receipts "
        "WHERE user_id=? AND build_id=? AND decision_key=?",
        (owner, build, decision_key)))
    if receipt is not None:
        if receipt["input_fingerprint"] != fingerprint:
            raise MemoryReceiptConflict(
                f"receipt key reused with different input: {decision_key}")
        try:
            reused = json.loads(receipt["result_json"])
        except (TypeError, ValueError):
            raise MemoryReceiptConflict("stored memory receipt is invalid")
        return "reused", reused

    facts = {str(fact.get("memory_ref") or "").strip(): fact
             for fact in snapshot.get("facts") or [] if isinstance(fact, dict)}
    fact = facts.get(ref)
    if (fact is None or str(fact.get("owner_id") or owner) != owner or
            str(fact.get("kind") or "") != "event" or
            str(fact.get("item_id") or "") != item_id):
        return "rejected", _event_rejection(raw, "memory_identity_mismatch")
    expected_revision = raw.get("revision")
    fact_revision = fact.get("revision")
    if (not isinstance(expected_revision, int) or isinstance(expected_revision, bool) or
            not isinstance(fact_revision, int) or isinstance(fact_revision, bool)):
        return "rejected", _event_rejection(raw, "invalid_revision")
    if expected_revision != fact_revision:
        return "rejected", _event_rejection(raw, "stale_revision")
    if str(fact.get("status") or "active").strip().casefold() != "active":
        reason = ("parent_hidden" if str(fact.get("status") or "").casefold()
                  == "hidden" else "inactive_memory")
        return "rejected", _event_rejection(raw, reason)
    if fact.get("parent_decision"):
        return "rejected", _event_rejection(raw, "parent_state_protected")
    action = str(raw.get("action") or "").strip().casefold()
    if action != "update":
        return "rejected", _event_rejection(raw, "unsupported_action")
    if not str(raw.get("reason") or "").strip():
        return "rejected", _event_rejection(raw, "reason_required")
    if raw.get("confirmed") not in (None, True):
        return "rejected", _event_rejection(raw, "unconfirmed_schedule_change")
    for key in ("title", "description", "child", "deadline", "date", "time"):
        if raw.get(key) not in (None, ""):
            return "rejected", _event_rejection(raw, "unsupported_field")
    for key in ("status", "linked_event_id", "source_series_key",
                "series_key_evidence", "relationships", "target_memory_ref",
                "target_item_id", "target_revision"):
        if raw.get(key) not in (None, "", [], {}):
            return "rejected", _event_rejection(raw, "unsupported_field")
    values = raw.get("values")
    if not isinstance(values, dict) or not values:
        return "rejected", _event_rejection(raw, "schedule_values_required")
    unsupported = sorted(set(values) - {"start_time", "end_time"})
    if unsupported:
        return "rejected", dict(_event_rejection(raw, "unsupported_field"),
                                 fields=unsupported)
    for field, value in values.items():
        normalized = _normalized_schedule_value(field, value)
        if (not isinstance(value, str) or not value.strip() or
                not normalized):
            return "rejected", dict(_event_rejection(
                raw, "full_schedule_value_required"), fields=[field])

    if not _source_is_newer(fact, source[0]):
        return "rejected", _event_rejection(raw, "stale_source")

    target, state, parents = _locked_event_authority(conn, owner, item_id)
    if target is None or state is None:
        return "rejected", _event_rejection(raw, "missing_source_baseline")
    if (not isinstance(state.get("revision"), int) or
            state["revision"] != expected_revision):
        return "rejected", _event_rejection(raw, "stale_revision")
    if (_event_current_projection(target, state) !=
            _event_snapshot_projection(fact) or
            parents != (fact.get("parent_decision") or [])):
        return "rejected", _event_rejection(raw, "parent_state_changed")

    field_quotes = raw.get("field_quotes")
    if not isinstance(field_quotes, dict):
        return "rejected", _event_rejection(raw, "field_quotes_required")
    helper_source = dict(source[0])
    # briefing_state's legacy source map is keyed by gmail_id/id. Canonicalize
    # only the selected source record, without broadening the source set.
    helper_source["gmail_id"] = _context_source_identity(source[0])[0]
    update = {
        "kind": "event", "item_id": item_id, "confirmed": True,
        "values": values, "field_quotes": field_quotes,
        "source_email_ids": [helper_source["gmail_id"]],
        "source_timestamp": source[1],
        "evidence_quote": raw.get("evidence_quote") or raw.get("source_quote"),
    }
    from briefing_state import apply_state_updates
    event_savepoint = "dn_memory_event_apply"
    _execute(conn, f"SAVEPOINT {event_savepoint}")
    try:
        state_result = apply_state_updates(
            conn, owner, [update], [helper_source], schedule_only=True,
            commit=False, applied_at=acceptance_time)
    except Exception:
        _execute(conn, f"ROLLBACK TO SAVEPOINT {event_savepoint}")
        _execute(conn, f"RELEASE SAVEPOINT {event_savepoint}")
        raise
    accepted_rows = state_result.get("accepted") or []
    if not accepted_rows:
        _execute(conn, f"ROLLBACK TO SAVEPOINT {event_savepoint}")
        _execute(conn, f"RELEASE SAVEPOINT {event_savepoint}")
        details = (state_result.get("conflicts") or
                   state_result.get("skipped") or [])
        reason = details[0].get("reason") if details else "state_rejected"
        return "rejected", _event_rejection(raw, reason)
    changes = accepted_rows[0].get("changes") or []
    if len(changes) != len(values):
        _execute(conn, f"ROLLBACK TO SAVEPOINT {event_savepoint}")
        _execute(conn, f"RELEASE SAVEPOINT {event_savepoint}")
        return "rejected", _event_rejection(raw, "partial_schedule_application")
    _execute(conn, f"RELEASE SAVEPOINT {event_savepoint}")
    applied = dict(accepted_rows[0])
    applied.update({"memory_ref": ref, "decision_key": decision_key,
                    "acceptance_time": acceptance_time})
    _execute(conn, "INSERT INTO briefing_memory_receipts "
                   "(user_id,build_id,decision_key,input_fingerprint,result_json,created_at) "
                   "VALUES (?,?,?,?,?,?)",
             (owner, build, decision_key, fingerprint,
              json.dumps(applied, sort_keys=True), acceptance_time))
    return "applied", applied


def _apply_memory_decisions_impl(conn, user_id: str, snapshot: Dict[str, Any],
                                 accepted, current_sources, build_id: str, *,
                                 acceptance_time: str) -> Dict[str, Any]:
    """Apply validated private context decisions and durable receipts.

    The caller owns the outer transaction. When called directly this starts a
    SQLite IMMEDIATE transaction; it never commits, so changes can be composed.
    """
    owner = str(user_id or "").strip()
    build = str(build_id or "").strip()
    if not owner or not build:
        raise ValueError("owner and build_id are required")
    normalized_acceptance_time = _source_clock(acceptance_time)
    if not normalized_acceptance_time:
        raise ValueError("valid acceptance_time is required")
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    decisions = _decision_list(accepted)
    result = {"applied": [], "reused": [], "rejected": []}
    if str(snapshot.get("owner_id") or "").strip() != owner:
        result["rejected"] = [{"reason": "wrong_owner"}]
        return result
    started = False
    savepoint = "dn_memory_apply"
    if not conn.in_transaction:
        _execute(conn, "BEGIN IMMEDIATE")
        started = True
    else:
        _execute(conn, f"SAVEPOINT {savepoint}")
    try:
        owner_row = _execute(conn, "SELECT 1 FROM users WHERE id=?", (owner,)).fetchone()
        if owner_row is None:
            result["rejected"] = [{"reason": "wrong_owner"}]
            if not started:
                _execute(conn, f"RELEASE SAVEPOINT {savepoint}")
            return result
        facts = {str(f.get("memory_ref") or "").strip(): f
                 for f in snapshot.get("facts") or [] if isinstance(f, dict)}
        for raw in decisions:
            if not isinstance(raw, dict):
                result["rejected"].append({"reason": "invalid_decision"})
                continue
            kind = str(raw.get("kind") or "").strip()
            event_result = _apply_event_memory_decision(
                conn, owner, snapshot, raw, current_sources, build,
                normalized_acceptance_time)
            if event_result is not None:
                outcome, record = event_result
                if outcome == "applied":
                    result["applied"].append(record)
                elif outcome == "reused":
                    result["reused"].append(record)
                else:
                    result["rejected"].append(record)
                continue
            action = str(raw.get("action") or "").strip().casefold()
            context_id = str(raw.get("context_id") or raw.get("item_id") or "").strip()
            ref = str(raw.get("memory_ref") or "").strip()
            if kind != "context":
                result["rejected"].append({"memory_ref": ref, "reason": "unsupported_kind"})
                continue
            if raw.get("owner_id") is not None and str(raw.get("owner_id")) != owner:
                result["rejected"].append({"context_id": context_id, "reason": "wrong_owner"})
                continue
            if not context_id:
                result["rejected"].append({"reason": "context_id_required"})
                continue
            decision_key = str(raw.get("decision_key") or ref or context_id).strip()
            if not decision_key:
                result["rejected"].append({"context_id": context_id, "reason": "decision_key_required"})
                continue
            source, source_error = _context_source(raw, current_sources)
            fingerprint = _memory_fingerprint(raw, source, normalized_acceptance_time)
            receipt_cur = _execute(conn, "SELECT input_fingerprint, result_json "
                                       "FROM briefing_memory_receipts "
                                       "WHERE user_id=? AND build_id=? AND decision_key=?",
                                  (owner, build, decision_key))
            receipt = _fetchone_dict(receipt_cur)
            if receipt is not None:
                if receipt["input_fingerprint"] != fingerprint:
                    raise MemoryReceiptConflict(
                        f"receipt key reused with different input: {decision_key}")
                try:
                    reused = json.loads(receipt["result_json"])
                except (TypeError, ValueError):
                    raise MemoryReceiptConflict("stored memory receipt is invalid")
                result["reused"].append(reused)
                continue
            if action not in {"create", "update"}:
                result["rejected"].append({"context_id": context_id, "reason": "unsupported_action"})
                continue
            if source_error:
                result["rejected"].append({"context_id": context_id, "reason": source_error})
                continue
            if action == "create" and ref:
                result["rejected"].append({"context_id": context_id,
                                            "reason": "memory_identity_mismatch"})
                continue
            if action == "update" and not ref:
                result["rejected"].append({"context_id": context_id,
                                            "reason": "memory_ref_required"})
                continue
            if action == "update" and ref:
                bound = facts.get(ref)
                if (not bound or str(bound.get("kind") or "") != "context" or
                        str(bound.get("item_id") or "") != context_id or
                        bound.get("revision") != raw.get("revision")):
                    result["rejected"].append({
                        "context_id": context_id, "reason": "memory_identity_mismatch"})
                    continue
            fields, fields_error = _context_fields(raw)
            if fields_error:
                result["rejected"].append({"context_id": context_id, "reason": fields_error})
                continue
            evidence = _context_evidence(fields, raw, source)
            if (evidence is None and action == "update" and
                    set(fields) == {"context_type"}):
                # A classification-only update may advance the source
                # metadata while retaining the prior, independently proven
                # field receipts. It contributes no new factual proof.
                evidence = {"context_type": {
                    "value": fields["context_type"],
                    "evidence_status": "metadata"}}
            if evidence is None:
                result["rejected"].append({"context_id": context_id, "reason": "invalid_evidence_records"})
                continue
            source_id, source_mailbox = _context_source_identity(source[0])
            if raw.get("relationships") not in (None, [], {}):
                result["rejected"].append({"context_id": context_id,
                                            "reason": "unsupported_relationships"})
                continue
            relationships = []
            existing_cur = _execute(conn, "SELECT * FROM briefing_context_facts "
                                         "WHERE user_id=? AND context_id=?",
                                     (owner, context_id))
            existing = _fetchone_dict(existing_cur)
            if action == "create" and existing is not None:
                result["rejected"].append({"context_id": context_id, "reason": "context_exists"})
                continue
            if action == "update":
                if existing is None:
                    result["rejected"].append({"context_id": context_id, "reason": "unknown_context"})
                    continue
                status = str(existing.get("lifecycle_status") or "active")
                if status != "active":
                    result["rejected"].append({"context_id": context_id, "reason": "inactive_context"})
                    continue
                expected = raw.get("revision")
                if not isinstance(expected, int) or isinstance(expected, bool):
                    result["rejected"].append({"context_id": context_id, "reason": "invalid_revision"})
                    continue
                if expected != int(existing.get("revision") or 0):
                    result["rejected"].append({"context_id": context_id, "reason": "stale_revision"})
                    continue
                if _clock_value(source[1]) <= _clock_value(existing.get("source_timestamp")):
                    result["rejected"].append({"context_id": context_id, "reason": "stale_source"})
                    continue
                old_fields = _json_object(existing.get("accepted_fields_json"))
                fields = dict(old_fields, **fields)
                old_evidence = _json_object(existing.get("evidence_records_json"))
                evidence = dict(old_evidence, **evidence)
                relationships = json.loads(existing.get("relationships_json") or "[]")
                revision = expected + 1
                status = str(existing.get("lifecycle_status") or "active")
                if raw.get("lifecycle_status") not in (None, "active") or raw.get("status") not in (None, "active"):
                    result["rejected"].append({"context_id": context_id, "reason": "invalid_status"})
                    continue
                update_sql = ("UPDATE briefing_context_facts SET revision=?, accepted_fields_json=?, "
                              "source_mailbox_user_id=?, source_email_id=?, source_timestamp=?, "
                              "source_version=?, evidence_records_json=?, relationships_json=?, lifecycle_status=?, "
                              "originating_build_id=?, updated_at=? WHERE user_id=? AND context_id=?")
                _execute(conn, update_sql, (revision, json.dumps(fields, sort_keys=True),
                    source_mailbox, source_id, source[1], source[3],
                    json.dumps(evidence, sort_keys=True), json.dumps(relationships, sort_keys=True),
                    status, build, normalized_acceptance_time, owner, context_id))
            else:
                revision = raw.get("revision", 0)
                if revision != 0 or not isinstance(revision, int) or isinstance(revision, bool):
                    result["rejected"].append({"context_id": context_id, "reason": "invalid_revision"})
                    continue
                status = "active"
                if raw.get("lifecycle_status") not in (None, "active") or raw.get("status") not in (None, "active"):
                    result["rejected"].append({"context_id": context_id, "reason": "invalid_status"})
                    continue
                stamp = source[1]
                _execute(conn, """INSERT INTO briefing_context_facts
                    (user_id,context_id,revision,accepted_fields_json,
                     source_mailbox_user_id,source_email_id,source_timestamp,
                     source_version,evidence_records_json,relationships_json,lifecycle_status,
                     originating_build_id,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (owner, context_id, 0, json.dumps(fields, sort_keys=True),
                     source_mailbox, source_id, stamp, source[3],
                     json.dumps(evidence, sort_keys=True), json.dumps(relationships, sort_keys=True),
                     status, build, normalized_acceptance_time, normalized_acceptance_time))
            applied = {"context_id": context_id, "revision": revision,
                       "action": action, "decision_key": decision_key,
                       "acceptance_time": normalized_acceptance_time}
            _execute(conn, """INSERT INTO briefing_memory_receipts
                (user_id,build_id,decision_key,input_fingerprint,result_json,created_at)
                VALUES (?,?,?,?,?,?)""", (owner, build, decision_key, fingerprint,
                json.dumps(applied, sort_keys=True), normalized_acceptance_time))
            result["applied"].append(applied)
    except Exception:
        try:
            _execute(conn, f"ROLLBACK TO SAVEPOINT {savepoint}")
            _execute(conn, f"RELEASE SAVEPOINT {savepoint}")
        except Exception:
            if started:
                conn.rollback()
        if started:
            conn.rollback()
        raise
    if not started:
        _execute(conn, f"RELEASE SAVEPOINT {savepoint}")
    return result


def apply_memory_decisions(conn, user_id: str, snapshot: Dict[str, Any],
                           accepted, current_sources, build_id: str, *,
                           acceptance_time: str) -> Dict[str, Any]:
    """Apply context decisions and event schedule proposals atomically.

    The state helper requires ``sqlite3.Row`` while the memory receipt path
    accepts either row shape. Establish it for the complete operation and
    restore the caller's factory even when transaction setup or a write fails.
    """
    original_factory = getattr(conn, "row_factory", None)
    if _is_sqlite(conn):
        conn.row_factory = sqlite3.Row
    try:
        return _apply_memory_decisions_impl(
            conn, user_id, snapshot, accepted, current_sources, build_id,
            acceptance_time=acceptance_time)
    finally:
        if _is_sqlite(conn):
            conn.row_factory = original_factory


def _context_parent_record(row, *, outcome=None):
    """Return the public, text-free identity and lifecycle receipt."""
    record = {
        "decision_id": str(row.get("decision_id") or ""),
        "decision_action": row.get("decision_action") or "hide",
        "prior_lifecycle_status": row.get("prior_lifecycle_status"),
        "applied_lifecycle_status": row.get("applied_lifecycle_status"),
        "prior_revision": int(row.get("prior_revision") or 0),
        "applied_revision": int(row.get("applied_revision") or 0),
        "applied_at": row.get("applied_at"),
    }
    if row.get("undone_at"):
        record["undone_at"] = row.get("undone_at")
    if row.get("undo_result"):
        record["undo_result"] = row.get("undo_result")
    if row.get("undo_applied_revision") is not None:
        record["undo_applied_revision"] = int(row["undo_applied_revision"])
    if outcome:
        record["outcome"] = outcome
    return record


def _context_parent_undo_record(row, *, outcome=None):
    """Return the canonical receipt for the original Undo operation."""
    try:
        hide_revision = int(row.get("applied_revision") or 0)
        undo_revision = int(row.get("undo_applied_revision") or hide_revision + 1)
    except (TypeError, ValueError):
        hide_revision, undo_revision = 0, 1
    record = {
        "decision_id": str(row.get("decision_id") or ""),
        "decision_action": row.get("decision_action") or "hide",
        "prior_lifecycle_status": "hidden",
        "applied_lifecycle_status": "active",
        "prior_revision": hide_revision,
        "applied_revision": undo_revision,
        "applied_at": row.get("undone_at"),
        "undone_at": row.get("undone_at"),
        "undo_applied_revision": undo_revision,
    }
    if row.get("undo_result"):
        record["undo_result"] = row.get("undo_result")
    if outcome:
        record["outcome"] = outcome
    return record


def _context_parent_result(bucket, context_id, reason=None, **extra):
    row = {"context_id": str(context_id or "")}
    if reason:
        row["reason"] = reason
    row.update(extra)
    return {"applied": [] if bucket != "applied" else [row],
            "reused": [] if bucket != "reused" else [row],
            "rejected": [] if bucket != "rejected" else [row]}


def _apply_context_parent_operation(conn, user_id, context_id, *,
                                    decision_id, applied_at, undo=False):
    """Apply one exact parent Hide or its matching Undo.

    The context row is locked before any audit lookup. The caller owns the
    outer connection transaction; this helper starts a SQLite IMMEDIATE
    transaction only when called directly through a fresh connection.
    """
    owner = str(user_id or "").strip()
    context = str(context_id or "").strip()
    decision = str(decision_id or "").strip()
    stamp = _source_clock(applied_at)
    operation = "undo" if undo else "hide"
    if not owner or not context or not decision or not stamp:
        return _context_parent_result(
            "rejected", context, "invalid_operation_identity")

    started = False
    savepoint = "dn_context_parent"
    if not conn.in_transaction:
        _execute(conn, "BEGIN IMMEDIATE")
        started = True
    else:
        _execute(conn, "SAVEPOINT " + savepoint)
    try:
        lock_sql = ("SELECT * FROM briefing_context_facts "
                    "WHERE user_id=? AND context_id=?")
        context_row = _fetchone_dict(_execute(conn, lock_sql, (owner, context)))
        if context_row is None:
            result = _context_parent_result("rejected", context,
                                            "context_not_found")
            if not started:
                _execute(conn, "RELEASE SAVEPOINT " + savepoint)
            return result

        existing = _fetchone_dict(_execute(
            conn,
            "SELECT * FROM briefing_context_parent_decisions "
            "WHERE decision_id=?",
            (decision,),
        ))
        if existing is not None and (
                str(existing.get("user_id") or "") != owner or
                str(existing.get("context_id") or "") != context or
                str(existing.get("decision_action") or "") != "hide"):
            result = _context_parent_result("rejected", context,
                                            "decision_id_conflict",
                                            decision_id=decision)
            if not started:
                _execute(conn, "RELEASE SAVEPOINT " + savepoint)
            return result

        status = str(context_row.get("lifecycle_status") or "")
        try:
            revision = int(context_row.get("revision"))
        except (TypeError, ValueError):
            revision = -1

        if not undo:
            if existing is not None:
                if (existing.get("undone_at") is None and status == "hidden"
                        and revision == int(existing.get("applied_revision") or -1)):
                    result = _context_parent_result(
                        "reused", context,
                        **_context_parent_record(existing, outcome="reused"))
                else:
                    result = _context_parent_result("rejected", context,
                                                    "decision_id_reuse",
                                                    decision_id=decision)
                if not started:
                    _execute(conn, "RELEASE SAVEPOINT " + savepoint)
                return result
            active = _fetchone_dict(_execute(
                conn,
                "SELECT * FROM briefing_context_parent_decisions "
                "WHERE user_id=? AND context_id=? AND undone_at IS NULL "
                "ORDER BY sequence_id DESC LIMIT 1",
                (owner, context),
            ))
            if active is not None:
                try:
                    active_revision = int(active.get("applied_revision") or -1)
                except (TypeError, ValueError):
                    active_revision = -1
                if status == "hidden" and revision == active_revision:
                    result = _context_parent_result(
                        "reused", context,
                        **_context_parent_record(active, outcome="reused"))
                    if not started:
                        _execute(conn, "RELEASE SAVEPOINT " + savepoint)
                    return result
            if status != "active":
                result = _context_parent_result("rejected", context,
                                                "inactive_context")
                if not started:
                    _execute(conn, "RELEASE SAVEPOINT " + savepoint)
                return result
            next_revision = revision + 1
            update_sql = ("UPDATE briefing_context_facts SET revision=?, "
                          "lifecycle_status=?, updated_at=? "
                          "WHERE user_id=? AND context_id=? AND revision=? "
                          "AND lifecycle_status=?")
            updated = _execute(conn, update_sql, (
                next_revision, "hidden", stamp, owner, context, revision, "active"))
            if updated.rowcount != 1:
                result = _context_parent_result("rejected", context,
                                                "context_state_changed")
                if not started:
                    _execute(conn, "RELEASE SAVEPOINT " + savepoint)
                return result
            _execute(conn, """INSERT INTO briefing_context_parent_decisions
                (decision_id,user_id,context_id,decision_action,
                 prior_lifecycle_status,applied_lifecycle_status,
                 prior_revision,applied_revision,applied_at)
                VALUES (?,?,?,?,?,?,?,?,?)""",
                (decision, owner, context, "hide", status, "hidden",
                 revision, next_revision, stamp))
            record = {"decision_id": decision, "context_id": context,
                      "decision_action": "hide",
                      "applied_revision": next_revision,
                      "prior_revision": revision,
                      "prior_lifecycle_status": status,
                      "applied_lifecycle_status": "hidden",
                      "applied_at": stamp}
        else:
            if existing is None:
                result = _context_parent_result("rejected", context,
                                                "hide_decision_not_found",
                                                decision_id=decision)
                if not started:
                    _execute(conn, "RELEASE SAVEPOINT " + savepoint)
                return result
            if existing.get("undone_at") is not None:
                latest = _fetchone_dict(_execute(
                    conn,
                    "SELECT decision_id FROM briefing_context_parent_decisions "
                    "WHERE user_id=? AND context_id=? AND undone_at IS NULL "
                    "ORDER BY sequence_id DESC LIMIT 1",
                    (owner, context),
                ))
                if latest is not None and latest.get("decision_id") != decision:
                    result = _context_parent_result("rejected", context,
                                                    "stale_hide",
                                                    decision_id=decision)
                else:
                    result = _context_parent_result(
                        "reused", context,
                        **_context_parent_undo_record(existing, outcome="reused"))
                if not started:
                    _execute(conn, "RELEASE SAVEPOINT " + savepoint)
                return result
            expected_revision = int(existing.get("applied_revision") or -1)
            if status != "hidden" or revision != expected_revision:
                result = _context_parent_result("rejected", context,
                                                "stale_hide",
                                                decision_id=decision)
                if not started:
                    _execute(conn, "RELEASE SAVEPOINT " + savepoint)
                return result
            next_revision = revision + 1
            update_sql = ("UPDATE briefing_context_facts SET revision=?, "
                          "lifecycle_status=?, updated_at=? "
                          "WHERE user_id=? AND context_id=? AND revision=? "
                          "AND lifecycle_status=?")
            updated = _execute(conn, update_sql, (
                next_revision, "active", stamp, owner, context, revision, "hidden"))
            if updated.rowcount != 1:
                result = _context_parent_result("rejected", context,
                                                "context_state_changed")
                if not started:
                    _execute(conn, "RELEASE SAVEPOINT " + savepoint)
                return result
            _execute(conn, """UPDATE briefing_context_parent_decisions
                SET undone_at=?, undo_applied_revision=?, undo_result=?
                WHERE decision_id=? AND user_id=? AND context_id=?
                  AND undone_at IS NULL""",
                (stamp, next_revision, "applied", decision, owner, context))
            record = {"decision_id": decision, "context_id": context,
                      "decision_action": "hide",
                      "applied_revision": next_revision,
                      "prior_revision": revision,
                      "prior_lifecycle_status": "hidden",
                      "applied_lifecycle_status": "active",
                      "applied_at": stamp, "undone_at": stamp,
                      "undo_applied_revision": next_revision,
                      "undo_result": "applied"}
        if not started:
            _execute(conn, "RELEASE SAVEPOINT " + savepoint)
        return {"applied": [record], "reused": [], "rejected": []}
    except Exception:
        if started and _is_sqlite(conn):
            conn.rollback()
        else:
            try:
                _execute(conn, "ROLLBACK TO SAVEPOINT " + savepoint)
                _execute(conn, "RELEASE SAVEPOINT " + savepoint)
            except Exception:
                pass
        raise


def hide_briefing_context(conn, user_id: str, context_id: str, *,
                          decision_id: str, applied_at: str) -> Dict[str, Any]:
    return _apply_context_parent_operation(
        conn, user_id, context_id, decision_id=decision_id,
        applied_at=applied_at, undo=False)


def undo_briefing_context_hide(conn, user_id: str, context_id: str,
                               decision_id: str, *, applied_at: str) -> Dict[str, Any]:
    return _apply_context_parent_operation(
        conn, user_id, context_id, decision_id=decision_id,
        applied_at=applied_at, undo=True)


_MEMORY_DECISION_ACTIONS = frozenset({"keep", "update"})
_MEMORY_UNSUPPORTED_ACTIONS = frozenset({"resolve", "merge"})
_MEMORY_SOURCE_ACTIONS = frozenset({"update"})
_MEMORY_VALUE_FIELDS = frozenset({
    "date", "deadline", "start_time", "end_time", "time", "child",
    "title", "description",
})
_MEMORY_KEEP_FIELDS = frozenset({"show_today", "remember_only"})
_MEMORY_TIME_FIELDS = frozenset({"time", "start_time", "end_time"})


_EMAIL_QUOTE_PREFIX_RE = re.compile(r"(?m)^[ \t]*(?:>[ \t]*)+")


def _normalized_quote(value):
    """Normalize exact email evidence without changing its punctuation.

    Email replies commonly put a ``>`` quote marker at the start of each
    quoted line.  The writer may copy the same contiguous passage as folded
    prose, so those markers and transport line endings must not interrupt the
    containment check.  Only line-leading quote markers are removed.  We do
    not strip punctuation or perform fuzzy matching.
    """
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    text = _EMAIL_QUOTE_PREFIX_RE.sub("", text)
    return " ".join(text.casefold().split())


def _decision_list(decisions):
    """Accept the wire shape used by the writer and the direct test API."""
    if isinstance(decisions, dict):
        return list(decisions.get("mutations") or decisions.get("decisions") or [])
    return list(decisions or []) if isinstance(decisions, (list, tuple)) else []


def _decision_ref(decision):
    return str(decision.get("memory_ref") or decision.get("ref") or
               decision.get("memory_id") or "").strip()


def _source_for_decision(fact, decision, current_sources):
    source_id = str(decision.get("source_email_id") or
                    decision.get("source_id") or decision.get("email_id") or
                    decision.get("gmail_id") or "").strip()
    mailbox = str(decision.get("source_mailbox_user_id") or
                   decision.get("mailbox_user_id") or
                   decision.get("source_mailbox_id") or "").strip()
    if not source_id:
        return None, "source_required"
    if not mailbox:
        return None, "source_mailbox_required"
    claimed_clock = _source_clock(decision.get("source_timestamp"))
    if not claimed_clock:
        return None, "source_timestamp_required"
    matches = []
    for source in current_sources or []:
        if not isinstance(source, dict):
            continue
        current_id, current_mailbox = _context_source_identity(source)
        if current_id != source_id:
            continue
        if mailbox and current_mailbox != mailbox:
            continue
        matches.append(source)
    if len(matches) != 1:
        return None, "ambiguous_source_mailbox" if len(matches) > 1 else "source_not_current"
    source = matches[0]
    current_clock = _context_source_clock(source)
    if not current_clock:
        return None, "source_clock_required"
    if claimed_clock != current_clock:
        return None, "source_timestamp_mismatch"
    return source, None


def _source_quote_is_present(source, quote):
    quote = _normalized_quote(quote)
    if not quote:
        return False
    haystack = _normalized_quote("\n".join(
        str(source.get(key) or "") for key in ("subject", "body")))
    if quote in haystack:
        return True
    return _source_quote_in_body(
        "\n".join(str(source.get(key) or "") for key in ("subject", "body")),
        quote)


def _source_is_newer(fact, source):
    try:
        from briefing_state import _clock_value
        old = _clock_value((fact.get("source") or {}).get("source_timestamp"))
        new = _clock_value(_context_source_clock(source))
        return old is not None and new is not None and new > old
    except (ImportError, TypeError, ValueError, OverflowError):
        return False


def _field_value_supported(fact, field, value, quote):
    try:
        from briefing_state import _quote_supports_schedule_value
        if field in {"start_time", "end_time", "date", "deadline"}:
            candidate = str(value or "").strip()
            return _quote_supports_schedule_value(
                "start_time" if field in {"date", "deadline"} else field,
                candidate, quote)
        if field == "time":
            day = str(fact.get("date") or "").strip()[:10]
            candidate = str(value or "").strip()
            if not day or not candidate:
                return False
            if re.fullmatch(r"\d{1,2}:\d{2}", candidate):
                candidate = f"{day} {candidate}:00"
            elif re.fullmatch(r"\d{1,2}:\d{2}\s*[APap][Mm]", candidate):
                parsed = datetime.strptime(candidate.replace(" ", ""), "%I:%M%p")
                candidate = f"{day} {parsed.strftime('%H:%M:%S')}"
            return _quote_supports_schedule_value("start_time", candidate, quote)
    except (ImportError, TypeError, ValueError, OverflowError):
        return False
    return _normalized_quote(str(value or "")) in _normalized_quote(quote)


def _field_quotes(decision):
    quotes = decision.get("field_quotes")
    return quotes if isinstance(quotes, dict) else {}


def validate_memory_decisions(snapshot, decisions, current_sources, reviewed_refs=()):
    """Validate the writer's sparse memory proposals against one snapshot.

    This is a transport and concurrency contract, not a relevance model. A
    stored fact is accounted for by either an accepted sparse mutation or a
    reviewed reference. Omitted references remain ``unaccounted`` and are
    never interpreted as deletion, completion, or dismissal.
    """
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    facts = {
        str(fact.get("memory_ref") or "").strip(): fact
        for fact in (snapshot.get("facts") or [])
        if isinstance(fact, dict) and str(fact.get("memory_ref") or "").strip()
    }
    manifest = snapshot.get("manifest") or {}
    supplied = []
    for ref in manifest.get("supplied_refs") or facts:
        ref = str(ref or "").strip()
        if ref and ref not in supplied:
            supplied.append(ref)
    accepted, rejected = [], []
    accepted_refs = set()
    reviewed = []
    snapshot_owner = str(snapshot.get("owner_id") or "").strip()
    for raw_ref in (reviewed_refs or []):
        ref = str(raw_ref or "").strip()
        if not ref:
            continue
        if not snapshot_owner:
            rejected.append({"memory_ref": ref, "reason": "wrong_owner"})
            continue
        if ref not in facts or ref not in supplied:
            rejected.append({"memory_ref": ref, "reason": "unknown_memory_ref"})
            continue
        if ref not in reviewed:
            reviewed.append(ref)

    for raw in _decision_list(decisions):
        if not isinstance(raw, dict):
            continue
        ref = _decision_ref(raw)
        base = {"memory_ref": ref}
        fact = facts.get(ref)
        if fact is None or ref not in supplied:
            rejected.append(dict(base, reason="unknown_memory_ref"))
            continue
        if not snapshot_owner:
            rejected.append(dict(base, reason="wrong_owner"))
            continue
        if raw.get("owner_id") is not None and str(raw.get("owner_id")) != str(
                snapshot.get("owner_id") or ""):
            rejected.append(dict(base, reason="wrong_owner"))
            continue
        if str(fact.get("owner_id") or snapshot.get("owner_id") or "") != str(
                snapshot.get("owner_id") or ""):
            rejected.append(dict(base, reason="wrong_owner"))
            continue
        explicit_kind = str(raw.get("kind") or "").strip()
        if explicit_kind and explicit_kind != str(fact.get("kind") or ""):
            rejected.append(dict(base, reason="memory_identity_mismatch"))
            continue
        # Context facts use their own sparse field and provenance contract.
        # Keep this branch ahead of the event schedule allowlist so a context
        # ``instructions`` or ``contact`` update cannot be treated as an
        # event title/description mutation.
        if str(raw.get("kind") or fact.get("kind") or "") == "context":
            if str(fact.get("kind") or "") != "context":
                rejected.append(dict(base, reason="memory_identity_mismatch"))
                continue
            expected_item_id = str(fact.get("item_id") or "").strip()
            claimed_item_ids = [str(raw.get(key) or "").strip()
                                for key in ("item_id", "context_id")
                                if raw.get(key) not in (None, "")]
            if any(claimed != expected_item_id for claimed in claimed_item_ids):
                rejected.append(dict(base, reason="memory_identity_mismatch"))
                continue
            revision_raw = raw.get("revision")
            revision = revision_raw if isinstance(revision_raw, int) and not isinstance(
                revision_raw, bool) else None
            if revision is None or not isinstance(fact.get("revision"), int) or isinstance(
                    fact.get("revision"), bool):
                rejected.append(dict(base, reason="invalid_revision"))
                continue
            if revision != fact.get("revision"):
                rejected.append(dict(base, reason="stale_revision"))
                continue
            action = str(raw.get("action") or "").strip().casefold()
            if action not in _MEMORY_DECISION_ACTIONS:
                rejected.append(dict(base, reason="unsupported_action" if action in
                                     _MEMORY_UNSUPPORTED_ACTIONS else "unknown_action"))
                continue
            if not str(raw.get("reason") or "").strip():
                rejected.append(dict(base, reason="reason_required"))
                continue
            values = raw.get("fields") if raw.get("fields") is not None else raw.get("values")
            if action == "keep":
                if values not in (None, {}, []):
                    rejected.append(dict(base, reason="unsupported_field"))
                    continue
                accepted.append({"memory_ref": ref,
                                 "item_id": str(fact.get("item_id") or ""),
                                 "kind": "context", "revision": revision,
                                 "action": "keep",
                                 "reason": str(raw.get("reason") or "").strip(),
                                 "values": {},
                                 "response_scope": _proposal_scope(raw)})
                accepted_refs.add(ref)
                continue
            status = str(fact.get("status") or "active").strip().casefold()
            if status in {"hidden", "inactive", "resolved"}:
                rejected.append(dict(base, reason="inactive_context"))
                continue
            if fact.get("parent_decision"):
                rejected.append(dict(base, reason="parent_state_protected"))
                continue
            if not isinstance(values, dict) or not values:
                rejected.append(dict(base, reason="fields_required"))
                continue
            unknown = sorted(set(values) - _CONTEXT_FIELD_ALLOWLIST)
            if unknown:
                rejected.append(dict(base, reason="unsupported_field",
                                     fields=unknown))
                continue
            if any(not isinstance(value, str) or not value.strip()
                   for value in values.values()):
                rejected.append(dict(base, reason="invalid_field_type"))
                continue
            source, source_error = _context_source(raw, current_sources)
            if source_error:
                rejected.append(dict(base, reason=source_error))
                continue
            if not _source_is_newer(fact, source[0]):
                rejected.append(dict(base, reason="stale_source"))
                continue
            evidence = _context_evidence(values, raw, source)
            if evidence is None:
                rejected.append(dict(base, reason="invalid_evidence_records"))
                continue
            accepted.append({"memory_ref": ref,
                             "item_id": str(fact.get("item_id") or ""),
                             "kind": "context", "revision": revision,
                             "action": "update",
                             "reason": str(raw.get("reason") or "").strip(),
                             "values": {str(k): str(v).strip() for k, v in values.items()},
                             "fields": {str(k): str(v).strip() for k, v in values.items()},
                             "source_email_id": _context_source_identity(source[0])[0],
                             "source_mailbox_user_id": _context_source_identity(source[0])[1],
                             "source_timestamp": source[1],
                             "evidence_quote": source[2],
                             "field_quotes": {key: record["evidence_quote"]
                                              for key, record in evidence.items()
                                              if record.get("evidence_status") == "verified"},
                             "response_scope": _proposal_scope(raw)})
            accepted_refs.add(ref)
            continue
        revision_raw = raw.get("revision")
        revision = revision_raw if isinstance(revision_raw, int) and not isinstance(
            revision_raw, bool) else None
        current_raw = fact.get("revision", 1)
        current_revision = current_raw if isinstance(current_raw, int) and not isinstance(
            current_raw, bool) else None
        if revision is None or current_revision is None:
            rejected.append(dict(base, reason="invalid_revision"))
            continue
        if revision != current_revision:
            rejected.append(dict(base, reason="stale_revision"))
            continue
        action = str(raw.get("action") or "").strip().casefold()
        if action in _MEMORY_UNSUPPORTED_ACTIONS:
            rejected.append(dict(base, reason="unsupported_action"))
            continue
        if action not in _MEMORY_DECISION_ACTIONS:
            rejected.append(dict(base, reason="unknown_action"))
            continue
        if not str(raw.get("reason") or "").strip():
            rejected.append(dict(base, reason="reason_required"))
            continue
        values_raw = raw.get("values")
        if action == "update" and not isinstance(values_raw, dict):
            rejected.append(dict(base, reason="malformed_values"))
            continue
        if action == "update" and not values_raw:
            rejected.append(dict(base, reason="values_required"))
            continue
        if values_raw is not None and not isinstance(values_raw, dict):
            rejected.append(dict(base, reason="malformed_values"))
            continue
        values = dict(values_raw or {})
        invalid_values = [field for field, value in values.items()
                          if (action != "keep" and
                              (not isinstance(value, str) or not value.strip()))]
        if invalid_values:
            rejected.append(dict(base, reason="invalid_value",
                                 fields=sorted(invalid_values)))
            continue
        allowed_values = (_MEMORY_KEEP_FIELDS if action == "keep"
                          else _MEMORY_VALUE_FIELDS)
        unknown_values = sorted(set(values) - allowed_values)
        if unknown_values:
            rejected.append(dict(base, reason="unknown_value_field",
                                 fields=unknown_values))
            continue
        if str(fact.get("status") or "").casefold() in {
                "hidden", "dismissed", "done", "canceled"} and (
                    values or action != "keep"):
            rejected.append(dict(base, reason="parent_hidden" if str(
                fact.get("status")).casefold() == "hidden" else "inactive_memory"))
            continue
        if action in _MEMORY_SOURCE_ACTIONS and fact.get("parent_decision"):
            rejected.append(dict(base, reason="parent_state_protected"))
            continue
        if action == "merge":
            target_ref = str(raw.get("target_memory_ref") or "").strip()
            target = facts.get(target_ref)
            if (not target_ref or target is None or target_ref == ref or
                    str(target.get("kind") or "") != str(fact.get("kind") or "") or
                    str(raw.get("target_revision") or "") != str(
                        target.get("revision"))):
                rejected.append(dict(base, reason="merge_target_required"))
                continue
        source = None
        if action in _MEMORY_SOURCE_ACTIONS:
            source, source_error = _source_for_decision(fact, raw, current_sources)
            if source_error:
                rejected.append(dict(base, reason=source_error))
                continue
            if not _source_is_newer(fact, source):
                rejected.append(dict(base, reason="stale_source"))
                continue
        if action == "keep":
            accepted.append({"memory_ref": ref,
                             "item_id": str(fact.get("item_id") or ""),
                             "kind": str(fact.get("kind") or ""),
                             "revision": revision, "action": action,
                             "reason": str(raw.get("reason") or "").strip(),
                             "values": values})
            accepted_refs.add(ref)
            continue
        quote = raw.get("evidence_quote") or raw.get("source_quote")
        if not _source_quote_is_present(source, quote):
            rejected.append(dict(base, reason="source_quote_not_found"))
            continue
        field_quotes = _field_quotes(raw)
        if action in _MEMORY_SOURCE_ACTIONS:
            missing = [field for field in values
                       if not field_quotes.get(field)]
            if missing:
                rejected.append(dict(base, reason="time_quote_required",
                                     fields=sorted(missing)))
                continue
            absent = [field for field in values
                      if not _source_quote_is_present(source, field_quotes.get(field))]
            if absent:
                rejected.append(dict(base, reason="field_quote_not_found",
                                     fields=sorted(absent)))
                continue
            wrong = [field for field in values
                     if not _field_value_supported(
                         fact, field, values.get(field), field_quotes.get(field))]
            if wrong:
                rejected.append(dict(base, reason="value_not_in_quote",
                                     fields=sorted(wrong)))
                continue
        result = {
            "memory_ref": ref,
            "item_id": str(fact.get("item_id") or ""),
            "kind": str(fact.get("kind") or ""),
            "revision": revision,
            "action": action,
            "reason": str(raw.get("reason") or "").strip(),
            "values": values,
            "source_email_id": _context_source_identity(source)[0],
            "source_mailbox_user_id": _context_source_identity(source)[1],
            "source_timestamp": _context_source_clock(source),
            "evidence_quote": str(quote or ""),
        }
        if action == "merge":
            result["target_memory_ref"] = str(raw.get("target_memory_ref"))
            result["target_item_id"] = str(target.get("item_id") or "")
            result["target_revision"] = int(target.get("revision"))
        if field_quotes:
            result["field_quotes"] = {str(k): str(v) for k, v in field_quotes.items()
                                       if v}
        accepted.append(result)
        accepted_refs.add(ref)

    accounted = accepted_refs | set(reviewed)
    return {
        "accepted": accepted,
        "rejected": rejected,
        "reviewed_refs": reviewed,
        "unaccounted": [ref for ref in supplied if ref not in accounted],
    }


_CONTEXT_FORBIDDEN_MODEL_FIELDS = frozenset({
    "owner_id", "context_id", "item_id", "id", "build_id", "decision_key", "memory_ref",
    "revision", "lifecycle_status", "status", "applied_at", "accepted_at",
    "created_at", "updated_at",
})


def _proposal_scope(proposal, default="unscoped"):
    return str(proposal.get("_memory_response_scope") or
               proposal.get("response_scope") or default).strip() or default


def _frozen_mapping_entry(frozen_mapping, scope, response_ref):
    """Resolve one server-owned response binding without guessing IDs.

    Both the compact ``{ref: entry}`` form and the explicit
    ``{scope: {ref: entry}}`` form are accepted.  A list of entries is also
    useful when a caller serializes bindings alongside chunk responses.
    """
    if not isinstance(frozen_mapping, (dict, list, tuple)):
        return None
    if isinstance(frozen_mapping, (list, tuple)):
        matches = []
        for item in frozen_mapping:
            if not isinstance(item, dict):
                continue
            if (str(item.get("response_ref") or item.get("proposal_ref") or "").strip()
                    != response_ref):
                continue
            item_scope = str(item.get("response_scope") or item.get("scope") or
                             "unscoped").strip() or "unscoped"
            if item_scope == scope:
                matches.append(item)
        return (matches[0] if len(matches) == 1 else
                {"_mapping_conflict": True} if len(matches) > 1 else None)
    scoped = frozen_mapping.get(scope)
    direct = frozen_mapping.get(response_ref)
    scoped_entry = (scoped.get(response_ref)
                    if isinstance(scoped, dict) else None)
    if isinstance(direct, dict) and isinstance(scoped_entry, dict):
        direct_scope = str(direct.get("response_scope") or
                           direct.get("scope") or scope).strip() or scope
        if direct_scope == scope and direct != scoped_entry:
            return {"_mapping_conflict": True}
    if isinstance(direct, dict):
        direct_scope = str(direct.get("response_scope") or
                           direct.get("scope") or "unscoped").strip() or "unscoped"
        if direct_scope == scope or (scope == "unscoped" and
                                     "response_scope" not in direct and
                                     "scope" not in direct):
            return direct
    if isinstance(scoped, dict):
        entry = scoped.get(response_ref)
        if isinstance(entry, dict):
            return entry
    return None


def validate_new_context_proposals(snapshot, proposals, current_sources,
                                   frozen_mapping=None, *, build_id=None,
                                   acceptance_time=None,
                                   require_application_binding=True):
    """Validate source-backed new context proposals, without applying them.

    The model owns only a response-local reference and source-supported
    fields.  ``frozen_mapping`` supplies the server-owned context ID and
    decision key after a successful response.  This function intentionally
    returns ``validated`` inputs, never ``applied`` rows, and refuses to
    manufacture IDs or timestamps.
    """
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    owner = str(snapshot.get("owner_id") or "").strip()
    accepted, rejected, partial = [], [], []
    pending = []
    conflicts = []
    seen = {}
    binding_seen = {}
    ambiguous_bindings = set()
    ambiguous = set()
    if isinstance(proposals, dict):
        proposals = [proposals]
    if not isinstance(proposals, (list, tuple)):
        proposals = []
    if not proposals:
        return {"validated": [], "accepted": [], "rejected": [],
                "partial": [], "conflicts": [], "incomplete": False}
    if not owner:
        return {"validated": [], "accepted": [], "rejected": [
            {"reason": "wrong_owner"}], "partial": [], "conflicts": [], "incomplete": bool(proposals)}
    if (require_application_binding and
            (not isinstance(build_id, str) or not build_id.strip())):
        return {"validated": [], "accepted": [], "rejected": [
            {"reason": "build_id_required"}], "partial": [], "conflicts": [], "incomplete": bool(proposals)}
    stamp = _source_clock(acceptance_time)
    if require_application_binding and not stamp:
        return {"validated": [], "accepted": [], "rejected": [
            {"reason": "acceptance_time_required"}], "partial": [], "conflicts": [], "incomplete": bool(proposals)}
    for raw in proposals:
        if not isinstance(raw, dict):
            rejected.append({"reason": "malformed_proposal"})
            continue
        scope = _proposal_scope(raw)
        response_ref = str(raw.get("response_ref") or
                           raw.get("proposal_ref") or "").strip()
        base = {"response_scope": scope, "response_ref": response_ref}
        if not response_ref:
            rejected.append(dict(base, reason="response_ref_required"))
            continue
        prior = seen.get((scope, response_ref))
        if prior is not None:
            key = (scope, response_ref)
            reason = ("conflicting_duplicate_response_ref"
                      if prior != raw else "duplicate_response_ref")
            conflict = dict(base, reason=reason)
            conflicts.append(conflict)
            rejected.append(conflict)
            ambiguous.add(key)
            accepted[:] = [item for item in accepted
                           if (item.get("response_scope"),
                               item.get("response_ref")) != key]
            pending[:] = [item for item in pending
                          if (item.get("response_scope"),
                              item.get("response_ref")) != key]
            continue
        seen[(scope, response_ref)] = raw
        forbidden = sorted(set(raw) & _CONTEXT_FORBIDDEN_MODEL_FIELDS)
        forbidden = sorted(set(forbidden) | set(
            raw.get("_forbidden_metadata") or []))
        if forbidden:
            rejected.append(dict(base, reason="forbidden_trusted_metadata",
                                 fields=forbidden))
            continue
        reason = str(raw.get("reason") or "").strip()
        if not reason:
            rejected.append(dict(base, reason="reason_required"))
            continue
        if raw.get("_invalid_field_types"):
            rejected.append(dict(base, reason="invalid_field_type",
                                 fields=list(raw.get("_invalid_field_types"))))
            continue
        fields, fields_error = _context_fields(raw)
        if fields_error:
            rejected.append(dict(base, reason=fields_error))
            continue
        source, source_error = _context_source(
            raw, current_sources, allow_field_quote_fallback=True)
        if source_error:
            rejected.append(dict(base, reason=source_error))
            continue
        original_fields = dict(fields)
        evidence = _context_evidence(fields, raw, source)
        if evidence is None:
            # Keep only fields whose own value is literally supported by an
            # exact quote from this current source. A model may add a title or
            # paraphrase one field without proof; that field is dropped, not
            # promoted, while independently proven fields remain admissible.
            evidence = _context_evidence(
                fields, raw, source, allow_partial=True)
            if evidence is None:
                rejected.append(dict(base, reason="invalid_evidence_records"))
                continue
            fields = {field: fields[field] for field in evidence}
        replaced_fields = sorted(
            field for field, record in evidence.items()
            if field != "context_type" and
            _normalized_quote(str(record.get("value") or "")) !=
            _normalized_quote(str(original_fields.get(field) or "")))
        dropped_fields = sorted(set(original_fields) - set(evidence))
        if replaced_fields or dropped_fields:
            partial.append(dict(base, reason="partial_source_evidence",
                                dropped_fields=dropped_fields,
                                replaced_fields=replaced_fields))
        # The evidence record may replace an unsupported paraphrase with the
        # exact source quote. Persist that source-backed value, not the model's
        # unproven wording.
        fields = {field: (record.get("value") if field != "context_type"
                          else fields[field])
                  for field, record in evidence.items()}
        if not require_application_binding:
            # Source admission is deliberately not application admission.
            # Ignore even a caller-supplied mapping until a frozen build ID
            # and stable application timestamp are present.
            source_identity = _context_source_identity(source[0])
            pending.append(dict(
                base,
                reason="pending_frozen_binding",
                source_email_id=source_identity[0],
                source_mailbox_user_id=source_identity[1],
                source_timestamp=source[1],
                source_version=source[3],
                evidence_quote=source[2],
            ))
            continue
        binding = _frozen_mapping_entry(frozen_mapping, scope, response_ref)
        if (scope, response_ref) in ambiguous:
            continue
        if isinstance(binding, dict) and binding.get("_mapping_conflict"):
            rejected.append(dict(base, reason="conflicting_frozen_mapping"))
            continue
        if binding is None:
            rejected.append(dict(base, reason="frozen_mapping_required"))
            continue
        context_id = str(binding.get("context_id") or "").strip()
        decision_key = str(binding.get("decision_key") or "").strip()
        mapped_owner = str(binding.get("owner_id") or owner).strip()
        if not context_id or not decision_key:
            rejected.append(dict(base, reason="frozen_mapping_incomplete"))
            continue
        if mapped_owner != owner or str(binding.get("kind") or "context") != "context":
            rejected.append(dict(base, reason="frozen_mapping_owner_mismatch"))
            continue
        # Mapping metadata is server-owned as well.  A new context always
        # starts at revision 0 and active, irrespective of model claims.
        if (binding.get("revision", 0) != 0 or
                binding.get("status", "active") != "active" or
                binding.get("lifecycle_status", "active") != "active"):
            rejected.append(dict(base, reason="frozen_mapping_state_invalid"))
            continue
        binding_key = (scope, response_ref)
        duplicate_binding = None
        for field in ("context_id", "decision_key"):
            value = str(binding.get(field) or "").strip()
            previous = binding_seen.get((field, value)) if value else None
            if previous is not None and previous != binding_key:
                duplicate_binding = field
                break
        if duplicate_binding:
            conflict = dict(base, reason="conflicting_frozen_mapping_binding",
                            field=duplicate_binding)
            conflicts.append(conflict)
            rejected.append(conflict)
            ambiguous_bindings.add(binding_key)
            for field in ("context_id", "decision_key"):
                value = str(binding.get(field) or "").strip()
                if value:
                    ambiguous_bindings.add(binding_seen.get((field, value)))
            accepted[:] = [item for item in accepted
                           if (item.get("response_scope"),
                               item.get("response_ref")) not in ambiguous_bindings]
            continue
        if binding_key in ambiguous_bindings:
            rejected.append(dict(base, reason="conflicting_frozen_mapping_binding"))
            continue
        for field in ("context_id", "decision_key"):
            value = str(binding.get(field) or "").strip()
            if value:
                binding_seen[(field, value)] = binding_key
        result = {
            "kind": "context", "action": "create", "context_id": context_id,
            "decision_key": decision_key, "revision": 0, "fields": fields,
            "source_email_id": _context_source_identity(source[0])[0],
            "source_mailbox_user_id": _context_source_identity(source[0])[1],
            "source_timestamp": source[1], "evidence_quote": source[2],
            "field_quotes": {key: value["evidence_quote"] for key, value
                             in evidence.items() if value.get("evidence_status") == "verified"},
            "evidence_records": evidence, "response_ref": response_ref,
            "response_scope": scope,
            "acceptance_time": stamp,
        }
        accepted.append(result)
    return {
        # ``validated`` is the only application-shaped output.  It is not a
        # durable/applied claim and must still be passed through storage.
        "validated": accepted, "accepted": accepted, "rejected": rejected,
        "pending": pending,
        "partial": partial,
        "conflicts": conflicts,
        "incomplete": bool(proposals) and (
            bool(rejected) or bool(pending) or not accepted),
        **({"acceptance_time": stamp} if stamp else {}),
        **({"build_id": str(build_id)} if build_id else {}),
    }


def normalize_new_context_proposals(snapshot, proposals, frozen_mapping, *,
                                    build_id, acceptance_time, current_sources):
    """Public spelling for deterministic new-context application inputs."""
    return validate_new_context_proposals(
        snapshot, proposals, current_sources, frozen_mapping,
        build_id=build_id, acceptance_time=acceptance_time)


def normalize_context_memory_updates(snapshot, decisions, frozen_mapping, *,
                                     build_id, acceptance_time,
                                     current_sources=()):
    """Convert validated existing context updates to storage field names.

    This deliberately handles only ``update`` decisions.  ``keep`` is review
    accounting, not a write, and event/general actions stay on their existing
    validators.  The mapping is required even when a fact happens to expose
    an item ID, so model JSON cannot select a persisted target.
    """
    stamp = _source_clock(acceptance_time)
    if not isinstance(build_id, str) or not build_id.strip() or not stamp:
        return {"validated": [], "rejected": [{
            "reason": "build_id_required" if not build_id else
            "acceptance_time_required"}], "incomplete": bool(decisions)}
    facts = {str(f.get("memory_ref") or "").strip(): f
             for f in (snapshot or {}).get("facts") or [] if isinstance(f, dict)}
    result = validate_memory_decisions(
        snapshot, decisions, current_sources=current_sources, reviewed_refs=[])
    validated, rejected = [], list(result.get("rejected") or [])
    for item in result.get("accepted") or []:
        if item.get("action") != "update" or item.get("kind") != "context":
            continue
        ref = str(item.get("memory_ref") or "").strip()
        fact = facts.get(ref) or {}
        mapping = _frozen_mapping_entry(
            frozen_mapping, _proposal_scope(item), ref)
        if isinstance(mapping, dict) and mapping.get("_mapping_conflict"):
            rejected.append({"memory_ref": ref,
                             "reason": "conflicting_frozen_mapping"})
            continue
        if (isinstance(mapping, dict) and
                (str(mapping.get("owner_id") or
                     (snapshot or {}).get("owner_id") or "").strip() != str(
                         (snapshot or {}).get("owner_id") or "").strip() or
                 str(mapping.get("kind") or "context") != "context" or
                 mapping.get("revision", item.get("revision")) != item.get("revision"))):
            rejected.append({"memory_ref": ref,
                             "reason": "frozen_mapping_identity_mismatch"})
            continue
        if mapping is None or str(mapping.get("context_id") or "").strip() != str(
                fact.get("item_id") or "").strip() or not str(
                mapping.get("decision_key") or "").strip():
            rejected.append({"memory_ref": ref, "reason": "frozen_mapping_required"})
            continue
        validated.append({
            "kind": "context", "action": "update",
            "context_id": str(mapping["context_id"]),
            "memory_ref": ref, "revision": item["revision"],
            "decision_key": str(mapping["decision_key"]),
            "response_scope": _proposal_scope(item),
            "fields": dict(item.get("values") or {}),
            "source_email_id": item.get("source_email_id"),
            "source_mailbox_user_id": item.get("source_mailbox_user_id"),
            "source_timestamp": item.get("source_timestamp"),
            "evidence_quote": item.get("evidence_quote"),
            "field_quotes": dict(item.get("field_quotes") or {}),
            "acceptance_time": stamp,
        })
    return {"validated": validated, "rejected": rejected,
            "incomplete": bool(decisions) and bool(rejected),
            "acceptance_time": stamp, "build_id": str(build_id)}
