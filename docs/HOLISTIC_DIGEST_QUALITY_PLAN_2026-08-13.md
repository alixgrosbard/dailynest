# Holistic digest quality — plan for review

**Status:** draft, incorporating the founder correction of 2026-08-13
evening: teacher memory is part of the kid door, and junk / adult rows
have to leave the body. This PR now also tightens the **existing**
modules that already own those jobs. **Do not flip any flag in this PR
or from this session.**

**Not accepted yet.** Confirm §12, then the charter is accepted.

This does **not** replace `docs/GO_FORWARD_2026-08.md` or
`docs/CONVERGENCE_PLAN.md`. Those still govern company order of work and the
rule moratorium.

The older session brief
`docs/handoffs/SESSION_BRIEF_CLUE_AND_QUALITY_2026-08-13.md` is the
same-day scaffold. This file supersedes it for what to build. Drawer cleanup
is done and out of scope here.

**Live flag state was not verified.** This environment has no `ADMIN_KEY`.
`GET https://dailynest.io/admin/flags` without a key returns **404**
(fail-closed). Live `/health` commit at write time: `9cac904ee35a`. Code
defaults are **not** prod values. Every “on / off” in this file is a *code
default* or a *planned action*. Confirm at `/admin/flags?key=…` before
asserting or flipping anything.

**What the CTO/CPO review changed (so the diff is legible):**

- §1: WRONG_KID is already built, roster-aware, and wired to the weekly-number
  cron. The baseline is an **ops action**, not a PR. Old PRs 1–2 collapsed.
  Open question 6 rewritten: use what exists; Amendment A1 is calibration.
- §3: persistence uses Alembic revision **0031**, template
  `migrations/versions/0027_keep_stamp_provenance.py`. Door provenance is a
  **new column**, not `attribution_evidence`. Namespace away from
  `kid_profiles.last_resolution_source`.
- §5: all seven open questions answered by the founder; locked below.
- §12: one retirement table. Blocking for acceptance.

Also folded: invert “build dark, maybe flip later” into get-the-number →
flip already-finished bug-fix floors (after live confirm) → then build the
door against a baseline; name `UNDATED_EVENT_PERSIST`; cost ceiling;
parent-facing blank story; regression-check SQL; SMS as a writer; sitting
sizes.

---

## 0. Plain English

A parent trusts the briefing when three things are true on the email she
opened, for every family:

1. **This is her kids’ life.** Not the school’s adult catalog, not a program
   nobody in the house attends.
2. **If a row has a kid’s name, a unique clue in that item put it there.**
   Two kids fit → no name. A guessed sibling is the defect.
3. **If a row has a date, that item’s own sentence had it**, and it matches
   the section header. A leftover June week cannot sit under Today in August.

If we are unsure **which kid**, the row still shows, with no name. We
never delete a real kid row. Junk and adult rows hide recoverably
(Hidden footer, one tap back). That is not a new idea: civic,
family_noise, and membership-org already do it. This PR closes the
holes that let them leak.

Wrong is worse than unlabeled. Silent loss (never stored, never Hidden, never
recoverable) is the cardinal sin.

### What she sees when this lands

More rows will have **no kid name**. That is the product being honest, not
getting dumber. A blank pill means “this is on the briefing because it is
real; we will not guess which child.” The title still has to name the school,
camp, or program so she can place it (the grader already flags a bare
“Health form due” as `UNPLACEABLE`, which is a title problem, not a kid
problem). If a name that used to be there disappears, it was a guess. The
name that stays is one this email (or her roster, uniquely) supported.

---

## 1. What this is / is not

| This is | This is not |
|---|---|
| Fleet-wide contract | A two-customer patch |
| Run the instrument that already exists, then flip finished floors, then build the door against a number | Five more PRs of dark code and “do not flip” as the whole deliverable |
| Use WRONG_KID as already graded in `resend_grader.py` | A new WRONG_KID procedure, clue-helper circular re-run, or human sample as the primary scoreboard |
| Alembic 0031 (template 0027) + SQLite `_init_db` | “Inline in `database.py`, mirrored in `database_pg.py`” as the Postgres path |
| A new door-provenance column | Reusing `attribution_evidence` |

Soak households are how we *prove* the class. They are not who the code is
for.

---

## 2. The three claims, as engineering properties

### 2.1 Kid — unique clue in **this item**, or blank

In this order:

1. The headline names 2+ registered kids → those kids. A sibling who is
   **not** in the headline is replaced, never kept.
2. The headline names exactly one registered kid → that kid. Grade-band must
   not steal it.
3. No name in the headline, but a grade / class / division / **parent-typed**
   camp or program in **this item** uniquely identifies one roster kid → that
   kid.
4. Still nothing, but a prior **quote** from this same full sender address
   (salutation / class / grade only) uniquely identifies one roster kid →
   that kid. This is Teacher X: today’s field trip names no grade; the
   June welcome said “Dear Pre-K Parents.” Same picnic clue, later
   envelope. **Not** a vote. **Not** the sender-binding aggregator.
   **Not** the school domain. One clean email is enough. Two kids ever
   quoted by this address → blank. Quote dies on August 1 of last year,
   or when the roster grade no longer matches.
5. Two kids fit, or none do → **blank.** Including when a sibling is
   already stuck on the row.

Shared school is not a clue. Inbox-inferred household camps are not a clue.
A `kid_name` co-occurrence vote is not a clue.

Label semantics:

- A door-blank is the abstention marker the rest of the pipeline already
  reads. A later `setdefault` must not turn it into a positive `Family`
  claim.
- A parser-asserted genuine `Family` (a whole-household statement) is
  information. The door does not clobber it unless a unique clue names kids.
- A door-blank where the model **did** name a kid must not read as model
  abstention (`stamp_attribution_provenance` stays truthful).
- Comma-multi labels (`Charlie,Louie`) are produced by rule 1 on purpose.
  How they render (`HEADLINE_COMMA_FIX_ENABLED` — **code default OFF; live
  state unverified**) and how `_kid_scope_set` treats them belong in the
  door PR’s tests.

### 2.2 Date — this item’s sentence, and not a dead week under Today

| Subclass | What the door does |
|---|---|
| Glue (date belongs to another sentence) | Verified `date_span` that is a real substring of the body and names this item |
| Stale catalog (span is real and already ended) | Range **end** in the past → cannot bucket Today or Tomorrow. **Shown undated** (locked, §11.1). Not Hidden. Not a new “past context” surface. |
| Header implies a date the row doesn’t have | No invented date. Shown undated, not under Today/Tomorrow |

Edges that must be in the goldens:

- **Multi-day range spanning today:** past-ness keys on the range **end**.
- **Short real spans** (“Friday”, “Aug 13”) fail
  `date_span_admission.verify_span` (`_MIN_SPAN_LEN = 8`). No-verified-span
  → undated-shown, **gated on the demotion metric first** (locked, §11.2).
  If baseline shows this would demote more than ~10% of currently-correct
  Today rows, **lower the constant before the rule ships**.
- Past-ness is computed at **render day** in the parent’s timezone. What
  persists is the resolved date and the span-verified bit, never the bucket.

No whole-body fallback for bucketing. No new tray in this sequence.

Residue counted, not fixed here: stale copy inside folded lines
(“phone calls on August 9” under a row dated Aug 13).

### 2.3 This family — junk and adult rows leave the body

Founder lock, 2026-08-13 evening: this is not a later PR and not a new
matcher. Review the filters we already have and close the holes.

What was leaking, and why:

- `apply_family_noise_guard` only judged Family / Unknown / Both. A
  rooftop on Eddie or a webinar on Millie was **immune**. Festival
  already bypassed that gate; adult-life and unenrolled-vendor now do
  the same.
- The camp-title KEEP fence treated NORY as camp, so an unenrolled
  catalog week stayed. Hide only when the household roster does not
  list that vendor.
- Civic did not match “Mayoral Candidate” / “Meet … candidate”
  (Skerritt on Eddie). The words are now in `civic_content.py`.
- `catalog_hide_reason` stays as the Meg/Becky retro list. It is **not**
  deleted. Fleet path is the existing filters.

Every hide is recoverable (`family_noise` or `adult_civic` → Hidden
footer). Challah Bake / Torah Taco / a 5th birthday stay. A household
that lists NORY on a kid keeps NORY.

Capture (mail never stored) is still a different job. Solo-row coverage
per kid stays a diagnostic.

### 2.4 Unlabeled must still show — and render must not re-guess

- Topic-rematch / judge: unlabeled + enrolled → keep.
- Grade-mismatch must not treat blank as drop.
- With render blank-pill flags at **code default OFF**,
  `_v2_resolve_pill` renders a blank as a **‘Family’ pill**. The door’s
  later flip depends on the `BLANK_ATTRIBUTION_ENABLED` family. Live state
  unverified — confirm at `/admin/flags` before that flip.
- Enrollment fill may fill a pre-door row. It may **not** name a row whose
  stored door source is `blank`.
- The General School block has its own pill path. Same rule.
- **Right-moment SMS** (`sms_moments.py`) consumes the same `child_name`
  and queued dates. A door that render honors and SMS does not is a door
  with a window beside it. SMS is in the writer table.

Named-pill rate going down is expected and tracked with a floor/alarm.

### 2.5 Silent loss already built, still dark: `UNDATED_EVENT_PERSIST`

An event whose date a guard stripped can render once under “Date to confirm”
and never persist — no `event_id`, no Hidden footer, never re-parsed.
**Code default OFF. Live state unverified.** This is textbook silent loss
and sits on this plan’s north star. It is named here so the retirement
table can turn it ON (after `/admin/flags` confirm) as a finished floor,
not as new R&D.

---

## 3. What already exists (do not rebuild)

All “default” values below are **code defaults**. Live state unverified.

| Piece | Where | What it already does | Gap vs this contract |
|---|---|---|---|
| WRONG_KID | `resend_grader.py:1244-1317`, `_BOTH_PASS_CLASSES` in `weekly_number.py` | Roster-aware; catch-all label used in place of blank is WRONG_KID; correctly-blank is not; unique roster inference is OK | Primary instrument. Amendment A1 human sample calibrates the grader, it is not the scoreboard. |
| Weekly number, resend basis | `WEEKLY_NUMBER_RESEND_GRADER_ENABLED`, chained to `WEEKLY_NUMBER_ENABLED` | Switches the Monday number from the retired simulator to delivered mail | Ops action: master on, resend-grader on, SEND off for the proving week. Confirm live first. |
| Headline 2+ names; unique grade band; teacher-memory quotes | `clue_attribution.py` | Last **parser** writer; `CLUE_ATTRIBUTION_ENABLED` | Blank-if-no-clue still later (PR B). Teacher memory is in the door now: address-keyed quotes, not the aggregator. |
| Title-roster contradiction | `TITLE_ROSTER_CONTRADICTION` | Parse-time Sawyer-class | Fold into the door; then delete (see §12). |
| Promoters | `claude_parser.py` `_enforce_*` | Stick a kid on Family/Unknown | Run before the clue hook. Sender-history **promoter** is still not the door. Teacher memory reads raw `sender_kid_signals` quotes via `list_sender_kid_quotes`. |
| Promotion gate | `PROMOTION_RESPECTS_ABSTENTION` | Stop restick after model Unknown | Stays in the stack. |
| Parent-typed camp in the prompt | `SHARED_PROGRAM_CONTEXT` | Prompt-only | Does not persist a pill. |
| Dedup silent-loss floor | `DEDUP_SCOPE_ASYMMETRY_GUARD` | Don’t fold unlabeled into a **dismissed** named twin | Visible named twin still absorbs a blanked re-arrival (§5). |
| Undated persist | `UNDATED_EVENT_PERSIST` | Persist stripped-date events so they can recover | Finished floor. Dark. Name it; flip after live confirm (§12). |
| Date span | `date_span_admission.py` | Shadow; fail-open; `_MIN_SPAN_LEN = 8` | Span persisted nowhere. |
| Render pill | `digest_sender._v2_resolve_pill` | Legacy path: blank → ‘Family’ | Render must not invent. |
| Profile provenance | `kid_profiles.last_resolution_source` (Alembic 0009) | How a **profile signal’s** kid was resolved | **Not** digest-row provenance. Door column must not reuse this name. |
| Keep-stamp provenance | Alembic **0027** | `user_unhidden_source` on events + actions; NULL = pre-column, read as user | **Template for the door-column migration (0031).** |

`docs/PIPELINE_PRECEDENCE.md` does not exist. This work writes the kid +
date slice.

Do not wire the sender-kid binding aggregator. Teacher memory never
calls it.

**Moratorium:** no new scanner tier. Adult / junk work is edits to
`family_filters`, `civic_content`, and the existing clue door. Date-bucket
PR D still owes its own deletion when that PR is written — not
`catalog_hide_reason` (kept).

---

## 4. Why the current clue door is not the contract yet

On `main` (`CLUE_ATTRIBUTION_ENABLED` code default OFF; live unverified):

1. **Blank-if-no-clue is now in the door** (this branch). No unique clue →
   unlabeled, including a stuck sibling. Genuine Family stays. Still dark
   behind `CLUE_ATTRIBUTION_ENABLED`.
2. **Parser-last ≠ product-last.** Persist/dedup/judge/render (and SMS) all
   write after the parser hook.
3. **The door’s decision does not survive onto the digest row.**
   `_set_kid` writes `kid_resolution_source` on the in-memory dict; persist
   of that string goes to `kid_profiles.last_resolution_source` (a different
   object, a different vocabulary: `kid_named`, `sender_binding`,
   `title_explicit`, …). The digest row has no door-provenance column.
   “The decision dies at persist” is true for the **row she sees** and false
   for the **word**. Two vocabularies sharing a name is a bug factory. The
   digest column must be a new name (see §5).
4. **Kinds.** `apply_to_parsed` now walks all four lists; `_headline`
   reads `item`. Blank-if-no-clue is still the remaining gap.
5. **Date span is shadow, fail-open, persisted nowhere.**

---

## 5. One decision, printed as-is

Stored on the **digest row** (new columns; see §8 PR C):

```
kid:              roster name(s) | ""
door_kid_source:  clue_title_names | clue_title_contradiction | clue_grade
                  | clue_class | clue_typed_program | clue_sender_memory
                  | blank
                  (NOT kid_resolution_source — that name is taken by
                   kid_profiles.last_resolution_source)
date_resolved:    ISO | ""
date_span_ok:     1 | 0
```

`bucket` is **not stored**. Computed at render from (resolved date, render
day, parent timezone).

**New column, full stop.** Do not reuse `attribution_evidence`. 0027 exists
because two writers sharing a column destroyed the distinction permanently
(1,049 events + 697 actions across 47 accounts in three seconds). That
column already laundered a wrong sibling into `enrolled_program`. Do not
re-run the experiment.

**Postgres path:** Alembic revision **0031**, `Revises: 0030`
(`0030_onboarding_completed_at`). Template:
`migrations/versions/0027_keep_stamp_provenance.py` +
`migrations/sql/0027_keep_stamp_provenance.sql`. Read 0027’s docstring
first — two revisions sharing an id leaves two heads and
`alembic upgrade head` cannot resolve. SQLite still gets the house
`try/except ALTER` in `_init_db()`. Additive + nullable. NULL = written
before the column existed.

**Dedup, locked (§11.5):** extend the fold so a blanked re-arrival does not
re-confirm a promoter-guessed **visible** survivor. This is the riskiest
change in the charter: it is the only one that **removes a name a parent
can already see**. Own flag, own metric, own sunset. The existing
`DEDUP_SCOPE_ASYMMETRY_GUARD` remains the dismissed-twin silent-loss floor
and is a different switch.

**Stored rows, locked (§11.7):** dry-run diff, then execute. The execute
pass **must stamp itself as a machine write** (0027’s lesson). An unstamped
remediation sweep makes the flip’s effect indistinguishable from organic
change.

---

## 6. Writer table (first code artifact)

`docs/PIPELINE_PRECEDENCE.md` — kid + date only.

| Writer | File | Invent kid? | Blank kid? | Hide row? | Change date? | Change bucket? |

Must include: parser promoters (school, title-name, school promotion,
sender history, activity, shared-camp, family-as-catch-all, title-kid
override, clue, evidence stamp); persist (`add_pending_event`,
`add_action_item`, all dedup stages); post-persist (judge, topic-rematch,
grade-mismatch, membership-org, civic, LUP); render (`_v2_resolve_pill`,
enrollment fill, blank-attribution, adult-guess unlabel, bucketing,
General School, **subject/hero builder**); **right-moment SMS**
(`sms_moments.py`).

A test greps that every named function still exists. Completeness of the
list is a review item.

No behavior change in that PR. **One sitting.**

---

## 7. Sequence (all new flags stay off until §12)

The disease is built ≠ shipped. This charter is not five more dark PRs.

### Step 0 — this file (this branch)

Review. Confirm §12. Then accepted. No product code.

### Step 1 — ops, not a PR (~1 hour)

**Run the instrument that exists.** WRONG_KID is already a first-class
class in both grader passes, deduped via `_BOTH_PASS_CLASSES`, stored as
`wrong_kid` on the snapshot, rendered in the founder report, and switched
on by `WEEKLY_NUMBER_RESEND_GRADER_ENABLED`.

After confirming live state at `/admin/flags`:

1. Record `/health` SHA.
2. `WEEKLY_NUMBER_ENABLED=1`
3. `WEEKLY_NUMBER_RESEND_GRADER_ENABLED=1`
4. `WEEKLY_NUMBER_SEND_ENABLED` **unset / off** (proving week; read
   `/admin/weekly-number/run?status=1`)
5. Record `/health` SHA again. If it moved, that env-var save shipped
   extra code. Stop.

An env-var save restarts the web service and counts as a deploy. Hand-run
`/admin/weekly-number/run` is fine outside Monday 01:00–03:00 ET. The
cron itself is Monday 05:30 UTC.

Do not hand-run a sim in the Monday 01:00–03:00 ET slot.

**Quotable floor, locked (§11.4):** this scoreboard inherits
`weekly_number.MIN_POOLED_IDEAL_ITEMS = 20`. Below that, print NOT
QUOTABLE. Do not publish an unquotable number and argue over it.

**Cost ceiling:** the weekly-number module already estimates ~$3–5 per
account-run at cap 400, ~$9–15/week for three consented accounts, from
`claude_calls` tokens. The proving-week report must print that estimate.
Ceiling for a proving week: **$50**. Stop and ask if the run would exceed
it. Amendment A1 human calibration is a small extra sample, not a second
full Opus pass over the fleet.

**Scoreboard cuts** (grader already owns WRONG_KID / WRONG_DATE; the rest
are added as recurrence-check SQL and/or report lines, not a new grader):

- WRONG_KID (existing)
- WRONG_DATE / wrong bucket
- Silent loss
- Enrolled unlabeled still shown
- Demotion metric (Today rows that would lose their bucket under the span
  rule — **gate for §11.2**)
- Duplicate-twin count
- Event/action hide asymmetry
- Hidden-footer count vs DB hides that morning
- Truncated-title count (class stays out of build scope)
- Solo-row coverage per kid (diagnostic)
- Named-pill rate with a floor/alarm
- Cost per graded account-week
- Overflow rule: a row only behind “Show N more” is *delivered-invisible*
  — wrong pill still counts as WRONG_KID; presence does not count as
  “shown” for silent-loss

**Regression checks (permanent, not a weekly essay):** duplicate twins,
footer-count conservation, and event/action hide asymmetry are
DB-observable. Each gets a `SELECT count(*) …` Recurrence check in the
Production Log when the matching code PR lands. `/admin/regression-checks`
already runs those.

### Step 2 — ops, not a PR (after Step 1 has a number; live confirm first)

Flip **already-finished, decision-free bug-fix floors**, one at a time,
only after `/admin/flags` shows they are actually off. Do **not** do this
from this session.

1. `HEADLINE_COMMA_FIX_ENABLED`
2. `QA_SELFCHECK_REPORTING_FIX`
3. `DEDUP_SCOPE_ASYMMETRY_GUARD`
4. `UNDATED_EVENT_PERSIST` (silent-loss floor on this north star)

See §12 for sunsets.

### Step 3 — code PRs, still dark, each one sitting, against the baseline

| PR | Job | Sitting size |
|---|---|---|
| **A** | Writer table (`PIPELINE_PRECEDENCE.md` + grep test) | **done on this branch** |
| **B** | Door semantics: unique clue or blank. Walk all four kinds; `_headline` reads `item`. Teacher memory (clue 4) is already in the module. Blank-if-no-clue + `TITLE_ROSTER_CONTRADICTION` no-op alias. | **done on this branch** |
| **C** | Persistence: Alembic **0031** (template 0027) + SQLite `_init_db`. Columns in §5. NULL = pre-column. | **done on this branch** |
| **D** | Date: past range-end cannot be Today/Tomorrow; glue uses span; no whole-body bucket fallback. New enforcement flag with its own name (not `DATE_SPAN_ADMISSION_SHADOW`). Demotion-metric gate from Step 1 before this ships. Own moratorium deletion — **not** `catalog_hide_reason`. | S |
| **E** | Unlabeled enrolled stays visible; render precedence pins (door-blank never prints Family); enrollment fill refuses `door_kid_source=blank`; General School + SMS honor the same rule. | **done on this branch** |
| **F** | Dedup revive (locked §11.5): blanked incoming does not re-confirm a visible promoter-guessed survivor. **Own flag. Own metric. Own sunset.** Riskiest change in the charter. | S |

**Not cut:** junk / adult (2.3). Shipped in this PR as improvements to
the existing filters. Still dark behind the flags those modules already
use (`FAMILY_NOISE_FILTER` default ON in code, `CIVIC_CONTENT_FILTER`
default OFF — live unverified, do not flip from here).

After the dark PRs, before any door flip: re-run Step 1 (bytes must not
have moved). Stored-row dry-run diff per §5, then founder-approved
execute that stamps `machine`.

Anything that cannot finish in one sitting is cut or split. That is how
the flag count reached 209.

---

## 8. Flags — do not flip from this PR

An env-var save restarts the web service. That counts as a deploy.

This session flips **nothing**. Step 1–2 are later ops, after Alix accepts
§12 and after `/admin/flags` is read for real.

The ordered ON list, the OFF/delete list, and the never-retires list are
**one table in §12**. Not sunset prose scattered per flag.

---

## 9. Out of scope

- Drawer cleanup execute on prod (`/admin/clue-cleanup`). Different session.
- Sender-kid **auto-binding aggregator** (votes). Teacher memory quotes
  are in the door.
- New scanner tier. NORY is a vendor token on the existing family_noise
  path, gated on the household roster.
- Replacing the rule tower with the judge.
- Shared-program fan-out (own Roadmap row).
- Filling empty rosters.
- Capture / “why does this kid have no solo rows.”
- Duplicate **collapse as a build** (twins are **counted** in Step 1).
- Stale sublines (counted).
- Truncated titles (`AUTOFIX_TRUNCATION_HARD_ONLY` owns the class).
- Hidden-footer redesign (conservation **count** is in Step 1).
- Brand, CRM, Postgres cutover, flag flips from this session.

---

## 10. CI on this branch

Both `pytest` runs on the previous charter commit were **cancelled** and
`mergeable_state` was `unstable`. This is a docs-only PR. Cancelled checks
must not be read as “the suite is broken on this branch,” and they also
must not be ignored as if green. A docs-only PR should show skipped or
passing docs-irrelevant CI, not cancelled. Whoever merges confirms the
cancellation is infrastructure, not a red suite on `main`.

---

## 11. Open questions — answered (founder, CTO/CPO review §5)

These are locked. Do not re-open in a code PR.

1. **Stale catalog → shown undated.** Not Hidden (wrong direction while the
   footer miscounts). Not “past context” (new render surface).
2. **No verified span → undated-shown, gated on the demotion metric first.**
   If baseline would demote more than ~10% of currently-correct Today rows,
   lower `_MIN_SPAN_LEN` **before** the rule ships.
3. **“This family” → not cut.** Improve the existing civic / family_noise
   / catalog path so junk and adult leave the body. Do not add a new
   scanner tier.
4. **Soak set → consented accounts**, inheriting
   `MIN_POOLED_IDEAL_ITEMS = 20`. Unquotable stays unquotable.
5. **Dedup revive → extend the fold.** Own flag, own metric, own sunset.
   Riskiest change here: it removes a name a parent can already see.
6. **WRONG_KID → neither of the two options the charter offered.** Use the
   grader that already exists (`resend_grader.py` both passes, roster-aware,
   catch-all-as-WRONG_KID, wired to the weekly-number cron). Amendment A1’s
   blind human sample is **periodic calibration of the grader**, not the
   primary instrument.
7. **Stored rows → dry-run diff, then execute, and the execute pass stamps
   itself as a machine write.** 0027’s lesson. No unstamped sweep.

---

## 12. Retirement table (blocking for acceptance)

One list. Flag name, planned action, trigger, who confirms. **Live state
in this environment: unverified.** Code default is listed so nobody
confuses it with prod.

Confirm every row at `/admin/flags?key=…` before acting. Who confirms
every flip: **Alix**. Who confirms the live row before anyone types an
env var: the engineer sitting at `/admin/flags`.

### Turn ON (this order)

| Flag | Code default | Live (this env) | Trigger | Then |
|---|---|---|---|---|
| `WEEKLY_NUMBER_ENABLED` | OFF | unverified | Charter accepted; quiet window; not a send pile | Step 1 proving week |
| `WEEKLY_NUMBER_RESEND_GRADER_ENABLED` | OFF (chained to master) | unverified | Same moment as master, so the basis is delivered mail | Step 1 |
| `WEEKLY_NUMBER_SEND_ENABLED` | OFF (chained) | unverified | **Leave off** for the proving week | Read `?status=1` |
| `HEADLINE_COMMA_FIX_ENABLED` | OFF | unverified | Step 1 has a quotable-or-honestly-unquotable number; `/admin/flags` shows this is off | One flip, watch 48h |
| `QA_SELFCHECK_REPORTING_FIX` | OFF | unverified | After comma-fix 48h clean | One flip |
| `DEDUP_SCOPE_ASYMMETRY_GUARD` | OFF | unverified | After selfcheck 48h clean. Must precede any de-promotion. | One flip |
| `UNDATED_EVENT_PERSIST` | OFF | unverified | After the dismissed-dedup floor is on | One flip; silent-loss floor |
| `BLANK_ATTRIBUTION_ENABLED` family | OFF (chained internally) | unverified | Dark PRs B–E merged; stored-row dry-run reviewed; render blank path required so a door-blank does not print Family | One flip of the family, not piecemeal, after `/admin/flags` |
| `CLUE_ATTRIBUTION_ENABLED` | OFF | unverified | Blank-pill render path is on (or confirmed already on in prod); PR B goldens green; dry-run diff in hand | One flip |
| New date-bucket enforcement flag (name at PR D; **not** `DATE_SPAN_ADMISSION_SHADOW`) | OFF (does not exist yet) | n/a | Demotion metric from Step 1 ≤ ~10% (or `_MIN_SPAN_LEN` already lowered); PR D merged | One flip |
| Dedup-revive flag (name at PR F) | OFF (does not exist yet) | n/a | Door on; own metric panel in the next weekly number | One flip. Riskiest. |

### Turn OFF / delete (when)

| Thing | When | Who confirms |
|---|---|---|
| `TITLE_ROSTER_CONTRADICTION` | PR B folds it into the door as a no-op alias. Delete the flag after `CLUE_ATTRIBUTION_ENABLED` has been on two clean weeks. | Alix, after the two-week read |
| `clue_attribution.catalog_hide_reason` + its tests | **Kept.** Meg/Becky retro list. Fleet junk uses family_noise / civic. | — |
| Whole-body fallback for **bucketing** | Retired in PR D when the span path is the only bucket input | Reviewer of PR D |
| `WEEKLY_NUMBER_RESEND_GRADER_ENABLED` **and** the `sim_september` branch inside `run_account` | Four consecutive **quotable** resend snapshots + founder approval (already in `weekly_number.py`’s docstring) | Alix |
| `HEADLINE_COMMA_FIX_ENABLED` | After two clean weeks ON: delete the flag, make the behavior default | Alix |
| `QA_SELFCHECK_REPORTING_FIX` | After two clean weeks ON: delete the flag, make the behavior default | Alix |
| `DEDUP_SCOPE_ASYMMETRY_GUARD` | After two clean weeks ON: delete the flag, make the behavior **unconditional** (correctness floor, not a kill switch we keep around) | Alix |
| `UNDATED_EVENT_PERSIST` | After two clean weeks ON: delete the flag, persist-undated becomes the only path | Alix |
| `CLUE_ATTRIBUTION_ENABLED` | After two clean weeks ON with WRONG_KID and named-pill alarm inside predicted band: delete, door is unconditional | Alix |
| Date-bucket enforcement flag | After two clean weeks ON with wrong-bucket flat and demotion metric inside band: delete, bucket rule unconditional | Alix |
| Dedup-revive flag | After two clean weeks ON with no rise in “a name I knew disappeared” reports: delete, fold is unconditional | Alix |

### Not in this sequence — state unchanged

Confirm at `/admin/flags` before reading the named-pill number. Do not
flip from this charter.

| Flag | Why it stays put |
|---|---|
| `SHARED_PROGRAM_CONTEXT` | Prompt-only camp roster. Changes how names get guessed. |
| `PROMOTION_RESPECTS_ABSTENTION` | Stops restick after model Unknown. Same. |

### Never retires

| Thing | Why |
|---|---|
| `WEEKLY_NUMBER_ENABLED` | Standing instrument. Off means unmeasured, which is an allowed honest state, not a sunset. |
| Consent boundary `weekly_number.CONSENTED_ACCOUNTS` | Hard boundary, not a flag. Widened only by founder edit of the frozenset. |
| `MIN_POOLED_IDEAL_ITEMS = 20` | A 1/1 must never read as health. |
| Rule moratorium (Convergence) | Still in force. A new guard still deletes one. |
| Machine-vs-user stamp on remediation writes (0027’s column + the execute pass in §11.7) | Without it, you cannot evaluate your own flip. Permanent. |

A plan that adds two flags and retires none is how the count reached 209.
This table names the offs. Confirm it and the charter is accepted.

---

## 13. Done looks like (after ops + dark PRs + later flips Alix orders)

A parent can trust:

- If a pill is on a row, a unique clue in **this item** put it there — and
  no later pass (promoter, visible-twin fold, render fill, SMS) re-guessed
  it.
- If a date is under Today or Tomorrow, **this item’s sentence** had it and
  the range has not already ended. Stale catalog is still on the page,
  undated.
- If we are unsure which kid, the row is still there with no pill —
  rendered blank, not as a ‘Family’ claim.
- Junk and adult rows are in the Hidden footer, not the body.

The scoreboard is the weekly number on the **resend** basis, consented
accounts, `MIN_POOLED_IDEAL_ITEMS = 20`, with a proving week that did not
email. Unmeasured if it cannot run. We do not quote a proxy.

Until Alix flips: production bytes unchanged by this PR.
