# Tier B — Semantic reconciliation pass (digest consolidation)

**Date:** 2026-06-06
**Status:** Design, revised after independent senior review
**Author:** Claude (with Alix)
**Rollout:** allowlist = `alixgrosbard@gmail.com` only; live-application behind an env flag (default OFF / shadow); dry-run preview first.

## Problem

The digest takes one real-world event and splits it into many rows. Two shapes
the shipped deterministic passes cannot safely handle:

1. **Scattered to-dos** — Benny's birthday party renders as four rows: the party,
   "order cupcakes," "order food and drinks" (undated), "pay venue $1,400." They
   are one party with a checklist. The to-dos arrive in *different emails* than the
   event, so the per-email parser never linked them (`related_event_title` empty),
   and they share few/no words with the event title, so deterministic word-overlap
   can't link them either.
2. **Timed-vs-timed duplicate events** — an orthodontist scheduling thread leaves a
   vague "Appointment at Upper East Side office" beside "Dr. Goldman, retainer, 1pm."
   Tier A folds the *all-day*-vs-timed shape via thread_id, but two rows with
   *different explicit times* (12:45 vs 1pm) need semantic judgment.

This is **event entity-resolution across emails** — the per-email parser is the
wrong layer. See `memory/parser_consolidation_tiers.md`.

## Non-goals (this version)

- Schoolwide-orphan cleanup (#3) — deferred.
- Persisted links / schema migration — deferred (see "Stability").
- A separate deterministic nesting tier — dropped from MVP (one grouping authority).

## Principles (bars this must not cross)

- **Never delete.** Nesting only *links* a to-do to an event; merging uses the
  existing keep-richest survivor. Both reversible (recomputed each send).
- **Never add clutter.** Surface-via-nesting (below).
- **Precision over recall.** Unsure → leave ungrouped.
- **Fail-open.** Any error/timeout/bad-JSON → digest renders as if the pass didn't run.
- **The AI proposes groupings only.** Never rewrites titles/dates/kid, never selects
  survivors. Worst case of a bad response is a proposed grouping, which the guardrails
  filter and which is reversible.

## Architecture

New pure module **`semantic_reconciliation.py`** (mirrors `event_consolidation.py`).
Invoked from `run_digest_for_user` at the `main.py:2450` seam, immediately **after**
`consolidate_event_lists`. `user_email` is already bound at the seam (main.py:1610) —
no UnboundLocalError.

```
parsed_data (events + coming_up + action_items + items_to_bring)
   │
   ├─ consolidate_event_lists()                 # deterministic, shipped (runs first)
   │
   ├─ reconcile_semantically(parsed_data, db, user_id, user_email)  # NEW, gated, fail-open
   │     0. gate: allowlist ∧ live-flag ∧ (≥2 events across events+coming_up) ∧ (≥1 candidate to-do)
   │     1. gather candidates:
   │          - events from BOTH parsed_data['events'] AND parsed_data['coming_up']
   │            (a future party lives in coming_up, set at main.py:2429)
   │          - durable open to-dos via db.get_open_action_items (READ-ONLY)
   │     2. compact input (ids only: id, kind, title/task, date, kid via _get_child)
   │     3. ONE Claude call (sonnet, temperature 0, dedicated 30s-timeout client) → {nest, merge}
   │     4. invariant guardrails filter groups
   │     5. apply, IN THIS ORDER:
   │          a. NEST first (attach to current event objects, by id); each nested
   │             to-do dict carries task/deadline/child so the downstream safety-net
   │             _key computes correctly (see "today-safety-net" below)
   │          b. MERGE second (apply_groups) — survivor inherits folded members'
   │             _attached_actions so a nested to-do follows its parent into the merge
   │     6. any error/empty → parsed_data untouched
   │
   └─ render (existing _v2_attach_linked_actions_to_events nests "To do:" subtitle)
```

### Surface-via-nesting + the today-safety-net interaction (CORRECTED)

Durable open to-dos are pulled in as **candidates only**. Two cases, because the
render's today-safety-net (`digest_sender.py:8592`, gated by `TODAY_SAFETY_NET`,
**default ON**) *already* force-adds every **today-deadline** durable to-do as a
standalone Today row, independent of `TODO_LIST_ENABLED`:

- **Future / undated durable to-do:** suppressed today (only shows if
  `TODO_LIST_ENABLED`). Nesting *adds* visibility for the ones that attach;
  unattached ones stay suppressed → net additive, no flood.
- **Today-deadline durable to-do:** already renders via the safety net. Nesting
  *relocates* it (standalone Today row → nested under its event). To avoid
  **double-render**, extend `_v2_today_safety_net` so that when it builds its `seen`
  set from `rendered_lists` (digest_sender.py:8611-8617), it **also walks each item's
  `_attached_actions` and adds their `_key`**. The key is computed by the safety net's
  *own* existing `_key(it)` = `(self._v2_effective_kid(it), self._v2_normalize_text(t),
  date[:10])` (digest_sender.py:8605-8609) — one source of truth, no key passed across
  modules. A nested durable to-do therefore lands in `seen` and the safety net skips
  re-adding it. (The nested to-do dict must carry `task`/`deadline`/`child` for `_key`
  to compute identically to the standalone candidate — guaranteed because we attach the
  `get_open_action_items` row itself, which has all three.)

**Seam-level move-not-duplicate (separate from the safety net):** if a candidate to-do
is *already* a standalone entry in `parsed_data['action_items']` at the seam (e.g.
`TODO_LIST_ENABLED` on), nesting removes that standalone copy. Match on **normalized
collapsed task text** `' '.join((task or '').lower().split())` (the key used by
`_merge_durable_open_actions` at main.py:427 and `get_open_action_items` at
database.py:5195), corroborated by `item_id` when both sides have it.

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
`id` is an opaque handle the pass assigns (e.g. `e_<n>`/`a_<n>`) and maps back to the
exact dict object — the AI never sees DB ids.

**Output** (strict JSON, ids only):
```json
{
  "nest":  [{"parent":"e_001","children":["a_044","a_045","a_046"],"confidence":0.95,"reason":"prep tasks for Benny's party"}],
  "merge": [{"events":["e_002","e_003"],"confidence":0.9,"reason":"same orthodontist visit; one row is the vague twin"}]
}
```

**Prompt rules:** group only when confident it's the same real-world event (nest) or
the same single event captured twice (merge); else stay silent (default = ungrouped).
Never group across different children. Output ids only; never restate content.
`confidence` (0–1) and one-line `reason` (logging only).

Model `claude-sonnet-4-20250514`, `max_tokens` ~1500, temperature 0, frozen prompt,
**dedicated client with `timeout=30.0`** (don't inherit the house 120s). Usage logged
via `claude_usage.log`.

## Guardrails (deterministic, on AI output)

Each proposed group passes through these; a group failing any check is dropped whole
and logged with the reason.

**Both nest and merge:**
- **Ids exist** — every id resolves to a real item this run; else drop (kills hallucinations).
- **Confidence ≥ 0.85.**
- **Same child or Family** — all members same kid (normalized via `_get_child`, which
  reads both `child` and `child_name`) or Family.
- **Date proximity, date-aware** — checked **only when an item has a date.** Undated
  to-dos may nest on same-kid + confidence. With dates: child to-dos within ~30 days
  of the parent; merge events within ~3 days of each other.

**Merge only:**
- **No two distinct explicit times** — if both events carry different clock times,
  never merge (Tier A discriminator). Orthodontist passes (one side all-day/vague).
- Survivor = existing keep-richest logic; never a delete.

**Nest only:**
- A to-do attaches to **at most one** parent (highest confidence wins).
- Parent must be an event **actually rendering** this digest.

NOTE: the `_same_event` *title heuristics* (distinctive-token disjointness) are **NOT**
re-applied to AI merges — they would veto the orthodontist (disjoint titles), the exact
case the AI exists for. The guardrails above are invariants, not title heuristics.

## event_consolidation refactor — grouping vs apply (CORRECTED)

Extract from `consolidate_event_lists` a reusable:

```
apply_groups(parsed_data, groups, list_keys=('events','coming_up')) -> removed_count
```

- `groups` is a list of lists of **the actual dict objects** in `parsed_data`'s lists
  (not string ids). The AI path resolves its `e_<n>` handles back to the exact objects
  before calling — the splice keys on `id(obj)` exactly as today.
- The splice spans **both** `events` and `coming_up` (a group's anchor can be in one
  list and a member in the other), reusing today's rebuild loop.
- `select_survivor` is reused unchanged for the keep-richest + date/time-preservation
  behavior, with TWO additions so a second (AI) merge over already-merged survivors
  doesn't lose data:
  - **union `_folded` / `_folded_lines`** from any member that already carries them
    (a prior consolidate survivor), instead of recomputing only from the base;
  - **union `_attached_actions`** from all members, so a to-do nested under a folded
    event follows its parent into the survivor.
- Known limitation (accepted for MVP): for an AI merge of two *specifically*-titled
  events (neither a placeholder), `select_survivor` falls back to longest
  description/title, which may not be the "best" canonical title. The dominant real
  case (orthodontist) has one placeholder side, which `select_survivor` already
  resolves correctly. Revisit only if a bad-title case appears.

`consolidate_event_lists` keeps its public signature; internally it becomes
`apply_groups(parsed_data, group_events(...))`. Existing tests must stay green.

## How nest results feed the render

- Set `action['related_event_id'] = parent['event_id']`; attach the to-do dict into
  the parent event's `_attached_actions` by id; record its dedup key in
  `_nested_action_keys`.
- Extend `_v2_attach_linked_actions_to_events` (digest_sender.py:5754) to match
  `related_event_id` → `event['event_id']` **first**, then fall back to today's
  case-insensitive title match. Renders as the existing "To do:" subtitle — no new
  render component.
- **Minimal normalization:** the attached-action render reads only `task` and
  `deadline` (digest_sender.py:4119-4147). `get_open_action_items` rows already carry
  both natively, so a candidate row renders as-is; we only ensure `task`/`deadline`
  exist and carry `item_id` for the dedup key. (`action_items` has no `gmail_id`
  column — earlier "normalize gmail_id" was a phantom; dropped.)
- **event_id availability:** `pending_events.event_id` is PK; `get_week_ahead_events`
  (`SELECT *`) carries it on `coming_up`; freshly-parsed events get `event_id` at
  main.py:1975. If a parent event lacks `event_id` (persist failure path,
  main.py:1948-1997 `continue`s), it is **skipped as a nest parent** (title fallback
  still applies) — never a crash.
- **Ordering:** nest is applied **before** AI merges, against the post-consolidate
  event set; then merges run and the survivor inherits `_attached_actions` (above), so
  a nested parent that gets folded keeps its checklist.

## Dry-run preview (verification, no side effects) — OFF-WORKER

`GET /admin/reconcile-preview?key=…&user=…` runs the full pass on a user's real open
set and returns JSON: the compact input, the raw AI groups, per-group
pass/fail+reason against each guardrail, and the final render delta ("3 to-dos would
nest under Benny's party; 2 events would merge; N durable to-dos stay hidden"). It
**sends/alters nothing.** Because it makes a live sonnet call and the app runs a
single gunicorn worker, it executes **off-worker in a background thread with a poll
token** (the established pattern used by the LUP aggregator and the deploy checks this
session) — NOT synchronously on the request worker, which could 502 the live site.
This is the faithful prod-verification path and the threshold-tuning tool.

## Cost, latency, failure

- One sonnet call per eligible digest; negligible at allowlist=1. Compact input.
- Dedicated 30s-timeout client; the digest run is already threaded
  (`scheduler_resilience_pattern` / scheduler.py:274), so a hung call can't wedge the
  scheduler; on any timeout/exception/parse-failure the pass returns `parsed_data`
  unchanged.
- **Stability:** temperature 0 + frozen prompt. Residual day-to-day grouping flicker
  accepted for the small-allowlist MVP; persistence (Approach B) is the later fix.

## Gating

- `SEMANTIC_RECONCILE_ALLOWLIST = frozenset({'alixgrosbard@gmail.com'})`.
- `SEMANTIC_RECONCILE_ENABLED` env flag gates **live application**; default OFF → the
  pass affects no live digest; only the preview endpoint runs it until enabled.
- Min-items gate: ≥2 events counted across `events`+`coming_up`, ∧ ≥1 candidate to-do.
- Gate fails closed (any lookup error → disabled), mirroring `_v2_clustering_enabled`
  (digest_sender.py:5819-5836).

## Testing (TDD)

Unit tests inject a **stubbed AI response** (never the live model):
- nest application (Benny: 3 to-dos incl. the **undated** one, nest under the party);
- **candidate party lives in `coming_up`, not `events`** (must still be a valid parent);
- merge application via `apply_groups` (orthodontist timed-vs-timed folds, keeps richest + 1pm);
- **merge of two prior consolidate survivors** unions `_folded`/`_folded_lines` (no lost facets);
- **nested to-do whose parent then gets merged** follows into the survivor (`_attached_actions` union);
- **today-deadline nest candidate** does NOT double-render (safety net's `seen` includes `_attached_actions` keys via its own `_key`);
- each guardrail: ids-exist, confidence floor, same-kid (Benny to-do never attaches to Samantha event), date-proximity with **null-date handling**, distinct-times-no-merge, one-parent, parent-must-render;
- **move-not-duplicate** (a candidate already standalone renders once, nested);
- fail-open on timeout/exception/bad-JSON → parsed_data unchanged;
- gate off → exact no-op.
- `event_consolidation` refactor: full existing suite stays green; `apply_groups` tested directly.
- render extension: `related_event_id` match + title fallback both covered.
- preview endpoint: returns structured delta off-worker, mutates/sends nothing.

Confirm the actual pre-existing failure baseline before claiming "zero new failures"
(currently 20 in test_web.py/test_digest.py).

## Rollout sequence

1. Land code with `SEMANTIC_RECONCILE_ENABLED` OFF (shadow). Allowlist = Alix.
2. Run `/admin/reconcile-preview` on Alix's account; review the delta + noise.
3. Tune threshold if needed. When the preview looks right, flip the flag ON for Alix's
   live digest. Reversible by flipping it back.
4. Production Log entry at each shipped step.
