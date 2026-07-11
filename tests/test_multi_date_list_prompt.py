"""Gating + assembly tests for rule 2m (MULTI-DATE LISTS) and its deterministic
ordinal-strip backstop (flag MULTI_DATE_LIST_EXTRACTION, default OFF).

We can't unit-test the model's behavior. What we guard here is the prompt
gating/assembly: the 2m rule text appears ONLY when the flag is on, and the
prompt is byte-identical to the off prompt otherwise.
"""
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from claude_parser import ClaudeParser, _MULTI_DATE_LIST_RULE_2M


_EMAIL = {
    'id': 'm1',
    'sender': 'Silver Music <info@silvermusic.org>',
    'subject': 'Summer Lesson Package',
    'body': 'Playing Party Dates: June 28, July 19, August 9 from 1-2pm at 72nd St.',
    'date': 'Wed, 01 Jul 2026 09:00:00 -0400',
}


class _FakeResp:
    stop_reason = 'end_turn'

    def __init__(self):
        block = types.SimpleNamespace(
            text='{"events": [], "action_items": [], '
                 '"schedule_changes": [], "items_to_bring": []}')
        self.content = [block]


def _capture_prompt(user_email='karyn.marciniak@gmail.com'):
    captured = {}

    class _FakeMessages:
        def create(self, **kwargs):
            captured['prompt'] = kwargs['messages'][0]['content']
            return _FakeResp()

    parser = ClaudeParser(
        user_name='Karyn',
        known_children=[{'name': 'Etta'}, {'name': 'Hazel'}],
        user_email=user_email,
        timezone='America/New_York',
    )
    parser.client = types.SimpleNamespace(messages=_FakeMessages())
    parser._parse_batch([dict(_EMAIL)])
    return captured['prompt']


def _set_flag(monkeypatch, value):
    if value is None:
        monkeypatch.delenv('MULTI_DATE_LIST_EXTRACTION', raising=False)
    else:
        monkeypatch.setenv('MULTI_DATE_LIST_EXTRACTION', value)


def test_rule_2m_present_when_flag_on(monkeypatch):
    _set_flag(monkeypatch, 'on')
    prompt = _capture_prompt()
    assert '2m. MULTI-DATE LISTS' in prompt
    assert 'NEVER INVENT ORDINALS' in prompt
    assert _MULTI_DATE_LIST_RULE_2M in prompt


def test_rule_2m_absent_when_flag_off(monkeypatch):
    _set_flag(monkeypatch, None)  # default OFF
    prompt = _capture_prompt()
    assert '2m. MULTI-DATE LISTS' not in prompt


def test_off_path_byte_identical(monkeypatch):
    _set_flag(monkeypatch, None)
    off1 = _capture_prompt()
    _set_flag(monkeypatch, '0')
    off2 = _capture_prompt()
    assert off1 == off2
    # And turning it on genuinely changes the prompt (guards against a no-op).
    _set_flag(monkeypatch, '1')
    on = _capture_prompt()
    assert on != off1
    assert len(on) > len(off1)
