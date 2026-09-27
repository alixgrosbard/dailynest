# Business Report Repairs Implementation Plan

> **For agentic workers:** Use the test-driven-development and executing-plans skills. Complete each checked task against the linked specification.

**Goal:** Turn source-proven Business Report findings into tracked repair work, require Alix's emailed approval before each actual Digest fix, and close repairs only with later delivered evidence.

**Architecture:** Keep the delivered-review cache as the evidence source. Copy validated findings once into the existing `qa_findings` worklist, attach them to provisional symptom groups, and store group approval and release state in a small internal table. The Business Report reads this state and shows a short founder view. A builder diagnoses the shared cause and proposes the fix before the system emails Alix.

**Tech Stack:** Python, SQLite, Flask, Resend via `email_service`, pytest.

**Spec:** [Approved DailyNest task](https://app.notion.com/p/3e74f2f99ec581ea8289e32716f037e4)

## Global Constraints

- The existing Digest repair queue remains the worklist. No new dashboard or Notion board.
- An individual Digest repair requires a concrete proposal email and Alix's explicit OK before the repair begins.
- A customer correction requires separate approval. No customer email or Digest replay is sent by this feature.
- Findings need exact delivered HTML and authorized source quotes; persisted proof uses hashes and source IDs, not quote bodies.
- A merge, deploy, and later delivered proof are distinct states.
- A partially reviewed Digest is never described as fully checked.

## Review Focus

- The same receipt reviewed twice creates one finding row and one provisional group.
- Two households with the same normalized symptom share a provisional group while keeping both receipts.
- A similar symptom with a different category is not silently merged.
- An old delivery reviewed after a release cannot count as a recurrence or closure proof.
- A failed founder email is retryable and cannot grant repair approval.

## Files and responsibilities

- `business_report_repairs.py`: schema upgrades, finding intake, provisional grouping, proposal email, approval and evidence-gated state changes, founder snapshot.
- `business_report_quality.py`: bridge each persisted validated receipt into the worklist.
- `business_report_prepare.py`: backfill cached findings in the overnight run.
- `digest_qa.py`: show Business Report groups in the existing repair queue.
- `business_report.py`: replace long raw findings with the short repair scoreboard.
- `web_server.py`: admin actions to propose, approve, and record repair stages.
- `tests/test_business_report_repairs.py`: lifecycle and safety behavior.
- Existing Business Report and repair queue tests: update expectations for the new founder view without weakening delivery coverage checks.

## Task 1: Durable intake and grouping

- [ ] Add a failing test: a source-proven cached finding enters `qa_findings` once, including receipt ID, category, source ID and hashes, without quote bodies. Run `python3 -m pytest -q tests/test_business_report_repairs.py` and confirm the new test fails for a missing function.
- [ ] Add a failing test: repeated receipt intake is idempotent; matching normalized symptoms across households share one provisional class; different categories remain separate.
- [ ] Add a failing test: a later delivered recurrence reopens a previously live or verified class, but an older delivery reviewed late does not.
- [ ] Implement `ensure_schema(db)`, `sync_quality_reviews(db, since=None) -> dict`, and `list_business_repair_classes(db) -> list[dict]` in `business_report_repairs.py`. Upgrade `qa_findings` additively and use a unique finding key. Preserve legacy QA rows and their queue behavior.
- [ ] Call intake after a durable quality review and during overnight preparation for retry/backfill. A failure must surface as unavailable in the repair view, never as an empty success.
- [ ] Run the new tests and the existing quality, prepare, and repair queue tests. Commit the intake milestone.

## Task 2: Approval email and guarded repair states

- [ ] Add a failing test: proposing a fix sends one concise founder email with problem, proposed change, affected scope, customer-correction recommendation and queue link. A failed send can retry with the same idempotency key.
- [ ] Add a failing test: `building` is refused until the recorded proposal email has been sent and an explicit approval reference is saved. Approval does not send customer mail.
- [ ] Add a failing test: `tested`, `merged`, `live`, and `awaiting_proof` require the previous state and preserve exact commit and release evidence.
- [ ] Implement `propose_fix(db, class_key, cause, change, sender=None)`, `approve_fix(db, class_key, approval_ref)`, and `advance_repair(db, class_key, stage, evidence)` in `business_report_repairs.py`. Store provider receipt and proposal hash. Only the proposal goes to the founder email address.
- [ ] Add authenticated admin POST routes under `/admin/qa/repair/` to invoke these functions. Keep the current `/admin/qa/findings` worklist and legacy repaired action intact; refuse legacy instant closure for Business Report classes.
- [ ] Run focused tests and commit the approval milestone.

## Task 3: Proof-gated closure and founder report

- [ ] Add a failing test: closure refuses a pre-release receipt, missing source ID, missing HTML/source hash, or a receipt containing the same class finding.
- [ ] Add a passing-path test: a later natural delivery with reviewed HTML, linked source and a recorded human comparison closes the class; a newer recurrence reopens it.
- [ ] Implement `verify_repair(db, class_key, receipt_id, source_id, proof_note)` by reading the immutable review cache and checking delivery time, review status, HTML hash and source hash. Save the proof metadata and human comparison note. Never send a test Digest.
- [ ] Add `repair_snapshot(db)` and render only: Alix decisions, being fixed, recurring, and proven fixed. Keep delivery counts and partial-review limits visible. If repair state is unavailable, say so instead of showing zero repairs.
- [ ] Run focused Business Report, quality, prepare, and queue tests, then the full `python3 -m pytest -q` suite. Commit the report milestone.

## Task 4: Review and handoff

- [ ] Review the whole diff against the specification and the five Review Focus cases.
- [ ] Run the final focused suite and record exact results, commit SHA, and limitations on the existing Notion task and Digest 2.0 source page. Fetch both records after updating.
- [ ] Prepare a reviewable PR. Merge, deployment, live settings, and customer correction sends remain separate decisions.
