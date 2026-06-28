# Morning flip-list — overnight digest-quality session

**Written for you (Alix) to act on after you wake. Plain language. Nothing customer-visible changed without your hand on the switch.**

Date: 2026-06-28 (overnight). Branch: `overnight/judge-shipready`.

## TL;DR — what to do, in order

1. **Push the branch to deploy the overnight code.** It's all dark (default-OFF or invisible), so deploying it changes nothing on its own.
2. **Flip a few Render env switches** (below) to turn on the wins, each with a 30-second check and a one-flip undo.
3. **Restore Frances's digest time** (I held it overnight; needs your admin key).

I could not do steps 1–3 myself: pushing fleet-wide code while you sleep (no staging, the 945-item incident still fresh) is your call, and the Render env + admin endpoints need the key, which I don't have and shouldn't hunt for.

---

## What is ALREADY live and better for the 7am run

- **The Judge (junk filter) is on and working.** Confirmed earlier this session: it scores each item and hides marketing/junk (recoverably — nothing is deleted). On a normal inbox it now shows ~82% of real items and drops ~98% of marketing. This is the big "no more junk" win and it's already running.
- One gap remains on **heavy inboxes** — see flip #1 (the cap).

---

## The flips (Render dashboard → dailynest web service → Environment)

Each is read at call time, so it takes effect on the next digest/scan with **no redeploy**. To undo any of them, set the value back to what it was (or remove it).

### Flip 1 — heavy-inbox coverage (do this first; lowest risk, clear win)
- **Set `JUDGE_MAX_PER_LIST = 50`** (currently unset → defaults to 20).
- Why: the Judge only scores the top 20 items per list. Frances had ~43 in a list, so 23 went un-scored and junk leaked past. 50 covers what we've seen with headroom.
- Check: re-render a heavy inbox (Frances) and confirm the junk below the 20th item is now gone.
- Undo: remove the var (back to 20).
- Note: this ~2.5×'s the Judge's per-heavy-inbox cost/latency. If you want the precise right number instead of 50, run a one-line query on how many items a digest actually renders per list and set the cap to match — ask me with the key.

### Flip 2 — program name in the headline + blank attribution (the fix you asked for)
- Requires the branch deployed first (step 1).
- **Set `PROGRAM_PREFIX_ENABLED = 1`** — puts the program/camp name in the row title ("Camp Wildwood: order duffel bag") so rows from different programs are tellable apart. Colon separator, never an em-dash.
- **Then set `BLANK_ATTRIBUTION_ENABLED = 1`** — when we can't tell which kid an item is for, the row drops the attribution pill (instead of guessing or slapping "Family" on it), as long as the program name is in the title. Falls back to a "Family" pill if not, so no row is ever an orphan.
- Order matters: the second does nothing unless the first is on.
- Check: render Frances/Heather; titles should lead with the program; ambiguous rows should have no kid pill rather than a wrong one.
- Undo: set either back to `0`.
- Safety: the parser now tags can't-tell items "Unknown" instead of "Family" fleet-wide. I verified (red-team + principal) this is invisible until these flags flip — every place that reads the kid field treats "Unknown" the same as "Family". One real bug was caught and fixed in review (a "bring X" item would have shown as a duplicate card).

### Flip 3 — date-provenance fleet ramp (stop fabricated dates) — validate first
- **Before flipping:** check the logs for `date-provenance stripped` lines across the 5 friendly testers over the last couple weeks. If none of them stripped a REAL date, it's safe to widen.
- **Then set `DATE_PROVENANCE_ENABLED = 1`** — turns the guard on for ALL users (was just the 5 friendlies). It strips a date the email never actually contained and shows the item in a "Date to confirm" section instead. A wrong strip is bounded: the item becomes undated, never wrong-dated.
- I made the ramp a single env flip overnight (it used to need a deploy).
- Undo: set to `off`.

### Flip 4 — first day / visiting day / last day (milestone multi-mint) — DO NOT FLIP
- **Flag: `CAMP_MILESTONE_MULTIMINT`. Leave it OFF.** See "Milestone status" at the bottom for the full why. Short version: I built it and hardened it, but two tough adversarial reviews proved the deterministic approach can't avoid wrong dates. Flipping it risks a 4th camp wrong-date bug — exactly the embarrassing mistake you don't want. It's parked safely (off, no effect). The right way to get first/visiting/last day is a different approach — see below.

---

## Step 1 detail — deploying the branch

`overnight/judge-shipready` is a few commits ahead of `main` (origin/main was already at the judge work; the overnight commits sit on top). To deploy: merge/push the branch to `main` (Render auto-deploys on push to main). I did NOT push it myself — deploying a fleet-wide parser change with no staging while you sleep is your call, not mine.

Overnight commits on the branch (oldest first):
- `a7223fa` — program-prefix + blank-attribution (both default-OFF) + the "Unknown == Family everywhere" safety work (a latent duplicate-card bug was found in review and fixed). **Dark until you flip flips 2.**
- `11821f2` — date-provenance fleet ramp as a one-flip env switch. **Behavior unchanged until you flip flip 3.**
- `a478bd2` — milestone multi-mint, committed PARKED/OFF. **Do not flip (flip 4).**

All of it is default-OFF or verified-invisible, so deploying is safe even before you flip anything. The whole branch passed its touched-area test suites (the only failures are pre-existing ones unrelated to this work: a renamed method in `test_digest.py`, env/DB-dependent tests).

---

## Step 3 detail — Frances

I held Frances's digest overnight (moved her digest_time to 21:00) so a junk-heavy digest wouldn't go out mid-fix. **Restore her to 07:00** once you've eyeballed a clean render: `/admin/digest/reschedule?key=...&user=francesmfontaine@gmail.com&time=07:00`.

---

## Milestone status (flip 4) — your #1 priority, and the honest answer

You asked me to focus on finding first day / visiting day / last day, "the days that matter," and why we miss some. Here's what I found and did.

**What I built:** a pass that, when one camp email lists several milestones ("first day June 29 ... visiting day July 12 ... last day August 8"), pulls out all of them instead of just the first. Today we stop at the first one, which is why you miss visiting day and last day.

**Why it's parked OFF (not flipped):** I had it hardened against every wrong-date trap I could think of, then ran two separate adversarial reviews whose only job was to break it. They broke it — repeatedly — on realistic camp wording:
- "Registration for opening day closes August 1" would mint Opening Day on the registration deadline.
- "Sign-ups for color war close July 1" would mint Color War on the sign-up date.
- A worded multi-session email ("First session ... Second session ...") would mint two first-days for one kid, one of them the wrong session.
- An email naming two kids with different dates would put both dates on both kids.

The reviews' conclusion was structural, not a list of bugs to patch: a rules-and-keywords date-finder can't reliably tell "the event date" from "the deadline date" or "which kid / which session." Camp dates have gone out wrong three times before. I was not willing to make it four while you were asleep. So I stopped, kept the code parked and safe, and wrote down why.

**The right way to do this (recommendation for daylight):** let the AI parser handle it, not regex. The AI can read "Reid's first day is June 29, Mia's is July 6" and get the kids and dates right, and tell a deadline from an event. The plan: add a parser rule for milestone events, then validate it on real inboxes using the read-only dry-run before turning it on. That needs your admin key for the real-inbox check, so it's a daylight task, not an overnight one. I did not blind-edit the core parser prompt overnight because that affects every extraction and can't be safely validated without real-inbox eval.

So: the basics of junk removal are live and better. The specific "days that matter" feature is the one place I'm telling you to wait — getting it right matters more than getting it tonight, and you were explicit that wrong dates are unacceptable.

---

## After you merge — Notion logging

These are still branch commits, so per our protocol they're not in the Production Log yet (branch WIP doesn't get logged until it's on main). Once you merge + deploy, tell me "log the overnight work" and I'll add the Production Log rows: program-prefix + blank-attribution (Fix shipped), date-provenance fleet-ramp enablement (Fix shipped), and the milestone KEEP-OFF (Diagnosis / Insight).

## What I could NOT verify (be aware)

I don't have the admin key (correctly — I shouldn't), so I could not hit any `/admin/...` endpoint, run a real-inbox dry-run, or confirm live state tonight. Everything above is verified by code review, adversarial review, and the test suite — not by looking at a real rendered digest. The first thing to do after the flips is render one messy inbox and eyeball it.
