"""UNREACHABLE UNDATED ACTION ITEMS — the two default-OFF flags that stop the
product silently destroying obligations it never showed anyone.

THE DEFECT, measured against prod on 2026-08-03: 969 action_items rows were
undated, not done, not dismissed, NOT hidden, and parent_actionable != 1 (948
NULL, 21 an explicit 0), across 45 customers. An UNDATED action renders only
when todo_promotion.on_your_list_member passes it, and that requires
parent_actionable == '1' — so all 969 rendered in no digest, appeared in no
Hidden footer, carried no hidden_reason, were excluded from the family timeline
(/api/history passes exclude_undated_actions=True), and were invisible to every
audit we own, all of which key on hidden_at. Then cleanup_old_records deletes
undated undone rows 30 days after creation, and main._finalize_digest_job runs
that cleanup after EVERY digest delivery. Extracted from a real email -> never
shown -> never marked hidden -> destroyed, no trace. ~41% of a sampled 100 were
real parent obligations (school health-form portals, 2026-27 enrollment, camp
balances); 88% of sampled customers had at least one.

TWO INDEPENDENT FLAGS, because they answer different questions and the founder
should be able to take one without the other:

  PRESERVE_UNREACHABLE_ACTIONS  — stop destroying them. ZERO customer-visible
    change: the rows render nowhere today, so keeping them alters no digest.

  UNDATED_ACTION_MINT_INVARIANT — stop creating them unreachable. This is NOT a
    decision to surface more to-dos; it makes a to-do REACHABLE and therefore
    FILTERABLE, with a hidden_reason, in the footer. Reachable-then-filtered is
    the correct end state. Unreachable is not filtering, it is loss.

Both are read at call time and both are byte-identical OFF, which is what
TestFlagsOffAreByteIdentical pins.
"""
import datetime
import itertools
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from database import Database
from digest_sender import DigestSender
from todo_promotion import (mint_undated_actionable, on_your_list_member,
                            resolve_minted_parent_actionable)

TASK = 'Register your child for the 2026-2027 Afterschool Program'
JUNK = 'Buy Chuck E. Cheese Family Deal on Groupon app using code SUMMER'


@pytest.fixture
def mint_on(monkeypatch):
    monkeypatch.setenv('UNDATED_ACTION_MINT_INVARIANT', '1')


@pytest.fixture
def mint_off(monkeypatch):
    monkeypatch.delenv('UNDATED_ACTION_MINT_INVARIANT', raising=False)


def _db(tmp_path, name='t.db'):
    return Database(db_path=str(tmp_path / name))


def _user(db, email='parent@example.com'):
    return db.create_user(email, 'g-' + email, 'Parent')


# =========================================================================== #
# 1 — the in-memory chokepoint
# =========================================================================== #

class TestMintUndatedActionable:
    def test_untagged_undated_row_is_stamped_and_becomes_a_member(self, mint_on):
        it = {'task': TASK, 'deadline': None}
        assert mint_undated_actionable(it) is True
        assert str(it['parent_actionable']) == '1'
        assert on_your_list_member(it) is True

    @pytest.mark.parametrize('pa', [None, ''])
    def test_every_absent_shape_counts_as_no_decision(self, mint_on, pa):
        it = {'task': TASK, 'deadline': '', 'parent_actionable': pa}
        assert mint_undated_actionable(it) is True
        assert on_your_list_member(it) is True

    def test_missing_key_entirely_is_stamped(self, mint_on):
        it = {'task': TASK}
        assert mint_undated_actionable(it) is True
        assert on_your_list_member(it) is True

    @pytest.mark.parametrize('pa', [0, '0'])
    def test_an_explicit_zero_is_a_verdict_and_survives(self, mint_on, pa):
        """The line database.repair_availability_actionable already draws. The
        rubric sets 0 for FYIs, teacher-actor tasks and save-the-dates;
        overriding it would float teacher noise onto the to-do surface. This
        helper fills an ABSENCE, it does not overturn a decision."""
        it = {'task': TASK, 'deadline': None, 'parent_actionable': pa}
        assert mint_undated_actionable(it) is False
        assert it['parent_actionable'] == pa

    def test_an_existing_one_is_left_alone(self, mint_on):
        it = {'task': TASK, 'deadline': None, 'parent_actionable': 1}
        assert mint_undated_actionable(it) is False

    def test_a_dated_row_is_never_widened(self, mint_on):
        """Dated rows render regardless of this column, so touching them buys
        nothing and moves bytes."""
        it = {'task': TASK, 'deadline': '2026-09-15'}
        assert mint_undated_actionable(it) is False
        assert 'parent_actionable' not in it

    def test_flag_off_is_a_no_op(self, mint_off):
        it = {'task': TASK, 'deadline': None}
        assert mint_undated_actionable(it) is False
        assert it == {'task': TASK, 'deadline': None}
        assert on_your_list_member(it) is False

    def test_fail_open_on_garbage(self, mint_on):
        for junk in (None, 'string', [], 7):
            assert mint_undated_actionable(junk) is False


class TestResolveMintedParentActionable:
    """The durable end, as a pure function, so both DB backends share one rule."""

    @pytest.mark.parametrize('deadline', [None, '', '   '])
    def test_undated_and_untagged_resolves_to_one(self, mint_on, deadline):
        assert resolve_minted_parent_actionable(deadline, None) == 1

    def test_explicit_zero_is_preserved(self, mint_on):
        assert resolve_minted_parent_actionable(None, 0) == 0

    def test_dated_row_is_passed_through_untouched(self, mint_on):
        assert resolve_minted_parent_actionable('2026-09-15', None) is None

    def test_flag_off_passes_everything_through(self, mint_off):
        assert resolve_minted_parent_actionable(None, None) is None


# =========================================================================== #
# 2 — the durable chokepoint: every producer that reaches the DB
# =========================================================================== #

class TestDurableMintInvariant:
    """add_action_item is the ONE durable writer, so pinning it here covers the
    producers that never pass through parse_emails: the items_to_bring persist
    loops (no such field by construction), forward_in/SMS ingest (the dedicated
    prompt omits the field entirely), the initial scan, the reparse endpoint."""

    def test_an_undated_untagged_insert_lands_reachable(self, tmp_path, mint_on):
        db = _db(tmp_path)
        uid = _user(db)
        iid = db.add_action_item('a1', TASK, uid, deadline=None,
                                 child_name='Family', source_email_id='e1')
        row = dict(db.get_action_item(iid))
        assert row['parent_actionable'] == 1
        assert on_your_list_member(row) is True

    def test_a_bring_row_persisted_with_no_tag_lands_reachable(self, tmp_path,
                                                               mint_on):
        """main._persist_and_filter_action_items' items_to_bring loop passes no
        parent_actionable at all. digest_sender stamps the RENDER copy, but the
        stored row stayed NULL, so the same bring-item vanished from every
        later digest and was then deleted."""
        db = _db(tmp_path)
        uid = _user(db)
        iid = db.add_action_item('b1', 'A labeled bottle of sunscreen', uid,
                                 deadline=None, item_type='bring',
                                 child_name='Benji', source_email_id='e2')
        assert dict(db.get_action_item(iid))['parent_actionable'] == 1

    def test_an_explicit_zero_still_stores_zero(self, tmp_path, mint_on):
        db = _db(tmp_path)
        uid = _user(db)
        iid = db.add_action_item('a2', TASK, uid, deadline=None,
                                 source_email_id='e1', parent_actionable=0)
        assert dict(db.get_action_item(iid))['parent_actionable'] == 0

    def test_a_dated_insert_is_unchanged(self, tmp_path, mint_on):
        db = _db(tmp_path)
        uid = _user(db)
        iid = db.add_action_item('a3', TASK, uid, deadline='2026-09-15',
                                 source_email_id='e1')
        assert dict(db.get_action_item(iid))['parent_actionable'] is None

    def test_flag_off_stores_null_exactly_as_today(self, tmp_path, mint_off):
        db = _db(tmp_path)
        uid = _user(db)
        iid = db.add_action_item('a4', TASK, uid, deadline=None,
                                 source_email_id='e1')
        row = dict(db.get_action_item(iid))
        assert row['parent_actionable'] is None
        assert on_your_list_member(row) is False


class TestParserPipelineAppliesIt:
    """The pass is wired into run_post_extraction_pipeline, the SHARED pass list
    production and the september_class_audit replay instrument both run. Pinning
    the real pipeline (not the helper) is what catches the pass being wired into
    a code path nothing calls — the exact shape of the 2026-07-30 instrument
    gap, and of the 'On your list' section that shipped without rendering in any
    real send."""

    @staticmethod
    def _results(actions):
        return {'events': [], 'action_items': list(actions),
                'schedule_changes': [], 'items_to_bring': []}

    def _run(self, actions):
        from claude_parser import ClaudeParser
        parser = ClaudeParser(model='test-model')
        return parser.run_post_extraction_pipeline(
            self._results(actions), [])

    def test_the_pipeline_stamps_an_untagged_undated_todo(self, mint_on):
        out = self._run([{'task': TASK, 'deadline': None, 'child': 'Family',
                          'urgency': 'medium', 'gmail_id': 'e1'}])
        assert len(out['action_items']) == 1
        assert on_your_list_member(out['action_items'][0]) is True

    def test_the_pipeline_leaves_an_explicit_zero_alone(self, mint_on):
        out = self._run([{'task': JUNK, 'deadline': None, 'child': 'Family',
                          'urgency': 'low', 'parent_actionable': 0,
                          'gmail_id': 'e2'}])
        assert out['action_items'][0]['parent_actionable'] == 0

    def test_the_pipeline_is_a_no_op_with_the_flag_off(self, mint_off):
        out = self._run([{'task': TASK, 'deadline': None, 'child': 'Family',
                          'urgency': 'medium', 'gmail_id': 'e1'}])
        assert out['action_items'][0].get('parent_actionable') is None


# =========================================================================== #
# 3 — end to end: the row actually RENDERS, through the canonical path
# =========================================================================== #

_RENDER_DB_SEQ = itertools.count()


def _sender(tmp_path, email='alixgrosbard@gmail.com'):
    # A fresh DB file per call: two senders in one test would otherwise collide
    # on the users.google_id unique constraint.
    db = _db(tmp_path, f'render-{next(_RENDER_DB_SEQ)}.db')
    uid = db.create_user(email, 'g-' + email, 'Test')
    s = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._cached_user_email = email
    return s


def _parsed(actions):
    return {'events': [], 'action_items': list(actions), 'schedule_changes': [],
            'items_to_bring': [], 'coming_up': [], 'class_life': []}


class TestRendersEndToEnd:
    """Not 'the field is set' — the item is actually IN the digest HTML that
    _generate_html_v2 produces. Pinning the field alone is how the 'On your
    list' section shipped once without rendering in any real send."""

    def test_an_untagged_undated_todo_renders_once_stamped(self, tmp_path,
                                                           monkeypatch):
        monkeypatch.delenv('TODO_SURFACE', raising=False)
        monkeypatch.delenv('TODO_LIST_ENABLED', raising=False)
        s = _sender(tmp_path)

        raw = {'task': TASK, 'deadline': None, 'child': 'Family',
               'source_email_id': 'e1'}
        monkeypatch.delenv('UNDATED_ACTION_MINT_INVARIANT', raising=False)
        before = s._generate_html_v2(_parsed([dict(raw)]), email_count=1)
        assert 'Afterschool Program' not in before, (
            'precondition: an untagged undated to-do renders nowhere today')

        monkeypatch.setenv('UNDATED_ACTION_MINT_INVARIANT', '1')
        stamped = dict(raw)
        assert mint_undated_actionable(stamped) is True
        after = s._generate_html_v2(_parsed([stamped]), email_count=1)
        assert 'Afterschool Program' in after

    def test_a_stamped_row_is_reachable_by_the_filters_not_exempt_from_them(
            self, tmp_path, monkeypatch):
        """The point of the flag, stated as a test. Stamping does not bypass the
        render-stage vetoes — admin_residue_veto still drops a stamped row. That
        is what 'reachable and therefore filterable' means: the surface gets to
        decide, instead of the row being lost before anyone looks at it."""
        monkeypatch.delenv('TODO_SURFACE', raising=False)
        monkeypatch.delenv('TODO_LIST_ENABLED', raising=False)
        monkeypatch.setenv('UNDATED_ACTION_MINT_INVARIANT', '1')
        s = _sender(tmp_path)
        vetoed = {'task': 'Review and accept required policies',
                  'deadline': None, 'child': 'Family', 'source_email_id': 'e9'}
        assert mint_undated_actionable(vetoed) is True
        assert on_your_list_member(vetoed) is False
        html = s._generate_html_v2(_parsed([vetoed]), email_count=1)
        assert 'required policies' not in html


# =========================================================================== #
# 4 — THE DELETE GUARD (the headline). Preservation, not surfacing.
# =========================================================================== #

def _age_row(db, item_id, days):
    with db._connection() as conn:
        conn.execute(
            "UPDATE action_items SET created_at = datetime('now', ?) "
            "WHERE item_id = ?", (f'-{days} days', item_id))
        conn.commit()


def _seed_unreachable(db, uid, item_id=None, task=TASK, pa=None, age=45):
    """An undated, undone, un-hidden, un-dismissed row older than the cleanup
    boundary — exactly the 969-row shape."""
    item_id = item_id or f'u-{task[:8]}-{pa}'
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO action_items (item_id, user_id, task, deadline, "
            "item_type, parent_actionable) VALUES (?, ?, ?, NULL, 'action', ?)",
            (item_id, uid, task, pa))
        conn.commit()
    _age_row(db, item_id, age)
    return item_id


class TestPreserveUnreachableActions:
    @pytest.mark.parametrize('pa', [None, 0])
    def test_off_by_default_the_row_is_destroyed(self, tmp_path, monkeypatch,
                                                 pa):
        """The defect, asserted rather than assumed. If this ever stops failing,
        the cleanup changed and the guard can be reconsidered."""
        monkeypatch.delenv('PRESERVE_UNREACHABLE_ACTIONS', raising=False)
        db = _db(tmp_path)
        uid = _user(db)
        iid = _seed_unreachable(db, uid, pa=pa)
        db.cleanup_old_records(days=30)
        assert db.get_action_item(iid) is None

    @pytest.mark.parametrize('pa', [None, 0])
    def test_on_the_row_survives(self, tmp_path, monkeypatch, pa):
        monkeypatch.setenv('PRESERVE_UNREACHABLE_ACTIONS', '1')
        db = _db(tmp_path)
        uid = _user(db)
        iid = _seed_unreachable(db, uid, pa=pa)
        db.cleanup_old_records(days=30)
        assert db.get_action_item(iid) is not None

    def test_on_the_per_user_branch_also_preserves(self, tmp_path, monkeypatch):
        """main._finalize_digest_job calls the global branch; several admin
        paths call the per-user one. Both carry the guard or the row dies on
        whichever path runs first."""
        monkeypatch.setenv('PRESERVE_UNREACHABLE_ACTIONS', '1')
        db = _db(tmp_path)
        uid = _user(db)
        iid = _seed_unreachable(db, uid)
        db.cleanup_old_records(days=30, user_id=uid)
        assert db.get_action_item(iid) is not None

    def test_a_reachable_row_is_still_collected(self, tmp_path, monkeypatch):
        """The guard must not turn the cleanup off. A parent_actionable=1 row
        WAS shown to the customer, so the normal 30-day lifecycle applies."""
        monkeypatch.setenv('PRESERVE_UNREACHABLE_ACTIONS', '1')
        db = _db(tmp_path)
        uid = _user(db)
        iid = _seed_unreachable(db, uid, item_id='reachable', pa=1)
        db.cleanup_old_records(days=30)
        assert db.get_action_item(iid) is None

    def test_a_hidden_row_is_still_collected(self, tmp_path, monkeypatch):
        """Hidden-with-a-reason went through the recoverable Hidden footer. The
        guard is about rows with NO record of ever having been suppressed."""
        monkeypatch.setenv('PRESERVE_UNREACHABLE_ACTIONS', '1')
        db = _db(tmp_path)
        uid = _user(db)
        iid = _seed_unreachable(db, uid, item_id='hidden-row')
        db.mark_action_hidden(uid, iid, 'marketing_sender')
        db.cleanup_old_records(days=30)
        assert db.get_action_item(iid) is None

    def test_a_dismissed_row_is_still_collected(self, tmp_path, monkeypatch):
        """The parent acted on it. Bounds table growth without risking anything
        she never saw."""
        monkeypatch.setenv('PRESERVE_UNREACHABLE_ACTIONS', '1')
        db = _db(tmp_path)
        uid = _user(db)
        iid = _seed_unreachable(db, uid, item_id='dismissed-row')
        with db._connection() as conn:
            conn.execute("UPDATE action_items SET dismissed_at = "
                         "datetime('now') WHERE item_id = ?", (iid,))
            conn.commit()
        db.cleanup_old_records(days=30)
        assert db.get_action_item(iid) is None

    def test_dated_and_done_rows_are_unaffected_by_the_guard(self, tmp_path,
                                                             monkeypatch):
        """The guard is scoped to the UNDATED branch of the DELETE only."""
        monkeypatch.setenv('PRESERVE_UNREACHABLE_ACTIONS', '1')
        db = _db(tmp_path)
        uid = _user(db)
        old = (datetime.date.today() - datetime.timedelta(days=90)).isoformat()
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO action_items (item_id, user_id, task, deadline, "
                "item_type) VALUES ('past-dated', ?, ?, ?, 'action')",
                (uid, TASK, old))
            conn.execute(
                "INSERT INTO action_items (item_id, user_id, task, deadline, "
                "item_type, done, done_at) VALUES ('done-row', ?, ?, NULL, "
                "'action', 1, datetime('now', '-60 days'))", (uid, TASK))
            conn.commit()
        db.cleanup_old_records(days=30)
        assert db.get_action_item('past-dated') is None
        assert db.get_action_item('done-row') is None

    def test_the_guard_preserves_and_does_not_surface(self, tmp_path,
                                                      monkeypatch):
        """The property that makes this flag safe to flip alone: a preserved row
        is still unreachable, so no digest changes. Preservation buys time for
        the mint invariant, it is not a substitute for it."""
        monkeypatch.setenv('PRESERVE_UNREACHABLE_ACTIONS', '1')
        monkeypatch.delenv('UNDATED_ACTION_MINT_INVARIANT', raising=False)
        db = _db(tmp_path)
        uid = _user(db)
        iid = _seed_unreachable(db, uid)
        db.cleanup_old_records(days=30)
        row = dict(db.get_action_item(iid))
        assert row['parent_actionable'] is None
        assert on_your_list_member(row) is False

    def test_postgres_twin_carries_the_same_guard(self):
        """No local Postgres here, so the guarantee is asserted on the source —
        the two backends must not drift on an invariant whose failure mode is a
        silent, unrecoverable delete."""
        import inspect

        import database_pg
        src = inspect.getsource(
            database_pg.PostgresDatabase.cleanup_old_records)
        assert 'PRESERVE_UNREACHABLE_ACTIONS' in src
        assert src.count('{_undated_keep}') == 2, (
            'both the per-user and the global DELETE branch must carry it')


# =========================================================================== #
# 5 — OFF is byte-identical
# =========================================================================== #

class TestFlagsOffAreByteIdentical:
    def test_digest_html_is_unchanged_with_the_mint_flag_off(self, tmp_path,
                                                             monkeypatch):
        monkeypatch.delenv('TODO_SURFACE', raising=False)
        monkeypatch.delenv('TODO_LIST_ENABLED', raising=False)
        rows = [{'task': TASK, 'deadline': None, 'child': 'Family',
                 'source_email_id': 'e1'},
                {'task': JUNK, 'deadline': None, 'child': 'Family',
                 'parent_actionable': 0, 'source_email_id': 'e2'}]

        monkeypatch.delenv('UNDATED_ACTION_MINT_INVARIANT', raising=False)
        a = _sender(tmp_path)._generate_html_v2(
            _parsed([dict(r) for r in rows]), email_count=1)
        monkeypatch.setenv('UNDATED_ACTION_MINT_INVARIANT', '0')
        b = _sender(tmp_path)._generate_html_v2(
            _parsed([dict(r) for r in rows]), email_count=1)
        assert a == b

    def test_cleanup_sql_is_unchanged_with_the_preserve_flag_off(
            self, tmp_path, monkeypatch):
        """Both branches, both rows: OFF deletes exactly what it deletes today."""
        for value in (None, '0', 'garbage'):
            db = _db(tmp_path, f'off-{value}.db')
            uid = _user(db)
            if value is None:
                monkeypatch.delenv('PRESERVE_UNREACHABLE_ACTIONS',
                                   raising=False)
            else:
                monkeypatch.setenv('PRESERVE_UNREACHABLE_ACTIONS', value)
            a = _seed_unreachable(db, uid, item_id='global')
            b = _seed_unreachable(db, uid, item_id='peruser')
            db.cleanup_old_records(days=30, user_id=uid)
            db.cleanup_old_records(days=30)
            assert db.get_action_item(a) is None
            assert db.get_action_item(b) is None

    def test_a_dated_untagged_row_renders_the_same_either_way(self, tmp_path,
                                                              monkeypatch):
        """The flag must not touch the dated surface at all."""
        monkeypatch.delenv('TODO_SURFACE', raising=False)
        monkeypatch.delenv('TODO_LIST_ENABLED', raising=False)
        soon = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
        row = {'task': TASK, 'deadline': soon, 'child': 'Family',
               'source_email_id': 'e1'}
        # ONE sender for both renders: user ids are random per sender, and
        # the rendered row carries per-user SIGNED links (open-the-mail /
        # unhide), so two different senders differ in bytes for identity
        # reasons that have nothing to do with the flag under test.
        s = _sender(tmp_path)
        monkeypatch.delenv('UNDATED_ACTION_MINT_INVARIANT', raising=False)
        a = s._generate_html_v2(_parsed([dict(row)]), email_count=1)
        monkeypatch.setenv('UNDATED_ACTION_MINT_INVARIANT', '1')
        b = s._generate_html_v2(_parsed([dict(row)]), email_count=1)
        assert a == b
