ALTER TABLE pending_events ADD COLUMN IF NOT EXISTS source_series_key TEXT;
ALTER TABLE pending_events ADD COLUMN IF NOT EXISTS series_key_evidence TEXT;
ALTER TABLE action_items ADD COLUMN IF NOT EXISTS source_series_key TEXT;
ALTER TABLE action_items ADD COLUMN IF NOT EXISTS series_key_evidence TEXT;

CREATE TABLE IF NOT EXISTS briefing_item_state (
    user_id TEXT NOT NULL,
    item_kind TEXT NOT NULL CHECK(item_kind IN ('event', 'action')),
    item_id TEXT NOT NULL,
    canceled INTEGER NOT NULL DEFAULT 0,
    linked_event_id TEXT,
    source_series_key TEXT,
    source_email_id TEXT NOT NULL,
    source_timestamp TEXT NOT NULL,
    applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    revision INTEGER NOT NULL DEFAULT 1,
    provenance_json TEXT NOT NULL,
    PRIMARY KEY (user_id, item_kind, item_id)
);
CREATE INDEX IF NOT EXISTS idx_briefing_state_linked_event
    ON briefing_item_state(user_id, linked_event_id);

CREATE TABLE IF NOT EXISTS parent_item_decisions (
    sequence_id BIGSERIAL PRIMARY KEY,
    decision_id TEXT NOT NULL UNIQUE,
    user_id TEXT NOT NULL,
    item_kind TEXT NOT NULL CHECK (item_kind IN ('event', 'action')),
    item_id TEXT NOT NULL,
    scope TEXT NOT NULL DEFAULT 'occurrence',
    source_email_id TEXT,
    event_group_id INTEGER,
    source_series_key TEXT,
    series_subject_child TEXT,
    decision_action TEXT NOT NULL DEFAULT 'correct',
    title_normalized TEXT NOT NULL,
    old_child TEXT,
    new_child TEXT,
    old_date TEXT,
    new_date TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    undone_at TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_parent_decisions_item
    ON parent_item_decisions(user_id, item_kind, item_id, undone_at);
CREATE INDEX IF NOT EXISTS idx_parent_decisions_source
    ON parent_item_decisions(user_id, item_kind, source_email_id,
                             title_normalized, undone_at);
CREATE TABLE IF NOT EXISTS parent_decision_targets (
    decision_id TEXT NOT NULL,
    item_kind TEXT NOT NULL,
    item_id TEXT NOT NULL,
    old_dismissed_at TEXT,
    applied_dismissed_at TEXT,
    old_child TEXT,
    applied_child TEXT,
    baseline_dismiss_signal_id BIGINT,
    PRIMARY KEY(decision_id,item_kind,item_id)
);
