"""FIX A — CAMP STAFF/RECAP CONTENT NEVER MINTS EVENTS.

Two layers ride the CAMP_ACTION_REQUIRED_EXTRACTION flag (default OFF):
  (1) rule 2l in the parser prompt (extract only parent-action / attendance
      dated logistics from a camp recap; never staff-recognition/awards, adult
      parties, activity recaps, or out-of-division events);
  (2) a deterministic post-extraction backstop (apply_camp_staff_content_guard)
      that hides staff-recognition-shaped camp events with NO fulfill signal at
      birth (recoverable, reason 'camp_staff_content').

Anchor: SLDC's 'Week 2 Recap and Week 3 Special Events' minted a 'Staff
SuPEERior Awards & DJ Dance Party' camper event with a +Calendar button.
"""
import types

import pytest

from claude_parser import (
    ClaudeParser,
    _CAMP_RECAP_RULE_2L,
    apply_camp_staff_content_guard,
    _item_is_camp_staff_content,
)


PROVENANCE_USER = 'alixgrosbard@gmail.com'
_CAMP_SENDER = 'SLDC <friends@sldc.com>'

_EMAIL = {
    'id': 'm1',
    'sender': _CAMP_SENDER,
    'subject': 'Week 2 Recap and Week 3 Special Events',
    'body': 'Staff SuPEERior Awards & DJ Dance Party on Friday. Picture Day Tuesday.',
    'date': 'Mon, 06 Jul 2026 09:00:00 -0400',
}


class _FakeResp:
    stop_reason = 'end_turn'

    def __init__(self):
        block = types.SimpleNamespace(
            text='{"events": [], "action_items": [], '
                 '"schedule_changes": [], "items_to_bring": []}')
        self.content = [block]


def _capture_prompt(user_email):
    captured = {}

    class _FakeMessages:
        def create(self, **kwargs):
            captured['prompt'] = kwargs['messages'][0]['content']
            return _FakeResp()

    parser = ClaudeParser(
        user_name='Alix',
        known_children=[{'name': 'Bodie'}],
        user_email=user_email,
        timezone='America/New_York',
    )
    parser.client = types.SimpleNamespace(messages=_FakeMessages())
    parser._parse_batch([dict(_EMAIL)])
    return captured['prompt']


def _set_flag(monkeypatch, value):
    if value is None:
        monkeypatch.delenv('CAMP_ACTION_REQUIRED_EXTRACTION', raising=False)
    else:
        monkeypatch.setenv('CAMP_ACTION_REQUIRED_EXTRACTION', value)


# ---- Prompt layer -----------------------------------------------------------

def test_rule_2l_present_when_flag_on(monkeypatch):
    _set_flag(monkeypatch, 'on')
    prompt = _capture_prompt(PROVENANCE_USER)
    assert '2l. CAMP RECAP / NEWSLETTER' in prompt
    assert _CAMP_RECAP_RULE_2L in prompt
    assert 'STAFF-RECOGNITION' in prompt


def test_rule_2l_absent_when_flag_off(monkeypatch):
    _set_flag(monkeypatch, None)   # default OFF
    prompt = _capture_prompt(PROVENANCE_USER)
    assert '2l. CAMP RECAP / NEWSLETTER' not in prompt
    assert _CAMP_RECAP_RULE_2L not in prompt


def test_rule_2l_absent_when_flag_explicit_off(monkeypatch):
    _set_flag(monkeypatch, 'off')
    prompt = _capture_prompt(PROVENANCE_USER)
    assert _CAMP_RECAP_RULE_2L not in prompt


# ---- Deterministic backstop -------------------------------------------------

def _ev(title, desc='', sender=_CAMP_SENDER, activity_type='camp'):
    return {
        'title': title,
        'description': desc,
        'date': '2026-07-10',
        'child_name': 'Unknown',
        'source_sender': sender,
        'source_email_id': 'm1',
        'activity_type': activity_type,
    }


def test_supeerior_shape_is_staff_content():
    assert _item_is_camp_staff_content(
        _ev('Staff SuPEERior Awards & DJ Dance Party'))


def test_staff_appreciation_is_staff_content():
    assert _item_is_camp_staff_content(_ev('Staff Appreciation Awards Night'))
    assert _item_is_camp_staff_content(_ev('Counselor of the Week Recognition'))


def test_dress_camper_survives_backstop():
    # A real fulfill day (spirit day) is never hidden, even if it mentions staff.
    assert not _item_is_camp_staff_content(
        _ev('Dress camper in FIFA jersey for World Cup Day'))


def test_visiting_day_not_staff_content():
    assert not _item_is_camp_staff_content(_ev('Visiting Day - Spring Lake Day Camp'))


def test_picture_day_not_staff_content():
    assert not _item_is_camp_staff_content(_ev('Picture Day'))


def test_guard_hides_staff_event_recoverably():
    pd = {
        'events': [
            _ev('Staff SuPEERior Awards & DJ Dance Party'),
            _ev('Dress camper in FIFA jersey for World Cup Day'),
            _ev('Picture Day'),
        ],
    }
    n = apply_camp_staff_content_guard(pd)
    assert n == 1
    kept = [e['title'] for e in pd['events']]
    assert 'Staff SuPEERior Awards & DJ Dance Party' not in kept
    assert 'Dress camper in FIFA jersey for World Cup Day' in kept
    assert 'Picture Day' in kept
    # Hidden, not deleted — sidecar carries it with the recoverable reason.
    hidden = pd.get('_hidden_events') or []
    assert len(hidden) == 1
    assert hidden[0]['title'] == 'Staff SuPEERior Awards & DJ Dance Party'
    assert hidden[0]['hidden_reason'] == 'camp_staff_content'


def test_guard_ignores_non_camp_staff_event():
    # A staff-award event from a NON-camp sender is not this guard's concern.
    ev = _ev('Staff Awards Gala', sender='hr@company.com', activity_type='')
    pd = {'events': [ev]}
    n = apply_camp_staff_content_guard(pd)
    assert n == 0
    assert pd['events'] == [ev]


def test_guard_noop_on_empty():
    pd = {'events': []}
    assert apply_camp_staff_content_guard(pd) == 0
    assert apply_camp_staff_content_guard({}) == 0
