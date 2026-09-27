import hashlib
import json
import shutil
import tempfile
import uuid
from pathlib import Path

import pytest

from current_engine_memory_replay import (
    _day_incomplete_reasons,
    _persist_operational,
    _restore_replay_source_proofs,
    _source_coverage,
    run_offline_replay,
)
from database import Database
from oneshot_digest import _SOURCE_QUOTE_PROOF, _persisted_writer_row_if_exact


def _source(message_id="mail-1", body="Maya soccer practice is Tuesday at 4 PM."):
    return {
        "gmail_id": message_id,
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-15 08:00:00",
        "subject": "School update",
        "body": body,
    }


def _fixture(payload=None):
    return {
        "user": {
            "email": "replay-review@example.com",
            "google_id": "replay-review-google",
            "display_name": "Replay Review",
            "timezone": "America/New_York",
        },
        "children": [{"name": "Maya", "school": "Example School"}],
        "days": [
            {"as_of": "2026-09-15", "sources": [_source()]},
            {"as_of": "2026-09-16", "sources": []},
        ],
        "writer_payloads": {"2026-09-15": payload} if payload else {},
    }


def _event_payload():
    from oneshot_source_binding import _ref
    source_ref = _ref(
        "replay-review@example.com", "mail-1", "gmail", 0,
        "Maya soccer practice is Tuesday at 4 PM.")
    return {
        "summary": "Maya has soccer practice.",
        "events": [],
        "source_groups": [{
            "source_ref": source_ref,
            "events": [{
                "title": "Soccer practice",
                "date": "2026-09-15",
                "time": "",
                "child": "Maya",
                "source_kind": "email",
                "source_evidence": {
                    "identity": "Maya soccer practice",
                    "date": "Tuesday",
                    "time": "4 PM",
                },
            }],
            "action_items": [],
        }],
        "action_items": [],
        "schedule_changes": [],
        "items_to_bring": [],
        "coming_up": [],
    }


def _memory_db(tmp_path):
    db = Database(str(tmp_path / "replay-review.db"))
    owner = db.create_user("verifier@example.com", "verifier-google")
    db.add_child(owner, "Maya")
    return db, owner


def _cleanup_replay(root):
    for suffix in ("-baseline", "-memory"):
        shutil.rmtree(root.with_name(root.name + suffix), ignore_errors=True)
    shutil.rmtree(root, ignore_errors=True)


def _task_root(prefix):
    return (Path(tempfile.gettempdir()).resolve() /
            f"{prefix}-{uuid.uuid4().hex}")


def _checkpoint_event_row(source, source_ref):
    return {
        'title': 'Soccer practice', 'date': '2026-09-15', 'time': '4 PM',
        'source_kind': 'email', 'source_ref': source_ref,
        'source_email_id': source['gmail_id'],
        'source_subject': source['subject'], 'source_sender': '',
        'source_mailbox_user_id': source['source_mailbox_user_id'],
        '_source_binding_ref': source_ref, 'source_quote': source['body'],
        'source_evidence': {
            'identity': 'Soccer practice is on 2026-09-15',
            'date': '2026-09-15', 'time': '4 PM',
        },
    }


def test_replay_proof_restore_rebinds_against_current_source_registry():
    from oneshot_source_binding import _ref

    source = _source(body='Soccer practice is on 2026-09-15 at 4 PM.')
    source_ref = _ref('replay-review@example.com', 'mail-1', 'gmail', 0,
                      source['body'])
    parsed = {'events': [_checkpoint_event_row(source, source_ref)],
              'action_items': []}

    restored = _restore_replay_source_proofs(
        parsed, [source], account_scope='replay-review@example.com',
        mailbox_user_id='mailbox-a')

    assert restored['events'][0].get('_source_quote_proof') is not None


def test_replay_restore_derives_verified_quote_for_event_and_action_rows():
    """Grouped source identity must become durable proof for both row kinds."""
    from current_engine_memory_replay import _trusted_source_receipts
    from oneshot_source_binding import _ref

    source = _source(
        body='Synthetic source confirms pickup on 2026-09-15 at 4 PM.',
    )
    source['sender'] = 'school@example.test'
    source_ref = _ref('replay-review@example.com', 'mail-1', 'gmail', 0,
                      source['body'])
    evidence = {
        'identity': 'Synthetic source confirms pickup',
        'date': '2026-09-15',
        'time': '4 PM',
    }
    parsed = {
        'events': [{
            'title': 'Pickup', 'date': '2026-09-15', 'time': '4 PM',
            'source_kind': 'email', 'source_ref': source_ref,
            '_source_binding_ref': '', 'source_email_id': '',
            'gmail_id': '', 'source_mailbox_user_id': '',
            '_source_grouped_input': True,
            'source_evidence': evidence,
        }],
        'action_items': [{
            'task': 'Confirm pickup', 'deadline': '2026-09-15',
            'source_kind': 'email', 'source_ref': source_ref,
            '_source_binding_ref': '', 'source_email_id': '',
            'gmail_id': '', 'source_mailbox_user_id': '',
            '_source_grouped_input': True,
            'source_evidence': evidence,
        }],
    }

    restored = _restore_replay_source_proofs(
        parsed, [source], account_scope='replay-review@example.com',
        mailbox_user_id='mailbox-a')

    assert restored['events'][0]['source_quote'] == evidence['identity']
    assert restored['action_items'][0]['source_quote'] == evidence['identity']
    assert restored['events'][0]['source_email_id'] == 'mail-1'
    assert restored['action_items'][0]['source_email_id'] == 'mail-1'
    assert len(_trusted_source_receipts(restored, [source])) == 2


def test_replay_restore_keeps_action_source_bound_through_receipt_registration(
        tmp_path):
    """The action must get its stored id before source receipt registration."""
    import json
    import oneshot_digest
    from oneshot_source_binding import _ref

    db, owner = _memory_db(tmp_path)
    source = _source(
        body='Synthetic source confirms pickup on 2026-09-15 at 8:45 AM.',
    )
    source['sender'] = 'school@example.test'
    source_ref = _ref('replay-review@example.com', 'mail-1', 'gmail', 0,
                      source['body'])
    parsed = {
        'events': [{
            'title': 'Pickup', 'date': '2026-09-15', 'time': '8:45 AM',
            'child': 'Maya', 'description': 'Morning pickup is scheduled.',
            'source_kind': 'email', 'source_ref': source_ref,
            '_source_binding_ref': source_ref, '_source_grouped_input': True,
            'source_evidence': {
                'identity': 'Synthetic source confirms pickup',
                'date': '2026-09-15', 'time': '8:45 AM'},
        }],
        'action_items': [{
            'task': 'Confirm pickup', 'deadline': '2026-09-15', 'child': 'Maya',
            'source_kind': 'email', 'source_ref': source_ref,
            '_source_binding_ref': source_ref, '_source_grouped_input': True,
            'source_evidence': {'identity': 'Synthetic source confirms pickup',
                                'date': '2026-09-15'},
        }],
    }
    _restore_replay_source_proofs(
        parsed, [source], account_scope='replay-review@example.com',
        mailbox_user_id='mailbox-a')

    oneshot_digest.persist_one_brain_letter(
        db, owner, parsed, 'https://dailynest.test')
    oneshot_digest.apply_writer_state_updates(
        db, owner, parsed, [source], apply_updates=False, memory_receipts=True)

    with db._connection() as conn:
        rows = conn.execute(
            'SELECT item_kind, provenance_json FROM briefing_item_state '
            'WHERE user_id=? ORDER BY item_kind', (owner,)).fetchall()
    assert {row[0] for row in rows} == {'action', 'event'}
    assert all('source_receipt' in json.loads(row[1]) for row in rows)
    assert parsed['action_items'][0].get('_action_id')
    assert parsed['action_items'][0]['source_email_id'] == 'mail-1'


def test_replay_restore_rejects_truncated_source_body():
    from oneshot_source_binding import _ref

    source = _source(body='Synthetic source confirms pickup.')
    source['truncated'] = True
    source_ref = _ref('replay-review@example.com', 'mail-1', 'gmail', 0,
                      source['body'])
    row = _checkpoint_event_row(source, source_ref)
    row['source_evidence']['identity'] = 'Synthetic source confirms pickup'
    restored = _restore_replay_source_proofs(
        {'events': [row], 'action_items': []}, [source],
        account_scope='replay-review@example.com', mailbox_user_id='mailbox-a')
    assert '_source_quote_proof' not in restored['events'][0]


def test_replay_restore_accepts_identity_split_only_by_source_link():
    from oneshot_source_binding import _ref

    source = _source(
        body='RSVP (https://school.example.test/homecoming) by Tuesday 9/22.',
    )
    source_ref = _ref('replay-review@example.com', 'mail-1', 'gmail', 0,
                      source['body'])
    row = {
        'task': 'RSVP for Homecoming', 'deadline': '2026-09-22',
        'source_kind': 'email', 'source_ref': source_ref,
        '_source_binding_ref': '', '_source_grouped_input': True,
        'source_email_id': '', 'gmail_id': '', 'source_mailbox_user_id': '',
        'source_evidence': {
            'identity': 'RSVP by Tuesday 9/22',
            'date': 'Tuesday 9/22',
        },
    }

    restored = _restore_replay_source_proofs(
        {'events': [], 'action_items': [row]}, [source],
        account_scope='replay-review@example.com', mailbox_user_id='mailbox-a')

    assert restored['action_items'][0]['source_quote'] == (
        'RSVP by Tuesday 9/22')
    assert restored['action_items'][0]['source_email_id'] == 'mail-1'


def test_persisted_receipt_accepts_verified_quote_split_by_source_link():
    from briefing_state import _source_receipt_for_item

    source = {
        'gmail_id': 'mail-1', 'source_mailbox_user_id': 'mailbox-a',
        'subject': 'Synthetic school note', 'sender': 'school@example.test',
        'body': 'RSVP (https://school.example.test/homecoming) by Tuesday 9/22.',
    }
    source['_source_receipt'] = {
        'kind': 'action', 'item_id': 'action-1',
        'source_email_id': 'mail-1', 'source_mailbox_user_id': 'mailbox-a',
        'source_subject': source['subject'],
        'source_sender': source['sender'],
        'source_quote': 'RSVP by Tuesday 9/22',
        'task': 'RSVP for Homecoming', 'deadline': '2026-09-22',
        'child': 'Maya',
    }
    target = {
        'task': 'RSVP for Homecoming', 'deadline': '2026-09-22',
        'child_name': 'Maya', 'source_email_id': 'mail-1',
    }

    receipt = _source_receipt_for_item(
        target, 'action', 'action-1', source)

    assert receipt is not None
    source['_source_receipt']['description'] = 'Invented detail not in source.'
    unverified_description = _source_receipt_for_item(
        target, 'action', 'action-1', source)
    assert unverified_description is not None
    assert 'description' not in unverified_description
    source['_source_receipt'] = {
        'kind': 'event', 'item_id': 'event-1',
        'source_email_id': 'mail-1', 'source_mailbox_user_id': 'mailbox-a',
        'source_subject': source['subject'],
        'source_sender': source['sender'],
        'source_quote': 'RSVP by Tuesday 9/22',
        'title': 'Homecoming', 'date': '2026-09-22', 'time': '09:00',
        'child': 'Maya', 'description': 'Invented event detail.',
    }
    event_receipt = _source_receipt_for_item(
        {'title': 'Homecoming', 'start_time': '2026-09-22 09:00',
         'child_name': 'Maya', 'source_email_id': 'mail-1',
         'description': 'Invented event detail.'},
        'event', 'event-1', source)
    assert event_receipt is not None
    assert 'description' not in event_receipt
    source['_source_receipt'].update({
        'kind': 'action', 'item_id': 'action-1', 'task': 'RSVP for Homecoming',
        'deadline': '2026-09-22',
    })
    source['_source_receipt'].pop('description')
    source['_source_receipt']['source_quote'] = 'RSVP, by Tuesday 9/22'
    assert _source_receipt_for_item(target, 'action', 'action-1', source) is None
    source['_source_receipt']['source_quote'] = 'RSVP by Tuesday 9/22'
    source['body'] = 'RSVP for childcare at the school.'
    assert _source_receipt_for_item(target, 'action', 'action-1', source) is None


def test_snapshot_drops_unverified_action_description_next_to_valid_receipt(
        tmp_path):
    import oneshot_digest
    from briefing_memory import read_memory_snapshot

    db, owner = _memory_db(tmp_path)
    source = {
        'gmail_id': 'mail-1', 'source_mailbox_user_id': 'mailbox-a',
        'source_timestamp': '2026-09-15 08:00:00',
        'subject': 'Synthetic school note', 'sender': 'school@example.test',
        'body': 'RSVP by Tuesday 9/22.',
        '_source_receipt': {
            'kind': 'action', 'item_id': 'action-1',
            'source_email_id': 'mail-1',
            'source_mailbox_user_id': 'mailbox-a',
            'source_subject': 'Synthetic school note',
            'source_sender': 'school@example.test',
            'source_quote': 'RSVP by Tuesday 9/22',
            'task': 'RSVP for Homecoming', 'deadline': '2026-09-22',
            'child': 'Maya',
        },
    }
    db.add_action_item(
        item_id='action-1', task='RSVP for Homecoming', user_id=owner,
        deadline='2026-09-22', child_name='Maya', source_email_id='mail-1',
        source_mailbox_user_id='mailbox-a', source_subject=source['subject'])
    with db._connection() as conn:
        conn.execute('ALTER TABLE action_items ADD COLUMN description TEXT')
        conn.execute(
            'UPDATE action_items SET description=? WHERE item_id=?',
            ('Invented detail not in source.', 'action-1'))
        conn.commit()

    parsed = {'events': [], 'action_items': [{
        '_action_id': 'action-1', 'task': 'RSVP for Homecoming',
        'deadline': '2026-09-22', 'child': 'Maya',
        'source_email_id': 'mail-1', 'gmail_id': 'mail-1',
        'source_mailbox_user_id': 'mailbox-a',
        'source_subject': source['subject'],
        'source_sender': source['sender'],
        'source_quote': 'RSVP by Tuesday 9/22',
        '_source_binding_ref': 'source-ref',
        '_source_quote_proof': oneshot_digest._SOURCE_QUOTE_PROOF,
        '_source_quote_proof_source': (
            'mail-1', source['subject'], source['sender'], 'mailbox-a'),
    }]}
    oneshot_digest.apply_writer_state_updates(
        db, owner, parsed, [source], apply_updates=False, memory_receipts=True)

    with db._connection() as conn:
        snapshot = read_memory_snapshot(conn, owner, '2026-09-16')
    fact = next(fact for fact in snapshot['facts']
                if fact['item_id'] == 'action-1')
    assert fact['source']['stored_receipt']['task'] == 'RSVP for Homecoming'
    assert 'description' not in fact['source']['stored_receipt']
    assert 'description' not in fact['fields']


def test_snapshot_drops_unverified_event_description_next_to_valid_receipt(
        tmp_path):
    import oneshot_digest
    from briefing_memory import read_memory_snapshot

    db, owner = _memory_db(tmp_path)
    source = {
        'gmail_id': 'mail-2', 'source_mailbox_user_id': 'mailbox-a',
        'source_timestamp': '2026-09-15 08:00:00',
        'subject': 'Synthetic event note', 'sender': 'school@example.test',
        'body': 'Event is Tuesday 9/22 at 9 AM.',
        '_source_receipt': {
            'kind': 'event', 'item_id': 'event-1',
            'source_email_id': 'mail-2',
            'source_mailbox_user_id': 'mailbox-a',
            'source_subject': 'Synthetic event note',
            'source_sender': 'school@example.test',
            'source_quote': 'Event is Tuesday 9/22 at 9 AM',
            'title': 'Event', 'date': '2026-09-22', 'time': '09:00',
            'child': 'Maya',
        },
    }
    db.add_pending_event(
        event_id='event-1', title='Event', start_time='2026-09-22 09:00',
        description='Invented event detail.', child_name='Maya',
        source_email_id='mail-2', source_mailbox_user_id='mailbox-a',
        source_subject=source['subject'], user_id=owner)
    parsed = {'events': [{
        'event_id': 'event-1', 'title': 'Event', 'date': '2026-09-22',
        'time': '9:00 AM', 'child': 'Maya',
        'description': 'Invented event detail.',
        'source_email_id': 'mail-2', 'gmail_id': 'mail-2',
        'source_mailbox_user_id': 'mailbox-a',
        'source_subject': source['subject'],
        'source_sender': source['sender'],
        'source_quote': source['_source_receipt']['source_quote'],
        '_source_binding_ref': 'source-ref',
        '_source_quote_proof': oneshot_digest._SOURCE_QUOTE_PROOF,
        '_source_quote_proof_source': (
            'mail-2', source['subject'], source['sender'], 'mailbox-a'),
    }], 'action_items': []}
    oneshot_digest.apply_writer_state_updates(
        db, owner, parsed, [source], apply_updates=False, memory_receipts=True)
    with db._connection() as conn:
        snapshot = read_memory_snapshot(conn, owner, '2026-09-16')
    fact = next(fact for fact in snapshot['facts']
                if fact['item_id'] == 'event-1')
    assert 'description' not in fact['source']['stored_receipt']
    assert 'description' not in fact['fields']


@pytest.mark.parametrize(('field', 'value'), [
    ('source_subject', 'Tampered subject'),
    ('source_sender', 'attacker@example.org'),
    ('source_quote', 'Tampered quote'),
    ('date', '2026-09-16'),
    ('source_ref', 'osrc_tampered'),
])
def test_replay_proof_restore_fails_closed_for_tampered_source_metadata(
        field, value):
    from oneshot_source_binding import _ref

    source = _source(body='Soccer practice is on 2026-09-15 at 4 PM.')
    source_ref = _ref('replay-review@example.com', 'mail-1', 'gmail', 0,
                      source['body'])
    row = _checkpoint_event_row(source, source_ref)
    row[field] = value

    restored = _restore_replay_source_proofs(
        {'events': [row], 'action_items': []}, [source],
        account_scope='replay-review@example.com', mailbox_user_id='mailbox-a')

    assert '_source_quote_proof' not in restored['events'][0]


def test_normalized_memory_event_update_is_rejected_before_coordinator_write(
        tmp_path, monkeypatch):
    import oneshot_digest

    db, owner = _memory_db(tmp_path)
    parsed = {
        "summary": "",
        "events": [],
        "action_items": [],
        "_memory_decisions": {"mutations": [{
            "kind": "event",
            "action": "update",
            "memory_ref": "memory-event-1",
            "revision": 2,
            "source_email_id": "mail-1",
            "source_mailbox_user_id": "mailbox-a",
            "source_timestamp": "2026-09-15 08:00:00",
            "fields": {"title": "Soccer practice"},
            "evidence_quote": "Maya soccer practice is Tuesday at 4 PM.",
        }]},
    }
    calls = []
    monkeypatch.setattr(
        oneshot_digest, "apply_writer_state_updates",
        lambda *args, **kwargs: calls.append("writer") or args[2],
    )

    _parsed, outcome = _persist_operational(
        db, owner, parsed, [_source()], "https://dailynest.io")

    assert outcome["attempted"] is False
    assert outcome["completed"] is False
    assert outcome["rejected"] == [{
        "reason": "unsupported_ownership",
        "kind": "event",
    }]
    assert calls == []


def test_keep_memory_event_is_allowed_through_persistence_seam(
        tmp_path, monkeypatch):
    import oneshot_digest

    db, owner = _memory_db(tmp_path)
    parsed = {
        "summary": "",
        "events": [],
        "action_items": [],
        "_memory_decisions": {"mutations": [{
            "kind": "event",
            "action": "keep",
            "memory_ref": "memory-event-1",
        }]},
    }
    calls = []
    monkeypatch.setattr(
        oneshot_digest, "apply_writer_state_updates",
        lambda *args, **kwargs: calls.append("before") or args[2],
    )
    monkeypatch.setattr(
        oneshot_digest, "persist_one_brain_letter",
        lambda *args, **kwargs: calls.append("letter") or args[2],
    )

    _parsed, outcome = _persist_operational(
        db, owner, parsed, [], "https://dailynest.io")

    assert outcome["attempted"] is True
    assert outcome["completed"] is True
    assert calls == ["before", "letter", "before"]


def test_memory_persistence_seam_uses_receipt_mode_and_strict_checks(
        tmp_path, monkeypatch):
    import oneshot_digest

    db, owner = _memory_db(tmp_path)
    calls = []

    def apply(*args, **kwargs):
        calls.append(('apply', kwargs))
        return args[2]

    def persist(*args, **kwargs):
        calls.append(('persist', kwargs))
        return args[2]

    monkeypatch.setattr(oneshot_digest, 'apply_writer_state_updates', apply)
    monkeypatch.setattr(oneshot_digest, 'persist_one_brain_letter', persist)
    _persist_operational(
        db, owner, {'events': [], 'action_items': []}, [],
        'https://dailynest.test', memory_receipts=True)

    assert [kind for kind, _kwargs in calls] == ['apply', 'persist', 'apply']
    assert calls[0][1]['memory_receipts'] is True
    assert calls[0][1]['strict'] is True
    assert calls[1][1]['strict'] is True
    assert calls[2][1]['memory_receipts'] is True
    assert calls[2][1]['strict'] is True


def test_two_day_action_replay_carries_durable_receipt_without_duplicate():
    """A sparse day-two MEMORY row must reuse the exact day-one action."""
    import re
    from oneshot_source_binding import _ref

    from database import Database
    import oneshot_digest

    root = _task_root('dailynest-action-replay')
    source_body = ('Maya ' + 'preface ' * 600 +
                   'UNIQUE_ACTION_ONLY_AFTER_2500_CHARS_7q due September 30 2026')
    source = _source(body=source_body)
    raw_source_ref = _ref('replay-review@example.com', 'mail-1', 'gmail', 0,
                           source_body)
    fixture = _fixture()
    fixture['days'][0]['sources'] = [source]

    def provider_factory(**request):
        prompt = '\n'.join(
            str(message.get('content') or '')
            for message in (request['call'].get('messages') or [])
            if isinstance(message, dict))
        if request['day'] == '2026-09-16':
            fact = next((candidate for candidate in re.findall(
                r'\{[^{}]*"kind"\s*:\s*"action"[^{}]*\}', prompt, re.S)
                if 'memory_ref' in candidate), '')
            match = re.search(
                r'"memory_ref"\s*:\s*"(mem_[^"]+)"', fact)
            item_match = re.search(r'"item_id"\s*:\s*"([^"]+)"', fact)
            assert match and item_match, 'day-two prompt omitted the stored action fact'
            return {
                'summary': 'Homecoming RSVP remains on the list.',
                'events': [],
                'action_items': [{
                    'task': 'RSVP for Homecoming',
                    'item_id': item_match.group(1),
                    'memory_ref': match.group(1),
                    'memory_revision': 0,
                    'source_kind': 'memory',
                }],
                'schedule_changes': [], 'items_to_bring': [],
                'coming_up': [],
                'memory_decisions': {
                    'reviewed_refs': [match.group(1)], 'mutations': [],
                },
            }
        refs = re.findall(r'Source ref: (osrc_[A-Za-z0-9]+)', prompt)
        assert refs, 'day-one prompt omitted the source reference'
        assert 'UNIQUE_ACTION_ONLY_AFTER_2500_CHARS_7q' in prompt
        assert raw_source_ref in prompt
        return {
            'summary': 'Homecoming RSVP reminder.',
            'events': [], 'action_items': [], 'schedule_changes': [],
            'items_to_bring': [], 'coming_up': [],
            'source_groups': [{
                'source_ref': refs[0], 'events': [],
                'action_items': [{
                    'task': 'Submit the form', 'deadline': '2026-09-30',
                    'child': 'Maya',
                    'source_evidence': {
                        'identity': 'UNIQUE_ACTION_ONLY_AFTER_2500_CHARS_7q',
                        'date': 'September 30 2026',
                    },
                }],
            }],
        }

    try:
        result = run_offline_replay(
            fixture, task_root=root, provider_factory=provider_factory,
            _portable_root=True)
        memory = result['arms']['memory']
        day1 = memory['days']['2026-09-15']
        day2 = memory['days']['2026-09-16']
        day1_action = day1['persistence']['after']['rows']['action_items'][0]
        day2_action = day2['parsed']['action_items'][0]

        assert day1_action['deadline'] == '2026-09-30'
        assert day1_action['source_email_id'] == 'mail-1'
        assert day2_action['_state_item_id'] == day1_action['item_id']
        assert day2_action['deadline'] == '2026-09-30'
        assert day2_action['_memory_source_receipt']['source_email_id'] == 'mail-1'
        assert day2_action['_memory_source_receipt']['source_mailbox_user_id'] == 'mailbox-a'
        assert day2_action['_memory_source_receipt']['source_body_digest'] == (
            hashlib.sha256(source['body'].encode()).hexdigest())
        assert day2['persistence']['after']['counts']['action_items'] == 1
        assert day1['evidence']['source_coverage']['status'] == 'complete'
        assert day2['evidence']['source_coverage']['status'] == 'complete'
        letter = (Path(memory['task_root']) / 'artifacts' /
                  '2026-09-16-letter.txt').read_text()
        assert '2026-09-30' in letter

        db = Database(str(Path(memory['task_root']) / 'run.db'))
        with db._connection() as conn:
            stored = conn.execute(
                'SELECT provenance_json FROM briefing_item_state '
                'WHERE user_id=? AND item_kind=? AND item_id=?',
            (memory['user_id'], 'action', day1_action['item_id'])).fetchone()
        receipt = json.loads(stored[0])['source_receipt']
        assert receipt['source_email_id'] == 'mail-1'
        assert receipt['source_mailbox_user_id'] == 'mailbox-a'
        assert receipt['source_body_digest'] == (
            hashlib.sha256(source['body'].encode()).hexdigest())

        snapshot = db.get_briefing_memory_snapshot(
            memory['user_id'], '2026-09-16')
        for field, value in (('_memory_ref', 'mem-tampered'),
                             ('_memory_revision', 99)):
            tampered = dict(day2_action)
            tampered['source_kind'] = 'memory'
            tampered[field] = value
            oneshot_digest._bind_typed_memory_rows(
                {'events': [], 'action_items': [tampered]}, snapshot)
            assert tampered.get('_stored_memory_identity') is not True
            assert tampered.get('_memory_source_receipt') is None
            assert tampered.get('_memory_binding_error') == 'memory_identity_mismatch'
    finally:
        _cleanup_replay(root)


def test_typed_memory_rebind_keeps_memory_route_and_authoritative_null_date():
    """Stored memory state must beat a provider date claim without email binding."""
    import oneshot_digest

    snapshot = {
        'facts': [{
            'memory_ref': 'mem-action-null-date', 'kind': 'action',
            'item_id': 'action-null-date', 'revision': 3,
            'title': 'Submit the form', 'date': None, 'child': 'Maya',
            'fields': {'description': 'Stored action'},
            'source': {'source_id': 'mail-1',
                       'source_mailbox_user_id': 'mailbox-a',
                       'stored_receipt': {
                           'kind': 'action', 'item_id': 'action-null-date',
                           'task': 'Submit the form', 'deadline': '',
                           'source_kind': 'email', 'source_ref': 'gmail-1',
                           'source_email_id': 'mail-1',
                           'source_mailbox_user_id': 'mailbox-a',
                       }},
        }],
        '_memory_index': [],
    }
    parsed = {'events': [], 'action_items': [{
        'task': 'Submit the form', 'deadline': '2026-09-26',
        'source_kind': 'memory', '_memory_ref': 'mem-action-null-date',
        '_state_item_id': 'action-null-date', '_memory_revision': 3,
        '_source_email_id_claim': 'mail-1',
    }]}

    oneshot_digest._bind_typed_memory_rows(parsed, snapshot)

    row = parsed['action_items'][0]
    assert row['source_kind'] == 'memory'
    assert 'deadline' not in row
    assert row['_memory_source_receipt']['source_ref'] == 'gmail-1'


def _trusted_memory_receipt_fixture():
    body = 'Please send the signed form by Tuesday 9/22.'
    source = {
        'gmail_id': 'mail-memory-1',
        'source_mailbox_user_id': 'mailbox-a',
        'source_timestamp': '2026-09-15 08:00:00',
        'subject': 'Signed form', 'sender': 'school@example.test',
        'body': body,
    }
    receipt = {
        'kind': 'action', 'item_id': 'action-memory-1',
        'task': 'Send the signed form', 'deadline': '2026-09-22',
        'source_kind': 'email', 'source_ref': 'gmail-ref-1',
        'source_quote': body, 'source_evidence': {'identity': body},
        'source_email_id': 'mail-memory-1',
        'source_subject': source['subject'],
        'source_sender': source['sender'],
        'source_mailbox_user_id': 'mailbox-a',
        'source_body_digest': hashlib.sha256(body.encode()).hexdigest(),
    }
    snapshot = {'facts': [{
        'memory_ref': 'memory-action-1', 'kind': 'action',
        'item_id': 'action-memory-1', 'revision': 7,
        'title': 'Send the signed form', 'date': '2026-09-22',
        'child': 'Maya', 'source': {
            'source_id': 'mail-memory-1',
            'source_mailbox_user_id': 'mailbox-a',
            'stored_receipt': receipt,
        },
    }]}
    row = {
        'task': 'Send the signed form', 'deadline': '2026-09-22',
        'child': 'Maya', 'source_kind': 'memory',
        '_memory_ref': 'memory-action-1',
        '_state_item_id': 'action-memory-1', '_memory_revision': 7,
        'source_email_id': 'mail-memory-1',
        'source_mailbox_user_id': 'mailbox-a',
        'source_subject': source['subject'], 'source_sender': source['sender'],
        'source_ref': 'gmail-ref-1', 'source_quote': body,
        'source_evidence': {'identity': body},
        '_source_binding_ref': 'gmail-ref-1',
        '_stored_memory_identity': True,
        '_memory_source_receipt': dict(receipt),
    }
    return source, snapshot, row


def test_trusted_memory_receipt_uses_frozen_snapshot_and_source_body():
    from current_engine_memory_replay import _trusted_source_receipts

    source, snapshot, row = _trusted_memory_receipt_fixture()
    receipts = _trusted_source_receipts(
        {'events': [], 'action_items': [row]}, [source],
        memory_snapshot=snapshot)
    assert len(receipts) == 1


def test_trusted_memory_receipt_allows_only_safe_kid_display_downgrade():
    from current_engine_memory_replay import _trusted_source_receipts

    source, snapshot, row = _trusted_memory_receipt_fixture()
    snapshot['facts'][0]['source']['stored_receipt']['child'] = 'Maya'
    row['_memory_source_receipt']['child'] = 'Maya'
    row['child'] = 'Unknown'
    row['_kid_tag_was'] = 'Maya'
    assert len(_trusted_source_receipts(
        {'events': [], 'action_items': [row]}, [source],
        memory_snapshot=snapshot)) == 1

    row['_kid_tag_was'] = 'Other child'
    assert _trusted_source_receipts(
        {'events': [], 'action_items': [row]}, [source],
        memory_snapshot=snapshot) == []
    row['_kid_tag_was'] = 'Maya'
    row['child'] = 'Other child'
    assert _trusted_source_receipts(
        {'events': [], 'action_items': [row]}, [source],
        memory_snapshot=snapshot) == []


def test_trusted_memory_receipt_rejects_unstored_description():
    from current_engine_memory_replay import _trusted_source_receipts

    source, snapshot, row = _trusted_memory_receipt_fixture()
    row['description'] = 'Invented requirement: bring a passport.'
    assert _trusted_source_receipts(
        {'events': [], 'action_items': [row]}, [source],
        memory_snapshot=snapshot) == []


def test_trusted_memory_receipt_keeps_snapshot_description():
    from current_engine_memory_replay import _trusted_source_receipts

    source, snapshot, row = _trusted_memory_receipt_fixture()
    source['body'] += ' Stored context.'
    receipt = snapshot['facts'][0]['source']['stored_receipt']
    receipt['source_body_digest'] = hashlib.sha256(
        source['body'].encode()).hexdigest()
    row['_memory_source_receipt']['source_body_digest'] = receipt[
        'source_body_digest']
    snapshot['facts'][0]['fields'] = {'description': 'Stored context'}
    row['description'] = 'Stored context'
    assert len(_trusted_source_receipts(
        {'events': [], 'action_items': [row]}, [source],
        memory_snapshot=snapshot)) == 1


def test_trusted_memory_description_uses_selected_source_not_last_source():
    from current_engine_memory_replay import _trusted_source_receipts

    source, snapshot, row = _trusted_memory_receipt_fixture()
    source['body'] += ' Stored context.'
    receipt = snapshot['facts'][0]['source']['stored_receipt']
    digest = hashlib.sha256(source['body'].encode()).hexdigest()
    receipt['source_body_digest'] = digest
    row['_memory_source_receipt']['source_body_digest'] = digest
    snapshot['facts'][0]['fields'] = {'description': 'Stored context'}
    row['description'] = 'Stored context'
    other = dict(source)
    other.update({'gmail_id': 'mail-other', 'body': 'Unrelated source.'})
    assert len(_trusted_source_receipts(
        {'events': [], 'action_items': [row]}, [source, other],
        memory_snapshot=snapshot)) == 1


def test_trusted_memory_description_in_unselected_source_is_rejected():
    from current_engine_memory_replay import _trusted_source_receipts

    source, snapshot, row = _trusted_memory_receipt_fixture()
    snapshot['facts'][0]['fields'] = {'description': 'Stored context'}
    row['description'] = 'Stored context'
    other = dict(source)
    other.update({'gmail_id': 'mail-other',
                  'body': 'Unrelated source. Stored context.'})
    assert _trusted_source_receipts(
        {'events': [], 'action_items': [row]}, [source, other],
        memory_snapshot=snapshot) == []


def test_trusted_memory_description_with_no_sources_fails_closed():
    from current_engine_memory_replay import _trusted_source_receipts

    source, snapshot, row = _trusted_memory_receipt_fixture()
    snapshot['facts'][0]['fields'] = {'description': 'Stored context'}
    row['description'] = 'Stored context'
    assert _trusted_source_receipts(
        {'events': [], 'action_items': [row]}, [],
        memory_snapshot=snapshot) == []


@pytest.mark.parametrize('mutation', [
    'quote', 'source_id', 'mailbox', 'body', 'item_id', 'revision',
])
def test_trusted_memory_receipt_rejects_snapshot_or_source_tampering(mutation):
    from current_engine_memory_replay import _trusted_source_receipts

    source, snapshot, row = _trusted_memory_receipt_fixture()
    if mutation == 'quote':
        row['_memory_source_receipt']['source_quote'] = 'Forged quote.'
    elif mutation == 'source_id':
        row['_memory_source_receipt']['source_email_id'] = 'other-mail'
    elif mutation == 'mailbox':
        row['_memory_source_receipt']['source_mailbox_user_id'] = 'other-box'
    elif mutation == 'body':
        source['body'] = 'Changed source body.'
    elif mutation == 'item_id':
        row['_state_item_id'] = 'other-item'
    else:
        row['_memory_revision'] = 99
    assert _trusted_source_receipts(
        {'events': [], 'action_items': [row]}, [source],
        memory_snapshot=snapshot) == []


@pytest.mark.parametrize('field', [
    'end_time', '_memory_ref', '_state_item_id', '_memory_revision',
    'source_quote', 'source_evidence', 'source_ref',
    'source_mailbox_user_id',
])
def test_post_mint_memory_receipt_tampering_is_unmeasured(field):
    from current_engine_memory_replay import _trusted_source_receipts

    source, snapshot, row = _trusted_memory_receipt_fixture()
    receipts = _trusted_source_receipts(
        {'events': [], 'action_items': [row]}, [source],
        memory_snapshot=snapshot)
    assert _source_coverage(
        {'events': [], 'action_items': [row]}, [source], receipts
    )['status'] == 'complete'
    tampered = dict(row)
    tampered[field] = {
        'end_time': '2026-09-22T10:00:00',
        '_memory_ref': 'other-memory',
        '_state_item_id': 'other-item',
        '_memory_revision': 99,
        'source_quote': 'Forged quote.',
        'source_evidence': {'identity': 'Forged evidence'},
        'source_ref': 'other-source',
        'source_mailbox_user_id': 'other-mailbox',
    }[field]
    coverage = _source_coverage(
        {'events': [], 'action_items': [tampered]}, [source], receipts)
    assert coverage['status'] == 'incomplete'


def test_typed_memory_rebind_restores_stored_event_end_time():
    """A sparse memory row must retain a stored event's complete time range."""
    import oneshot_digest

    snapshot = {
        'facts': [{
            'memory_ref': 'mem-event-range', 'kind': 'event',
            'item_id': 'event-range', 'revision': 2,
            'title': 'Synthetic meeting', 'date': '2026-12-18',
            'time': '18:00', 'child': 'Maya',
            'fields': {'end_time': '2026-12-18T20:00:00',
                       'description': 'Stored schedule'},
            'source': {'source_id': 'mail-1',
                       'source_mailbox_user_id': 'mailbox-a'},
        }],
        '_memory_index': [],
    }
    parsed = {'events': [{
        'title': 'Synthetic meeting', 'date': '2026-12-18',
        'time': '18:00', 'source_kind': 'memory',
        '_memory_ref': 'mem-event-range', '_state_item_id': 'event-range',
        '_memory_revision': 2, '_source_email_id_claim': 'mail-1',
    }], 'action_items': []}

    oneshot_digest._bind_typed_memory_rows(parsed, snapshot)

    assert parsed['events'][0]['end_time'] == '2026-12-18T20:00:00'


def test_typed_memory_rebind_coalesces_same_authoritative_item_across_pages():
    """Page union must not persist two rows for one stored memory item."""
    import oneshot_digest

    fact = {
        'memory_ref': 'mem-duplicate-action', 'kind': 'action',
        'item_id': 'duplicate-action', 'revision': 1,
        'title': 'RSVP for the meeting', 'date': None, 'child': 'Maya',
        'fields': {}, 'source': {'source_id': 'mail-1',
                                 'source_mailbox_user_id': 'mailbox-a'},
    }
    chunks = [{
        'events': [], 'action_items': [{
            'task': 'RSVP for the meeting', 'deadline': '2026-09-22',
            'source_kind': 'memory', '_memory_ref': 'mem-duplicate-action',
            '_state_item_id': 'duplicate-action', '_memory_revision': 1,
            '_source_email_id_claim': 'mail-1',
        }],
    }, {
        'events': [], 'action_items': [{
            'task': 'RSVP for the meeting', 'deadline': '2026-09-26',
            'source_kind': 'memory', '_memory_ref': 'mem-duplicate-action',
            '_state_item_id': 'duplicate-action', '_memory_revision': 1,
            '_source_email_id_claim': 'mail-1',
        }],
    }]
    parsed = oneshot_digest._union_parsed(
        chunks, one_brain=True, children=[], today_iso='2026-09-17')

    oneshot_digest._bind_typed_memory_rows(parsed, {'facts': [fact]})

    assert len(parsed['action_items']) == 1
    assert 'deadline' not in parsed['action_items'][0]


def test_typed_memory_rebind_does_not_invent_missing_event_range():
    """Missing stored date/range values clear provider guesses."""
    import oneshot_digest

    fact = {
        'memory_ref': 'mem-undated-event', 'kind': 'event',
        'item_id': 'undated-event', 'revision': 1,
        'title': 'Unscheduled meeting', 'date': None, 'time': None,
        'date_stripped': True, 'child': 'Maya',
        'fields': {'start_time': '2026-12-19 18:00',
                   'end_time': '2026-12-19T20:00:00'},
        'source': {},
    }
    parsed = {'events': [{
        'title': 'Unscheduled meeting', 'date': '2026-12-19',
        'time': '18:00', 'end_time': '2026-12-19T20:00:00',
        'source_kind': 'memory', '_memory_ref': 'mem-undated-event',
        '_state_item_id': 'undated-event', '_memory_revision': 1,
    }], 'action_items': []}

    oneshot_digest._bind_typed_memory_rows(parsed, {'facts': [fact]})

    assert all(field not in parsed['events'][0]
               for field in ('date', 'time', 'end_time'))


def test_typed_memory_rebind_honors_explicit_null_stored_end_time():
    """An explicit stored null must not fall back to a legacy raw range."""
    import oneshot_digest

    fact = {
        'memory_ref': 'mem-null-end', 'kind': 'event',
        'item_id': 'null-end', 'revision': 1,
        'title': 'Morning meeting', 'date': '2026-12-20', 'time': '09:00',
        'end_time': None, 'child': 'Maya',
        'fields': {'end_time': '2026-12-20T11:00:00'}, 'source': {},
    }
    parsed = {'events': [{
        'title': 'Morning meeting', 'date': '2026-12-20',
        'time': '09:00', 'end_time': '2026-12-20T12:00:00',
        'source_kind': 'memory', '_memory_ref': 'mem-null-end',
        '_state_item_id': 'null-end', '_memory_revision': 1,
    }], 'action_items': []}

    oneshot_digest._bind_typed_memory_rows(parsed, {'facts': [fact]})

    assert 'end_time' not in parsed['events'][0]


def test_brief_gathered_memory_pages_bind_once_without_correction_or_duplicate(
        monkeypatch):
    """Full page union binds one stored item without an email correction call."""
    import oneshot_digest
    from unittest.mock import MagicMock

    action = {
        'memory_ref': 'mem-page-action', 'kind': 'action',
        'item_id': 'page-action', 'revision': 4,
        'title': 'RSVP for the meeting', 'date': None, 'child': 'Family',
        'fields': {'description': 'Stored instruction'},
        'source': {'source_id': 'mail-page',
                   'source_mailbox_user_id': 'mailbox-a',
                   'stored_receipt': {
                       'kind': 'action', 'item_id': 'page-action',
                       'task': 'RSVP for the meeting', 'deadline': '',
                       'description': 'Stored instruction',
                       'source_kind': 'email', 'source_ref': 'gmail-page',
                       'source_quote': 'Please RSVP for the meeting.',
                       'source_evidence': {},
                       'source_email_id': 'mail-page',
                       'source_mailbox_user_id': 'mailbox-a',
                   }},
    }
    facts = [action]
    for index in range(24):
        facts.append({
            'memory_ref': f'mem-page-{index}', 'kind': 'context',
            'item_id': f'context-{index}', 'revision': 1,
            'title': f'Context {index}', 'date': None, 'child': 'Family',
            'fields': {'description': f'Context detail {index}'},
            'source': {},
        })
    snapshot = {
        'schema_version': 1, 'owner_id': 'u1', 'as_of': '2026-09-17',
        'facts': facts,
        'manifest': {'supplied_refs': [fact['memory_ref'] for fact in facts],
                     'eligible_refs': [fact['memory_ref'] for fact in facts]},
    }
    provider_calls = []
    response = MagicMock()

    def fake_create(*_args, **_kwargs):
        provider_calls.append(True)
        return response

    def fake_extract(_client, _model, _prompt, _resp, _user_id, _caller):
        deadline = '2026-09-22' if len(provider_calls) == 1 else '2026-09-26'
        return ({
            'summary': '', 'events': [], 'action_items': [{
                'task': 'RSVP for the meeting', 'deadline': deadline,
                'child': 'Jack', 'source_kind': 'memory',
                'memory_ref': 'mem-page-action', 'memory_revision': 4,
                'item_id': 'page-action',
            }],
            'memory_decisions': {
                'reviewed_refs': [fact['memory_ref'] for fact in facts],
                'mutations': [],
            },
        }, _resp)

    monkeypatch.setattr(oneshot_digest, '_messages_create', fake_create)
    monkeypatch.setattr(oneshot_digest, '_extract_json_or_nudge', fake_extract)
    monkeypatch.setattr(oneshot_digest, '_brief_chunk_workers', lambda: 1)

    result = oneshot_digest._brief_gathered(
        {'email': 'parent@example.com', 'timezone': 'America/New_York'},
        [{'name': 'Casey'}], [], '2026-09-17', object(), 'model', 'u1',
        one_brain=True, memory_snapshot=snapshot)

    actions = result['action_items']
    assert len(provider_calls) == 2
    assert len(actions) == 1
    assert actions[0]['_state_item_id'] == 'page-action'
    assert actions[0]['child'] == 'Family'
    assert 'deadline' not in actions[0]
    assert actions[0]['_memory_source_receipt']['source_quote'] == (
        'Please RSVP for the meeting.')


def test_persistence_verifier_rejects_missing_returned_id_even_with_same_title(
        tmp_path):
    db, owner = _memory_db(tmp_path)
    db.add_pending_event(
        event_id="stored-event",
        title="Same title",
        start_time="2026-09-15 16:00:00",
        child_name="Maya",
        source_email_id="mail-1",
        user_id=owner,
    )
    writer_row = {
        "title": "Same title",
        "date": "2026-09-15",
        "time": "4:00 PM",
        "child": "Maya",
        "gmail_id": "mail-1",
    }

    assert _persisted_writer_row_if_exact(
        db, None, "stored-event", writer_row, "event") is None
    assert _persisted_writer_row_if_exact(
        db, "", "other-proposal", writer_row, "event") is None


@pytest.mark.parametrize("field, value", [
    ("time", "5:00 PM"),
    ("child", "Other child"),
    ("gmail_id", "mail-other"),
    ("source_email_id", "mail-other"),
    ("confirmed", 1),
])
def test_persistence_verifier_rejects_correct_id_with_wrong_identity_metadata(
        tmp_path, field, value):
    db, owner = _memory_db(tmp_path)
    db.add_pending_event(
        event_id="stored-event",
        title="Same title",
        start_time="2026-09-15 16:00:00",
        child_name="Maya",
        source_email_id="mail-1",
        user_id=owner,
    )
    writer_row = {
        "title": "Same title",
        "date": "2026-09-15",
        "time": "4:00 PM",
        "child": "Maya",
        "gmail_id": "mail-1",
        "source_email_id": "mail-1",
        "confirmed": 0,
    }
    writer_row[field] = value

    assert _persisted_writer_row_if_exact(
        db, "stored-event", "new-proposal", writer_row, "event") is None


def test_stored_memory_source_is_unmeasured_not_rejected_as_not_current():
    parsed = {"events": [{
        "title": "Old stored event",
        "source_kind": "memory",
        "source_ref": "stored-source-ref",
        "source_email_id": "old-mail",
        "source_quote": "The old source says Tuesday.",
        "_stored_memory_identity": True,
    }], "action_items": []}
    current_sources = [_source("new-mail", "A new unrelated message.")]

    coverage = _source_coverage(parsed, current_sources)

    assert coverage["status"] == "unmeasured"
    assert coverage["missing"] == []
    assert coverage["unmeasured"] == [{
        "kind": "event",
        "source_id": "old-mail",
        "reason": "stored_source_not_in_current_input",
    }]


@pytest.mark.parametrize("case, extra", [
    ("serialized_magic_without_receipt", {
        "_source_quote_proof": "verified-source-quote",
        "_source_binding_ref": "forged-binding-ref",
        "_source_quote_proof_source": [
            "mail-1", "School update", "School Office", "mailbox-a",
        ],
    }),
    ("fabricated_binding_ref", {
        "source_ref": "fabricated-server-ref",
        "_source_binding_ref": "fabricated-server-ref",
    }),
    ("matching_identity_without_marker", {
        "source_ref": "matching-ref",
        "_source_binding_ref": "matching-ref",
        "_source_quote_proof_source": [
            "mail-1", "School update", "School Office", "mailbox-a",
        ],
    }),
    ("matching_quote_without_proof", {
        "source_ref": "matching-ref",
    }),
])
def test_current_source_metadata_without_trusted_receipt_is_not_complete(
        case, extra):
    source = _source()
    source.update({"sender": "School Office"})
    row = {
        "title": "Soccer practice",
        "source_kind": "email",
        "source_ref": "model-claimed-ref",
        "source_email_id": "mail-1",
        "gmail_id": "mail-1",
        "source_subject": "School update",
        "source_sender": "School Office",
        "source_mailbox_user_id": "mailbox-a",
        "source_quote": source["body"],
    }
    row.update(extra)

    coverage = _source_coverage(
        {"events": [row], "action_items": []}, [source])

    assert coverage["status"] in {"incomplete", "unmeasured"}, case
    assert coverage["status"] != "complete", case
    assert coverage["missing"] or coverage["unmeasured"], case


def test_published_preset_calendar_row_is_authoritative_without_gmail_source():
    import school_calendar

    parsed = school_calendar.merge_published_school_days(
        {"events": [], "action_items": []},
        [{"name": "Maya", "school": "ECFS"}], "2026-08-23")
    assert any("Yom Kippur" in event["title"]
               for event in parsed["events"])

    coverage = _source_coverage(parsed, [])

    assert coverage == {
        "status": "complete", "missing": [], "unmeasured": [],
        "row_count": 3,
    }


def test_published_preset_calendar_row_accepts_generated_multi_child_label():
    import school_calendar

    parsed = school_calendar.merge_published_school_days(
        {"events": [], "action_items": []},
        [{"name": "Jack", "school": "ECFS"},
         {"name": "Lucie", "school": "ECFS"}], "2026-08-23")
    row = next(event for event in parsed["events"]
               if "Yom Kippur" in event["title"])
    # This is the actual multi-child shape emitted by the replay artifact.
    row["child"] = "Jack,Lucie"

    coverage = _source_coverage(parsed, [])

    assert coverage["status"] == "complete"
    assert coverage["missing"] == []


def test_email_proven_school_calendar_closure_keeps_source_coverage_complete():
    source = _source(body="Yom Kippur; school closed Monday 9/21.")
    row = {
        "title": "ECFS: Yom Kippur (school closed)",
        "date": "2026-09-21",
        "time": "",
        "child": "Jack,Lucie",
        "description": "No school; all-school closure.",
        "source": "school_calendar",
        "_school_calendar": True,
        "_school_calendar_kind": "no_school",
        "_school_calendar_key": "ethical-culture-fieldston",
        "_school_calendar_children": ["Jack", "Lucie"],
        "source_kind": "email",
        "source_ref": "email-ref",
        "gmail_id": "mail-1",
        "source_email_id": "mail-1",
        "source_subject": source["subject"],
        "source_sender": "School Office",
        "source_mailbox_user_id": "mailbox-a",
        "source_quote": "school closed Monday 9/21",
        "_source_binding_ref": "email-ref",
        "_source_quote_proof": _SOURCE_QUOTE_PROOF,
        "_source_quote_proof_source": (
            "mail-1", source["subject"], "School Office", "mailbox-a"),
    }

    coverage = _source_coverage(
        {"events": [row], "action_items": []}, [source])

    assert coverage == {
        "status": "complete", "missing": [], "unmeasured": [],
        "row_count": 1,
    }


def test_school_calendar_marker_without_preset_or_email_proof_stays_invalid():
    row = {
        "title": "Invented school closure",
        "date": "2026-09-21",
        "time": "",
        "child": "Jack,Lucie",
        "description": "No school; all-school closure.",
        "source": "school_calendar",
        "_school_calendar": True,
        "_school_calendar_kind": "no_school",
        "_school_calendar_key": "ethical-culture-fieldston",
        "_school_calendar_children": ["Jack", "Lucie"],
    }

    coverage = _source_coverage(
        {"events": [row], "action_items": []}, [])

    assert coverage["status"] == "incomplete"
    assert coverage["missing"] == [{
        "kind": "event", "source_id": "",
        "reason": "invalid_school_calendar_provenance",
    }]


def test_altered_preset_calendar_row_is_held_without_gmail_source():
    import school_calendar

    parsed = school_calendar.merge_published_school_days(
        {"events": [], "action_items": []},
        [{"name": "Maya", "school": "ECFS"}], "2026-08-23")
    row = next(event for event in parsed["events"]
               if "Yom Kippur" in event["title"])
    row["date"] = "2026-09-22"

    coverage = _source_coverage(parsed, [])

    assert coverage["status"] == "incomplete"
    assert coverage["missing"] == [{
        "kind": "event",
        "source_id": "",
        "reason": "invalid_school_calendar_provenance",
    }]



@pytest.mark.parametrize(("field", "value"), [
    ("title", "Invented closure"),
    ("end_date", "2026-09-22"),
    ("description", "Invented description"),
    ("location", "Invented school"),
    ("child", "Other child"),
    ("time", "9:00 AM"),
    ("gmail_id", "forged-mail"),
])
def test_calendar_provenance_holds_visible_or_authority_mutations(field, value):
    import school_calendar

    parsed = school_calendar.merge_published_school_days(
        {"events": [], "action_items": []},
        [{"name": "Maya", "school": "ECFS"}], "2026-08-23")
    row = next(event for event in parsed["events"]
               if "Yom Kippur" in event["title"])
    row[field] = value

    coverage = _source_coverage(parsed, [])

    assert coverage["status"] == "incomplete"
    assert any(item["reason"] == "invalid_school_calendar_provenance"
               for item in coverage["missing"])


def test_calendar_authority_does_not_bypass_action_item_source_gate():
    import school_calendar

    parsed = school_calendar.merge_published_school_days(
        {"events": [], "action_items": []},
        [{"name": "Maya", "school": "ECFS"}], "2026-08-23")
    row = next(event for event in parsed["events"]
               if "Yom Kippur" in event["title"])
    parsed["events"] = []
    parsed["action_items"] = [dict(row, task=row["title"])]

    coverage = _source_coverage(parsed, [])

    assert coverage["status"] == "incomplete"
    assert coverage["missing"][0]["reason"] == "invalid_school_calendar_provenance"


def test_calendar_provenance_rejects_conflicting_calendar_keys():
    import school_calendar

    parsed = school_calendar.merge_published_school_days(
        {"events": [], "action_items": []},
        [{"name": "Maya", "school": "ECFS"}], "2026-08-23")
    row = next(event for event in parsed["events"]
               if "Yom Kippur" in event["title"])
    row["school_calendar_key"] = "another-school"

    coverage = _source_coverage(parsed, [])

    assert coverage["status"] == "incomplete"
    assert any(item["reason"] == "invalid_school_calendar_provenance"
               for item in coverage["missing"])

def test_replay_marks_html_text_accounting_mismatch_incomplete(
        tmp_path, monkeypatch):
    import oneshot_digest

    original_render = oneshot_digest.render_oneshot_artifact

    def broken_render(*args, **kwargs):
        artifact = original_render(*args, **kwargs)
        accounting = dict(artifact["accounting"])
        accounting["visible_counts_coherent"] = False
        accounting["text_visible_row_count"] = None
        accounting.pop("visible_row_count", None)
        artifact["accounting"] = accounting
        return artifact

    monkeypatch.setattr(oneshot_digest, "render_oneshot_artifact", broken_render)
    root = _task_root("dailynest-replay-review-accounting")
    try:
        result = run_offline_replay(
            _fixture(_event_payload()), task_root=root, model="test-model",
            _portable_root=True)

        day = result["arms"]["baseline"]["days"]["2026-09-15"]
        assert day["complete"] is False
        assert "renderer_accounting" in day["incomplete_reasons"]
    finally:
        _cleanup_replay(root)


def test_failed_normal_route_does_not_persist_operational_rows(
        tmp_path, monkeypatch):
    import oneshot_digest

    original_run = oneshot_digest.run_oneshot_digest

    def fail_memory_normal(*args, **kwargs):
        if kwargs.get("caller_prefix") == "offline-replay.memory.normal":
            return {"error": "injected normal route failure"}
        return original_run(*args, **kwargs)

    monkeypatch.setattr(oneshot_digest, "run_oneshot_digest", fail_memory_normal)
    root = _task_root("dailynest-replay-review-normal-failure")
    try:
        result = run_offline_replay(
            _fixture(_event_payload()), task_root=root, model="test-model",
            _portable_root=True)

        day = result["arms"]["memory"]["days"]["2026-09-15"]
        assert day["evidence"]["normal_route"]["status"] == "failed"
        assert day["persistence"]["attempted"] is False
        assert day["persistence"]["after"]["counts"] == {
            "pending_events": 0,
            "action_items": 0,
            "digest_history": 0,
        }
        assert day["complete"] is False
        assert "normal_parsed_route" in day["incomplete_reasons"]
    finally:
        _cleanup_replay(root)
