-- Each grading answer, learned marketing domain, and briefing checkpoint
-- belongs to one account. Rows that name nobody are deleted. They are
-- not copied onto other accounts.

ALTER TABLE school_calendars ADD COLUMN IF NOT EXISTS registry_version INTEGER;

DELETE FROM judge_verdict_cache
 WHERE user_id IS NULL OR TRIM(user_id) = '';
ALTER TABLE judge_verdict_cache DROP CONSTRAINT IF EXISTS judge_verdict_cache_pkey;
ALTER TABLE judge_verdict_cache ALTER COLUMN user_id SET NOT NULL;
ALTER TABLE judge_verdict_cache ADD PRIMARY KEY (user_id, input_hash);

DELETE FROM learned_marketing_senders
 WHERE user_id IS NULL OR TRIM(user_id) = '' OR user_id = '__quarantine__';
UPDATE learned_marketing_senders
   SET sample_subjects = ''
 WHERE COALESCE(sample_subjects, '') <> '';
ALTER TABLE learned_marketing_senders ALTER COLUMN user_id SET NOT NULL;
ALTER TABLE learned_marketing_senders DROP CONSTRAINT IF EXISTS learned_marketing_senders_domain_key;
ALTER TABLE learned_marketing_senders DROP CONSTRAINT IF EXISTS learned_marketing_senders_pkey;
ALTER TABLE learned_marketing_senders ADD PRIMARY KEY (user_id, domain);

ALTER TABLE briefing_checkpoints ADD COLUMN IF NOT EXISTS owner_id TEXT;
UPDATE briefing_checkpoints AS c
   SET owner_id = b.owner_id
  FROM briefing_builds AS b
 WHERE c.build_id = b.build_id
   AND (c.owner_id IS NULL OR TRIM(c.owner_id) = '');
DELETE FROM briefing_checkpoints
 WHERE owner_id IS NULL OR TRIM(owner_id) = '';
ALTER TABLE briefing_checkpoints ALTER COLUMN owner_id SET NOT NULL;
