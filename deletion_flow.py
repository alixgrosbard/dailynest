"""Account-deletion retention flow — flag + retention-coupon stub.

Adds two screens (reason picker + free-year offer) in FRONT of the existing
permanent-deletion confirmation. Dark by default: with DELETION_FLOW_ENABLED
unset/false, the two delete routes behave EXACTLY as they do today (a single
confirm click straight to the wipe). The wipe code path itself is never
touched by this module — the flow only routes users into the unchanged final
confirmation.

House idiom: the flag is read at call time (via deletion_flow_enabled()) so a
Render env-var flip takes effect on the next request, no redeploy needed. Same
pattern as referral_codes.referral_flow_enabled and membership_org_filter.
"""

import os

# The seven reason values shown on Step 1, in mock order. The last, 'other',
# carries an optional free-text note. 'kids_dont_need' skips the retention
# offer (Step 2) — a free year isn't the right save when the kids aged out.
DELETION_REASONS = (
    'too_expensive',
    'missing_feature',
    'not_using_enough',
    'found_alternative',
    'kids_dont_need',
    'something_broke',
    'other',
)

# Reasons that skip Step 2 (the retention offer) and go straight to Step 3.
_SKIP_OFFER_REASONS = frozenset({'kids_dont_need'})


def deletion_flow_enabled() -> bool:
    """Kill switch for the reason-picker + retention-offer deletion flow.
    Dark by default. When false, both /account/delete and
    /settings/delete-account behave exactly as they do today (single confirm →
    wipe). Flip DELETION_FLOW_ENABLED=1 in Render once the advisor hub has
    created the real retention coupon and Alix says go."""
    v = (os.environ.get('DELETION_FLOW_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def offer_step_applies(reason: str, was_skipped: bool, is_partner: bool) -> bool:
    """Whether Step 2 (the free-year retention offer) should be shown.

    Skipped entirely when:
      - Step 1 was skipped (no reason captured), OR
      - the reason is 'my kids don't need this anymore' (offer won't land), OR
      - the deleting user is a household PARTNER (they don't own billing, so a
        free-year coupon is meaningless to them — judgment call, see report).
    In all three cases the flow goes straight to Step 3.
    """
    if was_skipped:
        return False
    if is_partner:
        return False
    if (reason or '') in _SKIP_OFFER_REASONS:
        return False
    return True


def apply_retention_coupon(user_id: str, db=None) -> None:
    """STUB — advisor-hub sign-off required before this touches real Stripe.

    Intended behavior once live: apply a one-time, full-year (duration=once,
    100%-off) Stripe coupon to this user's subscription via
    stripe.Subscription.modify(sub_id, coupon=STRIPE_RETENTION_COUPON_ID), so
    the account is retained (never deleted) and the user is returned to the
    dashboard with a "welcome back" banner.

    Right now it does NOT call Stripe. The real coupon is a live billing
    object with terms (exact discount, duration) that need a human decision —
    the advisor hub must create it and wire the price/coupon id here before
    DELETION_FLOW_ENABLED is flipped on. Until then we only log the INTENT so
    the acceptance is observable in digest_quality_events.
    """
    if db is None:
        return
    try:
        import json as _json
        db.log_quality_event(
            user_id=user_id,
            kind='retention_offer_accepted',
            detail=_json.dumps({'coupon_applied': False,
                                'note': 'stub — real Stripe coupon pending advisor-hub sign-off'}),
            severity='info')
    except Exception as e:                            # noqa: BLE001 — fail-soft
        print(f"[deletion-flow] retention-accept log skipped (non-fatal): {e}")
