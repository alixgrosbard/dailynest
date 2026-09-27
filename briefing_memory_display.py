"""Bind writer-selected context words to owner-scoped memory facts.

The writer chooses words and a display section.  This module is the narrow
server boundary that gives those words a durable identity after the frozen
memory application has completed.  It deliberately does not discover facts,
perform persistence, or manufacture identity from provider output.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from typing import Any


_SECTIONS = frozenset({"Today", "Tomorrow", "Later"})
_FIELDS = frozenset({
    "title", "name", "child", "description", "instructions", "policy", "contact",
})
_CONTENT_FIELDS = frozenset({
    "title", "name", "description", "instructions", "policy", "contact",
})
_IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+=@-]{0,127}\Z")
_SOURCE_FIELDS = frozenset({
    "source_id", "source_email_id", "source_mailbox_user_id", "mailbox_user_id",
    "source_timestamp", "source_version", "evidence_status",
})
_REQUEST_FIELDS = frozenset({
    "section", "memory_ref", "revision", "response_ref", "response_scope",
    "title", "child", "fields",
})
_SOURCE_DAY_WORDS = re.compile(
    r"\b(?:today|tomorrow|yesterday|tonight|this morning|this afternoon|"
    r"this evening)\b", re.IGNORECASE)


def _identity(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if value and _IDENTITY.fullmatch(value) else None


def _revision(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _error(reason: str, index: int, request: dict | None = None,
           response_scope: Any = None) -> dict:
    result = {"reason": reason, "request_index": index}
    if isinstance(request, dict):
        for key in ("memory_ref", "response_scope", "response_ref"):
            safe = _identity(request.get(key))
            if safe is not None:
                result[key] = safe
    if "response_scope" not in result:
        safe = _identity(response_scope)
        if safe is not None:
            result["response_scope"] = safe
    return result


def _transport_error(value: Any, *, default_reason: str = "display_transport_error") -> dict:
    """Retain only the compact public display-error contract."""
    if not isinstance(value, dict):
        return {"reason": "malformed_display_error", "request_index": None}
    reason = _identity(value.get("reason")) or default_reason
    result = {"reason": reason[:96]}
    index = value.get("request_index")
    result["request_index"] = (index if isinstance(index, int)
                                and not isinstance(index, bool) and 0 <= index < 100000
                                else None)
    for key in ("memory_ref", "response_ref", "response_scope"):
        safe = _identity(value.get(key))
        if safe is not None:
            result[key] = safe
    return result


def _facts(snapshot: Any, owner_id: str) -> list[dict]:
    if not isinstance(snapshot, dict) or snapshot.get("owner_id") != owner_id:
        return []
    facts = snapshot.get("facts")
    if not isinstance(facts, list):
        return []
    return [fact for fact in facts if isinstance(fact, dict)
            and fact.get("kind") == "context"
            and fact.get("owner_id", owner_id) == owner_id]


def _source(fact: dict) -> dict:
    raw = fact.get("source")
    if not isinstance(raw, dict):
        return {}
    return {key: copy.deepcopy(value) for key, value in raw.items()
            if key in _SOURCE_FIELDS and isinstance(value, (str, int, float, bool, dict, list, type(None)))}


def _hidden(fact: dict) -> bool:
    status = fact.get("status", fact.get("lifecycle_status", "active"))
    if not isinstance(status, str) or status.strip().casefold() != "active":
        return True
    decisions = fact.get("parent_decision")
    if not isinstance(decisions, list):
        return True
    return any(isinstance(item, dict)
               and not item.get("undone_at")
               and str(item.get("decision_action") or "").casefold() == "hide"
               for item in decisions)


def _words(request: dict) -> tuple[dict, str | None]:
    if not isinstance(request, dict):
        return {}, "malformed_request"
    if any(key not in _REQUEST_FIELDS for key in request):
        return {}, "forged_display_identity"
    section = request.get("section")
    if not isinstance(section, str) or section not in _SECTIONS:
        return {}, "invalid_section"
    output: dict[str, Any] = {"section": section}
    for key in ("title", "child"):
        if key in request:
            value = request[key]
            if not isinstance(value, str) or len(value) > 512:
                return {}, "invalid_display_words"
            # These are optional labels. A blank title cannot invalidate a
            # source-backed policy or contact field in the same request.
            if value.strip():
                output[key] = value.strip()
    fields = request.get("fields", {})
    if fields is None or not isinstance(fields, dict):
        return {}, "invalid_display_fields"
    for key, value in fields.items():
        if not isinstance(key, str) or key not in _FIELDS:
            return {}, "invalid_display_field"
        if not isinstance(value, str) or not value.strip() or len(value) > 4096:
            return {}, "invalid_display_words"
    if fields:
        output["fields"] = {key: value.strip() for key, value in fields.items()}
    if not (any(key in output for key in ("title",)) or
            bool(set(output.get("fields", {})) & _CONTENT_FIELDS)):
        return {}, "display_words_required"
    return output, None


def _stale_source_day_words(words: dict, fact: dict, display_day: Any) -> bool:
    if not isinstance(display_day, str) or not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}", display_day):
        return False
    source = fact.get("source")
    if not isinstance(source, dict):
        return False
    source_day = str(source.get("source_timestamp") or "")[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", source_day) or source_day == display_day:
        return False
    fields = words.get("fields") or {}
    text = " ".join([str(words.get("title") or ""), *[
        value for value in fields.values() if isinstance(value, str)]])
    return bool(_SOURCE_DAY_WORDS.search(text))


def memory_context_binding_digest(marker: dict, rows: list[dict]) -> str:
    """Hash the complete server binding without trusting it as authentication.

    ``snapshot_digest`` is the frozen input provenance and may legitimately
    differ from the current memory manifest after an admission or update.
    This separate digest covers the exact owner, frozen provenance, readable
    rows, row mapping, and completeness state so a normal-route consumer can
    detect any alteration between binding and rendering.
    """
    material = {
        "schema_version": marker["schema_version"],
        "owner_id": marker["owner_id"],
        "snapshot_digest": marker["snapshot_digest"],
        "rows": rows,
        "marker_rows": marker["rows"],
        "error_count": marker["error_count"],
        "incomplete": marker["incomplete"],
    }
    encoded = json.dumps(material, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=True, allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _readable_fallback(words: dict) -> dict:
    """Keep valid writer wording while making both identity controls inert."""
    result = copy.deepcopy(words)
    result["_memory_context_identity_rejected"] = True
    return result


def _binding_marker(rows: list[dict], errors: list[dict], owner_id: str,
                    snapshot_digest: Any) -> dict:
    safe_owner = _identity(owner_id) or ""
    safe_digest = _identity(snapshot_digest) or ""
    bound_rows = []
    for index, row in enumerate(rows):
        item_id = _identity(row.get("item_id"))
        memory_ref = _identity(row.get("memory_ref"))
        revision = _revision(row.get("revision"))
        section = row.get("section")
        if item_id and memory_ref and revision is not None and section in _SECTIONS:
            bound_rows.append({"row_index": index, "section": section,
                               "item_id": item_id, "memory_ref": memory_ref,
                               "expected_revision": revision})
    marker = {"schema_version": 1, "owner_id": safe_owner,
              "snapshot_digest": safe_digest, "rows": bound_rows,
              "error_count": len(errors), "incomplete": bool(errors)}
    marker["binding_digest"] = memory_context_binding_digest(marker, rows)
    return marker


def _successes(memory: Any) -> list[dict]:
    values: list[dict] = []
    for container in (memory,):
        if not isinstance(container, dict):
            continue
        for bucket in ("applied", "reused"):
            values.extend(item for item in container.get(bucket) or []
                          if isinstance(item, dict))
        composition = container.get("composition")
        if isinstance(composition, dict):
            for bucket in ("applied", "reused"):
                values.extend(item for item in composition.get(bucket) or []
                              if isinstance(item, dict))
    return values


def _advances(memory: Any, memory_ref: str, application: Any) -> tuple[int | None, bool]:
    decision_keys = set()
    target_context_ids = set()
    if isinstance(application, dict):
        for item in application.get("decisions") or []:
            if isinstance(item, dict) and item.get("kind") == "context" and item.get("action") == "update":
                if item.get("memory_ref") == memory_ref:
                    key = _identity(item.get("decision_key"))
                    if key:
                        decision_keys.add(key)
                    context_id = _identity(item.get("item_id", item.get("context_id")))
                    if context_id:
                        target_context_ids.add(context_id)
        for chain in application.get("composition_chains") or []:
            if not isinstance(chain, dict):
                continue
            target = chain.get("target")
            if isinstance(target, dict) and target.get("memory_ref") == memory_ref:
                context_id = _identity(target.get("context_id"))
                if context_id:
                    target_context_ids.add(context_id)
                for step in chain.get("steps") or []:
                    if isinstance(step, dict):
                        key = _identity(step.get("decision_key"))
                        if key:
                            decision_keys.add(key)
    successes = [item for item in _successes(memory)
                 if item.get("decision_key") in decision_keys
                 and item.get("context_id", item.get("item_id")) in target_context_ids]
    successful_keys = {item.get("decision_key") for item in successes}
    if decision_keys and not decision_keys.issubset(successful_keys):
        return None, True
    rejected = []
    if isinstance(memory, dict):
        rejected.extend(item for item in memory.get("rejected") or [] if isinstance(item, dict))
        composition = memory.get("composition")
        if isinstance(composition, dict):
            rejected.extend(item for item in composition.get("rejected") or [] if isinstance(item, dict))
            if any((item.get("memory_ref") == memory_ref or
                    item.get("context_id") in target_context_ids)
                   for item in composition.get("remaining") or []
                   if isinstance(item, dict)):
                return None, True
    if any((item.get("memory_ref") == memory_ref or
            item.get("context_id") in target_context_ids or
            item.get("decision_key") in decision_keys)
           for item in rejected):
        return None, True
    revisions = [_revision(item.get("revision")) for item in successes]
    revisions = [value for value in revisions if value is not None]
    return (max(revisions) if revisions else None), False


def _binding_for(bindings: Any, scope: str, response_ref: str) -> dict | None:
    if not isinstance(bindings, dict):
        return None
    scoped = bindings.get(scope)
    if not isinstance(scoped, dict):
        return None
    value = scoped.get(response_ref)
    return value if isinstance(value, dict) else None


def _admission_success(memory: Any, application: Any, scope: str,
                       response_ref: str, decision_key: str,
                       context_id: str) -> dict | None:
    refs = application.get("admission_refs") if isinstance(application, dict) else None
    if not isinstance(refs, list) or not any(
            isinstance(ref, dict) and ref.get("decision_key") == decision_key
            and ref.get("context_id") == context_id
            for ref in refs):
        return None
    for item in _successes(memory):
        if (item.get("decision_key") == decision_key and
                item.get("context_id", item.get("item_id")) == context_id):
            return item
    return None


def bind_memory_context_display(
    requests: Any,
    original_snapshot: dict,
    application: dict,
    memory_accounting: dict,
    current_snapshot: dict,
    owner_id: str,
    *,
    bindings: Any = None,
    untrusted_rows: Any = None,
    response_scope: Any = None,
    transport_errors: Any = None,
    transport_conflicts: Any = None,
    snapshot_digest: Any = None,
    display_day: Any = None,
) -> dict:
    """Return only explicitly requested, currently valid context display rows."""
    del untrusted_rows  # deliberately never accepted as an input authority
    errors: list[dict] = []
    rows: list[dict] = []
    if transport_errors is not None:
        if isinstance(transport_errors, list):
            errors.extend(_transport_error(item) for item in transport_errors)
        else:
            errors.append(_transport_error(None, default_reason="invalid_display_error_container"))
    if transport_conflicts is not None:
        if isinstance(transport_conflicts, list):
            errors.extend(_transport_error(item, default_reason="conflicting_display_request")
                          for item in transport_conflicts)
        else:
            errors.append(_transport_error(None, default_reason="invalid_display_conflict_container"))
    if requests is None:
        incomplete = bool(errors)
        return {"rows": rows, "errors": errors, "incomplete": incomplete,
                "binding": _binding_marker(rows, errors, owner_id, snapshot_digest)}
    if not isinstance(requests, list):
        errors.append(_error("invalid_request_container", 0, response_scope=response_scope))
        return {"rows": rows, "errors": errors,
                "incomplete": True,
                "binding": _binding_marker(rows, errors, owner_id, snapshot_digest)}
    frozen = _facts(original_snapshot, owner_id)
    current = _facts(current_snapshot, owner_id)
    seen_identity: dict[tuple[str, str], tuple[dict, dict, int, dict]] = {}
    ambiguous_identity: set[tuple[str, str]] = set()
    for index, request in enumerate(requests):
        safe_words, word_error = _words(request)
        if word_error:
            errors.append(_error(word_error, index, request if isinstance(request, dict) else None,
                                 response_scope))
            continue
        has_existing = "memory_ref" in request and request.get("memory_ref") is not None
        # The coordinator stamps response_scope on every normalized request.
        # Only response_ref identifies the new-proposal form.
        has_new = "response_ref" in request
        if has_existing and has_new:
            errors.append(_error("identity_conflict", index, request))
            continue
        expected_ref = expected_revision = context_id = None
        if has_existing:
            expected_ref = _identity(request.get("memory_ref"))
            expected_revision = _revision(request.get("revision"))
            if expected_ref is None:
                errors.append(_error("unknown_identity", index, request))
                rows.append(_readable_fallback(safe_words))
                continue
            if expected_revision is None:
                errors.append(_error("invalid_revision", index, request))
                continue
            matches = [fact for fact in frozen if fact.get("memory_ref") == expected_ref]
            if len(matches) != 1:
                errors.append(_error("unknown_identity", index, request))
                rows.append(_readable_fallback(safe_words))
                continue
            frozen_fact = matches[0]
            if frozen_fact.get("revision") != expected_revision:
                errors.append(_error("stale_revision", index, request))
                continue
            context_id = _identity(frozen_fact.get("item_id"))
            if context_id is None:
                errors.append(_error("unknown_identity", index, request))
                rows.append(_readable_fallback(safe_words))
                continue
            advanced, partial = _advances(memory_accounting, expected_ref, application)
            if partial:
                errors.append(_error("partial_application", index, request))
                continue
            if advanced is not None:
                expected_revision = advanced
        elif has_new:
            response_ref = _identity(request.get("response_ref"))
            scope = _identity(request.get("response_scope")) or _identity(response_scope)
            if scope is None:
                errors.append(_error("unknown_identity", index, request))
                rows.append(_readable_fallback(safe_words))
                continue
            if response_ref is None or scope is None:
                errors.append(_error("unknown_identity", index, request, scope))
                rows.append(_readable_fallback(safe_words))
                continue
            binding = _binding_for(bindings, scope, response_ref)
            if binding is None:
                errors.append(_error("scope_mismatch", index, request, scope))
                rows.append(_readable_fallback(safe_words))
                continue
            context_id = _identity(binding.get("context_id"))
            decision_key = _identity(binding.get("decision_key"))
            if not context_id or not decision_key or binding.get("owner_id") != owner_id or binding.get("kind") != "context":
                errors.append(_error("unknown_identity", index, request, scope))
                rows.append(_readable_fallback(safe_words))
                continue
            receipt = _admission_success(
                memory_accounting, application, scope, response_ref, decision_key,
                context_id)
            if receipt is None:
                bound_facts = [fact for fact in current
                               if _identity(fact.get("item_id")) == context_id]
                reason = ("inactive_parent_state" if len(bound_facts) == 1
                          and _hidden(bound_facts[0]) else "admission_not_applied")
                errors.append(_error(reason, index, request, scope))
                continue
            expected_revision = _revision(receipt.get("revision", binding.get("revision")))
            if expected_revision is None:
                bound_facts = [fact for fact in current
                               if _identity(fact.get("item_id")) == context_id]
                reason = ("inactive_parent_state" if len(bound_facts) == 1
                          and _hidden(bound_facts[0]) else "invalid_receipt")
                errors.append(_error(reason, index, request, scope))
                continue
            expected_ref = None
        else:
            errors.append(_error("unknown_identity", index, request))
            rows.append(_readable_fallback(safe_words))
            continue
        matches = [fact for fact in current if
                   _identity(fact.get("item_id")) == context_id and
                   (expected_ref is None or fact.get("memory_ref") == expected_ref)]
        if len(matches) != 1:
            errors.append(_error("unknown_identity", index, request))
            continue
        fact = matches[0]
        if _hidden(fact):
            errors.append(_error("inactive_parent_state", index, request))
            continue
        if _revision(fact.get("revision")) != expected_revision:
            errors.append(_error("stale_revision", index, request))
            continue
        if _stale_source_day_words(safe_words, fact, display_day):
            errors.append(_error("stale_source_day_wording", index, request))
            continue
        identity_key = (owner_id, context_id)
        if identity_key in ambiguous_identity:
            errors.append(_error("conflicting_repeat", index, request,
                                 request.get("response_scope") or response_scope))
            continue
        prior = seen_identity.get(identity_key)
        if prior is not None:
            prior_row, prior_words, prior_index, prior_request = prior
            if prior_words != safe_words:
                if prior_row in rows:
                    rows.remove(prior_row)
                errors.append(_error("conflicting_repeat", prior_index, prior_request))
                errors.append(_error("conflicting_repeat", index, request))
                seen_identity.pop(identity_key, None)
                ambiguous_identity.add(identity_key)
                continue
            errors.append(_error("duplicate_display_request", index, request,
                                 request.get("response_scope") or response_scope))
            continue
        row = dict(safe_words)
        row.update({"item_id": context_id, "revision": expected_revision,
                    "source": _source(fact)})
        if expected_ref is not None:
            row["memory_ref"] = expected_ref
        else:
            row["memory_ref"] = fact.get("memory_ref")
        rows.append(row)
        seen_identity.setdefault(identity_key, (row, safe_words, index, request))
    incomplete = bool(errors)
    return {"rows": rows, "errors": errors, "incomplete": incomplete,
            "binding": _binding_marker(rows, errors, owner_id, snapshot_digest)}
