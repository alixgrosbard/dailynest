# Ledger Household Source Journal Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the old plain Ledger shadow with a resumable, source-complete, evidence-backed household journal that one writer interprets and a passive renderer displays, without sending email or writing customer tables.

**Architecture:** A narrow read-only adapter discovers household sources and journals each root or extracted child into an isolated SQLite database. A single writer emits versioned, quoted operations into a fact and occurrence graph; deterministic code validates evidence but never invents or deletes meaning. A passive renderer reads only that graph and creates chronological no-send artifacts.

**Tech Stack:** Python 3, stdlib `sqlite3`, Flask admin route, existing Gmail and OAuth clients, Anthropic writer client, pytest.

**Spec:** `docs/superpowers/specs/2026-09-07-ledger-household-source-journal-design.md`

## Global Constraints

### Review remediation, September 8

The implementation at `513e5149` did not yet satisfy its own contracts. Apply
these changes to the existing draft PR #353, then review independently:

- Validate complete date/time components, explicit years, and complete child
  and location values. A roster-based child claim must cite the same school's
  grade notice and an unambiguous current roster match; code never picks a child.
- Give replayed decisions the same completion conditions as first application.
  Preserve occurrence evidence and refuse merges that would hide an unmapped
  occurrence. A passing conservation test cannot establish source completeness.
- Render dated actions chronologically with every deadline and occurrence.
  Nest only at an actual rendered target while retaining nested dates, times,
  locations, and field labels. Empty output is a diagnostic, not an all-clear.
- Preserve oversized source bodies and durable segment lineage. Keep incomplete
  interpretation pending across retries. Explicitly report graph capacity
  exhaustion rather than silently trimming facts or marking sources complete.
- Isolate provider failures, preserve the complete link inventory, namespace
  Calendar identity by account and calendar, and serialize household writers
  across processes and dates. Keep delivery prohibited and customer reads only.
- Compare focused regressions and the full suite with the exact same current
  main commit and environment. Fix new failures; record existing failures by
  exact test name. Do not infer baseline status from a filename or category.

Merge readiness here means dark code readiness only. Original-inbox completeness,
semantic accuracy, correct browser mailbox navigation, and real founder shadow
quality remain separate measurements. Existing delivered-letter and derived-row
fixtures are not original-source completeness evidence. No merge, deployment,
flag change, real household run, or send is authorized by this remediation.

- This is the upgraded existing plain shadow, not a third experiment.
- It runs at most once per approved household per day unless an explicit rebuild is requested.
- It sends no email, writes no customer tables, and changes no production flag, schedule, OAuth grant, or configuration.
- Customer data is exposed only through a read-only SQLite connection using `mode=ro` and `PRAGMA query_only=ON`.
- Email bodies, attachments, invitation cards, ICS files, and linked pages are separate source records connected by `parent_source_id`.
- A source remains pending until a validated writer decision explicitly accounts for it.
- Only the writer may interpret relevance, child attribution, fact identity, relationships, correction, merge, resolution, or visibility.
- Code may reject unsupported field evidence but may not select a child or delete a fact.
- The old plain JSON is preserved as a timestamped artifact and never seeds the new facts.
- One run processes at most 12 batches of 40 sources or 20 elapsed minutes, half urgent/new and half oldest pending.
- No deployment or real household shadow run is part of this PR.

---

## File map

- `letter_ledger_journal.py`: isolated SQLite schema, integrity/quarantine, source queue, facts, decisions, runs, and reports.
- `letter_ledger_shadow_reader.py`: narrow read-only customer data and credential reads.
- `letter_ledger_sources.py`: source envelope types, stable IDs, Gmail pagination, child-source lineage, Calendar reads, and batch priority.
- `letter_ledger_writer.py`: writer prompt/response schema, quote validation, replayable decisions, and fact-graph operations.
- `letter_ledger_renderer.py`: pure chronological HTML and report rendering from the fact graph.
- `letter_ledger_shadow.py`: once-daily coordinator, budgets, no-send sentinel, and artifact migration.
- `gmail_client.py`: additive structured extraction API; live flattened body behavior remains unchanged.
- `letter_ledger_engine.py`: delegate `plain=True` to the new coordinator while leaving gated behavior unchanged.
- `web_server.py`: show journal run failures and artifacts on the existing admin surface.

### Task 1: Journal, lineage, and safety boundary

**Files:**
- Create: `letter_ledger_journal.py`
- Create: `letter_ledger_shadow_reader.py`
- Create: `letter_ledger_sources.py`
- Create: `letter_ledger_shadow.py`
- Modify: `gmail_client.py`
- Test: `tests/test_letter_ledger_source_journal.py`
- Test: `tests/test_letter_ledger_shadow_safety.py`

**Interfaces:**
- Produces: `SourceEnvelope`, `ExtractedSource`, `Journal`, `ShadowCustomerReader`, `collect_household_sources`, `select_pending_batch`, `ShadowRunBudget`, and `run_household_journal`.
- `Journal.claim_batch(limit: int, now: datetime) -> list[SourceEnvelope]` returns an even urgent/old split inside one transaction.
- `Journal.finish_source(source_id, decision_id)` changes a claimed source only after a committed decision.
- `Journal.fail_run(run_id, code, detail)` records admin-visible failure without delivery.

- [ ] **Step 1: Write failing schema and idempotency tests**

Create fixtures that insert the same email revision twice and assert one root row, then insert attachment, ICS, invitation-card, and linked-page children and assert distinct stable IDs, `parent_source_id`, `extraction_status`, and `extractor_version`.

- [ ] **Step 2: Run the focused tests and verify red**

Run: `pytest -q tests/test_letter_ledger_source_journal.py -x`

Expected: import failure because the journal modules do not exist.

- [ ] **Step 3: Implement the SQLite journal and source contracts**

Add immutable `source_records`; transactional `source_queue`; `facts`; `occurrences`; `relationships`; `field_evidence`; `fact_aliases`; append-only `decisions`; and `runs`. Use unique `source_id`, foreign keys, WAL mode, and explicit transactions. Implement deterministic IDs from source family, revision digest, kind, and child locator.

- [ ] **Step 4: Prove batch fairness and full intake**

Add tests with 369 roots, a 40-source batch cap, and 12 batches. Assert every source is journaled, newest or next-14-day sources occupy half a mixed batch, old sources occupy the other half, and reports expose `oldest_pending_age_seconds`, `estimated_batches_remaining`, elapsed time, and stop reason.

- [ ] **Step 5: Add structured Gmail extraction without changing live output**

Add an opt-in `include_source_parts=False` argument to `_get_email_details`. When true, return `source_parts` entries for each extracted attachment, ICS, invitation card, and linked page while keeping the existing combined `body` byte-for-byte identical. Add a regression assertion for the default live call.

- [ ] **Step 6: Implement read-only household intake**

Open the customer SQLite path with `sqlite3.connect(f"file:{quoted_path}?mode=ro", uri=True)`, execute `PRAGMA query_only=ON`, and expose only household members, users, school calendars, and encrypted token reads. Test that `INSERT`, `UPDATE`, and `DELETE` fail through the connection and that a two-inbox fixture journals both accounts.

- [ ] **Step 7: Add Calendar read and unsupported-source tests**

Use an injected Calendar adapter. Assert a stored grant with Calendar scope may list events but never call insert/update/delete; absent scope records the adapter as unsupported. Keep published-calendar intake injected and founder-scoped.

- [ ] **Step 8: Add corruption and no-send tests**

Create a non-SQLite journal file and run integrity checking. Assert it is moved to `.corrupt-<UTC timestamp>`, no blank journal is created during that run, one failed run record is written to a separate admin failure journal, and no email/notification function is invoked. Add an AST test rejecting imports of `email_service`, `digest_sender`, and notification helpers from new shadow modules.

- [ ] **Step 9: Preserve the old plain artifact**

Test that first migration renames the old `.plain.json` to `.plain.json.artifact-<timestamp>`, records the artifact path, creates no facts from it, and is idempotent on later runs.

- [ ] **Step 10: Run Task 1 suites and commit**

Run: `pytest -q tests/test_letter_ledger_source_journal.py tests/test_letter_ledger_shadow_safety.py`

Commit: `git commit -am "feat: add isolated Ledger source journal"` after staging new files.

### Task 2: One writer and the fact graph

**Files:**
- Create: `letter_ledger_writer.py`
- Modify: `letter_ledger_journal.py`
- Modify: `letter_ledger_shadow.py`
- Test: `tests/test_letter_ledger_fact_graph.py`

**Interfaces:**
- Consumes: `Journal.claim_batch`, `SourceEnvelope`, and current open graph snapshots.
- Produces: `WriterDecision`, `validate_writer_response`, `apply_writer_decisions`, and `build_writer_prompt`.
- Valid operation names: `add_fact`, `correct_field`, `relate_fact`, `merge_true_duplicate`, `resolve_fact`, `no_relevant_kid_fact`, `defer_source`.

- [ ] **Step 1: Write failing decision-accounting tests**

Assert every claimed source must have a validated decision. Missing, malformed, or quote-invalid decisions leave that source pending. Assert `defer_source` remains pending and `no_relevant_kid_fact` records writer model, prompt version, schema version, full validated payload, and source IDs.

- [ ] **Step 2: Run the focused tests and verify red**

Run: `pytest -q tests/test_letter_ledger_fact_graph.py -x`

Expected: import failure because `letter_ledger_writer` does not exist.

- [ ] **Step 3: Implement versioned prompt and response validation**

Build one prompt containing pending source envelopes plus open facts and occurrences. Parse only the seven operations above. Validate every quoted excerpt by exact normalized containment in the named source. Reject only the invalid operation and leave its source pending.

- [ ] **Step 4: Implement evidence-backed facts and corrections**

For `add_fact`, write stable fact and occurrence IDs plus field evidence. For `correct_field`, append previous value/evidence history before setting the proven replacement. Test a newer school email corrects a date without destroying the prior value.

- [ ] **Step 5: Enforce child attribution limits**

Test that a writer-supplied child without source evidence becomes blank, the fact survives, and deterministic code never chooses a different child. Include two similarly titled facts for different children and assert both survive.

- [ ] **Step 6: Add occurrence-targeted relationships**

Test a water-bottle requirement targets one Rising Ballers occurrence, a half-day instruction targets the September 10 school occurrence, and neither attaches to the whole recurring series or a different date.

- [ ] **Step 7: Add merge aliases and eliminate fuzzy authority**

Implement only explicit `merge_true_duplicate`. Preserve the losing fact as a `fact_aliases` row with `merged_into`; retain both evidence histories. Test fuzzy title similarity alone cannot update, merge, hide, or suppress facts.

- [ ] **Step 8: Add replay and lifecycle behavior**

Make `no_relevant_kid_fact` eligible again whenever writer prompt version or schema version changes. Test overdue actions remain open and recurrence creates only source-authored occurrences through the stated end date.

- [ ] **Step 9: Connect sequential writer batches**

Loop through at most 12 batches while elapsed time is below 20 minutes. Commit each batch transactionally. Stop on budget, report leftovers, and retain completed decisions after later failures.

- [ ] **Step 10: Run Task 2 suites and commit**

Run: `pytest -q tests/test_letter_ledger_fact_graph.py tests/test_letter_ledger_source_journal.py tests/test_letter_ledger_shadow_safety.py`

Commit: `git commit -am "feat: make one writer own the Ledger fact graph"` after staging new files.

### Task 3: Passive renderer and end-to-end shadow proof

**Files:**
- Create: `letter_ledger_renderer.py`
- Modify: `letter_ledger_shadow.py`
- Modify: `letter_ledger_engine.py`
- Modify: `web_server.py`
- Modify: `tests/test_letter_ledger_plain_shadow.py`
- Create: `tests/test_letter_ledger_journal_renderer.py`

**Interfaces:**
- Consumes: `Journal.visible_graph(as_of)` and run metadata.
- Produces: `render_journal_letter(graph) -> str`, `build_run_report(...) -> dict`, and existing `spawn_shadow_day(..., plain=True)` compatibility.

- [ ] **Step 1: Write failing passive-renderer tests**

Build a graph fixture with sports, party, waiver, school, medical, camp, activity, and deadline facts. Assert one chronological list, occurrence-specific nested preparation, one unrelated To-do section, no duplicate nested action, and original Gmail `See email` or direct-source links.

- [ ] **Step 2: Run the focused tests and verify red**

Run: `pytest -q tests/test_letter_ledger_journal_renderer.py -x`

Expected: import failure because `letter_ledger_renderer` does not exist.

- [ ] **Step 3: Implement a pure renderer**

Accept an already materialized graph only. Sort dated occurrences, nest related facts under exact occurrence IDs, list unmatched unresolved actions under To-do, retain truthful empty-state copy, and never query customer/source stores or mutate graph objects.

- [ ] **Step 4: Add renderer purity and conservation tests**

Deep-copy the input graph and assert unchanged output state. Assert every visible occurrence renders exactly once, every unresolved action renders once either nested or standalone, and resolved/canceled items remain in storage but not today's letter.

- [ ] **Step 5: Delegate the existing plain entry point**

Make `run_shadow_day(..., plain=True)` and `spawn_shadow_day(..., plain=True)` call the new journal coordinator. Keep the gated path byte-for-byte behaviorally unchanged. Preserve once-daily claim and explicit rebuild semantics.

- [ ] **Step 6: Add the admin failure and artifact surface**

Display status, counts, oldest pending age, unsupported and failed source types, no-send proof, no-customer-write proof, report path, and HTML path. Do not add review holds, approvals, send buttons, or customer activation controls.

- [ ] **Step 7: Add end-to-end no-send proof**

Run a fixture household through source discovery, two writer batches, graph commit, and render. Install a delivery sentinel that raises if reached; snapshot customer tables before and after; assert zero delivery calls, identical customer rows, and only shadow SQLite/report/HTML writes.

- [ ] **Step 8: Prove old live and gated behavior is unchanged**

Run existing one-brain, sender, gated Ledger, and plain-shadow compatibility suites. Verify the new journal code is unreachable when `plain=False`.

- [ ] **Step 9: Run the complete targeted suite and commit**

Run: `pytest -q tests/test_letter_ledger_journal_renderer.py tests/test_letter_ledger_plain_shadow.py tests/test_letter_ledger_fact_graph.py tests/test_letter_ledger_source_journal.py tests/test_letter_ledger_shadow_safety.py tests/test_letter_ledger.py tests/test_digest_one_brain.py`

Commit: `git commit -am "feat: render the source journal without editorial mutation"` after staging new files.

### Task 4: Verification, documentation, and draft PR

**Files:**
- Modify: `docs/superpowers/specs/2026-09-07-ledger-household-source-journal-design.md`
- Modify: `CLAUDE.md`
- Modify: existing Notion Cursor Task `3cd4f2f9-9ec5-8148-bfcb-c1915203cbb1` through the Notion connector only

**Interfaces:**
- Produces: reviewer-ready code evidence and a draft PR. No production evidence is claimed.

- [ ] **Step 1: Run static checks and targeted tests from a clean tree**

Run: `python -m py_compile letter_ledger_journal.py letter_ledger_shadow_reader.py letter_ledger_sources.py letter_ledger_writer.py letter_ledger_renderer.py letter_ledger_shadow.py`

Run the Task 3 targeted pytest command, using `tests/test_one_brain_two_layer.py` and `tests/test_one_brain_parent_life.py` for the one-brain coverage. Then run the repository's documented full test command from `CLAUDE.md`.

- [ ] **Step 2: Review the diff against the design**

Confirm all six reviewer corrections are represented, the old JSON never seeds facts, no new shadow imports delivery modules, and no customer mutation method is reachable.

- [ ] **Step 3: Update code documentation and Notion**

Mark the source-of-truth page and existing Cursor Task with branch, commit, test evidence, and the explicit wording `not merged, not deployed, no customer shadow run`. Do not add a Production Log entry because nothing shipped.

- [ ] **Step 4: Push and open a draft PR**

Push `codex/ledger-household-source-queue` and open one draft PR against `main`. The body must separate code evidence from production evidence, explain why PR #277 was not reused, list the three implementation commits, and give exact reviewer questions.

- [ ] **Step 5: Verify the remote PR**

Read back the PR head SHA, draft state, changed files, and checks. Update the existing Cursor Task link to the PR and move it to Review while retaining `Not merged — tested`.

## Completion definition

Completion means a draft PR contains the isolated journal, replayable one-writer fact graph, passive renderer, and no-send end-to-end proof. It does not mean the architecture is deployed, live, customer-ready, or source-complete against a real inbox. Those claims require a later safe deployment and source-backed shadow grading.

## Execution result

Implemented in the isolated worktree with the three planned code commits. Focused architecture and compatibility verification: 295 passed, 1 skipped. Full repository verification: 16,987 passed, 529 skipped, 17 failures. Fifteen failures reproduced on current main; the two additional signup tests passed against main in isolation and are order-dependent rate-limit contamination. No deployment, flag change, send, or real-household shadow occurred.
