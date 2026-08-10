"""DATE_SPAN_EXTRACTION_ENABLED — the flag gating claude_parser's date_span
capture inside the existing _verify_grounding call. Proves OFF is
byte-identical (no prompt change, no item mutation) and ON is scoped to the
same 5-friendly date_provenance allowlist as the rest of tonight's date work.

Network-free: monkeypatches the Anthropic client rather than calling the
real API.
"""
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import claude_parser


ALLOWLISTED = 'alixgrosbard@gmail.com'
NOT_ALLOWLISTED = 'stranger@example.com'


def _fake_client(response_text):
    class _Resp:
        def __init__(self, text):
            self.content = [SimpleNamespace(text=text)]
    class _Messages:
        def __init__(self, text):
            self._text = text
            self.calls = []
        def create(self, **kwargs):
            self.calls.append(kwargs)
            return _Resp(self._text)
    return SimpleNamespace(messages=_Messages(response_text))


def _new_parser(user_email):
    p = claude_parser.ClaudeParser.__new__(claude_parser.ClaudeParser)
    p.user_email = user_email
    p.user_id = 'test-user'
    return p


# ---------------------------------------------------------------------------
# The flag itself
# ---------------------------------------------------------------------------

def test_flag_default_off(monkeypatch):
    monkeypatch.delenv('DATE_SPAN_EXTRACTION_ENABLED', raising=False)
    assert claude_parser._date_span_capture_enabled(ALLOWLISTED) is False


def test_flag_on_but_not_allowlisted(monkeypatch):
    monkeypatch.setenv('DATE_SPAN_EXTRACTION_ENABLED', '1')
    assert claude_parser._date_span_capture_enabled(NOT_ALLOWLISTED) is False


def test_flag_on_and_allowlisted(monkeypatch):
    monkeypatch.setenv('DATE_SPAN_EXTRACTION_ENABLED', '1')
    assert claude_parser._date_span_capture_enabled(ALLOWLISTED) is True


# ---------------------------------------------------------------------------
# _verify_grounding — OFF is byte-identical
# ---------------------------------------------------------------------------

def test_verify_grounding_off_prompt_unchanged(monkeypatch):
    monkeypatch.delenv('DATE_SPAN_EXTRACTION_ENABLED', raising=False)
    p = _new_parser(ALLOWLISTED)
    p.client = _fake_client('YES')
    p._check_proper_noun_grounding = lambda title, source: True
    p._compact_body = lambda body: body
    item = {'title': 'Fall musical auditions', 'date': '2026-09-09'}
    source = {'body': 'Auditions due September 9.', 'date': '2026-08-08'}
    ok = p._verify_grounding('Fall musical auditions', '2026-09-09', source,
                             item=item)
    assert ok is True
    call = p.client.messages.calls[0]
    assert call['max_tokens'] == 8
    assert 'SPAN' not in call['messages'][0]['content']
    assert 'date_span' not in item


def test_verify_grounding_off_when_item_none(monkeypatch):
    monkeypatch.setenv('DATE_SPAN_EXTRACTION_ENABLED', '1')
    p = _new_parser(ALLOWLISTED)
    p.client = _fake_client('YES')
    p._check_proper_noun_grounding = lambda title, source: True
    p._compact_body = lambda body: body
    source = {'body': 'Auditions due September 9.', 'date': '2026-08-08'}
    ok = p._verify_grounding('Fall musical auditions', '2026-09-09', source,
                             item=None)
    assert ok is True
    call = p.client.messages.calls[0]
    assert call['max_tokens'] == 8
    assert 'SPAN' not in call['messages'][0]['content']


# ---------------------------------------------------------------------------
# _verify_grounding — ON captures a real span, rejects a hallucinated one
# ---------------------------------------------------------------------------

def test_verify_grounding_on_captures_real_span(monkeypatch):
    monkeypatch.setenv('DATE_SPAN_EXTRACTION_ENABLED', '1')
    p = _new_parser(ALLOWLISTED)
    p.client = _fake_client('YES\nSPAN: Auditions due September 9')
    p._check_proper_noun_grounding = lambda title, source: True
    p._compact_body = lambda body: body
    item = {'title': 'Fall musical auditions', 'date': '2026-09-09'}
    source = {'body': 'Auditions due September 9.', 'date': '2026-08-08'}
    ok = p._verify_grounding('Fall musical auditions', '2026-09-09', source,
                             item=item)
    assert ok is True
    call = p.client.messages.calls[0]
    assert call['max_tokens'] == 120
    assert 'SPAN' in call['messages'][0]['content']
    assert item['date_span'] == 'Auditions due September 9'


def test_verify_grounding_on_rejects_hallucinated_span(monkeypatch):
    monkeypatch.setenv('DATE_SPAN_EXTRACTION_ENABLED', '1')
    p = _new_parser(ALLOWLISTED)
    # Model claims YES and quotes a sentence that never appears in the body.
    p.client = _fake_client('YES\nSPAN: Register by Friday, August 14')
    p._check_proper_noun_grounding = lambda title, source: True
    p._compact_body = lambda body: body
    item = {'title': 'Fall musical auditions', 'date': '2026-09-09'}
    source = {'body': 'Auditions due September 9.', 'date': '2026-08-08'}
    ok = p._verify_grounding('Fall musical auditions', '2026-09-09', source,
                             item=item)
    assert ok is True                 # the YES/NO/UNSURE verdict is unaffected
    assert 'date_span' not in item    # but the unverifiable quote is dropped


def test_verify_grounding_on_span_none(monkeypatch):
    monkeypatch.setenv('DATE_SPAN_EXTRACTION_ENABLED', '1')
    p = _new_parser(ALLOWLISTED)
    p.client = _fake_client('UNSURE\nSPAN: NONE')
    p._check_proper_noun_grounding = lambda title, source: True
    p._compact_body = lambda body: body
    item = {'title': 'Practice', 'date': '2026-08-12'}
    source = {'body': 'Practice this week as usual.', 'date': '2026-08-08'}
    ok = p._verify_grounding('Practice', '2026-08-12', source, item=item)
    assert ok is True
    assert 'date_span' not in item


def test_verify_grounding_on_not_allowlisted_stays_off(monkeypatch):
    monkeypatch.setenv('DATE_SPAN_EXTRACTION_ENABLED', '1')
    p = _new_parser(NOT_ALLOWLISTED)
    p.client = _fake_client('YES')
    p._check_proper_noun_grounding = lambda title, source: True
    p._compact_body = lambda body: body
    item = {'title': 'Fall musical auditions', 'date': '2026-09-09'}
    source = {'body': 'Auditions due September 9.', 'date': '2026-08-08'}
    ok = p._verify_grounding('Fall musical auditions', '2026-09-09', source,
                             item=item)
    assert ok is True
    call = p.client.messages.calls[0]
    assert call['max_tokens'] == 8
    assert 'date_span' not in item
