# THE PLAN — one document

**Single entry point.** Founder GO 2026-07-29; rewritten 2026-07-30 after
Phase 1 shipped, because the first version was stale within a day (it still
said "agent running" for work that had shipped, and predated the deploy-model
change). Detail lives in the linked docs; if they disagree, THIS doc wins and
gets fixed.

## The goal

The best parenting tool on the market. Four pillars: (1) it never lies,
(2) it misses almost nothing (95% recall, honestly measured, sustained),
(3) it knows your family (right kid, remembered teachers, five emails = one
story — the moat Gmail can't copy), (4) it meets parents where they live
(email/text/forward, zero new habits). Arc:
docs/ROADMAP_BEST_PRODUCT_2026-07-29.md.

## The anti-patch law (always in force)

Four months of patch-on-patch made the mess; a ground-up rebuild (Radar)
failed on real inboxes. So: no new scanner tiers/filters/guards without a
deletion (moratorium); every fix names its CLASS; nothing counts as done
without a real artifact (rendered digest, measured number, fired alert); new
engines earn their way in by WRAPPING the live one with weeks of proof
(docs/ENGINE_DECISION_LIVE_IS_THE_ENGINE_2026-06-21.md); the number leads
every report and "fixed, don't worry" is banned. docs/CONVERGENCE_PLAN.md
governs; exit = 95% / WRONG_DATE=0 x4 weeks + usefulness bar.

## WHERE WE ACTUALLY ARE (2026-07-30, updated end of day)

**The 30% number is RETIRED as uncalibrated.** It came from sim_september
grading raw `_parse_batch` output — a mirror of production, not production
(measurement-parity rule, memory file). The class audit is now the calibrated
instrument: production pipeline, real DB reads, temperature pinned, runs=N
median, dup census, error self-reporting. A new fleet recall number does not
exist yet and nothing is quoted until it does.

**Proven on real data today (before/after on the founder's own phase-in
email, production, deployed):** 3 of 8 schedule days extracted -> 8 of 8,
zero other-group leakage, zero time misses. Delivered-bytes pill census
(4 baseline users, same-day): blank-pill rate 13.5% -> 2.5%, Family flat.

**Exit criteria: 0 of 6 met.** (1) 95%/WRONG_DATE=0 x4 — no, 30% and the
clock has not started. (2) Tray rate — not measured. (3) 30 days without a
silent-drop incident — no, two new ones were FOUND today. (4) Rule count
halved and frozen — went the WRONG WAY, see Moratorium debt below.
(5) Grounded dates on 100% of shipped items — no, `date_span` does not exist
and `resolve_and_admit` still has zero callers. (6) Usefulness rating — not
started.

**Why most of Phase 1 is invisible to that number:** the September simulator
grades parser output and never renders a digest, so wrong kid labels,
duplicate lines, merged closures and dropped rows cannot appear in it
(evening-handoff blind spot 1). That is why the PILL CENSUS exists (below).

## PHASE 1 — SHIPPED (2026-07-29/30)

All live in production unless marked. 13 flags ON, verified from
/admin/flags, not assumed.

| Fix | Flag | State |
|---|---|---|
| Newest-first initial scan (ad signups saw month-old mail) | none | live |
| Capture-log honesty: metadata/body-fetch failures + list truncation recorded | CAPTURE_LOG_ENABLED | live |
| No-digest watchdog, +30min alert on the existing sweep | MISSED_DIGEST_ALERT_ENABLED | live |
| Grader reads byte-identical text to the parser (+truncated flag) | none | live |
| Six "or Family" parser-prompt contradictions deleted | none | live |
| Teacher/school signals resolve to a kid instead of being discarded | PROFILE_SIGNAL_KID_RESOLUTION_ENABLED | live |
| No-school days route to schedule changes, one per date | CLOSURE_SCHEDULE_CHANGE_ROUTING | live |
| Consecutive no-school days stay separate rows | CLOSURE_DAY_MERGE_ABSTAIN | live |
| First session of any program marked (was camp-only) | FIRST_SESSION_MARKING | live |
| Season start dates extracted | SEASON_START_EXTRACTION | live |
| Kids' tennis/golf no longer read as the parent's own | YOUTH_SPORT_CLASSIFIER_FIX | live |
| Program/venue/grade names the enrolled kid (named 1→13 of 17 rows) | ENROLLMENT_PILL_ENABLED | live |
| Folded line that only restates the title stops rendering (M2, Stevie) | ROW_TITLE_ECHO_SUPPRESS | live |
| Two notices on different days no longer merge (was DELETING one) | DISTINCT_DAY_MERGE_ABSTAIN | live |
| Event + its restatement action one day apart collapse | CROSS_BIN_RESTATEMENT_DRIFT | live |
| Parser writes complete titles | TITLE_COMPLETENESS_PROMPT | live |
| Hero label shows when it cut text | HERO_LABEL_CUT_ELLIPSIS | live |
| Kid-name stopwords derived per family (was hardcoded jack/lucie fleet-wide) | KID_NAME_STOPWORDS_DERIVED | **deployed, flag OFF — needs setting** |
| Scan-crash on nested-table newsletters (aborted whole scans) | none | live |
| /admin/account/pause — honor an account-holder opt-out | none | live |
| Recipient unsubscribe + holder-notified-on-self-removal | RECIPIENT_UNSUBSCRIBE_ENABLED | built, OFF (copy approved) |
| Account-holder unsubscribe → Dashboard ladder | HOLDER_UNSUBSCRIBE_FIX | built, OFF — **BLOCKED, see Known defects** |
| Trial-expiry entitlement gate | ENTITLEMENT_ENFORCEMENT_ENABLED | built, OFF — founder decided LEAVE the 13 accounts |
| /admin/title-date-correct + 3 hardening abstentions | none (admin) | live; **28 real date errors repaired in customer data** |
| Flag registry: 10 unregistered flags added; 2 kill switches were reported INVERTED | none | live, guard test added |

Data repaired: 28 stored dates whose own title contradicted them (47 found,
10 refused as would-be-wrong, 10 held back as stale). Reversible via
`editor_actions`.

## THE INSTRUMENTS (what we can actually see)

1. **September simulator** — replays real Sept-2025 mail, independent Opus
   grader. Sees extraction only. Last honest run 07-27: 30% recall.
   Runs inside the prod worker, so supervised off-hours only.
2. **Pill census (new, 07-29)** — counts kid-label correctness in DELIVERED
   digest bytes. The ONLY instrument that can see attribution/render work.
   Baseline: `docs/qa/PILL_BASELINE_2026-07-29_prefix.json` — 161 rows, 121
   named, 19 Family (11.8%), 21 blank (13.0%). Script: `scripts/pill_census.py`.
3. **Nightly spot-check + repair queue** — grades real sent digests, now with
   a plain-English headline and an overdue-repairs subject escalation.
4. **September class audit** (`/admin/september-class-audit`) — scores the
   founder's five school-prep classes against a real corpus. First run
   07-29: **every class 0%**. Must be re-run now the fixes are live.
5. **/admin/flags** — the only sanctioned read of prod flag state, now with
   every flag registered and an inverted-registration guard test.

## DEPLOY MODEL (changed 2026-07-30)

**Auto-deploy is OFF.** Founder turned it off because ad clicks were landing
on 502s during deploys. That is architectural, not a fluke: the persistent
disk holding SQLite can only attach to one instance, so Render must stop the
old instance before starting the new one. `render.yaml` says it plainly —
the health check "shortens the bad window, it does not eliminate it."
Protocol: sessions push to main freely (no deploy); the hub tells the founder
when a batch is ready and what is in it; she deploys manually, ideally
~8:30-9am ET (after morning sends, before ad spend ramps). Pausing the Meta
campaign for the ~2 minutes of a deploy is worth it for a big batch.
**True fix: the Postgres migration (off-disk) — that is what buys real
zero-downtime deploys, not just scale.**

## KNOWN DEFECTS — found, not yet fixed (do not rediscover these)

1. **FIXED + DEPLOYED 2026-07-30: holder unsubscribe** — `digests_stopped_at`
   column separates "stop digests" from "deactivate account"; resume works
   with no login. (Kept here so it is not rediscovered; see Production Log.)
2. **Two items differing ONLY by kid name still merge** when they share two
   other words (`_v2_dedup_events`, bar is `max(2, 50%)`). Fleet-wide, hits
   every family, and is the real cause behind the cross-kid merges. Threshold
   problem, not a constant.
3. **"Camp Closed" is not in the closure vocabulary**, so a two-day CAMP
   closure still merges even with CLOSURE_DAY_MERGE_ABSTAIN on.
4. **Four pill call sites bypass the attribution resolver entirely**
   (flagged block, recap block, notable announcements, schedule changes) —
   they call `_v2_kid_pill` raw and miss both blank-attribution and
   enrollment naming.
5. **/admin/render-digest renders the OLD layout.** Any verification through
   it is misleading (it concluded "no title cap exists"). Use delivered bytes.
6. **`.deploy_history.txt` is stale** — it reports months-old commits, so it
   cannot identify the running build. Probe a code-unique artifact instead.
7. **10 stale items** whose real date has already passed. Correcting the date
   would silently delete them; the right mechanism is the recoverable hide
   (`hidden_at` + `hidden_reason='stale_title_date'`) so they land in the
   "we hid these" footer. Needs founder greenlight + a render check.
8. **Preheader ellipsis contradiction** — `preheader_clean` says never end on
   an ellipsis; `_short_thing` cuts mid-phrase anyway. Founder to pick.

## MORATORIUM DEBT (stated honestly)

Phase 1 added roughly 17 new flags/guards and deleted none. Several are
defensible (restoring protections that later passes silently defeated), but
the plan's own counter would call this a breach. Paydown owed in Phase 2:
the three T10 deletions (`_extract_newsletter_dates` dead code, Tier 6/6.5
already retired, `count_invented_name_attributions` shadow telemetry), plus
retiring any Phase-1 flag that proves out — a flag that has been ON and clean
for two weeks should become the default and lose its switch.

## PHASE 2 — AUGUST (in progress; status marked 2026-07-30 EOD)

Shipped today under this phase (all reviewed, deployed, switches ON):
DEDUP_CROSS_DATE_GUARD (cross-day silent delete in same-email dedup — the
phase-in killer), PHASE_IN_GROUP_SCOPE + PHASE_IN_DAY_COLLAPSE,
TITLE_KID_OVERRIDE (single wrong-kid override path; two looser live
mechanisms DELETED — moratorium paid down by one), DEDUP_RESURRECT_MACHINE_HIDES
(the Aug-14 tombstone: judge hides resurrect on re-arrival, parent decisions
final), CLASS_AUDIT_EXONERATE_DROPPED. Dark, staged for next deploy:
JUDGE_VERDICT_CACHE + JUDGE_HAIKU_SHADOW (cost levers; judgment_layer is
2/3 of the AI bill). API monthly cap was hit mid-day and raised by founder.

New calibrated-audit findings queued: closure dates in newsletter calendar
blobs extracted 0-for-4 (top open extraction defect); runs=N aggregator
drops detail; batch-flake retry.

Ordered. Each item names how it will be judged.

1. **MEASURE FIRST (this week).**
   a. Post-fix pill census vs the 07-29 baseline. Test: Family rate falls
      WITHOUT the blank rate rising.
   b. ~~Re-run the September simulator~~ RETIRE or migrate the sim to the
      shared production pipeline first — its number is uncalibrated by
      construction (same raw-extraction gap the audit had).
   c. Re-run the September class audit — it scored 0% on all five classes
      before the fixes; that is the school-prep scorecard.
2. **CAPTURE LOOP** (makes September survivable regardless of recall).
   Forward-in finished and piloted by the founder
   (docs/handoffs/FORWARD_IN_DNS_SETUP.md; machinery verified receiving,
   the public-address hop is the remaining step); SMS ramp; miss-report
   link in the digest. Test: a real forwarded email appears in the next
   digest untouched.
3. **RECALL CLIMB, STEERED BY EVIDENCE.** The capture log now records why
   each email was lost; fix the top classes it names, one measured change at
   a time. New-sender capture hardening (T11) belongs here — the flood is
   new senders, and replayed history structurally cannot contain them.
4. **THE LAB TRACK (shadow only, zero customer exposure).**
   a. Parser model-swap sim run (~half day) to size the current ceiling.
   b. Thread/sender-day grouping prototype — the parser ALREADY reads 10
      emails per call; the change is grouping them sensibly, not a rebuild.
   Scores are directional input to an October decision, never acceptance:
   a 2025 replay cannot contain 2026 new-sender behavior.
5. **PAY DOWN THE MORATORIUM DEBT** (above).
6. **FIX THE KNOWN DEFECTS** list, worst first (holder unsubscribe, the
   dedup threshold, the four bypassed pill sites).

## PHASE 3 — SEP 15+

Freeze lifts. The shadow winner wraps the live engine: founder household and
friendlies first, fleet only after four clean weeks on CURRENT real inboxes,
rollback tested, founder authority transfer. Then 95% is declared if the
four consecutive weekly runs hold, and the moat features follow (school-year
arc, per-kid timelines, year-in-review).

## FOUNDER DECISIONS

**Done:** parser-prompt greenlight; copy approvals; ADMIN_KEY provided; 13
flags set; 28 date corrections authorized and applied; the 13 trial-expired
accounts — LEAVE them (gate stays off); co-parent removal notice approved;
kids' names must not be ignored across families; ads continue unchanged;
auto-deploy off, manual batches.

**Open:** (1) set `KID_NAME_STOPWORDS_DERIVED=1`; (2) forward-in setup steps;
(3) the 10 stale items — recoverable hide or leave; (4) preheader ellipsis
contract; (5) whether a two-day closure should eventually render as one
ranged row (product call, not a defect).

## HOW EXECUTION RUNS

Hub session dispatches builder agents per brief in isolated worktrees,
integrates, tests (full suite, both flag states), pushes via
`scripts/safe_push.sh` outside blackouts, tells the founder when a batch is
ready to deploy, verifies from production afterwards, and logs every ship to
the Notion Production Log AND Roadmap. Agents idle without delivering get
pinged; silence means read the transcript, never assume. Nothing is "done"
on green tests alone.
