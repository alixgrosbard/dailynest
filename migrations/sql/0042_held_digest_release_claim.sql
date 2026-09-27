-- 0042_held_digest_release_claim
--
-- A timed snapshot is claimed before the provider call. If the worker dies
-- after claiming it, this timestamp lets the releaser retry later using the
-- same provider idempotency key.

ALTER TABLE held_digests
    ADD COLUMN IF NOT EXISTS release_claimed_at TIMESTAMP;
