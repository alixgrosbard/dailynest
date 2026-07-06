"""Gating + assembly tests for rule 2k (CAMP MILESTONE / SPECIAL DAYS).

The rule-2k text is a DARK addition to the core parser prompt — it touches
EVERY extraction on deploy. As of task #15 its capture is physically
INSEPARABLE from its phantom-date net: the block is emitted ONLY when
date_provenance.provenance_enabled(user) is True, so every milestone date it
mints is grounded by strip_guessed_dates downstream. The old divergent
CAMP_MILESTONE_PROMPT_ALLOWLIST (which let Frances mint milestone dates with NO
provenance net) has been DELETED. CAMP_MILESTONE_PROMPT survives only as an
INDEPENDENT env kill switch layered on top.

We can't unit-test the model's behavior. What we CAN (and must) guard is the
gating + assembly: the rule text appears only when provenance is on for the
user AND the env kill switch isn't off, and the prompt is BYTE-IDENTICAL to the
off prompt otherwise. A wrong-date regression on the fleet is the whole reason
this ships behind provenance, so the off-path byte-identity is the bedrock
assertion here.
"""
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from claude_parser import ClaudeParser, _CAMP_MILESTONE_RULE_2K


# alix is in date_provenance.DATE_PROVENANCE_ALLOWLIST, so provenance is ON for
# her with the env unset. NOT_PROVENANCE is a user not in that allowlist.
PROVENANCE_USER = 'alixgrosbard@gmail.com'
NOT_PROVENANCE = 'someone.else@gmail.com'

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


def _set_kill(monkeypatch, value):
    if value is None:
        monkeypatch.delenv('CAMP_MILESTONE_PROMPT', raising=False)
    else:
        monkeypatch.setenv('CAMP_MILESTONE_PROMPT', value)


def _set_provenance(monkeypatch, value):
    if value is None:
        monkeypatch.delenv('DATE_PROVENANCE_ENABLED', raising=False)
    else:
        monkeypatch.setenv('DATE_PROVENANCE_ENABLED', value)


# ---- Emitted when provenance is ON (allowlist user, env unset) --------------

def test_rule_2k_present_when_provenance_on(monkeypatch):
    _set_kill(monkeypatch, None)        # kill switch default (ON)
    _set_provenance(monkeypatch, None)  # provenance default (allowlist -> ON for alix)
    prompt = _capture_prompt(PROVENANCE_USER)
    assert '2k. CAMP MILESTONE / SPECIAL DAYS' in prompt
    assert 'PHONE-CALL DAYS' in prompt
    assert _CAMP_MILESTONE_RULE_2K in prompt
    # It must slot between rule 2h and rule 2i.
    assert prompt.index('2k. CAMP MILESTONE') < prompt.index('2i. INVITATION-SERVICE')
    assert prompt.index('2h. MULTI-DAY') < prompt.index('2k. CAMP MILESTONE')


# ---- NOT emitted when provenance is OFF for the user ------------------------

def test_rule_2k_absent_when_provenance_off(monkeypatch):
    _set_kill(monkeypatch, None)          # kill switch ON, doesn't matter
    _set_provenance(monkeypatch, 'off')   # explicit provenance kill -> OFF for everyone
    prompt = _capture_prompt(PROVENANCE_USER)
    assert '2k. CAMP MILESTONE' not in prompt


def test_rule_2k_absent_for_non_provenance_user(monkeypatch):
    _set_kill(monkeypatch, None)
    _set_provenance(monkeypatch, None)    # default -> only allowlist users get it
    prompt = _capture_prompt(NOT_PROVENANCE)
    assert '2k. CAMP MILESTONE' not in prompt


# ---- Fleet provenance ramp brings a non-allowlist user in -------------------

def test_rule_2k_present_when_provenance_fleet_on(monkeypatch):
    _set_kill(monkeypatch, None)
    _set_provenance(monkeypatch, 'on')    # fleet ramp -> provenance ON for all
    prompt = _capture_prompt(NOT_PROVENANCE)
    assert '2k. CAMP MILESTONE' in prompt


# ---- CAMP_MILESTONE_PROMPT is an INDEPENDENT kill switch on top -------------

def test_kill_switch_suppresses_even_with_provenance_on(monkeypatch):
    _set_provenance(monkeypatch, 'on')    # provenance ON (fleet)
    _set_kill(monkeypatch, 'off')         # but the kill switch is off-value
    prompt = _capture_prompt(PROVENANCE_USER)
    assert '2k. CAMP MILESTONE' not in prompt


# ---- Off-paths are byte-identical to each other -----------------------------

def test_off_paths_are_byte_identical(monkeypatch):
    # Baseline: provenance off, allowlisted user.
    _set_kill(monkeypatch, None)
    _set_provenance(monkeypatch, 'off')
    baseline = _capture_prompt(PROVENANCE_USER)
    assert '2k. CAMP MILESTONE' not in baseline

    # Kill switch off-valued, provenance on -> still no block, same prompt.
    _set_provenance(monkeypatch, 'on')
    _set_kill(monkeypatch, 'false')
    assert _capture_prompt(PROVENANCE_USER) == baseline

    # Provenance default, non-allowlist user, kill switch default.
    _set_provenance(monkeypatch, None)
    _set_kill(monkeypatch, None)
    assert _capture_prompt(NOT_PROVENANCE) == baseline

    # No user_email at all (call sites that don't pass it) -> provenance False.
    assert _capture_prompt(None) == baseline


# ---- ON prompt differs from OFF prompt ONLY by the rule-2k block ------------

def test_on_prompt_is_off_prompt_plus_rule_block(monkeypatch):
    _set_kill(monkeypatch, None)
    _set_provenance(monkeypatch, 'off')
    off = _capture_prompt(PROVENANCE_USER)
    _set_provenance(monkeypatch, None)   # provenance ON for alix
    on = _capture_prompt(PROVENANCE_USER)
    assert on != off
    # Removing exactly the inserted block recovers the off prompt.
    assert on.replace(_CAMP_MILESTONE_RULE_2K, '', 1) == off


# ---- The divergent allowlist is DELETED -------------------------------------

def test_allowlist_symbol_deleted():
    import claude_parser
    assert not hasattr(claude_parser, 'CAMP_MILESTONE_PROMPT_ALLOWLIST')


# ---- Rule text: never-invent guarantee, camp-name requirement, no "Family" --

def test_rule_text_reinforces_never_invent_date():
    txt = _CAMP_MILESTONE_RULE_2K.lower()
    assert 'never overrides rule 1' in txt
    assert 'do not invent or guess a date' in txt
    assert 'abstain' in txt
    # No em-dashes (suburban-mom audience + house style).
    assert '—' not in _CAMP_MILESTONE_RULE_2K


def test_rule_text_requires_camp_name_in_title():
    txt = _CAMP_MILESTONE_RULE_2K
    assert 'TITLE MUST NAME THE CAMP' in txt
    assert "First day of camp - Ramapo Country Day Camp" in txt \
        or 'Visiting Day - Camp Walden' in txt


def test_rule_text_drops_family_attribution():
    # Whole-camp days must be left blank/null, NOT set to "Family".
    txt = _CAMP_MILESTONE_RULE_2K
    assert 'blank/null' in txt.lower()
    # The old instruction to use "Family" for multi-kid camp days is gone.
    assert 'use "Family"' not in txt
    assert 'Do NOT set it to "Family"' in txt
