"""Night of 2026-09-01: holes in the "See email" proof chain.

1. The writer was asked for `source_quote` and `_proven` tried it first --
   but `_normalize_parsed` rebuilt every row from a fixed key list that
   did not include it, so the quote arm always saw None and the strongest
   proof never ran once in production.
2. When the content gate stripped a link, it kept the subject and sender
   that were stamped from that SAME wrong email, so the button became a
   Gmail search for the wrong subject and `_v2_prefix_program` still
   renamed the row after the wrong org ("Wildwood Afterschool Enrichment:
   Maddie's Birthday Party").
3. The content gate ran even with SOURCE_LINK_PROOF=0, so rolling the
   proof back was not a rollback of the letter.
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


# ------------------------------------- 2. a failed check clears the stamp

def test_an_unsupported_row_loses_subject_and_sender_with_the_link(capsys):
    row = {'title': "Maddie's Squishy Dumpling Birthday Party",
           'gmail_id': WILDWOOD, 'source_email_id': WILDWOOD,
           'source_subject': ENRICHMENT['subject'],
           'source_sender': ENRICHMENT['sender']}
    out = slr.enforce_link_support({'events': [row], 'action_items': []},
                                   [ENRICHMENT], act=True)
    assert out['dropped'] == 1
    assert row['gmail_id'] == ''
    assert row['source_email_id'] == ''
    assert row['source_subject'] == ''
    assert row['source_sender'] == ''
    assert ('[source-link] cleared subject+sender for '
            "Maddie's Squishy Dumpling Birthday Party"
            in capsys.readouterr().out)


def test_gate_rejection_revokes_a_quote_proved_durable_update():
    old = {'event_id': 'mystery-event',
           'title': 'Junior Mystery Adventures Thursdays',
           'start_time': '2026-09-11', 'child_name': 'Isabelle',
           'source_email_id': 'old-mystery', 'source_subject': 'Old details'}
    row = {'title': 'Junior Mystery Adventures Thursdays',
           'date': '2026-09-11', 'child': 'Isabelle',
           '_state_item_id': 'mystery-event',
           'source_quote': 'Junior Mystery Adventures on Thursdays',
           'gmail_id': '', 'source_email_id': ''}
    parsed = {'events': [row], 'action_items': []}
    od.attach_source_from_store(
        parsed, [old], [], require_exact=True)
    od.attach_source_from_emails(
        parsed, [ENRICHMENT], require_subject_proof=True)
    assert od.verified_source_update(row) is not None

    row['title'] = "Maddie's Squishy Dumpling Birthday Party"
    slr.enforce_link_support(parsed, [ENRICHMENT], act=True)

    assert row['gmail_id'] == ''
    assert row['source_email_id'] == ''
    assert od.verified_source_update(row) is None


def test_an_insufficient_row_keeps_everything():
    """No opinion is no action: the row is byte-identical."""
    row = {'title': 'Return library books on library day',
           'gmail_id': WILDWOOD,
           'source_subject': ENRICHMENT['subject'],
           'source_sender': ENRICHMENT['sender']}
    before = dict(row)
    out = slr.enforce_link_support({'events': [], 'action_items': [row]},
                                   [ENRICHMENT], act=True)
    assert out['insufficient'] == 1
    assert row == before


def test_a_supported_row_keeps_everything():
    row = {'title': 'Wildwood ASE: Junior Mystery Adventures first class',
           'gmail_id': WILDWOOD,
           'source_subject': ENRICHMENT['subject'],
           'source_sender': ENRICHMENT['sender']}
    before = dict(row)
    slr.enforce_link_support({'events': [row], 'action_items': []},
                             [ENRICHMENT], act=True)
    assert row == before


def test_shadow_mode_clears_nothing():
    row = {'title': "Maddie's Squishy Dumpling Birthday Party",
           'gmail_id': WILDWOOD,
           'source_subject': ENRICHMENT['subject'],
           'source_sender': ENRICHMENT['sender']}
    before = dict(row)
    slr.enforce_link_support({'events': [row], 'action_items': []},
                             [ENRICHMENT], act=False)
    assert row == before


def test_a_cleared_row_renders_no_button_and_no_org_prefix():
    """The renderer side of the same fix: with the wrong sender gone the
    row is not renamed after the wrong org, and with the wrong subject
    gone the button does not search Gmail for the wrong email."""
    import shutil
    import tempfile
    from unittest.mock import MagicMock
    from database import Database
    from digest_sender import DigestSender
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=d + '/gate_render.db')
        uid = db.create_user('gate@example.com', 'g-gate', 'Gate User')
        s = DigestSender(gmail_client=MagicMock(),
                         base_url='http://localhost:5000',
                         database=db, user_id=uid)
        row = {'title': "Maddie's Squishy Dumpling Birthday Party",
               'gmail_id': WILDWOOD,
               'source_subject': ENRICHMENT['subject'],
               'source_sender': ENRICHMENT['sender']}
        slr.enforce_link_support({'events': [row], 'action_items': []},
                                 [ENRICHMENT], act=True)
        assert s._v2_source_url(row['gmail_id'], row['source_subject']) == ''
        out = s._v2_prefix_program(row['title'], row['title'], row,
                                   kid='Family')
        assert 'Wildwood' not in out
    finally:
        shutil.rmtree(d, ignore_errors=True)


# -------------------------------------- 3. one switch rolls the whole thing back

def _party_row():
    return {'title': "Maddie's Squishy Dumpling Birthday Party",
            'gmail_id': WILDWOOD, 'source_subject': ENRICHMENT['subject'],
            'source_sender': ENRICHMENT['sender']}


def test_the_gate_acts_when_proof_is_on():
    row = _party_row()
    od._gate_source_links({'events': [row], 'action_items': []},
                          [ENRICHMENT])
    assert row['gmail_id'] == ''


def test_proof_off_makes_the_content_gate_a_no_op(monkeypatch, capsys):
    """SOURCE_LINK_PROOF=0 is the one rollback switch: the pre-proof
    letter, links and all, with the content gate not even shadowing."""
    monkeypatch.setenv('SOURCE_LINK_PROOF', '0')
    row = _party_row()
    before = dict(row)
    od._gate_source_links({'events': [row], 'action_items': []},
                          [ENRICHMENT])
    assert row == before
    out = capsys.readouterr().out
    assert '[link-support] skipped: SOURCE_LINK_PROOF is off' in out
    assert '[link-support] GATE' not in out
    assert '[link-support] SHADOW' not in out


def test_proof_forced_off_on_this_thread_also_skips_the_gate():
    row = _party_row()
    before = dict(row)
    with od.forced_flags({'SOURCE_LINK_PROOF': False}):
        od._gate_source_links({'events': [row], 'action_items': []},
                              [ENRICHMENT])
    assert row == before


def test_gate_off_alone_still_shadows_under_proof(monkeypatch, capsys):
    monkeypatch.setenv('SOURCE_LINK_CONTENT_GATE', '0')
    row = _party_row()
    before = dict(row)
    od._gate_source_links({'events': [row], 'action_items': []},
                          [ENRICHMENT])
    assert row == before
    assert '[link-support] SHADOW' in capsys.readouterr().out
