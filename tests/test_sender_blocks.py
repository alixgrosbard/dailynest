"""Per-user sender blocks are enforced, exactly, across the briefing pipeline."""
import pytest

import main
import oneshot_digest
from database import Database
from digest_sender import DigestSender
from sender_blocks import SenderBlocks, sender_address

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
    def __init__(self, senders):
        self.senders = senders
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
        return {'subject': mid, 'body': 'hi', 'threadId': mid, 'received_at': '1',
                'sender': self.senders[int(mid[1:])]}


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
