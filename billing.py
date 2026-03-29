# =========================================================================
# DailyNest Billing Module (Stripe Integration)
# =========================================================================
#
# STATUS: Scaffolded, not yet active. The app is free during beta.
#
# TO ACTIVATE:
#
# 1. Create a Stripe account and set up a subscription product:
#    - Go to Stripe Dashboard > Products > Add product
#    - Create a recurring price (e.g. $5/month)
#    - Copy the Price ID (starts with price_)
#
# 2. Set environment variables:
#    STRIPE_SECRET_KEY    - Your Stripe secret key (sk_live_... or sk_test_...)
#    STRIPE_PRICE_ID      - The Price ID from step 1
#    STRIPE_WEBHOOK_SECRET - Webhook signing secret (whsec_...), from
#                            Stripe Dashboard > Developers > Webhooks
#
# 3. Add routes to web_server.py:
#
#    from billing import create_checkout_session, handle_webhook
#
#    @app.route('/billing/checkout', methods=['POST'])
#    @login_required
#    def checkout():
#        user_id = session['user_id']
#        url = create_checkout_session(user_id, request.host_url)
#        return redirect(url)
#
#    @app.route('/billing/webhook', methods=['POST'])
#    def stripe_webhook():
#        payload = request.get_data(as_text=True)
#        sig_header = request.headers.get('Stripe-Signature')
#        return handle_webhook(payload, sig_header)
#
# 4. Register the webhook endpoint in Stripe Dashboard:
#    URL: https://your-domain.com/billing/webhook
#    Events: customer.subscription.created,
#            customer.subscription.updated,
#            customer.subscription.deleted
#
# =========================================================================

import os
import stripe


STRIPE_SECRET_KEY = os.environ.get('STRIPE_SECRET_KEY', '')
STRIPE_PRICE_ID = os.environ.get('STRIPE_PRICE_ID', '')
STRIPE_WEBHOOK_SECRET = os.environ.get('STRIPE_WEBHOOK_SECRET', '')

stripe.api_key = STRIPE_SECRET_KEY


def create_checkout_session(user_id, base_url):
    """
    Create a Stripe Checkout session for a subscription.

    Args:
        user_id: The DailyNest user ID (stored as client_reference_id for later lookup).
        base_url: The app's base URL, used to build success/cancel redirect URLs.

    Returns:
        The checkout session URL to redirect the user to.
    """
    session = stripe.checkout.Session.create(
        mode='subscription',
        line_items=[{
            'price': STRIPE_PRICE_ID,
            'quantity': 1,
        }],
        client_reference_id=str(user_id),
        success_url=f'{base_url}dashboard?billing=success',
        cancel_url=f'{base_url}dashboard?billing=cancelled',
    )
    return session.url


def handle_webhook(payload, sig_header):
    """
    Verify and process a Stripe webhook event.

    Args:
        payload: The raw request body as a string.
        sig_header: The Stripe-Signature header value.

    Returns:
        A tuple of (response_body, status_code).
    """
    try:
        event = stripe.Webhook.construct_event(
            payload, sig_header, STRIPE_WEBHOOK_SECRET
        )
    except ValueError:
        return {'error': 'Invalid payload'}, 400
    except stripe.error.SignatureVerificationError:
        return {'error': 'Invalid signature'}, 400

    event_type = event['type']
    subscription = event['data']['object']

    if event_type == 'customer.subscription.created':
        _on_subscription_created(subscription)
    elif event_type == 'customer.subscription.updated':
        _on_subscription_updated(subscription)
    elif event_type == 'customer.subscription.deleted':
        _on_subscription_cancelled(subscription)

    return {'status': 'ok'}, 200


def _on_subscription_created(subscription):
    """Handle a new subscription. Wire up to your database here."""
    customer_id = subscription.get('customer')
    status = subscription.get('status')
    print(f'[billing] Subscription created: customer={customer_id}, status={status}')


def _on_subscription_updated(subscription):
    """Handle subscription changes (plan swap, payment method update, etc.)."""
    customer_id = subscription.get('customer')
    status = subscription.get('status')
    print(f'[billing] Subscription updated: customer={customer_id}, status={status}')


def _on_subscription_cancelled(subscription):
    """Handle subscription cancellation."""
    customer_id = subscription.get('customer')
    print(f'[billing] Subscription cancelled: customer={customer_id}')
