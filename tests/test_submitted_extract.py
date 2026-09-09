"""SUBMITTED-EXTRACT — the 2.0 extraction call for texted/forwarded
content (Phase 2.1 of the codebase-cleanup plan, first half).

The module under test is deliberately small: it is the model call for a
user_submitted batch, and nothing else. `claude_parser._parse_batch_
single` is the one production seam — one branch above the existing
SMS_DEDICATED_EXTRACTION_PROMPT branch — that decides whether extraction
happens here (SUBMITTED_ONESHOT_EXTRACT on) or in 1.0's own
`_parse_user_submitted_batch` (off). Every post-extraction step
(routing, promoters, audience veto, dedup, past-date filter, urgency
recompute, summary) lives in `claude_parser.py` and runs unchanged
either way — those are covered by `tests/test_sms_extraction_
completeness.py` and the rest of the claude_parser suite, not here.

Matches the style of tests/test_sms_extraction_completeness.py (the
`object.__new__(claude_parser.ClaudeParser)` parser-building pattern) —
no network, a fake `messages.create` client throughout.
"""

import os
import sys
import json

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import claude_parser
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


def _parser(user_submitted=True, as_of_date='2026-07-28', client=None,
           model='claude-test', **overrides):
    """Same object.__new__ pattern as tests/test_sms_extraction_
    completeness.py — a real ClaudeParser instance with __init__ skipped,
    just enough attributes set for _parse_batch_single (or the full
    parse_emails pipeline) to run without touching the network."""
    p = object.__new__(claude_parser.ClaudeParser)
    p.user_submitted = user_submitted
    p.client = client
    p.model = model
    p.known_children = overrides.pop('known_children', [
        {'name': 'Jack'}, {'name': 'Lucie'}])
    p.timezone = overrides.pop('timezone', 'America/New_York')
    p.as_of_date = as_of_date
    p.user_id = overrides.pop('user_id', None)
    p.db = overrides.pop('db', None)
    p.user_email = overrides.pop('user_email', 'alixgrosbard@gmail.com')
    p.user_name = overrides.pop('user_name', 'Alix')
    p.priorities = overrides.pop('priorities', [])
    p.watch_keywords = overrides.pop('watch_keywords', [])
    p.skip_topics = overrides.pop('skip_topics', [])
    p.batch_size = overrides.pop('batch_size', 10)
    p.max_body_length = overrides.pop('max_body_length', 12000)
    p.max_camp_body_length = overrides.pop('max_camp_body_length', 30000)
    for k, v in overrides.items():
        setattr(p, k, v)
    return p


# ---------------------------------------------------------------------------
# 1. Flag routing: OFF takes the existing dedicated-prompt branch, ON calls
# extract_submitted_buckets. This is the whole point of the restructure —
# the fork lives inside claude_parser._parse_batch_single, not in
# forward_in._default_parser.
# ---------------------------------------------------------------------------

def test_flag_off_takes_dedicated_prompt_branch(monkeypatch):
    monkeypatch.delenv('SUBMITTED_ONESHOT_EXTRACT', raising=False)
    monkeypatch.setenv('SMS_DEDICATED_EXTRACTION_PROMPT', '1')
    called = {}
    monkeypatch.setattr(
        se, 'extract_submitted_buckets',
        lambda *a, **kw: called.setdefault('called', True) or (
            se._empty_buckets(), None))
    p = _parser(client=_FakeClient(
        '{"events": [{"title": "Field Day", "date": "2026-08-14"}], '
        '"action_items": [], "schedule_changes": [], "items_to_bring": []}'))
    result = p._parse_batch_single([{'body': 'Field Day is Aug 14'}])
    assert 'called' not in called
    assert result['events'] == [{'title': 'Field Day', 'date': '2026-08-14'}]


def test_flag_on_calls_extract_submitted_buckets(monkeypatch):
    monkeypatch.setenv('SUBMITTED_ONESHOT_EXTRACT', '1')
    seen = {}
    raw = {'stop_reason': 'end_turn', 'text': 'stub'}
    stub_buckets = {'events': [{'title': 'Stub'}], 'action_items': [],
                    'schedule_changes': [], 'items_to_bring': []}

    def _fake(email, children, today_iso, today_display, user_id=None,
              model=None, client=None, caller='submitted_extract'):
        seen['email'] = email
        seen['children'] = children
        seen['today_iso'] = today_iso
        seen['today_display'] = today_display
        seen['user_id'] = user_id
        seen['caller'] = caller
        return stub_buckets, raw

    monkeypatch.setattr(se, 'extract_submitted_buckets', _fake)
    p = _parser(user_id='u-42')
    email = {'id': 'sms-1', 'body': 'content'}
    result = p._parse_batch_single([email])

    assert result is stub_buckets
    assert p._last_user_submitted_raw is raw
    assert seen['email'] is email
    assert seen['children'] == p.known_children
    assert seen['today_iso'] == p._prompt_today_iso()
    assert seen['today_display'] == p._prompt_today_display()
    assert seen['user_id'] == 'u-42'
    assert seen['caller'] == 'submitted_extract'


def test_flag_on_honors_usage_caller_override(monkeypatch):
    monkeypatch.setenv('SUBMITTED_ONESHOT_EXTRACT', '1')
    seen = {}

    def _fake(email, children, today_iso, today_display, user_id=None,
              model=None, client=None, caller='submitted_extract'):
        seen['caller'] = caller
        return se._empty_buckets(), None

    monkeypatch.setattr(se, 'extract_submitted_buckets', _fake)
    p = _parser(_usage_caller='paste_demo')
    p._parse_batch_single([{'id': 'x', 'body': 'content'}])
    assert seen['caller'] == 'paste_demo'


def test_flag_on_never_raises_batch_overflow(monkeypatch):
    """The one-email batch's own retry is the answer to a real overflow;
    this branch must never hand _BatchOverflow back to _parse_batch, whose
    split-and-retry logic is meaningless for a single email."""
    monkeypatch.setenv('SUBMITTED_ONESHOT_EXTRACT', '1')
    monkeypatch.setattr(
        se, 'extract_submitted_buckets',
        lambda *a, **kw: (se._empty_buckets(), {'overflow': True}))
    p = _parser()
    result = p._parse_batch_single([{'id': 'x', 'body': 'content'}])
    assert result == se._empty_buckets()


def test_flag_off_default_is_false(monkeypatch):
    monkeypatch.delenv('SUBMITTED_ONESHOT_EXTRACT', raising=False)
    assert se.oneshot_submitted_enabled() is False


def test_scanned_parser_unaffected_by_either_flag(monkeypatch):
    """user_submitted=False must never reach either branch, on or off."""
    monkeypatch.setenv('SUBMITTED_ONESHOT_EXTRACT', '1')
    called = {}
    monkeypatch.setattr(
        se, 'extract_submitted_buckets',
        lambda *a, **kw: called.setdefault('called', True) or (
            se._empty_buckets(), None))
    p = _parser(user_submitted=False)
    called_shared = {}
    monkeypatch.setattr(
        claude_parser.ClaudeParser, '_format_emails_for_prompt',
        lambda self, emails: called_shared.setdefault('called', True) or 'X')
    try:
        p._parse_batch_single([{'body': 'x'}])
    except Exception:
        pass
    assert 'called' not in called
    assert called_shared.get('called') is True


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


def test_flag_on_sets_last_user_submitted_raw_on_the_parser(monkeypatch):
    """The bench reads _last_user_submitted_raw off the PARSER, not off
    this module — _parse_batch_single must stamp it from the tuple
    extract_submitted_buckets returns."""
    monkeypatch.setenv('SUBMITTED_ONESHOT_EXTRACT', '1')
    fake_client = _FakeClient(
        '{"events": [], "action_items": [], "schedule_changes": [], '
        '"items_to_bring": []}')
    monkeypatch.setattr(se.oneshot_digest, '_oneshot_client',
                        lambda model: fake_client)
    p = _parser()
    p._parse_batch_single([{'id': 'x', 'body': 'content'}])
    assert p._last_user_submitted_raw is not None
    assert p._last_user_submitted_raw['stop_reason'] == 'end_turn'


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


# ---------------------------------------------------------------------------
# 8. THE POINT OF THE RESTRUCTURE: with the flag ON, the FULL parse_emails
# pipeline (past-date filter, urgency recompute, _last_past_dropped) still
# runs on the extractor's output. Proves claude_parser.py's post-extraction
# contract is untouched by this seam.
# ---------------------------------------------------------------------------

def test_full_parse_emails_still_runs_past_date_filter_and_urgency(
        monkeypatch):
    monkeypatch.setenv('SUBMITTED_ONESHOT_EXTRACT', '1')
    # today (as_of_date) = 2026-08-10.
    #   - "Past Standalone": date 2026-08-05, no end_date -> DROPPED.
    #   - "Camp Session": date 2026-08-05, end_date 2026-08-14 (still
    #     future) -> an in-progress multi-day range, KEPT.
    #   - "Return form": deadline 2026-08-11 (tomorrow), model said
    #     urgency 'low' -> recomputed to 'high' since it's <=1 day out.
    payload = {
        'events': [
            {'title': 'Past Standalone', 'date': '2026-08-05',
            'child': 'Family'},
            {'title': 'Camp Session', 'date': '2026-08-05',
            'end_date': '2026-08-14', 'child': 'Family'},
        ],
        'action_items': [
            {'task': 'Return form', 'deadline': '2026-08-11',
            'child': 'Family', 'urgency': 'low'},
        ],
        'schedule_changes': [], 'items_to_bring': [],
    }
    fake_client = _FakeClient(json.dumps(payload))
    monkeypatch.setattr(se.oneshot_digest, '_oneshot_client',
                        lambda model: fake_client)

    p = _parser(as_of_date='2026-08-10', client=None)
    result = p.parse_emails(
        [{'id': 'sms-1', 'gmail_id': 'sms-1', 'subject': 'Text from you',
          'body': 'camp session and a form', 'sender': 'sms'}])

    event_titles = [e['title'] for e in result['events']]
    assert 'Past Standalone' not in event_titles
    assert 'Camp Session' in event_titles

    action = next(a for a in result['action_items']
                  if a['task'] == 'Return form')
    assert action['urgency'] == 'high'

    # 1 dropped: the standalone past event. The in-progress range survived,
    # the action item survived (its deadline is still future).
    assert p._last_past_dropped == 1

    # The extraction call itself went through the 2.0 client, not 1.0's
    # self.client (left None here) -- proving the fork really did move
    # only the extraction call.
    assert len(fake_client.messages.calls) == 1


def test_full_parse_emails_past_dropped_is_zero_when_nothing_dropped(
        monkeypatch):
    monkeypatch.setenv('SUBMITTED_ONESHOT_EXTRACT', '1')
    payload = {
        'events': [{'title': 'Future thing', 'date': '2026-08-11',
                   'child': 'Family'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    fake_client = _FakeClient(json.dumps(payload))
    monkeypatch.setattr(se.oneshot_digest, '_oneshot_client',
                        lambda model: fake_client)
    p = _parser(as_of_date='2026-08-10', client=None)
    result = p.parse_emails(
        [{'id': 'sms-2', 'gmail_id': 'sms-2', 'subject': 'Text from you',
          'body': 'future thing', 'sender': 'sms'}])
    assert [e['title'] for e in result['events']] == ['Future thing']
    assert p._last_past_dropped == 0


# ---------------------------------------------------------------------------
# 9. Bench seam.
# ---------------------------------------------------------------------------

def test_bench_force_oneshot_sets_env_during_run_and_restores(monkeypatch):
    monkeypatch.delenv('SUBMITTED_ONESHOT_EXTRACT', raising=False)
    seen = {}

    class _Empty:
        def parse_emails(self, emails):
            seen['flag_during_run'] = os.environ.get(
                'SUBMITTED_ONESHOT_EXTRACT')
            return {}

        def _parse_batch(self, emails):
            return {}

    result = sms_extraction_bench.run_bench(
        {}, {'timezone': 'America/New_York'}, only='bake_sale_two_days',
        parser_factory=lambda u, d: _Empty(), force_oneshot=True)
    assert seen['flag_during_run'] == '1'
    assert 'SUBMITTED_ONESHOT_EXTRACT' not in os.environ
    assert result['oneshot_forced'] is True


def test_bench_force_oneshot_false_restores_prior_value(monkeypatch):
    monkeypatch.setenv('SUBMITTED_ONESHOT_EXTRACT', '1')

    class _Empty:
        def parse_emails(self, emails):
            return {}

        def _parse_batch(self, emails):
            return {}

    sms_extraction_bench.run_bench(
        {}, {'timezone': 'America/New_York'}, only='bake_sale_two_days',
        parser_factory=lambda u, d: _Empty(), force_oneshot=False)
    assert os.environ['SUBMITTED_ONESHOT_EXTRACT'] == '1'
