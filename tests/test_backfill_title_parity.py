"""Title-parity tests for find_orphans (spec Decision 3,
BACKFILL_TITLE_PARITY, default OFF, read at call time).

The asymmetry: pending_events.title goes through title_utils.
clean_event_title at write time (database.py add_pending_event);
child_history.title is stored raw. find_orphans therefore compared a RAW
candidate against a CLEANED sibling, and a row that ALREADY EXISTS could be
declared an orphan and re-minted without provenance.

WHAT PARITY ACTUALLY CHANGES (measured, corrected after review — the first
version of this docstring named the wrong shape). Any PURE prefix/suffix
difference ALREADY matches with the flag OFF, because _normalize_event_title
strips a single-token "word -- " prefix itself and _events_are_similar has a
substring-containment branch:

    OFF and ON both match   "Jack -- Field Day"        vs "Field Day"
    OFF and ON both match   "Jack Grosbard -- Soccer"  vs "Soccer"
    OFF and ON both match   "Family - Picnic"          vs "Picnic"

The class parity moves is decoration + core where the EXISTING title carries
extra tokens the core lacks, so containment fails:

    OFF orphan, ON dupe     "Jack Grosbard -- Soccer"  vs "Soccer practice session"
    OFF orphan, ON dupe     "Family - Picnic"          vs "Picnic at the park with friends"

Whoever runs the pre-flip dry-run diff must hunt THAT shape; a clean result
on pure-prefix pairs proves nothing.

Parity is NOT "strictly duplicate-finding". It can match FEWER rows too
(safe direction: mints a row), and "more matches" is not "more TRUE
matches" — TestPossessorGuard is a case where a broader matcher DELETES a
real event. find_orphans short-circuits before add_pending_event, so every
newly-matched row skips ALL of add_pending_event's compensating behavior:
the possessor guard, _maybe_resurrect_hidden_row, and the dedup-hit
title/description/provenance enrichment.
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
    title_parity_enabled,
)


def _mk_user(temp_db):
    return temp_db.create_user(
        f"parity-{uuid.uuid4().hex[:8]}@example.com",
        'g-' + uuid.uuid4().hex[:8], 'Parent')


def _insert_history(db, user_id, title, item_date, child_name='Jack',
                    source_email_id=''):
    with db._connection() as conn:
        conn.execute(
            """INSERT INTO child_history
               (id, user_id, child_name, item_type, title, detail,
                item_date, source_email_id, source_sender, source_subject,
                memory_type)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', '', 'durable')""",
            (str(uuid.uuid4()), user_id, child_name, 'event', title, '',
             item_date, source_email_id))
        conn.commit()


def _insert_pending(db, user_id, title, date):
    db.add_pending_event(
        event_id=str(uuid.uuid4()), title=title, start_time=date,
        all_day=True, user_id=user_id,
        source_sender='sibling-sender@school.org',
        source_subject='sibling subject')


def _pending_count(db, user_id):
    with db._connection() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM pending_events WHERE user_id = ?",
            (user_id,)).fetchone()[0]


class TestPossessorGuard:
    """Two kids' birthday parties on ONE day. The class the possessor-
    mismatch guard (_leading_possessor, database.py) was built for after
    Allison Rothbart's 2026-05-28 report.

    find_orphans short-circuits BEFORE add_pending_event, so the guard only
    protects this row if find_orphans passes raw_a/raw_b itself.
    Broadening the matcher without that DELETES Anaya's party: parity ON
    reported 0 orphans and the event was never minted, while
    add_pending_event's own dedup returns False on the same pair and would
    have inserted it.
    """

    def test_two_birthdays_same_day_both_survive_parity_on(self, temp_db,
                                                           monkeypatch):
        uid = _mk_user(temp_db)
        temp_db.add_child(uid, 'Jack Grosbard')
        _insert_pending(temp_db, uid, "Aurora's Birthday Party Brunch",
                        '2026-09-19')
        _insert_history(temp_db, uid,
                        "Jack Grosbard -- Anaya's Birthday Party",
                        '2026-09-19')

        monkeypatch.delenv('BACKFILL_TITLE_PARITY', raising=False)
        assert len(find_orphans(temp_db, '2026-05-01', only_user_id=uid)) == 1

        monkeypatch.setenv('BACKFILL_TITLE_PARITY', '1')
        orphans = find_orphans(temp_db, '2026-05-01', only_user_id=uid)
        assert len(orphans) == 1, \
            "possessor mismatch: Anaya's party is NOT Aurora's party"

        backfill(temp_db, orphans, apply=True)
        with temp_db._connection() as conn:
            titles = sorted(r[0] for r in conn.execute(
                "SELECT title FROM pending_events WHERE user_id = ?",
                (uid,)).fetchall())
        assert len(titles) == 2, "both parties must exist as separate rows"
        assert any("Anaya" in t for t in titles)

    def test_same_possessor_still_collapses(self, temp_db, monkeypatch):
        """The guard is a mismatch guard, not a birthday exemption: the
        SAME possessor on both sides still dedups under parity."""
        monkeypatch.setenv('BACKFILL_TITLE_PARITY', '1')
        uid = _mk_user(temp_db)
        temp_db.add_child(uid, 'Jack Grosbard')
        _insert_pending(temp_db, uid, "Aurora's Birthday Party Brunch",
                        '2026-09-19')
        _insert_history(temp_db, uid,
                        "Jack Grosbard -- Aurora's Birthday Party",
                        '2026-09-19')

        assert find_orphans(temp_db, '2026-05-01', only_user_id=uid) == []


class TestFlipCases:
    """Rows that today are wrongly declared orphans (flag OFF, pinned) and
    that parity correctly recognizes as already-present (flag ON).

    NOTE the shape: each pairs a decorated candidate with a LONGER existing
    sibling. That extra-tokens-on-the-existing-title shape is the real
    class — a bare prefix over an identical core already matches with the
    flag OFF (TestSpecLiteralAnchor)."""

    def test_multi_token_name_prefix_off_declares_orphan(self, temp_db,
                                                         monkeypatch):
        monkeypatch.delenv('BACKFILL_TITLE_PARITY', raising=False)
        uid = _mk_user(temp_db)
        temp_db.add_child(uid, 'Jack Grosbard')
        _insert_pending(temp_db, uid, 'Soccer practice session', '2026-09-10')
        _insert_history(temp_db, uid, 'Jack Grosbard -- Soccer', '2026-09-10')

        orphans = find_orphans(temp_db, '2026-05-01', only_user_id=uid)
        assert len(orphans) == 1, \
            "pins today's behavior: raw-vs-cleaned comparison misses the dup"

    def test_multi_token_name_prefix_on_recognizes_duplicate(self, temp_db,
                                                             monkeypatch):
        monkeypatch.setenv('BACKFILL_TITLE_PARITY', '1')
        uid = _mk_user(temp_db)
        temp_db.add_child(uid, 'Jack Grosbard')
        _insert_pending(temp_db, uid, 'Soccer practice session', '2026-09-10')
        _insert_history(temp_db, uid, 'Jack Grosbard -- Soccer', '2026-09-10')

        orphans = find_orphans(temp_db, '2026-05-01', only_user_id=uid)
        assert orphans == [], \
            "cleaned 'Soccer' is contained in the existing sibling — no re-mint"

    def test_generic_prefix_off_declares_orphan_on_recognizes(self, temp_db,
                                                              monkeypatch):
        uid = _mk_user(temp_db)
        _insert_pending(temp_db, uid, 'Picnic at the park with friends',
                        '2026-09-11')
        _insert_history(temp_db, uid, 'Family - Picnic', '2026-09-11',
                        child_name='Family')

        monkeypatch.delenv('BACKFILL_TITLE_PARITY', raising=False)
        assert len(find_orphans(temp_db, '2026-05-01', only_user_id=uid)) == 1

        monkeypatch.setenv('BACKFILL_TITLE_PARITY', '1')
        assert find_orphans(temp_db, '2026-05-01', only_user_id=uid) == []


class TestSpecLiteralAnchor:
    """Shapes that ALREADY match with the flag OFF. Pinned so nobody
    re-diagnoses a pure prefix/suffix difference as the leak class and
    reads a clean dry-run diff on these as proof the flip is safe. The
    real class is TestFlipCases (decoration + a LONGER existing sibling).
    """

    @pytest.mark.parametrize('kid,history_title,existing_title', [
        # spec's literal anchor: single-token "-- " prefix
        ('Jack', 'Jack -- Field Day', 'Field Day'),
        # multi-token name prefix over an IDENTICAL core
        ('Jack Grosbard', 'Jack Grosbard -- Soccer', 'Soccer'),
        # single-dash generic label over an IDENTICAL core
        ('Jack', 'Family - Picnic', 'Picnic'),
    ])
    def test_pure_prefix_matches_in_both_arms(self, temp_db, monkeypatch,
                                              kid, history_title,
                                              existing_title):
        uid = _mk_user(temp_db)
        temp_db.add_child(uid, kid)
        _insert_pending(temp_db, uid, existing_title, '2026-09-12')
        _insert_history(temp_db, uid, history_title, '2026-09-12')

        monkeypatch.delenv('BACKFILL_TITLE_PARITY', raising=False)
        assert find_orphans(temp_db, '2026-05-01', only_user_id=uid) == []
        monkeypatch.setenv('BACKFILL_TITLE_PARITY', '1')
        assert find_orphans(temp_db, '2026-05-01', only_user_id=uid) == []

    def test_parity_can_also_match_FEWER_rows(self, temp_db, monkeypatch):
        """Parity is not one-directional. Stripping decoration can also
        REMOVE a token that was carrying the match, so a pair that dedups
        with the flag OFF becomes an orphan with it ON. Safe direction
        (mints a row, shows the item), but it disproves "strictly
        duplicate-finding" — pinned because that false claim shipped in the
        first version of this file's docstring."""
        uid = _mk_user(temp_db)
        _insert_pending(temp_db, uid, 'Family Picnic', '2026-09-16')
        _insert_history(temp_db, uid, 'Family - Picnic Rain Date',
                        '2026-09-16', child_name='Family')

        monkeypatch.delenv('BACKFILL_TITLE_PARITY', raising=False)
        assert find_orphans(temp_db, '2026-05-01', only_user_id=uid) == []
        monkeypatch.setenv('BACKFILL_TITLE_PARITY', '1')
        assert len(find_orphans(temp_db, '2026-05-01', only_user_id=uid)) == 1


class TestNoFalseCollapse:

    def test_cleaner_never_makes_unlike_things_alike(self, temp_db,
                                                     monkeypatch):
        """'Jack Grosbard -- Field Day' vs an existing 'Field Trip' stays an
        orphan with the flag ON: the cleaner can only remove kid/label
        decoration, never blur two different events into one."""
        uid = _mk_user(temp_db)
        temp_db.add_child(uid, 'Jack Grosbard')
        _insert_pending(temp_db, uid, 'Field Trip', '2026-09-13')
        _insert_history(temp_db, uid, 'Jack Grosbard -- Field Day',
                        '2026-09-13')

        monkeypatch.delenv('BACKFILL_TITLE_PARITY', raising=False)
        assert len(find_orphans(temp_db, '2026-05-01', only_user_id=uid)) == 1
        monkeypatch.setenv('BACKFILL_TITLE_PARITY', '1')
        assert len(find_orphans(temp_db, '2026-05-01', only_user_id=uid)) == 1

    def test_one_email_many_distinct_events_all_minted(self, temp_db,
                                                       monkeypatch):
        """REGRESSION TEST for the REJECTED email-id-suppression design: one
        email legitimately produces several distinct events (a camp guide
        with a first day AND a forms deadline). Sharing a source_email_id
        must NEVER suppress a distinct event — provenance identity is a
        corroborating signal, not an independent suppressor. Both rows mint
        with parity ON."""
        monkeypatch.setenv('BACKFILL_TITLE_PARITY', '1')
        uid = _mk_user(temp_db)
        _insert_history(temp_db, uid, 'Camp first day', '2026-09-14',
                        source_email_id='gmail-camp-guide')
        _insert_history(temp_db, uid, 'Forms deadline for camp', '2026-09-14',
                        source_email_id='gmail-camp-guide')

        orphans = find_orphans(temp_db, '2026-05-01', only_user_id=uid)
        assert len(orphans) == 2
        backfill(temp_db, orphans, apply=True)
        assert _pending_count(temp_db, uid) == 2


class TestRosterCache:

    def test_roster_fetched_once_per_user(self, temp_db, monkeypatch):
        """An all-candidates run fetches each user's roster exactly once —
        guards the single-worker cost of a fleet run."""
        monkeypatch.setenv('BACKFILL_TITLE_PARITY', '1')
        uid = _mk_user(temp_db)
        temp_db.add_child(uid, 'Jack Grosbard')
        for i, (title, d) in enumerate([
                ('Jack Grosbard -- Soccer', '2026-09-10'),
                ('Jack Grosbard -- Art Show', '2026-09-11'),
                ('Bake Sale', '2026-09-12')]):
            _insert_history(temp_db, uid, title, d)

        calls = {'n': 0}
        real = temp_db.get_user_children

        def _counting(user_id):
            calls['n'] += 1
            return real(user_id)

        monkeypatch.setattr(temp_db, 'get_user_children', _counting)
        find_orphans(temp_db, '2026-05-01', only_user_id=uid)
        assert calls['n'] == 1

    def test_flag_off_never_touches_roster(self, temp_db, monkeypatch):
        """OFF = byte-identical, including zero extra queries."""
        monkeypatch.delenv('BACKFILL_TITLE_PARITY', raising=False)
        assert title_parity_enabled() is False
        uid = _mk_user(temp_db)
        temp_db.add_child(uid, 'Jack Grosbard')
        _insert_history(temp_db, uid, 'Jack Grosbard -- Soccer', '2026-09-10')

        calls = {'n': 0}
        real = temp_db.get_user_children

        def _counting(user_id):
            calls['n'] += 1
            return real(user_id)

        monkeypatch.setattr(temp_db, 'get_user_children', _counting)
        find_orphans(temp_db, '2026-05-01', only_user_id=uid)
        assert calls['n'] == 0
