"""
Route-level tests for the SMS admin endpoints + inbound webhook.

Uses the shared `client` fixture (temp DB). Twilio HTTP is mocked; no real
calls. Focus: ADMIN_KEY fail-closed gating, dry-run defaults, STOP webhook
persistence + reply, signature rejection.
"""

import base64
import hashlib
import hmac

import pytest

import sms_service


def _sign(token, url, params):
    data = url
    for k in sorted(params.keys()):
        data += k + params[k]
    mac = hmac.new(token.encode(), data.encode(), hashlib.sha1)
    return base64.b64encode(mac.digest()).decode()


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'testadminkey')
    monkeypatch.setenv('TWILIO_ACCOUNT_SID', 'ACsecretsid')
    monkeypatch.setenv('TWILIO_AUTH_TOKEN', 'authsecrettoken')
    monkeypatch.setenv('TWILIO_PHONE_NUMBER', '+18005551234')
    monkeypatch.delenv('SMS_ENABLED', raising=False)


# ---- admin gating (fail-closed) ------------------------------------------

@pytest.mark.parametrize('path', [
    '/admin/sms/status',
    '/admin/sms/setup',
    '/admin/sms/verify-submit',
    '/admin/sms/test?to=%2B15551230000',
    '/admin/sms/release?sid=PNabc',
    '/admin/sms/moment-preview?user=x%40y.com',
    '/admin/sms/verify-resubmit?sid=HHabc',
])
def test_admin_endpoints_reject_missing_key(client, path):
    resp = client.get(path)
    assert resp.status_code == 404


def test_admin_endpoints_reject_wrong_key(client):
    resp = client.get('/admin/sms/status?key=nope')
    assert resp.status_code == 404


def test_status_ok_with_key(client, monkeypatch):
    def _get(url, auth=None, params=None, timeout=None):
        class R:
            status_code = 200
            def json(self):
                if 'Balance' in url:
                    return {'balance': '9.00', 'currency': 'USD'}
                return {'incoming_phone_numbers': []}
        return R()
    monkeypatch.setattr(sms_service.requests, 'get', _get)
    resp = client.get('/admin/sms/status?key=testadminkey')
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['sms_enabled_flag'] is False
    assert 'toll_free_verification' in data
    # no secret echoed
    assert 'ACsecretsid' not in resp.get_data(as_text=True)
    assert 'authsecrettoken' not in resp.get_data(as_text=True)


def test_setup_dry_run_default(client, monkeypatch):
    def _get(url, auth=None, params=None, timeout=None):
        class R:
            status_code = 200
            def json(self):
                if 'IncomingPhoneNumbers' in url:
                    return {'incoming_phone_numbers': []}
                if 'Balance' in url:
                    return {'balance': '9.00', 'currency': 'USD'}
                if 'AvailablePhoneNumbers' in url:
                    return {'available_phone_numbers': [
                        {'phone_number': '+18007770000'}]}
                return {}
        return R()
    monkeypatch.setattr(sms_service.requests, 'get', _get)
    monkeypatch.setattr(sms_service.requests, 'post',
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError('dry run must not POST')))
    resp = client.get('/admin/sms/setup?key=testadminkey')
    data = resp.get_json()
    assert data['dry_run'] is True
    assert data['would_buy'] == '+18007770000'


def test_test_endpoint_dry_run_default(client):
    resp = client.get('/admin/sms/test?key=testadminkey&to=%2B15551230000')
    data = resp.get_json()
    assert data['dry_run'] is True
    assert 'Reply STOP to opt out' in data['body']


def test_test_endpoint_flag_off_noops(client, monkeypatch):
    # execute=1 but SMS_ENABLED off => send_sms no-ops.
    monkeypatch.setattr(sms_service.requests, 'post',
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError('flag off must not send')))
    resp = client.get(
        '/admin/sms/test?key=testadminkey&to=%2B15551230000&execute=1')
    data = resp.get_json()
    assert data['ok'] is False
    assert data['result']['skipped'] == 'flag_off'


def test_verify_submit_dry_run_default(client):
    resp = client.get('/admin/sms/verify-submit?key=testadminkey')
    data = resp.get_json()
    assert data['dry_run'] is True
    assert data['payload']['BusinessName'] == 'DailyNest'
    assert data['payload']['BusinessWebsite'] == 'https://dailynest.io'
    assert len(data['payload']['sample_messages']) == 2


def test_release_sid_required(client):
    resp = client.get('/admin/sms/release?key=testadminkey')
    data = resp.get_json()
    assert data['ok'] is False
    assert data['error'] == 'sid_required'


def test_release_dry_run_default(client, monkeypatch):
    class R:
        status_code = 200
        def json(self):
            return {'phone_number': '+12053907434',
                    'friendly_name': 'Legacy local'}
    monkeypatch.setattr(sms_service.requests, 'get', lambda *a, **k: R())
    monkeypatch.setattr(sms_service.requests, 'delete',
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError('dry run must not DELETE')))
    resp = client.get('/admin/sms/release?key=testadminkey&sid=PNlegacy')
    data = resp.get_json()
    assert data['dry_run'] is True
    assert data['would_release'] == '+12053907434'


def test_release_refuses_live_number(client, monkeypatch):
    # TWILIO_PHONE_NUMBER is +18005551234 via the _env fixture.
    class R:
        status_code = 200
        def json(self):
            return {'phone_number': '+18005551234',
                    'friendly_name': 'Live'}
    monkeypatch.setattr(sms_service.requests, 'get', lambda *a, **k: R())
    resp = client.get(
        '/admin/sms/release?key=testadminkey&sid=PNlive&execute=1')
    data = resp.get_json()
    assert data['ok'] is False
    assert data['error'] == 'is_live_number'


# ---- moment preview (Phase 1 dry-run surface) ----------------------------

def test_moment_preview_requires_user_param(client):
    resp = client.get('/admin/sms/moment-preview?key=testadminkey')
    data = resp.get_json()
    assert data['ok'] is False
    assert data['error'] == 'missing_user'


def test_moment_preview_unknown_user(client):
    resp = client.get(
        '/admin/sms/moment-preview?key=testadminkey&user=nobody%40x.com')
    data = resp.get_json()
    assert data['ok'] is False
    assert data['error'] == 'no_such_user'


def test_moment_preview_reports_gates(client, temp_db):
    uid = temp_db.create_user('alixgrosbard@gmail.com', 'g-alix', 'Alix')
    temp_db.update_user(uid, timezone='America/New_York')
    resp = client.get('/admin/sms/moment-preview?key=testadminkey'
                      '&user=alixgrosbard%40gmail.com')
    data = resp.get_json()
    assert data['ok'] is True
    assert data['would_send'] is False
    # SMS_ENABLED is deleted by the _env fixture: first gate to fail.
    assert data['skip_reason'] == 'gate:sms_enabled'
    assert 'gates' in data
    # Items were still evaluated (none exist for this bare user).
    assert data['items'] == []


# ---- vCard (save DailyNest as a contact) ----------------------------------

def test_vcard_serves_contact(client):
    resp = client.get('/dailynest.vcf')
    assert resp.status_code == 200
    assert resp.mimetype == 'text/vcard'
    body = resp.get_data(as_text=True)
    assert 'FN:DailyNest' in body
    assert 'TEL;TYPE=CELL:+18005551234' in body   # env from _env fixture
    assert body.startswith('BEGIN:VCARD')
    assert 'END:VCARD' in body
    # Nest-mark photo embedded, folded to the 75-char vCard line limit.
    assert 'PHOTO;TYPE=PNG;ENCODING=b:' in body
    for line in body.split('\r\n'):
        assert len(line) <= 75


def test_backtest_endpoint_key_gated(client):
    resp = client.get('/admin/sms/moment-backtest?user=x%40y.com')
    assert resp.status_code == 404


# ---- inbound webhook -----------------------------------------------------

def test_inbound_rejects_unsigned(client):
    resp = client.post('/sms/inbound',
                       data={'From': '+15551230000', 'Body': 'STOP'})
    assert resp.status_code == 403


def test_inbound_stop_persists_and_replies(client, monkeypatch):
    url = 'https://localhost/sms/inbound'
    params = {'From': '+15551230000', 'Body': 'STOP'}
    sig = _sign('authsecrettoken', url, params)
    resp = client.post('/sms/inbound', data=params,
                       headers={'X-Twilio-Signature': sig},
                       base_url='https://localhost')
    assert resp.status_code == 200
    assert b'unsubscribed' in resp.data.lower()

    from database import Database
    db = Database()
    assert db.is_phone_opted_out('+15551230000') is True


def test_inbound_help_replies(client):
    url = 'https://localhost/sms/inbound'
    params = {'From': '+15551230000', 'Body': 'HELP'}
    sig = _sign('authsecrettoken', url, params)
    resp = client.post('/sms/inbound', data=params,
                       headers={'X-Twilio-Signature': sig},
                       base_url='https://localhost')
    assert resp.status_code == 200
    assert b'STOP' in resp.data


def test_inbound_start_clears_optout(client):
    from database import Database
    Database().add_sms_optout('+15551230000')
    url = 'https://localhost/sms/inbound'
    params = {'From': '+15551230000', 'Body': 'START'}
    sig = _sign('authsecrettoken', url, params)
    resp = client.post('/sms/inbound', data=params,
                       headers={'X-Twilio-Signature': sig},
                       base_url='https://localhost')
    assert resp.status_code == 200
    assert Database().is_phone_opted_out('+15551230000') is False


def test_inbound_unknown_logged_no_reply(client):
    url = 'https://localhost/sms/inbound'
    params = {'From': '+15551230000', 'Body': 'random chatter'}
    sig = _sign('authsecrettoken', url, params)
    resp = client.post('/sms/inbound', data=params,
                       headers={'X-Twilio-Signature': sig},
                       base_url='https://localhost')
    assert resp.status_code == 204
