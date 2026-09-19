-- Adds judge_verdict_cache + judge_shadow_results (2026-07-30 judge cost
-- levers, both behind default-OFF env flags: JUDGE_VERDICT_CACHE_ENABLED /
-- JUDGE_HAIKU_SHADOW_ENABLED). Mirrors the inline SQLite DDL in
-- database.py:_init_db. Same translation rules as 0001: BIGINT GENERATED
-- ALWAYS AS IDENTITY for the AUTOINCREMENT PK; the cache table's PK is the
-- natural input_hash key (no identity column in the source either).

CREATE TABLE judge_verdict_cache (
    input_hash     TEXT PRIMARY KEY,
    model          TEXT NOT NULL DEFAULT '',
    prompt_version TEXT NOT NULL DEFAULT '',
    raw_response   TEXT NOT NULL,
    verdict_json   TEXT,
    created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_judge_verdict_cache_created ON judge_verdict_cache(created_at);

CREATE TABLE judge_shadow_results (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    input_hash          TEXT NOT NULL,
    user_id             TEXT,
    sonnet_model        TEXT,
    shadow_model        TEXT,
    sonnet_verdict      TEXT,
    shadow_verdict      TEXT,
    agree               INTEGER,
    disagreement_detail TEXT,
    created_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX idx_judge_shadow_created ON judge_shadow_results(created_at);
