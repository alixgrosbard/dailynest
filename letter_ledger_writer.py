"""The sole semantic writer for the household source journal.

Code validates source identity and exact quotes. It never decides relevance,
chooses a child, fuzzily merges facts, or hides writer-approved information.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any, Dict, Iterable, List, Tuple

from letter_ledger_sources import SourceEnvelope, utc_iso


OPERATIONS = {
    "add_fact", "correct_field", "relate_fact", "merge_true_duplicate",
    "resolve_fact", "no_relevant_kid_fact", "defer_source",
}
PROMPT_VERSION = "household-journal-v1"
OP_SCHEMA_VERSION = "fact-graph-v1"


def _normal(value):
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def _stable(prefix, *parts):
    raw = "\x1f".join(str(part or "") for part in parts)
    return prefix + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def build_writer_prompt(sources: Iterable[SourceEnvelope], graph: Dict[str, Any],
                        prompt_version: str, schema_version: str):
    payload = {
        "prompt_version": prompt_version,
        "schema_version": schema_version,
        "contract": {
            "operations": sorted(OPERATIONS),
            "every_source_requires_decision": True,
            "exact_source_quotes_required_for_factual_fields": True,
            "writer_owns_relevance_identity_relationships_visibility": True,
            "schemas": {
                "add_fact": {
                    "operation": "add_fact", "source_ids": ["src_id"],
                    "evidence_quotes": {"title": "exact quote",
                                        "child": "exact quote when named",
                                        "date": "exact quote when dated",
                                        "time": "exact quote when timed",
                                        "location": "exact quote when located"},
                    "fact": {"fact_type": "event|action|change|requirement|context",
                             "title": "parent-facing title", "child": "name or null",
                             "fields": {}},
                    "occurrences": [{"date": "YYYY-MM-DD or null",
                                     "time": "HH:MM or null", "location": None,
                                     "recurrence_source_id": None}],
                },
                "correct_field": {
                    "operation": "correct_field", "source_ids": ["src_id"],
                    "fact_id": "fact_id", "occurrence_id": "optional exact occurrence",
                    "field": "title|child|date|time|location|other",
                    "value": "new value",
                    "evidence_quotes": {"field name": "exact quote"},
                },
                "relate_fact": {
                    "operation": "relate_fact", "source_ids": ["src_id"],
                    "from_fact_id": "fact_id", "from_occurrence_id": None,
                    "to_fact_id": "fact_id", "to_occurrence_id": "occurrence_id",
                    "relationship_type": "preparation|requirement|change|context",
                    "evidence_quotes": {"relationship": "exact quote"},
                },
                "merge_true_duplicate": {
                    "operation": "merge_true_duplicate", "source_ids": ["src_id"],
                    "fact_id": "alias fact", "merged_into": "surviving fact",
                    "evidence_quotes": {"merge": "exact quote"},
                },
                "resolve_fact": {"operation": "resolve_fact",
                                 "source_ids": ["src_id"], "fact_id": "fact_id",
                                 "evidence_quotes": {"resolution": "exact quote"}},
                "no_relevant_kid_fact": {
                    "operation": "no_relevant_kid_fact",
                    "source_ids": ["src_id"], "reason": "why",
                    "evidence_quotes": {}},
                "defer_source": {"operation": "defer_source",
                                 "source_ids": ["src_id"], "reason": "why",
                                 "evidence_quotes": {}},
            },
        },
        "sources": [source.to_record() for source in sources],
        "open_graph": graph,
    }
    return json.dumps(payload, sort_keys=True, default=str)


def request_writer_operations(sources, graph, *, client=None, model=None,
                              prompt_version=PROMPT_VERSION,
                              schema_version=OP_SCHEMA_VERSION):
    """Ask the existing 2.0 model client for one complete decision set."""
    from llm_client import make_client, response_text, resolve_model
    model = resolve_model(model or "claude-sonnet-4-6")
    client = client or make_client(timeout=300.0)
    contract = build_writer_prompt(sources, graph, prompt_version,
                                   schema_version)
    prompt = (
        "You are DailyNest's only editorial brain. Find every important "
        "kid-related fact, including school, childcare, activities, sports, "
        "arts, tutoring, camps, appointments, parties, deadlines, forms, "
        "payments, changes, cancellations, gear, and supplies. Do not optimize "
        "for brevity by deleting facts. Return JSON only as "
        "{\"decisions\":[...]}. Every source_id needs an explicit decision. "
        "Use exact quotes from its own source. Never infer a child. Relate prep "
        "to the exact occurrence. Merge only a proven true duplicate.\n\n" +
        contract)
    response = client.messages.create(
        model=model, max_tokens=12000,
        messages=[{"role": "user", "content": prompt}])
    raw = response_text(response).strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    data = json.loads(raw)
    decisions = data.get("decisions") if isinstance(data, dict) else None
    if not isinstance(decisions, list):
        raise RuntimeError("journal writer returned no complete decisions list")
    return decisions, {"model": model, "prompt_version": prompt_version,
                       "schema_version": schema_version,
                       "prompt_chars": len(prompt)}


def validate_writer_response(operations, sources: Iterable[SourceEnvelope]):
    source_map = {source.source_id: source for source in sources}
    valid, errors = [], []
    for raw in operations or []:
        operation = dict(raw or {})
        name = operation.get("operation")
        source_ids = operation.get("source_ids") or []
        if name not in OPERATIONS or not source_ids:
            errors.append({"operation": operation, "reason": "invalid contract"})
            continue
        if any(source_id not in source_map for source_id in source_ids):
            errors.append({"operation": operation, "reason": "unknown source"})
            continue
        combined = "\n".join(source_map[source_id].body for source_id in source_ids)
        quotes = operation.get("evidence_quotes") or {}
        invalid = []
        for field, quote in quotes.items():
            if quote and _normal(quote) not in _normal(combined):
                invalid.append(field)
        if name == "add_fact":
            fact = dict(operation.get("fact") or {})
            removed = []
            if not quotes.get("title") or "title" in invalid:
                errors.append({"operation": operation,
                               "reason": "fact title quote not found"})
                continue
            if fact.get("child") and (
                    not quotes.get("child") or "child" in invalid):
                fact["child"] = None
                removed.append("child")
            fields = dict(fact.get("fields") or {})
            for field, value in list(fields.items()):
                if value is not None and (
                        not quotes.get(field) or field in invalid):
                    fields.pop(field, None)
                    removed.append(field)
            fact["fields"] = fields
            operation["fact"] = fact
            occurrences = []
            for occurrence_value in operation.get("occurrences") or []:
                occurrence_value = dict(occurrence_value)
                for field in ("date", "time", "location"):
                    if occurrence_value.get(field) and (
                            not quotes.get(field) or field in invalid):
                        occurrence_value[field] = None
                        removed.append(field)
                occurrences.append(occurrence_value)
            operation["occurrences"] = occurrences
            quotes = {field: quote for field, quote in quotes.items()
                      if field not in removed and field not in invalid}
            operation["evidence_quotes"] = quotes
            operation["validation_removed_fields"] = sorted(set(removed))
            invalid = []
        required = {
            "correct_field": operation.get("field"),
            "relate_fact": "relationship",
            "merge_true_duplicate": "merge",
            "resolve_fact": "resolution",
        }.get(name)
        if required and not quotes.get(required):
            errors.append({"operation": operation,
                           "reason": f"missing {required} quote"})
            continue
        if invalid:
            errors.append({"operation": operation,
                           "reason": "quote not found",
                           "fields": invalid})
            continue
        valid.append(operation)
    return valid, errors


def _decision_id(operation, now, writer_model, prompt_version, schema_version):
    return _stable("dec_", utc_iso(now), writer_model, prompt_version,
                   schema_version, json.dumps(operation, sort_keys=True))


def _ensure_operation_ids(operation):
    operation = dict(operation)
    if operation.get("operation") == "add_fact":
        fact = operation.get("fact") or {}
        source_id = operation["source_ids"][0]
        fact_id = operation.get("fact_id") or _stable(
            "fact_", source_id, fact.get("fact_type"), fact.get("title"),
            fact.get("child"),
            json.dumps(operation.get("occurrences") or [], sort_keys=True))
        operation["fact_id"] = fact_id
        occurrences = []
        for value in operation.get("occurrences") or []:
            value = dict(value)
            value["occurrence_id"] = value.get("occurrence_id") or _stable(
                "occ_", fact_id, value.get("date"), value.get("time"),
                value.get("location"), source_id)
            occurrences.append(value)
        operation["occurrences"] = occurrences
    return operation


def _insert_decision(connection, decision_id, operation, now,
                     writer_model, prompt_version, schema_version):
    quotes = operation.get("evidence_quotes") or {}
    connection.execute("""
        INSERT OR IGNORE INTO decisions(
          decision_id, operation, writer_model, prompt_version, schema_version,
          source_ids, linked_fact_ids, linked_occurrence_ids, evidence_quotes,
          payload, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        decision_id, operation["operation"], writer_model, prompt_version,
        schema_version, json.dumps(operation.get("source_ids") or []),
        json.dumps([operation[key] for key in (
            "fact_id", "from_fact_id", "to_fact_id", "merged_into")
                    if operation.get(key)]),
        json.dumps(([operation[key] for key in (
            "occurrence_id", "from_occurrence_id", "to_occurrence_id")
                    if operation.get(key)] +
                   [item["occurrence_id"] for item in
                    operation.get("occurrences") or []
                    if item.get("occurrence_id")])),
        json.dumps(quotes, sort_keys=True), json.dumps(operation, sort_keys=True),
        utc_iso(now),
    ))
    for source_id in operation.get("source_ids") or []:
        connection.execute("""
            INSERT OR IGNORE INTO decision_sources(decision_id, source_id)
            VALUES (?, ?)
        """, (decision_id, source_id))


def _apply_add(connection, operation, decision_id, now):
    fact = operation.get("fact") or {}
    title = str(fact.get("title") or "").strip()
    if not title:
        raise ValueError("fact title required")
    source_ids = operation["source_ids"]
    fact_id = operation.get("fact_id") or _stable(
        "fact_", source_ids[0], fact.get("fact_type"), title,
        json.dumps(operation.get("occurrences") or [], sort_keys=True))
    fields = dict(fact.get("fields") or {})
    connection.execute("""
        INSERT INTO facts(fact_id, fact_type, title, child, visibility, fields,
                          source_ids, created_at, updated_at)
        VALUES (?, ?, ?, ?, 'show', ?, ?, ?, ?)
    """, (fact_id, fact.get("fact_type") or "context", title,
          fact.get("child") or None, json.dumps(fields, sort_keys=True),
          json.dumps(source_ids), utc_iso(now), utc_iso(now)))
    quotes = operation.get("evidence_quotes") or {}
    source_id = source_ids[0]
    for field_name, value in (("title", title), ("child", fact.get("child"))):
        if value and quotes.get(field_name):
            connection.execute("""
                INSERT INTO field_evidence(fact_id, field_name, value, prior_value,
                  source_id, quote, decision_id, created_at) VALUES (?, ?, ?, NULL, ?, ?, ?, ?)
            """, (fact_id, field_name, str(value), source_id,
                  quotes[field_name], decision_id, utc_iso(now)))
    for field_name, value in fields.items():
        if value is not None and quotes.get(field_name):
            connection.execute("""
                INSERT INTO field_evidence(fact_id, field_name, value, prior_value,
                  source_id, quote, decision_id, created_at) VALUES (?, ?, ?, NULL, ?, ?, ?, ?)
            """, (fact_id, field_name, str(value), source_id,
                  quotes[field_name], decision_id, utc_iso(now)))
    for occurrence in operation.get("occurrences") or []:
        occurrence_id = occurrence.get("occurrence_id") or _stable(
            "occ_", fact_id, occurrence.get("date"), occurrence.get("time"),
            occurrence.get("location"), source_id)
        connection.execute("""
            INSERT INTO occurrences(occurrence_id, fact_id, date, time, location,
              recurrence_source_id, source_ids) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (occurrence_id, fact_id, occurrence.get("date"), occurrence.get("time"),
              occurrence.get("location"), occurrence.get("recurrence_source_id"),
              json.dumps(source_ids)))
        for field_name in ("date", "time", "location"):
            value = occurrence.get(field_name)
            quote = quotes.get(field_name)
            if value and quote:
                connection.execute("""
                    INSERT INTO field_evidence(fact_id, field_name, value, prior_value,
                      source_id, quote, decision_id, created_at) VALUES (?, ?, ?, NULL, ?, ?, ?, ?)
                """, (fact_id, field_name, str(value), source_id, quote,
                      decision_id, utc_iso(now)))
    return fact_id


def _apply_correction(connection, operation, decision_id, now):
    fact_id = operation["fact_id"]
    field = operation["field"]
    value = operation.get("value")
    source_id = operation["source_ids"][0]
    quote = (operation.get("evidence_quotes") or {}).get(field)
    if field in {"date", "time", "location"}:
        occurrence_id = operation.get("occurrence_id")
        if occurrence_id:
            row = connection.execute(
                f"SELECT {field} value FROM occurrences WHERE occurrence_id=? AND fact_id=?",
                (occurrence_id, fact_id)).fetchone()
            connection.execute(
                f"UPDATE occurrences SET {field}=? WHERE occurrence_id=? AND fact_id=?",
                (value, occurrence_id, fact_id))
        else:
            row = connection.execute(
                f"SELECT {field} value FROM occurrences WHERE fact_id=? ORDER BY occurrence_id LIMIT 1",
                (fact_id,)).fetchone()
            connection.execute(
                f"UPDATE occurrences SET {field}=? WHERE occurrence_id=(SELECT occurrence_id FROM occurrences WHERE fact_id=? ORDER BY occurrence_id LIMIT 1)",
                (value, fact_id))
        prior = row["value"] if row else None
    elif field in {"title", "child", "visibility"}:
        row = connection.execute(
            f"SELECT {field} value FROM facts WHERE fact_id=?", (fact_id,)).fetchone()
        prior = row["value"] if row else None
        connection.execute(f"UPDATE facts SET {field}=?, updated_at=? WHERE fact_id=?",
                           (value, utc_iso(now), fact_id))
    else:
        row = connection.execute("SELECT fields FROM facts WHERE fact_id=?",
                                 (fact_id,)).fetchone()
        fields = json.loads(row["fields"] or "{}")
        prior = fields.get(field)
        fields[field] = value
        connection.execute("UPDATE facts SET fields=?, updated_at=? WHERE fact_id=?",
                           (json.dumps(fields, sort_keys=True), utc_iso(now), fact_id))
    connection.execute("""
        INSERT INTO field_evidence(fact_id, field_name, value, prior_value,
          source_id, quote, decision_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (fact_id, field, str(value) if value is not None else None,
          str(prior) if prior is not None else None, source_id, quote or "",
          decision_id, utc_iso(now)))
    _attach_sources(connection, fact_id, operation["source_ids"], now)


def _attach_sources(connection, fact_id, source_ids, now):
    row = connection.execute(
        "SELECT source_ids FROM facts WHERE fact_id=?", (fact_id,)).fetchone()
    if not row:
        raise ValueError("fact not found")
    values = list(json.loads(row["source_ids"] or "[]"))
    for source_id in source_ids:
        if source_id not in values:
            values.append(source_id)
    connection.execute("UPDATE facts SET source_ids=?, updated_at=? WHERE fact_id=?",
                       (json.dumps(values), utc_iso(now), fact_id))


def _apply_relation(connection, operation, decision_id):
    for key in ("from_fact_id", "to_fact_id"):
        if not connection.execute(
                "SELECT 1 FROM facts WHERE fact_id=?", (operation[key],)).fetchone():
            raise ValueError(f"unknown {key}")
    for occurrence_key, fact_key in (
            ("from_occurrence_id", "from_fact_id"),
            ("to_occurrence_id", "to_fact_id")):
        occurrence_id = operation.get(occurrence_key)
        if occurrence_id and not connection.execute(
                "SELECT 1 FROM occurrences WHERE occurrence_id=? AND fact_id=?",
                (occurrence_id, operation[fact_key])).fetchone():
            raise ValueError(f"{occurrence_key} does not belong to {fact_key}")
    relationship_id = operation.get("relationship_id") or _stable(
        "rel_", operation.get("from_fact_id"), operation.get("from_occurrence_id"),
        operation.get("to_fact_id"), operation.get("to_occurrence_id"),
        operation.get("relationship_type"))
    connection.execute("""
        INSERT OR REPLACE INTO relationships(relationship_id, from_fact_id,
          from_occurrence_id, to_fact_id, to_occurrence_id, relationship_type,
          source_ids) VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (relationship_id, operation["from_fact_id"],
          operation.get("from_occurrence_id"), operation["to_fact_id"],
          operation.get("to_occurrence_id"), operation["relationship_type"],
          json.dumps(operation["source_ids"])))


def _apply_merge(connection, operation, decision_id, now):
    alias = operation["fact_id"]
    target = operation["merged_into"]
    if alias == target:
        raise ValueError("fact cannot merge into itself")
    for fact_id in (alias, target):
        if not connection.execute(
                "SELECT 1 FROM facts WHERE fact_id=?", (fact_id,)).fetchone():
            raise ValueError("merge fact not found")
    connection.execute("""
        INSERT INTO fact_aliases(alias_fact_id, merged_into, decision_id, created_at)
        VALUES (?, ?, ?, ?)
    """, (alias, target, decision_id, utc_iso(now)))
    connection.execute("UPDATE facts SET visibility='resolved', updated_at=? WHERE fact_id=?",
                       (utc_iso(now), alias))
    _attach_sources(connection, alias, operation["source_ids"], now)
    _attach_sources(connection, target, operation["source_ids"], now)


def apply_writer_response(journal, operations, batch_sources, now,
                          writer_model, prompt_version, schema_version):
    valid, errors = validate_writer_response(operations, batch_sources)
    source_map = {source.source_id: source for source in batch_sources}
    accounted = set()
    failed_sources = {
        source_id
        for error in errors
        for source_id in ((error.get("operation") or {}).get("source_ids") or [])
    }
    applied = 0
    for operation in valid:
        operation = _ensure_operation_ids(operation)
        decision_id = _decision_id(operation, now, writer_model,
                                   prompt_version, schema_version)
        existing = journal.connection.execute(
            "SELECT 1 FROM decisions WHERE decision_id=?", (decision_id,)).fetchone()
        if existing:
            for source_id in operation["source_ids"]:
                journal.finish_source(source_id, decision_id)
                accounted.add(source_id)
            continue
        try:
            with journal.connection:
                _insert_decision(journal.connection, decision_id, operation, now,
                                 writer_model, prompt_version, schema_version)
                name = operation["operation"]
                if name == "add_fact":
                    _apply_add(journal.connection, operation, decision_id, now)
                elif name == "correct_field":
                    _apply_correction(journal.connection, operation, decision_id, now)
                elif name == "relate_fact":
                    _apply_relation(journal.connection, operation, decision_id)
                elif name == "merge_true_duplicate":
                    _apply_merge(journal.connection, operation, decision_id, now)
                elif name == "resolve_fact":
                    cursor = journal.connection.execute(
                        "UPDATE facts SET visibility='resolved', updated_at=? WHERE fact_id=?",
                        (utc_iso(now), operation["fact_id"]))
                    if not cursor.rowcount:
                        raise ValueError("resolve fact not found")
                    _attach_sources(journal.connection, operation["fact_id"],
                                    operation["source_ids"], now)
                for source_id in operation["source_ids"]:
                    journal.connection.execute("""
                        UPDATE source_queue SET status='completed', completed_at=?,
                          decision_id=? WHERE source_id=?
                    """, (utc_iso(now), decision_id, source_id))
                    accounted.add(source_id)
            applied += 1
        except (KeyError, ValueError, TypeError) as error:
            errors.append({"operation": operation,
                           "reason": f"apply failed: {error}"})
            failed_sources.update(operation.get("source_ids") or [])
    # A source is never consumed merely because it appeared in a prompt.
    # Deferred sources and unmentioned sources return to pending.
    for operation in valid:
        if operation["operation"] == "defer_source":
            for source_id in operation["source_ids"]:
                journal.requeue_source(source_id)
                accounted.discard(source_id)
    for source_id in source_map:
        if source_id in failed_sources:
            journal.requeue_source(source_id)
            accounted.discard(source_id)
        elif source_id not in accounted and journal.queue_status(source_id) == "claimed":
            journal.release_source(source_id)
    return {"applied": applied, "rejected": len(errors), "errors": errors}


def replay_no_fact_decisions(journal, prompt_version, schema_version):
    rows = journal.connection.execute("""
        SELECT ds.source_id FROM decision_sources ds
        JOIN decisions d ON d.decision_id=ds.decision_id
        WHERE d.operation='no_relevant_kid_fact'
          AND (d.prompt_version<>? OR d.schema_version<>?)
          AND d.rowid=(
            SELECT MAX(d2.rowid) FROM decision_sources ds2
            JOIN decisions d2 ON d2.decision_id=ds2.decision_id
            WHERE ds2.source_id=ds.source_id)
    """, (prompt_version, schema_version))
    source_ids = {row["source_id"] for row in rows}
    for source_id in source_ids:
        journal.requeue_source(source_id)
    return len(source_ids)
