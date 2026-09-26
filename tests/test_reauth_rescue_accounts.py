"""REAUTH_RESCUE_ACCOUNTS: the auto Gmail-reconnect email can be aimed
at named accounts.

Seven paying families had dead Gmail from 2026-08-29 and nobody told
them. The auto email is gated on REAUTH_RESCUE_ENABLED, which is
fleet-wide; flipping it for seven people meant flipping it for everyone.
With REAUTH_RESCUE_ACCOUNTS set (comma-separated emails), BOTH auto
paths — the hourly sweep in drip_scheduler and the in-pipeline pause in
main — send only to those accounts. Unset = the old behaviour. One-shot
per user is unchanged, and a skipped account is NOT stamped, so it is
still eligible the day the list widens.
"""
import os
import sys
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import email_service


class _FakeDB:
    def __init__(self, eligible):
        self.eligible = eligible
        self.stamped = []

    def get_users_with_dead_tokens(self):
        return []

    def get_reauth_email_eligible_users(self):
        return list(self.eligible)

    def mark_reauth_email_sent(self, uid):
        self.stamped.append(uid)

    def get_user(self, uid):
        for u in self.eligible:
            if u['id'] == uid:
                return dict(u, reauth_required_at='2026-08-29 12:00:00',
                            reauth_email_sent_at=None)
        return None


ON = {'id': 'u-on', 'email': 'timjasoncc@gmail.com', 'display_name': 'Tim'}
OFF = {'id': 'u-off', 'email': 'someone.else@gmail.com', 'display_name': 'Sam'}
CUSTOMER_WINDOW_UTC = datetime(2026, 9, 18, 15, 0, tzinfo=timezone.utc)


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv('REAUTH_RESCUE_ENABLED', '1')
    monkeypatch.delenv('CRM_MONEY_PROTECTION_ENABLED', raising=False)
    monkeypatch.delenv('REAUTH_RESCUE_ACCOUNTS', raising=False)
    sent = []
    monkeypatch.setattr(email_service, 'send_reauth_reconnect_email',
                        lambda to, name='': sent.append(to))
    return sent


def test_helpers_read_the_list_at_call_time(monkeypatch):
    monkeypatch.delenv('REAUTH_RESCUE_ACCOUNTS', raising=False)
    assert email_service.reauth_rescue_accounts() == frozenset()
    assert email_service.reauth_rescue_allows('anyone@x.com') is True
    assert email_service.reauth_rescue_scope() == 'fleet'
    monkeypatch.setenv('REAUTH_RESCUE_ACCOUNTS', ' TimJasonCC@gmail.com, kevin.p.king@gmail.com ,')
    assert email_service.reauth_rescue_accounts() == frozenset(
        {'timjasoncc@gmail.com', 'kevin.p.king@gmail.com'})
    assert email_service.reauth_rescue_allows('timjasoncc@gmail.com') is True
    assert email_service.reauth_rescue_allows('someone.else@gmail.com') is False
    assert email_service.reauth_rescue_scope() == 'named'


def test_sweep_sends_only_to_listed_accounts(env, monkeypatch):
    import drip_scheduler
    monkeypatch.setenv('REAUTH_RESCUE_ACCOUNTS', 'timjasoncc@gmail.com')
    db = _FakeDB([OFF, ON])
    drip_scheduler.process_reauth_rescue(db, now_utc=CUSTOMER_WINDOW_UTC)
    assert env == ['timjasoncc@gmail.com']
    assert db.stamped == ['u-on']          # the skipped one stays eligible


def test_sweep_unset_list_is_the_old_fleet_behaviour(env):
    import drip_scheduler
    db = _FakeDB([OFF, ON])
    drip_scheduler.process_reauth_rescue(db, now_utc=CUSTOMER_WINDOW_UTC)
    assert sorted(env) == sorted([OFF['email'], ON['email']])
    assert sorted(db.stamped) == ['u-off', 'u-on']


def test_in_pipeline_path_honours_the_list(env, monkeypatch):
    import main
    monkeypatch.setenv('REAUTH_RESCUE_ACCOUNTS', 'timjasoncc@gmail.com')
    db = _FakeDB([OFF, ON])
    main._maybe_send_reauth_email(db, 'u-off', now=CUSTOMER_WINDOW_UTC)
    assert env == [] and db.stamped == []
    main._maybe_send_reauth_email(db, 'u-on', now=CUSTOMER_WINDOW_UTC)
    assert env == ['timjasoncc@gmail.com'] and db.stamped == ['u-on']


def test_flag_is_registered_as_an_enum():
    src = open(os.path.join(os.path.dirname(__file__), '..', 'web_server.py'),
               errors='ignore').read()
    assert "('REAUTH_RESCUE_ACCOUNTS', 'enum', None)" in src
    assert "'REAUTH_RESCUE_ACCOUNTS': (" in src
