# Holistic digest quality — plan for review

**Status:** draft, revised after an independent second-engineer review
(2026-08-13, same day). Docs only. No product code in this PR. **Do not flip
any flag.** We review and perfect this file, then a later session builds
behind flags that stay off until Alix says go.

This does **not** replace `docs/GO_FORWARD_2026-08.md` or
`docs/CONVERGENCE_PLAN.md`. Those still govern company order of work and the
rule moratorium. This file is the digest-quality charter: what “the briefing
is trustworthy” means for every family, and the smallest sequence that makes
that true.

The older session brief
`docs/handoffs/SESSION_BRIEF_CLUE_AND_QUALITY_2026-08-13.md` is the
two-piece (kid + date) scaffold from the same day. This file supersedes it
for what to build. Drawer cleanup is done and out of scope here.

**What the second review changed (so the diff is legible):** measurement
moved to the front (baseline before any semantic change, per GO_FORWARD §4
item 7); a persistence step was added (the door’s decision must survive to
render, and today it cannot); `bucket` was removed from the stored shape
(computing it at render is the fix, storing it manufactures staleness); the
dedup-revive rule was rewritten honestly; render precedence for door-blanks
was pinned; the scoreboard gained duplicates, twin-hide asymmetry, footer
conservation, an overflow rule, and a demotion metric; PR “this family” is
recommended cut from this sequence.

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
| One persist+render decision for kid and date | A new scanner tier, keyword list, or per-title hide list |
| Use what is already built, dark | Flip flags in this PR, or after merge, without Alix |
| Measure on the email Resend actually sent, **before** changing anything | A re-simulation of the pipeline |
| Fold duplicate last-writers, delete the per-address hide list | Clue 5 (“this sender once named a kid”) — that is the sender-kid aggregator in miniature |

Soak households (hard cases) are how we *prove* the class. They are not who
the code is for. If a change only fires for two addresses, it is a drawer
wipe. We already did that. Do not do it again.

---

## 2. The three claims, as engineering properties

A digest row is allowed to print a kid pill and a Today/Tomorrow bucket only
when all of the following hold. Otherwise it stays visible and honest (blank
pill and/or no date).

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

Label semantics the door must state (today they are ambiguous):

- A door-blank is written as the abstention marker the rest of the pipeline
  already reads (whatever `PROMOTION_RESPECTS_ABSTENTION` and the render
  blank-pill path treat as “no claim”), and must not be converted back into
  a positive `Family` claim by a later `setdefault`.
- A parser-asserted genuine `Family` (a whole-household statement) is
  information, not a guess. The door does not clobber it unless a unique
  clue names kids.
- A door-blank on an item where the model **did** name a kid must not read
  as model abstention to the promotion gate
  (`attribution_rules.model_abstained` and `stamp_attribution_provenance`
  stay truthful about the model’s word).
- Comma-multi labels (`Charlie,Louie`) are produced by rule 1 on purpose.
  The plan’s PR for the door must state how they render (the comma-jam fix
  `HEADLINE_COMMA_FIX_ENABLED` is itself still dark) and how dedup’s
  `_kid_scope_set` treats them.

### 2.2 Date — this item’s sentence, and not a dead week under Today

Three subclasses, one door:

| Subclass | Example shape | What the door does |
|---|---|---|
| Glue | Two sentences in one newsletter; the date belongs to the other sentence | Require a verified `date_span` that is a real substring of the body and names this item |
| Stale catalog | The span is real and is June; the row sits under Today in August | A range whose **end** is in the past cannot bucket Today or Tomorrow |
| Header implies a date the row doesn’t have | “No date” sitting under Today | No invented date. Row still shows, undated, not under Today/Tomorrow |

Edges that must be in the goldens, because each one is a way to eject a live
item (the cardinal-adjacent sin):

- **Multi-day range spanning today** (camp Aug 10–14 read on Aug 12): the
  past-ness test keys on the range **end**, never the start.
- **Short real spans** (“Friday”, “Aug 13”) fail
  `date_span_admission.verify_span`’s minimum length. Under “no verified
  span → not under Today/Tomorrow,” a real due-tomorrow item demotes to
  undated. That failure direction is acceptable, but it must be **measured
  at baseline first** (how many currently-correct Today rows would lose
  their bucket) and tracked as a demotion metric (Amendment A2 shape).
- **Past-ness is computed at render day in the parent’s timezone**, not at
  parse day. What persists is the resolved date and the span verification,
  never the verdict.

Fail-open on a missing span must not mean “use the whole email body” for
bucketing. That is how glue wins. If we cannot prove a date, the row is
**undated and shown**. A confirm/ask tray is Convergence Phase 3; this plan
does not ship a new tray. It also does not silently drop.

Known residue this door does **not** fix, counted separately on the
scoreboard: stale copy inside a row’s folded lines/description (“final phone
calls home on August 9” under a row dated Aug 13). The bucket becomes
honest; the contradicting subline can still render. Fixing sublines is a
follow-up, not this door.

### 2.3 This family — parent-typed enrollment, not a catalog regex

- Parent typed that camp / class / program on a kid → keep, and name that
  kid if unique.
- Household has the program, we don’t know who → keep, **no pill**.
- No enrollment match on catalog / adult mail → Hidden, recoverable, using
  filters that already exist (`family_noise`, civic, membership-org). No new
  per-title hide list. No new scanner tier.

**Recommended: cut this from the build sequence** (see §7 and open question
3). Reasons the second review added: widening the effective scope of
`family_noise` / membership-org hiding fleet-wide is a behavioral expansion
of a born-conservative, founder-allowlisted filter — a new guard in
everything but name, and the moratorium counts it. If it survives review, it
must name its offsetting deletion explicitly. Shipping the kid+date door
without it is still a real quality step.

Capture (mail that never entered the pipeline) is a different job. This plan
does not add scanner tiers. A coverage line on the scoreboard (solo rows per
kid) tells us when capture is the hole, so we do not call “wrong pills = 0”
quality.

### 2.4 Unlabeled must still show — and render must not re-guess

The judge prompt already says: unsure = no child. Downstream is what hides
blank rows, and render is what re-guesses them. Pins, before any flip:

- Topic-rematch F1 today: never hide a **registered** kid. Blanking a guessed
  sibling makes adult junk *more* hideable (good) and unlabeled enrolled
  programs *more* hideable (bad). Enrolled + unlabeled = keep.
- Grade-mismatch must not treat blank as drop.
- **Render precedence, stated per flag combination:** with the render
  blank-pill flags OFF, `digest_sender._v2_resolve_pill`’s legacy path
  renders a blank as a **‘Family’ pill** — so a door-blank on Raebo’s
  rooftop would still print a family claim. The door’s flip therefore
  depends on the blank-pill render path, and §8’s flip order must include
  the `BLANK_ATTRIBUTION_ENABLED` family, not just the parse-side flags.
- **Enrollment fill may not overwrite a door decision.** Render-time
  `enrollment_attribution.resolve_enrolled_kids` may fill a pre-door row
  (no stored door provenance). It may not name a row whose stored door
  source is `blank` — the door blanked it because two kids fit; a render
  fill that re-picks one is render inventing a name.
- The General School block is its own renderer with its own pill path. The
  demote-never-invent rule applies inside it too (the delivered evidence
  shows a kid pill rendering inside that block today).

Success is wrong pills down, and enrolled unlabeled rows still visible.
Named-pill rate going down is expected — and tracked with a floor/alarm on
the scoreboard, not just prose: a halving is a different event than the ~10%
the goldens predict, and the founder should see the number.

---

## 3. What already exists (do not rebuild)

All of these are default **OFF** unless noted. **None of them get flipped in
this work.** They are the inventory the door must compose, not a to-do list
to turn on.

| Piece | Where | What it already does | Gap vs this contract |
|---|---|---|---|
| Headline 2+ names; unique grade band | `clue_attribution.py` | Last **parser** writer; flag `CLUE_ATTRIBUTION_ENABLED` | Does **not** blank a stuck sibling when there is no unique clue. Only walks `events` + `action_items`; its `_headline` misses `items_to_bring`’s `item` field. |
| Title-roster contradiction | `TITLE_ROSTER_CONTRADICTION` | Parse-time Sawyer-class | Duplicate of clue headline rule. Fold into the door; do not run two last writers. |
| School / sender-history / activity promoters | `claude_parser.py` `_enforce_*` | Stick a kid on Family/Unknown | Run **before** the clue hook. Sender-history **is** clue 5. Do not add it to the door. |
| Promotion gate | `PROMOTION_RESPECTS_ABSTENTION` | Stop promoters resticking after the model said Unknown | Must stay in the stack; the door is not a substitute. |
| Parent-typed camp in the prompt | `SHARED_PROGRAM_CONTEXT` | Prompt-only roster of typed camps | Does not persist a pill; does not blank guesses. |
| Dedup silent-loss floor | `DEDUP_SCOPE_ASYMMETRY_GUARD` | Don’t fold unlabeled into a **dismissed** named twin | That is the whole guarantee. A **visible** named twin still absorbs a blanked re-arrival and keeps its name (see §5). |
| Date span quote | `date_span_admission.py` | Shadow; fail-open to whole-body | Fail-open **is** the glue hole. Span is persisted nowhere. |
| Date in source / resolver | `date_provenance.py`, `date_resolver.py` | Advisory / shadow | Not a hard Today/Tomorrow bucket gate. |
| Title vs assigned date | `TEXT_DATE_AUTHORITY` | Rewrite assigned date from the title | Inventory; don’t duplicate. |
| Render pill | `digest_sender._v2_resolve_pill` | The pill she actually sees | Legacy path renders blank as ‘Family’. Can demote inferred, fill from enrollment. A persist-time door that render re-guesses is fake. |
| Enrollment fill | `enrollment_attribution.resolve_enrolled_kids` | Render-time: Family/blank → named kid from stored enrollment | Fill is allowed on pre-door rows. It must not overwrite `door=blank` (§2.4). |
| Blank-if-unsure render | `BLANK_ATTRIBUTION_ENABLED`, `UNKNOWN_PILLLESS_ENFORCED`, `ADULT_GUESS_UNLABEL` | Printed pill chokepoint | Part of the flip order, not an afterthought (§8). |
| Truncation repair | `AUTOFIX_TRUNCATION_HARD_ONLY` (ON in Render) | Hard-evidence title repair | Truncated titles are out of this plan’s scope but counted on the scoreboard for free. |
| Delivered-mail grader | `resend_grader.py` | Grades the HTML Resend sent | This is the instrument. Weekly-number already has a `resend` basis. It does **not** yet compute WRONG_KID (see §7 PR 1). |
| Civic / membership-org / family_noise | existing modules | Recoverable hide | “Not this family” lives here if it survives review. Do not add title-substring hides. |

`docs/PIPELINE_PRECEDENCE.md` does **not** exist. Convergence asked for it.
This work writes the kid + date slice, not the 40-tier tower.

Do **not** wire the sender-kid binding aggregator.

**Deletion this plan owes the moratorium:**
`clue_attribution.catalog_hide_reason` — the Meg/Becky per-address
title-substring list living in the door’s own file. It was a one-time drawer
wipe; once the door’s semantics land, delete the function and its tests in
the same PR. That is the offsetting deletion for the date-bucket gate.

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
3. **The door’s decision does not survive persist.** `_set_kid` writes
   `_routing_source` / `kid_resolution_source` onto the in-memory dict and
   they die at `add_pending_event` / `add_action_item` — there is no door
   provenance column. Render cannot honor a decision it cannot see, and the
   scoreboard cannot cut by writer.
4. **Kinds are incomplete.** `apply_to_parsed` walks `events` and
   `action_items` only, and `_headline` does not read `items_to_bring`’s
   `item` field. Promoters still run on `schedule_changes` and
   `items_to_bring`. The General School block is a fourth renderer.
5. **Date span is shadow and fail-open, and persisted nowhere.** No span →
   whole-body path → glue and stale catalog still win, and render-time
   bucketing has nothing to read even when a span was verified at parse.

The first code change is not “add class/division matching.” It is: make the
door mean unique-clue-or-blank, make its decision survive to the bytes the
parent reads, for every row kind.

---

## 5. One decision, printed as-is

Target shape (names can move in review; the rule cannot):

```
kid:              roster name(s) | ""
kid_source:       clue_title_names | clue_title_contradiction | clue_grade
                  | clue_class | clue_typed_program | blank
date_resolved:    ISO | ""
date_span_ok:     1 | 0        (span verified against this item at parse)
```

`bucket` is **not stored**. It is a function of (resolved date, render day,
parent timezone) and is computed at render, always. Storing it manufactures
staleness — the class this plan exists to kill.

`kid_source` needs a home. `attribution_evidence` already exists as a column
with different semantics (the evidence classifier writes it, and it is the
field that laundered a wrong sibling into `enrolled_program` once already).
The build PR states whether door provenance rides a new column or a
namespaced value there — but it must be distinguishable from evidence
stamping, and it must exist in both `database.py` and `database_pg.py`
(measurement-parity rule, inline migration in `_init_db()`).

Rules:

- Persist stores this. Render prints it. Render may demote `kid` to `""`.
  Render may not write a new name — including enrollment fill over
  `kid_source=blank` (§2.4).
- **Dedup, stated honestly:** `DEDUP_SCOPE_ASYMMETRY_GUARD` blocks folding a
  generic-label row into a **dismissed** named twin (the silent-loss floor).
  It does **not** stop a **visible** named twin from absorbing a blanked
  re-arrival — the fold returns the existing row, and the old name survives.
  Because the standing defects re-arrive daily, dedup would revive the
  blanked name every day. The build PR must pick one, explicitly:
  (a) extend the fold so a blanked incoming row does not re-confirm the
  surviving row’s name (the survivor’s pill demotes to blank when the
  incoming twin abstained and the survivor’s own source was a promoter
  guess), or (b) accept visible-twin revival as a measured residue on the
  scoreboard. Recommendation: (a), because otherwise the flip visibly does
  nothing on exactly the anchor rows that justify it.
- Judge / topic-rematch may hide unmatched adult/catalog recoverably. They
  may not hide unlabeled **enrolled** content.

**Stored rows are a named flip-blocker, not a footnote.** The flag runs only
on new parses; render reads the DB; dedup refreshes the old rows daily. A
flip has no visible effect on the standing defects until a founder-approved
execute pass over stored rows (dry-run first), or the rows age out. The soak
plan must include that dry-run diff, and the flip decision must say which of
the two (execute or age-out) is the path.

---

## 6. Writer table (first code artifact, before behavior change)

`docs/PIPELINE_PRECEDENCE.md` — kid + date only. One table.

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
  adult-guess unlabel, Today/Tomorrow bucketing, the General School block,
  **and the subject/hero builder** — the subject line is the first thing a
  parent reads, it consumes the same rows, and a regression there is
  invisible without a row in this table.

A test greps that every function in that table still exists (so the table
cannot rot). The grep proves existence, not order or completeness —
completeness of the *list* is a review item: if a later writer is missing,
the door is fake.

No behavior change in that PR.

---

## 7. Build sequence (all flags stay off)

Each step is its own PR. Do not combine. Do not flip.

### PR 0 — this file (this branch)

Review and perfect the contract. No code.

### PR 1 — measurement baseline (moved to the front on second review)

Run `resend_grader` on the consented accounts **before any semantic
change**. GO_FORWARD §4 item 7 already mandates this number and freezes
digest R&D until it exists; building five PRs first would quietly contradict
the governing plan. Everything after this ships dark, so the baseline is
unconfounded, and the “before” in every flip decision is observed, not
reconstructed.

This PR also has to make WRONG_KID computable. Today `resend_grader.py`
grades recall/precision against a demand corpus; nothing evaluates clue
uniqueness. Two honest options — pick one in review:

- Teach the grader to run the clue/roster helpers over delivered rows
  (partially circular with the thing under test; acceptable if named), or
- WRONG_KID stays a human-graded blind sub-sample per Convergence Amendment
  A1, and the grader carries the sample protocol.

Scoreboard (all cuts, from delivered HTML + DB, per consented account):

- WRONG_KID (per the procedure above)
- Wrong bucket (Today/Tomorrow vs this item’s sentence; past-end ranges)
- Silent loss (in demand corpus, not in HTML, not Hidden)
- Enrolled unlabeled still shown (success, not a miss)
- **Demotion metric** (truly-dated rows that would lose Today/Tomorrow under
  the span rule — the Amendment A2 shape; measured at baseline so the
  `_MIN_SPAN_LEN` class is sized before the rule exists)
- **Duplicate-twin count** (same item, adjacent days or same day, body +
  overflow)
- **Event/action hide asymmetry** (one half of a linked pair hidden, the
  twin still rendered)
- **Hidden-footer conservation** (footer count vs DB hides that morning —
  “recoverable” is the load-bearing word in the north star and the footer
  demonstrably miscounts today)
- Truncated-title count (free; class stays out of scope)
- Solo-row coverage per kid (diagnostic; not a flip gate)
- Named-pill rate with a floor/alarm (§2.4)
- **Overflow rule, stated once:** a row rendered only behind “Show N more”
  counts as *delivered-invisible* — its wrong pill still counts as
  WRONG_KID, but its presence does not count as “shown” for the
  silent-loss test. The digest is read, not clicked.

Do not hand-run a sim in the Monday 01:00–03:00 ET slot. Do not quote a
simulator number as the scoreboard.

### PR 2 — writer table

`docs/PIPELINE_PRECEDENCE.md` + the grep test (§6). Kid + date writers
only. Can proceed in parallel with PR 1.

### PR 3 — door semantics: unique clue or blank

Still behind `CLUE_ATTRIBUTION_ENABLED`, default off.

- No unique clue → blank, even if a sibling is already stuck (§2.1 label
  semantics apply).
- Walk `events`, `action_items`, `schedule_changes`, `items_to_bring` — and
  extend `_headline` to read the `item` field, or the fourth kind silently
  no-ops.
- Fold `TITLE_ROSTER_CONTRADICTION` into this module (call it from the door;
  do not leave two last writers). Keep the old flag as a no-op alias until
  sunset; OFF remains byte-identical for the old flag.
- The dedup decision from §5 (extend the fold vs measured residue) lands
  here, with its own tests.
- Golden tests are **classes**, not customers: two-named headline vs stuck
  sibling; unique grade band; two kids in the band → blank; shared school →
  blank; single named headline not stolen by grade band; parent-typed
  program unique vs household-inferred camp (inferred cannot pick a child);
  comma-multi render + dedup scope; door-blank vs parser-asserted Family;
  door-blank not misread as model abstention.

Do **not** add sender-history as a clue. Do **not** add class/division
matchers until this PR holds on those goldens.

### PR 4 — persistence: the door’s decision survives to render

New columns (inline migration in `database.py:_init_db()`, mirrored in
`database_pg.py`): door provenance (`kid_source` per §5) and the date pair
(`date_resolved`, `date_span_ok`). `add_pending_event` / `add_action_item`
carry them; render reads them. No behavior change with flags off beyond
writing inert columns. Without this PR, §5 is unimplementable, PR 1’s
provenance cuts stay impossible, and PR 5’s render gate has nothing to read.

### PR 5 — date: past range cannot be Today/Tomorrow; glue uses span

Compose `date_span_admission` + `date_in_source` + existing
`TEXT_DATE_AUTHORITY`. Verification runs at parse (the body is in hand);
what persists is `date_resolved` + `date_span_ok` (PR 4); the bucket test
runs at render against render-day in the parent’s timezone.

- A verified span whose date/range **end** is in the past cannot bucket
  Today or Tomorrow. Still shown (undated or under its real past context) —
  review picks presentation; silent drop is forbidden.
- No verified span → no whole-body fallback for bucketing. Undated, shown.
- Glue fixture: two dates in one email, item A must not take item B’s date.
- Multi-day-range-spanning-today fixture (past start, live end → stays).
- No tray in this PR.

**Mint a new enforcement flag with its own name and sunset.** Do not reuse
`DATE_SPAN_ADMISSION_SHADOW` — a flag with SHADOW in its name that moves
rendered bytes is a `/admin/flags` legibility trap. Offsetting deletion for
the moratorium: `clue_attribution.catalog_hide_reason` (§3) plus the
retirement of the whole-body fallback for bucketing.

### PR 6 — unlabeled enrolled stays visible; render precedence pins

Tests, then the smallest pin:

- Topic-rematch / judge: unlabeled + enrolled program or parent-typed camp
  → keep.
- Unlabeled + adult/unmatched catalog → may hide recoverably.
- Grade-mismatch does not drop blank.
- Render: door-blank renders blank under every `BLANK_ATTRIBUTION` combo
  (never the legacy ‘Family’ pill); enrollment fill refuses
  `kid_source=blank`; the General School block obeys the same rule.

Default off. Pin before any clue-door flip, because blanking increases the
unlabeled population.

### PR 7 — “this family” via stored enrollment (recommended: cut, or defer)

If review keeps it: reuse `enrollment_attribution` + existing
recoverable-hide reasons; no per-address title strings; name the offsetting
deletion, because widening `family_noise`/membership-org’s effective scope
fleet-wide is a new guard in everything but name (§2.3). Shipping PRs 3–6
without this is still a real quality step. Shipping this as title substrings
is not.

### Soak (after the PRs, before any flip)

- Re-run the PR 1 scoreboard on consented accounts → the “after-dark”
  numbers (should equal baseline; dark code that moves bytes is a bug).
- **Stored-row dry-run diff**, output shape per row: current pill → door
  pill → render pill under each flag combination (door × blank-attribution),
  and current bucket → span-rule bucket. This is the flip evidence and the
  execute-pass proposal in one artifact. Execute is a founder call.

---

## 8. Flags — do not flip

**This plan ships code dark. Alix flips later, one at a time, when she is
ready. An env-var save restarts the web service. That counts as a deploy.**

Do not flip in this PR, after merge, or “to see.”

Flags this plan **uses but does not turn on**:

1. `DEDUP_SCOPE_ASYMMETRY_GUARD`
2. `SHARED_PROGRAM_CONTEXT`
3. `PROMOTION_RESPECTS_ABSTENTION`
4. `BLANK_ATTRIBUTION_ENABLED` family (the render blank path — part of the
   order, not an afterthought: without it a door-blank prints ‘Family’)
5. `CLUE_ATTRIBUTION_ENABLED` (after PR 3 changes its semantics)
6. The new date-bucket enforcement flag (PR 5)

When Alix is ready, later, the documented safety order for (1)–(3) still
holds, then (4), then (5), then (6) — one at a time, against the PR 1
scoreboard, with the stored-row question answered (§5). Not eight flags in
one change.

Sunset (required for any new flag this work adds): retire once ON two clean
weeks on consented delivered-mail with WRONG_KID and wrong-bucket flat, the
demotion metric within its predicted band, and no rise in silent loss, then
make the door unconditional.

---

## 9. Out of scope (named so they do not sneak in)

- Drawer cleanup / per-address title hides (already done — and
  `catalog_hide_reason` gets **deleted** in PR 5 as the moratorium offset).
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
- Duplicate collapse as a build project (twins are **counted** in PR 1;
  fixing dedup identity is its own charter).
- Stale copy inside folded sublines/descriptions (counted; not this door).
- Truncated titles (`AUTOFIX_TRUNCATION_HARD_ONLY` owns the class; counted
  for free).
- Listing Hidden titles in the email footer (almost nobody clicks; the
  footer-conservation *count* is in PR 1, the footer redesign is not).
- Brand (cream vs white).
- CRM, Postgres, flag flips.

---

## 10. Open questions for review (do not code around these)

1. **Stale catalog presentation:** shown undated, or shown under its real
   past context, or Hidden recoverably? Silent drop is not on the table.
2. **No verified span:** undated-shown (this plan) vs confirm/ask tray
   (Convergence Phase 3). Tray is a later PR if we want it.
3. **PR 7 (“this family”):** cut from this sequence (recommended), defer
   until the kid+date door is real, or keep with a named offsetting
   deletion?
4. **Soak set:** consented weekly-number accounts, not a two-email allowlist
   in code.
5. **Dedup revive (§5):** extend the fold so a blanked re-arrival does not
   re-confirm a promoter-guessed survivor (recommended), or accept and
   measure the residue?
6. **WRONG_KID procedure (PR 1):** clue-helper re-run (partially circular,
   named) or human-graded blind sample per Amendment A1?
7. **Stored rows:** after the flip, execute pass over stored rows (dry-run
   diff first, founder approves) or age-out? The flip shows nothing on the
   standing defects until one of these happens.

---

## 11. Done looks like (after code PRs + a later flip Alix orders)

A parent can trust:

- If a pill is on a row, a unique clue in **this item** put it there — and
  no later pass (promoter, dedup fold, render fill) re-guessed it.
- If a date is on a row under Today or Tomorrow, **this item’s sentence**
  had that date and its range has not already ended.
- If we are unsure, the row is still there with no pill — rendered blank,
  not as a ‘Family’ claim.
- Adjacent unenrolled / adult catalog is not in the body, or is Hidden
  recoverably — via existing classes, not a name list (if PR 7 survives
  review).

The scoreboard is `resend_grader` on consented accounts, with a baseline
taken **before** the first semantic change. Unmeasured if it cannot run. We
do not quote a proxy.

Until Alix flips: all of the above is dark, tests green, production bytes
unchanged.
