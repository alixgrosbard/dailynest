# Tier B — Semantic reconciliation pass (digest consolidation)

**Date:** 2026-06-06
**Status:** Design, pending senior review
**Author:** Claude (with Alix)
**Rollout:** allowlist = `alixgrosbard@gmail.com` only; live-application behind an env flag (default OFF / shadow); dry-run preview first.

## Problem

The digest takes one real-world event and splits it into many rows. Two shapes
the shipped deterministic passes cannot safely handle:

1. **Scattered to-dos** — Benny's birthday party renders as four rows: the party,
   "order cupcakes," "order food and drinks" (undated), "pay venue $1,400." They
   are one party with a checklist. The to-dos arrive in *different emails* than the
   event, so the per-email parser never linked them (`related_event_title` stays
   empty), and they share few/no words with the event title, so deterministic
   word-overlap can't link them either.
2. **Timed-vs-timed duplicate events** — an orthodontist scheduling thread leaves a
   vague "Appointment at Upper East Side office" beside "Dr. Goldman, retainer, 1pm."
   Tier A folds the *all-day*-vs-timed shape via thread_id, but two rows with
   *different explicit times* (12:45 vs 1pm) need semantic judgment.

This is **event entity-resolution across emails** — the per-email parser is the
wrong layer (it sees one email at a time). See `memory/parser_consolidation_tiers.md`.

## Non-goals (this version)

- Schoolwide-orphan cleanup (#3) — deferred.
- Persisted links / schema migration — deferred (see "Stability" below).
- A separate deterministic nesting tier — dropped from MVP (one grouping authority).

## Principles (the bars this must not cross)

- **Never delete.** Nesting only *links* a to-do to an event; merging uses the
  existing keep-richest survivor. Both are reversible (recomputed each send).
- **Never add clutter.** Surface-via-nesting (below): a loose to-do that doesn't
  confidently attach stays exactly as hidden/visible as it is today.
- **Precision over recall.** When unsure, leave ungrouped.
- **Fail-open.** Any error/timeout/bad-JSON → the digest renders exactly as it would
  without this pass.
- **The AI proposes groupings only.** It never rewrites titles, dates, or kid
  attribution, and never selects survivors. Worst case of a bad AI response is a
  proposed grouping, which the deterministic guardrails filter and which is
  reversible.

## Architecture

New pure module **`semantic_reconciliation.py`** (mirrors `event_consolidation.py`:
small, unit-tested, fail-open). Invoked from `run_digest_for_user` at the
`main.py:2450` seam, immediately **after** `consolidate_event_lists` (so the cheap
deterministic merges already happened and the AI only sees the residual).

```
parsed_data (complete open set: events + action_items + items_to_bring)
   │
   ├─ consolidate_event_lists()                 # deterministic, shipped
   │
   ├─ reconcile_semantically(parsed_data, db, user_id)   # NEW, gated, fail-open
   │     0. gate: allowlist ∧ live-flag ∧ ≥2 events ∧ ≥1 candidate to-do → else no-op
   │     1. gather candidates:
   │          - events already in parsed_data (rendering this digest)
   │          - durable open to-dos via db.get_open_action_items (READ-ONLY)
   │     2. build compact input (ids only: id, kind, title/task, date, kid)
   │     3. ONE Claude call (sonnet, temperature 0, hard timeout) → {nest, merge}
   │     4. invariant guardrails filter the groups
   │     5. apply:
   │          - nest:  move the to-do under its parent (attach by id; remove any
   │                   standalone copy so it never double-renders)
   │          - merge: event_consolidation.apply_groups(parsed_data, groups)
   │     6. any error/empty → parsed_data untouched
   │
   └─ render (existing _v2_attach_linked_actions_to_events nests "To do:" subtitle)
```

### Surface-via-nesting (the noise control)

Durable open to-dos are pulled in as **candidates only**. A durable to-do becomes
*visible* only if the AI confidently nests it under an event that is already
rendering. Unattached durable to-dos **stay suppressed, exactly as today** — this is
not a new "drop" (they're already not shown), it only *adds* visibility for the ones
that nest. This decouples the feature from the noisy `TODO_LIST_ENABLED` full-list
flag entirely: the feature can only tidy, never flood.

**Double-render guard:** if a candidate to-do is *already* present in
`parsed_data['action_items']` (e.g. `TODO_LIST_ENABLED` happens to be on), nesting
**moves** it — removes the standalone copy, attaches the nested one — never adds a
second copy.

## The AI contract

**Input** (compact JSON; no email bodies):
```json
{"items": [
  {"id":"e_001","kind":"event","title":"Basketball Birthday Party","date":"2026-06-14 14:00","kid":"Benny"},
  {"id":"a_044","kind":"todo","title":"Order cupcakes for delivery Friday","date":"2026-06-13","kid":"Benny"},
  {"id":"a_045","kind":"todo","title":"Order food and drinks","date":null,"kid":"Benny"},
  {"id":"a_046","kind":"todo","title":"Pay venue balance $1,400","date":"2026-06-10","kid":"Benny"},
  {"id":"e_002","kind":"event","title":"Appointment at Upper East Side office","date":"2026-06-06","kid":"Samantha"},
  {"id":"e_003","kind":"event","title":"Dr. Goldman retainer, 1pm","date":"2026-06-06 13:00","kid":"Samantha"}
]}
```

**Output** (strict JSON, ids only):
```json
{
  "nest":  [{"parent":"e_001","children":["a_044","a_045","a_046"],"confidence":0.95,"reason":"prep tasks for Benny's party"}],
  "merge": [{"events":["e_002","e_003"],"confidence":0.9,"reason":"same orthodontist visit; one row is the vague twin"}]
}
```

**Prompt rules:** group only when confident it's the same real-world event (nest) or
the same single event captured twice (merge); otherwise stay silent (default =
ungrouped). Never group across different children. Output ids only; never restate
content. Provide `confidence` (0–1) and a one-line `reason` (logging only).

Model: `claude-sonnet-4-20250514` (house default), `max_tokens` ~1500, temperature 0,
frozen prompt. Usage logged via `claude_usage.log` (house pattern).

## Guardrails (deterministic, on AI output)

Applied to every proposed group; a group failing any check is dropped whole and logged.

**Both nest and merge:**
- **Ids exist** — every id resolves to a real item in this run; else drop (kills hallucinations).
- **Confidence ≥ 0.85.**
- **Same child or Family** — all members same kid, or Family.
- **Date proximity, date-aware** — *only checked when an item has a date.* Undated
  to-dos are allowed to nest (no date to check) on same-kid + confidence. When dates
  exist: child to-dos within ~30 days of the parent event; merge events within ~3
  days of each other.

**Merge only:**
- **No two distinct explicit times** — if both events carry different clock times,
  never merge (the Tier A discriminator). The orthodontist passes because one side
  is all-day/vague.
- Survivor = existing `event_consolidation` keep-richest logic; never a delete.

**Nest only:**
- A to-do attaches to **at most one** parent (highest confidence wins).
- Parent must be an event **actually rendering** this digest.

NOTE: the deterministic *title heuristics* inside `_same_event` (distinctive-token
disjointness) are **NOT** re-applied to AI merges — they would veto the orthodontist
(disjoint titles), which is the exact case the AI exists to handle. The guardrails
above are invariants, not title heuristics.

## How results feed the render

- **Nest:** set `action['related_event_id'] = parent_event_id`; attach the
  (normalized) to-do dict into the parent event's `_attached_actions` by id; remove
  any standalone copy. Extend `_v2_attach_linked_actions_to_events` to match
  `related_event_id` → `event['event_id']` first, falling back to today's title
  match. Renders as the existing "To do:" subtitle. **No new render component.**
  Injected durable candidates are normalized to the field shape the attached-action
  render expects (`task`, `deadline`, `child`, `_action_id`/`item_id`, `gmail_id`/
  `source_email_id`).
- **Merge:** refactor `event_consolidation` to split **grouping**
  (`group_events`/`_same_event`) from **apply** — extract
  `apply_groups(parsed_data, groups)` that does the anchor→survivor→rebuild splice.
  The deterministic path and the AI path both call `apply_groups`; one splice, one
  survivor rule.

## Dry-run preview (verification, no side effects)

`GET /admin/reconcile-preview?key=…&user=…` runs the full pass on a user's real open
set and returns JSON: the compact input, the raw AI groups, which groups passed/failed
each guardrail (with reasons), and the final render delta ("these 3 to-dos would nest
under Benny's party; these 2 events would merge; these N durable to-dos stay hidden").
It **does not send or alter** anything. This is how Alix inspects noise and tunes the
threshold before live-application is enabled, and the faithful prod-verification path.
Synchronous, bounded by the same hard timeout; run off-peak (single-worker caveat).

## Cost, latency, failure

- One sonnet call per eligible digest; negligible at allowlist=1. Compact input keeps
  tokens low.
- **Hard timeout** on the Anthropic call (e.g. 30s). The digest run is already
  threaded (`scheduler_resilience_pattern`), so a hung call cannot wedge the
  scheduler; on timeout/exception/parse-failure the pass returns `parsed_data`
  unchanged.
- **Stability:** temperature 0 + frozen prompt. Residual day-to-day grouping flicker
  is accepted for the small-allowlist MVP; persistence (Approach B) is the later fix
  if flicker proves real.

## Gating

- `SEMANTIC_RECONCILE_ALLOWLIST = frozenset({'alixgrosbard@gmail.com'})`.
- `SEMANTIC_RECONCILE_ENABLED` env flag gates **live application**; default OFF →
  the pass runs in shadow only via the preview endpoint until explicitly enabled.
- Min-items threshold (≥2 events ∧ ≥1 candidate to-do) skips the AI call for trivial
  digests.
- Gate function fails closed (any lookup error → disabled), mirroring
  `_v2_clustering_enabled`.

## Testing (TDD)

Unit tests inject a **stubbed AI response** (never the live model):
- nest application (Benny: 3 to-dos, incl. the undated one, nest under the party);
- merge application via `apply_groups` (orthodontist timed-vs-timed folds, keeps richest + 1pm);
- each guardrail: ids-exist, confidence floor, same-kid (Benny to-do never attaches to Samantha event), date-proximity with **null-date handling**, distinct-times-no-merge, one-parent, parent-must-render;
- **move-not-duplicate** (a candidate already standalone renders once, nested);
- fail-open on timeout/exception/bad-JSON → parsed_data unchanged;
- gate off → exact no-op.
- `event_consolidation` refactor: existing tests stay green; new `apply_groups` tested directly.
- render extension: `related_event_id` match + title fallback both covered.
- preview endpoint: returns structured delta, mutates/sends nothing.

Zero new failures against the ~20-test pre-existing baseline.

## Rollout sequence

1. Land code with `SEMANTIC_RECONCILE_ENABLED` OFF (shadow). Allowlist = Alix.
2. Run `/admin/reconcile-preview` on Alix's account; review the delta + noise.
3. Tune threshold if needed. When the preview looks right, flip the env flag ON for
   Alix's live digest. Reversible by flipping it back.
4. Production Log entry at each shipped step.
