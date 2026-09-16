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
import subprocess
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from briefing_checkpoints import CheckpointContext, Checkpoints
from briefing_memory_restart import run_memory_stage
from current_engine_memory_rehearsal import isolated_rehearsal
from database import Database


class OfflineReplayError(ValueError):
    """The frozen replay input is not safe to run locally."""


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
    for item in days:
        if not isinstance(item, dict):
            raise OfflineReplayError("each fixture day must be a dictionary")
        day = _require_day(item.get("as_of"))
        sources = item.get("sources") or []
        if not isinstance(sources, list) or any(not isinstance(x, dict)
                                                for x in sources):
            raise OfflineReplayError("day sources must be dictionaries")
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
        payload = self._payload_factory(len(self.calls))
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=json.dumps(payload))])


@contextmanager
def _replay_environment(email):
    values = {
        "ONESHOT_ONE_BRAIN_TWO_LAYER": "1",
        "ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS": email,
        "SCHOOL_CALENDAR_LOOKUP": "0",
        "BRIEFING_CHANGES_ENABLED": "1",
        "BRIEFING_CHANGES_ALLOWLIST": email,
    }
    previous = {key: os.environ.get(key) for key in values}
    try:
        for key, value in values.items():
            os.environ[key] = value
        yield
    finally:
        for key, old in previous.items():
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old


def _arm_roots(task_root):
    stem = Path(task_root).expanduser().resolve(strict=False)
    if stem.parent != Path("/private/tmp") or not stem.name.startswith("dailynest-"):
        raise OfflineReplayError("task-owned replay root required")
    return (stem.with_name(stem.name + "-baseline"),
            stem.with_name(stem.name + "-memory"))


def _seed_db(db, user, children):
    email = str(user.get("email") or "").strip()
    google_id = str(user.get("google_id") or f"offline-{uuid.uuid4().hex}")
    if not email:
        raise OfflineReplayError("fixture user email is required")
    user_id = db.create_user(
        email, google_id, display_name=user.get("display_name"))
    for child in children:
        if not isinstance(child, dict) or not str(child.get("name") or "").strip():
            raise OfflineReplayError("each child needs a name")
        db.add_child(
            user_id, str(child["name"]), school=child.get("school"),
            class_identifier=child.get("class_identifier"),
            keywords=child.get("keywords"), nicknames=child.get("nicknames"),
            grade=child.get("grade"))
    return user_id


def _checkpoint_context(db, day, user_id, arm, sources):
    user = db.get_user(user_id) or {}
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    slot = f"{day}T07:00:00-04:00"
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
                 "source_email_id"), "pending_events"),
            "action_items": (
                ("item_id", "task", "deadline", "done", "source_email_id"),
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
    found = []
    if isinstance(value, dict):
        kind = str(value.get("kind") or value.get("type") or "").lower()
        if kind == "event":
            found.append(value)
        for child in value.values():
            found.extend(_typed_event_updates(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(_typed_event_updates(child))
    return found


def _persist_operational(db, user_id, parsed, sources, base_url):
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
        parsed = apply_writer_state_updates(db, user_id, parsed, sources, True)
        parsed = persist_one_brain_letter(db, user_id, parsed, base_url)
        parsed = apply_writer_state_updates(db, user_id, parsed, sources, False)
        outcome["completed"] = True
    except Exception as exc:  # preserve partial local state and artifacts
        outcome["error"] = f"{type(exc).__name__}: {exc}"
    outcome["after"] = _operational_snapshot(db, user_id)
    return parsed, outcome


def _write_json(boundary, name, value):
    boundary.write_artifact(
        name, json.dumps(value, sort_keys=True, ensure_ascii=False,
                         default=str, indent=2).encode("utf-8"))


def _run_arm(arm, arm_root, fixture, days, model, source_spec, base_url,
             code_metadata):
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
    with isolated_rehearsal(arm_root, db_path, output_dir) as boundary:
        with _replay_environment(email):
            db = Database(str(db_path))
            user_id = _seed_db(db, user, children)
            arm_result["user_id"] = user_id
            for day_info in days:
                day = day_info["as_of"]
                sources = day_info["sources"]
                client = _ProviderDouble(
                    lambda _attempt, arm=arm, day=day, sources=sources: _payload_for(
                        source_spec, arm, day, {}, sources))
                parsed = None
                memory = {"incomplete": False, "rejected": []}
                errors = []
                writer_phase = "pending"
                if arm == "baseline":
                    parsed = __import__("oneshot_digest").run_oneshot_digest(
                        db, user_id, model=model, client=client, emails=sources,
                        persist=False, strict_shadow=True, check=False,
                        as_of=day, caller_prefix="offline-replay.baseline")
                    if isinstance(parsed, dict) and parsed.get("error"):
                        errors.append(str(parsed["error"]))
                        writer_phase = "failed"
                    else:
                        writer_phase = "completed"
                else:
                    context = _checkpoint_context(db, day, user_id, arm, sources)

                    def write_fn(snapshot, frozen_sources):
                        import oneshot_digest
                        snapshot = copy.deepcopy(snapshot)
                        payload = _payload_for(
                            source_spec, arm, day, snapshot, frozen_sources)
                        # Keep the actual provider response deterministic while
                        # allowing the test fixture to choose its JSON body.
                        client._payload_factory = lambda _attempt: payload
                        result = oneshot_digest._brief_gathered(
                            db.get_user(user_id), db.get_user_children(user_id),
                            frozen_sources, day, client, model, user_id,
                            remember_block="", caller="offline-replay.memory",
                            one_brain=True, require_all=True,
                            memory_snapshot=snapshot)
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
                    except Exception as exc:
                        errors.append(f"{type(exc).__name__}: {exc}")
                        parsed = {"summary": "", "events": [],
                                  "action_items": [], "schedule_changes": [],
                                  "items_to_bring": [], "coming_up": []}
                        memory["incomplete"] = True
                        memory["rejected"].append({
                            "reason": "stage_error", "error": str(exc)[:300]})
                        writer_phase = "failed"
                    else:
                        writer_phase = "completed"
                    if memory.get("rejected"):
                        memory["incomplete"] = True

                parsed = parsed if isinstance(parsed, dict) else {}
                if writer_phase == "failed":
                    persistence = {
                        "attempted": False, "completed": False,
                        "customer_db": False, "error": "writer failed",
                        "after": _operational_snapshot(db, user_id),
                    }
                    memory["incomplete"] = True
                else:
                    parsed, persistence = _persist_operational(
                        db, user_id, parsed, sources, base_url)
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
                    "input_hash": _json_digest({
                        "as_of": day, "sources": sources, "model": model,
                        "config": {key: os.environ.get(key) for key in (
                            "ONESHOT_ONE_BRAIN_TWO_LAYER",
                            "ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS",
                            "BRIEFING_CHANGES_ENABLED",
                            "BRIEFING_CHANGES_ALLOWLIST")},
                    }),
                    "code": code_metadata,
                    "model": model,
                    "provider_mode": "offline_provider_double",
                    "quality_grade": "not_measured",
                    "render_accounting": ((artifact or {}).get("accounting")
                                           if isinstance(artifact, dict) else None),
                    "render_error": render_error,
                }
                # Persist each evidence item independently. If a renderer or
                # persistence phase failed, the diagnostic artifacts still
                # survive and identify the missing phase.
                for name, value in (
                        (f"{day}-parsed.json", parsed),
                        (f"{day}-memory.json", memory),
                        (f"{day}-persistence.json", persistence),
                        (f"{day}-evidence.json", evidence),
                        (f"{day}-provider-calls.json", client.calls)):
                    try:
                        _write_json(boundary, name, value)
                    except Exception as exc:
                        errors.append(f"artifact {name} {type(exc).__name__}: {exc}")
                if artifact is not None:
                    for name, value in ((f"{day}-letter.html", artifact.get("html")),
                                        (f"{day}-letter.txt", artifact.get("text"))):
                        try:
                            boundary.write_artifact(name, value or "")
                        except Exception as exc:
                            errors.append(f"artifact {name} {type(exc).__name__}: {exc}")
                files = sorted(path.name for path in output_dir.iterdir())
                arm_result["days"][day] = {
                    "parsed": parsed, "memory": memory,
                    "persistence": persistence, "artifact_files": files,
                    "errors": errors, "evidence": evidence,
                    "attempted_outbound_calls": boundary.attempt_count,
                }
                arm_result["provider_calls"].extend(client.calls)
                arm_result["provider_calls"][-1:]  # keep explicit list materialized
            arm_result["provider_calls"] = list(arm_result["provider_calls"])
            arm_result["blocked_attempts"] = boundary.attempt_count
    return arm_result


def run_offline_replay(fixture, *, task_root=None,
                       model="offline-provider-double",
                       base_url="https://dailynest.io"):
    """Run a deterministic two-arm current-engine replay.

    ``fixture`` contains ``user``, ``children``, ``days`` and optional
    ``writer_payloads``. The result is technical evidence only: it always
    reports ``mode=offline_provider_double`` and ``quality_grade=not_measured``.
    """
    if not isinstance(fixture, dict):
        raise OfflineReplayError("fixture must be a dictionary")
    fixture = _json_copy(fixture, "fixture")
    user = fixture.get("user")
    children = fixture.get("children")
    if not isinstance(user, dict) or not isinstance(children, list):
        raise OfflineReplayError("fixture user and children are required")
    days = _fixture_days(fixture)
    if task_root is None:
        task_root = Path("/private/tmp") / f"dailynest-5a-{uuid.uuid4().hex}"
    baseline_root, memory_root = _arm_roots(task_root)
    source_spec = fixture.get("writer_payloads") or {}
    code_metadata = _code_metadata()
    return {
        "mode": "offline_provider_double",
        "quality_grade": "not_measured",
        "integration": {"context_only": "pending_4g3"},
        "safety_scope": "inspected in-process synchronous path only",
        "days": {day["as_of"]: True for day in days},
        "arms": {
            "baseline": _run_arm("baseline", baseline_root, fixture, days,
                                  model, source_spec, base_url, code_metadata),
            "memory": _run_arm("memory", memory_root, fixture, days, model,
                                source_spec, base_url, code_metadata),
        },
    }


replay_offline = run_offline_replay
