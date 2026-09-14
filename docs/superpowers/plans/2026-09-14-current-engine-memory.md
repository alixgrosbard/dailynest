# Current-engine memory implementation plan

> For agentic workers: use `superpowers:subagent-driven-development` or `superpowers:executing-plans`, task by task. Luna writes code and tests; the main agent reviews and grades. Do not merge, deploy, change live flags, or send a customer letter without the owner's authorization.

**Goal:** Give the existing DailyNest writer durable, source-linked memory without replacing its source intake, editorial judgment, controls, or delivery path.

**Architecture:** The current writer reads new sources and typed existing facts in the same editorial pass. Stored identity and parent decisions are authoritative; display wording is not a database key. The writer may add, update, resolve, or choose when to display a fact, but an omitted row does not delete memory.

**Tech stack:** Existing Python service, existing database and checkpoint facilities, existing `llm_client`, existing one-shot writer and renderer. No vector database, embeddings, second editorial model, or new mail sender.

**Spec:** The owner's September 14 request: get Ledger to a verified B+ or prepare an actionable way to incorporate memory into the current engine. The existing project record is [Roadmap](https://www.notion.so/3d34f2f99ec5818e8fa8d5ef664316d7), with [Cursor Tasks](https://www.notion.so/3d64f2f99ec5819ebabdd0d2d758c3cb) as the work handoff.

## Decision and boundaries

This is an implementation-ready alternative, not a claim that memory integration is already built or live. The September 14 recovery assessment did not clear the B+ gate. Proceed with memory in the existing engine, retaining the useful Ledger source-validation and intake fixes in a separate PR. Do not run two customer editorial engines in parallel.

### Overnight decision evidence

The bounded no-send replay finished against the original, hash-verified saved-email sample. Exact report counts: 20 Gmail records, two explicitly excluded own-product messages, five completed no-relevant-fact decisions, zero displayable facts, and 13 sources still pending. Of eight actual model requests, six timed out. The final HTML was empty. This does not support B+ or customer readiness, even though focused code tests passed.

The sample does not cover a complete mailbox, co-parent inbox, Google Calendar, binary attachments or linked documents. It establishes a failed bounded completion gate, not a fleet-wide accuracy rate. The run started while the recovery branch was still receiving audit/harness commits; its start and end commit labels differ. Preserve that limitation and do not present the run as an exact clean-commit release certification. The final harness now records both repository identities and source hashes.

Two earlier diagnostic attempts fetched live linked pages and were stopped as invalid controlled comparisons. They are not grades. A short synthetic provider request succeeded, which shows basic connectivity, not reliable full-source Ledger processing. The recovery code remains in [PR #410](https://github.com/alixgrosbard/dailynest/pull/410); nothing here authorizes a deployment or a customer send.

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

The same writer returns `_memory_decisions` alongside its normal letter. Each decision names an input `memory_ref`, expected revision, action and reason. Allowed actions are `keep`, `update`, `resolve` and `merge`. `keep` may choose `show_today` or `remember_only`, with a reason and next review date where appropriate. `update`, `resolve` and `merge` require current supporting source references and quotes. Parent Done/Hide/corrections remain authoritative. No explicit decision means keep stored state unchanged and record the reference as not yet accounted for.

New event/action rows keep the existing persistence path. New context facts use the same writer's source-backed output, not a separate extractor. Related gear, forms and changes carry exact target item and occurrence identities; no title-only relationship matching.

## Task 1: Lossless typed read adapter

**Files:** create `briefing_memory.py` and `tests/test_briefing_memory.py`; add a narrow read wrapper in `database.py`. Do not change customer output yet.

**Interfaces:** `read_memory_snapshot(conn, user_id, as_of) -> dict`; `memory_prompt(snapshot) -> str`. The database wrapper is `get_briefing_memory_snapshot(user_id, as_of)`. The module owns server-generated references and the manifest only, not editorial filtering or sends.

- [ ] Write failing tests using temporary SQLite rows. Read two same-title actions with different IDs/children and assert that both references survive. Insert more than the current prose cap and assert every eligible reference is either supplied or explicitly pending, never silently absent.
- [ ] Read canonical `pending_events`, `action_items`, `briefing_item_state` and applicable parent decisions directly within the owner's scope. Preserve existing approved date/horizon policy for display eligibility, but do not interpret falling out of today's display window as completion or deletion.
- [ ] Preserve source mailbox/message IDs, source clocks, optional times, details and stable row IDs. Sort deterministically by due date and stable ID. Do not use normalized title as identity or deduplication.
- [ ] Generate a digest from the complete manifest, including revisions and parent decisions. Never include secret credentials. Mark missing original proof `legacy_unverified`; do not manufacture quotes from rendered text.
- [ ] Run `python -m pytest tests/test_briefing_memory.py -q`, then existing shared-state and source-binding tests. Commit only this read-only adapter and its tests.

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

**Interfaces:** `validate_memory_decisions(snapshot, decisions, current_sources) -> {accepted, rejected, unaccounted}`. This is deterministic contract validation, not another relevance judge. Accepted records remain proposals until the existing persistence stage commits them.

- [ ] Write failing tests for omitted memory, wrong household reference, stale revision, invented source quote, parent-hidden item, and an unquoted time. For an omitted memory row, assert no deletion or completion proposal is produced.
- [ ] Supply typed memory to the normal writer instead of parallel lossy prose for the same items. Keep preferences and yesterday's prose explicitly separate; yesterday's prose is continuity, never source evidence.
- [ ] Attach bounded memory pages to the existing writer chunks. Each reference must be accounted for across the full build manifest. Large memory inputs remain durable and resumable; do not set a larger arbitrary global cutoff and call it complete.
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

**Files:** extend `briefing_memory.py` and `database.py`; reuse mutation checks in `briefing_state.py`; add `tests/test_briefing_memory_persistence.py`.

**Interfaces:** `apply_memory_decisions(conn, user_id, snapshot, accepted, current_sources, build_id) -> dict`. `briefing_item_state` continues to own event/action updates. A new `briefing_context_facts` table is only for facts that cannot honestly be events or actions.

- [ ] Write failing tests for school pickup policy and camp contact instructions that survive a later day with no new mail. Do not coerce a policy into a dated event merely to store it.
- [ ] Create `briefing_context_facts` with owner ID, stable context ID, revision, accepted fields, source identity/clock, evidence records, lifecycle status and build ID. Add a unique owner/context identity key, and deletion behavior consistent with the existing account deletion workflow. Keep full source bodies in the existing approved source-retention system only.
- [ ] Require current source proof for changed facts, compare expected revision transactionally, and use the existing source-clock and parent-conflict rules. Make duplicate build application idempotent with a unique build/decision key.
- [ ] Keep rejected/unaccounted proposals visible in the run report without overwriting previous accepted memory. An unavailable original source must not become proof that a fact is false or resolved.
- [ ] Persist relationships to exact event/action/context IDs and occurrence dates. A completion receipt resolves its named task but does not remove the event or unrelated sibling task.
- [ ] Run persistence, account-scope, parent-decision, source-link and existing shared-state tests. Commit; review migration and account deletion before rollout.

## Task 4: Resume and delivery integration

**Files:** modify existing checkpoint inputs in `oneshot_digest.py` and appropriate `briefing_checkpoints.py` tests; add `tests/test_briefing_memory_restart.py`.

**Interfaces:** use `CheckpointContext.load/save` with the memory manifest digest in the stage inputs. Reuse existing delivery ownership and idempotency keys unchanged.

- [ ] Write an interruption test that saves a writer result, interrupts before persistence, resumes, and applies the exact accepted result once. Assert no second event/action identity and no duplicate delivery claim.
- [ ] Include source versions, memory revisions and parent-decision changes in checkpoint fingerprints. A changed input invalidates the affected result rather than replaying stale memory over a parent's correction.
- [ ] Commit memory changes and their application receipt before marking the build stage persisted. If persistence fails, leave a retryable checkpoint and the prior memory intact. Do not bypass the established delivery path to send a handcrafted repair.
- [ ] Verify no-send shadows against an isolated database and delivery guard. Separately test the actual checkpoint store in a temporary database because `persist=False` intentionally bypasses it.
- [ ] Run the new restart tests, checkpoint tests and delivery-idempotency tests. Commit and review fail-open content behavior separately from durable state mutations.

## Task 5: Independent evidence and release decision

**Files:** extend the private source-backed replay harness; add only synthetic fixtures to git. Keep real family sources and raw model output outside the repository and Notion.

- [ ] Freeze the source manifest, roster, local day and expected facts before reading model output. Test the same sources with the existing engine and the memory-enabled engine. Record source limitations explicitly.
- [ ] Run consecutive-day tests: no-new-mail carry; revised date; cancellation; payment confirmation; parent Done/Hide; same-title tasks for siblings; same source received twice; interruption after a model response; retry with identical inputs.
- [ ] Have the main agent compare every displayed claim and every expected important fact against original source bodies. Grade durable admission and final HTML separately. A short good-looking letter with missing facts fails.
- [ ] Proposed B+ target, not a measurement: all critical facts correct and present when needed; at least 90% of independently enumerated important facts preserved; at least 98% supported displayed claims; no wrong-child assertions, fabricated dates/times, unsupported actionable source links, true duplicate obligations or reappearing parent-dismissed items.
- [ ] A bounded saved-email test may pass only for its stated sample. Customer rollout additionally needs representative current household coverage, attachment and linked-source accounting, and a complete final artifact. Do not translate a source-sample grade into fleet readiness.
- [ ] Open PRs with exact test commands, source-scope summary, artifact checksums and independent review. Update the existing Roadmap and Cursor Tasks, not a parallel tracking system.
- [ ] Obtain merge/ship authorization. Keep the current engine as the rollback path. Before deployment verify the quiet window and restart safety; afterward verify the intended runtime commit and unchanged/approved flags. Only grade customer delivery from actual delivered HTML.

## Ready-to-start order

Start with Task 1. It is read-only and can be reviewed without changing a single customer letter. Then implement Tasks 2 and 3, followed by Task 4 and the evidence gate. No new product choice is required for this sequence; source-retention expansion and live rollout remain explicit authorization boundaries.

## Self-review

- The plan preserves one editorial brain and reuses current event/action identities, controls, source bindings, checkpoints and delivery.
- It addresses loss at the read boundary, loss through omission, non-calendar context, stale updates, cross-household proof, retry duplication and interrupted builds.
- It does not promise a full-mailbox grade from the available bounded fixture, or call a code test proof of live delivery.
- It does not turn the memory alternative into another full-engine rewrite.
