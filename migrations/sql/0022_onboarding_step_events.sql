-- 0018_onboarding_step_events
--
-- Onboarding step funnel (2026-08-03). One row per onboarding screen a
-- signup reaches (children / schedule / plan), logged on GET. Before this,
-- the only signal was onboarding_complete y/n -- no way to say WHICH screen
-- someone dropped on. Born from two same-day signup drop-offs nobody could
-- diagnose.
--
-- Not deduped: a screen someone bounced off and returned to shows up as two
-- rows on purpose. Funnel queries count DISTINCT user_id per step.
--
-- Mirrors the inline SQLite DDL in database.py:_init_db. Same translation
-- rules as prior migrations: BIGINT GENERATED ALWAYS AS IDENTITY for the
-- AUTOINCREMENT PK. No FK on user_id, matching precedent (0005/0006/0015).

CREATE TABLE onboarding_step_events (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id    TEXT NOT NULL,
    step       TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_onboarding_step_events_user ON onboarding_step_events(user_id);
CREATE INDEX idx_onboarding_step_events_step_date ON onboarding_step_events(step, created_at DESC);
