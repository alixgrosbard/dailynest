# DailyNest — Digest Affordance Buttons Review

**Date:** 2026-06-14
**Question:** As we re-add action buttons to the new Radar email (currently read-only, just "See email"), what's the right set — names, purposes, what to cut, what to add? Reviewed through three lenses: senior product engineer, product manager, product marketer.
**No code changed.**

---

## TL;DR

Three independent reviews (engineering / product / marketing) converged on the same picture:

1. **Fewer buttons beats better-worded buttons.** The email is a 90-second read-only triage, not an app. Most rows should carry **two taps, max.**
2. **The whole triage decision is two buttons:** **See email** (open the one that matters) + **one negative button** (get the rest off my list — which also teaches the system).
3. **The single most important button to add is that one negative tap** — and all three lenses point at the *same* button from different angles: the engineer says it's the only thing that keeps the learning engine (LUP) alive; the PM says it's the one affordance that serves the real job; the marketer says rename it from the cold "Dismiss" and add an Undo.
4. **Cut +Calendar and Mark done.** Dead, and they clutter a read.

The net Radar v1 row: **See email · [negative tap] · (Undo on confirm)**, plus a free **Reply** line in the footer. Everything else is fast-follow or gone.

---

## The governing fact (why every verdict below holds)

Live usage (7 days, 47 customers): **78% open, but only ~19 people click anything; "See email" is ~3/4 of all clicks; "+Calendar" is dead (2 users); 61% never visit the dashboard.** The revealed job is **inbox triage at a glance** — "tell me which kid emails I actually need to open" — not calendar/coordination/task management. A button only earns a place if it serves *the read*. Asking a read-only user to become an operator is a very high bar.

---

## Per-button verdict (synthesized across the three lenses)

### See email — **KEEP. Untouched. It's the spine.**
The #1 click by far, and the literal expression of the job (triage → open the one that matters). Its plainness is the feature — don't get clever. *Engineering flag:* the link makes a **live, blocking Gmail API call** on the single gunicorn worker (`/email/<id>`); add a timeout + graceful failure **before** Radar scales, because this is the one heavy inline op and it's also the most-used. Marketer's only idea (test "Open the email") is A/B-optional, not a v1 change — don't gamble on a proven winner.

### Dismiss — **KEEP the action, RENAME the word, ADD Undo. This is the star.**
This is where all three lenses meet on one button:
- **Engineering:** Dismiss is the **only negative signal feeding LUP.** Ship Radar without it and the learning engine silently freezes for every migrated user. Load-bearing.
- **Product:** parents Dismiss ~3× more than they Edit — they'll give one-tap negative feedback when it's framed as "make this list cleaner," not "do labor." It's the one action behavior they actually exhibit.
- **Marketing:** "Dismiss" is a cold system word with a faint "did I just delete something forever?" fear — exactly wrong for a parent afraid of *missing* things. Rename + a visible Undo removes the fear that's suppressing the tap.

**Recommendation:** one warm, reversible-sounding negative button, wired to the existing dismiss→LUP signal, with an Undo on confirm.
- **A wording decision for you (they're subtly different signals):**
  - **"Hide" / "Not for me"** = "this isn't worth my attention" — the *preference* signal, which is exactly what LUP learns today. **Recommended primary** (preserves the proven loop, broadest coverage).
  - **"Not about my kid"** = "this doesn't concern my children" — a *relevance/attribution* signal, closer to a wrong-kid correction than a preference. More precise, but it's a slightly different teach and overlaps with Edit. Good as a second tap later, not the v1 primary.
  - Avoid "Ignore" (guilt) and "Delete" (terror) for this audience.

### + Calendar — **CUT from v1. All three agree.**
2 users is *no signal*, not low usage. And it's the most fragile, highest-maintenance affordance: the "one-tap add" was never a true server-side add — it redirects to Google's compose-event page the user still has to save (which is *why* it's dead, not just demand). The action is the corpse; the label ("+ Calendar" reads like a toolbar icon, not a promise) compounds it. **If calendar ever returns, it's a subscribe-once .ics feed ("set it once"), never a per-row tap.** LUP impact of cutting it ≈ zero (the `calendar_added` signal only gates demotion and comes from ~2 users).

### Mark done — **Stays cut.** Already removed (zero clicks/30d). "Done" is task-management — a job this base has voted against. Don't resurrect.

### Fix this / Edit — **Cut from the row in v1; the name is part of the problem.**
"Fix this" implies *something's broken and it's your job to repair it* — the single most off-brand label (it injects blame into a calm email), and it's near-dead (62% abandon the picker). The real need (wrong attribution) is better absorbed by the negative tap + the Reply line. If a light correction returns later, name it **"Not right?"** not "Fix this." *Flag:* confirm what it actually does before any rename — the name may be masking an unclear scope.

### Assign / "Who's got it?" — **Cut/defer for v1; paired households only.**
Per-row co-parent assignment presumes a two-operator household dividing labor inside the email — coordination behind clicks the data says don't happen. Removing it is the biggest single decluttering win (a whole tier of links leaves every row). If it returns, the primitive is "forward this brief to my co-parent," not per-item assignment, and the word is **"Who's got this?"** (or "Ask [Name]") — never the banned-corporate "Assign."

---

## Net-new affordances (held to "does this serve the read?")

| Idea | Verdict | Why |
|---|---|---|
| **Reply** (a `mailto:`/footer line → hi@dailynest.io) | **Add (Could, cheap)** | Zero server cost, zero per-row clutter. For RSVPs/permission slips the real action *is* replying. Doubles as the correction + question channel that Edit was failing at. On-brand (conversational). |
| **Snooze / "keep showing me"** on dated, decision items only | **Fast-follow (Should)** | Serves "don't let me miss it" without becoming a calendar/to-do app. Mostly a carry-forward *render* behavior dressed as a button. Scope tightly to the "Needs you" block — not every row. |
| **"Not about my kid"** as a distinct second negative | **Later** | A more precise relevance/attribution signal; fold in after v1 once the single negative tap is proven. Don't ship two negatives at once. |
| One-tap "got it / archive the brief" | **Park** | No evidence parents want to mark a *read* as handled; risks teaching "act in the email" behavior we've decided against. |

**Explicitly not building:** per-row calendar, per-row assign, per-row mark-done, an in-email correction form. All re-clutter a read for jobs the data rejects.

---

## Recommended Radar v1 button set

| Priority | Button | Placement | Purpose |
|---|---|---|---|
| **Must** | **See email** | every row, secondary | open the one that matters (the read completing itself) |
| **Must** | **Hide / Not for me** (+ Undo) | every row, primary | clear the rest + teach LUP; the one negative tap |
| **Could** | **Reply** | footer line, zero per-row cost | the real action for RSVPs; correction + question channel |
| **Fast-follow** | Snooze ("Needs you" only) · light "Not right?" feedback · "Who's got this?" (paired only) | — | add after v1 proves out; keep the row to two taps |
| **Cut** | + Calendar · Mark done · Assign · Fix this | — | dead or off-job; clutter on a read |

**Net effect:** every row is at most **two links — open it, or lose it.** That's the entire triage decision, and the Radar read stays a read.

### Microcopy / voice notes
- Add **Undo** everywhere a tap removes something ("Hidden. *Undo*"). Removing loss-fear buys more clicks than any clever verb.
- Reward confirmations on the negative/done path ("Nice — one less thing") — *feelings get recommended; buttons just get tapped.*
- Order by how she thinks: **look → handle → clear** (See email first).
- Match her mouth, not the database: "Open the email / Not for me / Who's got this?" are things she'd say; "Dismiss / Assign / Mark done / Fix this" are things the *system* would say.

---

## How this connects to the cutover work

This answers the open item from `docs/INTELLIGENCE_LAYER_REVIEW_2026-06-14.md`: the Radar email must re-add buttons **wired to the LUP-feeding routes**. Two flags carry straight over:
1. **Shipping Radar read-only silently freezes LUP** — the negative button (Dismiss→`dismiss_signals`) is the only learning input; it must be in Radar v1, not deferred.
2. **The "See email" Gmail fetch needs a timeout** on the single worker before Radar scales.

## Decisions for you
1. **The negative button's name:** "Hide" / "Not for me" (recommended — matches today's LUP signal) vs "Not about my kid" (more precise but a different teach). Pick one for v1.
2. **Reply line in v1, or fast-follow?** It's nearly free; recommend v1.
3. Confirm there are no objections to **cutting +Calendar entirely** from the new email (recommended by all three lenses).
