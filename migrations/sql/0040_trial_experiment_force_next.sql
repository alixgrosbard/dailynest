-- 0040_trial_experiment_force_next
--
-- Founder 2026-08-22: let the next N new subjects skip the card, then
-- resume the 50/50 hash. Remaining count is SQLite so workers share it
-- and a restart does not refill. Mirrors database.py:_init_db:
--   trial_experiment_meta
--   trial_experiment_log.forced_no_card
-- Dual-write is still dark; SQLite stays authoritative.

CREATE TABLE IF NOT EXISTS trial_experiment_meta (
    experiment TEXT PRIMARY KEY,
    force_remaining INTEGER NOT NULL DEFAULT 0,
    force_applied_value TEXT NOT NULL DEFAULT ''
);

INSERT INTO trial_experiment_meta (experiment, force_remaining, force_applied_value)
VALUES ('trial_card_required', 0, '')
ON CONFLICT (experiment) DO NOTHING;

ALTER TABLE trial_experiment_log ADD COLUMN IF NOT EXISTS forced_no_card INTEGER DEFAULT 0;
