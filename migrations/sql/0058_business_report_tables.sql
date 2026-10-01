-- 0058: Business Report tables + qa_findings worklist columns
--
-- Schema parity with the SQLite database ahead of the cutover
-- (docs/postgres/CUTOVER_PLAN.md). Three tables and eight qa_findings
-- columns were created only at RUNTIME on SQLite, by the Business Report
-- modules' own ensure-schema functions, and so never had an Alembic
-- migration. scripts/postgres_backfill.py copies every SQLite table, so a
-- real SQLite file would have failed the backfill (or, worse, silently
-- skipped them) on a Postgres built only from Alembic:
--
--   business_report_quality_reviews  <- business_report_quality._ensure_schema
--   business_report_quality_leases   <- business_report_prepare._ensure_lease_schema
--   business_repair_classes          <- business_report_repairs.ensure_schema
--   qa_findings (8 columns)          <- business_report_repairs.ensure_schema
--
-- Types mirror the SQLite DDL one for one. Every timestamp in these
-- tables is TEXT on purpose, not TIMESTAMP: the modules write tz-aware
-- ISO-8601 strings (datetime.isoformat(), "...+00:00") and read them back
-- as strings, compare them as strings (reviewed_at >= ?) or hash them, the
-- same reason briefing_builds (0046) and briefing_schedule_changes (0045)
-- keep TEXT. INTEGER stays INTEGER for 0/1 flags (0001 translation rules).
-- qa_findings.created_at is the one real TIMESTAMP and is already there.
--
-- The unique index on qa_findings(finding_key) matters: the Business
-- Report sync inserts with ON CONFLICT (finding_key) DO NOTHING.
--
-- NOT created here, on purpose: judge_restore_log and sms_debug_capture
-- (a one-off admin audit trail and a self-pruning 20-row debug buffer;
-- both are in scripts/postgres_backfill.py SKIP_TABLES).

CREATE TABLE IF NOT EXISTS business_report_quality_reviews (
    receipt_id TEXT PRIMARY KEY,
    user_id TEXT,
    email TEXT,
    sent_at TEXT,
    html_sha256 TEXT NOT NULL,
    rubric_version TEXT NOT NULL,
    delivery_facts_json TEXT NOT NULL,
    source_ids_json TEXT NOT NULL,
    source_hashes_json TEXT NOT NULL,
    source_scope_complete INTEGER NOT NULL DEFAULT 0,
    review_status TEXT NOT NULL,
    grade TEXT NOT NULL,
    findings_json TEXT NOT NULL,
    notes_json TEXT NOT NULL,
    reviewed_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_business_quality_reviewed
    ON business_report_quality_reviews(reviewed_at);

CREATE TABLE IF NOT EXISTS business_report_quality_leases (
    report_date TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS business_repair_classes (
    class_key TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',
    provisional INTEGER NOT NULL DEFAULT 1,
    cause TEXT,
    proposed_fix TEXT,
    proposal_hash TEXT,
    proposal_email_id TEXT,
    approval_ref TEXT,
    approved_at TEXT,
    task_url TEXT,
    test_evidence TEXT,
    tested_at TEXT,
    merged_sha TEXT,
    merged_at TEXT,
    live_sha TEXT,
    live_at TEXT,
    verified_receipt_id TEXT,
    verified_html_sha256 TEXT,
    verified_source_id TEXT,
    verified_source_hash TEXT,
    proof_note TEXT,
    verified_at TEXT,
    correction_recommended INTEGER NOT NULL DEFAULT 0,
    correction_status TEXT NOT NULL DEFAULT 'none',
    correction_reason TEXT,
    correction_draft TEXT,
    correction_email_id TEXT,
    correction_approval_ref TEXT,
    correction_history_json TEXT NOT NULL DEFAULT '[]',
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    merged_into TEXT
);

ALTER TABLE qa_findings ADD COLUMN IF NOT EXISTS origin TEXT NOT NULL DEFAULT 'digest_qa';
ALTER TABLE qa_findings ADD COLUMN IF NOT EXISTS finding_key TEXT;
ALTER TABLE qa_findings ADD COLUMN IF NOT EXISTS receipt_id TEXT;
ALTER TABLE qa_findings ADD COLUMN IF NOT EXISTS user_id TEXT;
ALTER TABLE qa_findings ADD COLUMN IF NOT EXISTS category TEXT;
ALTER TABLE qa_findings ADD COLUMN IF NOT EXISTS evidence_json TEXT;
ALTER TABLE qa_findings ADD COLUMN IF NOT EXISTS class_key TEXT;
ALTER TABLE qa_findings ADD COLUMN IF NOT EXISTS delivered_at TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS idx_business_finding_key
    ON qa_findings(finding_key);

CREATE INDEX IF NOT EXISTS idx_business_finding_class
    ON qa_findings(class_key);
