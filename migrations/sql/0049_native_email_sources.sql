-- Item-backed native source snapshots. Capture remains disabled until approved.
CREATE TABLE native_email_sources (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    mailbox_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL,
    encrypted_content TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, mailbox_user_id, source_id)
);
CREATE INDEX idx_native_sources_mailbox ON native_email_sources(mailbox_user_id);
