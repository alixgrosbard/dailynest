"""Durable, owner-scoped admission of current-engine context proposals.

This module is deliberately below the restart coordinator.  It freezes one
complete source proposal group and later applies one canonical decision at a
time.  The caller owns the surrounding transaction; these functions never
commit or roll back work outside their own savepoint.
"""

import copy
import hashlib
import json
import sqlite3
from datetime import datetime, timezone

from briefing_memory import (
    _context_source,
    _context_source_identity,
    _context_source_version,
    _context_source_clock,
    _context_evidence,
    _memory_fingerprint,
    _source_clock,
    _execute,
    _fetchone_dict,
    apply_memory_decisions,
    normalize_new_context_proposals,
)


ADMISSION_SCHEMA = 1
_SOURCE_FIELDS = (
    "source_email_id", "source_mailbox_user_id", "source_timestamp",
    "source_version",
)


def _is_sqlite(conn):
    return isinstance(conn, sqlite3.Connection)


def _now_clock():
    return datetime.now(timezone.utc).isoformat(sep=" ", timespec="seconds")


def _source_key(source, *, source_id=None, source_mailbox_user_id=None):
    if isinstance(source, dict):
        source_id, source_mailbox_user_id = _context_source_identity(source)
        clock = _context_source_clock(source)
    else:
        source_id = str(source_id or "").strip()
        source_mailbox_user_id = str(source_mailbox_user_id or "").strip()
        clock = ""
    if not source_id or not source_mailbox_user_id or not clock:
        raise ValueError("usable source identity and clock are required")
    return source_id, source_mailbox_user_id, clock


def _find_current_source(current_sources, source_id, mailbox, clock=None):
    matches = []
    for source in current_sources or ():
        if not isinstance(source, dict):
            continue
        candidate_id, candidate_mailbox = _context_source_identity(source)
        candidate_clock = _context_source_clock(source)
        if candidate_id == source_id and candidate_mailbox == mailbox:
            if clock is None or candidate_clock == clock:
                matches.append((source, candidate_clock))
    if len(matches) != 1:
        raise ValueError("ambiguous or non-current source identity")
    return matches[0]


def _source_binding_decision(source_id, mailbox, clock, quote):
    return {
        "source_email_id": source_id,
        "source_mailbox_user_id": mailbox,
        "source_timestamp": clock,
        "evidence_quote": quote,
    }


def _manifest_payload(source_fields, build_id, acceptance_time, decisions):
    return {
        "schema_version": ADMISSION_SCHEMA,
        "source": dict(source_fields),
        "build_id": build_id,
        "acceptance_time": acceptance_time,
        "decisions": decisions,
    }


def _digest(payload):
    return hashlib.sha256(json.dumps(
        payload, sort_keys=True, default=str, separators=(",", ":")
    ).encode()).hexdigest()


def _compact_decision(decision):
    """Keep only normalized application fields and field-level proof."""
    allowed = (
        "kind", "action", "context_id", "decision_key", "revision", "fields",
        "source_email_id", "source_mailbox_user_id", "source_timestamp",
        "source_version", "evidence_quote", "field_quotes", "evidence_records",
        "response_ref", "response_scope", "acceptance_time",
    )
    result = {key: copy.deepcopy(decision[key]) for key in allowed
              if key in decision}
    # The source body is never part of a normalized decision.  Guard against
    # accidental future expansion of the normalizer before writing a manifest.
    if any(key in result for key in ("body", "raw_source", "source_body")):
        raise ValueError("source body is not admissible in an admission manifest")
    return result


def _canonical_record(row):
    try:
        manifest = json.loads(row["manifest_json"])
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("stored admission manifest is invalid") from exc
    if not isinstance(manifest, dict):
        raise ValueError("stored admission manifest is not an object")
    if set(manifest) != {"schema_version", "source", "build_id",
                         "acceptance_time", "decisions"}:
        raise ValueError("stored admission manifest shape is invalid")
    raw_schema = row.get("manifest_schema")
    if isinstance(raw_schema, bool) or not isinstance(raw_schema, int):
        raise ValueError("stored admission schema is invalid")
    schema = int(raw_schema)
    if schema != ADMISSION_SCHEMA or manifest.get("schema_version") != schema:
        raise ValueError("stored admission schema is incompatible")
    decisions = manifest.get("decisions")
    if not isinstance(decisions, list) or not decisions:
        raise ValueError("stored admission has no canonical decisions")
    source = manifest.get("source")
    if (not isinstance(source, dict) or set(source) != set(_SOURCE_FIELDS) or
            any(not isinstance(source[field], str) or not source[field].strip()
                for field in _SOURCE_FIELDS)):
        raise ValueError("stored admission source binding is invalid")
    payload = _manifest_payload(
        source, str(manifest.get("build_id") or ""),
        str(manifest.get("acceptance_time") or ""), decisions)
    expected = _digest(payload)
    if row.get("manifest_checksum") != expected or row.get("manifest_digest") != expected:
        raise ValueError("stored admission checksum is invalid")
    if (str(row.get("source_email_id") or "") != str(source.get("source_email_id") or "") or
            str(row.get("source_mailbox_user_id") or "") != str(source.get("source_mailbox_user_id") or "") or
            str(row.get("source_timestamp") or "") != str(source.get("source_timestamp") or "") or
            str(row.get("source_version") or "") != str(source.get("source_version") or "") or
            str(row.get("original_build_id") or "") != str(manifest.get("build_id") or "") or
            str(row.get("accepted_at") or "") != str(manifest.get("acceptance_time") or "")):
        raise ValueError("stored admission identity disagrees with canonical manifest")
    keys = []
    contexts = []
    for decision in decisions:
        if not isinstance(decision, dict):
            raise ValueError("stored admission decision is invalid")
        key = str(decision.get("decision_key") or "").strip()
        context_id = str(decision.get("context_id") or "").strip()
        if not key or not context_id or decision.get("kind") != "context" or decision.get("action") != "create":
            raise ValueError("stored admission decision identity is invalid")
        if (decision.get("revision") != 0 or
                decision.get("source_email_id") != source["source_email_id"] or
                decision.get("source_mailbox_user_id") != source["source_mailbox_user_id"] or
                decision.get("source_timestamp") != source["source_timestamp"] or
                decision.get("source_version") != source["source_version"] or
                decision.get("acceptance_time") != manifest["acceptance_time"] or
                not str(decision.get("response_ref") or "").strip() or
                not isinstance(decision.get("fields"), dict) or
                not decision.get("fields") or
                not isinstance(decision.get("evidence_records"), dict)):
            raise ValueError("stored admission decision binding is invalid")
        keys.append(key)
        contexts.append(context_id)
    if len(set(keys)) != len(keys) or len(set(contexts)) != len(contexts):
        raise ValueError("stored admission has conflicting decision identities")
    state = str(row.get("state") or "")
    if state not in {"pending", "complete"}:
        raise ValueError("stored admission state is invalid")
    if state == "complete" and not row.get("completed_at"):
        raise ValueError("completed admission has no completion timestamp")
    return {
        "user_id": str(row.get("user_id") or ""),
        "source_email_id": source["source_email_id"],
        "source_mailbox_user_id": source["source_mailbox_user_id"],
        "source_timestamp": source["source_timestamp"],
        "source_version": source["source_version"],
        "source": copy.deepcopy(source),
        "build_id": str(manifest["build_id"]),
        "acceptance_time": str(manifest["acceptance_time"]),
        "normalized_decisions": copy.deepcopy(decisions),
        "manifest_checksum": expected,
        "manifest_digest": expected,
        "manifest_schema": schema,
        "state": state,
        "completed_at": row.get("completed_at"),
    }


def _validate_record_source(record, current_sources):
    source, actual_clock = _find_current_source(
        current_sources, record["source_email_id"],
        record["source_mailbox_user_id"], None)
    if (actual_clock != record["source_timestamp"] or
            _context_source_version(source) != record["source_version"]):
        raise ValueError("stored admission source version or clock is invalid")
    for decision in record["normalized_decisions"]:
        checked, error = _context_source(decision, [source])
        if error or checked[3] != record["source_version"]:
            raise ValueError("stored admission source proof is invalid")
        expected = _context_evidence(decision["fields"], decision, checked)
        if expected != decision.get("evidence_records"):
            raise ValueError("stored admission evidence is invalid")
    return source


def _validate_candidate(user_id, snapshot, proposals, current_sources,
                        source_id, mailbox, frozen_mapping, build_id,
                        acceptance_time):
    owner = str(user_id or "").strip()
    if not owner or not isinstance(snapshot, dict) or str(snapshot.get("owner_id") or "") != owner:
        raise ValueError("foreign snapshot")
    if not isinstance(build_id, str) or not build_id.strip():
        raise ValueError("build_id is required")
    stamp = _source_clock(acceptance_time)
    if not stamp:
        raise ValueError("valid acceptance_time is required")
    source_id = str(source_id or "").strip()
    mailbox = str(mailbox or "").strip()
    if not source_id or not mailbox:
        raise ValueError("usable source identity and clock are required")
    clock = ""
    source, current_clock = _find_current_source(current_sources, source_id, mailbox, None)
    source_version = _context_source_version(source)
    proposal_list = proposals if isinstance(proposals, (list, tuple)) else [proposals]
    if not proposal_list:
        raise ValueError("cannot freeze an empty source admission")
    normalized = normalize_new_context_proposals(
        snapshot, proposal_list, frozen_mapping, build_id=build_id,
        acceptance_time=stamp, current_sources=current_sources)
    rejected = normalized.get("rejected") or []
    accepted = normalized.get("validated") or normalized.get("accepted") or []
    if rejected or len(accepted) != len(proposal_list) or normalized.get("incomplete"):
        raise ValueError("source admission requires a complete proposal group")
    compact = []
    for item in accepted:
        item_id = str(item.get("source_email_id") or "").strip()
        item_mailbox = str(item.get("source_mailbox_user_id") or "").strip()
        item_clock = _source_clock(item.get("source_timestamp"))
        if (item_id != source_id or item_mailbox != mailbox or
                item_clock != current_clock or
                str(item.get("source_version") or source_version) not in {"", source_version}):
            raise ValueError("mixed source identities in admission group")
        item["source_version"] = source_version
        item["acceptance_time"] = stamp
        compact.append(_compact_decision(item))
    if not compact:
        raise ValueError("cannot freeze an empty source admission")
    source_fields = {
        "source_email_id": source_id,
        "source_mailbox_user_id": mailbox,
        "source_timestamp": current_clock,
        "source_version": source_version,
    }
    payload = _manifest_payload(source_fields, str(build_id), stamp, compact)
    return source_fields, stamp, payload


def _lock_admission_key(conn, user_id, source_fields):
    key = "\x1f".join(str(source_fields[field]) for field in _SOURCE_FIELDS)
    if not _is_sqlite(conn):
        _execute(conn, "SELECT pg_advisory_xact_lock(hashtext(?))",
                 (f"briefing-memory-admission\x1f{user_id}\x1f{key}",))


def _lock_or_begin(conn, savepoint):
    if _is_sqlite(conn) and not conn.in_transaction:
        _execute(conn, "BEGIN IMMEDIATE")
        return True
    _execute(conn, f"SAVEPOINT {savepoint}")
    return False


def _release_or_rollback(conn, savepoint, started, *, rollback=False):
    if started:
        if rollback:
            conn.rollback()
        return
    if rollback:
        _execute(conn, f"ROLLBACK TO SAVEPOINT {savepoint}")
    _execute(conn, f"RELEASE SAVEPOINT {savepoint}")


def get_briefing_context_admission(conn, user_id, source):
    """Read one immutable admission by the exact current source version."""
    owner = str(user_id or "").strip()
    if not owner or not isinstance(source, dict):
        raise ValueError("owner and source are required")
    source_id, mailbox, clock = _source_key(source)
    source_version = _context_source_version(source)
    row = _fetchone_dict(_execute(
        conn, "SELECT * FROM briefing_memory_source_admissions "
        "WHERE user_id=? AND source_email_id=? AND source_mailbox_user_id=? "
        "AND source_timestamp=? AND source_version=?",
        (owner, source_id, mailbox, clock, source_version)))
    if row is None:
        return None
    record = _canonical_record(row)
    if record["user_id"] != owner:
        raise ValueError("stored admission owner is invalid")
    _validate_record_source(record, [source])
    return copy.deepcopy(record)


def freeze_briefing_context_admission(conn, user_id, snapshot, proposals,
                                      current_sources, *, source_id,
                                      source_mailbox_user_id, frozen_mapping,
                                      build_id, acceptance_time):
    """Freeze exactly one complete source proposal group, without committing."""
    owner = str(user_id or "").strip()
    source_fields, stamp, payload = _validate_candidate(
        owner, snapshot, proposals, current_sources, source_id,
        source_mailbox_user_id, frozen_mapping, build_id, acceptance_time)
    _lock_admission_key(conn, owner, source_fields)
    savepoint = "dn_memory_admission_freeze"
    started = _lock_or_begin(conn, savepoint)
    try:
        owner_row = _execute(conn, "SELECT 1 FROM users WHERE id=?", (owner,)).fetchone()
        if owner_row is None:
            raise ValueError("wrong owner")
        row = _fetchone_dict(_execute(
            conn, "SELECT * FROM briefing_memory_source_admissions "
            "WHERE user_id=? AND source_email_id=? AND source_mailbox_user_id=? "
            "AND source_timestamp=? AND source_version=?",
            (owner, source_fields["source_email_id"],
             source_fields["source_mailbox_user_id"], source_fields["source_timestamp"],
             source_fields["source_version"])))
        if row is not None:
            record = _canonical_record(row)
            if record["user_id"] != owner:
                raise ValueError("stored admission owner is invalid")
            _validate_record_source(record, current_sources)
            _release_or_rollback(conn, savepoint, started)
            return {"outcome": "reused", "record": copy.deepcopy(record)}
        checksum = _digest(payload)
        source = payload["source"]
        _execute(conn, """INSERT INTO briefing_memory_source_admissions
            (user_id,source_email_id,source_mailbox_user_id,source_timestamp,
             source_version,original_build_id,manifest_json,manifest_checksum,
             manifest_digest,manifest_schema,accepted_at,state,completed_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NULL)""", (
                owner, source["source_email_id"], source["source_mailbox_user_id"],
                source["source_timestamp"], source["source_version"],
                payload["build_id"], json.dumps(payload, sort_keys=True,
                                                 separators=(",", ":")), checksum,
                checksum, ADMISSION_SCHEMA, stamp, "pending"))
        row = _fetchone_dict(_execute(
            conn, "SELECT * FROM briefing_memory_source_admissions "
            "WHERE user_id=? AND source_email_id=? AND source_mailbox_user_id=? "
            "AND source_timestamp=? AND source_version=?",
            (owner, source["source_email_id"], source["source_mailbox_user_id"],
             source["source_timestamp"], source["source_version"])))
        record = _canonical_record(row)
        _release_or_rollback(conn, savepoint, started)
        return {"outcome": "created", "record": copy.deepcopy(record)}
    except Exception:
        _release_or_rollback(conn, savepoint, started, rollback=True)
        raise


def import_briefing_context_admission(conn, user_id, record, current_sources):
    """Import an already canonical primary record for dark mirroring.

    This trusted seam never normalizes a losing candidate or allocates IDs.
    It validates the primary record's full manifest and inserts it verbatim;
    an existing row must have the same immutable manifest.
    """
    owner = str(user_id or "").strip()
    if not owner or not isinstance(record, dict):
        raise ValueError("canonical admission record is required")
    decisions = record.get("normalized_decisions")
    source_fields = {field: record.get(field) for field in _SOURCE_FIELDS}
    build_id = str(record.get("build_id") or "")
    acceptance_time = _source_clock(record.get("acceptance_time"))
    if (record.get("user_id") not in (None, owner) or
            not all(isinstance(value, str) and value.strip()
                    for value in source_fields.values()) or
            not build_id or not acceptance_time or
            record.get("state") not in {"pending", "complete"}):
        raise ValueError("canonical admission record is invalid")
    payload = _manifest_payload(source_fields, build_id, acceptance_time,
                                copy.deepcopy(decisions))
    checksum = _digest(payload)
    if record.get("manifest_checksum") != checksum or record.get("manifest_digest") != checksum:
        raise ValueError("canonical admission checksum is invalid")
    synthetic_row = {
        "user_id": owner, **source_fields, "original_build_id": build_id,
        "manifest_json": json.dumps(payload, sort_keys=True, separators=(",", ":")),
        "manifest_checksum": checksum, "manifest_digest": checksum,
        "manifest_schema": ADMISSION_SCHEMA, "accepted_at": acceptance_time,
        "state": record.get("state"), "completed_at": record.get("completed_at"),
    }
    canonical = _canonical_record(synthetic_row)
    _validate_record_source(canonical, current_sources)
    _lock_admission_key(conn, owner, source_fields)
    savepoint = "dn_memory_admission_import"
    started = _lock_or_begin(conn, savepoint)
    try:
        owner_row = _execute(conn, "SELECT 1 FROM users WHERE id=?", (owner,)).fetchone()
        if owner_row is None:
            raise ValueError("wrong owner")
        row = _fetchone_dict(_execute(
            conn, "SELECT * FROM briefing_memory_source_admissions "
            "WHERE user_id=? AND source_email_id=? AND source_mailbox_user_id=? "
            "AND source_timestamp=? AND source_version=?",
            (owner, source_fields["source_email_id"],
             source_fields["source_mailbox_user_id"], source_fields["source_timestamp"],
             source_fields["source_version"])))
        if row is not None:
            existing = _canonical_record(row)
            if (existing["manifest_checksum"] != canonical["manifest_checksum"] or
                    existing["normalized_decisions"] != canonical["normalized_decisions"] or
                    existing["build_id"] != canonical["build_id"] or
                    existing["acceptance_time"] != canonical["acceptance_time"]):
                raise ValueError("secondary admission canonical manifest diverges")
            _release_or_rollback(conn, savepoint, started)
            return copy.deepcopy(existing)
        _execute(conn, """INSERT INTO briefing_memory_source_admissions
            (user_id,source_email_id,source_mailbox_user_id,source_timestamp,
             source_version,original_build_id,manifest_json,manifest_checksum,
             manifest_digest,manifest_schema,accepted_at,state,completed_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                owner, source_fields["source_email_id"], source_fields["source_mailbox_user_id"],
                source_fields["source_timestamp"], source_fields["source_version"],
                build_id, synthetic_row["manifest_json"], checksum, checksum,
                ADMISSION_SCHEMA, acceptance_time, record["state"], record.get("completed_at")))
        _release_or_rollback(conn, savepoint, started)
        return copy.deepcopy(canonical)
    except Exception:
        _release_or_rollback(conn, savepoint, started, rollback=True)
        raise


def _receipt_and_context_match(conn, owner, admission, decision, source):
    build_id = admission["build_id"]
    acceptance_time = admission["acceptance_time"]
    source_tuple, error = _context_source(decision, [source])
    if error:
        raise ValueError("canonical admission source proof is invalid")
    expected = _memory_fingerprint(decision, source_tuple, acceptance_time)
    receipt = _fetchone_dict(_execute(
        conn, "SELECT * FROM briefing_memory_receipts "
        "WHERE user_id=? AND build_id=? AND decision_key=?",
        (owner, build_id, decision["decision_key"])))
    if receipt is None:
        return False
    if receipt.get("input_fingerprint") != expected:
        raise ValueError("stored admission receipt fingerprint is invalid")
    try:
        result = json.loads(receipt.get("result_json") or "")
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("stored admission receipt is invalid") from exc
    if (not isinstance(result, dict) or
            str(result.get("context_id") or "") != str(decision["context_id"]) or
            str(result.get("decision_key") or "") != str(decision["decision_key"]) or
            result.get("action") != "create"):
        raise ValueError("stored admission receipt identity is invalid")
    context = _fetchone_dict(_execute(
        conn, "SELECT * FROM briefing_context_facts WHERE user_id=? AND context_id=?",
        (owner, decision["context_id"])))
    if context is None:
        raise ValueError("stored admission receipt has no context")
    # Context fields/source/revision are mutable after the original create.
    # The receipt fingerprint and exact owner/context identity above prove the
    # historical admission without resurrecting or overwriting a newer update.
    return True


def _admission_result(bucket, record, *, remaining, reason=None, decision=None,
                      outcome=None):
    item = {"source_email_id": record["source_email_id"],
            "source_mailbox_user_id": record["source_mailbox_user_id"],
            "source_timestamp": record["source_timestamp"],
            "source_version": record["source_version"],
            "source_complete": record["state"] == "complete",
            "remaining_decision_keys": list(remaining)}
    if isinstance(decision, dict):
        item.update({"context_id": decision.get("context_id"),
                     "decision_key": decision.get("decision_key"),
                     "action": decision.get("action")})
    if isinstance(outcome, dict):
        item.update(copy.deepcopy(outcome))
        item.update({"source_complete": record["state"] == "complete",
                     "remaining_decision_keys": list(remaining)})
    if reason:
        item["reason"] = reason
    return {"applied": [item] if bucket == "applied" else [],
            "reused": [item] if bucket == "reused" else [],
            "rejected": [item] if bucket == "rejected" else [],
            "source_complete": record["state"] == "complete",
            "remaining_decision_keys": list(remaining)}


def apply_briefing_context_admission(conn, user_id, source, current_sources, *,
                                     decision_key):
    """Apply one canonical create and report source-completion accounting."""
    owner = str(user_id or "").strip()
    key = str(decision_key or "").strip()
    if not owner or not key or not isinstance(source, dict):
        return {"applied": [], "reused": [],
                "rejected": [{"reason": "invalid_admission_identity"}],
                "source_complete": False, "remaining_decision_keys": []}
    source_id, mailbox, clock = _source_key(source)
    source_version = _context_source_version(source)
    source_fields = {"source_email_id": source_id,
                     "source_mailbox_user_id": mailbox,
                     "source_timestamp": clock,
                     "source_version": source_version}
    actual_source, actual_clock = _find_current_source(
        current_sources, source_id, mailbox, None)
    if actual_clock != clock or _context_source_version(actual_source) != source_version:
        raise ValueError("current source version or clock mismatch")
    source = actual_source
    _lock_admission_key(conn, owner, source_fields)
    savepoint = "dn_memory_admission_apply"
    started = _lock_or_begin(conn, savepoint)
    try:
        row = _fetchone_dict(_execute(
            conn, "SELECT * FROM briefing_memory_source_admissions "
            "WHERE user_id=? AND source_email_id=? AND source_mailbox_user_id=? "
            "AND source_timestamp=? AND source_version=?" +
            (" FOR UPDATE" if not _is_sqlite(conn) else ""),
            (owner, source_id, mailbox, clock, source_version)))
        if row is None:
            _release_or_rollback(conn, savepoint, started)
            return {"applied": [], "reused": [],
                    "rejected": [{"decision_key": key, "reason": "admission_not_found"}],
                    "source_complete": False, "remaining_decision_keys": []}
        record = _canonical_record(row)
        source = _validate_record_source(record, current_sources)
        decisions = record["normalized_decisions"]
        selected = next((d for d in decisions if str(d.get("decision_key")) == key), None)
        remaining = [str(d["decision_key"]) for d in decisions]
        if selected is None:
            _release_or_rollback(conn, savepoint, started)
            return _admission_result("rejected", record, remaining=remaining,
                                     reason="decision_key_not_in_admission")
        if record["state"] == "complete":
            missing = [str(d["decision_key"]) for d in decisions
                       if not _receipt_and_context_match(conn, owner, record, d, source)]
            if missing:
                raise ValueError("completed admission is missing a valid receipt")
        outcome = apply_memory_decisions(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [copy.deepcopy(selected)], [source], record["build_id"],
            acceptance_time=record["acceptance_time"])
        if outcome.get("rejected"):
            _release_or_rollback(conn, savepoint, started)
            reason = outcome["rejected"][0].get("reason", "decision_rejected")
            return _admission_result("rejected", record, remaining=remaining,
                                     reason=reason, decision=selected)
        result_bucket = "reused" if outcome.get("reused") else "applied"
        still_remaining = []
        for decision in decisions:
            if not _receipt_and_context_match(conn, owner, record, decision, source):
                still_remaining.append(str(decision["decision_key"]))
        if not still_remaining and record["state"] != "complete":
            completed_at = _now_clock()
            _execute(conn, "UPDATE briefing_memory_source_admissions "
                       "SET state='complete', completed_at=? WHERE user_id=? "
                       "AND source_email_id=? AND source_mailbox_user_id=? "
                       "AND source_timestamp=? AND source_version=?",
                      (completed_at, owner, source_id, mailbox, clock, source_version))
            row = _fetchone_dict(_execute(
                conn, "SELECT * FROM briefing_memory_source_admissions "
                "WHERE user_id=? AND source_email_id=? AND source_mailbox_user_id=? "
                "AND source_timestamp=? AND source_version=?",
                (owner, source_id, mailbox, clock, source_version)))
            record = _canonical_record(row)
        else:
            record = copy.deepcopy(record)
        _release_or_rollback(conn, savepoint, started)
        return _admission_result(result_bucket, record, remaining=still_remaining,
                                 decision=selected,
                                 outcome=(outcome.get("reused") or outcome.get("applied") or [None])[0])
    except Exception:
        _release_or_rollback(conn, savepoint, started, rollback=True)
        raise


__all__ = [
    "get_briefing_context_admission",
    "freeze_briefing_context_admission",
    "apply_briefing_context_admission",
]
