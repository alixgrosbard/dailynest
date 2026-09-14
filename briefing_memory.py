"""Lossless, read-only memory input for the existing briefing writer."""

import hashlib
import json
import sqlite3
from typing import Any, Dict


def _columns(conn, table):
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


def _source(row):
    source_id = _pick(row, "source_id", "source_email_id", "gmail_id", "email_id")
    proof = _pick(row, "evidence_quote", "source_quote")
    return {
        "mailbox_user_id": str(_pick(row, "source_mailbox_user_id", "mailbox_user_id", "account_user_id", default="")),
        "source_id": str(source_id or ""),
        "source_timestamp": _pick(row, "source_timestamp"),
        "evidence_status": "verified" if source_id and proof else "legacy_unverified",
        **({"evidence_quote": proof} if proof else {}),
    }


def _parent_decisions(conn, user_id):
    table = "parent_item_decisions"
    columns = _columns(conn, table)
    if not columns or "user_id" not in columns:
        return []
    rows = [dict(row) for row in conn.execute(
        f"SELECT * FROM {table} WHERE user_id=? ORDER BY sequence_id", (user_id,))]
    latest = {}
    for row in rows:
        key = (row.get("item_kind"), str(row.get("item_id") or ""))
        latest[key] = row
    return [row for row in latest.values()
            if not row.get("undone_at")]


def read_memory_snapshot(conn, user_id: str, as_of: str) -> Dict[str, Any]:
    """Read every scoped event/action without title deduplication or caps."""
    required = {"pending_events", "action_items", "briefing_item_state"}
    present = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    missing = required - present
    if missing:
        raise ValueError("missing briefing memory tables: " + ", ".join(sorted(missing)))
    original_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    decisions = _parent_decisions(conn, user_id)
    state_rows = _rows(conn, "briefing_item_state", user_id)
    states = {(str(row.get("item_kind")), str(row.get("item_id"))): row
              for row in state_rows}
    by_item = {}
    for decision in decisions:
        key = (decision.get("item_kind"), str(decision.get("item_id") or ""))
        by_item.setdefault(key, []).append(decision)
    facts = []
    try:
      for table, kind in (("pending_events", "event"), ("action_items", "action")):
        for row in _rows(conn, table, user_id):
            item_id = str(_pick(row, "item_id", "event_id", "id", default=""))
            if not item_id:
                continue
            actual_kind = kind or str(_pick(row, "item_kind", default="context"))
            state = states.get((actual_kind, item_id), {})
            revision = int(_pick(row, "revision", default=_pick(state, "revision", default=1)) or 1)
            ref = "mem_" + hashlib.sha256(
                f"{user_id}\x1f{actual_kind}\x1f{item_id}".encode()).hexdigest()[:24]
            fact = {
                "memory_ref": ref, "kind": actual_kind, "item_id": item_id,
                "revision": revision,
                "title": _pick(row, "title", "task", "summary", default=""),
                "child": _pick(row, "child_name", "child"),
                "date": str(_pick(row, "start_time", "deadline", "date", default=""))[:10] or None,
                "time": (str(_pick(row, "start_time", "deadline", default=""))[11:16]
                         if len(str(_pick(row, "start_time", "deadline", default=""))) >= 16
                         and not row.get("all_day") else None),
                "status": ("canceled" if state.get("canceled") or row.get("canceled") else
                           ("done" if row.get("done") else
                            ("dismissed" if row.get("dismissed_at") else "active"))),
                "fields": {k: row[k] for k in (
                    "description", "urgency", "item_type", "source_subject",
                    "all_day", "end_time", "confirmed", "confirmed_at",
                    "calendar_event_id", "linked_event_id", "source_series_key",
                    "provenance_json") if k in row},
                "source": _source({**state, **row}),
                "parent_decision": by_item.get((actual_kind, item_id)),
                "relationships": [],
            }
            facts.append(fact)
    finally:
      conn.row_factory = original_factory
    facts.sort(key=lambda item: (str(item.get("date") or ""), item["item_id"], item["memory_ref"]))
    eligible = [fact["memory_ref"] for fact in facts]
    manifest = {"eligible_refs": eligible, "supplied_refs": eligible,
                "pending_refs": [], "as_of": as_of}
    manifest["input_digest"] = hashlib.sha256(json.dumps(
        {"facts": facts, "manifest": {k: manifest[k] for k in (
            "eligible_refs", "supplied_refs", "pending_refs")}},
        sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()
    return {"schema_version": 1, "owner_id": str(user_id), "as_of": as_of,
            "facts": facts, "manifest": manifest}


def memory_prompt(snapshot: Dict[str, Any]) -> str:
    return json.dumps(snapshot, sort_keys=True, default=str, separators=(",", ":"))
