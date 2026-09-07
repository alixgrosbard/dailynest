"""Coordinator for the no-send, query-only household source journal."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from letter_ledger_journal import Journal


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
    stop_reason = "queue_empty"
    while batches < budget.max_batches:
        if datetime.now(timezone.utc) - started >= budget.max_elapsed:
            stop_reason = "time_budget"
            break
        batch = journal.claim_batch(budget.batch_size, now)
        if not batch:
            break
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

