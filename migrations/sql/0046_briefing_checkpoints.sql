CREATE TABLE IF NOT EXISTS briefing_builds (
    build_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL,
    slot_key TEXT NOT NULL,
    purpose TEXT NOT NULL,
    generation INTEGER NOT NULL,
    input_manifest TEXT NOT NULL,
    input_digest TEXT NOT NULL,
    pipeline_version TEXT NOT NULL,
    status TEXT NOT NULL,
    lease_owner TEXT,
    lease_token TEXT,
    lease_expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT,
    UNIQUE(owner_id, slot_key, purpose, generation, input_digest, pipeline_version)
);

CREATE INDEX IF NOT EXISTS idx_briefing_builds_lease
    ON briefing_builds(status, lease_expires_at);

CREATE TABLE IF NOT EXISTS briefing_checkpoints (
    build_id TEXT NOT NULL REFERENCES briefing_builds(build_id) ON DELETE CASCADE,
    stage_key TEXT NOT NULL,
    input_digest TEXT NOT NULL,
    schema_version INTEGER NOT NULL,
    payload TEXT NOT NULL,
    checksum TEXT NOT NULL,
    completed_at TEXT NOT NULL,
    PRIMARY KEY (build_id, stage_key, input_digest, schema_version)
);

ALTER TABLE digest_jobs ADD COLUMN IF NOT EXISTS checkpoint_build_id TEXT;
ALTER TABLE digest_jobs ADD COLUMN IF NOT EXISTS checkpoint_lease_token TEXT;
