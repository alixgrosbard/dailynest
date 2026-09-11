"""Household source identity survives intake and the first-letter claim."""
from unittest.mock import MagicMock

import pytest

import main
import oneshot_digest
from tests.test_first_letter_may1 import live_path, _brief_kwargs
from tests.test_oneshot_cutover import _cutover_db


def email(body, gid='shared-id'):
    return {'gmail_id': gid, 'subject': 'School', 'sender': 'school@example.com',
            'date': '2026-09-10', 'body': body, 'source_mailbox_user_id': 'forged'}


def test_same_gmail_id_in_two_inboxes_keeps_distinct_originals():
    first = email('Class A details')
    second = email('Class B details')
    rows = main._stamp_scanned_mailbox([first], 'primary')
    rows += main._stamp_scanned_mailbox([second], 'partner')
    kept = main._dedup_household_sources(rows)
    assert [(r['source_mailbox_user_id'], r['body']) for r in kept] == [
        ('primary', 'Class A details'), ('partner', 'Class B details')]
    assert first['source_mailbox_user_id'] == 'forged'
    assert main._source_mailbox_for_row({'gmail_id': 'shared-id',
        'source_mailbox_user_id': 'primary'}, kept) is None


def test_matching_truncated_body_does_not_collapse_different_originals():
    rows = main._stamp_scanned_mailbox([
        dict(email('Common beginning'), _source_archive_body='Original A')], 'primary')
    rows += main._stamp_scanned_mailbox([
        dict(email('Common beginning'), _source_archive_body='Original B')], 'partner')
    assert len(main._dedup_household_sources(rows)) == 2


def test_identical_original_copies_keep_one_actual_mailbox():
    rows = main._stamp_scanned_mailbox([email('Exact original', 'one')], 'primary')
    rows += main._stamp_scanned_mailbox([email('Exact original', 'two')], 'partner')
    assert main._dedup_household_sources(rows) == rows[:1]


def test_household_loader_deep_gathers_every_mailbox(monkeypatch):
    db = MagicMock()
    db.fetch_active_users_for_household.return_value = [{'id': 'primary'}, {'id': 'partner'}]
    calls = []
    def gather(uid, as_of):
        calls.append((uid, as_of))
        return [email(uid + ' original')]
    monkeypatch.setattr(oneshot_digest, 'gather_may1_emails', gather)
    current = main._stamp_scanned_mailbox([email('Recent only')], 'primary')
    loader = main._household_oneshot_source_loader(db, {'household_id': 'hh'}, current)
    assert loader('current', '2026-09-10') == current
    assert calls == []
    deep = loader('may1', '2026-09-10')
    assert calls == [('primary', '2026-09-10'), ('partner', '2026-09-10')]
    assert [r['source_mailbox_user_id'] for r in deep] == ['primary', 'partner']
    assert [r['body'] for r in deep] == ['primary original', 'partner original']


@pytest.mark.parametrize('already_claimed', [False, True])
def test_live_loader_preserves_claim_order_and_failed_deep_retry(monkeypatch, already_claimed):
    calls = []
    monkeypatch.setattr(oneshot_digest, '_lookback_already_claimed', lambda *a, **k: already_claimed)
    monkeypatch.setattr(oneshot_digest, '_claim_once', lambda *a, **k: calls.append('claim') or True)
    monkeypatch.setattr(oneshot_digest, '_release_may1_lookback', lambda *a, **k: calls.append('release'))
    def load(mode, as_of):
        calls.append(mode)
        raise RuntimeError('Required mailbox unavailable')
    out = oneshot_digest.run_oneshot_digest(
        _cutover_db(), 'u1', persist=True, may1_first=True,
        as_of='2026-09-10', live_source_loader=load)
    assert 'Required mailbox unavailable' in out['error']
    assert calls == (['current'] if already_claimed else ['claim', 'may1', 'release'])


def test_live_household_call_supplies_loader_without_injected_emails(live_path, monkeypatch):
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    current = main._stamp_scanned_mailbox([email('Partner original')], 'partner')
    main._run_oneshot_live_digest(
        MagicMock(), {'id': 'primary', 'email': 'parent@example.com', 'household_id': 'hh'},
        'primary', 'parent@example.com', 'job', ['parent@example.com'],
        {'web_server': {}}, preloaded_emails=current)
    kwargs = _brief_kwargs(live_path)
    assert kwargs['may1_first'] is True
    assert 'emails' not in kwargs
    assert kwargs['live_source_loader']('current', '2026-09-10') == current


def test_new_user_trial_deep_gathers_both_mailboxes_without_spending_claim(monkeypatch):
    import oneshot_cutover
    monkeypatch.setenv('ONESHOT_FIRST_LETTER_MAY1', '1')
    db = _cutover_db()
    db.fetch_active_users_for_household.return_value = [{'id': 'primary'}, {'id': 'partner'}]
    user = {'id': 'primary', 'email': 'owner@example.com', 'household_id': 'hh'}
    current = main._stamp_scanned_mailbox([email('Only recent mail')], 'primary')
    gathered = []
    def gather(uid, as_of):
        gathered.append(uid)
        if uid == 'partner':
            raise RuntimeError('Required partner deep scan failed')
        return [email('Spring original')]
    monkeypatch.setattr(oneshot_digest, 'gather_may1_emails', gather)
    monkeypatch.setattr(oneshot_digest, '_lookback_already_claimed', lambda *a, **k: False)
    claims = []
    monkeypatch.setattr(oneshot_digest, '_claim_once', lambda *a, **k: claims.append(a) or True)
    monkeypatch.setattr(oneshot_cutover, 'decide_new_user_engine', lambda grade: False)
    result = oneshot_cutover.run_new_user_dual_trial(
        db, user, emails=current, pipeline_parsed={'events': [], 'action_items': []},
        persist_grade=False, notify=False, spawn_scan=False, as_of='2026-09-10',
        live_source_loader=main._household_oneshot_source_loader(db, user, current))
    assert gathered == ['primary', 'partner']
    assert claims == []  # Trial is persist=False; it cannot consume the live claim.
    assert 'Required partner deep scan failed' in result['oneshot_result']['error']
    assert not result['oneshot_result'].get('_may1_first')


def test_legacy_action_persists_scanned_mailbox_then_exact_original(temp_db, monkeypatch):
    monkeypatch.setenv('NATIVE_SOURCE_RETENTION_ENABLED', '1')
    monkeypatch.setenv('ENCRYPTION_KEY', 'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    owner = temp_db.create_user('owner@example.com', 'owner-google', 'Owner')
    partner = temp_db.create_user('partner@example.com', 'partner-google', 'Partner')
    temp_db.backfill_households()
    temp_db.update_user(partner, household_id=temp_db.get_user(owner)['household_id'], role='partner')
    originals = main._stamp_scanned_mailbox([email('Unmodified original body')], partner)
    parsed = {'action_items': [{'task': 'Return the permission slip', 'gmail_id': 'shared-id',
                              'source_mailbox_user_id': owner}]}
    main._persist_and_filter_action_items(temp_db, parsed, owner, '', source_emails=originals)
    row = temp_db.get_action_item(parsed['action_items'][0]['_action_id'])
    assert row['source_mailbox_user_id'] == partner
    main._retain_selected_native_sources(temp_db, owner, parsed, originals)
    saved = temp_db.get_native_source(owner, 'shared-id', partner)
    assert saved['body'] == 'Unmodified original body'
    assert temp_db.get_native_source(owner, 'shared-id', owner) is None
