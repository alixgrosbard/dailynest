"""The 2026-09-30 one-time store repair: exact-match only, no-op once done."""
import os
from tests.neutral_db import table_columns as neutral_table_columns
import tempfile

import date_proof
from database import Database


UID = 'u-repair-1'


def _db():
    tmp = tempfile.mkdtemp()
    return Database(db_path=os.path.join(tmp, 't.db'))


def _event_start(db, event_id):
    with db._connection() as conn:
        row = conn.execute(
            "SELECT start_time, hidden_at FROM pending_events WHERE event_id = ?",
            (event_id,)).fetchone()
    return row


def _deadline(db, item_id):
    with db._connection() as conn:
        return conn.execute(
            "SELECT deadline FROM action_items WHERE item_id = ?",
            (item_id,)).fetchone()[0]


REPAIRS = (
    (UID, 'event', 'Show', '2026-10-08', '14:00', '2026-10-09'),
    (UID, 'action', 'Fill the form', '2026-10-07', None, '2026-09-30'),
    (UID, 'event', 'Knights Day', '2026-10-03', None, 'hide'),
)


def test_moves_only_the_exact_wrong_rows_and_keeps_the_clock():
    db = _db()
    db.add_pending_event('e-2pm', 'Show', '2026-10-08 14:00', user_id=UID,
                         source_email_id='m1')
    # The store's own dedup would fold a same-title twin on insert, so the
    # real 7pm show is copied in directly.
    with db._connection() as conn:
        cols = neutral_table_columns(conn, "pending_events")
        sel = ', '.join("'e-7pm'" if c == 'event_id' else
                        "'2026-10-08 19:00'" if c == 'start_time' else c
                        for c in cols)
        conn.execute(f"INSERT INTO pending_events ({', '.join(cols)}) "
                     f"SELECT {sel} FROM pending_events WHERE event_id = 'e-2pm'")
        conn.commit()
    db.add_pending_event('e-knights', 'Knights Day', '2026-10-03', user_id=UID,
                         source_email_id='m3')
    db.add_action_item('a-form', 'Fill the form', UID, deadline='2026-10-07',
                       source_email_id='m4')
    db.add_action_item('a-other', 'Fill the form', 'someone-else',
                       deadline='2026-10-07', source_email_id='m5')

    assert date_proof.run_store_repairs(db, REPAIRS) == 3

    assert _event_start(db, 'e-2pm')[0].startswith('2026-10-09')
    assert _event_start(db, 'e-2pm')[0][11:16] == '14:00'
    # The 7pm show shares the title and the day; it must not move.
    assert _event_start(db, 'e-7pm')[0].startswith('2026-10-08')
    assert _event_start(db, 'e-knights')[1] is not None
    assert _deadline(db, 'a-form') == '2026-09-30'
    # Another family's row with the same words is never touched.
    assert _deadline(db, 'a-other') == '2026-10-07'

    # Second boot: nothing left that still holds the wrong value.
    assert date_proof.run_store_repairs(db, REPAIRS) == 0


def test_wrong_copy_is_hidden_when_the_right_date_is_already_stored():
    db = _db()
    db.add_pending_event('e-right', 'Show', '2026-10-09 14:00', user_id=UID,
                         source_email_id='m1')
    with db._connection() as conn:
        cols = neutral_table_columns(conn, "pending_events")
        sel = ', '.join("'e-wrong'" if c == 'event_id' else
                        "'2026-10-08 14:00'" if c == 'start_time' else c
                        for c in cols)
        conn.execute(f"INSERT INTO pending_events ({', '.join(cols)}) "
                     f"SELECT {sel} FROM pending_events WHERE event_id = 'e-right'")
        conn.commit()

    class Twin:
        """The live store refuses the move with its dedup index."""
        def __init__(self, inner):
            self._inner = inner
        def __getattr__(self, name):
            return getattr(self._inner, name)
        def update_item_attribution_and_date(self, *a, **k):
            raise RuntimeError(
                "UNIQUE constraint failed: index 'idx_pending_events_dedup'")

    assert date_proof.run_store_repairs(Twin(db), REPAIRS[:1]) == 1
    assert _event_start(db, 'e-wrong')[1] is not None
    assert _event_start(db, 'e-right')[1] is None


def test_a_pattern_title_matches_other_wordings_of_the_same_row():
    db = _db()
    db.add_action_item('a-cw', "Email Dave's Cast of Characters re: Color War",
                       UID, deadline='2026-11-21', source_email_id='m9')
    # Copied in directly: the store's own fuzzy dedup would fold it on insert.
    with db._connection() as conn:
        cols = neutral_table_columns(conn, "action_items")
        sel = ', '.join("'a-keep'" if c == 'item_id' else
                        "'Color War T-shirt'" if c == 'task' else c
                        for c in cols)
        conn.execute(f"INSERT INTO action_items ({', '.join(cols)}) "
                     f"SELECT {sel} FROM action_items WHERE item_id = 'a-cw'")
        conn.commit()
    repairs = ((UID, 'action', '%Cast of Characters%Color War%',
                '2026-11-21', None, '2026-09-30'),)
    assert date_proof.run_store_repairs(db, repairs) == 1
    assert _deadline(db, 'a-cw') == '2026-09-30'
    assert _deadline(db, 'a-keep') == '2026-11-21'


def test_a_broken_store_never_stops_boot():
    class Broken:
        def _connection(self):
            raise RuntimeError('disk gone')
    assert date_proof.run_store_repairs(Broken(), REPAIRS) == 0


def test_an_event_pattern_moves_only_rows_on_the_wrong_day():
    db = _db()
    db.add_pending_event('e-ski', '3yr full-day ski lesson', '2026-10-02',
                         user_id=UID, source_email_id='m1')
    db.add_pending_event('e-ski-feb', '3yr full-day ski lesson', '2027-02-06',
                         user_id=UID, source_email_id='m2')
    repairs = ((UID, 'event', '%full%day%ski%', '2026-10-02', None,
                '2027-01-17'),)
    assert date_proof.run_store_repairs(db, repairs) == 1
    assert _event_start(db, 'e-ski')[0].startswith('2027-01-17')
    assert _event_start(db, 'e-ski-feb')[0].startswith('2027-02-06')
    assert date_proof.run_store_repairs(db, repairs) == 0


def test_nora_south_high_meeting_repair_is_scoped_and_idempotent():
    db = _db()
    uid = '0a0a0d9f-eb52-4d07-8243-924023d47126'
    title = 'South High School: School Pathway Community Meeting'
    repair = tuple(r for r in date_proof.REPAIRS_2026_09_30
                   if r[0] == uid and r[2] == title)
    assert repair == ((uid, 'event', title, '2026-09-30', None,
                       '2026-10-06'),)
    db.add_pending_event('nora-meeting', title, '2026-09-30 18:00',
                         user_id=uid, source_email_id='source-message')
    db.add_pending_event('other-family', title, '2026-09-30 18:00',
                         user_id='another-family', source_email_id='other-message')

    assert date_proof.run_store_repairs(db, repair) == 1
    assert _event_start(db, 'nora-meeting')[0] == '2026-10-06 18:00'
    assert _event_start(db, 'other-family')[0] == '2026-09-30 18:00'
    assert date_proof.run_store_repairs(db, repair) == 0
