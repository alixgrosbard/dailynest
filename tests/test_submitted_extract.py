"""SUBMITTED-EXTRACT — the 2.0 replacement for 1.0's dedicated
user-submitted parse (Phase 2.1 of the codebase-cleanup plan).

Matches the style of tests/test_user_submitted_parsing.py (the prompt
contract) and tests/test_sms_extraction_completeness.py (the guard layer):
no network, a fake `messages.create` client, and the real persist seam
(forward_in.ingest_synthetic_email) exercised against a temp SQLite DB.
"""

import os
import sys
import json

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import forward_in
import sms_inbound
import sms_extraction_bench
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


def _extractor(texts, stop_reasons=None, thinking_first=False, **kw):
    client = _FakeClient(texts, stop_reasons, thinking_first)
    ext = se.SubmittedExtractor(
        children=kw.pop('children', []), model=kw.pop('model', 'claude-test'),
        client=client, timezone=kw.pop('timezone', 'America/New_York'), **kw)
    return ext, client


# ---------------------------------------------------------------------------
# 1. OFF is the old path.
# ---------------------------------------------------------------------------

class _StubDB:
    def get_user_priorities(self, uid):
        return {'priorities': [], 'watch_keywords': [], 'skip_topics': []}

    def get_user_children(self, uid):
        return [{'name': 'Jack'}]


def test_default_parser_off_returns_claude_parser(monkeypatch):
    monkeypatch.delenv('SUBMITTED_ONESHOT_EXTRACT', raising=False)
    monkeypatch.setattr('main.load_config', lambda: {'claude': {}}, raising=False)

    class _FakeClaudeParser:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    import claude_parser as cp
    monkeypatch.setattr(cp, 'ClaudeParser', _FakeClaudeParser)

    parser = forward_in._default_parser(
        _StubDB(), {'id': 'u1', 'display_name': 'Alix'}, 'America/New_York')
    assert isinstance(parser, _FakeClaudeParser)
    assert parser.kwargs.get('user_submitted') is True


def test_default_parser_on_returns_submitted_extractor(monkeypatch):
    monkeypatch.setenv('SUBMITTED_ONESHOT_EXTRACT', '1')
    parser = forward_in._default_parser(
        _StubDB(), {'id': 'u1', 'display_name': 'Alix'}, 'America/New_York')
    assert isinstance(parser, se.SubmittedExtractor)
    assert parser.children == [{'name': 'Jack'}]
    assert parser.timezone == 'America/New_York'


def test_oneshot_submitted_enabled_defaults_off(monkeypatch):
    monkeypatch.delenv('SUBMITTED_ONESHOT_EXTRACT', raising=False)
    assert se.oneshot_submitted_enabled() is False


# ---------------------------------------------------------------------------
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
    ext, _ = _extractor(resp)
    result = ext.parse_emails([{'id': 'x', 'body': 'some content'}])
    assert set(result.keys()) == {
        'events', 'action_items', 'schedule_changes', 'items_to_bring'}
    assert result['events'] == [{'title': 'A', 'date': '2099-01-01'}]
    assert result['action_items'] == []
    assert result['schedule_changes'] == [{'change': 'B'}]
    assert result['items_to_bring'] == [{'item': 'C'}]


# ---------------------------------------------------------------------------
# 4. Past-date filter.
# ---------------------------------------------------------------------------

def test_past_date_filter_per_bucket_own_date_field(monkeypatch):
    monkeypatch.setattr(se, 'today_iso', lambda tz: '2026-08-10')
    payload = {
        'events': [
            {'title': 'Yesterday event', 'date': '2026-08-09'},
            {'title': 'Today event', 'date': '2026-08-10'},
            {'title': 'Future event', 'date': '2026-08-11'},
            {'title': 'Blank date event', 'date': ''},
            {'title': 'Malformed date event', 'date': 'Monday'},
        ],
        'action_items': [
            {'task': 'Yesterday task', 'deadline': '2026-08-09'},
            {'task': 'Today task', 'deadline': '2026-08-10'},
        ],
        'schedule_changes': [
            {'change': 'Yesterday change', 'date': '2026-08-09'},
        ],
        'items_to_bring': [
            {'item': 'Yesterday item', 'date_needed': '2026-08-09'},
        ],
    }
    ext, _ = _extractor(json.dumps(payload))
    result = ext.parse_emails([{'id': 'x', 'body': 'content'}])
    assert [e['title'] for e in result['events']] == [
        'Today event', 'Future event', 'Blank date event',
        'Malformed date event']
    assert [a['task'] for a in result['action_items']] == ['Today task']
    assert result['schedule_changes'] == []
    assert result['items_to_bring'] == []
    assert ext._last_past_dropped == 4


# ---------------------------------------------------------------------------
# 5. Thinking-block safety.
# ---------------------------------------------------------------------------

def test_thinking_block_first_does_not_raise():
    resp = ('{"events": [{"title": "Field Day", "date": "2099-01-01"}], '
           '"action_items": [], "schedule_changes": [], '
           '"items_to_bring": []}')
    ext, _ = _extractor(resp, thinking_first=True)
    result = ext.parse_emails([{'id': 'x', 'body': 'content'}])
    assert result['events'][0]['title'] == 'Field Day'


# ---------------------------------------------------------------------------
# 6. max_tokens retry.
# ---------------------------------------------------------------------------

def test_max_tokens_retries_once_with_bigger_budget():
    second = ('{"events": [{"title": "Done", "date": "2099-01-01"}], '
             '"action_items": [], "schedule_changes": [], '
             '"items_to_bring": []}')
    ext, client = _extractor(
        ['{"events": [', second], stop_reasons=['max_tokens', 'end_turn'])
    result = ext.parse_emails([{'id': 'x', 'body': 'content'}])
    calls = client.messages.calls
    assert len(calls) == 2
    assert calls[0]['max_tokens'] == 2000
    assert calls[1]['max_tokens'] > calls[0]['max_tokens']
    assert result['events'][0]['title'] == 'Done'
    assert not ext._last_user_submitted_raw.get('overflow')


def test_second_overflow_marks_flag_and_never_raises():
    ext, client = _extractor('{"events": [', stop_reasons='max_tokens')
    result = ext.parse_emails([{'id': 'x', 'body': 'content'}])
    assert len(client.messages.calls) == 2
    assert ext._last_user_submitted_raw['overflow'] is True
    assert result == {'events': [], 'action_items': [],
                      'schedule_changes': [], 'items_to_bring': []}


# ---------------------------------------------------------------------------
# 7. Raw side channel.
# ---------------------------------------------------------------------------

def test_raw_side_channel_carries_stop_reason_and_truncated_text():
    ext, _ = _extractor(
        '{"events": [{"title": "A", "date": "2099-01-01"}], '
        '"action_items": [], "schedule_changes": [], "items_to_bring": []}')
    ext.parse_emails([{'id': 'x', 'body': 'content'}])
    raw = ext._last_user_submitted_raw
    assert raw['stop_reason'] == 'end_turn'
    assert raw['text'].startswith('{"events"')
    assert 'parse_error' not in raw


def test_unparseable_json_sets_parse_error_and_returns_empty():
    ext, _ = _extractor('not json at all, sorry')
    result = ext.parse_emails([{'id': 'x', 'body': 'content'}])
    assert result == {'events': [], 'action_items': [],
                      'schedule_changes': [], 'items_to_bring': []}
    assert ext._last_user_submitted_raw['parse_error'] == (
        'no JSON object found in response')


# ---------------------------------------------------------------------------
# 8. _parse_batch reuses the roll.
# ---------------------------------------------------------------------------

def test_parse_batch_reuses_the_same_roll_no_second_call():
    payload = {
        'events': [{'title': 'Past', 'date': '2000-01-01'},
                  {'title': 'Future', 'date': '2099-01-01'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    ext, client = _extractor(json.dumps(payload))
    email = {'id': 'sms-1', 'body': 'content'}

    filtered = ext.parse_emails([email])
    assert [e['title'] for e in filtered['events']] == ['Future']
    n_calls_after_parse = len(client.messages.calls)

    raw = ext._parse_batch([email])
    assert len(client.messages.calls) == n_calls_after_parse
    assert sorted(e['title'] for e in raw['events']) == ['Future', 'Past']


# ---------------------------------------------------------------------------
# 9. End to end through the real persist seam.
# ---------------------------------------------------------------------------

def test_ingest_synthetic_email_persists_through_default_parser(
        monkeypatch, temp_db):
    monkeypatch.setenv('SUBMITTED_ONESHOT_EXTRACT', '1')
    fake_client = _FakeClient(
        '{"events": [{"title": "Field trip", "date": "2099-07-24", '
        '"child": "Family"}], "action_items": [{"task": "Sign the slip", '
        '"deadline": "2099-07-24", "child": "Family", "urgency": "high"}], '
        '"schedule_changes": [], "items_to_bring": []}')
    monkeypatch.setattr(se.oneshot_digest, '_oneshot_client',
                        lambda model: fake_client)

    uid = temp_db.create_user(
        email='parent@example.com', google_id='g-parent',
        display_name='Parent')
    user = {'id': uid, 'timezone': 'America/New_York',
           'email': 'parent@example.com', 'display_name': 'Parent'}
    email_for_parser = {
        'id': 'sms-e2e', 'gmail_id': 'sms-e2e', 'subject': 'Text from you',
        'body': 'Field trip Jul 24, sign the slip', 'sender': 'sms',
        'source_sender': 'sms',
    }

    events, actions = forward_in.ingest_synthetic_email(
        temp_db, user, uid, email_for_parser, 'sms-e2e')
    assert events == 1
    assert actions == 1
    with temp_db._connection() as conn:
        n_events = conn.execute(
            "SELECT COUNT(*) FROM pending_events WHERE user_id = ?",
            (uid,)).fetchone()[0]
        n_actions = conn.execute(
            "SELECT COUNT(*) FROM action_items WHERE user_id = ?",
            (uid,)).fetchone()[0]
    assert n_events == 1
    assert n_actions == 1


# ---------------------------------------------------------------------------
# 10. SMS honesty.
# ---------------------------------------------------------------------------

def test_sms_parse_only_reads_past_dropped_from_submitted_extractor():
    ext, _ = _extractor(
        '{"events": [{"title": "Old thing", "date": "2000-01-01", '
        '"child": "Family"}], "action_items": [], "schedule_changes": [], '
        '"items_to_bring": []}')
    diag = {}
    user = {'email': 'someone@example.com'}
    email = {'id': 'sms-1', 'body': 'Old thing was 2000-01-01'}
    result = sms_inbound._parse_only(
        None, user, email, lambda u, d: ext, _diag=diag)
    assert diag['past_dropped'] == 1
    assert result['events'] == []


# ---------------------------------------------------------------------------
# 11. Bench seam.
# ---------------------------------------------------------------------------

def test_bench_force_oneshot_sets_env_during_run_and_restores(monkeypatch):
    monkeypatch.delenv('SUBMITTED_ONESHOT_EXTRACT', raising=False)
    seen = {}

    class _Empty:
        def parse_emails(self, emails):
            seen['flag_during_run'] = os.environ.get(
                'SUBMITTED_ONESHOT_EXTRACT')
            return {}

    result = sms_extraction_bench.run_bench(
        {}, {'timezone': 'America/New_York'}, only='bake_sale_two_days',
        parser_factory=lambda u, d: _Empty(), force_oneshot=True)
    assert seen['flag_during_run'] == '1'
    assert 'SUBMITTED_ONESHOT_EXTRACT' not in os.environ
    assert result['oneshot_forced'] is True
