-- Complete source capture for a letter build (source_capture.py,
-- letter-accuracy slice 1). Mirrors source_capture.ALL_SCHEMA_SQL exactly.
CREATE TABLE IF NOT EXISTS source_captures (
    user_id TEXT NOT NULL,
    source_kind TEXT NOT NULL,
    source_id TEXT NOT NULL,
    part_key TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    mime_type TEXT,
    byte_size INTEGER NOT NULL DEFAULT 0,
    available_at TEXT,
    captured_at TEXT NOT NULL,
    first_build_id TEXT,
    payload_encrypted TEXT NOT NULL,
    PRIMARY KEY (user_id, source_kind, source_id, part_key, content_sha256)
);

CREATE INDEX IF NOT EXISTS idx_source_captures_captured ON source_captures(captured_at);

CREATE TABLE IF NOT EXISTS source_inventories (
    build_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    outcome TEXT,
    caller TEXT,
    persist INTEGER NOT NULL DEFAULT 0,
    sources_found INTEGER NOT NULL DEFAULT 0,
    sources_read INTEGER NOT NULL DEFAULT 0,
    parts_found INTEGER NOT NULL DEFAULT 0,
    parts_stored INTEGER NOT NULL DEFAULT 0,
    cuts INTEGER NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0,
    complete INTEGER NOT NULL DEFAULT 0,
    inventory_encrypted TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_source_inventories_user_started ON source_inventories(user_id, started_at);

