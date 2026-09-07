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
        },
        "sources": [source.to_record() for source in sources],
        "open_graph": graph,
    }
    return json.dumps(payload, sort_keys=True, default=str)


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
        if (name == "add_fact" and (operation.get("fact") or {}).get("child")
                and not quotes.get("child")):
            fact = dict(operation.get("fact") or {})
            fact["child"] = None
            operation["fact"] = fact
        invalid = []
        for field, quote in quotes.items():
            if quote and _normal(quote) not in _normal(combined):
                invalid.append(field)
        if "child" in invalid and name == "add_fact":
            # Unsupported attribution is removed, never replaced and never used
            # as a reason to discard the otherwise evidenced fact.
            fact = dict(operation.get("fact") or {})
            fact["child"] = None
            operation["fact"] = fact
            quotes = dict(quotes)
            quotes.pop("child", None)
            operation["evidence_quotes"] = quotes
            invalid.remove("child")
        if invalid:
            errors.append({"operation": operation,
                           "reason": "quote not found",
                           "fields": invalid})
            continue
        valid.append(operation)
    return valid, errors


def _decision_id(operation, now):
    return _stable("dec_", utc_iso(now), json.dumps(operation, sort_keys=True))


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
        json.dumps([value for key, value in operation.items()
                    if key.endswith("fact_id") and value]),
        json.dumps([value for key, value in operation.items()
                    if key.endswith("occurrence_id") and value]),
        json.dumps(quotes, sort_keys=True), json.dumps(operation, sort_keys=True),
        utc_iso(now),
    ))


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


def _apply_relation(connection, operation, decision_id):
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
    connection.execute("""
        INSERT INTO fact_aliases(alias_fact_id, merged_into, decision_id, created_at)
        VALUES (?, ?, ?, ?)
    """, (alias, target, decision_id, utc_iso(now)))
    connection.execute("UPDATE facts SET visibility='resolved', updated_at=? WHERE fact_id=?",
                       (utc_iso(now), alias))


def apply_writer_response(journal, operations, batch_sources, now,
                          writer_model, prompt_version, schema_version):
    valid, errors = validate_writer_response(operations, batch_sources)
    source_map = {source.source_id: source for source in batch_sources}
    accounted = set()
    applied = 0
    for operation in valid:
        decision_id = _decision_id(operation, now)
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
                    journal.connection.execute(
                        "UPDATE facts SET visibility='resolved', updated_at=? WHERE fact_id=?",
                        (utc_iso(now), operation["fact_id"]))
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
    # A source is never consumed merely because it appeared in a prompt.
    # Deferred sources and unmentioned sources return to pending.
    for operation in valid:
        if operation["operation"] == "defer_source":
            for source_id in operation["source_ids"]:
                journal.requeue_source(source_id)
                accounted.discard(source_id)
    for source_id in source_map:
        if source_id not in accounted and journal.queue_status(source_id) == "claimed":
            journal.release_source(source_id)
    return {"applied": applied, "rejected": len(errors), "errors": errors}


def replay_no_fact_decisions(journal, prompt_version, schema_version):
    rows = journal.connection.execute("""
        SELECT d.source_ids FROM decisions d
        WHERE d.operation='no_relevant_kid_fact'
          AND (d.prompt_version<>? OR d.schema_version<>?)
    """, (prompt_version, schema_version))
    source_ids = set()
    for row in rows:
        source_ids.update(json.loads(row["source_ids"] or "[]"))
    for source_id in source_ids:
        journal.requeue_source(source_id)
    return len(source_ids)
