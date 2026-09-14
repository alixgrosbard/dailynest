# Current-engine memory implementation plan

> For agentic workers: use `superpowers:subagent-driven-development` or `superpowers:executing-plans`, task by task. Luna writes code and tests; the main agent reviews and grades. Do not merge, deploy, change live flags, or send a customer letter without the owner's authorization.

**Goal:** Give the existing DailyNest writer durable, source-linked memory without replacing its source intake, editorial judgment, controls, or delivery path.

**Architecture:** The current writer reads new sources and typed existing facts in the same editorial pass. Stored identity and parent decisions are authoritative; display wording is not a database key. The writer may add, update, resolve, or choose when to display a fact, but an omitted row does not delete memory.

**Tech stack:** Existing Python service, existing database and checkpoint facilities, existing `llm_client`, existing one-shot writer and renderer. No vector database, embeddings, second editorial model, or new mail sender.

**Spec:** The owner's September 14 request: get Ledger to a verified B+ or prepare an actionable way to incorporate memory into the current engine. The existing project record is [Roadmap](https://www.notion.so/3d34f2f99ec5818e8fa8d5ef664316d7), with [Cursor Tasks](https://www.notion.so/3d64f2f99ec5819ebabdd0d2d758c3cb) as the work handoff.

## Decision and boundaries

This is an implementation-ready alternative, not a claim that memory integration is already built or live. The September 14 recovery assessment did not clear the B+ gate. Proceed with memory in the existing engine, retaining the useful Ledger source-validation and intake fixes in a separate PR. Do not run two customer editorial engines in parallel.

### Overnight decision evidence

The strongest evidence is a clean-commit replay and resume on `d4dc8e3f`, with identical source hashes and clean repository identities at both ends. The original, hash-verified sample contains 20 Gmail records. The request timeout matches the production writer's 300-second default; batches of two, an eight-call bound per pass and zero SDK retries are private diagnostic settings, not an unchanged production configuration.

Exact report/database counts, high confidence:

- At 1:32 AM ET, the first pass had 12 stored facts, ten completed sources, two excluded own-product messages and eight pending sources. One of eight actual model calls timed out.
- At 1:56 AM ET, the saved-state resume had 14 stored facts, twelve completed sources, two excluded sources and six pending sources. Four of six actual calls in this resume timed out, including the school welcome source by itself.
- Main-agent review of the final HTML against the original school emails still found missing arrival, dismissal, pickup and after-school instructions. Recovered holiday details demonstrate useful progress, not a B+ letter. No customer table was written and no email was sent.

The final resumed report SHA-256 is `2467e6f3cc0414098e60cb7e661ba15ff9e6e26c085bc6367319d4ec38eeb2c0`; final HTML SHA-256 is `85975dd0d1082389d34f8f1e3058c988244427d0ebe3791e59d98ecba84b11b5`. Originals, prompts, responses, graphs and HTML remain in private local artifacts, not this repository or Notion.

The sample does not cover a complete mailbox, co-parent inbox, Google Calendar, binary attachments or linked documents. It establishes failed bounded completion and critical-fact gates, not a fleet-wide accuracy rate. An earlier 120-second diagnostic produced an empty artifact and changed commit labels while audit work was being committed; two earlier attempts fetched live linked pages and were stopped as invalid comparisons. Those are not clean release certifications.

A short Grok request succeeded, showing connectivity only. A separately verified minimal Anthropic request was rejected because the configured organization is disabled. This plan therefore does not depend on switching back to Claude; account recovery is a separate owner/admin action. Reuse the current configured provider and measure its real source-input latency before rollout.

The recovery code remains in [PR #410](https://github.com/alixgrosbard/dailynest/pull/410). The first current-engine memory slice is [PR #412](https://github.com/alixgrosbard/dailynest/pull/412), read-only and unwired. Main independently measured 136 passing memory/shared-state/checkpoint tests and 190 passing source-link checks on `8aec0070`, high confidence from runner output. Recovery full CI is red: 18,305 passed and twenty failed; nineteen failing names reproduce on both the original base and the recovery branch, while the remaining unchanged test assumes a developer-local folder that does not exist on CI. See [independent failure review](https://github.com/alixgrosbard/dailynest/pull/410#issuecomment-5659612218). Do not call either implementation release-ready while the full-suite gate is red.

Keep every important kid-related fact, including context that is not a calendar event or a to-do. Keep the approved Must know / Worth knowing presentation. Preserve all existing source links, calendar and hide controls, and the restriction that Did it belongs only in To do. There is no customer-specific rescue path, human holding queue, or downstream model that can delete approved editorial rows.

### Verified code facts motivating the change

These are code observations at the inspected base `8c6f61bd6e4434da2046ceedd24f5180d26628d1`, not claims about measured customer impact:

- `oneshot_digest.build_remember_block` already supplies preferences, dismissed items, open actions, future events, shared state and yesterday's sent text. It is an integration point, not a missing system.
- Open actions and events are shortened to prose and each stops at `REMEMBER_OPEN_CAP = 40`. That is an input cap, not proof that the remaining rows are unimportant.
- `database.get_open_action_items` deduplicates by task text before the writer sees rows. Identical tasks for different children can therefore lose distinct identities at this boundary.
- `briefing_state` already owns source-clock checks, cancellation, completion, stable item IDs, schedule revisions and parent conflicts. Reuse this authority rather than create a competing event store.
- `oneshot_source_binding` already binds source references to exact mailbox/message identities. `native_sources` can retain encrypted item-backed originals, but capture is separately gated by privacy approval. This plan must not enable it by default.
- `briefing_checkpoints.CheckpointContext` already fingerprints inputs and stores lease-owned stage results. Memory revisions must become part of those fingerprints.
- `run_oneshot_digest(..., persist=False, remember_override=...)` supports private comparisons. It deliberately disables durable production build checkpoints in shadows, so crash/restart tests need an isolated database and the real checkpoint layer separately.
- `digest_control_rows.persist_control_row` and the existing parent correction methods accept only event/action kinds. Context facts do not automatically inherit working controls; their exact signed identity and Hide/Undo support must be implemented and tested before display.
- The authoritative current adapter is SQLite. `database_pg.py` is a parallel migration implementation and `dual_write.py` mirrors selected writes. New durable context mutations need the owning migration project's backend-parity contract, not an accidental SQLite-only write path.

## Contract

One memory snapshot contains typed facts plus a manifest. A snapshot is not yesterday's email text.

```json
{
  "schema_version": 1,
  "owner_id": "server-selected owner",
  "as_of": "family-local day",
  "facts": [{
    "memory_ref": "server-generated opaque reference",
    "kind": "event|action|context",
    "item_id": "existing stable ID or server-issued context ID",
    "revision": 1,
    "title": "last accepted readable title",
    "child": null,
    "date": null,
    "time": null,
    "status": "active",
    "fields": {},
    "source": {
      "mailbox_user_id": "authorized mailbox",
      "source_id": "exact original ID",
      "source_timestamp": "original source clock",
      "evidence_status": "verified|legacy_unverified|unavailable"
    },
    "parent_decision": null,
    "relationships": []
  }],
  "manifest": {
    "eligible_refs": [],
    "supplied_refs": [],
    "pending_refs": [],
    "input_digest": "hash of IDs, revisions, parent decisions and source versions"
  }
}
```

The server constructs identity, scope and revision, never trusts values returned by the model for those fields, and maps opaque references back to existing rows. Missing time stays missing. A grade-wide announcement stays grade-scoped unless the existing household roster and source evidence support a child assignment. A forwarded message retains its actual mailbox and message provenance.

The same writer returns `_memory_decisions` alongside its normal letter. Each decision names an input `memory_ref`, expected revision, action and reason. Allowed actions are `keep`, `update`, `resolve` and `merge`. `keep` may choose `show_today` or `remember_only`, with a reason and next review date where appropriate. `update`, `resolve` and `merge` require current supporting source references and quotes. Parent Done/Hide/corrections remain authoritative.

Avoid replaying a verbose operation for every unchanged fact every morning. The writer also returns `_reviewed_memory_refs` for the bounded page it reviewed. A known reviewed reference with no mutation means keep stored state unchanged; it is not permission to re-verify old source proof or override parent choices. A reference omitted from both reviewed references and valid decisions stays unchanged and unaccounted. Validate every reviewed reference against the server-selected snapshot. Send only changed-field evidence in mutations; never ask the model to reconstruct the whole historical graph.

New event/action rows keep the existing persistence path. New context facts use the same writer's source-backed output, not a separate extractor. Related gear, forms and changes carry exact target item and occurrence identities; no title-only relationship matching.

## Task 1: Lossless typed read adapter

**Status:** implemented and independently reviewed in draft [PR #412](https://github.com/alixgrosbard/dailynest/pull/412); not merged, deployed or wired to the writer. Backend parity and context facts are later tasks, not capabilities of this first SQLite adapter.

**Files:** create `briefing_memory.py` and `tests/test_briefing_memory.py`; add a narrow read wrapper in `database.py`. Do not change customer output yet.

**Interfaces:** `read_memory_snapshot(conn, user_id, as_of) -> dict`; `memory_prompt(snapshot) -> str`. The database wrapper is `get_briefing_memory_snapshot(user_id, as_of)`. The module owns server-generated references and the manifest only, not editorial filtering or sends.

- [x] Test real temporary SQLite schema, distinct sibling identities, owner scope and a manifest without a silent prose cap.
- [x] Read canonical events, actions, accepted item state and applicable parent decisions in one read transaction. Preserve canceled, done, dismissed and hidden lifecycle state without deleting rows. This adapter does not decide display eligibility.
- [x] Preserve source identities, raw times, missing times, details and stable IDs. Accepted state has no persisted mailbox binding, so keep its mailbox unknown and retain original row provenance separately, even when message IDs happen to match.
- [x] Fingerprint the complete snapshot, including revisions and parent decisions. Keep legacy proof unverified and preserve revision zero.
- [x] Independently run memory/shared-state/checkpoint and source-link tests, then commit the narrow read wrapper, adapter and tests. Full-suite failures remain a release gate, not a reason to weaken tests.

Required test shape:

```python
snapshot = read_memory_snapshot(conn, "owner", "2026-09-14")
refs = {row["item_id"] for row in snapshot["facts"]}
assert {"child_a_form", "child_b_form"} <= refs
assert "another_households_form" not in refs
assert all(row["time"] is None for row in snapshot["facts"]
           if row["item_id"] == "date_only_event")
assert set(snapshot["manifest"]["eligible_refs"]) == (
    set(snapshot["manifest"]["supplied_refs"]) |
    set(snapshot["manifest"]["pending_refs"]))
```

## Task 2: Same writer, explicit memory decisions

**Files:** modify `oneshot_digest.py` at `build_remember_block`, `build_prompt`, chunk input construction and state-update handling; extend `briefing_memory.py`; add `tests/test_briefing_memory_writer.py`.

**Interfaces:** proposed `validate_memory_decisions(snapshot, decisions, current_sources, reviewed_refs=()) -> {accepted, rejected, unaccounted}`. This is deterministic contract validation, not another relevance judge. Accepted records remain proposals until the existing persistence stage commits them.

- [ ] Write failing tests for omitted memory, wrong household reference, stale revision, invented source quote, parent-hidden item, and an unquoted time. For an omitted memory row, assert no deletion or completion proposal is produced.
- [ ] Supply typed memory to the normal writer instead of parallel lossy prose for the same items. Keep preferences and yesterday's prose explicitly separate; yesterday's prose is continuity, never source evidence.
- [ ] Attach bounded memory pages to the existing writer chunks. Each reference must be accounted for across the full build manifest. Large memory inputs remain durable and resumable; do not set a larger arbitrary global cutoff and call it complete.
- [ ] Return compact reviewed-reference lists plus sparse mutations, rather than verbose keep operations for every unchanged row. Test unknown and cross-owner reviewed references, interrupted pages, and references omitted from both outputs.
- [ ] Treat the adapter's top-level date/time as stored wall-clock values, not a timezone conversion. Normalize offset-bearing raw values using the existing family-timezone rules at the writer boundary, retaining originals. Test UTC values that fall on the previous family-local day and preserve genuinely missing times.
- [ ] Ask the existing writer to use the exact reference for changed or carried rows. The writer remains the sole owner of section choice, wording and whether unchanged background context belongs in today's letter.
- [ ] Reject only invalid state mutations. Preserve readable approved letter content when provenance repair fails, using the existing safe no-link behavior. Never silently turn an omitted item into done, never add a second model to repair memory.
- [ ] Run the new tests plus `tests/test_oneshot_digest.py`, `tests/test_briefing_state.py`, and relevant `oneshot_source_binding` tests found with `rg --files tests`. Commit and review the prompt and contract separately from enabling output changes.

Required invariant:

```python
result = validate_memory_decisions(snapshot, [], current_sources=[])
assert result["accepted"] == []
assert set(result["unaccounted"]) == set(snapshot["manifest"]["supplied_refs"])
# The caller reports incomplete accounting. It does not delete, mark done,
# or erase any stored fact, and does not invent replacement source proof.
```

## Task 3: Durable non-calendar context and safe updates

**Files:** extend `briefing_memory.py` and `database.py`; reuse mutation checks in `briefing_state.py`; add `tests/test_briefing_memory_persistence.py`. For new durable mutations, include the corresponding `database_pg.py`, `dual_write.py` and migration changes required by the existing backend-parity contract. Extend the exact control identity/signing and route seams in `digest_control_rows.py`, `digest_sender.py` and `web_server.py` only as needed for context items.

**Interfaces:** `apply_memory_decisions(conn, user_id, snapshot, accepted, current_sources, build_id) -> dict`. `briefing_item_state` continues to own event/action updates. A new `briefing_context_facts` table is only for facts that cannot honestly be events or actions.

- [ ] Write failing tests for school pickup policy and camp contact instructions that survive a later day with no new mail. Do not coerce a policy into a dated event merely to store it.
- [ ] Create `briefing_context_facts` with owner ID, stable context ID, revision, accepted fields, source identity/clock, evidence records, lifecycle status and build ID. Add a unique owner/context identity key, and deletion behavior consistent with the existing account deletion workflow. Keep full source bodies in the existing approved source-retention system only.
- [ ] Verify the current migration chain before adding a migration. The inspected base has duplicate `0046` revisions, independently reproduced by the schema test; resolve that dependency in the owning migration work rather than blindly adding another head or renumbering unrelated work here. Test backend parity and mirrored-write failure behavior without changing the active database authority.
- [ ] Require current source proof for changed facts, compare expected revision transactionally, and use the existing source-clock and parent-conflict rules. Make duplicate build application idempotent with a unique build/decision key.
- [ ] Keep rejected/unaccounted proposals visible in the run report without overwriting previous accepted memory. An unavailable original source must not become proof that a fact is false or resolved.
- [ ] Persist relationships to exact event/action/context IDs and occurrence dates. A completion receipt resolves its named task but does not remove the event or unrelated sibling task.
- [ ] Give newly displayed context facts an exact context identity with owner-scoped signed Hide/Undo and source links. Extend the supported kind deliberately; existing event/action handlers do not accept context automatically. Never manufacture a dated event or a To-do merely to obtain a button. Preserve approved `+calendar`, `see email`, `hide` behavior and no `did it` outside To do. Add tampered-kind, cross-owner, repeat-click, Undo and no-resurrection tests before any context row is enabled for display.
- [ ] Run persistence, account-scope, parent-decision, source-link and existing shared-state tests. Commit; review migration and account deletion before rollout.

## Task 4: Resume and delivery integration

**Files:** modify existing checkpoint inputs in `oneshot_digest.py` and appropriate `briefing_checkpoints.py` tests; add `tests/test_briefing_memory_restart.py`.

**Interfaces:** use `CheckpointContext.load/save` with the memory manifest digest in the stage inputs. Reuse existing delivery ownership and idempotency keys unchanged.

- [ ] Write an interruption test that saves a writer result, interrupts before persistence, resumes, and applies the exact accepted result once. Assert no second event/action identity and no duplicate delivery claim.
- [ ] Include source versions, memory revisions and parent-decision changes in checkpoint fingerprints. A changed input invalidates the affected result rather than replaying stale memory over a parent's correction.
- [ ] Freeze the input snapshot under the build identity before calling the writer. On resume, distinguish the build's own already-applied mutation receipts from external source/parent changes, so its own revision increments do not cause duplicate work or a false stale-input loop. Test a parent correction arriving after the model response but before application.
- [ ] Commit memory changes and their application receipt before marking the build stage persisted. If persistence fails, leave a retryable checkpoint and the prior memory intact. Do not bypass the established delivery path to send a handcrafted repair.
- [ ] Verify no-send shadows against an isolated database and delivery guard. Separately test the actual checkpoint store in a temporary database because `persist=False` intentionally bypasses it.
- [ ] Run the new restart tests, checkpoint tests and delivery-idempotency tests. Commit and review fail-open content behavior separately from durable state mutations.

## Task 5: Independent evidence and release decision

**Files:** extend the private source-backed replay harness; add only synthetic fixtures to git. Keep real family sources and raw model output outside the repository and Notion.

- [ ] Freeze the source manifest, roster, local day and expected facts before reading model output. Test the same sources with the existing engine and the memory-enabled engine. Record source limitations explicitly.
- [ ] Measure real provider completion time, token/call counts, retries and unaccounted references for both paths. Extra memory must not reproduce Ledger's repeated whole-graph output and timeout loop. A provider ping is not this performance gate; no fallback depends on the currently disabled Anthropic organization.
- [ ] Run consecutive-day tests: no-new-mail carry; revised date; cancellation; payment confirmation; parent Done/Hide; same-title tasks for siblings; same source received twice; interruption after a model response; retry with identical inputs.
- [ ] Have the main agent compare every displayed claim and every expected important fact against original source bodies. Grade durable admission and final HTML separately. A short good-looking letter with missing facts fails.
- [ ] Proposed B+ target, not a measurement: all critical facts correct and present when needed; at least 90% of independently enumerated important facts preserved; at least 98% supported displayed claims; no wrong-child assertions, fabricated dates/times, unsupported actionable source links, true duplicate obligations or reappearing parent-dismissed items.
- [ ] A bounded saved-email test may pass only for its stated sample. Customer rollout additionally needs representative current household coverage, attachment and linked-source accounting, and a complete final artifact. Do not translate a source-sample grade into fleet readiness.
- [ ] Open PRs with exact test commands, source-scope summary, artifact checksums and independent review. Update the existing Roadmap and Cursor Tasks, not a parallel tracking system.
- [ ] Obtain merge/ship authorization. Keep the current engine as the rollback path. Before deployment verify the quiet window and restart safety; afterward verify the intended runtime commit and unchanged/approved flags. Only grade customer delivery from actual delivered HTML.

## Ready-to-start order

Review Task 1 in draft PR #412, then start Task 2's failing contract tests and same-writer integration without enabling customer output. Implement Task 3 with its migration/control dependencies, followed by Task 4 and the evidence gate. The full-suite baseline failures need an explicit resolution before release; this plan does not authorize unrelated fixes, a provider account change, source-retention expansion or live rollout. The implementation sequence is ready, not the finished memory-enabled product.

## Self-review

- The plan preserves one editorial brain and reuses current event/action identities, controls, source bindings, checkpoints and delivery.
- It addresses loss at the read boundary, loss through omission, non-calendar context, stale updates, cross-household proof, retry duplication and interrupted builds.
- It does not promise a full-mailbox grade from the available bounded fixture, or call a code test proof of live delivery.
- It does not turn the memory alternative into another full-engine rewrite.
