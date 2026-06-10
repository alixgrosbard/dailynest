# DailyNest Digest Eval Harness

**Step 1 of the digest redesign.** See `docs/DIGEST_REDESIGN_PLAN_2026-06-07.md`
(and the north star in `docs/DIGEST_SYSTEM_VISION_2026-06-07.md`).

This is the *ruler*. Before we change how digests are built, we need to measure
how close a digest is to "A+" (plan section 1) and gate every change on it. This
harness is that measurement.

## What it is (and deliberately is NOT, yet)

It is a **golden → golden** scorer: a hand-authored *expected* (A+) digest scored
against a *captured actual* digest. It runs fully offline, with **no network, no
API key, and no import of any production module** (`main.py`, `digest_sender.py`,
`claude_parser.py`, `smart_scanner.py`, …). That is what keeps Step 1 a pure,
additive, zero-risk foundation.

It does **not** yet run the live pipeline or score real pipeline output. Two
prerequisites for that are **Step 1.5** (they touch production code, so they are
out of scope here, per plan section 9.3):

1. persist a **provenance span** on the event write path (today events carry only
   a `source_email_id`, not the verbatim text that grounds the date); and
2. add a **structured-export seam** in `main.py` so a real run can be dumped into
   the `DigestItem`/`Digest` shape this harness scores (both "faithful" admin
   paths today emit HTML, not data).

## Layout

```
eval/
  schema.py   DigestItem / Digest / GoldenCase + JSON load
  align.py    expected<->actual fuzzy alignment (NOT claimed deterministic)
  scorer.py   the A+ rubric metrics, computed AFTER alignment is fixed
  judge.py    LLM-judge interface + an offline heuristic stub (default)
  runner.py   load golden dir, score all, print/JSON report, CI-style exit code
  golden/     one JSON file per case
```

## Run it

```bash
# from the repo root of this worktree
python -m eval.runner            # human-readable report over eval/golden/*.json
python -m eval.runner --json     # machine-readable summary
pytest tests/test_eval_harness.py -q
```

Exit code is non-zero if any case fails a **hard gate** (a silent drop, a
fabrication, or an unrecoverable hidden item). **Until the golden set reaches the
size/balance bar (≥150 cases, ≥60% normal-day — plan 9.5), treat a non-zero exit
as ADVISORY, not blocking.** `runner.summarize()` reports `gate_ready` for this.

## The rubric (what each metric means)

| Metric | Meaning | Hard gate? |
|---|---|---|
| `recall` | expected items present anywhere in actual (set_aside counts) | drop ⇒ yes |
| `silent_drops` | expected items absent *and* not recoverable | **yes** |
| `fabrications` | actual **dated** items with no `source_span` | **yes** |
| `attribution_accuracy` | matched items on the correct child | no (≥ baseline) |
| `duplication` | distinct entities / visible items (1.0 = no dupes) | no (≥ baseline) |
| `recoverability` | hidden actual items that are recoverable | **must be 1.0** |
| `ordering_ndcg` | render order vs expected priority | no (≥ baseline) |
| `title_quality` | judge score (subjective) | no (≥ baseline) |

The first block (recall/silent_drops/fabrications/attribution/duplication/
recoverability) is **deterministic given a fixed alignment**. Alignment itself
(`align.py`) is fuzzy and reported honestly: items unmatched on either side are
surfaced as `silent_drops` / `unexpected_extras`, never folded silently.

## Add a golden case

1. Copy any file in `eval/golden/` and bump the `id`.
2. Set `kind`: `"normal"` for an ordinary correct day, `"failure_seed"` for a
   reproduced bug. **The set must trend toward ≥60% `normal`** so the eval catches
   regressions on the common path, not just known failures.
3. Author `expected` as the A+ digest (plan section 1). Author `actual` as what a
   system produced. Every **dated** item needs a `source_span`, or it scores as a
   fabrication.
4. **Anonymize.** These derive from real customer inboxes. Scrub names, addresses,
   and school/sender identities while preserving the structure that drives logic
   (relative dates, sender-domain→kid signal, forwarded headers). A dedicated,
   unit-tested anonymizer with a PII-review checkpoint is its own Step 1
   deliverable (plan 9.5) — it is **not** built yet; until it is, author cases by
   hand from a scrubbed transcript, never paste a raw inbox.
5. Run `pytest tests/test_eval_harness.py -q` and `python -m eval.runner`.

## Seeded cases

The initial `golden/` set is intentionally failure-biased (it seeds from
`docs/RECALL_HIDE_AUDIT_2026-06-03.md`) plus one normal day, to prove the harness
catches each failure class:

- `0001_normal_day` — clean day; passes all gates (the regression guard).
- `0002_camp_com_sender_dropped` — finding 1: `.com` camp sender silently dropped.
- `0003_undated_rsvp_renders_nowhere` — finding 2: undated RSVP rendered nowhere.
- `0004_fabricated_date_no_span` — fabrication: dated event with no grounding.
- `0005_scheduling_thread_duplication` — one appointment rendered as three rows.

This is a seed, not the gating set. Next: build the anonymizer, then grow to
≥150 cases with ≥60% normal days before this eval is allowed to block a merge.
