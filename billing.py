"""
DailyNest Billing Module (Stripe Integration)

Handles checkout sessions, subscription management, trial tracking,
and webhook processing for the DailyNest subscription.

Plan: $240/year with 14-day free trial.
"""

import os
import stripe
from datetime import datetime, timedelta
from database import Database


STRIPE_SECRET_KEY = os.environ.get('STRIPE_SECRET_KEY', '')
STRIPE_PRICE_ID = os.environ.get('STRIPE_PRICE_ID', '')                  # annual default
STRIPE_PRICE_ID_MONTHLY = os.environ.get('STRIPE_PRICE_ID_MONTHLY', '')  # monthly opt-in
STRIPE_WEBHOOK_SECRET = os.environ.get('STRIPE_WEBHOOK_SECRET', '')

stripe.api_key = STRIPE_SECRET_KEY


def upgrade_to_household(household_id):
    """Phase 4 (Task 4.2) wires this to Stripe. v1 stub is a no-op + log so
    the pairing flow (Task 3.4) can complete end-to-end without breaking."""
    import logging
    logging.info(
        "upgrade_to_household stub called household=%s — Stripe wiring lands in Task 4.2",
        household_id,
    )


def _resolve_price_id(plan: str = None) -> str:
    """Pick the Stripe Price ID based on the plan choice.

    plan='monthly' → STRIPE_PRICE_ID_MONTHLY (if set).
    Anything else (None, 'annual', empty, missing env var) → STRIPE_PRICE_ID.
    Falls back to the annual price when monthly is requested but not configured,
    so a misconfigured env var doesn't 500 the checkout flow.
    """
    if (plan or '').strip().lower() == 'monthly' and STRIPE_PRICE_ID_MONTHLY:
        return STRIPE_PRICE_ID_MONTHLY
    return STRIPE_PRICE_ID


def create_checkout_session(user_id: str, user_email: str, base_url: str,
                            plan: str = None, cohort: str = None) -> str:
    """
    Create a Stripe Checkout session for the DailyNest subscription.
    `plan` accepts 'annual' (default) or 'monthly' to pick the price ID.
    `cohort` is the marketing cohort flag (e.g. 'mothersday_2026'); if set
    to a recognized value, the trial period is extended.
    Returns the checkout URL to redirect the user to.
    """
    price_id = _resolve_price_id(plan)
    # Cohort-aware trial length. Mother's Day cohort gets 30 days; default 14.
    trial_days = 30 if cohort == 'mothersday_2026' else 14
    session = stripe.checkout.Session.create(
        mode='subscription',
        line_items=[{
            'price': price_id,
            'quantity': 1,
        }],
        subscription_data={
            'trial_period_days': trial_days,
            'metadata': {'signup_cohort': cohort or ''},
        },
        allow_promotion_codes=True,
        # Card required up front. Stripe still honors the 14-day trial period
        # set above, so users aren't charged until day 14, but the card has
        # to be on file before the trial starts.
        payment_method_collection='always',
        client_reference_id=str(user_id),
        customer_email=user_email,
        success_url=f'{base_url}billing/success?session_id={{CHECKOUT_SESSION_ID}}',
        # If the user bails on Checkout, route them to the "complete your
        # setup" page rather than letting them slip into the dashboard.
        cancel_url=f'{base_url}billing/setup-required',
    )
    return session.url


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
            'plan': 'DailyNest (Free — Early Supporter)',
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
        return out
    except Exception:
        return {'status': 'error', 'plan': None, 'customer_id': stripe_customer_id}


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
        _on_subscription_updated(data)
    elif event_type == 'customer.subscription.deleted':
        _on_subscription_cancelled(data)

    # Record the event after processing so a crash mid-handler retries
    # cleanly on the next delivery.
    if event_id:
        try:
            _db.mark_stripe_event_processed(event_id, event_type)
        except Exception as e:
            print(f"[Billing] Could not record event {event_id}: {e}")

    return {'status': 'ok'}, 200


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


def _on_subscription_created(subscription):
    """Handle new subscription."""
    customer_id = subscription.get('customer')
    status = subscription.get('status')
    print(f'[Billing] Subscription created: customer={customer_id}, status={status}')


def _on_subscription_updated(subscription):
    """Handle subscription changes."""
    customer_id = subscription.get('customer')
    status = subscription.get('status')
    sub_id = subscription.get('id')

    # Update the user's subscription status in the database
    db = Database()
    user = db.get_user_by_stripe_customer(customer_id)
    if user:
        db.update_user_billing(user['id'], stripe_subscription_id=sub_id)
    print(f'[Billing] Subscription updated: customer={customer_id}, status={status}')


def _on_subscription_cancelled(subscription):
    """Handle subscription cancellation."""
    customer_id = subscription.get('customer')
    db = Database()
    user = db.get_user_by_stripe_customer(customer_id)
    if user:
        db.update_user_billing(user['id'], stripe_subscription_id=None)
    print(f'[Billing] Subscription cancelled: customer={customer_id}')
