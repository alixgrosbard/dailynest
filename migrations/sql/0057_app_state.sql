-- 0057: app_state
--
-- One key, one small text value. Run-now tokens ("the same token never
-- fires twice") and once-a-day claims used to be dot-files beside
-- dailynest.db on the Render disk, which keeps the web service pinned to
-- that disk and so makes every deploy a stop-then-start
-- (docs/postgres/DISK_FILES_INVENTORY.md, step 2). The value is plain text,
-- not JSON: a token string, a YYYY-MM-DD day, or a small marker.
--
-- Not per-user, so it is not on the user-id cleanup list. Mirrors the
-- SQLite table created inline in database._init_db on the same commit.

CREATE TABLE IF NOT EXISTS app_state (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
