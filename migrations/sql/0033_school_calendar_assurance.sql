-- 0033_school_calendar_assurance
--
-- Gap D (2026-08-15 addendum): once-per-user-per-school announcement
-- stamp + change history so refresh/apply_dates can diff instead of
-- blind-upserting. Mirrors database.py:_init_db. Revises 0032.

CREATE TABLE school_calendar_announcements (
    user_id TEXT NOT NULL,
    calendar_id INTEGER NOT NULL,
    announced_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, calendar_id)
);

CREATE TABLE school_calendar_changes (
    id SERIAL PRIMARY KEY,
    calendar_id INTEGER NOT NULL,
    date TEXT,
    old_date TEXT,
    title TEXT,
    change TEXT,
    detected_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    reported_at TIMESTAMP
);

CREATE INDEX idx_school_cal_changes_cal
    ON school_calendar_changes (calendar_id, reported_at);
