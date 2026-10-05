"""A date the check erases must come back as "date to confirm", never vanish.

2026-09-30 to 10-04, with the date check acting, about 70 real dates were
erased. The row showed once under "Date to confirm" and was then gone: the
one-brain persist stored it as a row that never had a date, the week-ahead
read only brings back rows stored as ERASED, and nothing ranked an erased
to-do by the day it used to be due.
"""
import uuid
from datetime import date, datetime

import pytest

import date_proof
import oneshot_digest
import todo_cap
from database import Database
from digest_sender import DigestSender


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv('UNDATED_EVENT_PERSIST', raising=False)
    monkeypatch.setenv('LETTER_DATE_PROOF', '1')
    monkeypatch.setattr(date_proof, '_today', lambda: date(2026, 9, 28))


def _em(gid, body, sent='Fri, 25 Sep 2026 15:00:00 -0400'):
    return {'gmail_id': gid, 'date': sent, 'subject': 'Update', 'body': body}


def _erased_event_letter():
    """A letter whose one event the check erased (date written nowhere)."""
    parsed = {'events': [{'title': 'Picture Day', 'date': '2026-10-09',
                          'gmail_id': 'g-pic', 'child': 'Mara'}],
              'action_items': []}
    date_proof.prove_letter_dates(
        parsed, [_em('g-pic', 'Picture day is coming. Order forms went home.')],
        act=True)
    return parsed


def test_erasing_marks_the_row_date_stripped():
    row = _erased_event_letter()['events'][0]
    assert row['date'] is None
    assert row['_date_stripped'] is True
    assert row['_date_stripped_by'] == 'date_check'
    assert row['_date_proof_was'] == '2026-10-09'


def test_shadow_mode_leaves_no_trace():
    parsed = {'events': [{'title': 'Picture Day', 'date': '2026-10-09',
                          'gmail_id': 'g-pic'}], 'action_items': []}
    date_proof.prove_letter_dates(
        parsed, [_em('g-pic', 'Picture day is coming.')], act=False)
    row = parsed['events'][0]
    assert row['date'] == '2026-10-09'
    assert '_date_stripped' not in row


# ----------------------------------------------------------------- ranking

def _todo(task, deadline, **extra):
    return ('action', dict({'task': task, 'deadline': deadline}, **extra))


def test_erased_todo_due_tomorrow_is_never_cut():
    today = date(2026, 9, 28)
    rows = [_todo(f'Sign form {n}', f'2026-10-0{n}') for n in range(1, 7)]
    erased = _todo('Return the field trip slip', None,
                   _date_proof_was='2026-09-29', _date_proof='undate')
    kept = todo_cap.most_urgent_v2(rows + [erased], today, count=5)
    assert erased in kept
    # ...and it ranks first, by the date it had, not last as "undated".
    assert kept[0] is erased


def test_an_undated_todo_the_check_never_touched_still_ranks_as_undated():
    today = date(2026, 9, 28)
    rows = [_todo(f'Sign form {n}', f'2026-10-0{n}') for n in range(1, 7)]
    plain = _todo('Return the slip', None)
    kept = todo_cap.most_urgent_v2(rows + [plain], today, count=5)
    assert plain not in kept


def test_a_moved_deadline_is_ranked_by_its_new_day_not_its_old_one():
    item = {'task': 'Fill the form', 'deadline': '2026-10-20',
            '_date_proof_was': '2026-09-29'}
    assert todo_cap._due_for_ranking(item) == date(2026, 10, 20)


# ------------------------------------------------------- store and next day

def _db(tmp_path):
    db = Database(db_path=str(tmp_path / 'erase.db'))
    uid = db.create_user('parent@example.com', str(uuid.uuid4()))
    return db, uid


@pytest.mark.parametrize('controls', ['1', '0'])
def test_erased_event_is_stored_as_erased_and_comes_back_next_day(
        tmp_path, monkeypatch, controls):
    # Both persist paths: the durable-controls insert (the default) and the
    # plain add_pending_event one.
    monkeypatch.setenv('DIGEST_CONTROLS_V2', controls)
    db, uid = _db(tmp_path)
    parsed = oneshot_digest.persist_one_brain_letter(
        db, uid, _erased_event_letter(), 'https://dailynest.io')
    event_id = parsed['events'][0]['event_id']
    with db._connection() as conn:
        stripped, start = conn.execute(
            'SELECT date_stripped, start_time FROM pending_events '
            'WHERE event_id = ?', (event_id,)).fetchone()
    assert stripped == 1
    assert not start
    # Tomorrow's read: the acting date check is what lets the arm run.
    back = db.get_week_ahead_events(uid, as_of='2026-09-29')
    assert [e['title'] for e in back] == ['Picture Day']


def test_without_an_acting_check_or_the_flag_the_read_is_unchanged(
        tmp_path, monkeypatch):
    db, uid = _db(tmp_path)
    parsed = oneshot_digest.persist_one_brain_letter(
        db, uid, _erased_event_letter(), 'https://dailynest.io')
    assert parsed['events'][0].get('event_id')
    monkeypatch.delenv('LETTER_DATE_PROOF')
    # Shadow default and UNDATED_EVENT_PERSIST unset: the arm stays off,
    # exactly as before this change.
    assert db.get_week_ahead_events(uid, as_of='2026-09-29') == []
    # The old flag on its own still turns the same arm on.
    monkeypatch.setenv('UNDATED_EVENT_PERSIST', '1')
    assert len(db.get_week_ahead_events(uid, as_of='2026-09-29')) == 1


def test_a_row_that_never_had_a_date_is_not_stamped_as_erased(tmp_path):
    db, uid = _db(tmp_path)
    parsed = oneshot_digest.persist_one_brain_letter(
        db, uid, {'events': [{'title': 'Bake sale', 'date': None,
                              'gmail_id': 'g-b'}], 'action_items': []},
        'https://dailynest.io')
    event_id = parsed['events'][0]['event_id']
    with db._connection() as conn:
        stripped = conn.execute(
            'SELECT date_stripped FROM pending_events WHERE event_id = ?',
            (event_id,)).fetchone()[0]
    assert not stripped
    assert db.get_week_ahead_events(uid, as_of='2026-09-29') == []


# ----------------------------------------------------------------- render

def test_an_erased_event_renders_under_date_to_confirm():
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 9, 28, 7, 0)
    sections = sender._one_brain_chronological_sections(_erased_event_letter())
    by_heading = {name: rows for name, rows in sections}
    assert [item['title'] for _, item in by_heading['Date to confirm']] == \
        ['Picture Day']
