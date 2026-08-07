-- 0025_census_bodies_and_manifest_op_rows
--
-- B1 phase 2a (2026-08-07). One new dark-shipping table and two additive
-- columns on an existing dark-shipping one.
--
--   census_bodies — the parser-ready BODY of each CAPTURED email, for
--   accounts in weekly_number.CONSENTED_ACCOUNTS only, behind
--   CENSUS_BODY_CAPTURE_ENABLED (default OFF). Stored rather than
--   re-fetched at grade time because the parser read a SPECIFIC byte string
--   and its failure to extract must be judged against THAT string:
--   link_fetcher splices live-fetched URL text into the body at scan time
--   and the parser raises its own truncation cap when it sees that marker,
--   so a re-fetch of a changed or 404'd URL grades different text.
--
--   This is the only place the product retains customer email CONTENT at
--   rest, so the guards are part of the contract and live in
--   database.log_census_bodies_batch: 12,000-char per-row cap (the parser's
--   own max_body_length), 42-day retention pruned on the write path, and a
--   120 MB total byte budget that REFUSES writes loudly rather than filling
--   the disk. UNIQUE(user_id, gmail_id) makes a re-scan replace rather than
--   accumulate — unlike scan_dispositions, one email's body is ONE fact,
--   not a second verdict.
--
--   render_manifests.op_row_count — the renderer's OWN body-true operational
--   row count (_v2_rendered_op_row_count), computed after every fold, trim
--   and re-render. op_row_count != manifest_row_count is a standing
--   automatic assertion that an operational row producer exists that nobody
--   marked with a manifest marker. NULL means the send predates the column
--   or the renderer could not derive it — never 0.
--
--   render_manifests.tray_json — the hidden-items footer's items as the send
--   saw them. The tray is a DB fact, not an HTML fact: the footer renders
--   ONE collapsed summary line plus a signed link, so the individual items
--   are not in the html at all and per-item markers would produce exactly
--   zero manifest rows. Stored OUTSIDE the conservation ledger; a tray entry
--   never enters R, F, manifest_row_count or op_row_count.
--
-- Mirrors the inline SQLite DDL in database.py:_init_db. Same translation
-- rules as prior migrations: BIGINT GENERATED ALWAYS AS IDENTITY for the
-- AUTOINCREMENT PK, no FK on user_id (precedent 0005/0006/0015/0022/0024).

CREATE TABLE census_bodies (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id          TEXT NOT NULL,
    gmail_id         TEXT NOT NULL,
    captured_at      TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    sent_at          TEXT,
    subject          TEXT,
    sender           TEXT,
    body             TEXT,
    body_chars       INTEGER,
    parser_truncated INTEGER DEFAULT 0,
    UNIQUE (user_id, gmail_id)
);
CREATE INDEX idx_census_bodies_user ON census_bodies(user_id, captured_at);

ALTER TABLE render_manifests ADD COLUMN op_row_count INTEGER;
ALTER TABLE render_manifests ADD COLUMN tray_json TEXT;
