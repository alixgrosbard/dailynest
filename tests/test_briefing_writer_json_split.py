import json

import pytest

import oneshot_digest


def _emails(count):
    return [
        {
            'gmail_id': f'g{i}',
            'subject': f'Mail {i}',
            'body': f'Body {i}',
            'sender': 'school@example.org',
            'date': '2026-09-13',
        }
        for i in range(count)
    ]


def _parsed(gmail_ids):
    return {
        '_one_brain_two_layer': True,
        'summary': '',
        'events': [],
        'action_items': [
            {
                'task': f'Read {gmail_id}',
                'child': 'Family',
                'gmail_id': gmail_id,
                'layer': 'worth_knowing',
            }
            for gmail_id in gmail_ids
        ],
    }


def test_malformed_chunk_splits_without_losing_sources_or_repeating_memory(
        monkeypatch):
    calls = []
    remember = 'REMEMBER THIS ONCE'

    def fake_chunk(_user, _children, emails, *_args, **kwargs):
        ids = [email['gmail_id'] for email in emails]
        calls.append((ids, kwargs.get('remember_block')))
        if len(emails) == 4:
            raise json.JSONDecodeError('bad writer JSON', 'x', 0)
        return _parsed(ids)

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', fake_chunk)
    monkeypatch.setenv('ONESHOT_BRIEF_CHUNK_WORKERS', '1')

    parsed = oneshot_digest._brief_gathered(
        {'email': 'parent@example.org'}, [{'name': 'Kid'}], _emails(4),
        '2026-09-13', object(), 'writer-model', 'u1',
        remember_block=remember, caller='test.writer', one_brain=True,
        chunk_size=4, require_all=True)

    assert calls == [
        (['g0', 'g1', 'g2', 'g3'], remember),
        (['g0', 'g1'], remember),
        (['g2', 'g3'], oneshot_digest._CHUNK_TAIL_REMEMBER),
    ]
    assert [row['gmail_id'] for row in parsed['action_items']] == [
        'g0', 'g1', 'g2', 'g3']


def test_failed_children_are_not_split_again_and_fail_closed(
        monkeypatch):
    sizes = []

    def malformed(_user, _children, emails, *_args, **_kwargs):
        sizes.append(len(emails))
        raise json.JSONDecodeError('still malformed', 'x', 0)

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', malformed)
    monkeypatch.setenv('ONESHOT_BRIEF_CHUNK_WORKERS', '1')

    with pytest.raises(ValueError, match='chunk 1 failed'):
        oneshot_digest._brief_gathered(
            {'email': 'parent@example.org'}, [], _emails(4),
            '2026-09-13', object(), 'writer-model', 'u1',
            caller='test.writer', one_brain=True, chunk_size=4,
            require_all=True)

    assert sizes == [4, 2]


def test_timeout_splits_once_and_preserves_source_bodies(monkeypatch):
    class APITimeoutError(Exception):
        pass

    calls = []

    def fake_chunk(_user, _children, emails, *_args, **_kwargs):
        calls.append([(email['gmail_id'], email['body']) for email in emails])
        if len(emails) == 4:
            raise APITimeoutError('writer timed out')
        return _parsed([email['gmail_id'] for email in emails])

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', fake_chunk)
    parsed = oneshot_digest._brief_gathered(
        {'email': 'parent@example.org'}, [], _emails(4), '2026-09-13',
        object(), 'writer-model', 'u1', caller='test.writer', one_brain=True,
        chunk_size=4, require_all=True)

    assert calls == [
        [('g0', 'Body 0'), ('g1', 'Body 1'),
         ('g2', 'Body 2'), ('g3', 'Body 3')],
        [('g0', 'Body 0'), ('g1', 'Body 1')],
        [('g2', 'Body 2'), ('g3', 'Body 3')],
    ]
    assert [row['gmail_id'] for row in parsed['action_items']] == [
        'g0', 'g1', 'g2', 'g3']


def test_split_chunks_are_flattened_into_one_editorial_union(monkeypatch):
    union_inputs = []

    class Checkpoint:
        def load(self, *_args):
            return None

        def save(self, *_args):
            pass

    checkpoint = Checkpoint()

    def fake_chunk(_user, _children, emails, *_args, **kwargs):
        ids = [email['gmail_id'] for email in emails]
        assert kwargs['checkpoint_context'] is checkpoint
        if len(emails) == 4:
            raise json.JSONDecodeError('bad writer JSON', 'x', 0)
        return {
            'events': [], 'action_items': [],
            '_state_updates': [{'source': ids[0]}],
            'already_handled': [{'source_email_id': ids[-1]}],
        }

    def fake_union(chunks, **_kwargs):
        union_inputs.append(chunks)
        return {'events': [], 'action_items': [], 'single_union': True}

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', fake_chunk)
    monkeypatch.setattr(oneshot_digest, '_union_parsed', fake_union)

    parsed = oneshot_digest._brief_gathered(
        {'email': 'parent@example.org'}, [], _emails(4), '2026-09-13',
        object(), 'writer-model', 'u1', caller='test.writer', one_brain=True,
        chunk_size=4, require_all=True, checkpoint_context=checkpoint)

    assert parsed['single_union'] is True
    assert len(union_inputs) == 1
    assert [chunk['_state_updates'] for chunk in union_inputs[0]] == [
        [{'source': 'g0'}], [{'source': 'g2'}]]
    assert [chunk['already_handled'] for chunk in union_inputs[0]] == [
        [{'source_email_id': 'g1'}], [{'source_email_id': 'g3'}]]


def test_failed_right_child_emits_no_left_partial(monkeypatch):
    calls = []
    unions = []

    def fake_chunk(_user, _children, emails, *_args, **_kwargs):
        ids = [email['gmail_id'] for email in emails]
        calls.append(ids)
        if len(emails) == 4 or ids == ['g2', 'g3']:
            raise json.JSONDecodeError('bad writer JSON', 'x', 0)
        return _parsed(ids)

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', fake_chunk)
    monkeypatch.setattr(
        oneshot_digest, '_union_parsed',
        lambda chunks, **kwargs: unions.append(chunks) or _parsed([]))

    with pytest.raises(ValueError, match='chunk 1 failed'):
        oneshot_digest._brief_gathered(
            {'email': 'parent@example.org'}, [], _emails(4), '2026-09-13',
            object(), 'writer-model', 'u1', caller='test.writer',
            one_brain=True, chunk_size=4, require_all=True)

    assert calls == [['g0', 'g1', 'g2', 'g3'], ['g0', 'g1'], ['g2', 'g3']]
    assert unions == []


def test_none_recovery_child_fails_closed_without_union(monkeypatch):
    calls = []
    unions = []

    def fake_chunk(_user, _children, emails, *_args, **_kwargs):
        ids = [email['gmail_id'] for email in emails]
        calls.append(ids)
        if len(emails) == 4:
            raise json.JSONDecodeError('bad writer JSON', 'x', 0)
        if ids == ['g0', 'g1']:
            return None
        return _parsed(ids)

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', fake_chunk)
    monkeypatch.setattr(
        oneshot_digest, '_union_parsed',
        lambda chunks, **kwargs: unions.append(chunks) or _parsed([]))

    with pytest.raises(ValueError, match='chunk 1 failed'):
        oneshot_digest._brief_gathered(
            {'email': 'parent@example.org'}, [], _emails(4), '2026-09-13',
            object(), 'writer-model', 'u1', caller='test.writer',
            one_brain=True, chunk_size=4, require_all=True)

    assert calls == [['g0', 'g1', 'g2', 'g3'], ['g0', 'g1'], ['g2', 'g3']]
    assert unions == []


def test_ordinary_none_chunk_keeps_existing_empty_result(monkeypatch):
    monkeypatch.setattr(oneshot_digest, '_brief_chunk', lambda *a, **k: None)

    parsed = oneshot_digest._brief_gathered(
        {'email': 'parent@example.org'}, [], _emails(2), '2026-09-13',
        object(), 'writer-model', 'u1', caller='test.writer', one_brain=True,
        chunk_size=2, require_all=True)

    assert parsed is None


def test_successful_sibling_chunk_is_not_rerun(monkeypatch):
    calls = []

    def fake_chunk(_user, _children, emails, *_args, **_kwargs):
        ids = [email['gmail_id'] for email in emails]
        calls.append(ids)
        if ids == ['g4', 'g5', 'g6', 'g7']:
            raise json.JSONDecodeError('bad writer JSON', 'x', 0)
        return _parsed(ids)

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', fake_chunk)
    monkeypatch.setenv('ONESHOT_BRIEF_CHUNK_WORKERS', '1')

    oneshot_digest._brief_gathered(
        {'email': 'parent@example.org'}, [], _emails(8), '2026-09-13',
        object(), 'writer-model', 'u1', caller='test.writer', one_brain=True,
        chunk_size=4, require_all=True)

    assert calls == [
        ['g0', 'g1', 'g2', 'g3'],
        ['g4', 'g5', 'g6', 'g7'],
        ['g4', 'g5'], ['g6', 'g7'],
    ]


@pytest.mark.parametrize('error_type', [
    ValueError,
    type('RateLimitError', (Exception,), {}),
    type('AuthenticationError', (Exception,), {}),
])
def test_other_errors_do_not_trigger_chunk_splitting(monkeypatch, error_type):
    sizes = []

    def invalid(_user, _children, emails, *_args, **_kwargs):
        sizes.append(len(emails))
        raise error_type('not a split-recoverable writer failure')

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', invalid)
    monkeypatch.setenv('ONESHOT_BRIEF_CHUNK_WORKERS', '1')

    with pytest.raises(ValueError, match='chunk 1 failed'):
        oneshot_digest._brief_gathered(
            {'email': 'parent@example.org'}, [], _emails(4),
            '2026-09-13', object(), 'writer-model', 'u1',
            caller='test.writer', one_brain=True, chunk_size=4,
            require_all=True)

    assert sizes == [4]
