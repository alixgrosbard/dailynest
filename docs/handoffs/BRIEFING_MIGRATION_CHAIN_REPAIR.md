# Briefing migration chain repair

> Historical record only (2026-09-16). Verified main `f871bbf4b2e92f9b4759bee2d8e97cc250a8c010` retired the Alembic/PostgreSQL migration path. Do not treat this document or its test counts as a current migration instruction or SQLite memory gate.

This is a code prerequisite for private current-engine memory work, not an instruction to migrate a live database. The owning change is [PR #423](https://github.com/alixgrosbard/dailynest/pull/423), separate from [memory PR #412](https://github.com/alixgrosbard/dailynest/pull/412).

## Historical ambiguity

Checkpoint and school-scope migrations both used revision `0046`. A database storing that revision could have either payload or both. Databases already stamped `0047` through `0050` can also be missing one payload. The version stamp alone is therefore insufficient evidence of the schema.

The repaired graph keeps checkpoint `0046`, inserts `0046_school_calendar_event_scope` before `0047`, and retains the existing numeric later revisions. Forward revision `0051` establishes both payloads for already-stamped databases. `0050` also guards the school columns before using them in its partial index, so a later historical stamp cannot skip that prerequisite.

## Safety contract

- No production stamp reset, row deletion, duplicate merging or data backfill.
- Preserve the full timestamp, child and normalized-title identity of ordinary events, plus the separate school/date/title/audience identity for school events.
- Preserve saved build and checkpoint payloads. The original checkpoint SQL remains SQLite-compatible; only the PostgreSQL reconciliation renders its existing column additions as repeat-safe operations.
- PostgreSQL transactional DDL rolls back an incompatible unique-index repair, preserving existing rows and indexes. A collision requires separately reviewed remediation; this migration does not choose a survivor.
- `0051` refuses downgrade because reversing the schema-history repair cannot safely restore the ambiguous state or collapse distinct identities.

The index replacement takes database locks. Execution against a real database requires the owning migration workflow, a verified backup/rehearsal and explicit authorization. No such execution or database-authority change is part of this PR.

## Local verification

Tests use synthetic rows on a newly initialized, dedicated local PostgreSQL 18.6 server. They require an explicit `DAILYNEST_MIGRATION_TEST_URL` with a loopback hostname, allocate isolated temporary schemas, and do not use the application's `DATABASE_URL` or shared `PG_TEST_URL`. Never point the fixture at a customer database.

The regression cases cover empty upgrades, checkpoint-only and school-only historical `0046`, both payloads under an ambiguous stamp, later revisions missing school scope, saved checkpoint preservation, separate children/times/schools/audiences, true duplicate rejection, repeated reconciliation, rollback of index changes, offline SQL generation and downgrade refusal. Main independently checked the actual earlier both-payload schema without later migration tables, comparing every original stored field across the upgrade.

```sh
env -u DATABASE_URL -u PG_TEST_URL \
  DAILYNEST_MIGRATION_TEST_URL=postgresql://ledger_test@127.0.0.1:55491/ledger_migration_repair \
  python -m pytest -q \
  tests/test_migration_chain_repair.py tests/test_schema_drift.py \
  tests/test_briefing_checkpoints.py tests/test_briefing_checkpoint_lifecycle.py \
  tests/test_digest_control_rows.py tests/test_parent_decision_clocks.py \
  tests/test_parent_decisions.py
```

Main reran that command on code and tests at `e09b757b`: **106 passed, 26 warnings, no skips**. Confidence is high from the exact runner output. The original duplicate-revision guard was reproduced failing before the repair.

The example URL identifies the disposable server used for this review. Create an isolated local fixture to reproduce it. Targeted verification is not a whole-repository CI pass, a model-backed account grade or evidence of customer delivery.
