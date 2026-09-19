-- 0032_school_calendars
--
-- School-scoped shared calendar spine (Digest 2.0, 2026-08-15).
-- One feed / published-dates row per school, shared across families.
-- Mirrors database.py:_init_db CREATE TABLE school_calendars +
-- school_calendar_events. Revises 0031.

CREATE TABLE school_calendars (
    id SERIAL PRIMARY KEY,
    school_key TEXT NOT NULL UNIQUE,
    school_name TEXT,
    feed_url TEXT,
    source TEXT,
    status TEXT,
    last_fetched_at TIMESTAMP,
    last_error TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE school_calendar_events (
    id SERIAL PRIMARY KEY,
    calendar_id INTEGER NOT NULL,
    date TEXT NOT NULL,
    end_date TEXT,
    title TEXT NOT NULL,
    kind TEXT,
    raw_uid TEXT,
    UNIQUE (calendar_id, date, title)
);

CREATE INDEX idx_school_cal_events_cal_date
    ON school_calendar_events (calendar_id, date);
