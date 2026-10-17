-- 0062_unsubscribe_scopes
--
-- Every customer email carries a working unsubscribe (2026-10-07).
--
--   users.digest_copy_stopped_at -- a household PARTNER stopped THEIR OWN copy
--                                   of the household letter (NULL = still
--                                   receiving). Lives on the partner's own
--                                   row; digests_stopped_at (on the primary)
--                                   still stops the whole letter. The send
--                                   path skips that one address.
--   email_suppressions           -- addresses with NO account that opted out of
--                                   household-invite, partner-invite, waitlist
--                                   and Mother's Day sample mail, through the
--                                   signed /unsubscribe/address link.
--
-- Mirrors the inline SQLite migration in database.py:_init_db. Additive;
-- IF NOT EXISTS keeps it idempotent.
ALTER TABLE users ADD COLUMN IF NOT EXISTS digest_copy_stopped_at TIMESTAMP;
CREATE TABLE IF NOT EXISTS email_suppressions (
    email TEXT PRIMARY KEY,
    source TEXT,
    created_at TIMESTAMP DEFAULT NOW()
);
