# Make the briefing parents can rely on

**Draft date:** September 6, 2026, ET.
**Canonical source:** [Make the briefing parents can rely on](https://app.notion.com/p/3d44f2f99ec581798859d0983b4cc091).
**Tracking:** [Cursor Tasks](https://app.notion.com/p/3d44f2f99ec581548b12c63afbd36d28) and [Roadmap](https://app.notion.com/p/3d44f2f99ec581e29db1d5cd593fd8af).
**Source-page snapshot:** September 6, 2026, 10:51 p.m. ET.
**Notion edits:** Connector only, per Alix on September 6, 2026. Never use the browser or native app to edit Notion.
**Status:** Implementation and independent review complete for the private SQLite pilot; deployment remains a separately verified step. On September 9, 2026, Alix authorized merging when ready and deploying around 3 a.m. ET, with these features enabled only for her account. Wider rollout is not authorized. The dated execution handoff below supersedes older planning-only restrictions.
**Goal:** Help a parent finish the briefing knowing what changed, what is handled, and what needs attention, without checking everything elsewhere.
**Architecture:** Build on the existing writer and shared memory to show changes since the last delivered briefing and retain parent corrections. The existing opted-in evening SMS uses the same event and task state. Confirm the active paths before implementation; do not add another downstream editor or parallel customer system.
**Tech stack:** Existing DailyNest Python/Flask application, digest writer, letter memory, Resend HTML evidence, and existing replay tools. No new service is proposed.
**Spec:** The product design and acceptance conditions below. The linked Notion project page is the canonical source; this PR is its dated review snapshot.

## Read this first

- Scope is limited to these briefing improvements. Alix's September 9 approval covers their private pilot merge and overnight deployment. It does not authorize merging unrelated PRs or enabling these features for other families.
- This PR now includes implementation and tests. The September 6 entries below remain a history of the earlier documentation-only draft. Synthetic tests and a fictional preview do not establish improvement in real delivered letters.
- Future work starts by reading the Notion source page and its latest dated log. Update that page and both linked board rows as work happens.
- Keep customer identifiers, original emails, delivered HTML, credentials, and private evidence outside GitHub and Notion. Use pseudonymous case IDs and links to already restricted evidence. Do not widen sharing.
- Use accounts and sources explicitly authorized for review. Being active or accessible is not evidence of consent. Do not use a fleet-wide replay command as the default.
- Protect relevant information across the whole child's week: school, childcare, activities, appointments, parties, transport, equipment, forms, payments, and deadlines.
- Leave PR #227 untouched. Reuse current evidence and replay work where suitable. Do not create another measurement pipeline when the existing one can answer the question.
- Dates in parent-facing text and work logs use America/New_York and explicit calendar dates. Source-event dates retain their actual timezone. Proposed phases below are an order of work, not promised delivery dates.

## The plan in parent words

1. Put meaningful changes since the last briefing at the top.
2. Let parents mark something done or correct it once, and remember it.
3. Use that same information in the existing 8 p.m. SMS for signed-up users with next-day actions.
4. Replay real cases to check that the digest and text agree.

## Product design

The briefing should answer: What changed? What do I need to do? What is already handled? What should I prepare? What decision is coming?

Preserve a readable view of the whole kid week. A changed-since-yesterday lead is a summary above that view, not permission to remove unchanged but useful events. Every actionable claim should have a direct path to its supporting source. Missing or conflicting details should be stated plainly rather than guessed.

### What changed since yesterday

**The parent benefit:** See the change immediately, without comparing two emails or rereading yesterday's briefing.

**Proposed placement:** A short "What changed since yesterday" section near the top of the digest, above the regular kid-week view. Compare with the last briefing actually delivered. If that was not yesterday, say "Since your last briefing." On a first briefing, do not invent a comparison.

**Illustrative examples only, not real family facts:**
- "Pickup is now 2:00 p.m. The school moved it from 3:15 p.m."
- "Soccer is canceled. You do not need to go to the field."
- "The permission slip is now due Thursday instead of Friday."

Each change identifies the event or task, gives the current instruction first, and links to the source. Show material changes to time, date, place, cancellation, deadline, or required preparation. A rewritten sentence or another copy of the same email is not a change. Newly discovered events belong in the regular briefing; they should not be described as something the parent was previously told had changed.

**What a passing example looks like:**
- Yesterday's delivered letter said pickup at 3:15 p.m.; the school's later email says 2:00 p.m. The next draft leads with 2:00 p.m. The regular event and any generated calendar action also use 2:00 p.m.; 3:15 appears only as clearly labeled history. Existing external calendar entries must not be claimed updated unless verified separately.
- The following day has no further update. Pickup stays at 2:00 p.m. in the normal briefing, but the same change is not announced as new again.
- A separate sibling pickup stays unchanged. An old email arriving late does not silently reverse the newer instruction.
- When nothing material changed, omit this section. The relevant events remain in the regular briefing.

### Tell us once

**The parent benefit:** A parent fixes something once and can trust the next briefing to remember it.

**Proposed interaction:** Item-level "Done" and "Correct this" controls, with a short acknowledgement showing exactly what was saved and an Undo option. Reuse working existing controls and storage. These are draft interaction choices, not claims that new buttons or SMS reply handling already exist.

**Illustrative examples only:**
- **"I already signed the permission slip."** Mark that permission-slip task done. Stop reminding the parent to sign it in later digests and the existing evening SMS. Keep the field trip, departure time, and any separate packing requirements.
- **"This soccer team is Max's, not Lily's."** Save the attribution for that identified team or series. The next briefing and later repetitions use Max. Lily's other activities stay unchanged.
- **"Pickup is different this Tuesday only."** Save it for that occurrence. The following week's usual pickup stays as it was. Ask a short scope question only if the parent has not made the scope clear.
- **"We no longer attend karate."** Save that decision for the identified activity. Stop resurfacing that activity from old messages; keep other activities and sources. Let the parent undo the decision if they return.

**What a passing example looks like:**
- A parent marks the form done; the next briefing keeps the trip and drops the form reminder. Replaying an old reminder email does not resurrect the task.
- A receipt for a sibling's different registration does not settle this task. A matching confirmation can settle it without another parent tap.
- A saved correction survives the next briefing, a later briefing, and reprocessing the original email. Both digest and existing SMS consult the same saved decision.
- A genuinely newer source that conflicts with a correction is shown as a conflict with its source, not silently treated as the parent's old mistake. No human-review hold is introduced for the rest of the briefing.
- The acknowledgement names the affected item and scope. Undo restores the prior state without changing unrelated items.

### Get ready tonight belongs to the existing SMS feature

**Existing product behavior, confirmed by Alix on September 6, 2026:** A user signed up for SMS gets an 8 p.m. text if they need to do something the next day. This is the home for "Get ready tonight." Do not propose another evening digest, separate reminder product, or new SMS enrollment flow.

**Illustrative text:** "Tomorrow's field trip: pack a lunch and bring the signed slip." Include only requirements supported by the source and still outstanding. If the slip is already done, the text should mention only the lunch.

**What this plan must connect:**
- Changed dates and cancellations from the digest's remembered state feed the existing SMS decision. A canceled trip cannot generate packing instructions.
- "Tell us once" completion and corrections apply to the existing SMS too. The digest cannot say "done" while the text asks the parent to do it again.
- A user who is not signed up gets no SMS. A signed-up user with no outstanding next-day action gets no preparation text. Do not add a new nudge solely because an event exists.
- Before implementation, identify the existing SMS owner, code path, eligibility rules, and the timezone used for its 8 p.m. schedule. Preserve that schedule; the timezone has not been independently checked in this draft. No SMS or production test is sent under this plan.

### Outside this draft's immediate focus

Keep "Next week needs a decision" and "Who is handling it" as later ideas. Reading the family's authorized sources remains a dependency for the chosen features. The real-letter review and "What did you still have to look up?" question remain the way to prove these features are useful, rather than a separate product phase that delays defining them.

## Evidence and implementation sequence

### A. Establish what parents actually received

**Deliverable:** A restricted case collection and a dated, pseudonymous consequence log.

- [ ] Record the allowed accounts, exact date range, source permissions, and who authorized the review before reading private evidence.
- [ ] Capture the delivered Resend HTML and its send identifier for each selected day. Record missing HTML as **unmeasured**. A stored snapshot, text alternative, or preview is not proof of delivery.
- [ ] Match letter items against original authorized emails and relevant authorized calendar evidence. Check beyond the first sample before declaring an item missing or assigned to the wrong child.
- [ ] Freeze what was available at each send time. Later confirmations must not leak into the earlier day's replay.
- [ ] Inspect consecutive briefings around each change or completion and include both families that receive primary emails and, where authorized, households relying on shared sources.
- [ ] Log each case using the fields below. Separate an observed consequence from a plausible consequence that the parent has not confirmed.

**Case record:** case ID; briefing dates and timezone; restricted delivered-HTML reference; restricted original-source reference and source timestamp; exact mismatch; observed or potential parent consequence; severity; recurrence in the reviewed sample; expected behavior; reviewer confidence and evidence limitations; proposed acceptance condition; before/after result; unresolved question.

**Severity order:** wrong-day/wrong-place pickup or missed obligation first; incorrect task state or lost correction next; unnecessary searching and repeated work next. Recurrence breaks ties. A rare severe failure can outrank frequent clutter. Do not turn arbitrary weights into a claimed customer-impact score.

### B. Draft the selected experiences against real cases

**Deliverable:** A before/after draft for "What changed since yesterday" and "Tell us once," plus the integration boundary with the existing SMS feature.

- [ ] Use the selected experiences above as the product scope. Choose real change, completion, and correction examples for each; use parent consequences to prioritize implementation within that scope.
- [ ] Trace the actual active path and relevant flags before assigning implementation files. Repository defaults do not establish what customers run.
- [ ] Inspect existing writer-memory operations, row matching, completion, parent correction, rendering, source collection, and the existing SMS path. Confirm how the digest and SMS will share remembered state; reuse existing controls and storage.
- [ ] Put the failing case and the negative-control cases into a scrubbed offline fixture. Do not commit real customer text.
- [ ] Draft the smallest change to evidence, memory, or writer behavior that addresses the demonstrated cause. Review the proposed file list and interfaces before coding. This planning PR does not implement that change.

**Starting code map, to re-check against the execution commit:**

| Existing area | Why inspect it |
| --- | --- |
| `letter_ledger.py` | Cross-day row identity and settling tasks without confusing tasks with events. |
| `letter_ledger_engine.py` | Writer evidence, operations, remembered state, parent correction, and comparison with delivered HTML. |
| `letter_ledger_live.py` | Integration boundary that must be understood before making any customer-path proposal. File presence alone does not prove activation. |
| `scripts/letter_ledger_replay.py` and `resend_grader.py` | Existing comparison and HTML retrieval. Verify provenance and exclude fallback snapshots from any delivered-letter score. |
| `digest_sender.py` | Subject, lead, row, links, and action rendering must tell the same story. |
| `tests/test_letter_ledger.py`, `tests/test_letter_ledger_engine.py`, `tests/test_letter_ledger_plain_shadow.py` | Existing coverage to extend only when the actual fix is selected. |

### C. Replay the same cases and challenge the fix

**Deliverable:** A dated before/after report that another reviewer can inspect.

- [ ] Reuse the same frozen source inputs and day boundaries for baseline and candidate. Record the code commit, model, prompt version, configuration, and any generation variability.
- [ ] Compare the original delivered HTML with the candidate output. Label candidate output **draft replay**, never delivered.
- [ ] Run the schedule, completion, correction, and missing-information acceptance cases, plus the negative controls below.
- [ ] Have a reviewer other than the implementation author assess the evidence and the whole relevant week. If model variability changes the conclusion, report it as unresolved.
- [ ] Record successes, failures, unchanged cases, unmeasured cases, and relevant-information losses. A prettier letter or higher row count is not success by itself.
- [ ] Keep the PR draft while acceptance is unresolved. Passing replay makes the change reviewable; it does not authorize shipping or prove live behavior.

**Negative controls:** siblings in similarly named activities; separate task and event; recurring event versus one occurrence; unrelated payment receipt; ambiguous confirmation; duplicate source email; stale source arriving later; parent correction followed by a genuinely newer update; unknown child; missing source; no new email; school closure with childcare open; timezone/date boundary.

**Acceptance to propose a later implementation for review:** the selected failure is resolved in every measured replay case for that failure; its negative controls pass; there are no new consequential errors, newly lost relevant items, or newly introduced unrelated items in the reviewed set. This is a sample-based review condition, not a universal guarantee.

### D. Draft the parent feedback loop

**Exact question:** "What did you still have to look up after reading today’s briefing?"

**Proposed interaction:** An optional short response, optionally attached to a particular item. No mandatory survey and no claim that a response automatically fixes the issue. Reuse an existing feedback route if it meets the need.

- [ ] First inspect the current feedback/reply path and draft the smallest interaction.
- [ ] Confirm where answers are stored, who can access them, and how an answer is linked to the relevant briefing without publishing customer details in project tracking.
- [ ] Code recurring themes as missing detail, wrong detail, unclear action, missing source, coordination gap, or other. Keep the parent's meaning intact.
- [ ] Feed the consequences into the same case-selection loop. Do not infer that nonresponse means satisfaction.

**Measures:** parent-reported follow-up lookups; consequential errors per reviewed briefing; completed tasks incorrectly repeated; corrections that fail on a later day; newly lost relevant information. Always report the measured dates, numerator/denominator where applicable, sample limitations, and confidence. Baseline and targets are **not yet measured**. There is no invented improvement percentage.

## Current evidence and overlap

Repository reference checked September 6, 2026: `main` at `434055eac040296af358df6c1d1d55db766c1d77`.

- [PR #330](https://github.com/alixgrosbard/dailynest/pull/330): merged writer-with-memory comparison work. Its rollout boundary says it does not change the customer send path. Reuse the learning, not an assumption that it is live.
- [PR #320](https://github.com/alixgrosbard/dailynest/pull/320): existing plan for a writer with nothing editing afterward, open when checked earlier on September 6, 2026. Coordinate before implementation so this project does not duplicate that architecture effort.
- [Digest North Star](https://github.com/alixgrosbard/dailynest/blob/434055eac040296af358df6c1d1d55db766c1d77/docs/DIGEST_NORTHSTAR.md): source coverage, reconciliation, and parent consequences already have a home in the product principles. Historical rollout statements in that file require current verification.
- No deployed commit, live flags, newly delivered customer letter, or original private source has been verified for this planning project.

## Dated work log and handoff rule

Append an entry whenever work happens. Do not overwrite history or call a planned step completed. Use `YYYY-MM-DD HH:MM ET`, with the actual America/New_York date and time. Each entry must state **who; change or decision; result; evidence link; next action**. Use explicit dates instead of "today", "yesterday", or "tomorrow" in durable logs.

When code work eventually starts, additionally log the branch, PR and full commit; tests and results; review result; merge status; deployment status checked separately; verified live flags or "not checked"; blocker; and exact next action. Link every Cursor Tasks and Roadmap update back to the same source page. Dated repo snapshots must identify the source-page revision date they reflect.

| Date, ET | Who | Change and result | Evidence | Next action |
| --- | --- | --- | --- | --- |
| 2026-09-06 21:05 ET | Codex | Started a documentation-only plan at Alix's request. Shipping remains prohibited. | Current conversation and the repository reference above. | Create the canonical page, linked board rows, and draft PR; present the short plan to Alix. |
| 2026-09-06 21:14 ET | Codex | Opened documentation-only draft PR 343. | [Draft PR](https://github.com/alixgrosbard/dailynest/pull/343). Source-file map and document checks passed; product tests and replay not run. | Finish canonical Notion links. |
| 2026-09-06 21:23 ET | Codex | Created canonical source and linked Review task plus unfinished Roadmap item. Restored project references accidentally removed by native-app editing and verified connector readback. | Canonical page and tracking links above. No merge, deployment, flag change, or customer send. | Alix reviews the plan. All future Notion work uses the connector only. |

**Current handoff:** Planning only. Implementation, source review, replay, and parent feedback collection have not begun. No product code, customer configuration, or production state changes are included. Next work is review of the concrete feature draft, then a scoped evidence review and inspection of the existing SMS integration using authorized access.

**2026-09-06 22:51 ET | Codex:** Revised the draft from Alix's feedback. Replaced the vague First Priority table with concrete change and correction examples, made those the chosen product scope, and assigned Get ready tonight to the existing opted-in 8 p.m. SMS. SMS behavior comes from Alix; production and scheduling timezone were not independently verified. No implementation or sends. Next: review these examples and map shared digest/SMS state before coding.

**2026-09-09 00:47 ET | Codex:** Alix authorized building the chosen features. Reused draft PR #343 and its linked project/cards. Brought the draft branch onto current main `564c367bcff9`; verified the only pre-implementation difference is this plan. The public health endpoint reports that same main commit. Live flags were not inspected or changed. Existing SMS code schedules the first eligible tick in the user's local 20:00 through 20:29 window, with opt-in and existing send gates. Baseline focused tests: 114 passed, one warning (SMS and one-brain parent-life tests). Full baseline suite is running separately. Next: implement durable parent decisions, a comparison with delivered briefings, and shared event/task state for the existing SMS; review and test before pushing the draft.

**2026-09-09 01:53 ET | Codex:** Implemented delivered-letter comparisons, durable parent decisions, and shared briefing/SMS state behind a default-off exact-account pilot gate. The full main baseline finished with 13 failures, 17,144 passes, 529 skips, 56 expected failures, and 12 unexpected passes; these are observed local results, not a production claim. Focused implementation suites passed, but independent review found integration defects in moved dates, series corrections, and existing-item adoption. Fixes and full branch verification are in progress. Nothing is merged or deployed; no production flags or customer sends changed. Alix authorized merging when complete and a deployment around 03:00 ET, with the new features enabled only for her. A one-time task follow-up is scheduled. Broader rollout requires real-source review, delivered pilot verification, and her approval.

**2026-09-09 01:53 ET | Codex, Notion:** Connector access recovered. The canonical page, Cursor Tasks, and Roadmap were updated and read back through the connector. Both cards show In progress; Cursor ownership is Codex, Roadmap remains unfinished. Dated approval, implementation state, and review blockers are recorded. No Production Log row is appropriate until merge or deployment.

**Preview:** `scripts/preview_briefing_upgrades.py` generates a fictional, offline preview using the actual briefing renderer and an isolated temporary database. It includes before/after, completed task with preserved trip, correction, undo, and an example evening text. Links are inactive and no provider is contacted. It is a layout demonstration, not evidence that a real customer's briefing or text was delivered.

**2026-09-09 02:25 ET | Codex:** Alix clarified that the preview should focus on the time/date change feature. The visible preview now has only yesterday/today views with a changed pickup time and moved trip date; supporting demos remain local test artifacts. The first delivered pilot briefing establishes the comparison baseline, so it does not claim changes against older letters without a saved snapshot. Independent review passed at `c68cc636` for the exact-account SQLite pilot after normal-path, clock, cancellation, undo, and Sunday-view fixes. Current main `135f52ce` was integrated; final branch testing and baseline failure comparison remain in progress. No merge, production flag change, or deployment has occurred.

**Database boundary:** The current runtime directly instantiates SQLite. PostgreSQL has migration 0044 and parent-decision methods, but shared-state and delivered-snapshot adapters remain required before any future PostgreSQL cutover. This pilot is not a claim that the whole feature is PostgreSQL-ready.

**2026-09-09 02:40 ET | Codex:** Independent comparison confirmed that clean main `135f52ce` and the feature branch have the same 13 persistent full-suite failure names. The two additional branch source-inspection failures passed on an independent stable rerun; the original run overlapped a source-file edit. The 335-test focused pilot acceptance suite passed. Main `83dce67a` was integrated, including early preparation of letters. Review found that frozen sends did not retain provider delivery IDs, so commit `db8e4c4f` now preserves the actual primary recipient receipt and send time through recovery. Its 28 held-send tests passed; final independent review and a stable full run are in progress. A read-only live check confirmed Alix's September 9 morning letter was already prepared before pilot activation. Its bytes stay intact; the next fresh pilot build establishes the comparison baseline. Nothing has merged or deployed from this PR.

**2026-09-09 02:55 ET | Codex:** Final stable full run at `0dbfc1ff` completed with 17,311 passes and the same 13 failure names as clean main, with no new failing names. Main's approved empty-letter fix was integrated at `27079a5b`. Its new rule correctly rejected an empty retry-test fixture; `01a37a30` updates only that fixture to contain a valid row. Final combined acceptance passed all 616 tests, and independent review approved `01a37a30` for the exact-account SQLite pilot. These are observed local results; GitHub CI is a separate pending run, and a delivered pilot remains ungraded. Alix's September 9 morning letter was already prepared before activation and keeps its bytes. Merge is authorized; release must wait for a fresh safe-to-restart result.
