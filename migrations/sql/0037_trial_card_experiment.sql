-- 0037_trial_card_experiment
--
-- trial_card_required 50/50 experiment (2026-08-21): does asking for a
-- credit card before the free trial cost more paid subscribers than it
-- protects. Mirrors database.py:_init_db:
--   users.trial_card_arm
--   trial_experiment_log
-- Dual-write is still dark; SQLite stays authoritative. This revision
-- keeps schema-drift green so Postgres is ready when it is not.

ALTER TABLE users ADD COLUMN IF NOT EXISTS trial_card_arm TEXT;

CREATE TABLE trial_experiment_log (
    user_id TEXT PRIMARY KEY,
    experiment TEXT NOT NULL DEFAULT 'trial_card_required',
    arm TEXT NOT NULL,
    assigned_at TIMESTAMP,
    gmail_connected_at TIMESTAMP,
    trial_started_at TIMESTAMP,
    card_collected_at TIMESTAMP,
    canceled_at TIMESTAMP,
    paid_at TIMESTAMP
);
