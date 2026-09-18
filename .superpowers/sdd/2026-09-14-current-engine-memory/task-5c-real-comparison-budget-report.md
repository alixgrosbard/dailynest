# Task 5C report: fair bounded real-comparison budgets

## Status

Implemented and locally verified on base `76b02cb370c0f2a2aaf6cc1aa0d408feedaf36e8`.
The private comparison now gives baseline and memory separate, equal arm
budgets while keeping one shared transport, aggregate ceiling, and
comparison-wide deadline. The runner remains a no-send, task-owned rehearsal
and is not account-quality or deployment evidence.

## What changed

- Added `ComparisonBudget`, which starts once for the comparison and enforces
  aggregate wire-attempt, requested-output-token, input-character, and
  wall-clock ceilings.
- Changed each real-provider arm to use its own lazy-starting `_Budget` and
  `RelayMessagesClient`. Baseline reservations no longer consume memory's
  output, input, attempt, or arm-local elapsed budget.
- Kept one relay transport and one terminal transport state. A timeout or
  relay failure is globally terminal; later arms fail before reservation and
  do not create a second provider-call record.
- Added arm and aggregate configured ceilings, observed counters, elapsed
  budget state, and incomplete reasons to provider results and per-day
  evidence. Existing aggregate fields remain and equal the aggregate
  coordinator counters.
- Kept the existing endpoint/model allowlists, 8,192 per-request ceiling,
  relay timeout ceiling, input checks, task-root/database guards, malformed
  and truncated-response handling, credential isolation, and cleanup.

## TDD evidence

Tests were written before production changes.

The first attempted command used the environment's unavailable `python`
executable and failed at the shell:

```text
python -m pytest -q tests/test_current_engine_memory_real_provider.py -k 'comparison_arm_budgets or comparison_memory_budget or comparison_aggregate_accounting or comparison_deadline_can_stop or arm_deadline_starts or arm_budget_exhaustion or terminal_transport_failure_is_global or comparison_result_exposes_arm'
zsh:1: command not found: python
```

The corrected RED command ran before production changes:

```text
python3 -m pytest -q tests/test_current_engine_memory_real_provider.py -k 'comparison_arm_budgets or comparison_memory_budget or comparison_aggregate_accounting or comparison_deadline_can_stop or arm_deadline_starts or arm_budget_exhaustion or terminal_transport_failure_is_global or comparison_result_exposes_arm'
```

Captured RED: `8 failed, 19 deselected, 1 warning`. The focused tests failed
on the missing `ComparisonBudget` API and the result accounting test failed
on the missing provider arm accounting (`KeyError: 'arms'`).

Focused GREEN:

```text
8 passed, 19 deselected, 1 warning
```

The existing real-provider module after the implementation:

```text
27 passed, 1 warning
```

## Verification

Required runner, rehearsal, replay, review, safety, and archive suites:

```text
python3 -m pytest -q tests/test_current_engine_memory_real_provider.py tests/test_current_engine_memory_rehearsal.py tests/test_current_engine_memory_replay.py tests/test_current_engine_memory_replay_review.py tests/test_digest_safety_gate.py tests/test_digests_archive.py
205 passed, 2 xfailed, 1 warning
```

Static checks:

```text
python3 -m ruff check current_engine_memory_real_provider.py current_engine_memory_replay.py tests/test_current_engine_memory_real_provider.py
All checks passed!

python3 -m compileall -q current_engine_memory_real_provider.py current_engine_memory_replay.py tests/test_current_engine_memory_real_provider.py
passed

git diff --check
passed
```

The one warning is the existing urllib3 LibreSSL warning. No real provider,
Render, network, email, customer database, Notion, deployment, push, or merge
operation was performed. All provider behavior used fake transports or the
existing mocked relay HTTP tests.

## Configured ceiling math

For the default `GrokProviderLimits` profile:

| Ceiling | Each arm | Aggregate comparison |
|---|---:|---:|
| Wire attempts | 12 | 24 = 12 + 12 |
| Requested output tokens | 32,768 | 65,536 = 32,768 + 32,768 |
| Input characters | 1,000,000 | 2,000,000 = 1,000,000 + 1,000,000 |
| Output tokens per request | 8,192 | 8,192 per request, unchanged |
| Request timeout | 90 seconds | Each wire call is also bounded by the shared remaining deadline |
| Arm-local elapsed deadline | 600 seconds | Starts lazily per arm |
| Comparison-wide elapsed deadline | Not additive | 600 seconds by default, hard maximum 1,800 seconds |

The comparison-wide deadline is one wall-clock allowance, not two sequential
arm allowances. The relay's independent hard timeout ceiling remains 600
seconds, and the per-request output ceiling remains 8,192 tokens.

## Concerns and limits

- This is a reviewed runner candidate only. It does not authorize or perform
  the account rerun, provider call, flag activation, merge, or deployment.
- The aggregate token, input, and attempt ceilings are the exact sum of the
  two equal arm ceilings. A comparison-wide deadline or aggregate budget
  failure is recorded with the affected arm and does not invent a wire
  attempt.
- A terminal relay failure is represented as global transport unavailability;
  the later arm remains incomplete but is not counted as an independent
  provider rejection or provider call.

## Review round 1: RED/GREEN evidence

The review regressions were written before the round-1 production changes.

RED command:

```text
python3 -m pytest -q tests/test_current_engine_memory_real_provider.py -k 'persisted_evidence_contains or arm_input_character_exhaustion or arm_wire_attempt_exhaustion or transport_returning_after_deadline or terminal_relay_cleanup'
```

Captured RED: `2 failed, 3 passed, 27 deselected, 1 warning`. The persisted
evidence assertion failed because `provider_status` had no nested arm and
aggregate snapshots. The late-response assertion failed because a fake
transport returning after the deadline was accepted instead of being marked
timeout/terminal. The input exhaustion, attempt exhaustion, and cleanup
tests were already green against the prior implementation.

Review-round GREEN command:

```text
python3 -m pytest -q tests/test_current_engine_memory_real_provider.py -k 'persisted_evidence_contains or arm_input_character_exhaustion or arm_wire_attempt_exhaustion or transport_returning_after_deadline or terminal_relay_cleanup'
5 passed, 27 deselected, 1 warning
```

The full real-provider module then passed `32 passed, 1 warning`. The
comparison deadline regression now removes the positive timeout floor, checks
remaining arm and comparison time before the wire, rechecks after transport,
marks late responses as timeout and globally terminal, and records no extra
reservation after terminality. Persisted day evidence keeps the historical
top-level arm counters and now also contains `provider_status.arm` and
`provider_status.aggregate`, each with counters, configured ceilings, elapsed
state, and incomplete reasons.

Round-1 required verification after the fixes:

```text
python3 -m pytest -q tests/test_current_engine_memory_real_provider.py tests/test_current_engine_memory_rehearsal.py tests/test_current_engine_memory_replay.py tests/test_current_engine_memory_replay_review.py tests/test_digest_safety_gate.py tests/test_digests_archive.py
210 passed, 2 xfailed, 1 warning

python3 -m ruff check current_engine_memory_real_provider.py current_engine_memory_replay.py tests/test_current_engine_memory_real_provider.py
All checks passed!

python3 -m compileall -q current_engine_memory_real_provider.py current_engine_memory_replay.py tests/test_current_engine_memory_real_provider.py
passed

git diff --check
passed
```

The warning remains the existing urllib3 LibreSSL warning. Round 1 used only
fake transports, fake clocks, fake relay processes, and monkeypatched cleanup.

## Review round 2: RED/GREEN evidence

Round-2 RED was run against `a90adaf1` after adding the new compatibility,
healthy-first-arm, actual-pipe-cleanup, and result-attribution assertions:

```text
python3 -m pytest -q tests/test_current_engine_memory_real_provider.py -k 'persisted_evidence_contains or comparison_deadline_can_stop or terminal_relay_cleanup or run_result_attributes'
4 failed, 1 passed, 29 deselected, 1 warning
```

The failures were: legacy `provider_status.arm` was overwritten with an
object, actual `_PipeRelay` plus runner cleanup called `close_grok_relay`
twice, and the two result tests had no explicit arm-attribution mapping. The
healthy-first-arm deadline contract passed as a test-only correction. The
earlier unit tests for input and attempt exhaustion were coverage-only; this
round is the first RED evidence for the required result-level attribution.

Round-2 GREEN:

```text
python3 -m pytest -q tests/test_current_engine_memory_real_provider.py -k 'persisted_evidence_contains or comparison_deadline_can_stop or terminal_relay_cleanup or run_result_attributes'
5 passed, 29 deselected, 1 warning

python3 -m pytest -q tests/test_current_engine_memory_real_provider.py
34 passed, 1 warning
```

The final required verification was:

```text
python3 -m pytest -q tests/test_current_engine_memory_real_provider.py tests/test_current_engine_memory_rehearsal.py tests/test_current_engine_memory_replay.py tests/test_current_engine_memory_replay_review.py tests/test_digest_safety_gate.py tests/test_digests_archive.py
212 passed, 2 xfailed, 1 warning

python3 -m ruff check current_engine_memory_real_provider.py current_engine_memory_replay.py tests/test_current_engine_memory_real_provider.py
All checks passed!

python3 -m compileall -q current_engine_memory_real_provider.py current_engine_memory_replay.py tests/test_current_engine_memory_real_provider.py
passed

git diff --check
passed
```

Round 2 preserves `provider_status.arm` as the legacy arm-name string and
uses `arm_accounting` and `aggregate_accounting` for the new nested snapshots.
`incomplete_reasons_by_arm` is exposed in the provider result and identifies
input-character and wire-attempt exhaustion without parsing error text. The
actual `_PipeRelay` failure path and runner `finally` share one cached cleanup
path, so the underlying close operation occurs once.
