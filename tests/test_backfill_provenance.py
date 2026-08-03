"""Provenance-carry tests for the child_history -> pending_events backfill
writer (spec: provenance_writer_spec, Decision 1 + source_subject migration).

Flag under test: BACKFILL_PROVENANCE_CARRY (default OFF, read at call time
inside scripts/backfill_pending_events_from_child_history.orphan_event_kwargs).

OFF  = the historical hardcoded source_sender=None / source_subject=None call
       — byte-identical, add_pending_event's processed_emails stitcher is the
       only provenance source.
ON   = the minted pending_events row inherits child_history's own
       source_sender / source_subject; the stitcher remains a FALLBACK when
       history holds nothing.

Cardinal invariant pinned here: an orphan with NO recoverable provenance is
STILL MINTED (a provenance defect must never become a silent miss).
"""

import os
import sqlite3
import sys
import uuid

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SCRIPTS_DIR = os.path.join(_REPO_ROOT, 'scripts')
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from backfill_pending_events_from_child_history import (  # noqa: E402
    backfill,
    find_orphans,
    orphan_event_kwargs,
    provenance_carry_enabled,
)


# ============ helpers ============

def _mk_user(db, email=None):
    email = email or f"parent-{uuid.uuid4().hex[:8]}@example.com"
    return db.create_user(email, 'g-' + uuid.uuid4().hex[:8], 'Parent')


def _insert_history(db, user_id, title, item_date, child_name='Jack',
                    source_email_id='', source_sender='', source_subject='',
                    item_type='event', memory_type='durable'):
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO child_history
               (id, user_id, child_name, item_type, title, detail,
                item_date, source_email_id, source_sender, source_subject,
                memory_type)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (str(uuid.uuid4()), user_id, child_name, item_type, title, '',
             item_date, source_email_id, source_sender, source_subject,
             memory_type))
        conn.commit()


def _pending_rows(db, user_id):
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(
            "SELECT * FROM pending_events WHERE user_id = ?",
            (user_id,)).fetchall()]


def _run_backfill(db, user_id):
    orphans = find_orphans(db, '2026-05-01', only_user_id=user_id)
    backfill(db, orphans, apply=True)
    return orphans


# ============ 1. carry-forward (flag ON) ============

class TestCarryForward:

    def test_carry_on_inherits_sender_and_subject(self, temp_db, monkeypatch):
        """History holds provenance -> the minted row carries it (flag ON).
        No processed_emails row exists, so the stitcher CANNOT be the source
        — the value can only have come from child_history."""
        monkeypatch.setenv('BACKFILL_PROVENANCE_CARRY', '1')
        uid = _mk_user(temp_db)
        _insert_history(
            temp_db, uid, 'Field Day', '2026-09-10',
            source_email_id='gmail-carry-1',
            source_sender='teacher@school.org',
            source_subject='Field Day details for Friday')

        orphans = _run_backfill(temp_db, uid)
        assert len(orphans) == 1
        rows = _pending_rows(temp_db, uid)
        assert len(rows) == 1
        assert rows[0]['source_sender'] == 'teacher@school.org'
        assert rows[0]['source_subject'] == 'Field Day details for Friday'

    def test_flag_off_is_byte_identical_to_historical_call(self, temp_db,
                                                           monkeypatch):
        """Flag OFF (unset): same input mints a row with NULL provenance,
        exactly as before this change (no processed_emails row to stitch)."""
        monkeypatch.delenv('BACKFILL_PROVENANCE_CARRY', raising=False)
        uid = _mk_user(temp_db)
        _insert_history(
            temp_db, uid, 'Field Day', '2026-09-10',
            source_email_id='gmail-carry-2',
            source_sender='teacher@school.org',
            source_subject='Field Day details for Friday')

        _run_backfill(temp_db, uid)
        rows = _pending_rows(temp_db, uid)
        assert len(rows) == 1
        assert rows[0]['source_sender'] in (None, '')
        assert rows[0]['source_subject'] in (None, '')

    def test_stitcher_fallback_preserved_when_history_is_empty(
            self, temp_db, monkeypatch):
        """History provenance empty + matching processed_emails row present
        -> the stitcher still fills the sender/subject with the flag ON.
        Proves Decision 1 gives the stitcher a first choice without
        breaking its fallback role."""
        monkeypatch.setenv('BACKFILL_PROVENANCE_CARRY', '1')
        uid = _mk_user(temp_db)
        temp_db.mark_email_processed(
            'gmail-stitch-1', 'Picture Day reminder',
            'office@school.org', user_id=uid)
        _insert_history(
            temp_db, uid, 'Picture Day', '2026-09-11',
            source_email_id='gmail-stitch-1',
            source_sender='', source_subject='')

        _run_backfill(temp_db, uid)
        rows = _pending_rows(temp_db, uid)
        assert len(rows) == 1
        assert rows[0]['source_sender'] == 'office@school.org'
        assert rows[0]['source_subject'] == 'Picture Day reminder'

    def test_orphan_with_no_provenance_is_STILL_MINTED_never_skipped(
            self, temp_db, monkeypatch):
        """THE ANTI-REGRESSION TEST FOR DECISION 1's REJECTION OF
        "stop minting rows we cannot provenance".

        No history sender, no processed_emails row, flag ON: the row is
        STILL created, with NULL provenance. Refusing to mint would convert
        a cosmetic provenance defect into a silent miss — the one direction
        the North Star forbids. Do NOT "fix" this test into a skip.
        """
        monkeypatch.setenv('BACKFILL_PROVENANCE_CARRY', '1')
        uid = _mk_user(temp_db)
        _insert_history(
            temp_db, uid, 'Book Fair', '2026-09-12',
            source_email_id='gmail-gone-forever',
            source_sender='', source_subject='')

        orphans = _run_backfill(temp_db, uid)
        assert len(orphans) == 1
        rows = _pending_rows(temp_db, uid)
        assert len(rows) == 1, "orphan must be minted even without provenance"
        assert rows[0]['title'] == 'Book Fair'
        assert rows[0]['source_sender'] in (None, '')


# ============ 2. kid inheritance (Decision 2, writer side) ============

class TestKidInheritance:

    def test_real_kid_name_inherited_onto_minted_row(self, temp_db,
                                                     monkeypatch):
        """child_history.child_name carries through to the minted
        pending_events row — a real kid name puts the row under the
        participant floor's protection."""
        monkeypatch.setenv('BACKFILL_PROVENANCE_CARRY', '1')
        uid = _mk_user(temp_db)
        temp_db.add_child(uid, 'Jack')
        _insert_history(temp_db, uid, 'Swim Meet', '2026-09-13',
                        child_name='Jack')

        _run_backfill(temp_db, uid)
        rows = _pending_rows(temp_db, uid)
        assert len(rows) == 1
        assert rows[0]['child_name'] == 'Jack'

    def test_family_sentinel_passes_through_unchanged(self, temp_db,
                                                      monkeypatch):
        """A Family-labeled history row is minted AS Family. This writer
        never re-attributes — Family-labeled rows are the upstream
        attribution work's domain (task #11), and guessing a kid here
        would violate no-evidence-no-name."""
        monkeypatch.setenv('BACKFILL_PROVENANCE_CARRY', '1')
        uid = _mk_user(temp_db)
        temp_db.add_child(uid, 'Jack')
        _insert_history(temp_db, uid, 'School Gala', '2026-09-14',
                        child_name='Family')

        _run_backfill(temp_db, uid)
        rows = _pending_rows(temp_db, uid)
        assert len(rows) == 1
        assert rows[0]['child_name'] == 'Family'


# ============ 3. source_subject migration ============

class TestSourceSubjectMigration:

    def test_child_history_has_source_subject_column(self, temp_db):
        with temp_db._connection() as conn:
            cols = [r[1] for r in
                    conn.execute("PRAGMA table_info(child_history)").fetchall()]
        assert 'source_subject' in cols
        assert 'source_sender' in cols

    def test_migration_is_idempotent(self, temp_dir):
        """Constructing Database twice on the same file (running _init_db
        twice) must not raise and must not duplicate the column."""
        from database import Database
        db_path = os.path.join(temp_dir, 'idempotent.db')
        Database(db_path=db_path)
        db2 = Database(db_path=db_path)
        with db2._connection() as conn:
            cols = [r[1] for r in
                    conn.execute("PRAGMA table_info(child_history)").fetchall()]
        assert cols.count('source_subject') == 1

    def test_save_history_items_populates_source_subject(self, temp_db):
        """A fresh save_history_items call writes the subject going
        forward, for events and actions alike."""
        uid = _mk_user(temp_db)
        temp_db.save_history_items(uid, {
            'events': [{
                'title': 'Curriculum Night',
                'date': '2026-09-20',
                'child': 'Jack',
                'gmail_id': 'gmail-shi-1',
                'source_sender': 'principal@school.org',
                'source_subject_full': 'Curriculum Night is Sept 20',
            }],
            'action_items': [{
                'task': 'Sign the field trip form',
                'deadline': '2026-09-22',
                'child': 'Jack',
                'gmail_id': 'gmail-shi-2',
                'source_sender': 'teacher@school.org',
                'source_subject': 'Field trip form due',
            }],
        })
        with temp_db._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = {r['title']: dict(r) for r in conn.execute(
                "SELECT title, source_subject FROM child_history "
                "WHERE user_id = ?", (uid,)).fetchall()}
        assert rows['Curriculum Night']['source_subject'] == \
            'Curriculum Night is Sept 20'
        assert rows['Sign the field trip form']['source_subject'] == \
            'Field trip form due'

    def test_pre_migration_null_subject_row_does_not_raise(self, temp_db,
                                                           monkeypatch):
        """A history row with NULL source_subject (pre-migration shape)
        flows through find_orphans + the kwargs mapper + backfill without
        raising, and mints with NULL subject."""
        monkeypatch.setenv('BACKFILL_PROVENANCE_CARRY', '1')
        uid = _mk_user(temp_db)
        with temp_db._connection() as conn:
            conn.execute(
                """INSERT INTO child_history
                   (id, user_id, child_name, item_type, title, detail,
                    item_date, source_email_id, memory_type)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (str(uuid.uuid4()), uid, 'Jack', 'event', 'Legacy Row', '',
                 '2026-09-15', '', 'durable'))
            conn.commit()

        orphans = _run_backfill(temp_db, uid)
        assert len(orphans) == 1
        assert orphans[0].get('source_subject') is None
        rows = _pending_rows(temp_db, uid)
        assert len(rows) == 1
        assert rows[0]['source_subject'] in (None, '')


# ============ 4. lockstep: cron and script share one kwargs mapper ============

class TestLockstep:

    def _function_body(self, source: str, def_line: str, end_marker: str):
        start = source.index(def_line)
        end = source.index(end_marker, start)
        body = source[start:end]
        # Scan CODE only — the comments in both call sites deliberately
        # name the forbidden pattern ("do not hardcode source_sender=None")
        # and must not trip the scan.
        return '\n'.join(
            line for line in body.splitlines()
            if not line.strip().startswith('#'))

    def test_cron_routes_through_shared_mapper_no_hardcoded_none(self):
        """The nightly cron's per-orphan block must build kwargs via
        orphan_event_kwargs and must not hardcode source_sender=None /
        source_subject=None. Guards the exact drift that caused the
        57-row no-provenance class (both callers inlining the kwargs)."""
        with open(os.path.join(_REPO_ROOT, 'web_server.py'),
                  encoding='utf-8') as f:
            src = f.read()
        body = self._function_body(
            src, 'def _backfill_pending_events_tick', 'run_seconds=')
        assert 'orphan_event_kwargs(' in body
        assert 'source_sender=None' not in body
        assert 'source_subject=None' not in body

    def test_script_routes_through_shared_mapper_no_hardcoded_none(self):
        with open(os.path.join(_SCRIPTS_DIR,
                               'backfill_pending_events_from_child_history.py'),
                  encoding='utf-8') as f:
            src = f.read()
        body = self._function_body(src, 'def backfill(', 'def main(')
        assert 'orphan_event_kwargs(' in body
        assert 'source_sender=None' not in body
        assert 'source_subject=None' not in body

    def test_mapper_flag_off_reproduces_historical_kwargs(self, monkeypatch):
        monkeypatch.delenv('BACKFILL_PROVENANCE_CARRY', raising=False)
        assert provenance_carry_enabled() is False
        kwargs = orphan_event_kwargs({
            'user_id': 'u-1', 'child_name': 'Jack', 'title': 'Field Day',
            'item_date': '2026-09-10', 'source_email_id': 'g-1',
            'source_sender': 'teacher@school.org',
            'source_subject': 'Field Day!', 'memory_type': 'bogus',
            'detail': 'bring sunscreen',
        })
        assert kwargs['source_sender'] is None
        assert kwargs['source_subject'] is None
        assert kwargs['child_name'] == 'Jack'
        assert kwargs['memory_type'] == 'durable'   # bogus -> fallback
        assert kwargs['title'] == 'Field Day'
        assert kwargs['start_time'] == '2026-09-10'
        assert kwargs['user_id'] == 'u-1'
        assert kwargs['all_day'] is True

    def test_mapper_flag_on_carries_and_blank_stays_none(self, monkeypatch):
        """ON: real provenance carried; EMPTY history provenance maps to
        None (not ''), leaving the stitcher free to try its fallback."""
        monkeypatch.setenv('BACKFILL_PROVENANCE_CARRY', '1')
        carried = orphan_event_kwargs({
            'user_id': 'u-1', 'child_name': 'Jack', 'title': 'Field Day',
            'item_date': '2026-09-10', 'source_email_id': 'g-1',
            'source_sender': 'teacher@school.org',
            'source_subject': 'Field Day!',
        })
        assert carried['source_sender'] == 'teacher@school.org'
        assert carried['source_subject'] == 'Field Day!'
        blank = orphan_event_kwargs({
            'user_id': 'u-1', 'child_name': 'Jack', 'title': 'Field Day',
            'item_date': '2026-09-10', 'source_email_id': 'g-1',
            'source_sender': '  ', 'source_subject': None,
        })
        assert blank['source_sender'] is None
        assert blank['source_subject'] is None

    def test_mapper_returns_none_for_undated_orphan(self, monkeypatch):
        monkeypatch.delenv('BACKFILL_PROVENANCE_CARRY', raising=False)
        assert orphan_event_kwargs({
            'user_id': 'u-1', 'title': 'No date', 'item_date': '  ',
        }) is None
