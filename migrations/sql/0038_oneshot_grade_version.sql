-- 0038_oneshot_grade_version
--
-- Sticky-miss guard (2026-08-22). Persist grader_version as its own
-- column so a truncated detail JSON cannot make json.loads throw and
-- re-grade a family every day. Mirrors database.py:_init_db.
-- Dual-write is still dark; SQLite stays authoritative.
-- Revises 0037 (trial_card_experiment) — 0037 was taken on main.

ALTER TABLE oneshot_cutover_grades
    ADD COLUMN IF NOT EXISTS grader_version INTEGER;
