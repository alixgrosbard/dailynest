-- 0054_uploaded_sources_and_school_calendar_source_url
--
-- Two gaps found restoring the Postgres twin after PR #433 accidentally
-- deleted it (2026-09-16..09-19): both landed in database.py's SQLite
-- _init_db in the six days the twin was gone, with no migration.
--
-- (1) uploaded_sources (`baa60a30`, "Retain confirmed upload sources for
--     later viewing"): encrypted, owner-bound originals for confirmed
--     calendar uploads. Mirrors uploaded_sources.py's ensure_schema()
--     exactly, same pattern as submitted_sources (0048) and
--     native_email_sources (0049).
--
-- (2) school_calendars.source_url (`d58b542d`, "Add independent school
--     calendar source URLs"): a verified public source, independent from
--     the refresh feed_url.

CREATE TABLE IF NOT EXISTS uploaded_sources (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL,
    submitting_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    encrypted_content TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, source_id)
);
CREATE INDEX IF NOT EXISTS idx_uploaded_sources_user ON uploaded_sources(user_id);

ALTER TABLE school_calendars ADD COLUMN IF NOT EXISTS source_url TEXT;
