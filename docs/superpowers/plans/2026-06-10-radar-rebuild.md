# Radar Rebuild — Implementation Plan (concise by design)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans. Steps use checkbox syntax. This plan is intentionally concise (founder preference, see memory `feedback-concise-eli5-default`); pull detail from the spec `docs/superpowers/specs/2026-06-10-radar-architecture-design.md`, CLAUDE.md, and the memory files. TDD every code task. Never commit real customer data.

**Goal:** Replace the patch treadmill with the Radar: one durable list of "things on the family's radar," built by Capture → Understand → Resolve → Brief, shipped strangler-style behind the live system.

**Architecture:** New entity store (`radar_items` + `observations` + logs) fed by the existing pipeline at first; each phase swaps one stage's internals behind a kill switch, shadow-tested on real data before any ramp. Live system keeps running and receiving fixes throughout.

**Tech stack:** Existing only — Flask, SQLite (inline migrations in `database.py:_init_db()`), Anthropic SDK, pytest. No new infra.

**Universal ship gate (every phase):** golden set green → shadow diff clean on the 7 friendly accounts → verify on Alix's real sent digest → ramp founder → friendlies → fleet, each behind a kill switch. No deploy without explicit "ship it."

---

## Phase 0 — Foundation (branch-only, zero behavior change)

What it means: build the filing cabinet and the comparison camera before touching anything customers see.

### Task 0.1: Merge the eval harness
- [ ] Merge `origin/feature/digest-eval-harness` into `feature/digest-rebuild`; resolve conflicts; `pytest` green.
- [ ] Commit.

### Task 0.2: Radar schema
**Files:** Modify `database.py:_init_db()` (follow the existing CREATE TABLE IF NOT EXISTS + try/except column pattern). Test: `tests/test_radar_schema.py` (new).
- [ ] TDD the four tables + CRUD: `radar_items` (kind dated/deadline/dateless, title, date/time/end_date, kids JSON, facets JSON, status active/done/dismissed/hidden+reason, category), `observations` (immutable: source_email_id, doc_ref, extracted JSON, spans JSON, parse_version), `obs_links` (obs→item with decision metadata), `capture_log` (email seen → captured/dropped(tier, reason)).
- [ ] Commit.

### Task 0.3: Structured export seam
**Files:** Modify `main.py` (end of `run_digest_for_user`, where `parsed_data` is final). Test: `tests/test_radar_export.py` (new).
- [ ] TDD a pure function that converts final `parsed_data` + the rendered section buckets into the eval harness's `Digest`/`DigestItem` shape; persist per-run JSON snapshot (DB table or `/var/data` file, founder-inspectable via a read-only admin endpoint using the background-thread pattern — single worker!).
- [ ] Commit.

### Task 0.4: Shadow-diff tool
**Files:** New `radar_shadow.py` + admin read-only endpoint in `web_server.py`. Test: `tests/test_radar_shadow.py`.
- [ ] TDD a differ: given (radar projection, actually-shipped digest items) → {missing, extra, merged-differently, date-mismatch}. Reuses `eval/align.py` matching. Output to scratch/, never committed.
- [ ] Commit.

### Task 0.5: Seed golden cases
- [ ] Convert the top failure classes (RECALL_HIDE F1–F5, Gabe/Celina, Benny, stale-today P0, Ramapo phantom dates, scheduling-thread dup) into `eval/golden/` cases. Target: +15 cases this phase.
- [ ] Commit.

## FAST ROUTE (founder-approved 2026-06-10, supersedes the 1.x/2.x ordering below)

Compress Phases 1+2 into a founder-only **side-by-side**: every morning Alix gets the
production digest AND the radar-built one; iterate until the new beats the old ~a week
straight, then cut her over, then friendlies, then fleet. Phases 3/4 follow after.

### Task R1: `radar_resolver.py` — cross-run entity resolution, persisted
Reuse, don't reinvent: within-run grouping is already done by `event_consolidation` +
Tier B (`semantic_reconciliation` + `reconcile_guard`, live founder-only). The resolver's
job is CROSS-RUN identity: today's re-extraction of a known thing attaches to its
existing radar item instead of creating a new row.
- For each final parsed item: write an `observation`; deterministic match against active
  radar items (kid-overlap + same date + title-similar, OR honoree-key match for
  reschedules via `logistics_grouping.event_key` + `event_consolidation` reschedule
  signal); LLM pass (Tier B call shape, ID handles only) ONLY for ambiguous leftovers;
  every attach/merge gated by `reconcile_guard.distinctive_conflict`; record `obs_links`.
- Events → kind `dated`; actions with deadline → `deadline`; else `dateless`.
  Tier B-nested to-dos / brings → `facets` on the parent item.
- Date moves ONLY on reschedule signal; otherwise first-seen date wins (re-scan drift).
- **Status sync:** each run, mark radar items dismissed/done/hidden when their source
  legacy rows are (keeps the side-by-side honest with her verbs on the old digest).

### Task R2: `radar_brief.py` — the new email, a pure projection
Sections: Today / Tomorrow / Rest of this week / Coming up / On your plate (dateless +
deadline shelf) / Hidden one-liner. ONE row renderer, facets as nested sub-lines.
Brand per `static/brand/BRAND.md`; **no em-dashes in customer copy**; per-day dated
subject prefixed `NEW ·` (never a constant subject — Gmail threading). Byte cap with
"+N more". v1 is read-only (no Edit/Dismiss affordances; "See email" links only).

### Task R3: side-by-side wiring + ship
- `RADAR_PREVIEW_ALLOWLIST = {founder}` + env kill switch `RADAR_PREVIEW_ENABLED`
  (default on for allowlist; set 0/off to silence without deploy).
- In `run_digest_for_user`, after the send + snapshot hook: founder-only, non-fatal →
  resolve observations → build brief → send ONLY to the founder (never recipients).
- Admin trigger for QA via the background-thread pattern (single worker).
- Ship gate: tests green, golden runner green, verified once via admin trigger on her
  real account, then push to main on her standing "go".

### Task R4: morning iteration loop
Each flagged miss → golden case same day → fix → next morning re-check. Cutover when
~a week clean; then friendlies; then fleet (each behind the same flag pattern).

## Phase 1 — Resolve (kills the duplicate/split/merge bug family)

What it means: teach the system that four emails about Daniel's party are ONE thing, and remember that forever.

- [ ] **1.1** `radar_resolver.py` (new): deterministic pre-pass (exact kid+date+normalized-title, same-thread) → attach; else LLM resolver (Tier B call shape from `semantic_reconciliation.py`: compact ID handles, proposes attach/new/nest, never rewrites content); every decision through `reconcile_guard` invariants + whole-pass rollback; write `obs_links` + `resolution_log`. TDD with the golden cases.
- [ ] **1.2** Wire in: after the existing parser output in `run_digest_for_user`, convert each extracted item to an `observation` and run the resolver. Shadow only — radar populates, digest unchanged. All users.
- [ ] **1.3** Run shadow 3+ days; shadow-diff radar vs shipped digests for the 7 friendlies; fix divergences; document in scratch/.
- [ ] **1.4** Founder cutover behind `RADAR_READ_ENABLED` (founder allowlist): digest assembly reads Today/Coming-Up from radar items instead of the two bins. Verify on Alix's real sent digest. Ramp per the universal gate.
- [ ] **1.5** User verbs (Dismiss/Done/Edit/Hide links) act on `radar_items.item_id` for radar-rendered rows.

## Phase 2 — Brief (one clean email layout, one row type)

What it means: the email becomes a simple printout of the radar — if the email is wrong, there's one place to look.

- [ ] **2.1** `radar_brief.py` (new): pure projection — Today / Tomorrow / Rest of this week / Coming up / On your plate (dateless) / Hidden one-liner; ONE row renderer for all kinds with nested facets; byte cap with "+N more" signpost. Brand rules from `static/brand/BRAND.md`. TDD on fixture radars.
- [ ] **2.2** Render A/B via existing `variant=` flag; founder reads both for a week; ramp.
- [ ] **2.3** Retire legacy render filters ONE AT A TIME (stale-today, render dedups, clustering, bring-nesting…), each only after a golden case proves the radar handles its scenario. Never delete the never-clip cap or Hidden recovery — they're invariants, reimplemented in the projection.

## Phase 3 — Understand (one shape, with receipts)

What it means: when the system reads an email, everything it writes down must point at the exact sentence it came from — so it can never invent a date again.

- [ ] **3.1** New extraction prompt + parser path emitting the single item shape (kind, not bin) with provenance spans; camp/party/newsletter handling folded in as prompt variants; `date_reader` validates spans deterministically. Compat shim keeps writing the legacy tables until Phase 2 is fully ramped.
- [ ] **3.2** Shadow: run old + new extraction side by side on the friendlies' real mail; diff; iterate until new ⊇ old on golden + live cases. Then cut over per the universal gate, bumping `parse_version`.

## Phase 4 — Capture (nothing real ever silently dropped)

- [ ] **4.1** `capture_log` wired into the scanner: every verdict logged; `/admin/gap-report` reads the log instead of reconstructing.
- [ ] **4.2** Recall-biased cascade: when uncertain, capture (Understand is the precision layer); keep hard drops only for user blocks + learned/labeled marketing.
- [ ] **4.3** Window 24h → 72h with `(gmail_id, parse_version)` dedup; unwrap self-forwards.
- [ ] **4.4** Universal document assembly: body + attachments (PDF/.docx/.ics) + content links fetched for EVERY captured email (today it's camp-gated); reuse existing fetchers; per-email fetch budget.

---

**Self-review notes:** Spec sections all covered (model→0.2, invariants→guard wiring 1.1 + filter-retirement rule 2.3 + spans 3.1 + logging 4.1; phases 0–4 map 1:1). Concise-by-instruction: code-level detail intentionally delegated to executing sessions + spec. Type consistency: table/module names used consistently (`radar_items`, `observations`, `obs_links`, `capture_log`, `radar_resolver.py`, `radar_brief.py`, `radar_shadow.py`, `RADAR_READ_ENABLED`).
