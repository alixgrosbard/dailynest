-- 0060: the overnight "are our fixes holding?" check (fix_check.py)
--
-- fix_check._ensure_schema creates these three tables at RUNTIME on SQLite,
-- so a Postgres built from Alembic alone would not have them and the
-- backfill could not copy them. Types mirror the SQLite DDL one for one;
-- every timestamp is TEXT on purpose (the module writes and compares
-- tz-aware ISO-8601 strings), the same choice as 0058.

CREATE TABLE IF NOT EXISTS fix_check_checklists (
    report_date TEXT PRIMARY KEY,
    checklist_hash TEXT NOT NULL,
    items_json TEXT NOT NULL,
    letters_total INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fix_check_results (
    receipt_id TEXT NOT NULL,
    checklist_hash TEXT NOT NULL,
    report_date TEXT NOT NULL,
    email TEXT,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 1,
    hits_json TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    PRIMARY KEY (receipt_id, checklist_hash)
);

CREATE INDEX IF NOT EXISTS idx_fix_check_results_day
    ON fix_check_results(report_date, checklist_hash);

CREATE TABLE IF NOT EXISTS fix_check_leases (
    report_date TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
