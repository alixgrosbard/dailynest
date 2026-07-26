-- 0007_preview_mode_and_waves
--
-- Mirrors the three inline ALTER TABLE ADD COLUMN additions database.py's
-- _init_db() makes for preview mode + founding-member waves (2026-07-25),
-- so the Postgres schema does not drift from SQLite. Caught by
-- tests/test_schema_drift.py::test_every_sqlite_column_has_an_alembic_migration
-- in the same session the columns were added -- which is the guard working.
--
--   users.preview_until (database.py:~910) — TEXT. 'always', or an ISO date
--   (YYYY-MM-DD) that the preview expires at end of. NULL = live delivery.
--   A family in preview has their digest built exactly as normal and
--   delivered to the review address instead of to them, so we can find
--   errors in a real inbox before that family's first impression.
--
--   users.preview_started_at (database.py:~914) — TIMESTAMP. Stamped once,
--   on the first time preview is switched on, and never overwritten.
--
--   users.wave_start_date (database.py:~918) — TEXT. ISO date this
--   founding-member household's wave opens; drives when preview ends and
--   real delivery begins.
--
-- All three are additive + nullable, so existing rows are unaffected and no
-- backfill is needed. IF NOT EXISTS keeps this idempotent if re-applied.
ALTER TABLE users ADD COLUMN IF NOT EXISTS preview_until TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS preview_started_at TIMESTAMP;
ALTER TABLE users ADD COLUMN IF NOT EXISTS wave_start_date TEXT;
