"""Coordinator for the no-send, query-only household source journal."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import hashlib
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
import uuid
from typing import Callable, Optional

import db_portable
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
    intake_max_elapsed: timedelta = timedelta(minutes=5)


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
        "source_completeness_verified": False,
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


def _journal_dir():
    """Where the working copy of a household journal lives while a run uses it.

    Deliberately NOT the persistent disk: the journal is a SQLite file, and a
    file on the disk ties the web service to one instance. The working copy
    is rebuilt from ``report_store`` when it is missing (see
    ``_restore_journal``) and copied back after every run (``_upload_journal``).
    ``LETTER_LEDGER_JOURNAL_DIR`` overrides the folder (tests, a bigger temp
    volume).
    """
    override = (os.environ.get("LETTER_LEDGER_JOURNAL_DIR") or "").strip()
    if override:
        return Path(override)
    return Path(tempfile.gettempdir()) / "dailynest_ledger_journal"


JOURNAL_REPORT_NAMESPACE = "letter_ledger_journal"
RUNS_REPORT_NAMESPACE = "letter_ledger_runs"


def _journal_fallback_dir():
    """Local stand-in for the report store's journal copies when R2 is not
    configured. Only used until the R2 env vars exist."""
    return _root_dir() / "journal_store"


def _restore_journal(journal_path):
    """If the working copy is missing, fetch the last uploaded one.

    Returns True when a copy was restored. Never raises: a missing or
    unreadable copy simply means the journal starts over, which is the
    accepted cost of keeping it off the disk."""
    import report_store
    try:
        if journal_path.exists():
            return False
        data = report_store.get(
            f"{JOURNAL_REPORT_NAMESPACE}/{journal_path.name}",
            fallback_dir=_journal_fallback_dir())
        if not data:
            return False
        journal_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = journal_path.with_name(journal_path.name + ".restore.tmp")
        temporary.write_bytes(data)
        os.replace(temporary, journal_path)
        print(f"[ledger-journal] restored {journal_path.name} "
              f"({len(data)} bytes) from the report store")
        return True
    except Exception as error:
        print(f"[ledger-journal] restore skipped: "
              f"{type(error).__name__}: {error}")
        return False


def _upload_journal(journal_path):
    """Copy a consistent snapshot of the journal to the report store.

    Uses SQLite's online backup so the upload is never a half-written WAL
    file. Never raises; a failed upload is logged and the next run tries
    again."""
    import report_store
    snapshot = None
    try:
        if not journal_path.exists():
            return None
        snapshot = journal_path.with_name(journal_path.name + ".upload.tmp")
        source = sqlite3.connect(str(journal_path), timeout=30)
        try:
            target = sqlite3.connect(str(snapshot), timeout=30)
            try:
                source.backup(target)
            finally:
                target.close()
        finally:
            source.close()
        where = report_store.put(
            f"{JOURNAL_REPORT_NAMESPACE}/{journal_path.name}",
            snapshot.read_bytes(), "application/vnd.sqlite3",
            fallback_dir=_journal_fallback_dir())
        if not where:
            print(f"[ledger-journal] upload of {journal_path.name} failed")
        return where
    except Exception as error:
        print(f"[ledger-journal] upload skipped: "
              f"{type(error).__name__}: {error}")
        return None
    finally:
        if snapshot is not None:
            try:
                snapshot.unlink()
            except OSError:
                pass


def _local(email):
    return re.sub(r"[^a-z0-9._-]+", "", email.casefold().split("@")[0])[:40]


def _household_key(household_id):
    readable = re.sub(r"[^a-z0-9._-]+", "-", str(household_id).casefold()).strip("-")[:24]
    digest = hashlib.sha256(str(household_id).encode("utf-8")).hexdigest()[:12]
    return f"{readable or 'household'}-{digest}"


def _graph_revision(graph):
    body = json.dumps(graph, sort_keys=True, default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _household_children(reader, household_id):
    children = []
    seen = set()
    for member in reader.household_members(household_id):
        try:
            member_children = reader.children(member["id"])
        except (AttributeError,) + db_portable.db_errors():
            member_children = []
        for child in member_children:
            identity = (("id", str(child["id"])) if child.get("id") is not None
                        else ("name", str(child.get("name") or "").casefold(),
                              str(child.get("school") or "").casefold()))
            if identity in seen:
                continue
            seen.add(identity)
            children.append({key: child.get(key) for key in (
                "id", "name", "grade", "current_grade", "school", "school_year")
                if child.get(key) is not None and child.get(key) != ""})
    return children


def _fit_writer_batch(batch, graph):
    fitted = list(batch)
    while fitted:
        contract = build_writer_prompt(
            fitted, graph, PROMPT_VERSION, OP_SCHEMA_VERSION)
        if len(contract) <= MAX_WRITER_PROMPT_CHARS:
            break
        fitted.pop()
    return fitted


def _is_writer_timeout(error):
    text = f"{type(error).__name__}: {error}".casefold()
    return "timeout" in text or "timed out" in text


def _record_writer_failure(journal, batches, run_id, batch, writer_graph, error):
    batches.append({"source_count": len(batch), "applied": 0,
                    "rejected": len(batch),
                    "error": f"{type(error).__name__}: {error}"})
    audit = getattr(error, "audit", None)
    if not audit:
        return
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


def _retry_writer_batch(journal, writer, batch, writer_graph, seen, batches,
                        run_id, started_monotonic, max_elapsed, now):
    """Call the writer, shrinking a timed-out batch by half while time remains.

    Returns (operations, meta, used_batch) on success. Returns None when the
    batch could not be written this run; every source has already been
    released and audited, and a one-source timeout stays in ``seen`` so this
    run does not spin on it again.
    """
    current = batch
    while True:
        try:
            operations, meta = writer(current, writer_graph)
            return operations, meta, current
        except Exception as error:
            _record_writer_failure(journal, batches, run_id, current,
                                   writer_graph, error)
            for source in current:
                journal.release_source(
                    source.source_id, f"writer failed: {type(error).__name__}")
            time_remains = ((time.monotonic() - started_monotonic) <
                            max_elapsed.total_seconds())
            if _is_writer_timeout(error) and len(current) > 1 and time_remains:
                half = len(current) // 2
                retry_half = current[:half]
                unused_half = current[half:]
                seen.difference_update(
                    source.source_id for source in unused_half)
                retry_ids = [source.source_id for source in retry_half]
                reclaimed = journal.claim_specific(retry_ids, now)
                if len(reclaimed) != len(retry_ids):
                    for source in reclaimed:
                        journal.release_source(
                            source.source_id,
                            "writer retry reclaim incomplete")
                    return None
                current = reclaimed
                continue
            return None


def _source_body_budget(source, graph):
    """Return a serialized-prompt-safe prefix length, including JSON escaping."""
    target = MAX_WRITER_PROMPT_CHARS - 2048

    def fits(length):
        candidate = replace(source, body=(source.body or "")[:length],
                            content_digest="")
        return len(build_writer_prompt(
            [candidate], graph, PROMPT_VERSION, OP_SCHEMA_VERSION)) <= target

    if not fits(0):
        return 0
    low, high = 0, len(source.body or "")
    while low < high:
        middle = (low + high + 1) // 2
        if fits(middle):
            low = middle
        else:
            high = middle - 1
    return low


def _source_coverage_issues(journal):
    issues = []
    for row in journal.source_rows():
        metadata = json.loads(row.get("metadata") or "{}")
        reasons = []
        if metadata.get("coverage") in {"partial", "unknown"}:
            reasons.append(f"coverage_{metadata['coverage']}")
        if metadata.get("original_source_archived") is False:
            reasons.append("original_source_not_archived")
        if row.get("extraction_status") in {"failed", "unsupported"}:
            reasons.append(f"extraction_{row['extraction_status']}")
        if reasons:
            issues.append({"source_id": row["source_id"], "reasons": reasons})
    return issues


def _processing_complete(progress, intake_unsupported, capacity_errors,
                         intake_complete=True):
    return not (progress.get("pending") or progress.get("claimed") or
                progress.get("failed") or progress.get("unsupported") or
                intake_unsupported or capacity_errors or not intake_complete)


_ARTIFACT_TYPES = {"html": "text/html; charset=utf-8",
                   "txt": "text/plain; charset=utf-8",
                   "json": "application/json"}


def _artifact(email, day, suffix, body):
    """Store one run artifact through the report store. Returns where it
    landed (a local path in the fallback) and raises OSError when it could
    not be stored, as the disk write did."""
    import report_store
    clock = datetime.now().strftime("%H%M%S%f")
    email_digest = hashlib.sha256(email.casefold().encode("utf-8")).hexdigest()[:10]
    unique = uuid.uuid4().hex[:12]
    name = (f"{day}_{clock}_{_local(email)}_{email_digest}_{unique}"
            f".plain.{suffix}")
    where = report_store.put(
        f"{RUNS_REPORT_NAMESPACE}/{name}", body,
        _ARTIFACT_TYPES.get(suffix, "application/octet-stream"),
        fallback_dir=_root_dir() / "runs")
    if not where:
        raise OSError(f"could not store ledger run artifact {name}")
    return where


def run_application_shadow(user_id, user_email, day=None, rebuild=False,
                           *, reader_factory=None, gmail_factory=None,
                           calendar_factory=None, writer=None, now=None,
                           budget=ShadowRunBudget()):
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
                    "status": "refused", "error": "target user unavailable",
                    "source_completeness_verified": False}
        household_id = str(target.get("household_id") or user_id)
    journal_path = (_journal_dir() /
                    f"{_household_key(household_id)}.sqlite")
    lock_path = Path(f"{journal_path}.writer.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    writer_lock = lock_path.open("a+")
    try:
        fcntl.flock(writer_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        writer_lock.close()
        return {"ok": False, "day": day, "email": user_email,
                "mode": "journal", "claim_consumed": False,
                "status": "skipped", "stop_reason": "household_writer_active",
                "source_completeness_verified": False,
                "proof": {"email_sent": False,
                          "customer_tables_written": False}}
    journal = None
    try:
        _restore_journal(journal_path)
        journal_existed = journal_path.exists()
        opened = Journal.open_checked(journal_path, now=now,
                                      allow_rebuild=rebuild,
                                      household_id=household_id)
        if opened.journal is None:
            report = {"ok": False, "day": day, "email": user_email,
                      "mode": "journal", "claim_consumed": True,
                      "state_corrupt": True, "source_completeness_verified": False,
                      "status": "failed", "failure": opened.failure,
                      "proof": {"email_sent": False,
                                "customer_tables_written": False}}
            try:
                report["json_path"] = _artifact(
                    user_email, day, "json", json.dumps(report, indent=2))
                return report
            finally:
                writer_lock.close()
        journal = opened.journal
        rebuilt_from = None
        if rebuild and journal_existed:
            rebuilt_from = journal.preserve_for_rebuild(now)
            journal = None
            journal = Journal(journal_path, household_id=household_id)
        old_json = _root_dir() / f"{_local(user_email)}.plain.json"
        preserved = journal.preserve_plain_artifact(old_json, now)
        legacy_link_inventory = journal.migrate_legacy_link_inventory()
    except Exception as error:
        if journal is not None:
            journal.close()
        report = {"ok": False, "day": day, "email": user_email,
                  "mode": "journal", "claim_consumed": False,
                  "status": "failed", "source_completeness_verified": False,
                  "error": f"{type(error).__name__}: {error}",
                  "proof": {"email_sent": False,
                            "customer_tables_written": False}}
        try:
            report["json_path"] = _artifact(
                user_email, day, "json", json.dumps(report, indent=2))
            return report
        finally:
            writer_lock.close()
    writer = writer or request_writer_operations
    report = {"ok": False, "day": day, "email": user_email,
              "mode": "journal", "claim_consumed": True,
              "flavor": "plain-journal", "preserved_plain_artifact": preserved,
              "source_completeness_verified": False}
    report["rebuilt_from"] = rebuilt_from
    report["legacy_link_inventory"] = legacy_link_inventory
    delivery_guard = forbid_delivery()
    delivery_guard.__enter__()
    try:
        with reader_factory(db_path) as reader:
            user = reader.user(user_id)
            if not user:
                raise ValueError("target user unavailable through read-only reader")
            run_id = (f"run_{day}_{_household_key(household_id)}_"
                      f"{_local(user_email)}_" +
                      now.astimezone(timezone.utc).strftime("%H%M%S%f_") +
                      uuid.uuid4().hex[:12])
            if not journal.start_run(run_id, household_id, day, now,
                                     allow_interrupted=True):
                report.update({
                    "ok": True, "household_id": household_id,
                    "status": "skipped", "stop_reason": "household_day_already_claimed",
                    "source_completeness_verified": False,
                    "proof": {"email_sent": False,
                              "customer_tables_written": False},
                })
                report["json_path"] = _artifact(
                    user_email, day, "json", json.dumps(report, indent=2))
                return report
            children = _household_children(reader, household_id)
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
                should_stop=lambda: (
                    time.monotonic() - started_monotonic >= min(
                        budget.max_elapsed, budget.intake_max_elapsed).total_seconds()),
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
        journal.reconcile_segment_parents()
        seen = set()
        batches = []
        for _ in range(budget.max_batches):
            if (time.monotonic() - started_monotonic >=
                    budget.max_elapsed.total_seconds()):
                break
            batch = journal.claim_batch(budget.batch_size, now,
                                        exclude_source_ids=seen)
            if not batch:
                break
            seen.update(source.source_id for source in batch)
            claimed_batch = batch
            writer_graph = journal.visible_graph()
            writer_graph["household_context"] = household_context
            fitted = _fit_writer_batch(claimed_batch, writer_graph)
            for source in claimed_batch[len(fitted):]:
                journal.release_source(source.source_id, "deferred by prompt budget")
            seen.difference_update(
                source.source_id for source in claimed_batch[len(fitted):])
            batch = fitted
            if not batch:
                source = claimed_batch[0]
                # Let the remaining released sources compete again this run; one
                # pathological source must not consume the household's whole budget.
                seen.add(source.source_id)
                body_budget = _source_body_budget(source, writer_graph)
                if body_budget and len(source.body) > body_budget:
                    journal.segment_pending_source(source.source_id, body_budget)
                    batches.append({"source_count": 0, "applied": 0,
                                    "rejected": 0,
                                    "capacity": "source_losslessly_segmented",
                                    "parent_source_id": source.source_id})
                else:
                    journal.release_source(
                        source.source_id,
                        "semantic context capacity exceeded; source remains pending")
                    batches.append({"source_count": 0, "applied": 0,
                                    "rejected": 1,
                                    "capacity_error": "semantic_context_capacity_exceeded",
                                    "source_id": source.source_id})
                continue
            retry_result = _retry_writer_batch(
                journal, writer, batch, writer_graph, seen, batches, run_id,
                started_monotonic, budget.max_elapsed, now)
            if retry_result is None:
                continue
            operations, meta, batch = retry_result
            attempt_id = "attempt_" + hashlib.sha256(
                (run_id + "\x1f" + "\x1f".join(
                    source.source_id for source in batch)).encode("utf-8")
            ).hexdigest()[:24]
            audit_prompt = meta.get("_audit_prompt") or build_writer_prompt(
                batch, writer_graph, meta["prompt_version"], meta["schema_version"])
            audit_response = meta.get("_audit_response") or json.dumps(
                {"decisions": operations}, sort_keys=True, default=str)
            journal.record_writer_attempt(
                attempt_id=attempt_id, run_id=run_id,
                source_ids=[source.source_id for source in batch],
                writer_model=meta["model"], prompt_version=meta["prompt_version"],
                schema_version=meta["schema_version"], prompt=audit_prompt,
                raw_response=audit_response, validated_ops=[],
                rejected_ops=[{"reason": "application_pending"}],
                graph_revision=_graph_revision(writer_graph),
                created_at=datetime.now(timezone.utc))
            result = apply_writer_response(
                journal, operations, batch, now,
                writer_model=meta["model"],
                prompt_version=meta["prompt_version"],
                schema_version=meta["schema_version"],
                household_context=household_context)
            journal.reconcile_segment_parents()
            graph_revision = _graph_revision(journal.visible_graph())
            journal.record_writer_attempt(
                attempt_id=attempt_id, run_id=run_id,
                source_ids=[source.source_id for source in batch],
                writer_model=meta["model"],
                prompt_version=meta["prompt_version"],
                schema_version=meta["schema_version"],
                prompt=audit_prompt, raw_response=audit_response,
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
        html, text = render_journal_letter(
            graph, as_of=day,
            base_url=os.environ.get("BASE_URL", "https://dailynest.io"))
        progress = journal.queue_progress(now)
        capacity_errors = [batch["capacity_error"] for batch in batches
                           if batch.get("capacity_error")]
        coverage_issues = _source_coverage_issues(journal)
        processing_complete = _processing_complete(
            progress, intake.unsupported, capacity_errors, intake.intake_complete)
        report.update({
            "ok": not capacity_errors, "household_id": household_id,
            "status": "complete" if processing_complete else "incomplete",
            "accounts_attempted": intake.accounts_attempted,
            "sources_discovered": len(intake.sources),
            "sources_new": discovered, "unsupported": intake.unsupported,
            "intake": {"complete": intake.intake_complete,
                       "stop_reason": intake.stop_reason},
            "no_fact_sources_replayed": replayed,
            "excluded": intake.excluded, "batches": batches,
            "source_kind_counts": journal.source_kind_counts(),
            "decision_counts": journal.decision_counts(),
            "batch_count": len(batches), **progress,
            "processing_complete": processing_complete,
            "capacity_errors": capacity_errors,
            "source_coverage_issues": coverage_issues,
            "source_coverage_issue_count": len(coverage_issues),
            "source_completeness_verified": False,
            "stop_reason": (intake.stop_reason or
                            ("queue_empty" if progress["pending"] == 0
                             else "run_budget_or_unaddressed_sources")),
            "proof": {"email_sent": False,
                      "customer_tables_written": False},
        })
        report["html_path"] = _artifact(user_email, day, "html", html)
        report["text_path"] = _artifact(user_email, day, "txt", text)
        journal.finish_run(run_id, report["status"], datetime.now(timezone.utc),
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
        # Off the disk: the working copy is in a temp folder, so every run
        # leaves a consistent copy in the report store for the next one.
        _upload_journal(journal_path)
        writer_lock.close()
