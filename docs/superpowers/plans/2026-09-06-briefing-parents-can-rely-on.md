# Make the briefing parents can rely on

**Draft date:** September 6, 2026, ET.
**Canonical source:** [Make the briefing parents can rely on](https://app.notion.com/p/3d44f2f99ec581798859d0983b4cc091).
**Tracking:** [Cursor Tasks](https://app.notion.com/p/3d44f2f99ec581548b12c63afbd36d28) and [Roadmap](https://app.notion.com/p/3d44f2f99ec581e29db1d5cd593fd8af).
**Source-page snapshot:** September 6, 2026, 9:23 p.m. ET.
**Notion edits:** Connector only, per Alix on September 6, 2026. Never use the browser or native app to edit Notion.
**Status:** Draft for Alix. Planning only. Nothing is approved to ship.
**Goal:** Help a parent finish the briefing knowing what changed, what is handled, and what needs attention, without checking everything elsewhere.
**Architecture:** Build on the existing writer and memory work. Give the writer reliable source evidence and remembered family decisions. Select the actual implementation change from recurring failures in delivered letters; do not add another downstream editor or parallel customer system.
**Tech stack:** Existing DailyNest Python/Flask application, digest writer, letter memory, Resend HTML evidence, and existing replay tools. No new service is proposed.
**Spec:** The product design and acceptance conditions below. The linked Notion project page is the canonical source; this PR is its dated review snapshot.

## Read this first

- Alix said on September 6, 2026: "do not ship anything else." This draft does not authorize a merge, deployment, live flag change, scheduled job, customer send, or customer-data write.
- This PR changes documentation only. No customer letters were graded and no product improvement was measured while drafting it.
- Future work starts by reading the Notion source page and its latest dated log. Update that page and both linked board rows as work happens.
- Keep customer identifiers, original emails, delivered HTML, credentials, and private evidence outside GitHub and Notion. Use pseudonymous case IDs and links to already restricted evidence. Do not widen sharing.
- Use accounts and sources explicitly authorized for review. Being active or accessible is not evidence of consent. Do not use a fleet-wide replay command as the default.
- Protect relevant information across the whole child's week: school, childcare, activities, appointments, parties, transport, equipment, forms, payments, and deadlines.
- Leave PR #227 untouched. Reuse current evidence and replay work where suitable. Do not create another measurement pipeline when the existing one can answer the question.
- Dates in parent-facing text and work logs use America/New_York and explicit calendar dates. Source-event dates retain their actual timezone. Proposed phases below are an order of work, not promised delivery dates.

## The plan in parent words

1. Find the moments when a parent still had to hunt for an answer or could have done the wrong thing.
2. Fix the most harmful problem that keeps happening.
3. Replay the same days and check that the fix helps without losing useful information.
4. Build the helpful extras on that reliable foundation.

## Product design

The briefing should answer: What changed? What do I need to do? What is already handled? What should I prepare? What decision is coming?

Preserve a readable view of the whole kid week. A changed-since-yesterday lead is a summary above that view, not permission to remove unchanged but useful events. Every actionable claim should have a direct path to its supporting source. Missing or conflicting details should be stated plainly rather than guessed.

### First priority: make changes, completion, and corrections stick

These are candidate problems to investigate, not a claim that all are currently broken. Select the first fix only after reviewing delivered evidence and recurrence.

| Parent problem | Proposed behavior | Acceptance condition |
| --- | --- | --- |
| Schedule change | Lead with the current time, date, or location and label the change. | The correct current detail is prominent. Superseded text cannot look actionable in the subject, lead, event row, task, or calendar action. Any retained history is clearly historical. |
| Completed task | Use a matching confirmation or explicit parent completion to settle the task. | The reminder stops in the next briefing and stays stopped on later days. The associated event remains. A receipt for a sibling or a different registration cannot settle this task. |
| Parent correction | Remember the correction with its intended scope and origin. | The next briefing and a later briefing preserve it. Reprocessing the old email cannot undo it. A one-off change does not rewrite an entire series or another child's event. New contradictory evidence is exposed rather than silently replacing the correction. |
| Missing information | Recover the relevant item from the family's authorized sources. | The item appears with supported details. The comparison shows no newly introduced unrelated items and no newly lost relevant items in the reviewed cases. |
| Repeated reminder | Keep the event visible while timing task reminders to the actual need. | Duplicate copies do not create duplicate work. An unfinished, newly urgent task can reappear; a completed task cannot reappear merely because another email repeats it. |

### Bigger ideas, drafted for later

| Idea | Illustrative copy, not a real customer fact | What must be true before building it |
| --- | --- | --- |
| What changed since yesterday | "Pickup moved earlier. The new time is in today's school update." | Reliable identity across days; dated source evidence; changed details remain consistent everywhere. |
| Get ready tonight | "Tomorrow's trip: pack the lunch listed in the teacher's note." | Each requirement comes from evidence. Generic suggestions, if offered, are clearly optional. Already finished preparation stays finished. |
| Next week needs a decision | "School is closed; the childcare calendar says the center is open." | Read the right school and childcare sources, reconcile dates, and distinguish a possible coverage gap from a confirmed one. Do not invent travel times or availability. |
| Who is handling it | "Pickup: claimed by a parent." | Explicit claim and shared state visible to the household. Receiving an email never assigns responsibility. No notification or message is sent under this draft. |
| Tell us once | "Done", "This changed", "Wrong child" | An easy correction path, clear scope, acknowledgement, durable memory, and a way to undo. Existing correction and completion flows must be inspected before proposing another interface. |
| Information beyond the inbox | "This came from your shared calendar." | Authorized access and correct household/school binding. Explain unavailable sources without claiming coverage that was never checked. |

These ideas do not all need to become new sections. Prototype the smallest readable briefing that answers the questions without making the email longer by default.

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

### B. Select and draft the smallest useful fix

**Deliverable:** One chosen recurring problem, its before example, its acceptance condition, and a reviewed draft implementation boundary.

- [ ] Compare the consequences and recurrence, then name the first fix on the canonical page with the selection date and reason.
- [ ] Trace the actual active path and relevant flags before assigning implementation files. Repository defaults do not establish what customers run.
- [ ] Inspect existing writer-memory operations, row matching, completion, parent correction, rendering, and source collection. Reuse them rather than inventing parallel state.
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

**Current handoff:** Planning only. Implementation, source review, replay, and parent feedback collection have not begun. No product code, customer configuration, or production state changes are included. Next work is Alix's review of this draft, followed by an explicitly scoped evidence review using authorized accounts.
