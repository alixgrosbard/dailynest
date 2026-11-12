"""
DailyNest Billing Module (Stripe Integration)

Handles checkout sessions, subscription management, trial tracking,
and webhook processing for the DailyNest subscription.

Plan (founder, 2026-10-07): $119/year (shown as $9.99/month billed
annually) or $12.99/month, with a 14-day free trial. Was $240/year or
$24/month with a 30-day trial. The Stripe prices themselves are the
STRIPE_PRICE_ID / STRIPE_PRICE_ID_MONTHLY env values; existing
subscriptions keep the price they were created with.
"""

import os
import stripe
from datetime import datetime, timedelta
from database import Database
import referral_codes
import meta_capi
import partner_deals


STRIPE_SECRET_KEY = os.environ.get('STRIPE_SECRET_KEY', '')
STRIPE_PRICE_ID = os.environ.get('STRIPE_PRICE_ID', '')                  # annual default
STRIPE_PRICE_ID_MONTHLY = os.environ.get('STRIPE_PRICE_ID_MONTHLY', '')  # monthly opt-in
STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID = os.environ.get('STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID', '')
STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID = os.environ.get('STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID', '')
STRIPE_WEBHOOK_SECRET = os.environ.get('STRIPE_WEBHOOK_SECRET', '')
STRIPE_REFERRAL_COUPON_ID = os.environ.get('STRIPE_REFERRAL_COUPON_ID', '')  # one-month 100%-off coupon, referral reward

stripe.api_key = STRIPE_SECRET_KEY

# Fixed ids for the retention coupons, created idempotently at runtime by
# ensure_retention_coupon() so no Render env var or dashboard step is needed.
# The grant must be CADENCE-AWARE: a 100%-off duration='once' coupon zeroes
# exactly ONE invoice — a free year on annual billing, but only a free MONTH
# on monthly billing. Monthly subs therefore get a repeating 12-month coupon.
# (Don't use repeating for annual: a renewal ~12 months out can land after the
# repeating window closes.)
RETENTION_COUPON_ID = 'dailynest-retention-free-year'
RETENTION_COUPON_MONTHLY_ID = 'dailynest-retention-free-year-monthly'

# Cohorts that get an extended 30-day free trial. Everyone else gets 14.
# TRIAL LENGTH IS NOW 30 DAYS FOR EVERYONE (founder, 2026-07-30). The cohort
# list is kept because the two campaigns below still name themselves in their
# own copy and analytics, but it no longer changes the number: they promised 30
# and everyone now gets 30.
EXTENDED_TRIAL_COHORTS = ('mothersday_2026', 'demo_funnel')

# One constant so the number appears exactly once in the codebase.
# 14 days for everyone (founder, 2026-10-07: "change to 2 weeks free").
# Was 30 from 2026-07-30. A customer already mid-trial keeps the
# users.trial_ends_at she was given; only new signups get 14.
TRIAL_DAYS = 14


def card_free_trial_enabled() -> bool:
    """CARD_FREE_TRIAL_ENABLED — default OFF, read at call time.

    Founder 2026-07-30: "Ok we can try not requiring a credit card." When ON,
    onboarding skips Stripe Checkout entirely: the schedule step completes the
    account, the first digest fires, and the trial runs on users.trial_ends_at
    alone. The card is asked for later, from the dashboard, before the trial
    ends.

    FLIP PRECONDITION, enforced softly in the onboarding route: the
    entitlement gate (ENTITLEMENT_ENFORCEMENT_ENABLED, shipped dark
    2026-07-29) must be ON at the same time. It is what stops digests for an
    expired trial with no card. With this flag on and that one off, every
    no-card signup keeps receiving digests forever, free — the route logs a
    loud warning on every signup in that state rather than silently leaking.
    """
    return (os.environ.get('CARD_FREE_TRIAL_ENABLED') or '').strip().lower() \
        in ('1', 'true', 'yes', 'on')


def trial_days_for_cohort(cohort) -> int:
    """Single source of truth for trial length. 30 days for everyone,
    plus any extra days a named partner deal adds (Lindsay: +30).

    Every place that states or grants a trial length must call this so the
    number can never drift between the Stripe grant (billing), the
    trial_ends_at column (auth), and the copy a customer reads (onboarding
    screen). Until 2026-07-16 the demo_funnel cohort was granted 14 days
    against a promised 30 because the conditional was copied by hand and one
    copy fell behind; this helper exists so that class of bug cannot recur.

    Static marketing pages cannot call a Python function, so they carry the
    literal. tests/test_trial_length_consistency.py asserts none of them says
    14 while this returns 30, which is the same drift guard by another means.
    Partner extra days live in partner_deals so this file does not grow a
    second cohort list.
    """
    return TRIAL_DAYS + partner_deals.extra_trial_days(cohort)


# ---------------------------------------------------------------------------
# BACK TO SCHOOL PROMO (2026-08-01, founder campaign)
# ---------------------------------------------------------------------------
# $119/yr billed annually (displayed as $10/mo, was $240/yr) and $14/mo billed monthly
# (was $24/mo, $168/yr). Deliberately NOT $12/mo: at $12 the monthly plan
# saved MORE per year ($144) than annual ($121), which would have pushed
# people toward the cadence we want them to avoid. At $14, annual still
# wins ($121 saved vs $120), and choosing annual over monthly during the
# promo saves $49/yr instead of $25/yr.
#
# NEW SIGNUPS ONLY. This does not touch anyone already subscribed — an
# existing customer keeps the price she signed up at. Repricing live
# subscriptions is a distinct, much bigger decision (it touches money for
# people who did nothing to trigger it) and is not part of this campaign
# unless the founder explicitly asks for it.
#
# FOREVER, not one-time: duration='forever' means this is a locked-in rate
# for as long as she stays subscribed, not a first-invoice-only discount.
# That is what "back to school pricing" reads as to a customer, and it is
# the standard shape for this kind of SaaS promo.
BACK_TO_SCHOOL_PROMO_CUTOFF = '2026-09-15'  # inclusive, end of day ET
# When the campaign went live (commit d38ed2a2). back_to_school_promo_active
# only bounds the LATE side, which is all "is it live now?" needs. Asking
# "was she promised this?" needs the early side too, or promo_locked_at_signup
# would hand $119 to every account created before the campaign existed.
BACK_TO_SCHOOL_PROMO_START = '2026-08-01'   # inclusive, start of day ET
BACK_TO_SCHOOL_COUPON_ANNUAL_ID = 'dailynest-back-to-school-2026-annual'
BACK_TO_SCHOOL_COUPON_MONTHLY_ID = 'dailynest-back-to-school-2026-monthly'
# $240 -> $119 = $121 off; $24/mo -> $14/mo = $10 off. amount_off (exact
# cents), not percent_off — 119/240 isn't a clean percentage, and an exact
# dollar coupon can never round to a cent different from what the page
# displays.
BACK_TO_SCHOOL_ANNUAL_AMOUNT_OFF = 12100
BACK_TO_SCHOOL_MONTHLY_AMOUNT_OFF = 1000


def back_to_school_promo_active(now=None) -> bool:
    """True through the end (inclusive) of BACK_TO_SCHOOL_PROMO_CUTOFF,
    America/New_York (matches the rest of the founder's business clock).
    force=True via the env override lets admin preview/QA regardless of
    the date; force=False lets it be killed instantly without a code
    change if the campaign needs to end early."""
    override = (os.environ.get('BACK_TO_SCHOOL_PROMO_FORCE', '') or '').strip().lower()
    if override in ('1', 'true', 'yes', 'on'):
        return True
    if override in ('0', 'false', 'no', 'off'):
        return False
    try:
        import pytz
        tz = pytz.timezone('America/New_York')
        _now = now.astimezone(tz) if now else datetime.now(tz)
        cutoff = tz.localize(
            datetime.strptime(BACK_TO_SCHOOL_PROMO_CUTOFF, '%Y-%m-%d')
        ).replace(hour=23, minute=59, second=59)
        return _now <= cutoff
    except Exception as e:                            # noqa: BLE001
        print(f"[back-to-school] date check failed, defaulting OFF: {e}")
        return False


def promo_honors_signup_date() -> bool:
    """PROMO_HONORS_SIGNUP_DATE — KILL SWITCH, unset means ON.

    Deliberately not a default-OFF feature flag, which is this repo's usual
    shape. OFF here is not "today's safe behavior", it is "keep charging
    customers a price they were never shown", so a flag left unflipped is the
    defect rather than the guard against it. The only correct default is on.

    Set to 0/false/no/off to restore the old behavior.
    """
    return (os.environ.get('PROMO_HONORS_SIGNUP_DATE') or '') \
        .strip().lower() not in ('0', 'false', 'no', 'off')


def promo_locked_at_signup(signed_up_at) -> bool:
    """Was the public promo live when this customer said yes?

    The card arm attaches the coupon AT CHECKOUT, which for it is signup, so
    its price is locked the moment she agrees and duration='forever' keeps it.
    The no-card arm has no checkout until the trial ENDS. Evaluating the promo
    at that later moment bills her a price she was never shown: a no-card
    customer who signs up during back-to-school and whose trial ends after the
    cutoff loses the discount entirely, because nothing recorded that she was
    promised it. Same promise, same price, either arm.

    Bounded on BOTH sides. back_to_school_promo_active only bounds the late
    side, because "is it live now?" never needs the early one — but every
    account created before the campaign launched also satisfies "before the
    cutoff", so reusing it alone would grant $119 to the entire back catalogue
    the next time one of them added a card.

    Naive timestamps are read as UTC (SQLite CURRENT_TIMESTAMP). Anything
    unparseable returns False, so a bad value can only fall back to today's
    behavior and never invents a discount.
    """
    if not signed_up_at:
        return False
    try:
        import pytz
        if isinstance(signed_up_at, datetime):
            when = signed_up_at
        else:
            when = datetime.fromisoformat(
                str(signed_up_at).strip().replace('Z', '+00:00'))
        if when.tzinfo is None:
            when = pytz.utc.localize(when)
        tz = pytz.timezone('America/New_York')
        started = tz.localize(datetime.strptime(
            BACK_TO_SCHOOL_PROMO_START, '%Y-%m-%d'))
        if when.astimezone(tz) < started:
            return False
        return back_to_school_promo_active(now=when)
    except Exception as e:                                # noqa: BLE001
        print(f"[back-to-school] signup-date check failed for "
              f"{signed_up_at!r}, defaulting OFF: {e}")
        return False


# The list prices the sale coupon was built against.
LEGACY_ANNUAL_CENTS = 24000
LEGACY_MONTHLY_CENTS = 2400


def _list_price_cents(price_id):
    """unit_amount of a Stripe price (read-only), or None if unreadable."""
    if not price_id:
        return None
    try:
        price = stripe.Price.retrieve(price_id)
        amount = price['unit_amount']
        return int(amount) if amount is not None else None
    except Exception as e:                            # noqa: BLE001
        print(f"[Billing] could not read price {price_id}: {e}")
        return None


def _back_to_school_coupon_fits(price_id, cadence: str = 'annual') -> bool:
    """True only when price_id is still the old $240 / $24 list price.

    Unreadable means no coupon: a failed read can only ever bill the plain
    list price, never $121 off a $119 price.
    """
    floor = LEGACY_MONTHLY_CENTS if cadence == 'monthly' else LEGACY_ANNUAL_CENTS
    amount = _list_price_cents(price_id)
    return amount is not None and amount >= floor


def _old_price_still_live(price_id, cadence: str = 'annual') -> bool:
    """Is checkout still pointed at the pre-2026-10-07 $240 / $24 price?"""
    return _back_to_school_coupon_fits(price_id, cadence)


def ensure_back_to_school_coupon(cadence: str = 'annual') -> str:
    """Idempotent create-if-absent, same pattern as ensure_retention_coupon.
    annual  -> $121 off a $240 list price, forever (effective $119/yr)
    monthly -> $10 off a $24/mo list price, forever (effective $14/mo)"""
    if cadence == 'monthly':
        coupon_id = BACK_TO_SCHOOL_COUPON_MONTHLY_ID
        kwargs = {'amount_off': BACK_TO_SCHOOL_MONTHLY_AMOUNT_OFF,
                 'currency': 'usd', 'duration': 'forever',
                 'name': 'Back to school 2026: $14/mo'}
    else:
        coupon_id = BACK_TO_SCHOOL_COUPON_ANNUAL_ID
        kwargs = {'amount_off': BACK_TO_SCHOOL_ANNUAL_AMOUNT_OFF,
                 'currency': 'usd', 'duration': 'forever',
                 'name': 'Back to school 2026: $119/yr'}
    try:
        stripe.Coupon.create(id=coupon_id, **kwargs)
    except stripe.error.InvalidRequestError as e:
        if 'already exists' not in str(e).lower():
            raise
    return coupon_id


def ensure_retention_coupon(cadence: str = 'annual') -> str:
    """Return the retention coupon id for this billing cadence, creating it in
    Stripe if absent.

    annual  → duration='once', 100%-off: the next annual invoice is $0.
    monthly → duration='repeating', duration_in_months=12, 100%-off: the next
              12 monthly invoices are $0. Either way: a real free year.

    Idempotent: creating a coupon with a fixed id that already exists raises
    InvalidRequestError; we swallow the 'already exists' case and return the
    fixed id either way, so callers never need a Render env var or a manual
    dashboard step.
    """
    if cadence == 'monthly':
        coupon_id = RETENTION_COUPON_MONTHLY_ID
        kwargs = {'duration': 'repeating', 'duration_in_months': 12,
                  'name': 'DailyNest retention: one year on us (monthly)'}
    else:
        coupon_id = RETENTION_COUPON_ID
        kwargs = {'duration': 'once',
                  'name': 'DailyNest retention: one year on us'}
    try:
        stripe.Coupon.create(id=coupon_id, percent_off=100, **kwargs)
    except stripe.error.InvalidRequestError as e:
        if 'already exists' not in str(e).lower():
            raise
    return coupon_id


def upgrade_to_household(household_id, db=None):
    """Pairing a second parent no longer changes anyone's price.

    HOUSEHOLD TIER RETIRED 2026-07-29 (founder decision). Both inboxes are
    included in the single plan, so this function no longer touches Stripe and
    no longer moves a household onto a more expensive price.

    Why, recorded so nobody re-adds it: the upcharge was $5/month, and it was
    charging extra for the one thing that makes the product hardest to cancel.
    Two connected inboxes means two people depending on the same briefing.
    Across the whole category, second-parent non-adoption is the recurring
    failure mode independent of product quality (competitor review research,
    2026-07-29), and we win it automatically because neither parent has to do
    anything. Taxing it was backwards. It also cost a second price on the
    homepage, a second Stripe price, a proration path, and a support surface.

    The name is kept because four call sites reference it and the semantic
    ("this household now has two members") is still meaningful; only the
    repricing is gone. Grandfathered households were already exempt.
    """
    from database import Database
    if db is None:
        db = Database()
    hh = db.fetch_household(household_id)
    if not hh:
        return
    # No Stripe modification, no tier change. Pairing is free.
    print(f"[Billing] pairing household={household_id} at no charge "
          f"(household tier retired 2026-07-29)")


def _resolve_household_price_id(household) -> str:
    """Pick the right household price ID (annual vs monthly) based on the customer's
    current Stripe subscription cadence. Defaults to annual when in doubt."""
    sub_id = household.get('stripe_subscription_id')
    cadence = _resolve_current_cadence(sub_id) if sub_id else 'annual'
    if cadence == 'monthly':
        return STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID
    return STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID


def _resolve_current_cadence(stripe_subscription_id) -> str:
    """Return 'annual' or 'monthly' for a Stripe subscription. Defaults to 'annual'
    if we can't determine it (safer choice — proration is the friendlier default)."""
    try:
        sub = stripe.Subscription.retrieve(stripe_subscription_id)
        interval = sub['items']['data'][0]['price']['recurring']['interval']
        return 'monthly' if interval == 'month' else 'annual'
    except Exception:
        return 'annual'


def _stripe_subscription_modify(stripe_subscription_id, target_price_id,
                                proration_behavior='create_prorations'):
    """Thin wrapper around stripe.Subscription.modify so tests can patch it.

    Replaces (not appends) the single subscription item with the new price.
    """
    sub = stripe.Subscription.retrieve(stripe_subscription_id)
    existing_item_id = sub['items']['data'][0]['id']
    stripe.Subscription.modify(
        stripe_subscription_id,
        items=[{'id': existing_item_id, 'price': target_price_id}],
        proration_behavior=proration_behavior,
    )


def _set_household_tier(db, household_id, tier):
    """Write households.billing_tier."""
    # 2026-09-11: was an inline UPDATE against a raw SQLite handle; now a
    # real method on both backends.
    db.set_household_billing_tier(household_id, tier)


def _resolve_price_id(plan: str = None, cadence: str = None) -> str:
    """Pick the Stripe Price ID from plan + cadence. CADENCE IS AUTHORITATIVE.

    cadence='monthly' (any plan)          → STRIPE_PRICE_ID_MONTHLY
    cadence='annual'  (any plan)          → STRIPE_PRICE_ID
    cadence unset/garbage, plan='monthly' → STRIPE_PRICE_ID_MONTHLY (legacy)
    everything else                        → STRIPE_PRICE_ID (individual annual)

    Falls back to the individual annual price when the monthly env var is
    missing, so a misconfigured deploy doesn't 500 the checkout flow. That
    fallback is the one silent path left, so it logs loudly.

    HOUSEHOLD TIER RETIRED 2026-07-29: both inboxes are included in the single
    plan, so a stale ?plan=household link, a bookmarked checkout, or the
    rollback page's tier toggle all fold onto the single price at whatever
    cadence was chosen.

    WHY CADENCE LEADS, third time this class has bitten us (2026-07-28, then
    the household fold, then 2026-07-30 when the founder clicked $24/month and
    landed on the $240 annual page). Every earlier version keyed the monthly
    branch off `plan` and treated `cadence` as a household-only modifier, so
    every caller had to remember to MIRROR its cadence into plan first. One
    that didn't — /billing/checkout, which reads plan and cadence from
    independent sources — silently billed a monthly chooser annually. Reading
    the field that actually carries the answer removes the mirroring step, and
    with it the whole bug class.
    """
    p = (plan or '').strip().lower()
    c = (cadence or '').strip().lower()
    if p == 'household':
        p = ''
    if c in ('monthly', 'annual'):
        want_monthly = (c == 'monthly')
    else:
        # No usable cadence: honor the legacy plan='monthly' param.
        want_monthly = (p == 'monthly')
    if want_monthly:
        if STRIPE_PRICE_ID_MONTHLY:
            return STRIPE_PRICE_ID_MONTHLY
        # Real money: this bills a monthly chooser at the annual rate. Not
        # raising is deliberate (a missing env var must not 500 checkout), but
        # it must never be silent again.
        print("[Billing] WARNING: monthly requested "
              f"(plan={plan!r}, cadence={cadence!r}) but STRIPE_PRICE_ID_MONTHLY "
              "is unset — falling back to the ANNUAL price. Set it in Render.")
    return STRIPE_PRICE_ID


# Stripe rejects a trial_end less than 48 hours out.
_STRIPE_MIN_TRIAL_SECONDS = 48 * 3600


def _trial_end_timestamp(existing_trial_ends_at):
    """Translate a stored users.trial_ends_at into what Stripe should be told.

    Returns:
      None -> no existing trial clock; caller grants the normal cohort trial.
      0    -> a clock exists but has lapsed (or is inside Stripe's 48h floor);
              caller grants NO trial, i.e. bills now. Not the same as None:
              "her trial is over" must never be re-read as "give her a new one."
      int  -> unix timestamp to pin Stripe's trial_end to.

    Accepts a datetime or an ISO string, because trial_ends_at is read back
    from SQLite as text in some paths and as a datetime in others. Anything
    unparseable returns None so a bad value degrades to today's behavior
    rather than silently billing someone mid-trial.
    """
    if not existing_trial_ends_at:
        return None
    dt = existing_trial_ends_at
    if isinstance(dt, str):
        s = dt.strip().replace('Z', '+00:00')
        try:
            dt = datetime.fromisoformat(s)
        except Exception:
            return None
    if not isinstance(dt, datetime):
        return None
    # trial_ends_at is stored naive local (same clock datetime.now() writes).
    try:
        if dt.tzinfo is not None:
            remaining = (dt - datetime.now(dt.tzinfo)).total_seconds()
        else:
            remaining = (dt - datetime.now()).total_seconds()
    except Exception:
        return None
    if remaining < _STRIPE_MIN_TRIAL_SECONDS:
        return 0
    return int(dt.timestamp())


def create_checkout_session(user_id: str, user_email: str, base_url: str,
                            plan: str = None, cadence: str = None, cohort: str = None,
                            existing_trial_ends_at=None,
                            signed_up_at=None) -> str:
    """
    Create a Stripe Checkout session for the DailyNest subscription.
    `plan` accepts 'annual' (default), 'monthly' (legacy individual), or 'household'.
    `cadence` accepts 'annual' (default) or 'monthly' — only meaningful when plan='household'.
    `cohort` is the marketing cohort flag (e.g. 'mothersday_2026'); if set
    to a recognized value, the trial period is extended.

    `existing_trial_ends_at` is the CARD-FREE TRIAL fix. Under
    CARD_FREE_TRIAL_ENABLED a customer signs up with no card and her trial
    clock starts at signup on users.trial_ends_at. When she later adds a card
    from the dashboard, this same function runs — and with an unconditional
    trial_period_days Stripe grants a FRESH full trial on top of the one she
    has already been using. Adding a card on day 20 bought 50 free days, and
    the more engaged the customer, the more revenue we lost. Passing her
    stored trial_ends_at pins Stripe's trial to the clock she is actually on.
    Already-expired trials fall through to no trial (billed now), which is the
    correct outcome for someone adding a card after we stopped her digests.

    `signed_up_at` is users.created_at, and it exists for the same reason
    `existing_trial_ends_at` does: on the no-card path this function runs
    LONG after the customer agreed to a price. Under PROMO_HONORS_SIGNUP_DATE
    a promo that was live at signup is still honored here. Without it, the
    discount she was shown silently disappears when the campaign ends.

    Returns the checkout URL to redirect the user to.
    """
    price_id = _resolve_price_id(plan, cadence)
    # Cohort-aware trial length. Shared with auth.py's trial_ends_at grant
    # and the onboarding screen copy via trial_days_for_cohort() so the
    # number can never drift between the grant, the column, and the copy.
    trial_days = trial_days_for_cohort(cohort)

    # BACK TO SCHOOL PROMO. Household is retired (single price for
    # everyone), so this only ever applies to the individual annual/monthly
    # prices the toggle actually offers. Resolved from the SAME plan/cadence
    # inputs _resolve_price_id used, so the coupon can never apply to a
    # price other than the one just resolved.
    _promo_coupon_id = None
    _promo_cadence = 'monthly' if (plan == 'monthly' or cadence == 'monthly') else 'annual'
    # The promo she was PROMISED, which is not the same question as the promo
    # live right now once a no-card trial can put months between the two.
    _public_promo = back_to_school_promo_active()
    if not _public_promo and promo_honors_signup_date():
        _public_promo = promo_locked_at_signup(signed_up_at)
        if _public_promo:
            print(f"[back-to-school] honoring signup-date promo for "
                  f"user={user_id} signed_up={signed_up_at}")
    # Safety net for the switch-over: the site says $119 a year from the
    # 2026-10-07 deploy, but checkout bills whatever STRIPE_PRICE_ID points
    # at. While that is still the old $240 / $24 price, put the sale coupon on
    # it so a new customer is charged $119 (or $14 monthly), never $240.
    # BACK_TO_SCHOOL_PROMO_FORCE=0 still turns every sale coupon off.
    _force = (os.environ.get('BACK_TO_SCHOOL_PROMO_FORCE') or '').strip().lower()
    if (not _public_promo and _force not in ('0', 'false', 'no', 'off')
            and _old_price_still_live(price_id, _promo_cadence)):
        print(f"[Billing] WARNING: user={user_id} checkout price {price_id} "
              f"is still the old list price; applying the $119 coupon. "
              f"Point STRIPE_PRICE_ID / STRIPE_PRICE_ID_MONTHLY at the new prices.")
        _public_promo = True
    # The 2026-10-07 price ($119/yr, $12.99/mo) already equals or beats the
    # sale, and the sale coupon on it would be $121 off $119 (free) or $10
    # off $12.99. So the coupon only goes on the OLD $240 / $24 price.
    if _public_promo and not _back_to_school_coupon_fits(price_id, _promo_cadence):
        print(f"[back-to-school] user={user_id}: price {price_id} is not the "
              f"old list price, so no sale coupon")
        _public_promo = False
    # Named partner invite (Lindsay): 20% off, unless the public
    # back-to-school price is cheaper — that compare lives in
    # partner_deals.checkout_coupon_id and must weigh the SAME public promo
    # decided above, or her people lose $119 to a worse 20%-off-$240.
    try:
        _promo_coupon_id = partner_deals.checkout_coupon_id(
            cohort, _promo_cadence, public_promo_active=_public_promo)
    except Exception as e:                            # noqa: BLE001
        print(f"[partner-deal] coupon lookup failed, falling through: {e}")
        _promo_coupon_id = None
    if _promo_coupon_id is None and _public_promo:
        try:
            _promo_coupon_id = ensure_back_to_school_coupon(_promo_cadence)
        except Exception as e:                        # noqa: BLE001
            print(f"[back-to-school] coupon ensure failed, checkout proceeds "
                  f"at list price: {e}")
            _promo_coupon_id = None

    # Pin to the existing clock when there is one, else grant the cohort trial.
    _sub_data = {'metadata': {'signup_cohort': cohort or '',
                              **_attribution_metadata(user_id)}}
    _pinned = _trial_end_timestamp(existing_trial_ends_at)
    if _pinned is not None:
        # Stripe requires trial_end at least 48h out; below that, and for an
        # already-lapsed trial, we simply bill now rather than inventing time.
        if _pinned > 0:
            _sub_data['trial_end'] = _pinned
    else:
        _sub_data['trial_period_days'] = trial_days

    _checkout_kwargs = dict(
        mode='subscription',
        line_items=[{
            'price': price_id,
            'quantity': 1,
        }],
        subscription_data=_sub_data,
        # Card required up front. Stripe still honors the trial period
        # set above, so users aren't charged until the trial ends, but the card has
        # to be on file before the trial starts.
        payment_method_collection='always',
        client_reference_id=str(user_id),
        customer_email=user_email,
        success_url=f'{base_url}billing/success?session_id={{CHECKOUT_SESSION_ID}}',
        # If the user bails on Checkout, route them to the "complete your
        # setup" page rather than letting them slip into the dashboard.
        cancel_url=f'{base_url}billing/setup-required',
    )
    # VIP signup (vip_signups.py, 2026-09-02): a listed address gets the
    # founder's promo code applied for her, and never the public sale
    # coupon (which would also have hidden the code box, see below). If the
    # code cannot be resolved, she gets the box and types it herself.
    _vip_promo_id = None
    try:
        import vip_signups
        if vip_signups.is_vip(user_email):
            _promo_coupon_id = None
            _vip_promo_id = vip_signups.resolve_promotion_code_id(
                vip_signups.vip_promo_code())
            print(f"[vip-signup] checkout for {user_email}: "
                  f"promo={'applied' if _vip_promo_id else 'box shown'}")
    except Exception as e:                             # noqa: BLE001
        print(f"[vip-signup] checkout check failed (non-fatal): {e}")
        _vip_promo_id = None

    if _vip_promo_id:
        _checkout_kwargs['discounts'] = [{'promotion_code': _vip_promo_id}]
    elif _promo_coupon_id:
        # Stripe REJECTS a session that sets both `discounts` and
        # `allow_promotion_codes` (real API constraint, not a style
        # choice) — so an auto-applied promo and the customer-typed-code
        # field are mutually exclusive per session. The promo wins: it is
        # what the page just showed her, so checkout must charge exactly
        # that, not something a typed code could override.
        _checkout_kwargs['discounts'] = [{'coupon': _promo_coupon_id}]
    else:
        _checkout_kwargs['allow_promotion_codes'] = True

    session = stripe.checkout.Session.create(**_checkout_kwargs)
    return session.url


def _no_card_trial_already_started(db, user) -> bool:
    """True for a no_card experiment subject whose trial already started."""
    try:
        import trial_experiment
        if trial_experiment.stored_arm(user) != trial_experiment.ARM_NO_CARD:
            return False
        log = db.get_trial_experiment_log(user['id']) or {}
        return bool(log.get('trial_started_at'))
    except Exception:                                  # noqa: BLE001
        return False


_ATTRIBUTION_FIELDS = ('utm_source', 'utm_medium', 'utm_campaign',
                       'utm_content', 'utm_term', 'gclid', 'fbclid')


def _attribution_metadata(user_id) -> dict:
    """The ad tags this account arrived with, for the Stripe subscription
    (2026-10-09). Lets a paid subscription be traced to the ad click from
    Stripe alone. Empty fields are left out; any failure returns {} so
    checkout never depends on it. Stripe caps a metadata value at 500
    characters."""
    try:
        from database import Database
        user = Database().get_user(user_id) or {}
    except Exception as e:                             # noqa: BLE001
        print(f"[billing] attribution metadata skipped for {user_id}: {e!r}")
        return {}
    out = {}
    for key in _ATTRIBUTION_FIELDS:
        val = (user.get(key) or '')
        val = str(val).strip()
        if val:
            out[key] = val[:500]
    return out


def create_portal_session(customer_id: str, base_url: str) -> str:
    """
    Create a Stripe Customer Portal session for managing subscription.
    Returns the portal URL.
    """
    session = stripe.billing_portal.Session.create(
        customer=customer_id,
        return_url=f'{base_url}dashboard',
    )
    return session.url


def get_subscription_status(user_id: str) -> dict:
    """
    Get the current subscription status for a user.
    Returns dict with: plan, status, trial_end, current_period_end, customer_id
    """
    db = Database()
    user = db.get_user(user_id)
    if not user:
        return {'status': 'none', 'plan': None}

    stripe_customer_id = user.get('stripe_customer_id')
    stripe_subscription_id = user.get('stripe_subscription_id')
    trial_ends_at = user.get('trial_ends_at')

    # Grandfathered users get permanent free access
    if user.get('grandfathered'):
        return {
            'status': 'active',
            'plan': 'DailyNest (Free, Early Supporter)',
            'customer_id': stripe_customer_id,
            'grandfathered': True,
        }

    # Check if still in free trial (no Stripe subscription yet)
    if not stripe_subscription_id:
        if trial_ends_at:
            try:
                # Parse stored value (naive ISO; treat as UTC)
                trial_end = datetime.fromisoformat(trial_ends_at) if isinstance(trial_ends_at, str) else trial_ends_at
                if datetime.now() < trial_end:
                    # Compute days left from a timestamp comparison, then
                    # format the trial_end date in the USER'S timezone so a
                    # late-night Pacific signup doesn't see "April 15" while
                    # the charge actually hits on April 14 Pacific (when
                    # April 15 UTC begins). Falls back to UTC formatting if
                    # the user's timezone is missing or invalid.
                    days_left = (trial_end - datetime.now()).days
                    trial_end_display = trial_end.strftime('%B %d, %Y')
                    user_tz_name = (user.get('timezone') or '').strip()
                    if user_tz_name:
                        try:
                            import pytz
                            user_tz = pytz.timezone(user_tz_name)
                            # trial_end is naive UTC — make it aware, then localize
                            utc_aware = pytz.utc.localize(trial_end) if trial_end.tzinfo is None else trial_end
                            local_end = utc_aware.astimezone(user_tz)
                            trial_end_display = local_end.strftime('%B %d, %Y')
                        except Exception:
                            pass
                    return {
                        'status': 'trialing',
                        'plan': 'DailyNest (Trial)',
                        'trial_end': trial_end_display,
                        'days_left': max(days_left, 0),
                        'customer_id': stripe_customer_id,
                    }
                else:
                    return {'status': 'trial_expired', 'plan': None, 'customer_id': stripe_customer_id}
            except (ValueError, TypeError):
                pass
        return {'status': 'none', 'plan': None, 'customer_id': stripe_customer_id}

    # Has a Stripe subscription, check its status
    try:
        sub = stripe.Subscription.retrieve(stripe_subscription_id)
        out = {
            'status': sub.status,  # active, past_due, canceled, trialing, etc.
            'plan': 'DailyNest',
            'current_period_end': datetime.fromtimestamp(sub.current_period_end).strftime('%B %d, %Y'),
            'customer_id': stripe_customer_id,
            'subscription_id': stripe_subscription_id,
        }
        # When status is 'trialing', surface days_left so the admin
        # dashboard can render "Trial · Nd left" instead of the empty
        # "Trial (d left)" we shipped before this fix. Pulls
        # sub.trial_end (Unix timestamp). Falls back gracefully when
        # trial_end is missing (treats as 0 days left).
        if sub.status == 'trialing' and getattr(sub, 'trial_end', None):
            try:
                trial_end_dt = datetime.fromtimestamp(sub.trial_end)
                days_left = (trial_end_dt - datetime.now()).days
                out['days_left'] = max(days_left, 0)
                out['trial_end'] = trial_end_dt.strftime('%B %d, %Y')
            except Exception:
                pass
            # Free months on a PAID subscription. Stripe has no "extend a
            # paid plan" switch: pushing the next renewal later is done with
            # trial_end, and Stripe then reports the subscription as
            # 'trialing'. A customer who already paid us real money is not on
            # a trial, and every screen that reads this dict (the admin
            # badge, the acquisition feed) was calling her one. 2026-09-24: a
            # paid annual customer got six free months after two missed
            # letters and immediately read as "Trial (530d left)".
            if _subscription_has_paid_invoice(stripe_subscription_id):
                out['status'] = 'active'
                out['paid_extension'] = True
                out['renews_on'] = _local_date_label(
                    sub.trial_end, user.get('timezone'))
                out.pop('days_left', None)
                out.pop('trial_end', None)
        return out
    except Exception:
        return {'status': 'error', 'plan': None, 'customer_id': stripe_customer_id}


def _subscription_has_paid_invoice(subscription_id) -> bool:
    """True when this subscription has at least one invoice that actually
    took money (amount_paid > 0). A card-arm trial has only a $0 opening
    invoice; a paid customer who was given free months has her real charge.

    Fails to False: an unreadable answer keeps today's 'trialing' label
    rather than calling a real trial paid.
    """
    if not subscription_id:
        return False
    try:
        invoices = stripe.Invoice.list(
            subscription=subscription_id, status='paid', limit=20)
        for inv in _stripe_get(invoices, 'data', []) or []:
            if (_stripe_get(inv, 'amount_paid', 0) or 0) > 0:
                return True
    except Exception as e:
        print(f"[Billing] paid-invoice check failed for {subscription_id}: {e}")
    return False


def _local_date_label(ts, tz_name) -> str:
    """A Unix timestamp as 'March 08, 2028' in the customer's own timezone
    (UTC if unknown), matching the free-trial branch's formatting."""
    try:
        import pytz
        utc_dt = datetime.fromtimestamp(int(ts), tz=pytz.utc)
        tz_name = (tz_name or '').strip()
        if tz_name:
            try:
                utc_dt = utc_dt.astimezone(pytz.timezone(tz_name))
            except Exception:
                pass
        return utc_dt.strftime('%B %d, %Y')
    except Exception:
        return ''


def handle_webhook(payload: str, sig_header: str) -> tuple:
    """
    Verify and process a Stripe webhook event.
    Returns (response_body, status_code).

    Fail-closed: if STRIPE_WEBHOOK_SECRET is not configured, reject the
    request rather than processing an unverified event. An unverified
    webhook handler is a forgeable subscription-state primitive — never
    OK in production.
    """
    if not STRIPE_WEBHOOK_SECRET:
        # Refuse to process unverified webhooks. Log loudly so this is
        # noticed during deploys instead of silently accepting forgeries.
        print("[Billing] CRITICAL: STRIPE_WEBHOOK_SECRET not configured. "
              "Refusing webhook to avoid signature bypass. Set the env var "
              "in Render dashboard before re-enabling webhook delivery.")
        return {'error': 'webhook signing not configured'}, 503

    try:
        event = stripe.Webhook.construct_event(
            payload, sig_header, STRIPE_WEBHOOK_SECRET
        )
    except ValueError:
        return {'error': 'Invalid payload'}, 400
    except stripe.error.SignatureVerificationError:
        return {'error': 'Invalid signature'}, 400

    event_type = event['type']
    event_id = event.get('id', '')
    data = event['data']['object']

    # Idempotency: Stripe retries delivery on timeout, so the same event
    # can arrive multiple times. Skip if we've already processed this
    # event_id. The DB call is also the de-facto retry receipt.
    from database import Database as _Database
    _db = _Database()
    if event_id and _db.is_stripe_event_processed(event_id):
        print(f"[Billing] Skipping already-processed event {event_id} ({event_type})")
        return {'status': 'duplicate'}, 200

    print(f"[Billing] Received event: {event_type} (id={event_id})")

    if event_type == 'checkout.session.completed':
        _on_checkout_completed(data)
    elif event_type == 'customer.subscription.created':
        _on_subscription_created(data)
    elif event_type == 'customer.subscription.updated':
        previous_attributes = event['data'].get('previous_attributes', {}) or {}
        _on_subscription_updated(data, previous_attributes=previous_attributes)
    elif event_type == 'customer.subscription.deleted':
        _on_subscription_cancelled(data)
    elif event_type == 'invoice.payment_failed':
        _on_invoice_payment_failed(data)
    elif event_type in ('invoice.paid', 'invoice.payment_succeeded'):
        _on_invoice_paid(data)

    # Record the event after processing so a crash mid-handler retries
    # cleanly on the next delivery.
    if event_id:
        try:
            _db.mark_stripe_event_processed(event_id, event_type)
        except Exception as e:
            print(f"[Billing] Could not record event {event_id}: {e}")

    return {'status': 'ok'}, 200


def _stripe_get(obj, key, default=None):
    """Dict or StripeObject attribute access."""
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _retrieve_subscription(subscription_or_id):
    """Stripe subscription dict, or None. Never raises."""
    if not subscription_or_id:
        return None
    if isinstance(subscription_or_id, str):
        sub_id = subscription_or_id
    elif isinstance(subscription_or_id, dict):
        if subscription_or_id.get('status'):
            return subscription_or_id
        sub_id = subscription_or_id.get('id')
    else:
        status = getattr(subscription_or_id, 'status', None)
        if status:
            return subscription_or_id
        sub_id = getattr(subscription_or_id, 'id', None)
    if not sub_id:
        return None
    try:
        return stripe.Subscription.retrieve(sub_id)
    except Exception as e:                            # noqa: BLE001
        print(f"[Billing] could not retrieve subscription {sub_id}: {e}")
        return None


def stamp_trial_paid_if_active(db, user, subscription_or_id) -> bool:
    """Stay-rate paid_at when the Stripe sub is already active.

    Card-arm checkouts create as trialing and must not stamp here. Called
    from checkout.session.completed and /billing/success AFTER the customer
    is linked, so a subscription.created / invoice.paid that arrived first
    (lookup miss, event marked processed) still records the stay.
    """
    try:
        sub = _retrieve_subscription(subscription_or_id)
        if not sub or (_stripe_get(sub, 'status') or '') != 'active':
            return False
        import trial_experiment
        return bool(trial_experiment.record_event(db, user, 'paid_at'))
    except Exception as e:                            # noqa: BLE001
        print(f"[Billing] experiment paid_at (active-sub) skipped: {e}")
        return False


def _user_for_stripe_customer(db, customer_id, subscription_id=None):
    """Find the DailyNest user for a Stripe customer.

    Primary lookup is users.stripe_customer_id, written by
    checkout.session.completed and /billing/success. Those can lose a race
    to subscription.created or invoice.paid. Recover via Checkout Session
    client_reference_id (our user id) and link so later events hit the
    primary path.
    """
    if not customer_id:
        return None
    user = db.get_user_by_stripe_customer(customer_id)
    if user:
        return user
    try:
        listed = stripe.checkout.Session.list(customer=customer_id, limit=10)
        data = _stripe_get(listed, 'data') or []
        best = None
        for s in data:
            ref = _stripe_get(s, 'client_reference_id')
            if not ref:
                continue
            sub = _stripe_get(s, 'subscription')
            if subscription_id and sub and str(sub) == str(subscription_id):
                best = s
                break
            if best is None:
                best = s
        if not best:
            return None
        user = db.get_user(_stripe_get(best, 'client_reference_id'))
        if user:
            db.update_user_billing(
                user['id'],
                stripe_customer_id=customer_id,
                stripe_subscription_id=(
                    subscription_id or _stripe_get(best, 'subscription')),
            )
            print(f"[Billing] Linked customer {customer_id} to user "
                  f"{user['id']} (recovered from checkout session after "
                  f"webhook race)")
            user = db.get_user(user['id']) or user
        return user
    except Exception as e:                            # noqa: BLE001
        print(f"[Billing] customer lookup miss, checkout recover failed: {e}")
        return None


def _on_checkout_completed(session):
    """Handle completed checkout. Link Stripe customer to DailyNest user."""
    user_id = session.get('client_reference_id')
    customer_id = session.get('customer')
    subscription_id = session.get('subscription')

    if user_id and customer_id:
        db = Database()
        db.update_user_billing(user_id, stripe_customer_id=customer_id,
                               stripe_subscription_id=subscription_id)
        print(f"[Billing] Linked customer {customer_id} to user {user_id}")
        _maybe_grant_referral_reward(db, user_id, subscription_id)

        # trial_card_required experiment: the webhook is the reliable place
        # to stamp the arm onto the Stripe customer (the browser may never
        # come back to /billing/success). card_collected_at too — a card
        # exists the moment checkout completes. Deliberately NOT
        # trial_started_at: that claim must stay with the browser-return
        # path, where the Google Ads conversion can actually fire; a webhook
        # racing ahead of the redirect would eat the conversion.
        try:
            import trial_experiment
            _exp_user = db.get_user(user_id)
            if trial_experiment.in_experiment(_exp_user):
                trial_experiment.record_event(db, _exp_user,
                                              'card_collected_at')
                trial_experiment.stamp_stripe_customer(
                    customer_id, trial_experiment.stored_arm(_exp_user))
                # paid_at lives here too: card-arm checkouts are trialing
                # and no-op; a no_card subject billed now (trial already
                # over) is already active, and this event always has the
                # user id even if subscription.created raced us.
                stamp_trial_paid_if_active(db, _exp_user, subscription_id)
        except Exception as e:
            print(f"[Billing] experiment checkout stamp skipped: {e}")

        # Meta CAPI: server-side StartTrial, deduped against the browser
        # pixel via the shared checkout session id as event_id. Dark unless
        # META_CAPI_ACCESS_TOKEN is set; never raises into the webhook.
        try:
            user = db.get_user(user_id)
            if _no_card_trial_already_started(db, user):
                # 2026-10-09: a no-card subject's trial started at the
                # no-card finish, which already told Meta (browser
                # StartTrial, funnel_events). Adding a card later is not a
                # second trial start.
                return
            meta_capi.send_event(
                'StartTrial',
                event_id=session.get('id'),
                email=(user.get('email') if user else None),
                action_source='website',
            )
        except Exception as e:
            print(f"[Billing] CAPI StartTrial skipped: {e}")


def _maybe_grant_referral_reward(db, referred_user_id, referred_subscription_id):
    """If this checkout completes a /r/<code> referral, apply the one-month
    100%-off coupon to both sides and flip the referral row to converted.

    Dark unless REFERRAL_FLOW_ENABLED is set. Skips (and logs) if
    STRIPE_REFERRAL_COUPON_ID hasn't been created in Stripe yet rather than
    guessing at a coupon id. Idempotent: mark_referral_converted only flips
    a 'pending' row, so a retried webhook can't double-credit."""
    if not referral_codes.referral_flow_enabled():
        return
    referral = db.get_referral_by_referred_user(referred_user_id)
    if not referral or referral['status'] != 'pending':
        return
    if not STRIPE_REFERRAL_COUPON_ID:
        print(f"[Referral] STRIPE_REFERRAL_COUPON_ID not set, skipping reward for referral {referral['id']}")
        return
    if referred_subscription_id:
        try:
            stripe.Subscription.modify(referred_subscription_id, coupon=STRIPE_REFERRAL_COUPON_ID)
        except Exception as e:
            print(f"[Referral] Failed to apply reward coupon to referred user {referred_user_id}: {e}")
    referrer = db.get_user(referral['referrer_user_id'])
    if referrer and referrer.get('stripe_subscription_id'):
        try:
            stripe.Subscription.modify(referrer['stripe_subscription_id'], coupon=STRIPE_REFERRAL_COUPON_ID)
        except Exception as e:
            print(f"[Referral] Failed to apply reward coupon to referrer {referrer['id']}: {e}")
    db.mark_referral_converted(referral['id'])


def _on_subscription_created(subscription):
    """Handle new subscription."""
    customer_id = subscription.get('customer')
    status = subscription.get('status')
    print(f'[Billing] Subscription created: customer={customer_id}, status={status}')

    # trial_card_required: a no_card subject who adds a card AFTER the
    # free month is over gets an immediately-active subscription (Stripe
    # is told trial_end=0). That is money moving, and it never passes
    # through trialing → active, so the conversion stamp below would miss
    # them. Card-arm checkouts create as 'trialing' and do not stamp here.
    # Recover the user via checkout client_reference_id if this event
    # beat checkout.session.completed to stripe_customer_id linking.
    if status == 'active':
        try:
            import trial_experiment
            db = Database()
            user = _user_for_stripe_customer(
                db, customer_id, subscription.get('id'))
            if user:
                trial_experiment.record_event(db, user, 'paid_at')
        except Exception as e:
            print(f'[Billing] experiment paid_at on create skipped: {e}')


def _on_subscription_updated(subscription, previous_attributes=None):
    """Handle subscription changes.

    previous_attributes is Stripe's diff of what changed on this event. We use
    it to detect a trial converting to paid (previous status 'trialing' → new
    status 'active') and fire the Meta CAPI Subscribe (paid-convert) event.
    """
    previous_attributes = previous_attributes or {}
    customer_id = subscription.get('customer')
    status = subscription.get('status')
    sub_id = subscription.get('id')

    # Update the user's subscription status in the database
    db = Database()
    user = db.get_user_by_stripe_customer(customer_id)
    if user:
        db.update_user_billing(user['id'], stripe_subscription_id=sub_id)

    # Meta CAPI: a trial converting to paid is our paid-convert conversion.
    # Only fire when the status actually transitioned trialing → active (the
    # previous_attributes diff proves the transition, so a routine update on
    # an already-active sub does not re-fire). Dark unless the token is set;
    # never raises into the webhook.
    if previous_attributes.get('status') == 'trialing' and status == 'active':
        try:
            meta_capi.send_event(
                'Subscribe',
                event_id=f'{sub_id}:activated',
                email=(user.get('email') if user else None),
                action_source='website',
            )
        except Exception as e:
            print(f"[Billing] CAPI Subscribe skipped: {e}")

        # trial_card_required experiment: trialing -> active is the moment
        # money actually moves, i.e. paid_at — the number the whole test is
        # judged on. Once-only via the atomic claim; never raises.
        try:
            import trial_experiment
            if user:
                trial_experiment.record_event(db, user, 'paid_at')
        except Exception as e:
            print(f"[Billing] experiment paid_at stamp skipped: {e}")

    print(f'[Billing] Subscription updated: customer={customer_id}, status={status}')


def _on_subscription_cancelled(subscription):
    """Handle subscription cancellation.

    For pre-household users (no household_id): just clear their stripe_subscription_id.
    For household members: clear this member's stripe_subscription_id, then, unless
    another active member is still paid for (grandfathered or a live subscription),
    deactivate every active household member AND set households.is_active = 0.
    Partners can't keep using DailyNest after nobody in the family pays.

    Email 24 (cancellation confirmation) fires BEFORE deactivate so the
    customer still looks active to the sender. Money-protection flag default
    OFF — a no-op until flipped. Stripe's own cancellation receipt may also
    send; inventory Customer emails before flipping.
    """
    customer_id = subscription.get('customer')
    db = Database()
    user = db.get_user_by_stripe_customer(customer_id)
    if not user:
        print(f'[Billing] Subscription cancelled but no user found: customer={customer_id}')
        return

    try:
        from lifecycle import on_subscription_cancelled
        on_subscription_cancelled(db, user, subscription)
    except Exception as e:
        print(f'[Billing] lifecycle cancel email failed (non-fatal): {e}')

    # trial_card_required experiment: canceled_at, once. Never raises.
    try:
        import trial_experiment
        trial_experiment.record_event(db, user, 'canceled_at')
    except Exception as e:
        print(f'[Billing] experiment canceled_at stamp skipped: {e}')

    # Existing per-user cleanup
    db.update_user_billing(user['id'], stripe_subscription_id=None)

    # Household-aware cleanup: switch the household off only when nobody in
    # it is still paid for. Nov 3 code review, 2026-11-12: this used to
    # switch the whole family off when ANY member's subscription ended, so
    # a partner cancelling a plan they bought by mistake (the billing gate
    # used to send partners to the card page) shut off the parent who was
    # still paying, or who never pays because she is grandfathered.
    household_id = user.get('household_id')
    if household_id:
        payer = _other_paying_member(db, household_id, user['id'])
        if payer:
            print(f'[Billing] Subscription cancelled for {user["id"]} but '
                  f'household {household_id} stays on: member {payer} is '
                  f'still paid for')
        else:
            _deactivate_household(db, household_id)

    print(f'[Billing] Subscription cancelled: customer={customer_id} household={household_id or "none"}')


def _on_invoice_payment_failed(invoice):
    """Email 21 immediately, Email 23 on Stripe's last retry. Dark unless
    CRM_MONEY_PROTECTION_ENABLED is on. Never raises into the webhook."""
    customer_id = invoice.get('customer')
    db = Database()
    user = db.get_user_by_stripe_customer(customer_id) if customer_id else None
    if not user:
        print(f'[Billing] invoice.payment_failed but no user: customer={customer_id}')
        return
    try:
        from lifecycle import on_invoice_payment_failed
        on_invoice_payment_failed(db, user, invoice)
    except Exception as e:
        print(f'[Billing] lifecycle payment-failed email failed (non-fatal): {e}')


def _on_invoice_paid(invoice):
    """Clear an open payment-dunning episode so Email 22 cannot fire after
    the card recovered. Safe when the flag is off (clears a stamp only)."""
    customer_id = invoice.get('customer')
    db = Database()
    user = _user_for_stripe_customer(
        db, customer_id, invoice.get('subscription')) if customer_id else None
    if not user:
        return
    try:
        from lifecycle import on_invoice_paid
        on_invoice_paid(db, user)
    except Exception as e:
        print(f'[Billing] lifecycle invoice.paid clear failed (non-fatal): {e}')

    # trial_card_required: a real charge (amount_paid > 0) is paid_at.
    # Stripe $0 trial-start invoices must NOT count — those fire on day
    # one for the card arm and would fake a 100% stay rate.
    try:
        amount = invoice.get('amount_paid') or 0
        if int(amount) > 0:
            import trial_experiment
            trial_experiment.record_event(db, user, 'paid_at')
    except Exception as e:
        print(f'[Billing] experiment paid_at on invoice skipped: {e}')


def _other_paying_member(db, household_id: str, cancelled_user_id: str):
    """The id of another active member of this household who is still paid
    for (grandfathered, a Stripe subscription that is still live, or a
    no-card trial still running), else None.

    An unreadable member list returns None, which keeps today's behavior
    (the household is switched off): a cancellation must never be ignored
    because the database blinked.
    """
    try:
        for member in db.fetch_active_users_for_household(household_id) or []:
            if member.get('id') == cancelled_user_id:
                continue
            if member.get('grandfathered'):
                return member.get('id')
            sub_id = member.get('stripe_subscription_id')
            if sub_id and _subscription_still_live(sub_id):
                return member.get('id')
            try:
                from auth import _no_card_trial_open
                if _no_card_trial_open(member):
                    return member.get('id')
            except Exception:
                pass
    except Exception as e:
        print(f'[Billing] could not read household {household_id} members '
              f'on cancel (switching it off as before): {e}')
    return None


# A stored subscription id is not proof of payment: the update webhook
# stores the id for every status, unpaid and expired included.
_LIVE_SUBSCRIPTION_STATUSES = ('active', 'trialing', 'past_due')


def _subscription_still_live(sub_id: str) -> bool:
    """Ask Stripe whether this subscription still pays for the family.
    A Stripe error answers True (keep the family on and say so in the log):
    switching a paying family off on a network blip is the worse mistake,
    and the next subscription event asks again."""
    try:
        sub = stripe.Subscription.retrieve(sub_id)
        status = _stripe_get(sub, 'status')
        return status in _LIVE_SUBSCRIPTION_STATUSES
    except Exception as e:
        print(f'[Billing] could not read subscription {sub_id} on a '
              f'household cancel (treating it as live): {e}')
        return True


def _deactivate_household(db, household_id: str):
    """Set is_active=0 on the household row + every active member.

    Idempotent. Used by the cancel-subscription webhook. After this runs, all
    household members are blocked from using DailyNest until the primary reactivates.
    """
    # 2026-09-11: was two inline UPDATEs against a raw SQLite handle; now
    # a real method on both backends.
    db.deactivate_household_and_members(household_id)


def revert_to_individual(household_id, db=None):
    """Move a household subscription from household tier back to individual.

    Used by the admin unpair endpoint. Grandfathered tier stays grandfathered.
    For households without a Stripe subscription (trial users), just flips
    billing_tier locally — Stripe doesn't need a call.
    """
    from database import Database
    if db is None:
        db = Database()
    hh = db.fetch_household(household_id)
    if not hh or hh.get('billing_tier') == 'grandfathered':
        return

    sub_id = hh.get('stripe_subscription_id')
    if sub_id and STRIPE_PRICE_ID:
        # Mirror upgrade_to_household's cadence handling
        current_cadence = _resolve_current_cadence(sub_id)
        target_price_id = STRIPE_PRICE_ID_MONTHLY if current_cadence == 'monthly' and STRIPE_PRICE_ID_MONTHLY else STRIPE_PRICE_ID
        proration = 'create_prorations' if current_cadence == 'annual' else 'none'
        _stripe_subscription_modify(sub_id, target_price_id, proration_behavior=proration)
    _set_household_tier(db, household_id, 'individual')


def cancel_subscription_on_account_delete(db, user_id):
    """Cancel the Stripe subscription when a user self-deletes their account.

    FOUNDER INCIDENT 2026-07-15 (Deepshikha / saathiandsaath): both self-serve
    delete routes erased the user's data and revoked Google access but never
    touched Stripe, so the subscription kept charging a customer who no longer
    had an account — and with the user row gone, even the cancel webhook had
    nothing to map back to. This helper MUST run BEFORE the user row is
    deleted.

    Household rule: if the user shares a household with another ACTIVE member,
    the subscription is NOT cancelled (the remaining parent still uses and
    pays for it) — instead the founder is alerted to review the billing tier.

    Fail-open by design: account deletion is a Google-verification requirement
    and must never be blocked by a Stripe error. On any failure we alert the
    founder (via notifications.send_alert_email) with the subscription id so a
    manual cancel + refund can happen the same day.

    Returns {'cancelled': bool, 'sub_id': str|None, 'reason': str}.
    """
    result = {'cancelled': False, 'sub_id': None, 'reason': ''}
    try:
        user = db.get_user(user_id)
        if not user:
            result['reason'] = 'no user row'
            return result
        user_email = user.get('email') or ''
        hh_id = user.get('household_id')
        household = db.fetch_household(hh_id) if hh_id else None

        sub_id = None
        if household and household.get('stripe_subscription_id'):
            sub_id = household['stripe_subscription_id']
        if not sub_id:
            sub_id = user.get('stripe_subscription_id')
        result['sub_id'] = sub_id
        if not sub_id:
            result['reason'] = 'no subscription on file'
            return result

        # Paired household with another active member keeps its subscription.
        if hh_id and db.count_household_members(hh_id) > 1:
            result['reason'] = 'household has another active member'
            try:
                from notifications import send_alert_email
                send_alert_email(
                    'Account deleted in a paired household - review billing',
                    f'{user_email} deleted their account but shares household '
                    f'{hh_id} with another active member. Subscription '
                    f'{sub_id} was left running on purpose. Review whether '
                    f'the tier should drop to individual.')
            except Exception as note_e:
                print(f'[delete-cancel] paired-household alert failed: {note_e}')
            return result

        stripe.Subscription.cancel(sub_id)
        result['cancelled'] = True
        result['reason'] = 'cancelled at Stripe'
        print(f'[delete-cancel] cancelled {sub_id} for deleting user {user_email}')
        return result
    except Exception as e:
        result['reason'] = f'stripe cancel failed: {e}'
        try:
            from notifications import send_alert_email
            send_alert_email(
                'URGENT: Stripe cancel failed during account deletion',
                f'User {user_id} deleted their account but the Stripe '
                f'subscription {result.get("sub_id")} could NOT be cancelled '
                f'({e}). Cancel and refund manually in the Stripe dashboard '
                f'TODAY or they keep getting charged with no account.')
        except Exception as note_e:
            print(f'[delete-cancel] failure alert also failed: {note_e}')
        return result
