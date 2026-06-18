# Radar Substance Work — Review Brief

**For:** an incoming senior engineer doing an independent review.
**Branch under review:** `radar-substance` (NOT deployed; sits on top of `main`).
**Date:** 2026-06-18.

## TL;DR

DailyNest is a Gmail → daily-email digest for parents (Flask + SQLite, single
web service on Render, repo root has `CLAUDE.md` for orientation). There are two
digest engines:

- **Live pipeline** (what every user receives today): `smart_scanner.py` →
  `claude_parser.py` → SQLite → `digest_sender.py`. A ~20k-line file with years
  of accreted special-case patches. Works, but brittle.
- **Radar** (a clean rebuild, founder-only shadow): `radar_extract.py` →
  `radar_resolver.py` → `radar_critic.py` → `radar_brief.py`, driven by
  `radar_preview.py`. One model call extracts each email into ONE "thing" with
  nested details; a resolver reconciles into a per-user item store; a critic
  drops noise; a brief renders the email.

**The decision** (founder + me): finish Radar and cut over, rather than keep
patching the live pipeline. Run BOTH in parallel — live serves everyone, Radar
runs in shadow, and a daily head-to-head "scoreboard" decides the winner per
account before any cutover. The architectural bet (one upstream decision, thin
nets, conservative-when-unsure) is sound; the live pipeline makes the same
correctness call downstream via hundreds of brittle rules.

This branch is one session of work hardening Radar toward that cutover. **Nothing
is deployed** — a 5-day "parity soak" (see below) runs against `main`, and we
agreed not to touch the Radar engine (`radar_extract`/`radar_resolver`/
`radar_critic`) until it completes (~2026-06-19). All branch work is therefore
either in `radar_brief.py` (the renderer — provably downstream of the soak) or
staged for deploy-together once the soak clears.

## The parity soak (important context for the reviewer)

`radar_parity.py` + `docs/RADAR_RESOLVER_DELETION_GATE_2026-06-14.md`. It runs in
the founder's morning preview, on ephemeral temp DBs, comparing the resolver
WITH its two consolidation passes vs WITHOUT — i.e. "are those two passes safe to
delete." **It is an internal refactor-safety check. It says NOTHING about whether
Radar's digest is good enough to ship.** A reviewer should confirm the team is
not conflating "soak green" with "ready to cut over." The actual cutover gate is
a separate doc we wrote this session: `docs/RADAR_CUTOVER_GATE_2026-06-18.md`.

## The three problems Radar must solve (founder's "embarrassing mistakes")

1. **Multi-event over-extraction** — one camp email exploding into 8–17 digest
   rows. Radar solves this *structurally* (extract emits one thing + nested
   details), which is the core reason the rebuild is worth it.
2. **Marketing leakage** — promos in the digest. Radar leaned only on an LLM
   critic; this session wired in the live pipeline's proven deterministic rules.
3. **Kid misattribution** — events under the wrong child. Radar abstains to
   "Family" when unsure (conservative). NOT yet fed the live pipeline's
   `sender_kid_bindings` — flagged as remaining work.

## What changed this session (commits on `radar-substance`, oldest first)

Review with `git log main..radar-substance --oneline` and `git diff main..radar-substance`.

| Commit | What | Files |
|---|---|---|
| `8dec6fa` | 60-day display horizon (matches live digest's 61d cap) | `radar_brief.py` |
| `6473059` | Marketing floor v1 — **BUGGY, superseded** (see below) | `radar_critic.py` |
| `7a5fdd9` | Marketing floor **fixed** → delegates to `family_filters.deterministic_verdict` | `radar_critic.py` |
| `3aa2e3d` | Horizon made honest (counted + signposted, not a silent drop) | `radar_brief.py` |
| `3d19aa2` | Named muted **"Later" shelf** for confirmed far-future events | `radar_brief.py` |
| `bd3d427` | **Deleted "Earlier today"** — nothing past renders (founder directive) | `radar_brief.py` |
| `61cb151` | **Scoreboard rebuilt** rendered-vs-rendered + cutover gate doc | `radar_brief.py`, `web_server.py`, `docs/` |
| `b8cdf29` | "Later" ranks above "On your plate" + gate hardened | `radar_brief.py`, `docs/` |

(`7de70e1`, the parser nesting fix for the LIVE pipeline, is already on `main`.)

### Detail on the substantive changes

- **Marketing floor (`radar_critic._deterministic_reject`).** The first version
  used `attribution_rules.is_marketing_sender` (a broad subdomain heuristic) to
  drop the whole document. A reviewer caught that this reintroduces "audit
  Finding P0 #1" — it drops a real camp on a `.com` bulk-mail subdomain
  (`hi@email.steveandkate.com`). It also fired the promo regexes with no
  keep-fence (would drop "all-school food drive — sign up now"). **Fixed** by
  calling the public `family_filters.deterministic_verdict(item, 'event')`, which
  runs the age/all-school/camp KEEP fences BEFORE the strict-domain + promo DROPS,
  using `is_marketing_domain_strict`. Drops are recoverable (stored DISMISSED).
  Tests: `tests/test_radar_critic.py::TestMarketingFloor` (regression-guards the
  `.com` camp + all-school cases).

- **Display horizon + "Later" shelf (`radar_brief._bucket`, `build_brief`).**
  Dated items >60 days out leave the main sections. Confirmed ones render NAMED
  on a muted "Later" shelf (`AUG 25 · Camp Walden starts`), capped at
  `LATER_CAP=6` with a "+N more further out" tail. Principle from UX review: *a
  confirmed registered event must never be a bare integer.* The Coming-up "+N
  further out" signpost is byte-trim only (un-conflated from beyond-horizon).
  Later ranks ABOVE "On your plate" (dated > undated).

- **"Earlier today" deleted.** Elapsed timed-today items are split out of Today
  (so a passed 9am event doesn't linger) and DROPPED — forward-looking only.
  `section_counts['elapsed_dropped']` is the diagnostic. All-day-today items are
  unaffected.

- **Scoreboard (`/admin/radar/shadow-diff` in `web_server.py`, `build_brief`).**
  Previously diffed the RAW active store (everything) vs the rendered live
  digest — overstating "extra" (the "108 vs 18" number was apples-to-oranges).
  Now `build_brief` returns `rendered_items` (the NAMED rows the user actually
  receives, group rows expanded), and the endpoint defaults to `mode=rendered`
  (rendered-vs-rendered). `?mode=store` keeps the legacy view.

- **Cutover gate (`docs/RADAR_CUTOVER_GATE_2026-06-18.md`, v2).** Two tiers:
  **Unrecoverable** (marketing leak=0, wrong-kid=0, required forms=100%, missing
  real dated content=0, intelligence-layer intact — hard-0, any fail resets the
  ramp clock) vs **Quality** (Family-share relative-to-live + right-kid accuracy,
  over-extraction ≥3, plate/glanceability caps that nest-or-"+N more" and never
  silently drop, latency worst-case-not-p95 — fix-and-continue, but a
  previously-fixed class reoccurring escalates to a reset). Adds an
  Auto-vs-sampled measurement column, a quantified human sample per ramp stage, a
  one-glance daily readout, and filled regression SQL.

## Honest notes / things to scrutinize

- The marketing-floor bug above is the one real defect introduced and fixed this
  session. Verify the fix is complete (does anything else in Radar still use the
  broad `is_marketing_sender`? `grep`).
- The "108 vs 18" diagnosis that motivated some of this work was **inflated** by
  the old store-vs-rendered scoreboard. The substance gap is real (the dateless
  pile), but a reviewer should not trust raw-store numbers — use the rebuilt
  `mode=rendered` scoreboard.
- `radar_brief.py` is accreting its own presentation patches (`PLATE_CAP`,
  `_collapse_camp_notes`, the horizon, the Later shelf). The intended end-state
  is that the resolver dateless fix (below) lets several of these retire. Worth
  judging whether Radar is starting its own "patch tower."
- Two known test gaps flagged by review, not yet closed: (a) an endpoint-level
  test asserting `mode=rendered` end-to-end; (b) a `_project_rendered`
  group-row-expansion test. The endpoint has a silent fail-soft to the legacy
  projection that could mask a `build_brief` exception.

## What is NOT done (remaining, soak-locked engine work — resumes ~June 19)

- **#4 The 61-item "On your plate" dateless pile — the biggest substance gap.**
  Root cause: `radar_extract` kinds everything dateless as `dateless` with no
  context-vs-todo distinction, so N separate camp emails (lunch menu, bus, parent
  guide, packing list) each become a standalone dateless row. Planned fix: add a
  context/todo axis to the extract schema; resolver attaches dateless *context*
  to a related event, else drops. Touches `radar_extract.py` + `radar_resolver._resolve_observation`.
- **#5 Attribution prior** — feed `sender_kid_bindings` into the resolver so
  Radar isn't pure-LLM-guess; enforce a Family-share ceiling.
- **#6 Store retention/GC** — `radar_items` has no lifecycle; past-dated events
  stay `status='active'` forever and are loaded every resolve run. Add archival.
- Tracked follow-ups in the gate doc: bound-sender marketing recovery line;
  rename "On your plate"; lower `PLATE_CAP` 12→6.
- Affordance wiring (Edit/Dismiss/Calendar/Who's-got-it) — needs opening
  `build_brief`'s DB boundary; off the cutover critical path.

## How to review

```bash
git checkout radar-substance
git log main..HEAD --oneline
git diff main..HEAD
source venv/bin/activate
python3 -m pytest tests/ -k radar -q          # ~585 pass
python3 -m pytest tests/test_radar_brief.py tests/test_radar_critic.py -q
```

Read, in order: this brief → `docs/RADAR_CUTOVER_GATE_2026-06-18.md` →
`docs/RADAR_RESOLVER_DELETION_GATE_2026-06-14.md` (the soak) → the diff →
`radar_extract.py` (the schema is the heart of the bet) → `radar_critic.py`
(the floor-then-LLM pattern) → `radar_brief.py` (the renderer).

To see the live head-to-head on the founder's inbox (read-only, admin-gated):
`GET /admin/radar/shadow-diff?key=$ADMIN_KEY&email=<founder>` (defaults to
`mode=rendered`; add `&mode=store` for the legacy view) and
`GET /admin/radar/parity-log?key=$ADMIN_KEY` (soak standing).

## Open questions for the reviewer

1. Is "finish Radar + run both + scoreboard-decides" right, or would you keep
   hardening the now-clean live pipeline? Steelman the alternative.
2. Is the cutover gate (`RADAR_CUTOVER_GATE_2026-06-18.md`) sufficient and are
   its thresholds right (esp. C3 Family-share ≤35%, C9 ≤16 rows)?
3. Is the dateless-pile fix (extract context/todo axis + resolver attach-or-drop)
   the right design, or is there a simpler cut?
4. Is Radar accreting a patch tower in `radar_brief.py`, and if so what should
   move upstream to the resolver/extract?
