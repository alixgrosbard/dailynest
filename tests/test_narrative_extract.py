"""Narrative extraction robustness (2026-06-28 Frances incident).

The conversational-summary model is told to return {"narrative": "..."} but can
instead emit its own reasoning plus several JSON attempts ("Wait, I need to
avoid em-dashes. Let me fix that. ```json {...}"). The old code did a single
json.loads() and, on failure, dumped the ENTIRE raw blob (reasoning + fences)
into the customer's digest plaintext. _extract_narrative_text must pull the
model's final clean narrative, or return None so the caller uses the
deterministic fallback — never raw model text.
"""
from claude_parser import ClaudeParser

f = ClaudeParser._extract_narrative_text


def test_happy_path():
    assert f('{"narrative": "All good today."}') == "All good today."


def test_fenced():
    assert f('```json\n{"narrative": "Fenced."}\n```') == "Fenced."


def test_preamble_then_json():
    assert f('Here is the summary:\n{"narrative": "With preamble."}') == "With preamble."


def test_reasoning_plus_multiple_blocks_takes_final():
    """The exact Frances failure: reasoning + 3 JSON attempts; take the LAST
    (the model's final, corrected answer), not the raw blob."""
    raw = (
        '{"narrative": "First try with an em-dash -- here."}\n```\n'
        'Wait, I need to avoid em-dashes. Let me fix that.\n```json\n'
        '{"narrative": "Second try -- still bad."}\n```\n'
        'Let me correct properly.\n```json\n'
        '{"narrative": "Both Anthony and Florie start camp Monday, June 29."}'
    )
    out = f(raw)
    assert out == "Both Anthony and Florie start camp Monday, June 29."
    assert "Wait" not in out and "```" not in out and "narrative" not in out


def test_em_dash_is_stripped():
    assert "—" not in f('{"narrative": "Camp starts Monday — bring water."}')
    assert "--" not in f('{"narrative": "Camp Monday -- bring water."}')


def test_garbage_returns_none():
    """No usable narrative -> None, so the caller falls back to the
    deterministic summary instead of leaking model text."""
    assert f('I cannot help with that.') is None
    assert f('') is None
    assert f('   ') is None


def test_never_returns_reasoning_text():
    raw = "Hmm, let me think about this. The family has camp tomorrow."
    assert f(raw) is None
