# Canary AI fixtures

This directory holds `ai_cache.json` — the recorded outputs of the two
AI-dependent pipeline stages (scanner classification + parser extraction) for
the Maple corpus. It is what makes `--replay` deterministic and offline (no
`ANTHROPIC_API_KEY`, no network) so CI can run the canary on every push.

`ai_cache.json` is **not committed yet** — it is produced by a one-time,
human-triggered record run against the real model:

```bash
export ANTHROPIC_API_KEY=sk-...        # a real key
python -m eval.canary.run_canary --record
```

Recording writes `ai_cache.json` here. Commit it. From then on
`python -m eval.canary.run_canary --replay` (and the CI test
`tests/test_canary_harness.py::test_replay_end_to_end_all_scored_green`) run
green with no key.

Re-record whenever you edit a corpus email's `subject`/`sender`/`body` (the
cache is keyed by a content hash of each stage's input, so an edited email
reports a loud cache MISS instead of silently replaying a stale answer) or when
you deliberately want to refresh against a newer model.

Record ideally with the wall clock at the family's `frozen_today`
(`2026-07-06`) so the parser's internal "today" matches the corpus offsets. If
`freezegun` is installed the runner will use it; otherwise run on that date or
accept that same-day/past-date framing may differ slightly from a future
re-record.
