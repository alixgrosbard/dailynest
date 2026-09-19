-- 0023_weekly_number_snapshots
--
-- THE WEEKLY NUMBER (docs/CONVERGENCE_PLAN.md Phase 1 -- MEASURE), 2026-08-03.
-- One row per weekly instrument run: the pooled recall/precision with their
-- raw item counts, the failure-class breakdown, the A2 tray accounting, the
-- capture audit, and the grader token/cost figures. Persisted so the Monday
-- report can show a real trend instead of a single-week point estimate.
--
-- run_status is 'running' at INSERT (written at run START) and 'complete' at
-- the end. Manual overnight deploys are the standing deploy policy, so a
-- restart inside the Monday 05:30 UTC slot would otherwise leave no row, no
-- email, and no signal that a run was ever attempted.
--
-- No UNIQUE on week_of: a re-run is a new row, and "last week" is the newest
-- COMPLETE row for the same window_label.
--
-- `precision` is a reserved word in SQL, hence the trailing underscore on
-- precision_ -- the SQLite side uses the same name so the two backends match.
--
-- Mirrors the inline SQLite DDL in database.py:_init_db. Same translation
-- rules as prior migrations: BIGINT GENERATED ALWAYS AS IDENTITY for the
-- AUTOINCREMENT PK. No FK anywhere (this table references no user).

CREATE TABLE weekly_number_snapshots (
    id                     BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at             TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    run_status             TEXT,
    completed_at           TIMESTAMP,
    week_of                TEXT,
    window_label           TEXT,
    window_start           TEXT,
    window_end             TEXT,
    accounts_requested     INTEGER,
    accounts_ok            INTEGER,
    accounts_failed        INTEGER,
    accounts_insufficient  INTEGER,
    accounts_truncated     INTEGER,
    accounts_skipped       INTEGER,
    should_have_items      INTEGER,
    recall_numerator       REAL,
    recall                 REAL,
    precision_             REAL,
    item_hits              INTEGER,
    surfaced_items         INTEGER,
    tray_items             INTEGER,
    tray_rate              REAL,
    tray_rate_exceeded     INTEGER,
    missed_event           INTEGER,
    wrong_date             INTEGER,
    wrong_kid              INTEGER,
    missed_task            INTEGER,
    extra_item             INTEGER,
    demoted_to_tray        INTEGER,
    unplaceable_items      INTEGER,
    emails_in_window       INTEGER,
    emails_examined        INTEGER,
    emails_captured        INTEGER,
    emails_graded          INTEGER,
    bodies_truncated       INTEGER,
    capture_sampled        INTEGER,
    capture_with_items     INTEGER,
    capture_est_lost       INTEGER,
    quotable               INTEGER,
    shadow                 INTEGER,
    runs_per_account       INTEGER,
    max_emails             INTEGER,
    grader_model           TEXT,
    grader_fallback        INTEGER,
    grader_tokens_in       INTEGER,
    grader_tokens_out      INTEGER,
    grading_cost_cents     INTEGER,
    detail_json            TEXT
);
CREATE INDEX idx_weekly_number_week ON weekly_number_snapshots(window_label, created_at DESC);
