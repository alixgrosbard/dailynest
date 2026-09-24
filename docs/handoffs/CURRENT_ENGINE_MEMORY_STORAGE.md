# Private current-engine memory storage

> Current architecture (2026-09-16): exact published PR #412 head `8cd4ccfcf261d2415f8f60f347a7ec2ec0182019` is the accepted SQLite-only 4D source-admission integration. It supersedes the earlier 4C draft status; the durable 4D gate is accepted at 409 overlapping tests with one warning. The locally accepted composition helper is `e28d99eb`, while renderer integration remains unaccepted pending tests. The coordinator integration is active, but normal wiring, paging, lifecycle and harness gates remain unfinished. Full CI is red at 18,351 passed, 5 skipped, 56 xfailed, 12 xpassed, 9 warnings and 5 failed: the three health failures are diagnosed global Flask test-fixture pollution with a narrow local restoration repair pending main review, and Frances/SMS remain separate failures. No account grade or provider configuration is claimed; historical PostgreSQL, dual-write and Alembic results below are explicitly historical and are not current gates.


## Claude takeover, 2026-09-24

Claude replaced Codex on this PR. Four changes, all offline and default-off:

- **Stale receipt tests.** Two tests in `tests/test_letter_ledger_real_run_repairs.py` called `_trusted_source_receipts` without the pre-provider memory snapshot, which the replay now requires. They pass the snapshot and pin that a row cannot vouch for its own receipt. These were the only PR-specific failures in CI run 35832695956; the other ten also fail on unchanged main.
- **Long-email intake, fairer share.** `_writer_visible_source_emails` now water-fills the one-brain prose budget: short blocks keep all their text and their unused room goes to long ones. Every block still gets at least the old even share, none exceeds 16,000 characters, and the total never exceeds what the even split could spend. Extracted parts in the prompt reuse the same trimmed text the proof checks read.
- **Offline grader.** `memory_rubric_score.py` scores one arm's saved artifacts against a private rubric (kept outside git) and names the first stage each fact was lost at: writer input, writer, render, plus lost dates and source proof. Its letter grade cannot pass the gate until the rubric carries thresholds calibrated against runs a person already graded; a must-have miss caps it at B.
- **Diagnosable runs.** The real-provider client saves a redacted `{day}-provider-requests.json` (optional artifact), and each day and arm now splits incomplete reasons into `run_health_reasons` and `engine_reasons` with a per-arm `quality_measurable`.

Recommendations from an independent Opus review not yet done: replay recorded responses for free iteration beyond what exists, harder day-2 variants (a date change, a cancellation, a repeat reminder) plus a second fixture family, 3-5 repeat runs before a B+ call, and a memory-only mode that reuses a recorded baseline. Its claim that output accounting charges reserved rather than used tokens is correct in code, but the Sep 23 run reported more used output than requested, so refunding by usage is not a safe fix without a decision on the spend cap.

The protected runner packet must be rebuilt and re-hashed for the new head before any paid run. No merge, deployment, provider call, customer write or send occurred.

## Historical private restart coordinator foundation (superseded by accepted 4D)

The private `run_memory_stage` composes the existing writer callback, immutable SQLite checkpoints and memory receipts. It is not connected to normal customer builds: `memory_snapshot` with `persist=True` still refuses the request, and this helper neither renders nor sends, creates event/action IDs, completes jobs nor changes delivery ownership. Retired PostgreSQL and dual-write wrappers are not part of this coordinator, which owns only the same-file SQLite lease.

The source/config fingerprint covers complete source records, user, local day and writer settings. The original snapshot is frozen before writing; the canonical parsed result, scoped server-issued context IDs, decision keys, normalized applications and acceptance time are frozen before memory mutation. A crash before response freeze may rerun the writer; after freeze, retries use the original result and identities. Source/config changes, incompatible or corrupt checkpoints and wrong ownership fail visibly.

Each decision uses a separate short write transaction with a live lease check after lock acquisition and again before commit. Mutation and receipt commit together; a later failure preserves earlier committed decisions for exact receipt replay. Parent changes before application reject stale mutation, while a parent Hide after a successful receipt survives replay. Rejected memory proposals do not erase the canonical parsed letter. This does not certify later customer rendering or delivery of that letter.

Same-title siblings retain distinct IDs, conflicting scoped proposal refs apply neither identity, and omitted facts are unchanged and explicitly unaccounted. Multiple updates to one existing target remain incomplete with `multiple_updates_require_composition`; action updates, lifecycle changes and relationships remain outside this slice. Historical pre-4D limitation: same-build replay did not provide permanent cross-build source admission, durable memory paging or an account-quality grade. Accepted 4D now supplies the bounded SQLite cross-build admission slice; paging and account-quality gates remain open.

Main independently reproduced and reviewed corrections for a first-attempt input/response presence race and accidental acceptance of the dual-write wrapper. Presence is now read in one locked view and authority is checked before snapshot/writer work. The bounded coordinator is accepted at `e88875cf2632d8456e74c8183004020f29a2a2f9`.

The historical pre-4D publication gate ran from a clean archive of that exact commit on Python3.11.6 with both explicit disposable PostgreSQL fixture URLs. It used the preceding writer publication selection plus `tests/test_briefing_memory_restart.py`, `tests/test_briefing_memory_restart_concurrency.py` and `tests/test_briefing_memory_restart_contract.py`, with `--tb=short --show-capture=no`: **864 passed, 2 skipped, 1 warning in 209.16 seconds**. Exact runner output, high confidence. Only SQLite instances of the PostgreSQL-specific deadlock check skip; real PostgreSQL storage cases ran. The warning is the isolated unset session secret. All four new Python files compile on3.11.6. The separate focused restart run passed61 tests in11.71s; the earlier backend selection passed133 with2 expected skips in45.49s. These overlapping counts must not be summed. Those PostgreSQL storage results were not evidence of PostgreSQL coordinator support; accepted 4D is SQLite-only, and the historical run was not full-project CI green or an account-quality result.

## Outcome and limits

Task3A was implemented and independently reviewed at `45bc029498bce2c98f3b4a29bcf29e259315bf01`. The existing engine has a private storage API for source-backed context that is neither an event nor a to-do, with matching SQLite/PostgreSQL behavior. At that milestone the writer was not connected to persistence. The private coordinator above now provides a bounded connection, while normal customer builds remain unwired and the private `memory_snapshot` input still refuses `persist=True`.

This is a foundation milestone, not a B+ account grade, a finished memory engine or a release approval. No customer data, live database, provider request, flag, email, PR merge or deployment was involved.

## Contract

The SQLite database wrapper exposes:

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

Context mutations and owner/build/decision receipts commit together. Identical retries reuse the receipt; conflicting reuse is visible. SQLite write transactions prevent duplicate concurrent application. Operation failure rolls back the context mutation while preserving unrelated work owned by an outer transaction.

The dark dual-write path mirrors only decisions actually applied or reused by the primary. Secondary rejection/failure is visible without invalidating the primary result or logging source payloads. There is no claim of a cross-database atomic commit.

## Schema and controls

Migration 0052 adds `briefing_context_facts` and `briefing_memory_receipts`; SQLite initialization creates matching tables. Account deletion removes owner-scoped context and receipts without deleting another owner's rows.

The existing parent-decision schema explicitly accepts only event/action kinds. The private context-control implementation uses a separate additive audit table rather than widening that legacy contract. No default writer or renderer inserts context rows.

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

Full project CI remains red. The published event-bridge handoff head `ac2a361e` returned [27 failed, 18,434 passed, 693 skipped](https://github.com/alixgrosbard/dailynest/actions/runs/34931606996), plus 56 expected failures and 12 unexpected passes. These are exact runner counts, high confidence. Its failed-node set is identical to the prior transaction head `4c07f9d8`. The earlier 25-failure set matched PR #423; an exact-base/exact-head selected-node comparison reproduced 19 before the migration repair. Main separately reproduced the two additional grade-scope failures on both exact baseline `eb8b0fd3` and event-bridge head `f3274e9b`. The remaining six CI failures are not certified resolved. See the [independent CI review](https://github.com/alixgrosbard/dailynest/pull/423#issuecomment-5674285653). No tests were weakened or quarantined to claim green. Local context-control changes are not included in that CI run.

## Reviewed caller-owned state transaction seam

The next foundation slice is independently reviewed at `79f425a7e9a533b07ee3fbcec44d9cfb68c93b39`. Both existing authoritative state helpers now accept keyword-only `commit=True, applied_at=None`. Normal callers retain commit-on-success behavior. An explicit `commit=False` requires a valid server application time and leaves both commit and rollback to the caller; accepted state and schedule-change records use that same application time without changing source clocks or parent completion times.

This commit provides a composable transaction seam, not writer enablement. The later private event bridge below uses it. The shared real-backend tests cover rollback with unrelated caller work, mutation/receipt atomicity, a real duplicate-receipt database error, stable application times, invalid-time rejection before mutation, and default commit behavior.

Main reran the command above with `tests/test_briefing_state_transactions.py` added on committed `79f425a7`: **575 passed, 102 warnings, no skips**. This exact runner count is high confidence and overlaps the storage result. It is not a full-project CI pass or a customer/account quality result.

## Reviewed private event schedule bridge

Commits `91f9e6f7a00873d17f183fda9e72a5ad3a03c27b` and `f3274e9b881a395724ddf3cc52529f58d2df6af7` extend the same private apply API to exact existing event updates with `values.start_time` and/or `values.end_time`. Each value must contain a complete date or date/time; date-only values remain date-only. Partial components, other fields, new events, actions, cancellation, reinstatement, resolve, merge and relationships are explicitly unsupported.

The bridge revalidates the raw owner/ref/kind/revision, current source identity and field quotes, then locks and rereads the authoritative event, accepted state and parent projection. It calls the existing schedule-only helper with caller-owned transaction and stable server application time. Event/state/schedule changes and receipts commit together; rejected partial application rolls back rather than silently accepting fewer fields. Identical receipt retries do not reapply a change or fail because of their own revision increment. Existing parent choices, foreign identities and stale snapshots are protected.

The dark mirror now rejects ambiguous same-batch decision keys before primary writes and uses the same normalized key identity for primary-result filtering. Identical duplicate proposals remain allowed. No mirror flag or customer writer path is enabled.

Main independently ran the storage command above on committed `f3274e9b`, also including `tests/test_briefing_memory_event_bridge.py`, `tests/test_briefing_state_transactions.py`, `tests/test_confirmed_schedule_changes.py` and `tests/test_briefing_reinstatement.py`: **642 passed, 172 warnings, no skips**. This is exact runner output, high confidence, and overlaps all earlier selected suites.

Additional independent probes verified real SQLite/PostgreSQL receipt SQL errors roll back preceding context and event changes while preserving unrelated caller work, exact co-parent source aliases work, parent and raw-identity guards reject invalid proposals, and actual mirrored calls produce equal snapshots and receipts. Permanent tests also exercise these boundaries. This does not certify concurrent participation by all existing legacy mutation routes.

Subsequent main review reproduced an actual PostgreSQL deadlock between a legacy parent Undo and the private event bridge, documented in the [PR review](https://github.com/alixgrosbard/dailynest/pull/412#issuecomment-5675122971). Undo locked the parent audit before the event, while the bridge locked the event before the parent audit. The parent correction survived, but its Undo click failed. The reviewed follow-up removes only the bridge's parent-audit row lock. It retains the locked event/state reread and checks the committed parent projection afterward. Actual threaded PostgreSQL tests force both competing lock-acquisition orders and now prove successful Undo and stale-memory rejection, with occurrence/series projection tests on both backends. Main independently reran event-bridge, parent/clocks, state-transaction, confirmed-schedule and reinstatement tests: **100 passed, 2 skipped, 107 warnings**. Exact runner output, high confidence; the skips are the SQLite instances of the explicitly PostgreSQL-only deadlock test, not skipped PostgreSQL execution. This bounded correction does not solve the separate legacy helper races below.

Main also reproduced two separate legacy stale-read races using actual helper calls and separate bridge connections in disposable databases. An older schedule update could read old state, wait while a newer bridge update committed, then overwrite the newer schedule and source while reusing its revision. Original-source proof enrichment could similarly replace newer field provenance with old proof while leaving the new event value in place. The subsequent exact-target correction below addresses those reproduced races; no provider or customer database was involved in the probes.

## Reviewed private context Hide and Undo

Commit `438296cf` adds explicit `hide_briefing_context(user_id, context_id, *, decision_id, applied_at)` and `undo_briefing_context_hide(user_id, context_id, decision_id, *, applied_at)` APIs on both backends. Migration 0053 and SQLite initialization add `briefing_context_parent_decisions`; the old event/action parent schema remains unchanged. The downgrade deliberately refuses to discard parent choices. Account deletion removes only the owner's audit rows.

Hide and its exact Undo atomically update lifecycle, revision and audit history. Repeated clicks reuse the original operation identity and timestamp; an old Undo cannot reverse a later Hide. Actual SQL-error tests preserve unrelated caller work while rolling back the failed context operation. Concurrent Hide/source updates serialize without resurrecting a hidden fact. Dark mirroring uses the primary's canonical receipt; missing predecessor history or secondary failure is a visible, text-free divergence, never invented history.

Private signed `/briefing/context/<context_id>/hide` and `/undo` routes use read-only GET confirmation and POST mutation. Their signatures bind owner, context, operation and decision. The explicit context renderer preserves supplied readable content; Hide requires an exact owned context, and See email requires one authorized source with verified proof for every displayed field. Missing or conflicting identity/proof disables capabilities without deleting prose. Context does not receive Calendar or Did it controls, and default writer/renderer paths remain unwired.

Main independently ran the final context-control, persistence, mirror and populated-migration matrix: **130 passed, 4 warnings, no skips**. Exact runner output, high confidence. It includes real SQLite/PostgreSQL databases, populated repeated upgrades, actual signed Flask routes, concurrent lock orders, complete mirrored snapshot/audit equality, and real audit SQL errors. This is not an account-quality grade or full-project CI result.

The final publication gate ran from a clean archive of exact committed `438296cf`, excluding the separate uncommitted legacy state-helper work. Main reran the full storage command above, adding `tests/test_briefing_context_controls.py`, `tests/test_briefing_memory_event_bridge.py`, `tests/test_briefing_state_transactions.py`, `tests/test_confirmed_schedule_changes.py` and `tests/test_briefing_reinstatement.py`, with both explicit PostgreSQL fixture URLs. Result: **697 passed, 2 skipped, 178 warnings in 50.17 seconds**, exact runner output, high confidence. The two skips are only SQLite instances of the PostgreSQL-specific deadlock test; all explicitly enabled PostgreSQL cases ran. This result overlaps the narrower results and must not be summed with them.

## Reviewed legacy state mutation locking

Commit `b03773a7` makes both authoritative update and original-source registration paths acquire the exact event/action target lock before reading current state or proof. PostgreSQL uses owner-scoped `FOR UPDATE`; SQLite begins its write transaction before authoritative reads when the connection is idle. Read-only target lookup is unchanged. Explicit `commit=False` still leaves commit and rollback to the caller, including actual SQL errors on an initially idle connection. Stable server application time and existing field/source validation remain intact.

Main copied the new regression test unchanged into a clean archive of pre-fix `438296cf`. All four backend/operation cases failed for actual incorrect acceptance or stale field proof, not missing test hooks or timeouts. The corrected tests hold a real newer transaction before commit, coordinate an older operation on a separate connection, and verify fresh state and proof on SQLite/PostgreSQL. Reverse serial order and both fresh/active caller transaction failure behavior are also covered.

Main's final publication gate ran from a clean archive of exact `b03773a7`, excluding concurrent same-writer context-proposal work. It reran the context-control publication command above plus `tests/test_briefing_state_concurrency.py` and `tests/test_stored_clock.py`: **735 passed, 2 skipped, 194 warnings in 52.88 seconds**. Exact runner output, high confidence. The only skips remain the SQLite instances of the PostgreSQL-specific parent deadlock test; all real backend cases in the new concurrency file ran. These overlapping results must not be summed or interpreted as a full-project CI or account-quality pass.

This is exact-target protection, not a global lock-order redesign. Multi-target callers still acquire locks in supplied order; opposite-order batches and all legacy parent/series interactions are not certified deadlock-free. The private runtime integration must address that ordering boundary rather than interpreting these passing tests as global concurrency proof.

## Python3.11 compatibility correction

The new context renderer introduced a nested f-string expression that Python3.12 accepted but production/CI Python3.11.6 could not parse. Published heads `4d204afd` and `17a993b8` failed collection with **236 errors**, exact CI output, high confidence. This was a new regression, not the historical baseline failures. Main independently reproduced the syntax error on the committed pre-fix code using an isolated exact Python3.11.6 runtime.

Commit `503e5465` precomputes the optional detail block without changing its HTML. The regression test uses an actual Python3.11 interpreter and exact escaped HTML assertions, not Python3.12's insufficient `ast.parse(feature_version=(3,11))` compatibility hint. Main independently reran the focused renderer/context-control suite on Python3.11.6: **73 passed, 1 warning**. From a clean archive of `503e5465`, full-project collection on Python3.11.6 completed successfully: **19,236 tests collected**, with no collection errors. Counts are exact runner output, high confidence; collection is not execution or a full-CI pass. Earlier local published gates in this handoff used Python3.12.

The independent committed-code execution gate on that same clean archive reran the full state-lock publication selection above plus `tests/test_digest_sender_py311_compat.py`, using Python3.11.6 and both explicit disposable PostgreSQL fixture URLs: **738 passed, 2 skipped, 1 warning in 98.63 seconds**. Exact runner output, high confidence. Both skips remain SQLite instances of the explicitly PostgreSQL-specific deadlock test; enabled PostgreSQL cases ran. These results overlap earlier suites and do not establish full-CI success or account quality. The next published head still requires a fresh GitHub run.

## Reviewed immutable checkpoint bundle seam

Commit `00f89595` adds `CheckpointContext.freeze_many(entries)` and the matching store method. It uses the existing SQLite checkpoint store, not a new database or PostgreSQL checkpoint implementation. The caller supplies related payloads, such as an approved response and its server-issued memory-ID mapping. The first freeze commits the whole bundle under a live build lease; later freezes return the exact saved bundle rather than replacement candidate payloads.

The operation validates the lease after acquiring the write lock, rejects changed input/schema identities, partial bundles, duplicate stage identities and corrupt payloads, and rolls back all writes on an actual SQL failure. Separate-connection tests coordinate both workers at real lock attempts and prove one untorn original bundle, plus refusal by a waiter whose lease expired before it acquired the lock. Replaced and terminal leases cannot reuse saved values through the freeze operation.

Ordinary `save`/`save_many` behavior is intentionally unchanged. The future memory coordinator must exclusively own its frozen stage namespace; the new method does not prohibit an ordinary save from writing the same stage. Existing terminal-build retention also remains unchanged, so these checkpoints alone cannot provide permanent cross-build source-admission deduplication. No IDs are allocated, memory mutations applied, writer persistence enabled or delivery claims changed by this seam.

Main independently reran the focused freeze/checkpoint/lifecycle/writer-checkpoint/source-checkpoint selection on Python3.11.6: **68 passed, 1 warning**. A clean archive of exact committed `00f89595`, excluding uncommitted context-writer work, then passed the preceding full publication selection plus `tests/test_briefing_memory_freeze.py`: **763 passed, 2 skipped, 1 warning in 100.63 seconds**, with explicit real PostgreSQL fixtures for the existing backend tests. Exact runner counts, high confidence; the skips remain SQLite instances of the PostgreSQL-only deadlock test. Counts overlap and are not an account-quality or full-CI result.

## Reviewed same-writer context proposal contract

The opt-in writer now receives the context contract even with an explicitly empty memory snapshot. A private current-source registry exposes the canonical message, mailbox and normalized source clock that proposals must cite. The same existing writer can propose new context facts or sparse updates to exact existing context references; no second extractor or editorial model was added. Normal callers still omit `memory_snapshot`, and `memory_snapshot` with `persist=True` remains refused.

New proposals carry response-local references, not trusted context identities. Server-derived response scopes preserve distinct chunks and same-title sibling facts through normalization, source-preserving retries and unions. Conflicting local references remain visible and cannot produce application inputs. Model-selected owner/context/build/receipt identities are rejected. Existing context updates resolve the exact frozen snapshot reference and revision; a current authorized co-parent source may supply the new evidence without borrowing the previous mailbox.

`validate_new_context_proposals(..., require_application_binding=False)` performs source-only accounting and returns pending bindings, never application-shaped accepted rows. `normalize_new_context_proposals` and `normalize_context_memory_updates` require explicit server-owned mappings, stable build identity and application time before producing storage inputs. They do not allocate IDs, save a build, apply memory or establish cross-build deduplication. Source canonicalization is pure and shared with storage; event mutations require explicit current message/mailbox and a matching claimed source clock.

The real SQLite/PostgreSQL roundtrip creates a pickup fact, changes the authorized pickup person using a newer co-parent source, verifies the changed stored value and exact untouched contact evidence, and reuses the receipt on retry. Captured-prompt tests exercise the actual daily/chunk writer functions with a mocked provider, including split retry and source-clock/alias conflicts. These are synthetic contract tests, not tests of the user's account or a model-quality grade.

Main separately compared the default prompt against published `a6adda60` in four representative empty/nonempty-email and one-brain on/off cases. All were byte-identical on Python3.11.6, with no provider call. The publication gate below records final committed-code verification separately.

Main independently verified a clean archive of exact writer commit `1d945e0a7f889355a272aadc66ec819292788f14` with the full publication selection, including both new writer-backend and immutable-freeze suites: **803 passed, 2 skipped, 1 warning in 103.02 seconds** on actual Python3.11.6. Exact runner counts, high confidence. Both real SQLite/PostgreSQL writer roundtrips ran; the two skips are only SQLite instances of the PostgreSQL-only deadlock test. The warning is the isolated environment's unset session secret. The final writer-only selection separately returned **87 passed**, with both backends enabled. These counts overlap and must not be summed. All four changed Python files also compile on actual Python3.11.6. This is not a full-project CI or account-quality pass.

The full CI run for the preceding compatibility head `a6adda60` has now completed: [35 failed, 18,473 passed, 722 skipped, 56 expected failures and 12 unexpected passes](https://github.com/alixgrosbard/dailynest/actions/runs/34939480910), with 1 warning in 2,307.54 seconds. Exact runner counts, high confidence. The Python3.11 collection regression is gone. Its failed-node set contains all 27 previously reported failures plus 8 newly observed nodes: seven source-link-cleanup tests and one first-digest watchdog test. Main reproduced those exact eight failures at the current wall clock on both a clean old `ac2a361e` archive and the compatibility-code archive `503e5465`; each selection returned 8 failed and 21 passed. They are therefore not newly introduced by the context-control/compatibility changes, but remain failing tests, not resolved or quarantined tests. The new writer/checkpoint publication still requires its own full CI run.

## Historical remaining implementation gates (superseded by current 4D/4E plan)

September15 continuation: full CI for published `71fb1dce` completed with [37 failed, 18,535 passed, 723 skipped, 56 expected failures and 12 unexpected passes](https://github.com/alixgrosbard/dailynest/actions/runs/34943105466), with one warning in 2,001.76 seconds. Exact runner counts, high confidence. Its two additional failures versus the preceding run are the established-family and stale-onboarding first-letter-freeze eligibility tests. Main reproduced both unchanged assertions on clean old `ac2a361e` and clean writer `1d945e0a` archives at the current wall clock; each selected run returned two failures. These failures are not introduced by the new writer/freeze code, but full CI remains red and the original unresolved-suite boundaries still apply.

Historical pre-4D record: the same-writer proposal contract, immutable checkpoints and private SQLite restart coordinator were foundation slices, not a customer-enabled memory engine. That record's next step was durable cross-build source admission, now accepted in 4D at the published SQLite-only head above. Composition of multiple updates to one target, durable memory-page continuation, normal writer/delivery integration, the multi-target ordering boundary and a source-backed consecutive-day account comparison remain unfinished. PostgreSQL coordinator ownership is not a current target for this SQLite-only slice. General action changes and lifecycle/relationship operations are still unsupported. Keep the current engine as the only customer path until the required integration/quality gates and explicit release authorization are satisfied.
