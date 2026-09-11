# Briefing autosave implementation plan

> For agentic workers: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task by task. The parent assigns coding to a cheaper model and independently reviews the result.

**Goal:** Save completed work throughout each customer's briefing build so a crash, timeout, deploy, or retry resumes from the last valid save.

**Architecture:** Give each logical briefing a durable build record, separate from the short-lived job attempting it. Save source results and expensive completed stages transactionally. Reuse the existing scheduling, persistence, and delivery paths, with a single active build owner and the existing exact-snapshot delivery mechanism.

**Tech stack:** Existing Python application, Database abstraction and supported database migrations, existing persistent storage, pytest. Verify the current database backend before implementing schema changes.

**Spec:** The founder's correction on this card is the specification. This plan supersedes the earlier speed-and-email-cache scope. PR #350 remains useful prior work, but does not satisfy this goal.

## Current evidence and scope

Reviewed PR #350 at commit 2004fbda5ef1b4b2362ad5f1d80bb41e5da9ea28: open and unmerged. Its cached_gather calls producer() to completion before writing the gathered email list. It adds no durable writer/review checkpoints. Existing main inspected locally was e0882132; it is a planning reference, not proof of the newest main or deployed code. Refresh both main and the PR before coding.

Apply the new mechanism to ordinary customer briefing builds, including opening letters and recurring letters, rather than limiting it to a customer's first letters. Each scheduled slot has its own build. A retry of that slot resumes; a new slot or explicit new build reads fresh inputs. Preserve existing exclusions for previews, shadows, tests, and administrative forced rebuilds unless those callers explicitly request isolated checkpoint contexts.

**Done means:** Kill an actual worker process at each supported boundary, start another process against the same saved state, and prove that completed provider work is reused, unfinished work resumes, the briefing completes through the normal path, and delivery cannot duplicate. Unit tests alone do not establish production readiness.

## Global constraints

- Preserve the writer's existing decisions, source evidence, ordering, source IDs, school searches, careful first-letter reading, quality checks, recipients, and scheduling. Autosave must not trade away completeness or introduce new editorial rules.
- Save after a completed email or attachment result and after each completed writing/review operation. An interrupted operation with no durable completed result may need to run again; do not promise to resume an AI call in the middle of its response.
- A completed checkpoint must survive process exit. Process globals, thread-local state, and an in-memory dictionary are not checkpoints.
- Keep source payloads on existing private durable storage. Never log email bodies, credentials, prompts containing family data, or draft text.
- Reuse existing send guards and saved delivery state. An uncertain provider response must never trigger a new delivery key or new content.
- No customer sends, production data edits, merge, deployment, or live flag changes during implementation or tests.
- The expanded scope is planned and untested. Historical test counts on this card refer only to the earlier PR.
- Use one cheaper coding subagent at a time, preferably gpt-5.6-sol where available or the environment's Sonnet-class equivalent. The highest-quality parent model reviews each completed slice. These are role choices, not a price estimate.

## Entry points and file ownership

Read current AGENTS.md, CLAUDE.md, and the current versions of these files before editing:
- build_resume.py on PR #350: existing gather cache, concurrency helper, time budget.
- oneshot_digest.py: _fetch_window_emails, gather_may1_emails, gather_school_lookback_emails, _brief_chunk, _brief_gathered, run_oneshot_digest, run_pre_send_deep_review, run_first_send_double_check, render_oneshot_html, and parsed= / persist=False branches.
- gmail_client.py: find _get_email_details and its attachment extraction calls. Confirm the filename on refreshed main before editing.
- main.py: run_digest_for_user, run_digest_for_household, first-letter comparison/trial path, job finalization.
- first_letter_freeze.py: build ownership, skip_scheduled_write, abandon_rebuild, open_freeze_hold, arm_sender_for_job.
- database.py: create_digest_job, expire_stale_digest_jobs, held-digest delivery state, log_held_digest_once, and backend adapters.
- digest_sender.py and the existing held-snapshot releaser: exact rendered payload, recipient list, idempotency keys, provider receipt and history.
- Existing tests: test_build_resume.py on PR #350; test_first_letter_freeze.py, test_first_letter_may1.py, test_oneshot_cutover.py, test_same_boot_send_dedup.py, and held-digest release tests located on refreshed main.

Create a focused briefing_checkpoints.py for the checkpoint service and tests/test_briefing_checkpoints.py, tests/test_briefing_resume_integration.py, tests/test_briefing_resume_delivery.py. Add migrations using the next free migration identifier and every database representation required by the current repository. Do not duplicate the existing scheduler or sender.

## Proposed data contract

The following names are new implementation interfaces, not claims about existing APIs.

A build stores build_id, owner identity, scheduled slot including timezone-derived instant, purpose, generation, frozen input manifest, pipeline version, status, lease owner/token/expiry, and timestamps. Each checkpoint stores build_id, stage_key, input_digest, schema_version, payload, checksum, and completion timestamp. Enforce a unique checkpoint per build/stage/input version. A generation represents an explicit rebuild or incompatible context change; attempts share the same generation.

Persist the ordered discovered source IDs and pagination cursor together after each page is admitted. Persist each fetched source and each expensive attachment extraction independently before marking it complete. Preserve failed/pending source status separately from a successful empty result.

Use canonical JSON and full SHA-256 over actual inputs, including ordered source IDs and content versions, child profiles, remembered facts, day, writer mode, model, prompt/schema versions, and relevant settings. Do not use job_id or chunk ordinal alone as a cache identity. Freeze the build's admitted inputs so retries do not quietly combine different inbox snapshots. A new input manifest invalidates dependent stages, while unchanged individual source payloads may still be reused.

Proposed service interface:
```python
class Checkpoints:
    def claim(self, owner_id, slot_key, purpose, generation, worker_id): ...
    def renew(self, build_id, lease_token): ...
    def load(self, build_id, stage_key, input_digest, schema_version): ...
    def save(self, build_id, lease_token, stage_key, input_digest,
             schema_version, payload): ...
    def finish(self, build_id, lease_token, terminal_state): ...
```

load returns a deep copy of a validated JSON value or None for a cache miss. save commits durably before returning and rejects an expired or superseded lease. claim atomically returns one active lease or a busy result. No database transaction stays open during a network call. State transitions and lease comparisons must work across separate processes.

## Task A: Durable records and ownership

- [ ] Refresh the PR and main, inspect competing changes, create an isolated worktree, and record exact refs on this card. Continue PR #350 if still the active unowned implementation; otherwise link a follow-up PR without discarding its prior work.
- [ ] Add failing tests for save/reopen/load, interrupted transaction, corrupt checksum, family isolation, slot isolation, changed-input invalidation, competing claims, expired lease takeover, and rejected late writes from the old worker.
- [ ] Implement records and transactional service behind a proposed default-off BRIEFING_CHECKPOINTS_ENABLED flag. Register it with a sunset condition: remove after verified broad rollout and restart/delivery evidence is clean.
- [ ] Integrate claim/renewal into the existing job lifecycle so advance builds and scheduled retries address the same slot. Live lease owners cannot be replaced solely because the old elapsed-time watchdog threshold passed. Crashed owners can be reclaimed without discarding checkpoints.
- [ ] Run focused tests, inspect migration compatibility for supported backends, commit, and return the diff to the parent reviewer.

## Task B: Save source processing as it completes

- [ ] Add failing integration tests that kill collection after committed source results, reopen the journal, and prove those Gmail/attachment calls are not repeated.
- [ ] Extend PR #350's concurrent gather path to write results as each source completes. Reassemble in original source order, never completion order.
- [ ] Persist discovered IDs and pagination position without allowing a cursor to advance past unsaved IDs. Cache expensive attachment results with their own source/version keys, so an interrupted attachment does not erase successful siblings.
- [ ] Keep failed source fetches retryable. Never save a partial gather as a completed gather. Cache hits bypass only the provider operation; later existing filters and source-proof behavior retain the same inputs.
- [ ] Run source tests plus the PR's order/client-isolation regressions, commit, and return to parent review.

## Task C: Save writing and review stages

- [ ] Add failing tests for completed chunk reuse, failed chunk retry, changed prompt invalidation, and first-letter comparison/trial variants never sharing outputs.
- [ ] Wrap _brief_chunk calls inside _brief_gathered and the non-chunked writer path. Save each completed result with its exact source mapping, remembered context, usage metadata, and parser version before starting the next expensive step.
- [ ] Save the assembled draft, each expensive review result, and the final approved parsed briefing separately. Include school lookback and rescue branches where they perform new provider work. Preserve required checks and the original merge/order logic.
- [ ] Thread an optional checkpoint context through run_oneshot_digest, main's comparison/trial path, and parsed= / persist=False branches. A preview must not mark a customer build complete or clear its progress.
- [ ] On retry, validate the dependency fingerprint and load only complete matching stages. A final parsed= shortcut must carry proof that the required upstream review stages completed.
- [ ] Run writer, first-letter, preview and source-link regressions, commit, and return to parent review.

Suggested implementation pattern, adapted to the declared Checkpoints interface:
```python
def resume_stage(store, build_id, token, stage, digest, version, producer):
    saved = store.load(build_id, stage, digest, version)
    if saved is not None:
        return saved
    value = producer()
    store.save(build_id, token, stage, digest, version, value)
    return value
```
Do not use this wrapper around customer persistence or delivery; those side effects need the existing transactional/idempotent pathways described next.

## Task D: Preserve the final briefing through delivery

- [ ] Add failing tests for interruption after customer-row persistence, after rendering, before provider submission, after provider acceptance but before local acknowledgement, and before history finalization.
- [ ] Make customer-row persistence retry-safe with the build identity and existing record semantics. A stage marker written after non-idempotent side effects is insufficient because the process may die between them.
- [ ] Store the exact final subject, HTML, text and recipient envelope before submission, using the existing held-snapshot/delivery-state machinery. Do not create a human review queue or another delivery implementation.
- [ ] Reuse the same persisted provider idempotency key and exact payload on uncertain delivery retries. Keep per-recipient receipt state when applicable. Check the current sender's reconciliation path and provider deduplication window; if acceptance cannot be established beyond that window, retain an explicit unknown state and surface it rather than blindly resending.
- [ ] Keep checkpoint state until normal persistence and delivery acknowledgement/history are complete, or until a durable scheduled snapshot has explicitly taken ownership of the remaining delivery lifecycle. Saving customer rows alone is not completion.
- [ ] Run delivery and freeze regressions, commit, and return to parent review.

## Task E: Restart proof, cleanup and handoff

- [ ] Build a subprocess test harness with fake Gmail/AI/send adapters recording calls in a durable test log. Synchronize on a committed checkpoint, terminate the worker, then run a second process with the same temporary database. Exercise collection, chunking, review, final render and delivery boundaries.
- [ ] Compare resumed final structured content and exact rendered payload with an uninterrupted control run. Assert completed providers were not called again and all required stages still ran. For a killed in-flight operation, allow only that unfinished operation to repeat.
- [ ] Test lease takeover during a slow call, stale-worker write rejection, database write failure, disk exhaustion, invalid cache data, timezone/day rollover, next-slot fresh inputs, explicit rebuild, and feature-off compatibility.
- [ ] Add bounded cleanup for terminal builds and obsolete generations, excluding active, scheduled, and delivery-unknown builds. Apply account deletion to saved private payloads. Set retention constants explicitly in code and document them as engineering choices.
- [ ] Run the new focused files, existing first-letter/freeze/delivery regressions, and repository-required checks. Compare any failures with the same refreshed main. Do not claim historical tests were rerun.
- [ ] Parent reviews the entire final diff and restart evidence independently, especially completeness, source identity, persistence gaps and duplicate delivery.
- [ ] Update/open the draft PR and this card with exact commit, tests, known limits and next action. No merge or deployment. Production behavior remains unverified until a separately authorized rollout.

## Copy-paste coding assignment

Implement this card's briefing autosave plan one reviewed task at a time, starting with Task A. Use the real repository and an isolated worktree after refreshing main and PR #350. Preserve customer content and all required checks. Do not send emails, merge, deploy, or change production flags. Use local fake providers and persistent restart tests. Return the changed files, exact commit, commands/results, and unresolved issues after each task for independent parent review. Keep the existing card as the handoff and update the draft PR rather than creating competing implementations.

**Current next action:** Assign Task A to the cheaper coding subagent. Coding has not started under this corrected scope.


