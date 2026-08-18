-- 0035_connect_stall_alerted_at
--
-- Founder alert dedup for a signup stalled at Gmail CONNECT (2026-08-17).
-- Cannot ride abandoned_billing_email_sent_at: that column must stay NULL
-- for these users so the card email fires once they actually connect.
--
-- Mirrors the inline SQLite ALTER in database.py:_init_db.

ALTER TABLE users ADD COLUMN IF NOT EXISTS connect_stall_alerted_at TIMESTAMP;
