# The digest that actually works

**Date:** 2026-08-14
**Status:** one plan, awaiting Alix's five decisions in §7.
**Production:** nothing flipped or deployed.
**This file wins** for digest architecture. CRM and Postgres stay in
`docs/GO_FORWARD_2026-08.md`.

Merged from two same-day reviews (this branch + Claude's Digest 2.0
write-up). Same disease, same medicine. Claude's Week 0 and daily shape
are better. The Radar / `link_fetcher` lesson stays. Defects named in
Claude's review were checked in code; they are real.

If a session wants to add another scanner filter, it is reading the wrong
doc.

---

## 1. Plain English

The digest got worse for an immediate reason and a deep one.

**Immediate:** August 12, 5pm Eastern, the Anthropic spend cap hit. Every
AI call failed for hours. The pipeline is built to fail *open* — if the
AI cannot answer, junk still goes through. Real customers got a U-Haul
quote, a newspaper salary article, a tech newsletter, and another
product's digest, as if those were kid events. New customers got that as
their first email.

**Deep:** the codebase stopped trusting Claude and tried to out-think it
with rules. Every wrong kid name became a new Python file. Four months of
that produced 218 flags (most never flipped), a 12,000-line parser, a
24,000-line renderer, and 31+ functions that can rewrite a kid's name,
hide a row, or change a date.

When you open Claude and ask "what do I need to know about my kids," you
get a good answer because Claude sees the pile at once. The pipeline
shreds each email into database rows, throws away the context, then 31
writers fight over the pieces. Rules cannot win that fight. Judgment is
not a rule.

**The product:** one Claude call writes the briefing. Code keeps memory,
delivery, and safety. Code does not edit content it disagrees with — if
the briefing is wrong, we fix the briefing call.

The prototype already exists (`oneshot_digest.py`, a ~60-line prompt).
**Spend cap: raised (founder, 2026-08-14).** Live `/health` is `1964f7e`,
which includes the oneshot. It has still never been *run* on a real
inbox. That is the next click, not another flag.

---

## 2. Tonight, reviewed

Good incident response. And more flags on the tower.

All of it is on `main`. Not deployed. Deploys are manual.

| Feature | Read |
|---|---|
| Retro cleanup of Aug 12 junk | Run it (dry-run → you look → execute) |
| Brownout guard (failed AI review ≠ PASS) | Flip. This is honesty, not R&D |
| AI outage guard (defer mail instead of fail-open) | Flip. Same |
| Provenance floor | Emergency floor. Another filter. Leave off until you need it |
| Truth-list text | Good idea; has holes (below). Leave off |
| Duplicate collapse | Treats the symptom. **Leave off** — twins vanish with no Hidden footer |
| Program-setup fold | Cosmetic. Leave off |
| **One-shot digest** | **The one that matters** |

Tonight: ~7,500 lines added, ~120 removed, 8 flags added, 0 retired, 2
commits that only exist to un-collide parallel Cursor sessions. Four of
tonight's own commit messages say the sunset is "when the one-shot
architecture ships." The codebase is telling us where this goes.

### Defects checked in code (fix these in Week 0, whatever else happens)

1. **Family-noise widening ships live.** Commit `844e879` made adult-life
   patterns run on *every* row, not just Family-labelled ones, behind
   `FAMILY_NOISE_FILTER` which **defaults ON**. One pattern is
   `20th`–`99th birthday`. A grandparent's 70th the kids are invited to
   gets hidden on the next deploy. Gate it default-off, or narrow the
   regex, **before** deploying `main`.
2. **Duplicate collapse is a silent hide.** Collapsed twins are dropped
   from the render list. They are not written to the Hidden footer. A
   wrong merge has no recovery and re-merges tomorrow. Leave the flag
   off until twins land in the footer.
3. **Tonight's folds can restick a kid name.** Duplicate collapse and
   program-setup fold both run `_v2_fold_kid_union` and write `child` /
   `child_name`. They do not honor `door_kid_source=blank`. A blanked
   row merged with a named sibling gets a name back. Writers 32 and 33,
   the same night as the charter that mapped 1–31.
4. **Truth-list mode drops "Still pending"** (and bring-items / Coming
   Up extra loops) from the plain-text part — the exact text-vs-HTML
   bug it exists to kill. The `STILL PENDING` block sits only in the
   legacy `else` branch.
5. Smaller, real: provenance floor strips generic tokens (`school`,
   `elementary`, `community`), so a family at "Community School" may
   never "prove" a row; retro-cleanup timestamps are naive strings with
   no `Z`; `_KNOWN_FLAGS` documents hide-reason `retro_outage_junk` and
   the code writes `retro_junk`.

---

## 3. Why the current codebase cannot do the job

Judgment is applied per email, then destroyed. Once an email is rows, the
context that would let anything reason is gone. Dedup and "whose is
this?" get re-litigated by string matching on titles.

31 writers, no owner. Finding which one was wrong is archaeology. Fixing
it safely means adding writer 32. Tonight did that twice.

The model is called ~28,000 times a month (July judge layer: 199M input
tokens, two-thirds of the AI bill) to ask "hide this one row?" with none
of the surrounding inbox.

Fail-open everywhere. Aug 12: cap hit → classifier fails open → junk
enters → AI review fails → counted as PASS → junk ships. 218 flags, and
not one that meant "the AI is down, stop."

None of this is because anyone wrote bad code. Each layer was a
reasonable answer to a real bug. The architecture — deterministic code
owning judgment — manufactures bugs faster than rules can catch them.

---

## 4. Digest 2.0 — the daily run

Code never edits content it disagrees with. If the briefing is wrong, we
change the briefing call (prompt, inputs, goldens), not a rewriter.

Per household, each morning:

1. **Gather.** New mail since the last digest (both parents). Lightly
   cleaned. **Attachments and linked PDFs extracted** (`link_fetcher` —
   this stays; Radar died because it skipped it). SMS / save@ always in.
2. **Remember.** Compact block from the DB: roster (names, nicknames,
   grades, schools, parent-typed camps) · **yesterday's briefing as
   sent** · dismissed / corrected items · open to-dos · today's date and
   timezone.
3. **Brief.** One Claude call. ~60 lines of rules: never invent dates,
   blank beats a guessed kid, skip marketing and adult content, one
   entry per real-world event. "You are this family's chief of staff.
   Here is the family, what you told her yesterday, what she's
   dismissed, and the new mail. Write today's briefing."
4. **Check.** One cheap second call, different framing: "Here is the
   briefing about to send and the source emails. Flag any line a parent
   would object to." Flags drop to the Hidden footer, recoverably. This
   replaces the 137-guard tower because it sees the whole page.
5. **Conserve (dumb, not judgment).** If an open to-do we already had is
   missing from the briefing, keep it. The model may not silently lose
   something she already knew. This is a net, not a rewriter of titles.
6. **Persist.** Thin layer: stable keys so dismissals, Hidden footer,
   calendar, SMS, and the grader keep working.
7. **Render.** The template prints what the model wrote. Fonts and
   buttons. Not truth.
8. **Fail safe.** AI down → **nothing ships.** A short honest "this
   morning's briefing is delayed" + founder alert. Aug 12 proved the
   alternative.

### Why this is the briefing you're imagining

Because it *is* that briefing, plus two things a tab does not have:
the family roster, and memory of every previous day. Attribution
improves because the model sees "Dear Pre-K Families" and knows Lucie
is the Pre-K kid in the same breath. Dedup improves because it sees
every picnic email plus yesterday's row — "one entry" is a sentence,
not a module.

Four months of lessons survive as **prompt lines and golden tests**,
not Python. "Never guess a kid." "Never invent dates." "Payments for
enrolled programs stay." The knowledge is not discarded. It is finally
in a form the system can apply.

### Cost (pre-measurement; Week 1 replaces this with receipts)

Daily is incremental: typically 20–60 new emails, not a 7-day redo.
Brief ≈ $0.06–0.12/day; check ≈ $0.02–0.04/day → about $3–5 per
household per month against a $20–24 price. It replaces the judge
layer's 199M tokens/month, so spend likely goes **down**. Signup's
30-day scan needs chunk-and-merge (~$1.50 once). The 7-day oneshot
preview (~$0.30–0.50) is the experiment, not the forever daily shape.

### What gets deleted (the point)

Once cutover is proven per-account: scanner *tier stack* (keep a cheap
pre-filter only until signup-scan cost is measured), the 9,500-line
parser prompt and its six promoters, the judgment layer, the
consolidation/filter stack as digest-path logic, and the render-time
mutation functions. Target: a digest path a new engineer can read in
an afternoon. Most of the 218 flags modulate code that no longer runs.
They retire with it.

### What stays (most of the company, and it's good)

Gmail + `link_fetcher`, token manager, scheduler, household, billing,
CRM, Resend, dashboard, Hidden footer, SMS, and the **delivered-mail
grader / weekly number** — that scoreboard referees this migration.
Postgres and CRM money-protection are untouched.

### Why the last rebuilds failed (so this one doesn't)

| Attempt | Why it didn't become the product |
|---|---|
| Holistic briefing (May) | Composed from the **already-wrong stored rows**, not raw mail. Paused May 31. |
| Radar (June) | Cleanup nicer, **substance worse** — never called `link_fetcher`, so the camp PDF was invisible. Paused June 21. Correct call. |
| "Live is the engine" | Two more months of flags. Eddie still on Charlie's Sawyer form. |
| Tonight's oneshot | First version that reads **raw mail** with a short prompt. Not run. |

Rules: feed the call the PDF. Do not treat the current event store as
the briefing. When the model is wrong, add input or edit the 60-line
prompt — never a promoter. Delete after cutover. One team, one branch.

---

## 5. Four weeks. Measured. Reversible.

The old pipeline keeps sending until the new one beats it on the
scoreboard, account by account.

### Week 0 — this week — stop the bleeding

1. ~~**Raise the Anthropic spend cap.**~~ **Done** 2026-08-14.
2. **Oneshot is live** (`1964f7e` includes it). Run it. Do not wait.
3. Family-noise widening is also already live (`844e879`, default ON).
   Next quiet deploy: gate it default-off or narrow the 20th–99th
   birthday regex. Do not block the oneshot read on a rollback.
4. Retro cleanup: dry-run → you look → execute. Flip the two **honesty
   floors** (brownout + AI outage guard). Leave duplicate-collapse,
   program-setup fold, provenance floor, truth-list, and clue-door
   **off**.
5. **Hard freeze** on new rules in the old pipeline. Already slipping:
   `6205152` added B4.8 after the freeze was named. Incident response
   only from here.

### Week 1 — prove it

**Day 1:** run the oneshot already on `main` against Meg and Becky's
last 7 days (`/admin/oneshot-preview?…&days=7&render=1&compare=1`).
You read both. Three questions: did it miss a real kid thing; did it
include junk the old one had; which would you open tomorrow?

**Then:** daily shadow on the three consented accounts (you, Meg,
Frances) alongside the real send. Nobody's morning email changes. Grade
both with the Resend grader. You blind-read both. Win: capture parity,
zero junk, you prefer it. If it loses, we learned that for ~$10–15 and
this proposal dies cheaply.

If Day 1 misses substance that lives in a PDF, that is Sitting 1
input, not a reason to rebuild the committee.

### Week 2 — wire memory

Stable keys. Yesterday's briefing, dismissals, and open to-dos in the
prompt. `link_fetcher` bytes in the bag. Check call + conservation net.
Fix graded misses by editing the prompt and goldens, never a Python
guard. Shadow continues.

### Week 3 — first real sends

Cut over **your** account, then the friendlies. Old pipeline still
runs in shadow. Per-account flag. Per-account instant rollback. Your
call, after a week of side-by-sides.

### Week 4+ — fleet, then demolition

Cohorts as the weekly number holds. Then delete the tower. Each
deletion PR gated on the number staying flat.

---

## 6. Why people pay $240

"Anyone can ask Claude to read their inbox" is why the rule tower was
never the moat. Claude already out-judges it. What a tab does not have:

- **Memory.** Lucie moved up a grade. Chess-club spam was dismissed
  three weeks ago. Day 40 is better than day 1.
- **Continuity.** Yesterday feeds today. Nothing real falls through.
  Nothing dismissed comes back.
- **Zero effort.** 7am, both parents, every day.
- **Trust surfaces.** Hidden footer, one tap back. Nothing silently
  deleted.
- **A daily quality gate.** One reviewer over the whole page, plus a
  weekly grade of the mail Resend actually sent.

That's a subscription. The extraction rules never were.

---

## 7. Your decisions (five, in order)

1. ~~Raise the Anthropic spend cap.~~ **Done.** 2026-08-14. Stop asking.
2. Week 0 remainder: family-noise widening is **already on live**
   (`1964f7e` includes `844e879`). Gate or narrow it when we can; do not
   block the oneshot read on it. Retro-cleanup execute + honesty floors
   still need a yes. Leave duplicate-collapse / folds / truth-list off.
3. Bless the shadow week on the three consented accounts (~$10–15).
   **Right now:** open the oneshot on your inbox (and Meg/Becky):
   `/admin/oneshot-preview?key=…&user=alixgrosbard@gmail.com&days=7&render=1&compare=1`
4. Accept the hard freeze on new old-pipeline rules. This only works if
   the tower stops growing while we replace it. (`6205152` already added
   B4.8 after the freeze was named — that is the failure mode.)
5. Week 3 cutover of your own inbox is your call, after the blind
   side-by-sides.

---

## 8. Risks, honestly

The oneshot has never produced a result. Week 1 is the gate: capture
parity fails → we stop.

Long windows (120+ email weeks, 30-day scans) need chunk-and-merge.
Engineering, not research. Untested.

Deeper model dependence. An API outage becomes "no digest today"
instead of "wrong digest today." That trade is correct. Aug 12 proved
the alternative.

Costs are pre-measurement. Week 1 produces real numbers. Worst case
still sits inside the margin.

The organizational risk is the real one: the last four plans were also
confident. What's different is the shape — this plan **deletes on a
schedule**, is refereed by delivered-mail grades, and moves judgment
from the part that has failed for four months (rules) to the part you
keep comparing us to (the model).
