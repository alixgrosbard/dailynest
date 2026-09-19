"""Mechanically re-derives dual_write.py's WRITE_METHODS safety list against
the CURRENT state of database.py and database_pg.py. dual_write.py's own
module docstring says this list "should be re-derived and reviewed before
Checkpoint 3, not treated as permanently final -- it reflects database.py as
of 2026-07-30, and both files keep moving." This script is that
re-derivation, made runnable instead of a one-time manual read.

Three checks, same methodology the original list used (per its docstring):

1. Every name in WRITE_METHODS must exist as a callable on BOTH Database
   (database.py) and PostgresDatabase (database_pg.py).
2. No name in WRITE_METHODS may generate its own random/unique identifying
   value inside its body -- not just the documented `uuid.uuid4()` for a
   PRIMARY KEY case, but ANY independently-generated value the shim would
   call twice (once per backend) and get two different answers for. A
   primary key is the sharpest version of this bug (referential integrity
   breaks); a non-PK identifying value like `mark_reauth_required`'s
   `reconnect_episode_id` is a quieter version of the exact same bug
   (SQLite and Postgres silently disagree on that value forever after) --
   found 2026-09-01 auditing this file for the first time since 2026-07-30.
3. Every method in database.py that (a) contains a real INSERT/UPDATE/DELETE
   and (b) is not a documented id-generator is a CANDIDATE for WRITE_METHODS
   -- reported, not auto-added, so a human decides whether a given method's
   write is one Phase 3 should actually mirror.

Usage: `python3 scripts/dual_write_audit.py` -- read-only, no database
connection needed (pure static analysis of the two .py files). Exit code 0
if WRITE_METHODS itself is internally consistent (checks 1-2 clean); exit 1
if a real safety violation is found. Check 3's candidates are always
reported but never fail the run -- deciding to cover a new method is a
judgment call, not a mechanical one.
"""
from __future__ import annotations

import ast
import os
import re
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# The documented exclusion lists from dual_write.py's own module docstring,
# as of 2026-07-30 -- kept here (not re-parsed from the docstring's prose)
# so this script has a stable, explicit baseline to diff new findings
# against rather than silently re-deriving "what's already known" from text.
DOCUMENTED_ID_GEN_28 = {
    'create_user', 'add_child', 'create_entity', 'add_recipient',
    'create_scan_job', 'create_referral', 'create_digest_job',
    'upsert_discovered_kid', 'upsert_extracted_entity', 'update_kid_profile',
    'upsert_class_life_entry', 'ensure_owner_parent', 'ensure_recipient_parent',
    'add_label_parent', 'create_held_digest', 'insert_household',
    'create_household_invite', 'add_to_waitlist', 'add_watched_sender',
    'insert_briefing_snapshot', 'insert_draft_event', 'log_admin_action',
    'propagate_kid_correction', 'resolve_classification_outcomes',
    'save_history_items', 'start_aggregator_run', 'upsert_demo_funnel_lead',
    'backfill_households',
}
DOCUMENTED_NOT_YET_TRANSLATED_6 = {
    'add_judge_shadow_result', 'attribute_sms_items_to_kid',
    'put_judge_cached_verdict', 'record_finding_repaired', 'undo_sms_source',
    'unhide_user_submitted_judge_drops',
}
# 2026-09-01: mark_reauth_required generates its own reconnect_episode_id
# (uuid.uuid4()) independently -- not a PRIMARY KEY, so it dodged the
# original id-gen scan, but dual-writing it naively means SQLite and
# Postgres get two DIFFERENT episode ids for the same reauth episode.
NON_PK_ID_GEN = {
    'mark_reauth_required',
}

ID_GEN_PATTERNS = [re.compile(r'uuid\.uuid4\(\)'), re.compile(r'RETURNING\s+id\b', re.IGNORECASE)]
WRITE_STMT_RE = re.compile(r'\b(INSERT INTO|UPDATE |DELETE FROM)\b', re.IGNORECASE)


def _parse_class_methods(path: str, classname: str) -> dict:
    tree = ast.parse(open(path).read())
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == classname:
            return {
                item.name: item for item in node.body
                if isinstance(item, ast.FunctionDef) and not item.name.startswith('_')
            }
    raise RuntimeError(f"class {classname} not found in {path}")


def audit() -> dict:
    db_path = os.path.join(REPO_ROOT, 'database.py')
    pg_path = os.path.join(REPO_ROOT, 'database_pg.py')
    db_text = open(db_path).read()

    db_methods = _parse_class_methods(db_path, 'Database')
    pg_methods = _parse_class_methods(pg_path, 'PostgresDatabase')

    sys.path.insert(0, REPO_ROOT)
    import dual_write
    write_methods = dual_write.WRITE_METHODS

    def body_source(node):
        return ast.get_source_segment(db_text, node) or ""

    def has_id_gen(node):
        src = body_source(node)
        return any(p.search(src) for p in ID_GEN_PATTERNS)

    def looks_like_write(node):
        return bool(WRITE_STMT_RE.search(body_source(node)))

    result = {
        'missing_from_database_py': sorted(m for m in write_methods if m not in db_methods),
        'missing_from_database_pg_py': sorted(m for m in write_methods if m not in pg_methods),
        'id_gen_violations': sorted(
            m for m in write_methods
            if (m in db_methods and has_id_gen(db_methods[m])) or m in NON_PK_ID_GEN
        ),
        'candidates_not_yet_covered': {},
    }

    all_write_capable = {m for m, node in db_methods.items() if looks_like_write(node)}
    uncovered = sorted(all_write_capable - write_methods)
    excluded = DOCUMENTED_ID_GEN_28 | DOCUMENTED_NOT_YET_TRANSLATED_6 | NON_PK_ID_GEN
    genuinely_new = [m for m in uncovered if m not in excluded]

    missing_from_pg = []
    other_id_gen = []
    plain_gap = []
    for m in genuinely_new:
        node = db_methods[m]
        in_pg = m in pg_methods
        if not in_pg:
            missing_from_pg.append(m)
        elif has_id_gen(node):
            other_id_gen.append(m)
        else:
            plain_gap.append(m)

    result['candidates_not_yet_covered'] = {
        'not_in_database_pg_yet': sorted(missing_from_pg),
        'has_id_gen_pattern': sorted(other_id_gen),
        'safe_to_add_today': sorted(plain_gap),
    }
    result['clean'] = not (
        result['missing_from_database_py']
        or result['missing_from_database_pg_py']
        or result['id_gen_violations']
    )
    return result


def main():
    result = audit()
    print(f"[dual_write_audit] WRITE_METHODS entries missing from database.py: "
          f"{result['missing_from_database_py']}")
    print(f"[dual_write_audit] WRITE_METHODS entries missing from database_pg.py: "
          f"{result['missing_from_database_pg_py']}")
    print(f"[dual_write_audit] WRITE_METHODS entries with an id-generation pattern "
          f"(should be excluded, same as the documented 28): {result['id_gen_violations']}")
    cand = result['candidates_not_yet_covered']
    print(f"[dual_write_audit] write-capable methods NOT in WRITE_METHODS, not "
          f"in database_pg.py at all ({len(cand['not_in_database_pg_yet'])}): "
          f"{cand['not_in_database_pg_yet']}")
    print(f"[dual_write_audit] write-capable methods NOT in WRITE_METHODS, id-gen "
          f"pattern found ({len(cand['has_id_gen_pattern'])}): "
          f"{cand['has_id_gen_pattern']}")
    print(f"[dual_write_audit] write-capable methods NOT in WRITE_METHODS, safe to "
          f"add today -- exist on both backends, no id-gen pattern "
          f"({len(cand['safe_to_add_today'])}): {cand['safe_to_add_today']}")
    if result['clean']:
        print("[dual_write_audit] CLEAN: WRITE_METHODS itself is internally consistent.")
        sys.exit(0)
    else:
        print("[dual_write_audit] NOT CLEAN: see above.")
        sys.exit(1)


if __name__ == '__main__':
    main()
