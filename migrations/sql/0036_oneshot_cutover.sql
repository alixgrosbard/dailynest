-- 0036_oneshot_cutover
--
-- Digest 2.0 fleet cutover (2026-08-19). Per-person promote / park plus
-- the daily wave halt row. Mirrors database.py:_init_db:
--   users.oneshot_live_at / oneshot_blocked_at / oneshot_blocked_reason
--   users.oneshot_graded_at / oneshot_grade
--   oneshot_cutover_grades
--   oneshot_cutover_state
-- Dual-write is still dark; SQLite stays authoritative. This revision
-- keeps schema-drift green so Postgres is ready when it is not.

ALTER TABLE users ADD COLUMN IF NOT EXISTS oneshot_live_at TIMESTAMP;
ALTER TABLE users ADD COLUMN IF NOT EXISTS oneshot_blocked_at TIMESTAMP;
ALTER TABLE users ADD COLUMN IF NOT EXISTS oneshot_blocked_reason TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS oneshot_graded_at TIMESTAMP;
ALTER TABLE users ADD COLUMN IF NOT EXISTS oneshot_grade TEXT;

CREATE TABLE oneshot_cutover_grades (
    id SERIAL PRIMARY KEY,
    user_id TEXT NOT NULL,
    email TEXT,
    graded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    verdict TEXT NOT NULL,
    pipeline_events INTEGER DEFAULT 0,
    oneshot_events INTEGER DEFAULT 0,
    missed_kid_titles TEXT,
    check_classes TEXT,
    error TEXT,
    detail TEXT,
    promoted INTEGER DEFAULT 0
);
CREATE INDEX idx_oneshot_cutover_user
    ON oneshot_cutover_grades (user_id, graded_at DESC);

CREATE TABLE oneshot_cutover_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    halted_at TEXT,
    halt_reason TEXT,
    last_wave_at TEXT,
    last_report_at TEXT,
    updated_at TEXT
);
