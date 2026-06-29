"""Gating + assembly tests for rule 2k (CAMP MILESTONE / SPECIAL DAYS).

The rule-2k text is a DARK addition to the core parser prompt — it touches
EVERY extraction on deploy, so it must be double-gated:
  (1) default-OFF env flag CAMP_MILESTONE_PROMPT, AND
  (2) the user's email in CAMP_MILESTONE_PROMPT_ALLOWLIST (founder + Frances).

We can't unit-test the model's behavior. What we CAN (and must) guard is the
gating + assembly: the rule text is present in the assembled prompt only for an
allowlisted user with the flag on, and the prompt is BYTE-IDENTICAL to the
flag-off prompt for every other case. A wrong-date regression on the fleet is
the whole reason this ships dark, so the off-path byte-identity is the bedrock
assertion here.
"""
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from claude_parser import (
    ClaudeParser,
    CAMP_MILESTONE_PROMPT_ALLOWLIST,
    _CAMP_MILESTONE_RULE_2K,
)


ALLOWLISTED = 'alixgrosbard@gmail.com'
NOT_ALLOWLISTED = 'someone.else@gmail.com'

# A camp-shaped email so the prompt assembly path is exercised realistically.
_EMAIL = {
    'id': 'm1',
    'sender': 'Camp Walden <info@campwalden.org>',
    'subject': 'Summer at Camp Walden',
    'body': 'Visiting day is July 19. Phone calls every Sunday at 2pm.',
    'date': 'Mon, 15 Jun 2026 09:00:00 -0400',
}


class _FakeResp:
    """Minimal stand-in for an Anthropic response object."""
    stop_reason = 'end_turn'

    def __init__(self):
        block = types.SimpleNamespace(text='{"events": [], "action_items": [], '
                                           '"schedule_changes": [], "items_to_bring": []}')
        self.content = [block]


def _capture_prompt(user_email):
    """Build a ClaudeParser, run _parse_batch with the client mocked to record
    the prompt, and return the assembled prompt string."""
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
        monkeypatch.delenv('CAMP_MILESTONE_PROMPT', raising=False)
    else:
        monkeypatch.setenv('CAMP_MILESTONE_PROMPT', value)


# ---- The rule text only appears when flag ON *and* user allowlisted --------

def test_rule_2k_present_when_flag_on_and_allowlisted(monkeypatch):
    _set_flag(monkeypatch, 'on')
    prompt = _capture_prompt(ALLOWLISTED)
    assert '2k. CAMP MILESTONE / SPECIAL DAYS' in prompt
    assert 'PHONE-CALL DAYS' in prompt
    assert _CAMP_MILESTONE_RULE_2K in prompt
    # It must slot between rule 2h and rule 2i.
    assert prompt.index('2k. CAMP MILESTONE') < prompt.index('2i. INVITATION-SERVICE')
    assert prompt.index('2h. MULTI-DAY') < prompt.index('2k. CAMP MILESTONE')


# ---- Off-path is byte-identical across every non-active combination --------

def test_off_paths_are_byte_identical(monkeypatch):
    # Baseline: flag explicitly off, allowlisted user.
    _set_flag(monkeypatch, '0')
    baseline = _capture_prompt(ALLOWLISTED)
    assert '2k. CAMP MILESTONE' not in baseline

    # Flag unset entirely, allowlisted user.
    _set_flag(monkeypatch, None)
    assert _capture_prompt(ALLOWLISTED) == baseline

    # Flag ON but user NOT allowlisted.
    _set_flag(monkeypatch, 'on')
    assert _capture_prompt(NOT_ALLOWLISTED) == baseline

    # Flag ON but no user_email at all (call sites that don't pass it).
    assert _capture_prompt(None) == baseline

    # Flag explicitly off-valued ('false'), allowlisted user.
    _set_flag(monkeypatch, 'false')
    assert _capture_prompt(ALLOWLISTED) == baseline


# ---- The ON prompt differs from the OFF prompt ONLY by the rule-2k block ----

def test_on_prompt_is_off_prompt_plus_rule_block(monkeypatch):
    _set_flag(monkeypatch, '0')
    off = _capture_prompt(ALLOWLISTED)
    _set_flag(monkeypatch, 'on')
    on = _capture_prompt(ALLOWLISTED)
    assert on != off
    # Removing exactly the inserted block recovers the off prompt.
    assert on.replace(_CAMP_MILESTONE_RULE_2K, '', 1) == off


# ---- Allowlist membership is exactly founder + Frances ---------------------

def test_allowlist_membership():
    assert CAMP_MILESTONE_PROMPT_ALLOWLIST == frozenset({
        'alixgrosbard@gmail.com', 'francesmfontaine@gmail.com'})


# ---- The rule must not weaken the never-invent-a-date guarantee -------------

def test_rule_text_reinforces_never_invent_date():
    txt = _CAMP_MILESTONE_RULE_2K.lower()
    assert 'never overrides rule 1' in txt
    assert 'do not invent or guess a date' in txt
    assert 'abstain' in txt
    # No em-dashes (suburban-mom audience + house style).
    assert '—' not in _CAMP_MILESTONE_RULE_2K
