"""Bounded, no-send current-engine memory replay harness.

This module is deliberately an adapter around the existing Digest 2.0 writer,
SQLite coordinator, and renderer. It owns neither production wiring nor a
quality grade. A replay uses frozen JSON-compatible inputs and a provider
double; it never discovers a mailbox or calls an external service.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import subprocess
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from briefing_checkpoints import CheckpointContext, Checkpoints
from briefing_memory_restart import run_memory_stage
from current_engine_memory_rehearsal import isolated_rehearsal
from database import Database


class OfflineReplayError(ValueError):
    """The frozen replay input is not safe to run locally."""


class UnsupportedOwnershipError(OfflineReplayError):
    """A typed mutation is outside the initial context-only harness scope."""


_SUPPORTED_USER_INPUT_FIELDS = frozenset({
    "email", "google_id", "display_name", "timezone", "digest_time",
    "digest_frequency", "digest_days", "onboarding_complete", "is_active",
    "saturday_recap_enabled",
})
_SUPPORTED_CHILD_INPUT_FIELDS = frozenset({
    "name", "school", "class_identifier", "keywords", "nicknames", "grade",
})


def _json_copy(value, label):
    try:
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"),
                             ensure_ascii=False, allow_nan=False)
        return json.loads(encoded)
    except (TypeError, ValueError, OverflowError, RecursionError,
            UnicodeError) as exc:
        raise OfflineReplayError(f"{label} must be JSON-compatible") from exc


def _json_digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _code_metadata():
    """Capture local provenance before the rehearsal blocks subprocesses."""
    repo = Path(__file__).resolve().parent
    try:
        revision = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=repo, check=False,
            capture_output=True, text=True).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=repo, check=False, capture_output=True, text=True).stdout
        return {"code_sha": revision or "unknown", "code_dirty": bool(status)}
    except (OSError, subprocess.SubprocessError):
        return {"code_sha": "unavailable", "code_dirty": None}


def _require_day(value, label="as_of"):
    if not isinstance(value, str):
        raise OfflineReplayError(f"{label} must be an ISO local day")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise OfflineReplayError(f"{label} must be an ISO local day") from exc
    if parsed.strftime("%Y-%m-%d") != value:
        raise OfflineReplayError(f"{label} must be an ISO local day")
    return value


def _fixture_days(fixture):
    days = fixture.get("days")
    if not isinstance(days, list) or not days:
        raise OfflineReplayError("fixture days must be a non-empty list")
    result = []
    seen = set()
    previous = None
    for item in days:
        if not isinstance(item, dict):
            raise OfflineReplayError("each fixture day must be a dictionary")
        day = _require_day(item.get("as_of"))
        if day in seen:
            raise OfflineReplayError("duplicate fixture day")
        seen.add(day)
        day_value = datetime.strptime(day, "%Y-%m-%d").date()
        if previous is not None and day_value != previous + timedelta(days=1):
            raise OfflineReplayError("fixture days must be consecutive")
        previous = day_value
        sources = item.get("sources")
        if not isinstance(sources, list) or any(not isinstance(x, dict)
                                                for x in sources):
            raise OfflineReplayError("day sources must be an explicit list of dictionaries")
        result.append({"as_of": day, "sources": _json_copy(sources, "sources")})
    return result


def _payload_for(spec, arm, day, snapshot, sources):
    if callable(spec):
        payload = spec(arm, day, copy.deepcopy(snapshot), copy.deepcopy(sources))
    elif isinstance(spec, dict):
        payload = spec.get(f"{arm}:{day}")
        if payload is None and isinstance(spec.get(arm), dict):
            payload = spec[arm].get(day)
        if payload is None:
            payload = spec.get(day)
    else:
        payload = None
    if payload is None:
        source = sources[0] if sources else {}
        quote = str(source.get("body") or "")
        payload = {
            "summary": "Offline replay",
            "events": ([{
                "title": "School update", "date": day, "time": "4:00 PM",
                "child": "Maya", "source_email_num": 1,
                "source_quote": quote,
            }] if sources else []),
            # The harness fallback is intentionally untrusted synthetic data.
            # Mark its source as reviewed so it cannot masquerade as a
            # provider-backed source-bound candidate.
            "ignored_email_nums": ([1] if sources else []),
            "action_items": [], "schedule_changes": [],
            "items_to_bring": [], "coming_up": [],
        }
    return _json_copy(payload, "writer payload")


class _ProviderDouble:
    """Anthropic-shaped transport double that records every writer attempt."""

    def __init__(self, payload_factory):
        self._payload_factory = payload_factory
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(copy.deepcopy(kwargs))
        payload = self._payload_factory(len(self.calls), kwargs)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps(payload))])


@contextmanager
def _replay_environment(email, database_path=None, overrides=None):
    values = {
        "ONESHOT_ONE_BRAIN_TWO_LAYER": "1",
        "ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS": email,
        "SCHOOL_CALENDAR_LOOKUP": "0",
        "BRIEFING_CHANGES_ENABLED": "1",
        "BRIEFING_CHANGES_ALLOWLIST": email,
    }
    if database_path is not None:
        values["DATABASE_PATH"] = str(database_path)
    if overrides:
        values.update(overrides)
    # A replay must not inherit live provider, mailbox, delivery, payment or
    # admin credentials.  The real runner gives its relay a separately
    # constructed environment before entering this context.
    cleared = (
        "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "XAI_API_KEY",
        "GOOGLE_CLIENT_SECRET", "RESEND_API_KEY", "STRIPE_SECRET_KEY",
        "ADMIN_KEY", "DATABASE_URL", "GMAIL_ACCESS_TOKEN",
        "GMAIL_REFRESH_TOKEN",
    )
    previous_cleared = {key: os.environ.get(key) for key in cleared}
    previous = {key: os.environ.get(key) for key in values}
    try:
        for key, value in values.items():
            os.environ[key] = value
        for key in cleared:
            os.environ.pop(key, None)
        yield
    finally:
        for key, old in previous.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old
        for key, old in previous_cleared.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


def _arm_roots(task_root, *, portable=False):
    stem = Path(task_root).expanduser().resolve(strict=False)
    allowed = {Path("/private/tmp").resolve()}
    if portable:
        import tempfile
        allowed.update({Path("/tmp").resolve(), Path(tempfile.gettempdir()).resolve()})
    if stem.parent not in allowed or not stem.name.startswith("dailynest-"):
        raise OfflineReplayError("task-owned replay root required")
    return (stem.with_name(stem.name + "-baseline"),
            stem.with_name(stem.name + "-memory"))


def _seed_db(db, user, children):
    unsupported_user = sorted(set(user) - _SUPPORTED_USER_INPUT_FIELDS)
    if unsupported_user:
        raise OfflineReplayError(
            "unsupported fixture user fields: " + ", ".join(unsupported_user))
    for child in children:
        if not isinstance(child, dict):
            raise OfflineReplayError("each child needs a dictionary")
        unsupported_child = sorted(set(child) - _SUPPORTED_CHILD_INPUT_FIELDS)
        if unsupported_child:
            raise OfflineReplayError(
                "unsupported fixture child fields: " + ", ".join(unsupported_child))
    email = str(user.get("email") or "").strip()
    google_id = str(user.get("google_id") or f"offline-{uuid.uuid4().hex}")
    if not email:
        raise OfflineReplayError("fixture user email is required")
    timezone_name = user.get("timezone", "America/New_York")
    if not isinstance(timezone_name, str) or not timezone_name.strip():
        raise OfflineReplayError("fixture timezone must be a known IANA zone")
    try:
        ZoneInfo(timezone_name.strip())
    except ZoneInfoNotFoundError as exc:
        raise OfflineReplayError("fixture timezone must be a known IANA zone") from exc
    user_id = db.create_user(
        email, google_id, display_name=user.get("display_name"))
    user_updates = {
        key: user[key] for key in _SUPPORTED_USER_INPUT_FIELDS
        if key in user and key not in {"email", "google_id", "display_name"}
    }
    if user_updates and not db.update_user(user_id, **user_updates):
        raise OfflineReplayError("fixture user initial state was not applied")
    for child in children:
        if not str(child.get("name") or "").strip():
            raise OfflineReplayError("each child needs a name")
        db.add_child(
            user_id, str(child["name"]), school=child.get("school"),
            class_identifier=child.get("class_identifier"),
            keywords=child.get("keywords"), nicknames=child.get("nicknames"),
            grade=child.get("grade"))
    effective_user = db.get_user(user_id) or {}
    effective_children = db.get_user_children(user_id)
    return user_id, {
        "user": {key: effective_user.get(key) for key in (
            "email", "google_id", "display_name", "timezone", "digest_time",
            "digest_frequency", "digest_days", "onboarding_complete", "is_active",
            "saturday_recap_enabled")},
        "children": copy.deepcopy(effective_children),
    }


def _checkpoint_context(db, day, user_id, arm, sources, timezone_name):
    user = db.get_user(user_id) or {}
    try:
        local_slot = datetime.fromisoformat(f"{day}T07:00:00").replace(
            tzinfo=ZoneInfo(timezone_name))
    except (TypeError, ValueError, ZoneInfoNotFoundError) as exc:
        raise OfflineReplayError("fixture timezone must be a known IANA zone") from exc
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    slot = local_slot.isoformat(timespec="seconds")
    claim = store.claim(
        str(user.get("household_id") or user_id), slot, "daily", 1,
        f"offline-replay-{arm}-{day}",
        input_manifest={"sources": sources, "arm": arm},
        pipeline_version="offline-replay-v1")
    if not claim.acquired:
        raise OfflineReplayError(
            f"could not acquire local checkpoint lease: {claim.reason}")
    return CheckpointContext(store, claim.build_id, claim.lease_token)


def _operational_snapshot(db, user_id):
    with db._connection() as conn:
        rows = {}
        details = {}
        for table in ("pending_events", "action_items", "digest_history"):
            rows[table] = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE user_id = ?", (user_id,)
            ).fetchone()[0]
        queries = {
            "pending_events": (
                ("event_id", "title", "start_time", "end_time", "confirmed",
                 "child_name", "source_email_id"), "pending_events"),
            "action_items": (
                ("item_id", "task", "deadline", "done", "child_name",
                 "source_email_id"),
                "action_items"),
            "digest_history": (
                ("id", "email_count", "items_extracted"), "digest_history"),
        }
        for table, (columns, source_table) in queries.items():
            selected = ", ".join(columns)
            result = conn.execute(
                f"SELECT {selected} FROM {source_table} WHERE user_id = ? "
                "ORDER BY rowid", (user_id,)).fetchall()
            details[table] = [dict(zip(columns, row)) for row in result]
    return {"counts": rows, "rows": details}


def _typed_event_updates(value):
    if not isinstance(value, dict):
        return []
    decisions = value.get("_memory_decisions")
    if not isinstance(decisions, dict):
        decisions = value.get("memory_decisions")
    if not isinstance(decisions, dict):
        return []
    mutations = decisions.get("mutations") or decisions.get("decisions")
    if not isinstance(mutations, list):
        return []
    return [
        item for item in mutations
        if isinstance(item, dict)
        and str(item.get("kind") or item.get("type") or "").casefold() == "event"
        and str(item.get("action") or "").casefold()
        not in {"keep", "review", "reference", "identity"}
    ]


def _requested_operational_rows(parsed):
    requested = []
    for kind, key, title_key in (
            ("event", "events", "title"), ("action", "action_items", "task")):
        for row in parsed.get(key) or []:
            if not isinstance(row, dict) or not str(row.get(title_key) or "").strip():
                continue
            requested.append({
                "kind": kind,
                "id": (row.get("event_id") if kind == "event"
                       else row.get("_action_id")),
                "title": str(row.get(title_key) or "").strip(),
                "date": str(row.get("date") or row.get("deadline") or "").strip(),
                "time": str(row.get("time") or "").strip(),
                "child": str(row.get("child") or "").strip(),
                "kid_tag_was": str(row.get("_kid_tag_was") or "").strip(),
                "stored_memory_identity": row.get("_stored_memory_identity") is True,
                "source_email_id": str(
                    row.get("source_email_id") or row.get("gmail_id") or "").strip(),
                "state": (row.get("confirmed") if kind == "event"
                          else row.get("done")),
            })
    return requested


def _missing_operational_rows(parsed, after):
    actual = {
        "event": after["rows"]["pending_events"],
        "action": after["rows"]["action_items"],
    }
    missing = []
    for expected in _requested_operational_rows(parsed):
        id_key = "event_id" if expected["kind"] == "event" else "item_id"
        title_key = "title" if expected["kind"] == "event" else "task"
        date_key = "start_time" if expected["kind"] == "event" else "deadline"

        if not expected["id"]:
            missing.append(expected)
            continue

        def matches(row):
            if str(row.get(title_key) or "").strip() != expected["title"]:
                return False
            actual_date = str(row.get(date_key) or "").strip()
            if expected["time"]:
                expected_clock = _clock_hhmm(expected["time"])
                actual_clock = _clock_hhmm(actual_date[11:16])
                if (actual_date[:10] != expected["date"][:10] or
                        not expected_clock or actual_clock != expected_clock):
                    return False
            elif (actual_date != expected["date"] and
                  actual_date[:10] != expected["date"]):
                return False
            actual_child = str(row.get("child_name") or "").strip()
            if expected["child"] and actual_child != expected["child"]:
                # The letter can safely hide an unproven kid pill after a
                # typed memory row was bound. That display-only downgrade
                # must not make the already stored item look absent.
                safe_display_downgrade = (
                    expected["stored_memory_identity"] and
                    expected["child"].casefold() == "unknown" and
                    expected["kid_tag_was"] == actual_child)
                if not safe_display_downgrade:
                    return False
            if (expected["source_email_id"] and
                    str(row.get("source_email_id") or "").strip() != expected["source_email_id"]):
                return False
            if expected["state"] is not None and row.get(
                    "confirmed" if expected["kind"] == "event" else "done") != expected["state"]:
                return False
            return True

        matching_rows = [row for row in actual[expected["kind"]]
                         if (not expected["id"] or
                             str(row.get(id_key)) == str(expected["id"]))]
        if any(matches(row) for row in matching_rows):
            continue
        missing.append(expected)
    return missing


def _clock_hhmm(value):
    from oneshot_digest import _parse_clock_to_hhmm
    return _parse_clock_to_hhmm(value)


_SOURCE_RECEIPT_FIELDS = (
    "kind", "item_id", "revision", "title", "task", "date", "deadline",
    "time", "end_time", "child", "description",
    "source_kind", "source_ref", "source_quote", "source_evidence",
    "source_email_id", "gmail_id", "source_subject", "source_sender",
    "source_mailbox_user_id", "_source_binding_ref",
    "_source_quote_proof_source", "_memory_ref", "_state_item_id",
    "_memory_revision",
)


def _source_row_fingerprint(kind, row):
    fields = _SOURCE_RECEIPT_FIELDS
    if row.get("_stored_memory_identity") is not True:
        # Rendering can add the local state identity to a normal email row.
        # It is replay bookkeeping, not source evidence. Keep every factual
        # field, including end_time, in the normal email fingerprint.
        fields = tuple(field for field in fields if field not in {
            "_memory_ref", "_state_item_id", "_memory_revision"})
    return _json_digest({
        "kind": kind,
        "row": {key: ("" if row.get(key) is None else row.get(key))
                for key in fields},
    })


def _source_row_item_id(kind, row):
    return str(row.get("_state_item_id") or row.get(
        "event_id" if kind == "event" else "_action_id") or "").strip()


def _trusted_source_receipts(parsed, sources, *, memory_snapshot=None):
    """Derive immutable source receipts before checkpoint serialization."""
    from oneshot_digest import verified_source_update
    from briefing_state import _source_quote_in_body

    source_rows = {}
    for source in sources:
        source_id = str(source.get("gmail_id") or "").strip()
        if source_id:
            source_rows.setdefault(source_id, []).append(source)
    receipts = []
    for kind, key in (("event", "events"), ("action", "action_items")):
        for row in parsed.get(key) or []:
            if not isinstance(row, dict):
                continue
            stored_receipt = row.get("_memory_source_receipt")
            if (row.get("_stored_memory_identity") is True and
                    isinstance(stored_receipt, dict)):
                # A memory row is trusted only through the immutable snapshot
                # that was captured before the provider wrote this page.  The
                # row and its receipt are model-controlled; neither can prove
                # its own identity or provenance.
                if not isinstance(memory_snapshot, dict):
                    continue
                memory_facts = {}
                for fact in (memory_snapshot.get("facts") or []):
                    if isinstance(fact, dict) and fact.get("memory_ref"):
                        memory_facts[str(fact["memory_ref"]).strip()] = fact
                for fact in (memory_snapshot.get("_memory_index") or []):
                    if isinstance(fact, dict) and fact.get("memory_ref"):
                        memory_facts.setdefault(
                            str(fact["memory_ref"]).strip(), fact)
                fact = memory_facts.get(str(row.get("_memory_ref") or "").strip())
                expected_kind = "event" if kind == "event" else "action"
                fact_receipt = ((fact or {}).get("source") or {}).get(
                    "stored_receipt") if isinstance((fact or {}).get("source"), dict) else None
                if (not isinstance(fact, dict) or
                        str(fact.get("item_id") or "").strip() !=
                        str(row.get("_state_item_id") or "").strip() or
                        str(fact.get("kind") or "").strip() != expected_kind or
                        str(fact.get("revision")) != str(row.get("_memory_revision")) or
                        not isinstance(fact_receipt, dict) or
                        stored_receipt != fact_receipt):
                    continue
                fields = fact.get("fields") if isinstance(
                    fact.get("fields"), dict) else {}
                expected_end_time = (
                    None if fact.get("date_stripped") or fact.get("all_day") else
                    fact.get("end_time") if "end_time" in fact else
                    fields.get("end_time"))
                if row.get("end_time") != expected_end_time:
                    continue
                expected_description = fields.get("description")
                if expected_description in (None, ""):
                    expected_description = fact_receipt.get("description")
                if ((row.get("description") or "") !=
                        (expected_description or "")):
                    continue
                source_id = str(stored_receipt.get("source_email_id") or "").strip()
                candidates = [source for source in source_rows.get(source_id, [])
                              if str(source.get("source_mailbox_user_id") or "") ==
                              str(stored_receipt.get("source_mailbox_user_id") or "")]
                if len(candidates) != 1:
                    continue
                if (candidates[0].get('truncated') or
                        candidates[0].get('body_truncated')):
                    continue
                if hashlib.sha256(str(candidates[0].get("body") or "").encode()).hexdigest() != \
                        stored_receipt.get("source_body_digest"):
                    continue
                source = candidates[0]
                if (expected_description not in (None, "") and
                        not _source_quote_in_body(
                            str(source.get("body") or ""),
                            expected_description)):
                    continue
                quote = str(stored_receipt.get("source_quote") or "").strip()
                if (not quote or not _source_quote_in_body(
                        str(source.get("body") or ""), quote)):
                    continue
                if (stored_receipt.get("source_subject") not in (None, "") and
                        stored_receipt.get("source_subject") != source.get("subject")):
                    continue
                if (stored_receipt.get("source_sender") not in (None, "") and
                        stored_receipt.get("source_sender") != source.get("sender")):
                    continue
                if (stored_receipt.get("source_mailbox_user_id") not in (None, "") and
                        stored_receipt.get("source_mailbox_user_id") !=
                        source.get("source_mailbox_user_id")):
                    continue
                expected = {
                    field: stored_receipt.get(field)
                    for field in _SOURCE_RECEIPT_FIELDS
                    if field in stored_receipt
                }
                # ``stored_receipt`` is the original email's provenance, while
                # the rebound row remains a MEMORY row.  Only the route marker
                # has a deliberately different representation.  Keep every
                # other receipt field bound so a changed quote or source
                # identity cannot earn coverage.
                representation_only = {
                    "source_kind", "kind", "item_id", "revision"}
                if "description" not in stored_receipt:
                    representation_only.add("description")
                row_values = dict(row)
                row_values["title"] = row.get("title")
                row_values["task"] = row.get("task")
                if any(
                        not (row_values.get(field) in (None, "") and
                             value in (None, "")) and
                        row_values.get(field) != value and
                        not (field == "child" and
                             str(row_values.get("child") or "").casefold() == "unknown" and
                             row_values.get("_kid_tag_was") == value and
                             fact.get("child") == value)
                        for field, value in expected.items()
                        if field not in representation_only):
                    continue
                receipts.append({
                    "kind": kind,
                    "item_id": _source_row_item_id(kind, row),
                    "memory_ref": str(row.get("_memory_ref") or "").strip(),
                    "row_fingerprint": _source_row_fingerprint(kind, row),
                    "source_id": source_id,
                    "source_body_digest": stored_receipt["source_body_digest"],
                })
                continue
            if verified_source_update(row) is None:
                continue
            source_id = str(
                row.get("source_email_id") or row.get("gmail_id") or "").strip()
            candidates = [source for source in source_rows.get(source_id, [])
                          if (not row.get("source_mailbox_user_id") or
                              str(source.get("source_mailbox_user_id") or "") ==
                              str(row.get("source_mailbox_user_id") or ""))]
            if len(candidates) != 1:
                continue
            if (candidates[0].get('truncated') or
                    candidates[0].get('body_truncated')):
                continue
            quote = str(row.get('source_quote') or '').strip()
            if (not quote or not _source_quote_in_body(
                    str(candidates[0].get('body') or ''), quote)):
                continue
            receipts.append({
                "kind": kind,
                "item_id": _source_row_item_id(kind, row),
                "memory_ref": str(row.get("_memory_ref") or "").strip(),
                "row_fingerprint": _source_row_fingerprint(kind, row),
                "source_id": source_id,
                "source_body_digest": hashlib.sha256(
                    str(candidates[0].get("body") or "").encode()).hexdigest(),
            })
    return receipts


def _restore_replay_source_proofs(parsed, sources, *, account_scope,
                                  mailbox_user_id):
    """Revalidate checkpoint rows before restoring process-local proof.

    Checkpoint JSON is untrusted. Rebind each current-email row against a
    registry built from the immutable source list and the replay account, then
    restore the singleton proof only when the serialized source metadata still
    agrees with that registry and the cited evidence.
    """
    import oneshot_digest
    from oneshot_source_binding import (SourceBindingError, bind_parsed_rows,
                                        build_registry, _evidence_in_text)

    registry = build_registry(
        sources or [], account_scope, mailbox_user_id=mailbox_user_id)

    def _explicit_dates(value):
        return set(re.findall(r'\b20\d{2}-\d{2}-\d{2}\b',
                              str(value or '')))

    for kind in ('events', 'action_items'):
        for row in parsed.get(kind) or []:
            if not isinstance(row, dict):
                continue
            row.pop('_source_quote_proof', None)
            row.pop('_source_quote_proof_source', None)
            source_ref = str(row.get('source_ref') or '').strip()
            binding_ref = str(row.get('_source_binding_ref') or '').strip()
            # A grouped row may lose this process-local marker during a
            # normal-route copy. The opaque source_ref is still safe to use
            # as the candidate binding because the registry and evidence
            # checks below must validate it before any proof is restored.
            if (not binding_ref and row.get('_source_grouped_input') and
                    str(row.get('source_kind') or '').strip().casefold() ==
                    'email'):
                binding_ref = source_ref
            entry = registry.by_ref.get(source_ref)
            try:
                if not binding_ref or not source_ref or binding_ref != source_ref:
                    raise SourceBindingError('checkpoint source ref mismatch')
                if entry is None:
                    raise SourceBindingError('checkpoint source ref unknown')
                if getattr(entry, 'truncated', False):
                    raise SourceBindingError('checkpoint source body truncated')
                expected = {
                    'source_email_id': entry.root_gmail_id,
                    'gmail_id': entry.root_gmail_id,
                    'source_subject': entry.subject,
                    'source_sender': entry.sender,
                    'source_mailbox_user_id': entry.mailbox_user_id,
                }
                for field, expected_value in expected.items():
                    if (field in row and str(row.get(field) or '').strip() and
                            str(row.get(field) or '').strip() !=
                            str(expected_value or '').strip()):
                        raise SourceBindingError(
                            f'checkpoint {field} does not match source')
                quote = str(row.get('source_quote') or '').strip()
                if quote and not _evidence_in_text(
                        '\n'.join((entry.subject, entry.body)), quote):
                    raise SourceBindingError('checkpoint source quote mismatch')
                evidence = row.get('source_evidence')
                if not isinstance(evidence, dict):
                    raise SourceBindingError('checkpoint source evidence missing')
                row_dates = _explicit_dates(row.get('date') or
                                             row.get('deadline'))
                evidence_dates = _explicit_dates(evidence.get('date'))
                if evidence_dates and row_dates and not evidence_dates <= row_dates:
                    raise SourceBindingError('checkpoint date mismatch')
                candidate = copy.deepcopy(row)
                bind_parsed_rows({kind: [candidate]}, registry,
                                 require_groups=False)
            except (SourceBindingError, TypeError, ValueError):
                continue
            # The grouped identity is checked against the fetched source by
            # bind_parsed_rows above.  Use that checked text as the quote,
            # rather than trusting the model's optional top-level quote.
            # This also gives action rows a real source binding before they
            # are persisted, so their durable item id can receive a receipt.
            identity = str(evidence.get('identity') or '').strip()
            if not identity:
                continue
            for field in (
                    'gmail_id', 'source_email_id', 'source_subject',
                    'source_sender', 'source_mailbox_user_id',
                    '_source_binding_ref', '_source_archive_token',
                    '_source_field_refs'):
                if field in candidate:
                    row[field] = candidate[field]
            # Keep a supplied quote only after the source-content check above;
            # when it is absent, promote the independently checked identity
            # evidence instead.
            row['source_quote'] = quote or identity
            row['_source_quote_proof'] = oneshot_digest._SOURCE_QUOTE_PROOF
            row['_source_quote_proof_source'] = (
                entry.root_gmail_id, entry.subject, entry.sender,
                entry.mailbox_user_id)
    return parsed


def _source_receipt_matches(kind, row, sources, receipts):
    source_id = str(row.get("gmail_id") or row.get("source_email_id") or "").strip()
    source_matches = [source for source in sources
                      if str(source.get("gmail_id") or "").strip() == source_id and
                      (not row.get("source_mailbox_user_id") or
                       str(source.get("source_mailbox_user_id") or "") ==
                       str(row.get("source_mailbox_user_id") or ""))]
    if len(source_matches) != 1:
        return False
    if (source_matches[0].get('truncated') or
            source_matches[0].get('body_truncated')):
        return False
    source_body_digest = hashlib.sha256(
        str(source_matches[0].get("body") or "").encode()).hexdigest()
    fingerprint = _source_row_fingerprint(kind, row)
    matching = [receipt for receipt in receipts
                if receipt.get("kind") == kind and
                receipt.get("source_id") == source_id and
                receipt.get("source_body_digest") == source_body_digest]
    return any(receipt.get("row_fingerprint") == fingerprint
               for receipt in matching)


def _published_preset_calendar_row(row):
    """Return whether a calendar row matches a known published preset.

    Calendar rows do not have Gmail ids. The marker is only a hint because a
    replay fixture can forge it, so the row must also match the canonical
    preset key, date, title, end date, and kind.
    """
    if not isinstance(row, dict) or row.get("_school_calendar") is not True:
        return False
    if str(row.get("source") or "").strip() != "school_calendar":
        return False
    if str(row.get("gmail_id") or row.get("source_email_id") or "").strip():
        return False
    stamped_key = str(row.get("_school_calendar_key") or "").strip()
    public_key = str(row.get("school_calendar_key") or "").strip()
    if stamped_key and public_key and stamped_key != public_key:
        return False
    key = stamped_key or public_key
    date = str(row.get("date") or "")[:10]
    end_date = str(row.get("end_date") or "")[:10]
    title = str(row.get("title") or "").strip()
    kind = str(row.get("_school_calendar_kind") or "").strip()
    children = row.get("_school_calendar_children")
    if (not key or not date or not title or not kind or
            not isinstance(children, list) or not children or
            not all(isinstance(child, str) and child.strip() for child in children)):
        return False
    expected_child = children[0].strip() if len(children) == 1 else "Family"
    allowed_children = {expected_child}
    if len(children) > 1:
        allowed_children.add(",".join(child.strip() for child in children))
    if (str(row.get("description") or "").strip() !=
            "Published school calendar" or
            not str(row.get("location") or "").strip() or
            str(row.get("child") or "").strip() not in allowed_children or
            str(row.get("time") or "").strip()):
        return False
    try:
        import school_calendar
        presets = school_calendar.PRESETS.values()
        for preset in presets:
            preset_key = school_calendar.school_key(
                preset.get("school_key") or preset.get("school_name"))
            if preset_key != key:
                continue
            school_name = str(preset.get("school_name") or "").strip()
            if str(row.get("location") or "").strip() != school_name:
                return False
            for published in preset.get("dates") or ():
                if not isinstance(published, dict):
                    continue
                published_end = str(published.get("end_date") or "")[:10]
                if (str(published.get("date") or "")[:10] == date and
                        str(published.get("title") or "").strip() == title and
                        published_end == end_date and
                        str(published.get("kind") or
                            school_calendar.classify(published.get("title"))) == kind):
                    return True
    except (AttributeError, TypeError, ValueError):
        return False
    return False



def _source_coverage(parsed, sources, trusted_receipts=None):
    from oneshot_digest import verified_source_update
    trusted_receipts = trusted_receipts or []

    source_ids = {str(row.get("gmail_id") or "").strip()
                  for row in sources if row.get("gmail_id")}
    rows = []
    for key, label in (("events", "event"), ("action_items", "action")):
        rows.extend((label, row) for row in parsed.get(key) or []
                    if isinstance(row, dict) and
                    str(row.get("title") or row.get("task") or "").strip())
    missing = []
    unmeasured = []
    for kind, row in rows:
        source_id = str(row.get("gmail_id") or row.get("source_email_id") or "").strip()
        quote = str(row.get("source_quote") or "").strip()
        proof_kind = str(row.get("source_kind") or "").strip()
        proof_ref = str(row.get("source_ref") or row.get("_source_binding_ref") or "").strip()
        receipt_candidates = [receipt for receipt in trusted_receipts
                              if receipt.get("kind") == kind and
                              receipt.get("source_id") == source_id and
                              ((not receipt.get("item_id") and
                                not receipt.get("memory_ref")) or
                               (receipt.get("item_id") and
                                receipt.get("item_id") ==
                                _source_row_item_id(kind, row)) or
                               (receipt.get("memory_ref") and
                                receipt.get("memory_ref") ==
                                str(row.get("_memory_ref") or "").strip()))]
        receipt_match = _source_receipt_matches(
            kind, row, sources, trusted_receipts)
        calendar_provenance = (kind == "event" and
                               _published_preset_calendar_row(row))
        authoritative_proof = (
            calendar_provenance or
            verified_source_update(row) is not None or
            receipt_match)
        email_provenance = (
            proof_kind.casefold() == "email" and authoritative_proof)
        if (row.get("_school_calendar") is True and
                not calendar_provenance and not email_provenance):
            missing.append({"kind": kind, "source_id": source_id,
                            "reason": "invalid_school_calendar_provenance"})
        elif calendar_provenance:
            continue
        elif receipt_candidates and not receipt_match:
            missing.append({"kind": kind, "source_id": source_id,
                            "reason": "source_proof_changed"})
        elif source_ids and source_id not in source_ids:
            # A stored row whose source is not in this replay is unmeasured,
            # regardless of whether it carries a durable receipt.
            unmeasured.append({"kind": kind, "source_id": source_id,
                               "reason": "stored_source_not_in_current_input"})
        elif (row.get("_stored_memory_identity") is True and source_id and
              not receipt_candidates):
            # A typed memory row is backed by stored identity, but without a
            # durable receipt the original proof cannot be recreated safely.
            unmeasured.append({
                "kind": kind, "source_id": source_id,
                "reason": "stored_memory_source_receipt_not_replayed"})
        elif not source_id or (not quote and not authoritative_proof):
            missing.append({"kind": kind, "source_id": source_id,
                            "reason": "unresolved_source_proof"})
        elif not authoritative_proof:
            unmeasured.append({"kind": kind, "source_id": source_id,
                               "reason": "writer_source_validation_not_exposed"})
        elif not proof_kind or not proof_ref:
            unmeasured.append({"kind": kind, "source_id": source_id,
                               "reason": "writer_source_validation_not_exposed"})
    return {
        "status": ("incomplete" if missing else
                    "unmeasured" if unmeasured else "complete"),
        "missing": missing,
        "unmeasured": unmeasured,
        "row_count": len(rows),
    }


_GENERATED_INITIAL_STATE_FIELDS = frozenset({
    "id", "user_id", "child_id", "household_id", "google_id",
    "created_at", "updated_at", "created", "updated",
})


def _semantic_initial_state(state):
    """Compare fixture state without generated IDs or timestamps."""
    state = state if isinstance(state, dict) else {}
    user = state.get("user") if isinstance(state.get("user"), dict) else {}
    children = state.get("children") if isinstance(state.get("children"), list) else []
    return {
        "user": {key: value for key, value in user.items()
                 if key not in _GENERATED_INITIAL_STATE_FIELDS},
        "children": [
            {key: value for key, value in child.items()
             if key not in _GENERATED_INITIAL_STATE_FIELDS}
            for child in children if isinstance(child, dict)
        ],
    }


def _arm_initial_parity_view(arm):
    return {
        "initial_state": _semantic_initial_state(arm.get("initial_state")),
        "initial_operational": _parity_view(
            arm.get("initial_operational") or {
                "counts": {}, "rows": {}}),
        "days": {
            day: {
                "as_of": evidence.get("as_of"),
                "source_hash": evidence.get("source_hash"),
                "effective_timezone": evidence.get("effective_timezone"),
                "effective_config": evidence.get("effective_config"),
            }
            for day, result in (arm.get("days") or {}).items()
            for evidence in [result.get("evidence") or {}]
        },
    }


# "The run broke" (the harness could not finish the experiment) is kept apart
# from "the engine got it wrong". An engine reason should lower the grade;
# only a run-health reason makes the letter unmeasurable.
RUN_HEALTH_REASONS = frozenset({
    "provider_budget_or_transport", "blocked_outbound_attempt", "artifacts",
    "day_errors", "writer"})
ENGINE_REASONS = frozenset({
    "persistence", "render", "normal_parsed_route", "renderer_accounting",
    "source_coverage", "memory_accounting"})


def split_incomplete_reasons(reasons):
    """Return (run_health, engine) reason lists, preserving order. A reason
    nobody classified is treated as run health: unknown is never quality."""
    run_health, engine = [], []
    for reason in reasons or []:
        (engine if reason in ENGINE_REASONS else run_health).append(reason)
    return run_health, engine


def _annotate_reason_split(result, day_names=None):
    run_health, engine = split_incomplete_reasons(
        result.get("incomplete_reasons"))
    result["run_health_reasons"] = run_health
    result["engine_reasons"] = engine
    files = set(result.get("artifact_files") or [])
    if day_names is None:
        result["quality_measurable"] = not run_health
    else:
        result["quality_measurable"] = all(
            f"{day}-parsed.json" in files and f"{day}-letter.html" in files
            for day in day_names) and not run_health
    return result


def _day_incomplete_reasons(day, evidence, attempts):
    reasons = []
    phase = evidence["phase"]
    if phase["writer"] != "completed":
        reasons.append("writer")
    if phase["persistence"] != "completed":
        reasons.append("persistence")
    if phase["render"] != "completed":
        reasons.append("render")
    if evidence.get("normal_route", {}).get("status") == "failed":
        reasons.append("normal_parsed_route")
    if not isinstance(evidence.get("render_accounting"), dict):
        reasons.append("renderer_accounting")
    else:
        accounting = evidence["render_accounting"]
        required_accounting = (
            "operational_count_available", "context_count_available",
            "visible_count_available", "text_visible_row_count",
            "context_text_parity", "visible_counts_coherent")
        if (any(key not in accounting for key in required_accounting) or
                accounting.get("context_text_parity") != "match" or
                accounting.get("visible_counts_coherent") is not True):
            reasons.append("renderer_accounting")
    if evidence.get("source_coverage", {}).get("status") != "complete":
        reasons.append("source_coverage")
    if day.get("memory", {}).get("incomplete"):
        reasons.append("memory_accounting")
    required = {
        name for name in (f"{day['as_of']}-parsed.json",
                          f"{day['as_of']}-memory.json",
                          f"{day['as_of']}-persistence.json",
                          f"{day['as_of']}-evidence.json",
                          f"{day['as_of']}-provider-calls.json",
                          f"{day['as_of']}-letter.html",
                          f"{day['as_of']}-letter.txt")
    }
    missing_artifacts = sorted(required - set(day.get("artifact_files") or []))
    if missing_artifacts:
        reasons.append("artifacts")
        day["missing_artifacts"] = missing_artifacts
    if day.get("errors"):
        reasons.append("day_errors")
    provider_status = evidence.get("provider_status") or {}
    if provider_status.get("incomplete_reasons"):
        reasons.append("provider_budget_or_transport")
    if attempts:
        reasons.append("blocked_outbound_attempt")
    return list(dict.fromkeys(reasons))


def _parity_view(snapshot):
    return {
        "counts": snapshot["counts"],
        "rows": {
            table: [
                {key: value for key, value in row.items()
                 if key not in {"event_id", "item_id", "id"}}
                for row in rows
            ]
            for table, rows in snapshot["rows"].items()
        },
    }


def _persist_operational(db, user_id, parsed, sources, base_url,
                         *, memory_receipts=False):
    before = _operational_snapshot(db, user_id)
    outcome = {"attempted": False, "completed": False,
               "customer_db": False, "error": None}
    typed_events = _typed_event_updates(parsed)
    if typed_events:
        outcome["error"] = "unsupported_ownership: typed event update"
        outcome["rejected"] = [{"reason": "unsupported_ownership",
                                 "kind": "event"}]
        outcome["after"] = before
        return parsed, outcome
    outcome["attempted"] = True
    try:
        from oneshot_digest import apply_writer_state_updates, persist_one_brain_letter
        parsed = apply_writer_state_updates(
            db, user_id, parsed, sources, True,
            strict=memory_receipts, memory_receipts=memory_receipts)
        parsed = persist_one_brain_letter(
            db, user_id, parsed, base_url, strict=memory_receipts)
        parsed = apply_writer_state_updates(
            db, user_id, parsed, sources, False,
            strict=memory_receipts, memory_receipts=memory_receipts)
        outcome["completed"] = True
    except Exception as exc:  # preserve partial local state and artifacts
        outcome["error"] = f"{type(exc).__name__}: {exc}"
    outcome["after"] = _operational_snapshot(db, user_id)
    missing = _missing_operational_rows(parsed, outcome["after"])
    if missing:
        outcome["missing_rows"] = missing
        outcome["completed"] = False
        if not outcome["error"]:
            outcome["error"] = "persisted operational rows missing"
    return parsed, outcome


def _write_json(boundary, name, value):
    boundary.write_artifact(
        name, json.dumps(value, sort_keys=True, ensure_ascii=False,
                         default=str, indent=2).encode("utf-8"))


def _run_arm(arm, arm_root, fixture, days, model, source_spec, base_url,
             code_metadata, provider_factory=None, provider_client_factory=None,
             provider_mode="offline_provider_double", provider_metadata=None):
    user = fixture["user"]
    children = fixture["children"]
    email = str(user["email"]).strip().lower()
    db_path = arm_root / "run.db"
    output_dir = arm_root / "artifacts"
    arm_result = {
        "days": {}, "provider_calls": [], "task_root": str(arm_root),
        "external_effects": {
            "customer_db": False, "provider": False, "delivery": False,
        },
    }
    if db_path.resolve().parent != arm_root.resolve():
        raise OfflineReplayError("task-owned database path required")
    with isolated_rehearsal(arm_root, db_path, output_dir) as boundary:
        with _replay_environment(
                email, db_path,
                overrides=(provider_metadata or {}).get("environment")):
            # Construct through the default path and through the explicit path
            # so usage telemetry and application callers cannot silently drift
            # back to a production database during a private run.
            db = Database()
            explicit_db = Database(str(db_path))
            if (db.db_path.resolve() != db_path.resolve() or
                    explicit_db.db_path.resolve() != db_path.resolve()):
                raise OfflineReplayError("database path escaped task root")
            user_id, initial_state = _seed_db(db, user, children)
            arm_result["user_id"] = user_id
            arm_result["initial_state"] = initial_state
            arm_result["initial_state_hash"] = _json_digest(initial_state)
            arm_result["roster_hash"] = _json_digest(initial_state["children"])
            arm_result["initial_operational"] = _operational_snapshot(db, user_id)
            effective_timezone = initial_state["user"].get("timezone")
            if not effective_timezone:
                raise OfflineReplayError("fixture timezone did not persist")
            # Keep immutable source receipts across a no-new-mail continuation.
            receipt_sources = []
            receipt_source_keys = set()
            receipt_ledger = []
            for day_info in days:
                day = day_info["as_of"]
                sources = day_info["sources"]
                provider_snapshot = {"value": {}}
                trusted_source_receipts = []
                for source in sources:
                    if not isinstance(source, dict):
                        continue
                    source_key = (
                        str(source.get("gmail_id") or source.get("id") or "").strip(),
                        str(source.get("source_mailbox_user_id") or
                            source.get("mailbox_user_id") or "").strip(),
                        str(source.get("source_timestamp") or
                            source.get("received_at") or source.get("date") or "").strip(),
                    )
                    if source_key not in receipt_source_keys:
                        receipt_source_keys.add(source_key)
                        receipt_sources.append(copy.deepcopy(source))

                def payload_factory(attempt, call):
                    if provider_factory is not None:
                        return provider_factory(
                            arm=arm, day=day, attempt=attempt,
                            call=copy.deepcopy(call))
                    return _payload_for(source_spec, arm, day,
                                        provider_snapshot["value"], sources)

                if provider_client_factory is not None:
                    client = provider_client_factory(arm=arm, day=day)
                    if not hasattr(client, "calls"):
                        raise OfflineReplayError(
                            "provider client must expose private calls metadata")
                else:
                    client = _ProviderDouble(payload_factory)
                call_offset = len(client.calls)
                raw_offset = len(getattr(client, "raw_responses", ()))
                request_offset = len(getattr(client, "requests", ()))
                parsed = None
                memory = {"incomplete": False, "rejected": []}
                errors = []
                normal_route = {"status": "not_applicable"}
                writer_phase = "pending"
                writer_failure_kind = None
                if arm == "baseline":
                    parsed = __import__("oneshot_digest").run_oneshot_digest(
                        db, user_id, model=model, client=client, emails=sources,
                        persist=False, strict_shadow=True, check=False,
                        as_of=day, caller_prefix="offline-replay.baseline")
                    if isinstance(parsed, dict) and parsed.get("error"):
                        errors.append(str(parsed["error"]))
                        writer_phase = "failed"
                        writer_failure_kind = (
                            "empty_letter_hold" if str(parsed["error"]).startswith(
                                "Empty letter held") else "writer_failure")
                    else:
                        writer_phase = "completed"
                        trusted_source_receipts = _trusted_source_receipts(
                            parsed, receipt_sources,
                            memory_snapshot=provider_snapshot["value"])
                else:
                    context = _checkpoint_context(
                        db, day, user_id, arm, sources, effective_timezone)

                    def write_fn(snapshot, frozen_sources):
                        import oneshot_digest
                        snapshot = copy.deepcopy(snapshot)
                        provider_snapshot["value"] = snapshot
                        payload = _payload_for(
                            source_spec, arm, day, snapshot, frozen_sources)
                        # Keep the actual provider response deterministic while
                        # allowing the test fixture to choose its JSON body.
                        if provider_factory is None:
                            client._payload_factory = (
                                lambda _attempt, _call, payload=payload: payload)
                        result = oneshot_digest._brief_gathered(
                            db.get_user(user_id), db.get_user_children(user_id),
                            frozen_sources, day, client, model, user_id,
                            remember_block="", caller="offline-replay.memory",
                            one_brain=True, require_all=True,
                            memory_snapshot=snapshot)
                        if _typed_event_updates(result):
                            raise UnsupportedOwnershipError(
                                "unsupported_ownership: typed event update")
                        return result or {
                            "summary": "", "events": [], "action_items": [],
                            "schedule_changes": [], "items_to_bring": [],
                            "coming_up": [],
                        }

                    try:
                        stage = run_memory_stage(
                            db, context, user_id, day, sources,
                            {"mode": "offline_provider_double", "model": model},
                            write_fn,
                            acceptance_time=f"{day} 12:00:00")
                        parsed = stage["parsed"]
                        memory = stage["memory"]
                        parsed = _restore_replay_source_proofs(
                            parsed, sources, account_scope=email,
                            mailbox_user_id=user_id)
                        from oneshot_digest import (
                            _validate_memory_source_accounting)
                        source_accounting = (
                            _validate_memory_source_accounting(
                                parsed, sources,
                                snapshot=db.get_briefing_memory_snapshot(
                                    user_id, day)))
                        parsed['_memory_source_accounting'] = source_accounting
                        if source_accounting.get('incomplete'):
                            memory['source_accounting_incomplete'] = True
                            memory['incomplete'] = True
                            memory.setdefault('unaccounted', []).extend(
                                item['source_email_id'] or
                                f"email-{item['email_num']}"
                                for item in source_accounting['missing'])
                            memory['unaccounted'] = list(dict.fromkeys(
                                memory['unaccounted']))
                            memory.setdefault('rejected', []).append({
                                'reason': 'source_accounting_incomplete'})
                    except Exception as exc:
                        errors.append(f"{type(exc).__name__}: {exc}")
                        parsed = {"summary": "", "events": [],
                                  "action_items": [], "schedule_changes": [],
                                  "items_to_bring": [], "coming_up": []}
                        memory["incomplete"] = True
                        reason = ("unsupported_ownership"
                                  if isinstance(exc, UnsupportedOwnershipError)
                                  else "stage_error")
                        memory["rejected"].append({
                            "reason": reason, "error": str(exc)[:300]})
                        writer_phase = "failed"
                        writer_failure_kind = (
                            "provider_failure" if type(exc).__name__ in {
                                "ProviderBudgetError", "TimeoutError",
                                "RelayHTTPError", "MalformedProviderResponse"}
                            else "writer_failure")
                    else:
                        writer_phase = "completed"
                    if memory.get("source_accounting_incomplete"):
                        writer_phase = "failed"
                        writer_failure_kind = "source_accounting_incomplete"
                    if memory.get("rejected"):
                        memory["incomplete"] = True

                    if writer_phase == "completed":
                        try:
                            import oneshot_digest
                            parsed = oneshot_digest.run_oneshot_digest(
                                db, user_id, model=model, client=client,
                                emails=sources, persist=False,
                                strict_shadow=True, check=False,
                                as_of=day,
                                caller_prefix="offline-replay.memory.normal",
                                parsed=parsed, school_retry_may1_emails=[],
                                memory_snapshot=provider_snapshot["value"])
                            normal_route = {
                                "status": "failed" if parsed.get("error")
                                else "completed",
                                "error": parsed.get("error"),
                            }
                            if parsed.get("error"):
                                memory["incomplete"] = True
                                writer_phase = "failed"
                                writer_failure_kind = (
                                    "empty_letter_hold" if str(parsed["error"]).startswith(
                                        "Empty letter held") else "writer_failure")
                        except Exception as exc:
                            normal_route = {
                                "status": "failed",
                                "error": f"{type(exc).__name__}: {exc}",
                            }
                            memory["incomplete"] = True
                            errors.append(f"normal_route {normal_route['error']}")
                            writer_phase = "failed"
                            writer_failure_kind = "writer_failure"

                parsed = parsed if isinstance(parsed, dict) else {}
                # The normal route may add canonical binding fields or reshape
                # rows. Recompute after that route, then carry exact receipts
                # into later no-new-mail coverage checks.
                if writer_phase == "completed":
                    trusted_source_receipts = _trusted_source_receipts(
                        parsed, receipt_sources,
                        memory_snapshot=provider_snapshot["value"])
                    receipt_ledger.extend(
                        item for item in trusted_source_receipts
                        if item not in receipt_ledger)
                if writer_phase == "failed":
                    persistence = {
                        "attempted": False, "completed": False,
                        "customer_db": False, "error": "writer failed",
                        "after": _operational_snapshot(db, user_id),
                    }
                    memory["incomplete"] = True
                else:
                    parsed, persistence = _persist_operational(
                        db, user_id, parsed, sources, base_url,
                        memory_receipts=arm == "memory")
                if persistence.get("rejected"):
                    memory["rejected"] = list(memory.get("rejected") or []) + persistence["rejected"]
                    memory["incomplete"] = True
                if persistence.get("error") or not persistence.get("completed"):
                    memory["incomplete"] = True
                artifact = None
                render_error = None
                try:
                    from oneshot_digest import render_oneshot_artifact
                    artifact = render_oneshot_artifact(
                        db, user_id, parsed, base_url=base_url,
                        now=datetime.fromisoformat(f"{day}T12:00:00"),
                        strict_shadow=True)
                except Exception as exc:
                    render_error = f"{type(exc).__name__}: {exc}"
                    errors.append(f"render {render_error}")
                if (writer_phase == "completed" and artifact is not None
                        and any(isinstance(row, dict) and
                                row.get("_stored_memory_identity") is True
                                for key in ("events", "action_items")
                                for row in parsed.get(key) or [])):
                    # The renderer may add canonical display fields. Mint the
                    # final fingerprint after that transformation, while the
                    # immutable snapshot and frozen source body checks remain
                    # the admission gate.
                    memory_rows = {
                        key: [row for row in parsed.get(key) or []
                              if isinstance(row, dict) and
                              row.get("_stored_memory_identity") is True]
                        for key in ("events", "action_items")
                    }
                    trusted_source_receipts = _trusted_source_receipts(
                        memory_rows, receipt_sources,
                        memory_snapshot=provider_snapshot["value"])
                    receipt_ledger.extend(
                        item for item in trusted_source_receipts
                        if item not in receipt_ledger)
                evidence = {
                    "as_of": day,
                    "arm": arm,
                    "phase": {
                        "writer": writer_phase,
                        "persistence": ("completed" if persistence.get("completed")
                                         else "failed" if persistence.get("error")
                                         else "rejected" if persistence.get("rejected")
                                         else "not_attempted"),
                        "render": "completed" if artifact is not None else "failed",
                    },
                    "source_hash": _json_digest(sources),
                    "initial_state_hash": arm_result["initial_state_hash"],
                    "roster_hash": arm_result["roster_hash"],
                    "effective_timezone": effective_timezone,
                    "input_hash": _json_digest({
                        "as_of": day, "sources": sources, "model": model,
                        "config": {key: os.environ.get(key) for key in (
                            "ONESHOT_ONE_BRAIN_TWO_LAYER",
                            "ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS",
                            "BRIEFING_CHANGES_ENABLED",
                            "BRIEFING_CHANGES_ALLOWLIST")},
                        "initial_state": initial_state,
                    }),
                    "code": code_metadata,
                    "model": model,
                    "provider_mode": provider_mode,
                    "quality_grade": "not_measured",
                    "effective_config": {
                        key: os.environ.get(key) for key in (
                            "ONESHOT_ONE_BRAIN_TWO_LAYER",
                            "ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS",
                            "BRIEFING_CHANGES_ENABLED",
                            "BRIEFING_CHANGES_ALLOWLIST")},
                    "render_accounting": ((artifact or {}).get("accounting")
                                           if isinstance(artifact, dict) else None),
                    "render_error": render_error,
                    "normal_route": normal_route,
                    "writer_failure_kind": writer_failure_kind,
                }
                if provider_metadata:
                    evidence["provider_metadata"] = {
                        key: value for key, value in provider_metadata.items()
                        if key != "environment"
                    }
                budget = getattr(client, "budget", None)
                if budget is not None:
                    snapshot = getattr(budget, "snapshot", None)
                    arm_status = (snapshot() if callable(snapshot) else {
                        "wire_attempts": budget.wire_attempts,
                        "requested_output_tokens": budget.requested_output_tokens,
                        "input_chars": budget.input_chars,
                        "incomplete_reasons": list(budget.incomplete_reasons),
                    })
                    comparison = getattr(client, "comparison", None)
                    aggregate_snapshot = getattr(comparison, "snapshot", None)
                    aggregate_status = (aggregate_snapshot()
                                        if callable(aggregate_snapshot) else None)
                    # Keep the arm counters at the historical top level for
                    # readers while persisting both scopes explicitly.
                    evidence["provider_status"] = dict(arm_status)
                    evidence["provider_status"]["arm"] = arm_status.get(
                        "arm", arm)
                    evidence["provider_status"]["arm_accounting"] = arm_status
                    if aggregate_status is not None:
                        evidence["provider_status"][
                            "aggregate_accounting"] = aggregate_status
                evidence["source_coverage"] = _source_coverage(
                    parsed, receipt_sources, receipt_ledger)
                # Persist each evidence item independently. If a renderer or
                # persistence phase failed, the diagnostic artifacts still
                # survive and identify the missing phase.
                for name, value in (
                        (f"{day}-parsed.json", parsed),
                        (f"{day}-memory.json", memory),
                        (f"{day}-persistence.json", persistence),
                        (f"{day}-evidence.json", evidence),
                        (f"{day}-provider-calls.json",
                         client.calls[call_offset:])):
                    try:
                        _write_json(boundary, name, value)
                    except Exception as exc:
                        errors.append(f"artifact {name} {type(exc).__name__}: {exc}")
                if hasattr(client, "raw_responses"):
                    try:
                        _write_json(
                            boundary, f"{day}-provider-raw.json",
                            client.raw_responses[raw_offset:])
                    except Exception as exc:
                        errors.append(
                            f"artifact {day}-provider-raw.json {type(exc).__name__}: {exc}")
                if isinstance(getattr(client, "requests", None), list):
                    # Optional: the grader's intake stage reads these. Not in
                    # the required-artifact set, so older runs still count.
                    try:
                        _write_json(
                            boundary, f"{day}-provider-requests.json",
                            client.requests[request_offset:])
                    except Exception as exc:
                        errors.append(
                            f"artifact {day}-provider-requests.json {type(exc).__name__}: {exc}")
                if artifact is not None:
                    for name, value in ((f"{day}-letter.html", artifact.get("html")),
                                        (f"{day}-letter.txt", artifact.get("text"))):
                        try:
                            boundary.write_artifact(name, value or "")
                        except Exception as exc:
                            errors.append(f"artifact {name} {type(exc).__name__}: {exc}")
                files = sorted(path.name for path in output_dir.iterdir())
                day_result = {
                    "parsed": parsed, "memory": memory,
                    "persistence": persistence, "artifact_files": files,
                    "errors": errors, "evidence": evidence,
                    "attempted_outbound_calls": boundary.attempt_count,
                }
                day_result["incomplete_reasons"] = _day_incomplete_reasons(
                    {"as_of": day, **day_result}, evidence,
                    boundary.attempt_count)
                day_result["complete"] = not day_result["incomplete_reasons"]
                _annotate_reason_split(day_result, [day])
                arm_result["days"][day] = day_result
                arm_result["provider_calls"].extend(client.calls[call_offset:])
                arm_result["provider_calls"][-1:]  # keep explicit list materialized
            arm_result["provider_calls"] = list(arm_result["provider_calls"])
            arm_result["blocked_attempts"] = boundary.attempt_count
            arm_result["incomplete_reasons"] = list(dict.fromkeys(
                reason for day in arm_result["days"].values()
                for reason in day["incomplete_reasons"]))
            arm_result["complete"] = not arm_result["incomplete_reasons"]
            _annotate_reason_split(arm_result)
            arm_result["quality_measurable"] = bool(arm_result["days"]) and all(
                day.get("quality_measurable") is True
                for day in arm_result["days"].values()) and not (
                arm_result["run_health_reasons"])
            if provider_metadata and "transport_test" in provider_metadata:
                transport_test = bool(provider_metadata["transport_test"])
                attempted = bool(arm_result["provider_calls"])
                arm_result["external_effects"].update({
                    "provider": bool(attempted and not transport_test),
                    "provider_attempted": attempted,
                    "provider_transport_test": bool(attempted and transport_test),
                })
    return arm_result


def run_offline_replay(fixture, *, task_root=None,
                       model="offline-provider-double",
                       base_url="https://dailynest.io", provider_factory=None,
                       _provider_client_factory=None,
                       _provider_mode="offline_provider_double",
                       _provider_metadata=None, _portable_root=False,
                       _before_memory_arm=None):
    """Run a deterministic two-arm current-engine replay.

    ``fixture`` contains ``user``, ``children``, ``days`` and optional
    ``writer_payloads``. The result is technical evidence only: it always
    reports ``mode=offline_provider_double`` and ``quality_grade=not_measured``.
    """
    if not isinstance(fixture, dict):
        raise OfflineReplayError("fixture must be a dictionary")
    fixture = _json_copy(fixture, "fixture")
    if provider_factory is not None and not callable(provider_factory):
        raise OfflineReplayError("provider_factory must be callable")
    user = fixture.get("user")
    children = fixture.get("children")
    if not isinstance(user, dict) or not isinstance(children, list):
        raise OfflineReplayError("fixture user and children are required")
    days = _fixture_days(fixture)
    if task_root is None:
        task_root = Path("/private/tmp") / f"dailynest-5a-{uuid.uuid4().hex}"
    baseline_root, memory_root = _arm_roots(task_root, portable=_portable_root)
    source_spec = fixture.get("writer_payloads") or {}
    code_metadata = _code_metadata()
    baseline = _run_arm("baseline", baseline_root, fixture, days,
                        model, source_spec, base_url, code_metadata,
                        provider_factory, _provider_client_factory,
                        _provider_mode, _provider_metadata)
    if _before_memory_arm is not None:
        _before_memory_arm(baseline)
    arms = {
        "baseline": baseline,
        "memory": _run_arm("memory", memory_root, fixture, days, model,
                            source_spec, base_url, code_metadata, provider_factory,
                            _provider_client_factory, _provider_mode,
                            _provider_metadata),
    }
    parity_reasons = []
    for arm_name in ("baseline", "memory"):
        if (_arm_initial_parity_view(arms[arm_name]) !=
                _arm_initial_parity_view(arms["baseline"])):
            parity_reasons.append(f"initial_context:{arm_name}")
    final_differences = []
    for day in (item["as_of"] for item in days):
        baseline = arms["baseline"]["days"][day]["persistence"]["after"]
        memory = arms["memory"]["days"][day]["persistence"]["after"]
        if _parity_view(baseline) != _parity_view(memory):
            final_differences.append(f"operational_state:{day}")
    if parity_reasons:
        parity = {"complete": False, "reasons": parity_reasons,
                  "final_differences": final_differences}
    else:
        parity = {"complete": True, "reasons": [],
                  "final_differences": final_differences}
    incomplete_reasons = list(dict.fromkeys(
        reason for arm in arms.values()
        for reason in arm["incomplete_reasons"]))
    incomplete_reasons.extend(reason for reason in parity_reasons
                              if reason not in incomplete_reasons)
    return {
        "mode": _provider_mode,
        "quality_grade": "not_measured",
        "integration": {
            "context_only": "accepted_4g3c",
            "normal_parsed_route": "exercised_4g3c",
        },
        "safety_scope": "inspected in-process synchronous path only",
        "days": {day["as_of"]: True for day in days},
        "arms": arms,
        "parity": parity,
        "incomplete_reasons": incomplete_reasons,
        "complete": not incomplete_reasons,
        # Each arm can be graded on its own when its own run was healthy;
        # a budget hiccup in one arm no longer hides the other's letter.
        "quality_measurable_by_arm": {
            name: bool(arm.get("quality_measurable"))
            for name, arm in arms.items()},
    }


replay_offline = run_offline_replay
