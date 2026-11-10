"""Writer-JSON salvage (2026-09-18).

Anchors, both overnight 2026-09-18:

- meg.murphy07@gmail.com's freeze build fail-closed:
  `oneshot_digest.brief_chunks chunk 1 failed: Expecting ',' delimiter:
  line 1221 column 6 (char 46855)`. A pretty-printed events array missed
  the comma between two rows. No letter sent.
- Meg Sawyer's writer returned almost-JSON starting
  `{ "summary": "Charlie's...` and the old `_extract_json_or_nudge`
  treated it as prose, spending a full writer retry on a reply that was
  never going to answer "here's the object" differently.

Pins:
- a missing comma between pretty-printed rows is salvaged, not fail-
  closed (one miss and several misses in one array)
- a reply cut off mid-token (max_tokens truncation) is closed instead of
  losing the whole letter; the truncated last field need not be perfect
- good JSON is untouched, no salvage log
- almost-JSON (a reply containing `{`) never spends a nudge call, salvaged
  or not
"""

import json

import pytest

import oneshot_digest


def test_meg_murphy_missing_comma_raises_the_real_error_first():
    # Reproduce the exact incident class before trusting the salvage:
    # this must be a genuine 'Expecting ',' delimiter' JSONDecodeError,
    # not some other parse failure our fix happens to also catch.
    raw = '''{
  "summary": "Weekly brief",
  "events": [
    {
      "title": "Soccer practice",
      "date": "2026-09-19"
    }
    {
      "title": "Back to school night",
      "date": "2026-09-20"
    }
  ],
  "action_items": []
}'''
    with pytest.raises(json.JSONDecodeError) as exc_info:
        json.loads(raw)
    assert "Expecting ',' delimiter" in str(exc_info.value)

    data = oneshot_digest._extract_json(raw)
    assert [e['title'] for e in data['events']] == [
        'Soccer practice', 'Back to school night']


def test_charlie_almost_json_salvages_and_never_nudges():
    # Compact/pretty almost-JSON with one missing comma between two event
    # objects inside the array — the Meg Sawyer class.
    raw = ('{ "summary": "Charlie has an optional CV parent check-in '
           'this Friday.", "events": [ {"title": "CV check-in"} '
           '{"title": "Picture day"} ], "action_items": [] }')
    data = oneshot_digest._extract_json(raw)
    assert data['summary'].startswith('Charlie has an optional')
    assert [e['title'] for e in data['events']] == [
        'CV check-in', 'Picture day']

    client, resp = _fake_client_and_resp(raw)
    parsed, used = oneshot_digest._extract_json_or_nudge(
        client, 'grok-4.6', 'PROMPT', resp, user_id='u1', caller='test')
    assert parsed['summary'] == data['summary']
    assert client.calls == []  # no writer retry spent on almost-JSON
    assert used is resp


def test_truncated_description_string_closes_and_parses():
    # Cut mid-value inside the last event's description (max_tokens).
    raw = ('{"summary": "Weekly brief", "events": '
           '[{"title": "Practice", "date": "2026-09-19"}, '
           '{"title": "Game", "description": "Bring')
    data = oneshot_digest._extract_json(raw)
    assert data['summary'] == 'Weekly brief'
    assert data['events'][0]['title'] == 'Practice'
    # Second event survives short/partial — not required to be perfect.
    assert data['events'][1]['title'] == 'Game'
    assert data['events'][1]['description'].startswith('Bring')


def test_truncated_dangling_key_is_dropped_not_invented():
    # Cut off right after a property name/colon, before any value was
    # written — must drop the incomplete property, never invent a value.
    raw = '{"summary": "ok", "events": [], "action_items": [], "note":'
    data = oneshot_digest._extract_json(raw)
    assert data['summary'] == 'ok'
    assert 'note' not in data


def test_good_json_round_trips_with_no_salvage_needed(capsys):
    raw = '{"summary": "ok", "events": [], "action_items": []}'
    data = oneshot_digest._extract_json(raw)
    assert data == json.loads(raw)
    out = capsys.readouterr().out
    assert 'salvaged' not in out


def test_several_missing_commas_in_one_array_all_recovered():
    raw = '''{
  "summary": "s",
  "events": [
    {"title": "A"}
    {"title": "B"}
    {"title": "C"}
  ],
  "action_items": []
}'''
    data = oneshot_digest._extract_json(raw)
    assert [e['title'] for e in data['events']] == ['A', 'B', 'C']


def test_unsalvageable_almost_json_raises_and_never_nudges():
    # Contains '{' but is not recoverable JSON at all — must re-raise
    # without spending a nudge call, same as the Charlie class.
    raw = '{ not-json-at-all'
    with pytest.raises(Exception):
        oneshot_digest._extract_json(raw)

    client, resp = _fake_client_and_resp(raw)
    with pytest.raises(Exception):
        oneshot_digest._extract_json_or_nudge(
            client, 'grok-4.6', 'PROMPT', resp, user_id='u1',
            caller='test')
    assert client.calls == []


def test_extract_json_never_returns_none_on_total_garbage():
    with pytest.raises(Exception):
        oneshot_digest._extract_json('total nonsense, no braces at all')


# --------------------------------------------------------------------------
# Shared fakes (mirrors tests/test_oneshot_json_nudge.py)
# --------------------------------------------------------------------------

import types


class _FakeResp:
    def __init__(self, text):
        self.content = [types.SimpleNamespace(type='text', text=text)]
        self.usage = types.SimpleNamespace(input_tokens=10, output_tokens=5)


class _FakeClient:
    """Returns canned texts in order; records every create() kwargs."""

    def __init__(self, texts):
        self._texts = list(texts)
        self.calls = []
        outer = self

        class _Messages:
            def create(self, **kw):
                outer.calls.append(kw)
                return _FakeResp(outer._texts.pop(0))

        self.messages = _Messages()


def _fake_client_and_resp(text):
    return _FakeClient([]), _FakeResp(text)


# ------------------------------------------------- the cut-off marker

def test_marker_is_set_only_by_a_truncated_salvage():
    oneshot_digest._reset_reply_cut()
    assert oneshot_digest._reply_was_cut() is False
    oneshot_digest._extract_json('{"events": [], "action_items": []}')
    assert oneshot_digest._reply_was_cut() is False
    # comma-only repair is not a cut-off
    oneshot_digest._extract_json(
        '{"events": [{"a": 1}\n{"a": 2}], "action_items": []}')
    assert oneshot_digest._reply_was_cut() is False
    oneshot_digest._extract_json('{"events": [{"title": "A"}, {"title": "B')
    assert oneshot_digest._reply_was_cut() is True
    oneshot_digest._reset_reply_cut()
    assert oneshot_digest._reply_was_cut() is False


def test_reply_ended_normally_reads_the_stop_reason():
    class R:
        def __init__(self, reason):
            self.stop_reason = reason
    ended = oneshot_digest._reply_ended_normally
    assert ended(R('end_turn')) and ended(R('STOP')) and ended(R('stop_sequence'))
    assert not ended(R('max_tokens')) and not ended(R('length'))
    assert not ended(R(None)) and not ended(object())
