"""Parked one-brain letters can adopt safe display grouping before send."""
import copy
import hashlib
from contextlib import contextmanager
from pathlib import Path

import pytest

import app_state
import parked_letter_edit as ple
from tests.test_parked_letter_edit import _park, db


@pytest.fixture(autouse=True)
def _old_letter_layout(monkeypatch):
    """This file pins the pre-2026-09-29 letter: to-dos nested under their
    events and no five-item cap. The bottom-list layout has its own tests
    in tests/test_letter_extra_work.py."""
    monkeypatch.setenv('TODO_LAYOUT_V2', '0')
    monkeypatch.setenv('TODO_CAP', '0')



def _game_triple():
    return {
        '_one_brain_two_layer': True,
        'events': [
            {'title': 'Team Harbor vs Falcons', 'date': '2026-10-17',
             'time': '8:15 AM', 'location': 'North Field', 'child': 'Mara',
             'description': 'Warmups begin at 8:15 AM.', 'event_id': 'game-1'},
            {'title': 'Team Harbor: Saturday game coach update',
             'date': '2026-10-17', 'child': 'Mara',
             'description': 'Coach asked players to arrive ready.'},
            {'title': 'Bring Team Harbor post-game treats',
             'date': '2026-10-17', 'child': 'Mara',
             'description': 'Parents rotate by last name.'},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }


def _event_with_related_task():
    return {
        '_one_brain_two_layer': True,
        'events': [{
            'title': 'Science Museum field trip', 'date': '2026-10-10',
            'child': 'Mara', 'description': '', 'event_id': 'trip-1',
        }],
        'action_items': [{
            'task': 'Return permission slip', 'deadline': '2026-10-08',
            'child': 'Mara', 'description': '', 'item_id': 'slip-1',
            'related_event_title': 'Science Museum field trip',
            'related_event_date': '2026-10-10', '_done_url': '/done/slip-1',
        }],
        'schedule_changes': [], 'items_to_bring': [],
    }


@pytest.fixture(autouse=True)
def _no_fetch_model_or_send(monkeypatch):
    import email_service
    import oneshot_digest

    def forbidden(*_args, **_kwargs):
        pytest.fail('parked refold fetched, called a model, or sent a letter')

    monkeypatch.setattr(email_service, 'send_email', forbidden)
    monkeypatch.setattr(oneshot_digest, '_oneshot_client', forbidden)
    monkeypatch.setattr(oneshot_digest, '_fetch_window_emails', forbidden)


def _park_one_brain(db, parsed):
    user_id, hold_id = _park(db, parsed=parsed)
    db.add_child(user_id, 'Mara', school='Fictional Academy')
    return user_id, hold_id


def test_preview_groups_a_parked_game_triple_without_side_effects(db, monkeypatch):
    _user_id, hold_id = _park_one_brain(db, _game_triple())
    before_hold = copy.deepcopy(db.get_held_digest(hold_id))
    before_snapshot = app_state.get(ple._key(hold_id))
    statements = []
    connection = db._connection

    @contextmanager
    def traced():
        with connection() as conn:
            conn.set_trace_callback(statements.append)
            yield conn

    monkeypatch.setattr(db, '_connection', traced)
    result = ple.refold(db, hold_id)

    assert result['dry_run'] is True and result['changed'] is True
    assert len(result['before_rows']) == 3 and len(result['after_rows']) == 1
    assert result['html'].count('<!--dn-row-->') == 1
    assert 'Bring Team Harbor post-game treats' in result['html']
    assert db.get_held_digest(hold_id) == before_hold
    assert app_state.get(ple._key(hold_id)) == before_snapshot
    assert not [sql for sql in statements if sql.lstrip().upper().startswith(
        ('INSERT', 'UPDATE', 'DELETE', 'REPLACE', 'CREATE', 'ALTER'))]


def test_explicit_related_task_refolds_as_nested_context_without_raw_row_loss(db):
    _user_id, hold_id = _park_one_brain(db, _event_with_related_task())
    before = db.get_held_digest(hold_id)
    preview = ple.refold(db, hold_id)

    assert preview['changed'] is True
    assert len(preview['before_rows']) == len(preview['after_rows']) == 2
    assert preview['html'].count('<!--dn-row-->') == 2
    assert 'data-dn-context-action="1"' in preview['html']
    assert 'Return permission slip' in preview['text']
    assert db.get_held_digest(hold_id) == before

    result = ple.refold(
        db, hold_id, execute=True,
        expected_html_sha256=preview['original_html_sha256'])
    after = db.get_held_digest(hold_id)
    saved = ple.load_rows(hold_id)
    assert result['changed'] is True
    assert after['html'] == preview['html'] and after['text_body'] == preview['text']
    assert len(saved['parsed']['events']) == 1
    assert len(saved['parsed']['action_items']) == 1
    assert saved['parsed']['action_items'][0]['task'] == 'Return permission slip'
    assert {key: value for key, value in after.items()
            if key not in ('html', 'text_body')} == {
                key: value for key, value in before.items()
                if key not in ('html', 'text_body')}


def test_context_refold_is_idempotent_after_the_actual_render_is_held(db):
    _user_id, hold_id = _park_one_brain(db, _event_with_related_task())
    first_preview = ple.refold(db, hold_id)
    ple.refold(db, hold_id, execute=True,
               expected_html_sha256=first_preview['original_html_sha256'])
    rendered_hold = copy.deepcopy(db.get_held_digest(hold_id))

    second_preview = ple.refold(db, hold_id)
    assert second_preview['changed'] is False
    assert 'html' not in second_preview and 'text' not in second_preview

    result = ple.refold(
        db, hold_id, execute=True,
        expected_html_sha256=hashlib.sha256(
            rendered_hold['html'].encode('utf-8')).hexdigest())
    assert result['changed'] is False
    assert db.get_held_digest(hold_id) == rendered_hold
