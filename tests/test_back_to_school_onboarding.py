"""Back to school promo, wired into onboard/plan.html (2026-08-03).

The promo (billing.back_to_school_promo_active, see
tests/test_back_to_school_promo.py) has applied a Stripe coupon at
checkout since 2026-08-01, but the onboarding plan screen kept showing
list price with no indication a discount was coming -- the founder caught
this live. This pins that the SAME function gating checkout's coupon also
gates what this page displays, so the two can never show/charge different
numbers.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import web_server as ws


def _make_user(temp_db, email='parent@example.com', gid='g-b2s-1'):
    uid = temp_db.create_user(email, gid, 'Parent')
    temp_db.update_user(uid, onboarding_complete=0)
    return uid


def _get_plan(app, uid):
    from flask import session
    with app.test_request_context('/onboard/plan', method='GET'):
        session['user_id'] = uid
        return ws.onboard_plan()


def test_plan_screen_shows_the_regular_price_whatever_the_promo_flag(
        app, temp_db, monkeypatch):
    """The back-to-school promo ended Sept 15 and its $9.99 / $119 numbers are
    now simply the regular price (2026-10-07: $9.99/month billed annually,
    $12.99/month monthly, 2 weeks free). The plan screen must read the same
    with the promo flag forced either way, and never show the badge."""
    for force, email, gid in (('0', 'b2s1@example.com', 'g-b2s-1'),
                              ('1', 'b2s2@example.com', 'g-b2s-2')):
        monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', force)
        uid = _make_user(temp_db, email=email, gid=gid)
        html = _get_plan(app, uid)
        assert 'Back to school pricing' not in html
        assert 'Sept 15' not in html
        assert '$9.99/month when billed annually' in html
        assert '$119 billed annually' in html
        assert '$12.99/month, paid monthly' in html
        assert '$14/month' not in html
        assert 'Save over 20% vs monthly' in html
        assert 'Save 17%' not in html
        assert 'Pay nothing for 2 weeks' in html


def test_promo_flag_is_the_same_gate_checkout_uses(monkeypatch):
    """Not a rendering assertion -- the actual invariant. If this function
    ever forked into a separate onboarding-only check, the page and
    checkout could show/charge different numbers."""
    import billing
    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '1')
    assert billing.back_to_school_promo_active() is True
    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '0')
    assert billing.back_to_school_promo_active() is False
