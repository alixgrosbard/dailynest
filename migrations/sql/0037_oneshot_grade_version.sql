-- 0037_oneshot_grade_version
--
-- Sticky-miss guard (2026-08-22). Persist grader_version as its own
-- column so a truncated detail JSON cannot make json.loads throw and
-- re-grade a family every day. Mirrors database.py:_init_db.
-- Dual-write is still dark; SQLite stays authoritative.

ALTER TABLE oneshot_cutover_grades
    ADD COLUMN IF NOT EXISTS grader_version INTEGER;
