"""Household source gathering for the Digest 2.0-only pipeline."""

import pytest


@pytest.fixture
def paired_household(temp_db):
    u1 = temp_db.create_user('primary@example.com', 'g-p', 'Primary')
    u2 = temp_db.create_user('partner@example.com', 'g-pp', 'Partner')
    temp_db.backfill_households()
    hh_id = temp_db.get_user(u1)['household_id']
    temp_db.update_user(u2, household_id=hh_id, role='partner', is_active=1)
    return hh_id, u1, u2


def _mail(uid, subject='Picture Day', body='Same original body'):
    return {
        'id': f'm-{uid}',
        'message_id': f'm-{uid}',
        'subject': subject,
        'sender': 'school@example.edu',
        'sent_date': '2026-09-15',
        'body': body,
    }


def test_paired_loader_reads_every_mailbox_without_smart_scanner(
        temp_db, paired_household, monkeypatch):
    """2.0 receives raw mail from both inboxes; the 1.0 scanner is absent."""
    hh_id, u1, u2 = paired_household
    import main
    import oneshot_digest

    calls = []

    def fetch(uid, days, **kwargs):
        calls.append((uid, days))
        return [_mail(uid, subject=f'Mail for {uid}', body=f'body {uid}')]

    monkeypatch.setattr(oneshot_digest, '_fetch_window_emails', fetch)
    monkeypatch.setattr(
        main, 'SmartScanner',
        lambda *a, **kw: (_ for _ in ()).throw(
            AssertionError('Digest 2.0 must not construct SmartScanner')))

    primary = temp_db.get_user(u1)
    loaded = main._household_oneshot_source_loader(
        temp_db, primary, days=2)('current', '2026-09-16')

    assert calls == [(u1, 2), (u2, 2)]
    assert {row['source_mailbox_user_id'] for row in loaded} == {u1, u2}
    assert len(loaded) == 2


def test_paired_loader_deduplicates_exact_cross_inbox_copy(
        temp_db, paired_household, monkeypatch):
    hh_id, u1, u2 = paired_household
    import main
    import oneshot_digest

    monkeypatch.setattr(
        oneshot_digest, '_fetch_window_emails',
        lambda uid, days, **kwargs: [_mail(uid)])
    loaded = main._household_oneshot_source_loader(
        temp_db, temp_db.get_user(u1))('current', '2026-09-16')
    assert len(loaded) == 1


def test_paired_loader_continues_when_one_mailbox_fails(
        temp_db, paired_household, monkeypatch):
    hh_id, u1, u2 = paired_household
    import main
    import oneshot_digest

    monkeypatch.setenv('INBOX_HEALTH_DISCLOSURE_ENABLED', '1')

    def fetch(uid, days, **kwargs):
        if uid == u2:
            raise RuntimeError('revoked token')
        return [_mail(uid)]

    monkeypatch.setattr(oneshot_digest, '_fetch_window_emails', fetch)
    failures = []
    loaded = main._household_oneshot_source_loader(
        temp_db, temp_db.get_user(u1), health_failures=failures)(
            'current', '2026-09-16')

    assert len(loaded) == 1
    assert failures[0]['email'] == 'partner@example.com'


def test_paired_loader_fails_closed_when_no_mailbox_can_be_read(
        temp_db, paired_household, monkeypatch):
    hh_id, u1, u2 = paired_household
    import main
    import oneshot_digest

    monkeypatch.setattr(
        oneshot_digest, '_fetch_window_emails',
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError('gmail down')))
    loader = main._household_oneshot_source_loader(
        temp_db, temp_db.get_user(u1))
    with pytest.raises(ValueError, match='No household inbox could be read'):
        loader('current', '2026-09-16')


def test_paired_household_passes_2_0_loader_and_all_recipients(
        temp_db, paired_household, monkeypatch):
    hh_id, u1, u2 = paired_household
    temp_db.add_recipient(u1, 'grandma@example.com', 'Grandma')
    temp_db.backfill_households()
    import main

    monkeypatch.setattr(main, 'Database', lambda: temp_db)
    calls = []
    monkeypatch.setattr(
        main, 'run_digest_for_user',
        lambda user_id, **kwargs: calls.append((user_id, kwargs)))

    main.run_digest_for_household(hh_id)

    assert len(calls) == 1
    uid, kwargs = calls[0]
    assert uid == u1
    assert callable(kwargs['_oneshot_source_loader'])
    assert '_preloaded_emails' not in kwargs
    assert set(kwargs['recipient_emails']) == {
        'primary@example.com', 'partner@example.com', 'grandma@example.com'}


def test_solo_household_uses_same_2_0_entry_without_custom_loader(
        temp_db, monkeypatch):
    uid = temp_db.create_user('solo@example.com', 'g-s', 'Solo')
    temp_db.backfill_households()
    hh_id = temp_db.get_user(uid)['household_id']
    import main

    monkeypatch.setattr(main, 'Database', lambda: temp_db)
    calls = []
    monkeypatch.setattr(
        main, 'run_digest_for_user',
        lambda user_id, **kwargs: calls.append((user_id, kwargs)))

    main.run_digest_for_household(hh_id)

    assert len(calls) == 1
    assert calls[0][0] == uid
    assert '_oneshot_source_loader' not in calls[0][1]
