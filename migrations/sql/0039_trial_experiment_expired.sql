-- 0039_trial_experiment_expired
--
-- Stay-rate for the trial_card_required experiment: stamp when a started
-- trial's free month ends with no payment and no cancel. Mirrors
-- database.py:_init_db ALTER on trial_experiment_log.expired_at.
-- Dual-write is still dark; SQLite stays authoritative.
--
-- 0038 is oneshot_cutover_grades.grader_version (landed on main first).

ALTER TABLE trial_experiment_log ADD COLUMN IF NOT EXISTS expired_at TIMESTAMP;
