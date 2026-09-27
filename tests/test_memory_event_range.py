import hashlib

from bs4 import BeautifulSoup

import oneshot_digest as od
import oneshot_source_binding as sb
import briefing_memory


def test_memory_grouped_event_schema_requires_lossless_end_time():
    prompt = od.build_oneshot_prompt(
        {'display_name': 'Synthetic Parent', 'email': 'parent@example.com'},
        [{'name': 'Casey', 'school': 'Synthetic School', 'grade': '2nd'}],
        [{'gmail_id': 'synthetic-mail-1', 'sender': 'Synthetic School',
          'subject': 'Synthetic schedule', 'body':
          'Synthetic meeting is September 16 from 6:00 PM to 8:00 PM.'}],
        '2026-09-16',
        one_brain_override=True,
        memory_snapshot={'facts': [], '_memory_index': [],
                         'manifest': {'page_index': 0, 'page_count': 1}},
    )

    grouped_start = prompt.index('"source_groups"')
    grouped_end = prompt.index('"action_items"', grouped_start)
    grouped_event_schema = prompt[grouped_start:grouped_end]
    assert '"end_time": "full ISO date/time or null"' in grouped_event_schema
    assert 'copy the complete supplied start\n   and end range' in prompt
    ordinary = od.build_oneshot_prompt(
        {'display_name': 'Synthetic Parent', 'email': 'parent@example.com'},
        [{'name': 'Casey', 'school': 'Synthetic School', 'grade': '2nd'}],
        [], '2026-09-16', one_brain_override=True)
    assert 'copy the complete supplied' not in ordinary
    assert hashlib.sha256(ordinary.encode()).hexdigest() == (
        'c3d9a72c0c206ebc68fbd30db76876cb96c928232827958f339264d6bf91b33f')


def test_grouped_memory_event_range_survives_binding_persistence_and_render(
        temp_db):
    user_id = temp_db.create_user('parent@example.com', 'synthetic-parent')
    emails = [{
        'gmail_id': 'synthetic-mail-1',
        'sender': 'Synthetic School <school@example.org>',
        'subject': 'Synthetic schedule',
        'body': 'Synthetic meeting is December 16 from 6:00 PM to 8:00 PM.',
    }]
    registry = sb.build_registry(
        emails, 'parent@example.com', mailbox_user_id='synthetic-parent')
    grouped = {
        'events': [], 'action_items': [], 'source_groups': [{
            'source_ref': registry.entries[0].source_ref,
            'events': [{
                'title': 'Synthetic meeting', 'date': '2026-12-16',
                'time': '6:00 PM', 'end_time': '2026-12-16T20:00:00',
                'child': 'Unknown', 'location': 'Synthetic School',
                'description': 'Synthetic schedule',
                'source_evidence': {
                    'identity': 'Synthetic meeting',
                    'date': 'December 16',
                    'time': '6:00 PM to 8:00 PM',
                },
                'source_quote': 'Synthetic meeting is December 16 from 6:00 PM to 8:00 PM.',
            }],
            'action_items': [],
        }],
    }
    parsed = od._normalize_parsed(
        sb.expand_source_groups(grouped), [{'name': 'Casey'}], one_brain=True)
    sb.bind_parsed_rows(parsed, registry, require_groups=True)
    assert parsed['events'][0]['_source_binding_ref'] == registry.entries[0].source_ref
    assert parsed['events'][0]['source_email_id'] == 'synthetic-mail-1'
    assert parsed['events'][0]['_source_archive_token']
    persisted = od.persist_one_brain_letter(
        temp_db, user_id, parsed, 'https://dailynest.io')
    stored = persisted['events'][0]
    assert stored['end_time'] == '2026-12-16T20:00:00'
    assert temp_db.get_pending_event(stored['event_id'])['end_time'] == (
        '2026-12-16T20:00:00')
    artifact = od.render_oneshot_artifact(temp_db, user_id, persisted)
    visible = BeautifulSoup(artifact['html'], 'html.parser').get_text(' ', strip=True)
    assert '6:00 PM to 8:00 PM' in visible
    assert persisted['events'][0]['event_id'] == stored['event_id']


def test_grouped_memory_event_without_end_time_does_not_invent_one(temp_db):
    user_id = temp_db.create_user('parent@example.com', 'synthetic-parent')
    emails = [{
        'gmail_id': 'synthetic-mail-2',
        'sender': 'Synthetic School <school@example.org>',
        'subject': 'Synthetic open event',
        'body': 'Synthetic open event is December 17 at 6:00 PM.',
    }]
    registry = sb.build_registry(
        emails, 'parent@example.com', mailbox_user_id='synthetic-parent')
    grouped = {
        'events': [], 'action_items': [], 'source_groups': [{
            'source_ref': registry.entries[0].source_ref,
            'events': [{
                'title': 'Synthetic open event', 'date': '2026-12-17',
                'time': '6:00 PM', 'child': 'Unknown',
                'source_evidence': {
                    'identity': 'Synthetic open event',
                    'date': 'December 17', 'time': '6:00 PM',
                },
                'source_quote': 'Synthetic open event is December 17 at 6:00 PM.',
            }],
            'action_items': [],
        }],
    }
    parsed = od._normalize_parsed(
        sb.expand_source_groups(grouped), [{'name': 'Casey'}], one_brain=True)
    assert 'end_time' not in parsed['events'][0]
    sb.bind_parsed_rows(parsed, registry, require_groups=True)
    assert parsed['events'][0]['_source_binding_ref'] == registry.entries[0].source_ref
    assert parsed['events'][0]['source_email_id'] == 'synthetic-mail-2'
    assert parsed['events'][0]['_source_archive_token']
    persisted = od.persist_one_brain_letter(
        temp_db, user_id, parsed, 'https://dailynest.io')
    assert 'end_time' not in persisted['events'][0]
    artifact = od.render_oneshot_artifact(temp_db, user_id, persisted)
    assert 'Synthetic open event' in artifact['html']
    assert '8:00 PM' not in artifact['html']


def test_memory_event_end_time_survives_real_day_two_memory_rebind(
        temp_db):
    user_id = temp_db.create_user('parent@example.com', 'synthetic-parent')
    day_one = {
        'events': [{
            'title': 'Synthetic remembered event', 'date': '2026-12-20',
            'time': '6:00 PM', 'end_time': '2026-12-20T20:00:00',
            'child': 'Unknown', 'location': 'Synthetic School',
            'description': 'Remembered schedule', 'source_kind': 'memory',
        }],
        'action_items': [],
    }
    persisted = od.persist_one_brain_letter(
        temp_db, user_id, day_one, 'https://dailynest.io')
    stored = persisted['events'][0]
    assert stored['end_time'] == '2026-12-20T20:00:00'

    with temp_db._connection() as conn:
        snapshot = briefing_memory.read_memory_snapshot(
            conn, user_id, '2026-12-19')
    fact = next(f for f in snapshot['facts']
                if f.get('item_id') == stored['event_id'])
    day_two = od._normalize_parsed({
        'events': [{
            'title': fact['title'], 'date': fact['date'], 'time': fact['time'],
            'child': fact['child'], 'source_kind': 'memory',
            'memory_ref': fact['memory_ref'],
            'memory_revision': fact['revision'], 'item_id': fact['item_id'],
        }],
        'action_items': [],
    }, [{'name': 'Casey'}], one_brain=True)
    od._bind_typed_memory_rows(day_two, snapshot)
    assert day_two['events'][0]['end_time'] == '2026-12-20T20:00:00'

    rebound = od.persist_one_brain_letter(
        temp_db, user_id, day_two, 'https://dailynest.io')
    assert rebound['events'][0]['end_time'] == '2026-12-20T20:00:00'
    assert temp_db.get_pending_event(stored['event_id'])['end_time'] == (
        '2026-12-20T20:00:00')
    visible = BeautifulSoup(
        od.render_oneshot_artifact(temp_db, user_id, rebound)['html'],
        'html.parser').get_text(' ', strip=True)
    assert '6:00 PM to 8:00 PM' in visible
