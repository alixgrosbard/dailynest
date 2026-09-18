from datetime import date, timedelta

import pytest

from database import Database


@pytest.fixture
def family(tmp_path):
    db = Database(db_path=str(tmp_path / 'legacy-mailbox.db'))
    owner = db.create_user('owner@example.com', 'owner-google', 'Owner')
    partner = db.create_user('partner@example.com', 'partner-google', 'Partner')
    db.update_user(partner, household_id=db.get_user(owner)['household_id'],
                   role='partner')
    return db, owner, partner


def _parsed(day=None):
    day = day or (date.today() + timedelta(days=3)).isoformat()
    return {
        'events': [{
            'title': 'Field trip', 'date': day, 'child': 'Casey',
            'source_subject': 'Field trip details',
        }],
        'action_items': [{
            'task': 'Return form', 'deadline': day, 'child': 'Casey',
            'source_subject': 'Field trip details',
        }],
    }


def _emails(mailbox):
    return [{
        'gmail_id': 'a' * 32,
        'source_mailbox_user_id': mailbox,
        'subject': 'Field trip details',
        'sender': 'school@example.org',
        'body': 'Field trip details for Casey. Return form.',
    }]


@pytest.mark.parametrize('mailbox_kind', ['owner', 'partner'])
def test_legacy_persistence_keeps_proven_mailbox_and_rerenders_link(
        family, monkeypatch, mailbox_kind):
    import digest_sender
    import oneshot_digest

    db, owner, partner = family
    mailbox = owner if mailbox_kind == 'owner' else partner
    monkeypatch.setenv('SOURCE_LINK_PROOF', '1')
    monkeypatch.setenv('SECRET_KEY', 'legacy-source-test-secret')
    parsed = oneshot_digest.attach_source_from_emails(
        _parsed(), _emails(mailbox), require_subject_proof=True)
    saved = oneshot_digest.persist_parsed(
        db, owner, parsed, 'https://dailynest.io')

    event = db.get_pending_event(saved['events'][0]['event_id'])
    action = db.get_action_item(saved['action_items'][0]['_action_id'])
    assert event['source_email_id'] == 'a' * 32
    assert action['source_email_id'] == 'a' * 32
    assert event['source_mailbox_user_id'] == mailbox
    assert action['source_mailbox_user_id'] == mailbox

    sender = digest_sender.DigestSender(None, 'https://dailynest.io', db, owner)
    event_item = dict(saved['events'][0], **event)
    action_item = dict(saved['action_items'][0], **action)
    event_url = sender._v2_source_url(event['source_email_id'], item=event_item)
    action_url = sender._v2_source_url(action['source_email_id'], item=action_item)
    assert f'/email/item/event/{event["event_id"]}?' in event_url
    assert f'/email/item/action/{action["item_id"]}?' in action_url
    event_html = sender._v2_render_event_row(event_item)
    action_html = sender._v2_render_action_row(action_item)
    assert '<a href="' in event_html and '>See email</a>' in event_html
    assert '<a href="' in action_html and '>See email</a>' in action_html


def test_legacy_persistence_rejects_unverified_mailbox_metadata(family):
    import oneshot_digest

    db, owner, partner = family
    parsed = _parsed()
    for row in parsed['events'] + parsed['action_items']:
        row['gmail_id'] = 'b' * 32
        row['source_mailbox_user_id'] = partner
    saved = oneshot_digest.persist_parsed(
        db, owner, parsed, 'https://dailynest.io')
    event = db.get_pending_event(saved['events'][0]['event_id'])
    action = db.get_action_item(saved['action_items'][0]['_action_id'])
    assert event['source_email_id'] == 'b' * 32
    assert action['source_email_id'] == 'b' * 32
    assert event['source_mailbox_user_id'] in (None, '')
    assert action['source_mailbox_user_id'] in (None, '')


@pytest.mark.parametrize('field', ['gmail_id', 'source_subject',
                                   'source_sender', 'source_mailbox_user_id'])
def test_verified_mailbox_proof_is_bound_to_unchanged_source_tuple(
        family, monkeypatch, field):
    import oneshot_digest

    db, owner, partner = family
    monkeypatch.setenv('SOURCE_LINK_PROOF', '1')
    parsed = oneshot_digest.attach_source_from_emails(
        _parsed(), _emails(partner), require_subject_proof=True)
    for row in parsed['events'] + parsed['action_items']:
        row[field] = 'changed-' + field
    saved = oneshot_digest.persist_parsed(
        db, owner, parsed, 'https://dailynest.io')
    assert db.get_pending_event(saved['events'][0]['event_id'])[
        'source_mailbox_user_id'] in (None, '')
    assert db.get_action_item(saved['action_items'][0]['_action_id'])[
        'source_mailbox_user_id'] in (None, '')


def test_serialized_or_missing_email_proof_cannot_restore_mailbox(
        family, monkeypatch):
    import copy
    import json
    import oneshot_digest

    db, owner, partner = family
    monkeypatch.setenv('SOURCE_LINK_PROOF', '1')
    parsed = oneshot_digest.attach_source_from_emails(
        _parsed(), _emails(partner), require_subject_proof=True)
    serialized = json.loads(json.dumps(parsed))
    copied = copy.deepcopy(parsed)
    for payload in (serialized, copied):
        saved = oneshot_digest.persist_parsed(
            db, owner, payload, 'https://dailynest.io')
        assert db.get_pending_event(saved['events'][0]['event_id'])[
            'source_mailbox_user_id'] in (None, '')
        assert db.get_action_item(saved['action_items'][0]['_action_id'])[
            'source_mailbox_user_id'] in (None, '')


def test_pregraded_without_fetched_emails_does_not_restore_mailbox(
        family, monkeypatch):
    import oneshot_digest

    db, owner, partner = family
    monkeypatch.setenv('SOURCE_LINK_PROOF', '1')
    parsed = oneshot_digest.attach_source_from_emails(
        _parsed(), _emails(partner), require_subject_proof=True)
    result = oneshot_digest.run_oneshot_digest(
        db, owner, parsed=parsed, emails=None, persist=True, check=False,
        as_of=date.today().isoformat())
    assert 'error' not in result
    assert db.get_pending_event(result['events'][0]['event_id'])[
        'source_mailbox_user_id'] in (None, '')


@pytest.mark.parametrize('mailbox_kind', ['owner', 'partner'])
def test_run_oneshot_digest_pregraded_legacy_flow_restores_proof_after_deepcopy(
        family, monkeypatch, mailbox_kind):
    import digest_sender
    import oneshot_digest

    db, owner, partner = family
    mailbox = owner if mailbox_kind == 'owner' else partner
    monkeypatch.setenv('SOURCE_LINK_PROOF', '1')
    monkeypatch.setenv('SECRET_KEY', 'legacy-source-test-secret')
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '0')
    stamped = oneshot_digest.attach_source_from_emails(
        _parsed(), _emails(mailbox), require_subject_proof=True)
    result = oneshot_digest.run_oneshot_digest(
        db, owner, emails=_emails(mailbox), persist=True, check=False,
        as_of=date.today().isoformat(), parsed=stamped)
    assert 'error' not in result
    event = db.get_pending_event(result['events'][0]['event_id'])
    action = db.get_action_item(result['action_items'][0]['_action_id'])
    assert event['source_mailbox_user_id'] == mailbox
    assert action['source_mailbox_user_id'] == mailbox
    sender = digest_sender.DigestSender(None, 'https://dailynest.io', db, owner)
    event_html = sender._v2_render_event_row(dict(result['events'][0], **event))
    action_html = sender._v2_render_action_row(dict(result['action_items'][0], **action))
    assert '<a href="' in event_html and '>See email</a>' in event_html
    assert '<a href="' in action_html and '>See email</a>' in action_html


@pytest.mark.parametrize('mailbox_kind', ['owner', 'partner'])
def test_run_oneshot_digest_ordinary_legacy_flow_keeps_mailbox(
        family, monkeypatch, mailbox_kind):
    import copy
    import digest_sender
    import oneshot_digest

    db, owner, partner = family
    mailbox = owner if mailbox_kind == 'owner' else partner
    monkeypatch.setenv('SOURCE_LINK_PROOF', '1')
    monkeypatch.setenv('SECRET_KEY', 'legacy-source-test-secret')
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '0')
    graded = _parsed()
    monkeypatch.setattr(
        oneshot_digest, '_brief_daily',
        lambda *args, **kwargs: (copy.deepcopy(graded), None, {}, False))
    result = oneshot_digest.run_oneshot_digest(
        db, owner, emails=_emails(mailbox), persist=True, check=False,
        as_of=date.today().isoformat())
    assert 'error' not in result
    event = db.get_pending_event(result['events'][0]['event_id'])
    action = db.get_action_item(result['action_items'][0]['_action_id'])
    assert event['source_mailbox_user_id'] == mailbox
    assert action['source_mailbox_user_id'] == mailbox
    sender = digest_sender.DigestSender(None, 'https://dailynest.io', db, owner)
    event_html = sender._v2_render_event_row(dict(result['events'][0], **event))
    action_html = sender._v2_render_action_row(dict(result['action_items'][0], **action))
    assert '<a href="' in event_html and '>See email</a>' in event_html
    assert '<a href="' in action_html and '>See email</a>' in action_html
