"""The 2026-10-05 restore of dates the acting check erased: only undated,
open rows of the named family, one row per fact, no-op once done."""
import os
import tempfile

import date_proof
from database import Database


UID = 'u-restore-1'


def _db():
    tmp = tempfile.mkdtemp()
    return Database(db_path=os.path.join(tmp, 't.db'))


def _event(db, event_id):
    with db._connection() as conn:
        return conn.execute(
            "SELECT start_time FROM pending_events WHERE event_id = ?",
            (event_id,)).fetchone()[0]


def _deadline(db, item_id):
    with db._connection() as conn:
        return conn.execute(
            "SELECT deadline FROM action_items WHERE item_id = ?",
            (item_id,)).fetchone()[0]


RESTORES = (
    (UID, 'event', ('2nd Grade Field Trip',), '2026-10-29'),
    (UID, 'action', ("Pay Carter's tuition", "Pay Carter's FBCWP tuition"),
     '2026-10-12'),
)


def test_restores_an_undated_row_and_is_a_no_op_after():
    db = _db()
    db.add_pending_event('e-trip', '2nd Grade Field Trip', '', user_id=UID,
                         source_email_id='m1')
    db.add_action_item('a-pay', "Pay Carter's FBCWP tuition", UID,
                       deadline='', source_email_id='m2')
    assert date_proof.run_erased_date_restores(db, RESTORES) == 2
    assert _event(db, 'e-trip') == '2026-10-29'
    assert _deadline(db, 'a-pay') == '2026-10-12'
    # Second boot: nothing undated is left, and the dated row is not moved.
    assert date_proof.run_erased_date_restores(db, RESTORES) == 0
    assert _event(db, 'e-trip') == '2026-10-29'


def test_a_dated_row_is_never_touched():
    db = _db()
    db.add_pending_event('e-trip', '2nd Grade Field Trip', '2026-10-30',
                         user_id=UID, source_email_id='m1')
    assert date_proof.run_erased_date_restores(db, RESTORES[:1]) == 0
    assert _event(db, 'e-trip') == '2026-10-30'


def test_dismissed_hidden_and_done_rows_stay_as_they_are():
    db = _db()
    db.add_pending_event('e-trip', '2nd Grade Field Trip', '', user_id=UID,
                         source_email_id='m1')
    db.add_action_item('a-pay', "Pay Carter's tuition", UID, deadline='',
                       source_email_id='m2')
    with db._connection() as conn:
        conn.execute("UPDATE pending_events SET dismissed_at = '2026-10-04' "
                     "WHERE event_id = 'e-trip'")
        conn.execute("UPDATE action_items SET done = 1 WHERE item_id = 'a-pay'")
        conn.commit()
    assert date_proof.run_erased_date_restores(db, RESTORES) == 0
    assert not _event(db, 'e-trip')
    assert not _deadline(db, 'a-pay')

    db2 = _db()
    db2.add_pending_event('e-trip', '2nd Grade Field Trip', '', user_id=UID,
                          source_email_id='m1')
    db2.mark_event_hidden(UID, 'e-trip', 'parent_life')
    assert date_proof.run_erased_date_restores(db2, RESTORES[:1]) == 0
    assert not _event(db2, 'e-trip')


def test_another_family_and_other_words_are_never_touched():
    db = _db()
    db.add_pending_event('e-other', '2nd Grade Field Trip', '',
                         user_id='someone-else', source_email_id='m1')
    db.add_pending_event('e-near', '2nd Grade Field Trip (bus)', '',
                         user_id=UID, source_email_id='m2')
    assert date_proof.run_erased_date_restores(db, RESTORES[:1]) == 0
    assert not _event(db, 'e-other')
    assert not _event(db, 'e-near')


def test_skips_when_the_right_date_is_already_stored():
    db = _db()
    db.add_pending_event('e-dated', '2nd Grade Field Trip', '2026-10-29',
                         user_id=UID, source_email_id='m1')
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO pending_events (event_id, user_id, title, start_time,"
            " source_email_id) VALUES ('e-undated', ?, '2nd Grade Field Trip',"
            " '', 'm2')", (UID,))
        conn.commit()
    assert date_proof.run_erased_date_restores(db, RESTORES[:1]) == 0
    assert not _event(db, 'e-undated')



def test_a_parents_dismiss_is_never_undone():
    # The dated twin was dismissed: its undated copy must not be dated.
    db = _db()
    db.add_pending_event('e-dated', '2nd Grade Field Trip',
                         '2026-10-29T09:00', user_id=UID, source_email_id='m1')
    assert db.dismiss_event(UID, 'e-dated')
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO pending_events (event_id, user_id, title, start_time,"
            " source_email_id) VALUES ('e-undated', ?, '2nd grade field trip',"
            " '', 'm2')", (UID,))
        conn.commit()
    assert date_proof.run_erased_date_restores(db, RESTORES[:1]) == 0
    assert not _event(db, 'e-undated')


def test_dismissing_a_restored_row_does_not_date_another_copy():
    db = _db()
    db.add_action_item('a-1', "Pay Carter's tuition", UID, deadline='',
                       source_email_id='m1')
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO action_items (item_id, user_id, task, deadline,"
            " source_email_id, created_at) VALUES ('a-2', ?,"
            " \"Pay Carter's FBCWP tuition\", '', 'm2', '2099-01-01')", (UID,))
        conn.commit()
    assert date_proof.run_erased_date_restores(db, RESTORES[1:]) == 1
    assert db.dismiss_action_item(UID, 'a-2')
    # Next boot: the other undated wording stays undated.
    assert date_proof.run_erased_date_restores(db, RESTORES[1:]) == 0
    assert not _deadline(db, 'a-1')

def test_only_one_row_per_fact_gets_the_date():
    db = _db()
    db.add_action_item('a-1', "Pay Carter's tuition", UID, deadline='',
                       source_email_id='m1')
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO action_items (item_id, user_id, task, deadline,"
            " source_email_id, created_at) VALUES ('a-2', ?,"
            " \"Pay Carter's FBCWP tuition\", '', 'm2', '2099-01-01')", (UID,))
        conn.commit()
    assert date_proof.run_erased_date_restores(db, RESTORES[1:]) == 1
    # The newest wording wins; the older copy stays undated.
    assert _deadline(db, 'a-2') == '2026-10-12'
    assert not _deadline(db, 'a-1')
    assert date_proof.run_erased_date_restores(db, RESTORES[1:]) == 0


def test_a_broken_store_never_stops_boot():
    class Broken:
        def _connection(self):
            raise RuntimeError('disk gone')
    assert date_proof.run_erased_date_restores(Broken(), RESTORES) == 0


def test_every_shipped_entry_is_well_formed_and_not_in_the_past():
    seen = set()
    for uid, kind, titles, right in date_proof.RESTORES_2026_10_05:
        assert kind in ('event', 'action')
        assert titles and all(isinstance(t, str) and t for t in titles)
        assert right >= '2026-10-05'
        key = (uid, kind, titles)
        assert key not in seen
        seen.add(key)
