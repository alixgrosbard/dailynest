# Gmail renewal personal help implementation plan

> Execute inline using the executing-plans and test-driven-development skills. Parent performs independent review before any release.

**Goal:** Prepare and deliberately execute one approved personal-help email through the app with safe coordination with automatic access mail.

**Architecture:** Reuse lifecycle_sends for one atomic account reservation, shared by automatic renewal/recovery and personal help. Add a default-read-only private-manifest CLI and a help-specific eligibility gate. Signed links and customer delivery remain existing app helpers.

**Tech Stack:** Python standard library, existing SQLite/PostgreSQL adapters, lifecycle ledger, send_customer_email.

**Spec:** Parent's October 28 execution task and private customer action manifest, which stays outside Git. No merge/deployment/send/settings/data repair is authorized.

## Constraints and review focus

- One exact recipient, exact manifest bytes hash and canonical draft copy hash, explicit execution and an approved manifest entry are required. No wildcard bulk or activation monitor.
- Only a current account/cycle-bound callback after the episode closes the episode. Old or other-account/cycle consent does not.
- Fresh account opt-out, suppression, continuing service, identity, timing and both consent tables are checked. Genuine disconnected accounts are allowed by the help-specific gate.
- Recipient-local business-day 10:00 through 10:09 only; holidays/weekends and 24-hour access-mail spacing apply.
- Do not send help within 24 hours of access mail or ahead of an approved automatic reminder in the next 24 hours.
- Uncertain claims or receipts never expire into an automatic retry. A shared atomic reservation prevents auto/help races across campaigns. Successful automatic stages can continue after spacing; personal help remains one action per account/episode.
- Private identities, drafts, signed links and authorization material never enter Git. Existing approved customer templates and schedule remain unchanged.

## Task 1: shared access-message reservation

Files: new gmail_access_delivery.py; narrow gmail_renewal_outreach.py integration; tests/test_gmail_access_delivery.py.

1. Write failing real-DB simultaneous auto/help reservation and unknown-outcome tests.
2. Implement atomic account reservation using existing lifecycle_sends and portable write transaction. Persist status/provider readback with stable attempt identity; never reclaim uncertain outcomes.
3. Route automatic renewal/recovery sends through the reservation before their existing ledger claim/provider call. Verify both campaigns and retain existing approved rendering and timing.
4. Run focused tests and commit.

## Task 2: private-manifest help preview and deliberate execution

Files: new gmail_renewal_personal_help.py, new scripts/gmail_renewal_personal_help.py, tests/test_gmail_renewal_personal_help.py.

1. Write failing dry-run-no-mutation, manifest/account/copy identity, consent isolation, opt-out/suppression/service, disconnected, 24-hour spacing, upcoming approved reminder, business-day/time and uncertain-receipt tests.
2. Implement exact recipient selection, canonical copy hashing and deterministic preview. CLI uses a read-only database adapter by default. Approved execution uses existing signed renewal link builder, customer email/unsubscribe path, lifecycle claim and stable provider idempotency, with shared reservation and fresh gate readback.
3. Verify successful synthetic send with fake transport and durable ledger readback, duplicate prevention, and provider ambiguity fail-closed.
4. Run focused regression, lint and compile. Commit/push only the isolated branch, create a draft follow-up PR if none matches, attach it and hand its exact SHA/evidence to parent and boardwriter.
