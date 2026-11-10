"""A writer reply cut off at the output cap must not silently lose rows.

`_salvage_json` closes a reply that was cut off mid-JSON, so whatever the
model had not yet written is gone without a trace. `_brief_gathered` now
re-asks a cut-off chunk once, as two halves; `_brief_daily` and the half
replies only record it.
"""
import json
import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest as od  # noqa: E402

KIDS = [{'name': 'Lucie', 'school': 'PS 87'}, {'name': 'Jack'}]
USER = {'email': 'x@example.com', 'name': 'X', 'display_name': 'X'}


def _em(i):
    return {'gmail_id': f'g{i}', 'subject': f'School news {i}',
            'sender': 'office@school.org', 'date': '2026-10-01',
            'body': 'word ' * 40}


def _reply(text, stop_reason):
    block = MagicMock()
    block.text = text
    r = MagicMock()
    r.content = [block]
    r.stop_reason = stop_reason
    r.usage.input_tokens = 1
    r.usage.output_tokens = 1
    return r


def _full(events):
    return json.dumps({'summary': '', 'events': events, 'action_items': []})


def _cut(events):
    # Exactly what a max_tokens cut looks like: valid so far, no closing.
    text = _full(events)
    return text[:-len('], "action_items": []}') - 1]


def _ev(title, day):
    return {'title': title, 'date': day}


def _gather(client, emails):
    return od._brief_gathered(
        USER, KIDS, emails, '2026-10-04', client, 'm', 'u1', caller='t',
        one_brain=False, chunk_size=40, require_all=True)


def test_cut_off_chunk_is_asked_again_as_two_halves():
    client = MagicMock()
    client.messages.create.side_effect = [
        _reply(_cut([_ev('Picture day', '2026-10-10')]), 'max_tokens'),
        _reply(_full([_ev('Picture day', '2026-10-10')]), 'end_turn'),
        _reply(_full([_ev('Book fair', '2026-10-12')]), 'end_turn'),
    ]
    parsed = _gather(client, [_em(i) for i in range(4)])
    assert client.messages.create.call_count == 3
    assert sorted(e['title'] for e in parsed['events']) == [
        'Book fair', 'Picture day']
    plan = parsed['_writer_plan']
    assert plan['reply_cut'] == 0 and plan['reply_cut_split'] == 1
    assert '_reply_cut' not in parsed


def test_a_half_cut_off_again_is_accepted_and_recorded():
    client = MagicMock()
    client.messages.create.side_effect = [
        _reply(_cut([_ev('Picture day', '2026-10-10')]), 'max_tokens'),
        _reply(_cut([_ev('Picture day', '2026-10-10')]), 'max_tokens'),
        _reply(_full([_ev('Book fair', '2026-10-12')]), 'end_turn'),
    ]
    parsed = _gather(client, [_em(i) for i in range(4)])
    assert client.messages.create.call_count == 3
    plan = parsed['_writer_plan']
    assert plan['reply_cut'] == 1 and plan['reply_cut_split'] == 1
    assert parsed['_reply_cut'] == 1
    assert sorted(e['title'] for e in parsed['events']) == [
        'Book fair', 'Picture day']


def test_missing_final_brace_with_a_normal_ending_is_not_re_asked():
    client = MagicMock()
    client.messages.create.side_effect = [
        _reply(_cut([_ev('Picture day', '2026-10-10')]), 'end_turn'),
    ]
    parsed = _gather(client, [_em(i) for i in range(4)])
    assert client.messages.create.call_count == 1
    assert 'reply_cut' not in parsed.get('_writer_plan', {})
    assert '_reply_cut' not in parsed


def test_one_email_chunk_cut_off_is_accepted():
    client = MagicMock()
    client.messages.create.side_effect = [
        _reply(_cut([_ev('Picture day', '2026-10-10')]), 'max_tokens'),
    ]
    parsed = _gather(client, [_em(0)])
    assert client.messages.create.call_count == 1
    assert parsed['_writer_plan']['reply_cut'] == 1
    assert parsed['_writer_plan']['reply_cut_split'] == 0


def test_no_cut_off_leaves_the_plan_exactly_as_before():
    client = MagicMock()
    client.messages.create.side_effect = [
        _reply(_full([_ev('Picture day', '2026-10-10')]), 'end_turn')]
    parsed = _gather(client, [_em(i) for i in range(4)])
    plan = parsed['_writer_plan']
    assert 'reply_cut' not in plan and 'reply_cut_split' not in plan
    assert '_reply_cut' not in parsed


def test_daily_brief_records_a_cut_off_but_does_not_re_ask():
    client = MagicMock()
    client.messages.create.side_effect = [
        _reply(_cut([_ev('Picture day', '2026-10-10')]), 'max_tokens')]
    parsed, _r, _d, used = od._brief_daily(
        USER, KIDS, [_em(i) for i in range(3)], '2026-10-04', client, 'm',
        'u1', '', 'test.brief', one_brain=False)
    assert client.messages.create.call_count == 1
    assert parsed['_reply_cut'] is True
    assert parsed['_writer_plan']['reply_cut'] == 1
    assert [e['title'] for e in parsed['events']] == ['Picture day']


def test_daily_brief_normal_reply_has_no_marker():
    client = MagicMock()
    client.messages.create.side_effect = [
        _reply(_full([_ev('Picture day', '2026-10-10')]), 'end_turn')]
    parsed, *_ = od._brief_daily(
        USER, KIDS, [_em(0)], '2026-10-04', client, 'm', 'u1', '',
        'test.brief', one_brain=False)
    assert '_reply_cut' not in parsed
    assert 'reply_cut' not in (parsed.get('_writer_plan') or {})
