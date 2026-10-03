"""A chunked brief carries the family's memory ONCE (Alix, delivered
2026-09-02 07:01 ET: a 71-email day split into two chunks emitted every
remembered row twice, paraphrased, and the letter had twins of nearly
everything)."""
import json
import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest


def _resp(text):
    block = MagicMock()
    block.text = text
    r = MagicMock()
    r.content = [block]
    r.usage.input_tokens = 1
    r.usage.output_tokens = 1
    return r


EMPTY = json.dumps({'summary': '', 'events': [], 'action_items': []})


def _emails(n):
    return [{'gmail_id': f'g{i}', 'subject': f'Mail {i}', 'body': 'hi',
             'sender': 'x@example.com', 'date': '2026-09-01'}
            for i in range(n)]


def _prompts(client):
    out = []
    for call in client.messages.create.call_args_list:
        kw = call.kwargs or call[1]
        out.append(json.dumps(kw.get('messages') or kw))
    return out


def test_only_the_first_chunk_carries_the_remember_block():
    client = MagicMock()
    client.messages.create.side_effect = [_resp(EMPTY), _resp(EMPTY)]
    user = {'email': 'alix@example.com', 'name': 'Alix'}
    kids = [{'name': 'Jack'}, {'name': 'Lucie'}]
    remember = 'STORED ROWS (carry these):\n- Mattheo birthday party Sep 12\n\n'
    oneshot_digest._brief_gathered(
        user, kids, _emails(5), '2026-09-02', client, 'm', 'u1',
        remember_block=remember, caller='t', one_brain=True,
        chunk_size=3, require_all=True, )
    # Chunks run in parallel threads, so call order is not chunk order.
    prompts = _prompts(client)
    assert len(prompts) == 2
    first = [p for p in prompts if 'Mattheo birthday party' in p]
    tail = [p for p in prompts if 'Mattheo birthday party' not in p]
    assert len(first) == 1 and len(tail) == 1
    assert 'CONTINUATION CHUNK' in tail[0]
    assert 'CONTINUATION CHUNK' not in first[0]


def test_single_chunk_keeps_the_remember_block_unchanged():
    client = MagicMock()
    client.messages.create.side_effect = [_resp(EMPTY)]
    user = {'email': 'alix@example.com', 'name': 'Alix'}
    remember = 'STORED ROWS (carry these):\n- Chess lessons begin\n\n'
    oneshot_digest._brief_gathered(
        user, [{'name': 'Jack'}], _emails(2), '2026-09-02', client, 'm',
        'u1', remember_block=remember, caller='t', one_brain=True,
        chunk_size=40)
    prompts = _prompts(client)
    assert len(prompts) == 1
    assert 'Chess lessons begin' in prompts[0]
    assert 'CONTINUATION CHUNK' not in prompts[0]


def _row(title, date, child, gid, desc='', time=''):
    return {'title': title, 'date': date, 'child': child, 'gmail_id': gid,
            'description': desc, 'time': time, 'layer': 'worth_knowing'}


def test_same_fact_from_two_emails_is_one_row():
    """Alix 2026-09-02: an invitation and a reminder, or two chunks
    re-emitting a remembered row, are one fact: same title (dash and
    article aside), same day, same kid, same time."""
    kids = [{'name': 'Jack'}, {'name': 'Lucie'}]
    parsed = {'events': [
        _row('Ethical Culture Fieldston School: Pre-K Transition, Group A (8:45–10:00 AM)',
             '2026-09-10', 'Lucie', 'g1', desc='Lucie is in Group A; no lunch.'),
        _row('Ethical Culture Fieldston School: Pre-K Transition, Group A (8:45-10:00 AM)',
             '2026-09-10', 'Lucie', 'g2', desc='Group A, shortened day.'),
        _row("Mattheo's 8th Birthday Party", '2026-09-12', 'Jack', 'g3',
             desc='Trapeze party.', time='12:00'),
        _row("Mattheo's 8th Birthday Party", '2026-09-12', 'Jack', 'g4',
             desc='Flying trapeze and trampoline party; one adult per child.',
             time='12:00'),
        # different kid: two facts
        _row('Soccer practice', '2026-09-12', 'Jack', 'g5'),
        _row('Soccer practice', '2026-09-12', 'Lucie', 'g6'),
        # different day: two facts
        _row('Chess lessons begin', '2026-09-10', 'Jack', 'g7'),
        _row('Chess lessons begin', '2026-09-17', 'Jack', 'g8'),
        # different words: two facts (not fuzzy)
        _row('Return the medical form', '2026-09-11', 'Jack', 'g9'),
        _row('Return the permission form', '2026-09-11', 'Jack', 'g10'),
    ], 'action_items': [
        {'task': "Reply to Anne about the 7-year-old boys' league",
         'deadline': None, 'child': '', 'gmail_id': 'a1', 'layer': 'must_know'},
        {'task': "Reply to Anne about the 7-year-old boys' league",
         'deadline': None, 'child': 'Family', 'gmail_id': 'a2',
         'layer': 'worth_knowing'},
    ]}
    out = oneshot_digest.finalize_one_brain_letter(parsed, kids,
                                                   today_iso='2026-09-02')
    titles = [e['title'] for e in out['events']]
    assert sum('Pre-K Transition, Group A' in t for t in titles) == 1
    assert titles.count("Mattheo's 8th Birthday Party") == 1
    party = next(e for e in out['events'] if e['title'].startswith('Mattheo'))
    assert 'one adult per child' in party['description']
    assert titles.count('Soccer practice') == 2
    assert titles.count('Chess lessons begin') == 2
    assert 'Return the medical form' in titles
    assert 'Return the permission form' in titles
    tasks = [a['task'] for a in out['action_items']]
    assert len(tasks) == 1
    assert out['action_items'][0]['_editorial_layer'] == 'must_know'
