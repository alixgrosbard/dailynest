"""Private, restart-safe composition for the current briefing memory stage.

This module deliberately has no delivery or source-admission side effects. It
owns only the two frozen checkpoint stages and delegates validation and state
mutation to the existing memory adapter.
"""

import copy
import hashlib
import json
import re
import secrets
import uuid
from datetime import date
from pathlib import Path

from briefing_checkpoints import (
    Checkpoints,
    FrozenCheckpointError,
    LeaseLostError,
    canonical_json,
    input_digest,
)
from briefing_memory import (
    _context_source,
    _context_source_clock,
    _context_source_identity,
    _context_source_version,
    _proposal_scope,
    apply_memory_decisions,
    normalize_context_memory_updates,
    normalize_new_context_proposals,
    validate_memory_decisions,
    validate_new_context_proposals,
)
from briefing_memory_admissions import (
    _canonical_record,
    apply_briefing_context_admission,
    freeze_briefing_context_admission,
    get_briefing_context_admission,
)
from briefing_memory_composition import (
    ContextCompositionError,
    apply_context_update_chain,
    compose_context_update_chain,
    validate_frozen_context_update_chain,
)
from briefing_memory_composition import _projection as _composition_projection
from briefing_memory_display import bind_memory_context_display
from briefing_state import _source_clock
from database import Database


INPUT_STAGE = "memory-stage-input-v1"
RESPONSE_STAGE = "memory-stage-response-v1"
SUMMARY_STAGE = "memory-stage-summary-v1"
SCHEMA_VERSION = 1
ADMISSION_APPLICATION_VERSION = 2


_SAFE_MEMORY_ERROR_FIELDS = frozenset({
    "memory_ref", "item_id", "context_id", "decision_key", "reason",
    "response_scope", "response_ref", "source_status", "step_index",
    "missing_step_index", "fields",
})
_SAFE_MEMORY_FIELD_NAMES = frozenset({
    "context_type", "title", "name", "description", "instructions",
    "policy", "contact", "audience", "school", "program", "child",
})
_SAFE_MEMORY_MARKER_FIELDS = frozenset({
    "reason", "source_status", "proposal_index", "response_ref",
    "response_scope", "source_email_id", "source_mailbox_user_id",
    "source_timestamp", "source_version", "fields",
})


def _safe_memory_identity(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if (not value or len(value) > 128 or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._:/+=@-]{0,127}", value)):
        return None
    return value


def _sanitize_memory_error(value):
    """Keep accounting compact and never echo arbitrary provider objects."""
    if not isinstance(value, dict):
        return {"reason": "malformed_memory_error", "source_status": "unknown"}
    result = {}
    for key in _SAFE_MEMORY_ERROR_FIELDS:
        if key not in value:
            continue
        if key in {"memory_ref", "item_id", "context_id", "decision_key",
                   "response_scope", "response_ref"}:
            safe = _safe_memory_identity(value[key])
            if safe is not None:
                result[key] = safe
        elif key in {"step_index", "missing_step_index"}:
            if isinstance(value[key], int) and not isinstance(value[key], bool):
                result[key] = value[key]
        elif key == "fields":
            fields = value[key]
            if isinstance(fields, (list, tuple)):
                safe_fields = sorted({field for field in fields
                                      if isinstance(field, str) and
                                      field in _SAFE_MEMORY_FIELD_NAMES})
                if safe_fields:
                    result[key] = safe_fields
        elif key == "source_status":
            if isinstance(value[key], str) and value[key] in {"known", "unknown"}:
                result[key] = value[key]
        elif key == "reason":
            reason = _safe_memory_identity(value[key])
            if reason is not None and len(reason) <= 96:
                result[key] = reason
    result.setdefault("reason", "memory_decision_rejected")
    return result


def _sanitize_memory_marker(value):
    """Preserve the established compact source-admission marker contract."""
    if not isinstance(value, dict):
        return {"reason": "malformed_memory_proposal_error",
                "source_status": "unknown"}
    result = {}
    for key in _SAFE_MEMORY_MARKER_FIELDS:
        if key not in value:
            continue
        if key in {"response_ref", "response_scope", "source_email_id",
                   "source_mailbox_user_id"}:
            safe = _safe_memory_identity(value[key])
            if safe is not None:
                result[key] = safe
        elif key in {"source_timestamp", "source_version"}:
            safe = value[key]
            if isinstance(safe, str) and safe.strip() and len(safe) <= 128 and not any(
                    ord(char) < 32 for char in safe):
                result[key] = safe.strip()
        elif key == "proposal_index":
            if value[key] is None or (isinstance(value[key], int) and
                                      not isinstance(value[key], bool) and value[key] >= 0):
                result[key] = value[key]
        elif key == "source_status":
            result[key] = (value[key] if isinstance(value[key], str) and
                           value[key] in {"known", "unknown"} else "unknown")
        elif key == "fields" and isinstance(value[key], (list, tuple)):
            fields = sorted({field for field in value[key]
                             if isinstance(field, str) and field in _SAFE_MEMORY_FIELD_NAMES})
            result[key] = fields
        elif key == "reason":
            safe = _safe_memory_identity(value[key])
            if safe is not None and len(safe) <= 96:
                result[key] = safe
    result.setdefault("reason", "memory_proposal_rejected")
    result.setdefault("source_status", "unknown")
    result.setdefault("proposal_index", None)
    result.setdefault("response_ref", "")
    result.setdefault("response_scope", "unscoped")
    return result


def _required_json_dict(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a dictionary")
    try:
        canonical_json(value)
    except (TypeError, ValueError, OverflowError, RecursionError,
            UnicodeError) as exc:
        raise ValueError(f"{label} must be JSON-compatible") from exc
    return copy.deepcopy(value)


def _validate_call(user_id, as_of, current_sources, writer_inputs, write_fn,
                   acceptance_time):
    owner = str(user_id or "").strip()
    if not owner:
        raise ValueError("user_id is required")
    if not isinstance(as_of, str) or not as_of.strip():
        raise ValueError("as_of must be an ISO local day")
    try:
        parsed_day = date.fromisoformat(as_of.strip())
    except ValueError as exc:
        raise ValueError("as_of must be an ISO local day") from exc
    if parsed_day.isoformat() != as_of.strip():
        raise ValueError("as_of must be an ISO local day")
    if not isinstance(current_sources, list) or any(
            not isinstance(item, dict) for item in current_sources):
        raise ValueError("current_sources must be a list of dictionaries")
    sources = copy.deepcopy(current_sources)
    try:
        canonical_json(sources)
    except (TypeError, ValueError, OverflowError, RecursionError,
            UnicodeError) as exc:
        raise ValueError("current_sources must be JSON-compatible") from exc
    settings = _required_json_dict(writer_inputs, "writer_inputs")
    if not callable(write_fn):
        raise ValueError("write_fn must be callable")
    normalized_time = _source_clock(acceptance_time)
    if not normalized_time:
        raise ValueError("acceptance_time must be a valid timestamp")
    return owner, as_of.strip(), sources, settings, normalized_time


def _store_for_context(context):
    store = getattr(context, "store", None)
    if not isinstance(store, Checkpoints) or not hasattr(store, "db_path"):
        raise ValueError("checkpoint_context must use a SQLite checkpoint store")
    try:
        db_path = Path(store.db_path).resolve()
    except (TypeError, ValueError, OSError) as exc:
        raise ValueError("checkpoint store path is invalid") from exc
    if not getattr(store, "enabled", False):
        raise ValueError("checkpoint store is disabled")
    return store, db_path


def _db_path(db):
    if not isinstance(db, Database):
        raise ValueError("database must be a SQLite database")
    path = getattr(db, "db_path", None)
    if path is None:
        raise ValueError("database must be a SQLite database")
    try:
        return path.resolve()
    except AttributeError as exc:
        raise ValueError("database must be a SQLite database") from exc


def _lease_owner_check(conn, store, build_id, lease_token, user_id):
    """Check lease and server-owned build/user identity under the lock."""
    now = store._clock()
    row = conn.execute(
        "SELECT lease_token, lease_expires_at, status FROM briefing_builds "
        "WHERE build_id = ?", (build_id,)).fetchone()
    if not store._owns_live_lease(row, lease_token, now):
        raise LeaseLostError("briefing build lease expired or was superseded")
    build = conn.execute(
        "SELECT owner_id, slot_key, status FROM briefing_builds "
        "WHERE build_id = ?", (build_id,)).fetchone()
    user = conn.execute(
        "SELECT id, household_id FROM users WHERE id = ?", (user_id,)).fetchone()
    if build is None:
        raise ValueError("briefing build is missing")
    if user is None:
        raise ValueError("user is missing")
    build_owner = str(build[0] or "").strip()
    user_owner = str(user[0] or "").strip()
    household_owner = str(user[1] or "").strip()
    expected_owner = household_owner or user_owner
    if build_owner != expected_owner:
        raise ValueError("briefing build owner does not match user household")
    return build, user


def _preflight(db, context, user_id):
    store, checkpoint_path = _store_for_context(context)
    if _db_path(db) != checkpoint_path:
        raise ValueError("database and checkpoint store must use the same SQLite file")
    conn = store._connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        result = _lease_owner_check(conn, store, context.build_id,
                                    context.lease_token, user_id)
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _saved_stages_for_user(context, stage_keys, user_id, expected_inputs=None):
    store, _ = _store_for_context(context)
    conn = store._connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _lease_owner_check(conn, store, context.build_id,
                           context.lease_token, user_id)
        rows = conn.execute(
            "SELECT stage_key, input_digest, schema_version, payload, checksum "
            "FROM briefing_checkpoints WHERE build_id = ? AND stage_key IN (" +
            ",".join("?" for _ in stage_keys) + ")",
            (context.build_id, *stage_keys)).fetchall()
        grouped = {stage: [] for stage in stage_keys}
        for row in rows:
            grouped.setdefault(row[0], []).append(row[1:])
        if any(len(values) > 1 for values in grouped.values()):
            raise FrozenCheckpointError("duplicate frozen checkpoint identity")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    output = {}
    expected_inputs = expected_inputs or {}
    for stage_key, stage_rows in grouped.items():
        if not stage_rows:
            continue
        digest, version, payload_text, checksum = stage_rows[0]
        if version != SCHEMA_VERSION:
            raise FrozenCheckpointError("frozen checkpoint schema changed")
        if not isinstance(checksum, str) or not secrets.compare_digest(
                hashlib.sha256(str(payload_text).encode("utf-8")).hexdigest(), checksum):
            raise FrozenCheckpointError("frozen checkpoint checksum is invalid")
        try:
            payload = json.loads(payload_text)
        except (TypeError, ValueError, UnicodeError) as exc:
            raise FrozenCheckpointError("frozen checkpoint payload is invalid") from exc
        expected = expected_inputs.get(stage_key)
        if expected is not None and str(digest) != input_digest(expected):
            raise FrozenCheckpointError("frozen checkpoint input changed")
        output[stage_key] = {"input_digest": str(digest),
                             "schema_version": version,
                             "payload": copy.deepcopy(payload)}
    return output


def _saved_stage_for_user(context, stage_key, user_id, expected_inputs=None):
    expected = {stage_key: expected_inputs} if expected_inputs is not None else None
    return _saved_stages_for_user(context, [stage_key], user_id, expected).get(stage_key)


def _source_config_fingerprint(user_id, as_of, sources, writer_inputs):
    return input_digest({
        "user_id": user_id,
        "as_of": as_of,
        "current_sources": sources,
        "writer_inputs": writer_inputs,
    })


def _snapshot_manifest_digest(snapshot, user_id=None, as_of=None):
    if not isinstance(snapshot, dict):
        raise FrozenCheckpointError("frozen memory snapshot is invalid")
    if (not isinstance(snapshot.get("schema_version"), int) or
            isinstance(snapshot.get("schema_version"), bool) or
            snapshot.get("schema_version") != 1):
        raise FrozenCheckpointError("frozen memory snapshot schema is invalid")
    if str(snapshot.get("owner_id") or "").strip() == "" or (
            user_id is not None and snapshot.get("owner_id") != user_id):
        raise FrozenCheckpointError("frozen memory snapshot owner is invalid")
    if as_of is not None and snapshot.get("as_of") != as_of:
        raise FrozenCheckpointError("frozen memory snapshot day is invalid")
    facts = snapshot.get("facts")
    if not isinstance(facts, list) or any(not isinstance(item, dict) for item in facts):
        raise FrozenCheckpointError("frozen memory snapshot facts are invalid")
    manifest = snapshot.get("manifest")
    digest = manifest.get("input_digest") if isinstance(manifest, dict) else None
    supplied = manifest.get("supplied_refs") if isinstance(manifest, dict) else None
    refs = [str(item.get("memory_ref") or "").strip() for item in facts]
    eligible = manifest.get("eligible_refs") if isinstance(manifest, dict) else None
    pending = manifest.get("pending_refs") if isinstance(manifest, dict) else None
    if (not isinstance(manifest, dict) or not isinstance(supplied, list) or
            not isinstance(eligible, list) or not isinstance(pending, list) or
            any(not isinstance(ref, str) for ref in supplied + eligible) or
            pending != [] or
            any(not ref for ref in refs) or len(set(refs)) != len(refs) or
            supplied != refs or eligible != supplied or
            manifest.get("as_of") != snapshot.get("as_of")):
        raise FrozenCheckpointError("frozen memory snapshot manifest is invalid")
    base_manifest = dict(manifest)
    base_manifest.pop("input_digest", None)
    expected = hashlib.sha256(json.dumps(
        {"facts": facts, "manifest": base_manifest}, sort_keys=True,
        default=str, separators=(",", ":")).encode()).hexdigest()
    if not isinstance(digest, str) or not digest.strip() or digest != expected:
        raise FrozenCheckpointError("frozen memory snapshot manifest is invalid")
    return digest.strip()


def _freeze_input(db, context, user_id, as_of, sources, writer_inputs,
                  source_fingerprint):
    candidate_inputs = {
        "user_id": user_id, "as_of": as_of,
        "source_config_fingerprint": source_fingerprint,
    }
    saved_stages = _saved_stages_for_user(
        context, [INPUT_STAGE, RESPONSE_STAGE], user_id,
        {INPUT_STAGE: candidate_inputs})
    saved = saved_stages.get(INPUT_STAGE)
    if saved is not None:
        payload = saved["payload"]
        if not isinstance(payload, dict):
            raise FrozenCheckpointError("frozen memory input is invalid")
        if (payload.get("user_id") != user_id or payload.get("as_of") != as_of or
                payload.get("source_config_fingerprint") != source_fingerprint or
                not isinstance(payload.get("snapshot"), dict)):
            raise FrozenCheckpointError("frozen memory input changed")
        snapshot = copy.deepcopy(payload["snapshot"])
        if (snapshot.get("owner_id") != user_id or
                snapshot.get("as_of") != as_of):
            raise FrozenCheckpointError("frozen memory snapshot identity changed")
        _snapshot_manifest_digest(snapshot, user_id, as_of)
        values = context.freeze_many([(
            INPUT_STAGE, candidate_inputs,
            {"user_id": user_id, "as_of": as_of,
             "source_config_fingerprint": source_fingerprint,
             "snapshot": snapshot}, SCHEMA_VERSION)])
        return copy.deepcopy(values[0])

    # A response without its input is a partial frozen bundle. Never rebuild
    # the snapshot and accidentally reuse that orphaned response.
    orphan = saved_stages.get(RESPONSE_STAGE)
    if orphan is not None:
        raise FrozenCheckpointError("partial frozen memory bundle")

    snapshot = db.get_briefing_memory_snapshot(user_id, as_of)
    if not isinstance(snapshot, dict) or snapshot.get("owner_id") != user_id:
        raise FrozenCheckpointError("memory snapshot owner does not match user")
    if snapshot.get("as_of") != as_of:
        raise FrozenCheckpointError("memory snapshot day does not match request")
    _snapshot_manifest_digest(snapshot, user_id, as_of)
    values = context.freeze_many([(
        INPUT_STAGE, candidate_inputs,
        {"user_id": user_id, "as_of": as_of,
         "source_config_fingerprint": source_fingerprint,
         "snapshot": copy.deepcopy(snapshot)}, SCHEMA_VERSION)])
    return copy.deepcopy(values[0])


def _decision_parts(parsed):
    errors = []
    envelope = parsed.get("_memory_decisions")
    if envelope is None:
        envelope = {}
    if isinstance(envelope, dict):
        if "mutations" in envelope:
            mutations = envelope["mutations"]
        elif "decisions" in envelope:
            mutations = envelope["decisions"]
        else:
            mutations = []
        reviewed = envelope.get("reviewed_refs", [])
    elif isinstance(envelope, (list, tuple)):
        mutations, reviewed = envelope, []
    else:
        mutations, reviewed = [], []
        errors.append({"reason": "malformed_memory_decisions"})
    if not isinstance(mutations, (list, tuple)):
        errors.append({"reason": "malformed_memory_mutations"})
        mutations = []
    if not isinstance(reviewed, (list, tuple)):
        errors.append({"reason": "malformed_reviewed_refs"})
        reviewed = []
    for item in list(mutations):
        if not isinstance(item, dict):
            errors.append({"reason": "malformed_memory_decision"})
    for item in list(reviewed):
        if not isinstance(item, str):
            errors.append({"reason": "malformed_reviewed_ref"})
    proposals = parsed.get("_memory_new_context_proposals")
    if proposals is None:
        proposals = []
    if isinstance(proposals, dict):
        proposals = [proposals]
    elif not isinstance(proposals, (list, tuple)):
        errors.append({"reason": "malformed_new_context_proposals"})
        proposals = []
    markers = parsed.get("_memory_proposal_errors")
    if markers is not None:
        if not isinstance(markers, list):
            errors.append({"reason": "malformed_memory_proposal_errors",
                           "source_status": "unknown"})
        else:
            errors.extend(copy.deepcopy(marker) if isinstance(marker, dict)
                          else {"reason": "malformed_memory_proposal_error",
                                "source_status": "unknown"}
                          for marker in markers)
    return list(mutations), list(reviewed), list(proposals), errors


def _validate_saved_application(application):
    if not isinstance(application, dict):
        raise FrozenCheckpointError("frozen memory response application is invalid")
    evidence_partial = application.get("evidence_partial", [])
    has_partial = "evidence_partial" in application
    has_complete = "evidence_complete" in application
    if has_partial != has_complete:
        raise FrozenCheckpointError("frozen memory evidence accounting is incomplete")
    if (not isinstance(evidence_partial, list) or
            any(not isinstance(item, dict) for item in evidence_partial) or
            (has_complete and
             not isinstance(application["evidence_complete"], bool))):
        raise FrozenCheckpointError("frozen memory evidence accounting is invalid")
    if (has_complete and
            application["evidence_complete"] != (not evidence_partial)):
        raise FrozenCheckpointError("frozen memory evidence accounting is contradictory")
    if (not isinstance(application.get("decisions"), list) or
            not isinstance(application.get("rejected"), list) or
            not isinstance(application.get("unaccounted"), list) or
            not isinstance(application.get("reviewed_refs"), list) or
            not isinstance(application.get("incomplete"), bool) or
            any(not isinstance(item, dict) for item in application["decisions"]) or
            any(not isinstance(item, dict) for item in application["rejected"])):
        raise FrozenCheckpointError("frozen memory response application is invalid")
    chains = application.get("composition_chains")
    if "composition_chains" in application and (not isinstance(chains, list) or
                               any(not isinstance(chain, dict) for chain in chains)):
        raise FrozenCheckpointError("frozen memory composition chains are invalid")


def _composition_groups(snapshot, mutations):
    """Group original raw updates before ordinary validation can discard siblings."""
    facts = {str(fact.get("memory_ref") or ""): fact for fact in
             snapshot.get("facts") or [] if isinstance(fact, dict)}
    context_refs = {ref for ref, fact in facts.items()
                    if fact.get("kind") == "context" and ref}
    groups = {}
    for raw_index, raw in enumerate(mutations):
        if not isinstance(raw, dict):
            continue
        ref = raw.get("memory_ref")
        if not isinstance(ref, str) or not ref.strip() or ref.strip() not in context_refs:
            continue
        # A known context target with a malformed kind/action is still part of
        # the target's raw group. It must not let a valid sibling certify alone.
        if str(raw.get("action") or "").strip().casefold() == "keep":
            continue
        groups.setdefault(ref.strip(), []).append((raw_index, raw))
    return {ref: group for ref, group in groups.items() if len(group) > 1}


def _unknown_raw_target_errors(snapshot, mutations):
    known = {str(fact.get("memory_ref") or "") for fact in snapshot.get("facts") or []
             if isinstance(fact, dict) and fact.get("memory_ref")}
    errors = []
    for raw in mutations:
        if not isinstance(raw, dict):
            errors.append({"reason": "malformed_memory_target", "source_status": "unknown"})
            continue
        ref = raw.get("memory_ref")
        if not isinstance(ref, str) or not ref.strip():
            errors.append({"reason": "malformed_memory_target", "source_status": "unknown"})
        elif ref.strip() not in known:
            errors.append({"memory_ref": ref, "reason": "unknown_memory_ref",
                           "source_status": "unknown"})
    return errors


def _same_memory_error(item, ref, context_id):
    if not isinstance(item, dict):
        return False
    return (item.get("memory_ref") == ref or item.get("context_id") == context_id or
            item.get("item_id") == context_id)


def _freeze_compositions(snapshot, mutations, accounting, *, owner_id, build_id,
                         sources, acceptance_time):
    """Freeze complete same-target raw groups and conservatively block partial ones."""
    chains = []
    groups = _composition_groups(snapshot, mutations)
    blocked_refs = set()
    for ref, indexed in groups.items():
        raw_group = [raw for _index, raw in indexed]
        try:
            outcome = compose_context_update_chain(
                snapshot, raw_group, sources, owner_id=owner_id,
                build_id=build_id, acceptance_time=acceptance_time,
                target_memory_ref=ref)
        except (ContextCompositionError, TypeError, ValueError) as exc:
            outcome = {"chain": None, "complete": False, "accepted": [],
                       "rejected": [{"memory_ref": ref, "reason": str(exc)}],
                       "remaining": []}
        fact = next((fact for fact in snapshot.get("facts") or []
                     if isinstance(fact, dict) and fact.get("memory_ref") == ref), {})
        context_id = str(fact.get("item_id") or fact.get("context_id") or "")
        # Remove all ordinary accounting for this target. The raw group owns
        # the target even when the validator accepted only one sibling.
        accounting["accepted"] = [item for item in accounting.get("accepted") or []
                                   if not _same_memory_error(item, ref, context_id)]
        accounting["rejected"] = [item for item in accounting.get("rejected") or []
                                   if not _same_memory_error(item, ref, context_id)]
        accounting["reviewed_refs"] = [item for item in accounting.get("reviewed_refs") or []
                                        if item != ref]
        if outcome.get("complete") and outcome.get("chain") is not None:
            chains.append(outcome["chain"])
            continue
        blocked_refs.add(ref)
        if ref not in accounting.setdefault("unaccounted", []):
            accounting["unaccounted"].append(ref)
        errors = outcome.get("rejected") or [{"memory_ref": ref,
                                                "reason": "composition_incomplete"}]
        for error in errors:
            compact = _sanitize_memory_error(error)
            compact.setdefault("memory_ref", ref)
            accounting["rejected"].append(compact)
        if (len({str(raw.get("source_timestamp") or "") for raw in raw_group}) == 1 and
                not any(item.get("reason") == "multiple_updates_require_composition"
                        for item in accounting["rejected"])):
            accounting["rejected"].append({
                "memory_ref": ref, "reason": "multiple_updates_require_composition"})
    return chains, blocked_refs


def _validate_saved_compositions(application, snapshot, *, owner_id, build_id,
                                 acceptance_time):
    chains = application.get("composition_chains") or []
    if not chains:
        return []
    facts = {fact.get("memory_ref"): fact for fact in snapshot.get("facts") or []
             if isinstance(fact, dict)}
    ordinary_keys = {item.get("decision_key") for item in application.get("decisions") or []
                     if isinstance(item, dict) and item.get("decision_key")}
    ordinary_refs = {item.get("memory_ref") for item in application.get("decisions") or []
                     if isinstance(item, dict) and item.get("memory_ref")}
    ordinary_context_ids = {str(item.get("context_id") or item.get("item_id") or "")
                            for item in application.get("decisions") or []
                            if isinstance(item, dict) and item.get("kind") == "context"}
    seen_refs, seen_keys = set(), set()
    for chain in chains:
        try:
            normalized = validate_frozen_context_update_chain(chain)
        except (ContextCompositionError, TypeError, ValueError) as exc:
            raise FrozenCheckpointError("frozen memory composition chain is invalid") from exc
        if (normalized["owner_id"] != owner_id or normalized["build_id"] != build_id or
                normalized["acceptance_time"] != acceptance_time):
            raise FrozenCheckpointError("frozen memory composition binding changed")
        target = normalized["target"]
        ref = target["memory_ref"]
        fact = facts.get(ref)
        if fact is None or fact.get("kind") != "context":
            raise FrozenCheckpointError("frozen memory composition target changed")
        if (ref in seen_refs or ref in ordinary_refs or
                target["context_id"] in ordinary_context_ids or
                any(step["decision_key"] in ordinary_keys
                                    for step in normalized["steps"]) or
                any(step["decision_key"] in seen_keys for step in normalized["steps"])):
            raise FrozenCheckpointError("duplicate frozen memory composition target")
        # The helper's target snapshot is the exact compact source/field/parent
        # projection. Compare it to the frozen input, not mutable live state.
        try:
            expected = _composition_projection(fact)
        except (ContextCompositionError, TypeError, ValueError) as exc:
            raise FrozenCheckpointError("frozen memory composition snapshot changed") from exc
        if target.get("snapshot") != expected:
            raise FrozenCheckpointError("frozen memory composition snapshot changed")
        seen_refs.add(ref)
        seen_keys.update(step["decision_key"] for step in normalized["steps"])
    return chains


def _source_key(source):
    source_id, mailbox = _context_source_identity(source)
    clock = _context_source_clock(source)
    version = _context_source_version(source)
    if not source_id or not mailbox or not clock or not version:
        raise FrozenCheckpointError("current source identity is invalid")
    return source_id, mailbox, clock, version


def _source_index(sources):
    index = {}
    identities = set()
    for source in sources:
        key = _source_key(source)
        identity = key[:2]
        if identity in identities:
            raise FrozenCheckpointError("ambiguous current source identity")
        identities.add(identity)
        index[key] = source
    return index


def _admission_ref(record, decision):
    return {
        "source_email_id": record["source_email_id"],
        "source_mailbox_user_id": record["source_mailbox_user_id"],
        "source_timestamp": record["source_timestamp"],
        "source_version": record["source_version"],
        "original_build_id": record["build_id"],
        "acceptance_time": record["acceptance_time"],
        "manifest_digest": record["manifest_digest"],
        "context_id": decision["context_id"],
        "decision_key": decision["decision_key"],
        "response_scope": decision.get("response_scope", "unscoped"),
        "response_ref": decision.get("response_ref", ""),
    }


def _validate_admission_ref(ref):
    fields = {
        "source_email_id", "source_mailbox_user_id", "source_timestamp",
        "source_version", "original_build_id", "acceptance_time",
        "manifest_digest", "context_id", "decision_key", "response_scope",
        "response_ref",
    }
    if not isinstance(ref, dict) or set(ref) != fields:
        raise FrozenCheckpointError("frozen source admission reference is invalid")
    for field in fields:
        if not isinstance(ref[field], str) or not ref[field].strip():
            raise FrozenCheckpointError("frozen source admission reference is invalid")


def _validate_admission_refs(refs, records):
    if not isinstance(refs, list) or any(not isinstance(ref, dict) for ref in refs):
        raise FrozenCheckpointError("frozen source admission references are invalid")
    seen = set()
    for ref in refs:
        _validate_admission_ref(ref)
        key = (ref["source_email_id"], ref["source_mailbox_user_id"],
               ref["source_timestamp"], ref["source_version"])
        record = records.get(key)
        if record is None:
            raise FrozenCheckpointError("frozen source admission source is unavailable")
        if (ref["original_build_id"] != record["build_id"] or
                ref["acceptance_time"] != record["acceptance_time"] or
                ref["manifest_digest"] != record["manifest_digest"]):
            raise FrozenCheckpointError("frozen source admission reference changed")
        decision_key = (key, ref["decision_key"])
        if decision_key in seen:
            raise FrozenCheckpointError("duplicate frozen source admission reference")
        seen.add(decision_key)
        decision = next((item for item in record["normalized_decisions"]
                         if item["decision_key"] == ref["decision_key"]), None)
        if (decision is None or decision["context_id"] != ref["context_id"] or
                decision.get("response_scope", "unscoped") != ref["response_scope"] or
                decision.get("response_ref", "") != ref["response_ref"]):
            raise FrozenCheckpointError("frozen source admission decision changed")


def _discover_source_admissions(store, context, user_id, sources):
    source_index = _source_index(sources)
    conn = store._connect()
    records = {}
    pending_refs = []
    unresolved = []
    try:
        conn.execute("BEGIN IMMEDIATE")
        _lease_owner_check(conn, store, context.build_id,
                           context.lease_token, user_id)
        cursor = conn.execute(
            "SELECT * FROM briefing_memory_source_admissions WHERE user_id=?",
            (user_id,))
        columns = [item[0] for item in (cursor.description or ())]
        rows = cursor.fetchall()
        for row in rows:
            raw = dict(zip(columns, row))
            record = _canonical_record(raw)
            key = (record["source_email_id"], record["source_mailbox_user_id"],
                   record["source_timestamp"], record["source_version"])
            source = source_index.get(key)
            if source is None:
                if record["state"] != "pending":
                    continue
                unresolved.append({"source_email_id": record["source_email_id"],
                                   "source_mailbox_user_id": record["source_mailbox_user_id"],
                                   "source_timestamp": record["source_timestamp"],
                                   "source_version": record["source_version"],
                                   "reason": "source_not_current"})
                continue
            checked = get_briefing_context_admission(conn, user_id, source)
            records[key] = checked
            if checked["state"] == "pending":
                pending_refs.extend(_admission_ref(checked, decision)
                                    for decision in checked["normalized_decisions"])
        _lease_owner_check(conn, store, context.build_id,
                           context.lease_token, user_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"records": records, "pending_refs": pending_refs,
            "unresolved": unresolved, "source_index": source_index}


def _admission_signature(decision):
    return canonical_json({key: decision.get(key) for key in (
        "kind", "action", "revision", "fields", "source_email_id",
        "source_mailbox_user_id", "source_timestamp", "source_version",
        "evidence_quote", "field_quotes", "evidence_records")})


def _freeze_source_admissions(store, context, user_id, snapshot, sources,
                              proposals, envelope_errors, discovery,
                              acceptance_time):
    """Freeze valid exact-source groups before the response checkpoint."""
    validation = validate_new_context_proposals(
        snapshot, proposals, sources, frozen_mapping=None,
        build_id=context.build_id, acceptance_time=acceptance_time,
        require_application_binding=False)
    marker_errors = [error for error in envelope_errors
                     if isinstance(error, dict) and
                     error.get("source_status") is not None]
    # Envelope errors are already retained in the shared accounting result.
    # Keep only validation rejections here, adding source-group outcomes below
    # without duplicating marker entries in the frozen response.
    rejected = list(validation.get("rejected") or [])
    pending = list(validation.get("pending") or [])
    partial = list(validation.get("partial") or [])
    by_ref = {}
    for proposal in proposals:
        if not isinstance(proposal, dict):
            continue
        key = (_proposal_scope(proposal),
               str(proposal.get("response_ref") or
                   proposal.get("proposal_ref") or "").strip())
        by_ref.setdefault(key, []).append(proposal)

    source_index = discovery["source_index"]
    for item in partial:
        key = (str(item.get("response_scope") or "unscoped"),
               str(item.get("response_ref") or "").strip())
        rejected.append({"response_scope": key[0],
                         "response_ref": key[1],
                         "reason": "partial_source_evidence",
                         "dropped_fields": item.get("dropped_fields") or [],
                         "replaced_fields": item.get("replaced_fields") or []})
    blocked_groups = set()
    unknown_source = any(error.get("source_status") != "known"
                         for error in marker_errors)
    if any(not isinstance(proposal, dict) for proposal in proposals):
        unknown_source = True
    groups = {}
    for item in pending:
        key = (str(item.get("response_scope") or "unscoped"),
               str(item.get("response_ref") or "").strip())
        raws = by_ref.get(key) or []
        if not raws:
            continue
        raw = raws[0]
        source, source_error = _context_source(raw, sources)
        if source_error:
            unknown_source = True
            continue
        source_key = _source_key(source[0])
        groups.setdefault(source_key, []).append((key, raw, source[0]))

    for item in validation.get("rejected") or []:
        key = (str(item.get("response_scope") or "unscoped"),
               str(item.get("response_ref") or "").strip())
        raws = by_ref.get(key) or []
        if not raws:
            continue
        statuses = []
        for raw in raws:
            source_id, mailbox = _context_source_identity(raw)
            identity_matches = [candidate for candidate in source_index
                                if candidate[:2] == (source_id, mailbox)]
            statuses.append(len(identity_matches) == 1)
            if len(identity_matches) == 1:
                # This proposal is independently rejected, but its exact
                # source identity is known. Keep independently proven sibling
                # proposals eligible for admission; only unknown or
                # ambiguous identities can make the source envelope unsafe.
                # A duplicate response reference is different: it makes the
                # source group's identity ambiguous and must block that group.
                if item.get("reason") in {
                        "duplicate_response_ref",
                        "conflicting_duplicate_response_ref"}:
                    blocked_groups.add(identity_matches[0])
            else:
                # An absent, unknown, or ambiguous identity cannot be safely
                # attached to a group, so no new source group may be certified
                # in this response. Proof validation must not downgrade this.
                unknown_source = True
        for rejection in rejected:
            if (rejection.get("response_scope") == key[0] and
                    rejection.get("response_ref") == key[1]):
                rejection["source_status"] = (
                    "known" if statuses and all(statuses) else "unknown")

    for marker in marker_errors:
        if marker.get("source_status") != "known":
            continue
        marker_id = str(marker.get("source_email_id") or "").strip()
        marker_mailbox = str(marker.get("source_mailbox_user_id") or "").strip()
        marker_clock = str(marker.get("source_timestamp") or "").strip()
        marker_version = str(marker.get("source_version") or "").strip()
        if not marker_id or not marker_mailbox:
            unknown_source = True
            continue
        marker_matches = [key for key in source_index
                          if key[:2] == (marker_id, marker_mailbox) and
                          (not marker_clock or key[2] == marker_clock) and
                          (not marker_version or key[3] == marker_version)]
        if len(marker_matches) != 1:
            unknown_source = True
        else:
            blocked_groups.add(marker_matches[0])

    records = dict(discovery["records"])
    decisions = []
    refs = list(discovery["pending_refs"])
    bindings = {}
    seen_decisions = {item["decision_key"] for item in refs}
    if groups and unknown_source:
        rejected.extend({"response_scope": item[0][0],
                         "response_ref": item[0][1],
                         "reason": "source_admission_envelope_incomplete"}
                        for group in groups.values() for item in group)
    if groups and not unknown_source:
        conn = store._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            _lease_owner_check(conn, store, context.build_id,
                               context.lease_token, user_id)
            for source_key, group in groups.items():
                if source_key in blocked_groups:
                    rejected.extend({"response_scope": item[0][0],
                                     "response_ref": item[0][1],
                                     "reason": "source_admission_group_blocked"}
                                    for item in group)
                    continue
                scope_mapping = {}
                for (scope, response_ref), _raw, _source in group:
                    scope_mapping.setdefault(scope, {})[response_ref] = {
                        "context_id": str(uuid.uuid4()),
                        "decision_key": str(uuid.uuid4()),
                        "owner_id": user_id, "kind": "context", "revision": 0,
                        "status": "active", "lifecycle_status": "active",
                    }
                source = group[0][2]
                result = freeze_briefing_context_admission(
                    conn, user_id, snapshot, [item[1] for item in group],
                    sources, source_id=source_key[0],
                    source_mailbox_user_id=source_key[1],
                    frozen_mapping=scope_mapping, build_id=context.build_id,
                    acceptance_time=acceptance_time)
                _lease_owner_check(conn, store, context.build_id,
                                   context.lease_token, user_id)
                record = result["record"]
                candidate = normalize_new_context_proposals(
                    snapshot, [item[1] for item in group], scope_mapping,
                    build_id=context.build_id, acceptance_time=acceptance_time,
                    current_sources=sources)
                canonical = record["normalized_decisions"]
                candidate_items = candidate.get("validated") or []
                for item in candidate_items:
                    item["source_version"] = source_key[3]
                candidate_by_key = {
                    (item.get("response_scope", "unscoped"),
                     item.get("response_ref", "")): item
                    for item in candidate_items
                }
                candidate_signatures = sorted(_admission_signature(item)
                                              for item in candidate_items)
                canonical_signatures = sorted(_admission_signature(item)
                                              for item in canonical)
                if candidate_signatures != canonical_signatures:
                    rejected.extend({"response_scope": item[0][0],
                                     "response_ref": item[0][1],
                                     "reason": "source_admission_candidate_differs"}
                                    for item in group)
                    continue
                records[source_key] = record
                ordered_group = sorted(
                    group, key=lambda item: (_admission_signature(
                        candidate_by_key[item[0]]),
                        item[0][0], item[0][1]))
                ordered_canonical = sorted(
                    canonical, key=lambda item: (_admission_signature(item),
                                                item.get("response_scope", ""),
                                                item.get("response_ref", ""),
                                                item.get("decision_key", "")))
                for item, decision in zip(ordered_group, ordered_canonical):
                    scope, response_ref = item[0]
                    bindings.setdefault(scope, {})[response_ref] = {
                        "context_id": decision["context_id"],
                        "decision_key": decision["decision_key"],
                        "owner_id": user_id, "kind": "context", "revision": 0,
                        "status": "active", "lifecycle_status": "active",
                    }
                    if decision["decision_key"] not in seen_decisions:
                        decisions.append(copy.deepcopy(decision))
                        refs.append(_admission_ref(record, decision))
                        seen_decisions.add(decision["decision_key"])
            _lease_owner_check(conn, store, context.build_id,
                               context.lease_token, user_id)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    for ref in refs:
        if ref["decision_key"] in seen_decisions and not any(
                item["decision_key"] == ref["decision_key"] for item in decisions):
            key = (ref["source_email_id"], ref["source_mailbox_user_id"],
                   ref["source_timestamp"], ref["source_version"])
            record = records.get(key)
            if record is not None:
                decision = next(item for item in record["normalized_decisions"]
                                if item["decision_key"] == ref["decision_key"])
                decisions.append(copy.deepcopy(decision))
    discovery["records"] = records
    return {"decisions": decisions, "refs": refs,
            "recovery_refs": list(discovery["pending_refs"]),
            "bindings": bindings,
            "rejected": rejected,
            "evidence_partial": partial,
            "evidence_complete": not bool(partial),
            "unresolved": list(discovery["unresolved"]),
            "incomplete": bool(rejected or discovery["unresolved"] or
                                unknown_source)}


def _source_for_ref(ref, sources):
    wanted = (ref["source_email_id"], ref["source_mailbox_user_id"],
              ref["source_timestamp"], ref["source_version"])
    matches = [source for source in sources if _source_key(source) == wanted]
    if len(matches) != 1:
        raise FrozenCheckpointError("source admission is not currently provable")
    return matches[0]


def _apply_admission_one(store, context, user_id, ref, sources):
    _validate_admission_ref(ref)
    source = _source_for_ref(ref, sources)
    conn = store._connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _lease_owner_check(conn, store, context.build_id,
                           context.lease_token, user_id)
        record = get_briefing_context_admission(conn, user_id, source)
        if (record is None or record["build_id"] != ref["original_build_id"] or
                record["acceptance_time"] != ref["acceptance_time"] or
                record["manifest_digest"] != ref["manifest_digest"]):
            raise FrozenCheckpointError("source admission manifest changed")
        result = apply_briefing_context_admission(
            conn, user_id, source, list(sources),
            decision_key=ref["decision_key"])
        for bucket in ("applied", "reused"):
            for item in result.get(bucket) or []:
                if (item.get("context_id") != ref["context_id"] or
                        item.get("decision_key") != ref["decision_key"]):
                    raise FrozenCheckpointError("source admission result changed")
        _lease_owner_check(conn, store, context.build_id,
                           context.lease_token, user_id)
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _make_response(db, context, user_id, as_of, sources, writer_inputs,
                   source_fingerprint, input_payload, write_fn, acceptance_time,
                   discovery):
    snapshot = copy.deepcopy(input_payload["snapshot"])
    snapshot_digest = _snapshot_manifest_digest(snapshot, user_id, as_of)
    response_inputs = {
        "user_id": user_id, "as_of": as_of,
        "source_config_fingerprint": source_fingerprint,
        "snapshot_manifest_digest": snapshot_digest,
    }
    saved = _saved_stage_for_user(context, RESPONSE_STAGE, user_id,
                                  response_inputs)
    if saved is not None:
        payload = saved["payload"]
        if not isinstance(payload, dict) or not isinstance(payload.get("parsed"), dict):
            raise FrozenCheckpointError("frozen memory response is invalid")
        if (payload.get("source_config_fingerprint") != source_fingerprint or
                payload.get("snapshot_manifest_digest") != snapshot_digest or
                payload.get("user_id") != user_id or payload.get("as_of") != as_of or
                not isinstance(payload.get("bindings"), (dict, list)) or
                not _source_clock(payload.get("acceptance_time"))):
            raise FrozenCheckpointError("frozen memory response changed")
        _validate_saved_application(payload.get("application"))
        application = payload["application"]
        _validate_saved_compositions(
            application, snapshot, owner_id=user_id, build_id=context.build_id,
            acceptance_time=payload["acceptance_time"])
        creates = [item for item in application["decisions"]
                   if item.get("kind") == "context" and
                   item.get("action") == "create"]
        application_version = application.get("application_version")
        if (application_version is not None and
                (isinstance(application_version, bool) or
                 not isinstance(application_version, int) or
                 application_version not in {1, ADMISSION_APPLICATION_VERSION})):
            raise FrozenCheckpointError("frozen response application version is incompatible")
        if application.get("composition_chains") and application_version != ADMISSION_APPLICATION_VERSION:
            raise FrozenCheckpointError("frozen composition chains require application version 2")
        if creates and application_version != ADMISSION_APPLICATION_VERSION:
            raise FrozenCheckpointError("frozen response predates source-admission application")
        if application_version == ADMISSION_APPLICATION_VERSION:
            admission_refs = application.get("admission_refs")
            _validate_admission_refs(admission_refs, discovery["records"])
            recovery_refs = application.get("recovery_refs")
            _validate_admission_refs(recovery_refs, discovery["records"])
            ref_keys = {ref["decision_key"] for ref in admission_refs}
            recovery_keys = {ref["decision_key"] for ref in recovery_refs}
            if not recovery_keys.issubset(ref_keys):
                raise FrozenCheckpointError(
                    "frozen recovery reference is not an admission reference")
            creates = [item for item in application["decisions"]
                       if item.get("kind") == "context" and
                       item.get("action") == "create"]
            if any(item.get("decision_key") not in ref_keys for item in creates):
                raise FrozenCheckpointError(
                    "frozen source admission decision is not referenced")
            if any(ref_key not in {
                    item.get("decision_key") for item in creates}
                   for ref_key in ref_keys):
                raise FrozenCheckpointError(
                    "frozen source admission reference has no decision")
        values = context.freeze_many([(RESPONSE_STAGE, response_inputs,
                                       payload, SCHEMA_VERSION)])
        return copy.deepcopy(values[0])

    candidate = write_fn(copy.deepcopy(snapshot), copy.deepcopy(sources))
    if not isinstance(candidate, dict):
        raise ValueError("write_fn must return a dictionary")
    parsed = copy.deepcopy(candidate)
    mutations, reviewed, proposals, envelope_errors = _decision_parts(parsed)
    accounting = validate_memory_decisions(
        snapshot, mutations, sources, reviewed_refs=reviewed)
    accounting["rejected"] = [_sanitize_memory_error(item)
                                for item in accounting.get("rejected") or []]
    safe_envelope_errors = [(_sanitize_memory_marker(item)
                             if isinstance(item, dict) and
                             ("source_status" in item or "proposal_index" in item)
                             else _sanitize_memory_error(item))
                            for item in envelope_errors]
    marker_errors = [item for item in safe_envelope_errors
                     if "proposal_index" in item]
    accounting.setdefault("rejected", []).extend(
        item for item in safe_envelope_errors if "proposal_index" not in item)
    explicit_target_errors = _unknown_raw_target_errors(snapshot, mutations)
    if any(error["reason"] == "malformed_memory_target"
           for error in explicit_target_errors):
        accounting["rejected"] = [item for item in accounting["rejected"]
                                   if not (item.get("reason") == "unknown_memory_ref" and
                                           not item.get("memory_ref"))]
    existing_target_errors = {(item.get("reason"), item.get("memory_ref"))
                              for item in accounting["rejected"]}
    accounting["rejected"].extend(
        error for error in explicit_target_errors
        if (error["reason"], error.get("memory_ref")) not in existing_target_errors)
    if explicit_target_errors:
        # An unknown or malformed target makes the whole context mutation set
        # uncertifiable. Preserve unrelated event decisions, but do not apply
        # a known context sibling as a supposedly complete response.
        affected_refs = {str(item.get("memory_ref") or "") for item in
                         accounting.get("accepted") or []
                         if item.get("kind") == "context" and
                         item.get("action") == "update"}
        accounting["accepted"] = [item for item in accounting.get("accepted") or []
                                   if not (item.get("kind") == "context" and
                                           item.get("action") == "update")]
        accounting["unaccounted"] = list(dict.fromkeys(
            list(accounting.get("unaccounted") or []) +
            [ref for ref in affected_refs if ref]))

    source_accounting = parsed.get('_memory_source_accounting') or {}
    if source_accounting.get('incomplete'):
        missing = source_accounting.get('missing') or []
        accounting.setdefault('unaccounted', []).extend(
            item.get('source_email_id') or
            f"email-{item.get('email_num')}" for item in missing)
        accounting['unaccounted'] = list(dict.fromkeys(
            accounting['unaccounted']))

    # The validators intentionally know about broader memory wire formats.
    # This private stage only applies context and supported event schedule
    # updates, so accepted values outside that contract stay visible.
    supported = []
    for item in accounting.get("accepted") or []:
        kind = str(item.get("kind") or "")
        action = str(item.get("action") or "")
        allowed = (action == "keep" or
                   (action == "update" and kind in {"context", "event"}))
        if allowed:
            supported.append(item)
        else:
            accounting.setdefault("rejected", []).append(
                {"memory_ref": item.get("memory_ref"),
                 "reason": "unsupported_mutation_shape"})
    accounting["accepted"] = supported

    event_counts = {}
    for item in accounting.get("accepted") or []:
        if item.get("kind") == "event" and item.get("action") == "update":
            ref = str(item.get("memory_ref") or "")
            event_counts[ref] = event_counts.get(ref, 0) + 1
    event_conflict_refs = {ref for ref, count in event_counts.items() if count > 1}
    if event_conflict_refs:
        accounting["accepted"] = [item for item in accounting.get("accepted") or []
                                   if not (item.get("kind") == "event" and
                                           str(item.get("memory_ref") or "") in
                                           event_conflict_refs)]
        accounting["rejected"].extend(
            {"memory_ref": ref, "reason": "multiple_updates_require_composition"}
            for ref in sorted(event_conflict_refs))

    source_admissions = _freeze_source_admissions(
        context.store, context, user_id, snapshot, sources, proposals,
        envelope_errors, discovery, acceptance_time)
    bindings = source_admissions["bindings"]

    if explicit_target_errors:
        composition_chains = []
    else:
        composition_chains, _ = _freeze_compositions(
            snapshot, mutations, accounting, owner_id=user_id,
            build_id=context.build_id, sources=sources,
            acceptance_time=acceptance_time)

    normalized = []
    normalized_rejected = []
    context_updates = [
        item for item in accounting.get("accepted") or []
        if item.get("kind") == "context" and item.get("action") == "update"
    ]
    if context_updates:
        mapping = {}
        for item in context_updates:
            scope = str(item.get("response_scope") or "unscoped")
            mapping.setdefault(scope, {})[str(item["memory_ref"])] = {
                "context_id": str(item["item_id"]),
                "decision_key": str(uuid.uuid4()),
                "owner_id": user_id, "kind": "context",
                "revision": item["revision"],
            }
        update_result = normalize_context_memory_updates(
            snapshot, context_updates, mapping, build_id=context.build_id,
            acceptance_time=acceptance_time, current_sources=sources)
        normalized.extend(update_result.get("validated") or [])
        normalized_rejected.extend(update_result.get("rejected") or [])

    for item in accounting.get("accepted") or []:
        if item.get("kind") == "event" and item.get("action") == "update":
            normalized.append(dict(item, decision_key=str(uuid.uuid4())))

    normalized.extend(source_admissions["decisions"])

    rejected = [_sanitize_memory_error(item)
                for item in (list(accounting.get("rejected") or []) +
                             normalized_rejected)]
    rejected.extend(copy.deepcopy(marker_errors))
    rejected.extend(copy.deepcopy(source_admissions["rejected"]))
    application = {
        "application_version": ADMISSION_APPLICATION_VERSION,
        "decisions": normalized,
        "admission_refs": source_admissions["refs"],
        "recovery_refs": source_admissions["recovery_refs"],
        "rejected": rejected,
        "unaccounted": list(accounting.get("unaccounted") or []),
        "reviewed_refs": list(accounting.get("reviewed_refs") or []),
        "incomplete": bool(rejected or accounting.get("unaccounted") or
                            source_admissions["incomplete"]),
        "source_accounting_incomplete": bool(
            source_accounting.get('incomplete')),
        "evidence_partial": list(source_admissions.get("evidence_partial") or []),
        "evidence_complete": bool(source_admissions.get("evidence_complete", True)),
    }
    if composition_chains:
        application["composition_chains"] = composition_chains
    payload = {
        "user_id": user_id,
        "as_of": as_of,
        "source_config_fingerprint": source_fingerprint,
        "snapshot_manifest_digest": snapshot_digest,
        "parsed": parsed,
        "bindings": bindings,
        "acceptance_time": acceptance_time,
        "application": application,
    }
    values = context.freeze_many([(RESPONSE_STAGE, response_inputs,
                                   payload, SCHEMA_VERSION)])
    return copy.deepcopy(values[0])


def _apply_one(store, context, user_id, snapshot, decision, sources):
    conn = store._connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _lease_owner_check(conn, store, context.build_id,
                           context.lease_token, user_id)
        result = apply_memory_decisions(
            conn, user_id, snapshot, [copy.deepcopy(decision)],
            copy.deepcopy(sources), context.build_id,
            acceptance_time=decision["acceptance_time"])
        if not store._owns_live_lease(
                conn.execute("SELECT lease_token, lease_expires_at, status "
                             "FROM briefing_builds WHERE build_id = ?",
                             (context.build_id,)).fetchone(),
                context.lease_token, store._clock()):
            raise LeaseLostError("briefing build lease expired or was superseded")
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _apply_composition_step(store, context, user_id, chain, step_index, sources):
    """Apply or replay one frozen chain step in a fresh lease-checked tx."""
    conn = store._connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        _lease_owner_check(conn, store, context.build_id,
                           context.lease_token, user_id)
        result = apply_context_update_chain(
            conn, chain, copy.deepcopy(sources), step_index=step_index,
            owner_id=user_id, build_id=context.build_id)
        _lease_owner_check(conn, store, context.build_id,
                           context.lease_token, user_id)
        conn.commit()
        return result
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def run_memory_stage(db, checkpoint_context, user_id, as_of, current_sources,
                     writer_inputs, write_fn, *, acceptance_time,
                     context_only=False):
    """Freeze, write once, and resume private memory application without delivery."""
    owner, local_day, sources, settings, normalized_time = _validate_call(
        user_id, as_of, current_sources, writer_inputs, write_fn,
        acceptance_time)
    _preflight(db, checkpoint_context, owner)
    source_fingerprint = _source_config_fingerprint(
        owner, local_day, sources, settings)
    input_payload = _freeze_input(
        db, checkpoint_context, owner, local_day, sources, settings,
        source_fingerprint)
    store, _ = _store_for_context(checkpoint_context)
    discovery = _discover_source_admissions(
        store, checkpoint_context, owner, sources)
    response_payload = _make_response(
        db, checkpoint_context, owner, local_day, sources, settings,
        source_fingerprint, input_payload, write_fn, normalized_time,
        discovery)
    if context_only:
        raw_envelope = response_payload["parsed"].get("_memory_decisions")
        if isinstance(raw_envelope, dict):
            raw_decisions = (raw_envelope.get("mutations")
                              if "mutations" in raw_envelope
                              else raw_envelope.get("decisions") or [])
        elif isinstance(raw_envelope, (list, tuple)):
            raw_decisions = raw_envelope
        else:
            raw_decisions = []
        unsupported = [
            item for item in raw_decisions
            if (not isinstance(item, dict)
                or item.get("kind") in {"event", "action"}
                and item.get("action") != "keep")
        ]
        if unsupported:
            raise ValueError("unsupported typed event/action memory mutation")
    snapshot = copy.deepcopy(input_payload["snapshot"])
    application = response_payload["application"]
    if application.get("source_accounting_incomplete"):
        return {
            "parsed": response_payload["parsed"],
            "memory": {
                "applied": [], "reused": [],
                "rejected": list(application.get("rejected") or []) + [{
                    "reason": "source_accounting_incomplete",
                }],
                "recovery": {"applied": [], "reused": [],
                              "unresolved": []},
                "composition": {"applied": [], "reused": [],
                                 "rejected": [], "remaining": []},
                "unaccounted": list(application.get("unaccounted") or []),
                "reviewed_refs": list(application.get("reviewed_refs") or []),
                "incomplete": True,
                "source_accounting_incomplete": True,
            },
        }
    applied, reused, rejected = [], [], list(application.get("rejected") or [])
    admission_refs = list(application.get("admission_refs") or [])
    admission_keys = {ref["decision_key"] for ref in admission_refs}
    recovery_applied, recovery_reused = [], []
    recovery_keys = {ref["decision_key"] for ref in
                     application.get("recovery_refs") or []}
    for decision in application.get("decisions") or []:
        item = dict(decision)
        if item.get("decision_key") in admission_keys:
            continue
        item["acceptance_time"] = response_payload["acceptance_time"]
        result = _apply_one(store, checkpoint_context, owner, snapshot,
                            item, sources)
        applied.extend(result.get("applied") or [])
        reused.extend(result.get("reused") or [])
        rejected.extend(result.get("rejected") or [])
    composition_applied, composition_reused = [], []
    composition_rejected, composition_remaining = [], []
    for chain in application.get("composition_chains") or []:
        chain_applied, chain_reused = [], []
        chain_rejected, chain_remaining = [], []
        for step_index in range(len(chain["steps"])):
            result = _apply_composition_step(
                store, checkpoint_context, owner, chain, step_index, sources)
            chain_applied.extend(result.get("applied") or [])
            chain_reused.extend(result.get("reused") or [])
            step_rejected = result.get("rejected") or []
            chain_rejected.extend(_sanitize_memory_error(item)
                                  for item in step_rejected)
            if step_rejected:
                chain_remaining.extend(result.get("remaining") or [])
                break
        composition_applied.extend(chain_applied)
        composition_reused.extend(chain_reused)
        composition_rejected.extend(chain_rejected)
        composition_remaining.extend(chain_remaining)
        applied.extend(chain_applied)
        reused.extend(chain_reused)
        rejected.extend(chain_rejected)
    for ref in admission_refs:
        result = _apply_admission_one(
            store, checkpoint_context, owner, ref, sources)
        applied.extend(result.get("applied") or [])
        reused.extend(result.get("reused") or [])
        rejected.extend(result.get("rejected") or [])
        recovery_applied.extend(result.get("applied") or [])
        recovery_reused.extend(result.get("reused") or [])
    recovery = {
        "applied": [item for item in recovery_applied
                    if item.get("decision_key") in recovery_keys],
        "reused": [item for item in recovery_reused
                   if item.get("decision_key") in recovery_keys],
        "unresolved": list(discovery.get("unresolved") or []),
    }
    incomplete = bool(rejected or composition_remaining or application.get("unaccounted") or
                      application.get("incomplete") or recovery["unresolved"] or
                      application.get("evidence_complete") is False)
    memory = {
        "applied": applied, "reused": reused, "rejected": rejected,
        "recovery": recovery,
        "composition": {
            "applied": composition_applied,
            "reused": composition_reused,
            "rejected": composition_rejected,
            "remaining": composition_remaining,
        },
        "unaccounted": list(application.get("unaccounted") or []),
        "reviewed_refs": list(application.get("reviewed_refs") or []),
        "incomplete": incomplete,
        "source_accounting_incomplete": bool(
            application.get("source_accounting_incomplete")),
        "evidence_partial": list(application.get("evidence_partial") or []),
        "evidence_complete": bool(application.get("evidence_complete", True)),
    }
    # Display rows are a post-application server binding.  Never carry
    # provider-supplied rows through the frozen response; only the explicit
    # request transport may result in a row, and only at its current receipt
    # revision.
    fresh_snapshot = db.get_briefing_memory_snapshot(owner, local_day)
    display = bind_memory_context_display(
        response_payload["parsed"].get("_memory_context_display_requests"),
        snapshot, application, memory, fresh_snapshot, owner,
        bindings=response_payload.get("bindings"),
        untrusted_rows=response_payload["parsed"].get("_memory_context_rows"),
        response_scope=response_payload["parsed"].get("_memory_response_scope"),
        transport_errors=response_payload["parsed"].get(
            "_memory_context_display_errors"),
        transport_conflicts=response_payload["parsed"].get(
            "_memory_context_display_conflicts"),
        snapshot_digest=response_payload.get("snapshot_manifest_digest"),
        display_day=local_day,
    )
    memory["display"] = display
    memory["incomplete"] = bool(memory["incomplete"] or display["incomplete"])
    parsed = copy.deepcopy(response_payload["parsed"])
    # Keep genuinely legacy responses byte-compatible when the transport key
    # is absent.  If a response did carry display transport or an untrusted
    # row list, replace it with the server result explicitly.
    if ("_memory_context_display_requests" in parsed or
            "_memory_context_rows" in parsed):
        parsed["_memory_context_rows"] = display["rows"]
        parsed["_memory_context_display_errors"] = display["errors"]
        parsed["_memory_context_binding"] = display["binding"]
    summary_inputs = {
        "source_config_fingerprint": source_fingerprint,
        "snapshot_manifest_digest": response_payload["snapshot_manifest_digest"],
    }
    checkpoint_context.save(SUMMARY_STAGE, summary_inputs, memory,
                            SCHEMA_VERSION)
    return {"parsed": parsed,
            "memory": memory, "build_id": checkpoint_context.build_id}
