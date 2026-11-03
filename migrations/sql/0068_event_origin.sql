-- Each stored school day records where it came from.
-- A blank value is not proof. The live upgrade then drops copied days.
ALTER TABLE school_calendar_events ADD COLUMN IF NOT EXISTS event_origin TEXT;
