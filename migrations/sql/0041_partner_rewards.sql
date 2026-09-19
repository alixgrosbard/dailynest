-- 0041_partner_rewards
--
-- Named partner invite credits (Lindsay Britt, 2026-08-26). One row
-- per (partner, new user) so a retried signup cannot give her two free
-- months for the same person. Mirrors the inline SQLite DDL in
-- database.py:_init_db. Dual-write is still dark; SQLite stays
-- authoritative.

CREATE TABLE partner_rewards (
    id               TEXT PRIMARY KEY,
    partner_slug     TEXT NOT NULL,
    referred_user_id TEXT NOT NULL,
    created_at       TIMESTAMP,
    granted_at       TIMESTAMP,
    grant_kind       TEXT,
    grant_ref        TEXT
);
CREATE UNIQUE INDEX idx_partner_rewards_pair
    ON partner_rewards(partner_slug, referred_user_id);
CREATE INDEX idx_partner_rewards_slug
    ON partner_rewards(partner_slug);
