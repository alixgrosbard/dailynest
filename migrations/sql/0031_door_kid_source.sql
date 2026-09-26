-- 0031_door_kid_source
--
-- Clue-door provenance on digest rows (2026-08-13).
--
-- door_kid_source -- how the persist-time kid door decided this row:
--                     clue_title_names | clue_title_contradiction |
--                     clue_grade | clue_class | clue_typed_program |
--                     clue_sender_memory | blank
--                   NULL = written before this column existed.
-- date_resolved   -- ISO date the door trusted, or empty. Bucket is
--                   computed at render; never stored.
-- date_span_ok    -- 1 if date_span verified as a real substring of
--                   this item's body; 0 if not; NULL = pre-column.
--
-- Do NOT reuse attribution_evidence. Do NOT name this
-- kid_resolution_source (taken by kid_profiles.last_resolution_source).
-- Template: 0027_keep_stamp_provenance. Revises 0030.
--
-- Additive + nullable. IF NOT EXISTS keeps this idempotent if re-applied.
ALTER TABLE pending_events ADD COLUMN IF NOT EXISTS door_kid_source TEXT;
ALTER TABLE action_items ADD COLUMN IF NOT EXISTS door_kid_source TEXT;
ALTER TABLE pending_events ADD COLUMN IF NOT EXISTS date_resolved TEXT;
ALTER TABLE action_items ADD COLUMN IF NOT EXISTS date_resolved TEXT;
ALTER TABLE pending_events ADD COLUMN IF NOT EXISTS date_span_ok INTEGER;
ALTER TABLE action_items ADD COLUMN IF NOT EXISTS date_span_ok INTEGER;
