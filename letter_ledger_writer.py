"""The sole semantic writer for the household source journal.

Code validates source identity and exact quotes. It never decides relevance,
chooses a child, fuzzily merges facts, or hides writer-approved information.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import re
import sqlite3
from typing import Any, Dict, Iterable, List, Tuple

from letter_ledger_sources import SourceEnvelope, parse_utc, utc_iso


OPERATIONS = {
    "add_fact", "correct_field", "relate_fact", "merge_true_duplicate",
    "resolve_fact", "no_relevant_kid_fact", "defer_source",
    "add_occurrence", "cancel_occurrence",
}
PROMPT_VERSION = "household-journal-v2"
OP_SCHEMA_VERSION = "fact-graph-v2"
MAX_WRITER_PROMPT_CHARS = 180_000


class WriterResponseError(RuntimeError):
    def __init__(self, message, *, prompt="", raw_response="", model="",
                 prompt_version="", schema_version=""):
        super().__init__(message)
        self.audit = {"prompt": prompt, "raw_response": raw_response,
                      "model": model, "prompt_version": prompt_version,
                      "schema_version": schema_version}


def _normal(value):
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def _stable(prefix, *parts):
    raw = "\x1f".join(str(part or "") for part in parts)
    return prefix + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _quote_record(raw, source_ids):
    if isinstance(raw, dict):
        return {**raw, "source_id": str(raw.get("source_id") or ""),
                "quote": str(raw.get("quote") or "")}
    if len(source_ids) == 1:
        return {"source_id": source_ids[0], "quote": str(raw or "")}
    return {"source_id": "", "quote": str(raw or "")}


def _quote_text(quotes, field):
    value = quotes.get(field)
    return str(value.get("quote") or "") if isinstance(value, dict) else str(value or "")


def _quote_source(quotes, field, source_ids):
    value = quotes.get(field)
    if isinstance(value, dict):
        return str(value.get("source_id") or "")
    return source_ids[0] if len(source_ids) == 1 else ""


_STOP = {"a", "an", "and", "at", "for", "in", "of", "on", "the", "to"}


def _tokens(value):
    return {token for token in re.findall(r"[a-z0-9]+", _normal(value))
            if len(token) > 1 and token not in _STOP}


def _value_supported(field, value, quote):
    if value in (None, ""):
        return True
    quote_norm = _normal(quote)
    value_norm = _normal(value)
    if value_norm and value_norm in quote_norm:
        return True
    if field == "date" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value_norm):
        parsed = datetime.strptime(value_norm, "%Y-%m-%d")
        forms = {parsed.strftime("%B %-d").casefold(),
                 parsed.strftime("%b %-d").casefold(),
                 f"{parsed.month}/{parsed.day}", f"{parsed.month}-{parsed.day}"}
        return any(form in quote_norm for form in forms)
    if field == "time" and re.fullmatch(r"\d{2}:\d{2}", value_norm):
        parsed = datetime.strptime(value_norm, "%H:%M")
        forms = {parsed.strftime("%-I:%M %p").casefold(),
                 parsed.strftime("%-I %p").casefold(), value_norm}
        return any(form in quote_norm for form in forms)
    wanted = _tokens(value)
    present = _tokens(quote)
    if not wanted:
        return False
    required = 1 if field in {"child", "location"} else max(1, (len(wanted) + 1) // 2)
    return len(wanted & present) >= required


def build_writer_prompt(sources: Iterable[SourceEnvelope], graph: Dict[str, Any],
                        prompt_version: str, schema_version: str):
    open_fact_ids = {fact["fact_id"] for fact in graph.get("facts") or []
                     if fact.get("visibility") == "show"}
    open_graph = {
        "facts": [fact for fact in graph.get("facts") or []
                  if fact.get("fact_id") in open_fact_ids],
        "occurrences": [item for item in graph.get("occurrences") or []
                        if item.get("fact_id") in open_fact_ids],
        "relationships": [item for item in graph.get("relationships") or []
                          if item.get("from_fact_id") in open_fact_ids or
                          item.get("to_fact_id") in open_fact_ids],
        "aliases": graph.get("aliases") or [],
    }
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
                    "temp_id": "temporary response-local id",
                    "source_complete": True,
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
                    "source_complete": True,
                },
                "add_occurrence": {
                    "operation": "add_occurrence", "source_ids": ["src_id"],
                    "fact_id": "fact_id or $temporary-id",
                    "occurrence": {"date": "YYYY-MM-DD", "time": "HH:MM",
                                   "location": None, "recurrence_rule": None,
                                   "recurrence_end": None, "exception_of": None},
                    "evidence_quotes": {"date": "exact quote"},
                    "source_complete": True,
                },
                "cancel_occurrence": {
                    "operation": "cancel_occurrence", "source_ids": ["src_id"],
                    "fact_id": "fact_id", "occurrence_id": "exact occurrence",
                    "evidence_quotes": {"cancellation": "exact quote"},
                    "source_complete": True,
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
        "household_context": graph.get("household_context") or {},
        "open_graph": open_graph,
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
    if len(contract) > MAX_WRITER_PROMPT_CHARS:
        raise RuntimeError("journal writer batch exceeds prompt budget")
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
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as error:
        raise WriterResponseError(
            "journal writer returned malformed JSON", prompt=prompt,
            raw_response=raw, model=model, prompt_version=prompt_version,
            schema_version=schema_version) from error
    decisions = data.get("decisions") if isinstance(data, dict) else None
    if not isinstance(decisions, list):
        raise WriterResponseError(
            "journal writer returned no complete decisions list", prompt=prompt,
            raw_response=raw, model=model, prompt_version=prompt_version,
            schema_version=schema_version)
    return decisions, {"model": model, "prompt_version": prompt_version,
                       "schema_version": schema_version,
                       "prompt_chars": len(prompt), "response_chars": len(raw),
                       "_audit_prompt": prompt, "_audit_response": raw}


def validate_writer_response(operations, sources: Iterable[SourceEnvelope],
                             household_context=None):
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
        quotes = {
            field: _quote_record(value, source_ids)
            for field, value in (operation.get("evidence_quotes") or {}).items()
        }
        operation["evidence_quotes"] = quotes
        invalid = []
        for field, record in quotes.items():
            source = source_map.get(record["source_id"])
            if (not source or not record["quote"] or
                    _normal(record["quote"]) not in _normal(source.body)):
                invalid.append(field)
        if name == "add_fact":
            fact = dict(operation.get("fact") or {})
            removed = []
            if not _quote_text(quotes, "title") or "title" in invalid:
                errors.append({"operation": operation,
                               "reason": "fact title quote not found"})
                continue
            if fact.get("child") and (
                    not _quote_text(quotes, "child") or "child" in invalid):
                fact["child"] = None
                removed.append("child")
            fields = dict(fact.get("fields") or {})
            for field, value in list(fields.items()):
                if value is not None and (
                        not _quote_text(quotes, field) or field in invalid):
                    fields.pop(field, None)
                    removed.append(field)
            fact["fields"] = fields
            operation["fact"] = fact
            occurrences = []
            for occurrence_value in operation.get("occurrences") or []:
                occurrence_value = dict(occurrence_value)
                own_quotes = {
                    field: _quote_record(value, source_ids)
                    for field, value in (occurrence_value.pop(
                        "evidence_quotes", {}) or {}).items()
                }
                occurrence_quotes = {}
                for field in ("date", "time", "location"):
                    record = own_quotes.get(field) or quotes.get(field)
                    if record:
                        occurrence_quotes[field] = record
                    source = source_map.get(record["source_id"]) if record else None
                    invalid_quote = (not record or not source or
                                     not record["quote"] or
                                     _normal(record["quote"]) not in
                                     _normal(source.body))
                    if occurrence_value.get(field) and (
                            invalid_quote or not _value_supported(
                                field, occurrence_value.get(field),
                                record.get("quote") if record else "")):
                        occurrence_value[field] = None
                        removed.append(field)
                occurrence_value["evidence_quotes"] = occurrence_quotes
                occurrences.append(occurrence_value)
            operation["occurrences"] = occurrences
            claims = {"title": fact.get("title"), "child": fact.get("child"),
                      **fields}
            unsupported = [
                field for field, value in claims.items()
                if value not in (None, "") and
                not _value_supported(field, value, _quote_text(quotes, field))
            ]
            if "child" in unsupported:
                record = quotes.get("child") or {}
                children = (household_context or {}).get("children") or []
                if record.get("basis") == "unique_grade_match":
                    quote_normal = _normal(record.get("quote"))
                    matches = []
                    for child in children:
                        grade = re.sub(r"[^a-z0-9]", "", _normal(
                            child.get("grade")))
                        if grade and re.search(
                                rf"\b{re.escape(grade)}(?:st|nd|rd|th)?\b",
                                quote_normal):
                            matches.append(child)
                    if (len(matches) == 1 and
                            _normal(matches[0].get("name")) ==
                            _normal(fact.get("child"))):
                        unsupported.remove("child")
            if unsupported:
                errors.append({
                    "operation": operation,
                    "reason": "submitted value not supported by quote",
                    "fields": sorted(set(unsupported)),
                })
                continue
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
            "cancel_occurrence": "cancellation",
        }.get(name)
        if required and not _quote_text(quotes, required):
            errors.append({"operation": operation,
                           "reason": f"missing {required} quote"})
            continue
        if invalid:
            errors.append({"operation": operation,
                           "reason": "quote not found",
                           "fields": invalid})
            continue
        if name == "add_occurrence":
            occurrence = operation.get("occurrence") or {}
            unsupported = [field for field in ("date", "time", "location")
                           if occurrence.get(field) not in (None, "") and
                           not _value_supported(field, occurrence.get(field),
                                                _quote_text(quotes, field))]
            if unsupported:
                errors.append({"operation": operation,
                               "reason": "submitted value not supported by quote",
                               "fields": unsupported})
                continue
        valid.append(operation)
    return valid, errors


def _decision_id(operation, now, writer_model, prompt_version, schema_version):
    return _stable("dec_", writer_model, prompt_version,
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


def _resolve_temporary_ids(operations):
    prepared = [_ensure_operation_ids(operation) for operation in operations or []]
    references = {}
    for operation in prepared:
        temp_id = str(operation.get("temp_id") or "").strip()
        if not temp_id or operation.get("operation") != "add_fact":
            continue
        if temp_id in references:
            raise ValueError("duplicate temporary id")
        references[temp_id] = operation["fact_id"]
        for index, occurrence in enumerate(operation.get("occurrences") or []):
            references[f"{temp_id}:{index}"] = occurrence["occurrence_id"]
    for operation in prepared:
        for key in ("fact_id", "from_fact_id", "to_fact_id", "merged_into",
                    "occurrence_id", "from_occurrence_id", "to_occurrence_id"):
            value = operation.get(key)
            if isinstance(value, str) and value.startswith("$"):
                resolved = references.get(value[1:])
                if not resolved:
                    raise ValueError(f"unknown temporary reference {value}")
                operation[key] = resolved
    return prepared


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
    existing = connection.execute(
        "SELECT fact_type, title, child, fields FROM facts WHERE fact_id=?",
        (fact_id,)).fetchone()
    if existing:
        expected = (fact.get("fact_type") or "context", title,
                    fact.get("child") or None, json.dumps(fields, sort_keys=True))
        actual = (existing["fact_type"], existing["title"], existing["child"],
                  existing["fields"])
        if actual != expected:
            raise ValueError("conflicting reuse of fact_id")
        return fact_id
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
        quote = _quote_text(quotes, field_name)
        evidence_source_id = _quote_source(quotes, field_name, source_ids)
        if value and quote and evidence_source_id:
            connection.execute("""
                INSERT INTO field_evidence(fact_id, field_name, value, prior_value,
                  source_id, quote, decision_id, created_at) VALUES (?, ?, ?, NULL, ?, ?, ?, ?)
            """, (fact_id, field_name, str(value), evidence_source_id,
                  quote, decision_id, utc_iso(now)))
    for field_name, value in fields.items():
        quote = _quote_text(quotes, field_name)
        evidence_source_id = _quote_source(quotes, field_name, source_ids)
        if value is not None and quote and evidence_source_id:
            connection.execute("""
                INSERT INTO field_evidence(fact_id, field_name, value, prior_value,
                  source_id, quote, decision_id, created_at) VALUES (?, ?, ?, NULL, ?, ?, ?, ?)
            """, (fact_id, field_name, str(value), evidence_source_id,
                  quote, decision_id, utc_iso(now)))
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
            occurrence_quotes = occurrence.get("evidence_quotes") or quotes
            quote = _quote_text(occurrence_quotes, field_name)
            evidence_source_id = _quote_source(
                occurrence_quotes, field_name, source_ids)
            if value and quote and evidence_source_id:
                connection.execute("""
                    INSERT INTO field_evidence(fact_id, field_name, value, prior_value,
                      source_id, quote, decision_id, created_at, occurrence_id)
                    VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?)
                """, (fact_id, field_name, str(value), evidence_source_id, quote,
                      decision_id, utc_iso(now), occurrence_id))
    return fact_id


def _apply_correction(connection, operation, decision_id, now):
    fact_id = operation["fact_id"]
    field = operation["field"]
    value = operation.get("value")
    quotes = operation.get("evidence_quotes") or {}
    source_id = _quote_source(quotes, field, operation["source_ids"])
    quote = _quote_text(quotes, field)
    if not source_id:
        raise ValueError("field evidence source required")
    incoming = connection.execute(
        "SELECT observed_at FROM source_records WHERE source_id=?",
        (source_id,)).fetchone()
    latest = connection.execute("""
        SELECT s.observed_at FROM field_evidence e
        JOIN source_records s ON s.source_id=e.source_id
        WHERE e.fact_id=? AND e.field_name=?
          AND ((e.occurrence_id IS NULL AND ? IS NULL) OR e.occurrence_id=?)
        ORDER BY s.observed_at DESC, e.evidence_id DESC LIMIT 1
    """, (fact_id, field, operation.get("occurrence_id"),
          operation.get("occurrence_id"))).fetchone()
    if (incoming and latest and parse_utc(incoming["observed_at"]) <
            parse_utc(latest["observed_at"])):
        raise ValueError("older source cannot overwrite newer evidence")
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
            count = connection.execute(
                "SELECT COUNT(*) n FROM occurrences WHERE fact_id=?",
                (fact_id,)).fetchone()["n"]
            if count != 1:
                raise ValueError("explicit occurrence_id required")
            row = connection.execute(
                f"SELECT {field} value FROM occurrences WHERE fact_id=? ORDER BY occurrence_id LIMIT 1",
                (fact_id,)).fetchone()
            connection.execute(
                f"UPDATE occurrences SET {field}=? WHERE occurrence_id=(SELECT occurrence_id FROM occurrences WHERE fact_id=? ORDER BY occurrence_id LIMIT 1)",
                (value, fact_id))
        if not row:
            raise ValueError("occurrence not found")
        prior = row["value"]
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
          source_id, quote, decision_id, created_at, occurrence_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (fact_id, field, str(value) if value is not None else None,
          str(prior) if prior is not None else None, source_id, quote or "",
          decision_id, utc_iso(now), operation.get("occurrence_id")))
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


def _apply_add_occurrence(connection, operation, decision_id, now):
    fact_id = operation["fact_id"]
    if not connection.execute(
            "SELECT 1 FROM facts WHERE fact_id=?", (fact_id,)).fetchone():
        raise ValueError("fact not found")
    value = dict(operation.get("occurrence") or {})
    occurrence_id = value.get("occurrence_id") or _stable(
        "occ_", fact_id, value.get("date"), value.get("time"),
        value.get("location"), operation["source_ids"][0])
    connection.execute("""
        INSERT OR IGNORE INTO occurrences(
          occurrence_id, fact_id, date, time, location, recurrence_source_id,
          source_ids, status, recurrence_rule, recurrence_end, exception_of)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (occurrence_id, fact_id, value.get("date"), value.get("time"),
          value.get("location"), value.get("recurrence_source_id"),
          json.dumps(operation["source_ids"]), value.get("status") or "active",
          value.get("recurrence_rule"), value.get("recurrence_end"),
          value.get("exception_of")))
    _attach_sources(connection, fact_id, operation["source_ids"], now)


def _apply_cancel_occurrence(connection, operation, decision_id, now):
    cursor = connection.execute("""
        UPDATE occurrences SET status='cancelled'
        WHERE occurrence_id=? AND fact_id=?
    """, (operation["occurrence_id"], operation["fact_id"]))
    if not cursor.rowcount:
        raise ValueError("occurrence not found")
    _attach_sources(connection, operation["fact_id"], operation["source_ids"], now)


def _apply_merge(connection, operation, decision_id, now):
    alias = operation["fact_id"]
    target = operation["merged_into"]
    if alias == target:
        raise ValueError("fact cannot merge into itself")
    for fact_id in (alias, target):
        if not connection.execute(
                "SELECT 1 FROM facts WHERE fact_id=?", (fact_id,)).fetchone():
            raise ValueError("merge fact not found")
    cursor = target
    seen = set()
    while cursor and cursor not in seen:
        if cursor == alias:
            raise ValueError("merge would create alias cycle")
        seen.add(cursor)
        row = connection.execute(
            "SELECT merged_into FROM fact_aliases WHERE alias_fact_id=?",
            (cursor,)).fetchone()
        cursor = row["merged_into"] if row else None
    occurrence_map = dict(operation.get("occurrence_map") or {})
    alias_occurrences = {row["occurrence_id"] for row in connection.execute(
        "SELECT occurrence_id FROM occurrences WHERE fact_id=?", (alias,))}
    referenced = {row["occurrence_id"] for row in connection.execute("""
        SELECT from_occurrence_id occurrence_id FROM relationships
        WHERE from_fact_id=? AND from_occurrence_id IS NOT NULL
        UNION
        SELECT to_occurrence_id occurrence_id FROM relationships
        WHERE to_fact_id=? AND to_occurrence_id IS NOT NULL
    """, (alias, alias))}
    if not referenced.issubset(occurrence_map):
        raise ValueError("merge requires mapping for every related occurrence")
    for old_occurrence, new_occurrence in occurrence_map.items():
        if old_occurrence not in alias_occurrences:
            raise ValueError("occurrence map source does not belong to alias")
        if not connection.execute(
                "SELECT 1 FROM occurrences WHERE occurrence_id=? AND fact_id=?",
                (new_occurrence, target)).fetchone():
            raise ValueError("occurrence map target does not belong to survivor")
    for old_occurrence, new_occurrence in occurrence_map.items():
        connection.execute("""
            UPDATE relationships SET from_fact_id=?, from_occurrence_id=?
            WHERE from_fact_id=? AND from_occurrence_id=?
        """, (target, new_occurrence, alias, old_occurrence))
        connection.execute("""
            UPDATE relationships SET to_fact_id=?, to_occurrence_id=?
            WHERE to_fact_id=? AND to_occurrence_id=?
        """, (target, new_occurrence, alias, old_occurrence))
    connection.execute(
        "UPDATE relationships SET from_fact_id=? WHERE from_fact_id=?",
        (target, alias))
    connection.execute(
        "UPDATE relationships SET to_fact_id=? WHERE to_fact_id=?",
        (target, alias))
    connection.execute("""
        INSERT INTO fact_aliases(alias_fact_id, merged_into, decision_id, created_at)
        VALUES (?, ?, ?, ?)
    """, (alias, target, decision_id, utc_iso(now)))
    connection.execute("UPDATE facts SET visibility='resolved', updated_at=? WHERE fact_id=?",
                       (utc_iso(now), alias))
    alias_row = connection.execute(
        "SELECT source_ids, fields FROM facts WHERE fact_id=?", (alias,)).fetchone()
    target_row = connection.execute(
        "SELECT fields FROM facts WHERE fact_id=?", (target,)).fetchone()
    alias_sources = json.loads(alias_row["source_ids"] or "[]")
    _attach_sources(connection, alias, operation["source_ids"], now)
    _attach_sources(connection, target,
                    list(operation["source_ids"]) + alias_sources, now)
    target_fields = json.loads(target_row["fields"] or "{}")
    for key, value in json.loads(alias_row["fields"] or "{}").items():
        target_fields.setdefault(key, value)
    connection.execute("UPDATE facts SET fields=?, updated_at=? WHERE fact_id=?",
                       (json.dumps(target_fields, sort_keys=True), utc_iso(now), target))


def apply_writer_response(journal, operations, batch_sources, now,
                          writer_model, prompt_version, schema_version,
                          household_context=None):
    try:
        operations = _resolve_temporary_ids(operations)
    except (KeyError, TypeError, ValueError) as error:
        operations = list(operations or [])
        valid, errors = [], [{"operation": {},
                             "reason": f"temporary id resolution failed: {error}"}]
    else:
        valid, errors = validate_writer_response(
            operations, batch_sources, household_context=household_context)
    source_map = {source.source_id: source for source in batch_sources}
    accounted = set()
    failed_sources = {
        source_id
        for error in errors
        for source_id in ((error.get("operation") or {}).get("source_ids") or [])
    }
    applied = 0
    applied_operations = []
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
            applied_operations.append(operation)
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
                elif name == "add_occurrence":
                    _apply_add_occurrence(journal.connection, operation, decision_id, now)
                elif name == "cancel_occurrence":
                    _apply_cancel_occurrence(journal.connection, operation, decision_id, now)
                elif name == "resolve_fact":
                    cursor = journal.connection.execute(
                        "UPDATE facts SET visibility='resolved', updated_at=? WHERE fact_id=?",
                        (utc_iso(now), operation["fact_id"]))
                    if not cursor.rowcount:
                        raise ValueError("resolve fact not found")
                    _attach_sources(journal.connection, operation["fact_id"],
                                    operation["source_ids"], now)
                terminal = (name == "no_relevant_kid_fact" or
                            bool(operation.get("source_complete")))
                if terminal and not operation.get("validation_removed_fields"):
                    for source_id in operation["source_ids"]:
                        journal.connection.execute("""
                            UPDATE source_queue SET status='completed', completed_at=?,
                              decision_id=? WHERE source_id=?
                        """, (utc_iso(now), decision_id, source_id))
                        accounted.add(source_id)
            applied += 1
            applied_operations.append(operation)
        except (KeyError, ValueError, TypeError, sqlite3.IntegrityError) as error:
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
    return {"applied": applied, "rejected": len(errors), "errors": errors,
            "applied_operations": applied_operations}


def replay_no_fact_decisions(journal, prompt_version, schema_version,
                             writer_model=None):
    rows = journal.connection.execute("""
        SELECT ds.source_id FROM decision_sources ds
        JOIN decisions d ON d.decision_id=ds.decision_id
        WHERE d.operation='no_relevant_kid_fact'
          AND (d.prompt_version<>? OR d.schema_version<>?
               OR (? IS NOT NULL AND d.writer_model<>?))
          AND d.rowid=(
            SELECT MAX(d2.rowid) FROM decision_sources ds2
            JOIN decisions d2 ON d2.decision_id=ds2.decision_id
            WHERE ds2.source_id=ds.source_id)
    """, (prompt_version, schema_version, writer_model, writer_model))
    source_ids = {row["source_id"] for row in rows}
    for source_id in source_ids:
        journal.requeue_source(source_id)
    return len(source_ids)
