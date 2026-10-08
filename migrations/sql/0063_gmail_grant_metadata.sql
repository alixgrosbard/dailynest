-- The OAuth consent time is separate from token refresh time. A missing
-- Google lifetime is explicitly recorded as not_reported, never inferred.
ALTER TABLE user_tokens ADD COLUMN IF NOT EXISTS gmail_grant_expires_in_seconds INTEGER;
ALTER TABLE user_tokens ADD COLUMN IF NOT EXISTS gmail_grant_status TEXT;
ALTER TABLE user_tokens ADD COLUMN IF NOT EXISTS gmail_consent_completed_at TIMESTAMP;
