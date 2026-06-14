# DailyNest — Orientation for Review (two parallel tracks)

**Date:** 2026-06-14
**Audience:** the reviewing engineer.
**Purpose:** point you at the right code for each of two parallel workstreams, and clear up a branch/deploy reality that is easy to get wrong.

---

## 0. Branch reality (read this first — it is the most common confusion)

There are three relevant branches, and **what's deployed is not what the first review looked at:**

| Branch | What it is | Deployed? |
|---|---|---|
| `feature/digest-rebuild` | **What customers actually run.** `origin/main` points here; Render auto-deploys it. Contains the live "current model" pipeline **and** the Radar rebuild side-by-side (Radar is shadow-only, off until cutover). | **YES — this is production.** |
| `feature/sms-capture` | The branch the first architecture review (`docs/ARCHITECTURE_REVIEW_2026-06-13.md`) was done against. A clean "current model" snapshot with **none** of the rebuild in it. SMS-capture feature work, parked. | No |
| `main` (local) | Stale pointer; ignore. | No |

**Verify what's live:** `curl -s https://dailynest.io/health` returns the deployed commit SHA. It will match `git rev-parse origin/main`.

Consequence for review: the absolute file sizes on the deployed branch are **larger** than the first review reported (it reviewed `sms-capture`). E.g. `web_server.py` is ~22,000 lines on `feature/digest-rebuild` vs 16,089 on `sms-capture`. The structural findings still hold; the numbers are just bigger here.

**Both tracks below live on `feature/digest-rebuild`.** They are workstreams, not separate branches — they share files. The Radar is built strangler-style: its code is present but switched off (no `RADAR_READ_ENABLED` cutover yet), so the live digest is still produced by the current-model path.

---

## Track A — Current model: stabilize + clean up

**Goal:** keep the live digest reliable and pay down the structural debt from fast solo iteration. This is the track the `ARCHITECTURE_REVIEW_2026-06-13.md` recommendations feed.

**The live pipeline (in order):**
```
Gmail → smart_scanner.py   (AI: is this about a kid?)
      → claude_parser.py   (AI: extract events / to-dos / dates; + the verifier pass)
      → database.py        (store: pending_events / action_items)
      → main.py            (run_digest_for_user — the orchestrator)
      → digest_sender.py   (filter, dedup, cluster, render HTML)  ← most defects live here
      → email_service.py   (Resend → parent inbox)
```

**Where to look:**
- **The review itself:** `docs/ARCHITECTURE_REVIEW_2026-06-13.md` (Tier 1/2/3 recommendations).
- **God files it targets:** `web_server.py` (routes + admin-key duplication), `database.py` (connection-dance duplication, inline migrations), `digest_sender.py` (render-time dedup/cluster — the "correctness smeared across render time" problem).
- **Defect audits (the empirical record of what breaks):** `scratch/DIGEST_DEFECT_AUDIT_2026-06-07.md`, `scratch/GAP_REPORT_2026-06-07.md`, `scratch/SPOTCHECK_DEFECTS_2026-06-08.md`, `scratch/RECONCILE_GUARD_STATUS_2026-06-09.md`, `docs/CAMP_ISSUES_2026-06-03.md`, `docs/RECALL_HIDE_AUDIT_2026-06-03.md`.
  - ⚠️ **`scratch/` contains real customer data (PII). Read-only; never commit it or paste it externally.**
- **Pre-send safety net (current model):** `digest_safety_gate.py` — deterministic checks that hold/flag a bad digest before send. This is the guardrail that has been catching the recurring defects in production.

**In-flight on this track (already done, behavior-preserving):** removed a duplicate `database.py:get_user_by_email`; corrected the `CLAUDE.md` web_server line count. **Next:** `@require_admin_key` decorator across ~84 admin routes (security: no route can forget the check); shared DB query helpers to collapse the ~208-site connection dance.

---

## Track B — The rebuild ("Radar")

**Goal:** replace the two-bin (events vs to-dos) model with **one durable list of "things on the family's radar."** Each email becomes evidence that attaches to the right real-world thing, so one real event = one row with details nested — fixing the recurring duplicate/split/attribution defect class at the root instead of at render time.

This is, notably, the same root-cause/fix the `ARCHITECTURE_REVIEW` independently prescribes (its Tier-2 "single source of truth for dedup/entity-resolution at storage time"). The Radar is that, taken all the way to entity resolution.

**Pipeline:** Capture → Understand → Resolve → Brief (built strangler-style behind the live system).

**Where to look:**
- **Design spec:** `docs/superpowers/specs/2026-06-10-radar-architecture-design.md`.
- **Implementation plan + current phase:** `docs/superpowers/plans/2026-06-10-radar-rebuild.md`.
- **Code (all new, isolated files):**
  - `radar_extract.py` (+ `radar_extract_shadow.py`) — extraction into the single item shape.
  - `radar_resolver.py` — **cross-run entity resolution** (`resolve_run` / `resolve_things`): attach today's re-extraction to an existing radar item instead of making a new row. This is the heart of the rebuild.
  - `radar_brief.py` — the new email as a pure projection (one row renderer, nested facets).
  - `radar_shadow.py`, `radar_comparator.py` — run the new build silently next to the live digest and diff them (the cutover evidence).
  - `radar_critic.py`, `radar_critic_sweep.py` — per-item AI keep/drop review + historical sweep.
  - `radar_preview.py`, `radar_export.py` — the morning founder-only side-by-side preview + the structured snapshot seam.
- **New tables (in `database.py:_init_db`):** `radar_items`, `observations`, `obs_links`, `capture_log`, `radar_run_snapshots`.
- **Tests + eval harness:** `tests/test_radar_*.py`, `tests/test_same_source_day_fold.py`, `tests/test_logistics_grouping.py`; `eval/` (golden cases in `eval/golden/`).

**Status:** the resolver + brief are built (636 radar/resolver tests green) and run every morning as a **shadow side-by-side** to a 5-account allowlist (founder + 4 friendlies). It is **not** driving any customer digest. Cutover gate: ~a week of "green" old-vs-new parity (`radar_comparator`), then ramp founder → friendlies → fleet, each behind a kill switch. A current known gap: packing/"bring" lines don't yet fold into the camp item in the brief (the resolver track's next increment).

---

## Shared seams (where the two tracks touch the same code — review these carefully)

These files are used by **both** the current model and the rebuild, so a change for one can affect the other:

- **`logistics_grouping.py`** — `classify_same_source_bucket` (the "one thing vs distinct events" decision) is shared by `digest_sender.py` (current) **and** `radar_brief.py` (rebuild). Single source of truth for grouping; do not fork it.
- **`reconcile_guard.py`** — invariants (e.g. don't merge two different party honorees) gating both the current consolidation and the resolver's attaches.
- **`database.py`** — holds both the old tables (`pending_events`, `action_items`) and the new (`radar_items`, …).
- **`main.py:run_digest_for_user`** — the live orchestrator; the rebuild's shadow/preview hooks run from here after the real send.

---

## Gotchas / things not to be misled by

1. **The deployed branch is `feature/digest-rebuild`, not `main` or `sms-capture`.** Review against what's live.
2. **`scratch/` has real customer PII.** Read-only, never commit/share.
3. **`CLAUDE.md`** is the auto-loaded orientation file; its `web_server.py` line count was just corrected (was 5× off).
4. **Dead-but-parked allowlists:** many `*_ALLOWLIST` gate functions now `return True` for everyone (documented in `CLAUDE.md` → "Dead-but-parked allowlists"). They are not load-bearing.
5. **Single gunicorn worker:** heavy synchronous admin endpoints can 502 the live site; the codebase uses a background-thread + poll pattern for heavy admin work. Worth a look as a reliability concern.
