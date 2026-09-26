# Founder alert reliability implementation plan

**Goal:** Give Alix one useful morning business email about the previous day: grades for real material Digest problems, low or falling recorded opens, and actionable customer/business changes. Repair misleading alert behavior underneath it, while tracking deployment and delivered-email proof separately.

**Architecture:** Repair existing send paths and reuse durable notification records where available. Avoid a broad replacement that could silence important alarms. Keep the sender inventory and unresolved release requirements on the existing task: https://app.notion.com/p/3d94f2f99ec581a7a7e0c199a26c41e4.

**Evidence baseline:** Production and GitHub main both identify `a3ec4ac71692`. The activity-check email's actual Resend HTML reports no inbox access but uses a clean subject. Its current credential adapter calls a one-argument function with two arguments. The original coverage tests pass despite this fault. Provider records also show a recovery reminder suppressed while the founder receipt says sent.

## Constraints

- User subsequently authorized Luna implementation and deployment only if finished before the 7am Digests begin building. Verified live freeze settings start that work at 2am ET. Review was still open at 2am on September 18, so this release was not merged or deployed. A later release requires renewed authorization. No customer mail or live flag changes are part of local validation.
- Do not call local tests or rendered previews evidence of live delivery.
- An unavailable check is not a clean result and is not proof of a disconnected customer inbox.
- A submitted email is not proof of delivery; suppressed or bounced messages need an explicit failure state.
- Preserve requested signup and SMS review notices. Do not suppress unknown incident types.
- Dedupe must not swallow a new incident, changed affected accounts, or a failed notification attempt.

## Work and acceptance requirements

### Inventory and evidence

- [x] Reopen and read back the existing alert task and project source.
- [x] Read received HTML and retrieve provider HTML/status for the reported activity check and recovery receipt.
- [x] Trace all current founder mail entry points, scheduled triggers, admin wrappers, and legacy callers. Record scope gaps rather than claiming unseen paths are clean.
- [x] Keep a reviewed inventory with each sender's trigger, repeat policy, failure behavior, tests, and unresolved defects.

### Activity-check repair

Files: `coverage_sweep.py`, `tests/test_coverage_sweep.py`.

- [x] Add a failing regression that executes the default credential adapter against the actual callable signature.
- [x] Fix the adapter and distinguish checker errors, unavailable credentials, search errors, and incomplete reads.
- [x] Prevent partial or failed searches from clearing an alert as absent.
- [x] Use an incomplete-check subject whenever results are unknown; summarize affected inboxes, remove repeated explanations and the misleading execution-switch instruction.
- [x] Report Gmail request counts accurately; do not claim stored mail establishes a missed briefing.
- [x] Remove obsolete processing-record deletion and automatic activity acknowledgement. The checker is report-only even when a legacy execute argument or flag is set.
- [x] Run focused regressions and independent diff review.

### Other confirmed sender defects

Files: `oneshot_digest.py`, `blog_publisher.py`, and their focused tests.

- [x] A provider outage requiring attention because no retry is scheduled must retain its real cause.
- [x] A missing publishing credential must not generate a pending-post claim until a pending post is found.
- [x] Keep existing customer recovery and publishing behavior unchanged.

### Reliable SMS review email

Files: `sms_moments.py`, `tests/test_sms_moments.py`.

- [x] Empty morning checks must leave later same-day drafts eligible.
- [x] Freeze the founder recap payload in a dedicated durable campaign; retries reuse that payload and provider idempotency key.
- [x] Claim atomically, record failed sends, and retry only within the existing review window.
- [x] Preserve successful once-per-day behavior and legacy sent markers without modifying customer SMS claims.
- [x] Test empty-then-ready, exception-then-retry, duplicate/concurrent ticks, and successful receipts.

### Delivery truth and release

- [x] New recovery receipts describe provider acceptance as submission with delivery unconfirmed, while preserving frozen retry payloads and customer-send identities.
- [ ] Reconcile terminal suppressed/bounced delivery failures against exact provider message IDs; do not represent submission wording alone as full delivery-status repair.
- [ ] Review exact provider-message matching and failure-event reconciliation before any automated failure follow-up is enabled.
- [ ] Run focused integration checks, independently review, and publish a reviewable PR with remaining scope stated explicitly.
- [ ] After approval to ship: verify safe deployment and deployed commit; inspect the next actual provider-backed alerts and their received HTML. Until then, status remains not live.

No claim that all founder alerts are fixed is justified until the inventory and remaining delivery/repetition requirements are closed.


## Current completion boundary

The first repair batch is implemented locally: credential adapter/error handling, report-only activity diagnostics, honest provider-outage cause copy, no false empty-board publishing alert, and durable same-morning SMS recap retries. The inventory is at `docs/audits/2026-09-18-founder-alerts.md`. Independent review found the obsolete coverage mutation, which the author removed; rereview found no further material issue in that change. The final coverage-focused suite passes 74 tests, directly verified with high confidence. Automatic activity-check ticks keep diagnostic results without sending founder email; explicit manual reports remain available. Admin responses correctly promise read-only behavior. The final scheduler/route changes were independently reviewed without further material findings. Parent separately ran the earlier combined focused suite; those checks establish code behavior, not production behavior.

The business email below is implemented by Luna and independently reviewed on the same isolated PR branch. Parent final focused verification passed 393 checks with high confidence, directly observed. It is not scheduled live or delivered. The final evidence and explicit remaining limitations are in docs/audits/2026-09-18-founder-business-report.md. Provider terminal-failure reconciliation, shared classification/durable retries for remaining critical paths, other broken action links, reviewable PR/release work, and live evidence remain open. Do not describe this batch as fixing all alerts.

## Agreed business-email contract

- [ ] Replace the existing morning QA email with a morning business summary of the **previous America/New_York calendar day**. Use the existing 6:45am ET intent as the default and show that chosen time before live scheduling; no additional time-preference question is required. Do not create another overlapping scheduler.
- [ ] Send the requested daily summary even on a good day. Keep confirmed urgent customer/payment failures eligible for immediate escalation; consolidate routine diagnostic receipts rather than blindly muting every alarm.
- [ ] Lead with the useful outcome. Explain real customer problems, their impact, what is known to have happened, and the next responsible action. No jargon, flags, hashes, stack traces, routine checker output, or minor formatting imperfections in founder-facing copy.
- [ ] Include only current, explicit founder decisions. Never turn an engineering task into an invented founder decision or claim somebody is fixing it without evidence.
- [ ] Every number has a documented population, time window, evidence source and uncertainty. Exact verified counts can be labeled confirmed; sampled grades and recorded opens must carry their limitations in plain language. Read failure is unavailable, not zero or all clear.
- [ ] Do not resend any customer email as a side effect of building/retrying the founder summary.

### Proposed content and evidence rules

**Yesterday's Digests.** Show confirmed delivery count, a plain grade, material problems and review coverage. Proposed grade labels are Good, Needs attention, and Not fully checked; the label is accompanied by the number actually reviewed out of the relevant delivered population. A clean sample is a clean sample, never a fleet-wide passing grade. Grade incorrect dates, times, children, locations, required actions, unsupported instructions and verified missing obligations. Ignore taste and harmless imperfections. A parent complaint is reported as a complaint until independently checked.

**Customers needing attention.** Show unresolved missed promised deliveries, meaningful customer-reported errors, unfinished setup preventing the first Digest, and confirmed recovery failures. Distinguish account created, Gmail never connected, established connection lost, setup finished, first Digest submitted, and first Digest confirmed delivered. Apply the actual household schedule and entitlement to lateness; no simplistic time-since-signup alarm.

**Reading trends.** Name accounts with sustained low or falling recorded opens, with a comparable baseline and enough data. Never call absence of an open event proof that a person did not read. Use a compact tracking limitation, not an intrusive disclaimer. Do not compare fresh evening deliveries with older letters that had longer to be opened.

**Business changes.** Useful additions are new household signups, first delivered Digests, verified payments, cancellations and recovery outcomes. Separate invited partner accounts, free/complimentary access, trial accounts and paid subscriptions. Do not invent revenue, paying-customer totals or financial changes from incomplete local records.

**Your decisions.** Read the current work board's actual waiting-on-founder records and their direct links. Mention only the concrete decision and consequence. No Production Log dump and no static NEEDS_FOUNDER.md content.

### Source feasibility, verified against current code

| Need | Existing sources | Implementation boundary |
| --- | --- | --- |
| Delivered Digest population | `digest_history.resend_message_id`; `email_events` exact provider ID and recipient; provider email status | Join exact IDs and expected recipient, exclude previews/tests, deduplicate household-primary deliveries. Accepted receipt is not delivered. Keep suppressed/bounced/delayed/unknown distinct. |
| Actual shipped HTML | `delivered_letter_history.fetch_delivered_html` | Require its source to be `resend`; reject `stored_fallback` for delivered-content grading. That helper fetches HTML but does not verify delivery itself. |
| Source-grounded accuracy | Native source archives in `database.save_native_source`, source mailbox/ID bindings, selected build checkpoints, authorized source reads where needed | Selected-source archives can check shown claims, but cannot prove no important source was omitted. Establish complete source scope before a completeness grade. Missing source evidence leaves the relevant part unmeasured. |
| Existing QA findings | `digest_qa.run_digest_qa`, especially stored `digest_content` at lines 1597-1624; user-reported quality events | Existing QA reads stored HTML and gives its text to a reviewer without original messages. Treat findings as review candidates, not verified delivered/source-backed defects. Current severity alone is not materiality proof. |
| Recorded opens | Raw `email_events` joined by exact `resend_message_id` to a real Digest receipt | Do not use existing `digest_history.opened_at`, `opens_count`, or convenience open-rate summaries. `database.record_email_event:11397-11425` falls back to recipient address within seven days even when a non-Digest receipt has no match, so a recovery/drip open can contaminate the latest Digest's summary fields. |
| Activation | All relevant user/household records, creation and setup fields, credential state, first exact delivered Digest | Do not filter to active users before counting yesterday's signups, or users who subsequently canceled disappear. Identify real households versus invited partners and test users. Use exact delivered evidence for first value. |
| Finances | Read-only Stripe invoices, subscriptions and relevant events; local account IDs aid mapping | `processed_stripe_events` contains only event ID/type/processed timestamp, not customer/invoice payload. `billing.get_subscription_status` returns active for free grandfathered users. Local active/subscription IDs do not prove money received. Lifecycle cancellation/dunning data are conditional and not a complete business ledger. |
| Recovery | Lifecycle send/provider receipt, current Gmail state, provider delivery events/status | API acceptance is only submission. Render suppressed, bounced, delivered or unknown truthfully; a sent reminder is not a restored account. Parent verified an actual suppressed reminder whose founder notification claimed sent. |
| Founder decisions | Live Notion task records and direct URLs | Existing morning report reads Production Log and links the board; it does not retrieve current founder decisions. Verify the actual source schema/filter before implementation. Unavailable board means decisions could not be checked. |

### Minimal implementation architecture

1. **Use one previous-day anchor.** Derive yesterday's ET midnight and today's ET midnight as aware times, then query UTC bounds. Include all of that ET day's sends, including evening deliveries. Handle daylight-saving days correctly. Keep delivery-day metrics separate from lagged engagement windows.
2. **Collect explicit evidence records.** Build a structured business report whose section values carry complete, partial or unavailable status, with denominators and as-of times. An empty successful query is different from an exception. Report assembly must not mutate customer state.
3. **Persist receipt-specific quality review.** Extend the existing overnight review workflow rather than adding a competing mail scheduler. A review record needs provider receipt ID, delivered HTML fingerprint, source mailbox/IDs and source fingerprints, source-scope completeness, reviewer/rubric version, reviewed time, material findings with evidence, and a partial/unreviewed verdict where appropriate. The morning email reads finished review results. Do not substitute the current text-only QA findings or a re-rendered preview.
4. **Compute engagement from exact receipts.** Count each delivered Digest receipt once if it has a matching open event, regardless of repeated pixel loads. Use the same observation duration for both comparison windows; exclude letters too recent to mature. Proposed conservative policy, not a measured result: recorded opens at or below twenty percent after at least five mature deliveries, or a substantial decline between comparable windows with enough deliveries in each. Thresholds and observation duration are explicit policy choices, not silently invented facts. Weekly senders or missing tracking get insufficient data rather than a decline alarm.
5. **Fetch financial truth separately.** Use bounded, read-only Stripe data to distinguish a successful nonzero payment, payment failure, cancellation scheduled and cancellation effective. Do not derive a previous-day customer event from a processing timestamp alone. If provider access/data is unavailable, mark that section unavailable instead of filling in a plausible count.
6. **Render concise business copy.** Use material findings and reliable changes, not arbitrary numeric severity or recurring technical noise. Provide a safe evidence/work-record link for follow-up. Preserve the difference between customer report, suspected issue and confirmed problem.
7. **Replace the existing sender in place.** Keep scheduler job ID `morning_qa_report`, existing `MORNING_REPORT_ENABLED` gate and preview endpoint `/admin/qa/morning-report`; change its builder and remove subject-based all-clear suppression for the requested daily report. Switch the existing trigger from fixed 10:45 UTC to 6:45am in `America/New_York` at the separately authorized release. Use a dedicated durable daily report record, freeze recipient/subject/HTML once, atomically claim, and reuse a deterministic provider idempotency key for bounded retries. Do not call generic account-alert retries for expired daily reports.
8. **Retire overlapping routine mail deliberately.** Use the sender inventory to move routine scoreboard/QA/coverage receipts into internal records or the business summary. Maintain requested signup/SMS review and urgent genuine-impact escalation unless Alix changes those preferences. Do not suppress unknown alarms as a shortcut.

### Acceptance before claiming the business email works

- [ ] With a real previous-day fixture, every headline count can be traced to its exact records and ET bounds, with no invented or recycled numbers.
- [ ] Tests show that recovery/drip opens do not count as Digest opens, repeated opens count once, mismatched IDs/recipients are excluded, delayed/unknown delivery is not zero, and household partners do not inflate the denominator.
- [ ] Trend tests cover equal observation periods, insufficient samples, differing schedules, missing tracking and clearly falling versus stable recorded opens.
- [ ] Review tests distinguish exact provider HTML from stored fallback, source-backed defects from unverified QA suggestions, missing source coverage from a clean grade, and a reviewed sample from the whole delivered population.
- [ ] Activation/financial tests distinguish unfinished signup from reconnect, invited partner from new household, submitted from delivered first Digest, free/trial from paid, and payment failure from paid recovery. Missing Stripe evidence cannot produce confirmed financial totals.
- [ ] Decisions come from current explicit founder records; unavailable/stale Notion data cannot generate a fabricated request or a blanket no-decisions claim.
- [ ] Daily sender tests cover ET midnight and daylight saving, stable frozen retry payload, concurrency, failed send, duplicate scheduler ticks, receipt persistence, manual preview without sending, and no customer sends.
- [ ] Render and inspect the actual email layout with realistic synthetic business records. The copy contains no implementation jargon or technical findings and does not overgrade cosmetic problems.
- [ ] Obtain independent review; update the same task/source with exact implemented and remaining scope; provide a reviewable PR.
- [ ] After separately authorized deployment, verify deployed commit/schedule/flags, then retrieve the next real report's Resend HTML/status and independently reconcile its claims with the prior-day source records. Until then, the report remains not live and delivered proof is unmeasured.

## Local implementation completed, release not performed

Luna implemented business_report_data.py, business_report_quality.py, business_report_prepare.py, business_report.py and the existing morning route/job integration. The parent independently reviewed the implementation and verified 393 focused passing tests. The sender inventory now classifies the one shared business-report sender instead of two direct morning transports. The requested 6:45am ET schedule is code only until release. The previous-day data and source-review limits, known all-alert debt, baseline CI failures and browser-preview restriction remain explicit in the audit record. No unchecked live acceptance item above is satisfied by these local tests.

September 18 follow-up: the user exposed a customer setup reminder actually delivered at 3:02am ET. The earlier founder-alert audit missed its absent local-hour check. Luna added the scoped customer-reminder timing repair documented in the alert audit, with independent parent review and 503 focused passing tests across the combined work. The same draft PR remains unmerged and undeployed; a later authorized safe release and actual delivered behavior are still required. Known disabled legacy reminder paths and their live settings remain recorded, so this does not claim universal completion of every email alert or sender.

## Resume the unfinished alert repairs

Stopping local work at the deployment cutoff was incorrect. The cutoff restricted release, not the already authorized audit and fixes. The existing task and source are reclaimed before implementation; keep the same PR and do not deploy without renewed authorization.

- Reconcile recovery delivery against the exact provider receipt and actual recipient. Persist distinct failure notices without resending customer reminders. Missing receipts or events remain unknown, and suppressed requests must not become false successes or uncontrolled retries.
- Add a shared durable founder operations queue. Freeze the full request and recipient, claim atomically, complete only for the claim owner, require a provider receipt and durable readback, and bound uncertain retries by provider idempotency lifetime. Retain a visible attention-needed state when automated retry is no longer safe.
- Route operational founder transports through that queue. Move critical pause/hold/resolution markers after durable enqueue, and make failed diagnostic collection eligible again without repeating customer effects. Reuse separate existing business-report and SMS queues; do not route customer Digests or intentional previews as incidents.
- Retire automatic second-read receipts and overlapping routine scoreboards in favor of the requested morning report. Preserve requested signup/SMS notices, explicit manual reports, unknown critical alarms and confirmed material failures.
- Replace broken or secret-bearing alert links with the existing work record and truthful wording. The current `/admin` has no credential-free authenticated landing, so do not invent one or email its secret.
- Finish mandatory customer-local timing protection on legacy routine reminders while preserving stricter weekday rules and customer-triggered confirmations.
- Review the complete sender inventory again, update its guard, run relevant integration and concurrency tests, compare full-CI failures with the unchanged baseline, and finish the task/source handoff. Only release authorization and live verification may remain as external blockers.

CI for `a5d49433` completed with 23 failures and 15,043 passing tests (direct CI output). Seven newly appearing source-cleanup failures reproduce unchanged on the exact baseline archive: both runs have the same seven failures and 23 passes because the scheduling tests use the real clock. Previously identified health and watchdog failures also have baseline reproductions. These facts do not turn the full suite green or replace validation of the resumed changes.

Live readback during the resumed review, September 18 at approximately 6:53am ET: `/health` reported `09a834dd383e` and a healthy database. The authoritative flag route showed the morning report enabled, advance Digest builds enabled, and the existing customer-reminder time gate enabled. The CRM pause was enabled while the money-protection and onboarding processors were enabled. No flags or deployment were changed. Main has advanced beyond this branch's original baseline; integrate those changes locally and revalidate before presenting the final release candidate.


### Resumed implementation verification

Parent independently ran the combined alert, business-report, lifecycle, reminder, coverage, SMS, hold, diagnostics and retry suites: **1,003 passed and two expected failures**, directly observed on September 18. This includes real SQLite ownership/concurrency and exact-recipient reconciliation tests. A subsequent bounded correction aligns account-alert retries with the shared queue's 23h45m safety deadline; its author reports 44 focused passing tests. Parent integration verification is still required after current main is incorporated.

The remaining code-level repairs described above are implemented. Earlier unchecked items and “remaining all-alert debt” descriptions are historical, not a claim that those defects remain in the current branch. Actual visual email rendering, live schedule behavior and delivered-email evidence remain unverified. There has been no customer send, remote main merge, live setting change or deployment.


Final local integration follow-up: parent verified **140 passing checks** for the freeze, held-delivery and sender-inventory suites after adapting the newer main test and unifying the empty-hold incident identity. That correction prevents a second founder notice on the terminal recheck. The prior integrated run's only failure is resolved; its other 1,288 passes and two expected failures remain the recorded broader result. Changed-code Ruff and whitespace checks pass. Full CI for the pushed candidate is tracked on PR444; this is not a claim of green full CI or live delivery.
