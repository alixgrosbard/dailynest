"""VIP signups: a named friend's signup never hits a coin flip or a dead promo box.

WHY THIS EXISTS (2026-09-02)

The founder handed a very important prospect a promo code (100% off, forever)
and asked for a flawless signup. Two things in the funnel would have broken
that promise, and neither is a bug in the ordinary sense:

  1. The back-to-school sale auto-applies its coupon at checkout, and Stripe
     refuses a Checkout session that carries BOTH an auto-applied coupon and
     the customer-typed-code field (`billing.create_checkout_session`). So
     while the sale is live (through 2026-09-15) there is NO box to type a
     code into. She would have been shown $49 off and told her code did
     not exist.
  2. The card-before-trial experiment assigns every new account an arm by a
     hash of its id. Half of new families skip the card screen entirely and
     do not see a checkout until day 30. A "friends" code has nowhere to
     go for a month, and she gets the "add a payment method" nag on day 26.

The fix is deliberately tiny and named: a comma-separated list of emails
(`VIP_SIGNUP_EMAILS`). A listed address

  - is never entered into the trial-card experiment (not a subject, like a
    grandfathered account), so she always meets checkout at signup; and
  - has `VIP_PROMO_CODE` (a Stripe promotion code, e.g. DAILYNEST-FRIENDS)
    applied to her checkout automatically, replacing the public sale coupon.
    If the code cannot be resolved, checkout falls back to showing the
    promo-code box so she can type it herself. She never sees the sale
    coupon: 100% forever beats $49 off, and the sale would have hidden the
    box.

Nothing here touches anyone not on the list. Unset = byte-identical.
Read at call time. Fail-open everywhere: an exception in this module must
never break a login or a checkout for anybody, VIP included.

SUNSET: delete the list entry once the friend is a customer. Keep the
mechanism as the standing "named signup gets a promo applied" drawer, or
delete it once the sale ends and the experiment is retired, whichever the
founder prefers.
"""
import os


EMAILS_ENV = 'VIP_SIGNUP_EMAILS'
PROMO_CODE_ENV = 'VIP_PROMO_CODE'


def vip_emails():
    """Lowercased, trimmed set of listed addresses. Empty when unset."""
    raw = os.environ.get(EMAILS_ENV, '') or ''
    return {e.strip().lower() for e in raw.split(',') if e.strip()}


def is_vip(email) -> bool:
    """Is this address on the VIP signup list? Case-insensitive."""
    try:
        return bool(email) and (email or '').strip().lower() in vip_emails()
    except Exception:                                  # noqa: BLE001
        return False


def vip_promo_code() -> str:
    """The Stripe promotion CODE (the human string) to auto-apply, or ''."""
    return (os.environ.get(PROMO_CODE_ENV, '') or '').strip()


def vip_promo_scope() -> str:
    """'set' when a promo code string is configured, else 'unset'. Resolved
    live by /admin/flags (enum). With the list set and this unset, VIPs
    still skip the coin flip and get the promo-code box, just no auto-apply."""
    return 'set' if vip_promo_code() else 'unset'


def vip_scope() -> str:
    """'named' when the list is set, else 'off'. Resolved live by
    /admin/flags (enum)."""
    return 'named' if vip_emails() else 'off'


def resolve_promotion_code_id(code: str):
    """Look up an ACTIVE Stripe promotion code by its human string and return
    its `promo_...` id, or None. Checkout's `discounts` takes the id, not the
    string. Never raises: a Stripe hiccup returns None and the caller falls
    back to showing the promo box."""
    code = (code or '').strip()
    if not code:
        return None
    try:
        import stripe
        found = stripe.PromotionCode.list(code=code, active=True, limit=1)
        data = getattr(found, 'data', None) or []
        if not data:
            print(f"[vip-signup] promo code {code!r} not found or inactive")
            return None
        return data[0].id
    except Exception as e:                             # noqa: BLE001
        print(f"[vip-signup] promo code lookup failed for {code!r}: {e}")
        return None
