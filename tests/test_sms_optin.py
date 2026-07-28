"""
Tests for the SMS opt-in form (settings section + POST route) and the
toll-free verification JSON body shape.

Route auth uses the app.test_request_context + pre-populated session pattern
(the test client's cookie can't reach the server on http://localhost — see
test_settings_dismissed.py for the same workaround).
"""

import pytest
from flask import session

import sms_service


def _as_text(rv):
    if isinstance(rv, str):
        return rv
    return rv.get_data(as_text=True)


def _make_onboarded_user(db, email="parent@example.com"):
    uid = db.create_user(email, "google-" + email, "Test Parent")
    db.update_user(uid, onboarding_complete=1, grandfathered=1)
    return uid


# ---- phone normalization -------------------------------------------------

@pytest.mark.parametrize('raw,expected', [
    ('(205) 390-7434', '+12053907434'),
    ('205-390-7434', '+12053907434'),
    ('2053907434', '+12053907434'),
    ('+12053907434', '+12053907434'),
    ('1 205 390 7434', '+12053907434'),
    ('205.390.7434', '+12053907434'),
])
def test_normalize_us_phone_accepts(raw, expected):
    assert sms_service.normalize_us_phone(raw) == expected


@pytest.mark.parametrize('raw', ['', '123', '55555', 'not a phone', '205390743'])
def test_normalize_us_phone_rejects(raw):
    assert sms_service.normalize_us_phone(raw) == ''


def test_normalize_preserves_intl():
    # A non-US +country stays as-is if valid E.164.
    assert sms_service.normalize_us_phone('+442071234567') == '+442071234567'


# ---- DB opt-in roundtrip -------------------------------------------------

def test_optin_roundtrip(temp_db):
    uid = _make_onboarded_user(temp_db)
    assert temp_db.set_user_sms_optin(uid, '+12053907434') is True
    user = temp_db.get_user(uid)
    assert user['phone'] == '+12053907434'
    assert user['sms_opted_in_at'] is not None
    # clearing drops the stamp but the guard treats no-stamp as not-opted-in
    assert temp_db.clear_user_sms_optin(uid) is True
    assert temp_db.get_user(uid)['sms_opted_in_at'] is None


def test_optin_clears_prior_stop(temp_db):
    uid = _make_onboarded_user(temp_db)
    temp_db.add_sms_optout('+12053907434')
    assert temp_db.is_phone_opted_out('+12053907434') is True
    # explicit web-form opt-in supersedes an earlier STOP
    temp_db.set_user_sms_optin(uid, '+12053907434')
    assert temp_db.is_phone_opted_out('+12053907434') is False


# ---- section gating (dark by default) ------------------------------------

# The SMS opt-in card moved to /settings/account when the generic settings
# hub was retired (2026-07-17). These tests render settings_account().

def test_section_hidden_by_default(app, temp_db, monkeypatch):
    from web_server import settings_account
    monkeypatch.delenv('SMS_ENABLED', raising=False)
    uid = _make_onboarded_user(temp_db)
    with app.test_request_context('/settings/account'):
        session['user_id'] = uid
        html = _as_text(settings_account())
    assert 'Text reminders' not in html


def test_section_shown_with_preview_param(app, temp_db, monkeypatch):
    from web_server import settings_account
    monkeypatch.delenv('SMS_ENABLED', raising=False)
    uid = _make_onboarded_user(temp_db)
    with app.test_request_context('/settings/account?sms_preview=1'):
        session['user_id'] = uid
        html = _as_text(settings_account())
    assert 'Text reminders' in html
    assert 'Reply STOP to unsubscribe' in html


def test_section_shown_fleet_wide_in_open_beta(app, temp_db, monkeypatch):
    """Open beta (2026-07-18): any customer sees the opt-in card when
    SMS_ENABLED is on — opting in makes them a beta member and the tick
    will actually text them, so the card no longer over-promises."""
    from web_server import settings_account
    monkeypatch.setenv('SMS_ENABLED', '1')
    uid = _make_onboarded_user(temp_db)   # parent@example.com, no allowlist
    with app.test_request_context('/settings/account'):
        session['user_id'] = uid
        html = _as_text(settings_account())
    assert 'Text reminders' in html


def test_section_shown_when_flag_on_for_pilot_user(app, temp_db,
                                                   monkeypatch):
    from web_server import settings_account
    monkeypatch.setenv('SMS_ENABLED', '1')
    uid = _make_onboarded_user(temp_db, email='alixgrosbard@gmail.com')
    with app.test_request_context('/settings/account'):
        session['user_id'] = uid
        html = _as_text(settings_account())
    assert 'Text reminders' in html


# ---- POST route ----------------------------------------------------------

def test_post_optin_saves(app, temp_db):
    from web_server import settings_sms
    uid = _make_onboarded_user(temp_db)
    with app.test_request_context(
            '/settings/sms', method='POST',
            data={'phone': '(205) 390-7434', 'sms_consent': '1'}):
        session['user_id'] = uid
        settings_sms()
    user = temp_db.get_user(uid)
    assert user['phone'] == '+12053907434'
    assert user['sms_opted_in_at'] is not None


def test_post_without_consent_clears(app, temp_db):
    from web_server import settings_sms
    uid = _make_onboarded_user(temp_db)
    temp_db.set_user_sms_optin(uid, '+12053907434')
    with app.test_request_context(
            '/settings/sms', method='POST',
            data={'phone': '(205) 390-7434'}):  # box unchecked
        session['user_id'] = uid
        settings_sms()
    assert temp_db.get_user(uid)['sms_opted_in_at'] is None


def test_post_bad_number_does_not_save(app, temp_db):
    from web_server import settings_sms
    uid = _make_onboarded_user(temp_db)
    with app.test_request_context(
            '/settings/sms', method='POST',
            data={'phone': '123', 'sms_consent': '1'}):
        session['user_id'] = uid
        settings_sms()
    user = temp_db.get_user(uid)
    assert not user['sms_opted_in_at']


# ---- opt-in confirmation text ----------------------------------------------

def _capture_sends(monkeypatch):
    sent = []

    def _fake(to, body, db=None, user_tz='America/New_York', force=False):
        sent.append({'to': to, 'body': body, 'force': force})
        return {'sent': True}

    monkeypatch.setattr(sms_service, 'send_sms', _fake)
    return sent


def test_new_optin_sends_confirmation(app, temp_db, monkeypatch):
    from web_server import settings_sms
    uid = _make_onboarded_user(temp_db)
    sent = _capture_sends(monkeypatch)
    with app.test_request_context(
            '/settings/sms', method='POST',
            data={'phone': '(205) 390-7434', 'sms_consent': '1'}):
        session['user_id'] = uid
        settings_sms()
    assert len(sent) == 1
    assert sent[0]['to'] == '+12053907434'
    assert sent[0]['body'] == sms_service.OPT_IN_CONFIRMATION_BODY
    # Two segments is acceptable for the ONE-TIME welcome (it teaches
    # both directions by example); nightly texts stay one segment.
    assert len(sent[0]['body']) <= 320
    # Founder killed the scarcity promise 2026-07-14.
    assert 'Most nights, nothing' not in sent[0]['body']
    # Teaches BOTH directions, and names photos as beta.
    assert 'text us back' in sent[0]['body']
    assert 'beta' in sent[0]['body']
    # Immediate response to the user's own action bypasses quiet hours.
    assert sent[0]['force'] is True


def test_resave_same_optin_does_not_retext(app, temp_db, monkeypatch):
    from web_server import settings_sms
    uid = _make_onboarded_user(temp_db)
    temp_db.set_user_sms_optin(uid, '+12053907434')
    sent = _capture_sends(monkeypatch)
    with app.test_request_context(
            '/settings/sms', method='POST',
            data={'phone': '(205) 390-7434', 'sms_consent': '1'}):
        session['user_id'] = uid
        settings_sms()
    assert sent == []


def test_changed_number_sends_confirmation_to_new_phone(app, temp_db,
                                                        monkeypatch):
    from web_server import settings_sms
    uid = _make_onboarded_user(temp_db)
    temp_db.set_user_sms_optin(uid, '+12053907434')
    sent = _capture_sends(monkeypatch)
    with app.test_request_context(
            '/settings/sms', method='POST',
            data={'phone': '(917) 555-0100', 'sms_consent': '1'}):
        session['user_id'] = uid
        settings_sms()
    assert len(sent) == 1
    assert sent[0]['to'] == '+19175550100'


def test_optout_does_not_text(app, temp_db, monkeypatch):
    from web_server import settings_sms
    uid = _make_onboarded_user(temp_db)
    temp_db.set_user_sms_optin(uid, '+12053907434')
    sent = _capture_sends(monkeypatch)
    with app.test_request_context(
            '/settings/sms', method='POST',
            data={'phone': '(205) 390-7434'}):   # box unchecked
        session['user_id'] = uid
        settings_sms()
    assert sent == []


# ---- verification JSON body shape ----------------------------------------

def test_verification_json_shape():
    payload = sms_service.verification_payload('PN123')
    body = sms_service.build_verification_json(payload, 'PN123')
    # Form-encoded PascalCase (live 400s on 2026-07-09 proved the endpoint
    # reads form fields, not a camelCase JSON body).
    assert body['BusinessName'] == 'DailyNest'
    assert body['TollfreePhoneNumberSid'] == 'PN123'
    # arrays where the schema demands them -> requests form-encodes lists as
    # repeated keys
    assert isinstance(body['UseCaseCategories'], list)
    assert body['UseCaseCategories'] == ['ACCOUNT_NOTIFICATIONS']
    assert isinstance(body['OptInImageUrls'], list)
    assert len(body['OptInImageUrls']) == 1  # never empty (error 22207)
    # no camelCase leakage
    assert 'businessName' not in body


def test_optin_image_url_env_override(monkeypatch):
    monkeypatch.setenv('SMS_OPT_IN_IMAGE_URL', 'https://ex.com/proof.png')
    payload = sms_service.verification_payload('PN1')
    assert payload['OptInImageUrls'] == ['https://ex.com/proof.png']
