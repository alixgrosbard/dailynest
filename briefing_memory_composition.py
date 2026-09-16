"""Frozen, ordered composition of sparse context-memory updates."""

from __future__ import annotations

import copy
import hashlib
import json
import re
import sqlite3
from typing import Any

from briefing_memory import (
    _context_evidence,
    _context_source,
    _context_source_identity,
    _context_source_version,
    _memory_fingerprint,
    _source_clock,
    apply_memory_decisions,
    normalize_context_memory_updates,
    validate_memory_decisions,
)
from briefing_memory_admissions import RetryableSQLiteConflict
from briefing_state import _clock_value


SCHEMA_VERSION = 1
_IDENTITY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+=@-]{0,127}\Z")
_CONTEXT_FIELDS = frozenset({
    "context_type", "title", "name", "description", "instructions",
    "policy", "contact", "audience", "school", "program", "child",
})


class ContextCompositionError(ValueError):
    """The supplied frozen chain cannot be safely built or replayed."""


def _canonical(value: Any) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ContextCompositionError("composition value is not JSON-compatible") from exc


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _identity(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise ContextCompositionError(f"{label} must be a bounded string")
    value = value.strip()
    if not value or len(value) > 128 or not _IDENTITY_RE.fullmatch(value):
        raise ContextCompositionError(f"{label} is invalid")
    return value


def _safe_int(value: Any, label: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise ContextCompositionError(f"{label} is invalid")
    return value


def _fact_for_ref(snapshot: dict, memory_ref: str) -> dict:
    facts = snapshot.get("facts")
    if not isinstance(facts, list):
        raise ContextCompositionError("snapshot facts are invalid")
    matches = [fact for fact in facts if isinstance(fact, dict)
               and fact.get("memory_ref") == memory_ref]
    if len(matches) != 1:
        raise ContextCompositionError("context memory_ref is not unique")
    fact = matches[0]
    if fact.get("kind") != "context":
        raise ContextCompositionError("composition target is not context")
    return fact


def _projection(fact: dict) -> dict:
    fields, evidence = fact.get("fields"), fact.get("evidence_records")
    if not isinstance(fields, dict) or not isinstance(evidence, dict):
        raise ContextCompositionError("context snapshot projection is invalid")
    revision = _safe_int(fact.get("revision"), "target revision")
    context_id = _identity(fact.get("item_id", fact.get("context_id")), "context_id")
    memory_ref = _identity(fact.get("memory_ref"), "memory_ref")
    source = fact.get("source")
    if not isinstance(source, dict):
        raise ContextCompositionError("target source projection is invalid")
    source_id = _identity(source.get("source_id", source.get("source_email_id")), "source_id")
    mailbox = _identity(source.get("source_mailbox_user_id"), "source_mailbox_user_id")
    source_clock = _source_clock(source.get("source_timestamp"))
    source_version = _identity(source.get("source_version"), "source_version")
    if not source_clock:
        raise ContextCompositionError("target source projection is invalid")
    parent_decision = fact.get("parent_decision")
    if not isinstance(parent_decision, list):
        raise ContextCompositionError("target parent authority is invalid")
    status = fact.get("status", fact.get("lifecycle_status", "active"))
    if not isinstance(status, str):
        raise ContextCompositionError("target lifecycle is invalid")
    return {
        "memory_ref": memory_ref, "context_id": context_id,
        "revision": revision, "fields": copy.deepcopy(fields),
        "evidence_records": copy.deepcopy(evidence),
        "source": {"source_email_id": source_id,
                    "source_mailbox_user_id": mailbox,
                    "source_timestamp": source_clock,
                    "source_version": source_version},
        "lifecycle_status": status.strip().casefold(),
        "parent_decision": copy.deepcopy(parent_decision),
    }


def _step_identity(step: dict) -> dict:
    return {key: step[key] for key in (
        "step_index", "decision_key", "memory_ref", "context_id",
        "response_scope", "response_ref", "expected_revision",
        "result_revision")}


def _source_projection(source: dict, *, quote: str,
                       evidence_records: dict, field_quotes: dict) -> dict:
    if not isinstance(source, dict):
        raise ContextCompositionError("source is invalid")
    source_id, mailbox = _context_source_identity(source)
    source_id = _identity(source_id, "source_email_id")
    mailbox = _identity(mailbox, "source_mailbox_user_id")
    stamp = _source_clock(source.get("source_timestamp") or
                          source.get("date") or source.get("received_at"))
    version = _identity(_context_source_version(source), "source_version")
    if not stamp:
        raise ContextCompositionError("source clock is invalid")
    if not isinstance(quote, str) or not quote.strip():
        raise ContextCompositionError("source proof is invalid")
    return {"source_email_id": source_id, "source_mailbox_user_id": mailbox,
            "source_timestamp": stamp, "source_version": version,
            "evidence_quote": quote.strip(),
            "evidence_records": copy.deepcopy(evidence_records),
            "field_quotes": copy.deepcopy(field_quotes)}


def _advance_projection(projection: dict, step: dict) -> dict:
    if projection["revision"] != step["expected_revision"]:
        raise ContextCompositionError("chain revision progression is invalid")
    current = copy.deepcopy(projection)
    current["fields"].update(copy.deepcopy(step["fields"]))
    current["evidence_records"].update(copy.deepcopy(step["evidence_records"]))
    current["source"] = {key: step["source"][key] for key in (
        "source_email_id", "source_mailbox_user_id", "source_timestamp",
        "source_version")}
    current["revision"] = step["result_revision"]
    return current


def _chain_without_digest(chain: dict) -> dict:
    material = copy.deepcopy(chain)
    material.pop("digest", None)
    return material


def _validate_evidence(fields: dict, evidence: Any, source: dict,
                       field_quotes: dict) -> None:
    if not isinstance(evidence, dict) or set(evidence) != set(fields):
        raise ContextCompositionError("frozen context evidence is invalid")
    for field, record in evidence.items():
        if not isinstance(field, str) or field not in _CONTEXT_FIELDS:
            raise ContextCompositionError("frozen context evidence field is invalid")
        if not isinstance(record, dict) or record.get("value") != fields[field]:
            raise ContextCompositionError("frozen context evidence is invalid")
        status = record.get("evidence_status")
        if field == "context_type":
            if status != "metadata" or set(record) != {"value", "evidence_status"}:
                raise ContextCompositionError("frozen context metadata evidence is invalid")
            continue
        if status != "verified":
            raise ContextCompositionError("frozen context evidence status is invalid")
        if set(record) != {"value", "source_mailbox_user_id", "source_email_id",
                           "source_timestamp", "source_version", "evidence_quote",
                           "evidence_status"}:
            raise ContextCompositionError("frozen context evidence is invalid")
        for key in ("source_mailbox_user_id", "source_email_id",
                    "source_timestamp", "source_version", "evidence_quote"):
            value = record.get(key)
            if not isinstance(value, str) or not value.strip():
                raise ContextCompositionError("frozen context evidence proof is invalid")
        _identity(record["source_mailbox_user_id"], "evidence mailbox")
        _identity(record["source_email_id"], "evidence source")
        _identity(record["source_version"], "evidence version")
        if not _source_clock(record["source_timestamp"]):
            raise ContextCompositionError("frozen context evidence clock is invalid")
        if (record["source_mailbox_user_id"] != source["source_mailbox_user_id"] or
                record["source_email_id"] != source["source_email_id"] or
                record["source_timestamp"] != source["source_timestamp"] or
                record["source_version"] != source["source_version"] or
                record["evidence_quote"] != field_quotes.get(field)):
            raise ContextCompositionError("frozen context evidence binding changed")


def _validate_chain_shape(chain: dict) -> dict:
    if not isinstance(chain, dict):
        raise ContextCompositionError("frozen context chain is invalid")
    if (isinstance(chain.get("schema_version"), bool) or
            not isinstance(chain.get("schema_version"), int) or
            chain.get("schema_version") != SCHEMA_VERSION):
        raise ContextCompositionError("frozen context chain schema is invalid")
    owner = _identity(chain.get("owner_id"), "owner_id")
    build = _identity(chain.get("build_id"), "build_id")
    acceptance = _source_clock(chain.get("acceptance_time"))
    if not acceptance:
        raise ContextCompositionError("frozen context acceptance_time is invalid")
    chain_key = _identity(chain.get("chain_key"), "chain_key")
    target = chain.get("target")
    if not isinstance(target, dict) or target.get("kind") != "context":
        raise ContextCompositionError("frozen context target is invalid")
    target_ref = _identity(target.get("memory_ref"), "target memory_ref")
    context_id = _identity(target.get("context_id"), "target context_id")
    original_revision = _safe_int(target.get("revision"), "target revision")
    if target.get("lifecycle_status") != "active":
        raise ContextCompositionError("frozen context target is not active")
    snapshot = target.get("snapshot")
    if not isinstance(snapshot, dict):
        raise ContextCompositionError("frozen context target snapshot is invalid")
    if set(snapshot) != {"memory_ref", "context_id", "revision", "fields",
                         "evidence_records", "source", "lifecycle_status",
                         "parent_decision"}:
        raise ContextCompositionError("frozen context target snapshot is invalid")
    projection = _projection(snapshot)
    if (projection["memory_ref"] != target_ref or
            projection["context_id"] != context_id or
            projection["revision"] != original_revision or
            projection["lifecycle_status"] != "active"):
        raise ContextCompositionError("frozen context target changed")
    steps = chain.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ContextCompositionError("frozen context steps are invalid")
    previous_clock, normalized_steps, seen_keys = projection["source"]["source_timestamp"], [], set()
    for index, raw in enumerate(steps):
        if not isinstance(raw, dict):
            raise ContextCompositionError("frozen context step is invalid")
        step = copy.deepcopy(raw)
        step["step_index"] = _safe_int(step.get("step_index"), "step_index")
        if step["step_index"] != index:
            raise ContextCompositionError("frozen context step ordering is invalid")
        for field in ("decision_key", "memory_ref", "context_id",
                      "response_scope", "response_ref"):
            step[field] = _identity(step.get(field), field)
        if step["memory_ref"] != target_ref or step["context_id"] != context_id:
            raise ContextCompositionError("frozen context step target changed")
        if step["decision_key"] in seen_keys:
            raise ContextCompositionError("duplicate frozen context step identity")
        seen_keys.add(step["decision_key"])
        if step.get("kind") != "context" or step.get("action") != "update":
            raise ContextCompositionError("frozen context step action is invalid")
        step["expected_revision"] = _safe_int(step.get("expected_revision"), "step expected_revision")
        step["result_revision"] = _safe_int(step.get("result_revision"), "step result_revision")
        if (step["expected_revision"] != original_revision + index or
                step["result_revision"] != step["expected_revision"] + 1):
            raise ContextCompositionError("frozen context revision progression is invalid")
        fields = step.get("fields")
        if (not isinstance(fields, dict) or not fields or set(fields) - _CONTEXT_FIELDS or
                any(not isinstance(value, str) or not value.strip() for value in fields.values())):
            raise ContextCompositionError("frozen context step fields are invalid")
        source = step.get("source")
        if not isinstance(source, dict):
            raise ContextCompositionError("frozen context step source is invalid")
        if set(source) != {"source_email_id", "source_mailbox_user_id",
                           "source_timestamp", "source_version", "evidence_quote",
                           "evidence_records", "field_quotes"}:
            raise ContextCompositionError("frozen context step source is invalid")
        if (source.get("evidence_records") != step.get("evidence_records") or
                source.get("field_quotes") != step.get("field_quotes")):
            raise ContextCompositionError("frozen context source proof changed")
        source_clock = _source_clock(source.get("source_timestamp"))
        if not source_clock:
            raise ContextCompositionError("frozen context step source clock is invalid")
        if previous_clock is not None and _clock_value(source_clock) <= _clock_value(previous_clock):
            raise ContextCompositionError("frozen context step clocks are not increasing")
        previous_clock = source_clock
        for key in ("source_email_id", "source_mailbox_user_id", "source_version"):
            _identity(source.get(key), f"step {key}")
        if not isinstance(source.get("evidence_quote"), str) or not source["evidence_quote"].strip():
            raise ContextCompositionError("frozen context step proof is invalid")
        field_quotes = step.get("field_quotes")
        expected_quote_fields = set(fields) - {"context_type"}
        if (not isinstance(field_quotes, dict) or set(field_quotes) != expected_quote_fields or
                any(not isinstance(value, str) or not value.strip() for value in field_quotes.values())):
            raise ContextCompositionError("frozen context field proof is invalid")
        _validate_evidence(fields, step.get("evidence_records"), source, field_quotes)
        decision = step.get("decision")
        required = {"kind", "action", "memory_ref", "context_id", "item_id", "revision",
                    "decision_key", "fields", "evidence_records", "source_email_id",
                    "source_mailbox_user_id", "source_timestamp", "evidence_quote",
                    "field_quotes", "reason"}
        if (not isinstance(decision, dict) or set(decision) != required or
                decision.get("kind") != "context" or decision.get("action") != "update"):
            raise ContextCompositionError("frozen context application input is invalid")
        _safe_int(decision.get("revision"), "decision revision")
        if (decision["memory_ref"] != target_ref or decision["context_id"] != context_id or
                decision["item_id"] != context_id or decision["decision_key"] != step["decision_key"] or
                decision["revision"] != step["expected_revision"] or decision["fields"] != fields or
                decision["evidence_records"] != step["evidence_records"] or
                decision["source_email_id"] != source["source_email_id"] or
                decision["source_mailbox_user_id"] != source["source_mailbox_user_id"] or
                decision["source_timestamp"] != source_clock or
                decision["evidence_quote"] != source["evidence_quote"] or
                decision["field_quotes"] != field_quotes):
            raise ContextCompositionError("frozen context application input changed")
        normalized_steps.append(step)
        projection = _advance_projection(projection, step)
    expected_revisions = chain.get("expected_revisions")
    if (not isinstance(expected_revisions, list) or
            any(isinstance(value, bool) or not isinstance(value, int)
                for value in expected_revisions) or expected_revisions !=
            [original_revision + index for index in range(len(steps) + 1)]):
        raise ContextCompositionError("frozen context expected revisions are invalid")
    digest = chain.get("digest")
    if not isinstance(digest, str) or digest != _digest(_chain_without_digest(chain)):
        raise ContextCompositionError("frozen context chain digest is invalid")
    return {"schema_version": SCHEMA_VERSION, "owner_id": owner, "build_id": build,
            "acceptance_time": acceptance, "chain_key": chain_key,
            "target": copy.deepcopy(target), "steps": normalized_steps,
            "expected_revisions": expected_revisions, "digest": digest}


def _rejected(index: int, reason: str, **extra) -> dict:
    return {"step_index": index, "reason": reason, **extra}


def compose_context_update_chain(snapshot: dict, updates, current_sources: list, *,
                                 owner_id: str, build_id: str, acceptance_time: str,
                                 target_memory_ref: str | None = None) -> dict:
    """Validate all siblings and freeze one complete ordered context chain."""
    owner, build = _identity(owner_id, "owner_id"), _identity(build_id, "build_id")
    acceptance = _source_clock(acceptance_time)
    if not acceptance:
        raise ContextCompositionError("acceptance_time is invalid")
    if not isinstance(snapshot, dict) or snapshot.get("owner_id") != owner:
        raise ContextCompositionError("snapshot owner is invalid")
    if (not isinstance(current_sources, list) or
            any(not isinstance(source, dict) for source in current_sources)):
        raise ContextCompositionError("current_sources must be a list of dictionaries")
    if not isinstance(updates, (list, tuple)) or not updates:
        return {"chain": None, "complete": False, "accepted": [],
                "rejected": [_rejected(0, "updates_required")], "remaining": []}
    explicit_ref = (_identity(target_memory_ref, "target_memory_ref")
                    if target_memory_ref is not None else None)
    accepted, rejected, refs, response_keys = [], [], set(), set()
    target_fact = None
    for raw_index, raw in enumerate(updates):
        if not isinstance(raw, dict):
            rejected.append(_rejected(raw_index, "malformed_update"))
            continue
        ref = raw.get("memory_ref")
        if not isinstance(ref, str) or not ref.strip():
            rejected.append(_rejected(raw_index, "memory_ref_required"))
            continue
        ref = ref.strip()
        refs.add(ref)
        if explicit_ref is not None and ref != explicit_ref:
            rejected.append(_rejected(raw_index, "single_target_required", memory_ref=ref))
            continue
        try:
            scope = _identity(raw.get("response_scope", "unscoped"), "response_scope")
            optional_ref = raw.get("response_ref", raw.get("proposal_ref"))
            response_ref = (_identity(optional_ref, "response_ref")
                            if optional_ref is not None
                            else f"input-{raw_index}")
        except ContextCompositionError as exc:
            rejected.append(_rejected(raw_index, str(exc), memory_ref=ref))
            continue
        response_key = (scope, response_ref)
        if response_key in response_keys:
            rejected.append(_rejected(raw_index, "duplicate_response_ref", memory_ref=ref,
                                      response_scope=scope, response_ref=response_ref))
            continue
        response_keys.add(response_key)
        try:
            fact = _fact_for_ref(snapshot, ref)
            if target_fact is None:
                target_fact = fact
            elif fact.get("memory_ref") != target_fact.get("memory_ref"):
                raise ContextCompositionError("single_target_required")
            validation = validate_memory_decisions(snapshot, [raw], current_sources, reviewed_refs=[])
            if validation.get("rejected") or len(validation.get("accepted") or []) != 1:
                reason = (validation.get("rejected") or [{"reason": "invalid_update"}])[0]
                rejected.append(dict(reason, step_index=raw_index))
                continue
            item = validation["accepted"][0]
            if item.get("kind") != "context" or item.get("action") != "update":
                raise ContextCompositionError("unsupported_update_shape")
            mapping = {scope: {ref: {"context_id": fact.get("item_id"),
                                     "decision_key": "composition-placeholder",
                                     "owner_id": owner, "kind": "context",
                                     "revision": fact.get("revision")}}}
            normalized = normalize_context_memory_updates(
                snapshot, [dict(raw, response_scope=scope)], mapping,
                build_id=build, acceptance_time=acceptance,
                current_sources=current_sources)
            if normalized.get("rejected") or len(normalized.get("validated") or []) != 1:
                reason = (normalized.get("rejected") or [{"reason": "normalization_failed"}])[0]
                rejected.append(dict(reason, step_index=raw_index))
                continue
            item = normalized["validated"][0]
            source_tuple, source_error = _context_source(item, current_sources)
            if source_error or source_tuple is None:
                raise ContextCompositionError(source_error or "source_binding_required")
            fields = copy.deepcopy(item["fields"])
            evidence = _context_evidence(fields, item, source_tuple)
            if evidence is None:
                raise ContextCompositionError("invalid_evidence_records")
            field_quotes = {key: record["evidence_quote"] for key, record in evidence.items()
                            if record.get("evidence_status") == "verified"}
            accepted.append({"raw_index": raw_index, "memory_ref": ref,
                             "context_id": _identity(fact.get("item_id"), "context_id"),
                             "response_scope": scope, "response_ref": response_ref,
                             "fields": fields, "evidence_records": evidence,
                             "source": _source_projection(source_tuple[0], quote=source_tuple[2],
                                                           evidence_records=evidence,
                                                           field_quotes=field_quotes),
                             "reason": str(raw.get("reason") or "").strip(),
                             "revision": _safe_int(fact.get("revision"), "target revision")})
        except (ContextCompositionError, KeyError) as exc:
            rejected.append(_rejected(raw_index, str(exc) or "invalid_update", memory_ref=ref))
    if len(refs) > 1:
        rejected.extend({"memory_ref": ref, "reason": "single_target_required"}
                        for ref in sorted(refs))
    if rejected or not accepted or target_fact is None:
        return {"chain": None, "complete": False, "accepted": accepted,
                "rejected": rejected or [_rejected(0, "no_valid_updates")],
                "remaining": [{"raw_index": item["raw_index"]} for item in accepted]}
    original = _projection(target_fact)
    ordered = sorted(accepted, key=lambda item: _clock_value(item["source"]["source_timestamp"]))
    steps, projection = [], copy.deepcopy(original)
    for index, item in enumerate(ordered):
        decision_key = "context-step-" + _digest({
            "owner_id": owner, "build_id": build, "memory_ref": item["memory_ref"],
            "response_scope": item["response_scope"], "response_ref": item["response_ref"],
            "step_index": index})[:48]
        expected = projection["revision"]
        decision = {"kind": "context", "action": "update", "memory_ref": item["memory_ref"],
                    "context_id": item["context_id"], "item_id": item["context_id"],
                    "revision": expected, "decision_key": decision_key,
                    "fields": item["fields"], "evidence_records": item["evidence_records"],
                    "source_email_id": item["source"]["source_email_id"],
                    "source_mailbox_user_id": item["source"]["source_mailbox_user_id"],
                    "source_timestamp": item["source"]["source_timestamp"],
                    "evidence_quote": item["source"]["evidence_quote"],
                    "field_quotes": item["source"]["field_quotes"], "reason": item["reason"]}
        step = {"step_index": index, "decision_key": decision_key, "memory_ref": item["memory_ref"],
                "context_id": item["context_id"], "kind": "context", "action": "update",
                "response_scope": item["response_scope"], "response_ref": item["response_ref"],
                "expected_revision": expected, "result_revision": expected + 1,
                "fields": item["fields"], "evidence_records": item["evidence_records"],
                "source": item["source"], "field_quotes": item["source"]["field_quotes"],
                "decision": decision}
        steps.append(step)
        projection = _advance_projection(projection, step)
    chain = {"schema_version": SCHEMA_VERSION, "owner_id": owner, "build_id": build,
             "acceptance_time": acceptance,
             "chain_key": "context-chain-" + _digest({"owner_id": owner, "build_id": build,
                                                        "memory_ref": original["memory_ref"],
                                                        "steps": steps})[:48],
             "target": {"kind": "context", "memory_ref": original["memory_ref"],
                        "context_id": original["context_id"], "revision": original["revision"],
                        "lifecycle_status": original["lifecycle_status"], "snapshot": original},
             "steps": steps,
             "expected_revisions": [original["revision"] + i for i in range(len(steps) + 1)]}
    chain["digest"] = _digest(chain)
    try:
        chain = _validate_chain_shape(chain)
    except ContextCompositionError as exc:
        return {"chain": None, "complete": False, "accepted": accepted,
                "rejected": [{"reason": str(exc)}],
                "remaining": [{"raw_index": item["raw_index"]} for item in accepted]}
    return {"chain": chain, "complete": True,
            "accepted": [_step_identity(step) for step in chain["steps"]],
            "rejected": [], "remaining": []}


def validate_frozen_context_update_chain(chain: dict) -> dict:
    return _validate_chain_shape(chain)


def _actual_projection(conn, owner: str, context_id: str) -> dict:
    original_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            "SELECT * FROM briefing_context_facts WHERE user_id=? AND context_id=?",
            (owner, context_id)).fetchone()
        if row is None:
            raise ContextCompositionError("context target is missing")
        value = lambda name, default=None: row[name] if name in row.keys() else default
        try:
            fields = json.loads(value("accepted_fields_json") or "{}")
            evidence = json.loads(value("evidence_records_json") or "{}")
        except (TypeError, ValueError) as exc:
            raise ContextCompositionError("stored context projection is invalid") from exc
        if not isinstance(fields, dict) or not isinstance(evidence, dict):
            raise ContextCompositionError("stored context projection is invalid")
        parents = conn.execute(
            "SELECT decision_id, decision_action, prior_lifecycle_status, applied_lifecycle_status, "
            "prior_revision, applied_revision, applied_at FROM briefing_context_parent_decisions "
            "WHERE user_id=? AND context_id=? AND undone_at IS NULL ORDER BY sequence_id",
            (owner, context_id)).fetchall()
        return {"memory_ref": "", "context_id": context_id, "revision": value("revision"),
                "fields": fields, "evidence_records": evidence,
                "source": {"source_email_id": value("source_email_id"),
                            "source_mailbox_user_id": value("source_mailbox_user_id"),
                            "source_timestamp": _source_clock(value("source_timestamp")),
                            "source_version": value("source_version")},
                "lifecycle_status": str(value("lifecycle_status") or "").casefold(),
                "parent_decision": [dict(parent) for parent in parents]}
    finally:
        conn.row_factory = original_factory


def _projection_matches(actual: dict, expected: dict) -> bool:
    return all(actual.get(key) == expected.get(key) for key in (
        "context_id", "revision", "fields", "evidence_records", "source",
        "lifecycle_status", "parent_decision"))


def _receipt_for_step(conn, owner: str, build: str, chain: dict, step: dict):
    row = conn.execute("SELECT input_fingerprint, result_json FROM briefing_memory_receipts "
                       "WHERE user_id=? AND build_id=? AND decision_key=?",
                       (owner, build, step["decision_key"])).fetchone()
    if row is None:
        return None
    source = ({"gmail_id": step["source"]["source_email_id"],
               "source_mailbox_user_id": step["source"]["source_mailbox_user_id"]},
              step["source"]["source_timestamp"], step["source"]["evidence_quote"],
              step["source"]["source_version"])
    expected = _memory_fingerprint(step["decision"], source, chain["acceptance_time"])
    try:
        payload = json.loads(row[1])
    except (TypeError, ValueError) as exc:
        raise ContextCompositionError("stored context step receipt is invalid") from exc
    if (row[0] != expected or not isinstance(payload, dict) or
            payload.get("decision_key") != step["decision_key"] or
            payload.get("context_id") != step["context_id"] or
            payload.get("action") != "update" or
            isinstance(payload.get("revision"), bool) or
            not isinstance(payload.get("revision"), int) or
            payload.get("revision") != step["result_revision"] or
            payload.get("acceptance_time") != chain["acceptance_time"]):
        raise ContextCompositionError("stored context step receipt is invalid")
    return payload


def apply_context_update_chain(conn: sqlite3.Connection, chain: dict,
                               current_sources: list, *, step_index: int = 0,
                               owner_id: str | None = None, build_id: str | None = None) -> dict:
    """Apply exactly one chain step in the caller-owned transaction."""
    if not isinstance(conn, sqlite3.Connection) or not conn.in_transaction:
        raise ContextCompositionError("caller-owned SQLite transaction required")
    normalized = _validate_chain_shape(chain)
    owner, build = normalized["owner_id"], normalized["build_id"]
    if owner_id is not None and _identity(owner_id, "owner_id") != owner:
        raise ContextCompositionError("chain owner does not match caller")
    if build_id is not None and _identity(build_id, "build_id") != build:
        raise ContextCompositionError("chain build does not match caller")
    step_index = _safe_int(step_index, "step_index")
    if step_index >= len(normalized["steps"]):
        raise ContextCompositionError("step_index is out of range")
    if (not isinstance(current_sources, list) or
            any(not isinstance(source, dict) for source in current_sources)):
        raise ContextCompositionError("current_sources must be a list of dictionaries")
    step = copy.deepcopy(normalized["steps"][step_index])
    savepoint = f"dn_context_chain_{step_index}"
    conn.execute(f"SAVEPOINT {savepoint}")
    try:
        try:
            authority = conn.execute(
                "UPDATE briefing_context_facts SET updated_at=updated_at "
                "WHERE user_id=? AND context_id=? AND 0",
                (owner, normalized["target"]["context_id"]))
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc).casefold() or "busy" in str(exc).casefold():
                raise RetryableSQLiteConflict("context write authority is busy") from exc
            raise
        if authority.rowcount != 0:
            raise ContextCompositionError("context write authority probe mutated state")
        if not conn.execute(
                "SELECT 1 FROM briefing_context_facts WHERE user_id=? AND context_id=?",
                (owner, normalized["target"]["context_id"])).fetchone():
            rejected = _rejected(step_index, "context_target_missing", **_step_identity(step))
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            return {"chain_key": normalized["chain_key"], "digest": normalized["digest"],
                    "applied": [], "reused": [], "rejected": [rejected],
                    "remaining": [_step_identity(item) for item in normalized["steps"][step_index:]],
                    "complete": False}
        for prior in normalized["steps"][:step_index]:
            if _receipt_for_step(conn, owner, build, normalized, prior) is None:
                rejected = _rejected(step_index, "missing_prefix_receipt",
                                     missing_step_index=prior["step_index"], **_step_identity(step))
                conn.execute(f"RELEASE SAVEPOINT {savepoint}")
                return {"chain_key": normalized["chain_key"], "digest": normalized["digest"],
                        "applied": [], "reused": [], "rejected": [rejected],
                        "remaining": [_step_identity(item) for item in normalized["steps"][step_index:]],
                        "complete": False}
        prior_receipt = _receipt_for_step(conn, owner, build, normalized, step)
        if prior_receipt is not None:
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            remaining = [_step_identity(item) for item in normalized["steps"][step_index + 1:]]
            return {"chain_key": normalized["chain_key"], "digest": normalized["digest"],
                    "applied": [], "reused": [prior_receipt], "rejected": [],
                    "remaining": remaining, "complete": not remaining}
        source_tuple, source_error = _context_source(step["decision"], current_sources)
        if source_error or source_tuple is None:
            rejected = _rejected(step_index, source_error or "source_binding_required", **_step_identity(step))
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            return {"chain_key": normalized["chain_key"], "digest": normalized["digest"],
                    "applied": [], "reused": [], "rejected": [rejected],
                    "remaining": [_step_identity(item) for item in normalized["steps"][step_index:]],
                    "complete": False}
        if _context_source_version(source_tuple[0]) != step["source"]["source_version"]:
            rejected = _rejected(step_index, "source_version_mismatch", **_step_identity(step))
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            return {"chain_key": normalized["chain_key"], "digest": normalized["digest"],
                    "applied": [], "reused": [], "rejected": [rejected],
                    "remaining": [_step_identity(item) for item in normalized["steps"][step_index:]],
                    "complete": False}
        projection = copy.deepcopy(normalized["target"]["snapshot"])
        for prior in normalized["steps"][:step_index]:
            projection = _advance_projection(projection, prior)
        actual = _actual_projection(conn, owner, normalized["target"]["context_id"])
        if not _projection_matches(actual, projection):
            rejected = _rejected(step_index, "context_state_changed", **_step_identity(step))
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            return {"chain_key": normalized["chain_key"], "digest": normalized["digest"],
                    "applied": [], "reused": [], "rejected": [rejected],
                    "remaining": [_step_identity(item) for item in normalized["steps"][step_index:]],
                    "complete": False}
        synthetic_fact = {"memory_ref": normalized["target"]["memory_ref"], "kind": "context",
                          "item_id": normalized["target"]["context_id"], "revision": projection["revision"],
                          "status": projection["lifecycle_status"], "fields": projection["fields"],
                          "evidence_records": projection["evidence_records"],
                          "source": {"source_id": projection["source"]["source_email_id"],
                                     "source_mailbox_user_id": projection["source"]["source_mailbox_user_id"],
                                     "source_timestamp": projection["source"]["source_timestamp"],
                                     "source_version": projection["source"]["source_version"]},
                          "parent_decision": projection["parent_decision"]}
        result = apply_memory_decisions(
            conn, owner, {"owner_id": owner, "facts": [synthetic_fact],
                          "manifest": {"supplied_refs": [normalized["target"]["memory_ref"]]}},
            [step["decision"]], copy.deepcopy(current_sources), build,
            acceptance_time=normalized["acceptance_time"])
        if result.get("rejected") or len(result.get("applied") or []) != 1:
            rejected = _rejected(step_index, "context_step_rejected", **_step_identity(step))
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            return {"chain_key": normalized["chain_key"], "digest": normalized["digest"],
                    "applied": [], "reused": [], "rejected": [rejected],
                    "remaining": [_step_identity(item) for item in normalized["steps"][step_index:]],
                    "complete": False}
        record = dict(result["applied"][0])
        _safe_int(record.get("revision"), "context step result revision")
        if (record.get("decision_key") != step["decision_key"] or
                record.get("revision") != step["result_revision"]):
            raise ContextCompositionError("context step receipt result is invalid")
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        remaining = [_step_identity(item) for item in normalized["steps"][step_index + 1:]]
        return {"chain_key": normalized["chain_key"], "digest": normalized["digest"],
                "applied": [record], "reused": [], "rejected": [],
                "remaining": remaining, "complete": not remaining}
    except sqlite3.OperationalError as exc:
        try:
            conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        except Exception:
            pass
        if "locked" in str(exc).casefold() or "busy" in str(exc).casefold():
            raise RetryableSQLiteConflict(
                "SQLite context composition write authority is busy") from exc
        raise
    except Exception:
        try:
            conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        except Exception:
            pass
        raise


build_context_update_chain = compose_context_update_chain
apply_frozen_context_update_chain = apply_context_update_chain

__all__ = ["ContextCompositionError", "RetryableSQLiteConflict",
           "compose_context_update_chain", "build_context_update_chain",
           "validate_frozen_context_update_chain", "apply_context_update_chain",
           "apply_frozen_context_update_chain"]
