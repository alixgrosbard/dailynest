"""The 'Make DailyNest smarter' onboarding tip shows ONLY in a user's first
3 days, then is gone for good (new rule 2026-06-02). Replaces the old ladder
that hid it days 4-7 then resurfaced it on every digest forever until Edit.
Age-based, so it applies uniformly to new AND existing users (any user past
day 3 -> gone, no backfill).
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

from digest_sender import DigestSender

active = DigestSender._onboarding_tip_active


def test_shows_in_first_three_days():
    assert active(0.0, False) is True
    assert active(1.0, False) is True
    assert active(2.99, False) is True


def test_gone_at_and_after_day_three():
    assert active(3.0, False) is False
    assert active(3.01, False) is False
    assert active(4.0, False) is False
    assert active(7.0, False) is False      # old rule resurfaced here — must NOT now
    assert active(30.0, False) is False     # typical current user -> gone


def test_suppressed_once_user_has_edited():
    # Even inside the 3-day window, once they've used Edit it's hidden (habit formed).
    assert active(0.0, True) is False
    assert active(2.0, True) is False


def test_no_creation_date_or_negative_age_is_safe():
    assert active(None, False) is False
    assert active(-0.5, False) is False
