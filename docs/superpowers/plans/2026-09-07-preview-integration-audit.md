# Personal signup preview: integration handoff

Read-only code audit against checkout `434055eac040296af358df6c1d1d55db766c1d77`. Route and function references below are verified in this checkout, not authenticated production observations. No provider calls or tests were run for this audit. User confirmation is required before any deployment.

## Finding

A personal preview before payment has reusable build/render primitives, but no verified customer-ready, isolated preview lifecycle. Implement it as a separate authenticated, resumable build with its own artifact storage. Do not repurpose the first-send helper or scheduled frozen snapshots. Digest quality changes belong to the separate product-quality workstream.

## Current flow and side effects

| Seam | Verified behavior |
| --- | --- |
| `web_server.py:4231`, OAuth callback region | Commits pending children after OAuth. New signup with kids and signup V2 goes to `/onboard/plan`; otherwise to child setup. Email-link attachment also invokes the first-digest helper, whose incomplete-onboarding guard can skip it. |
| `web_server.py:5485`, `onboard_plan` | POST saves schedule, marks onboarding complete, synchronizes household schedule, may send lifecycle welcome, refreshes scheduler and calls `_fire_first_digest_async` before Checkout. Existing card-free experiment can finish without Checkout. |
| `web_server.py:3814`, `_fire_first_digest_async` | Requires mailbox and completed onboarding; claims first digest atomically. Runs initial scan and signup alert. Depending on `FIRST_DIGEST_ON_SCHEDULE_ENABLED`, either stops after backfill or calls the real send pipeline. It is not a no-send builder. |
| `web_server.py:10743`, `billing_success` | Links Stripe billing, invokes same first-digest helper, registers scheduler, sends signup confirmation and redirects via `_post_signup_landing` (`2876`). |
| `web_server.py:5725`, `welcome` | Displays saved family, schedule and recipient details; deliberately does not fabricate briefing rows. |
| `auth.py:154`, `onboarding_required` | Requires completed onboarding and billing, with existing grandfathered/card-free exceptions. Do not weaken this global gate to expose previews. |

## Reuse candidates and rejected shortcuts

- `oneshot_digest.py:9260`, `run_oneshot_digest(...persist=False, strict_shadow=True)`: real parsed briefing build without normal customer-state persistence. Its first-letter depth/review options and current production engine selection need explicit comparison before claiming preview parity.
- `oneshot_digest.py:10032`, `render_oneshot_html(...strict_shadow=True)`: returns HTML, text and subject through the real renderer. Sets `_oneshot_read_only`; does not send or write digest history.
- The builder accepts `parsed=` to reuse built content without another model/Gmail fetch. Promoting that content into scheduled delivery requires separate persistence/freshness design and is outside this isolated onboarding handoff.
- `first_letter_freeze.py` documents `held_digests` snapshots that automatically release and affect scheduled rebuilding. These are send-capable records, unsuitable for an independent signup preview.
- `web_server.py:5776` onward, `/scan-preview` and `/api/scan/start`, use `SmartScanner.scan_preview`. This is a separate demo scanner, not proof of the normal briefing's quality. OAuth comments around `4295` document its removal from the front door after lengthy pre-setup waiting.
- Never call `send_shadow_digest`: it sends a founder copy despite not sending to the family.

## Trial clock: current behavior to preserve or explicitly revise

- OAuth account creation stamps `users.trial_ends_at = datetime.now() + cohort trial duration` in `auth.py:627-634`. Email-first account creation stamps the same clock in `web_server.py:9094-9103`, before Gmail connection or onboarding completion. These are verified code behaviors, not measured customer outcomes.
- Card-free access uses this existing timestamp (`auth.py:129`, `billing.py:595`), so time spent completing setup already consumes that clock. `trial_experiment.py:246`, `record_trial_started`, records a separate analytics event at finalization; it does not reset `users.trial_ends_at`.
- The direct card-required `/onboard/plan` Checkout call (`web_server.py:5650`) does not pass an existing end date. `billing.py:496-504` therefore supplies `subscription_data.trial_period_days` for Stripe's subscription trial. This route's actual Stripe trial is not pinned to the earlier local account timestamp.
- The later `/billing/checkout` path (`web_server.py:9885-9890`) does pass the stored `trial_ends_at`. `billing.py:387-421` converts that timestamp; `billing.py:498-504` pins the remaining trial or omits a trial when the stored time has expired or is below its configured minimum. The code's minimum is 48 hours (high confidence from source; external Stripe behavior was not reverified). This path can behave differently from direct onboarding Checkout, including after abandonment or retry.
- Consequently, merely inserting a preview page does not implement “preview before the trial starts.” Define the activation event explicitly and reconcile the account clock, Checkout arguments, entitlement and reminder timing before enabling that promise. Do not silently reset existing active customers' trials or grant duplicate trials.

## Proposed implementation boundary

1. Route an eligible new signup with saved child name, school, grade and connected Gmail to a preview page before plan finalization. Use `login_required` plus explicit user/readiness checks; preserve current returning-user, partner, reconnect and experiment routing.
2. Create a dedicated preview job, not a send-capable `digest_jobs` trigger. Store account ID, input fingerprint, status, creation/expiry timestamps and immutable HTML/JSON artifacts in dedicated storage. Deduplicate active work atomically, including concurrent requests across workers.
3. Run the build through durable worker orchestration. Expose authenticated start/status/read endpoints with ownership checks. Refreshes and leaving the page must not lose progress or restart paid work.
4. Distinguish building, failed, complete with items and complete quiet. Render only a completed result. Quiet requires successful coverage checks, not an empty response after failure.
5. Keep a visible route to continue to the existing plan/trial flow while building. Preserve family inputs. Preview build must not mark onboarding complete, start the trial, register schedules, consume first-send claims or send mail.
6. Display source links with correct account context. Disable preview actions that require persisted row IDs or mutate customer state. Verify that embedded HTML cannot execute scripts or expose another account's data.
7. Keep optional preview-email delivery as an explicit separate feature. It needs send-once behavior and a secure account-bound return path to existing checkout; it is not implied by the no-send build.

## Acceptance tests before activation

- With mocked Gmail/model/mail/billing providers, preview start/build/render produces zero email sends, billing calls, digest-history writes, scheduled jobs, first-digest claims or customer ledger changes. Include relevant feature-flag combinations and error paths.
- Concurrent starts resolve to one job; refresh resumes it; worker interruption becomes recoverable; expired or failed jobs have bounded retry behavior.
- A different authenticated account cannot read job status or artifacts. Logged-out requests cannot reveal family content. Cache behavior cannot leak private artifacts.
- Missing Gmail, incomplete child records and failed/partial scans cannot produce a successful quiet preview. Source and child attribution remain inspectable in successful fixture results.
- Editing children or reconnecting a different mailbox invalidates stale preview inputs. Expired artifacts do not claim to represent current upcoming events.
- Existing Google callback, in-app email handoff, partner/reconnect paths, card-required/card-free cohorts, Checkout cancel/return, signup confirmation and scheduled first delivery preserve their behavior.
- Use a controlled clock to simulate a long preview build and a return several days later. For every new-signup arm and checkout retry path, verify preview waiting does not consume the advertised trial duration before the explicitly defined activation event, and displayed dates agree with entitlement and Stripe arguments. Verify active existing trials are not restarted and trial-expiry reminders follow the intended clock. This requires an explicit onboarding clock change before promising preview-before-trial, not only a UI change.
- Existing regression starting points: `tests/test_signup_v2.py`, `test_kids_first_signup.py`, `test_email_first_signup.py`, `test_first_digest_on_schedule.py`, `test_first_digest_needs_onboarding.py`, `test_signup_confirmation.py`, `test_oneshot_digest.py`.
- Before production enablement, compare approved inbox fixtures or explicitly authorized accounts with the production pipeline's source coverage, child attribution and first-letter rules. Measure completion time and provider cost, including failures and retries. Never use live family accounts merely because credentials exist.

## Evidence limits and release boundary

Code structure and cited function behavior were inspected with high confidence. Current live flags, authenticated signup behavior, full pipeline parity, preview cost, completion-time distribution and conversion improvement remain unverified.

`admin_oneshot_preview` at `web_server.py:24231` documents a background mode because a live preview can exceed the server's 600-second timeout. This is high-confidence documentation evidence, not a measured current latency. Do not promise completion in seconds.

A clickable design prototype can show loading, completed, quiet, error and checkout transitions with clearly labeled fictional fixtures. It is not a production personal-preview implementation. Activation requires the acceptance checks above, measured provider behavior and explicit user confirmation before deployment.
