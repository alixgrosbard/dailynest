"""Private, restart-safe composition for the current briefing memory stage.

This module deliberately has no delivery or source-admission side effects. It
owns only the two frozen checkpoint stages and delegates validation and state
mutation to the existing memory adapter.
"""

import copy
import hashlib
import json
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
    apply_memory_decisions,
    normalize_context_memory_updates,
    normalize_new_context_proposals,
    validate_memory_decisions,
    validate_new_context_proposals,
)
from briefing_state import _source_clock
from database import Database


INPUT_STAGE = "memory-stage-input-v1"
RESPONSE_STAGE = "memory-stage-response-v1"
SUMMARY_STAGE = "memory-stage-summary-v1"
SCHEMA_VERSION = 1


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
    return list(mutations), list(reviewed), list(proposals), errors


def _validate_saved_application(application):
    if not isinstance(application, dict):
        raise FrozenCheckpointError("frozen memory response application is invalid")
    if (not isinstance(application.get("decisions"), list) or
            not isinstance(application.get("rejected"), list) or
            not isinstance(application.get("unaccounted"), list) or
            not isinstance(application.get("reviewed_refs"), list) or
            not isinstance(application.get("incomplete"), bool) or
            any(not isinstance(item, dict) for item in application["decisions"]) or
            any(not isinstance(item, dict) for item in application["rejected"])):
        raise FrozenCheckpointError("frozen memory response application is invalid")


def _make_response(db, context, user_id, as_of, sources, writer_inputs,
                   source_fingerprint, input_payload, write_fn, acceptance_time):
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
    accounting.setdefault("rejected", []).extend(envelope_errors)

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

    # All valid source-backed response-local proposals receive server-owned
    # identity before storage normalization. Conflicts remain rejected.
    admission = validate_new_context_proposals(
        snapshot, proposals, sources, frozen_mapping=None,
        build_id=context.build_id, acceptance_time=acceptance_time,
        require_application_binding=False)
    bindings = {}
    for pending in admission.get("pending") or []:
        scope = str(pending.get("response_scope") or "unscoped")
        response_ref = str(pending.get("response_ref") or "").strip()
        if not response_ref:
            continue
        bindings.setdefault(scope, {})[response_ref] = {
            "context_id": str(uuid.uuid4()),
            "decision_key": str(uuid.uuid4()),
            "owner_id": user_id, "kind": "context", "revision": 0,
            "status": "active", "lifecycle_status": "active",
        }

    # Composition is intentionally not implemented for multiple updates to
    # one item. Keep all affected proposals visible as rejected accounting.
    counts = {}
    for item in accounting.get("accepted") or []:
        if str(item.get("action") or "") == "update":
            ref = str(item.get("memory_ref") or "")
            counts[ref] = counts.get(ref, 0) + 1
    conflict_refs = {ref for ref, count in counts.items() if count > 1}
    if conflict_refs:
        accounting["accepted"] = [
            item for item in accounting.get("accepted") or []
            if str(item.get("memory_ref") or "") not in conflict_refs]
        accounting.setdefault("rejected", []).extend(
            {"memory_ref": ref, "reason": "multiple_updates_require_composition"}
            for ref in sorted(conflict_refs))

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

    create_result = normalize_new_context_proposals(
        snapshot, proposals, bindings, build_id=context.build_id,
        acceptance_time=acceptance_time, current_sources=sources)
    normalized.extend(create_result.get("validated") or [])
    normalized_rejected.extend(create_result.get("rejected") or [])

    rejected = list(accounting.get("rejected") or []) + normalized_rejected
    rejected.extend(admission.get("rejected") or [])
    rejected.extend(admission.get("conflicts") or [])
    rejected.extend(create_result.get("conflicts") or [])
    application = {
        "decisions": normalized,
        "rejected": rejected,
        "unaccounted": list(accounting.get("unaccounted") or []),
        "reviewed_refs": list(accounting.get("reviewed_refs") or []),
        "incomplete": bool(rejected or accounting.get("unaccounted") or
                            create_result.get("incomplete")),
    }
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


def run_memory_stage(db, checkpoint_context, user_id, as_of, current_sources,
                     writer_inputs, write_fn, *, acceptance_time):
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
    response_payload = _make_response(
        db, checkpoint_context, owner, local_day, sources, settings,
        source_fingerprint, input_payload, write_fn, normalized_time)
    snapshot = copy.deepcopy(input_payload["snapshot"])
    application = response_payload["application"]
    applied, reused, rejected = [], [], list(application.get("rejected") or [])
    store, _ = _store_for_context(checkpoint_context)
    for decision in application.get("decisions") or []:
        item = dict(decision)
        item["acceptance_time"] = response_payload["acceptance_time"]
        result = _apply_one(store, checkpoint_context, owner, snapshot,
                            item, sources)
        applied.extend(result.get("applied") or [])
        reused.extend(result.get("reused") or [])
        rejected.extend(result.get("rejected") or [])
    incomplete = bool(rejected or application.get("unaccounted") or
                      application.get("incomplete"))
    memory = {
        "applied": applied, "reused": reused, "rejected": rejected,
        "unaccounted": list(application.get("unaccounted") or []),
        "reviewed_refs": list(application.get("reviewed_refs") or []),
        "incomplete": incomplete,
    }
    summary_inputs = {
        "source_config_fingerprint": source_fingerprint,
        "snapshot_manifest_digest": response_payload["snapshot_manifest_digest"],
    }
    checkpoint_context.save(SUMMARY_STAGE, summary_inputs, memory,
                            SCHEMA_VERSION)
    return {"parsed": copy.deepcopy(response_payload["parsed"]),
            "memory": memory, "build_id": checkpoint_context.build_id}
