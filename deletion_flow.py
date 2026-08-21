"""Account-deletion retention flow — flag + real retention coupon.

Adds two screens (reason picker + free-year offer) in FRONT of the existing
permanent-deletion confirmation. LIVE by default as of 2026-07-18: the flow is
ON unless DELETION_FLOW_ENABLED is an explicit off value ('0'/'false'/'no'/
'off'). The wipe code path itself is never touched by this module — the flow
only routes users into the unchanged final confirmation.

apply_retention_coupon grants a real free year: it applies a one-time 100%-off
Stripe coupon to a sub-holder's subscription, or extends a trial user's
trial_ends_at by 365 days, and fails soft (never deletes, always alerts the
founder to grant by hand) if Stripe hiccups.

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

# Same labels the /account/delete-flow template shows. The emailed
# unsubscribe cancel ladder uses this dict so the two surveys cannot drift.
DELETION_REASON_LABELS = {
    'too_expensive': 'Too expensive',
    'missing_feature': 'Missing something I need',
    'not_using_enough': "Wasn't using it enough",
    'found_alternative': 'Found something that works better',
    'kids_dont_need': "My kids don't need this anymore",
    'something_broke': "Something didn't work right",
    'other': 'Other',
}

# Reasons that skip Step 2 (the retention offer) and go straight to Step 3.
_SKIP_OFFER_REASONS = frozenset({'kids_dont_need'})


def deletion_flow_enabled() -> bool:
    """Kill switch for the reason-picker + retention-offer deletion flow.

    LIVE by default now that the retention coupon is real (2026-07-18). Uses the
    house kill-switch idiom: unset — or anything that isn't an explicit off
    value — means ON; only '0'/'false'/'no'/'off' turns it off. Read at call
    time so a Render env-var flip takes effect on the next request, no redeploy
    needed. Same pattern as the other house kill switches."""
    v = (os.environ.get('DELETION_FLOW_ENABLED') or '').strip().lower()
    return v not in ('0', 'false', 'no', 'off')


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


def retention_already_granted(db, user_id: str) -> bool:
    """True once a free year actually landed for this user.

    A failed attempt (coupon_applied false) does not count — we still owe
    them the year, so a retry should run. Lookup failures fail open to
    False so a logging hiccup cannot swallow the grant.
    """
    if db is None or not user_id:
        return False
    try:
        import json as _json
        with db._connection() as conn:
            rows = conn.execute(
                "SELECT detail FROM digest_quality_events "
                "WHERE user_id = ? AND kind = 'retention_offer_accepted'",
                (user_id,),
            ).fetchall()
        for row in rows:
            raw = row[0]
            try:
                detail = _json.loads(raw or '{}')
            except (TypeError, ValueError):
                continue
            if detail.get('coupon_applied') is True:
                return True
    except Exception:
        return False
    return False


def apply_retention_coupon(user_id: str, db=None) -> None:
    """Keep the customer: grant a real free year, never delete the account.

    Two paths, resolved the same way billing.cancel_subscription_on_account_delete
    resolves a subscription (household's stripe_subscription_id first, then the
    user's own):

      - Sub-holder: apply the CADENCE-AWARE 100%-off retention coupon via
        stripe.Subscription.modify — annual subs get a duration='once' coupon
        (next annual invoice $0), monthly subs get a repeating 12-month coupon
        (next 12 monthly invoices $0). Either way: a real free year.
      - No subscription (trial/expired user): a free year means a year of
        trial, so extend users.trial_ends_at by 365 days from
        max(now, current trial_ends_at).

    Stale-sub fall-through: a fully-churned household can still carry a dead
    stripe_subscription_id (the cancel webhook clears the user's but not the
    household's). Subscription.modify on a canceled sub raises
    InvalidRequestError — that's a predictable class, not a hiccup, so we fall
    through to the trial-extension path instead of alerting the founder.

    The outcome (which path, sub id or new trial date, coupon_applied) is logged
    to digest_quality_events kind='retention_offer_accepted'.

    Replay-safe: a second call for a user who already has a successful grant
    is a no-op. A refresh of the stay page must not stack another 365 days
    onto a trial, and must not re-apply the Stripe coupon.

    Fail-soft is the whole point: the customer was already promised a free year
    on screen. On ANY Stripe/DB error we do NOT delete the account, still let the
    caller flash success, and fire a founder alert so Alix can apply the free
    year manually the same day. The promise is kept either by the API or by hand.
    """
    if db is None:
        return
    if retention_already_granted(db, user_id):
        print(f'[deletion-flow] retention already granted u={user_id}; skip')
        return

    import json as _json
    from datetime import datetime, timedelta

    detail = {'coupon_applied': False}
    try:
        import billing
        user = db.get_user(user_id) or {}
        user_email = user.get('email') or ''
        hh_id = user.get('household_id')
        household = db.fetch_household(hh_id) if hh_id else None

        sub_id = None
        if household and household.get('stripe_subscription_id'):
            sub_id = household['stripe_subscription_id']
        if not sub_id:
            sub_id = user.get('stripe_subscription_id')

        def _extend_trial(path='trial_extension', note=None):
            # A free year for a non-subscriber means a year of trial: extend
            # users.trial_ends_at by 365 days from max(now, current).
            raw = user.get('trial_ends_at')
            now = datetime.now()  # matches auth.py's trial_ends_at grant convention
            current = None
            if raw:
                try:
                    current = datetime.fromisoformat(raw) if isinstance(raw, str) else raw
                except (ValueError, TypeError):
                    current = None
            base = max(now, current) if current else now
            new_end = base + timedelta(days=365)
            db.update_user_billing(user_id, trial_ends_at=new_end.isoformat())
            d = {'coupon_applied': True, 'path': path,
                 'trial_ends_at': new_end.isoformat()}
            if note:
                d['note'] = note
            return d

        if sub_id:
            # Cadence-aware: 'once' zeroes ONE invoice (a year on annual, only
            # a MONTH on monthly), so monthly subs get the repeating-12 coupon.
            cadence = billing._resolve_current_cadence(sub_id)
            coupon_id = billing.ensure_retention_coupon(cadence)
            try:
                billing.stripe.Subscription.modify(sub_id, coupon=coupon_id)
                detail = {'coupon_applied': True, 'path': 'subscription',
                          'cadence': cadence, 'sub_id': sub_id,
                          'coupon_id': coupon_id}
            except billing.stripe.error.InvalidRequestError as e:
                # Dead/canceled sub id (churned household rows keep theirs) —
                # predictable, not a hiccup: grant the year as a trial
                # extension instead of paging the founder.
                detail = _extend_trial(
                    path='trial_extension_stale_sub',
                    note=f'sub {sub_id} rejected coupon: {e}')
        else:
            detail = _extend_trial()
    except Exception as e:                            # noqa: BLE001 — fail-soft
        # NEVER let a Stripe/DB hiccup delete the account or drop the promise.
        # Alert the founder so the free year is granted by hand today.
        detail = {'coupon_applied': False, 'error': str(e)}
        try:
            from notifications import send_alert_email
            send_alert_email(
                'URGENT: retention coupon failed to apply',
                f'User {user_id} accepted the free-year retention offer but the '
                f'coupon/trial-extension could NOT be applied ({e}). The account '
                f'was NOT deleted and the customer was told their free year is on '
                f'us. Apply it manually in Stripe (coupon '
                f'{getattr(__import__("billing"), "RETENTION_COUPON_ID", "dailynest-retention-free-year")}) '
                f'or extend their trial TODAY — the promise must be kept.')
        except Exception as note_e:
            print(f"[deletion-flow] retention failure alert also failed: {note_e}")

    # Log the outcome either way (success or failure). Fail-soft on the log too.
    try:
        db.log_quality_event(
            user_id=user_id,
            kind='retention_offer_accepted',
            detail=_json.dumps(detail),
            severity='info')
    except Exception as e:                            # noqa: BLE001 — fail-soft
        print(f"[deletion-flow] retention-accept log skipped (non-fatal): {e}")
