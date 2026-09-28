-- 0056: users.zip_code_source
--
-- Was this ZIP TYPED by the parent, or is it our best GUESS (an admin set
-- it for her, e.g. via /admin/weather/set-zip)? A guessed ZIP needs to
-- read differently on the settings page and the dashboard -- "that's our
-- best guess, change it if it's wrong" is a very different sentence from
-- "your ZIP". NULL means legacy: every ZIP that predates this column was
-- typed by the family, since there was no other way to set one before
-- this shipped, so a NULL source reads as 'typed'.
--
-- Mirrors the SQLite column added inline in database._init_db on the
-- same commit (2026-09-27).

ALTER TABLE users ADD COLUMN IF NOT EXISTS zip_code_source TEXT;
