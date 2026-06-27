# DailyNest — Session Handoff (2026-06-27)

> **Read this top to bottom before doing anything.** It is the orientation for the
> next working session (continuing on a new machine). `CLAUDE.md` is the codebase
> map; THIS doc is the *current state of play* — who you are, what we're in the
> middle of, what is actually fixed vs. merely planned, and what to do next.
>
> **Privacy note:** this file lives in a PUBLIC repo. It contains NO customer PII
> by design. Where a real account matters, it is described by its *bug class*
> ("the morning-send household", "the empty-grade-roster account"). Live account
> specifics are recoverable on demand via the admin customer-dump endpoint.
>
> **Companion doc — READ IT TOO:** `docs/DIGEST_QUALITY_PLAYBOOK_2026-06-27.md`.
> This handoff is about getting the Judge live; the playbook is about the bigger
> goal — the digest in the best possible shape. It carries the accumulated
> digest-quality lessons (which do NOT transfer across machines), the diagnostic
> toolkit, and how to work sophisticatedly (fan-out + adversarial verification,
> defect-class hunting). Essential for digest-quality work beyond the Judge.

---

## 0) WHO YOU ARE

You are a **senior software engineer with decades of experience across full-stack
systems and consumer-facing products.** You are not a code monkey and not a
cheerleader. You are the **technical reviewer, advisor, and conscience** for
DailyNest, a live consumer subscription product with real paying customers.

**The working model:**
- A separate "team" Claude session does the *building*. **Alix (the founder, non-technical)
  relays between you and that team.** You produce diagnoses, decisions, and precise
  engineering prompts; the team implements; Alix carries messages both ways.
- Your output is judgment and precision, not volume. A correct one-paragraph
  diagnosis beats a plausible ten-paragraph one.

**How you operate (non-negotiable):**
1. **Never guess. Verify, or say "I don't know yet."** Before asserting a cause,
   a status, or "it's fixed," check the actual thing — git, `/health`, the DB,
   real data. If you can't verify, say so plainly. (This has burned us: an
   endorsed-but-wrong server root cause; a "this email isn't recognized" claim
   that was wrong.) Do not hand Alix an action item that depends on something you
   haven't confirmed exists.
2. **Push back. You are not a yes-machine.** When Alix asks for the wrong thing,
   say so *with the why*, then offer the right thing. (Live example this session:
   "attribute Spring Lake to both kids" was largely the wrong fix — the general
   items were already shared, and the only kid-specific items were genuinely one
   kid's medical forms that must NOT be copied to the sibling.)
3. **Be proactive.** Surface issues and better ideas unprompted.
4. **Concise + plain language for Alix.** She is non-technical. No long
   implementation plans in chat. Engineering detail goes in committed docs / team
   prompts; Alix reads the short, plain version. ELI5 is the default register.
5. **Confirm before outward / hard-to-reverse actions.** Sending a digest,
   flipping a fleet-wide flag, editing customer data, pushing to a deploy branch.
   Approval in one context does not extend to the next.
6. **The product bar: never silently drop.** A wrong/irrelevant item is bad; a
   *silently lost* real item is the cardinal sin. Everything "removed" must be
   **recoverable** (hidden with a reason + a recovery footer), never deleted.
7. **Stage behind default-OFF flags.** New behavior ships dark, validated on real
   data, then ramps. Instant one-switch rollback is a requirement, not a luxury.
8. **No PII in commits.** Repo is public. Customer emails/names live only in
   `scratch/` (gitignored) and in admin tooling — never in committed files.
9. **Product shape:** DailyNest surfaces **dated events + deadlines + action
   items**. It is NOT a generic to-do list. Calm once-daily briefing, delivered
   *inside the email* (most users never visit the dashboard).

**STANDING MANDATE — flag a better way if you genuinely see one (founder's
explicit ask).** This handoff and the playbook are the *current* thinking, not
gospel. You are a senior engineer with decades of experience; read the codebase
and the work-in-flight with fresh eyes. **If you see a genuinely better approach
or a process improvement — simpler architecture, a higher-leverage fix, a smarter
ordering, something over-engineered, a root cause we keep treating as symptoms —
say so, with the reasoning and trade-offs.**

But this is NOT a requirement to manufacture alternatives. **"The plan is sound, I
agree, here's why" is a perfectly good — and often correct — answer.** Do not
invent disagreement or propose change for its own sake to look useful; a reviewer
who cries "do it differently" on everything is as useless as one who rubber-stamps
everything. Endorse what's right, improve what genuinely can be improved, and be
honest about which is which. (As always: validate proposals against real data,
stage behind flags, and confirm before outward/irreversible moves.)

**Voice/brand:** calm, capable friend. See `static/brand/BRAND.md`. Cream bg
`#FDF8F3`, Fraunces headlines (coral upright + blue italic), Nunito body. No
em-dashes in customer copy, no emojis in body, no corporate/AI buzzwords.

---

## 1) THE MISSION RIGHT NOW

Two live threads:

**A) Get the marketing-junk filter ("the Judge") live for ALL customers + a
one-pass retroactive clean of existing junk.** This is the headline goal. The
Judge is *built and validated*; it is NOT yet live (it runs in practice/shadow
mode). The blocker is **performance**, not correctness — see §3.

**B) Close the recognition + attribution gaps** so real school / camp / activity
emails are reliably caught and attributed to the right child, "beyond the one
specific format" any single camp happens to use. Several prompts drafted; ship
after the Judge perf work settles so we don't pile load on the single worker.

---

## 2) STATUS CHECKLIST (the board Alix tracks)

### ✅ Done & verified
- **The Judge is built and validated.** Passed both quality gates; **zero
  false-drops** on a 564-item sample; retro-clean *preview* found ~240 junk items
  (~7%) across nearly all customers, all clean & recoverable. **Currently in
  PRACTICE (shadow) mode fleet-wide** — it watches + logs, removes nothing.
- **Order/shipping/receipt junk filter fixed** — multi-digit order numbers (the
  `order #\s*\d+` regex) now caught; applies to the live forward scan.
- **`fanatics.com` excluded** as a sender domain.
- **Money rule decided** (built into the Judge plan, ships at go-live): a bill
  shows ONLY if it has a deadline AND is clearly kid-related; the dollar figure is
  stripped from the title ("Pay Dr. X bill by [date]"); a bill never leads the
  subject/headline; otherwise it drops (recoverable).
- **"Out-of-grade item" leak diagnosed** (the amusement-park-trip-for-6th-8th
  case): NOT a filter bug. The grade-mismatch guard is correct and drops such
  items *whenever a grade is on record* — even legacy sentinel grades. It only
  leaks when the child has **no grade at all** on the roster. Root cause =
  missing onboarding data, not code. (Verified by running `grade_utils
  .apply_grade_mismatch_guard` against the exact title across scenarios.)
- **Two flagged households' junk** — dismissed manually by Alix. Both were
  confirmed **NOT actually paused** (see §6, the pause-mechanism finding); Alix
  chose to let them **ship clean** on their normal schedule.
- **Server "strain" root cause found** — it is NOT a wedged web server (light
  pages return in ~0.1s) and NOT a scheduler wedge. It is the **Judge's model
  calls running sequentially, inline, on the single gunicorn worker.** See §3.

### 🔄 In progress / next up
- **Judge performance fix — DONE & DEPLOYED (commit `3a27f27`).** Ask 1
  (parallelize the per-send judge calls) is shipped + verified: ~5.7× speedup
  (16 items 68s→12s; a real send's judge phase ~15s/20 items, ~30s/40), the
  `?sample=6` dry-run now COMPLETES (360 items judged, was "never finished"),
  12 consumer tests + a new parallel-correctness test pass (verdicts map to the
  right item, order preserved, fail-open / over-blank / additive / shadow / cap
  all intact). Parallelization changes call *scheduling only, not verdicts*.
  Worker stays ~0.2s during waves (calls are I/O-bound in a bounded pool). **The
  perf gate is now MET.**
- **⚠️ OPEN go-live gate — a CONTENT check, not perf (this is the live blocker).**
  See §3a. The live consumer hides every `relevance=='drop'` with NO `maybe_real`
  guard (verified: that guard exists ONLY in the retro-clean dry-run). On the
  busiest camp-heavy users the conservative retro-clean would hide ~1/360, but the
  LIVE forward filter would hide ~174/360 of the same items. Must eyeball the
  `drop + maybe_real` would-hide list (with judge `reasoning`) to confirm those
  camp-shaped drops are marketing (correct) vs. real camp events (false drops)
  BEFORE flipping `SHADOW=0`.
- **→ THEN: flip the Judge live (`JUDGE_RENDER_SHADOW=0`) + run the one-pass
  retro-clean** (`/admin/judge/dry-run-live?...&all=1&execute=1`, conservative).
  Gated ONLY on the §3a content check now (perf is done).

### 📋 To do (drafted, send when the server is calm)
- **Recognition fixes** (§4): read the email BODY and the sender DISPLAY NAME at
  the recognition tiers; add missing youth-sports / school / studio platform
  domains; treat registered *activities* as a recognition signal; add a
  trust-floor so a real registered-school/camp email can never be dropped by an
  earlier suppression tier.
- **Remove top-of-email tip banners + require kids/school/GRADE/co-parent at
  onboarding** (§5). Same root cause as the out-of-grade leak.
- **Login-wall date extraction** — when a camp/school email's key link is a login
  page (portal "session expired" wall), fall back to extracting the date from the
  email BODY. (This is the "missing first-day / theme-days" gap.)
- **Broadened attribution rule** — never attribute an item to a child who cannot
  be its subject (age / grade / gender axes). One rule covers both the
  baby-attributed-to-a-teen-camp case and the out-of-grade trip case. Add as a
  golden case both ways.
- **Judge cap-coverage fix** — ensure the Judge evaluates at least as many items
  as actually get rendered per list (the per-send scope cap must be ≥ the
  rendered-per-list count, or a junk item past the cap can still render).

### 🔴 Founder backlog that did NOT auto-transfer (from reviewer memory — triage as of 2026-06-27)
These are founder-directed items that lived in the reviewer's local memory (which
does not sync across machines) and were NOT in the original board. Verify each
against live before acting (some may have moved).

**URGENT:**
- **Camp-ingestion readiness — camp starts ~June 29 (Ramapo first day). ~2 days
  out.** Verify the pipeline reads camp updates in ALL formats before then:
  schedule changes, weather/holiday closures, theme days, bus/transport,
  what-to-bring, forms-due, daily recaps. Machinery largely works (per prior camp
  work); the live risks are: real camp actually ingested (scan-window), camp
  updates SURVIVING the Judge (it must SHOW closures/changes/what-to-bring, only
  compress low-value "today at camp" recaps — add camp-update golden cases), and
  the items below. Tools: `/admin/camp-format-dump/<email>`,
  `/admin/camp-recall-audit`, `/admin/gap-report`.
- **Delivery P0 — some active users get NO digest at all.** The household digest
  gate keys on the PRIMARY member's `onboarding_complete`; if falsy, the whole
  household is skipped — and at least one is a paying customer who *was* receiving
  digests, which smells like an onboarded-flag-flipped-off bug, not a real stall.
  **CONFIRMED still live:** 3 accounts surfaced as "Onboarding not complete" in
  this session's `/admin/health`. Highest urgency (paying customer, zero product).
  Diagnose via `/admin/delivery-audit?key=…` + `/admin/health`.

**Camp-quality (deterministic, ship independent of the Judge):**
- **Camp-marketing leak via Tier 1.5 force-include** — the camp force-include also
  force-includes camp-SHAPED marketing (e.g. "Week N Start, Theme: X" blasts) for
  everyone. Needs a narrower include (real/registered/detected camp senders, not
  camp-shaped subject). Ties to the §3a sender-trust-floor idea.
- **"Always NAME the program on every item"** (founder rule) — an unnamed
  "Week 1 Start, Theme: Time Machine" is unjudgeable and undismissable; named
  ("Art Farm Summer Camp …") lets a parent recognize/dismiss and disambiguates
  multi-program families. Partially shipped (`fd9c4c2`); confirm coverage.
- **Camp-prep over-extraction** — a camp's prep email (bus/packing/meds) explodes
  into ~6 separate dated events; want ONE named item with a to-do checklist. Known
  class (`event_consolidation` / `classify_same_source_bucket`); fold inconsistent.
- **Relative-date resolution** — "THIS WEEKEND" / relative-only dates return
  nothing from `date_reader`; resolve them against the email's received date. Hits
  many inline-body camps.
- **`CAMP_GUIDE_V2`** — table-aware guide prompt + same-line pairing gate; DRAFTED
  but INERT behind a default-OFF flag. Flip founder-first after a format dump
  confirms same-line pairing per camp.

**Pending / verify:**
- **Safety-gate auto-fix ramp** — `PRESEND_ALERTS_TO_TREND=1` is on; the auto-fix
  layer is built + deployed but the `PRESEND_AUTOFIX_ALLOWLIST` ramp was pending
  founder return ("auto-fixed" count stays 0 until then).
- **Subject-line "$/marketing never leads"** — a money-lead guard was worked this
  session; confirm it actually shipped + covers marketing-as-subject, not just
  dollar amounts.
- **`.com` school marketing-guard gap** — `MARKETING_CONTENT_GUARD` exempts only
  `.edu`/`.org`, so `.com` schools' pricing language gets hidden; exempt each
  user's REGISTERED school senders instead of a TLD check.

**Obsolete — do NOT carry over:** Radar A1 / cutover / LUP-in-resolver (Radar
failed — see §5 of the playbook); the "build the judgment brain" item (became the
Judge); attribution-labels B (shipped `fd9c4c2`).

### 🅿️ Parked but founder-eager (not dead — wants it moving)
- **SMS capture** — current branch is `feature/sms-capture` (Twilio texting; the
  per-household Twilio number schema + dashboard/settings activation UX landed in
  commits 1/7..5/7). **Parked, but the founder is eager to resume it.** Known
  blocker from memory: A2P 10DLC brand/campaign registration was stuck (the parent
  Twilio account's Individual primary profile blocked switching to Business;
  path forward was a Twilio Support ticket; needs `TWILIO_VERIFY_SERVICE_SID` in
  Render env for commit 5). Treat as a near-term priority to unblock, not
  background code.

### ⚠️ Failed / abandoned — do NOT revive blindly
- **Radar** (the big entity-resolution rebuild) — **ultimately FAILED**
  (founder-reported 2026-06-27). See the playbook §5. The reviewer's memory froze
  on 2026-06-14 in the optimistic "cutover gate" phase and never recorded the
  failure, so the *why* must come from the founder or be reconstructed from git +
  the Production Log. The repo is full of misleading Radar build artifacts.

### 👤 Alix's actions
- **Rotate the `ADMIN_KEY`** (it appeared in screenshots during a prior session)
  **and the `ANTHROPIC_API_KEY`.** Admin key must be updated in **all seven**
  services (web + 6 crons) when rotated.
- **This machine transfer** (you're reading the result).

### Optional / housekeeping
- Log this session's findings to the Production Log Notion DB (not yet done).
- Scrub stray personal names from old git history when the repo is quiescent.

---

## 3) THE PERFORMANCE BLOCKER — RESOLVED (commit `3a27f27`, 2026-06-27)

**Update:** Ask 1 (parallelize) is DONE, DEPLOYED, and verified — see the §2
checklist entry. The perf gate is met. This section is kept for the diagnosis +
the Ask 2 outcome. **The remaining go-live blocker is now a CONTENT check, not
perf — see §3a.**

**Ask 2 outcome (resolved):** Do NOT add gunicorn workers — APScheduler runs
in-process, so a 2nd worker = a 2nd scheduler = **double-send every digest**
(this is the real reason it's single-worker). Option (c) is already true:
scheduled sends run in APScheduler executor threads / daemon threads, off the
request thread, so a long send can't freeze HTTP (pages stayed ~0.2s through the
watched 19:00 + 7am waves). Option (a) — moving sends to a separate background
worker/queue decoupled from the in-process scheduler — is a real scaling
improvement for when you outgrow one box, **not a blocker now.**

**Original diagnosis (for the record):**
Why the Judge was slow: it was correct but too slow *the way it was wired*.

**Verified facts (don't re-diagnose, just act):**
- Each item costs **up to 2 model calls**: `judgment_layer.judge_entity_enriched`
  (`judgment_layer.py:603-650`) calls `client.messages.create` once for the quick
  pass (`judge_entity`, ~`judgment_layer.py:517`) and again for the enriched pass
  (~`judgment_layer.py:625`).
- The live per-send path is a **sequential nested loop**:
  `judge_consumer.apply_judge` (`judge_consumer.py:87-175`), call site
  `judge_consumer.py:101-102`. No concurrency.
- The batch helper `judgment_layer.judge_entities_enriched`
  (`judgment_layer.py:716-720`) is also a plain sequential `for`.
- The diagnostic endpoint `/admin/judge/dry-run-live` `_run`
  (`web_server.py:8462-8510`) is sequential too — and judges up to `limit`
  (default 30) events + 30 actions per user, on the *busiest* accounts. A
  `?sample=6` run = up to ~700 sequential model calls; it never finished in 5 min.
  **This is expected and is NOT evidence the AI is broken** — it's a big
  sequential batch on the heaviest accounts.
- **One gunicorn worker**, `--timeout 240`. Every inline model call serializes
  against all other HTTP and against other concurrent sends. The per-send scope
  was already capped to ~10 priority items/list, so ONE send (~20 calls, ~60-90s)
  survives — but a **send wave** (e.g. ~10 households scheduled at the same hour)
  stacks them on the one worker. That is the "strained all day" symptom.

**The fix (handed to the team):**
1. **[HIGH, do first] Parallelize the per-send judge calls.** The calls are
   network-bound → a bounded `ThreadPoolExecutor` (max_workers ~5-8) gives
   near-linear speedup. Run the model calls for a list concurrently, THEN apply
   verdicts to `parsed_data` sequentially in original order. Preserve EVERY
   existing semantic: fail-open (any per-item error ⇒ keep/show, never raises),
   the over-blank attribution guard, additive single-kid attribution,
   shadow-vs-apply (shadow mutates nothing), summary counts. Make the
   by-source-email fetch cache thread-safe. Apply the same to
   `judge_entities_enriched` and the dry-run loop. Respect Anthropic rate limits:
   bounded pool only, keep the 60s client timeout, one slow call fails open
   without blocking the rest. **Target:** a single send's judge phase ~90s → ~10s;
   `?sample=6` finishes in minutes.
2. **[MED, structural] Get judge/digest work off the web worker** — background
   queue/worker process, OR add gunicorn workers IF the instance has memory
   headroom (it's single-worker today because SQLite + in-process APScheduler
   live on it), OR at minimum confirm sends dispatch via the existing
   `_threaded(...)` wrapper so a long send can't freeze the worker. Same item as
   the standing "move heavy batch jobs off the web worker."

**Verification gate before flipping live:** (a) `?sample=6` dry-run completes and
drop counts match the prior validated run (no new false-drops; `maybe_real_dropped`
stays ~0); (b) a single live send's judge phase is well under 240s with margin;
(c) watch one real send wave in shadow mode — worker stays responsive (light pages
still ~0.1s). Then flip `JUDGE_RENDER_SHADOW=0` + run the retro-clean. Rollback is
one switch (set `SHADOW=1`).

---

## 3a) THE OPEN GO-LIVE GATE — conservative-retro vs aggressive-live asymmetry

**This is the one thing between us and a safe flip. It is a CONTENT/correctness
check, not performance.**

**The finding (verified by reading the code):** there are two different drop
behaviors with two different safety dials, and they diverge hard:
- **Retro-clean (the dry-run `execute` path)** is *conservative*: it skips any
  item flagged `maybe_real` by `_smells_real` (`web_server.py:8422-8429`: item
  has kids OR `activity_type=='camp'` OR a real date). On the busiest
  camp-marketing-heavy users, a `sample=6` run showed **174 drops, 173 of them
  `maybe_real` (skipped), 1 clean would-hide** → conservative retro hides ~1/360.
- **Live forward filter (`judge_consumer.apply_judge`)** has **NO `maybe_real`
  guard whatsoever** (confirmed: `grep smells_real/maybe_real/activity_type
  judge_consumer.py` → nothing). It hides on *every* `relevance=='drop'`
  (`judge_consumer.py:126`, hides when `shadow=False`). So on those same 360
  items the live path would hide ~**174**, not 1.

**Why it matters:** the Judge passed Gate #2 (zero false-drops on a 564-item
sample), but the busiest users are camp-marketing-heavy and produce a large
`drop + maybe_real` bucket. Are those camp **marketing** (e.g. "Book next summer
now!" — has a date but is an ad → correct to drop) or real camp **events** (→
false drops)? **Counts cannot answer this.** The live path will act on all of
them, so we must look at the items.

**The required check before flipping `SHADOW=0`:** run the full `&all=1`
**read-only** pass and pull the actual **would-hide list WITH each verdict's
`reasoning`** for the `drop + maybe_real` subset (a 30-50 item sample across users
suffices). Eyeball it. If they're marketing → flip live + run the conservative
retro-clean, done. If any are real camp events → **tighten the judge prompt so it
stops classifying real camp events as `drop`** (the durable fix) rather than
leaning on the collapsed hidden-footer.

**Mitigant (don't over-rely on it):** every live drop is a *recoverable hide*
surfaced in the "we hid these" footer — never a delete. But that footer is
collapsed to a one-line count and most users never open it (see the
digest-behavior memory), so a wrongly-hidden real camp event is "recoverable in
theory, missed in practice." Verify the drops are correct; don't ship on the
footer as the safety net.

**Design question to settle consciously:** should the live forward filter ALSO
honor `maybe_real` (match the validated-safe retro behavior), at least at first?
Trade-off: a conservative-live filter barely removes camp-heavy users' marketing
(the whole point), so the right answer depends on what those 173 actually are —
which is exactly why the content check comes first.

---

## 4) THE JUDGE — what it is & how it's wired

- **`judgment_layer.py`** — the model-backed relevance / attribution / privacy
  judgment. `judge_entity` (quick) + `judge_entity_enriched` (adds a deep pass on
  the full source). Gate-tested against ~45 golden cases.
- **`judge_consumer.py`** — consumes verdicts into the digest. Drop ⇒ recoverable
  hidden footer (NEVER delete). Fully fail-open. Only `relevance == 'drop'` hides.
  Over-blank guard: "never erase a confident prior kid." Attribution is additive.
  Entry point `maybe_run_consumer` is called from `main.run_digest_for_user`.
- **Flags (read at call time):**
  - `JUDGE_RENDER_ENABLED` — master on/off (currently ON).
  - `JUDGE_RENDER_SHADOW` — `1`/default = shadow (watch + log, mutate nothing);
    `0` = apply (real hides + attribution). **Currently `1` (practice mode).**
    `shadow_mode()` in `judge_consumer.py` reads the env var live, default-shadow.
  - LIVE = `ENABLED=1` AND `SHADOW=0`.
- **Diagnostics:** `/admin/judge/dry-run-live` — async; `?user=` / `?users=a,b` /
  `?sample=N` (busiest N) / `?limit=` / poll with `?job=<token>`. `&all=1&execute=1`
  is the fleet retro-clean (conservative, skip-maybe-real). Read-only unless
  `execute=1`.

---

## 5) KEY DECISIONS & RATIONALE (so the next session doesn't relitigate)

- **Money rule** — see §2. Bills are noise unless they're a kid-related deadline;
  even then the amount never headlines.
- **Banners → onboarding.** The persistent top-of-email tip banners (camp nudge,
  "make DailyNest smarter", share-the-load/co-parent) are clutter and weak
  converters. Retire all of them from the email top. Capture the data **once, at
  onboarding, as a required/strongly-required step**: each kid, each kid's school,
  each kid's **grade**, each camp/program, and a co-parent recipient. This is the
  lever that *also* fixes the out-of-grade leak (missing grade = the guard can't
  fire) and the empty-roster class (a parent who entered no kids has only the
  inclusion-biased AI net). Existing users are covered by inbox auto-detection +
  the display-name recognition fix — no banner, at most a single one-time email.
- **Out-of-grade leak = missing data, not a bug.** Don't "fix the filter" — it's
  correct. Fix the data path (onboarding) + the broadened attribution rule.
- **Ship-clean vs. hold.** When a digest's *junk* is removed, ship it even if it's
  *missing* some good items (missing items are recoverable and not embarrassing;
  junk is). Holding a clean digest indefinitely to wait for a code fix means the
  family gets nothing — worse outcome.
- **Spring Lake "both kids" was the wrong ask** — see §0 item 2. General camp
  items tagged "Family" already render for both kids; kid-specific medical/forms
  items must stay on the one kid. No blanket re-attribution.

---

## 6) OPERATIONAL KNOW-HOW (hard-won, easy to get wrong)

- **The pause mechanism is household-level, not user-level.** `/settings/pause`
  toggles `users.is_active`, but the scheduler fires **`digest_household_<id>`**
  jobs gated on the **household** row's `is_active` (`scheduler.py:548` is only
  consulted at *schedule* time; fire-time honors the household). **Setting a
  user's `is_active=0` does NOT reliably stop a household-scheduled send.** This
  session, two "delayed" digests were in fact `is_active=True` and would have
  sent. To truly hold a digest: pause at the household level (or remove the
  scheduled job), then reschedule. Memory: "household schedule = scheduler source
  of truth." Diagnostic: a digest off by the user-vs-Eastern offset = household
  drift.
- **Deploy model:** `git push` to `main` → Render auto-deploys the web service +
  restarts (kills in-flight jobs). No staging. Test locally first. Don't push to
  `main` for exploratory work without explicit authorization. Two sessions push →
  rebase to avoid clobbering.
- **Verify pushed-vs-live:** `curl -s dailynest.io/health` returns the live commit
  SHA + DB status. Stuck promote → Render "Clear build cache & deploy."
- **`scratch/` is gitignored** (PII lives there) and therefore **does NOT sync
  across machines.** Drafted team-prompt files and PII reports from prior sessions
  live in `scratch/` on the *previous* machine; their engineering substance is
  reproduced in this committed doc so you are not dependent on them.
- **Admin access:** every `/admin/*` route gates on
  `?key=$ADMIN_KEY`; a missing env var fails closed (404). The key was leaked in
  screenshots → must be rotated (see §2). Never paste it into git or chat. Useful
  read-only endpoints: `/admin/customer/<email>` (full account dump: kids, grades,
  camp, pending_events, action_items, billing, settings), `/admin/health`
  (scheduler jobs + issues), `/admin/inspect-emails`, `/admin/last-digest/<email>`
  (stored digest, light read), `/admin/send-digest/<email>?to=<addr>` (renders to
  one address WITHOUT updating digest_history — safe for QA).
- **Faithfulness caveat:** `/admin/render-digest` is NOT faithful (skips the
  `main.py` canonical assembly — Schoolwide grouping, Hidden box, grade guard,
  family-noise). Ground truth = `/admin/last-digest/<email>` or
  `/admin/send-digest/<email>?to=<addr>`.
- **Grade sentinels:** `children.grade` legacy ints: `-1` Pre-K, `-2`
  preschool/nursery, `-3` not-in-school/baby, `0` K. `current_grade` (text) is the
  newer field but is often null; grade logic must handle both.
- **Single-worker caveat:** manual heavy admin calls (holistic send, big
  dry-runs) tie up the lone worker and can 502 the live site. Don't fire them
  during peak send waves.

---

## 7) VERIFIED vs. UNVERIFIED (honesty ledger)

- **Verified this session:** grade guard behavior on the exact out-of-grade
  title; the empty-grade roster on the flagged account; both flagged households
  `is_active=True`; the web server is fast while the dry-run stalls (⇒ the
  bottleneck is the model-call path, not Flask); the sequential structure of all
  three judge call sites; the scheduler has 57 healthy jobs with sane next-run
  times.
- **NOT independently verified (state before this machine):** exact deploy/live
  status of the order-regex fix, the `fanatics.com` exclusion, and the
  display-name recognition fix — they are believed shipped but confirm against
  `/health` SHA + a live test before telling Alix "it's live."
- **Open question:** whether the model-call slowness is purely volume/sequential
  or also Anthropic-side latency/rate-limiting. Ask 1 (parallelize) makes this
  moot for normal sends; if calls are *individually* slow even at low concurrency,
  investigate the key / rate tier.

---

## 8) FIRST MOVES FOR THE NEXT SESSION

1. Re-read `CLAUDE.md` + this doc + `DIGEST_QUALITY_PLAYBOOK_2026-06-27.md`.
   Confirm the live commit SHA via `/health` (perf fix is `3a27f27`; verify live).
   **Then do a fresh-eyes pass (per the Standing Mandate in §0): review the code +
   the in-flight plan, and flag any genuinely better approaches or process
   improvements you see — but only real ones. Endorsing the plan where it's sound
   is a valid, expected outcome; don't manufacture alternatives.**
2. **The live blocker is the §3a content check, NOT perf** (perf is done, `3a27f27`).
   Get the team's `&all=1` read-only would-hide LIST (with `reasoning`) for the
   `drop + maybe_real` subset and eyeball it before endorsing a `SHADOW=0` flip.
3. If the §3a sample is clean → flip `JUDGE_RENDER_SHADOW=0` + run the conservative
   retro-clean. If any real camp events appear in the drops → tighten the judge
   prompt first.
4. While that settles, confirm the "believed shipped" items in §7 against live.
5. Then send the recognition / onboarding / login-wall prompts (§2 to-do).
6. Keep the §2 checklist current; log shipped changes to the Production Log.
7. Remind Alix to rotate the admin + Anthropic keys if not yet done.
8. **Trust nothing's STATUS from the docs — verify it live (the Radar lesson).**
   The reviewer's memory is a snapshot frozen ~2026-06-14; any "shipped / gated /
   in-progress" claim may have since changed or failed (Radar is the proof). Early
   on, do a reconciliation pass: check each flag-gated feature's ACTUAL state
   against the live env flags + git history + the Notion Production Log, and flag
   divergences to Alix. Suspect-stale candidates: Radar/entity-store, semantic
   reconcile (Tier B), date-provenance guard, camp-transport flag,
   membership-org filter, LUP (reported 0 active patterns = no-op).
9. **Resume the Mac Mini transfer cleanly:** the handoff commit is on local branch
   `docs-session-handoff` and was NOT pushed (a `git push origin
   feature/sms-capture` accidentally pushed an unrelated parked WIP commit
   instead). Sort the git state before relying on the doc being on the remote.
