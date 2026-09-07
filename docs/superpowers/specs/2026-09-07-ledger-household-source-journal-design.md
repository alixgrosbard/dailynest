# Ledger Household Source Journal Design

**Date:** 2026-09-07

**Status:** Proposed for founder review

## Goal

Turn the existing plain Ledger shadow into a complete, evidence-backed household memory that one writer alone interprets. The system must preserve every source until it is explicitly addressed, allow source-proven corrections, represent related preparation beneath its event, and render a useful daily letter without any downstream semantic editor.

This remains a shadow experiment. It sends no email, writes no customer tables, changes no live Digest, and does not alter the founder account. It runs at most once per household per day through the existing admin shadow surface and writes only isolated Ledger state, reports, and HTML artifacts.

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

Do not add a third flavor. The current plain shadow becomes the household-source-journal shadow. Its existing file is preserved before the first schema upgrade. The gated shadow remains available only as the existing comparison until Alix decides which experiment to delete.

The new plain-state schema contains four durable collections:

- `sources`: immutable source envelopes keyed by a stable source ID.
- `source_queue`: processing status for every source revision.
- `facts`: stable parent-facing facts with field-level evidence and relationships.
- `decisions`: append-only writer and validator decisions.

The state file remains under the Ledger disk directory and uses atomic replace plus previous-file backup. No source-journal state is written to `pending_events`, `action_items`, `digest_history`, `digest_jobs`, or any other customer table.

### 2. One resumable household intake journal

The shadow resolves the target user's household and gathers from every active household member, rather than silently falling back to the primary inbox. Each adapter returns `SourceEnvelope` objects with this contract:

```text
source_id          stable ID for this source revision
source_family_id   stable ID across revisions of the same email thread, event, or page
household_id       owning household
account_user_id    connected account that supplied it
kind               gmail | google_calendar | published_calendar | linked_page
observed_at        source observation time
source_date        source-authored date when available
title              source title
body               evidence text shown to the writer
gmail_id           original Gmail message ID when applicable
thread_id          Gmail thread ID when applicable
source_url         safe original source URL when applicable
content_digest     hash of normalized source contents
metadata           source facts such as ICS recurrence, attachment names, and calendar IDs
```

Source IDs are deterministic. The same source revision is idempotent; a changed event or page becomes a new revision under the same `source_family_id`.

Gmail collection paginates until the requested time boundary is exhausted. A cap limits one model batch, never intake. Unprocessed sources stay queued for the next batch or run. The report distinguishes discovered, enriched, queued, interpreted, committed, explicitly ignored, retryable failure, and unsupported sources.

The initial journal uses the existing historical boundary selected for the experiment, but no message inside that boundary may disappear because it fell past a fixed result cap. Incremental runs resume from the last fully journaled source cursor and also refresh mutable direct sources.

### 3. Source enrichment happens before interpretation

All Gmail sources pass through the same extraction and safe enrichment before the writer sees them, whether the shadow fetched them itself or received a household-merged corpus. This closes the current branch where injected Ledger mail skips normal link enrichment.

Extraction may expose source text. It may not create, hide, label, merge, or assign a kid to a fact. Calendar notifications and ICS attachments are source evidence, not deterministic row generators.

Direct Google Calendar intake uses the existing stored OAuth grant only when it includes Calendar event access. It reads events without modifying the calendar. No new OAuth prompt, scope widening, or calendar write occurs in this PR.

Published-calendar intake remains founder-scope only until its separate security and completeness review passes. Redirect and destination validation must be reviewed before any scope change. Sports and other kid-program sources may not be excluded merely because they are not school days.

### 4. One writer owns facts, attribution, relationships, and visibility

The current DailyNest one-brain writer remains the only semantic editor. It consumes a bounded batch of pending source envelopes plus current open facts and returns explicit operations:

- `add_fact`
- `correct_field`
- `relate_fact`
- `merge_true_duplicate`
- `resolve_fact`
- `reject_source`
- `defer_source`

Every source in the batch must receive an explicit source decision. A missing or invalid decision leaves the source pending. A source is never marked offered merely because it appeared in a prompt.

Every factual field carries evidence entries naming the source ID and an exact supporting quote. Code verifies that each quote appears in that source. Failed evidence means the field operation is rejected, while the source remains pending and the existing fact survives unchanged.

The writer may correct an already-filled field when a newer source proves the correction. The previous value and evidence remain in field history. Corrections never silently overwrite history.

The writer may name a child only with source evidence. Deterministic validation may blank an unsupported child name; it may never select a replacement child.

### 5. Stable identity without fuzzy overwrites

Stable fact IDs remain. Fuzzy similarity may be logged as a review hint but cannot overwrite, suppress, or merge facts.

Code may automatically treat two inputs as the same source revision only when their deterministic source IDs match. A fact merge requires an explicit writer operation with evidence and preserves both source histories. Different children, different dates, different occurrences, or task-versus-event relationships are never folded by a title matcher.

### 6. Facts and occurrences represent the family week

A fact has a type and optional relationship:

```text
fact_id
fact_type          event | action | change | requirement | context
title
child
visibility         show | resolved | canceled
parent_fact_id     related event or action, chosen by the writer
occurrences        dated instances, each with time, location, recurrence source, and evidence
fields             current values plus evidence and prior-value history
source_ids         every corroborating source revision
created_at
updated_at
```

Preparation, gear, waivers, and logistics attach beneath the relevant event when the writer establishes that relationship. A school half-day is represented as context or a schedule change on the affected school-day occurrence. It does not compete with “first day of school” as an unrelated event.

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

The existing once-per-day claim remains separate for the upgraded plain shadow. A run with corrupt state quarantines the file, alerts the founder through the existing fail-closed path, and skips the household for that day. It never starts from blank memory.

The source queue is resumable. A fetch, enrichment, or writer failure records the failure and leaves affected sources pending. Other completed sources and facts remain durable. A failure cannot erase the last good letter.

Every report records:

- Household members and source kinds attempted, without secrets.
- Counts by source and queue status.
- Every writer operation and evidence-validation outcome.
- Current facts, visible occurrences, unresolved actions, and nested relationships.
- Sources still pending, failed, or unsupported.
- Proof that no email was sent and no customer table was written.

### 10. Shadow safety boundary

The path is default off, founder-controlled, and admin-triggered. “Founder-controlled” means Alix controls who may be shadowed; it does not mean the shadow alters her account.

The run must:

- Accept one approved target household.
- Execute at most once per household per day unless an explicit rebuild is requested.
- Write only the upgraded plain Ledger file and its report/HTML artifacts.
- Never call email delivery.
- Never create or update customer-domain rows.
- Never change flags, schedules, OAuth grants, or production configuration.

## Implementation boundaries

### In this architectural PR

- Upgrade the plain shadow state and safely preserve the prior file.
- Add the durable source journal and resumable queue.
- Read all connected household inboxes without silent cap loss.
- Apply existing attachment, ICS, invitation, and link enrichment uniformly before the writer.
- Read Google Calendar events only when the existing grant permits it.
- Offer approved published calendars as journaled sources, not injected facts.
- Replace the current plain ops contract with field-evidenced fact and relationship operations.
- Remove semantic post-writer decisions from the upgraded plain path.
- Render chronological facts with nested context and original source links.
- Produce inspectable no-send reports and tests proving the safety boundary.

### Explicitly outside this PR

- Customer delivery or live Ledger activation.
- Any founder or customer-table write.
- New OAuth consent or permission changes.
- Authenticated connectors for family apps that DailyNest cannot currently access.
- Fleet expansion of the school-calendar fetcher.
- Deleting the gated shadow before comparative evidence exists.

## Test strategy

All behavior changes use red-green-refactor tests.

Required suites prove:

1. A 369-message household intake journals all 369 sources even when one writer batch is capped at 40.
2. A two-inbox household contributes both inboxes to the same source journal.
3. Attachment text, ICS facts, invitation details, and safe linked-page text reach the writer in injected and self-fetched flows.
4. A calendar event is read only with an existing grant and the client never writes.
5. Every unaddressed or evidence-invalid source remains pending.
6. A newer quoted source corrects an already-filled field while preserving the previous value and evidence.
7. An unsupported child name is blanked and no replacement is selected by code.
8. A preparation action nests beneath its event; a school half-day nests with the correct school day; distinct dated occurrences survive.
9. Fuzzy lookalikes never overwrite or disappear.
10. Overdue actions remain open; recurrence stops at its source-authored end.
11. Rendering performs no store reads, source injection, semantic hiding, or row mutation.
12. A corrupt state quarantines and skips rather than rebuilding blank.
13. The shadow sends zero emails and writes zero customer tables.
14. Existing gated and live Digest tests remain unchanged with the upgraded plain path off.

## Acceptance criteria

The PR is ready for review when:

- The new plain shadow is the only new experiment; no third flavor exists.
- Targeted Ledger tests pass and every new behavior was first observed failing.
- Existing live Digest behavior is unchanged with the shadow off.
- A fixture containing the previously missed sports, party, waiver, school, and activity sources admits each supported fact once.
- The fixture renders preparation beneath its event and preserves chronological order plus original source links.
- Reports account for every source as pending, committed, explicitly rejected, failed, or unsupported.
- Static inspection and tests prove no send and no customer-table writes.
- No deployment, live flag change, or customer shadow run occurs in this work.

## Rollout after merge and deployment

Deployment is a separate founder action. After a later safe deploy, run one shadow per day starting with Alix. Grade the actual saved shadow HTML against source evidence and the real delivered Resend HTML. Add other consented households only after Alix's result is useful and source-complete. No customer receives the shadow until a separate rollout decision is made.
