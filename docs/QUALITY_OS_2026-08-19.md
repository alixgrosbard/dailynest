# Quality OS — standing operating procedure

**Status:** One system. Brain (#69) + fleet cutover (#70) are on main.
This slice wires the hands: leftover peel, 2.0 never-hold, left-out
audit. Open PRs 61 / 66 / 68 are the same work, not a second product.
**Date:** 2026-08-19
**Job:** DailyNest runs itself the way a three-person quality product team would. Alix is not in the runtime.

This does **not** replace `docs/DIGEST_THAT_WORKS_2026-08-14.md`, `docs/GO_FORWARD_2026-08.md`, or `docs/CONVERGENCE_PLAN.md`. Those still govern how the briefing is written, what ships next, and the weekly number. This file is the company loop: **see the miss, fix the class, send, prove it, remember it.**

One household’s fat letter is a proof case. It is not the product.

---

## One sentence

**See the miss, fix the class in this morning’s letter, send, prove it, remember it — without a founder queue.**

**The letter is the Resend HTML.** Gmail shows HTML. Grade that. Do not grade the plain-text twin (it dumps the store and can say “found 98 things” when the HTML did not), `digest_history`, or a local preview. If you cannot pull Resend HTML, the miss is unmeasured — say so. Founder rule 2026-08-25, after a session graded Erin Bone’s text dump instead of the briefing she opened. Standing copies: `AGENTS.md`, `CLAUDE.md`, `.cursor/rules/grade-shipped-letters.mdc`.

---

## What a quality team actually does

A reporter that emails the founder is not a quality team. A peeler that only knows leftover homework is not a quality team.

The team has four jobs:

| Job | When | What it does |
|---|---|---|
| **Janitor** | This send, before the envelope leaves | Apply the policy table. Size emergency if still over. Send. Never park 2.0. |
| **Repair** | Overnight, after the quiet window | Turn today’s Findings into goldens + prompt/rubric edits. Does not mass-edit live parent rows as the whole fix. |
| **Eval** | Monday | THE WEEKLY NUMBER on consented accounts only. Capture / date / kid / extra. Softening the number is forbidden. |
| **Ops** | When the factory is down | Gmail dead, Stripe, brownout, disk. Retry / CRM / page. Not “Alix, review this digest.” |

Alix reads a scoreboard. She does not staff the morning.

---

## Proof cases (the team must pass all of these)

| Case | Real morning | Defect class | What the team does | What it must not do |
|---|---|---|---|---|
| Leftover catalog bloat | Betty Jones 2026-08-18, hold 249, 80,090 bytes, 81 hand hides | `conserved_catalog_bloat` | Drop leftover conserved/undated catalog, send under ceiling | Park for hours. Ask a human to hide 81 rows. Peel Disney-in-October instead of the leftovers. Count `admin_manual` as “hid junk on its own.” |
| Wrong kid | Meg Sawyer: “Register Charlie and/or Louie” labelled Eddie | `wrong_kid` | Relabel (blank pill). Row always survives. | Delete the event. Guess the sibling. |
| Duplicate | Same task twice in one section | `duplicate` | Fold. Survivor stays. Last copy is never removed. | Hide both. Hold for “title explosion.” |
| Adult / civic | Town newsletter minted candidate-filing paperwork as a to-do | `civic` / `adult` | Hide recoverable. | Hide a mock election / student council / school-board item with a kid hook. |
| Marketing / newsletter prose | Retailer or recap minted as a task | `marketing` / `newsletter_prose` | Hide recoverable. | Drop a school Mailchimp newsletter as CATEGORY_PROMOTIONS. |
| Calm lede over money | Opening says relax; a payment is due today | `calm_lede` | Strip the sentence, send. | Park. |
| Size-over, nothing leftover | Today/Tomorrow whale | `size_over_ceiling` | Send oversized on 2.0. Finding recorded. | Hold for a tap. Peel a real named-kid row to make Gmail happy. |
| Hand hide counted as machine | Scoreboard “Hid 91 junk” after an admin scalpel | (reporting) | Split machine vs `admin_manual`. Silent drops stay unknown until PR 61. | Tell her she does not need to look while a human did the work. |
| Gmail dead / Anthropic 529 | Send never left | ops | Retry + reconnect CRM. Scoreboard: retrying, no tap. | “NEEDS YOU: tap Send.” |
| After-school eaten by trim | Jordan Multi-Sport vanished from HTML, sat in plaintext | size peel order | Leftovers first, then far Coming Up. Camp / after-school reserve stays. | 1.0 never-clip ladder on a 2.0 shadow she is scoring. |

THE WEEKLY NUMBER does not cover every family. Consent is founder + meg.murphy07 + francesmfontaine. A leftover-catalog morning on a non-consented account is still a product failure. Do not claim the Monday number saw it.

---

## Standing operating procedure (15 bullets)

This is the law. If a morning needs Alix, the SOP is wrong — not the founder.

1. **7am ET wave (this send):** For every Digest 2.0 letter, run Sense → Diagnose → Act → Send in one pass before the envelope leaves. Deterministic autofix, then janitor on the policy table, then size emergency peel if still over budget, then send. No park. No doorbell. No 45-minute waiting room. No founder email that means “tap.”

2. **Same-morning size emergency:** If the letter is over the hard fit ceiling or would `gmail_clip`, the janitor peels in this fixed order until it fits: (a) hide recoverable **conserved undated catalog leftovers**, (b) fold duplicates (last copy stays), (c) hide recoverable `marketing` / `adult` / `civic` / `stale` already in policy, (d) drop farthest Looking Ahead beyond today+14d (camp reserve + school-calendar structure days exempt). Then send. Count the hides on the scoreboard by reason. Never ask a human to hide a pile.

3. **Overnight (quiet window, after QA band):** Repair agent turns today’s Findings into goldens + prompt/rubric edits so tomorrow’s model does not mint the same pile. It does **not** “fix” by mass-editing live parent rows as the whole product change. Morning janitor already cleaned today’s letter; overnight cleans the factory.

4. **Monday:** Eval runs THE WEEKLY NUMBER on consented accounts only. Capture / date / kid / extra. If the number drops, that is the incident. Narrative is forbidden. Softening the number is forbidden.

5. **Never ask Alix to:** tap Send, hide or unhide a row to unblock a letter, accept a new policy class, empty a markdown queue, review a parked briefing, or decide whether a slightly fat letter may leave. She gets a scoreboard. She does not get a queue.

6. **Letter (this send) — allowed:** relabel (blank pill, never guess a kid), fold (survivor required), hide recoverable, undate, strip a calm lede over due-today money, **cap/hide conserved undated leftovers**, peel Looking Ahead under the size emergency. Forbidden: invent a date, invent a kid, delete the last copy, semantic AI rewrite of HTML, silent drop of a named-kid row that is not a junk class.

7. **Prompt / rubric (overnight) — allowed:** edit the 2.0 briefing prompt, the check rubric, goldens. Edits hash themselves (prompt-version salt). A change that fails the golden set does not merge. Forbidden on the send path: a second model that rewrites the letter prose.

8. **DB (this send) — allowed:** stamp Finding outcomes; apply hide/fold/relabel/undate to **this send’s rows** when a policy class matches (recoverable, Hidden footer). Forbidden as the standing fix: one-off `/admin/fix-<name>` mass cleanup with no class, no golden, no recurrence check. Ops scalpels stay; they are not the OS.

9. **How we know we were wrong:** (a) parent **unhide** of an auto-hidden row → that class over-acted; demote or tighten before next send, (b) parent **dismiss** of a kept junk row → class under-acted; overnight Repair adds a golden, (c) parent **“that’s not mine” / calendar-add** labels feed the same Finding stream, (d) THE WEEKLY NUMBER on consented accounts (WRONG_DATE / wrong kid / extra), (e) recurrence fingerprint on tomorrow’s send → class not fixed; escalate to overnight Repair, not to Alix’s inbox.

10. **New class without Alix:** A class enters the table when Eval (or same-morning evidence) shows it on consented accounts, **or** one clip/size incident has a clear fingerprint, **or** a parent-tap cluster agrees. Repair writes `class → action → blast rule → golden`. It ships as **shadow** (log `would_apply`) for one quiet night, then **live** if unhide/wrong_kid budget is flat. Alix sees the count on Monday (“3 new classes went live”). She does not vote. If shadow would have left a letter unsent, shadow is illegal for that class — it must be live on the size-emergency path the same morning it is named.

11. **Error budget:** If `wrong_kid` or unhide-of-auto-hide rises week over week on consented accounts, new hide-classes freeze until it falls. We do not ship a filter to make the email look cleaner. Cardinal sin stays: a real kid row is never silently lost.

12. **1.0 vs 2.0:** Digest 2.0 never waits. A 1.0 letter that is empty or clipped *after* janitor may still park (old engine). The OS knows which engine it is on. `gmail_clip` on 2.0 is a janitor failure, not a founder shift.

13. **What Alix sees:** one daily scoreboard after the 7am wave (sent / auto-hid by reason / will-retry with no tap links), THE NUMBER on Monday. No Mac Trash. No `NEEDS_FOUNDER.md`. No spot-check novel. No `/admin/quality` in Slice A/B (SRE: that page becomes a new morning habit).

14. **Ops is not quality cosplay:** Gmail dead → retry + reconnect CRM, do not hold the briefing for a tap. Stripe amount unreadable → skip that money email, do not guess $240. Anthropic brownout → degrade-and-send a readable 2.0 letter, do not fail-open junk and do not hold. Site/worker/disk → page ops. None of these become “Alix, please review this digest.”

15. **Acceptance:** Point at the Finding stream for each proof case above and see the right `class`, `action`, `outcome=applied` (or `report_only` for systemic), letter sent, **zero** `held` on 2.0, **zero** founder tap, **zero** “Alix accepts class.” If any of those three zeros fails, this SOP is not implemented.

---

## Seed policy table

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
| `size_over_ceiling` | Run size emergency peel (§SOP #2), then send oversized if still over | Hold 2.0 for founder |
| `unclassified` | Report only **after** size emergency if still over; never blocks send of a readable 2.0 letter | Act on content without a class |
| `systemic` (2.0) | Report only, send (unless size emergency already peeled) | Hold |
| `clip` / `empty` **after** janitor (1.0 only) | Hold | Use this on 2.0 |

New classes enter per SOP #10. Not a flag. A row. Not a founder vote.

---

## What this PR owns vs what it does not

| Piece | Owner |
|---|---|
| Policy table, size decision, leftover count, Finding ledger, `systemic` → `report`, honest hid-by-reason scoreboard | **#69 (on main)** |
| Fleet cutover grade / promote / park | **#70 (on main)** |
| Leftover DROP / re-render + recoverable hide | **This slice** (`_v2_oneshot_leftover_fit_if_needed`) |
| 2.0 never-hold in the safety gate | **This slice** (`oneshot_never_holds`) |
| `/admin/left-out` recorded hides by reason | **This slice** |
| New `/admin/quality` cockpit | **Not this PR** (SRE: no new morning page) |
| New `Finding` table | **Not this PR** (use `digest_quality_events.detail` JSON) |
| New env flag | **None.** Rollback is revert. |
| Overnight Repair agent / class admission | Slice C, later |
| Judge hide-path retired | Slice C, later |

### Size-law conflict (named, not papered over)

This PR’s brain: over ceiling + nothing leftover → **send oversized**, `hold=False`.
PR 68’s peeler: over ceiling + nothing leftover → **return the fat HTML**, and today’s safety gate may still **park**.
Founder rule: she does not tap. Until PR 66 (or equivalent) is on, a Today/Tomorrow whale can still wait. Leftover-catalog mornings must not.

---

## Engineering review (staff / SRE / product, 2026-08-19)

Holes we kept. Do not “fix” these by adding a flag or a new page.

1. **2.0 never-holds is three products right now** (this brain, PR 66 gate, PR 68 peeler). Pick a merge order: peeler first (leftover mornings send), then never-hold (whales send oversized), then this ledger so the scoreboard tells the truth.
2. **Hid-N is a false calm.** `admin_manual` is a human. Silent drops (never minted) are invisible until PR 61. Scoreboard must split them or it is lying.
3. **Do not invent a Finding table.** `digest_quality_events` already exists. JSON in `detail`.
4. **Overnight Repair cannot deploy itself** on one web worker + batched 90s downtime. Repair writes a PR. A human (or the batched ship) deploys. Do not pretend overnight prompt surgery is live at 7:05.
5. **THE NUMBER cannot see every family.** Do not claim Monday coverage for a non-consented inbox.
6. **Leftover drop is render-only** in PR 68. Body silence vs DB recoverability is a real hole: a dropped leftover should still be Hidden-footer recoverable, not only gone from HTML.
7. **Zero extra model calls on the send path.** Size fit is deterministic and runs **before** any extra model. The 2.0 check already spent its one call.
8. **`CHECK_ACTIONS['systemic']` was `'hold'`.** This PR flips it to `'report'`. A briefing that “looks wrong” as a whole still sends; the Finding is the memory.
9. **Brownout:** degrade-and-send, not hold. A hold returns success in some paths so catch-up will not re-fire — a silent miss.
10. **`retry tomorrow` is a silent miss.** Scoreboard says retrying. Watchdog must actually retry.
11. **Do not add `/admin/quality` in this slice.** The scoreboard email is the cockpit. A new page becomes a new queue.
12. **Judge is still ~two-thirds of the AI bill.** It does not join this OS. 2.0 already skipped the old pipeline.

---

## What we refuse

- Another scanner tier, promoter, or 219th flag that *is* the quality system.
- Waiting for Alix to send a 2.0 letter.
- Asking Alix to accept a policy class before the janitor may act on a size emergency.
- Semantic AI rewrite of HTML on the send path.
- Grounding the whole OS in one household’s leftover pile.
- Dumping spot-check or `NEEDS_FOUNDER.md` into the daily email.
- Treating Hidden footer as “she’ll find it.”
- Fleet-wide eval on non-consented inboxes.
- Overnight spend that dwarfs the day’s product cost.
- Calling it live because it merged. `/health` SHA is live.

---

## Build order

**Slice A (this PR) — the brain.** Policy + size decision + ledger + honest scoreboard + `systemic` does not hold. Betty leftover-catalog is one replay among the proof cases. Peeler is PR 68.

**Slice B — one Finding stream.** Every surface writes the same record. Morning report and spot-check become feeds, not founder-facing products. Still no new `/admin/quality`.

**Slice C — learn without a vote.** Parent taps as labels. Recurrence → golden. Shadow→live class admission (SOP #10). THE NUMBER gates prompt/rubric edits. Judge hide-path retired on 2.0 accounts.

Postgres and CRM money-protection stay on `GO_FORWARD`. This OS does not jump the line.

Sunset: no new flag. This code retires when 2.0 is the only briefing path and the scoreboard is the only founder email — or it stays as the policy module.

---

## Acceptance

1. Each proof case above has a fixture or a named replay. Leftover-catalog → `drop_leftovers`, never hold. Wrong kid → relabel. Systemic → report, not severe. Hand hides ≠ “hid junk on its own.”
2. She can name, in one breath, what she looks at: daily scoreboard, Monday number.
3. A new defect class can act on a size emergency the morning it is fingerprinted; Alix is informed, not consulted.
4. THE NUMBER is the only accuracy claim, and only for consented accounts.
5. “NEEDS YOU” never means “please review or send this briefing.”

---

*End of SOP.*
