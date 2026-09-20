-- Adds sms_pending_confirms, added to database.py in commit 6718462
-- (SMS inbound Phase 1, dark) after the 0001 migration was already written
-- and applied. Same translation rules as 0001 (see that file's header) —
-- BIGINT GENERATED ALWAYS AS IDENTITY for the AUTOINCREMENT PK. No
-- composite-PK/nullable gotcha here: message_sid and user_id are both
-- declared NOT NULL in the source, and the PK is a plain single-column
-- identity, so §2.16's UNIQUE-not-PRIMARY-KEY fix doesn't apply.

CREATE TABLE sms_pending_confirms (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    message_sid TEXT NOT NULL,
    user_id     TEXT NOT NULL,
    owner_uid   TEXT NOT NULL,
    payload     TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    consumed_at TIMESTAMP,
    UNIQUE(message_sid)
);
CREATE INDEX idx_sms_pending_user_status ON sms_pending_confirms(user_id, status, created_at);
