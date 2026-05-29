"""B-4 regression: parser prompt must contain CANCELLATION /
POLARITY rules so the LLM stops creating events for things that
the email explicitly says are CANCELLED, POSTPONED, or RESCHEDULED.

Anchor problem: when a school sends "Tomorrow's field trip has been
CANCELLED — we'll communicate a new date later", the parser was
treating "Tomorrow's field trip" as event-like and emitting an
event at the original (now-cancelled) date. The parent then sees
a ghost event in the digest for something that isn't happening.

Same parent-facing failure mode for:
  - "The bake sale has been postponed to TBD"
  - "Practice is cancelled today due to weather"
  - "We've rescheduled the spring concert from May 30 to June 5"
    (must emit ONE event on June 5, NOT two events on May 30 + June 5)

These tests guard the prompt contents directly (same pattern as
test_parser_action_title_quality.py) — fast, no Anthropic call,
catches silent strip-outs.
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


# ----- Section header must exist ---------------------------------

def test_prompt_has_cancellation_section():
    src = _read_parser_source()
    assert 'CANCELLATION' in src or 'CANCELLED' in src or 'POSTPONED' in src, (
        'parser prompt must call out CANCELLATION / POSTPONED handling'
    )


# ----- Core rule: don't create event for cancelled thing ----------

def test_prompt_says_skip_cancelled_events():
    """If the email explicitly cancels an event, the parser must NOT
    emit an event for that thing at its original date."""
    src = _read_parser_source()
    # Accept any of these clear "skip" formulations
    found = any(
        phrase in src.lower()
        for phrase in (
            'do not create an event for',
            "don't create an event for",
            'do not extract a cancelled event',
            "don't extract a cancelled event",
            'skip cancelled events',
            'skip the cancelled event',
            'do not emit an event',
            "don't emit an event",
        )
    )
    assert found, (
        'parser prompt must explicitly tell the LLM not to create an '
        'event for things the email cancels'
    )


# ----- Trigger words must be enumerated --------------------------

def test_prompt_lists_cancellation_trigger_words():
    """The LLM needs concrete trigger words to recognize. List at
    minimum: cancelled, canceled, postponed."""
    src = _read_parser_source().lower()
    assert 'cancelled' in src or 'canceled' in src, (
        'prompt must include "cancelled"/"canceled" as a trigger word'
    )
    assert 'postponed' in src, (
        'prompt must include "postponed" as a trigger word'
    )


# ----- Reschedule rule: emit ONE event at the NEW date ------------

def test_prompt_handles_reschedule_to_new_date():
    """When an email reschedules X from May 30 to June 5, the parser
    must emit ONE event at June 5, not two events and not the old date."""
    src = _read_parser_source().lower()
    found = any(
        phrase in src
        for phrase in (
            'rescheduled',
            'moved to',
            'new date',
        )
    )
    assert found, 'prompt must address reschedule/new-date handling'
    # And it must say to use the NEW date, not the original
    found_new_date_rule = any(
        phrase in src
        for phrase in (
            'use the new date',
            'use the new',
            'emit one event at the new',
            'one event at the new',
            'only at the new',
            'not the old',
            'not the original',
        )
    )
    assert found_new_date_rule, (
        'prompt must say to use the NEW date (not the old/original) when '
        'an email reschedules an event'
    )


# ----- Cancellation of known event → schedule_change, not event --

def test_prompt_routes_cancellation_to_schedule_changes():
    """When the cancellation is meaningful (parent already had the
    original event in mind), routing it through schedule_changes as
    a 'closure' is the right surface — it shows up in the schedule-
    changes section rather than ghosting a cancelled event."""
    src = _read_parser_source().lower()
    # Either explicit routing instruction, or a clear mention that
    # cancellations can flow through schedule_changes
    found = any(
        phrase in src
        for phrase in (
            'schedule_change',
            'schedule change',
            'closure',
        )
    )
    assert found, (
        'prompt must mention routing cancellations through '
        'schedule_changes (type=closure) as the right surface'
    )


# ----- "TBD" / "new date will be communicated" → no event --------

def test_prompt_handles_cancellation_without_new_date():
    """When email says 'cancelled, new date TBD', emit NOTHING (no
    event, no action item). The original is dead and we don't have
    a replacement."""
    src = _read_parser_source().lower()
    found = any(
        phrase in src
        for phrase in (
            'tbd',
            'to be determined',
            'no new date',
            'no replacement',
            'communicated later',
            'will be announced',
            'no event',
        )
    )
    assert found, (
        'prompt must address the cancellation-without-replacement case '
        '(TBD / communicated later / no replacement date)'
    )
