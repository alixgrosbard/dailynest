# Aug 15 digest review — problem and proposed fixes

> ## SECOND CORRECTION (2026-08-17) — §3a IS WITHDRAWN
>
> The "confident lede" defect (old §1a / fix §3a), listed here as the highest-
> severity finding, **does not exist in the email customers receive.**
>
> Verified in Betty's Aug 15 HTML: the string "quiet one" appears **zero**
> times — not in the visible body, not in the hidden preheader. Her rendered
> digest opens directly with `Cancel KSD spot before August 15 (cancellation
> fee $100; no refunds at all starting August 16)`. The urgent row was already
> leading.
>
> The calm-day sentence exists ONLY in the `text/plain` alternative, which
> Gmail does not display.
>
> Related: on 2.0 (Frances, Aug 16) the prose brief renders **only** inside the
> hidden preheader `<div style="display:none;...">` — the inbox preview
> snippet. It is not a visible lede either. Any praise or criticism of "the
> 2.0 lede" in this document describes text the customer does not see in the
> body.
>
> **DO NOT BUILD the lede guard (§3a).** The remaining fixes (§3b org prefix,
> §3c duplicate collapse, §3d repair verbs) were derived from rendered HTML
> and stand.
>
> Method note, third instance of one error: grading from `text/plain` has now
> produced (1) a fabricated "fragment explosion", and (2) a fabricated
> lede defect. **Parse the `--- HTML Content ---` section. Strip the
> `display:none` preheader. Then judge.**


**Status:** spec for review, then build. No pipeline behavior changes in this PR.
**Found:** 2026-08-16, reviewing the Aug 15 send wave in Resend.
**Author:** Claude Code session `claude/digests-quality-review-oi1ll4`.

This is the single source of truth for this work. Four proposed fixes in §3,
build order in §6, explicit non-goals in §5.

---

## 1. The problem

All findings verified in the **rendered HTML** of digests Resend actually
delivered on 2026-08-15. See §4 for why that distinction matters.

### 1a. The lede contradicts the body — and it leads  ⟵ highest severity

`bettyojones`' briefing opens:

> "Today looks like a quiet one for the family... Nothing else pressing this
> weekend, so enjoy the downtime!"

The **first rendered row** directly beneath it:

> "Cancel KSD spot before August 15 if needed (cancellation fee $100; no
> refunds at all starting August 16)"

Same day, with money on it. Row one of sixteen — not buried.

Same shape on `andrea.mana2` (lede calls it a lighter day) and
`grace.b.ormond` (lede leads with a Larroudé shoe sale at 70% off).

The brief is written without weighing the dates and dollar amounts in the
list underneath it.

### 1b. Duplicate rows across source emails

`bettyojones` renders **`OWSC July Newsletter` twice**, as two separate rows
from two different source emails:

```
dn-src:e19550a19fd6:2026-08-15   OWSC July Newsletter
dn-src:61da15a2e2ff:2026-08-15   OWSC July Newsletter
```

Two of her fold blocks also repeat each other's sub-lines, because two
near-identical newsletters each minted one.

### 1c. Newsletter prose minted as items

Rendered sub-lines on `bettyojones`, verbatim:

> "If your child was born August 1–31 and started kindergarten at age 5 (not
> held back) and you want them to try out with their school-grade peers,
> plan for them to attend BOTH..."

> "Use U.S. Soccer Age Group Roster Formation Tool to confirm your child's
> new age group under the Aug 1–Jul 31 cycle before tryouts"

Guidance paragraphs, not tasks — and one carries an Aug 15 date.

### 1d. Org-prefix contamination, including a doubled prefix

The sending org's name is stamped onto titles it does not own:

```
Brentwood Ball Club (Brentwood Ball Club): First softball game   (andrea.mana2)
Williamson County Schools: First day of art                      (andrea.mana2)
Temple Sholom: Prepare for water discoloration Aug 17–21         (beckykatzdavis, 2.0)
Piedmont Recreation Department: Oakland Roots SC: Girl Scout Night (lcfreeman, 2.0)
```

The first is stamped **twice**. It leaks into subject lines too
(`Today: Piedmont Recreation Department + 13 more`), so it is the first thing
the customer sees. **Present on 2.0 as well** — `oneshot_digest` renders
through `DigestSender` (`oneshot_digest.py:2271`), so the cutover will not
fix it.

### 1e. A flagged defect that shipped anyway

`andrea.mana2` still renders "Parent Orientation, Kelly MacLachlan's Class ·
6 pm" — the contradiction Morning QA flagged on the **Aug 14** digest. Found,
reported, still shipping. This is the process finding behind §3d.

---

## 2. Why the current machinery does not fix it

`digest_spotcheck.review_first_digest` may only return
`_FD_ALLOWED_ACTIONS = ("flag_only", "hide", "reattribute")`
(`digest_spotcheck.py:145`).

So when the reviewer sees a defect it has no verb for, the outcomes are "do
nothing" or "delete the row." The lede (§1a) is not an item at all, so no
action can reach it. Duplicates (§1b) are reachable via `hide`, but the
prompt's three numbered rules are all *attribution* rules (wrong campus,
wrong grade, sibling mix-up), so it is not looking for them.

Evidence this is the real bottleneck: Morning QA found **39 issues** on the
Aug 14 digests — including §1e, still rendering — and the report reads
"61 of 61 digests sent clean." **Detection works. Repair does not exist.**

---

## 3. Proposed fixes

### 3a. Confident-lede guard — ~~fixes §1a~~ **WITHDRAWN, see correction at top**

Deterministic, no model dependency. After the brief is generated: if it
contains calm-day language (`quiet one`, `lighter day`, `nothing pressing`,
`enjoy the downtime`, `day's clear`) **and** any rendered item is due today
or tomorrow, or matches a money-deadline pattern (`fee`, `no refunds`,
`balance due`, `deadline`, a currency amount) — strip the calm clause.

A guard, not a rewrite: it cannot invent text and does not depend on the
model behaving. Deliberately **not** an AI verb — see §5.

Ledes regenerate each send, so nothing to retro-fix.

**Sunset:** correctness floor; retire only if the brief is given the ranked,
dated inventory and proven to weigh it.

### 3b. Org-prefix fix — fixes §1d — needs CODE, not a flag flip

**Do NOT flip `PROGRAM_PREFIX_ENABLED` off.** It is the parent of a chain —
`BLANK_ATTRIBUTION_ENABLED`, and beneath that `UNKNOWN_PILLLESS_ENFORCED` and
`UNKNOWN_LABEL_BLANK_ENABLED` (`web_server.py:40016-40018`, `:40441`).
Disabling it would also disable blank attribution, re-opening kid
misattribution in order to fix a cosmetic prefix. Bad trade.

*(Confidence note: the chain is declared in the `/admin/flags` registry and a
comment at `web_server.py:40436` says the dependent "governs nothing" when
its parent is off; not every read site was traced. `/admin/flags` resolves
chains — confirm there before touching any of these.)*

Required instead:

1. A **new independent flag** gating only the title/subject prefix rendering
   (`digest_sender._v2_org_prefix_promo_title`,
   `_v2_generic_title_org_prefix`), leaving the attribution chain untouched.
2. Suppress the prefix when the org name **already appears in the title** —
   that alone fixes `Brentwood Ball Club (Brentwood Ball Club)`.
3. Suppress it when the item's own content names a **different organiser**
   than the sender (a temple newsletter carrying a municipal water notice).
4. Keep the prefix where the org genuinely owns the item.

Helps 1.0 and 2.0 alike.

### 3c. Turn on `DUPLICATE_COLLAPSE_ENABLED` — fixes §1b

Already built (2026-08-14, founder directive "GET RID OF DUPLICATES"), still
default OFF, display-only, DB rows untouched. Re-tested against the
**rendered** titles:

| Rendered pair | `same_task` |
|---|---|
| `OWSC July Newsletter` vs `OWSC July Newsletter` | **True** — collapses |
| `OWSC July Newsletter` vs `OWSC: June Updates` | False — correctly kept apart |
| `Complete John Fox's...` vs `Complete Anne Fox's...` | **True** — see below |

**One judgment call for the founder before flipping.** The third pair is
RULE 2 (cross-kid, same task): Betty's three per-kid Breck health-enrollment
rows would render as **one row with three kid pills** instead of three rows.
Not a silent loss — the union pill keeps all three children visible — and it
is the designed behavior. But it is a product decision, not an engineering
one.

### 3d. Give the AI reviewer a repair vocabulary — fixes §1c and §1e

The founder ask: *"add a mechanism to actually FIX the problem it sees"*,
until the 2.0 cutover.

Digest 2.0 already solved this. `oneshot_digest.check_rubric_enabled()`
(`:1266`) gives each finding class its own action (`wrong_kid → relabel`,
`duplicate → fold`, `date_suspect → undate`, `stale/marketing → hide`,
`systemic → hold`). Port the two missing verbs into the 1.0 reviewer.

**Add exactly two verbs to `_FD_ALLOWED_ACTIONS`:**

1. **`fold`** — this row is a redundant copy of another row in the same
   digest (§1b). The redundant copy routes to the Hidden footer
   (recoverable, reason `FIRST_DIGEST_HIDE_REASON`); the survivor renders
   untouched.
2. **`undate`** — the row is real but its date is not (§1c). Keeps the row,
   drops the date. Precedent already in the codebase:
   `COMMUNITY_NEWS_DEADLINE_GUARD`.

**Add prompt CLASSES that map onto verbs that already exist** — no new code
path needed:
- "newsletter prose rendered as a task/event" → `hide`
- "the same real-world item appears twice" → `fold`

**Rails — non-negotiable. A verb without its rail is a deleter.**

- **Resolve through `_fd_find_item`** (`digest_safety_gate.py:577`). It
  already returns no-match on ambiguity rather than first-match-wins, and the
  caller degrades to `flag_only`. Do not add a second resolver; do not relax
  it.
- **`fold` must never remove the last copy.** Before folding, confirm at
  least one other item with the same normalized title survives unfolded in
  `parsed_data`. If not → downgrade to `flag_only` and log. Mirrors
  `oneshot_digest:1466`.
- **`undate` must never remove the row.** It may only null the date field.
- Both **recoverable** — Hidden footer, never `dismissed_at`.
- Record applied fixes alongside the existing `first_digest_ai_hide` /
  `first_digest_ai_reattribute_*` counters so `/admin/regression-checks` and
  the Morning QA "Fixes:" line pick them up.

**Flag:** `AI_REVIEW_REPAIR_VERBS`, default OFF, read at call time, chained to
`FIRST_DIGEST_AI_AUTOFIX_ENABLED`. OFF must be byte-identical — the two new
verbs are stripped from the allowed set and any model proposing them degrades
to `flag_only`, exactly as today. Register in `/admin/flags`.

**Tests:**
- OFF byte-identical: a `fold` or `undate` verdict changes nothing.
- `fold` routes the twin to the Hidden footer, survivor still renders.
- **`fold` with no surviving twin degrades to `flag_only`** — the over-merge
  tripwire; keep this one loud.
- `undate` keeps the row, nulls only the date.
- Ambiguous title (two candidates, no date/kid narrowing) → no-match →
  `flag_only`, unchanged.
- Unrecognised action → `flag_only`.

**Sunset:** retire with the rest of the 1.0 review stack at the 2.0 cutover,
when `oneshot_digest.run_check`'s rubric is the only review path.

### Relationship to PR #39 (`AI_REVIEW_REPLACES_HOLD`)

#39's safety design is good — keying on positive evidence the review ran is a
real improvement over the gate dropped from #26. But it removes the human
park when the AI review completes, and today the reviewer's only repair
options are "nothing" or "delete."

**Land 3a and 3d before flipping #39**, so removing the last checkpoint
coincides with a repair path existing.

Two smaller review notes on #39 itself:
- The marker certifies review of the **pre-render** text, but later passes
  (B4.x, judge sweep, autofix) can change what ships. "Reviewed" attests to
  an earlier artifact, not the sent bytes.
- `_presend_ai_review_completed` is set and never cleared. Senders look
  per-run at all three `main.py` sites today, so this is latent rather than
  live — but any future retry or reuse path silently inherits "reviewed".

---

## 4. Method — and the mistake worth not repeating

dailynest.io is unreachable from the agent sandbox (proxy denies CONNECT), so
no admin endpoint or prod DB was used. Everything is mail Resend delivered.
Eleven digests read: the four live 2.0 accounts, both Megs, five 1.0 accounts.

**Two grading errors, in order:**

1. **Grading from the lede.** The first pass read only each digest's opening
   paragraph (conveniently quoted in the hold-roster email). The ledes read
   fine; every real defect was in the body.
2. **Grading from `text/plain`.** The second pass read the plain-text
   alternative, which is FLAT — it lists every underlying row and ignores the
   `_sublines` folds the HTML renderer applies. This inflated `bettyojones`
   from 16 rendered rows to 48, `andrea.mana2` from 17 to 37, and produced a
   claimed "fragment explosion" defect that **does not exist** in what
   customers received.

| | first claim | actually rendered |
|---|---|---|
| `bettyojones` | 48 to-dos | **16 rows** (+4 fold blocks) |
| `andrea.mana2` | 37 items | **17 rows** + "Show 6 more" |
| Andrea's Chromebook burst | 11 visible rows | **not rendered as rows at all** |

**Rule for grading digests from Resend: parse the `--- HTML Content ---`
section and count `<!--dn-row-->`.** The plain-text part is not what ships.
A check that would have caught it immediately: Savannah's HTML shows a folded
"Setup steps" card whose two sub-bullets appear as two flat lines in her
plain text — the two representations visibly disagree.

---

## 5. Explicitly NOT in scope

- **The "burst fold".** The first draft of this spec proposed folding
  fragment bursts. That was the §4 measurement error — the `_sublines` fold
  machinery already works. `scripts/prototype_burst_fold.py` is retained only
  as a record of the dead end. **Do not build it.**
- **A `rewrite_summary` / lede verb for the AI.** §1a is fixed by the
  deterministic guard in 3a. A guard cannot hallucinate, and the lede is not
  a row the resolver can find.
- **A `retitle` verb for the org prefix.** §1d is 3b's code change.
- **Flipping `PROGRAM_PREFIX_ENABLED`.** See 3b — it would cascade off blank
  attribution.
- **Ageing out stale to-dos.** Andrea's digest carries "Show 6 more" and
  "Left out: 24 items"; Betty's backlog includes deadlines that passed in
  July. Real, but it needs actual DB writes and its own dry-run. Separate
  spec.

---

## 6. Build order

1. ~~3a lede guard~~ — **WITHDRAWN** (defect not present in rendered HTML).
2. **3b org-prefix fix** — new independent flag; helps 1.0 and 2.0 alike.
3. **3c `DUPLICATE_COLLAPSE_ENABLED` on** — after the founder rules on the
   cross-kid union-pill question in 3c.
4. **3d AI repair verbs** — then, and only then, consider flipping #39.
5. **Run the 2.0 shadows** on the three accounts (§7) and compare **rendered
   HTML**.
6. **Stale-to-do ageing** — separate spec.

Fixes 3a–3c are display-time or additive and each reversible by unsetting one
env var. 3d ships behind its own default-OFF flag.

---

## 7. Retroactive scope

**3a, 3b and 3c are retroactive by construction** — they act at render time
on rows that already exist, so the next send re-renders the existing backlog
correctly. No migration, no data rewrite.

**Two limits, stated plainly:**

1. **Already-delivered mail.** Betty was told to enjoy her downtime over a
   deadline that expired that day. No render-time change un-sends that.
2. **The growing backlog.** Folding and collapsing change how rows
   *display*; they do not retire deadlines that passed in July. See §5.

## 8. Making the 2.0 comparison runnable

`bettyojones`, `andrea.mana2` and `grace.b.ormond` are added to
`oneshot_digest.SHADOW_ALLOWLIST` in this PR, because the comparison was not
runnable before — `ONESHOT_SHADOW_ACCOUNTS` may only narrow the frozenset.

Safe by that path's design: shadow copies are emailed **only to the
founder**, subject-prefixed `[2.0 shadow — localpart]`, persist **nothing**
to customer tables, and render nothing unless `ONESHOT_SHADOW_ENABLED` is on.
**None of the three is added to `LIVE_ALLOWLIST`.**

To see them tonight: merge, deploy (auto-deploy is off — manual trigger,
~90s downtime), set `ONESHOT_SHADOW_ENABLED=1` in the same bundle, then:

```
/admin/oneshot-shadows/run?key=...&execute=1
/admin/oneshot-shadows
```

Compare Betty's 16-row 1.0 digest against her 2.0 shadow. **Read the HTML,
not the plain text.**

2.0's prompt carries real consolidation rules (`oneshot_digest.py:586`,
`:630`, `:2398`) and a `duplicate → fold` verb (`:1265`), which should cover
§1b and §1c. **§1d survives the cutover.** The gating unknown is unchanged:
the "Left out" piles (Samantha 173, Becky 63, Lauren 45) are unaudited.
