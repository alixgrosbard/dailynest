"""Per-user sender blocks are enforced, exactly, across the briefing pipeline."""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import main
import oneshot_digest
from database import Database
from digest_sender import DigestSender, signed_dismiss_url
from sender_blocks import (
    SenderBlocks, block_domain_for_rollout, sender_address, undo_rollout_block)

BLOCKED = 'teacher@greekschool.example'
DOMAIN = 'greekschool.example'


@pytest.fixture
def db(tmp_path):
    return Database(str(tmp_path / 't.db'))


@pytest.fixture
def uid(db):
    return db.create_user('owner@example.com', 'g-owner', 'Owner')


class FakeBlockDb:
    def __init__(self, senders=None, domains=None):
        self.senders = {k: list(v) for k, v in (senders or {}).items()}
        self.domains = {k: list(v) for k, v in (domains or {}).items()}
        self.reads = []

    def get_blocked_senders(self, user_id):
        self.reads.append(('s', user_id))
        return [{'sender_email': a} for a in self.senders.get(user_id, [])]

    def get_blocked_domains(self, user_id):
        self.reads.append(('d', user_id))
        return [{'domain': d} for d in self.domains.get(user_id, [])]


# 1. address parsing

@pytest.mark.parametrize('raw,expected', [
    ('"Lastname, First" <teacher@greekschool.example>', BLOCKED),
    ('Lastname, First <teacher@greekschool.example>', BLOCKED),
    ('teacher@greekschool.example', BLOCKED),
    ('Teacher@GreekSchool.Example', BLOCKED),
    ('other@elsewhere.example <teacher@greekschool.example>', BLOCKED),
    ('not an address', ''),
    ('', ''),
    (None, ''),
    ('@greekschool.example', ''),
])
def test_sender_address(raw, expected):
    assert sender_address(raw) == expected


# 2. exact matching, agreeing with Database.is_sender_blocked

def test_exact_sender_does_not_match_lookalikes(db, uid):
    db.block_sender(uid, BLOCKED)
    blocks = SenderBlocks(db)
    assert blocks.is_blocked(uid, BLOCKED)
    for other in ('otherteacher@greekschool.example',
                  'teacher@notgreekschool.example',
                  'xteacher@greekschool.example',
                  '"teacher@greekschool.example" <someone@elsewhere.example>'):
        assert not blocks.is_blocked(uid, other), other


def test_domain_block_is_exact_and_agrees_with_database(db, uid):
    db.block_domain(uid, DOMAIN)
    blocks = SenderBlocks(db)
    for sender in ('anyone@greekschool.example', 'anyone@mail.greekschool.example',
                   'Name <anyone@greekschool.example>'):
        assert blocks.is_blocked(uid, sender), sender
        assert db.is_sender_blocked(uid, sender), sender
    for sender in ('anyone@notgreekschool.example',
                   'anyone@greekschool.example.evil.example'):
        assert not blocks.is_blocked(uid, sender), sender
        assert not db.is_sender_blocked(uid, sender), sender
    # Database.is_sender_blocked reads the first address it sees, so a display
    # name that mentions one is stricter here by design.
    assert not blocks.is_blocked(
        uid, '"teacher@greekschool.example" <someone@elsewhere.example>')


# 3. shared platform

def test_blocking_one_school_on_a_shared_platform_leaves_the_other(db, uid):
    db.block_sender(uid, 'schoola@sharedplatform.example')
    blocks = SenderBlocks(db)
    assert blocks.is_blocked(uid, 'schoola@sharedplatform.example')
    assert not blocks.is_blocked(uid, 'schoolb@sharedplatform.example')


# 4. two accounts, one read per user

def test_blocks_are_per_user_and_read_once():
    fake = FakeBlockDb(senders={'a': [BLOCKED]})
    blocks = SenderBlocks(fake)
    assert blocks.is_blocked('a', BLOCKED)
    assert not blocks.is_blocked('b', BLOCKED)
    assert blocks.exclude_for('a')({'sender': BLOCKED})
    assert blocks.exclude_for('b') is None
    blocks.is_blocked('a', 'x@y.example')
    blocks.is_blocked('b', 'x@y.example')
    assert sorted(fake.reads) == [('d', 'a'), ('d', 'b'), ('s', 'a'), ('s', 'b')]


def test_unreadable_or_incomplete_db_fails_open():
    class Broken:
        def get_blocked_senders(self, user_id):
            raise RuntimeError('down')

    assert not SenderBlocks(Broken()).is_blocked('a', BLOCKED)
    assert SenderBlocks(object()).exclude_for('a') is None


def test_drop_blocked_returns_same_object_when_nothing_goes():
    blocks = SenderBlocks(FakeBlockDb(senders={'a': [BLOCKED]}))
    rows = [{'sender': 'ok@elsewhere.example'}]
    assert blocks.drop_blocked(rows, 'a') is rows


# 5. unblocking

def test_unblock_restores_mail(db, uid):
    sender_id = db.block_sender(uid, BLOCKED)
    domain_id = db.block_domain(uid, 'sharedplatform.example')
    assert SenderBlocks(db).is_blocked(uid, BLOCKED)
    assert SenderBlocks(db).is_blocked(uid, 'x@sharedplatform.example')
    db.unblock_sender(uid, sender_id)
    db.unblock_domain(uid, domain_id)
    after = SenderBlocks(db)
    assert not after.is_blocked(uid, BLOCKED)
    assert not after.is_blocked(uid, 'x@sharedplatform.example')


# 6. intake filter happens before the cap

class _Gmail:
    def __init__(self, senders, texts=None):
        self.senders = senders
        self.texts = texts or {}
        self.fetched = []
        ids = [{'id': f'm{i}'} for i in range(len(senders))]

        class Svc:
            def users(s):
                return s

            def messages(s):
                return s

            def list(s, **kw):
                return type('R', (), {'execute': lambda r, **k: {'messages': ids}})()
        self.service = Svc()

    def _get_email_details(self, mid):
        self.fetched.append(mid)
        subject, body = self.texts.get(mid, (mid, 'hi'))
        return {'subject': subject, 'body': body, 'threadId': mid,
                'received_at': '1', 'sender': self.senders[int(mid[1:])]}


def test_blocked_mail_is_skipped_before_the_cap():
    senders = [BLOCKED] * 3 + ['a@elsewhere.example', 'b@elsewhere.example',
                               'c@elsewhere.example', 'd@elsewhere.example']
    blocks = SenderBlocks(FakeBlockDb(senders={'u': [BLOCKED]}))
    out = oneshot_digest._fetch_window_emails(
        'u', 2, cap=3, gmail_client=_Gmail(senders), sender_blocks=blocks)
    assert [e['sender'] for e in out] == [
        'a@elsewhere.example', 'b@elsewhere.example', 'c@elsewhere.example']


def test_blocks_combine_with_the_callers_exclusion():
    senders = [BLOCKED, 'roundup@elsewhere.example', 'a@elsewhere.example',
               'b@elsewhere.example']
    blocks = SenderBlocks(FakeBlockDb(senders={'u': [BLOCKED]}))
    out = oneshot_digest._fetch_window_emails(
        'u', 2, cap=2, gmail_client=_Gmail(senders), sender_blocks=blocks,
        exclude_email=lambda e: e['sender'].startswith('roundup'))
    assert [e['sender'] for e in out] == [
        'a@elsewhere.example', 'b@elsewhere.example']


def test_lookback_tiers_read_the_database_and_drop_blocked_mail(
        db, uid, tmp_path, monkeypatch):
    db.block_sender(uid, BLOCKED)
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 't.db'))
    gm = _Gmail([BLOCKED, 'a@elsewhere.example', BLOCKED, 'b@elsewhere.example'])
    out = oneshot_digest.gather_lookback_emails(
        uid, as_of='2026-09-16', days=60, gmail_client=gm)
    assert out
    assert all(e['sender'] != BLOCKED for e in out)
    # The same fake serves both tiers, so each blocked message is fetched in
    # each tier and dropped in each.
    assert gm.fetched.count('m0') == 2


class _Checkpoint:
    """Keeps finished stages by name and inputs, like a resumed build."""

    def __init__(self):
        self.saved = {}

    @staticmethod
    def _key(stage, inputs):
        return stage, json.dumps(inputs, sort_keys=True, default=str)

    def load(self, stage, inputs, schema_version=1):
        return self.saved.get(self._key(stage, inputs))

    def save(self, stage, inputs, payload, schema_version=1):
        self.saved[self._key(stage, inputs)] = payload

    def save_many(self, entries):
        for stage, inputs, payload, _version in entries:
            self.save(stage, inputs, payload)


def test_cached_mail_from_a_newly_blocked_sender_is_dropped_before_the_cap():
    senders = [BLOCKED, BLOCKED, 'a@elsewhere.example', 'b@elsewhere.example',
               'c@elsewhere.example']
    gm, checkpoint = _Gmail(senders), _Checkpoint()
    fake = FakeBlockDb()
    first = oneshot_digest._fetch_window_emails(
        'u', 2, cap=4, gmail_client=gm, checkpoint_context=checkpoint,
        sender_blocks=SenderBlocks(fake))
    assert [e['sender'] for e in first].count(BLOCKED) == 2
    fetched_before = sorted(gm.fetched)

    fake.senders['u'] = [BLOCKED]
    second = oneshot_digest._fetch_window_emails(
        'u', 2, cap=3, gmail_client=gm, checkpoint_context=checkpoint,
        sender_blocks=SenderBlocks(fake))
    assert [e['sender'] for e in second] == [
        'a@elsewhere.example', 'b@elsewhere.example', 'c@elsewhere.example']
    # The blocked messages came back from the saved copy, not from Gmail.
    assert sorted(set(gm.fetched)) == sorted(set(fetched_before) | {'m4'})
    assert gm.fetched.count('m0') == gm.fetched.count('m1') == 1


def test_supplied_sources_are_checked_against_each_mailbox_owner(monkeypatch):
    db = MagicMock()
    db.get_user.return_value = {'id': 'u1', 'email': 'owner@example.com',
                                'display_name': 'Owner'}
    db.get_user_children.return_value = [{'name': 'Kid'}]
    db.get_open_action_items.return_value = []
    db.get_week_ahead_events.return_value = []
    db.get_blocked_senders.side_effect = (
        lambda uid: [{'sender_email': BLOCKED}] if uid == 'u1' else [])
    db.get_blocked_domains.return_value = []

    def email(gid, sender, **extra):
        return dict({'id': gid, 'gmail_id': gid, 'threadId': 't' + gid,
                     'received_at': '1760500000000', 'sender': sender,
                     'date': 'Wed, 15 Oct 2026 07:00:00 -0400',
                     'subject': 'Note ' + gid, 'body': 'Body ' + gid}, **extra)

    reached_writer = []
    real = oneshot_digest._writer_source_emails
    monkeypatch.setattr(
        oneshot_digest, '_writer_source_emails',
        lambda emails, *a, **k: (reached_writer.append(
            [e['gmail_id'] for e in emails]) or real(emails, *a, **k)))
    monkeypatch.setattr(
        oneshot_digest, '_messages_create',
        lambda _client, **kwargs: SimpleNamespace(content=[SimpleNamespace(
            type='text', text=json.dumps({'events': [], 'action_items': []}))],
            usage=None))
    monkeypatch.setattr(oneshot_digest, '_log_oneshot_call', lambda *a, **k: None)
    monkeypatch.setattr(oneshot_digest, 'build_remember_block', lambda *a, **k: '')

    oneshot_digest.run_oneshot_digest(
        db, 'u1', persist=False, as_of='2026-10-15', check=False,
        school_retry_emails=[], school_retry_may1_emails=[],
        emails=[email('g1', f'Teacher <{BLOCKED}>'),
                email('g2', f'Teacher <{BLOCKED}>', source_mailbox_user_id='u2'),
                email('g3', 'Office <office@elsewhere.example>')])
    assert reached_writer[0] == ['g2', 'g3']


# 7. paired inbox

def test_paired_loader_applies_each_owners_blocks(monkeypatch):
    class HouseholdDb(FakeBlockDb):
        def fetch_active_users_for_household(self, household_id):
            return [{'id': 'u1', 'email': 'one@example.com'},
                    {'id': 'u2', 'email': 'two@example.com'}]

    fake = HouseholdDb(senders={'u1': [BLOCKED]})

    def fetch(uid, days, **kwargs):
        return [{'id': f'blocked-{uid}', 'message_id': f'blocked-{uid}',
                 'subject': f'Blocked {uid}', 'body': f'blocked body {uid}',
                 'sender': BLOCKED},
                {'id': f'other-{uid}', 'message_id': f'other-{uid}',
                 'subject': f'Other {uid}', 'body': f'other body {uid}',
                 'sender': 'office@elsewhere.example'}]

    monkeypatch.setattr(oneshot_digest, '_fetch_window_emails', fetch)
    loaded = main._household_oneshot_source_loader(
        fake, {'household_id': 'h1'})('current', '2026-09-16')
    ids = {row['id'] for row in loaded}
    assert 'blocked-u1' not in ids
    assert {'blocked-u2', 'other-u1', 'other-u2'} <= ids


# 8. Remember block

class RememberDb:
    def __init__(self, blocked):
        self.blocked = blocked
        self.actions = [
            {'item_id': 'a1', 'task': 'Blocked sender to-do', 'deadline': '2026-09-20',
             'source_sender': f'Teacher <{BLOCKED}>'},
            {'item_id': 'a2', 'task': 'Other sender to-do', 'deadline': '2026-09-20',
             'source_sender': 'office@elsewhere.example'},
            {'item_id': 'a3', 'task': 'No sender to-do', 'deadline': '2026-09-20'},
        ]
        self.events = [
            {'event_id': 'e1', 'title': 'Blocked sender event',
             'start_time': '2026-09-22', 'source_sender': BLOCKED},
            {'event_id': 'e2', 'title': 'Other sender event',
             'start_time': '2026-09-22', 'source_sender': 'office@elsewhere.example'},
            {'event_id': 'e3', 'title': 'No sender event', 'start_time': '2026-09-22'},
        ]

    def get_blocked_senders(self, user_id):
        return [{'sender_email': BLOCKED}] if self.blocked else []

    def get_blocked_domains(self, user_id):
        return []

    def get_open_action_items(self, user_id, as_of=None):
        return list(self.actions)

    def get_week_ahead_events(self, user_id, as_of=None, **kwargs):
        return list(self.events)


def test_remember_block_drops_saved_rows_from_blocked_senders():
    text = oneshot_digest.build_remember_block(
        RememberDb(True), 'u', 'owner@example.com', '2026-09-16')
    assert 'Blocked sender to-do' not in text
    assert 'Blocked sender event' not in text
    for kept in ('Other sender to-do', 'No sender to-do',
                 'Other sender event', 'No sender event'):
        assert kept in text


def test_remember_block_keeps_rows_after_unblock():
    text = oneshot_digest.build_remember_block(
        RememberDb(False), 'u', 'owner@example.com', '2026-09-16')
    assert 'Blocked sender to-do' in text
    assert 'Blocked sender event' in text


def test_shared_state_leaves_out_saved_events_from_blocked_senders(
        db, uid, monkeypatch):
    monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '1')
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', '*')
    today = '2026-09-16'
    partner = db.create_user('partner@example.com', 'g-partner', 'Partner')
    rows = [
        ('blocked', 'Blocked school assembly',
         'Teacher <teacher@greekschool.example>', None),
        ('pool', 'Unrelated pool party', 'office@elsewhere.example', None),
        ('partner', 'Partner copy assembly', BLOCKED, partner),
    ]
    for event_id, title, sender, mailbox in rows:
        db.add_pending_event(
            event_id=event_id, title=title, start_time='2026-09-20',
            user_id=uid, source_email_id='mail-' + event_id,
            source_sender=sender, source_mailbox_user_id=mailbox)
        db.register_briefing_item_source(
            uid, 'event', event_id,
            {'gmail_id': 'mail-' + event_id, 'date': '2026-09-15 12:00:00',
             'sender': sender, 'subject': title, 'body': title})
    titles = {r[1] for r in rows}
    assert {e['title'] for e in db.get_briefing_remember_state(uid)} == titles
    assert titles <= {e['title'] for e in
                      db.get_week_ahead_events(uid, as_of=today)}

    block_id = db.block_sender(uid, BLOCKED)
    # Readers that pass no check still get every event.
    assert {e['title'] for e in db.get_briefing_remember_state(uid)} == titles
    text = oneshot_digest.build_remember_block(
        db, uid, 'owner@example.com', today)
    assert 'SHARED STATE' in text
    assert 'Blocked school assembly' not in text
    assert 'Unrelated pool party' in text
    assert 'Partner copy assembly' in text
    assert 'greekschool.example' not in text
    assert 'elsewhere.example' not in text

    db.unblock_sender(uid, block_id)
    text = oneshot_digest.build_remember_block(
        db, uid, 'owner@example.com', today)
    assert 'Blocked school assembly' in text
    assert {e['title'] for e in db.get_briefing_remember_state(uid)} == titles


HISTORY_HEADER = "YESTERDAY'S SENT BRIEFING"


def _history_row(event_id, title, user_id):
    hide = signed_dismiss_url('https://dailynest.example', user_id, event_id)
    return ('<table class="dn-row" data-dn-one-brain-row="1"><!--dn-row--><!--dn-acts:1-->'
            '<tr><td class="dn-row-cell"><table class="dn-title-row"><tr><td class="dn-title-cell">'
            f'<div class="dn-row-title">{title}</div></td></tr></table>'
            f'<div class="dn-row-links"><a href="{hide}">Hide</a></div></td></tr></table>')


def _history_setup(db, uid, monkeypatch, extra_html=''):
    monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '1')
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', '*')
    partner = db.create_user('partner@example.com', 'g-partner', 'Partner')
    rows = [
        ('blocked', 'Blocked school assembly',
         'Teacher <teacher@greekschool.example>', None),
        ('pool', 'Unrelated pool party', 'office@elsewhere.example', None),
        ('partner', 'Partner copy assembly', BLOCKED, partner),
    ]
    for event_id, title, sender, mailbox in rows:
        db.add_pending_event(
            event_id=event_id, title=title, start_time='2026-09-20',
            user_id=uid, source_email_id='mail-' + event_id,
            source_sender=sender, source_mailbox_user_id=mailbox)
        db.register_briefing_item_source(
            uid, 'event', event_id,
            {'gmail_id': 'mail-' + event_id, 'date': '2026-09-15 12:00:00',
             'sender': sender, 'subject': title, 'body': title})
    html = ('<h2>Coming up</h2>' + extra_html
            + ''.join(_history_row(i, t, uid) for i, t, _s, _m in rows)
            + '<p>See you tomorrow.</p>')
    db.log_digest(3, 3, html, user_id=uid)
    with db._connection() as conn:
        conn.execute("UPDATE digest_history SET sent_at = '2026-09-15 11:00:00'"
                     " WHERE user_id = ?", (uid,))
    return db.block_sender(uid, BLOCKED)



def test_prior_briefing_history_leaves_out_blocked_rows(db, uid, monkeypatch):
    block_id = _history_setup(db, uid, monkeypatch)
    text = oneshot_digest.build_remember_block(
        db, uid, 'owner@example.com', '2026-09-16')
    assert HISTORY_HEADER in text
    assert 'Blocked school assembly' not in text
    history = text.split(HISTORY_HEADER, 1)[1]
    assert 'Unrelated pool party' in history
    assert 'Partner copy assembly' in history
    assert 'Blocked school assembly' not in history
    assert 'greekschool.example' not in text
    assert 'elsewhere.example' not in text

    db.unblock_sender(uid, block_id)
    text = oneshot_digest.build_remember_block(
        db, uid, 'owner@example.com', '2026-09-16')
    assert 'Blocked school assembly' in text.split(HISTORY_HEADER, 1)[1]


def test_prior_briefing_history_dropped_when_block_cannot_be_separated(
        db, uid, monkeypatch):
    block_id = _history_setup(
        db, uid, monkeypatch,
        extra_html='<p>One thing today: Blocked school assembly</p>')
    text = oneshot_digest.build_remember_block(
        db, uid, 'owner@example.com', '2026-09-16')
    assert HISTORY_HEADER not in text
    assert 'Blocked school assembly' not in text
    assert 'Unrelated pool party' in text
    assert 'Partner copy assembly' in text

    db.unblock_sender(uid, block_id)
    text = oneshot_digest.build_remember_block(
        db, uid, 'owner@example.com', '2026-09-16')
    assert HISTORY_HEADER in text


def test_prior_briefing_history_untouched_without_blocks(db, uid):
    html = '<h2>Coming up</h2>' + _history_row('e1', 'Pool party', uid)
    rows = [{'event_id': 'e1', 'title': 'Pool party'}]
    assert oneshot_digest._history_without_blocked_rows(
        html, db, uid, SenderBlocks(db), rows) is html


def _pair_household(db, owner, member):
    hh = db.insert_household(
        primary_user_id=owner, billing_tier='individual',
        stripe_subscription_id=None, timezone='America/New_York',
        digest_time='07:00', digest_frequency='daily', digest_days='everyday')
    db.update_user(owner, household_id=hh, role='primary')
    db.update_user(member, household_id=hh, role='partner')
    return hh


def _paired_history(db, uid, monkeypatch, rows, extra_rows_html=''):
    """Owner + partner in one household. `rows` are (event_id, title, sender,
    mailbox, start) where mailbox is None (owner's inbox) or 'partner'.
    Returns (partner id, yesterday's letter html)."""
    monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '1')
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', '*')
    partner = db.create_user('partner@example.com', 'g-partner', 'Partner')
    hh = _pair_household(db, uid, partner)
    assert {u['id'] for u in db.fetch_active_users_for_household(hh)} == {uid, partner}
    for event_id, title, sender, mailbox, start in rows:
        db.add_pending_event(
            event_id=event_id, title=title, start_time=start,
            user_id=uid, source_email_id='mail-' + event_id,
            source_sender=sender,
            source_mailbox_user_id=partner if mailbox == 'partner' else None)
        db.register_briefing_item_source(
            uid, 'event', event_id,
            {'gmail_id': 'mail-' + event_id, 'date': '2026-09-15 12:00:00',
             'sender': sender, 'subject': title, 'body': title})
    html = ('<h2>Coming up</h2>' + extra_rows_html
            + ''.join(_history_row(r[0], r[1], uid) for r in rows)
            + '<p>See you tomorrow.</p>')
    db.log_digest(3, 3, html, user_id=uid)
    with db._connection() as conn:
        conn.execute("UPDATE digest_history SET sent_at = '2026-09-15 11:00:00'"
                     " WHERE user_id = ?", (uid,))
    return partner, html


PARTNER_ONLY_ROWS = [
    ('partner-old', 'Partner inbox assembly', BLOCKED, 'partner', '2026-09-15'),
    ('owner-old', 'Owner inbox assembly', BLOCKED, None, '2026-09-15'),
    ('pool', 'Unrelated pool party', 'office@elsewhere.example', None,
     '2026-09-20'),
]


def _open_event_ids(db, uid):
    return {e['event_id'] for e in db.get_week_ahead_events(uid, as_of='2026-09-16')}


def _history_part(db, uid):
    text = oneshot_digest.build_remember_block(
        db, uid, 'owner@example.com', '2026-09-16')
    assert HISTORY_HEADER in text
    return text, text.split(HISTORY_HEADER, 1)[1]


@pytest.mark.parametrize('blocker', ['owner', 'partner'])
def test_prior_briefing_history_drops_blocked_row_when_nothing_is_open(
        db, uid, monkeypatch, blocker):
    rows = [
        ('blocked', 'Blocked school assembly',
         'Teacher <teacher@greekschool.example>',
         None if blocker == 'owner' else 'partner', '2026-09-15'),
        ('pool', 'Old pool party', 'office@elsewhere.example', None,
         '2026-09-15'),
    ]
    partner, html = _paired_history(db, uid, monkeypatch, rows)
    db.block_sender(uid if blocker == 'owner' else partner, BLOCKED)
    assert db.get_week_ahead_events(uid, as_of='2026-09-16') == []
    assert db.get_open_action_items(uid, as_of='2026-09-16') == []
    assert db.get_pending_event('blocked')

    cut = oneshot_digest._history_without_blocked_rows(
        html, db, uid, SenderBlocks(db), [])
    assert 'Blocked school assembly' not in cut
    assert 'Old pool party' in cut

    text, history = _history_part(db, uid)
    assert 'Old pool party' in history
    assert 'Blocked school assembly' not in text
    assert 'greekschool.example' not in text
    assert 'elsewhere.example' not in text


def test_prior_briefing_history_honors_a_partner_only_block_after_the_event_ages_out(
        db, uid, monkeypatch):
    partner, _html = _paired_history(db, uid, monkeypatch, PARTNER_ONLY_ROWS)
    db.block_sender(partner, BLOCKED)
    assert 'partner-old' not in _open_event_ids(db, uid)
    assert db.get_pending_event('partner-old')

    text, history = _history_part(db, uid)
    assert 'Partner inbox assembly' not in history
    assert 'Owner inbox assembly' in history
    assert 'Unrelated pool party' in history
    assert 'greekschool.example' not in text
    assert 'elsewhere.example' not in text


def test_prior_briefing_history_ignores_another_familys_saved_row(
        db, uid, monkeypatch):
    partner, _html = _paired_history(db, uid, monkeypatch, PARTNER_ONLY_ROWS[::2])
    stranger = db.create_user('stranger@example.com', 'g-stranger', 'Stranger')
    other = db.insert_household(
        primary_user_id=stranger, billing_tier='individual',
        stripe_subscription_id=None, timezone='America/New_York',
        digest_time='07:00', digest_frequency='daily', digest_days='everyday')
    db.update_user(stranger, household_id=other, role='primary')
    db.block_sender(partner, BLOCKED)
    db.block_sender(stranger, 'office@elsewhere.example')
    db.add_pending_event(
        event_id='stranger-ev', title='Other family recital',
        start_time='2026-09-15', user_id=stranger,
        source_email_id='mail-stranger-ev', source_sender=BLOCKED,
        source_mailbox_user_id=partner)
    html = ('<h2>Coming up</h2>'
            + _history_row('partner-old', 'Partner inbox assembly', uid)
            + _history_row('pool', 'Unrelated pool party', uid)
            + _history_row('stranger-ev', 'Other family recital', uid))
    before = db.get_pending_event('stranger-ev')

    blocks = SenderBlocks(db)
    cut = oneshot_digest._history_without_blocked_rows(
        html, db, uid, blocks,
        db.get_week_ahead_events(uid, as_of='2026-09-16'))
    assert 'Partner inbox assembly' not in cut
    assert 'Other family recital' in cut
    assert 'Unrelated pool party' in cut
    assert str(stranger) not in blocks._rules
    assert db.get_pending_event('stranger-ev') == before


def test_prior_briefing_history_does_not_use_a_saved_row_with_no_owner(
        db, uid, monkeypatch):
    rows = [
        ('orphan', 'Ownerless assembly', BLOCKED, None, '2026-09-15'),
        ('blocked', 'Blocked school assembly', BLOCKED, None, '2026-09-15'),
        ('pool', 'Unrelated pool party', 'office@elsewhere.example', None,
         '2026-09-20'),
    ]
    _partner, html = _paired_history(db, uid, monkeypatch, rows)
    db.block_sender(uid, BLOCKED)
    with db._connection() as conn:
        conn.execute("UPDATE pending_events SET user_id = NULL"
                     " WHERE event_id = 'orphan'")
    assert db.get_pending_event('orphan')['user_id'] is None

    cut = oneshot_digest._history_without_blocked_rows(
        html, db, uid, SenderBlocks(db), [])
    assert 'Blocked school assembly' not in cut
    # A row is only used once it is shown to belong to this briefing owner.
    assert 'Ownerless assembly' in cut
    assert 'Unrelated pool party' in cut


def test_prior_briefing_history_restores_the_row_when_the_partner_unblocks(
        db, uid, monkeypatch):
    partner, _html = _paired_history(db, uid, monkeypatch, PARTNER_ONLY_ROWS)
    block_id = db.block_sender(partner, BLOCKED)
    assert 'partner-old' not in _open_event_ids(db, uid)
    _text, history = _history_part(db, uid)
    assert 'Partner inbox assembly' not in history

    db.unblock_sender(partner, block_id)
    _text, history = _history_part(db, uid)
    assert 'Partner inbox assembly' in history
    assert 'Owner inbox assembly' in history
    assert 'Unrelated pool party' in history


def test_prior_briefing_history_checks_linked_rows_when_the_household_is_unreadable(
        db, uid, monkeypatch):
    partner, html = _paired_history(db, uid, monkeypatch, PARTNER_ONLY_ROWS)
    db.block_sender(partner, BLOCKED)
    assert 'partner-old' not in _open_event_ids(db, uid)

    def down(_user_id):
        raise RuntimeError('down')

    monkeypatch.setattr(db, 'get_user', down)
    cut = oneshot_digest._history_without_blocked_rows(
        html, db, uid, SenderBlocks(db), [])
    assert 'Partner inbox assembly' not in cut
    assert 'Unrelated pool party' in cut


# 9. today safety net

class SafetyDb(FakeBlockDb):
    def __init__(self, events):
        super().__init__(senders={'u1': [BLOCKED]})
        self._events = events

    def get_week_ahead_events(self, uid, **kwargs):
        return self._events

    def get_open_action_items(self, uid, **kwargs):
        return []

    def get_user_children(self, uid):
        return []


def test_today_safety_net_blocks_exactly_not_by_substring():
    def event(eid, title, sender):
        return {'event_id': eid, 'title': title, 'start_time': '2026-06-04',
                'child_name': 'Family', 'source_sender': sender}

    s = DigestSender.__new__(DigestSender)
    s.db = SafetyDb([
        event('e1', 'Blocked school assembly', f'Teacher <{BLOCKED}>'),
        event('e2', 'Lookalike school assembly', 'teacher@notgreekschool.example'),
        event('e3', 'Unrelated pool party', 'office@elsewhere.example'),
    ])
    s.user_id = 'u1'
    empty = ([], [], [], [], [], [], [])
    te, _ta, _n = s._v2_today_safety_net('2026-06-04', [], [], empty)
    titles = ' | '.join(e['title'] for e in te)
    assert 'Blocked school assembly' not in titles
    assert 'Lookalike school assembly' in titles
    assert 'Unrelated pool party' in titles


# 10. household partner blocks, yesterday's rows no longer open today

def _household(db, *user_ids):
    with db._connection() as conn:
        for uid_ in user_ids:
            conn.execute("UPDATE users SET household_id = 'h1' WHERE id = ?",
                         (uid_,))


def test_partner_only_block_cuts_history_row_that_is_no_longer_open(
        db, uid, monkeypatch):
    monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '1')
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', '*')
    today = '2026-09-16'
    partner = db.create_user('partner@example.com', 'g-partner', 'Partner')
    stranger = db.create_user('stranger@example.com', 'g-stranger', 'Stranger')
    _household(db, uid, partner)
    specs = [
        ('aged', 'Aged out school assembly', BLOCKED, partner, uid, '2026-09-15'),
        ('pool', 'Unrelated past pool party', 'office@elsewhere.example',
         None, uid, '2026-09-15'),
        ('foreign', 'Other account assembly', BLOCKED, partner, stranger,
         '2026-09-20'),
    ]
    for event_id, title, sender, mailbox, owner, start in specs:
        db.add_pending_event(
            event_id=event_id, title=title, start_time=start, user_id=owner,
            source_email_id='mail-' + event_id, source_sender=sender,
            source_mailbox_user_id=mailbox)
    assert db.get_week_ahead_events(uid, as_of=today) == []
    assert not db.get_open_action_items(uid, as_of=today)

    html = '<h2>Coming up</h2>' + ''.join(
        _history_row(i, t, uid) for i, t, *_ in specs)
    db.log_digest(3, 3, html, user_id=uid)
    with db._connection() as conn:
        conn.execute("UPDATE digest_history SET sent_at = '2026-09-15 11:00:00'"
                     " WHERE user_id = ?", (uid,))
    block_id = db.block_sender(partner, BLOCKED)

    text = oneshot_digest.build_remember_block(
        db, uid, 'owner@example.com', today)
    assert HISTORY_HEADER in text
    assert 'Aged out school assembly' not in text
    assert 'Unrelated past pool party' in text
    assert 'Other account assembly' in text
    assert 'greekschool.example' not in text

    db.unblock_sender(partner, block_id)
    text = oneshot_digest.build_remember_block(
        db, uid, 'owner@example.com', today)
    assert 'Aged out school assembly' in text.split(HISTORY_HEADER, 1)[1]


# 11. rollout block receipts

def test_rollout_block_new_then_undone(db, uid):
    receipt = block_domain_for_rollout(db, uid, '@GreekSchool.Example')
    assert receipt['created'] is True
    assert isinstance(receipt['block_id'], int)
    assert receipt['domain'] == DOMAIN
    assert undo_rollout_block(db, receipt) is True
    assert db.get_blocked_domains(uid) == []


def test_rollout_never_removes_a_block_the_family_already_had(db, uid):
    existing = db.block_domain(uid, DOMAIN)
    receipt = block_domain_for_rollout(db, uid, DOMAIN)
    assert receipt['created'] is False
    assert receipt['block_id'] == existing
    assert undo_rollout_block(db, receipt) is False
    assert [r['id'] for r in db.get_blocked_domains(uid)] == [existing]


def test_rollout_twice_only_the_first_receipt_undoes(db, uid):
    first = block_domain_for_rollout(db, uid, DOMAIN)
    second = block_domain_for_rollout(db, uid, DOMAIN)
    assert second['created'] is False
    assert undo_rollout_block(db, second) is False
    assert db.get_blocked_domains(uid)
    assert undo_rollout_block(db, first) is True
    assert db.get_blocked_domains(uid) == []


def test_rollout_undo_leaves_the_partners_own_block(db, uid):
    partner = db.create_user('partner@example.com', 'g-partner', 'Partner')
    theirs = db.block_domain(partner, DOMAIN)
    receipt = block_domain_for_rollout(db, uid, DOMAIN)
    assert receipt['created'] is True
    assert undo_rollout_block(db, receipt) is True
    assert [r['id'] for r in db.get_blocked_domains(partner)] == [theirs]


@pytest.mark.parametrize('bad', ['teacher@greekschool.example', '', None,
                                 'two words.example'])
def test_rollout_rejects_addresses_and_empty_domains(db, uid, bad):
    with pytest.raises(ValueError):
        block_domain_for_rollout(db, uid, bad)


def test_rollout_undo_ignores_a_block_the_family_re_added(db, uid):
    receipt = block_domain_for_rollout(db, uid, DOMAIN)
    db.unblock_domain(uid, receipt['block_id'])
    readded = db.block_domain(uid, DOMAIN)
    assert readded != receipt['block_id']
    assert undo_rollout_block(db, receipt) is False
    assert [r['id'] for r in db.get_blocked_domains(uid)] == [readded]


# 12. offline rollout rehearsal

def test_rollout_rehearsal_offline_no_send(db, uid, tmp_path, monkeypatch):
    import auth
    import email_service
    import gmail_client

    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 't.db'))
    monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '1')
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', '*')
    today = '2026-09-16'
    partner = db.create_user('partner@example.com', 'g-partner', 'Partner')
    _household(db, uid, partner)
    receipt = block_domain_for_rollout(db, uid, DOMAIN)

    teacher = f'Teacher <{BLOCKED}>'
    specs = [(f'greek{i}', f'Greek class {name}', teacher, f'2026-{day}')
             for i, (name, day) in enumerate(
                 [('one', '09-19'), ('two', '09-26'),
                  ('three', '10-03'), ('four', '10-10')])]
    specs.append(('pool', 'Unrelated pool party', 'office@elsewhere.example',
                  '2026-09-20'))
    for event_id, title, sender, start in specs:
        db.add_pending_event(
            event_id=event_id, title=title, start_time=start, user_id=uid,
            source_email_id='mail-' + event_id, source_sender=sender)
    html = '<h2>Coming up</h2>' + ''.join(
        _history_row(i, t, uid) for i, t, _s, _d in specs)
    db.log_digest(5, 5, html, user_id=uid)
    with db._connection() as conn:
        conn.execute("UPDATE digest_history SET sent_at = '2026-09-15 11:00:00'"
                     " WHERE user_id = ?", (uid,))

    fakes = {
        'creds-' + uid: _Gmail(
            [BLOCKED, 'office@elsewhere.example'],
            texts={'m0': ('Greek class moved', 'Greek class five is on Friday'),
                   'm1': ('Pool party reminder', 'Bring a towel')}),
        'creds-' + partner: _Gmail(
            [BLOCKED, 'office@elsewhere.example'],
            texts={'m0': ('Partner copy of Greek note', 'Partner body one'),
                   'm1': ('Partner pool note', 'Partner body two')}),
    }
    monkeypatch.setattr(auth, 'get_user_credentials', lambda member: 'creds-' + member)
    monkeypatch.setattr(gmail_client, 'GmailClient',
                        lambda credentials=None, **k: fakes[credentials])

    def no_send(*a, **k):
        raise AssertionError('no email in a rehearsal')
    monkeypatch.setattr(email_service, 'send_email', no_send)

    prompts = []

    def writer(_client, **kwargs):
        prompts.append(json.dumps(kwargs, default=str))
        return SimpleNamespace(content=[SimpleNamespace(
            type='text', text=json.dumps({'events': [], 'action_items': []}))],
            usage=None)
    monkeypatch.setattr(oneshot_digest, '_messages_create', writer)
    monkeypatch.setattr(oneshot_digest, '_log_oneshot_call', lambda *a, **k: None)

    loader = main._household_oneshot_source_loader(db, db.get_user(uid))

    def rehearse():
        del prompts[:]
        for gm in fakes.values():
            gm.fetched.clear()
        out = oneshot_digest.run_oneshot_digest(
            db, uid, live_source_loader=loader, persist=False, check=False,
            as_of=today, client=object(), school_retry_emails=[],
            school_retry_may1_emails=[])
        assert 'error' not in out, out
        return '\n'.join(prompts)

    blocked_run = rehearse()
    assert prompts
    for gone in ('Greek class one', 'Greek class two', 'Greek class three',
                 'Greek class four', 'Greek class moved', 'Greek class five'):
        assert gone not in blocked_run, gone
    for kept in ('Partner copy of Greek note', 'Pool party reminder',
                 'Unrelated pool party'):
        assert kept in blocked_run, kept
    assert len(db.get_user_digest_history(uid)) == 1
    for event_id, *_ in specs:
        row = db.get_pending_event(event_id)
        assert row and not row.get('hidden_at') and not row.get('dismissed_at')

    assert undo_rollout_block(db, receipt) is True
    restored = rehearse()
    assert 'Greek class one' in restored
    assert 'Greek class moved' in restored
