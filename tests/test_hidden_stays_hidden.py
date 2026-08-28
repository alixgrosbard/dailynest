"""A hide in the letter must hide that same saved row.

Meg's Nordy Club came back after a marketing hide because persist minted
a new id (or skipped the saved one) and tomorrow's conserve pasted the
still-open original. Footer Add still un-marks it.
"""
import os
import sys
import tempfile
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import oneshot_digest


@pytest.fixture
def db(monkeypatch):
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    monkeypatch.setenv('DATABASE_PATH', path)
    from database import Database
    database = Database(path)
    uid = 'uid-hide-store'
    with database._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, timezone) VALUES (?,?,?,?)",
            (uid, 'parent@x.com', 'g', 'America/New_York'))
        conn.commit()
    database.add_child(uid, 'Meg')
    yield database, uid
    try:
        os.unlink(path)
    except OSError:
        pass


def _open_nordy(database, uid, item_id=None, task=None):
    item_id = item_id or str(uuid.uuid4())
    task = task or 'RSVP to Nordy Club night'
    database.add_action_item(
        item_id=item_id,
        task=task,
        user_id=uid,
        deadline='2026-09-05',
        urgency='medium',
        child_name='Meg',
        source_email_id='msg-nordy',
        source_subject='Nordy Club',
        item_type='action',
    )
    return item_id, task


def test_conserve_stamps_store_id():
    item_id = 'act-conserved-1'
    parsed = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=[{
            'item_id': item_id,
            'task': 'RSVP to Nordy Club night',
            'deadline': '2026-09-05',
            'child_name': 'Meg',
        }],
        open_events=[],
        as_of='2026-08-27',
        children=[{'name': 'Meg'}],
    )
    copied = [a for a in parsed['action_items'] if a.get('_conserved')]
    assert len(copied) == 1
    assert copied[0]['_store_id'] == item_id
    assert copied[0]['_store_title'] == 'RSVP to Nordy Club night'


def test_seed_stamps_store_id():
    event_id = 'evt-picnic-1'
    parsed = oneshot_digest.seed_coming_up_from_store(
        {'events': [], 'coming_up': [], 'action_items': []},
        open_events=[{
            'event_id': event_id,
            'title': 'Welcome Picnic',
            'start_time': '2026-09-10',
            'child_name': 'Meg',
        }],
        children=[{'name': 'Meg'}],
        as_of='2026-08-27',
    )
    seeded = parsed['coming_up']
    assert len(seeded) == 1
    assert seeded[0]['_from_store'] is True
    assert seeded[0]['_store_id'] == event_id


def test_attach_source_stamps_store_id_even_when_gmail_already_set():
    parsed = {
        'events': [],
        'action_items': [{
            'task': 'RSVP to Nordy Club night',
            'deadline': '2026-09-05',
            'gmail_id': 'msg-from-inbox',
            'source_subject': 'Nordy Club',
        }],
        'coming_up': [],
    }
    out = oneshot_digest.attach_source_from_store(
        parsed,
        open_events=[],
        open_actions=[{
            'item_id': 'act-store-9',
            'task': 'RSVP to Nordy Club night',
            'deadline': '2026-09-05',
            'source_email_id': 'msg-older',
            'source_subject': 'Nordy Club',
        }],
    )
    assert out['action_items'][0]['_store_id'] == 'act-store-9'
    assert out['action_items'][0]['gmail_id'] == 'msg-from-inbox'


def test_row_hidden_honors_check_stamp_on_store_floor():
    row = {
        'task': 'RSVP to Nordy Club night',
        'deadline': '2026-09-05',
        '_conserved': True,
        '_check_hidden': 'marketing',
        '_store_id': 'act-1',
    }
    assert oneshot_digest._row_is_hidden(row, 'action', []) is True


def test_title_flag_still_cannot_hide_conserved_homework():
    row = {
        'task': 'RSVP to Nordy Club night',
        'deadline': '2026-09-05',
        '_conserved': True,
        '_store_id': 'act-1',
    }
    flags = [{'action': 'hide', 'title': 'RSVP to Nordy Club night',
              'kind': 'action'}]
    assert oneshot_digest._row_is_hidden(row, 'action', flags) is False


def test_persist_hides_stamped_store_id_and_skips_twin(db):
    database, uid = db
    item_id, task = _open_nordy(database, uid)
    parsed = {
        'events': [],
        'action_items': [{
            'task': 'RSVP to Nordy Club',
            'deadline': '2026-09-05',
            'child': 'Meg',
            '_conserved': True,
            '_store_title': task,
            '_store_id': item_id,
            '_check_hidden': 'marketing',
        }],
    }
    out = oneshot_digest.persist_parsed(
        database, uid, parsed, 'https://dailynest.io', hide_flags=[])
    assert out['action_items'] == []
    assert database.is_action_hidden(item_id) is True
    with database._connection() as conn:
        n = conn.execute(
            'SELECT count(*) FROM action_items WHERE user_id = ?',
            (uid,)).fetchone()[0]
    assert n == 1
    open_rows = database.get_open_action_items(uid, as_of='2026-08-27')
    assert not any((r.get('item_id') == item_id) for r in open_rows)


def test_conserve_skips_hidden_store_row(db):
    database, uid = db
    item_id, task = _open_nordy(database, uid)
    parsed = {
        'events': [],
        'action_items': [{
            'task': task,
            'deadline': '2026-09-05',
            'child': 'Meg',
            '_conserved': True,
            '_store_title': task,
            '_store_id': item_id,
            '_check_hidden': 'marketing',
        }],
    }
    oneshot_digest.persist_parsed(
        database, uid, parsed, 'https://dailynest.io', hide_flags=[])
    kids = [{'name': 'Meg'}]
    again = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=database.get_open_action_items(uid, as_of='2026-08-27'),
        open_events=[],
        as_of='2026-08-27',
        children=kids,
    )
    assert not any(a.get('_store_id') == item_id for a in again['action_items'])
    assert not any('Nordy' in (a.get('task') or '') for a in again['action_items'])


def test_unhide_brings_row_back_to_open_list(db):
    database, uid = db
    item_id, task = _open_nordy(database, uid)
    parsed = {
        'events': [],
        'action_items': [{
            'task': task,
            'deadline': '2026-09-05',
            'child': 'Meg',
            '_conserved': True,
            '_store_title': task,
            '_store_id': item_id,
            '_check_hidden': 'marketing',
        }],
    }
    oneshot_digest.persist_parsed(
        database, uid, parsed, 'https://dailynest.io', hide_flags=[])
    assert database.unhide_action(uid, item_id) is True
    assert database.is_action_hidden(item_id) is False
    open_rows = database.get_open_action_items(uid, as_of='2026-08-27')
    assert any(r.get('item_id') == item_id for r in open_rows)
    kids = [{'name': 'Meg'}]
    again = oneshot_digest.conserve_open_items(
        {'events': [], 'action_items': []},
        open_actions=open_rows,
        open_events=[],
        as_of='2026-08-27',
        children=kids,
    )
    copied = [a for a in again['action_items'] if a.get('_store_id') == item_id]
    assert len(copied) == 1


def test_persist_does_not_resurrect_hidden_store_row(db):
    database, uid = db
    item_id, task = _open_nordy(database, uid)
    hidden_copy = {
        'events': [],
        'action_items': [{
            'task': task,
            'deadline': '2026-09-05',
            'child': 'Meg',
            '_conserved': True,
            '_store_title': task,
            '_store_id': item_id,
            '_check_hidden': 'marketing',
        }],
    }
    oneshot_digest.persist_parsed(
        database, uid, hidden_copy, 'https://dailynest.io', hide_flags=[])
    rewrite = {
        'events': [],
        'action_items': [{
            'task': 'RSVP to Nordy Club night',
            'deadline': '2026-09-05',
            'child': 'Meg',
            'gmail_id': 'msg-from-inbox',
            'source_subject': 'Nordy Club',
            '_store_id': item_id,
        }],
    }
    out = oneshot_digest.persist_parsed(
        database, uid, rewrite, 'https://dailynest.io', hide_flags=[])
    assert out['action_items'] == []
    assert database.is_action_hidden(item_id) is True
    with database._connection() as conn:
        n = conn.execute(
            'SELECT count(*) FROM action_items WHERE user_id = ?',
            (uid,)).fetchone()[0]
    assert n == 1


def test_model_hide_with_stamped_id_hides_saved_row(db):
    """Checker hid the model's line, not the conserved copy. The saved
    row still has to go to the Hidden footer."""
    database, uid = db
    item_id, task = _open_nordy(database, uid)
    parsed = {
        'events': [],
        'action_items': [{
            'task': task,
            'deadline': '2026-09-05',
            'child': 'Meg',
            'gmail_id': 'msg-from-inbox',
            'source_subject': 'Nordy Club',
            '_store_id': item_id,
            '_check_hidden': 'marketing',
        }],
    }
    out = oneshot_digest.persist_parsed(
        database, uid, parsed, 'https://dailynest.io', hide_flags=[])
    assert out['action_items'] == []
    assert database.is_action_hidden(item_id) is True
