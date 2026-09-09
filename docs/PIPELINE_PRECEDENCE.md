# Pipeline precedence — kid + date writers

Kid pill and date only. Completeness of this list is a review item; the
grep test only proves the named functions still exist.

A later writer must not invent a kid the door left blank. Date bucket is
computed at render from (resolved date, render day, parent timezone).
`bucket` is never stored.

**Door column:** `door_kid_source` on the digest row. Not
`kid_resolution_source` (that name belongs to `kid_profiles`). Not
`attribution_evidence`.

| Writer | File | Invent kid? | Blank kid? | Hide row? | Change date? | Change bucket? |
|---|---|---|---|---|---|---|
| `apply_school_routing` | `attribution_rules.py` | yes (unique school) | no | no | no | no |
| `_enforce_school_routing` | `claude_parser.py` | yes | no | no | no | no |
| `_enforce_title_name_routing` | `claude_parser.py` | yes (name in title) | no | no | no | no |
| `_enforce_school_promotion` | `claude_parser.py` | yes (generic → kid) | no | no | no | no |
| `_enforce_sender_history_routing` | `claude_parser.py` | yes (promoter) | no | no | no | no |
| `_enforce_activity_routing` | `claude_parser.py` | yes | no | no | no | no |
| `apply_shared_camp_fanout` | `attribution_rules.py` | yes (2+ campers) | no | no | no | no |
| `family_label_is_really_unsure` | `attribution_rules.py` | no | yes (Family → unsure) | no | no | no |
| `apply_title_kid_override` | `attribution_rules.py` | fill / replace from title | no | no | no | no |
| `apply_to_parsed` / `apply_to_item` | `clue_attribution.py` | yes (unique clue only) | **yes** (no unique clue) | no | no | no |
| `blank_unsure_family` | `attribution_rules.py` | no | yes (catch-all Family → Unknown) | no | no | no |
| `apply_unsure_family_blank` | `oneshot_digest.py` | unique grade / unique clue | **yes** (unsure → Unknown) | no | no | no |
| `_child_proved` | `letter_ledger_engine.py` | no | yes (unproved add blanks / repair skipped) | no | no | no |
| `seed_from_parsed` | `letter_ledger_engine.py` | no | yes (unproved → blank) | no | no | no |
| `scrub_unsure_kids` | `letter_ledger_engine.py` | no | yes (stored unproved → blank) | no | no | no |
| `stamp_attribution_provenance` | `submitted_email_extractor.py` (re-imported by `claude_parser.py`) | no | no | no | no | no |
| `stamp_attribution_evidence` | `attribution_rules.py` | no | no | no | no | no |
| `add_pending_event` | `database.py` / `database_pg.py` | canonicalize name | no | no | no | no |
| `add_action_item` | `database.py` / `database_pg.py` | canonicalize name | no | no | no | no |
| `_dedup_scope_asymmetry_blocks` | `database.py` | no | no | no (blocks a silent fold) | no | no |
| `apply_grade_mismatch_guard` | `grade_utils.py` | no | no | yes (recoverable) | no | no |
| `matches_hidden_topic_strict` | `canonical_assembly.py` | no | no | yes (topic rematch) | no | no |
| `apply_family_noise_guard` | `family_filters.py` | no | no | yes (recoverable) | no | no |
| `evaluate` (membership-org) | `membership_org_filter.py` | no | no | yes (recoverable) | no | no |
| `evaluate` / `should_hide` | `civic_content.py` | no | no | yes (recoverable) | no | no |
| `should_hide_item` | `learned_patterns.py` | no | no | yes (LUP) | no | no |
| `_lup_filter_for_render` | `digest_sender.py` | no | no | yes (render-time) | no | no |
| `_v2_resolve_pill` | `digest_sender.py` | legacy blank → Family | yes (door-blank / flags) | no | no | no |
| `resolve_enrolled_kids` | `enrollment_attribution.py` | yes (enrollment fill) | no | no | no | no |
| `_v2_enrollment_pill` | `digest_sender.py` | yes (calls resolver) | no | no | no | no |
| `_v2_blank_child_value` | `digest_sender.py` | yes (legacy `or Family`) | yes (when flag on) | no | no | no |
| `_v2_render_one_gs_block` | `digest_sender.py` | no (no kid pill) | n/a | no | no | no |
| `_v2_subject_lead` | `digest_sender.py` | no (reads labels) | no | no | no | no |
| `_v2_hero_horizon` | `digest_sender.py` | no (reads labels) | no | no | no | no |
| `qualify_items` | `sms_moments.py` | no (reads `child_name`) | honors door-blank | no | no | no |

Parser promoters run **before** the clue door. The door is the last
parser writer of the kid. Persist / dedup / judge / render / SMS all
run after. A door-blank (`door_kid_source=blank`) must survive those
writers: enrollment fill refuses it, `_v2_resolve_pill` must not print
Family, and SMS must not text a leftover name.
