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
    prompts = _prompts(client)
    assert len(prompts) == 2
    assert 'Mattheo birthday party' in prompts[0]
    assert 'Mattheo birthday party' not in prompts[1]
    assert 'CONTINUATION CHUNK' in prompts[1]
    assert 'CONTINUATION CHUNK' not in prompts[0]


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
