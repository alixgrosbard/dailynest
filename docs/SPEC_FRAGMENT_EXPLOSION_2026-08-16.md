# Aug 15 digest review — verified findings against RENDERED output

**Status:** spec for review, then build.
**Found:** 2026-08-16, reviewing the Aug 15 send wave in Resend.
**Author:** Claude Code session `claude/digests-quality-review-oi1ll4`.

> ## CORRECTION — read this first
>
> The first version of this document claimed a "fragment explosion" was the
> dominant defect: Betty with 48 to-dos, Andrea with one Google Family Link
> notice fanned into 13 rows. **That was measured from the `text/plain`
> alternative of the MIME message, not the HTML customers actually see.**
>
> Counted in the rendered HTML:
>
> | | first claim | actually rendered |
> |---|---|---|
> | `bettyojones` | 48 to-dos | **16 rows** (+4 fold blocks) |
> | `andrea.mana2` | 37 items | **17 rows** + "Show 6 more" |
> | Andrea's Chromebook burst | 11 visible rows | **not rendered as rows at all** |
>
> The `_sublines` fold machinery in `digest_sender` **is working**. The
> proposed "burst fold" was a fix for a problem the renderer already
> solves, and `scripts/prototype_burst_fold.py` is retained only as a
> record of that dead end — **do not build it on this evidence.**
>
> Everything below is re-derived from the rendered HTML. The method error
> is documented in §2 because it is the most reusable lesson here.

---

## 1. Verified defects (all confirmed in rendered HTML)

### 1a. The lede contradicts the body — and it leads

`bettyojones`' briefing opens:

> "Today looks like a quiet one for the family... Nothing else pressing this
> weekend, so enjoy the downtime!"

The **first rendered row**, directly beneath it:

> "Cancel KSD spot before August 15 if needed (cancellation fee $100; no
> refunds at all starting August 16)"

Same day, with money on it. This is worse than the first draft described:
it is not buried in a long list, it is row one of sixteen.

Same shape on `andrea.mana2` (lede calls it a lighter day) and
`grace.b.ormond` (lede leads with a Larroudé shoe sale at 70% off).

**This is the highest-severity finding in the review.**

### 1b. Genuine duplicate rows across source emails

`bettyojones` renders **"OWSC July Newsletter" twice**, as two separate
rows, from two different source emails:

```
dn-src:e19550a19fd6:2026-08-15   OWSC July Newsletter
dn-src:61da15a2e2ff:2026-08-15   OWSC July Newsletter
```

Her fold blocks also repeat their own sub-lines — "Register Mary for OWSC
2026/2027 competitive tryouts", "Use U.S. Soccer Age Group Roster Formation
Tool...", "If your child was born August 1–31..." each appear twice across
two different folds, because two near-identical newsletters each minted one.

### 1c. Newsletter prose minted as items

Rendered sub-lines on `bettyojones`, verbatim:

> "If your child was born August 1–31 and started kindergarten at age 5 (not
> held back) and you want them to try out with their school-grade peers,
> plan for them to attend BOTH..."

> "Use U.S. Soccer Age Group Roster Formation Tool to confirm your child's
> new age group under the Aug 1–Jul 31 cycle before tryouts"

These are paragraphs of guidance, not tasks, and one is dated Aug 15.

### 1d. Org prefix contamination, including a doubled prefix

Rendered on `andrea.mana2`:

```
Brentwood Ball Club (Brentwood Ball Club): First softball game
Williamson County Schools: First day of art
John P Holt Brentwood Library: Return or renew library book 'The endless game'
```

The first is the org name stamped **twice** on one title. Also seen on the
2.0 accounts (`Temple Sholom: Prepare for water discoloration Aug 17–21` on
`beckykatzdavis`; `Piedmont Recreation Department: Oakland Roots SC: Girl
Scout Night` on `lcfreeman`), which matters because **`oneshot_digest`
renders through `DigestSender` too** — this defect survives the 2.0 cutover.

Gated by `PROGRAM_PREFIX_ENABLED`, so it is a flag flip, not a code change.
`BLANK_ATTRIBUTION_ENABLED` is chained to it — check `/admin/flags` before
flipping.

### 1e. A known defect that did not get fixed

`andrea.mana2` still renders "Parent Orientation, Kelly MacLachlan's Class ·
6 pm" on Aug 27 — the contradiction the Morning QA flagged on the Aug 14
digest. Flagged, reported, still shipping.

---

## 2. Method — and the mistake worth not repeating

dailynest.io is unreachable from the agent sandbox (proxy denies CONNECT),
so no admin endpoint or prod DB was used. Everything is from mail Resend
delivered. Eleven digests were read: the four live 2.0 accounts, both Megs,
and five 1.0 accounts.

**Two grading errors, in order:**

1. **Grading from the lede.** The first pass read only each digest's opening
   paragraph (conveniently quoted in the hold-roster email). The ledes read
   fine; every real defect was in the body.
2. **Grading from `text/plain`.** The second pass read the plain-text
   alternative, which is FLAT — it lists every underlying row, ignoring the
   `_sublines` folds the HTML renderer applies. This inflated Betty from 16
   rendered rows to 48 and invented a fragmentation defect that does not
   exist in what the customer received.

**Rule for anyone grading digests from Resend: parse the `--- HTML Content
---` section and count `<!--dn-row-->`.** The plain-text part is not what
ships. A quick check that would have caught it: Savannah's HTML showed a
folded "Setup steps" card whose two Gamechanger sub-bullets appeared as two
flat lines in her plain text — the two representations visibly disagree.

---

## 3. Proposed fix A — the confident-lede guard (unchanged, now top priority)

Root cause: the brief is written without weighing the dates and dollar
amounts in the list underneath it.

**Deterministic guard, no model dependency.** After the brief is generated:
if it contains calm-day language (`quiet one`, `lighter day`, `nothing
pressing`, `enjoy the downtime`, `day's clear`) **and** any rendered item is
due today or tomorrow, or matches a money-deadline pattern (`fee`, `no
refunds`, `balance due`, `deadline`, a currency amount) — strip the calm
clause.

A guard, not a rewrite: it cannot invent text and does not depend on the
model behaving. The prompt change can follow once the guard proves the class.

Ledes are generated fresh each send, so there is nothing to retro-fix.

**Sunset:** correctness floor; retire only if the brief is given the ranked,
dated inventory and proven to weigh it.

---

## 4. Proposed fix B — turn on `DUPLICATE_COLLAPSE_ENABLED`

Re-tested against the **rendered** titles, this now looks like the right
lever rather than the wrong one (the 3-of-34 figure in the first draft was
computed over plain-text rows that never rendered):

| Rendered pair | `same_task` |
|---|---|
| `OWSC July Newsletter` vs `OWSC July Newsletter` | **True** — collapses |
| `OWSC July Newsletter` vs `OWSC: June Updates` | False — correctly kept apart |
| `Complete John Fox's...` vs `Complete Anne Fox's...` | **True** — see below |

**One judgment call for the founder before flipping.** The third pair is
RULE 2 (cross-kid, same task): Betty's three per-kid Breck health-enrollment
rows would render as **one row with three kid pills** rather than three
rows. That is not a silent loss — the union pill keeps all three children
visible — and it is the designed behavior. But it is a product decision
about whether three children's forms read better as one row or three.

Flag is default OFF, display-only, DB rows untouched. Rollback = unset.

---

## 5. Retroactive scope

**Both fixes are retroactive by construction.** They act at render time on
rows that already exist, so the next send re-renders the existing backlog
correctly. No migration, no data rewrite.

**Two limits, stated plainly:**

1. **Already-delivered mail.** Betty was told to enjoy her downtime over a
   deadline that expired that day. No render-time change un-sends that.
2. **The growing backlog.** Andrea's digest carries a "Show 6 more" link and
   "Left out: 24 items"; Betty's backlog includes registration deadlines
   that passed in July. **Ageing out stale to-dos is a separate job**,
   needs real DB writes, and should land last with its own dry-run. Not
   specced here.

---

## 6. Relationship to PR #39 (`AI_REVIEW_REPLACES_HOLD`)

Unaffected by the correction above — this analysis is about the reviewer's
action vocabulary, not row counts.

PR #39's safety design is good: keying on positive evidence the review ran
is a real improvement over the `SEND_HOLD_CHECK_GATE` dropped from PR #26.

**But it could not have fixed the findings in §1.**
`digest_spotcheck.review_first_digest` may only return `flag_only`, `hide`,
or `reattribute` (`_FD_ALLOWED_ACTIONS`).

- **The lede** is not an item. No action in the vocabulary can touch it.
  Best case is a founder alert.
- **Duplicate rows** could in principle be `hide`d (the prompt does mention
  "the redundant copy of a duplicate"), so this one is reachable — but the
  prompt's three numbered rules are all *attribution* rules (wrong campus,
  wrong grade, sibling mix-up), so it is not looking for it.
- **Org-prefix contamination** is not an attribution error; `flag_only`.

Empirical support: the Morning QA reviewer found **39 issues** on the Aug 14
digests — including the Kelly MacLachlan contradiction that is *still
rendering* in §1e — and the report reads "61 of 61 digests sent clean."
Detection has never been the bottleneck; **repair vocabulary** is.

Recommend landing §3 and §4 **before** flipping `AI_REVIEW_REPLACES_HOLD`,
so removing the human checkpoint coincides with a repair path existing.

Two smaller review notes on #39 itself:

- The marker certifies review of the **pre-render** text, but later passes
  (B4.x, judge sweep, autofix) can change what ships. "Reviewed" attests to
  an earlier artifact, not the sent bytes.
- `_presend_ai_review_completed` is set and never cleared. Senders look
  per-run at all three `main.py` sites today, so this is latent rather than
  live — but any future retry or reuse path silently inherits "reviewed".

---

## 7. Does 2.0 fix this?

**Partly — and less than the first draft implied**, because the correction
removes the defect 2.0 was best placed to fix.

2.0's prompt does carry strong consolidation rules
(`oneshot_digest.py:586` "registration = one row, not one row per handbook
bullet"; `:630` "one entry per real-world event or task"; `:2398`) and its
check layer has a `duplicate → fold` verb (`:1265`) with the rail "Never let
a duplicate finding remove the last copy" (`:1466`). Those should help with
§1b and §1c.

**But §1d survives the cutover** — `oneshot_digest` imports and renders
through `DigestSender` (`oneshot_digest.py:2271`), which is why the org
prefix appears on Becky's and Lauren's 2.0 digests too.

And the gating unknown is unchanged: 2.0's "Left out" counts are large
(Samantha 173, Becky 63, Lauren 45) and nobody has audited that pile.

### Making the 2.0 comparison runnable

`bettyojones`, `andrea.mana2` and `grace.b.ormond` are added to
`oneshot_digest.SHADOW_ALLOWLIST` here, because the comparison was not
possible before — `ONESHOT_SHADOW_ACCOUNTS` may only narrow the frozenset.

Safe by that path's design: shadow copies are emailed **only to the
founder**, subject-prefixed `[2.0 shadow — localpart]`, persist **nothing**
to customer tables, and render nothing unless `ONESHOT_SHADOW_ENABLED` is
on. **None of the three is added to `LIVE_ALLOWLIST`.**

```
/admin/oneshot-shadows/run?key=...&execute=1
/admin/oneshot-shadows
```

Compare Betty's 16-row 1.0 digest against her 2.0 shadow. **Read the HTML,
not the plain text.**

---

## 8. Suggested build order

1. **§3 lede guard** — highest severity, smallest change, no retro needed.
2. **`PROGRAM_PREFIX_ENABLED` off** — §1d, a flag flip; helps 1.0 and 2.0
   alike. Check the chained `BLANK_ATTRIBUTION_ENABLED` first.
3. **§4 `DUPLICATE_COLLAPSE_ENABLED` on**, after the founder rules on the
   cross-kid union-pill question.
4. **Run the 2.0 shadows** on the three accounts and compare rendered HTML.
5. **Stale-to-do ageing** — separate spec, real DB writes, own dry-run.

Steps 1–3 are display-time or additive and each reversible by unsetting one
env var.
