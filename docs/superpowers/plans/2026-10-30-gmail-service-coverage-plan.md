# Protect current Gmail readers and explain recovery accurately

**Goal:** Cover people still receiving ordinary briefings and replace misleading account alerts with verified account history and an owned recovery action.

**Architecture:** Keep existing paid, trial and complimentary eligibility. While ordinary billing enforcement is off, admit only active, onboarded Google readers with an exact matched provider-delivered ordinary briefing in the existing 30-day service window. Use the same policy in both database adapters and the private tracker. Build founder alerts from account-bound lifecycle receipts, delivery evidence, both completion tables and the real recovery writer.

**Tech stack:** Python, existing SQLite/PostgreSQL adapters, lifecycle ledger and provider-event evidence.

**Constraints:** No new customer template, timing, activation flag, monitor or direct provider send. Preserve opt-outs, suppression, stopped service, account identity, completion isolation, duplicate guards and shared access-mail reservation. Missing evidence remains unknown. Keep all real customer details outside Git.

## Task 1: continuing-reader coverage

- Reproduce expired-trial reader exclusion and tracker mismatch with synthetic fixtures.
- Require exact delivered-message account, recipient and history binding; acceptance alone does not qualify.
- Add the shared bounded policy to both backends and tracker.
- Verify inactive, stopped, opted-out, suppressed, non-Google, stale, future and enforcement-on exclusions; propagate read errors.

## Task 2: truthful recovery alerts

- Reproduce alerts hiding earlier preventive messages and assigning routine recovery to the founder.
- Show previous preventive messages separately from recovery for the current disconnect episode, with distinct acceptance, delivery, engagement and bound completion evidence.
- Explain actual permanent-campaign ownership, current hold and conditional local send window; keep legacy-route limits explicit.
- Preserve frozen queued content and retry identity. Verify callback, wrong-account, wrong-episode and failed-read cases.

## Review and release

- Parent independently runs the combined relevant suite and reviews the diff.
- Fresh independent review covers the complete resulting PR against current main; resolve important findings.
- Push only the existing development PR, then require current exact-head hosted gates.
- Obtain action-specific release approval before merging or deploying. Verify natural approved recovery receipt and delivery separately from code readiness.
