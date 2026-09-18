# Morning business report: review and release evidence

## Intended behavior

Replace the existing founder morning QA email with one daily business report at 6:45am America/New_York, covering the previous local calendar day. Reuse the existing job and feature gate. Retry a failed or uncertain founder send during the same morning using one frozen request. Customer messages are never resent by this report.

Report content covers confirmed Digest delivery, source-backed material content findings with explicit review coverage, low or falling recorded opens, new households and first delivered Digests, payment and cancellation events, and explicit founder decisions where the current board supplies them. Missing information stays unknown. Harmless wording and layout imperfections are not problems.

## Release boundary

The user requested Luna implementation and deployment only if complete before the 7am Digests began building. On September 18, production settings showed first-letter freeze enabled, prebuild disabled, all freeze cohorts selected, and a five-hour lead. The 7am cohort therefore becomes eligible at 2am ET. Review remained open when that cutoff arrived. No merge, deploy, live flag change or customer/founder test email was performed. Manual web deployment is disabled by policy until a newly authorized window; merging also risks changing automatically deployed cron services, so this branch remains unmerged.

Production and the exact comparison baseline were a3ec4ac716922cc5aae2a1cfbf31b0ce51905449 when checked. This is release evidence, not a claim that local code is live.

## Evidence limits

- Quality reads the exact Resend HTML and recipient for a recorded Digest, then checks authorized signed source links. It does not substitute stored plaintext or a preview. Selected linked sources cannot establish that every important source was included, so a clean partial review is never a whole-Digest pass.
- Original source retention is disabled in production. Source bodies are not newly retained by grading; review storage contains hashes, identifiers and derived findings. Live source reads are exact Gmail message reads, without customer reconnection changes or attachment/OCR work.
- Open comparisons use two adjacent fourteen-day send windows with equal first-forty-eight-hour observation. The proposed alert policy requires at least five delivered Digests and either recorded opens at or below twenty percent or a fall of at least thirty percentage points with sufficient records in both periods. These are chosen alert rules, not measured business statistics. Opens remain recorded signals rather than proof of reading.
- Digest history is retained for thirty days. First-delivery claims for older accounts require more evidence than the earliest remaining history row; the collector must preserve this limitation.
- Payment figures require direct payment records. Partial provider reads are labeled partial; local subscription flags do not prove revenue. Current waiting-on-founder board cards do not consistently have a concrete decision field, so the report must not invent one from a technical task title.
- Existing urgent alerts and requested signup/SMS notices remain. This business report plus the first repair batch does not close all remaining alert-delivery/repetition defects listed in the sender inventory.

## Independent review findings

The parent and independent reviewer found and returned these issues to Luna before release: UTC-versus-ET sender lease comparisons causing duplicate sends; racing builders replacing the frozen payload; absent provider receipts incorrectly marked successful; incomplete engagement silently described as complete; preview, future-event and old-history mistakes in first-delivery counts; partial review coverage presented too strongly; minor-unit money displayed as whole currency; and Gmail read paths with customer-auth mutation or unbounded attachment work. Acceptance requires actual regression checks for those failure cases.

## Validation record

The committed first repair batch 700b39bc1cdad863f765937e0764c688f67ca3f0 passed 347 focused checks before this extension. Its CI run 35311041956 had 15 failures, compared with 19 on exact baseline a3ec4ac in run 35255229098. The three newly appearing health-test names reproduce unchanged when test_web.py precedes test_health_never_redirects.py on that exact baseline: 25 passed, 7 expected failures and the same 3 failures. The shared Flask test configuration leaves SERVER_NAME=localhost, causing the real-host health requests to return 404. Standalone health tests pass. This establishes a baseline test-isolation failure, not a live route regression; it does not make the full CI suite green.

Final parent verification: 393 focused tests passed with high confidence (direct command output), covering the first alert-repair batch, new report data/quality/preparation/sender, morning endpoint, sender inventory and health routes. Ruff and both staged/unstaged whitespace checks passed. The new business-report and morning-route subset passed 61 checks separately. Independent real-database races returned one provider call, with the second caller declined and later repeats suppressed. The same isolated duplicate case failed before the repair.

The synthetic HTML preview is `/private/tmp/dailynest-business-preview.html`. Direct text/HTML checks passed for the invented-example banner, named failed recipient, partial-quality coverage, comparable open counts, USD minor-unit conversion and a real safe board link. Browser safety policy blocked opening the local file. No alternate browser or indirect workaround was used, so visual rendering remains unverified. This is not actual delivered-email proof.

At the later live check, five freeze builds were running and one was skipped since 2am ET. Those counts are exact query results with high confidence at that observation, not current permanent state. The branch remains unmerged and undeployed. A new release window is required under the user's conditional authorization. Full CI for the final extended branch and actual delivered report reconciliation remain separate release evidence; the first-batch CI comparison above is not final-branch CI proof.

CI run 35314451754 for report commit 5cd073c07f78f89977fc19b196831906a6f094c8 completed with 13 failures and 15,041 passing tests, plus 1 skipped, 54 expected failures and 11 unexpected passes (high confidence, direct CI output). The newly appearing `test_flag_off_same_shape_keeps_todays_taxonomy` failure reproduced identically on the current tree and exact baseline archive: each full file had 40 passes and that one failure. The relevant watchdog, recovery and test files are unchanged from baseline. The test timestamps its job using the real clock minus 90 minutes but evaluates at simulated noon; overnight execution puts its job before the existing slot window. This is a baseline time-dependent test failure. The suite remains non-green; this evidence does not cover the subsequent customer-reminder timing repair.


## Resumed audit completion and integration

The resumed Luna implementation closes the earlier listed code gaps for recovery delivery reconciliation, durable operational alerts, broken founder links and legacy routine-reminder timing. See the later completion section in the alert audit for the final scope. Historical recovery records without a frozen recipient remain unverified. Reconciliation is bounded to 90 days and 500 rows, with partial coverage exposed; missing provider events remain unknown. Uncertain sends stop for review rather than risk repeating a customer email.

Current main through `7ebf721e` was merged into the isolated feature branch, without conflict and without changing remote main or production. The parent independently observed 1,003 focused passes before integration, 44 account-alert passes after the deadline correction, and 1,288 integrated passes with two expected failures and one outdated hold-alert test requiring adaptation to the new queue. These are directly observed local results with high confidence. Final integration and full-CI evidence are recorded on PR444. The earlier live head and baseline descriptions above are historical snapshots, not current live claims.


Final local integration follow-up: parent verified **140 passing checks** for the freeze, held-delivery and sender-inventory suites after adapting the newer main test and unifying the empty-hold incident identity. That correction prevents a second founder notice on the terminal recheck. The prior integrated run's only failure is resolved; its other 1,288 passes and two expected failures remain the recorded broader result. Changed-code Ruff and whitespace checks pass. Full CI for the pushed candidate is tracked on PR444; this is not a claim of green full CI or live delivery.
