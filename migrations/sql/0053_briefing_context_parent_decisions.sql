-- Parent Hide audit for private context facts. Context facts remain the
-- source of lifecycle state; this table records exact parent choices.
CREATE TABLE IF NOT EXISTS briefing_context_parent_decisions (
    sequence_id BIGSERIAL PRIMARY KEY,
    decision_id TEXT NOT NULL UNIQUE,
    user_id TEXT NOT NULL REFERENCES users(id),
    context_id TEXT NOT NULL,
    decision_action TEXT NOT NULL CHECK (decision_action IN ('hide')),
    prior_lifecycle_status TEXT NOT NULL,
    applied_lifecycle_status TEXT NOT NULL,
    prior_revision INTEGER NOT NULL,
    applied_revision INTEGER NOT NULL,
    applied_at TEXT NOT NULL,
    undone_at TEXT,
    undo_applied_revision INTEGER,
    undo_result TEXT
);

CREATE INDEX IF NOT EXISTS idx_briefing_context_parent_item
    ON briefing_context_parent_decisions(user_id, context_id, sequence_id);

CREATE INDEX IF NOT EXISTS idx_briefing_context_parent_active
    ON briefing_context_parent_decisions(user_id, context_id, undone_at);
