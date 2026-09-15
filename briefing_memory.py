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


_MEMORY_DECISION_ACTIONS = frozenset({"keep", "update"})
_MEMORY_UNSUPPORTED_ACTIONS = frozenset({"resolve", "merge"})
_MEMORY_SOURCE_ACTIONS = frozenset({"update"})
_MEMORY_VALUE_FIELDS = frozenset({
    "date", "deadline", "start_time", "end_time", "time", "child",
    "title", "description",
})
_MEMORY_KEEP_FIELDS = frozenset({"show_today", "remember_only"})
_MEMORY_TIME_FIELDS = frozenset({"time", "start_time", "end_time"})


def _normalized_quote(value):
    return " ".join(str(value or "").casefold().split())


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
                    decision.get("source_id") or
                    (fact.get("source") or {}).get("source_id") or "").strip()
    mailbox = str(decision.get("source_mailbox_user_id") or
                   decision.get("mailbox_user_id") or "").strip()
    expected_mailbox = str((fact.get("source") or {}).get(
        "source_mailbox_user_id") or "").strip()
    if expected_mailbox and mailbox and expected_mailbox != mailbox:
        return None, "source_mailbox_mismatch"
    if not source_id:
        return None, "source_required"
    matches = []
    for source in current_sources or []:
        if not isinstance(source, dict):
            continue
        current_id = str(source.get("gmail_id") or source.get("id") or "").strip()
        current_mailbox = str(source.get("source_mailbox_user_id") or
                              source.get("mailbox_user_id") or "").strip()
        if current_id != source_id:
            continue
        if mailbox and current_mailbox != mailbox:
            continue
        matches.append(source)
    if len(matches) != 1:
        return None, "ambiguous_source_mailbox" if len(matches) > 1 else "source_not_current"
    return matches[0], None


def _source_quote_is_present(source, quote):
    quote = _normalized_quote(quote)
    if not quote:
        return False
    haystack = _normalized_quote("\n".join(
        str(source.get(key) or "") for key in ("subject", "body")))
    return quote in haystack


def _source_is_newer(fact, source):
    try:
        from briefing_state import _clock_value
        old = _clock_value((fact.get("source") or {}).get("source_timestamp"))
        new = _clock_value(source.get("source_timestamp") or source.get("date") or
                           source.get("received_at"))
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
            "source_email_id": str(source.get("gmail_id") or source.get("id") or ""),
            "source_mailbox_user_id": str(source.get("source_mailbox_user_id") or
                                            source.get("mailbox_user_id") or ""),
            "source_timestamp": str(source.get("source_timestamp") or
                                     source.get("date") or
                                     source.get("received_at") or ""),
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
