"""The repair may hide, fold and unlabel. It may never delete, never
leave zero copies of a real item, and never guess a different kid."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import letter_repair  # noqa: E402

A = '11111111-1111-1111-1111-111111111111'
B = '22222222-2222-2222-2222-222222222222'


def _dup(keep_id=A, fold_id=B, kind='action'):
    return {
        'check': 'duplicate_rows', 'severity': 'fail', 'detail': 'x',
        'keep': {'kind': kind, 'id': keep_id, 'title': 'the good copy'},
        'fold': {'kind': kind, 'id': fold_id, 'title': 'the twin'},
    }


class FakeDB:
    def __init__(self, refuse=False):
        self.hidden = []
        self.updated = []
        self.refuse = refuse

    def mark_event_hidden(self, uid, iid, reason):
        if self.refuse:
            return False
        self.hidden.append(('event', uid, iid, reason))
        return True

    def mark_action_hidden(self, uid, iid, reason):
        if self.refuse:
            return False
        self.hidden.append(('action', uid, iid, reason))
        return True

    # _blank_kid reaches for a connection; stub the shape it needs.
    def _connection(self):
        db = self

        class Cur:
            rowcount = 1

            def execute(self, sql, params):
                db.updated.append((sql, params))

        class Conn:
            def cursor(self):
                return Cur()

            def commit(self):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        return Conn()


# --- the flag -----------------------------------------------------------

def test_flag_defaults_off(monkeypatch):
    monkeypatch.delenv('LETTER_REPAIR_ENABLED', raising=False)
    assert letter_repair.letter_repair_enabled() is False


def test_dry_run_by_default_changes_nothing(monkeypatch):
    monkeypatch.delenv('LETTER_REPAIR_ENABLED', raising=False)
    db = FakeDB()
    out = letter_repair.repair_letter(db, 'u1', [_dup()])
    assert out['executed'] is False
    assert db.hidden == [] and db.updated == []
    assert out['results'][0]['note'] == 'dry run'


# --- rule 2: a survivor always remains ---------------------------------

def test_fold_hides_exactly_one_copy():
    db = FakeDB()
    out = letter_repair.repair_letter(db, 'u1', [_dup()], execute=True)
    assert len(db.hidden) == 1
    assert db.hidden[0][2] == B, 'the twin folds, the good copy stays'


def test_fold_refused_when_the_survivor_has_no_id():
    f = _dup()
    f['keep'] = {'kind': 'action', 'id': '', 'title': 'unknown'}
    db = FakeDB()
    out = letter_repair.repair_letter(db, 'u1', [f], execute=True)
    assert out['plan'] == [] and db.hidden == []


def test_a_row_kept_as_a_survivor_is_never_folded_elsewhere():
    # A appears as the survivor of one pair and the twin of another. It
    # must not be hidden, or a real item loses its last copy.
    findings = [_dup(keep_id=A, fold_id=B),
                _dup(keep_id='33333333-3333-3333-3333-333333333333',
                     fold_id=A)]
    db = FakeDB()
    out = letter_repair.repair_letter(db, 'u1', findings, execute=True)
    folded = {step['id'] for step in out['plan']}
    assert A not in folded
    assert B in folded


def test_the_same_row_is_only_folded_once():
    findings = [_dup(), _dup()]
    out = letter_repair.repair_letter(FakeDB(), 'u1', findings,
                                      execute=True)
    assert len(out['plan']) == 1


# --- nothing is ever deleted -------------------------------------------

def test_repair_only_ever_hides_recoverably():
    db = FakeDB()
    findings = [
        _dup(),
        {'check': 'adult_content', 'severity': 'fail', 'detail': 'x',
         'fold': {'kind': 'event', 'id': A, 'title': 'United flights'}},
    ]
    letter_repair.repair_letter(db, 'u1', findings, execute=True)
    # Every write went through the recoverable-hide helpers.
    assert len(db.hidden) == 2
    assert all(r in (letter_repair.REASON_DUPLICATE,
                     letter_repair.REASON_ADULT)
               for *_rest, r in db.hidden)


def test_a_store_refusal_is_reported_not_forced():
    db = FakeDB(refuse=True)
    out = letter_repair.repair_letter(db, 'u1', [_dup()], execute=True)
    r = out['results'][0]
    assert r['done'] is False
    assert 'kept or dismissed' in r['note']


# --- never guess a kid -------------------------------------------------

def test_wrong_kid_blanks_the_label_and_names_no_one():
    db = FakeDB()
    findings = [{
        'check': 'wrong_kid_pill', 'severity': 'fail', 'detail': 'x',
        'relabel': {'kind': 'action', 'id': A, 'title': 'Register Charlie'},
    }]
    out = letter_repair.repair_letter(db, 'u1', findings, execute=True)
    assert out['results'][0]['done'] is True
    sql, params = db.updated[0]
    assert 'child_name = NULL' in sql
    assert 'item_id' in sql and 'WHERE id =' not in sql
    assert params == (A, 'u1')
    assert db.hidden == [], 'a wrong label is not a reason to hide a row'


def test_wrong_kid_blank_hits_the_real_primary_key(temp_db):
    """pending_events / action_items have no `id` column. A WHERE id =
    clause raises, the rehearsal reports 'failed', and the wrong pill
    stays on tomorrow's letter. Use the real primary keys."""
    uid = 'user-repair-blank'
    action_id = A
    event_id = B
    temp_db.add_action_item(
        item_id=action_id, task='Register Charlie for the clinic',
        user_id=uid, child_name='Millie')
    temp_db.add_pending_event(
        event_id=event_id, title='Register Charlie for the clinic',
        start_time='2026-09-08', user_id=uid, child_name='Millie')

    out = letter_repair.repair_letter(temp_db, uid, [
        {'check': 'wrong_kid_pill', 'severity': 'fail', 'detail': 'x',
         'relabel': {'kind': 'action', 'id': action_id,
                     'title': 'Register Charlie'}},
        {'check': 'wrong_kid_pill', 'severity': 'fail', 'detail': 'x',
         'relabel': {'kind': 'event', 'id': event_id,
                     'title': 'Register Charlie'}},
    ], execute=True)
    assert all(r['done'] for r in out['results'])

    with temp_db._connection() as conn:
        action = conn.execute(
            'SELECT child_name FROM action_items WHERE item_id = ?',
            (action_id,)).fetchone()
        event = conn.execute(
            'SELECT child_name FROM pending_events WHERE event_id = ?',
            (event_id,)).fetchone()
    assert action[0] is None
    assert event[0] is None


def test_date_contradiction_without_row_ids_is_not_repaired():
    """The grader can spot a dated row also sitting in Date to confirm,
    but that finding currently carries no store id. Pretending to fix it
    would hide a real item."""
    findings = [{'check': 'date_contradiction', 'severity': 'fail',
                 'detail': "Spirit Night is dated and undated"}]
    db = FakeDB()
    out = letter_repair.repair_letter(db, 'u1', findings, execute=True)
    assert out['plan'] == [] and db.hidden == []


# --- render-time bugs are reported, never "repaired" -------------------

def test_a_lying_subject_is_not_fixed_by_hiding_a_row():
    findings = [{'check': 'subject_matches_body', 'severity': 'fail',
                 'detail': 'subject names a ghost'},
                {'check': 'truncated_titles', 'severity': 'warn',
                 'detail': 'cut off'}]
    db = FakeDB()
    out = letter_repair.repair_letter(db, 'u1', findings, execute=True)
    assert out['plan'] == [] and db.hidden == [] and db.updated == []
    assert [f['check'] for f in out['not_fixable_here']] == [
        'subject_matches_body']


def test_a_sales_ask_is_reported_not_hidden():
    # A school fundraiser is real school mail a parent may want.
    findings = [{'check': 'sales_ask', 'severity': 'warn',
                 'detail': 'join to support'}]
    out = letter_repair.repair_letter(FakeDB(), 'u1', findings,
                                      execute=True)
    assert out['plan'] == []
