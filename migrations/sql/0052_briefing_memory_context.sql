-- Private facts that are neither calendar events nor to-do actions.
CREATE TABLE IF NOT EXISTS briefing_context_facts (
    user_id TEXT NOT NULL REFERENCES users(id),
    context_id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 0),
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
