-- 0042_household_source_map
--
-- Per-household inventory of inbox / shared calendars / school /
-- childcare / programs, plus the latest gathered facts. Mirrors the
-- inline SQLite DDL in database.py:_init_db. Dual-write is still dark;
-- SQLite stays authoritative.

CREATE TABLE household_sources (
    id             SERIAL PRIMARY KEY,
    household_id   TEXT NOT NULL,
    user_id        TEXT,
    kind           TEXT NOT NULL,
    scope_key      TEXT NOT NULL,
    label          TEXT,
    url            TEXT,
    calendar_id    TEXT,
    status         TEXT,
    attempt_count  INTEGER DEFAULT 0,
    last_ok_at     TIMESTAMP,
    last_error     TEXT,
    created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (household_id, kind, scope_key)
);
CREATE INDEX idx_household_sources_hh
    ON household_sources(household_id);

CREATE TABLE household_source_facts (
    id             SERIAL PRIMARY KEY,
    household_id   TEXT NOT NULL,
    kind           TEXT,
    scope_key      TEXT,
    title          TEXT NOT NULL,
    date           TEXT,
    end_date       TEXT,
    time           TEXT,
    location       TEXT,
    recurrence     TEXT,
    status         TEXT,
    child_hint     TEXT,
    provenance_url TEXT,
    raw_uid        TEXT,
    source_label   TEXT
);
CREATE INDEX idx_household_source_facts_hh
    ON household_source_facts(household_id, date);
