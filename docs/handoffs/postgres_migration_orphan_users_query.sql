-- Distinct orphaned user_id values across every FK relationship the
-- orphan scan flagged. Companion to postgres_migration_orphan_scan_query.sql
-- (which gives per-relationship counts); this one names the actual ids.

SELECT DISTINCT user_id FROM (
  SELECT primary_user_id AS user_id FROM households WHERE primary_user_id IS NOT NULL AND primary_user_id NOT IN (SELECT id FROM users)
  UNION SELECT user_id FROM capture_log WHERE user_id IS NOT NULL AND user_id NOT IN (SELECT id FROM users)
  UNION SELECT user_id FROM child_history WHERE user_id IS NOT NULL AND user_id NOT IN (SELECT id FROM users)
  UNION SELECT user_id FROM user_drips WHERE user_id IS NOT NULL AND user_id NOT IN (SELECT id FROM users)
  UNION SELECT user_id FROM user_tokens WHERE user_id IS NOT NULL AND user_id NOT IN (SELECT id FROM users)
  UNION SELECT user_id FROM digest_parents WHERE user_id IS NOT NULL AND user_id NOT IN (SELECT id FROM users)
  UNION SELECT user_account_id AS user_id FROM digest_parents WHERE user_account_id IS NOT NULL AND user_account_id NOT IN (SELECT id FROM users)
  UNION SELECT user_id FROM radar_run_snapshots WHERE user_id IS NOT NULL AND user_id NOT IN (SELECT id FROM users)
  UNION SELECT user_id FROM blocked_senders WHERE user_id IS NOT NULL AND user_id NOT IN (SELECT id FROM users)
  UNION SELECT user_id FROM learned_senders WHERE user_id IS NOT NULL AND user_id NOT IN (SELECT id FROM users)
  UNION SELECT user_id FROM extracted_entities WHERE user_id IS NOT NULL AND user_id NOT IN (SELECT id FROM users)
  UNION SELECT user_id FROM children WHERE user_id IS NOT NULL AND user_id NOT IN (SELECT id FROM users)
  UNION SELECT user_id FROM digest_jobs WHERE user_id IS NOT NULL AND user_id NOT IN (SELECT id FROM users)
  UNION SELECT user_id FROM item_assignments WHERE user_id IS NOT NULL AND user_id NOT IN (SELECT id FROM users)
  UNION SELECT user_id FROM held_digests WHERE user_id IS NOT NULL AND user_id NOT IN (SELECT id FROM users)
) x
