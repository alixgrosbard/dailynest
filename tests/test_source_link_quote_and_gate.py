"""Night of 2026-09-01: holes in the "See email" proof chain.

1. The writer was asked for `source_quote` and `_proven` tried it first --
   but `_normalize_parsed` rebuilt every row from a fixed key list that
   did not include it, so the quote arm always saw None and the strongest
   proof never ran once in production.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest as od
import source_link_repair as slr


WILDWOOD = 'msg_wildwood_ase'
PARTY = 'msg_maddie_party'

ENRICHMENT = {
    'gmail_id': WILDWOOD,
    'sender': 'Wildwood Afterschool Enrichment <ase@wildwood.org>',
    'subject': 'Wildwood ASE: Junior Mystery Adventures',
    'body': ('Wildwood After School Enrichment is pleased to offer Junior '
             'Mystery Adventures on Thursdays 3:00-4:00 PM through '
             'November 19 (no class November 5). Register through '
             'CommunityPass.'),
}

INVITATION = {
    'gmail_id': PARTY,
    'sender': 'maddiesmom@gmail.com',
    'subject': "Maddie's Squishy Dumpling Birthday Party",
    'body': ("You're invited! Maddie is turning 7 and we're having a "
             "Squishy Dumpling party at Dumpling Time, Friday September "
             "11, 4-6 PM. No gifts please."),
}


@pytest.fixture(autouse=True)
def _default_state(monkeypatch):
    monkeypatch.delenv('SOURCE_LINK_PROOF', raising=False)
    monkeypatch.delenv('SOURCE_LINK_CONTENT_GATE', raising=False)
    yield


# ------------------------------------------- 1. the quote survives normalize

def test_the_quote_survives_normalization_for_events_and_actions():
    data = {'events': [{'title': "Maddie's Squishy Dumpling Birthday Party",
                        'date': '2026-09-11',
                        'source_quote': '  Squishy Dumpling party at '
                                        'Dumpling Time  '}],
            'action_items': [{'task': 'RSVP to Maddie', 'urgency': 'medium',
                              'source_quote': 'x' * 500}]}
    parsed = od._normalize_parsed(data, [])
    assert parsed['events'][0]['source_quote'] == \
        'Squishy Dumpling party at Dumpling Time'
    assert parsed['action_items'][0]['source_quote'] == 'x' * 200
    # A row with no quote still carries the key, blank; junk shapes too.
    parsed = od._normalize_parsed(
        {'events': [{'title': 'Plain row'},
                    {'title': 'Odd row', 'source_quote': ['not', 'a', 'str']}]},
        [])
    assert parsed['events'][0]['source_quote'] == ''
    assert parsed['events'][1]['source_quote'] == ''


def test_a_normalized_row_resolves_by_quote_when_the_subject_is_wrong():
    """End to end through the real shape: the model names the wrong
    subject AND the wrong number, but copied a phrase from the
    invitation. The button opens the invitation."""
    data = {'events': [{'title': 'Birthday party', 'date': '2026-09-11',
                        'source_subject': ENRICHMENT['subject'],
                        'source_email_num': 1,
                        'source_quote': 'Squishy Dumpling party at '
                                        'Dumpling Time'}]}
    parsed = od._normalize_parsed(data, [])
    od.attach_source_from_emails(parsed, [ENRICHMENT, INVITATION])
    row = parsed['events'][0]
    assert row['gmail_id'] == PARTY
    assert row['source_sender'] == 'maddiesmom@gmail.com'


def test_a_normalized_row_resolves_by_quote_when_the_subject_is_missing():
    data = {'action_items': [{'task': 'RSVP to the party',
                              'source_quote': 'Squishy Dumpling party at '
                                              'Dumpling Time'}]}
    parsed = od._normalize_parsed(data, [])
    od.attach_source_from_emails(parsed, [ENRICHMENT, INVITATION])
    assert parsed['action_items'][0]['gmail_id'] == PARTY
