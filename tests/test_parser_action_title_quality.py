"""B-3 regression: parser prompt must contain explicit ACTION ITEM
TITLE QUALITY guidance so the LLM stops emitting bare-verb titles like
"Give cards" when the email says "Give thank-you cards to teachers
on Friday".

These tests assert the prompt string contains the title-quality
section and the canonical good/bad examples. They are regression guards
— if a future edit strips the guidance, these tests catch it before
the digest goes out with another "Give cards" subject line.

Anchor case: Alix's 2026-05-28 digest subject was
  "DailyNest: Give cards this Friday tomorrow."
B-1 + B-2 fixed the trailing-time-ref ("this Friday"), but the bare
"Give cards" title was still too generic to be a useful subject. B-3
adds the title-quality rule + concrete examples to the parser prompt.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


@pytest.fixture(scope='module')
def parser_prompt():
    """Read the parser prompt directly from source. The main prompt
    is an f-string literal inside ClaudeParser._parse_batch
    (claude_parser.py:849+). Testing the source content directly is
    simpler than instantiating + invoking the parser and catches the
    same regression: 'did someone strip the title-quality guidance?'
    """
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

def test_prompt_has_action_item_title_quality_section(parser_prompt):
    assert 'ACTION ITEM TITLE QUALITY' in parser_prompt


# ----- Core rule: task MUST be specific ---------------------------

def test_prompt_says_task_must_be_specific(parser_prompt):
    assert _has(parser_prompt, 'task MUST be specific')


# ----- Anti-pattern: bare verbs ------------------------------------

def test_prompt_warns_against_bare_verb_titles(parser_prompt):
    """The whole point of B-3: bare verbs like 'Give cards' / 'Bring
    forms' / 'Sign permission' are not useful subject lines."""
    assert _has(parser_prompt, 'bare verb')


# ----- Canonical good example (the Alix case) ----------------------

def test_prompt_includes_give_thankyou_cards_example(parser_prompt):
    """Concrete example: 'Give thank-you cards to teachers' (good) vs
    'Give cards' (bad). This is the exact case Alix flagged."""
    assert 'Give thank-you cards to teachers' in parser_prompt


def test_prompt_calls_out_give_cards_as_bad(parser_prompt):
    """Negative example: 'Give cards' must appear as a BAD example so
    the LLM recognizes the pattern to avoid. Check the line that
    explicitly marks it with a 'NO:' / 'avoid' / 'anti-pattern' label."""
    assert 'Give cards' in parser_prompt
    # The explicit bad-example line must exist somewhere in the prompt.
    # Accept any of the common negative-example markers paired with the
    # phrase "Give cards" on the same line.
    found_bad_line = any(
        ('Give cards' in line and any(
            marker in line.lower()
            for marker in ('no:', 'avoid', 'wrong:', 'bad:', 'never:')
        ))
        for line in parser_prompt.splitlines()
    )
    assert found_bad_line, (
        'expected an explicit BAD-marker line containing "Give cards" '
        '(e.g. "NO: Give cards") so the LLM clearly sees the anti-pattern'
    )


# ----- Core rule: include the object + recipient ------------------

def test_prompt_says_include_object_and_recipient(parser_prompt):
    """A good task title names WHAT (the object) and FOR WHOM
    (recipient/context). 'Give cards' has neither; 'Give thank-you
    cards to teachers' has both."""
    # The prompt should explicitly mention naming the object/item AND
    # the recipient/context. Accept either phrasing.
    assert _has(parser_prompt, 'object') or _has(parser_prompt, 'what'), \
        'prompt must instruct to name WHAT the task is about'
    assert any(
        token in parser_prompt.lower()
        for token in ('recipient', 'who', 'for whom', 'audience', 'context')
    ), 'prompt must instruct to name WHO/CONTEXT the task is for'


# ----- Don't strip out the date — that's a separate field ---------

def test_prompt_warns_against_trailing_date_in_task(parser_prompt):
    """The deadline lives in its own field. Putting 'on Friday' /
    'tomorrow' / etc. in the task itself collides with subject-line
    composition (B-1 anchor case). The prompt must say so."""
    assert _has(parser_prompt, 'deadline')
    # Must explicitly warn against duplicating date/time refs in the task
    assert any(
        phrase in parser_prompt.lower()
        for phrase in (
            'do not include the date',
            "don't include the date",
            'no trailing',
            'no date in the task',
            'date lives in',
            'deadline lives in',
            'deadline field',
            'separate field',
            'its own field',
            'never include a trailing date',
            'never put a trailing date',
        )
    ), 'prompt must warn against putting trailing date refs in the task field'
