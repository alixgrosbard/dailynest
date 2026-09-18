"""Viewer fallback uses only a verified owned item and its recorded mailbox."""
from unittest.mock import MagicMock
import pytest

from tests.test_item_email_links import sources, path, item_url, household


@pytest.fixture
def retained(client, sources, monkeypatch):
    db, owner, partner, calls = sources
    monkeypatch.setenv('NATIVE_SOURCE_RETENTION_ENABLED', '1')
    monkeypatch.setenv('ENCRYPTION_KEY', 'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    return db, owner, partner, calls


@pytest.mark.parametrize('partner_source', [False, True])
@pytest.mark.parametrize('failure', ['disconnected', 'not_found'])
def test_saved_original_survives_inbox_loss(client, retained, monkeypatch, partner_source, failure):
    import web_server
    import googleapiclient.discovery
    from googleapiclient.errors import HttpError
    import httplib2
    db, owner, partner, calls = retained
    mailbox = partner if partner_source else owner
    if partner_source:
        household(db, owner, partner)
        with db._connection() as conn:
            conn.execute('UPDATE pending_events SET source_mailbox_user_id=? WHERE event_id=?',
                         (partner, 'first'))
    db.save_native_source(owner, 'original-mail', mailbox, '<Original subject>',
                          'School', '<script>private original text</script>', '', True)
    if failure == 'disconnected':
        monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: None)
    else:
        service = MagicMock()
        error = HttpError(httplib2.Response({'status':404}), b'not found')
        # conftest replaces HttpError with a plain Exception subclass.
        error.resp = httplib2.Response({'status':404})
        service.users.return_value.messages.return_value.get.return_value.execute.side_effect = error
        monkeypatch.setattr(googleapiclient.discovery, 'build', lambda *a, **k: service)
    response = client.get(path(item_url(owner)), follow_redirects=True)
    assert response.status_code == 200
    assert b'Saved original email' in response.data
    assert b'&lt;script&gt;private original text&lt;/script&gt;' in response.data
    assert b'<script>private' not in response.data
    assert b'shortened when received' in response.data
    assert b'attachment files are not included' in response.data
    assert calls == []


def test_available_gmail_is_preferred_and_archive_stays_private(client, retained):
    db, owner, _, calls = retained
    db.save_native_source(owner, 'original-mail', owner, 'Saved subject', 'School', 'ARCHIVED ONLY')
    response = client.get(path(item_url(owner)), follow_redirects=True)
    assert response.status_code == 200
    assert calls == [(owner, 'original-mail')]
    assert b'ARCHIVED ONLY' not in response.data


def test_member_departure_blocks_saved_copy_without_trying_primary(client, retained, monkeypatch):
    import web_server
    db, owner, partner, calls = retained
    household(db, owner, partner)
    with db._connection() as conn:
        conn.execute('UPDATE pending_events SET source_mailbox_user_id=? WHERE event_id=?', (partner,'first'))
    db.save_native_source(owner, 'original-mail', partner, 'Saved', 'School', 'PRIVATE PARTNER COPY')
    db.update_user(partner, household_id='left-household')
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: None)
    response=client.get(path(item_url(owner)), follow_redirects=True)
    assert response.status_code == 404
    assert b'PRIVATE PARTNER COPY' not in response.data
    assert calls == []


def test_saved_html_is_sandboxed(client, retained, monkeypatch):
    import web_server
    db, owner, _, _ = retained
    db.save_native_source(owner, 'original-mail', owner, 'Original', 'School', '',
                          '<script>alert(1)</script><p>Original HTML</p>')
    monkeypatch.setattr(web_server, 'get_user_credentials', lambda uid, **kwargs: None)
    response=client.get(path(item_url(owner)), follow_redirects=True)
    assert response.status_code == 200
    assert b'&lt;script&gt;' in response.data
    assert b'sandbox="allow-popups allow-popups-to-escape-sandbox"' in response.data
    assert b'allow-scripts' not in response.data


@pytest.mark.parametrize('change', ['owner_inactive', 'partner_inactive', 'partner_left', 'primary_changed'])
def test_old_signed_forward_link_rechecks_current_household(client, retained, change):
    from digest_sender import signed_email_url
    db, owner, partner, calls = retained
    household(db, owner, partner)
    db.save_submitted_source(owner, 'fwd-original', partner, 'Forward', 'School', 'PRIVATE FORWARD')
    old_url=signed_email_url('https://dailynest.io', owner, 'fwd-original')
    assert client.get(path(old_url)).status_code == 200
    if change.endswith('inactive'):
        db.update_user(owner if change=='owner_inactive' else partner, is_active=0)
    elif change=='partner_left':
        db.update_user(partner, household_id='departed-household')
    else:
        with db._connection() as conn:
            conn.execute('UPDATE households SET primary_user_id=? WHERE id=?',
                         (partner, db.get_user(owner)['household_id']))
    response=client.get(path(old_url))
    assert response.status_code == 404
    assert b'PRIVATE FORWARD' not in response.data
    assert db.get_submitted_source(owner,'fwd-original') is None
    assert calls == []
