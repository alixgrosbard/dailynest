"""See email without an exact Gmail id opens the email, not the inbox.

A mail.google.com #search link drops its search on a phone and shows the
inbox (Alix, 2026-10-15). The letter now links our own signed /find-email
route, which searches the family's Gmail on the server and opens the match.
"""
from urllib.parse import parse_qs, urlsplit

import pytest

from digest_sender import DigestSender
from source_delivery_contract import validate_source_controls
from source_email_links import (email_find_query, signed_email_find_url,
                                verify_email_find_token)


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'find-email-test-secret')


def _path(url):
    parts = urlsplit(url)
    return parts.path + '?' + parts.query


@pytest.fixture
def finder(client, monkeypatch):
    import web_server
    import source_provider_deadline
    db = web_server.Database()
    uid = db.create_user('finder-parent@example.com', 'google-finder', 'Parent')
    other = db.create_user('finder-other@example.com', 'google-finder-2', 'Other')
    results = {'value': []}
    seen = []

    def fake_find(credential_loader, mailbox_id, query, max_results=5):
        seen.append((mailbox_id, query))
        return list(results['value'])

    monkeypatch.setattr(source_provider_deadline, 'find_messages', fake_find)
    return {'uid': uid, 'other': other, 'results': results, 'seen': seen}


def test_query_uses_subject_then_title_and_drops_operator_breakers():
    assert email_find_query({'source_subject': 'Picnic (Sept) "info"'}) == \
        'subject:(Picnic Sept info)'
    assert email_find_query({'title': 'School picnic'}) == 'School picnic'
    assert email_find_query({}) == ''


def test_token_binds_owner_mailbox_and_query():
    url = signed_email_find_url('https://dailynest.io', 'u1', 'u1', 'subject:(A)')
    q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert verify_email_find_token('u1', 'u1', 'subject:(A)', q['t'])
    assert not verify_email_find_token('u1', 'u1', 'subject:(B)', q['t'])
    assert not verify_email_find_token('u2', 'u1', 'subject:(A)', q['t'])
    assert not verify_email_find_token('u1', 'u2', 'subject:(A)', q['t'])


def test_one_match_opens_that_email(client, finder):
    finder['results']['value'] = [
        {'id': 'abc123', 'subject': 'School picnic information', 'sender': 'x', 'date': ''}]
    url = signed_email_find_url('http://localhost', finder['uid'], finder['uid'],
                                'subject:(School picnic information)')
    resp = client.get(_path(url))
    assert resp.status_code == 302
    assert urlsplit(resp.headers['Location']).path == '/email/abc123'
    assert finder['seen'] == [(finder['uid'], 'subject:(School picnic information)')]


def test_one_exact_subject_among_several_opens_it(client, finder):
    finder['results']['value'] = [
        {'id': 'm1', 'subject': 'Re: School picnic information', 'sender': '', 'date': ''},
        {'id': 'm2', 'subject': 'School picnic information and more', 'sender': '', 'date': ''},
    ]
    url = signed_email_find_url('http://localhost', finder['uid'], finder['uid'],
                                'subject:(School picnic information)')
    resp = client.get(_path(url))
    assert resp.status_code == 302
    assert urlsplit(resp.headers['Location']).path == '/email/m1'


def test_several_equal_matches_get_a_pick_list(client, finder):
    finder['results']['value'] = [
        {'id': 'm1', 'subject': 'Weekly update', 'sender': 'School', 'date': 'Mon'},
        {'id': 'm2', 'subject': 'Weekly update', 'sender': 'School', 'date': 'Tue'},
    ]
    url = signed_email_find_url('http://localhost', finder['uid'], finder['uid'],
                                'subject:(Weekly update)')
    resp = client.get(_path(url))
    body = resp.get_data(as_text=True)
    assert resp.status_code == 200
    assert 'Which email?' in body
    assert '/email/m1?' in body and '/email/m2?' in body
    assert 'mail.google.com' not in body


def test_no_match_says_so_and_never_opens_the_inbox(client, finder):
    url = signed_email_find_url('http://localhost', finder['uid'], finder['uid'],
                                'subject:(Gone)')
    resp = client.get(_path(url))
    assert resp.status_code == 404
    assert 'find this email in your Gmail' in resp.get_data(as_text=True)
    assert 'Location' not in resp.headers


def test_tampered_query_is_refused_before_any_search(client, finder):
    url = signed_email_find_url('http://localhost', finder['uid'], finder['uid'],
                                'subject:(Picnic)')
    resp = client.get(_path(url).replace('Picnic', 'Bank'))
    assert resp.status_code == 401
    assert finder['seen'] == []


def test_another_familys_mailbox_is_refused(client, finder):
    url = signed_email_find_url('http://localhost', finder['uid'], finder['other'],
                                'subject:(Picnic)')
    resp = client.get(_path(url))
    assert resp.status_code == 404
    assert finder['seen'] == []


class _ContractDB:
    def get_user(self, user_id):
        return {'id': user_id, 'is_active': 1, 'household_id': None}


def test_delivery_check_accepts_a_signed_find_link_and_rejects_tampering():
    url = signed_email_find_url('https://dailynest.io', 'owner-1', 'owner-1',
                                'subject:(School picnic)')
    html = f'<a href="{url}">See email</a>'
    assert validate_source_controls(html, owner_id='owner-1', db=_ContractDB(),
                                    require_context=True) == []
    bad = html.replace('School', 'Bank')
    codes = [v['code'] for v in validate_source_controls(
        bad, owner_id='owner-1', db=_ContractDB(), require_context=True)]
    assert 'invalid_find_signature' in codes
    other = [v['code'] for v in validate_source_controls(
        html, owner_id='owner-2', db=_ContractDB(), require_context=True)]
    assert 'find_owner_mismatch' in other


def test_legacy_renderer_fallback_uses_the_finder(monkeypatch):
    sender = DigestSender(None, 'https://dailynest.io', None, user_id='parent-1')
    url = sender._v2_gmail_search_url({'source_subject': 'Lunch menu'})
    assert urlsplit(url).path == '/find-email'
    assert 'mail.google.com' not in url
