# Holistic digest quality — plan for review

**Status:** draft. Docs only. No product code in this PR. **Do not flip any
flag.** We review and perfect this file, then a later session builds behind
flags that stay off until Alix says go.

This does **not** replace `docs/GO_FORWARD_2026-08.md` or
`docs/CONVERGENCE_PLAN.md`. Those still govern company order of work and the
rule moratorium. This file is the digest-quality charter: what “the briefing
is trustworthy” means for every family, and the smallest sequence that makes
that true.

The older session brief
`docs/handoffs/SESSION_BRIEF_CLUE_AND_QUALITY_2026-08-13.md` is the
two-piece (kid + date) scaffold from the same day. This file supersedes it
for what to build. Drawer cleanup is done and out of scope here.

---

## 0. Plain English

A parent trusts the briefing when three things are true on the email she
opened, for every family, not a special list:

1. **This is her kids’ life.** Not the school’s adult catalog, not a program
   nobody in the house attends.
2. **If a row has a kid’s name, a unique clue in that item put it there.**
   Two kids fit → no name. A guessed sibling is the defect.
3. **If a row has a date, that item’s own sentence had it**, and it matches
   the section header. A leftover June week cannot sit under Today in August.

If we are unsure, the row still shows, with no name. We never delete it.

Wrong is worse than unlabeled. Silent loss (never stored, never Hidden, never
recoverable) is the cardinal sin. A slightly messy visible row is the product
working under uncertainty.

---

## 1. What this is / is not

| This is | This is not |
|---|---|
| Fleet-wide contract | A two-customer patch |
| One persist+render decision for kid, date, and “this family” | A new scanner tier, keyword list, or per-title hide list |
| Use what is already built, dark | Flip flags in this PR, or after merge, without Alix |
| Measure on the email Resend actually sent | A re-simulation of the pipeline |
| Fold duplicate last-writers | Clue 5 (“this sender once named a kid”) — that is the sender-kid aggregator in miniature |

Soak households (hard cases) are how we *prove* the class. They are not who
the code is for. If a change only fires for two addresses, it is a drawer
wipe. We already did that. Do not do it again.

---

## 2. The three claims, as engineering properties

A digest row is allowed to print a kid pill, a date, and a Today/Tomorrow
bucket only when all of the following hold. Otherwise it stays visible and
honest (blank pill and/or no date).

### 2.1 Kid — unique clue in **this item**, or blank

A unique clue is, in this order, and only from this item’s headline + its
own description + this email’s subject (not a sibling row, not a shared
school domain, not a prior email from the same sender):

1. The headline names 2+ registered kids → those kids. A sibling who is
   **not** in the headline is replaced, never kept.
2. The headline names exactly one registered kid → that kid. Grade-band must
   not steal it.
3. No name in the headline, but a grade / class / division / **parent-typed**
   camp or program uniquely identifies one roster kid → that kid.
4. Two kids fit, or none do → **blank.** Including when a sibling is already
   stuck on the row.

Shared school is not a clue. Inbox-inferred household camps are not a clue
(they cannot pick a child). “This sender once named a kid” is not a clue.

### 2.2 Date — this item’s sentence, and not a dead week under Today

Three subclasses, one door:

| Subclass | Example shape | What the door does |
|---|---|---|
| Glue | Two sentences in one newsletter; the date belongs to the other sentence | Require a verified `date_span` that is a real substring of the body and names this item |
| Stale catalog | The span is real and is June; the row sits under Today in August | A past range cannot bucket Today or Tomorrow |
| Header implies a date the row doesn’t have | “No date” sitting under Today | No invented date. Row still shows, undated, not under Today/Tomorrow |

Fail-open on a missing span must not mean “use the whole email body.” That is
how glue wins. If we cannot prove a date, the row is **undated and shown**.
A later tray (confirm/ask) is Convergence Phase 3; this plan does not ship a
new tray. It also does not silently drop.

### 2.3 This family — parent-typed enrollment, not a catalog regex

- Parent typed that camp / class / program on a kid → keep, and name that
  kid if unique.
- Household has the program, we don’t know who → keep, **no pill**.
- No enrollment match on catalog / adult mail → Hidden, recoverable, using
  filters that already exist (`family_noise`, civic, membership-org). No new
  per-title hide list. No new scanner tier.

Capture (mail that never entered the pipeline) is a different job. This plan
does not add scanner tiers. A coverage line on the scoreboard (solo rows per
kid) tells us when capture is the hole, so we do not call “wrong pills = 0”
quality.

### 2.4 Unlabeled must still show

The judge prompt already says: unsure = no child. Downstream is what hides
blank rows. Pins, before any flip:

- Topic-rematch F1 today: never hide a **registered** kid. Blanking a guessed
  sibling makes adult junk *more* hideable (good) and unlabeled enrolled
  programs *more* hideable (bad). Enrolled + unlabeled = keep.
- Grade-mismatch must not treat blank as drop.
- Render may **demote** a pill to blank. Render may **not** invent a sibling.

Success is wrong pills down, and enrolled unlabeled rows still visible.
Named-pill rate going down is expected. That is the point.

---

## 3. What already exists (do not rebuild)

All of these are default **OFF** unless noted. **None of them get flipped in
this work.** They are the inventory the door must compose, not a to-do list
to turn on.

| Piece | Where | What it already does | Gap vs this contract |
|---|---|---|---|
| Headline 2+ names; unique grade band | `clue_attribution.py` | Last **parser** writer; flag `CLUE_ATTRIBUTION_ENABLED` | Does **not** blank a stuck sibling when there is no unique clue. Only walks `events` + `action_items`. |
| Title-roster contradiction | `TITLE_ROSTER_CONTRADICTION` | Parse-time Sawyer-class | Duplicate of clue headline rule. Fold into the door; do not run two last writers. |
| School / sender-history / activity promoters | `claude_parser.py` `_enforce_*` | Stick a kid on Family/Unknown | Run **before** the clue hook. Sender-history **is** clue 5. Do not add it to the door. |
| Promotion gate | `PROMOTION_RESPECTS_ABSTENTION` | Stop promoters resticking after the model said Unknown | Must stay in the stack; the door is not a substitute. |
| Parent-typed camp in the prompt | `SHARED_PROGRAM_CONTEXT` | Prompt-only roster of typed camps | Does not persist a pill; does not blank guesses. |
| Dedup silent-loss floor | `DEDUP_SCOPE_ASYMMETRY_GUARD` | Don’t fold unlabeled into a dismissed named twin | Required before any de-promotion, still off. |
| Date span quote | `date_span_admission.py` | Shadow; fail-open to whole-body | Fail-open **is** the glue hole. |
| Date in source / resolver | `date_provenance.py`, `date_resolver.py` | Advisory / shadow | Not a hard Today/Tomorrow bucket gate. |
| Title vs assigned date | `TEXT_DATE_AUTHORITY` | Rewrite assigned date from the title | Inventory; don’t duplicate. |
| Render pill | `digest_sender._v2_resolve_pill` | The pill she actually sees | Can print Family, demote inferred, fill from enrollment. A persist-time door that render re-guesses is fake. |
| Enrollment fill | `enrollment_attribution.resolve_enrolled_kids` | Render-time: Family/blank → named kid from stored enrollment | Fill is allowed when unique. It must not invent. Keep/hide of unenrolled catalog is **not** this module today. |
| Blank-if-unsure render | `BLANK_ATTRIBUTION_ENABLED`, `UNKNOWN_PILLLESS_ENFORCED`, `ADULT_GUESS_UNLABEL` | Printed pill chokepoint | Must not fight the persist door. Precedence: persist stores the clue; render may demote, never invent. |
| Delivered-mail grader | `resend_grader.py` | Grades the HTML Resend sent | This is the instrument. Weekly-number already has a `resend` basis. |
| Civic / membership-org / family_noise | existing modules | Recoverable hide | Use these for “not this family.” Do not add title-substring hides. |

`docs/PIPELINE_PRECEDENCE.md` does **not** exist. Convergence asked for it.
This work writes the kid + date + enrollment slice, not the 40-tier tower.

Do **not** wire the sender-kid binding aggregator.

---

## 4. Why the current clue door is not the contract yet

On `main` today (`CLUE_ATTRIBUTION_ENABLED` still off):

1. **It does not blank.** Unique clue → rewrite. No unique clue → leave
   whatever the promoters stuck. Shared-school with a sibling already on the
   row stays that sibling. That is the opposite of claim 2.1.
2. **Parser-last ≠ product-last.** The hook sits after title-kid override in
   `claude_parser.py`. After that: persist/dedup can keep the old named row;
   judge / topic-rematch / grade-mismatch can hide; `_v2_resolve_pill` can
   restick. The parent never sees the parser’s last word. She sees render.
3. **Kinds are incomplete.** `apply_to_parsed` walks `events` and
   `action_items` only. Promoters still run on `schedule_changes` and
   `items_to_bring`. The General School block is a fourth renderer.
4. **Date span is shadow and fail-open.** No span → whole-body path → glue
   and stale catalog still win.
5. **“This family” is out of the current brief.** Without it, unique-clue
   attribution correctly labels junk as unlabeled/Family and still prints it
   in the body.

The first code change is not “add class/division matching.” It is: make the
door mean unique-clue-or-blank, at the chokepoint the parent sees, for every
row kind.

---

## 5. One decision, printed as-is

Target shape (names can move in review; the rule cannot):

```
kid:            roster name(s) | "" 
kid_source:     clue_title_names | clue_title_contradiction | clue_grade
                | clue_class | clue_typed_program | blank
date:           ISO | ""
date_span:      verified quote | ""
bucket:         today | tomorrow | later | undated
enrollment:     unique_kid | household_unlabeled | unmatched_hidden | keep
```

Rules:

- Persist stores this. Render prints it. Render may demote `kid` to `""`.
  Render may not write a new name.
- Dedup may collapse two rows. It may not revive a name the door blanked,
  and it may not fold unlabeled into a dismissed named twin
  (`DEDUP_SCOPE_ASYMMETRY_GUARD` is that floor — still off, still not flipped
  here).
- Judge / topic-rematch may hide unmatched adult/catalog recoverably. They
  may not hide unlabeled **enrolled** content.

---

## 6. Writer table (first artifact, before behavior change)

`docs/PIPELINE_PRECEDENCE.md` — kid + date + enrollment only. One table.

For each writer, in runtime order:

| Writer | File | Invent kid? | Blank kid? | Hide row? | Change date? | Change bucket? |

Must include at least:

- Parser promoters: school routing, title-name, school promotion, sender
  history, activity routing, shared-camp fanout, family-as-catch-all,
  title-kid override, clue attribution, evidence stamp
- Persist: `add_pending_event`, `add_action_item` (all dedup stages)
- Post-persist: judge sweep, topic-rematch, grade-mismatch, membership-org,
  civic, LUP
- Render: `_v2_resolve_pill`, enrollment fill, blank-attribution,
  adult-guess unlabel, Today/Tomorrow bucketing, General School block

A test greps that every function in that table still exists (so the table
cannot rot). Completeness of the *list* is a review item: if a later writer
is missing, the door is fake.

No behavior change in that PR.

---

## 7. Build sequence (all flags stay off)

Each step is its own PR. Do not combine. Do not flip.

### PR 0 — this file (this branch)

Review and perfect the contract. No code.

### PR 1 — writer table

`docs/PIPELINE_PRECEDENCE.md` + the grep test. Kid + date + enrollment
writers only.

### PR 2 — door semantics: unique clue or blank

Still behind `CLUE_ATTRIBUTION_ENABLED`, default off.

- No unique clue → blank, even if a sibling is already stuck.
- Walk `events`, `action_items`, `schedule_changes`, `items_to_bring`.
- Fold `TITLE_ROSTER_CONTRADICTION` into this module (call it from the door;
  do not leave two last writers). Do not delete the old flag until a later
  sunset; OFF remains byte-identical for the old flag.
- Render: `_v2_resolve_pill` must not invent a name the door blanked. Demote
  is allowed.
- Golden tests are **classes**, not customers: two-named headline vs stuck
  sibling; unique grade band; two kids in the band → blank; shared school →
  blank; single named headline not stolen by grade band; parent-typed
  program unique vs household-inferred camp (inferred cannot pick a child).

Do **not** add sender-history as a clue. Do **not** add class/division
matchers until PR 2 holds on those goldens.

### PR 3 — date: past range cannot be Today/Tomorrow; glue uses span

Do not invent a new date filter. Compose `date_span_admission` +
`date_in_source` + existing `TEXT_DATE_AUTHORITY`.

- If a verified span’s date (or range) is in the past relative to send day
  in the parent’s timezone, the row cannot bucket Today or Tomorrow. It is
  stale catalog or already-happened copy. Still shown if it is otherwise
  real, or Hidden recoverably if it is dead catalog — review picks which;
  silent drop is forbidden.
- If there is no verified span, do not fall back to whole-body for
  bucketing. Undated, shown, not under Today/Tomorrow.
- Glue fixture: two dates in one email, item A must not take item B’s date.
- No tray in this PR.

Shadow-only until Alix flips, same as today. This PR adds the **bucket**
behavior behind a default-off flag (reuse `DATE_SPAN_ADMISSION_SHADOW`
until review names a better one; do not mint a flag without a sunset).

### PR 4 — unlabeled enrolled stays visible

Tests, then the smallest pin:

- Topic-rematch / judge: unlabeled + enrolled program or parent-typed camp
  → keep.
- Unlabeled + adult/unmatched catalog → may hide recoverably.
- Grade-mismatch does not drop blank.

Default off. Pin before any clue-door flip, because blanking increases the
unlabeled population.

### PR 5 — “this family” via stored enrollment (no new hide list)

Reuse `enrollment_attribution` + existing recoverable-hide reasons.

- Unique parent-typed match → keep + pill (the door already did this if PR 2
  includes typed program).
- Unmatched catalog/adult → Hidden `family_noise` / civic / membership-org,
  recoverable.
- No per-address title strings. If a fixture needs a new *class* (adult
  synagogue social, unenrolled camp packet), it goes through those modules
  or we delete a rule to add one (moratorium).

Review may cut this PR and leave “this family” on the existing filters.
That is allowed. Shipping PR 2+3+4 without PR 5 is still a real quality
step. Shipping PR 5 as title substrings is not.

### PR 6 — measure on delivered mail

Wire the soak to `resend_grader` (already the non-circular instrument).

Score, on consented accounts:

- WRONG_KID (named pill that is not a unique clue in this item)
- WRONG_DATE / wrong bucket (Today/Tomorrow vs this item’s sentence)
- Silent loss (in demand corpus, not in HTML, not Hidden)
- Enrolled unlabeled still shown (success, not a miss)
- Solo-row coverage per kid (diagnostic; not a flip gate)

Do not hand-run a sim in the Monday 01:00–03:00 ET slot. Do not quote a
simulator number as the scoreboard.

A dry-run of the door over **stored** rows for the soak accounts is part of
measurement. The flag only runs on a new parse; render reads the DB. Without
this dry-run, the soak is fake. Execute (rewrite stored pills) is a founder
call, not this PR.

---

## 8. Flags — do not flip

**This plan ships code dark. Alix flips later, one at a time, when she is
ready. An env-var save restarts the web service. That counts as a deploy.**

Do not flip in this PR, after merge, or “to see.”

Already-built flags this plan **uses but does not turn on**:

1. `DEDUP_SCOPE_ASYMMETRY_GUARD`
2. `SHARED_PROGRAM_CONTEXT`
3. `PROMOTION_RESPECTS_ABSTENTION`
4. `CLUE_ATTRIBUTION_ENABLED` (after PR 2 changes its semantics)
5. Date-span / resolver shadows (`DATE_SPAN_ADMISSION_SHADOW`,
   `DATE_RESOLVER_SHADOW`, `DATE_SPAN_EXTRACTION_ENABLED`)
6. Render blank-pill flags (`BLANK_ATTRIBUTION_ENABLED` and children)

When Alix is ready, later, the documented safety order for (1)–(3) still
holds, then (4). Not eight flags in one change. Not before the soak in PR 6
has a number.

Sunset (required for any new flag this work adds): retire once ON two clean
weeks on consented delivered-mail with WRONG_KID and wrong-bucket flat, and
no rise in silent loss, then make the door unconditional.

---

## 9. Out of scope (named so they do not sneak in)

- Drawer cleanup / per-address title hides (already done).
- Sender-kid auto-bindings / clue 5 (prior email from this sender named a
  kid).
- New scanner tier, keyword list, or NORY-style matcher.
- Replacing the rule tower with the judge.
- Shared-program fan-out to every attending kid (own Roadmap row; prompt
  flag already exists, still off).
- Filling empty rosters. Empty roster is why we guess; this plan uses a
  filled roster plus this item.
- Capture / “why does this kid have no solo rows.” Measure it; do not
  “fix” it with a pill.
- Listing Hidden titles in the email footer (the playbook is right: almost
  nobody clicks. Still a follow-up, not this sequence).
- Brand (cream vs white).
- Dedup of duplicate playdates as its own project.
- CRM, Postgres, flag flips.

---

## 10. Open questions for review (do not code around these)

1. **Stale catalog:** shown undated, or Hidden recoverably? Silent drop is
   not on the table.
2. **No verified span:** undated-shown (this plan) vs confirm/ask tray
   (Convergence Phase 3). Tray is a later PR if we want it.
3. **PR 5 (“this family”) in this sequence or after the kid+date door is
   real?** Recommendation: after PR 2–4, as its own review, so we do not
   smuggle a catalog filter.
4. **Soak set:** consented weekly-number accounts, not a two-email allowlist
   in code.
5. **Fold `TITLE_ROSTER_CONTRADICTION` in PR 2, or leave it until sunset of
   `CLUE_ATTRIBUTION_ENABLED`?** Recommendation: call the door from one
   place in PR 2; keep the old flag as a no-op alias until sunset.

---

## 11. Done looks like (after code PRs + a later flip Alix orders)

A parent can trust:

- If a pill is on a row, a unique clue in **this item** put it there.
- If a date is on a row under Today or Tomorrow, **this item’s sentence**
  had that date and it is not already in the past.
- If we are unsure, the row is still there with no pill.
- Adjacent unenrolled / adult catalog is not in the body, or is Hidden
  recoverably — via existing classes, not a name list.

The scoreboard is `resend_grader` on consented accounts. Unmeasured if it
cannot run. We do not quote a proxy.

Until Alix flips: all of the above is dark, tests green, production bytes
unchanged.
