"""Per-user allowlist scoping on top of DIGEST_LAYOUT_REFRESH (2026-08-05).

DIGEST_NEW_LAYOUT is already on for 100% of the fleet, so a bare
DIGEST_LAYOUT_REFRESH=1 flip would hit every customer's next scheduled send.
DIGEST_LAYOUT_REFRESH_ALLOWLIST scopes the refresh to specific emails on top
of the env var, so it can go to the founder's real account first.

Pins:
  - allowlisted email + flag on  = refresh
  - non-allowlisted email + flag on = no refresh (byte-identical to flag off)
  - no email threaded through + flag on = no refresh (fails CLOSED, never
    "allowlist doesn't apply")
  - the admin-preview force override renders the refresh regardless of
    email/allowlist state (and regardless of the flag)
"""
import os
import shutil
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import (
    DigestSender,
    DIGEST_LAYOUT_REFRESH_ALLOWLIST,
    layout_refresh_enabled,
)


@pytest.fixture
def tmp():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _sender(tmp, email, monkeypatch, flag_on):
    from database import Database
    monkeypatch.setenv('DIGEST_LAYOUT_REFRESH', '1' if flag_on else '0')
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user(email, f'g-{email}', 'Test Parent') if email else None
    s = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._render_variant = 'new'  # the refresh only ever applies on top of 'new'
    return s


def test_allowlist_seeded_with_founder_plus_2_0_friendlies():
    assert DIGEST_LAYOUT_REFRESH_ALLOWLIST == frozenset({
        'alixgrosbard@gmail.com',
        'lcfreeman@gmail.com',
        'beckykatzdavis@gmail.com',
        'jpkafenbaum@gmail.com',
        'samanthasrappaport@gmail.com',
        'meg.murphy07@gmail.com',
        'francesmfontaine@gmail.com',
        'andrea.mana2@gmail.com',
        'bettyojones@gmail.com',
    })


def test_flag_on_allowlisted_email_is_true():
    os.environ['DIGEST_LAYOUT_REFRESH'] = '1'
    try:
        assert layout_refresh_enabled('alixgrosbard@gmail.com') is True
    finally:
        os.environ.pop('DIGEST_LAYOUT_REFRESH', None)


def test_flag_on_non_allowlisted_email_is_false():
    os.environ['DIGEST_LAYOUT_REFRESH'] = '1'
    try:
        assert layout_refresh_enabled('someone.else@example.com') is False
    finally:
        os.environ.pop('DIGEST_LAYOUT_REFRESH', None)


def test_flag_on_no_email_fails_closed():
    os.environ['DIGEST_LAYOUT_REFRESH'] = '1'
    try:
        assert layout_refresh_enabled(None) is False
        assert layout_refresh_enabled('') is False
    finally:
        os.environ.pop('DIGEST_LAYOUT_REFRESH', None)


def test_flag_off_allowlisted_email_is_still_false():
    os.environ['DIGEST_LAYOUT_REFRESH'] = '0'
    try:
        assert layout_refresh_enabled('alixgrosbard@gmail.com') is False
    finally:
        os.environ.pop('DIGEST_LAYOUT_REFRESH', None)


def test_sender_allowlisted_email_flag_on_renders_refresh(tmp, monkeypatch):
    s = _sender(tmp, 'alixgrosbard@gmail.com', monkeypatch, flag_on=True)
    assert s._is_refresh() is True


def test_sender_non_allowlisted_email_flag_on_does_not_render_refresh(tmp, monkeypatch):
    s = _sender(tmp, 'someone.else@example.com', monkeypatch, flag_on=True)
    assert s._is_refresh() is False


def test_sender_no_user_id_flag_on_fails_closed(tmp, monkeypatch):
    """No user_id threaded through at all (self._cached_user_email stays
    None from __init__) — must never be treated as "allowlist doesn't
    apply"."""
    s = _sender(tmp, None, monkeypatch, flag_on=True)
    assert not s._cached_user_email
    assert s._is_refresh() is False


def test_force_override_renders_refresh_on_non_allowlisted_account(tmp, monkeypatch):
    """The admin-preview bypass (/admin/send-digest/<email>?force_layout_
    refresh=1) must keep working on non-allowlisted test accounts,
    independent of both the env var and the allowlist."""
    s = _sender(tmp, 'someone.else@example.com', monkeypatch, flag_on=False)
    s._force_layout_refresh = True
    assert s._is_refresh() is True


def test_force_override_renders_refresh_regardless_of_flag_state(tmp, monkeypatch):
    s = _sender(tmp, 'alixgrosbard@gmail.com', monkeypatch, flag_on=False)
    s._force_layout_refresh = True
    assert s._is_refresh() is True


def test_prod_variant_never_refreshes_even_when_allowlisted_and_flag_on(tmp, monkeypatch):
    """The refresh is chained to the new variant; prod must stay untouched
    regardless of allowlist/flag state."""
    s = _sender(tmp, 'alixgrosbard@gmail.com', monkeypatch, flag_on=True)
    s._render_variant = 'prod'
    assert s._is_refresh() is False
