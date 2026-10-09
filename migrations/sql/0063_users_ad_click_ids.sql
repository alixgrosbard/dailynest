-- 0063: users.utm_term, users.fbclid, users.gclid
--
-- The search keyword and the Meta / Google click ids a new account arrived
-- with, so a signup can be tied back to the exact ad click. All nullable:
-- organic signups and every account that predates this column get NULL.
--
-- Mirrors the SQLite columns added inline in database._init_db on the
-- same commit (2026-10-09).

ALTER TABLE users ADD COLUMN IF NOT EXISTS utm_term TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS fbclid TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS gclid TEXT;
