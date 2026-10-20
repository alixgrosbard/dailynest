-- Projected outreach is not a verified Google notice.
CREATE TABLE IF NOT EXISTS gmail_renewal_outreach (
    user_id TEXT NOT NULL,
    expiry_date TEXT NOT NULL,
    link_opened_at TEXT,
    consent_completed_at TEXT,
    PRIMARY KEY (user_id, expiry_date)
);
