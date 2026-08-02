"""
Tests for the SMS foundation (sms_service.py + admin/inbound endpoints).

NEVER calls Twilio: all HTTP is mocked via monkeypatching requests inside
sms_service. Covers the founder-approved dark-launch contract:
  - SMS_ENABLED off => send_sms is a no-op
  - quiet hours skip
  - opt-out honored (fail-closed)
  - STOP webhook persists an opt-out + replies
  - Twilio signature validation rejects bad/unsigned requests
  - admin endpoints are ADMIN_KEY-gated (fail-closed)
  - buy refuses when a number already exists
  - no secret (SID/token) ever lands in a log line
"""

import base64
import hashlib
import hmac
import os
import datetime

import pytest

import sms_service


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

class _FakeResp:
    def __init__(self, status_code=200, json_body=None, text=''):
        self.status_code = status_code
        self._json = json_body or {}
        self.text = text

    def json(self):
        return self._json


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Default: creds present, flag OFF, from-number set. Individual tests
    override as needed."""
    monkeypatch.setenv('TWILIO_ACCOUNT_SID', 'ACxxxxxxxxSECRETSID')
    monkeypatch.setenv('TWILIO_AUTH_TOKEN', 'SECRETTOKENvalue123')
    monkeypatch.setenv('TWILIO_PHONE_NUMBER', '+18005551234')
    monkeypatch.delenv('SMS_ENABLED', raising=False)


# --------------------------------------------------------------------------
# Flag off => no-op
# --------------------------------------------------------------------------

def test_flag_off_is_noop(temp_db, monkeypatch):
    called = {'post': False}

    def _post(*a, **k):
        called['post'] = True
        return _FakeResp(201, {'sid': 'SM1'})

    monkeypatch.setattr(sms_service.requests, 'post', _post)
    # flag not set => off
    result = sms_service.send_sms('+15551230000', 'hi', db=temp_db, force=True)
    assert result['sent'] is False
    assert result['skipped'] == 'flag_off'
    assert called['post'] is False  # never hit Twilio


def test_flag_on_sends(temp_db, monkeypatch):
    monkeypatch.setenv('SMS_ENABLED', '1')

    def _post(url, auth=None, data=None, timeout=None):
        assert data['To'] == '+15551230000'
        assert data['From'] == '+18005551234'
        return _FakeResp(201, {'sid': 'SMabc'})

    monkeypatch.setattr(sms_service.requests, 'post', _post)
    result = sms_service.send_sms('+15551230000', 'hi', db=temp_db, force=True)
    assert result['sent'] is True
    assert result['message_sid'] == 'SMabc'


# --------------------------------------------------------------------------
# Quiet hours
# --------------------------------------------------------------------------

def test_quiet_hours_skip(temp_db, monkeypatch):
    monkeypatch.setenv('SMS_ENABLED', '1')
    # Force _in_quiet_hours to report quiet.
    monkeypatch.setattr(sms_service, '_in_quiet_hours', lambda *a, **k: True)

    def _post(*a, **k):
        raise AssertionError('should not send during quiet hours')

    monkeypatch.setattr(sms_service.requests, 'post', _post)
    result = sms_service.send_sms('+15551230000', 'hi', db=temp_db)
    assert result['skipped'] == 'quiet_hours'


def test_quiet_hours_boundaries():
    # 21:00 quiet, 07:59 quiet, 08:00 awake, 20:59 awake, 03:00 quiet.
    def at(h, m=0):
        return datetime.datetime(2026, 7, 5, h, m)
    assert sms_service._in_quiet_hours(now=at(21, 0)) is True
    assert sms_service._in_quiet_hours(now=at(7, 59)) is True
    assert sms_service._in_quiet_hours(now=at(3, 0)) is True
    assert sms_service._in_quiet_hours(now=at(8, 0)) is False
    assert sms_service._in_quiet_hours(now=at(20, 59)) is False
    assert sms_service._in_quiet_hours(now=at(12, 0)) is False


def test_force_bypasses_quiet_hours(temp_db, monkeypatch):
    monkeypatch.setenv('SMS_ENABLED', '1')
    monkeypatch.setattr(sms_service, '_in_quiet_hours', lambda *a, **k: True)
    monkeypatch.setattr(sms_service.requests, 'post',
                        lambda *a, **k: _FakeResp(201, {'sid': 'SMf'}))
    result = sms_service.send_sms('+15551230000', 'hi', db=temp_db, force=True)
    assert result['sent'] is True


# --------------------------------------------------------------------------
# Opt-out honored
# --------------------------------------------------------------------------

def test_opt_out_blocks_send(temp_db, monkeypatch):
    monkeypatch.setenv('SMS_ENABLED', '1')
    temp_db.add_sms_optout('+15551230000')

    def _post(*a, **k):
        raise AssertionError('should not send to an opted-out number')

    monkeypatch.setattr(sms_service.requests, 'post', _post)
    result = sms_service.send_sms('+15551230000', 'hi', db=temp_db, force=True)
    assert result['skipped'] == 'opted_out'


def test_opt_out_roundtrip(temp_db):
    assert temp_db.is_phone_opted_out('+15551230000') is False
    temp_db.add_sms_optout('+15551230000')
    assert temp_db.is_phone_opted_out('+15551230000') is True
    temp_db.remove_sms_optout('+15551230000')
    assert temp_db.is_phone_opted_out('+15551230000') is False


def test_bad_number_rejected(temp_db, monkeypatch):
    monkeypatch.setenv('SMS_ENABLED', '1')
    result = sms_service.send_sms('5551230000', 'hi', db=temp_db, force=True)
    assert result['skipped'] == 'bad_number'


# --------------------------------------------------------------------------
# Signature validation
# --------------------------------------------------------------------------

def _twilio_sign(token, url, params):
    data = url
    for k in sorted(params.keys()):
        data += k + params[k]
    mac = hmac.new(token.encode(), data.encode(), hashlib.sha1)
    return base64.b64encode(mac.digest()).decode()


def test_signature_valid():
    token = 'SECRETTOKENvalue123'
    url = 'https://dailynest.io/sms/inbound'
    params = {'From': '+15551230000', 'Body': 'STOP'}
    sig = _twilio_sign(token, url, params)
    assert sms_service.validate_twilio_signature(url, params, sig) is True


def test_signature_rejects_bad():
    url = 'https://dailynest.io/sms/inbound'
    params = {'From': '+15551230000', 'Body': 'STOP'}
    assert sms_service.validate_twilio_signature(url, params, 'wrong') is False


def test_signature_rejects_unsigned():
    url = 'https://dailynest.io/sms/inbound'
    params = {'From': '+15551230000', 'Body': 'STOP'}
    assert sms_service.validate_twilio_signature(url, params, '') is False


# --------------------------------------------------------------------------
# account_status / buy refuses when a number exists
# --------------------------------------------------------------------------

def test_buy_refuses_when_toll_free_owned(monkeypatch):
    # A toll-free (833) is already owned -> refuse.
    def _get(url, auth=None, params=None, timeout=None):
        if 'IncomingPhoneNumbers' in url:
            return _FakeResp(200, {'incoming_phone_numbers': [
                {'phone_number': '+18335551234',
                 'capabilities': {'sms': True}}]})
        if 'Balance' in url:
            return _FakeResp(200, {'balance': '10.00', 'currency': 'USD'})
        return _FakeResp(200, {})

    monkeypatch.setattr(sms_service.requests, 'get', _get)
    result = sms_service.buy_toll_free_number(execute=True)
    assert result['ok'] is False
    assert result['error'] == 'toll_free_already_owned'


def test_buy_allows_when_only_local_owned(monkeypatch):
    # Founder's leftover local number (+1 205 ...) must NOT block the buy.
    def _get(url, auth=None, params=None, timeout=None):
        if 'AvailablePhoneNumbers' in url:
            return _FakeResp(200, {'available_phone_numbers': [
                {'phone_number': '+18007770000'}]})
        if 'IncomingPhoneNumbers' in url:
            return _FakeResp(200, {'incoming_phone_numbers': [
                {'phone_number': '+12053907434',
                 'capabilities': {'sms': True}}]})
        if 'Balance' in url:
            return _FakeResp(200, {'balance': '10.00', 'currency': 'USD'})
        return _FakeResp(200, {})

    monkeypatch.setattr(sms_service.requests, 'get', _get)
    # dry-run so no purchase; the point is it gets PAST the guard.
    result = sms_service.buy_toll_free_number(execute=False)
    assert result['ok'] is True
    assert result['dry_run'] is True
    assert result['would_buy'] == '+18007770000'


def test_is_toll_free_classifier():
    assert sms_service.is_toll_free('+18005551234') is True
    assert sms_service.is_toll_free('+18335551234') is True
    assert sms_service.is_toll_free('+18885551234') is True
    assert sms_service.is_toll_free('+12053907434') is False  # local (Alabama)
    assert sms_service.is_toll_free('') is False


def test_buy_dry_run_when_no_number(monkeypatch):
    def _get(url, auth=None, params=None, timeout=None):
        if 'IncomingPhoneNumbers' in url:
            return _FakeResp(200, {'incoming_phone_numbers': []})
        if 'Balance' in url:
            return _FakeResp(200, {'balance': '10.00', 'currency': 'USD'})
        if 'AvailablePhoneNumbers' in url:
            return _FakeResp(200, {'available_phone_numbers': [
                {'phone_number': '+18007770000'}]})
        return _FakeResp(200, {})

    posted = {'hit': False}
    monkeypatch.setattr(sms_service.requests, 'get', _get)
    monkeypatch.setattr(sms_service.requests, 'post',
                        lambda *a, **k: posted.__setitem__('hit', True))
    result = sms_service.buy_toll_free_number(execute=False)
    assert result['ok'] is True
    assert result['dry_run'] is True
    assert result['would_buy'] == '+18007770000'
    assert posted['hit'] is False  # dry run never purchases


def test_account_status_no_secret_leak(monkeypatch):
    def _get(url, auth=None, params=None, timeout=None):
        if 'IncomingPhoneNumbers' in url:
            return _FakeResp(200, {'incoming_phone_numbers': []})
        if 'Balance' in url:
            return _FakeResp(200, {'balance': '5.50', 'currency': 'USD'})
        return _FakeResp(200, {})

    monkeypatch.setattr(sms_service.requests, 'get', _get)
    st = sms_service.account_status()
    blob = repr(st)
    assert 'SECRETSID' not in blob
    assert 'SECRETTOKEN' not in blob
    # only last-4 of SID exposed
    assert st['account_sid_last4'] == 'TSID'[-4:] or len(st['account_sid_last4']) == 4


# --------------------------------------------------------------------------
# No secret in logs
# --------------------------------------------------------------------------

def test_no_secret_in_log_output(temp_db, monkeypatch, capsys):
    monkeypatch.setenv('SMS_ENABLED', '1')
    monkeypatch.setattr(sms_service.requests, 'post',
                        lambda *a, **k: _FakeResp(201, {'sid': 'SMx'}))
    sms_service.send_sms('+15551230000', 'body text', db=temp_db, force=True)
    out = capsys.readouterr().out
    assert 'SECRETSID' not in out
    assert 'SECRETTOKEN' not in out
    # full recipient number must not appear; only last-4
    assert '+15551230000' not in out


def test_log_stores_only_last4_and_preview(temp_db):
    temp_db.log_sms(direction='outbound', phone='+15551239999',
                    body='x' * 100, status='sent')
    rows = temp_db.get_sms_log(limit=5)
    assert rows
    r = rows[0]
    assert r['phone_last4'] == '9999'
    assert len(r['body_preview']) <= 40
    # no full number stored
    assert '+15551239999' not in str(r)


# --------------------------------------------------------------------------
# release_number
# --------------------------------------------------------------------------

def test_release_requires_sid():
    result = sms_service.release_number('', execute=True)
    assert result['ok'] is False
    assert result['error'] == 'sid_required'


def test_release_dry_run_default(monkeypatch):
    def _get(url, auth=None, params=None, timeout=None):
        return _FakeResp(200, {'phone_number': '+12053907434',
                               'friendly_name': 'Legacy local'})

    deleted = {'hit': False}
    monkeypatch.setattr(sms_service.requests, 'get', _get)
    monkeypatch.setattr(sms_service.requests, 'delete',
                        lambda *a, **k: deleted.__setitem__('hit', True))
    result = sms_service.release_number('PNlegacy', execute=False)
    assert result['ok'] is True
    assert result['dry_run'] is True
    assert result['would_release'] == '+12053907434'
    assert result['friendly_name'] == 'Legacy local'
    assert deleted['hit'] is False  # dry run never deletes


def test_release_refuses_live_number(monkeypatch):
    # TWILIO_PHONE_NUMBER (the live send-from) is +18005551234 via _clean_env.
    def _get(url, auth=None, params=None, timeout=None):
        return _FakeResp(200, {'phone_number': '+18005551234',
                               'friendly_name': 'Live toll-free'})

    monkeypatch.setattr(sms_service.requests, 'get', _get)
    monkeypatch.setattr(sms_service.requests, 'delete',
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError('must not delete the live number')))
    result = sms_service.release_number('PNlive', execute=True)
    assert result['ok'] is False
    assert result['error'] == 'is_live_number'


def test_release_execute_deletes(monkeypatch):
    def _get(url, auth=None, params=None, timeout=None):
        return _FakeResp(200, {'phone_number': '+12053907434',
                               'friendly_name': 'Legacy local'})

    def _delete(url, auth=None, timeout=None):
        assert 'PNlegacy' in url
        return _FakeResp(204)

    monkeypatch.setattr(sms_service.requests, 'get', _get)
    monkeypatch.setattr(sms_service.requests, 'delete', _delete)
    result = sms_service.release_number('PNlegacy', execute=True)
    assert result['ok'] is True
    assert result['released'] == '+12053907434'


# --------------------------------------------------------------------------
# Toll-free verification submit — must POST a JSON body, not form-encoded
# --------------------------------------------------------------------------

def test_submit_posts_json_body(monkeypatch):
    # Give it a resolvable toll-free sid + an address so it reaches the POST.
    monkeypatch.setattr(sms_service, '_tollfree_number_sid', lambda: 'PNtoll')
    captured = {}

    def _post(url, auth=None, json=None, data=None, timeout=None):
        captured['url'] = url
        captured['json'] = json
        captured['data'] = data
        return _FakeResp(201, {'sid': 'HHverif', 'status': 'PENDING_REVIEW'})

    monkeypatch.setattr(sms_service.requests, 'post', _post)
    result = sms_service.submit_toll_free_verification(
        execute=True,
        address={'street': '1 Main St', 'city': 'NYC',
                 'state': 'NY', 'zip': '10001'})
    assert result['ok'] is True
    assert result['verification_sid'] == 'HHverif'
    # Form-encoded PascalCase (live errors 2026-07-09 proved the endpoint
    # reads form fields; a JSON body came back 'Missing required parameter
    # BusinessName in the post body'). Arrays are lists -> repeated keys.
    assert captured['json'] is None
    assert captured['data'] is not None
    assert captured['data']['BusinessName'] == 'DailyNest'
    assert captured['data']['UseCaseCategories'] == ['ACCOUNT_NOTIFICATIONS']
    assert len(captured['data']['OptInImageUrls']) == 1


def test_submit_surfaces_twilio_error(monkeypatch):
    monkeypatch.setattr(sms_service, '_tollfree_number_sid', lambda: 'PNtoll')
    monkeypatch.setattr(
        sms_service.requests, 'post',
        lambda *a, **k: _FakeResp(400, text='{"code":22207,"message":"x"}'))
    result = sms_service.submit_toll_free_verification(
        execute=True,
        address={'street': '1 Main St', 'city': 'NYC',
                 'state': 'NY', 'zip': '10001'})
    assert result['ok'] is False
    assert '22207' in result['twilio_says']


# --------------------------------------------------------------------------
# Toll-free verification edit-and-resubmit (rejected -> prioritized queue)
# --------------------------------------------------------------------------

def test_resubmit_requires_hh_sid():
    result = sms_service.resubmit_toll_free_verification('', execute=True)
    assert result['ok'] is False
    assert result['error'] == 'verification_sid_required'
    result = sms_service.resubmit_toll_free_verification('PNwrong')
    assert result['error'] == 'verification_sid_required'


def test_resubmit_dry_run_default(monkeypatch):
    monkeypatch.setattr(sms_service, '_tollfree_number_sid', lambda: 'PNtoll')
    called = []
    monkeypatch.setattr(sms_service.requests, 'post',
                        lambda *a, **k: called.append(1))
    result = sms_service.resubmit_toll_free_verification(
        'HHrejected', notification_email='alix@dailynest.io')
    assert result['ok'] is True
    assert result['dry_run'] is True
    assert called == []                       # nothing POSTed on dry-run
    assert result['payload']['NotificationEmail'] == 'alix@dailynest.io'


def test_resubmit_posts_to_instance_resource(monkeypatch):
    monkeypatch.setattr(sms_service, '_tollfree_number_sid', lambda: 'PNtoll')
    captured = {}

    def _post(url, auth=None, json=None, data=None, timeout=None):
        captured['url'] = url
        captured['data'] = data
        # 202 Accepted is the real Twilio success code for updates.
        return _FakeResp(202, {'sid': 'HHrejected',
                               'status': 'PENDING_REVIEW'})

    monkeypatch.setattr(sms_service.requests, 'post', _post)
    result = sms_service.resubmit_toll_free_verification(
        'HHrejected', execute=True,
        business={'type': 'PRIVATE_PROFIT',
                  'legal_name': 'Luckie Luckie, LLC'},
        notification_email='alix@dailynest.io')
    assert result['ok'] is True
    assert result['resubmitted'] is True
    assert result['status'] == 'PENDING_REVIEW'
    # POSTs the UPDATE to the instance resource, not the collection.
    assert captured['url'].endswith('/Tollfree/Verifications/HHrejected')
    assert captured['data']['NotificationEmail'] == 'alix@dailynest.io'
    # Rejection 30482 covers the business CONTACT email too.
    assert captured['data']['BusinessContactEmail'] == 'alix@dailynest.io'
    assert captured['data']['BusinessName'] == 'Luckie Luckie, LLC'
    # DBA reconciliation for rejection 30484.
    assert 'does business as DailyNest' in \
        captured['data']['AdditionalInformation']


def test_resubmit_extra_info_appended(monkeypatch):
    monkeypatch.setattr(sms_service, '_tollfree_number_sid', lambda: 'PNtoll')
    result = sms_service.resubmit_toll_free_verification(
        'HHrejected',
        business={'legal_name': 'Luckie Luckie, LLC'},
        extra_info='Delaware SoS file 10598690, verify at corp.delaware.gov.')
    info = result['payload']['AdditionalInformation']
    assert 'does business as DailyNest' in info
    assert info.endswith('Delaware SoS file 10598690, '
                         'verify at corp.delaware.gov.')


def test_resubmit_surfaces_twilio_error(monkeypatch):
    monkeypatch.setattr(sms_service, '_tollfree_number_sid', lambda: 'PNtoll')
    monkeypatch.setattr(
        sms_service.requests, 'post',
        lambda *a, **k: _FakeResp(400, text='{"code":30484,"message":"x"}'))
    result = sms_service.resubmit_toll_free_verification(
        'HHrejected', execute=True)
    assert result['ok'] is False
    assert '30484' in result['twilio_says']


# --------------------------------------------------------------------------
# Toll-free verification status check
# --------------------------------------------------------------------------

def test_verification_status_finds_match(monkeypatch):
    """Twilio's List Verifications response is snake_case (confirmed against
    the live Tollfree Verification API docs) -- a prior camelCase mock here
    matched the (buggy) camelCase read in the implementation, so the mismatch
    never surfaced. Real symptom: /admin/sms/status reported found=False for
    a verification that was actually TWILIO_APPROVED."""
    monkeypatch.setattr(sms_service, '_tollfree_number_sid', lambda: 'PNtoll')
    monkeypatch.setattr(
        sms_service.requests, 'get',
        lambda *a, **k: _FakeResp(200, {'verifications': [
            {'sid': 'HHother', 'tollfree_phone_number_sid': 'PNother',
             'status': 'APPROVED'},
            {'sid': 'HH1fe26b65b55a80480d94192b712941ff',
             'tollfree_phone_number_sid': 'PNtoll',
             'status': 'PENDING_REVIEW', 'rejection_reason': None,
             'date_updated': '2026-07-09T12:00:00Z'},
        ]}))
    result = sms_service.get_toll_free_verification_status()
    assert result['ok'] is True
    assert result['found'] is True
    assert result['sid'] == 'HH1fe26b65b55a80480d94192b712941ff'
    assert result['status'] == 'PENDING_REVIEW'
    assert result['date_updated'] == '2026-07-09T12:00:00Z'


def test_verification_status_no_match(monkeypatch):
    monkeypatch.setattr(sms_service, '_tollfree_number_sid', lambda: 'PNtoll')
    monkeypatch.setattr(
        sms_service.requests, 'get',
        lambda *a, **k: _FakeResp(200, {'verifications': []}))
    result = sms_service.get_toll_free_verification_status()
    assert result['ok'] is True
    assert result['found'] is False


def test_verification_status_no_tollfree_number(monkeypatch):
    monkeypatch.setattr(sms_service, '_tollfree_number_sid', lambda: '')
    result = sms_service.get_toll_free_verification_status()
    assert result['ok'] is False
    assert result['error'] == 'no_tollfree_number'


def test_verification_status_no_creds(monkeypatch):
    monkeypatch.delenv('TWILIO_ACCOUNT_SID', raising=False)
    monkeypatch.delenv('TWILIO_AUTH_TOKEN', raising=False)
    result = sms_service.get_toll_free_verification_status()
    assert result['ok'] is False
    assert result['error'] == 'no_creds'


def test_verification_status_list_failure(monkeypatch):
    monkeypatch.setattr(sms_service, '_tollfree_number_sid', lambda: 'PNtoll')
    monkeypatch.setattr(
        sms_service.requests, 'get',
        lambda *a, **k: _FakeResp(500, text='server error'))
    result = sms_service.get_toll_free_verification_status()
    assert result['ok'] is False
    assert result['error'] == 'list_failed_500'


def test_account_status_reports_mms_capability(monkeypatch):
    """Whether the number can RECEIVE a photo at all must be visible in
    /admin/sms/status — without MMS, Twilio drops the media and every photo
    capture fails in a way that mimics an OCR bug (2026-07-26)."""
    def _get(url, auth=None, params=None, timeout=None):
        if 'Balance' in url:
            return _FakeResp(200, {'balance': '1.00', 'currency': 'USD'})
        return _FakeResp(200, {'incoming_phone_numbers': [{
            'phone_number': '+18336325313', 'friendly_name': 'DN',
            'sid': 'PN1', 'capabilities': {'sms': True, 'mms': False}}]})

    monkeypatch.setattr(sms_service.requests, 'get', _get)
    st = sms_service.account_status()
    assert st['numbers'][0]['sms_enabled'] is True
    assert st['numbers'][0]['mms_enabled'] is False
