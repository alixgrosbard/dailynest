"""CHILD ASSIGNMENT — NO-FABRICATION rule present in the extraction prompt.

Founder ground truth (jpkafenbaum): NYC "3K registration" emails that named no
child ("your child") were parsed with a roster kid's name sewn into BOTH the
title ("...Spencer's 3K registration...") and child_name. The prior prompt only
forbade names OUTSIDE the roster; it never covered the case where the email
names NO kid and the model picks a roster kid to fill in.

We can't unit-test the model, but we CAN assert the prompt now carries the
explicit no-fabrication instruction (never write a kid name unless it literally
appears in the source; use Family/Unknown with no name prefix otherwise).
"""
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from claude_parser import ClaudeParser


_EMAIL = {
    'id': 'm1',
    'sender': 'Pre-K Center Midtown East <prek@example.org>',
    'subject': 'East 57th 3K Acceptance',
    'body': 'Congratulations! You have accepted a seat. Bring your child to '
            'registration.',
    'date': 'Mon, 15 Jun 2026 09:00:00 -0400',
}


class _FakeResp:
    stop_reason = 'end_turn'

    def __init__(self):
        block = types.SimpleNamespace(text='{"events": [], "action_items": [], '
                                           '"schedule_changes": [], "items_to_bring": []}')
        self.content = [block]


def _capture_prompt(children):
    captured = {}

    class _FakeMessages:
        def create(self, **kwargs):
            captured['prompt'] = kwargs['messages'][0]['content']
            return _FakeResp()

    parser = ClaudeParser(
        user_name='JP',
        known_children=children,
        user_email='jp@example.com',
        timezone='America/New_York',
    )
    parser.client = types.SimpleNamespace(messages=_FakeMessages())
    parser._parse_batch([dict(_EMAIL)])
    return captured['prompt']


def test_no_fabrication_rule_present_multi_kid():
    p = _capture_prompt([{'name': 'Julian'}, {'name': 'Mason'},
                         {'name': 'Spencer'}])
    assert 'NO-FABRICATION RULE' in p
    assert 'EXACT name literally appears in the' in p
    assert "source email's subject or body" in p
    assert 'your child' in p
    # The concrete title guidance the fabrication violated.
    assert 'NOT "Complete Spencer\'s 3K registration packet"' in p


def test_no_fabrication_rule_present_single_kid():
    # The rule must fire even for a one-kid family (the tempting default).
    p = _capture_prompt([{'name': 'Julian'}])
    assert 'NO-FABRICATION RULE' in p
    assert 'even if the family has only one kid' in p
