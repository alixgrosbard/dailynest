# Session brief — clue + quality (project 2)

**Superseded for what to build:**
`docs/HOLISTIC_DIGEST_QUALITY_PLAN_2026-08-13.md` (fleet-wide kid + date +
this-family door; flags stay off). Keep this file as the same-day scaffold
and the gold examples. Do not execute this brief as the build plan.

Paste this as the opening prompt. Today is 2026-08-13. Project 1
(Meg/Becky drawer cleanup) is a different PR/session. Do not mix them.

Read first: `docs/CONVERGENCE_PLAN.md`, then
`docs/reviews/DIGEST_READ_MEG_BECKY_2026-08-13.md`, then
`clue_attribution.py`. Rule moratorium is in force: no new scanner
tier/filter/guard unless you delete one.

## The parent-facing contract (this is the whole job)

A digest row is a small puzzle with two pieces. Both must come from
**this email**, not from a sibling, a leftover June date, or a shared
school domain.

1. **Kid.** Use a unique breadcrumb: the headline names registered
   kids; or the grade/class/division/camp on the roster uniquely
   identifies one child. Gold example: EC Welcome picnic says
   "Dear Pre-K and Kindergarten Families" and never "Lucie"; the
   calendar said "Possibly for: Lucie." If two kids fit, **no pill.**
   Wrong is worse than unlabeled.
2. **Date.** The date on the row is a date that appears in **this**
   item's own sentence, not a date glued on from another sentence in
   the same newsletter. Gold counterexample: ATP "Session 1 (6/24-6/28)"
   sitting under Today in mid-August.

Shared `ecfs.org` is not a unique clue. Do not wire the sender-kid
binding aggregator (that is how a mom's work contact gets bound to a
10-year-old).

## What already exists (do not rebuild)

| Piece | Where | State |
|---|---|---|
| Headline 2+ names, wrong sibling replaced | `clue_attribution.apply_to_item` | In PR #7, flag OFF |
| Unique grade band (picnic) | `clue_attribution.unique_kid_from_grade_band` | Same, flag OFF |
| Parser last-writer hook | `claude_parser.py` after title-kid override | Only runs if `CLUE_ATTRIBUTION_ENABLED` |
| Title-roster contradiction | `TITLE_ROSTER_CONTRADICTION` | Built, default OFF, parse-time only |
| Date span (quote the sentence) | `date_span_admission.py` | Shadow only (`DATE_SPAN_ADMISSION_SHADOW`) |
| Date in source | `date_provenance.date_in_source` | Advisory / allowlisted, not a hard admission gate fleet-wide |
| Weekly number + render manifest | `weekly_number.py`, `RENDER_MANIFEST_ENABLED` | Consent-scoped, default OFF |
| Cleanup of stored Meg/Becky rows | `/admin/clue-cleanup` | Project 1. Not this session. |

`PIPELINE_PRECEDENCE.md` does **not** exist. The convergence plan asked
for it. This session writes the kid+date slice of it, not the 40-tier
tower.

## What this session actually builds

Three properties, one door, one measurement. Not a pile of flags.

### A. One persist-time door for the kid pill

`clue_attribution` is the last writer. Promoters that run earlier
(`_enforce_school_promotion`, sender-history, activity routing) must
not restick Eddie after the door has said "Charlie,Louie" or "blank."
If a later pass can overwrite, the door is fake.

Finish clues that are still missing, in this order, each with a
golden test from the Meg/Becky read or the picnic:

1. Headline names (already in the module).
2. Grade band that uniquely identifies one roster kid (already).
3. Class / division if it uniquely identifies one kid.
4. Camp/program the **parent typed** on that kid (not inbox-inferred
   household camps — those cannot pick a child).
5. Prior email from the same sender that **named** a kid, only when
   that name is unique. Stop if two kids were ever named.

Do not add a NORY tier, a fencing guess, or a 40th-birthday matcher.
Those are catalog/adult questions, not kid-clue questions.

### B. Date from this item's sentence

The ATP-June-under-August-Today class is the date twin of Eddie-on-Sawyer.

Do not invent a new date filter. Prove whether `date_span_admission`
plus `date_in_source` already makes that class inexpressible on Meg
and Becky. If the span is real and the date is June, the row cannot
sit under Today in August. If today's flags cannot express that, the
gap is "span is shadow-only / whole-body still wins" — close **that**
gap. Do not add Tier 6.8.

Takajo "phone calls Aug 9" under Tomorrow Aug 13 is the same class
(two sentences glued).

### C. Unlabeled must still show

If we stop guessing, more rows will be unlabeled. That is the point.
The relevance judge must not then hide those rows for "no kid."
North star: a plausible kid item with no pill is kept; a guessed
wrong pill is the defect. Pin this with a test before flipping
`CLUE_ATTRIBUTION_ENABLED`.

### D. Measure, then flip

Consent-soak Meg + Becky only. Success is not "the HTML looks nicer."
Success is:

- WRONG_KID on the Sawyer class = 0 (Charlie+Louie headline, not Eddie)
- picnic-class grade band attributes the one matching kid
- shared-school newsletter does not pick a sibling
- ATP-June class is not under Today in August
- unlabeled fencing (real kid content, no name) still **shown**
- no rise in Hidden-footer recovers that mean "we hid her kid's thing"

Use the consented weekly-number / render-manifest path. Do not hand-run
a sim in the Monday 01:00–03:00 ET slot.

Flip `CLUE_ATTRIBUTION_ENABLED` only after that soak. Do not flip eight
other flags in the same change.

## Out of scope (named so they do not sneak in)

- Project 1 execute on prod (`/admin/clue-cleanup`). Different session.
- New catalog filters (NORY, Temple adult yoga, alumni Shabbat).
  Membership-org / civic / family_noise already exist. Moratorium.
- Becky digest cream vs `#FFFFFF` (brand, not extraction).
- Duplicate Millie playdates (dedup).
- Shared-program fan-out to every attending kid (own Roadmap row).
- Replacing the rule tower with the judge (own Roadmap row).
- Filling empty rosters (Alix's back-to-school email). Empty roster is
  why we guess; this session uses a **filled** roster plus this email.

## First hour

1. Re-read the picnic email vs Jack/Lucie roster. Re-read Sawyer.
2. Trace who currently writes `child` / `child_name` after
   `clue_attribution.apply_to_parsed`. List every later writer. That
   list is the door-is-fake checklist.
3. Trace why ATP 6/24 can render under Today in August. If
   `date_span_admission` would have stopped it in shadow, the work is
   to make that path admit/reject, not a new regex.
4. Write `docs/PIPELINE_PRECEDENCE.md` for **kid + date only** before
   adding code.

## Done looks like

A parent can trust: if a pill is on a row, a unique clue in **this**
email put it there; if a date is on a row, **this** item's sentence
had that date; if we are unsure, the row is still there with no pill.
Meg and Becky are the soak, not the whole fleet.
