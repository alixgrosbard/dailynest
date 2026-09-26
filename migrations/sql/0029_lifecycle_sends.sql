-- 0029_lifecycle_sends
--
-- CRM money-protection (2026-08-13). Durable send log for Emails 7–9
-- (Gmail reconnect), 14–15 (trial conversion), 21–24 (failed card + cancel).
-- Unique on (user_id, campaign, step, episode_id) so a re-run of the hourly
-- job cannot duplicate a send. episode_id is the Gmail disconnect episode,
-- the trial-end date prefix, or the Stripe subscription id.
--
-- users.reconnect_episode_id is minted on first reauth pause and cleared on
-- a REAL reconnect (not on admin unpause) so a later disconnect starts a
-- new 3-email sequence.
-- users.payment_dunning_episode_id / payment_dunning_started_at open on
-- invoice.payment_failed and clear on invoice.paid / subscription cancel.
--
-- Mirrors the inline SQLite DDL in database.py:_init_db. No FK on user_id,
-- matching precedent (0005/0006/0015/0022). Additive + nullable user
-- columns: existing rows unaffected, no backfill.

CREATE TABLE lifecycle_sends (
    id                   TEXT PRIMARY KEY,
    user_id              TEXT NOT NULL,
    household_id         TEXT,
    campaign             TEXT NOT NULL,
    step                 TEXT NOT NULL,
    trigger              TEXT,
    template_version     TEXT,
    eligibility          TEXT,
    suppression_reason   TEXT,
    send_status          TEXT NOT NULL,
    provider_message_id  TEXT,
    episode_id           TEXT NOT NULL DEFAULT '',
    created_at           TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_lifecycle_sends_idempotency
    ON lifecycle_sends(user_id, campaign, step, episode_id);
CREATE INDEX idx_lifecycle_sends_user
    ON lifecycle_sends(user_id, campaign, created_at);

ALTER TABLE users ADD COLUMN IF NOT EXISTS reconnect_episode_id TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS payment_dunning_episode_id TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS payment_dunning_started_at TIMESTAMP;
