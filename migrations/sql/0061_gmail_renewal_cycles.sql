-- Verified Google notice metadata only. Never store message bodies or links.
CREATE TABLE IF NOT EXISTS gmail_renewal_cycles (
    user_id TEXT NOT NULL,
    expiry_date TEXT NOT NULL,
    notice_message_id TEXT NOT NULL,
    notice_received_at TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    link_opened_at TEXT,
    consent_completed_at TEXT,
    deadline_verified_at TEXT,
    PRIMARY KEY (user_id, expiry_date)
);

CREATE INDEX IF NOT EXISTS idx_gmail_renewal_cycles_due
    ON gmail_renewal_cycles(expiry_date, consent_completed_at);
