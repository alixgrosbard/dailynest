"""#266 — the parser prompt must not contradict the Family/Unknown rule.

The prompt stated the correct rule once (child = specific kid; "Family"
ONLY for genuinely whole-family content; "Unknown" when it's about a kid
but which kid is unknowable; never a catch-all) — and then contradicted it
six times in schema examples ('"child": "Child's name or Family"' and
'or "Family" if uncertain'), teaching the model exactly the catch-all the
founder banned. Founder approved the deletion 2026-07-29. This guard pins
the contradiction class dead: any reappearance of the wrong binary
("name or Family" with no Unknown alternative) fails CI.
"""
import re
from pathlib import Path

SOURCE = (Path(__file__).parent.parent / "claude_parser.py").read_text()


def test_no_child_name_or_family_binary_in_schema_examples():
    # The banned pattern: a child field example offering ONLY name-or-Family.
    assert '"child": "Child\'s name or Family"' not in SOURCE


def test_no_or_family_if_uncertain_instruction():
    assert re.search(r'or\s+"Family"\s+if\s+uncertain', SOURCE) is None


def test_every_child_schema_example_mentions_unknown():
    """Any schema example line for the child field must model the full
    vocabulary (Unknown included), not the wrong binary."""
    for line in SOURCE.splitlines():
        if '"child": "Child' in line:
            assert "Unknown" in line, f"child example lacks Unknown: {line!r}"
            assert "whole-family" in line, f"Family not scoped: {line!r}"


def test_correct_rule_still_present_and_unique_authority():
    # The one true rule survives: Family is positive, never a catch-all.
    assert 'not a catch-all for ambiguity' in SOURCE
    # And the media example no longer offers bare or-Family.
    assert '"Jack" or "Lucie" or "Family",' not in SOURCE
