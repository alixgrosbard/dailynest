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
import json
from unittest.mock import patch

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


@pytest.mark.parametrize('one_brain', [False, True])
def test_generated_dailynest_mail_is_removed_before_both_writer_paths(one_brain):
    generated = {
        'gmail_id': 'd' * 32,
        'sender': 'DailyNest <BRIEFING@DAILYNEST.IO>',
        'subject': 'DailyNest digest: Return form',
        'body': 'Return form for Casey.',
    }
    external = {
        'gmail_id': 'e' * 32,
        'sender': 'School <office@example.org>',
        'subject': 'Return form details',
        'body': 'Return form for Casey by Friday September 18.',
    }
    assert od._writer_source_emails(
        [generated, external], 'parent@example.com', one_brain) == [external]


def test_generated_message_cannot_win_source_index_or_subject_proof():
    generated = {
        'gmail_id': 'd' * 32,
        'sender': 'DailyNest <digest@dailynest.io>',
        'subject': 'Return form details',
        'body': 'Return form for Casey.',
        'source_mailbox_user_id': 'owner',
    }
    external = {
        'gmail_id': 'e' * 32,
        'sender': 'School <office@example.org>',
        'subject': 'Return form details',
        'body': 'Return form for Casey by Friday September 18.',
        'source_mailbox_user_id': 'owner',
    }
    parsed = {'events': [{
        'title': 'Return form for Casey by Friday September 18',
        'date': '2026-09-18',
        'source_subject': external['subject'], 'source_email_num': 2,
    }]}
    od.attach_source_from_emails(
        parsed, [generated, external], require_subject_proof=True)
    row = parsed['events'][0]
    assert row['gmail_id'] == external['gmail_id']
    assert row['source_sender'] == external['sender']
    legacy = {'events': [{
        'title': 'Return form', 'date': '2026-09-18',
        'source_subject': external['subject'], 'source_email_num': 2,
    }]}
    od.attach_source_from_emails(legacy, [generated, external])
    assert legacy['events'][0]['gmail_id'] == external['gmail_id']

    self_only = {'events': [{
        'title': 'Return form', 'date': '2026-09-18',
        'source_subject': generated['subject'], 'source_email_num': 1,
    }]}
    od.attach_source_from_emails(
        self_only, [generated], require_subject_proof=True)
    assert self_only['events'][0].get('gmail_id', '') == ''
    model_self = {'events': [{
        'title': 'Return form', 'date': '2026-09-18',
        'gmail_id': generated['gmail_id'],
        'source_email_id': generated['gmail_id'],
        'source_sender': generated['sender'],
        'source_subject': generated['subject'],
        'source_mailbox_user_id': 'owner',
        'source_quote': 'Generated briefing body.',
        '_source_binding_ref': 'osrc_self',
    }]}
    od.attach_source_from_emails(
        model_self, [generated, external], require_subject_proof=True)
    assert not any(model_self['events'][0].get(key)
                   for key in ('gmail_id', 'source_email_id',
                               'source_subject', 'source_sender',
                               'source_mailbox_user_id'))
    assert od._window_email_from_details('self-id', generated) is None
    external_with_brand = dict(external, subject='DailyNest school pickup reminder')
    assert od._window_email_from_details(
        'external-id', external_with_brand)['gmail_id'] == 'external-id'

    idless_generated = {
        'sender': 'DailyNest <digest@dailynest.io>',
        'subject': 'DailyNest digest', 'body': 'Generated.',
    }
    idless_external = {
        'sender': 'School <office@example.org>',
        'subject': 'School notice', 'body': 'School notice for Casey.',
    }
    idless_row = {'events': [{
        'title': 'School notice', 'date': '2026-09-18',
        'source_subject': idless_external['subject'],
    }]}
    od.attach_source_from_emails(
        idless_row, [idless_generated, idless_external],
        require_subject_proof=True)
    assert idless_row['events'][0]['source_sender'] == idless_external['sender']

    quoted_external = {'events': [{
        'title': 'Return form for Casey by Friday September 18',
        'date': '2026-09-18',
        'source_subject': generated['subject'], 'source_email_num': 1,
        'child': 'Casey',
        'source_quote': 'Return form for Casey by Friday September 18',
    }]}
    od.attach_source_from_emails(
        quoted_external, [generated, external], require_subject_proof=True)
    assert quoted_external['events'][0]['gmail_id'] == external['gmail_id']

    quoted_self_only = {'events': [{
        'title': 'Return form', 'date': '2026-09-18',
        'source_subject': generated['subject'], 'source_email_num': 1,
        'source_quote': 'Generated briefing body',
    }]}
    od.attach_source_from_emails(
        quoted_self_only, [generated], require_subject_proof=True)
    assert not quoted_self_only['events'][0].get('gmail_id')

    external_twin = dict(external, gmail_id='f' * 32)
    ambiguous_quote = {'events': [{
        'title': 'Return form', 'date': '2026-09-18',
        'source_subject': external['subject'],
        'source_quote': 'Return form for Casey by Friday',
    }]}
    od.attach_source_from_emails(
        ambiguous_quote, [external, external_twin],
        require_subject_proof=True)
    assert not ambiguous_quote['events'][0].get('gmail_id')


@pytest.mark.parametrize('one_brain', [False, True])
def test_actual_oneshot_legacy_and_one_brain_inputs_exclude_generated_mail(
        one_brain):
    from tests.test_oneshot_digest import _mock_client
    from tests.test_oneshot_engine import _oneshot_db

    generated = {
        'gmail_id': 'd' * 32,
        'sender': 'DailyNest <digest@dailynest.io>',
        'subject': 'DailyNest digest: school notice',
        'body': 'Generated briefing body.',
    }
    external = {
        'gmail_id': 'e' * 32,
        'sender': 'School <office@example.org>',
        'subject': 'School notice',
        'body': 'School notice for Casey.',
    }
    client = _mock_client(json.dumps({
        'summary': 'ok', 'events': [], 'action_items': [],
    }))
    with patch.object(od, 'one_brain_two_layer_enabled_for',
                      return_value=one_brain):
        result = od.run_oneshot_digest(
            _oneshot_db(), 'u1', client=client,
            emails=[generated, external], persist=False, check=False,
            as_of='2026-08-18')
    # This writer keeps nothing, so on the one-brain path the saved rows go
    # back through the same writer (#401), it keeps nothing again, and the
    # letter is held for a retry instead of padded from the store. That is
    # the designed outcome; what this test pins is that generated mail
    # never reaches ANY writer call.
    if one_brain:
        assert result.get('error') is None or result.get('_empty_hold')
    else:
        assert result.get('error') is None
    prompts = [str(call) for call in client.messages.create.call_args_list]
    assert prompts
    assert all('Generated briefing body.' not in p for p in prompts)
    assert 'School notice for Casey.' in prompts[0]


def test_actual_oneshot_live_loader_excludes_generated_mail():
    from tests.test_oneshot_digest import _mock_client
    from tests.test_oneshot_engine import _oneshot_db

    generated = {
        'gmail_id': 'd' * 32,
        'sender': 'DailyNest <digest@dailynest.io>',
        'subject': 'DailyNest digest', 'body': 'Generated briefing body.',
    }
    external = {
        'gmail_id': 'e' * 32,
        'sender': 'School <office@example.org>',
        'subject': 'School notice', 'body': 'School notice for Casey.',
    }
    client = _mock_client(json.dumps({
        'summary': 'ok', 'events': [], 'action_items': [],
    }))
    with patch.object(od, 'one_brain_two_layer_enabled_for',
                      return_value=False):
        result = od.run_oneshot_digest(
            _oneshot_db(), 'u1', client=client, persist=False, check=False,
            as_of='2026-08-18',
            live_source_loader=lambda *_args, **_kwargs: [generated, external])
    assert result.get('error') is None
    prompt = str(client.messages.create.call_args)
    assert 'Generated briefing body.' not in prompt
    assert 'School notice for Casey.' in prompt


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
