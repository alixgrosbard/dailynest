-- 0043_held_digest_delivery_state
--
-- Per-recipient delivery progress for immutable held snapshots. A successful
-- recipient is never sent again when a co-recipient fails or a worker crashes.
-- The history link makes the post-primary history insert crash-idempotent too.

ALTER TABLE held_digests
    ADD COLUMN IF NOT EXISTS delivery_state TEXT;

ALTER TABLE held_digests
    ADD COLUMN IF NOT EXISTS digest_history_id BIGINT;
