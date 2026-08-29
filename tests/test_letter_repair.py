"""The repair may hide, fold and unlabel. It may never delete, never
leave zero copies of a real item, and never guess a different kid."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import letter_repair  # noqa: E402

A = '11111111-1111-1111-1111-111111111111'
B = '22222222-2222-2222-2222-222222222222'


def _dup(keep_id=A, fold_id=B, kind='action', confident=True):
    return {
        'check': 'duplicate_rows', 'severity': 'fail', 'detail': 'x',
        'keep': {'kind': kind, 'id': keep_id, 'title': 'the good copy'},
        'fold': {'kind': kind, 'id': fold_id, 'title': 'the twin'},
        'confident': confident,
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
    assert params == (A, 'u1')
    assert db.hidden == [], 'a wrong label is not a reason to hide a row'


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


# --- rule 4: only a certain twin folds itself --------------------------

def test_a_loose_duplicate_is_reported_but_never_folded():
    """2026-08-26: the first report card matched 'Endless Summer Camp:
    last day' with 'Central Synagogue Summer Camp Session 13: last day'.
    A wrong fold hides a real event; a missed one leaves a duplicate. So
    anything short of certain is reported and left alone."""
    f = _dup()
    f['confident'] = False
    db = FakeDB()
    out = letter_repair.repair_letter(db, 'u1', [f], execute=True)
    assert out['plan'] == [] and db.hidden == []


def test_a_certain_twin_still_folds():
    f = _dup()
    f['confident'] = True
    db = FakeDB()
    out = letter_repair.repair_letter(db, 'u1', [f], execute=True)
    assert len(db.hidden) == 1


# --- a refusal is a sentence, never silence ----------------------------
#
# Every report line is driven off the plan, so an empty plan printed
# nothing — which reads exactly like a letter with nothing wrong. That
# is how the fixer stayed quiet from the day it shipped.

def test_a_finding_with_no_saved_row_is_refused_out_loud():
    f = _dup(keep_id='', fold_id='')
    plan, skipped = letter_repair.plan_with_reasons([f])
    assert plan == []
    assert len(skipped) == 1
    assert 'which saved row' in skipped[0]['why']


def test_a_loose_twin_says_why_it_was_left_alone():
    f = _dup(confident=False)
    plan, skipped = letter_repair.plan_with_reasons([f])
    assert plan == [] and 'not certain enough' in skipped[0]['why']


def test_both_copies_being_one_saved_row_is_refused():
    """Two rendered rows can share one stored id. Hiding it does not
    leave a survivor, it deletes the event."""
    f = _dup(keep_id=A, fold_id=A)
    db = FakeDB()
    out = letter_repair.repair_letter(db, 'u1', [f], execute=True,
                                      resolve=False)
    assert out['plan'] == [] and db.hidden == []
    assert 'one saved row' in out['skipped'][0]['why']


def test_a_survivor_of_another_pair_says_why_it_stayed():
    findings = [_dup(keep_id=A, fold_id=B),
                _dup(keep_id='33333333-3333-3333-3333-333333333333',
                     fold_id=A)]
    plan, skipped = letter_repair.plan_with_reasons(findings)
    assert [s['why'] for s in skipped] == [
        'the copy it would move is the one we are keeping for another pair']


# --- finding the saved row when the letter has no ids ------------------

class Store:
    def __init__(self, events=(), actions=()):
        self._e = list(events)
        self._a = list(actions)

    def get_week_ahead_events(self, user_id):
        return self._e

    def get_open_action_items(self, user_id):
        return self._a


def test_a_row_is_found_by_its_own_words():
    """A rehearsal letter carries no ids, so the only handle on a row is
    what it says."""
    f = _dup(keep_id='', fold_id='')
    f['keep']['title'] = 'Submit the skating form for Keza'
    f['fold']['title'] = 'Skating form for Keza'
    store = Store(actions=[{'id': A, 'task': 'Submit the skating form '
                                             'for Keza'}],
                  events=[{'id': B, 'title': 'Skating form for Keza'}])
    assert letter_repair.resolve_refs(store, 'u1', [f]) == 2
    assert f['keep']['id'] == A and f['keep']['kind'] == 'action'
    assert f['fold']['id'] == B and f['fold']['kind'] == 'event'


def test_punctuation_and_case_do_not_stop_a_match():
    f = _dup(keep_id=A, fold_id='')
    f['fold']['title'] = 'EES PE Skating Permission Form, Keza'
    store = Store(events=[{'id': B, 'title': 'ees pe skating permission '
                                             'form -- keza'}])
    assert letter_repair.resolve_refs(store, 'u1', [f]) == 1
    assert f['fold']['id'] == B


def test_two_saved_rows_with_the_same_words_resolve_to_nothing():
    """Hiding the wrong one hides a real event, so an ambiguous title
    resolves to nothing at all."""
    f = _dup(keep_id=A, fold_id='')
    f['fold']['title'] = 'Picture day dress attire'
    store = Store(events=[{'id': B, 'title': 'Picture day dress attire'},
                          {'id': '99999999-9999-9999-9999-999999999999',
                           'title': 'picture day, dress attire'}])
    assert letter_repair.resolve_refs(store, 'u1', [f]) == 0
    assert f['fold']['id'] == ''


def test_a_broken_store_is_not_a_crash():
    class Broken:
        def get_week_ahead_events(self, user_id):
            raise RuntimeError('db gone')

        def get_open_action_items(self, user_id):
            raise RuntimeError('db gone')

    f = _dup(keep_id=A, fold_id='')
    assert letter_repair.resolve_refs(Broken(), 'u1', [f]) == 0


# --- against a REAL database, because a mock cannot catch a bad column ---

def test_wrong_kid_relabel_actually_clears_the_name_in_the_db(tmp_path):
    """Regression, 2026-08-26. The first cut of `_blank_kid` said
    `WHERE id = ?`, but `pending_events` keys on `event_id` and
    `action_items` on `item_id`. Every call raised `no such column: id`,
    `apply_repairs` swallowed it into a note, and the wrong kid's name
    stayed on the row for a full day of live letters.

    The original tests could not catch it: they used a fake db whose
    cursor accepted any SQL. This one drives a real SQLite database, so
    the column names have to be true.
    """
    from database import Database

    db = Database(db_path=str(tmp_path / 'dn.db'))
    db.create_user('u-real@example.com', 'Real')
    user = db.get_user_by_email('u-real@example.com')
    uid = user['id']

    ev = 'ev-1111'
    ac = 'ac-2222'
    db.add_pending_event(event_id=ev, title='Register Charlie for clinic',
                         start_time='2026-09-10', child_name='Millie',
                         user_id=uid)
    db.add_action_item(item_id=ac, task='Submit Charlie form',
                       child_name='Millie', user_id=uid)

    findings = [
        {'check': 'wrong_kid_pill', 'severity': 'fail', 'detail': 'x',
         'relabel': {'kind': 'event', 'id': ev, 'title': 'Register'}},
        {'check': 'wrong_kid_pill', 'severity': 'fail', 'detail': 'x',
         'relabel': {'kind': 'action', 'id': ac, 'title': 'Submit'}},
    ]
    out = letter_repair.repair_letter(db, uid, findings, execute=True)

    assert [r['done'] for r in out['results']] == [True, True], (
        f"the relabel did not run: {[r.get('note') for r in out['results']]}")

    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute('SELECT child_name FROM pending_events WHERE event_id = ?',
                    (ev,))
        assert cur.fetchone()[0] is None, 'the event kept the wrong name'
        cur.execute('SELECT child_name FROM action_items WHERE item_id = ?',
                    (ac,))
        assert cur.fetchone()[0] is None, 'the to-do kept the wrong name'
