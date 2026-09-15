# Private current-engine memory storage

## Outcome and limits

Task3A is implemented and independently reviewed at `45bc029498bce2c98f3b4a29bcf29e259315bf01`. The existing engine now has a private storage API for source-backed context that is neither an event nor a to-do, with matching SQLite/PostgreSQL behavior. The writer is not connected to this persistence API and the private `memory_snapshot` input still refuses `persist=True`.

This is a foundation milestone, not a B+ account grade, a finished memory engine or a release approval. No customer data, live database, provider request, flag, email, PR merge or deployment was involved.

## Contract

Both database wrappers expose:

```python
get_briefing_memory_snapshot(user_id, as_of)
apply_memory_decisions(
    user_id, snapshot, accepted, current_sources, build_id,
    *, acceptance_time,
)
```

The low-level apply function takes the connection first and never commits the caller's outer transaction. The wrappers own their ordinary connection transaction. The acceptance time must come from the server/build, not a model proposal or the email's source clock, and must be reused across retries and mirrored calls.

Context IDs are preallocated by the server caller. Creates and updates bind to a unique current mailbox/message, valid source clock and per-field quoted support. Updates require the exact snapshot identity, expected revision and a strictly newer source. Inactive context cannot be resurrected through this API; ordinary updates preserve existing relationships. Relationship and lifecycle mutations remain unsupported.

Per-field evidence retains its own source identity/version across sparse updates. Corrupt or missing evidence is projected as unavailable without discarding readable accepted fields. Classification metadata never claims factual verification. The storage contains accepted fields, compact evidence and version hashes, not a separate copy of source bodies.

Context mutations and owner/build/decision receipts commit together. Identical retries reuse the receipt; conflicting reuse is visible. PostgreSQL receipt locks and SQLite write transactions prevent duplicate concurrent application. Operation failure rolls back the context mutation while preserving unrelated work owned by an outer transaction.

The dark dual-write path mirrors only decisions actually applied or reused by the primary. Secondary rejection/failure is visible without invalidating the primary result or logging source payloads. There is no claim of a cross-database atomic commit.

## Schema and controls

Migration 0052 adds `briefing_context_facts` and `briefing_memory_receipts`; SQLite initialization creates matching tables. Account deletion removes owner-scoped context and receipts without deleting another owner's rows.

The existing parent-decision schema explicitly accepts only event/action kinds. Context parent controls therefore remain a later, deliberate schema/signing/route change. No context row is enabled for display before exact Hide/Undo/source behavior is built and tested.

The separate migration-chain prerequisite is reviewed in [PR #423](https://github.com/alixgrosbard/dailynest/pull/423). No live migration has run. Migration 0052's downgrade drops its new tables, so it is not a data-preserving feature rollback. Do not run it against populated memory as part of a code rollback; leave additive tables intact and obtain separate authority for any destructive schema operation.

## Independent verification

Main independently reran the following command on the committed code. Exact runner result, high confidence: **561 passed, 66 warnings, no skips**. The warnings are existing datetime deprecations and the test environment's unset session secret. Suites overlap with earlier reports and must not be summed.

```sh
env -u DATABASE_URL -u PG_TEST_URL \
  DAILYNEST_MEMORY_PG_ADMIN_DSN=postgresql://ledger_test@127.0.0.1:55491/postgres \
  DAILYNEST_MIGRATION_TEST_URL=postgresql://ledger_test@127.0.0.1:55491/ledger_migration_repair \
  /private/tmp/dailynest-343-venv/bin/python -m pytest -q \
  tests/test_briefing_memory_persistence.py tests/test_briefing_memory.py \
  tests/test_briefing_memory_writer.py tests/test_oneshot_digest.py \
  tests/test_briefing_state.py tests/test_oneshot_source_binding.py \
  tests/test_briefing_writer_checkpoints.py tests/test_parent_decisions.py \
  tests/test_parent_decision_clocks.py tests/test_briefing_changes.py \
  tests/test_briefing_checkpoints.py tests/test_briefing_checkpoint_lifecycle.py \
  tests/test_briefing_source_checkpoints.py tests/test_source_link_proof.py \
  tests/test_source_link_repair.py tests/test_source_link_quote_and_gate.py \
  tests/test_dual_write.py tests/test_schema_drift.py \
  tests/test_migration_chain_repair.py tests/test_digest_control_rows.py \
  tests/test_delete_user_orphan_cleanup.py
```

The listed runtime/DSNs are task-owned local fixtures, not production endpoints or a reusable service assumption. Tests require an explicitly supplied loopback admin DSN for PostgreSQL, create uniquely named disposable databases, migrate them from scratch, and remove only their own databases afterward. Ordinary runs without that opt-in skip PostgreSQL cases; those skips do not prove backend parity.

Main also independently verified:

- A real PostgreSQL aborted statement at receipt insertion removes the context write, preserves an unrelated caller event, and allows the outer transaction to commit.
- Real SQLite/PostgreSQL snapshots match for same-title sibling tasks, a hidden date-only event, revision-zero accepted state, existing parent decisions and an excluded foreign owner's row.
- The actual dual-write shim, using SQLite primary and PostgreSQL secondary, produces equal full snapshots and receipt rows for dictionary/keyword proposals and identical retries.

Full project CI remains red. The prior published memory head `826b0c61` had [25 failing tests](https://github.com/alixgrosbard/dailynest/actions/runs/34923145278), exactly the same failed-node set as PR #423. An exact-base/exact-head selected-node comparison reproduced 19 before the migration repair; the remaining six CI failures are not certified resolved. See the [independent CI review](https://github.com/alixgrosbard/dailynest/pull/423#issuecomment-5674285653). No tests were weakened or quarantined to claim green.

## Reviewed caller-owned state transaction seam

The next foundation slice is independently reviewed at `79f425a7e9a533b07ee3fbcec44d9cfb68c93b39`. Both existing authoritative state helpers now accept keyword-only `commit=True, applied_at=None`. Normal callers retain commit-on-success behavior. An explicit `commit=False` requires a valid server application time and leaves both commit and rollback to the caller; accepted state and schedule-change records use that same application time without changing source clocks or parent completion times.

This is only a composable transaction seam. It does not yet connect memory proposals to event changes or enable the writer. The new shared real-backend tests cover rollback with unrelated caller work, mutation/receipt atomicity, a real duplicate-receipt database error, stable application times, invalid-time rejection before mutation, and default commit behavior.

Main reran the command above with `tests/test_briefing_state_transactions.py` added on committed `79f425a7`: **575 passed, 102 warnings, no skips**. This exact runner count is high confidence and overlaps the storage result. It is not a full-project CI pass or a customer/account quality result.

## Next implementation gates

Build the memory mutation bridge using the reviewed transaction seam, then exact context controls. The first bridge slice supports only full event start/end schedule changes through the existing authoritative helper. General action changes, lifecycle/relationship operations, frozen build inputs, durable memory-page continuation, restart/delivery integration and a source-backed consecutive-day comparison are still unfinished. Keep the current engine as the only customer path until those gates and explicit release authorization are satisfied.
