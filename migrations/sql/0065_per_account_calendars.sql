-- Each stored school calendar belongs to one account.
-- Shared days are quarantined in 0065_per_account_calendars.py and
-- each account fetches its own copy. This file is the additive
-- columns that split needs, plus the other shared rows that could
-- carry one account's words into another account's letter.

ALTER TABLE school_calendars ADD COLUMN IF NOT EXISTS user_id TEXT;
ALTER TABLE school_calendar_events ADD COLUMN IF NOT EXISTS user_id TEXT;
ALTER TABLE school_calendar_changes ADD COLUMN IF NOT EXISTS user_id TEXT;
ALTER TABLE school_calendars DROP CONSTRAINT IF EXISTS school_calendars_school_key_key;

ALTER TABLE judge_verdict_cache ADD COLUMN IF NOT EXISTS user_id TEXT;

ALTER TABLE learned_marketing_senders ADD COLUMN IF NOT EXISTS user_id TEXT;
UPDATE learned_marketing_senders
   SET sample_subjects = ''
 WHERE COALESCE(sample_subjects, '') <> '';
UPDATE learned_marketing_senders
   SET user_id = '__quarantine__'
 WHERE user_id IS NULL OR TRIM(user_id) = '';
ALTER TABLE learned_marketing_senders DROP CONSTRAINT IF EXISTS learned_marketing_senders_pkey;
ALTER TABLE learned_marketing_senders ALTER COLUMN user_id SET NOT NULL;
ALTER TABLE learned_marketing_senders ADD PRIMARY KEY (user_id, domain);
