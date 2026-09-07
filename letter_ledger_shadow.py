"""Coordinator for the no-send, query-only household source journal."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
from typing import Callable, Optional

from letter_ledger_journal import Journal
from delivery_guard import forbid_delivery
from letter_ledger_renderer import render_journal_letter
from letter_ledger_sources import (
    GmailMailbox, GoogleCalendarMailbox, collect_household_sources,
)
from letter_ledger_writer import (
    OP_SCHEMA_VERSION, PROMPT_VERSION, apply_writer_response,
    replay_no_fact_decisions, request_writer_operations,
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
    day = day or now.date().isoformat()
    db_path = Path(os.environ.get("DATABASE_PATH") or
                   Path(__file__).parent / "data" / "dailynest.db")
    journal_path = _root_dir() / "journal" / f"{_local(user_email)}.sqlite"
    journal_existed = journal_path.exists()
    opened = Journal.open_checked(journal_path, now=now)
    if opened.journal is None:
        report = {"ok": False, "day": day, "email": user_email,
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
        journal = Journal(journal_path)
    old_json = _root_dir() / f"{_local(user_email)}.plain.json"
    preserved = journal.preserve_plain_artifact(old_json, now)
    reader_factory = reader_factory or ShadowCustomerReader
    writer = writer or request_writer_operations
    report = {"ok": False, "day": day, "email": user_email,
              "flavor": "plain-journal", "preserved_plain_artifact": preserved}
    report["rebuilt_from"] = rebuilt_from
    delivery_guard = forbid_delivery()
    delivery_guard.__enter__()
    try:
        with reader_factory(db_path) as reader:
            user = reader.user(user_id)
            if not user:
                raise ValueError("target user unavailable through read-only reader")
            household_id = user.get("household_id") or user_id
            run_id = (f"run_{day}_{_local(user_email)}_" +
                      now.astimezone(timezone.utc).strftime("%H%M%S"))
            journal.start_run(run_id, household_id, day, now)

            def default_gmail(member):
                credentials = reader.google_credentials(member["id"])
                if credentials is None:
                    raise ValueError(f"no Gmail grant for {member['id']}")
                return GmailMailbox(GmailClient(credentials=credentials))

            def default_calendar(member):
                credentials = reader.google_credentials(member["id"])
                return GoogleCalendarMailbox(
                    credentials, reader.google_scopes(member["id"]))

            intake = collect_household_sources(
                reader, household_id, datetime(2026, 5, 1, tzinfo=timezone.utc),
                gmail_factory=gmail_factory or default_gmail, now=now,
                calendar_factory=(calendar_factory or default_calendar),
                since_for_account=lambda account_id: (
                    (journal.source_cursor(account_id, "gmail") - timedelta(days=1))
                    if journal.source_cursor(account_id, "gmail")
                    else datetime(2026, 5, 1, tzinfo=timezone.utc)))
        discovered = journal.journal_sources(intake.sources)
        replayed = replay_no_fact_decisions(
            journal, PROMPT_VERSION, OP_SCHEMA_VERSION)
        seen = set()
        batches = []
        started = datetime.now(timezone.utc)
        for _ in range(ShadowRunBudget().max_batches):
            if datetime.now(timezone.utc) - started >= ShadowRunBudget().max_elapsed:
                break
            batch = journal.claim_batch(ShadowRunBudget().batch_size, now,
                                        exclude_source_ids=seen)
            if not batch:
                break
            seen.update(source.source_id for source in batch)
            operations, meta = writer(batch, journal.visible_graph())
            result = apply_writer_response(
                journal, operations, batch, now,
                writer_model=meta["model"],
                prompt_version=meta["prompt_version"],
                schema_version=meta["schema_version"])
            batches.append({"source_count": len(batch), **meta, **result})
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
