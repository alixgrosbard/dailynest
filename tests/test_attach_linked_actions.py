"""B-8 (render-side adoption of B-7's related_event_title field).

When the parser emits an action with related_event_title=<title>, the
digest renderer must attach that action to the matching event in the
same render pass so the parent sees them paired, not as two unconnected
rows. Mirrors the prior-art _v2_attach_brings_to_events behavior at
digest_sender.py:4368 but uses the LLM-provided explicit link instead
of word-overlap matching.

Anchor case: parser emits
  events:  [{title: "Field trip to the zoo", date: "2026-06-05", ...}]
  actions: [{task: "Sign Jack's field trip permission slip",
             deadline: "2026-06-03",
             related_event_title: "Field trip to the zoo", ...}]

After _v2_attach_linked_actions_to_events:
  actions: []   <- the linked action is consumed
  events:  [{title: "Field trip to the zoo", ...,
             _attached_actions: [<the action dict>]}]
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


@pytest.fixture
def sender():
    """A minimal DigestSender for testing the attach helper. We don't
    need a real Anthropic client / DB for these tests — the attach
    function is pure list/dict manipulation."""
    from digest_sender import DigestSender
    s = DigestSender.__new__(DigestSender)
    s.user_id = 'test-user'
    s.base_url = 'https://dailynest.io'
    return s


# ----- Happy path: exact title match ------------------------------

def test_action_with_matching_link_is_attached_to_event(sender):
    actions = [{
        'task': "Sign Jack's field trip permission slip",
        'deadline': '2026-06-03',
        'child': 'Jack',
        'related_event_title': 'Field trip to the zoo',
    }]
    events = [{
        'title': 'Field trip to the zoo',
        'date': '2026-06-05',
        'child': 'Jack',
    }]
    rem_actions, ann_events = sender._v2_attach_linked_actions_to_events(
        actions, events
    )
    # Action consumed
    assert rem_actions == [], (
        f'expected linked action removed from actions stream, got {rem_actions!r}'
    )
    # Event now carries the linked action
    assert ann_events[0].get('_attached_actions'), (
        'event should have _attached_actions populated'
    )
    assert ann_events[0]['_attached_actions'][0]['task'] == \
        "Sign Jack's field trip permission slip"


# ----- Case-insensitive match -------------------------------------

def test_case_insensitive_title_match(sender):
    actions = [{
        'task': 'RSVP for the party',
        'deadline': '2026-06-08',
        'related_event_title': "AREEF'S BIRTHDAY",
    }]
    events = [{
        'title': "Areef's Birthday",
        'date': '2026-06-10',
    }]
    rem_actions, ann_events = sender._v2_attach_linked_actions_to_events(
        actions, events
    )
    assert rem_actions == []
    assert ann_events[0].get('_attached_actions')


# ----- No link → pass through unchanged ---------------------------

def test_action_without_related_event_passes_through(sender):
    actions = [{
        'task': 'Pay tuition',
        'deadline': '2026-06-15',
        # related_event_title not set
    }]
    events = [{
        'title': 'Spring concert',
        'date': '2026-06-12',
    }]
    rem_actions, ann_events = sender._v2_attach_linked_actions_to_events(
        actions, events
    )
    assert len(rem_actions) == 1
    assert rem_actions[0]['task'] == 'Pay tuition'
    assert not ann_events[0].get('_attached_actions')


def test_action_with_null_related_event_passes_through(sender):
    actions = [{
        'task': 'Pay tuition',
        'deadline': '2026-06-15',
        'related_event_title': None,
    }]
    events = [{
        'title': 'Spring concert',
        'date': '2026-06-12',
    }]
    rem_actions, ann_events = sender._v2_attach_linked_actions_to_events(
        actions, events
    )
    assert len(rem_actions) == 1
    assert not ann_events[0].get('_attached_actions')


def test_action_with_empty_string_related_event_passes_through(sender):
    actions = [{
        'task': 'Pay tuition',
        'deadline': '2026-06-15',
        'related_event_title': '',
    }]
    events = [{'title': 'Spring concert', 'date': '2026-06-12'}]
    rem_actions, _ = sender._v2_attach_linked_actions_to_events(
        actions, events
    )
    assert len(rem_actions) == 1


# ----- No matching event → pass through ---------------------------

def test_action_with_link_but_no_matching_event_passes_through(sender):
    """The LLM might emit a link that doesn't actually appear in the
    events list (e.g. event got filtered out post-extract). The action
    should still render — better visible-but-unlinked than dropped."""
    actions = [{
        'task': 'Sign permission slip',
        'deadline': '2026-06-03',
        'related_event_title': 'Field trip to the zoo',
    }]
    events = [{'title': 'Spring concert', 'date': '2026-06-12'}]
    rem_actions, ann_events = sender._v2_attach_linked_actions_to_events(
        actions, events
    )
    assert len(rem_actions) == 1
    assert rem_actions[0]['task'] == 'Sign permission slip'
    assert not ann_events[0].get('_attached_actions')


# ----- Multiple linked actions on same event ----------------------

def test_multiple_actions_link_to_same_event(sender):
    actions = [
        {
            'task': 'Sign permission slip',
            'deadline': '2026-06-03',
            'related_event_title': 'Field trip',
        },
        {
            'task': 'Pay chaperone fee',
            'deadline': '2026-06-04',
            'related_event_title': 'Field trip',
        },
    ]
    events = [{'title': 'Field trip', 'date': '2026-06-05'}]
    rem_actions, ann_events = sender._v2_attach_linked_actions_to_events(
        actions, events
    )
    assert rem_actions == []
    assert len(ann_events[0]['_attached_actions']) == 2


# ----- Empty inputs --------------------------------------------

def test_empty_actions_returns_empty(sender):
    rem_actions, ann_events = sender._v2_attach_linked_actions_to_events(
        [], [{'title': 'Spring concert', 'date': '2026-06-12'}]
    )
    assert rem_actions == []


def test_empty_events_passes_actions_through(sender):
    actions = [{
        'task': 'Sign permission slip',
        'related_event_title': 'Field trip',
        'deadline': '2026-06-03',
    }]
    rem_actions, ann_events = sender._v2_attach_linked_actions_to_events(
        actions, []
    )
    assert len(rem_actions) == 1
    assert ann_events == []


# ----- Mixed batch: some linked, some not ------------------------

# ----- End-to-end: rendered event HTML contains "To do:" line ----

def test_rendered_event_html_contains_to_do_when_action_attached(sender):
    """Verify the wire-up actually renders. Attach a linked action,
    call _v2_render_event_row, expect 'To do:' + task text in output."""
    # Sender needs a few stubbed attrs for the renderer to not crash
    sender._fix_it_enabled = False
    sender._on_deck_enabled = False
    sender._lup_filtering_enabled = False
    sender.calendar_enabled = False
    sender._tt = None
    sender.db = None
    sender.app_meta = {'base_url': 'https://dailynest.io'}
    event = {
        'title': 'Field trip to the zoo',
        'date': '2026-06-05',
        'child': 'Jack',
        '_attached_actions': [
            {
                'task': "Sign Jack's field trip permission slip",
                'deadline': '2026-06-03',
                'child': 'Jack',
            }
        ],
    }
    # Some private deps that the renderer may touch — set safe defaults
    try:
        html = sender._v2_render_event_row(event)
    except Exception as e:
        # The event renderer pulls a lot of context; if it can't run
        # in this minimal setup, at least confirm the attached_actions
        # field reached it by checking the attribute was passed.
        # Re-raise so the test author can adjust the fixture.
        raise
    assert 'To do:' in html, (
        f'rendered event HTML missing "To do:" label for attached action.\n'
        f'output (first 500 chars): {html[:500]!r}'
    )
    assert 'permission slip' in html.lower(), (
        f'rendered event HTML missing the attached action\'s task text.\n'
        f'output (first 500 chars): {html[:500]!r}'
    )


def test_mixed_batch_only_linked_get_attached(sender):
    actions = [
        {
            'task': 'Sign permission slip',
            'deadline': '2026-06-03',
            'related_event_title': 'Field trip',
        },
        {'task': 'Pay tuition', 'deadline': '2026-06-15'},  # no link
        {
            'task': 'Random unmatched',
            'deadline': '2026-06-08',
            'related_event_title': 'Nonexistent event',  # no match
        },
    ]
    events = [{'title': 'Field trip', 'date': '2026-06-05'}]
    rem_actions, ann_events = sender._v2_attach_linked_actions_to_events(
        actions, events
    )
    # Only 'Sign permission slip' attached; other two pass through
    assert len(rem_actions) == 2
    rem_tasks = {a['task'] for a in rem_actions}
    assert rem_tasks == {'Pay tuition', 'Random unmatched'}
    assert len(ann_events[0]['_attached_actions']) == 1
    assert ann_events[0]['_attached_actions'][0]['task'] == 'Sign permission slip'
