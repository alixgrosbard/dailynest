# Quality OS — standing operating procedure

**Status:** rewrite after Betty Jones stress test. Not accepted. Do not build until she says go.
**Date:** 2026-08-19 (SOP rewrite same day)
**Why rewrite:** the first draft still would not have fixed Betty the morning of 2026-08-18 with nobody tapping.

This does **not** replace `docs/DIGEST_THAT_WORKS_2026-08-14.md`, `docs/GO_FORWARD_2026-08.md`, or `docs/CONVERGENCE_PLAN.md`. Those still govern how the briefing is written, what ships next, and the weekly number. This file is only the company loop: **how the quality team runs DailyNest without Alix in the runtime.**

---

## Verdict (Betty Jones, 2026-08-18)

**No. The draft design would not have fixed Betty that morning with nobody tapping.**

What actually happened (Production Log, verified):

- Hold 249 was `gmail_clip` because 2.0 **conserve re-added leftover undated to-dos**, not because Today/Tomorrow was fat.
- Amazon was already hidden.
- A human hid **81 catalog leftovers** recoverably, then admin-sent a thin letter at ~60k.
- She sat in a waiting room for hours. She should never have been there.

### Why the draft fails the Betty test

1. **The fat class is not in the policy table.** Draft classes are `stale` / `duplicate` / `size_warn` / `systemic`. Betty’s pile was **conserved undated homework leftovers** (`_conserved` catalog noise). No named class → `unclassified` → `report_only`. Report-only does not hide 81 rows.
2. **“Fix what the policy knows, then send” without that class means send the fat letter.** “A shipped mistake rides” is not “fixed and sent.” It is “sent unfixed.”
3. **Whale trim peels the wrong thing.** Adaptive tier-1 drops farthest Looking Ahead. Conserved undated homework is not Looking Ahead. Wrong tool.
4. **Overnight Repair is forbidden from editing prod rows as the whole fix** — but the only thing that unblocked Betty that morning *was* hiding 81 prod rows. Overnight prompt surgery does not put her letter in the inbox at 7:05.
5. **`clip` / empty still hold** in the draft (called “1.0 only,” but Betty was on 2.0 and the hold reason was `gmail_clip`). That is still a waiting room.

### The sneaks (name them)

| Sneak in the draft | What it really is |
|---|---|
| **“Alix accepts a new class once”** (§7 / §8) | A founder queue dressed as policy. First Betty morning has no class yet → she waits or gets fat mail until Alix votes. |
| **“NEEDS YOU: send never went out”** (§6) | If the janitor cannot shrink a clip-bound letter, “we will retry” still leaves a parent without mail and Alix with a tap link. |
| **“Mistake rides; overnight fixes tomorrow”** (§4 Act) | Explicitly refuses same-morning letter surgery for a class the table doesn’t know. Betty needed same-morning surgery. |
| **“Unclassified = report_only”** with no size emergency peel | Silence + fat send, or clip hold. Neither matches “fixed and sent.” |
| **Scoreboard “You do not need to look” while `NEEDS YOU` still exists for missing sends** | A queue with better copy. |

She said: *“I don’t want it to wait, I want it fixed and sent.”* And: *“double check this is like a quality product team working for me on its own.”* The draft fails both.

---

## Standing operating procedure (15 bullets)

This is the law. If a morning needs Alix, the SOP is wrong — not the founder.

1. **7am ET wave (this send):** For every Digest 2.0 letter, run Sense → Diagnose → Act → Send in one pass before the envelope leaves. Deterministic autofix, then janitor on the policy table, then size emergency peel if still over budget, then send. No park. No doorbell. No 45-minute waiting room. No founder email that means “tap.”

2. **Same-morning size emergency (Betty class):** If the letter is over the hard fit ceiling or would `gmail_clip`, the janitor peels in this fixed order until it fits: (a) hide recoverable **conserved undated catalog leftovers** (`_conserved` / leftover homework with no date in this item’s own sentence), (b) fold duplicates (last copy stays), (c) hide recoverable `marketing` / `adult` / `civic` / `stale` already in policy, (d) drop farthest Looking Ahead beyond today+14d (camp reserve + school-calendar structure days exempt). Then send. Count the hides on the scoreboard. Never ask a human to hide 81 rows.

3. **Overnight (quiet window, after QA band):** Repair agent turns today’s Findings into goldens + prompt/rubric edits so tomorrow’s model does not mint the same pile. It does **not** “fix” by mass-editing live parent rows as the whole product change. Morning janitor already cleaned today’s letter; overnight cleans the factory.

4. **Monday:** Eval runs THE WEEKLY NUMBER on consented accounts only. Capture / date / kid / extra. If the number drops, that is the incident. Narrative is forbidden. Softening the number is forbidden.

5. **Never ask Alix to:** tap Send, hide or unhide a row to unblock a letter, accept a new policy class, empty a markdown queue, review a parked briefing, or decide whether a slightly fat letter may leave. She gets a scoreboard. She does not get a queue.

6. **Letter (this send) — allowed:** relabel (blank pill, never guess a kid), fold (survivor required), hide recoverable, undate, strip a calm lede over due-today money, **cap/hide conserved undated leftovers**, peel Looking Ahead under the size emergency. Forbidden: invent a date, invent a kid, delete the last copy, semantic AI rewrite of HTML, silent drop of a named-kid row that is not a junk class.

7. **Prompt / rubric (overnight) — allowed:** edit the 2.0 briefing prompt, the check rubric, goldens. Edits hash themselves (prompt-version salt). A change that fails the golden set does not merge. Forbidden on the send path: a second model that rewrites the letter prose.

8. **DB (this send) — allowed:** stamp Finding outcomes; apply hide/fold/relabel/undate to **this send’s rows** when a policy class matches (recoverable, Hidden footer). Forbidden as the standing fix: one-off `/admin/fix-betty` mass cleanup with no class, no golden, no recurrence check. Ops scalpels stay; they are not the OS.

9. **How we know we were wrong:** (a) parent **unhide** of an auto-hidden row → that class over-acted; demote or tighten before next send, (b) parent **dismiss** of a kept junk row → class under-acted; overnight Repair adds a golden, (c) parent **“that’s not mine” / calendar-add** labels feed the same Finding stream, (d) THE WEEKLY NUMBER on consented accounts (WRONG_DATE / wrong kid / extra), (e) recurrence fingerprint on tomorrow’s send → class not fixed; escalate to overnight Repair, not to Alix’s inbox.

10. **New class without Alix:** A class enters the table when Eval (or same-morning evidence) shows it on consented accounts, **or** one clip/size incident has a clear fingerprint (Betty: conserve re-added undated leftovers), **or** a parent-tap cluster agrees. Repair writes `class → action → blast rule → golden`. It ships as **shadow** (log `would_apply`) for one quiet night, then **live** if unhide/wrong_kid budget is flat. Alix sees the count on Monday (“3 new classes went live”). She does not vote. If shadow would have left a letter unsent, shadow is illegal for that class — it must be live on the size-emergency path the same morning it is named.

11. **Error budget:** If `wrong_kid` or unhide-of-auto-hide rises week over week on consented accounts, new hide-classes freeze until it falls. We do not ship a filter to make the email look cleaner. Cardinal sin stays: a real kid row is never silently lost.

12. **1.0 vs 2.0:** Digest 2.0 never waits. A 1.0 letter that is empty or clipped *after* janitor may still park (old engine). The OS knows which engine it is on. Betty was on 2.0; `gmail_clip` on 2.0 is a janitor failure, not a founder shift.

13. **What Alix sees:** one daily scoreboard after the 7am wave (sent / auto-hid count / will-retry Gmail-dead with CRM already sent / zero tap links for fat or duplicate), THE NUMBER on Monday, `/admin/quality` only if the scoreboard is not clean. No Mac Trash. No `NEEDS_FOUNDER.md`. No spot-check novel.

14. **Ops is not quality cosplay:** Gmail dead → retry + reconnect CRM, do not hold the briefing for a tap. Stripe amount unreadable → skip that money email, do not guess $240. Anthropic brownout → defer 2.0 rather than fail-open junk. Site/worker/disk → page ops. None of these become “Alix, please review this digest.”

15. **Acceptance test (Betty replay):** Point at the Finding stream for a Betty-class morning and see `class=conserved_catalog_bloat` (or successor name), `action=hide`, `outcome=applied`, letter sent under ceiling, **zero** `held`, **zero** founder tap, **zero** “Alix accepts class.” If any of those three zeros fails, this SOP is not implemented.

---

## One sentence

DailyNest runs itself the way a three-person quality product team would: **see the miss, fix the class in the letter this morning, send, prove it, remember it — without a founder queue.**

---

## Seed policy table (must include Betty)

| Class | Action | Never |
|---|---|---|
| `wrong_kid` | Relabel (blank pill) | Delete the row |
| `duplicate` | Fold; survivor stays | Remove last copy |
| `marketing` / `adult` / `civic` / `stale` | Hide, recoverable | Hide a named-kid row that isn’t this class |
| `conserved_catalog_bloat` | Hide recoverable undated `_conserved` leftovers (size emergency + normal janitor) | Peel Today / dated homework / last copy |
| `date_suspect` | Undate, keep | Invent a date |
| `calm_lede` | Strip sentence, send | Park |
| `quiet_start_lie` | Wait for backfill / refuse send | Ship “quiet so far” on a full inbox |
| `gmail_dead` | Retry + reconnect CRM | Hold the briefing for a founder tap |
| `money_amount_unknown` | Skip that CRM send | Guess $240 |
| `size_over_ceiling` | Run size emergency peel (§SOP #2), then send | Hold 2.0 for founder |
| `unclassified` | Report only **after** size emergency if still over; never blocks send of a readable 2.0 letter | Act on content without a class |
| `systemic` (2.0) | Report only, send (unless size emergency already peeled) | Hold |
| `clip` / `empty` **after** janitor (1.0 only) | Hold | Use this on 2.0 |

New classes enter per SOP #10. Not a flag. A row. Not a founder vote.

---

## Agents (unchanged jobs, harder fences)

| Agent | Lives in | Forbidden |
|---|---|---|
| **Janitor** | The 2.0 send path | Holding. Inventing a class mid-send. Guessing a kid. Skipping the size emergency peel. |
| **Repair** | Overnight, after the quiet window | Editing prod rows as the whole fix. Pushing during send blackout. New scanner tiers. Waiting for Alix to accept a class. |
| **Eval** | Monday weekly-number + PR gate | Softening the number. Running on non-consented accounts. |
| **Ops** | Watchdog / brownout / Stripe | Pretending a 502 is a digest-quality issue. |

Alix is not Agent 5. She reads the scoreboard. She does not staff the morning.

Cost rule: **one smart check on the 2.0 path, not 28,000 judge calls a month.** The judge is a 1.0 fossil. It does not join the OS.

---

## What we refuse

- Another scanner tier, promoter, or 219th flag that *is* the quality system.
- Waiting for Alix to send a 2.0 letter.
- Asking Alix to accept a policy class before the janitor may act on a size emergency.
- Semantic AI rewrite of HTML on the send path.
- Resurrecting Radar / entity-store as the cure for duplicates.
- Dumping spot-check or `NEEDS_FOUNDER.md` into the daily email.
- Treating Hidden footer as “she’ll find it.”
- Fleet-wide eval on non-consented inboxes.
- Overnight spend that dwarfs the day’s product cost.
- Calling it live because it merged. `/health` SHA is live.

---

## Build order (only if she says go)

**Slice A — Betty cannot recur.** Size emergency peel + `conserved_catalog_bloat` in the janitor. 2.0 never parks for fat/duplicate/clip-from-conserve. Scoreboard with no tap. Prove with a Betty replay fixture (81 conserved undated leftovers → applied hides → send under ceiling).

**Slice B — one Finding store + one daily cockpit.** Every surface writes the same record. Morning report and spot-check become feeds, not founder-facing products.

**Slice C — learn without a vote.** Parent taps as labels. Recurrence → golden. Shadow→live class admission (SOP #10). THE NUMBER gates prompt/rubric edits. Judge hide-path retired on 2.0 accounts.

Postgres and CRM money-protection stay on `GO_FORWARD`. This OS does not jump the line.

Sunset for any new flag this work adds: retire when 2.0 is the only briefing path and the cockpit is the only founder email, or keep as a never-send kill switch.

---

## Acceptance

She accepts this SOP when these are true:

1. A Betty-class morning shows Findings `applied`, letter sent, zero hold, zero founder tap, zero “accept class.”
2. She can name, in one breath, what she looks at: daily scoreboard, Monday number, `/admin/quality` if the scoreboard is not clean.
3. A new defect class can act on a size emergency the morning it is fingerprinted; Alix is informed, not consulted.
4. THE NUMBER is the only accuracy claim.
5. “NEEDS YOU” never means “please review or send this briefing.”

Open questions that still change the design (narrower than the draft):

1. Is the daily cockpit **2.0 families only** until fleet cutover, or company-wide including 1.0 holds?
2. Does she want `/admin/quality` at all, or is the email enough?
3. When THE NUMBER is not quotable (too few items), do we still freeze new hide-classes?

---

*End of SOP. Do not implement from this file until the founder says go.*
