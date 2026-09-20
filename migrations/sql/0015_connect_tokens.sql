-- 0015_connect_tokens
--
-- The mailed "connect your Gmail" link (2026-07-31, email-first signup
-- foundation). Signup on a phone opens inside Instagram's in-app browser,
-- where Google OAuth cannot see a saved password. The fix is to mail the
-- parent a link: she taps it from her Mail app, which opens her REAL default
-- browser, and Google signs her in with one tap. One row here per link sent.
--
-- The raw token is NEVER stored. This table holds only its sha256, so a DB
-- dump, a backup, or an admin screen can never yield a working link. The raw
-- value exists in the URL in her email and nowhere else.
--
--   consumed_at  stamped by the ATTACH (the OAuth callback), NOT by the GET.
--                Gmail and Apple Mail prefetch links to build previews, so a
--                one-shot GET would be burned before she ever taps it.
--   revoked_at   stamped on every prior live token when a new one is minted,
--                so only the newest link works.
--   expires_at   7 days out. Fifteen minutes is hostile to a mother who
--                checks her mail after bedtime.
--
-- Mirrors the inline SQLite DDL in database.py:_init_db. Same translation
-- rules as 0001: BIGINT GENERATED ALWAYS AS IDENTITY for the AUTOINCREMENT
-- PK. No FK on user_id, matching the SQLite side and 0005/0006's precedent.

CREATE TABLE connect_tokens (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     TEXT NOT NULL,
    token_hash  TEXT NOT NULL UNIQUE,
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    expires_at  TIMESTAMP,
    consumed_at TIMESTAMP,
    revoked_at  TIMESTAMP
);
CREATE INDEX idx_connect_tokens_user ON connect_tokens(user_id, created_at);
