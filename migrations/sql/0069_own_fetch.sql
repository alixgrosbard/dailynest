-- A fetched day keeps that record on the day itself.
-- The column stays empty on older rows. A calendar address does not fill it.
ALTER TABLE school_calendar_events ADD COLUMN IF NOT EXISTS own_fetch INTEGER;
