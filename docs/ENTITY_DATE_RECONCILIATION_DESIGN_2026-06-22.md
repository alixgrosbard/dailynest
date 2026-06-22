# Entity date-reconciliation — design (the missing half of "no wrong date")

**Date:** 2026-06-22. **Status:** design for review; build held until approved, then
built on the entity-store branch and validated read-only via the dry-run BEFORE any
persistence (same gate as the matching fixes).

## Why
Founder direction (2026-06-22): "no event shows a wrong date" is a general
principle, not per-class snaps. It routes through TWO mechanisms:

1. **Provenance** (`date_provenance.py`) — never SHOW a date that can't be grounded
   in the source. Conservative (strips only clearly-fabricated dates), fail-safe.
   Prereq shipped (`0f8ca0f`): the guard now skips camp-recovery / theme-day-
   corrected events whose date is grounded in fetched guide content, not the body —
   so it can be widened past the founder without stripping real camp dates.
   **Decision for the founder: widen `DATE_PROVENANCE` to the fleet?** With the
   prereq in, the risk is low (it only strips dates provably absent from the
   source). Recommend: yes, via the allowlist/env, validated one cohort first.

2. **Entity date-reconciliation** (THIS doc — the missing half; would have fixed
   "Ramapo Water Day"). When one resolved entity carries conflicting dates across
   its source emails, the AUTHORITATIVE date wins and we show ONE. Belongs in the
   entity layer, not a per-camp snap. Retires the theme-day snap once it ships.

## The authority model (founder-specified)
A date's authority tier, highest first:

1. **parent_guide** — the camp/school guide's corroborated date. Signal:
   `_recovered_from == 'camp_guide'` or `_theme_day_date_recovered`.
2. **confirmation / reschedule** — a "confirmed for …" / "moved to …" follow-up.
   Signal: `event_consolidation.looks_like_reschedule(subject|title)` or a
   confirmation cue.
3. **original** — a first-mention extraction. The default.

Winner = highest tier. **Ties broken by corroboration count** (how many source
emails carry that date). Remaining ties → keep the earliest stable date (no churn).

## The hard part: the date is IN the block key
Two copies of one event on different dates ("Water Day" 7/15 guide, 7/16 drifted)
land in DIFFERENT date blocks, so the normal block match never sees them as one
entity. Reconciliation therefore needs a **cross-date match**, exactly like the
reschedule re-link (`resolve_moved_to`) — but triggered differently and resolved
differently.

`resolve_date_conflict` (mirrors `resolve_moved_to`'s airtight guards): for an
incoming row with no normal-block and no reschedule match, search the user's
entities of this kind for one that is
- the same **org identity** (cross-domain aware),
- a **unique** match (0 or >1 → bail, the safe default),
- shares a **distinctive instance token** (kid- + org- + generic-stripped — so a
  moved "Soccer" never reconciles onto "Piano"),
- **kid-compatible**, and survives `distinctive_conflict` (different week/session/
  honoree → NOT the same event),

**AND there is an AUTHORITY ASYMMETRY** between the row's date and the entity's
date (one is parent_guide-tier, the other lower). The asymmetry is the safety gate
that separates "same event, drifted date" (reconcile) from "two genuinely
different same-type events on different days" (leave alone). When both sides are
`original` with no grounding, we do NOT reconcile — they may be two real events.

On a match, link the row to the entity and set the entity's date to the
**authority winner** (not "always the new date", which is the reschedule rule).

## Conservative by construction (a wrong reconcile is permanent)
- Fires only on an authority asymmetry + a unique, distinctive-token, conflict-free
  match — strictly stricter than the reschedule re-link, which already required a
  unique match.
- Never moves a higher-authority date onto a lower one.
- Under-reconcile (two rows, two dates) is the safe failure — the status quo.

## Where it lives + how it's validated
- `entity_store.py`: `_date_authority(row)` + `resolve_date_conflict(...)`, wired
  into `link_run_to_entities` after the normal + moved-to paths, and into
  `_resolve_in_memory` for the dry-run.
- `dry_run_compare` gains a `date_reconciliations` section (entity, from→to,
  winning authority, members) so the founder eyeballs every proposed correction on
  her REAL inbox — read-only, persists nothing — before any write-hook/persistence.
- Persistence (a `date_authority` column on `event_entities` so the winner is
  recomputable as new emails link) ships only after the dry-run is clean, same as
  the matching fixes.

## Corroboration tiebreak (phase 2)
The same-authority tiebreak (two `original` mentions, pick the more-corroborated
date) needs the entity to hold the per-source date set — a small schema add. Build
after the authority-asymmetry core proves out; the asymmetry case is what fixes the
Water Day class.

## Retire the per-class snap
Once `resolve_date_conflict` is validated, delete `recover_theme_day_dates`
(`claude_parser.py` block 0e) — the entity layer subsumes it generally. Keep the
parser's guide extraction (it's the source of the parent_guide authority signal).
```
docs/RADAR_* and the matching specs are the precedent: design → dry-run on real
data → read-only deploy → persistence last.
```
