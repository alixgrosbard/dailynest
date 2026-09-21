-- 0055: users.zip_code
--
-- The 5-digit US ZIP a parent types on Digest Settings, so the briefing
-- can tell her what to dress the kids in. `users.timezone` is the only
-- location we had before this and America/New_York covers Boston to
-- Miami, so a forecast built from it would confidently be for the wrong
-- town. NULL means no weather line; nothing is ever guessed.
--
-- Mirrors the SQLite column added inline in database._init_db on the
-- same commit (2026-09-20).

ALTER TABLE users ADD COLUMN IF NOT EXISTS zip_code TEXT;
