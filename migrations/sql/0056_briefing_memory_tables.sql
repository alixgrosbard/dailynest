-- 0056_briefing_memory_tables
--
-- Durable Letter Ledger context and source-admission tables. These tables
-- were added to SQLite in database.py and must exist in the Postgres schema
-- before the memory repair can be enabled there.

CREATE TABLE IF NOT EXISTS briefing_context_facts (
    user_id TEXT NOT NULL REFERENCES users(id),
    context_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK(revision >= 0),
    accepted_fields_json TEXT NOT NULL,
    source_mailbox_user_id TEXT NOT NULL,
    source_email_id TEXT NOT NULL,
    source_timestamp TEXT NOT NULL,
    source_version TEXT NOT NULL,
    evidence_records_json TEXT NOT NULL,
    relationships_json TEXT NOT NULL DEFAULT '[]',
    lifecycle_status TEXT NOT NULL,
    originating_build_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, context_id)
);
CREATE INDEX IF NOT EXISTS idx_briefing_context_user
    ON briefing_context_facts(user_id, lifecycle_status);

CREATE TABLE IF NOT EXISTS briefing_memory_receipts (
    user_id TEXT NOT NULL REFERENCES users(id),
    build_id TEXT NOT NULL,
    decision_key TEXT NOT NULL,
    input_fingerprint TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, build_id, decision_key)
);
CREATE INDEX IF NOT EXISTS idx_briefing_memory_receipts_build
    ON briefing_memory_receipts(user_id, build_id);

CREATE TABLE IF NOT EXISTS briefing_context_parent_decisions (
    sequence_id BIGSERIAL PRIMARY KEY,
    decision_id TEXT NOT NULL UNIQUE,
    user_id TEXT NOT NULL REFERENCES users(id),
    context_id TEXT NOT NULL,
    decision_action TEXT NOT NULL CHECK(decision_action IN ('hide')),
    prior_lifecycle_status TEXT NOT NULL,
    applied_lifecycle_status TEXT NOT NULL,
    prior_revision INTEGER NOT NULL,
    applied_revision INTEGER NOT NULL,
    applied_at TEXT NOT NULL,
    undone_at TEXT,
    undo_applied_revision INTEGER,
    undo_result TEXT
);
CREATE INDEX IF NOT EXISTS idx_briefing_context_parent_item
    ON briefing_context_parent_decisions(user_id, context_id, sequence_id);
CREATE INDEX IF NOT EXISTS idx_briefing_context_parent_active
    ON briefing_context_parent_decisions(user_id, context_id, undone_at);

CREATE TABLE IF NOT EXISTS briefing_memory_source_admissions (
    user_id TEXT NOT NULL REFERENCES users(id),
    source_email_id TEXT NOT NULL,
    source_mailbox_user_id TEXT NOT NULL,
    source_timestamp TEXT NOT NULL,
    source_version TEXT NOT NULL,
    original_build_id TEXT NOT NULL,
    manifest_json TEXT NOT NULL,
    manifest_checksum TEXT NOT NULL,
    manifest_digest TEXT NOT NULL,
    manifest_schema INTEGER NOT NULL,
    accepted_at TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('pending', 'complete')),
    completed_at TEXT,
    PRIMARY KEY (user_id, source_email_id, source_mailbox_user_id,
                 source_timestamp, source_version)
);
CREATE INDEX IF NOT EXISTS idx_briefing_memory_admissions_user
    ON briefing_memory_source_admissions(user_id, state);
