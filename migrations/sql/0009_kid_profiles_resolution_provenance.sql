-- 0009_kid_profiles_resolution_provenance
--
-- September class audit GAP 1a (2026-07-29). A welcome-back email that names
-- the teacher but not the kid used to drop its kid_profile_signal entirely.
-- The signal is now resolvable to ONE registered kid from stores we already
-- keep (user-corrected sender binding / learned domain->school binding /
-- school name in the sender), and these two columns record HOW, so a wrong
-- write is auditable and revocable.
--
-- Mirrors the inline SQLite migration in database.py:_init_db (one ALTER
-- TABLE ADD COLUMN per column, matching the try/except-per-column house
-- pattern on the SQLite side).
--
-- Additive + nullable, so existing rows are unaffected and no backfill is
-- needed. IF NOT EXISTS keeps this idempotent if re-applied.
ALTER TABLE kid_profiles ADD COLUMN IF NOT EXISTS last_resolution_source TEXT;
ALTER TABLE kid_profiles ADD COLUMN IF NOT EXISTS last_resolution_detail TEXT;
