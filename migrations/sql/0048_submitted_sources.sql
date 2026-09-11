-- Frozen migration SQL, shared by Alembic execution and the schema drift guard.
CREATE TABLE submitted_sources (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL,
    submitting_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source_kind TEXT NOT NULL CHECK (source_kind = 'forwarded_email'),
    encrypted_content TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, source_id)
);
CREATE INDEX idx_submitted_sources_submitter ON submitted_sources(submitting_user_id);
ALTER TABLE pending_events ADD COLUMN source_mailbox_user_id TEXT;
ALTER TABLE action_items ADD COLUMN source_mailbox_user_id TEXT;
