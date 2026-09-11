ALTER TABLE pending_events ADD COLUMN IF NOT EXISTS school_calendar_key TEXT;
ALTER TABLE pending_events ADD COLUMN IF NOT EXISTS school_calendar_audience TEXT;

DROP INDEX IF EXISTS idx_pending_events_dedup;
CREATE UNIQUE INDEX idx_pending_events_dedup ON pending_events(
    user_id,
    substr(coalesce(start_time, ''), 1, 10),
    lower(replace(replace(replace(title, '''', ''), '"', ''), '  ', ' '))
) WHERE school_calendar_key IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_pending_events_school_calendar ON pending_events(
    user_id, school_calendar_key,
    substr(coalesce(start_time, ''), 1, 10),
    lower(replace(replace(replace(title, '''', ''), '"', ''), '  ', ' ')),
    coalesce(school_calendar_audience, '')
) WHERE school_calendar_key IS NOT NULL;
