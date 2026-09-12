CREATE TABLE IF NOT EXISTS classroom_opening_receipts (
    user_id TEXT NOT NULL,
    source_key TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id, source_key)
);
