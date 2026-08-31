"""The standing voice rule must stay loud in every copy sessions actually read.

WHY THIS EXISTS

Alix had to say it again on 2026-08-31: sessions still dump play-by-plays.
Those replies refill the next turn as Conversation and she pays twice.
The rule already lived in three files and sessions still recapped, because
other instructions tell agents to restate what they did.

This test does not check that a session is short. It checks that the three
copies she relies on still name the money reason and still say this rule
beats a recap instruction. If one copy goes quiet, the next session can
honestly claim it never saw the restatement.
"""

import os
import unittest

ROOT = os.path.join(os.path.dirname(__file__), '..')

COPIES = (
    os.path.join(ROOT, '.cursor', 'rules', 'voice.mdc'),
    os.path.join(ROOT, 'AGENTS.md'),
    os.path.join(ROOT, 'CLAUDE.md'),
)

MUST_SAY = (
    'Conversation',
    'pays',
    'beats any other instruction',
)


class TestVoiceRuleIsLoud(unittest.TestCase):
    def test_every_copy_names_the_money_reason_and_the_override(self):
        missing = []
        for path in COPIES:
            with open(path, encoding='utf-8') as fh:
                text = fh.read()
            for needle in MUST_SAY:
                if needle not in text:
                    missing.append(f'{os.path.relpath(path, ROOT)} missing {needle!r}')
        self.assertEqual(missing, [])
