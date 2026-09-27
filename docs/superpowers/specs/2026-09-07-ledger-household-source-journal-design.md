# Ledger Household Source Journal Design

**Date:** 2026-09-07

**Status:** Shadow-only implementation on `codex/ledger-household-source-queue`, draft PR #353. Review remediation is being verified. Merge readiness and founder activation are separate decisions.

## Goal

Turn the existing plain Ledger shadow into a complete, evidence-backed household memory that one writer alone interprets. The system must preserve every source until it is explicitly addressed, allow source-proven corrections, represent related preparation beneath its event, and render a useful daily letter without any downstream semantic editor.

This remains a shadow experiment. It sends no email, writes no customer tables, changes no live Digest, and does not alter the founder account. It runs at most once per household per day through the existing admin shadow surface and writes only an isolated shadow SQLite database, reports, and HTML artifacts.

## Product contract

DailyNest covers every important kid-related fact across school, childcare, after-school programs, sports, dance, music, tutoring, clubs, camps, medical and other appointments, parties, social events, deadlines, forms, payments, changes, cancellations, and required gear or supplies.

The inbox is one source, not the source. The shadow must be able to journal facts from every source DailyNest can actually access:

- Every connected Gmail inbox in the household.
- Email bodies and the PDF, document, spreadsheet, image, and ICS text already extracted by `GmailClient`.
- Invitation and linked-page evidence already reachable through the existing source-enrichment code.
- Connected Google Calendar events when the stored Google grant permits Calendar reads.
- Published school and program calendars that pass the separate fetcher safety boundary.
- Family-app content that arrives by email or is reachable through a supported source link.

This change must not pretend to support authenticated family-app accounts for which DailyNest has no connector or permission. Those remain explicit unsupported source types in reporting, never silent claims of completeness.

## Chosen architecture

### 1. Replace the plain shadow in place

Do not add a third flavor. The current plain shadow becomes the household-source-journal shadow. Its existing JSON file is renamed as a timestamped read-only artifact before the first journal run. Its unverified rows, confidence labels, offered-source marks, and decisions never seed the new facts. The gated shadow remains available only as the existing comparison until Alix decides which experiment to delete.

The upgraded plain shadow owns a separate SQLite database under the Ledger disk directory. It does not share a connection, schema, transaction, or migration with the customer database. Its durable tables are:

- `source_records`: immutable source envelopes keyed by a stable source ID, including extraction lineage.
- `source_queue`: transactional processing status for every source revision.
- `facts`: stable parent-facing facts.
- `occurrences`: stable dated instances of a fact.
- `relationships`: writer-owned links between facts or exact occurrences.
- `field_evidence`: current and prior field values with source proof.
- `fact_aliases`: merged facts that remain inspectable through `merged_into`.
- `decisions`: append-only, replayable writer and validator decisions.
- `runs`: run budget, queue progress, safety proof, and artifact references.

SQLite transactions atomically claim source work, commit writer decisions, update facts, and finish runs. Unique source IDs make intake idempotent. `PRAGMA quick_check` runs before work; a corrupt database is preserved with a timestamped suffix and the day is skipped. The system does not create a blank replacement during that run. No source-journal state is written to `pending_events`, `action_items`, `digest_history`, `digest_jobs`, or any other customer table.

### 2. One resumable household intake journal

The shadow resolves the target user's household and gathers from every active household member, rather than silently falling back to the primary inbox. Each adapter returns `SourceEnvelope` objects with this contract:

```text
source_id          stable ID for this source revision
source_family_id   stable ID across revisions of the same email thread, event, or page
parent_source_id   source that produced this extracted child, or empty for a root source
household_id       owning household
account_user_id    connected account that supplied it
kind               gmail | attachment | invitation_card | ics | linked_page | google_calendar | published_calendar
observed_at        source observation time
source_date        source-authored date when available
title              source title
body               evidence text shown to the writer
gmail_id           original Gmail message ID when applicable
thread_id          Gmail thread ID when applicable
source_url         safe original source URL when applicable
content_digest     hash of normalized source contents
extraction_status  pending | extracted | failed | unsupported
extractor_version  named extractor and version that produced this record
metadata           source facts such as ICS recurrence, attachment names, and calendar IDs
```

Source IDs are deterministic. The same source revision is idempotent; a changed event or page becomes a new revision under the same `source_family_id`. Email bodies, each attachment, each ICS file, each invitation card, and each linked page are separate source records. Their `parent_source_id` points to the email or page that exposed them. Extracted text is never flattened into the parent email body.

Gmail collection paginates until the requested time boundary is exhausted. A cap limits one model batch, never intake. Unprocessed sources stay queued for the next batch or run. The report distinguishes discovered, extracted, queued, interpreted, committed, `no_relevant_kid_fact`, deferred, retryable failure, and unsupported sources.

The opening boundary is explicit in each run record. For the current founder comparison it is May 1, 2026, matching the earlier Ledger experiment. No message on or after that boundary may disappear because it fell past a fixed result cap. Later product rollout must choose its own documented opening boundary. Incremental runs resume from the last fully journaled source cursor and also refresh mutable direct sources.

One daily shadow run may process up to 12 sequential writer batches of 40 sources, stopping sooner at 20 elapsed minutes. That is enough to drain a typical 369-source opening journal in one run while bounding worker time and model cost. The run never marks leftover work complete; it reports the remaining count and resumes it the next day.

Batch selection is deterministic and fair. Half of each batch is the newest pending evidence, with source-authored occurrences or deadlines in the next 14 days first. The other half is the oldest pending evidence. Empty halves spill their capacity to the other side. Reports include the oldest pending source age, sources processed per batch, elapsed time, stop reason, and estimated batches remaining.

### 3. Source enrichment happens before interpretation

All Gmail sources pass through the same extraction and safe enrichment before the writer sees them, whether the shadow fetched them itself or received a household-merged corpus. This closes the current branch where injected Ledger mail skips normal link enrichment.

Extraction may expose source text and source-authored structure. It may not create, hide, label, merge, or assign a kid to a fact. Calendar notifications, attachment text, invitation cards, linked pages, and ICS files each remain separate child source records. They are evidence, not deterministic row generators.

Direct Google Calendar intake uses the existing stored OAuth grant only when it includes Calendar event access. It reads events without modifying the calendar. No new OAuth prompt, scope widening, or calendar write occurs in this PR.

Published-calendar intake remains founder-scope only until its separate security and completeness review passes. Redirect and destination validation must be reviewed before any scope change. Sports and other kid-program sources may not be excluded merely because they are not school days.

### 4. One writer owns facts, attribution, relationships, and visibility

The current DailyNest one-brain writer remains the only semantic editor. It consumes a bounded batch of pending source envelopes plus current open facts and occurrences, then returns explicit operations:

- `add_fact`
- `correct_field`
- `relate_fact`
- `merge_true_duplicate`
- `resolve_fact`
- `no_relevant_kid_fact`
- `defer_source`

Every source in the batch must receive an explicit source decision. A missing or invalid decision leaves the source pending. A source is never marked offered merely because it appeared in a prompt. `no_relevant_kid_fact` and `defer_source` are the only non-commit outcomes; there is no permanent `reject_source` state.

Every decision records the writer model, writer prompt version, operation schema version, source IDs, linked fact and occurrence IDs, exact quotes used, and the complete validated operation payload. Decisions are replayable after a writer or schema change. A new writer or schema version makes earlier `no_relevant_kid_fact` decisions eligible for replay without deleting their history. Deferred sources remain pending for a later run.

Every factual field carries evidence entries naming the source ID and an exact supporting quote. Code verifies that each quote appears in that source. Failed evidence means the field operation is rejected, while the source remains pending and the existing fact survives unchanged.

The writer may correct an already-filled field when a newer source proves the correction. The previous value and evidence remain in field history. Corrections never silently overwrite history.

The writer may name a child only with source evidence. Deterministic validation may blank an unsupported child name; it may never select a replacement child.

### 5. Stable identity without fuzzy overwrites

Stable fact IDs remain. Fuzzy similarity may be logged as a review hint but cannot overwrite, suppress, or merge facts.

Code may automatically treat two inputs as the same source revision only when their deterministic source IDs match. A fact merge requires an explicit writer operation with evidence and preserves both source histories. The losing fact remains as an inspectable alias with `merged_into` pointing to the surviving fact. Different children, different dates, different occurrences, or task-versus-event relationships are never folded by a title matcher.

### 6. Facts and occurrences represent the family week

A fact has stable occurrences and relationships:

```text
fact_id
fact_type          event | action | change | requirement | context
title
child
visibility         show | resolved | canceled
fields             current values plus evidence and prior-value history
source_ids         every corroborating source revision
created_at
updated_at

occurrence_id      stable ID for one dated instance
fact_id            owning fact
date
time
location
recurrence_source_id
source_ids

relationship_id
from_fact_id
from_occurrence_id optional exact source occurrence
to_fact_id
to_occurrence_id   optional exact target occurrence
relationship_type preparation | requirement | change | context
source_ids
```

Preparation, gear, waivers, and logistics attach beneath the relevant event or exact occurrence when the writer establishes that relationship. A requirement for one weekly class targets that class's `occurrence_id`, not the entire recurring fact. A school half-day targets the exact affected school-day occurrence. It does not compete with “first day of school” as an unrelated event or leak onto another day in the series.

An action without a dated parent remains in the existing To-do section. A related action renders beneath its event and is not repeated in the standalone list.

### 7. No semantic post-writer edits

The new plain path does not call:

- Semantic relevance or adult-life floors.
- Fuzzy add-to-update conversion.
- Code-selected child assignment.
- Stored-row or calendar-row reinjection after the writer.
- Silent source retirement.
- Automatic task completion based on age.
- Recurrence advancement beyond a source-authored recurrence rule or end date.

Provable presentation logic may:

- Sort visible occurrences chronologically.
- Omit past occurrences from today's rendered view while retaining them in history.
- Keep unresolved overdue actions visible until the parent or a source resolves them.
- Remove unsupported field values without dropping the fact.
- Render exact duplicates only when they share the same fact ID.

### 8. Passive chronological renderer

The renderer accepts only the writer-approved fact graph. It does not read other stores or inject information.

The letter contains:

- One chronological list of dated events and changes.
- Related context and preparation nested beneath the parent event.
- One To-do section for unresolved actions that are not already nested.
- Original `See email` links for Gmail evidence and source links for direct sources.
- A truthful empty state when no visible facts exist.

The rendered HTML and JSON report are written once. The shadow never invokes a send function.

### 9. Daily execution and failure behavior

The existing once-per-day claim remains separate for the upgraded plain shadow. A run with a failed SQLite integrity check preserves the database with a timestamped corrupt suffix, writes a failure record visible on the admin shadow surface, and skips the household for that day. It never starts from blank memory and never sends an alert email.

The source queue is resumable. A fetch, enrichment, or writer failure records the failure and leaves affected sources pending. Other completed sources and facts remain durable. A failure cannot erase the last good letter.

Every report records:

- Household members and source kinds attempted, without secrets.
- Counts by source and queue status.
- Every writer operation and evidence-validation outcome.
- Current facts, visible occurrences, unresolved actions, and nested relationships.
- Sources still pending, failed, or unsupported.
- Oldest-pending age, per-batch counts, elapsed time, stop reason, and estimated batches remaining.
- Proof that no email was sent and no customer table was written.

### 10. Shadow safety boundary

The path is default off, founder-controlled, and admin-triggered. “Founder-controlled” means Alix controls who may be shadowed; it does not mean the shadow alters her account.

The shadow receives a narrow `ShadowCustomerReader`, not the application `Database` object. The reader opens the customer SQLite database with `mode=ro` and `PRAGMA query_only=ON`, exposes only the specific household, roster, school-calendar, and encrypted-token reads required by intake, and owns no mutation method. Credentials may refresh in memory but are never persisted by the shadow.

The source journal, writer, renderer, and admin runner do not import `email_service`, `digest_sender` transport, or notification helpers. A static dependency test rejects those imports. A runtime send sentinel surrounds the admin shadow execution and fails the run if any delivery function is reached. Failures appear only in the shadow SQLite run record and admin surface.

The run must:

- Accept one approved target household.
- Execute at most once per household per day unless an explicit rebuild is requested.
- Write only the isolated shadow SQLite database and its report/HTML artifacts.
- Never call email delivery.
- Never create or update customer-domain rows.
- Never change flags, schedules, OAuth grants, or production configuration.

## Implementation boundaries

### In this architectural PR

Implementation is one draft PR with three independently reviewable commits and reviewer checkpoints. The PR stays draft until all three changes pass their own tests and the combined shadow proof.

**Change 1: journal and safety boundary**

- Preserve the old plain JSON as an artifact and never seed from it.
- Add the separate shadow SQLite database, integrity handling, source lineage, transactional queue, fair multi-batch draining, and run reporting.
- Read all connected household inboxes without silent cap loss.
- Record email bodies, attachments, ICS files, invitation cards, and linked pages as separate parent/child sources.
- Read Google Calendar events only when the existing grant permits it.
- Offer approved published calendars as journaled sources, not injected facts.
- Enforce the read-only customer interface and runtime no-send boundary.

**Change 2: writer and fact graph**

- Replace the current plain ops contract with versioned, replayable source decisions.
- Add field-evidenced facts, stable occurrences, occurrence-targeted relationships, correctable fields, and inspectable merge aliases.
- Remove fuzzy overwrites, code-selected children, silent retirement, automatic task completion, and guessed recurrence advancement from the upgraded plain path.

**Change 3: passive renderer and end-to-end shadow proof**

- Render chronological facts with occurrence-specific nested context and original source links.
- Keep unrelated unresolved actions in the To-do section without duplicating nested actions.
- Produce inspectable no-send reports and fixture-based end-to-end proof for the previously missed source classes.
- Prove existing gated and live Digest behavior remains unchanged while the upgraded plain path is off.

### Explicitly outside this PR

- Customer delivery or live Ledger activation.
- Any founder or customer-table write.
- New OAuth consent or permission changes.
- Authenticated connectors for family apps that DailyNest cannot currently access. The journal records these as unsupported rather than claiming completeness.
- Fleet expansion of the school-calendar fetcher.
- Deleting the gated shadow before comparative evidence exists.

## Test strategy

All behavior changes use red-green-refactor tests.

Required suites prove:

1. A 369-message household intake journals all root and extracted child sources even when one writer batch is capped at 40.
2. A two-inbox household contributes both inboxes to the same source journal.
3. An attachment, ICS file, invitation card, and linked page each have their own stable source row, `parent_source_id`, extraction status, and extractor version.
4. A calendar event is read only with an existing grant and the client never writes.
5. Twelve batches can drain 369 sources in one run; the time limit safely stops later work and accurately reports oldest-pending age and remaining batches.
6. Every unaddressed or evidence-invalid source remains pending.
7. `no_relevant_kid_fact` records writer and schema versions and becomes replayable after either version changes; deferred work remains pending.
8. A newer quoted source corrects an already-filled field while preserving the previous value and evidence.
9. An unsupported child name is blanked and no replacement is selected by code.
10. A preparation action targets one occurrence; a school half-day targets the correct school day; distinct dated occurrences survive.
11. Fuzzy lookalikes never overwrite or disappear, and a writer-approved merge leaves an inspectable alias with `merged_into`.
12. Overdue actions remain open; recurrence stops at its source-authored end.
13. Rendering performs no customer-store reads, source injection, semantic hiding, or row mutation.
14. A corrupt shadow SQLite database is preserved and the run is recorded as failed without creating blank state or sending an alert.
15. The production database rejects writes through the read-only connection; static and runtime guards prove the shadow cannot send email.
16. Existing gated and live Digest tests remain unchanged with the upgraded plain path off.

## Acceptance criteria

The PR is ready for review when:

- The new plain shadow is the only new experiment; no third flavor exists.
- Targeted Ledger tests pass and every new behavior was first observed failing.
- Existing live Digest behavior is unchanged with the shadow off.
- A fixture containing the previously missed sports, party, waiver, school, and activity sources admits each supported fact once.
- The fixture renders preparation beneath its event and preserves chronological order plus original source links.
- Reports account for every source as pending, committed, `no_relevant_kid_fact`, deferred, failed, or unsupported, with oldest-pending age.
- Static inspection and tests prove no send and no customer-table writes.
- The PR contains three reviewable implementation commits in the required order: journal and safety; writer and fact graph; renderer and end-to-end proof. Design and plan commits may precede them.
- No deployment, live flag change, or customer shadow run occurs in this work.

## Rollout after merge and deployment

Deployment is a separate founder action. After a later safe deploy, run one shadow per day starting with Alix. Grade the actual saved shadow HTML against source evidence and the real delivered Resend HTML. Add other consented households only after Alix's result is useful and source-complete. No customer receives the shadow until a separate rollout decision is made.

## Review evidence and limits

### Implementation review additions, Sep 8

- Oversized source bodies are retained as immutable parents and split into durable,
  non-overlapping child records. Core offsets and the parent content digest prove
  exact reassembly. A parent is complete only after a valid, complete child
  manifest and every child decision are complete.
- Prompt fitting measures the serialized prompt, including escaped Unicode. If the
  full fact graph leaves no room for even an empty source, the source remains
  pending with an explicit capacity error. The graph is never silently shortened.
- One writer process may mutate a household journal at a time. The household lock
  covers open, integrity checks, rebuild, writing, reporting, and close.
- Run completion now includes pending and claimed work, failed or unsupported
  sources, provider intake failures, and capacity errors. Source coverage remains
  separately and explicitly unverified, even after all journaled work is decided.

### Known limitations

- A large accumulated fact graph can exceed the writer prompt capacity. This dark
  implementation reports that state and leaves work pending; retrieval or graph
  partitioning must be designed and reviewed before customer activation.
- Deciding every journaled source does not prove that every original provider item
  was discovered or fully extracted. Reports surface partial or unknown coverage
  metadata and missing original archives, and never claim source completeness.
- Source-link tests prove URL construction only. They do not prove an authenticated
  browser can open the link for every customer mailbox.
- Exact quotes and typed field checks cannot prove semantic entailment, correct
  relevance, or complete admission. The writer can still misunderstand a genuine
  source or omit a fact while claiming it finished. Independently grade an
  original-source inventory against the journal, decisions, graph, and rendered
  output before judging founder shadow quality.
- Extracted attachment text is not an archive of the original binary. Existing
  extraction limits and failures remain visible in per-source coverage metadata.
  Unknown coverage must not be scored as a fully read source.

Current test counts, baseline commit, exact failing names, and the merge verdict
belong in the PR's latest verification comment. Earlier test totals are historical
and do not certify this revision. No merge, deployment, flag change, real household
run, or delivery is part of this remediation.
