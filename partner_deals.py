"""Named partner invite links.

Not the fleet customer-referral program (that stays dark). A short public
slug like /r/lindsay is the whole blast radius: only people in PARTNERS
get a deal, and everyone else still hits the dark /r/<code> path.

Lindsay Britt, 2026-08-26 (founder handshake):
  she gets a free month for every new user who comes through her link
  they get the usual 30-day trial plus one extra free month
  then 20% off the annual plan

If the public back-to-school price is cheaper than 20% off, checkout
uses that public price so her people are never worse off than a
stranger who typed dailynest.io. The extra month still applies.

SUNSET: delete her row in PARTNERS when the deal ends. No flag.
"""

PARTNER_COOKIE = 'dn_partner'
PARTNER_COOKIE_DAYS = 30
COHORT_PREFIX = 'partner_'

# Live Stripe customer for lindsay.m.britt@gmail.com (looked up 2026-08-26).
# Used only to credit her. Look up the subscription at grant time so a
# renewed or replaced sub still works.
LINDSAY_STRIPE_CUSTOMER_ID = 'cus_V5KHmKRKQATpEw'

PARTNERS = {
    'lindsay': {
        'slug': 'lindsay',
        'aliases': ('lindsay-britt', 'lindsaybritt'),
        'email': 'lindsay.m.britt@gmail.com',
        'display_name': 'Lindsay Britt',
        'cohort': 'partner_lindsay',
        'extra_trial_days': 30,
        'annual_percent_off': 20,
        'stripe_customer_id': LINDSAY_STRIPE_CUSTOMER_ID,
        'referrer_free_month': True,
        'utm_campaign': 'lindsay',
    },
}

PARTNER_PERCENT_COUPON_ID = 'dailynest-partner-20off'

# One month of the $240 year. Used when she is already past trial so we
# cannot just push the trial clock.
REFERRER_MONTH_CREDIT_CENTS = 2000


def _index():
    out = {}
    for slug, partner in PARTNERS.items():
        out[slug.lower()] = partner
        for alias in partner.get('aliases') or ():
            out[str(alias).lower()] = partner
    return out


_SLUGS = _index()


def partner_for_slug(code):
    """Resolve a /r/<code> path segment to a named partner, or None."""
    if not code:
        return None
    return _SLUGS.get(str(code).strip().lower())


def partner_for_cohort(cohort):
    """Resolve a users.signup_cohort / session cohort to a partner."""
    key = (cohort or '').strip().lower()
    if not key.startswith(COHORT_PREFIX):
        return None
    return partner_for_slug(key[len(COHORT_PREFIX):])


def extra_trial_days(cohort) -> int:
    """Days on top of billing.TRIAL_DAYS. Zero for everyone else."""
    partner = partner_for_cohort(cohort)
    if not partner:
        return 0
    try:
        return max(0, int(partner.get('extra_trial_days') or 0))
    except (TypeError, ValueError):
        return 0


def landing_path(partner) -> str:
    """Homepage plus the UTM tags so Acquisition Sources can see her."""
    campaign = (partner.get('utm_campaign') or partner['slug']).strip()
    return (f'/?utm_source=referral&utm_medium=referral'
            f'&utm_campaign={campaign}')


def public_url(partner, host='https://dailynest.io') -> str:
    return f"{host.rstrip('/')}/r/{partner['slug']}"


def stash_in_session(session, partner) -> None:
    """Remember the deal through Google sign-in."""
    session['signup_cohort'] = partner['cohort']
    session.setdefault('utm_source', 'referral')
    session.setdefault('utm_medium', 'referral')
    session.setdefault('utm_campaign', partner.get('utm_campaign') or partner['slug'])
    if not session.get('landing_path'):
        session['landing_path'] = f"/r/{partner['slug']}"


def set_cookie(response, partner) -> None:
    """30-day apex cookie so join.dailynest.io still knows who sent them."""
    response.set_cookie(
        PARTNER_COOKIE, partner['slug'],
        max_age=PARTNER_COOKIE_DAYS * 24 * 60 * 60,
        httponly=True, secure=True, samesite='Lax',
        domain='.dailynest.io',
    )


def restore_into_session(session, request) -> None:
    """If the session lost the cohort, put it back from the cookie.

    Never overwrites a cohort already on the session (first landing wins).
    """
    if session.get('signup_cohort'):
        return
    slug = (request.cookies.get(PARTNER_COOKIE) or '').strip()
    partner = partner_for_slug(slug)
    if partner:
        stash_in_session(session, partner)


def checkout_coupon_id(cohort, cadence: str = 'annual',
                       public_promo_active=None):
    """Coupon to auto-apply at checkout, or None to let other promos run.

    Returns the 20% partner coupon when this is a partner signup AND the
    public back-to-school price is not cheaper. Returning None is
    deliberate: billing then applies the public promo (or list price).

    `public_promo_active` lets the caller supply the answer it already
    computed. billing does, because on a no-card trial "is the promo live
    right now" and "was she promised it" are different questions and only
    the caller knows her signup date. None means ask for today.
    """
    partner = partner_for_cohort(cohort)
    if not partner:
        return None
    percent = int(partner.get('annual_percent_off') or 0)
    if percent <= 0:
        return None
    try:
        if public_promo_active is None:
            import billing
            public_promo_active = billing.back_to_school_promo_active()
        if public_promo_active:
            # $119/yr (BTS) beats 20% off $240. Do not make her people
            # pay more than a stranger. Extra trial days still apply.
            print(f"[partner-deal] {partner['slug']}: public promo is "
                  f"cheaper than {percent}% off; using public price")
            return None
    except Exception as e:
        print(f"[partner-deal] promo compare failed, using partner rate: {e}")
    return ensure_partner_percent_coupon(percent)


def ensure_partner_percent_coupon(percent: int = 20) -> str:
    """Idempotent create-if-absent, same pattern as ensure_retention_coupon."""
    import stripe
    coupon_id = PARTNER_PERCENT_COUPON_ID
    kwargs = {
        'percent_off': percent,
        'duration': 'forever',
        'name': f'DailyNest partner invite: {percent}% off',
    }
    try:
        stripe.Coupon.create(id=coupon_id, **kwargs)
    except stripe.error.InvalidRequestError as e:
        if 'already exists' not in str(e).lower():
            raise
    return coupon_id


def on_new_user(db, user_id: str, email: str, cohort=None) -> None:
    """Credit the partner for this signup. Fail-open: never block signup."""
    partner = partner_for_cohort(cohort)
    if not partner or not partner.get('referrer_free_month'):
        return
    if (email or '').strip().lower() == partner['email'].lower():
        print(f"[partner-deal] skip self-referral for {partner['slug']}")
        return
    try:
        claimed = db.claim_partner_reward(partner['slug'], user_id)
    except Exception as e:
        print(f"[partner-deal] claim failed for {partner['slug']}: {e}")
        return
    if not claimed:
        return
    try:
        grant_ref, grant_kind = _grant_referrer_free_month(partner)
        db.mark_partner_reward_granted(
            partner['slug'], user_id, grant_kind, grant_ref)
        print(f"[partner-deal] credited {partner['slug']} "
              f"{grant_kind}={grant_ref} for user {user_id}")
    except Exception as e:
        print(f"[partner-deal] grant failed for {partner['slug']} "
              f"user {user_id}: {e}")


def _grant_referrer_free_month(partner):
    """Give the partner one more free month.

    If she is still on a trial, push the trial end by 30 days (a real
    extra month of DailyNest). If she is already paying, credit $20 on
    her Stripe balance (one month of the $240 year) toward the next bill.
    """
    import stripe
    customer_id = partner.get('stripe_customer_id')
    if not customer_id:
        raise RuntimeError('no stripe customer on partner')
    listed = stripe.Subscription.list(customer=customer_id, status='all', limit=10)
    live = [s for s in listed.data if s.status in ('trialing', 'active')]
    if not live:
        raise RuntimeError('partner has no live subscription')
    sub = live[0]
    if sub.status == 'trialing' and sub.trial_end:
        new_end = int(sub.trial_end) + 30 * 24 * 60 * 60
        stripe.Subscription.modify(sub.id, trial_end=new_end)
        return sub.id, 'trial_extend'
    txn = stripe.Customer.create_balance_transaction(
        customer_id,
        amount=-REFERRER_MONTH_CREDIT_CENTS,
        currency='usd',
        description=f"DailyNest: free month for a {partner['slug']} referral",
    )
    return txn.id, 'balance_credit'


def pending_grant_count(db, slug: str) -> int:
    try:
        return db.count_partner_rewards(slug, granted_only=False) - \
            db.count_partner_rewards(slug, granted_only=True)
    except Exception:
        return 0
