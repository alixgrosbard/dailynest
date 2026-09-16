-- Durable owner-scoped source admission for current-engine context proposals.
-- It deliberately has no briefing_builds/checkpoints foreign key.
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
    state TEXT NOT NULL CHECK (state IN ('pending', 'complete')),
    completed_at TEXT,
    PRIMARY KEY (user_id, source_email_id, source_mailbox_user_id,
                 source_timestamp, source_version)
);

CREATE INDEX IF NOT EXISTS idx_briefing_memory_admissions_user
    ON briefing_memory_source_admissions(user_id, state);
