-- 0018_family_ledger
--
-- THE RELATIONSHIP LEDGER (2026-08-03, roadmap item 2). One row per PIECE OF
-- EVIDENCE that a family has a real relationship with an organization
-- (payment / registration / waiver / assignment are ENROLLMENT-GRADE; any one
-- proves the family tie; 'mention' only completes the org->kid binding).
-- Membership is EXISTS(unrevoked enrollment-grade row) — append-only, no
-- rollup table, no aggregator, no decay. kid_name NULL is meaningful
-- (family uses the org, no email ever named which child -> renders
-- UNLABELED, never 'Family').
--
-- Mirrors the inline SQLite DDL in database.py:_init_db. Translation rules as
-- 0001/0012: BIGINT GENERATED ALWAYS AS IDENTITY for the AUTOINCREMENT PK.
-- The COALESCE expression in the unique index is deliberate: SQLite and
-- Postgres both treat NULLs as distinct in a plain UNIQUE constraint, which
-- would let a re-run duplicate every kid_name-NULL row (the common case).

CREATE TABLE family_ledger (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id           TEXT NOT NULL,
    household_id      TEXT,
    org_key           TEXT NOT NULL,
    org_domain        TEXT,
    org_name          TEXT,
    evidence_kind     TEXT NOT NULL,
    evidence_email_id TEXT,
    evidence_subject  TEXT,
    evidence_sender   TEXT,
    evidence_date     TIMESTAMP,
    kid_name          TEXT,
    strength          REAL NOT NULL DEFAULT 1.0,
    source            TEXT NOT NULL DEFAULT 'scan',
    created_at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    revoked_at        TIMESTAMP,
    revoked_reason    TEXT
);
CREATE UNIQUE INDEX idx_family_ledger_dedup
    ON family_ledger(user_id, org_key, evidence_kind,
                     COALESCE(evidence_email_id, ''), COALESCE(kid_name, ''));
CREATE INDEX idx_family_ledger_read ON family_ledger(household_id, revoked_at);
CREATE INDEX idx_family_ledger_user ON family_ledger(user_id, org_key, revoked_at);
