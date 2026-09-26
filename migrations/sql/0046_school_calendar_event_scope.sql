ALTER TABLE pending_events ADD COLUMN IF NOT EXISTS school_calendar_key TEXT;
ALTER TABLE pending_events ADD COLUMN IF NOT EXISTS school_calendar_audience TEXT;

-- Use the final non-calendar identity here as well as in 0050.  A date/title
-- only index would reject legitimate same-title siblings before 0050 runs.
DROP INDEX IF EXISTS idx_pending_events_dedup;
CREATE UNIQUE INDEX idx_pending_events_dedup ON pending_events(
    user_id,
    trim(replace(coalesce(start_time, ''), 'T', ' ')),
    lower(trim(coalesce(child_name, ''))),
    lower(replace(replace(replace(title, '''', ''), '"', ''), '  ', ' '))
) WHERE school_calendar_key IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS idx_pending_events_school_calendar ON pending_events(
    user_id, school_calendar_key,
    substr(coalesce(start_time, ''), 1, 10),
    lower(replace(replace(replace(title, '''', ''), '"', ''), '  ', ' ')),
    coalesce(school_calendar_audience, '')
) WHERE school_calendar_key IS NOT NULL;
