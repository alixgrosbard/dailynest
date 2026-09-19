-- 0030_onboarding_completed_at
--
-- CRM onboarding lifecycle (2026-08-13). Clock for Emails 2–5 (day 4 / 9 / 16
-- after onboarding complete). Stamped once at Email 1 / onboard_plan.
-- Existing rows stay NULL on purpose: old customers are the Email 6
-- catch-up cohort, not the new-customer tip sequence.
--
-- Mirrors the inline SQLite ALTER in database.py:_init_db.

ALTER TABLE users ADD COLUMN IF NOT EXISTS onboarding_completed_at TIMESTAMP;
