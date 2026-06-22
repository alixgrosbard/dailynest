# Dismiss persistence — spec (on the persistent entity)

**Date:** 2026-06-22. **Status:** spec for review; settle before step 3.
**Problem it kills:** dismiss-resurrection. Today a dismiss attaches to a per-email row; the same event re-extracted tomorrow becomes a new row and the dismissed item reappears. The persistent entity is the fix: **dismiss attaches to the ENTITY, so it survives re-extraction, merges, and date changes.**

## Rule
A dismiss writes a `dismissed_at` (+ `dismissed_by`, `dismiss_scope`) onto the **entity**, not the per-email row. Every render reads the entity's dismiss state, so a dismissed entity stays gone no matter how many future emails mention it.

## Stakes: entity-dismiss raises the bar on MERGE PRECISION (founder add 2026-06-22)
Because dismiss is **sticky through a merge** (below), a WRONG merge can now **hide a real event** — the survivor inherits the dismissed state and a genuine event the user never dismissed silently disappears. So **matching must be airtight before entity-dismiss ships.** Order is mandatory: the foundation matching fixes (kid-overlap, reschedule re-link, same-org-different-domain) land and are validated FIRST; entity-scoped dismiss only ships on top of proven matching. Until then, dismiss stays per-row (status quo). This is why the conservative merge bias (under-merge over wrong-merge) matters most here.

## The hard cases (must be specified, or resurrection sneaks back)

### Merge
When two entities merge (step 2 linkage), the survivor's dismiss state = **dismissed if EITHER side was dismissed** (dismiss is sticky through a merge — a user who dismissed one of two soon-to-be-merged rows meant "I don't want this thing"). The merge carries `dismissed_at` forward; it is never cleared by a merge.

### Date change / reschedule
A reschedule ("moved to X") re-links to the SAME entity (per the matching spec) — so the dismiss rides along automatically. BUT: a genuine reschedule may be **new information the user should see again**. Policy: a dismiss persists across a date change UNLESS the reschedule is a high-precision "moved to" signal AND the new date is materially later — in which case surface a **one-time "this dismissed event was rescheduled to X"** re-surface (the user dismissed the old plan, not necessarily the new one). Default bias: keep dismissed (precision over nagging); the re-surface is the narrow exception, logged.

### New distinct facts
Adding logistics/facets to a dismissed entity does NOT un-dismiss it (the user dismissed the whole thing). Only an explicit user un-dismiss, or the reschedule exception above, brings it back.

## Provenance + recoverability
Dismiss is recoverable: `dismissed_at` is a soft state on the entity, surfaced in the "you dismissed these" affordance, one-tap restore (clears `dismissed_at`). Never a hard delete. An explicit user un-dismiss (`user_restored_at`) wins over any automatic re-dismiss.

## Interaction with the judge
The judge's relevance=drop (recoverable-hide) and a user dismiss are DIFFERENT states on the entity (`hidden_by_judge` vs `dismissed_by_user`); a user un-dismiss must override a judge-drop too. LUP learns from `dismissed_by_user`, not from judge-drops.

## Why this is the right home
Entity-scoped dismiss is the canonical fix for "the same real thing recurs across records" — the same reason the entity store exists. It closes the resurrection loop the per-email model can't.
