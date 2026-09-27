CREATE TABLE IF NOT EXISTS briefing_schedule_changes (
    change_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    field TEXT NOT NULL,
    old_value TEXT NOT NULL,
    new_value TEXT NOT NULL,
    source_email_id TEXT NOT NULL,
    source_timestamp TEXT NOT NULL,
    evidence_quote TEXT NOT NULL,
    accepted_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_briefing_schedule_changes_user_event
    ON briefing_schedule_changes(user_id, event_id, accepted_at);

CREATE TABLE IF NOT EXISTS briefing_change_claims (
    change_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    claimed_at TEXT NOT NULL
);
