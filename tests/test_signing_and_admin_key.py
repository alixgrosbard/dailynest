"""Signed links never use a known default key; admin key checks are
constant-time and fail closed."""
import importlib
import os

import pytest


def test_secret_key_used_when_set(monkeypatch):
    import signing_secret
    monkeypatch.setenv('SECRET_KEY', 'real-key')
    assert signing_secret.secret_key() == 'real-key'
    assert signing_secret.secret_key_bytes() == b'real-key'


def test_missing_secret_key_is_random_not_the_old_default(monkeypatch):
    import signing_secret
    monkeypatch.delenv('SECRET_KEY', raising=False)
    monkeypatch.setattr(signing_secret, '_EPHEMERAL', None)
    key = signing_secret.secret_key()
    assert key and key != 'dev-secret-key-change-in-prod'
    # Stable for the life of the process, so links made now verify now.
    assert signing_secret.secret_key() == key


def test_no_module_falls_back_to_the_public_default():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    offenders = []
    for name in os.listdir(root):
        if not name.endswith('.py') or name == 'signing_secret.py':
            continue
        with open(os.path.join(root, name), encoding='utf-8') as fh:
            if 'dev-secret-key-change-in-prod' in fh.read():
                offenders.append(name)
    assert offenders == []


def test_signed_email_link_does_not_verify_with_the_old_default(monkeypatch):
    import hashlib
    import hmac
    import signing_secret
    import digest_sender
    monkeypatch.delenv('SECRET_KEY', raising=False)
    monkeypatch.setattr(signing_secret, '_EPHEMERAL', None)
    forged = hmac.new(b'dev-secret-key-change-in-prod',
                      b'u1:g1', hashlib.sha256).hexdigest()
    assert not digest_sender.verify_email_token('u1', 'g1', forged)
    assert not digest_sender.verify_email_token('u1', 'g1', forged[:32])


@pytest.mark.parametrize('supplied,expected,ok', [
    ('k' * 64, 'k' * 64, True),
    ('k' * 63, 'k' * 64, False),
    ('', 'k' * 64, False),
    ('k' * 64, '', False),
    (None, 'k' * 64, False),
])
def test_admin_key_matches(supplied, expected, ok):
    import web_server
    assert web_server._admin_key_matches(supplied, expected) is ok


def test_no_plain_inequality_admin_key_checks_left():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, 'web_server.py'), encoding='utf-8') as fh:
        src = fh.read()
    assert 'admin_key != expected' not in src
    assert "get('key', '') != expected" not in src
