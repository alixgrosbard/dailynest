"""Named partner invite links (Lindsay, 2026-08-26).

The fleet /r/<code> program stays dark. These tests pin the one-person
deal: a pretty slug, 44 trial days (14 + her 30), 20% off unless the public promo is
cheaper, and one free month for her per new signup.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import billing
import partner_deals


@pytest.fixture(autouse=True)
def _old_list_price(monkeypatch):
    """These tests model the sale coupon on the OLD $240 / $24 list price,
    the only price billing will put it on since the 2026-10-07 reprice."""
    import billing
    monkeypatch.setattr(
        billing, '_list_price_cents',
        lambda pid: 2400 if 'monthly' in str(pid or '') else 24000)
    # The switch-over safety net has its own tests below; here the sale
    # coupon follows the promo dates alone.
    monkeypatch.setattr(billing, '_old_price_still_live', lambda pid, c='annual': False)


class _Sub:
    def __init__(self, status='trialing', trial_end=None, sub_id='sub_test'):
        self.status = status
        self.trial_end = trial_end
        self.id = sub_id


class _List:
    def __init__(self, items):
        self.data = items


@pytest.fixture
def captured_checkout(monkeypatch):
    captured = {}

    def fake_create(**kwargs):
        captured.clear()
        captured.update(kwargs)

        class _S:
            url = 'https://checkout.stripe.test/session'

        return _S()

    monkeypatch.setattr(billing.stripe.checkout.Session, 'create', fake_create)
    return captured


def test_slug_and_aliases_resolve_to_lindsay():
    for slug in ('lindsay', 'Lindsay', 'lindsay-britt', 'lindsaybritt'):
        p = partner_deals.partner_for_slug(slug)
        assert p is not None
        assert p['email'] == 'lindsay.m.britt@gmail.com'
        assert p['cohort'] == 'partner_lindsay'


def test_unknown_slug_is_none():
    assert partner_deals.partner_for_slug('not-a-partner') is None
    assert partner_deals.partner_for_slug('') is None
    assert partner_deals.partner_for_slug(None) is None


def test_trial_days_are_sixty_only_for_her_cohort():
    assert billing.trial_days_for_cohort('partner_lindsay') == 44
    assert billing.trial_days_for_cohort(None) == 14
    assert billing.trial_days_for_cohort('demo_funnel') == 14
    assert billing.trial_days_for_cohort('organic') == 14


def test_checkout_applies_20_off_when_public_promo_is_off(
        captured_checkout, monkeypatch):
    monkeypatch.setattr(billing, 'back_to_school_promo_active', lambda now=None: False)
    monkeypatch.setattr(partner_deals, 'ensure_partner_percent_coupon',
                        lambda percent: 'coupon-20')
    billing.create_checkout_session(
        'u1', 'p@example.com', 'https://dailynest.io/',
        cohort='partner_lindsay')
    assert captured_checkout['discounts'] == [{'coupon': 'coupon-20'}]
    assert captured_checkout['subscription_data']['trial_period_days'] == 44
    assert 'allow_promotion_codes' not in captured_checkout


def test_checkout_uses_public_promo_when_it_is_cheaper(
        captured_checkout, monkeypatch):
    monkeypatch.setattr(billing, 'back_to_school_promo_active', lambda now=None: True)
    monkeypatch.setattr(billing, 'ensure_back_to_school_coupon',
                        lambda cadence: f'bts-{cadence}')
    billing.create_checkout_session(
        'u1', 'p@example.com', 'https://dailynest.io/',
        cohort='partner_lindsay')
    assert captured_checkout['discounts'] == [{'coupon': 'bts-annual'}]
    # Extra month still applies even when the public price wins.
    assert captured_checkout['subscription_data']['trial_period_days'] == 44


def test_ordinary_checkout_unchanged_when_no_partner(
        captured_checkout, monkeypatch):
    monkeypatch.setattr(billing, 'back_to_school_promo_active', lambda now=None: False)
    billing.create_checkout_session(
        'u1', 'p@example.com', 'https://dailynest.io/')
    assert 'discounts' not in captured_checkout
    assert captured_checkout['allow_promotion_codes'] is True
    assert captured_checkout['subscription_data']['trial_period_days'] == 14


def test_public_url():
    p = partner_deals.partner_for_slug('lindsay')
    assert partner_deals.public_url(p) == 'https://dailynest.io/r/lindsay'


def test_route_sets_cookie_and_utm(app):
    prev_domain = app.config.get('SESSION_COOKIE_DOMAIN')
    prev_secure = app.config.get('SESSION_COOKIE_SECURE')
    app.config['SESSION_COOKIE_DOMAIN'] = None
    app.config['SESSION_COOKIE_SECURE'] = False
    try:
        client = app.test_client()
        rv = client.get('/r/lindsay', follow_redirects=False)
        assert rv.status_code in (302, 303)
        loc = rv.headers.get('Location', '')
        assert 'utm_source=referral' in loc
        assert 'utm_campaign=lindsay' in loc
        cookie = rv.headers.get('Set-Cookie', '')
        assert 'dn_partner=lindsay' in cookie
        with client.session_transaction() as sess:
            assert sess.get('signup_cohort') == 'partner_lindsay'
    finally:
        app.config['SESSION_COOKIE_DOMAIN'] = prev_domain
        app.config['SESSION_COOKIE_SECURE'] = prev_secure


def test_unknown_r_path_stays_dark_without_the_fleet_flag(app, monkeypatch):
    monkeypatch.delenv('REFERRAL_FLOW_ENABLED', raising=False)
    client = app.test_client()
    rv = client.get('/r/not-a-real-code', follow_redirects=False)
    assert rv.status_code in (302, 303)
    cookie = rv.headers.get('Set-Cookie', '')
    assert 'dn_partner=' not in cookie
    assert 'dn_ref=' not in cookie


def test_claim_is_once_per_new_user(temp_db):
    db = temp_db
    uid = db.create_user(email='new@example.com', google_id='g-new',
                         display_name='New')
    assert db.claim_partner_reward('lindsay', uid) is True
    assert db.claim_partner_reward('lindsay', uid) is False
    db.mark_partner_reward_granted('lindsay', uid, 'trial_extend', 'sub_x')
    assert db.count_partner_rewards('lindsay', granted_only=True) == 1


def test_on_new_user_extends_her_trial(temp_db, monkeypatch):
    db = temp_db
    uid = db.create_user(email='friend@example.com', google_id='g-f',
                         display_name='Friend')
    trial_end = int((datetime.now(timezone.utc) + timedelta(days=10)).timestamp())
    seen = {}

    def fake_list(**kwargs):
        return _List([_Sub(status='trialing', trial_end=trial_end)])

    def fake_modify(sub_id, **kwargs):
        seen['id'] = sub_id
        seen['trial_end'] = kwargs['trial_end']
        return _Sub(status='trialing', trial_end=kwargs['trial_end'],
                    sub_id=sub_id)

    import stripe as stripe_mod
    monkeypatch.setattr(stripe_mod.Subscription, 'list', fake_list)
    monkeypatch.setattr(stripe_mod.Subscription, 'modify', fake_modify)

    partner_deals.on_new_user(db, uid, 'friend@example.com',
                              cohort='partner_lindsay')
    assert seen['trial_end'] == trial_end + 30 * 24 * 60 * 60
    assert db.count_partner_rewards('lindsay', granted_only=True) == 1


def test_on_new_user_skips_lindsay_herself(temp_db, monkeypatch):
    db = temp_db
    uid = db.create_user(email='lindsay.m.britt@gmail.com', google_id='g-l',
                         display_name='Lindsay')
    called = []
    monkeypatch.setattr(partner_deals, '_grant_referrer_free_month',
                        lambda p: called.append(p) or ('x', 'trial_extend'))
    partner_deals.on_new_user(db, uid, 'lindsay.m.britt@gmail.com',
                              cohort='partner_lindsay')
    assert called == []
    assert db.count_partner_rewards('lindsay') == 0


def test_on_new_user_credits_balance_when_she_is_paying(temp_db, monkeypatch):
    db = temp_db
    uid = db.create_user(email='friend2@example.com', google_id='g-f2',
                         display_name='Friend2')
    seen = {}

    def fake_list(**kwargs):
        return _List([_Sub(status='active', trial_end=None)])

    class _Txn:
        id = 'cbtxn_1'

    def fake_balance(customer_id, **kwargs):
        seen['customer'] = customer_id
        seen['amount'] = kwargs['amount']
        return _Txn()

    import stripe as stripe_mod
    monkeypatch.setattr(stripe_mod.Subscription, 'list', fake_list)
    monkeypatch.setattr(stripe_mod.Customer, 'create_balance_transaction',
                        fake_balance)

    partner_deals.on_new_user(db, uid, 'friend2@example.com',
                              cohort='partner_lindsay')
    assert seen['customer'] == partner_deals.LINDSAY_STRIPE_CUSTOMER_ID
    assert seen['amount'] == -2000
    assert db.count_partner_rewards('lindsay', granted_only=True) == 1


def _localhost_cookies(app):
    """The live cookie is apex-scoped, which a localhost test client drops."""
    app.config['SESSION_COOKIE_DOMAIN'] = None
    app.config['SESSION_COOKIE_SECURE'] = False


def _walk_signup(app, email, monkeypatch, visit_link=True, cookie_only=False):
    """Walk a stranger from her link to a created account.

    Returns (user_row, granted) so a caller can assert on both the stamp
    and the credit. Stripe is stubbed; nothing here talks to the network.
    """
    granted = {}

    def fake_grant(partner):
        granted['slug'] = partner['slug']
        return 'sub_stub', 'trial_extend'

    monkeypatch.setattr(partner_deals, '_grant_referrer_free_month', fake_grant)

    client = app.test_client()
    if visit_link:
        client.get('/r/lindsay', follow_redirects=False)
    if cookie_only:
        client.set_cookie(partner_deals.PARTNER_COOKIE, 'lindsay',
                          domain='localhost')
    client.post('/start', data={'email': email}, follow_redirects=False)

    from database import Database
    return Database().get_user_by_email(email), granted


def test_full_walk_from_her_link_stamps_the_account_and_credits_her(
        app, monkeypatch):
    """The question that matters: after a stranger uses her link and makes
    an account, can we tell it came from Lindsay, and did she get paid?"""
    prev = (app.config.get('SESSION_COOKIE_DOMAIN'),
            app.config.get('SESSION_COOKIE_SECURE'))
    _localhost_cookies(app)
    try:
        user, granted = _walk_signup(app, 'walker@example.com', monkeypatch)
    finally:
        (app.config['SESSION_COOKIE_DOMAIN'],
         app.config['SESSION_COOKIE_SECURE']) = prev

    assert user is not None, 'signup did not create an account'
    # Attribution we can query later: cohort + UTMs on the row itself.
    assert user['signup_cohort'] == 'partner_lindsay'
    assert user['utm_campaign'] == 'lindsay'
    assert user['utm_source'] == 'referral'
    # 14 usual + her extra 30.
    trial_ends = user['trial_ends_at']      # text on SQLite, datetime on Postgres
    if not isinstance(trial_ends, datetime):
        trial_ends = datetime.fromisoformat(trial_ends)
    days = (trial_ends - datetime.now()).days
    assert 42 <= days <= 44, f'expected ~44 trial days, got {days}'
    # And she was credited exactly once for this person.
    assert granted.get('slug') == 'lindsay'
    from database import Database
    db = Database()
    assert db.count_partner_rewards('lindsay', granted_only=True) == 1
    assert partner_deals.pending_grant_count(db, 'lindsay') == 0


def test_walk_still_attributes_when_only_the_cookie_survives(
        app, monkeypatch):
    """She may land, close the tab, and sign up days later. The cookie is
    the only thing left, and it has to be enough."""
    prev = (app.config.get('SESSION_COOKIE_DOMAIN'),
            app.config.get('SESSION_COOKIE_SECURE'))
    _localhost_cookies(app)
    try:
        user, granted = _walk_signup(
            app, 'later@example.com', monkeypatch,
            visit_link=False, cookie_only=True)
    finally:
        (app.config['SESSION_COOKIE_DOMAIN'],
         app.config['SESSION_COOKIE_SECURE']) = prev

    assert user is not None
    assert user['signup_cohort'] == 'partner_lindsay'
    assert granted.get('slug') == 'lindsay'


def test_a_stranger_who_never_used_her_link_is_not_credited_to_her(
        app, monkeypatch):
    """The other half of tracking: her number must not count randoms."""
    prev = (app.config.get('SESSION_COOKIE_DOMAIN'),
            app.config.get('SESSION_COOKIE_SECURE'))
    _localhost_cookies(app)
    try:
        user, granted = _walk_signup(
            app, 'stranger@example.com', monkeypatch, visit_link=False)
    finally:
        (app.config['SESSION_COOKIE_DOMAIN'],
         app.config['SESSION_COOKIE_SECURE']) = prev

    assert user is not None
    assert not (user['signup_cohort'] or '')
    assert granted == {}
    from database import Database
    assert Database().count_partner_rewards('lindsay') == 0


def test_admin_page_names_who_came_through_her_link(app, monkeypatch):
    """Counts cannot answer "which customers are hers". This list can, and
    it has to run against the real schema, not remembered column names."""
    prev = (app.config.get('SESSION_COOKIE_DOMAIN'),
            app.config.get('SESSION_COOKIE_SECURE'))
    _localhost_cookies(app)
    try:
        _walk_signup(app, 'hers@example.com', monkeypatch)
        _walk_signup(app, 'nobody@example.com', monkeypatch, visit_link=False)
    finally:
        (app.config['SESSION_COOKIE_DOMAIN'],
         app.config['SESSION_COOKIE_SECURE']) = prev

    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key')
    rv = app.test_client().get('/admin/partner-link?key=test-admin-key&slug=lindsay')
    assert rv.status_code == 200
    body = rv.get_json()
    emails = [s['email'] for s in body['signups']]
    assert emails == ['hers@example.com']
    assert body['signups'][0]['partner_credited'] is True
    assert body['new_user_trial_days'] == 44
    assert body['link'] == 'https://dailynest.io/r/lindsay'


def test_admin_page_needs_the_key(app):
    assert app.test_client().get(
        '/admin/partner-link?slug=lindsay').status_code == 404


def test_restore_from_cookie_does_not_overwrite_another_cohort():
    class _Req:
        cookies = {'dn_partner': 'lindsay'}

    session = {'signup_cohort': 'demo_funnel'}
    partner_deals.restore_into_session(session, _Req())
    assert session['signup_cohort'] == 'demo_funnel'


def test_restore_from_cookie_fills_an_empty_session():
    class _Req:
        cookies = {'dn_partner': 'lindsay'}

    session = {}
    partner_deals.restore_into_session(session, _Req())
    assert session['signup_cohort'] == 'partner_lindsay'
