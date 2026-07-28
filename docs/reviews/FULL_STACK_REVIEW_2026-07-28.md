# Full product + stack review — 2026-07-28

Ordered by the founder ("review the entire product and tech stack and ensure
we're on path to reach our goal"). Four independent read-only reviews
(architecture, measurement, operations red-team, product/funnel) plus the
Production Log history (100 rows, Jul 17-28) and repo state. Every claim
below carries a receipt or is marked UNVERIFIED. No prod access was used
(no ADMIN_KEY); prod flag states are unknown per R10.

## The one-line verdict

We are NOT on path to the Convergence Plan exit criteria this cycle, and the
plans themselves already concede the reason: the per-email extraction unit
caps recall far below 95% and its fix (thread-level understanding) is
deferred to October (EXECUTION_PLAN_SEPTEMBER.md:160-164). The honest
founder-inbox number is 30% window recall / 100% precision (2026-07-27 run,
Opus grader). Meanwhile Meta ads went LIVE Jul 27 ($120/day, 8 metros), so
paid strangers are arriving into today's quality. The reachable September
win is precision, honest dates, no silent failures, and a trial clock that
matches school start. Not recall 95%.

## State corrections to the 2026-07-28 evening handoff

1. The 4 date-range fix commits (5d1afbe..d1eace4) described as "local,
   unpushed" are ON origin/main (verified by ancestor check). Whether
   TEXT_DATE_AUTHORITY=0 is still set in Render is UNVERIFIED.
2. Ads are not "imminent"; Wave 1 is live since Jul 27 (Production Log
   aa023d2).
3. #270 (/admin/email-body 500) is FIXED locally: commit b5818a9 on
   overnight/judge-shipready. Root cause was html2text pad_tables
   IndexError on nested tables — which also silently aborted ENTIRE scan
   runs (only HttpError was caught above _extract_body). Awaiting push.

## Architecture (arch-review)

- Phase 3 GROUND is not enforced on the inbox channel. date_provenance is
  an allowlist-scoped strip guard (date_provenance.py:128-133, allowlist
  :30-36), not an admission gate. `date_span` does not exist anywhere.
  The C5 weekday-proximity hole is open (date_provenance.py:102-108,
  PROXIMITY_DAYS=10).
- date_resolver.py:6 claims resolve_and_admit is "the single admission
  entry point every channel calls" — it has ZERO callers. The comment lies;
  the resolver runs shadow-only (main.py:1971-1996, DATE_RESOLVER_SHADOW
  default OFF).
- Phase 2 SHRINK not started. PIPELINE_PRECEDENCE.md does not exist. The
  tower is ~64 `_enabled()` gates (vs the plan's ~40 diagnosis). The A4
  automated rule counter does not exist, so exit criterion 4 is
  unmeasurable. T10: 1 of 3 deletions done (Tier 6/6.5 retired, 58ebe43);
  _extract_newsletter_dates (claude_parser.py:5204) and
  count_invented_name_attributions (claude_parser.py:4852) remain.
- #266 confirmed: the wrong "or Family" instruction survives at
  claude_parser.py:6154, 6265, 6282, 6295, 6304, 6356 against the one
  correct statement at :6182-6196. Deleting these is the highest-ROI
  single change (hours, sim-visible, largest measured attribution class).
- Realistic ceiling of the current architecture: low-to-mid 80s recall on
  KNOWN senders; the August flood is NEW senders, which replayed history
  cannot measure (A3).

## Measurement (measure-review)

P0 scorecard: T1 DONE in code (grader pinned claude-opus-4-7, independent,
ids logged, same-model rejected loud — sim_september.py:598-620,
:1059-1075). C4a denominator honesty DONE (:1472-1477). M6 capture audit
CONFIRMED (:913-981, reported beside, never folded in). Everything else:

- T2 render-manifest scoring NOT STARTED — sim grades _parse_batch
  (sim_september.py:774), never invokes DigestSender; all post-extraction
  suppression invisible to the number.
- T3 text parity NOT STARTED — grader reads body[:6000] head-only (:490);
  parser gets 12000 head+tail (claude_parser.py:3624, :7070-7090), up to
  24-30k for camp. Inflates recall on long bodies; can grade
  parser-recovered late events as EXTRA_ITEM.
- T4/C1 PARTIAL and structurally short of its own acceptance: columns
  exist (database.py:1401-1414) but ship dark (SOURCE_LEDGER_ENABLED
  default OFF, smart_scanner.py:138-146), only CAPTURED emails get rows
  (smart_scanner.py:2544 comment), and /admin/gap-report re-derives drops
  instead of reading the ledger (web_server.py:23776-23792).
- T5 re-baseline not honestly producible until T2/T3/T4 land.
- T14 NOT STARTED — sim runs in a daemon thread inside the web worker
  (web_server.py:6192-6197); no eval cron exists. Root cause of #262
  (no heartbeat, deploy-killed runs read "running" forever).
- M7 still open: date_authority is a conflict tier (date_authority.py:
  17-19), not source provenance; no deterministic assigned-vs-source date
  compare exists. WRONG_DATE=0 stays unquotable.
- R11 violations live: /admin/camp-milestone-provenance says healthy while
  skipping rows (web_server.py:31234 vs :31208-31213); regression-checks
  fold errored SQL into "failing" with no skipped/errored bucket
  (:18655-18662).

## Operations red-team (ops-review) — top wave-1 risks

1. Red commits still deploy to the fleet: Render auto-deploy is decoupled
   from CI (.github/workflows/tests.yml header comment), and
   scripts/safe_push.sh only checks the blackout clock, runs no tests.
   F1 (flip Render to "After CI Checks Pass") remains the single
   highest-leverage 2-minute founder click.
2. Ad-signup first digest is built from STALE mail: initial scan
   (hours_back=720) fetches ~600 newest-first then keeps messages[-400:]
   — the OLDEST 400 (smart_scanner.py:2319-2346 via main.py:4444). The
   signup preview keeps the newest, so preview and first digest disagree
   and the digest is the stale one. One-arg fix: prefer_newest=True.
3. Daily scan MAX_FETCH=400 (smart_scanner.py:2305, :2348) silently and
   PERMANENTLY drops the day's oldest mail on peak days; only a stdout
   print records it. The cap's safety rests on an unverified "~240/day
   heaviest inbox" comment; September multiplies volume.
4. Nobody is alerted when a customer's digests stop. digest_jobs records
   every attempt; nothing watches it. Five accounts are already silent
   (handoff item 16). Cheap fix: daily cron on "last successful digest
   older than N days", LUP-aggregator pattern.
5. 7 AM thundering herd: BackgroundScheduler default 10-thread pool
   (scheduler.py:43), synchronous digest jobs doing up to 400 sequential
   Gmail gets each, plus UNBOUNDED onboarding-scan threads
   (web_server.py:3053), all in the single worker.
6. T20 two-tier freeze was never written into DEPLOY_PROTOCOL.md — no
   Aug 8 CA freeze, no Aug 25-Sep 15 fleet freeze text exists.
Credit: the launch-night wedge class IS mitigated (threaded interval jobs,
timeouts, external watchdog, fail-open classify).

## Product/funnel (product-review)

- Binding constraint: the 14-day Stripe trial is decoupled from school
  start. wave_start_date is a DEAD column (database.py:918, referenced
  nowhere). A CA parent clicking an ad Aug 10 burns most of her trial on
  empty digests, then hits keep-or-cancel as volume finally arrives.
  F3 (delayed-start/waitlist cohort) is now urgent, not hypothetical.
- Completeness claims still live while recall is 30%: "Nothing falling
  through." / "All accounted for." / "We've got you covered."
  (digest_sender.py:324-334), landing.html:1185 "Nothing missed.", :1217,
  for_parents.html:10,14, faq.html:31,82. The T6 grep gate does NOT exist
  (tests/test_banned_copy_guard.py covers only "sorted by kid" +
  em-dashes).
- Coverage receipt renders ONLY on quiet days (digest_sender.py:5648,
  :5655) and lacks the sender count; on item days the digest shows no
  proof-of-work at all.
- Miss-report path exists (/report-mistake, web_server.py:5632 →
  digest_quality_events kind='user_reported') but is linked only from
  dashboard nav; the digest itself has no "I expected something that
  isn't here" footer.
- §4 violations live in code: Drip 8 "DailyNest gets smarter every time
  you tap it" (drip_emails.py:622) and "learns what to keep out"
  (:628); no guard test covers this class. Whether Drip 8 currently
  sends depends on CRM_EMAILS_PAUSED (UNVERIFIED).
- #265 confirmed: auth.py:380 reads only session cohort; nav CTA at
  mothers_day_v2.html:580 hits auth_login with no cohort — latent
  14-vs-30-day promise gap.
- Strengths: scan-preview first-run is honest and real (web_server.py:
  2970, scan_preview.html), zero-item day copy is calm and honest, no
  fabricated content anywhere found.

## The synthesized 7-day order of work

Founder clicks/decisions first (they outrank everything):
1. F1: Render dashboard → dailynest web service → Settings → Auto-Deploy
   → "After CI Checks Pass". 2 minutes. Stops red commits reaching
   customers.
2. F3 decision, now urgent: keep $120/day running into today's quality,
   throttle it, or route ad signups to a delayed-start founding-member
   wave. The delayed-start build (T15) starts only after this call.
3. Confirm whether TEXT_DATE_AUTHORITY=0 is still set in Render, and
   whether the founder wants it removed now that the range/age fix is on
   main.
4. Greenlights queued: #266 prompt-contradiction deletion (parser prompt
   change), digest copy changes (closers, coverage receipt on all days,
   miss-report footer), drip "gets smarter" copy removal, first-scan
   prefer_newest fix.

Engineering, in order, each independently shippable:
1. #266 deletion (hours; sim-visible; largest attribution class).
2. T3 grader text parity (day; makes recall honest) then T2 minimal
   manifest (1-2 days; makes the number mean what she reads).
3. First-digest prefer_newest one-arg fix + count MAX_FETCH truncation
   into a ledger/alert instead of stdout (small).
4. Digest-stopped watchdog cron on digest_jobs (small; closes item 16).
5. T6 closer swap + grep gate, T8 receipt on all days, T9 digest footer
   (small, after copy greenlight).
6. Wire resolve_and_admit as the inbox admission point behind a flag,
   friendly-soak (2-3 days; the only path to a defensible WRONG_DATE=0).
7. A4 rule counter + finish the two T10 deletions (1 day; ends the
   unmeasurable-moratorium state).
8. Write the T20 freeze tiers into DEPLOY_PROTOCOL.md (an hour; Aug 8 is
   11 days out).
9. T14 eval cron (kills #262's class; unblocks safe weekly numbers).

## Standing conflicts for the founder to resolve

- EXECUTION_PLAN_SEPTEMBER.md:11 says "~50 families, mostly unpaid";
  the evening handoff §1 says "~50 paying customers". These change what a
  retained customer is worth and how hot the ads should run. Unresolved.
- Exit criterion 1 (95% recall, 4 consecutive weeks) vs the architecture
  that the plan itself defers to October: either the September bar is
  restated (precision + WRONG_DATE + no silent failures + usefulness), or
  the thread-level rebuild moves up. The current plan quietly implies the
  first; it should be said out loud and agreed.

Until all six exit criteria are met, the standing assumption remains: the
cycle is NOT broken, whatever was fixed this week.
