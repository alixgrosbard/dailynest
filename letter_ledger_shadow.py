"""Coordinator for the no-send, query-only household source journal."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Callable, Optional

from letter_ledger_journal import Journal
from delivery_guard import forbid_delivery
from letter_ledger_renderer import render_journal_letter
from letter_ledger_sources import (
    GmailMailbox, GoogleCalendarMailbox, collect_household_sources,
)
from letter_ledger_writer import (
    MAX_WRITER_PROMPT_CHARS, OP_SCHEMA_VERSION, PROMPT_VERSION,
    apply_writer_response, build_writer_prompt, replay_no_fact_decisions,
    request_writer_operations,
)


@dataclass(frozen=True)
class ShadowRunBudget:
    max_batches: int = 12
    batch_size: int = 40
    max_elapsed: timedelta = timedelta(minutes=20)


def run_household_journal(*, journal: Journal, household_id: str,
                          interpret_batch: Callable, now: Optional[datetime] = None,
                          budget: ShadowRunBudget = ShadowRunBudget()):
    """Process bounded sequential batches. Delivery is not an accepted dependency."""
    now = now or datetime.now(timezone.utc)
    started_monotonic = time.monotonic()
    started = now
    batches = 0
    processed = 0
    seen = set()
    stop_reason = "queue_empty"
    while batches < budget.max_batches:
        if datetime.now(timezone.utc) - started >= budget.max_elapsed:
            stop_reason = "time_budget"
            break
        batch = journal.claim_batch(budget.batch_size, now,
                                    exclude_source_ids=seen)
        if not batch:
            break
        seen.update(source.source_id for source in batch)
        decisions = interpret_batch(batch)
        for source in batch:
            decision_id = decisions.get(source.source_id)
            if decision_id:
                journal.finish_source(source.source_id, decision_id)
                processed += 1
            else:
                journal.release_source(source.source_id, "missing validated decision")
        batches += 1
    else:
        stop_reason = "batch_budget"
    progress = journal.queue_progress(now)
    if progress["pending"] == 0:
        stop_reason = "queue_empty"
    return {
        "ok": True,
        "household_id": household_id,
        "batch_count": batches,
        "processed": processed,
        "stop_reason": stop_reason,
        "proof": {"email_sent": False, "customer_tables_written": False},
        **progress,
    }


def journal_shadow_enabled_for(email):
    """A second, narrow allowlist. Empty means the replacement stays dark."""
    if (os.environ.get("LETTER_LEDGER_JOURNAL_SHADOW_ENABLED") or "").strip().lower() \
            not in {"1", "true", "yes", "on"}:
        return False
    allowed = {
        value.strip().casefold()
        for value in (os.environ.get("LETTER_LEDGER_JOURNAL_SHADOW_EMAILS") or "").split(",")
        if value.strip()
    }
    return email.strip().casefold() in allowed


def _root_dir():
    database_path = os.environ.get("DATABASE_PATH") or "/var/data/dailynest.db"
    return Path(database_path).resolve().parent / "letter_ledger"


def _local(email):
    return re.sub(r"[^a-z0-9._-]+", "", email.casefold().split("@")[0])[:40]


def _household_key(household_id):
    readable = re.sub(r"[^a-z0-9._-]+", "-", str(household_id).casefold()).strip("-")[:24]
    digest = hashlib.sha256(str(household_id).encode("utf-8")).hexdigest()[:12]
    return f"{readable or 'household'}-{digest}"


def _graph_revision(graph):
    body = json.dumps(graph, sort_keys=True, default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _fit_writer_batch(batch, graph):
    fitted = list(batch)
    while len(fitted) > 1:
        contract = build_writer_prompt(
            fitted, graph, PROMPT_VERSION, OP_SCHEMA_VERSION)
        if len(contract) <= MAX_WRITER_PROMPT_CHARS:
            break
        fitted.pop()
    return fitted


def _artifact(email, day, suffix, body):
    folder = _root_dir() / "runs"
    folder.mkdir(parents=True, exist_ok=True)
    clock = datetime.now().strftime("%H%M%S")
    path = folder / f"{day}_{clock}_{_local(email)}.plain.{suffix}"
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(body, encoding="utf-8")
    os.replace(temporary, path)
    return str(path)


def run_application_shadow(user_id, user_email, day=None, rebuild=False,
                           *, reader_factory=None, gmail_factory=None,
                           calendar_factory=None, writer=None, now=None):
    """Run the upgraded plain shadow against read-only customer state."""
    from letter_ledger_shadow_reader import ShadowCustomerReader
    from gmail_client import GmailClient

    now = now or datetime.now(timezone.utc)
    started_monotonic = time.monotonic()
    day = day or now.date().isoformat()
    db_path = Path(os.environ.get("DATABASE_PATH") or
                   Path(__file__).parent / "data" / "dailynest.db")
    reader_factory = reader_factory or ShadowCustomerReader
    with reader_factory(db_path) as resolver:
        target = resolver.user(user_id)
        if not target:
            return {"ok": False, "day": day, "email": user_email,
                    "mode": "journal", "claim_consumed": False,
                    "status": "refused", "error": "target user unavailable"}
        household_id = str(target.get("household_id") or user_id)
    journal_path = (_root_dir() / "journal" /
                    f"{_household_key(household_id)}.sqlite")
    journal_existed = journal_path.exists()
    opened = Journal.open_checked(journal_path, now=now,
                                  allow_rebuild=rebuild,
                                  household_id=household_id)
    if opened.journal is None:
        report = {"ok": False, "day": day, "email": user_email,
                  "mode": "journal", "claim_consumed": True,
                  "state_corrupt": True,
                  "status": "failed", "failure": opened.failure,
                  "proof": {"email_sent": False,
                            "customer_tables_written": False}}
        report["json_path"] = _artifact(
            user_email, day, "json", json.dumps(report, indent=2))
        return report
    journal = opened.journal
    rebuilt_from = None
    if rebuild and journal_existed:
        rebuilt_from = journal.preserve_for_rebuild(now)
        journal = Journal(journal_path, household_id=household_id)
    old_json = _root_dir() / f"{_local(user_email)}.plain.json"
    preserved = journal.preserve_plain_artifact(old_json, now)
    writer = writer or request_writer_operations
    report = {"ok": False, "day": day, "email": user_email,
              "mode": "journal", "claim_consumed": True,
              "flavor": "plain-journal", "preserved_plain_artifact": preserved}
    report["rebuilt_from"] = rebuilt_from
    delivery_guard = forbid_delivery()
    delivery_guard.__enter__()
    try:
        with reader_factory(db_path) as reader:
            user = reader.user(user_id)
            if not user:
                raise ValueError("target user unavailable through read-only reader")
            run_id = (f"run_{day}_{_household_key(household_id)}_"
                      f"{_local(user_email)}_" +
                      now.astimezone(timezone.utc).strftime("%H%M%S"))
            if not journal.start_run(run_id, household_id, day, now):
                report.update({
                    "ok": True, "household_id": household_id,
                    "status": "skipped", "stop_reason": "household_day_already_claimed",
                    "proof": {"email_sent": False,
                              "customer_tables_written": False},
                })
                report["json_path"] = _artifact(
                    user_email, day, "json", json.dumps(report, indent=2))
                return report
            children = []
            for member in reader.household_members(household_id):
                try:
                    member_children = reader.children(member["id"])
                except (AttributeError, sqlite3.Error):
                    member_children = []
                for child in member_children:
                    children.append({key: child.get(key) for key in (
                        "name", "grade", "school") if child.get(key)})
            household_context = {
                "as_of": day,
                "timezone": user.get("timezone") or "America/New_York",
                "children": children,
            }

            def default_gmail(member):
                credentials = reader.google_credentials(member["id"])
                if credentials is None:
                    raise ValueError(f"no Gmail grant for {member['id']}")
                return GmailMailbox(GmailClient(credentials=credentials))

            def default_calendar(member):
                credentials = reader.google_credentials(member["id"])
                return GoogleCalendarMailbox(
                    credentials, reader.google_scopes(member["id"]))

            source_count_before = len(journal.source_rows())
            intake = collect_household_sources(
                reader, household_id, datetime(2026, 5, 1, tzinfo=timezone.utc),
                gmail_factory=gmail_factory or default_gmail, now=now,
                calendar_factory=(calendar_factory or default_calendar),
                on_sources=journal.journal_sources,
                since_for_account=lambda account_id: (
                    (journal.source_cursor(account_id, "gmail") - timedelta(days=1))
                    if journal.source_cursor(account_id, "gmail")
                    else datetime(2026, 5, 1, tzinfo=timezone.utc)))
            journal.journal_sources(intake.sources)
            for account_id in intake.completed_gmail_accounts:
                journal.set_source_checkpoint(account_id, "gmail", now)
        discovered = len(journal.source_rows()) - source_count_before
        try:
            from llm_client import resolve_model
            current_writer_model = resolve_model(
                os.environ.get("LETTER_LEDGER_WRITER_MODEL") or
                "claude-sonnet-4-6")
        except Exception:
            current_writer_model = (os.environ.get("LETTER_LEDGER_WRITER_MODEL")
                                    or "claude-sonnet-4-6")
        replayed = replay_no_fact_decisions(
            journal, PROMPT_VERSION, OP_SCHEMA_VERSION, current_writer_model)
        seen = set()
        batches = []
        for _ in range(ShadowRunBudget().max_batches):
            if (time.monotonic() - started_monotonic >=
                    ShadowRunBudget().max_elapsed.total_seconds()):
                break
            batch = journal.claim_batch(ShadowRunBudget().batch_size, now,
                                        exclude_source_ids=seen)
            if not batch:
                break
            seen.update(source.source_id for source in batch)
            writer_graph = journal.visible_graph()
            writer_graph["household_context"] = household_context
            fitted = _fit_writer_batch(batch, writer_graph)
            for source in batch[len(fitted):]:
                journal.release_source(source.source_id, "deferred by prompt budget")
            batch = fitted
            try:
                operations, meta = writer(batch, writer_graph)
            except Exception as error:
                for source in batch:
                    journal.release_source(
                        source.source_id, f"writer failed: {type(error).__name__}")
                batches.append({"source_count": len(batch), "applied": 0,
                                "rejected": len(batch),
                                "error": f"{type(error).__name__}: {error}"})
                audit = getattr(error, "audit", None)
                if audit:
                    attempt_id = "attempt_" + hashlib.sha256(
                        (run_id + "\x1f" + "\x1f".join(
                            source.source_id for source in batch)).encode("utf-8")
                    ).hexdigest()[:24]
                    journal.record_writer_attempt(
                        attempt_id=attempt_id, run_id=run_id,
                        source_ids=[source.source_id for source in batch],
                        writer_model=audit.get("model") or "unknown",
                        prompt_version=audit.get("prompt_version") or PROMPT_VERSION,
                        schema_version=audit.get("schema_version") or OP_SCHEMA_VERSION,
                        prompt=audit.get("prompt") or "",
                        raw_response=audit.get("raw_response") or "",
                        validated_ops=[], rejected_ops=[{
                            "reason": f"{type(error).__name__}: {error}"}],
                        graph_revision=_graph_revision(writer_graph),
                        created_at=datetime.now(timezone.utc))
                break
            result = apply_writer_response(
                journal, operations, batch, now,
                writer_model=meta["model"],
                prompt_version=meta["prompt_version"],
                schema_version=meta["schema_version"],
                household_context=household_context)
            graph_revision = _graph_revision(journal.visible_graph())
            attempt_id = "attempt_" + hashlib.sha256(
                (run_id + "\x1f" + "\x1f".join(
                    source.source_id for source in batch)).encode("utf-8")
            ).hexdigest()[:24]
            journal.record_writer_attempt(
                attempt_id=attempt_id, run_id=run_id,
                source_ids=[source.source_id for source in batch],
                writer_model=meta["model"],
                prompt_version=meta["prompt_version"],
                schema_version=meta["schema_version"],
                prompt=meta.get("_audit_prompt") or build_writer_prompt(
                    batch, writer_graph, meta["prompt_version"],
                    meta["schema_version"]),
                raw_response=meta.get("_audit_response") or json.dumps(
                    {"decisions": operations}, sort_keys=True, default=str),
                validated_ops=result["applied_operations"],
                rejected_ops=result["errors"], graph_revision=graph_revision,
                created_at=datetime.now(timezone.utc))
            public_meta = {key: value for key, value in meta.items()
                           if not key.startswith("_audit_")}
            public_result = {key: value for key, value in result.items()
                             if key != "applied_operations"}
            batches.append({"source_count": len(batch), **public_meta, **public_result,
                            "graph_revision": graph_revision})
        graph = journal.visible_graph()
        html, text = render_journal_letter(graph, as_of=day)
        progress = journal.queue_progress(now)
        report.update({
            "ok": True, "household_id": household_id,
            "accounts_attempted": intake.accounts_attempted,
            "sources_discovered": len(intake.sources),
            "sources_new": discovered, "unsupported": intake.unsupported,
            "no_fact_sources_replayed": replayed,
            "excluded": intake.excluded, "batches": batches,
            "source_kind_counts": journal.source_kind_counts(),
            "decision_counts": journal.decision_counts(),
            "batch_count": len(batches), **progress,
            "stop_reason": ("queue_empty" if progress["pending"] == 0
                            else "run_budget_or_unaddressed_sources"),
            "proof": {"email_sent": False,
                      "customer_tables_written": False},
        })
        report["html_path"] = _artifact(user_email, day, "html", html)
        report["text_path"] = _artifact(user_email, day, "txt", text)
        journal.finish_run(run_id, "complete", datetime.now(timezone.utc),
                           len(batches), report["stop_reason"], report)
        report["json_path"] = _artifact(
            user_email, day, "json", json.dumps(report, indent=2, default=str))
        return report
    except Exception as error:
        report.update({"error": f"{type(error).__name__}: {error}",
                       "proof": {"email_sent": False,
                                 "customer_tables_written": False}})
        if "run_id" in locals():
            journal.finish_run(run_id, "failed", datetime.now(timezone.utc),
                               len(locals().get("batches", [])), "error", report)
        report["json_path"] = _artifact(
            user_email, day, "json", json.dumps(report, indent=2, default=str))
        return report
    finally:
        delivery_guard.__exit__(None, None, None)
        journal.close()
