"""Tests for the household model (Phase 1: schema)."""

import pytest


class TestHouseholdsTable:
    def test_create_household_inserts_row(self, temp_db):
        user_id = temp_db.create_user("solo@example.com", "g-solo", "Solo Parent")
        hh_id = temp_db.insert_household(
            primary_user_id=user_id,
            billing_tier='individual',
            stripe_subscription_id='sub_test_123',
            timezone='America/New_York',
            digest_time='07:00',
            digest_frequency='daily',
            digest_days='everyday',
        )
        assert hh_id is not None
        hh = temp_db.fetch_household(hh_id)
        assert hh['primary_user_id'] == user_id
        assert hh['billing_tier'] == 'individual'
        assert hh['stripe_subscription_id'] == 'sub_test_123'
        assert hh['digest_time'] == '07:00'
        assert hh['is_active'] == 1

    def test_fetch_household_returns_none_for_missing(self, temp_db):
        assert temp_db.fetch_household('no-such-id') is None

    def test_household_id_is_uuid_hex(self, temp_db):
        user_id = temp_db.create_user("a@b.com", "g-1", "A")
        hh_id = temp_db.insert_household(
            primary_user_id=user_id, billing_tier='individual',
            stripe_subscription_id=None, timezone='America/New_York',
            digest_time='07:00', digest_frequency='daily', digest_days='everyday',
        )
        assert len(hh_id) == 32
        assert all(c in '0123456789abcdef' for c in hh_id)
        # Lock in the nullable-stripe contract
        hh = temp_db.fetch_household(hh_id)
        assert hh['stripe_subscription_id'] is None
