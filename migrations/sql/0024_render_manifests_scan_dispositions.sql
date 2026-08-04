-- 0024_render_manifests_scan_dispositions
--
-- B1 phases 0-1 (2026-08-04). Two new dark-shipping tables, both behind
-- default-OFF flags:
--
--   scan_dispositions — phase 0 drop-side disposition ledger. One row per
--   email verdict the scanner reached (INCLUDING drops), for accounts in
--   weekly_number.CONSENTED_ACCOUNTS only, behind SCAN_DISPOSITIONS_ENABLED.
--   APPEND-ONLY by design (amendment B): no unique constraint on
--   (user_id, gmail_id) — the scanner rebuilds its verdict dict per scan, so
--   an upsert would overwrite the original drop reason. 90-day prune rides
--   the write path.
--
--   render_manifests — phase 1 render manifest. One row per digest send
--   attempt when RENDER_MANIFEST_ENABLED is on: the operational rows the
--   final html actually carried, conservation counts (dropped_after_emit vs
--   untraced_rows), and a state snapshot. status 'sent' links to
--   digest_history.id; 'held' / quiet-start rows carry NULL.
--
-- Mirrors the inline SQLite DDL in database.py:_init_db. Same translation
-- rules as prior migrations: BIGINT GENERATED ALWAYS AS IDENTITY for the
-- AUTOINCREMENT PK. No FK on user_id, matching precedent (0005/0006/0015/0022).

CREATE TABLE scan_dispositions (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     TEXT NOT NULL,
    gmail_id    TEXT,
    scanned_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    disposition TEXT NOT NULL,
    reason      TEXT,
    tier        TEXT,
    sender      TEXT,
    subject     TEXT
);
CREATE INDEX idx_scan_dispositions_user ON scan_dispositions(user_id, scanned_at);

CREATE TABLE render_manifests (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    digest_history_id  BIGINT,
    user_id            TEXT NOT NULL,
    sent_at            TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    local_date         TEXT,
    rows_json          TEXT,
    state_json         TEXT,
    html_row_count     INTEGER DEFAULT 0,
    manifest_row_count INTEGER DEFAULT 0,
    dropped_after_emit INTEGER DEFAULT 0,
    untraced_rows      INTEGER DEFAULT 0,
    conservation_ok    INTEGER,
    status             TEXT NOT NULL DEFAULT 'sent'
);
CREATE INDEX idx_render_manifests_user ON render_manifests(user_id, local_date);
