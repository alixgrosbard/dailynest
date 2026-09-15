# Task 2 report: current-engine memory writer adapter

## Status

Implemented the private, proposal-only memory adapter on top of the existing
oneshot writer. Normal calls remain on the legacy prompt/checkpoint shape when
`memory_snapshot` is omitted. `persist=True` with a snapshot is rejected until
the authoritative Task 3 persistence contract exists.

## Interface

`briefing_memory.validate_memory_decisions(snapshot, decisions,
current_sources, reviewed_refs=())` returns `accepted`, `rejected`,
`reviewed_refs`, and `unaccounted`. The accepted mutation schema contains the
exact `memory_ref`, `item_id`, `kind`, integer `revision`, `action`, `reason`,
`values`, current source identity, source timestamp, evidence quote, and field
quotes where supplied.

`oneshot_digest.run_oneshot_digest(..., memory_snapshot=None)` is the opt-in
runner seam. The snapshot owner and `as_of` day are checked before model work;
the caller's owner cannot override the snapshot owner. Empty email input still
uses the same writer when typed facts are present.

Typed memory pages contain up to 24 full facts plus a compact all-reference
identity index. Each page records page refs, all supplied refs, page count,
index capacity, and serialized page capacity. The identity index has a 16,000
character budget and each serialized page has a 32,768 character budget. An
overflow fails before a provider call and reports the supplied refs as pending
unaccounted refs. This is bounded preflight, not durable resume.

The private proposal contract permits only `keep` and `update`. `resolve` and
`merge` are explicitly rejected as `unsupported_action` pending Task 3
transactional semantics. Updates require nonempty string values, current
source identity and clock, newer source timestamp, source quote, and a
source-backed quote for every changed field. Hidden, dismissed, done, canceled,
parent-protected, stale, malformed, cross-mailbox, unknown-ref, and wrong-kind
claims fail closed. Deliberately stripped and all-day dates are not restored by
writer-side timezone normalization.

Exact memory identity is carried through normalization and consolidation. A
memory row is bound by exact ref, kind, item id, and revision, and invalid
claims have trusted source/control/provenance markers cleared. Invalid memory
rows stay readable and are excluded from generic email source binding. Later
source chunks and one-shot right-split retries receive the identity bridge
without repeating all full memory facts.

## TDD evidence

Initial RED: the new writer suite failed at collection with `ImportError` for
the missing `validate_memory_decisions` contract.

Round-2 RED cases reproduced malformed/empty updates, unsupported lifecycle
actions, trusted identity clearing, oversized memory pages, and stripped-date
restoration. The later-source integration test first failed because the test
claimed the wrong stored source id; it now exercises real `_brief_chunk`
normalization and validates an accepted date update from a later source chunk.

Final focused command:

```text
/private/tmp/dailynest-343-venv/bin/python -m pytest -q tests/test_briefing_memory_writer.py
47 passed in 0.46s
```

Final related command:

```text
/private/tmp/dailynest-343-venv/bin/python -m pytest -q tests/test_briefing_memory.py tests/test_oneshot_source_binding.py tests/test_oneshot_digest.py tests/test_briefing_state.py
152 passed, 40 warnings in 4.09s

The focused and related commands together cover 199 passing tests.
```

The warnings are existing datetime deprecations and the expected missing
`SECRET_KEY` test warning. Parent independently ran the broader discoverable
oneshot/source suite at 669 passed, 1 failed, 23 warnings; the sole failure was
the existing `test_horace_mann_pdf_ingest_reaches_active` baseline assertion,
also reproduced against clean `8c6f61bd` and unrelated to this diff.

## Changed files

- `briefing_memory.py`: strict proposal validator and accounting contract.
- `oneshot_digest.py`: optional typed-memory prompt, paging, exact binding,
  runner wiring, preflight capacity guard, and default-path compatibility.
- `tests/test_briefing_memory_writer.py`: contract, runner, paging, source
  binding, capacity, timezone, and retry regression coverage.

## Self-review and limits

- No extractor, title deduplication, silent cap, downstream semantic rewrite,
  persistence, provider call, customer database write, send, merge, push, or
  Notion operation was added.
- Default prompt and checkpoint inputs are unchanged when no snapshot is
  supplied. Parent compared four prompt cases and real daily/chunk/gathered
  checkpoint inputs byte-for-byte against the original builders.
- This slice does not apply proposals, resume interrupted pages durably, or
  handle arbitrarily large snapshots. A snapshot exceeding the explicit index
  or serialized-page budgets fails closed before model work.
- Resolve and merge are intentionally deferred to Task 3, including target
  owner/parent/source-clock and lifecycle semantics.
- Legacy source mailbox provenance remains unknown and is never promoted or
  mixed with typed memory evidence.
