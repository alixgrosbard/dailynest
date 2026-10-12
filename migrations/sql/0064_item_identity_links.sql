-- 0064_item_identity_links
--
-- One permanent ID per item (2026-10-10, item_identity.py). When a letter
-- proves two stored rows are the same real-world item, the extra row
-- (alias_id) is linked to the row that stays (canonical_id). undone_at
-- records a parent's Undo; an undone pair is never linked again.
--
-- Mirrors the inline SQLite migration in database.py:_init_db. Additive;
-- IF NOT EXISTS keeps it idempotent.
CREATE TABLE IF NOT EXISTS item_identity_links (
    id SERIAL PRIMARY KEY,
    user_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    alias_id TEXT NOT NULL,
    canonical_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    evidence TEXT,
    created_at TIMESTAMP DEFAULT NOW(),
    undone_at TIMESTAMP,
    UNIQUE (user_id, kind, alias_id, canonical_id)
);
CREATE INDEX IF NOT EXISTS idx_item_identity_links_user
    ON item_identity_links (user_id, kind);
