-- Stored picture transcriptions, reused across days per mailbox
-- (attachment_transcripts.py, AI-cost plan Step C). Mirrors
-- attachment_transcripts.SCHEMA_SQL / INDEX_SQL exactly.
CREATE TABLE IF NOT EXISTS attachment_transcripts (
    user_id TEXT NOT NULL,
    content_key TEXT NOT NULL,
    extractor_version TEXT NOT NULL,
    status TEXT NOT NULL,
    text_encrypted TEXT,
    text_sha256 TEXT,
    text_chars INTEGER,
    claim_token TEXT,
    claim_expires_at TEXT,
    caller TEXT,
    first_message_id TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT,
    last_used_at TEXT NOT NULL,
    use_count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, content_key, extractor_version)
);

CREATE INDEX IF NOT EXISTS idx_attachment_transcripts_last_used
    ON attachment_transcripts(last_used_at);
