-- 0008_texting_beta_requests
--
-- Mirrors into Postgres the texting_beta_requests table that database.py's
-- record_texting_beta_request creates inline (CREATE TABLE IF NOT EXISTS,
-- lazily on first call — not part of _init_db()'s normal migration block,
-- added 2026-07-2x). A request queue Alix approves opt-ins from; does not
-- itself enroll anyone in the SMS pilot (sends stay allowlist-gated).
--
-- phone is the PRIMARY KEY: re-submitting the same phone refreshes the row
-- (email + requested_at) rather than duplicating, matching the SQLite
-- ON CONFLICT(phone) DO UPDATE upsert record_texting_beta_request performs.
CREATE TABLE texting_beta_requests (
    phone TEXT PRIMARY KEY,
    email TEXT,
    requested_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    approved_at TIMESTAMP
);
