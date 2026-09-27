"""Tests for the standalone Digest 2.0 submitted-content path."""

import os
import sys
import json

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import submitted_extract as se
# ---------------------------------------------------------------------------
# Fake model client — no network, records every messages.create call.
# ---------------------------------------------------------------------------

class _FakeBlock:
    def __init__(self, text=None, type_='text'):
        self.type = type_
        self.text = text


class _FakeResponse:
    def __init__(self, text, stop_reason='end_turn', thinking_first=False):
        blocks = []
        if thinking_first:
            blocks.append(_FakeBlock(type_='thinking'))
        blocks.append(_FakeBlock(text=text, type_='text'))
        self.content = blocks
        self.stop_reason = stop_reason


class _FakeMessages:
    """texts/stop_reasons may be a single value (repeated for every call)
    or a list (one per call, the last value repeats past the end)."""

    def __init__(self, texts, stop_reasons=None, thinking_first=False):
        self._texts = list(texts) if isinstance(texts, (list, tuple)) else [texts]
        if stop_reasons is None:
            stop_reasons = ['end_turn']
        self._stop_reasons = (list(stop_reasons)
                              if isinstance(stop_reasons, (list, tuple))
                              else [stop_reasons])
        self._thinking_first = thinking_first
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        i = len(self.calls) - 1
        text = self._texts[min(i, len(self._texts) - 1)]
        stop = self._stop_reasons[min(i, len(self._stop_reasons) - 1)]
        return _FakeResponse(text, stop, thinking_first=self._thinking_first)


class _FakeClient:
    def __init__(self, texts, stop_reasons=None, thinking_first=False):
        self.messages = _FakeMessages(texts, stop_reasons, thinking_first)


def _extract(texts, stop_reasons=None, thinking_first=False, email=None,
            children=None, today_iso='2026-08-03',
            today_display='Monday, August 03, 2026', **kw):
    """Call extract_submitted_buckets with a fake client, no network."""
    client = _FakeClient(texts, stop_reasons, thinking_first)
    email = email if email is not None else {'id': 'x', 'body': 'content'}
    buckets, raw = se.extract_submitted_buckets(
        email, children or [], today_iso, today_display,
        model='claude-test', client=client, **kw)
    return buckets, raw, client


# 2. Prompt content.
# ---------------------------------------------------------------------------

def test_prompt_content_with_kids_and_all_buckets(monkeypatch):
    monkeypatch.delenv('DEADLINE_VS_OCCURRENCE_RULE', raising=False)
    prompt = se.build_submitted_prompt(
        'flyer text', [{'name': 'Jack'}, {'name': 'Lucie'}],
        '2026-08-03', 'Monday, August 03, 2026')
    assert '2026-08-03' in prompt
    assert 'Jack' in prompt
    assert 'Lucie' in prompt
    assert 'DOES NOT HAVE TO BE ABOUT HER KIDS' in prompt
    for key in ('"events"', '"action_items"', '"schedule_changes"',
               '"items_to_bring"'):
        assert key in prompt
    # Flag OFF -> the fallback "save the date" rule (rule 6).
    assert 'save the date' in prompt.lower()
    assert 'is an event' in prompt.lower()


def test_prompt_content_falls_back_to_family_with_no_kids():
    prompt = se.build_submitted_prompt(
        'flyer text', [], '2026-08-03', 'Monday, August 03, 2026')
    assert 'unknown' in prompt and 'Family' in prompt


def test_prompt_content_uses_shared_rubric_when_rule_on(monkeypatch):
    monkeypatch.setenv('DEADLINE_VS_OCCURRENCE_RULE', '1')
    from todo_promotion import event_vs_task_rubric_sms
    rubric = event_vs_task_rubric_sms()
    assert rubric, 'rubric text must be non-empty once the flag is on'
    prompt = se.build_submitted_prompt(
        'flyer text', [{'name': 'Jack'}], '2026-08-03',
        'Monday, August 03, 2026')
    assert rubric in prompt


# ---------------------------------------------------------------------------
# 3. Four buckets, coerced.
# ---------------------------------------------------------------------------

def test_buckets_coerced_to_exactly_four_keys_dicts_only():
    resp = json.dumps({
        'events': [{'title': 'A', 'date': '2099-01-01'}, 'not-a-dict'],
        'action_items': 'not-a-list',
        'schedule_changes': [{'change': 'B'}],
        'items_to_bring': [{'item': 'C'}],
        'some_extra_top_level_key': 'ignore me',
    })
    buckets, raw, _ = _extract(resp)
    assert set(buckets.keys()) == {
        'events', 'action_items', 'schedule_changes', 'items_to_bring'}
    assert buckets['events'] == [{'title': 'A', 'date': '2099-01-01'}]
    assert buckets['action_items'] == []
    assert buckets['schedule_changes'] == [{'change': 'B'}]
    assert buckets['items_to_bring'] == [{'item': 'C'}]
    assert 'some_extra_top_level_key' not in buckets


# ---------------------------------------------------------------------------
# 4. Thinking-block safety.
# ---------------------------------------------------------------------------

def test_thinking_block_first_does_not_raise():
    resp = ('{"events": [{"title": "Field Day", "date": "2099-01-01"}], '
           '"action_items": [], "schedule_changes": [], '
           '"items_to_bring": []}')
    buckets, raw, _ = _extract(resp, thinking_first=True)
    assert buckets['events'][0]['title'] == 'Field Day'


# ---------------------------------------------------------------------------
# 5. max_tokens retry.
# ---------------------------------------------------------------------------

def test_max_tokens_retries_once_with_bigger_budget():
    second = ('{"events": [{"title": "Done", "date": "2099-01-01"}], '
             '"action_items": [], "schedule_changes": [], '
             '"items_to_bring": []}')
    buckets, raw, client = _extract(
        ['{"events": [', second], stop_reasons=['max_tokens', 'end_turn'])
    calls = client.messages.calls
    assert len(calls) == 2
    assert calls[0]['max_tokens'] == 2000
    assert calls[1]['max_tokens'] > calls[0]['max_tokens']
    assert buckets['events'][0]['title'] == 'Done'
    assert not raw.get('overflow')


def test_second_overflow_marks_flag_and_never_raises():
    buckets, raw, client = _extract('{"events": [', stop_reasons='max_tokens')
    assert len(client.messages.calls) == 2
    assert raw['overflow'] is True
    assert buckets == se._empty_buckets()


# ---------------------------------------------------------------------------
# 6. Raw side channel.
# ---------------------------------------------------------------------------

def test_raw_side_channel_carries_stop_reason_and_truncated_text():
    buckets, raw, _ = _extract(
        '{"events": [{"title": "A", "date": "2099-01-01"}], '
        '"action_items": [], "schedule_changes": [], "items_to_bring": []}')
    assert raw['stop_reason'] == 'end_turn'
    assert raw['text'].startswith('{"events"')
    assert 'parse_error' not in raw


def test_unparseable_json_sets_parse_error_and_returns_empty_without_raising():
    buckets, raw, _ = _extract('not json at all, sorry')
    assert buckets == se._empty_buckets()
    assert raw['parse_error'] == 'no JSON object found in response'


# ---------------------------------------------------------------------------
# 7. Empty body makes no model call.
# ---------------------------------------------------------------------------

def test_empty_body_makes_no_model_call():
    client = _FakeClient('{"events": []}')
    buckets, raw = se.extract_submitted_buckets(
        {'id': 'x', 'body': ''}, [], '2026-08-03',
        'Monday, August 03, 2026', model='claude-test', client=client)
    assert buckets == se._empty_buckets()
    assert client.messages.calls == []


def test_blank_and_whitespace_body_both_make_no_model_call():
    client = _FakeClient('{"events": []}')
    for body in (None, '', '   \n\t  '):
        email = {'id': 'x'}
        if body is not None:
            email['body'] = body
        buckets, raw = se.extract_submitted_buckets(
            email, [], '2026-08-03', 'Monday, August 03, 2026',
            model='claude-test', client=client)
        assert buckets == se._empty_buckets()
    assert client.messages.calls == []


class _DB:
    def get_user_children(self, user_id):
        assert user_id == 'u-42'
        return [{'name': 'Jack'}, {'name': 'Lucie'}]


def test_parse_submitted_email_uses_v2_and_normalizes_all_buckets(monkeypatch):
    payload = {
        'events': [
            {'title': 'Past', 'date': '2026-08-05', 'child': 'Jack'},
            {'title': 'Camp', 'date': '2026-08-05',
             'end_date': '2026-08-14', 'child': 'Jack Pennington'},
        ],
        'action_items': [
            {'task': 'Return form', 'deadline': '2026-08-11',
             'child': 'Lucie', 'urgency': 'low'},
        ],
        'schedule_changes': [
            {'change': 'Pickup moved', 'date': '2026-08-12',
             'new_time': '15:00', 'child': 'Family'},
        ],
        'items_to_bring': [
            {'item': 'Water bottle', 'date_needed': '2026-08-13',
             'child': 'Jack'},
        ],
    }
    client = _FakeClient(json.dumps(payload))
    parsed, diagnostics = se.parse_submitted_email(
        _DB(), {'id': 'u-42', 'timezone': 'America/New_York'},
        {'id': 'sms-1', 'body': 'content'}, model='claude-test',
        client=client, today='2026-08-10')

    assert [row['title'] for row in parsed['events']] == ['Camp']
    assert parsed['events'][0]['child'] == 'Unknown'
    assert parsed['action_items'][0]['urgency'] == 'high'
    assert parsed['action_items'][0]['parent_actionable'] == 1
    assert parsed['schedule_changes'][0]['new_time'] == '15:00'
    assert parsed['items_to_bring'][0]['date_needed'] == '2026-08-13'
    assert diagnostics['past_dropped'] == 1
    assert len(client.messages.calls) == 1


def test_parse_submitted_email_does_not_depend_on_legacy_parser(monkeypatch):
    import builtins

    original_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name in ('claude_parser', 'smart_scanner'):
            raise AssertionError(f'legacy import: {name}')
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, '__import__', guarded_import)
    client = _FakeClient(
        '{"events": [], "action_items": [], "schedule_changes": [], '
        '"items_to_bring": []}')
    parsed, diagnostics = se.parse_submitted_email(
        _DB(), {'id': 'u-42'}, {'body': 'nothing dated'},
        model='claude-test', client=client, today='2026-08-10')
    assert parsed['events'] == []
    assert diagnostics['past_dropped'] == 0
