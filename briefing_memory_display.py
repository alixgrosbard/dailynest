"""Bind writer-selected context words to owner-scoped memory facts.

The writer chooses words and a display section.  This module is the narrow
server boundary that gives those words a durable identity after the frozen
memory application has completed.  It deliberately does not discover facts,
perform persistence, or manufacture identity from provider output.
"""

from __future__ import annotations

import copy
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
    "section", "memory_ref", "revision", "response_ref",
    "title", "child", "fields",
})


def _identity(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if value and _IDENTITY.fullmatch(value) else None


def _revision(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _error(reason: str, index: int, request: dict | None = None) -> dict:
    result = {"reason": reason, "request_index": index}
    if isinstance(request, dict):
        for key in ("memory_ref", "response_scope", "response_ref"):
            safe = _identity(request.get(key))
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
    if request.get("section") not in _SECTIONS:
        return {}, "invalid_section"
    output: dict[str, Any] = {"section": request["section"]}
    for key in ("title", "child"):
        if key in request:
            value = request[key]
            if not isinstance(value, str) or not value.strip() or len(value) > 512:
                return {}, "invalid_display_words"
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
    if isinstance(application, dict):
        for item in application.get("decisions") or []:
            if isinstance(item, dict) and item.get("kind") == "context" and item.get("action") == "update":
                if item.get("memory_ref") == memory_ref:
                    key = _identity(item.get("decision_key"))
                    if key:
                        decision_keys.add(key)
        for chain in application.get("composition_chains") or []:
            if not isinstance(chain, dict):
                continue
            target = chain.get("target")
            if isinstance(target, dict) and target.get("memory_ref") == memory_ref:
                for step in chain.get("steps") or []:
                    if isinstance(step, dict):
                        key = _identity(step.get("decision_key"))
                        if key:
                            decision_keys.add(key)
    successes = [item for item in _successes(memory)
                 if item.get("decision_key") in decision_keys]
    rejected = []
    if isinstance(memory, dict):
        rejected.extend(item for item in memory.get("rejected") or [] if isinstance(item, dict))
        composition = memory.get("composition")
        if isinstance(composition, dict):
            rejected.extend(item for item in composition.get("rejected") or [] if isinstance(item, dict))
            if any(item.get("memory_ref") == memory_ref for item in composition.get("remaining") or []
                   if isinstance(item, dict)):
                return None, True
    if any(item.get("memory_ref") == memory_ref for item in rejected):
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
            and ref.get("response_scope") == scope
            and ref.get("response_ref") == response_ref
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
) -> dict:
    """Return only explicitly requested, currently valid context display rows."""
    del untrusted_rows  # deliberately never accepted as an input authority
    errors: list[dict] = []
    rows: list[dict] = []
    if requests is None:
        return {"rows": rows, "errors": errors, "incomplete": False}
    if not isinstance(requests, list):
        return {"rows": rows, "errors": [_error("invalid_request_container", 0)],
                "incomplete": True}
    frozen = _facts(original_snapshot, owner_id)
    current = _facts(current_snapshot, owner_id)
    seen_identity: dict[tuple[str, str], tuple[dict, dict, int, dict]] = {}
    for index, request in enumerate(requests):
        safe_words, word_error = _words(request)
        if word_error:
            errors.append(_error(word_error, index, request if isinstance(request, dict) else None))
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
                continue
            if expected_revision is None:
                errors.append(_error("invalid_revision", index, request))
                continue
            matches = [fact for fact in frozen if fact.get("memory_ref") == expected_ref]
            if len(matches) != 1:
                errors.append(_error("unknown_identity", index, request))
                continue
            frozen_fact = matches[0]
            if frozen_fact.get("revision") != expected_revision:
                errors.append(_error("stale_revision", index, request))
                continue
            context_id = _identity(frozen_fact.get("item_id"))
            advanced, partial = _advances(memory_accounting, expected_ref, application)
            if partial:
                errors.append(_error("partial_application", index, request))
                continue
            if advanced is not None:
                expected_revision = advanced
        elif has_new:
            response_ref = _identity(request.get("response_ref"))
            scope = _identity(response_scope)
            if response_ref is None or scope is None:
                errors.append(_error("unknown_identity", index, request))
                continue
            binding = _binding_for(bindings, scope, response_ref)
            if binding is None:
                errors.append(_error("scope_mismatch", index, request))
                continue
            context_id = _identity(binding.get("context_id"))
            decision_key = _identity(binding.get("decision_key"))
            if not context_id or not decision_key or binding.get("owner_id") != owner_id or binding.get("kind") != "context":
                errors.append(_error("unknown_identity", index, request))
                continue
            receipt = _admission_success(
                memory_accounting, application, scope, response_ref, decision_key,
                context_id)
            if receipt is None:
                errors.append(_error("admission_not_applied", index, request))
                continue
            expected_revision = _revision(receipt.get("revision", binding.get("revision")))
            if expected_revision is None:
                errors.append(_error("invalid_receipt", index, request))
                continue
            expected_ref = None
        else:
            errors.append(_error("unknown_identity", index, request))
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
        identity_key = (("existing", expected_ref) if expected_ref is not None else
                        ("new", f"{scope}\x1f{response_ref}"))
        prior = seen_identity.get(identity_key)
        if prior is not None:
            prior_row, prior_words, prior_index, prior_request = prior
            if prior_words != safe_words:
                if prior_row in rows:
                    rows.remove(prior_row)
                errors.append(_error("conflicting_repeat", prior_index, prior_request))
                errors.append(_error("conflicting_repeat", index, request))
                seen_identity.pop(identity_key, None)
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
    return {"rows": rows, "errors": errors, "incomplete": bool(errors)}
