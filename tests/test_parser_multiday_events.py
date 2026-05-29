"""B-5 regression: parser prompt must contain MULTI-DAY EVENT rules
so the LLM emits ONE event spanning multiple days (with end_date)
rather than:
  - N separate events on each consecutive day (clutters the digest)
  - ONE event on just the first day (parent misses the span)

Anchor cases:
  - "Spirit Week May 27 - May 31" -> ONE event, date=May 27, end_date=May 31
  - "Spring Break April 6-10" -> ONE event spanning the range
  - "Camp registration June 14-Aug 8" -> if it's the camp itself, one
    event for the span; if it's a registration WINDOW, an action item.

The parser already has the `end_date` field in the events schema (see
line 1118). What's missing is the EXPLICIT RULE telling the LLM when
to set it. Without that rule, schools that send "Spirit Week May 27-31"
end up creating 5 separate Spirit Week events (one per day) or just one
event on May 27, both of which are wrong.

These tests guard the prompt contents directly (same pattern as
test_parser_action_title_quality.py + test_parser_cancellation_rules.py
- fast, no Anthropic call, catches silent strip-outs).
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
    """Case-insensitive 'all phrases present' check."""
    lower = prompt.lower()
    return all(p.lower() in lower for p in phrases)


# ----- Section header must exist ----------------------------------

def test_prompt_has_multiday_section():
    src = _read_parser_source()
    assert 'MULTI-DAY' in src or 'MULTI DAY' in src or 'DATE RANGE' in src, (
        'parser prompt must call out MULTI-DAY / DATE RANGE event handling'
    )


# ----- Core rule: one event, use end_date -------------------------

def test_prompt_says_emit_one_event_with_end_date():
    """The bedrock rule: when an event spans a date range, emit ONE
    event with date=start, end_date=end. NOT N events, NOT just the
    first day."""
    src = _read_parser_source().lower()
    found = any(
        phrase in src
        for phrase in (
            'one event with end_date',
            'one event spanning',
            'single event with end_date',
            'emit one event',
            'one event, end_date',
        )
    )
    assert found, (
        'prompt must explicitly tell the LLM to emit ONE event with '
        'end_date set, not multiple events, for date ranges'
    )


# ----- Trigger patterns must be enumerated ------------------------

def test_prompt_lists_date_range_patterns():
    """The LLM needs concrete date-range syntax to recognize. List at
    minimum: 'May 27 - May 31', 'May 27-31', 'May 27 through 31'."""
    src = _read_parser_source()
    # At minimum mention dash-separated ranges and 'through' phrasing
    assert ('-' in src and 'through' in src.lower()) or '–' in src, (
        'prompt must mention range syntax (dash or "through")'
    )


# ----- Anchor case: Spirit Week ------------------------------------

def test_prompt_includes_spirit_week_example():
    """Spirit Week is the canonical multi-day school event. Include it
    as a concrete YES example so the LLM has a pattern to anchor on."""
    src = _read_parser_source().lower()
    assert 'spirit week' in src, (
        'prompt should include "Spirit Week" as a canonical multi-day '
        'example (most common school multi-day event)'
    )


# ----- Anti-pattern: do NOT split into N events ------------------

def test_prompt_warns_against_per_day_split():
    """Without explicit guidance the LLM may split a date range into N
    daily events (especially because rule #7 says 'each bulleted
    reminder = its own event'). The multi-day rule must override that."""
    src = _read_parser_source().lower()
    found = any(
        phrase in src
        for phrase in (
            'do not split',
            "don't split",
            'do not emit n events',
            "don't emit n events",
            'not multiple events',
            'not separate events',
            'not n daily events',
            'not one event per day',
            'do not create separate',
            "don't create separate",
        )
    )
    assert found, (
        'prompt must warn against splitting a date range into N daily '
        'events (the per-day split anti-pattern)'
    )


# ----- end_date field must be referenced --------------------------

def test_prompt_references_end_date_field():
    """The rule must name the actual field (end_date) it's instructing
    the LLM to populate."""
    src = _read_parser_source()
    assert 'end_date' in src, (
        'prompt must reference the end_date field by name in the '
        'multi-day rule (it exists in the schema; the rule must wire it up)'
    )
