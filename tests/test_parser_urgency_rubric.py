"""B-6 regression: parser prompt must contain an URGENCY rubric
clear enough that the LLM can pick HIGH / MEDIUM / LOW reliably,
instead of defaulting to MEDIUM or coin-flipping.

The existing GUIDELINES had only two lines:
  4. Permission slips and forms = HIGH urgency
  5. Payment deadlines = MEDIUM urgency

That's not enough. Without a clear rubric:
  - Everything gets tagged MEDIUM by default ("safe choice")
  - HIGH gets overused so the visual emphasis loses meaning
  - "Last chance to RSVP" (a literal urgency signal in the email)
    can still come back tagged MEDIUM

The rubric anchors HIGH on TIME-TO-DEADLINE + CONSEQUENCE, not on
item-type categories. Tests guard the rubric is present and structured.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


def _read_parser_source() -> str:
    src_path = os.path.join(
        os.path.dirname(__file__), '..', 'claude_parser.py'
    )
    with open(src_path, 'r', encoding='utf-8') as f:
        return f.read()


def _has(prompt: str, *phrases: str) -> bool:
    lower = prompt.lower()
    return all(p.lower() in lower for p in phrases)


# ----- Section header must exist ---------------------------------

def test_prompt_has_urgency_rubric_section():
    src = _read_parser_source()
    assert 'URGENCY' in src, (
        'parser prompt must call out an URGENCY rubric section by name'
    )


# ----- HIGH rule: today / tomorrow OR consequence severe ---------

def test_prompt_has_high_urgency_rule():
    src = _read_parser_source().lower()
    # HIGH should be anchored on near-term deadline OR severe consequence
    assert 'high' in src
    found = any(
        phrase in src
        for phrase in (
            'high urgency',
            'high =',
            'high:',
            'high -',
        )
    )
    assert found, 'prompt must define HIGH urgency criteria'


# ----- MEDIUM rule -----------------------------------------------

def test_prompt_has_medium_urgency_rule():
    src = _read_parser_source().lower()
    found = any(
        phrase in src
        for phrase in (
            'medium urgency',
            'medium =',
            'medium:',
            'medium -',
        )
    )
    assert found, 'prompt must define MEDIUM urgency criteria'


# ----- LOW rule --------------------------------------------------

def test_prompt_has_low_urgency_rule():
    src = _read_parser_source().lower()
    found = any(
        phrase in src
        for phrase in (
            'low urgency',
            'low =',
            'low:',
            'low -',
        )
    )
    assert found, 'prompt must define LOW urgency criteria'


# ----- Time-to-deadline anchor (today/tomorrow/days) -------------

def test_prompt_anchors_urgency_on_time_to_deadline():
    """The single most reliable urgency signal is days-to-deadline.
    The rubric must explicitly use that as an anchor."""
    src = _read_parser_source().lower()
    # Must mention days-to-deadline language somewhere in the urgency
    # section
    found_today_tomorrow = any(p in src for p in ('today', 'tomorrow'))
    found_days_window = any(
        p in src
        for p in ('within', 'days', 'this week', 'next week')
    )
    assert found_today_tomorrow and found_days_window, (
        'urgency rubric must anchor on time-to-deadline (today/tomorrow + '
        'days/weeks window)'
    )


# ----- "Last chance" / explicit urgency wording rule -------------

def test_prompt_treats_explicit_urgency_wording_as_high():
    """When the email itself signals urgency ('LAST CHANCE', 'FINAL
    REMINDER', 'URGENT'), the parser should tag HIGH regardless of
    deadline distance."""
    src = _read_parser_source().lower()
    found = any(
        phrase in src
        for phrase in (
            'last chance',
            'final reminder',
            'urgent',
            'explicit urgency',
            'signals urgency',
        )
    )
    assert found, (
        'prompt must address explicit urgency wording in the email '
        '("last chance", "final reminder", "URGENT") -> HIGH regardless '
        'of deadline distance'
    )


# ----- Don't default-MEDIUM rule ---------------------------------

def test_prompt_warns_against_default_medium():
    """Without an explicit "don't default to MEDIUM" warning, the LLM
    will hedge and tag most things MEDIUM, which neutralizes the rubric."""
    src = _read_parser_source().lower()
    found = any(
        phrase in src
        for phrase in (
            'do not default to medium',
            "don't default to medium",
            'avoid defaulting',
            'do not hedge',
            "don't hedge",
            'pick the appropriate',
            'commit to a level',
            'pick decisively',
        )
    )
    assert found, (
        'prompt must warn against default-to-MEDIUM hedging behavior so '
        'HIGH and LOW actually get used'
    )
