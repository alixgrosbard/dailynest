"""Tests for SMS Capture (commit 5/7 of feature/sms-capture).

Covers the four SMS state transitions on `sms_numbers` and the four
HTTP routes that drive them. Twilio Verify calls are patched.
"""

import os
from unittest.mock import patch

import pytest


# ---------- DB CRUD ----------------------------------------------------------

class TestSmsNumbersCrud:
    def _make_household_and_user(self, db, email="parent@example.com"):
        user_id = db.create_user(email, "g-" + email, "Parent")
        hh_id = db.insert_household(
            primary_user_id=user_id, billing_tier='individual',
            stripe_subscription_id=None, timezone='America/New_York',
            digest_time='07:00', digest_frequency='daily',
            digest_days='everyday',
        )
        db.update_user(user_id, household_id=hh_id)
        return user_id, hh_id

    def test_get_returns_none_initially(self, temp_db):
        user_id, _ = self._make_household_and_user(temp_db)
        assert temp_db.get_sms_number_for_user(user_id) is None

    def test_upsert_creates_unverified_row(self, temp_db):
        user_id, hh_id = self._make_household_and_user(temp_db)
        row_id = temp_db.upsert_sms_number(hh_id, user_id, '+12135551234')
        assert row_id
        row = temp_db.get_sms_number_for_user(user_id)
        assert row['verified_phone'] == '+12135551234'
        assert row['verified_at'] is None

    def test_mark_verified_stamps_timestamp(self, temp_db):
        user_id, hh_id = self._make_household_and_user(temp_db)
        temp_db.upsert_sms_number(hh_id, user_id, '+12135551234')
        assert temp_db.mark_sms_verified(user_id) is True
        assert temp_db.get_sms_number_for_user(user_id)['verified_at'] is not None
        # Second call is a no-op (already verified)
        assert temp_db.mark_sms_verified(user_id) is False

    def test_upsert_idempotent_on_same_phone(self, temp_db):
        user_id, hh_id = self._make_household_and_user(temp_db)
        rid1 = temp_db.upsert_sms_number(hh_id, user_id, '+12135551234')
        temp_db.mark_sms_verified(user_id)
        rid2 = temp_db.upsert_sms_number(hh_id, user_id, '+12135551234')
        assert rid1 == rid2
        assert temp_db.get_sms_number_for_user(user_id)['verified_at'] is not None

    def test_upsert_phone_change_resets_verified_at(self, temp_db):
        user_id, hh_id = self._make_household_and_user(temp_db)
        temp_db.upsert_sms_number(hh_id, user_id, '+12135551234')
        temp_db.mark_sms_verified(user_id)
        temp_db.upsert_sms_number(hh_id, user_id, '+12139999999')
        row = temp_db.get_sms_number_for_user(user_id)
        assert row['verified_phone'] == '+12139999999'
        assert row['verified_at'] is None

    def test_dismiss_creates_placeholder_when_no_row(self, temp_db):
        user_id, hh_id = self._make_household_and_user(temp_db)
        temp_db.mark_sms_dismissed(hh_id, user_id)
        row = temp_db.get_sms_number_for_user(user_id)
        assert row['dismissed_at'] is not None
        assert row['verified_phone'].startswith('dismissed:')

    def test_dismiss_preserves_verified_at(self, temp_db):
        user_id, hh_id = self._make_household_and_user(temp_db)
        temp_db.upsert_sms_number(hh_id, user_id, '+12135551234')
        temp_db.mark_sms_verified(user_id)
        temp_db.mark_sms_dismissed(hh_id, user_id)
        row = temp_db.get_sms_number_for_user(user_id)
        assert row['verified_at'] is not None
        assert row['dismissed_at'] is not None

    def test_revoke_deletes_row(self, temp_db):
        user_id, hh_id = self._make_household_and_user(temp_db)
        temp_db.upsert_sms_number(hh_id, user_id, '+12135551234')
        assert temp_db.revoke_sms_for_user(user_id) is True
        assert temp_db.get_sms_number_for_user(user_id) is None
        # Second revoke is a no-op
        assert temp_db.revoke_sms_for_user(user_id) is False

    def test_household_has_active_sms(self, temp_db):
        user_id, hh_id = self._make_household_and_user(temp_db)
        assert temp_db.household_has_active_sms(hh_id) is False
        temp_db.upsert_sms_number(hh_id, user_id, '+12135551234')
        assert temp_db.household_has_active_sms(hh_id) is False
        temp_db.mark_sms_verified(user_id)
        assert temp_db.household_has_active_sms(hh_id) is True


# ---------- HTTP routes ------------------------------------------------------
# Pattern mirrors test_pairing_flow.py — calls the view fn inside
# test_request_context so session injection is reliable.


def _seed_user(db, email="parent@example.com"):
    user_id = db.create_user(email, "g-" + email, "Parent")
    hh_id = db.insert_household(
        primary_user_id=user_id, billing_tier='individual',
        stripe_subscription_id=None, timezone='America/New_York',
        digest_time='07:00', digest_frequency='daily',
        digest_days='everyday',
    )
    db.update_user(user_id, household_id=hh_id)
    return user_id, hh_id


def _call(app, view_fn, path, method, form_data, uid):
    from flask import session
    with app.test_request_context(path, method=method, data=form_data):
        if uid is not None:
            session['user_id'] = uid
        resp = view_fn()
        # Routes return either Response or (Response, status) tuple.
        if isinstance(resp, tuple):
            return resp[0], resp[1]
        return resp, resp.status_code


class TestSmsActivateRoute:
    def _call(self, app, uid, form):
        from web_server import sms_activate
        return _call(app, sms_activate, '/sms/activate', 'POST', form, uid)

    def test_unauthenticated_returns_401(self, client, app):
        _, status = self._call(app, None, {'phone': '+12135551234'})
        assert status == 401

    def test_verify_sid_unset_returns_503(self, client, app, temp_db, monkeypatch):
        monkeypatch.delenv('TWILIO_VERIFY_SERVICE_SID', raising=False)
        user_id, _ = _seed_user(temp_db)
        resp, status = self._call(app, user_id, {'phone': '+12135551234'})
        assert status == 503
        assert resp.get_json()['error'] == 'not_available'

    def test_invalid_phone_returns_400(self, client, app, temp_db, monkeypatch):
        monkeypatch.setenv('TWILIO_VERIFY_SERVICE_SID', 'VAtest')
        user_id, _ = _seed_user(temp_db)
        resp, status = self._call(app, user_id, {'phone': 'not a phone'})
        assert status == 400
        assert resp.get_json()['error'] == 'invalid_phone'

    def test_normalizes_us_10_digit_phone(self, client, app, temp_db, monkeypatch):
        monkeypatch.setenv('TWILIO_VERIFY_SERVICE_SID', 'VAtest')
        user_id, _ = _seed_user(temp_db)
        with patch('twilio_client.start_phone_verification', return_value='VEtest'):
            resp, status = self._call(app, user_id, {'phone': '2135551234'})
        assert status == 200, resp.get_json()
        assert resp.get_json()['phone'] == '+12135551234'
        row = temp_db.get_sms_number_for_user(user_id)
        assert row['verified_phone'] == '+12135551234'
        assert row['verified_at'] is None

    def test_twilio_failure_returns_502(self, client, app, temp_db, monkeypatch):
        monkeypatch.setenv('TWILIO_VERIFY_SERVICE_SID', 'VAtest')
        user_id, _ = _seed_user(temp_db)
        with patch('twilio_client.start_phone_verification',
                   side_effect=RuntimeError("twilio is down")):
            resp, status = self._call(app, user_id, {'phone': '+12135551234'})
        assert status == 502


class TestSmsVerifyRoute:
    def _call(self, app, uid, form):
        from web_server import sms_verify
        return _call(app, sms_verify, '/sms/verify', 'POST', form, uid)

    def test_unauthenticated_returns_401(self, client, app):
        _, status = self._call(app, None, {'code': '123456'})
        assert status == 401

    def test_no_pending_activation_returns_400(self, client, app, temp_db, monkeypatch):
        monkeypatch.setenv('TWILIO_VERIFY_SERVICE_SID', 'VAtest')
        user_id, _ = _seed_user(temp_db)
        resp, status = self._call(app, user_id, {'code': '123456'})
        assert status == 400
        assert resp.get_json()['error'] == 'no_pending_activation'

    def test_approved_code_marks_verified(self, client, app, temp_db, monkeypatch):
        monkeypatch.setenv('TWILIO_VERIFY_SERVICE_SID', 'VAtest')
        user_id, hh_id = _seed_user(temp_db)
        temp_db.upsert_sms_number(hh_id, user_id, '+12135551234')
        with patch('twilio_client.check_phone_verification', return_value=True):
            resp, status = self._call(app, user_id, {'code': '123456'})
        assert status == 200
        assert resp.get_json()['ok'] is True
        assert temp_db.get_sms_number_for_user(user_id)['verified_at'] is not None

    def test_rejected_code_returns_400(self, client, app, temp_db, monkeypatch):
        monkeypatch.setenv('TWILIO_VERIFY_SERVICE_SID', 'VAtest')
        user_id, hh_id = _seed_user(temp_db)
        temp_db.upsert_sms_number(hh_id, user_id, '+12135551234')
        with patch('twilio_client.check_phone_verification', return_value=False):
            resp, status = self._call(app, user_id, {'code': '000000'})
        assert status == 400
        assert resp.get_json()['error'] == 'code_rejected'
        assert temp_db.get_sms_number_for_user(user_id)['verified_at'] is None


class TestSmsBannerDismissAndRevoke:
    def _dismiss(self, app, uid):
        from web_server import sms_banner_dismiss
        return _call(app, sms_banner_dismiss, '/sms/banner/dismiss', 'POST', {}, uid)

    def _revoke(self, app, uid):
        from web_server import sms_revoke
        return _call(app, sms_revoke, '/sms/revoke', 'POST', {}, uid)

    def test_banner_dismiss_unauth(self, client, app):
        _, status = self._dismiss(app, None)
        assert status == 401

    def test_banner_dismiss_creates_placeholder(self, client, app, temp_db):
        user_id, _ = _seed_user(temp_db)
        resp, status = self._dismiss(app, user_id)
        assert status == 200
        row = temp_db.get_sms_number_for_user(user_id)
        assert row is not None
        assert row['dismissed_at'] is not None

    def test_revoke_unauth(self, client, app):
        _, status = self._revoke(app, None)
        assert status == 401

    def test_revoke_drops_row(self, client, app, temp_db, monkeypatch):
        monkeypatch.setenv('TWILIO_VERIFY_SERVICE_SID', 'VAtest')
        user_id, hh_id = _seed_user(temp_db)
        temp_db.upsert_sms_number(hh_id, user_id, '+12135551234')
        temp_db.mark_sms_verified(user_id)
        resp, status = self._revoke(app, user_id)
        assert status == 200
        assert temp_db.get_sms_number_for_user(user_id) is None
