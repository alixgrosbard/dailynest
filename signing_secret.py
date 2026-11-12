"""The one place a signed link gets its key.

Every HMAC-signed link (See email, unsubscribe, unhide, review pages) used
to fall back to the literal string 'dev-secret-key-change-in-prod' when
SECRET_KEY was missing. That string is in this repository, so one deleted
setting would have made every family's links forgeable. Now a missing
SECRET_KEY means a random key made once per process: links stay
unforgeable, they just stop working after a restart, and the log says so.
"""
import os
import secrets
import threading

_EPHEMERAL = None
_LOCK = threading.Lock()


def secret_key() -> str:
    """SECRET_KEY, or a random per-process key when it is not set."""
    key = os.environ.get('SECRET_KEY') or ''
    if key:
        return key
    global _EPHEMERAL
    with _LOCK:
        if _EPHEMERAL is None:
            _EPHEMERAL = secrets.token_hex(32)
            print('[signing] SECRET_KEY is not set; signed links use a '
                  'temporary key and stop working at the next restart')
        return _EPHEMERAL


def secret_key_bytes() -> bytes:
    return secret_key().encode('utf-8')
