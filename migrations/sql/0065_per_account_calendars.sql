-- Each stored school calendar belongs to one account.
-- The copy itself runs in 0065_per_account_calendars.py so existing
-- families keep the days they can already see. This file is the
-- additive columns the copy needs, plus the other shared rows that
-- could carry one account's words into another account's letter.

ALTER TABLE school_calendars ADD COLUMN IF NOT EXISTS user_id TEXT;
ALTER TABLE school_calendar_events ADD COLUMN IF NOT EXISTS user_id TEXT;
ALTER TABLE school_calendar_changes ADD COLUMN IF NOT EXISTS user_id TEXT;
ALTER TABLE school_calendars DROP CONSTRAINT IF EXISTS school_calendars_school_key_key;

ALTER TABLE judge_verdict_cache ADD COLUMN IF NOT EXISTS user_id TEXT;

UPDATE learned_marketing_senders
   SET sample_subjects = ''
 WHERE COALESCE(sample_subjects, '') <> '';
