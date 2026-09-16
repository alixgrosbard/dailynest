"""Durable, owner-scoped admission of current-engine context proposals.

This module is deliberately below the restart coordinator.  It freezes one
complete source proposal group and later applies one canonical decision at a
time.  The caller owns the surrounding transaction; these functions never
commit or roll back work outside their own savepoint.
"""

import copy
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone

from briefing_memory import (
    _context_source,
    _context_source_identity,
    _context_source_version,
    _context_source_clock,
    _context_fields,
    _context_evidence,
    _memory_fingerprint,
    _source_clock,
    _execute,
    _fetchone_dict,
    apply_memory_decisions,
    normalize_new_context_proposals,
)


ADMISSION_SCHEMA = 1
_SOURCE_VERSION_RE = re.compile(r"[0-9a-f]{64}\Z")
_SOURCE_FIELDS = (
    "source_email_id", "source_mailbox_user_id", "source_timestamp",
    "source_version",
)


class RetryableSQLiteConflict(RuntimeError):
    """The caller's deferred SQLite snapshot lost a write-lock race."""


def _strict_text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} is invalid")
    return value


def _strict_clock(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} is invalid")
    normalized = _source_clock(value)
    if not normalized or normalized != value:
        raise ValueError(f"{label} is invalid")
    return normalized


def _strict_revision(value, label="revision"):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} is invalid")
    return value


def _reject_source_body_keys(value):
    """Reject accidental raw-source/provider payloads at any nesting level."""
    if isinstance(value, dict):
        if set(value) & {"body", "raw_source", "source_body", "provider_payload"}:
            raise ValueError("source body is not admissible in an admission manifest")
        for child in value.values():
            _reject_source_body_keys(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            _reject_source_body_keys(child)


def _validate_stored_decision_shape(decision, source, acceptance_time):
    if not isinstance(decision, dict):
        raise ValueError("stored admission decision is invalid")
    allowed = {
        "kind", "action", "context_id", "decision_key", "revision", "fields",
        "source_email_id", "source_mailbox_user_id", "source_timestamp",
        "source_version", "evidence_quote", "field_quotes", "evidence_records",
        "response_ref", "response_scope", "acceptance_time",
    }
    if not set(decision) <= allowed:
        raise ValueError("stored admission decision fields are invalid")
    for field in ("kind", "action", "context_id", "decision_key",
                  "source_email_id", "source_mailbox_user_id", "source_version",
                  "evidence_quote", "response_ref", "response_scope",
                  "acceptance_time"):
        _strict_text(decision.get(field), f"decision {field}")
    if decision["kind"] != "context" or decision["action"] != "create":
        raise ValueError("stored admission decision identity is invalid")
    if _strict_revision(decision.get("revision")) != 0:
        raise ValueError("stored admission decision revision is invalid")
    _strict_clock(decision["source_timestamp"], "decision source_timestamp")
    _strict_clock(decision["acceptance_time"], "decision acceptance_time")
    if decision["acceptance_time"] != acceptance_time:
        raise ValueError("stored admission decision acceptance binding is invalid")
    if (decision["source_email_id"] != source["source_email_id"] or
            decision["source_mailbox_user_id"] != source["source_mailbox_user_id"] or
            decision["source_timestamp"] != source["source_timestamp"] or
            decision["source_version"] != source["source_version"]):
        raise ValueError("stored admission decision source binding is invalid")
    if not _SOURCE_VERSION_RE.fullmatch(decision["source_version"]):
        raise ValueError("stored admission source version is invalid")
    fields, error = _context_fields(decision)
    if error or fields != decision.get("fields"):
        raise ValueError("stored admission decision fields are invalid")
    evidence = decision.get("evidence_records")
    field_quotes = decision.get("field_quotes")
    if not isinstance(evidence, dict) or not isinstance(field_quotes, dict):
        raise ValueError("stored admission evidence is invalid")
    if set(evidence) != set(fields):
        raise ValueError("stored admission evidence fields are invalid")
    expected_quote_fields = set(fields) - {"context_type"}
    if set(field_quotes) != expected_quote_fields:
        raise ValueError("stored admission field quotes are invalid")
    for field, value in fields.items():
        item = evidence.get(field)
        if not isinstance(item, dict) or item.get("value") != value:
            raise ValueError("stored admission evidence is invalid")
        if field == "context_type":
            if set(item) != {"value", "evidence_status"} or item["evidence_status"] != "metadata":
                raise ValueError("stored admission metadata evidence is invalid")
            continue
        required = {"value", "source_mailbox_user_id", "source_email_id",
                    "source_timestamp", "source_version", "evidence_quote",
                    "evidence_status"}
        if set(item) != required or item["evidence_status"] != "verified":
            raise ValueError("stored admission evidence is invalid")
        if item["source_mailbox_user_id"] != source["source_mailbox_user_id"] or \
                item["source_email_id"] != source["source_email_id"] or \
                item["source_timestamp"] != source["source_timestamp"] or \
                item["source_version"] != source["source_version"]:
            raise ValueError("stored admission evidence binding is invalid")
        _strict_text(item["evidence_quote"], "stored evidence quote")
        if field_quotes[field] != item["evidence_quote"]:
            raise ValueError("stored admission field quote is invalid")
    _reject_source_body_keys(decision)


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
    if not isinstance(row, dict):
        row = dict(row)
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
    if (schema != ADMISSION_SCHEMA or
            isinstance(manifest.get("schema_version"), bool) or
            not isinstance(manifest.get("schema_version"), int) or
            manifest.get("schema_version") != schema):
        raise ValueError("stored admission schema is incompatible")
    decisions = manifest.get("decisions")
    if not isinstance(decisions, list) or not decisions:
        raise ValueError("stored admission has no canonical decisions")
    source = manifest.get("source")
    if (not isinstance(source, dict) or set(source) != set(_SOURCE_FIELDS) or
            any(not isinstance(source[field], str) or not source[field].strip()
                for field in _SOURCE_FIELDS)):
        raise ValueError("stored admission source binding is invalid")
    build_id = manifest.get("build_id")
    acceptance_time = manifest.get("acceptance_time")
    _strict_text(build_id, "stored admission build_id")
    _strict_clock(acceptance_time, "stored admission acceptance_time")
    if not _SOURCE_VERSION_RE.fullmatch(source["source_version"]):
        raise ValueError("stored admission source version is invalid")
    _strict_clock(source["source_timestamp"], "stored admission source_timestamp")
    _strict_text(row.get("user_id"), "stored admission owner")
    for field in ("original_build_id", "accepted_at", "manifest_checksum",
                  "manifest_digest"):
        _strict_text(row.get(field), f"stored admission {field}")
    payload = _manifest_payload(source, build_id, acceptance_time, decisions)
    expected = _digest(payload)
    if row.get("manifest_checksum") != expected or row.get("manifest_digest") != expected:
        raise ValueError("stored admission checksum is invalid")
    if (row.get("source_email_id") != source.get("source_email_id") or
            row.get("source_mailbox_user_id") != source.get("source_mailbox_user_id") or
            row.get("source_timestamp") != source.get("source_timestamp") or
            row.get("source_version") != source.get("source_version") or
            row.get("original_build_id") != build_id or
            row.get("accepted_at") != acceptance_time):
        raise ValueError("stored admission identity disagrees with canonical manifest")
    keys = []
    contexts = []
    refs = []
    for decision in decisions:
        if not isinstance(decision, dict):
            raise ValueError("stored admission decision is invalid")
        _validate_stored_decision_shape(decision, source, acceptance_time)
        key = decision["decision_key"]
        context_id = decision["context_id"]
        keys.append(key)
        contexts.append(context_id)
        refs.append((decision["response_scope"], decision["response_ref"]))
    if (len(set(keys)) != len(keys) or len(set(contexts)) != len(contexts) or
            len(set(refs)) != len(refs)):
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


def _validate_complete_receipts(conn, record, source):
    """A complete row is only readable when every canonical receipt is sound."""
    for decision in record["normalized_decisions"]:
        if not _receipt_and_context_match(conn, record["user_id"], record,
                                          decision, source):
            raise ValueError("completed admission is missing a valid receipt")


def _validate_existing_receipts(conn, record, source):
    """Reject any existing corrupt receipt; pending missing receipts are normal."""
    canonical_keys = {decision["decision_key"]
                      for decision in record["normalized_decisions"]}
    existing_keys = {
        row[0] for row in _execute(
            conn, "SELECT decision_key FROM briefing_memory_receipts "
            "WHERE user_id=? AND build_id=?",
            (record["user_id"], record["build_id"]))
    }
    if not existing_keys <= canonical_keys:
        raise ValueError("stored admission receipt has an unknown decision key")
    matches = []
    for decision in record["normalized_decisions"]:
        matches.append(_receipt_and_context_match(
            conn, record["user_id"], record, decision, source))
    if record["state"] == "complete" and not all(matches):
        raise ValueError("completed admission is missing a valid receipt")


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


def _lock_or_begin(conn, savepoint, owner, source_fields, tx_state):
    if not conn.in_transaction:
        _execute(conn, "BEGIN IMMEDIATE")
        tx_state["started"] = True
    else:
        _execute(conn, f"SAVEPOINT {savepoint}")
        tx_state["savepoint"] = True
    # A SAVEPOINT does not upgrade a deferred SQLite transaction.  Even a
    # zero-row write against the admission table does, while touching no
    # customer/user row.  If another writer won after this connection read
    # its snapshot, SQLite's real lock error is surfaced as retryable rather
    # than silently restarting the caller.
    _execute(conn, "UPDATE briefing_memory_source_admissions "
                  "SET source_timestamp=source_timestamp "
                  "WHERE user_id=? AND source_email_id=? AND "
                  "source_mailbox_user_id=? AND source_timestamp=? AND "
                  "source_version=? AND 0", (
                      owner, source_fields["source_email_id"],
                      source_fields["source_mailbox_user_id"],
                      source_fields["source_timestamp"],
                      source_fields["source_version"]))
    return tx_state["started"]


def _release_or_rollback(conn, savepoint, started, *, rollback=False):
    if started:
        if rollback:
            conn.rollback()
        return
    if rollback:
        _execute(conn, f"ROLLBACK TO SAVEPOINT {savepoint}")
    _execute(conn, f"RELEASE SAVEPOINT {savepoint}")


def _abort_operation(conn, savepoint, started, *, savepoint_created=False):
    if started:
        conn.rollback()
    elif savepoint_created and conn.in_transaction:
        _execute(conn, f"ROLLBACK TO SAVEPOINT {savepoint}")
        _execute(conn, f"RELEASE SAVEPOINT {savepoint}")


def get_briefing_context_admission(conn, user_id, source):
    """Read one immutable admission by the exact current source version."""
    owner = str(user_id or "").strip()
    if not owner or not isinstance(source, dict):
        raise ValueError("owner and source are required")
    source_id, mailbox, clock = _source_key(source)
    source_version = _context_source_version(source)
    started_read = False
    try:
        if not conn.in_transaction:
            _execute(conn, "BEGIN")
            started_read = True
        row = _fetchone_dict(_execute(
            conn, "SELECT * FROM briefing_memory_source_admissions "
            "WHERE user_id=? AND source_email_id=? AND source_mailbox_user_id=? "
            "AND source_timestamp=? AND source_version=?",
            (owner, source_id, mailbox, clock, source_version)))
        if row is None:
            result = None
        else:
            record = _canonical_record(row)
            if record["user_id"] != owner:
                raise ValueError("stored admission owner is invalid")
            actual_source = _validate_record_source(record, [source])
            _validate_existing_receipts(conn, record, actual_source)
            result = copy.deepcopy(record)
        if started_read:
            conn.commit()
        return result
    except Exception:
        if started_read:
            conn.rollback()
        raise


def freeze_briefing_context_admission(conn, user_id, snapshot, proposals,
                                      current_sources, *, source_id,
                                      source_mailbox_user_id, frozen_mapping,
                                      build_id, acceptance_time):
    """Freeze exactly one complete source proposal group, without committing."""
    owner = str(user_id or "").strip()
    source_fields, stamp, payload = _validate_candidate(
        owner, snapshot, proposals, current_sources, source_id,
        source_mailbox_user_id, frozen_mapping, build_id, acceptance_time)
    savepoint = "dn_memory_admission_freeze"
    started = False
    tx_state = {"started": False, "savepoint": False}
    try:
        started = _lock_or_begin(conn, savepoint, owner, source_fields, tx_state)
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
            actual_source = _validate_record_source(record, current_sources)
            _validate_existing_receipts(conn, record, actual_source)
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
    except sqlite3.OperationalError as exc:
        _abort_operation(conn, savepoint, tx_state["started"],
                         savepoint_created=tx_state["savepoint"])
        message = str(exc).lower()
        if "locked" in message or "busy" in message:
            raise RetryableSQLiteConflict(
                "SQLite admission write authority lost; retry in a fresh transaction"
            ) from exc
        raise
    except Exception:
        _abort_operation(conn, savepoint, tx_state["started"],
                         savepoint_created=tx_state["savepoint"])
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
    if (receipt.get("user_id") != owner or
            receipt.get("build_id") != build_id or
            receipt.get("decision_key") != decision["decision_key"] or
            not isinstance(receipt.get("input_fingerprint"), str) or
            not isinstance(receipt.get("result_json"), str)):
        raise ValueError("stored admission receipt identity is invalid")
    if receipt.get("input_fingerprint") != expected:
        raise ValueError("stored admission receipt fingerprint is invalid")
    try:
        result = json.loads(receipt.get("result_json") or "")
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise ValueError("stored admission receipt is invalid") from exc
    if (not isinstance(result, dict) or
            str(result.get("context_id") or "") != str(decision["context_id"]) or
            str(result.get("decision_key") or "") != str(decision["decision_key"]) or
            result.get("action") != "create" or
            _strict_revision(result.get("revision"), "stored admission receipt revision") != 0 or
            result.get("acceptance_time") != acceptance_time):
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
    savepoint = "dn_memory_admission_apply"
    started = False
    tx_state = {"started": False, "savepoint": False}
    try:
        started = _lock_or_begin(conn, savepoint, owner, source_fields, tx_state)
        row = _fetchone_dict(_execute(
            conn, "SELECT * FROM briefing_memory_source_admissions "
            "WHERE user_id=? AND source_email_id=? AND source_mailbox_user_id=? "
            "AND source_timestamp=? AND source_version=?",
            (owner, source_id, mailbox, clock, source_version)))
        if row is None:
            _release_or_rollback(conn, savepoint, started)
            return {"applied": [], "reused": [],
                    "rejected": [{"decision_key": key, "reason": "admission_not_found"}],
                    "source_complete": False, "remaining_decision_keys": []}
        record = _canonical_record(row)
        source = _validate_record_source(record, current_sources)
        _validate_existing_receipts(conn, record, source)
        decisions = record["normalized_decisions"]
        selected = next((d for d in decisions if str(d.get("decision_key")) == key), None)
        remaining = ([] if record["state"] == "complete" else
                     [str(d["decision_key"]) for d in decisions])
        if selected is None:
            _release_or_rollback(conn, savepoint, started)
            return _admission_result("rejected", record, remaining=remaining,
                                     reason="decision_key_not_in_admission")
        if record["state"] == "complete":
            _validate_complete_receipts(conn, record, source)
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
    except sqlite3.OperationalError as exc:
        _abort_operation(conn, savepoint, tx_state["started"],
                         savepoint_created=tx_state["savepoint"])
        message = str(exc).lower()
        if "locked" in message or "busy" in message:
            raise RetryableSQLiteConflict(
                "SQLite admission write authority lost; retry in a fresh transaction"
            ) from exc
        raise
    except Exception:
        _abort_operation(conn, savepoint, tx_state["started"],
                         savepoint_created=tx_state["savepoint"])
        raise


__all__ = [
    "RetryableSQLiteConflict",
    "get_briefing_context_admission",
    "freeze_briefing_context_admission",
    "apply_briefing_context_admission",
]
