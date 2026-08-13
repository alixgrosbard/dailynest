# THE PLAN — one document

**Superseded for "what do we do next."** As of 2026-08-13 the governing
queue is `docs/GO_FORWARD_2026-08.md`. This file stays as the historical
ledger of what shipped in late July / early August (flags, instruments,
founder decisions). If a session treats the "Next steps" lists below as
the live backlog, it is reading a frozen snapshot and will recreate the
digest-quality spiral the go-forward doc exists to stop.

**Single entry point (historical).** Founder GO 2026-07-29; rewritten 2026-07-30 after
Phase 1 shipped, because the first version was stale within a day (it still
said "agent running" for work that had shipped, and predated the deploy-model
change). Detail lives in the linked docs. Priority disagreements are resolved
by `docs/GO_FORWARD_2026-08.md`, not by this file.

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

## UPDATE 2026-08-06 — read this first, then the 08-03 section below

Folds in everything shipped across the overnight session (08-04 night through
08-06). All 8 items on the 08-03 "Order of work from here" list moved; most
are fully closed. Verified against live `/admin/flags` state, not memory.

### Shipped and live
- **B1 Phases 0-1 (the real weekly instrument's foundation).** Every digest
  send now emits a render manifest with a conservation check (did every row
  we recorded actually ship, byte for byte); a drop-side disposition ledger
  records every scanned email's fate, not just captures. `RENDER_MANIFEST_ENABLED`
  and `SCAN_DISPOSITIONS_ENABLED` are ON, scoped to the 3 consented accounts,
  actively collecting data right now. **Phase 2 (the grader that turns this
  into an actual number) is designed but not built** — filed P0 on the
  Roadmap for a fresh session. Until it lands, `WEEKLY_NUMBER_ENABLED` stays
  OFF; do not quote a weekly number.
- **Grade-mismatch fail-open widened** (`GRADE_GUARD_NAMELIST_FULL`, ON) —
  a kid with no grade on file is no longer invisible to the named-kid
  fail-open. Closes the class the founder's own kid (chess season) hit.
- **Comma-jammed kid names in the hero headline, fixed** (`HEADLINE_COMMA_FIX_ENABLED`,
  ON) — a July 22 fix that never actually merged to main; the regression
  check that should have caught the loss errored on a bad column name instead
  of failing, so it sat lost for 13 days while the defect kept firing
  (~7/week, hit the founder's own digest).
- **Judge keep-floor for payments + medical appointments**
  (`JUDGE_KEEPFLOOR_PAYMENT_MEDICAL`, ON) — corpus-verified against 315 real
  would-hide items: floors exactly the 5-6 wrong ones, zero false re-admits.
  Closes the only two real failure classes found in the school-cohort judge
  retest (see below).
- **The recurring WRONG_DATE camp bug, both root causes fixed.** (1) The
  nightly backfill script was resurrecting old, unattributable to-do content
  from `child_history` as fake dated EVENTS with no source to trace — now
  routes to a plain to-do instead when it can't attribute a source
  (`BACKFILL_TODO_NOT_EVENT`, built, **not yet flipped**). (2) A real,
  already-built implausible-date tripwire (`SESSION_START_WEEKEND_ABSTAIN` —
  catches a camp "first day" landing on a Saturday) existed in code and was
  wired into the live pipeline but was never registered in `_KNOWN_FLAGS`, so
  its live state was unverifiable — now registered, now ON. Both specific bad
  items the founder flagged (Allison Rothbart's, her own) are hidden;
  ~9 more candidates reviewed by hand, 2 more hidden, rest left alone
  (real school notices / real deadlines, not the bug).
- **Live API key removed** from `start_dailynest.sh` (was committed, flagged
  in a review ~18 days before it was fixed). **The key itself still needs
  rotation in the Anthropic console** — code fix alone doesn't invalidate it.
  Git history scrub is a separate, larger call (rewrites history back to the
  founding commit, would force every other active worktree to resync) —
  blocked on either founder action or broader tool permission; not done.
- **Flag sunset-date policy** — every new flag now states what makes it safe
  to delete, backfilled onto the 7 flags this session shipped. Convention
  documented in `CLAUDE.md`.
- **`/admin/set-grandfathered`** — a real support lever that didn't exist
  before tonight (previously grandfathering required a raw DB write). Used
  live for two engaged trial signups the founder chose to keep for free
  rather than chase billing on.

### Measured, not yet flipped
- **Judge retest on the school-listed cohort** (43 accounts with a school on
  file, vs 21 without): would-hide rate 15%, down from 60% fleet-wide in the
  07-30 dry-run. This is what unblocks step 8 below — apply-mode is still
  correctly gated (`JUDGE_RENDER_SHADOW` stays ON) pending the keep-floor's
  flip having a week to prove itself and a real decision on when to ramp.
- **Roster completion split in two, per founder direction**: accounts with a
  school on file (43, "good") vs without (21, "bad" — mostly pre-July
  friends signed up before rosters were required). The bad cohort gets a
  nudge next week; only the good cohort's quality counts toward the exit bar
  for now.

### Found, filed, not built (Roadmap, with reasoning attached)
- A judge relevance verdict on one twin (e.g. the action_item version of a
  bad source email) does not propagate to the sibling row from the same
  email (e.g. the pending_events twin) — found via a real customer
  complaint, one live case fixed by hand, class filed P1.
- A promoted-todo's ACTION twin can still show a wrong date even after its
  EVENT twin is corrected by the WRONG_DATE fix above — found by red-team
  during that fix's review, confirmed not to affect either reported case,
  filed P1 rather than rushed into the same change.
- Sonnet 5 vs 4.6 parser-quality comparison — full design exists (reuses the
  calibrated class-audit grader, catches a real self-grading trap where the
  grader would silently become Sonnet 5 too), two rounds of red-team review.
  Real cost ~$150-250/run, and no prior baseline data exists to set
  comparison thresholds from — the first run only establishes a baseline,
  not a verdict. **Held, founder call, more appetite needed before spending.**

### Killed / declined
- Faking the weekly number with `pill_census` or nightly-QA data forced into
  the existing recall math — considered, declined: same failure mode as the
  retired sim, a proxy wearing the real thing's clothes.
- A blind "generic instructions aren't events" classifier for the WRONG_DATE
  bug — rejected in favor of narrowing the actual broken exemption; matches
  the moratorium.

### Open founder items (nobody else can close these)
- Rotate the leaked Anthropic key (console action).
- Decide on the git history scrub, and how.
- Flip `BACKFILL_TODO_NOT_EVENT` when ready (dark, tested, safe to flip any
  time — just hasn't been asked for yet).
- Stop the Chief of Staff briefing cron if still wanted —
  no tool available to do this from a session; one click:
  https://dashboard.render.com/cron/crn-d7lvli9j2pic73e4fklg

### Next steps, in order

1. **Build the B1 grader (Phase 2-3).** The single biggest unlock left. The
   render-manifest data is already accumulating; nothing turns it into a
   number yet. This is the one thing standing between "no scoreboard" and a
   real weekly quality read. Multi-day build, needs its own
   architect/red-team/builder/principal pass, fresh session.
2. **Let the judge keep-floor prove itself for a week**, then flip apply-mode
   for the school-listed cohort specifically (not the fleet — the no-school
   cohort is still shadow-only until its rosters fill).
3. **Close the two filed-not-built gaps** (judge twin propagation, promoted-
   todo action-twin dates) — both small, both scoped, both already have a
   clear next step written down above.
4. **Founder clears her four open items** above — none of them need
   engineering time, they're blocked on her alone.
5. **Nudge the no-school cohort** (21 accounts) per the plan already agreed —
   then re-run the judge retest against them once rosters fill, same method
   as the school cohort.
6. **Revisit the Sonnet 5 comparison** once there's appetite for the real
   cost — the design is ready, nothing to rebuild, just execute.
7. **Pay down moratorium debt.** Still owed from Phase 1 (see "Moratorium
   debt" section below) — untouched this session, still true.

## UPDATE 2026-08-03 night — read this before the 07-30 section below

Written after the founder said "I worry we keep going off the plan." She was
right, and the specific way we went off it is worth stating first.

**We spent a session steering off the RETIRED number.** Sessions on 08-02 and
08-03 quoted "recall 53% / precision 30%, n=19" from `sim_september` as the
quality score. The 07-30 section immediately below already retired that
instrument as uncalibrated, for the reason the measurement-parity rule names:
it grades raw `_parse_batch` output, a mirror of production rather than
production. Nothing in this update changes that. **Do not quote a
sim_september number as THE NUMBER.**

**And the new standing weekly instrument was built ON that retired thing.**
`weekly_number.py` + `cron_weekly_number.py` (committed `d7eea52`, 42 tests,
7 principal blockers fixed) calls `sim_september.run_september_sim`. Phase 2
item 1b says to RETIRE OR MIGRATE the sim to the shared production pipeline
FIRST. So the instrument is well-built and pointed at the wrong source. It is
committed and default-OFF (`WEEKLY_NUMBER_ENABLED`), which is the right state
to leave it in. **Do not flip it on as the fleet scoreboard until it reads
from the rendered-digest basis** (Convergence Plan amendment B1, census
scoring) or from the class audit. Its pooling, honesty rails, NOT-QUOTABLE
bar and per-account table are all reusable once the source is right.

**THE INSTRUMENT POSITION, restated so it stops drifting:** the calibrated
reads are the **pill census** (kid labels in DELIVERED bytes) and the
**September class audit**. The nightly spot-check grades real sent digests
and is the third. sim_september is a lab tool, not the scoreboard.

### Shipped tonight
- `bed33d1` — **the pre-send auto-fix was amputating COMPLETE titles.** It
  deleted the final word of any text its detector flagged, and one detector
  rule fires on a trailing word from a `_DANGLING` list containing "class".
  So `First art class` shipped as `First art…`. Structural, not a bad word
  choice: the `[A-Za-z']+` tokenizer hits any hyphenated title ending in a
  listed token (Weigh-In, Check-In, Drop-In), and review found
  `Zoo field trip permission slip - Maya's class` trimmed to `…Maya's…`,
  deleting the kid attribution. Live at 93 firings / 27 accounts / 30 days
  and the top nightly spot-check finding on consecutive nights. Fix NARROWS
  an existing mechanism (moratorium paydown, not debt): the new
  `has_hard_truncation_evidence()` is a strict SUBSET of `looks_truncated`
  and gates only what the FIXER may ACT on — detection is unchanged, so the
  safety gate still flags what it flagged before. Behind
  `AUTOFIX_TRUNCATION_HARD_ONLY`, default OFF, chained to
  `PRESEND_AUTOFIX_ENABLED`. **Needs the founder to set the flag AND a manual
  deploy.** First night: check `/admin/digest-gate/held` for a
  `hero_truncated` hold, and expect more `row_truncated` ALERTs plus lower
  `auto_fixed` counts — that is the class becoming visible, not a regression.

### The structural finding — why the founder keeps re-finding old bugs
**Our fixes only apply forward. Whatever a broken rule already hid stays
hidden forever.** Verified: **1,189 future-dated events sit hidden fleet-wide
across 50 families, oldest 2026-06-01**, never un-hidden and never dismissed.
Two proofs it is the rules' leftovers and not live breakage:
- The grade guard's named-kid fail-open (`GRADE_GUARD_NAMED_FAILOPEN`) is ON
  and working — only 1 bad hide in July and 1 in August — but **30 of its
  June-era wrong hides remain**, including a customer's entire scholastic
  chess season (kid has no grade on file; the guard fell back to a SIBLING's
  grade).
- **41 items sit hidden as `family_noise` while carrying a REGISTERED kid's
  name.** That guard only admits items we FAILED to attribute; attribution
  improved after the hide and nothing reopens the row.
The only healing path today is `DEDUP_RESURRECT_MACHINE_HIDES`, which fires
when the same content ARRIVES AGAIN — not when a rule changes. The de-facto
mechanism has been manual admin sweeps: 1,165 of 1,186 un-hides in 30 days
were two bulk operations on 2026-08-03. **Making shipped fixes retroactive is
now a P0 Roadmap row.** This is the most likely single explanation for the
four-month "you patch it and I find it again" pattern.

### Killed, recorded so it is not re-proposed
**`FAMILY_NOISE_INFERRED_ELIGIBLE` — DO NOT BUILD.** The proposal was to drop
the `family_filters.py:1413` exemption that lets any kid-attributed row skip
the marketing/adult denylist. Settled by hand-reading all 108 rows it would
newly hide: **1 genuine junk item vs 23 real kid obligations across 11
accounts.** Fails the north star 23-to-1. Scope hazard if revisited: that
gate is the entrance to the WHOLE guard, so flipping it also feeds 612 live
inferred rows to the LLM residue pass — roughly 6x the stated blast radius.

### Founder's marketing line — binding, and it moved a number
She rejected one of our own examples ("Register for Simply Sports Fall 2026,
save $50 before the Aug 20 deadline") as marketing. **Her rule: an open
invitation to join something the child is NOT yet in — especially with a
discount or urgency hook — is marketing and hiding it is CORRECT. A real
obligation has evidence THIS child is already involved.**
Re-measured against that line: the Register/Sign up/Enroll/Reserve verb
prefix is ANTI-correlated — of 37 sampled rows starting with those verbs,
exactly ONE was a real defect. The real residue is ~94 items / 30 days and is
one shape: **logistics for a program already under way** ("Bring your own
bedding and towels for Family Camp", "Dress camper head-to-toe in their
Olympics team color", "Submit signed Trip Consent Form"). 22 of 33 come from
the LLM residue pass; the deterministic denylist is VINDICATED under her line
(1 real vs 41 correctly hidden). Suspected cause is one clause,
`family_filters.py:1177`, whose own examples ARE session logistics.
**Recommendation: change nothing yet.** A/B replay scheduled for the 3:30 AM
ET quiet window (`/admin/family-noise-replay`, read-only).

### The instruments are lying — fix before trusting the nightly report
Of the 86 regression checks and the safety gate: 2 Notion checks error on
columns that do not exist; 1 scores legitimate recurring events (a weekly
tutor, a 3-day practice cancellation) as failures; 1 can only ever be red (it
counts legacy rows by construction); and **4 safety-gate checks cannot fire
at all** — three selectors pinned to markup the renderer moved off
(`font-size:17px` vs the live 18px, plus `_DATE_LABEL_RE` and
`_SCHEDULE_CHANGE_RE`), and `check_size` whose thresholds sit ABOVE the
renderer's own trim budget.

**Gmail clipping, settled by measurement rather than by the three constants
that disagree.** Bracketed real digests against Gmail's own size index and
matched them to raw HTML bytes: the encoded/raw ratio is **1.34–1.43**
(consistent with base64, NOT quoted-printable), so the true raw-HTML clip
line is **≈74,200 bytes**. At that line, **57 of 283 digests in 7 days were
clipped, across 26 families** — the founder's own 08-03 digest among them.
Three files carry three different numbers (78,000 / 95,000 / 102,000) for one
physical threshold. Fix is ONE constant imported by renderer, gate and check.
The clip check's window is also same-day UTC against a 12:00 UTC cron, so 46%
of sends are never examined — verified to be the ONLY check with that window,
not a family-wide pattern.

### Order of work from here
1. Migrate the weekly instrument off `sim_september` onto the rendered-digest
   basis (B1), or repoint it at the class audit. Until then there is no
   scoreboard and nothing should be quoted.
2. Founder flips `AUTOFIX_TRUNCATION_HARD_ONLY` + manual deploy.
3. Retroactivity sweep (P0) — make shipped fixes heal what they already broke.
4. Founder's roster/grade email blast lands; re-measure roster coverage.
5. One clip constant + corrected clip check.
6. `family_noise` residue — act only if the 3:30 AM replay justifies it.
7. Repair the four dead safety-gate checks; pin selectors against a stored
   real digest so the next markup drift fails loudly.
8. Judge apply-mode: re-run the fleet dry-run after step 4. Still 60% fleet
   drop today, so `JUDGE_RENDER_SHADOW` stays ON.

### Open founder decisions added tonight
- Set `AUTOFIX_TRUNCATION_HARD_ONLY=1` (fix above is inert until then).
- Chess: she ruled "do not hide chess emails if they're legitimate." 92 of
  that customer's chess items already show; 29 are hidden (13 family_noise,
  15 grade_mismatch, 1 judge). The grade_mismatch 15 are covered by the
  retroactivity sweep.
- `docs/QUALITY_PLAN_2026-08-04.md` was written as a separate plan and has
  been DELETED into this section. One plan, not two.

---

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
