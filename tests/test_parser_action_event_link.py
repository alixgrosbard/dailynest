"""B-7 regression: parser must populate a `related_event_title`
field on action items when the action is a prerequisite for an event
emitted from the same email.

Why this matters: when a school sends "Field Trip June 5 — permission
slip due June 3", the parser correctly emits an event AND an action
item, but the digest renders them as two unconnected items. The parent
has to mentally re-link them every read.

Approach: parser-side hint, render-side adoption later.
  - Schema gains action_items[].related_event_title (string or null)
  - Parser prompt has ACTION-EVENT LINKING rules telling the LLM
    when to populate the field
  - Render side can group/decorate later using this hint
  - When no link, field stays null — no migration needed

These tests guard the prompt + schema contain the linkage guidance.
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

def test_prompt_has_action_event_linking_section():
    src = _read_parser_source()
    assert 'ACTION-EVENT LINKING' in src or 'ACTION-EVENT LINK' in src, (
        'parser prompt must call out ACTION-EVENT LINKING rules so the '
        'LLM knows when an action item is tied to a specific event'
    )


# ----- Schema must declare related_event_title field --------------

def test_action_items_schema_has_related_event_title_field():
    """The field has to exist in the action_items schema block so the
    LLM emits it. Asserting against the source string catches silent
    schema strip-outs."""
    src = _read_parser_source()
    assert 'related_event_title' in src, (
        'action_items schema must include a related_event_title field'
    )


# ----- Schema description must guide when to populate ------------

def test_related_event_title_has_clear_description():
    """The field's schema description should explain when to populate
    it (when action is tied to an event in the same email)."""
    src = _read_parser_source()
    # Find the line with the field declaration
    field_lines = [
        line for line in src.splitlines()
        if 'related_event_title' in line and '"related_event_title"' in line
    ]
    assert field_lines, 'expected "related_event_title" in a schema line'
    # The schema line should mention 'event' and either 'null' or 'tied' or
    # 'when' so the LLM understands the conditional semantics.
    description = ' '.join(field_lines).lower()
    assert any(
        word in description
        for word in ('null', 'when', 'tied', 'linked', 'related', 'prerequisite')
    ), (
        f'related_event_title schema description must hint at conditional '
        f'use (null when not tied). got: {description!r}'
    )


# ----- Permission-slip example must be in the prompt -------------

def test_prompt_includes_permission_slip_example():
    """Permission slip + field trip is the canonical pair. Include it
    as a concrete YES example so the LLM has an anchor."""
    src = _read_parser_source().lower()
    assert 'permission slip' in src and 'field trip' in src, (
        'prompt must include a permission-slip + field-trip example to '
        'anchor the linking rule'
    )


# ----- Same-email constraint -------------------------------------

def test_prompt_constrains_linking_to_same_email():
    """The linking is intra-email only. We can't reliably link across
    emails (different LLM batches, different context). The rule must
    say so to prevent false cross-email links."""
    src = _read_parser_source().lower()
    found = any(
        phrase in src
        for phrase in (
            'same email',
            'in the same email',
            'within the same email',
            'this email',
            'only when emitted from the same',
        )
    )
    assert found, (
        'rule must constrain linking to actions+events emitted from the '
        'SAME email — don\'t try to link across the batch'
    )


# ----- Don't link unrelated actions ------------------------------

def test_prompt_warns_against_overlinking():
    """Without a guardrail, the LLM might link any action to any event
    that happens to be on a nearby date. The rule must require that
    the action is a PREREQUISITE for the event."""
    src = _read_parser_source().lower()
    found = any(
        phrase in src
        for phrase in (
            'prerequisite',
            'required for',
            'directly tied',
            'directly enables',
            'must complete before',
            'without which',
            'condition for attending',
        )
    )
    assert found, (
        'rule must require a prerequisite/causal relationship before '
        'linking (not just coincidental same-week timing)'
    )


# ----- Null-when-unlinked default --------------------------------

def test_prompt_says_null_when_unlinked():
    """Most action items have no related event. The field defaults to
    null. The rule must say so explicitly to prevent the LLM from
    inventing weak links."""
    src = _read_parser_source().lower()
    found = any(
        phrase in src
        for phrase in (
            'null when',
            'null if',
            'leave null',
            'omit',
            'default to null',
            'set to null',
        )
    )
    assert found, (
        'rule must say to leave related_event_title NULL when the action '
        'has no clear event prerequisite'
    )
