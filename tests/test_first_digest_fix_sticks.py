"""A FIX MUST STICK (Sat 2026-08-22 QA).

The pre-send AI review relabeled a take-home-folder row to Family, the log
said "applied", and the letter still shipped with the wrong kids on it. The
same real-world row sat in TWO in-memory pools — the model 'events' copy and
a store-loaded 'coming_up' copy — and the fix landed on only one. The
render's dedup then picked the UNFIXED twin as survivor.

apply_first_digest_fixes now propagates a reattribution to every same-title
copy that carries the SAME kid label (the same claim), in memory and in the
DB. A same-titled row with a DIFFERENT kid is a different claim (a recurring
activity legitimately appearing twice) and is never touched — that boundary
is what keeps the 2026-08-05 ambiguity red-team case safe.
"""
import os
import shutil
import sys
import tempfile
import uuid
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import digest_safety_gate as gate
from digest_qa_checks import Finding


@pytest.fixture
def tmp():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _db(tmp):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 'sticks.db'))
    uid = db.create_user('parent@example.com', 'g-1', 'Test Parent')
    return db, uid


def _event_row(db, eid):
    with db._connection() as conn:
        return conn.execute(
            'SELECT child_name FROM pending_events WHERE event_id = ?',
            (eid,)).fetchone()


def _finding(msg='m'):
    return Finding(check_id='first_digest_ai_review', layer='pre_send',
                   severity='major', message=msg, can_pre_send=True)


TITLE = 'Green take-home folder: reading program info + letter study'


def test_reattribute_lands_on_the_same_title_same_kid_twin(tmp):
    db, uid = _db(tmp)
    today = datetime.now().strftime('%Y-%m-%d')
    later = (datetime.now() + timedelta(days=14)).strftime('%Y-%m-%d')
    eid_a = db.add_pending_event(
        event_id=str(uuid.uuid4()), title=TITLE, start_time=today,
        description='', child_name='Marcus,Dana', source_email_id='',
        source_subject='', user_id=uid)
    eid_b = db.add_pending_event(
        event_id=str(uuid.uuid4()), title=TITLE, start_time=later,
        description='', child_name='Marcus,Dana', source_email_id='',
        source_subject='', user_id=uid)
    parsed = {
        'summary': '',
        'events': [{'title': TITLE, 'date': today,
                    'child': 'Marcus,Dana', 'event_id': eid_a}],
        'coming_up': [{'title': TITLE, 'start_time': later,
                       'child_name': 'Marcus,Dana', 'event_id': eid_b}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    v = {'message': 'm', 'action': 'reattribute', 'to': 'Family',
         'evidence': '', 'kind': 'event', 'title': TITLE,
         'date': today, 'kid': 'Marcus,Dana'}
    applied, leftover = gate.apply_first_digest_fixes(
        db, uid, [_finding()], [v], parsed, children=[])
    assert len(applied) == 1
    assert leftover == []
    # The matched copy AND the same-claim twin are both relabeled, in
    # memory and in the DB — the render's dedup can no longer resurrect
    # the wrong kids by picking the unfixed copy as survivor.
    assert parsed['events'][0]['child'] == 'Family'
    assert parsed['coming_up'][0]['child'] == 'Family'
    assert parsed['coming_up'][0]['child_name'] == 'Family'
    assert _event_row(db, eid_a)[0] == 'Family'
    assert _event_row(db, eid_b)[0] == 'Family'


def test_same_title_different_kid_copy_is_a_different_claim(tmp):
    # The 2026-08-05 red-team boundary: "Piano Recital" for Emma today and
    # for Noah in three weeks are two REAL rows. Fixing Emma's must never
    # touch Noah's.
    db, uid = _db(tmp)
    today = datetime.now().strftime('%Y-%m-%d')
    later = (datetime.now() + timedelta(days=21)).strftime('%Y-%m-%d')
    eid_a = db.add_pending_event(
        event_id=str(uuid.uuid4()), title='Piano Recital', start_time=today,
        description='', child_name='Emma', source_email_id='',
        source_subject='', user_id=uid)
    eid_b = db.add_pending_event(
        event_id=str(uuid.uuid4()), title='Piano Recital', start_time=later,
        description='', child_name='Noah', source_email_id='',
        source_subject='', user_id=uid)
    parsed = {
        'summary': '',
        'events': [{'title': 'Piano Recital', 'date': today,
                    'child': 'Emma', 'event_id': eid_a}],
        'coming_up': [{'title': 'Piano Recital', 'start_time': later,
                       'child_name': 'Noah', 'event_id': eid_b}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    v = {'message': 'm', 'action': 'reattribute', 'to': 'Family',
         'evidence': '', 'kind': 'event', 'title': 'Piano Recital',
         'date': today, 'kid': 'Emma'}
    applied, _ = gate.apply_first_digest_fixes(
        db, uid, [_finding()], [v], parsed, children=[])
    assert len(applied) == 1
    assert parsed['events'][0]['child'] == 'Family'
    assert parsed['coming_up'][0]['child_name'] == 'Noah', (
        'a same-titled row with a different kid is a different claim')
    assert _event_row(db, eid_b)[0] == 'Noah'


def test_action_twin_in_items_to_bring_is_relabeled(tmp):
    db, uid = _db(tmp)
    today = datetime.now().strftime('%Y-%m-%d')
    aid = db.add_action_item(
        item_id=str(uuid.uuid4()), task='Bring two poster boards',
        user_id=uid, deadline=today, urgency='low', child_name='Marcus',
        source_email_id='', source_subject='', item_type='action')
    parsed = {
        'summary': '', 'events': [], 'coming_up': [], 'schedule_changes': [],
        'action_items': [{'task': 'Bring two poster boards',
                          'deadline': today,
                          'child': 'Marcus', '_action_id': aid}],
        'items_to_bring': [{'item': 'Bring two poster boards',
                            'child': 'Marcus'}],
    }
    # The verdict cites the deadline, exactly as the reviewer's inventory
    # instructs, so _fd_find_item narrows to the dated action copy; the
    # propagation then lands the relabel on the undated bring twin too.
    v = {'message': 'm', 'action': 'reattribute', 'to': 'Family',
         'evidence': '', 'kind': 'action', 'date': today,
         'title': 'Bring two poster boards', 'kid': 'Marcus'}
    applied, _ = gate.apply_first_digest_fixes(
        db, uid, [_finding()], [v], parsed, children=[])
    assert len(applied) == 1
    assert parsed['action_items'][0]['child'] == 'Family'
    assert parsed['items_to_bring'][0]['child'] == 'Family'


def test_propagation_never_raises_on_garbage():
    assert gate._fd_relabel_twin_copies(None, 'u', None, 'event', {}, '',
                                        'Family') == 0
    assert gate._fd_relabel_twin_copies(None, 'u', {'events': [None]},
                                        'event', {'title': 'x'}, '',
                                        'Family') == 0
