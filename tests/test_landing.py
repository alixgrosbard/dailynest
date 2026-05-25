"""Tests for the landing-page tier toggle (Phase 6.1)."""

import pytest


class TestLandingTierToggle:
    def test_tier_toggle_buttons_render(self, client, app):
        resp = client.get('/')
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert 'lp-tier-individual' in body
        assert 'lp-tier-household' in body
        assert 'Scan one inbox' in body
        assert "Scan both parents' inboxes" in body

    def test_household_features_present_but_hidden_initially(self, client, app):
        resp = client.get('/')
        body = resp.get_data(as_text=True)
        # 3 household-only features exist in the markup as hidden <li>s
        assert body.count('lp-feature-household') >= 3
        assert 'Both parents get their own DailyNest account' in body
        assert 'Shared events, action items, and calendar adds' in body
        assert 'One household digest' in body
        # Hidden by default — JS reveals when household tier selected
        assert 'display:none' in body or 'display: none' in body

    def test_existing_cadence_toggle_still_present(self, client, app):
        resp = client.get('/')
        body = resp.get_data(as_text=True)
        assert 'lp-toggle-annual' in body
        assert 'lp-toggle-monthly' in body

    def test_default_price_is_still_20(self, client, app):
        """Default selection is one-inbox annual — price reads $20."""
        resp = client.get('/')
        body = resp.get_data(as_text=True)
        # The $20 amount appears in the initial server-rendered price-span
        assert '>$20<' in body
