# Fragment explosion + the confident-lede bug (Aug 15 digest review)

**Status:** spec for review, then build. No behavior change ships in this PR.
**Found:** 2026-08-16, reviewing the Aug 15 send wave in Resend.
**Author:** Claude Code session `claude/digests-quality-review-oi1ll4`.

---

## 1. What I found

Two defect classes, both in the 1.0 pipeline, both hitting paying customers today.

### 1a. Fragment explosion — one email becomes a dozen to-dos

This is the dominant defect in the sample, by volume.

**andrea.mana2** — ELEVEN separate to-dos, each to review one app on her
daughter's Chromebook:

```
Review 'Skincare Time: Makeover ASMR' app installed on Keza's Chromebook...
Review Black Color Paint By Number app installed on Keza's Chromebook
Review Phone Case DIY app installed on Keza's Chromebook
Review Jelly Master: Mukbang ASMR app installed on Keza's Chromebook
Review Car Games for Kids & Toddlers app installed on Keza's Chromebook
Review Makeup ASMR: Makeover Story app installed on Keza's Chromebook
Review Left or Right: Magic Dress Up app installed on Keza's Chromebook
Review Beauty Story: Makeup Makeover and Makeup Beauty... apps installed on...
```

...plus a 12th summarizing three of them and a 13th to "review new app
installs via Google Family Link". Her digest carried **37 items**. She also
has five distinct to-dos that are all "get Keza a 504 plan."

**bettyojones** — **48 to-dos**. Breck School health enrollment appears
ELEVEN times across three children ("complete overdue", "complete 26-27",
"complete yearly requirements", "health form follow-up", "overdue
requirements"). The Fusion Soccer Adidas uniform order appears four times.
Her COMING UP section contains newsletter prose minted as calendar events,
including one entire paragraph beginning *"If your child was born August
1–31 and started kindergarten at age 5..."* dated Saturday, August 15.

### 1b. The lede contradicts the body

**bettyojones**' briefing opens:

> "Today looks like a quiet one for the family... Nothing else pressing this
> weekend, so enjoy the downtime!"

The first to-do underneath it:

> "Cancel Mary's KSD spot before August 15 if needed (cancellation fee $100;
> no refunds at all starting August 16)."

That was the same day, with money attached. The digest told her to relax.
Same shape on **andrea.mana2** (lede calls it a lighter day over 37 items)
and **grace.b.ormond**.

### 1c. Smaller, same sweep (already on the Roadmap, not specced here)

- `St. Caroline the Divine` — the child's name substituted into a church
  name (`tyrrellandmichael`). The parish is St. John the Divine.
- Raw tokenised IQHealth medical-portal invite URLs printed as visible text
  for two children (`bettyojones`).
- Greeting falls back to the email localpart: "Hey meg.r.roth", "Hey
  savannahdboyd", "Hey tyrrellandmichael".
- COMING UP sorts out of date order (both Megs).
- Subject lines headline canceled events, July newsletters, and raw
  registration blobs; the `+N more` count rarely matches the body count.

---

## 2. How I found it

dailynest.io is unreachable from the agent sandbox (proxy policy denies
CONNECT), so no admin endpoint or prod DB was used. Everything below came
from **mail Resend actually delivered**:

1. Listed the Aug 15 send wave (~140 messages).
2. Read **eleven digests end to end**: the four live 2.0 accounts
   (samanthasrappaport, beckykatzdavis, jpkafenbaum, lcfreeman), both Megs
   (meg.murphy07, meg.r.roth), and five 1.0 accounts
   (bettyojones, andrea.mana2, grace.b.ormond, savannahdboyd,
   tyrrellandmichael).
3. Read the Morning QA report of 2026-08-15 for the fleet number.
4. Read the send-hold doorbell mail to establish what the review layer did.

**An important methodological note for whoever picks this up:** on the first
pass I read only the opening paragraph of each digest (they are conveniently
quoted in the hold-roster email) and I *missed the explosion entirely* — the
ledes read fine. The defect only appears when you read the item list. Do not
grade digests from their ledes.

---

## 3. Why the existing machinery does not catch it

Three mechanisms already exist and all three miss.

### 3a. `DUPLICATE_COLLAPSE_ENABLED` — built for this, fixes 3 of 34 pairs

Shipped 2026-08-14 for the founder directive "GET RID OF DUPLICATES",
still default OFF. I ran `duplicate_collapse.same_task()` over the real
Aug 15 titles, pairwise:

| Group | Pairs that collapse |
|---|---|
| Betty / Anne Fox Breck health (4 rows) | 2 of 6 |
| Betty / Mary Fox Breck health (3 rows) | 1 of 3 |
| Betty / Fusion uniforms (4 rows) | 0 of 6 |
| Betty / hockey waitlist (2 rows) | 0 of 1 |
| Andrea / Chromebook apps (6 sampled) | 0 of 15 |
| Andrea / 504 plan (3 rows) | 0 of 3 |
| **Total** | **3 of 34** |

Flipping that flag is worth doing, but it is not this fix.

### 3b. It misses for a *correct* reason

`same_task` refuses to merge "Review Phone Case DIY" with "Review Jelly
Master: Mukbang ASMR" because `reconcile_guard.distinctive_conflict` sees
conflicting distinctive tokens. **That is the right call.** Those are
different apps.

**The rows are not duplicates. They are one task shattered into fragments.**
Deduplicating them means picking one app and silently dropping ten — the
cardinal sin (`north-star-never-filter-plausible-kid-content`), on the most
common failure class in the fleet.

The correct model is the one already used for birthday parties:
**fold, do not dedupe.** One headline row, every original preserved beneath
as a sub-line with its own Edit/Dismiss. Nothing is ever lost.

### 3c. The existing folds are too narrow

`logistics_grouping` already does exactly the right thing — display-only,
never drops, `_sublines` with per-member affordances — via three wired folds
in `digest_sender`: `_v2_fold_logistics`, `_v2_fold_camp_prep`,
`_v2_fold_program_steps`. Their triggers are the problem:

- `group_logistics` requires a **possessive-name + party phrase**
  (`<Name>'s birthday/party/bar mitzvah`). No app-install row matches.
- `group_camp_prep` requires camp-prep shape.
- `_v2_fold_program_steps` requires same child + same program + same
  deadline (`PROGRAM_SETUP_FOLD_ENABLED`).

None of them generalise to "a burst of fragments from one notification."

---

## 4. Proposed fix A — burst fold (validated)

A fourth fold, same shape and safety class as the existing three.

### Rule

Group when **all** hold:

- **≥ 3** to-do rows,
- **same kid scope**,
- **same leading verb class** (`duplicate_collapse.leading_verb_class`),
- **≥ 3 shared distinctive tokens** across every member
  (`logistics_grouping.title_distinctive_tokens` intersection).

Display-only. Every member survives as a full-text sub-line carrying its own
signed Edit/Dismiss. Nothing is hidden, dismissed, or written to the DB.

### Validation against the real Aug 15 rows

A prototype of this rule is included at
`scripts/prototype_burst_fold.py` (reference implementation, not wired).
Run it with `python3 scripts/prototype_burst_fold.py`. Result:

```
*** FOLD x8 [Keza]  stem=['chromebook', 'installed', "keza's"]
*** FOLD x3 [Mary]  stem=['adidas', 'fusion', 'soccer']
```

and every negative control stayed separate, including the three that matter
most — same kid, same verb class, genuinely different chores:

```
single [Mary] Pay remaining balance of $1,950 to Fusion Soccer Club...
single [Mary] Pay remaining $364.60 balance for Mary Fox's KSD 2026...
single [Mary] Pay remaining balance of $352.50 to Karn Skating Dynamics...
single [Keza] Review Keza's TCAP report brought home in her Home Folder...
single [Keza] Review Keza's health insurance EOB (Claim #LP96R19)...
single [Zoe]  Review and return forms sent home with Zoe
```

The shared-stem requirement is what saves the three `Pay $X` rows. Please
keep those in the test suite as the over-merge tripwire.

### One thing the prototype gets wrong

It picks an arbitrary member as the headline ("Review Phone Case DIY app
installed on Keza's Chromebook"), which reads as a single-app task. The
real implementation should synthesise from the shared stem and the count —
*"Review 8 apps installed on Keza's Chromebook"* — the way
`_v2_fold_camp_prep` synthesises "Camp prep list (Org)". All eight still
render beneath it, so nothing is lost either way, but the headline should
not impersonate one member.

### Flagging

New flag, default OFF, read at call time, sharing the existing
`LOGISTICS_FOLD_DISABLED` kill switch so one env flip rolls back all display
folding. OFF must be byte-identical (pin it).

**Sunset:** retire (make unconditional, delete the flag) once ON two clean
weeks with no over-merge report on `/admin/digest-audit`.

### Expected effect on today's sample

Betty 48 → ~30, Andrea 37 → ~27. With `DUPLICATE_COLLAPSE_ENABLED` also on
for the genuine restatements, Betty lands near 20.

---

## 5. Proposed fix B — the confident-lede guard

Root cause: the brief is written without weighing the dates and dollar
amounts in the list underneath it.

**Deterministic guard, no model dependency.** After the brief is generated:
if it contains calm-day language (`quiet one`, `lighter day`, `nothing
pressing`, `enjoy the downtime`, `day's clear`) **and** any item in the
digest is due today or tomorrow, or matches a money-deadline pattern
(`fee`, `no refunds`, `balance due`, `deadline`, a currency amount) — strip
the calm clause.

A guard, not a rewrite. It cannot invent text and does not depend on the
model behaving. Prefer this over enriching the brief prompt as the first
move; the prompt change can follow once the guard proves the class.

**Sunset:** pure correctness floor; retire only if the brief is ever given
the ranked, dated inventory and proven to weigh it.

---

## 6. Retroactive scope — and its honest limits

**A display fold is retroactive by construction.** It runs at render time
over whatever rows already exist, so shipping fix A means the *next* send
re-renders Betty's existing backlog folded. No migration, no data rewrite,
no risk of destroying rows. The same is true of fix B: ledes are generated
fresh each send.

Recommended verification surface before flipping: a read-only
`/admin/burst-audit?key=...` reporting, per user, which groups would fold
and how many rows collapse — dry-run by default, same pattern as
`/admin/civic-sweep`.

**Two things this does NOT cover, stated plainly:**

1. **Already-delivered mail.** Betty was told to enjoy her downtime over a
   deadline that expired that day. No render-time change un-sends that. If
   that specific harm needs addressing it is a human decision, not a code
   one.
2. **The growing backlog.** Folding changes how 48 rows *display*. It does
   not retire registration deadlines that passed in July, which will ride
   forward every morning forever. **Ageing out stale to-dos is a separate
   job**, it is the one that needs real DB writes, and it should land after
   the fold with its own dry-run. Not specced here.

---

## 7. Relationship to PR #39 (`AI_REVIEW_REPLACES_HOLD`)

PR #39 makes the pre-render AI review the reviewer of record and skips the
manual park when that review completed. Its safety design is good — keying
on positive evidence the review ran is a genuine improvement over the
`SEND_HOLD_CHECK_GATE` that was dropped from PR #26.

**It would not have caught or fixed either defect in this spec**, because of
its action vocabulary. `digest_spotcheck.review_first_digest` may only
return `flag_only`, `hide`, or `reattribute` (`_FD_ALLOWED_ACTIONS`).

- **Fragment explosion** — there is no `fold` verb. The only repair
  available is `hide`, which on Andrea's eleven apps would delete ten real
  items. Correct behaviour is therefore `flag_only`, which changes nothing
  that ships. The prompt's three numbered rules are also all
  *attribution* rules (wrong campus, wrong grade, sibling mix-up); nothing
  directs it at volume or fragmentation.
- **Confident lede** — the summary is not an item. No action in the
  vocabulary can touch it. Best case is a founder alert.

Empirical support: the Morning QA reviewer already found **39 issues** on
the Aug 14 digests, including truncated ledes and wrong camp names, and the
report still reads *"61 of 61 digests sent clean."* Detection has never been
the bottleneck — **repair vocabulary** is.

**Consequence worth weighing before flipping #39:** it removes the last
human checkpoint at exactly the moment we have established the reviewer
cannot repair the dominant defect class. With `AI_REVIEW_REPLACES_HOLD=1`,
Betty's digest sends immediately, marked reviewed, with 48 to-dos and a
lede that contradicts them. Recommend landing fix A + fix B **before**
flipping #39, so the reviewer of record is backed by a repair path.

---

## 8. Does cutting over to 2.0 fix this instead?

Structurally, yes — and this is the strongest argument in the spec for
prioritising the cutover over patching 1.0.

**2.0's generation prompt already contains the rule 1.0 lacks:**

- `oneshot_digest.py:586` — *"registration = one row, not one row per
  handbook bullet ('ensure each add-on is selected once' is not an event)"*
- `oneshot_digest.py:630` — *"Deduplicate: one entry per real-world event or
  task"*
- `oneshot_digest.py:2398` — *"One registration = one row."*

**And 2.0's check layer has the repair verb 1.0's reviewer does not:**
`duplicate → fold` (`oneshot_digest.py:1265`), with the safety rail *"Never
let a duplicate finding remove the last copy of an event"* (`:1466`).

Empirically consistent: the four live 2.0 digests on Aug 15 carried 12, 13,
19 and 24 items with **no fragment burst in any of them**, for families at
least as busy as Betty's.

**Caveat that gates the cutover:** the 2.0 "Left out" counts are large
(Samantha 173, Becky 63, Lauren 45) and nobody has audited that pile. A
tight digest that is tight because it dropped the swim lesson is worse than
Betty's 48-item mess. That audit is already a P0 row on the Roadmap and
should happen before widening.

### Making the 2.0 test on these accounts possible

The founder asked to run the worst accounts through 2.0. That cannot be done
from the agent sandbox (dailynest.io unreachable) **and it cannot be done in
prod today either**, because `oneshot_digest.SHADOW_ALLOWLIST` is a frozenset
in code and `ONESHOT_SHADOW_ACCOUNTS` may only narrow it.

This PR therefore proposes adding `bettyojones@gmail.com`,
`andrea.mana2@gmail.com` and `grace.b.ormond@gmail.com` to
`SHADOW_ALLOWLIST` — the three worst accounts in the sample.

This is a safe change by the shadow path's own design: shadow copies are
emailed **only to the founder**, subject-prefixed `[2.0 shadow — localpart]`,
and **persist nothing to the customer's tables**. The customer's real 1.0
digest is unaffected. Nothing renders until `ONESHOT_SHADOW_ENABLED` is on.

Then, to actually see it:

```
/admin/oneshot-shadows/run?key=...&execute=1
/admin/oneshot-shadows            # list / view the disk-backed copies
```

Compare Betty's 48-item 1.0 digest against her 2.0 shadow side by side. That
comparison is the real go/no-go on the cutover, and it is worth more than
any further argument in this document.

---

## 9. Suggested build order

1. **Fix B (lede guard)** — smallest, stops the actively harmful case.
2. **Fix A (burst fold) + `/admin/burst-audit`**, flag OFF.
3. **Retro** — run the audit on Betty / Andrea / Grace, confirm the groups,
   flip the fold flag. The existing backlog now renders folded.
4. **Flip `DUPLICATE_COLLAPSE_ENABLED`** for the leftover restatements.
5. **Stale-to-do ageing** — separate spec, real DB writes, own dry-run.

Steps 1–4 are all display-time or additive and reversible by unsetting one
env var each.
