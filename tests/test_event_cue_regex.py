"""Regression: _EVENT_CUE_RE had a trailing \\b that defeated every stem, so
'celebrate'/'invitation'/'honoree' never matched and invites using those words
got their date rejected (no event recovered). The stems must match."""
from claude_parser import _EVENT_CUE_RE
import claude_parser


def test_cue_matches_stemmed_words():
    for w in ['celebrate', 'celebration', 'invitation', 'invite', 'invited',
              'honoree', 'party', 'birthday']:
        assert _EVENT_CUE_RE.search(w), f"cue should match {w!r}"


def test_celebrate_and_invitation_invites_recover_events():
    cases = [("Come celebrate! June 13 at 2pm", '2026-06-13'),
             ("Your invitation: June 14 at 3pm", '2026-06-14')]
    for body, expected in cases:
        ar = {'events': [], 'action_items': []}
        em = [{'id': 'x', 'subject': "You're invited",
               'sender': 'paperlesspost@paperlesspost.com',
               'date': 'Mon, 01 Jun 2026 00:00:00 +0000', 'body': body}]
        added = claude_parser.recover_party_invite_events(ar, em)
        assert len(added) == 1, body
        assert ar['events'][0]['date'].startswith(expected), body
