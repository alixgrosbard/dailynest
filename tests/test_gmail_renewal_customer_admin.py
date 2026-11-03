"""Authenticated private renewal coverage routes; synthetic accounts only."""
from types import SimpleNamespace
import pytest


@pytest.mark.parametrize('key', [None, 'wrong', 'téšt'])
def test_customer_tracker_denies_before_database_construction(client, monkeypatch, key):
    import web_server
    monkeypatch.setenv('ADMIN_KEY', 'private-test-key')
    def forbidden():
        pytest.fail('unauthorized request constructed Database')
    monkeypatch.setattr(web_server, 'Database', forbidden)
    query = {'key': key} if key else {}
    response = client.get('/admin/gmail-renewal-customers', query_string=query)
    assert response.status_code == 404
    assert response.cache_control.private and response.cache_control.no_store
    assert response.headers['Referrer-Policy'] == 'no-referrer'


def test_customer_tracker_no_configured_admin_key_is_denied(client, monkeypatch):
    import web_server
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    monkeypatch.setattr(web_server, 'Database', lambda: pytest.fail('must not access DB'))
    assert client.get('/admin/gmail-renewal-customers?key=anything').status_code == 404


def tracker_stub():
    from gmail_renewal_customer_tracker import build_customer_tracker
    from datetime import datetime, timezone
    return build_customer_tracker({'users': [{'id':'synthetic', 'email':'private@example.com',
        'display_name':'<Private Parent>', 'is_active':0, 'billing_entitled':1,
        'reauth_required_at':'2026-10-20T12:00:00Z'}]},
        now=datetime(2026,10,26,13,tzinfo=timezone.utc))


@pytest.mark.parametrize('path', ['/admin/gmail-renewal-customers', '/admin/gmail-renewals?format=html', '/admin/gmail-renewals?format=table'])
def test_customer_tracker_html_is_private_and_escaped(client, monkeypatch, path):
    import web_server
    import gmail_renewal_customer_tracker as tracker
    monkeypatch.setenv('ADMIN_KEY', 'private-test-key')
    monkeypatch.setattr(web_server, 'Database', lambda: object())
    payload = tracker_stub()
    monkeypatch.setattr(tracker, 'build_customer_tracker', lambda db, **kwargs: payload)
    separator = '&' if '?' in path else '?'
    response = client.get(path + separator + 'key=private-test-key')
    assert response.status_code == 200
    assert response.mimetype == 'text/html'
    body = response.get_data(as_text=True)
    assert '&lt;Private Parent&gt;' in body
    assert 'private-test-key' not in body
    assert '?key=' not in body and '?token=' not in body
    assert response.cache_control.private and response.cache_control.no_store
    assert response.headers['Referrer-Policy'] == 'no-referrer'


def test_customer_tracker_json_and_old_json_contract(client, monkeypatch):
    import web_server
    import gmail_renewal_customer_tracker as tracker
    import gmail_renewal_tracking as tracking
    monkeypatch.setenv('ADMIN_KEY', 'private-test-key')
    payload = {'rows': [{'user_id':'synthetic'}], 'coverage': {'account_count':1}}
    monkeypatch.setattr(tracker, 'build_customer_tracker', lambda db, **kw: payload)
    db = SimpleNamespace(list_gmail_renewal_cycles=lambda: [])
    monkeypatch.setattr(web_server, 'Database', lambda: db)
    monkeypatch.setattr(tracking, 'build_renewal_roster', lambda db: [])
    response = client.get('/admin/gmail-renewal-customers?key=private-test-key&format=json')
    assert response.status_code == 200 and response.json == payload
    old = client.get('/admin/gmail-renewals?key=private-test-key')
    assert old.status_code == 200
    assert set(old.json) == {'summary','cycles','outreach_roster','note'}


def test_customer_tracker_read_failure_is_503_not_a_partial_census(client, monkeypatch):
    import web_server
    import gmail_renewal_customer_tracker as tracker
    monkeypatch.setenv('ADMIN_KEY', 'private-test-key')
    monkeypatch.setattr(web_server, 'Database', lambda: object())
    def broken(db, **kwargs):
        raise RuntimeError('SECRET private error must not escape')
    monkeypatch.setattr(tracker, 'build_customer_tracker', broken)
    response = client.get('/admin/gmail-renewal-customers?key=private-test-key&format=json')
    assert response.status_code == 503
    assert 'rows' not in response.json
    assert 'SECRET' not in response.get_data(as_text=True)
    assert response.cache_control.private and response.cache_control.no_store


@pytest.mark.parametrize('query', ['format=invalid', 'date=not-a-date'])
def test_customer_tracker_invalid_options_fail_before_database(client, monkeypatch, query):
    import web_server
    monkeypatch.setenv('ADMIN_KEY', 'private-test-key')
    monkeypatch.setattr(web_server, 'Database', lambda: pytest.fail('invalid request accessed DB'))
    response = client.get('/admin/gmail-renewal-customers?key=private-test-key&' + query)
    assert response.status_code == 400
    assert response.cache_control.private and response.cache_control.no_store
