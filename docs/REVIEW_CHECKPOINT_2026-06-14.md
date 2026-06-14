# DailyNest — Review Checkpoint (please double-check our work)

**Date:** 2026-06-14
**Branch:** `feature/digest-rebuild` (== `origin/main`, deployed). Verify live: `curl -s https://dailynest.io/health` → commit SHA.
**Context:** acting on your `docs/ARCHITECTURE_DIRECTION_2026-06-13.md`. We executed the safety floor + the spike that gates the timeline. Asking you to sanity-check the evidence and the deletion plan **before** we cut the consolidation passes.

---

## 1. What shipped to production (live, verified via /health)

| Commit | What | Status |
|---|---|---|
| `6257573` | Camp-prep over-extraction collapse (widened the shared instruction-lead detector so a camp packing email folds to one row + over-collapse guard test). | LIVE |
| `741bf9d` | **Never-destroy fix:** `demote_event_dateless`/`demote_action_dateless` now **stash the date before nulling** (`demoted_start_time`/`demoted_end_time`/`demoted_deadline`) + `restore_event_date`/`restore_action_date` + 4 invariant tests. | LIVE |

Per your finding: `CRITIC_SWEEP_ENABLED` was flipped **off** in Render (halts the destructive sweep on all allowlisted accounts), and **the sweep stays retired** — we are explicitly NOT actioning the "re-enable" line in `741bf9d`'s message. The founder's allowlist was founder-only at the time (friends paused), so no customer P0; but it was nulling dates on the founder's inbox (the convergence engine), now stopped + de-fanged.

## 2. Committed on branch, NOT yet pushed (awaiting ship sign-off)

| Commit | What |
|---|---|
| `16c52e1` | **Shared-seam hardening (your #5).** `classify_same_source_bucket` now accepts BOTH `kind:'event'` (digest_sender) and `kind:'dated'` (radar) directly — alignment is robust, not dependent on every caller converting. `reconcile_guard.distinctive_conflict` import moved from `try/except: pass` to a once-cached `_get_distinctive_conflict()` with a one-time CRITICAL log on failure (no more silent loss of merge-safety). 3 new tests; behavior-preserving for live callers. |

## 3. The spike (your step 2 — the timeline gate). **Result: PASS.**

`scratch/spike_resolver.py`. Two cross-document cases via sequential `resolve_run` calls (how cross-run identity actually happens):
- **Case A:** "Daniel's party" across 4 emails (invite + reminder + calendar-accept + RSVP).
- **Case B:** the SAME camp across 3 differently-worded emails, **no honoree** (the hard "resolve against memory" case the deterministic pre-pass can't do).

Results (real LLM, `claude-sonnet-4-6` via `build_resolver_llm_call`):

| Run | Case A (party) | Case B (camp) |
|---|---|---|
| Deterministic only (no LLM) | 4 → **3** | 3 → **3** (no collapse) |
| Full (LLM + consolidation passes) | 4 → **1** ✓ | 3 → **1** ✓ |
| **LLM, consolidation passes DISABLED** (`NO_POST_PASSES=1`) | 4 → **1** ✓ | 3 → **1** ✓ |

**The third row is the re-narrow gate:** with `_post_resolution_passes` neutered, the **per-entry resolve alone** (deterministic pre-pass → LLM-propose-against-loaded-radar → `reconcile_guard`) still collapses both. ⇒ `consolidate_honoree_items` and `consolidate_same_source_items` are **redundant** and safe to delete; the model+guards do the work.

Reproduce:
```
cd .worktrees/digest-rebuild
ANTHROPIC_API_KEY=<key> NO_POST_PASSES=1 PYTHONPATH=. python3 scratch/spike_resolver.py
```

## 4. Honest caveats (don't over-read a spike)

- **N=2, single run.** Proves the mechanism *can* collapse cross-doc identity, not that it's tuned/robust. Real convergence = the daily scorecard on the founder + friendlies (your step 4), not this.
- **Title election is weak.** Case A collapsed correctly but kept the *worst* title ("Thanks for RSVPing to Daniel's party" over "Daniel's 7th Birthday Party") — `_richer_title` favors length. Collapse: solved. Canonical-title choice: open follow-up.
- **This was cross-document only.** Laura Jill's real 30-line camp explosion was **one email** = within-document → that's the Understand-prompt fix (your correction #1), separate and not tested here.

## 5. Next step + what we want you to double-check

Planned re-narrow (your step 3), now gated-green:
- **Delete** `consolidate_honoree_items` + `consolidate_same_source_items` (cross-doc, verified redundant); rely on the per-entry resolve step.
- **Keep** `consolidate_event_deadline_twins` until the Understand prompt emits one-thing-with-deadline-facet (within-doc; deleting before that would regress the twin).
- Replace the deleted passes' deterministic tests with **golden cases re-verified with the LLM** (a fresh key — the one used for the spike was pasted in chat and has been rotated).

**Specific questions for you:**
1. Is the `NO_POST_PASSES` spike sufficient evidence to delete the 2 cross-doc passes, or do you want more cases / more diversity (e.g. a 2-honoree party that must NOT collapse, a near-miss camp that must stay separate) before we cut them?
2. Title election — collapse picks the worst title. Fix in the resolver (`_richer_title` → prefer event-shaped over reminder/RSVP/thanks wrappers), or defer to the brief? Your call on where it belongs.
3. Test-replacement: the deleted passes have deterministic tests; their honest replacement (per-entry resolve collapses) needs the LLM. OK to make those LLM-gated golden cases (skipped without a key in CI), or do you want a deterministic stand-in?

**Bottom line for review:** safety floor is in and the destructive primitive is reversible + retired; the seam SPOF is hardened; and the spike says the core resolve-against-memory mechanism works *and* makes the consolidation passes redundant. We're pausing here for your double-check before deleting the passes.
