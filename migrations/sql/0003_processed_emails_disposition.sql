-- 0003_processed_emails_disposition
--
-- C1 source disposition ledger (Amendment C1, 2026-07-19). Adds three
-- nullable columns to processed_emails so a CAPTURED email carries its
-- terminal disposition + winning tier. Mirrors the inline SQLite migration
-- in database.py:_init_db (three ALTER TABLE ADD COLUMN, one per column,
-- matching the try/except-per-column house pattern on the SQLite side).
--
-- Additive + nullable, so existing rows are unaffected and no backfill is
-- needed. IF NOT EXISTS keeps this idempotent if re-applied.
ALTER TABLE processed_emails ADD COLUMN IF NOT EXISTS disposition TEXT;
ALTER TABLE processed_emails ADD COLUMN IF NOT EXISTS disposition_reason TEXT;
ALTER TABLE processed_emails ADD COLUMN IF NOT EXISTS disposition_at TIMESTAMP;
