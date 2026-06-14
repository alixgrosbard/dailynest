# DailyNest — Architecture Direction

**Date:** 2026-06-13
**Status:** Review + recommended target architecture. No code changed by this document.
**Scope reviewed:** Production `main` @ `62575737` (confirmed live via `curl -s https://dailynest.io/health` → `"commit":"62575737988f"`). Both tracks running in the one deployed branch. The stale `feature/sms-capture` branch (~479 commits behind) was explicitly excluded.
**Companion docs:** `docs/superpowers/specs/2026-06-10-radar-architecture-design.md` (the Radar design — still the right destination) and `docs/superpowers/plans/2026-06-10-radar-rebuild.md` (the phase plan).

> **Correction to `docs/ARCHITECTURE_REVIEW_2026-06-13.md`:** that earlier doc's line counts were taken from the stale `sms-capture` branch. On production `main` the numbers are larger: `web_server.py` ≈ 22,000 lines, `digest_sender.py` = 13,982, `database.py` ≈ 8,000, `claude_parser.py` = 6,109, `smart_scanner.py` = 2,197, `main.py` = 3,967. The defect epicenter (`digest_sender.py`) is roughly double what that doc reported.

---

## 0. The one-paragraph verdict

The goal — read a parent's email, pull out the kid-related things, and send one clean daily summary — is a **small problem wearing a large codebase**. ~48,000 lines of Python, dominated by a few god-files, exist mostly to do *entity resolution* ("are these four emails the same party?") with brittle deterministic string logic, and to repair the results at render time. The team has already diagnosed this correctly and designed the right replacement (the **Radar**: one durable list of "things on the family's radar," fed by capture → understand → resolve → brief). The isolation of the rebuild from the live system is genuinely well done and the safety scaffolding is real. But the Radar is being *built with the same habits that created the mess* — pushing corrections downstream instead of fixing them once upstream — so the project is currently carrying two systems' worth of complexity. The better build is not a different architecture; it is a **smaller, more disciplined version of the Radar**, organized around one principle: **the model does the understanding and the resolution; code does only fetch, guard, and render.**

---

## 1. How production actually runs today (two tracks, one branch)

The deployed branch runs both systems at once:

- **Track A — the live system.** Produces every customer digest today.
  `smart_scanner.py` → `claude_parser.py` → `database.py` (stores into `pending_events` + `action_items`) → `main.py:run_digest_for_user` (orchestrator) → `digest_sender.py` (render) → `email_service.py` (Resend). Pre-send guardrail: `digest_safety_gate.py`.
- **Track B — the Radar rebuild.** Built but switched off for customers. Runs every morning as a **silent side-by-side on a 5-account allowlist** (founder-only in practice), after the real send. `radar_extract.py` → `radar_resolver.py` → `radar_brief.py`, with `radar_shadow.py`/`radar_comparator.py` diffing new-vs-old, plus `radar_critic*.py`, `radar_preview.py`, `radar_export.py`. New tables: `radar_items`, `observations`, `obs_links`, `capture_log`, `radar_run_snapshots`.
- **Shared seams (both tracks call the same code, not forked):** `logistics_grouping.py` (`classify_same_source_bucket` — the "one thing vs distinct events" decision) and `reconcile_guard.py` (merge-safety invariants). Plus `database.py` (holds both schemas) and `main.py` (the orchestrator from which the radar shadow hooks fire after the real send).

**Plan of record:** cut over Track A → Track B only after ~a week of clean parity, ramped behind kill switches.

---

## 2. The core diagnosis — five structural causes (why patches never converge)

This is the Radar spec's diagnosis, confirmed by reading the live code. ~100 shipped fixes (late May–early June) and 56 catalogued failure classes collapse into five root causes. Every patch treats a symptom of one of these:

1. **The two-bin split.** `claude_parser` decides *at parse time*, irreversibly, whether a real thing is an "event" (`pending_events`) or a "to-do" (`action_items`). The two bins have different schemas, dedup rules, render sections, and row renderers. Half the catalogue (duplicates, splits, party invites stored as dateless to-dos, nested logistics hidden on action rows, undated items rendering nowhere) traces to one thing landing in the wrong bin — or both.
2. **No entity identity.** The unit of work is the *email/row*, not the real-world *thing*. "Daniel's party" arriving as invite + reminder + calendar-accept + RSVP-thanks becomes 4 rows, and **9+ separate string-fuzzy dedup passes** (parser ×5, DB write-time ×2, consolidation, render ×4) try to undo that after the fact, each with its own threshold (40/50/60/75/85%) and its own over-merge / over-drop incidents.
3. **Render-time truth divergence.** ~15 render-only filters run between the DB and the HTML. *What ships ≠ what's stored*, so debugging a miss means mentally re-running a 700-line method, and every new filter is a new silent-drop risk.
4. **Leaky, unauditable capture.** A 24h scan window with no recovery for missed windows; classifier drops not logged (a silent drop is only discoverable by a forensic rebuild); forwards not unwrapped; `processed_emails` not a true dedup gate, so re-scans re-extract and create date-drifted duplicates.
5. **Camp/party content is a bolt-on.** The summer value-prop content lives *outside* the email body (linked PDFs, .docx, Paperless Post pages), but fetching it is special-case recovery code that fires only when brittle gates match — instead of being the normal path.

**The meta-cause behind all five:** deterministic code is being used to do a *judgment* job (identity resolution, "is this the same thing?"), and the resulting errors are patched downstream at render time. That is the wrong division of labor, and it is the thing to fix.

---

## 3. Track A review — the live renderer (`digest_sender.py`, 13,982 lines)

This is the system producing customer digests today. Most defects live here.

### Structural problems
- **A 1,429-line mega-method.** `_generate_html_v2` (`digest_sender.py:12553–13982`) assembles the whole email inline, calling ~20 sub-methods, mutating lists throughout. Plus a ~400-line `_v2_bucket_items` (`7450–7849`). This is the "700-line method" the spec refers to; it is actually larger.
- **≥15 distinct render-time drop/merge points** running on already-stored data. Enumerated:

  | Transform | Lines | What it drops/merges |
  |---|---|---|
  | `_v2_dedup_actions` | 8859–8949 | actions ≥60% word overlap, same kid |
  | `_v2_dedup_events` | 9784–9866 | events ≥50% overlap, same kid, ≤3 days apart |
  | `_v2_dedup_schedule_changes` | 8823–8857 | exact-dup schedule changes |
  | `_v2_dedup_exact_datetime` | 8774–8821 | same kid+date+clock time |
  | `_v2_render_time_dedup_one_off` | 7035–7100 | "birthday party"/"parent-teacher conf" same kid+date |
  | `_v2_render_time_route` | 7102–7324 | re-route stored events by title-name matching |
  | `_v2_apply_event_clustering` | 8618–8772 | cluster ≥2 same-day same-theme events into a synthetic row |
  | `_v2_fold_logistics` | 4809–4866 | collapse "Bring:"/"Prepare:" for camp/party |
  | `_v2_fold_camp_prep` | 4866–4927 | collapse multi-email camp prep |
  | `_v2_fold_honoree_cross_bin` | 4928–5150 | fold action+event same-day same-honoree |
  | `_v2_fold_camp_firstday_cross_bin` | 5151–5450 | fold same-date same-camp first-day (0.85 containment) |
  | `_v2_fold_same_source_day` | 5451–5765 | group ≥4 same-day rows from one email (calls shared classifier) |
  | `_lup_filter_for_render` | 3805–3864 | drop items below learned-pattern HIDE_THRESHOLD |
  | `_v2_render_sanity_filter` | 3575–3622 | route garbage rows to Hidden |
  | `_v2_event_render_sanity_filter` | 3623–3672 | route calendar-boilerplate to Hidden |

  Only the folds have a visible "expand" affordance; the rest are silent by design. Recovery nets exist (completeness floor `~12900`, never-clip "+N more" `~12850`) but only protect ≤14-day items.

### Duplicated code
- **Threshold sprawl, verified.** ≥9 distinct fuzzy thresholds (40/50/60/70/75/85%) across ~6 methods (`8943`, `9846`, `9963`, `7679`, `9584`, plus shared-seam `0.6`/`0.85`). No central registry; changing "what is a duplicate" means editing many sites consistently.
- **Two renderers now exist** (`digest_sender._generate_html_v2` and `radar_brief`) — every dedup/fold question must be reasoned about twice during the migration.

### Performance bottlenecks
- **Up to 3× full re-render on large digests** (normal → compact → hard-fit, `~12960–12975`) to fit under Gmail's ~102KB clip, on the single gunicorn worker — multi-second latency on heavy accounts.
- **Per-item DB work at render time:** kid re-attribution roster scans (`_v2_render_time_route` 7102), LUP pattern + children lookups (`_lup_filter_for_render` 3805), historical cohort scan for clustering (`_v2_build_kid_sender_cohort` ~8663), past-anchor scan for stale-today (`_v2_load_past_event_anchors` 9889).

### Maintainability risks
- **"Why didn't item X render?" is a forensic exercise** — re-run a 700-line method across ~7 interdependent, order-sensitive fold/filter stages; the only audit trail is stderr prints.
- **Order-dependence is implicit.** Folds run at section-render time but DB rows join at bucket time, so a fold that re-attributes a child can desync the subject-line "+N more" count and early-childhood markers.
- **Clustering and folding interact unpredictably** — a clustered synthetic row absorbed into a same-source fold loses its "from N emails" badge.

---

## 4. Track B review — the Radar rebuild

### What's genuinely right (keep it)
- **Isolation from the live send is airtight.** The real digest sends at `main.py:3146`; *every* radar/critic/export/preview hook runs after that line, imported inside `try/except`, fail-open, founder-only, and only ever emails the founder (`main.py:3153–3212`). A radar exception or slow AI call has no path to delay or break a customer send. This is the single most important safety property and it is correct.
- **The safety gate is real, not theatre.** `digest_safety_gate.py` (880 lines) is deterministic-only (zero AI, ~200ms deadline), can actually HOLD a send (`digest_sender.py:1504`, `1516–1523`), persists to `held_digests`, alerts the founder with an HMAC-signed release link, and auto-reruns. Seven checks (size, visible HTML entities, title repeats, hero truncation, render-swallowed, em-dash, unfolded source). `DIGESTS_PAUSED` is a true full kill-switch (`main.py:1660–1671`). Currently catastrophic→hold, major→send+alert (strict off for the win-back window).
- **The brief stayed a dumb projection.** `radar_brief.py` does no semantic computation — no dedup, filtering, clustering, or date inference; ONE row renderer for all kinds. This is proof the target architecture is reachable.
- **Schema is clean and well-indexed,** following the existing inline-migration pattern, with `(user_id, status)` and `household_id` indexes and proper foreign keys on `obs_links`.
- **Live-path AI cost is modest:** ~$0.01 per regular digest (parser + Haiku verifier), ~$0.02 founder (adds a founder-only "why" synthesis + optional family-noise LLM).

### Where it's drifting back into the treadmill (fix this)
- **The resolver is becoming the new god-module.** `radar_resolver.py` (2,072 lines) was scoped to ~300 lines of narrow cross-run identity matching. It has grown **three unplanned full-scan consolidation passes** — `consolidate_honoree_items` (1167), `consolidate_event_deadline_twins` (1391), `consolidate_same_source_items` (1515) — each tagged "fix for [June-11]-[defect]." That is the patch treadmill, now inside the rebuild. One of them compensates for a *parser* double-emission bug (a parsing defect turned into a resolver function). It does **6 full scans of `radar_items` per run**.
- **An unplanned correction layer that breaks the rebuild's own #1 invariant.** `radar_critic.py` (583) + `radar_critic_sweep.py` (283) — neither in the spec — run a post-send AI judge that **destructively mutates the legacy store**: `mark_event_hidden` / `demote_event_dateless` (nulls dates) at `radar_critic_sweep.py:261–274`, wired live founder-only at `main.py:3162`. The spec's invariant #1 is "never destroy; removal is a status change with a recovery surface." This is cause #3 (post-hoc correction) re-introduced under a new name.
- **Scope creep / extra surfaces:** a second comparison tool (`radar_comparator` wraps the planned `radar_shadow`), and a Phase-3 extractor (`radar_extract`) built ahead of plan. Not harmful in isolation; undocumented relative to the spec.
- **A stale, byte-identical fork.** The `render-consolidation` worktree holds the same 2,000-line radar files, 3 commits behind — a silent divergence trap. (Note: this is a local worktree, not on production `main`.)
- **The rebuild branch itself is a treadmill.** `main` has absorbed winback, subject-line levers, camp detection, render fold/clip work — orthogonal to Radar. The habit the rebuild exists to break is still running on the branch built to break it.
- **Won't survive a fleet ramp linearly:** the first run per account fires +20–50 extract AI calls (14-day backfill); the per-household batching the spec promises isn't fully implemented in the loop-y extract/critic paths.

---

## 5. Shared seams review — the real single point of failure

`logistics_grouping.py` (795) and `reconcile_guard.py` (116) are called by **both tracks with no A/B isolation** — a bug here hits the live digest *and* the rebuild at once. The good news: they are the best-engineered files in the codebase.

- **Genuinely single-source, not forked.** Both `digest_sender.py:5613` and `radar_brief.py:716` (and `radar_resolver.py:1593`) call the same `classify_same_source_bucket`. Pure functions, no global/mutable state, deterministic, ~105 passing tests across `test_logistics_grouping`, `test_reconcile_guard`, `test_same_source_day_fold`, `test_radar_source_fold`, `test_radar_same_source_consolidation`. Battle-hardened by real incidents (Gabe/Celina over-merge, Benny five-row scatter).
- **`reconcile_guard.distinctive_conflict`** enforces the invariants that make LLM/fuzzy merges safe: different party honorees → conflict (`event_key`), different week/session numbers → conflict, "begins" vs "ends" → conflict. This is the rail that catches a bad merge.

### Two real caveats (cheap to fix, worth fixing before any wider ramp)
1. **Input-shape divergence, undocumented and untested.** The two tracks pass subtly different inputs to the same classifier: `digest_sender` uses `kind:'event'`, radar uses `kind:'dated'` (`logistics_grouping.py:684` checks `== "event"`). It works today only because `.get()` absorbs the difference — there is no test forcing both shapes through the same path.
2. **Silent lazy import.** `_is_bucket_restatement` imports `reconcile_guard.distinctive_conflict` inside a `try/except: pass` (`logistics_grouping.py:631–638`). If that import ever fails, the conflict check silently vanishes with no log. (Fail-open-to-safe today, but invisible.)

---

## 6. The better architecture (target shape)

There is no *different* architecture you're missing. There is a **smaller, more disciplined version of the Radar**, organized around one inversion:

> **The model does the understanding and the resolution against persistent memory. Code does only what code is reliable at: fetch, guard, render.**

Today it's backwards — the LLM does narrow per-email extraction and brittle deterministic code does the identity resolution. Flip that and the resolver consolidation passes, the 9 dedup thresholds, clustering, folding, and most of the 15 render filters stop being necessary.

### The five honest stages

**1. Fetch (code).**
Pull a wide window of mail (e.g. 72h+, with periodic deeper re-scans). Make `processed_emails` a true dedup gate keyed by `(gmail_id, parse_version)` so re-fetch is free and a deliberate re-extraction is a version bump. Unwrap `Fwd:` headers (a forward is a strong capture signal). Assemble each email's **full document** = body + every attachment (PDF/.docx/.ics) + every fetched content link. Camp guides and Paperless Post pages are not special cases — a linked PDF is just part of the document. Reuse the existing fetchers (pypdf, docx, link-reader, date_reader).

**2. Triage (cheap model, recall-biased).**
One job: "could this concern this family's kids?" When unsure, **capture** — Understand is the precision layer, and capturing junk costs one cheap extraction while dropping a permission slip costs the product's promise. Log every drop with a reason into `capture_log`, so the gap-report is a query, not a forensic rebuild.

**3. Understand (LLM, one call per document).**
Emit "things" in **one shape**: `kind` ∈ {dated, deadline, dateless} as a *property*, never a table; title; date/time/end_date; kids (multi-kid first-class); facets (nested logistics, each with its own provenance); category. **Every date/fact carries the verbatim source span.** No bin decision. The hallucination verifier stops being a separate pass — groundedness is mechanically checkable ("no span → doesn't ship"). Camp / party / newsletter / schedule-change are **few-shot prompt variants over the same output shape**, not code paths. `date_reader` stays as a deterministic backstop validator on the spans.

**4. Resolve (LLM + guards — the heart).**
For each new batch of observations:
- **Deterministic pre-pass (cheap, no LLM):** exact `(kid, date, normalized-title)` and same-thread matches attach immediately. This handles the easy majority for free.
- **LLM resolver (the proven Tier-B pattern):** load the household's *active radar* (a compact list of known things, by opaque ID handles), and have the model propose `attach-to-item` / `new-item` / `nest-under` for the ambiguous remainder. It proposes by ID; **it never rewrites content.**
- **Guard layer (deterministic rails):** every proposal validated by `reconcile_guard` — distinctive-conflict refusal (different honoree / session / begins-vs-ends), confidence floor, same-kid-or-family, time-window, and whole-pass rollback if any named party would vanish. **Never move a date except on a reschedule signal; first-seen date otherwise** (kills re-scan drift).
- Persist: observations are immutable; a radar item is a cluster of observations; resolution links `obs → item`; every decision is logged. "Why is this row here / merged / dated 6/22?" becomes a `SELECT`.

This is where identity is decided **once and persisted** — replacing the 9 scattered fuzzy passes and the resolver's three consolidation passes with one "model proposes, guards dispose" step.

**5. Brief (pure code).**
Project the radar into the email: Today / Tomorrow / Rest of this week / Coming up / On your plate (dateless + deadlines) / Hidden (one-line + recovery page). **One row component for all kinds**, facets nested. Renderer responsibilities: sort, byte-cap with a "+N more" signpost, brand presentation. **Nothing semantic.** If the digest is wrong, the radar is wrong — one place to look. (`radar_brief` already meets this bar.)

### Why it's *allowed* to be this simple now
Two years ago you couldn't trust a model to resolve identity, so the deterministic scaffolding was rational. A current frontier model, given the whole picture plus persistent memory, does this well — and you already have the three things that make trusting it **safe**, not reckless:
- **Golden eval cases** (`eval/golden/`) — regressions can't silently return.
- **Deterministic guards** (`reconcile_guard`) — catch the model's mistakes mechanically.
- **Shadow diffing** (`radar_shadow`) — prove new-vs-old on real inboxes before cutover.

That trio is exactly what lets the intelligence live in the model. Use it as the net and *delete* the deterministic resolution machinery — don't run both forever.

### The trade-off, and how to manage it
LLM-centric resolution costs more tokens, adds latency, and isn't perfectly deterministic. Mitigate exactly as the spec already says: the deterministic pre-pass handles the obvious majority for free; the model only adjudicates the ambiguous remainder; calls use compact ID handles; batch per household. At a few hundred families, this is pennies per family per day — and correctness *is* the product. The non-determinism is bounded by the guards and caught by the evals.

---

## 7. What to delete as the cutover progresses (the discipline that makes this pay off)

The rebuild only pays off when the old machinery comes **out**. Make "retire a Track A render filter" the unit of progress, each gated by a golden case proving the radar handles that scenario. Concretely, as each is proven redundant:

- **From `digest_sender.py`:** the render-time dedups (`_v2_dedup_actions/events/exact_datetime/one_off`), the folds (`_v2_fold_*`), clustering (`_v2_apply_event_clustering`), render-time routing (`_v2_render_time_route`), and eventually `_generate_html_v2` itself — replaced by the `radar_brief` projection. (Keep the never-clip cap and Hidden recovery — they're invariants, reimplemented in the projection.)
- **From the resolver:** move the three `consolidate_*` passes *upstream* into Understand (they're extraction/parser bugs, not resolver jobs), then delete them. Re-narrow `radar_resolver.py` to pre-pass + LLM-propose + guard.
- **Retire the critic/sweep** once Understand emits grounded, single-shape items — content filtering belongs at capture/understand, not in a post-send pass that mutates stored data. Until then, do **not** expand it past the founder, and either give it a removal date or formally amend the "never destroy" invariant in writing.
- **Collapse to one renderer.** Maintaining `digest_sender` and `radar_brief` in parallel is double the surface; the win lands when the old one is gone.
- **Delete the stale `render-consolidation` radar fork** and stop piling non-radar work on the rebuild branch.

### What NOT to build
- No second "critic" correction layer. If extraction needs a second opinion, fix the prompt.
- No new dedup thresholds, clustering, or render-time folding — those are symptoms of resolving in the wrong place.
- No heavy event-sourcing ceremony beyond one provenance trail for debugging. A solo founder needs correct digests and a fast "why is this here?", not a platform.
- No framework/db migration. Flask + SQLite are fine; infra was never the problem.

---

## 8. Recommendation & sequencing

The plan is sound, the safety scaffolding is excellent, and the live path is safe from the half-built rebuild. The fix is **discipline, not redesign.** In priority order:

1. **Invert the unit of progress.** Each step forward = one Track-A render filter deleted, proven by a golden case the radar passes. Today both stacks grow; that has to flip to "radar grows, digest_sender shrinks."
2. **Re-narrow the resolver.** Move the three consolidation passes upstream into Understand; split what remains so the resolver is visibly "model proposes, guards dispose."
3. **Resolve the critic/sweep question in writing** before it touches a second user — temporary crutch with a removal date, or an explicit amendment to "never destroy."
4. **Encode the invariants as tests:** renderer makes no DB writes and no semantic decisions; resolve never deletes; no rendered date without a span; merges always pass the guard. The sweep already violated one silently — tests are what keep them honest.
5. **Harden the shared seams** (they're the SPOF): one cross-track input-shape integration test, and make the `reconcile_guard` import explicit/logged. Cheap, protects both tracks.
6. **Hygiene:** delete the stale identical fork; keep non-radar work off the rebuild branch.
7. **Hold the ramp** past founder until the resolver is re-narrowed and the per-run scan/AI-call counts are bounded for fleet.

**Bottom line:** you already designed the better system. The better *build* is to commit to "model understands and resolves against memory; code fetches, rails, and renders," and to measure progress by what you can **delete** from the live renderer — not by what you add to the resolver.

---

## Appendix A — verified facts (how each was checked)

| Claim | Verification |
|---|---|
| Production = `main` @ `62575737` | `git rev-parse origin/main` == `/health` `"commit":"62575737988f"` |
| `digest_sender.py` = 13,982 lines | `wc -l` |
| `_generate_html_v2` ≈ 1,429 lines | line span 12553–13982 |
| ≥15 render-time drop/merge points | enumerated table, §3 |
| ≥9 fuzzy thresholds (40–85%) | `8943/9846/9963/7679/9584` + shared-seam `0.6/0.85` |
| Live send at `main.py:3146`; radar after | radar imports inside `try/except` at `3162/3183/3211` |
| Safety gate can HOLD; deterministic-only | `digest_sender.py:1504/1516–1523`; `digest_safety_gate.py:9–11` |
| `radar_resolver.py` = 2,072 lines; 3 consolidation passes | `consolidate_*` at `1167/1391/1515` |
| Sweep mutates legacy store, wired live founder-only | `radar_critic_sweep.py:261–274`; `main.py:3162` |
| `radar_brief` does no semantic work; one row renderer | §4 |
| Shared seams single-source, ~105 tests, pure | both tracks call `classify_same_source_bucket`; no global state |
| Input-shape divergence `event` vs `dated` | `logistics_grouping.py:684`; callers `digest_sender.py:5613`, `radar_brief.py:716` |
| Silent lazy import of `reconcile_guard` | `logistics_grouping.py:631–638` |
| Stale identical radar fork | `.worktrees/render-consolidation` radar files byte-identical, 3 commits behind |

## Appendix B — file map (production `main`)

| File | Lines | Track | Role |
|---|---:|---|---|
| `web_server.py` | ~22,000 | shared | all Flask routes |
| `digest_sender.py` | 13,982 | A | live renderer (defect epicenter) |
| `database.py` | ~8,000 | shared | schema (both old + radar tables) + access |
| `claude_parser.py` | 6,109 | A | two-bin extraction |
| `main.py` | 3,967 | shared | orchestrator + post-send radar hooks |
| `smart_scanner.py` | 2,197 | A | kid-relevance classifier |
| `radar_resolver.py` | 2,072 | B | cross-run entity resolution (god-module risk) |
| `radar_brief.py` | 1,587 | B | projection renderer (stayed dumb ✓) |
| `digest_safety_gate.py` | 880 | A | deterministic pre-send gate |
| `radar_preview.py` | 844 | B | shadow orchestration (founder-only) |
| `logistics_grouping.py` | 795 | shared seam | `classify_same_source_bucket` |
| `radar_critic.py` | 583 | B | unplanned AI critic |
| `radar_extract.py` | 420 | B | single-shape extractor (ahead of plan) |
| `radar_comparator.py` | 371 | B | new-vs-old diff (wraps shadow) |
| `radar_critic_sweep.py` | 283 | B | post-send destructive sweep (invariant risk) |
| `radar_extract_shadow.py` | 253 | B | extract shadow harness |
| `radar_export.py` | 216 | B | eval-harness export seam |
| `radar_shadow.py` | 207 | B | shadow-diff tool (planned) |
| `reconcile_guard.py` | 116 | shared seam | merge-safety invariants |
