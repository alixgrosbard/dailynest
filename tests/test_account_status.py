"""Read-only /admin/account-status — catches the mistake that flagged
karina.rousou@gmail.com as a stalled signup when she's actually a recipient
on her partner's (zrousou) account. Checks three things per email: does it
own a real account with kids, is it a recipient on someone ELSE's account,
is it a paired household partner whose kids live on the other side.
"""
from unittest import mock

import pytest

import web_server


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key')
    web_server.app.config['TESTING'] = True
    with web_server.app.test_client() as c:
        yield c


KEY = 'test-admin-key'


def test_no_key_is_a_404(client):
    r = client.get('/admin/account-status?emails=a@example.com')
    assert r.status_code == 404


def test_missing_emails_param_is_400(client):
    r = client.get('/admin/account-status?key=' + KEY)
    assert r.status_code == 400


def test_recipient_on_another_account_not_stalled(client, monkeypatch):
    """The exact Karina shape: no own users row context matters, but she IS
    a recipient on zrousou's account."""
    db = mock.MagicMock()
    db.get_account_status_for_emails.return_value = [{
        'email': 'karina.rousou@gmail.com',
        'own_user': None,
        'own_children_count': 0,
        'own_has_token': False,
        'own_total_digests_sent': 0,
        'own_household_other_members': [],
        'recipient_of': [{
            'id': 'r1', 'recipient_is_active': 1, 'relationship': 'co-parent',
            'owner_user_id': 'u-zrousou', 'owner_email': 'zrousou@example.com',
            'owner_is_active': 1, 'owner_stripe_sub': 'sub_123',
            'owner_grandfathered': 0,
        }],
    }]
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)

    r = client.get('/admin/account-status?key=' + KEY + '&emails=karina.rousou@gmail.com')
    assert r.status_code == 200
    row = r.get_json()['accounts'][0]
    assert row['verdict'] == 'recipient_on_another_account'
    assert 'zrousou@example.com' in row['explanation']


def test_genuinely_never_finished(client, monkeypatch):
    db = mock.MagicMock()
    db.get_account_status_for_emails.return_value = [{
        'email': 'stalled@example.com',
        'own_user': {'id': 'u1', 'email': 'stalled@example.com', 'is_active': 1},
        'own_children_count': 0,
        'own_has_token': False,
        'own_total_digests_sent': 0,
        'own_household_other_members': [],
        'recipient_of': [],
    }]
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)

    r = client.get('/admin/account-status?key=' + KEY + '&emails=stalled@example.com')
    row = r.get_json()['accounts'][0]
    assert row['verdict'] == 'genuinely_never_finished'


def test_receiving_digests_no_kids_is_not_stalled(client, monkeypatch):
    """Heather Carraway shape: getting real briefings, just hasn't added kids."""
    db = mock.MagicMock()
    db.get_account_status_for_emails.return_value = [{
        'email': 'heather@example.com',
        'own_user': {'id': 'u2', 'email': 'heather@example.com', 'is_active': 1},
        'own_children_count': 0,
        'own_has_token': True,
        'own_total_digests_sent': 12,
        'own_household_other_members': [],
        'recipient_of': [],
    }]
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)

    r = client.get('/admin/account-status?key=' + KEY + '&emails=heather@example.com')
    row = r.get_json()['accounts'][0]
    assert row['verdict'] == 'receiving_digests_no_kids'


def test_paired_household_partner(client, monkeypatch):
    db = mock.MagicMock()
    db.get_account_status_for_emails.return_value = [{
        'email': 'partner@example.com',
        'own_user': {'id': 'u3', 'email': 'partner@example.com', 'is_active': 1,
                      'household_id': 'hh1'},
        'own_children_count': 0,
        'own_has_token': True,
        'own_total_digests_sent': 0,
        'own_household_other_members': [
            {'id': 'u4', 'email': 'primary@example.com', 'role': 'primary', 'is_active': 1}],
        'recipient_of': [],
    }]
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)

    r = client.get('/admin/account-status?key=' + KEY + '&emails=partner@example.com')
    row = r.get_json()['accounts'][0]
    assert row['verdict'] == 'paired_household_partner'
    assert 'primary@example.com' in row['explanation']


def test_no_account_found(client, monkeypatch):
    db = mock.MagicMock()
    db.get_account_status_for_emails.return_value = [{
        'email': 'ghost@example.com',
        'own_user': None,
        'own_children_count': 0,
        'own_has_token': False,
        'own_total_digests_sent': 0,
        'own_household_other_members': [],
        'recipient_of': [],
    }]
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)

    r = client.get('/admin/account-status?key=' + KEY + '&emails=ghost@example.com')
    row = r.get_json()['accounts'][0]
    assert row['verdict'] == 'no_account_found'


def test_no_writes(client, monkeypatch):
    db = mock.MagicMock()
    db.get_account_status_for_emails.return_value = []
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)

    r = client.get('/admin/account-status?key=' + KEY + '&emails=a@example.com')
    assert r.status_code == 200
    db.delete_user.assert_not_called()
    db.update_user.assert_not_called()


# ---------------------------------------------------------------------------
# The lookup itself. The tests above mock this method, so a broken JOIN
# would still paint the right verdict. Karina's case is why the method
# exists: she has no kids on her own row and is a recipient elsewhere.
# ---------------------------------------------------------------------------

class TestLookupFacts:
    def test_a_recipient_on_someone_elses_account_is_found(self, temp_db):
        owner = temp_db.create_user('zrousou@example.com', 'g-z', 'Z')
        temp_db.add_child(owner, 'Sam')
        temp_db.add_recipient(owner, 'karina.rousou@gmail.com',
                              'Karina', 'co-parent')

        rows = temp_db.get_account_status_for_emails(
            ['KARINA.ROUSOU@gmail.com'])
        assert len(rows) == 1
        row = rows[0]
        assert row['email'] == 'karina.rousou@gmail.com'
        assert row['own_user'] is None
        assert row['own_children_count'] == 0
        assert row['recipient_of']
        assert row['recipient_of'][0]['owner_email'] == 'zrousou@example.com'
        assert row['recipient_of'][0]['owner_user_id'] == owner

    def test_own_row_without_kids_does_not_hide_the_recipient_link(
            self, temp_db):
        """She signed up, then became a recipient. The own row is empty
        of kids; the recipient join is the fact that stops a stall flag."""
        owner = temp_db.create_user('zrousou@example.com', 'g-z', 'Z')
        temp_db.add_child(owner, 'Sam')
        temp_db.add_recipient(owner, 'karina.rousou@gmail.com',
                              'Karina', 'co-parent')
        temp_db.create_user('karina.rousou@gmail.com', 'g-k', 'Karina')

        row = temp_db.get_account_status_for_emails(
            ['karina.rousou@gmail.com'])[0]
        assert row['own_user'] is not None
        assert row['own_children_count'] == 0
        assert row['recipient_of'][0]['owner_email'] == 'zrousou@example.com'

    def test_a_paired_partner_sees_the_other_household_member(self, temp_db):
        primary = temp_db.create_user('primary@example.com', 'g-p', 'P')
        partner = temp_db.create_user('partner@example.com', 'g-k', 'K')
        hh = temp_db.get_user(primary)['household_id']
        with temp_db._connection() as conn:
            conn.execute(
                "UPDATE users SET household_id = ?, role = 'partner' "
                "WHERE id = ?", (hh, partner))

        row = temp_db.get_account_status_for_emails(
            ['partner@example.com'])[0]
        others = row['own_household_other_members']
        assert [m['email'] for m in others] == ['primary@example.com']
        assert row['own_children_count'] == 0
        assert row['recipient_of'] == []

    def test_a_real_stalled_signup_has_no_other_relationship(self, temp_db):
        temp_db.create_user('stalled@example.com', 'g-s', 'S')
        row = temp_db.get_account_status_for_emails(
            ['stalled@example.com'])[0]
        assert row['own_user'] is not None
        assert row['own_children_count'] == 0
        assert row['own_has_token'] is False
        assert row['own_total_digests_sent'] == 0
        assert row['own_household_other_members'] == []
        assert row['recipient_of'] == []

    def test_token_and_sent_letters_are_counted(self, temp_db):
        uid = temp_db.create_user('heather@example.com', 'g-h', 'H')
        with temp_db._connection() as conn:
            conn.execute(
                "INSERT INTO user_tokens (user_id, access_token, "
                "refresh_token) VALUES (?, ?, ?)", (uid, 'a', 'r'))
            conn.execute(
                "INSERT INTO digest_history (user_id, sent_at, subject) "
                "VALUES (?, ?, ?)",
                (uid, '2026-09-01 11:00:00', 'briefing'))

        row = temp_db.get_account_status_for_emails(
            ['heather@example.com'])[0]
        assert row['own_has_token'] is True
        assert row['own_total_digests_sent'] == 1
        assert row['own_children_count'] == 0

    def test_blank_addresses_are_skipped_not_a_crash(self, temp_db):
        temp_db.create_user('real@example.com', 'g-r', 'R')
        rows = temp_db.get_account_status_for_emails(
            ['', '  ', None, 'real@example.com'])
        assert [r['email'] for r in rows] == ['real@example.com']

    def test_unknown_email_is_an_empty_facts_row(self, temp_db):
        row = temp_db.get_account_status_for_emails(
            ['ghost@example.com'])[0]
        assert row['own_user'] is None
        assert row['recipient_of'] == []
        assert row['own_household_other_members'] == []
