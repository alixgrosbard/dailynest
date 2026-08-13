"""Money-protection lifecycle emails (CRM spec 2026-08-12, Emails 7–9, 14–15, 21–24).

Default OFF behind CRM_MONEY_PROTECTION_ENABLED. Nurture stays paused
(CRM_EMAILS_PAUSED). When this flag is on:

- Gmail reconnect is exactly 3 emails per disconnect episode, then stop.
  A later reconnect + new disconnect starts a new episode.
- Billing/trial notices still send during a Gmail disconnect (reconnect is
  account/service; a charge tomorrow is still her problem). Onboarding and
  retention stay suppressed while disconnected — those senders are not in
  this module.
- Trial Email 14 (7 days out) only if there is no payment method.
- Trial Email 15 (1 day out) only if a payment method is on file and we can
  state the real amount.
- Failed-card and cancel emails fire from Stripe webhooks + an hourly sweep.

Sunset: retire the flag (make this the only path, delete the one-email
reconnect send) once ON two clean weeks with no duplicate sends and a
recorded Stripe-dunning ownership decision.
"""

from __future__ import annotations

import html
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

TEMPLATE_VERSION = '2026-08-12'

RECONNECT_URL = 'https://dailynest.io/auth/google?force_consent=1'
ADD_PAYMENT_URL = 'https://dailynest.io/billing/setup-required'
MANAGE_MEMBERSHIP_URL = 'https://dailynest.io/settings/account'
CANCEL_WHY_URL = 'https://dailynest.io/settings/account?why=1'

# Email 8 is 2 days after Email 7. Email 9 is 5 days after Email 8.
RECONNECT_2_DELAY = timedelta(days=2)
RECONNECT_3_DELAY = timedelta(days=5)
PAYMENT_2_DELAY = timedelta(days=3)

TRIAL_NO_CARD_LEAD_DAYS = 7
TRIAL_CARD_LEAD_DAYS = 1


def money_protection_enabled() -> bool:
    """Default OFF, read at call time. Rollback = unset."""
    try:
        return (os.environ.get('CRM_MONEY_PROTECTION_ENABLED') or '').strip().lower() in (
            '1', 'true', 'yes', 'on')
    except Exception:
        return False


def _first_name(user: dict) -> str:
    raw = (user.get('display_name') or '').strip()
    return raw.split()[0] if raw else 'there'


def _parse_dt(value) -> Optional[datetime]:
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace('Z', ''))
    except Exception:
        return None


def _now() -> datetime:
    return datetime.utcnow()


# ---------------------------------------------------------------------------
# Send log (idempotency)
# ---------------------------------------------------------------------------

def already_sent(db, user_id: str, campaign: str, step: str,
                 episode_id: str) -> bool:
    """True only after a successful send. Failed/claimed rows retry."""
    return bool(db.lifecycle_send_exists(user_id, campaign, step, episode_id))


def last_sent_at(db, user_id: str, campaign: str, step: str,
                 episode_id: str) -> Optional[datetime]:
    row = db.get_lifecycle_send(user_id, campaign, step, episode_id)
    if not row or (row.get('send_status') or '') != 'sent':
        return None
    return _parse_dt(row.get('created_at'))


def record_send(db, user: dict, campaign: str, step: str, *,
                episode_id: str, trigger: str, send_status: str,
                provider_message_id: str = None,
                suppression_reason: str = None,
                eligibility: str = None,
                created_at: str = None) -> bool:
    """Insert one lifecycle_sends row. Returns False if the unique key
    already exists (duplicate job / retry) — caller must not send again."""
    return db.insert_lifecycle_send(
        id=str(uuid.uuid4()),
        user_id=user['id'],
        household_id=user.get('household_id'),
        campaign=campaign,
        step=step,
        trigger=trigger,
        template_version=TEMPLATE_VERSION,
        eligibility=eligibility or send_status,
        suppression_reason=suppression_reason,
        send_status=send_status,
        provider_message_id=provider_message_id,
        episode_id=episode_id or '',
        created_at=created_at,
    )


def _send_lifecycle(db, user: dict, campaign: str, step: str, *,
                    episode_id: str, trigger: str, subject: str,
                    html_body: str, text_body: str,
                    sender: Callable = None,
                    now: datetime = None) -> str:
    """Claim the unique row, send, stamp provider id. Duplicate claims skip."""
    created = (now or _now()).isoformat()
    if not record_send(db, user, campaign, step, episode_id=episode_id,
                       trigger=trigger, send_status='claimed',
                       eligibility='eligible', created_at=created):
        return 'duplicate'
    sender = sender or _resend_send
    try:
        result = sender(
            to=user['email'],
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            extra_headers={
                'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
                'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
            },
            idempotency_key=f"lc:{user['id']}:{campaign}:{step}:{episode_id}",
        )
        provider_id = None
        if isinstance(result, dict):
            provider_id = result.get('id')
        db.update_lifecycle_send_status(
            user['id'], campaign, step, episode_id or '',
            send_status='sent', provider_message_id=provider_id)
        return 'sent'
    except Exception as e:
        print(f"[Lifecycle] send failed {campaign}/{step} "
              f"{user.get('email')}: {e}")
        db.update_lifecycle_send_status(
            user['id'], campaign, step, episode_id or '',
            send_status='failed')
        return 'send_failed'


def _resend_send(**kwargs):
    from email_service import send_email
    return send_email(**kwargs)


# ---------------------------------------------------------------------------
# Copy + branded shell (approved 2026-08-12; button labels corrected 2026-08-13)
# ---------------------------------------------------------------------------

def _shell_html(first_name: str, paragraphs: list, cta_label: str,
                cta_url: str) -> str:
    safe = html.escape(first_name or 'there')
    body = ''.join(
        f'<p style="font-family:\'Fraunces\',Georgia,serif;font-size:17px;'
        f'line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;">'
        f'{p}</p>' for p in paragraphs)
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>DailyNest</title>
</head>
<body style="margin:0;padding:0;background:#FDF8F3;font-family:Nunito,-apple-system,sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#FDF8F3;">
  <tr><td align="center" style="padding:40px 16px;">
    <table role="presentation" width="560" cellpadding="0" cellspacing="0" style="width:560px;max-width:100%;">
      <tr><td style="padding:0 28px;">
        <div style="margin:0 0 32px 0;">
          <img src="https://dailynest.io/static/brand/logo-horizontal-336.png" alt="DailyNest"
               width="168" height="44" style="display:block;width:168px;height:auto;" />
        </div>
        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;">
          Hi {safe},
        </p>
        {body}
        <div style="margin:8px 0 26px 0;">
          <a href="{html.escape(cta_url, quote=True)}" style="display:inline-block;background:#4A7AE5;color:white;font-family:Nunito,sans-serif;font-size:14px;font-weight:700;padding:13px 28px;border-radius:100px;text-decoration:none;">
            {html.escape(cta_label)}
          </a>
        </div>
        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;">
          The DailyNest team
        </p>
      </td></tr>
    </table>
  </td></tr>
</table>
</body></html>"""


def _shell_text(first_name: str, paragraphs: list, cta_label: str,
                cta_url: str) -> str:
    body = '\n\n'.join(paragraphs)
    return (
        f"Hi {first_name or 'there'},\n\n"
        f"{body}\n\n"
        f"{cta_label}: {cta_url}\n\n"
        "The DailyNest team\n"
    )


def build_reconnect_email(step: int, first_name: str, inbox_email: str) -> dict:
    inbox = inbox_email or 'your Gmail'
    if step == 1:
        paras = [
            f"DailyNest can no longer access {html.escape(inbox)}, so new email from that inbox isn’t being included.",
            "Reconnect Gmail to restore coverage.",
            "It should only take a minute.",
        ]
        text = [
            f"DailyNest can no longer access {inbox}, so new email from that inbox isn't being included.",
            "Reconnect Gmail to restore coverage.",
            "It should only take a minute.",
        ]
        subject = 'DailyNest needs your Gmail reconnected'
    elif step == 2:
        paras = [
            f"A quick reminder that DailyNest still can’t access {html.escape(inbox)}.",
            "Until it’s reconnected, information arriving in that inbox won’t be available to DailyNest.",
        ]
        text = [
            f"A quick reminder that DailyNest still can't access {inbox}.",
            "Until it's reconnected, information arriving in that inbox won't be available to DailyNest.",
        ]
        subject = 'Your Gmail is still disconnected from DailyNest'
    elif step == 3:
        paras = [
            f"One last reminder: {html.escape(inbox)} is still disconnected from DailyNest.",
            "We won’t keep emailing you about it.",
            "Whenever you’re ready, reconnect Gmail and DailyNest can start using new school and activity email from that inbox again.",
        ]
        text = [
            f"One last reminder: {inbox} is still disconnected from DailyNest.",
            "We won't keep emailing you about it.",
            "Whenever you're ready, reconnect Gmail and DailyNest can start using new school and activity email from that inbox again.",
        ]
        subject = 'Last reminder to reconnect DailyNest'
    else:
        raise ValueError(f'bad reconnect step {step}')
    return {
        'subject': subject,
        'html_body': _shell_html(first_name, paras, 'Reconnect Gmail', RECONNECT_URL),
        'text_body': _shell_text(first_name, text, 'Reconnect Gmail', RECONNECT_URL),
    }


def build_trial_no_card_email(first_name: str, trial_end_date: str,
                              billing_amount: str, billing_period: str,
                              charge_date: str) -> dict:
    paras = [
        f"A billing heads-up:",
        f"Your DailyNest free trial ends on {html.escape(trial_end_date)}.",
        (f"If you’d like to keep DailyNest after the trial, add a payment "
         f"method before then. Your membership is {html.escape(billing_amount)} "
         f"for {html.escape(billing_period)}, with the first charge on "
         f"{html.escape(charge_date)}."),
        "If you don’t want to continue, no action is needed.",
        "Your trial will end and you won’t be charged.",
    ]
    text = [
        "A billing heads-up:",
        f"Your DailyNest free trial ends on {trial_end_date}.",
        (f"If you'd like to keep DailyNest after the trial, add a payment "
         f"method before then. Your membership is {billing_amount} for "
         f"{billing_period}, with the first charge on {charge_date}."),
        "If you don't want to continue, no action is needed.",
        "Your trial will end and you won't be charged.",
    ]
    return {
        'subject': 'Add a payment method to keep DailyNest',
        'html_body': _shell_html(first_name, paras, 'Add payment method', ADD_PAYMENT_URL),
        'text_body': _shell_text(first_name, text, 'Add payment method', ADD_PAYMENT_URL),
    }


def build_trial_card_email(first_name: str, billing_amount: str,
                           charge_date: str, billing_period: str) -> dict:
    paras = [
        "Your DailyNest free trial ends tomorrow.",
        f"Amount: {html.escape(billing_amount)}<br>Charge date: {html.escape(charge_date)}<br>Membership: {html.escape(billing_period)}",
        "No action is needed to continue.",
        "You can manage or cancel your membership online anytime before the charge.",
    ]
    text = [
        "Your DailyNest free trial ends tomorrow.",
        f"Amount: {billing_amount}\nCharge date: {charge_date}\nMembership: {billing_period}",
        "No action is needed to continue.",
        "You can manage or cancel your membership online anytime before the charge.",
    ]
    return {
        'subject': 'Your DailyNest membership starts tomorrow',
        'html_body': _shell_html(first_name, paras, 'Manage membership', MANAGE_MEMBERSHIP_URL),
        'text_body': _shell_text(first_name, text, 'Manage membership', MANAGE_MEMBERSHIP_URL),
    }


def build_payment_failed_email(step: int, first_name: str,
                               service_end_date: str = '') -> dict:
    if step == 1:
        paras = [
            "We weren’t able to process the payment for your DailyNest membership.",
            "Update your payment method to keep your account active.",
        ]
        text = [
            "We weren't able to process the payment for your DailyNest membership.",
            "Update your payment method to keep your account active.",
        ]
        subject = "We couldn’t renew your DailyNest membership"
        cta = 'Update payment'
    elif step == 2:
        paras = [
            "We still haven’t been able to process payment for DailyNest.",
            "Update your payment method to avoid an interruption to your membership.",
        ]
        text = [
            "We still haven't been able to process payment for DailyNest.",
            "Update your payment method to avoid an interruption to your membership.",
        ]
        subject = 'Please update your DailyNest payment method'
        cta = 'Update payment'
    else:
        end = service_end_date or 'the end of this billing period'
        paras = [
            "We still haven’t been able to process your DailyNest payment.",
            f"If payment isn’t updated by {html.escape(end)}, your membership will end.",
        ]
        text = [
            "We still haven't been able to process your DailyNest payment.",
            f"If payment isn't updated by {end}, your membership will end.",
        ]
        subject = 'Your DailyNest membership needs attention'
        cta = 'Update payment'
    return {
        'subject': subject,
        'html_body': _shell_html(first_name, paras, cta, MANAGE_MEMBERSHIP_URL),
        'text_body': _shell_text(first_name, text, cta, MANAGE_MEMBERSHIP_URL),
    }


def build_cancellation_email(first_name: str, access_end_date: str) -> dict:
    end = access_end_date or 'the end of your current period'
    paras = [
        "Your DailyNest membership has been canceled.",
        f"You’ll continue to have access through {html.escape(end)}.",
        "After that, DailyNest will stop processing new information for your account.",
        "If you’re willing, we’d love to know why you canceled. One question, no survey maze.",
        "Thanks for giving DailyNest a try.",
    ]
    text = [
        "Your DailyNest membership has been canceled.",
        f"You'll continue to have access through {end}.",
        "After that, DailyNest will stop processing new information for your account.",
        "If you're willing, we'd love to know why you canceled. One question, no survey maze.",
        "Thanks for giving DailyNest a try.",
    ]
    return {
        'subject': 'Your DailyNest membership has been canceled',
        'html_body': _shell_html(first_name, paras, 'Tell us why', CANCEL_WHY_URL),
        'text_body': _shell_text(first_name, text, 'Tell us why', CANCEL_WHY_URL),
    }


# ---------------------------------------------------------------------------
# Processors
# ---------------------------------------------------------------------------

def _inactive(user: dict) -> bool:
    return user.get('is_active') in (0, False, '0')


def next_reconnect_step(db, user: dict, now: datetime = None) -> Optional[int]:
    """Which reconnect email (1/2/3) is due, or None if the episode is done
    or waiting on a delay."""
    now = now or _now()
    episode = (user.get('reconnect_episode_id') or '').strip()
    if not episode:
        return 1
    uid = user['id']
    sent1 = last_sent_at(db, uid, 'reconnect', 'reconnect_1', episode)
    sent2 = last_sent_at(db, uid, 'reconnect', 'reconnect_2', episode)
    sent3 = last_sent_at(db, uid, 'reconnect', 'reconnect_3', episode)
    if sent3:
        return None
    if sent2:
        return 3 if (now - sent2) >= RECONNECT_3_DELAY else None
    if sent1:
        return 2 if (now - sent1) >= RECONNECT_2_DELAY else None
    return 1


def send_reconnect_for_user(db, user: dict, now: datetime = None,
                            sender=None) -> str:
    """Send the next due reconnect email for one paused user, or skip."""
    if not user or _inactive(user):
        return 'skip_inactive'
    if not user.get('reauth_required_at'):
        return 'skip_not_paused'
    episode = (user.get('reconnect_episode_id') or '').strip()
    if not episode:
        episode = db.ensure_reconnect_episode(user['id'])
        user['reconnect_episode_id'] = episode
    step = next_reconnect_step(db, user, now=now)
    if step is None:
        return 'waiting_or_done'
    built = build_reconnect_email(step, _first_name(user), user.get('email') or '')
    outcome = _send_lifecycle(
        db, user, 'reconnect', f'reconnect_{step}',
        episode_id=episode, trigger='gmail_disconnected',
        subject=built['subject'], html_body=built['html_body'],
        text_body=built['text_body'], sender=sender, now=now)
    if outcome == 'sent' and step == 1:
        try:
            db.mark_reauth_email_sent(user['id'])
        except Exception:
            pass
    return outcome


def process_reconnect_sequence(db, now: datetime = None, sender=None) -> dict:
    """Hourly: send the next due reconnect email for each paused user."""
    counts = {}
    now = now or _now()
    try:
        users = db.get_reauth_paused_users()
    except Exception as e:
        print(f"[Lifecycle] reconnect query failed: {e}")
        return {'error': str(e)}
    for user in users:
        outcome = send_reconnect_for_user(db, user, now=now, sender=sender)
        counts[outcome] = counts.get(outcome, 0) + 1
    if counts:
        print(f"[Lifecycle] reconnect {counts}")
    return counts


def _has_payment_method(user: dict) -> bool:
    return bool((user.get('stripe_subscription_id') or '').strip())


def process_trial_conversion_emails(db, now: datetime = None, sender=None,
                                    price_terms: dict = None) -> dict:
    """Email 14 (7d, no card) and Email 15 (1d, card on file). Billing
    still sends if Gmail is disconnected."""
    from email_service import trial_end_label

    counts = {}
    now = now or datetime.now()

    def _tally(key):
        counts[key] = counts.get(key, 0) + 1

    # Email 14 — no payment method, 7 days out.
    try:
        no_card = db.get_trial_ending_eligible_users(
            lead_days=TRIAL_NO_CARD_LEAD_DAYS, now=now)
    except Exception as e:
        print(f"[Lifecycle] trial-14 query failed: {e}")
        no_card = []
    for row in no_card:
        user = db.get_user(row['id']) or row
        if _has_payment_method(user):
            _tally('skip_has_card')
            continue
        if user.get('grandfathered') or _inactive(user):
            _tally('skip_inactive')
            continue
        terms = price_terms or _default_price_terms()
        if not terms:
            _tally('skip_no_price')
            continue
        ends = db._parse_naive_dt(user.get('trial_ends_at'))
        if ends is None:
            _tally('skip_no_end')
            continue
        label = trial_end_label(ends, user.get('timezone'))
        built = build_trial_no_card_email(
            _first_name(user), label, terms['amount'],
            terms['period'], label)
        episode = (user.get('trial_ends_at') or 'once')[:10]
        outcome = _send_lifecycle(
            db, user, 'trial', 'trial_14_no_card',
            episode_id=episode, trigger='trial_end_minus_7d',
            subject=built['subject'], html_body=built['html_body'],
            text_body=built['text_body'], sender=sender, now=now)
        if outcome == 'sent':
            try:
                db.mark_trial_ending_email_sent(user['id'], final=False)
            except Exception:
                pass
        _tally(outcome)

    # Email 15 — card on file, 1 day out. Uses the courtesy stamp so it
    # never counts as a "you were warned the product will stop" signal.
    try:
        carded = db.get_trial_courtesy_eligible_users(
            lead_days=TRIAL_CARD_LEAD_DAYS, now=now)
    except Exception as e:
        print(f"[Lifecycle] trial-15 query failed: {e}")
        carded = []
    for row in carded:
        user = db.get_user(row['id']) or row
        if not _has_payment_method(user):
            _tally('skip_no_card')
            continue
        if user.get('grandfathered') or _inactive(user):
            _tally('skip_inactive')
            continue
        from drip_scheduler import _trial_ending_charge_label
        charge = _trial_ending_charge_label(user.get('stripe_subscription_id'))
        if not charge:
            _tally('skip_no_charge_label')
            continue
        ends = db._parse_naive_dt(user.get('trial_ends_at'))
        if ends is None:
            _tally('skip_no_end')
            continue
        label = trial_end_label(ends, user.get('timezone'))
        period = 'one year' if 'annually' in charge else 'one month'
        # Amount is the sentence Stripe gave us; also used as billing_amount.
        built = build_trial_card_email(
            _first_name(user), charge, label, period)
        episode = (user.get('trial_ends_at') or 'once')[:10]
        outcome = _send_lifecycle(
            db, user, 'trial', 'trial_15_card',
            episode_id=episode, trigger='trial_end_minus_1d',
            subject=built['subject'], html_body=built['html_body'],
            text_body=built['text_body'], sender=sender, now=now)
        if outcome == 'sent':
            try:
                db.mark_trial_ending_email_sent(
                    user['id'], final=False, courtesy=True)
            except Exception:
                pass
        _tally(outcome)

    if counts:
        print(f"[Lifecycle] trial {counts}")
    return counts


def _default_price_terms() -> Optional[dict]:
    """List price from Stripe, never a hardcoded $240. None = skip send."""
    price_id = (os.environ.get('STRIPE_PRICE_ID') or '').strip()
    if not price_id:
        return None
    try:
        import stripe
        price = stripe.Price.retrieve(price_id)
        amount = price.get('unit_amount') if isinstance(price, dict) else price.unit_amount
        currency = (price.get('currency') if isinstance(price, dict)
                    else price.currency) or ''
        recurring = (price.get('recurring') if isinstance(price, dict)
                     else getattr(price, 'recurring', None)) or {}
        if isinstance(recurring, dict):
            interval = (recurring.get('interval') or '').lower()
        else:
            interval = (getattr(recurring, 'interval', None) or '').lower()
        if amount is None or str(currency).lower() != 'usd':
            return None
        dollars = amount / 100
        money = f"${int(dollars)}" if dollars == int(dollars) else f"${dollars:.2f}"
        if interval == 'year':
            return {'amount': money, 'period': 'one year'}
        if interval == 'month':
            return {'amount': money, 'period': 'one month'}
        return None
    except Exception as e:
        print(f"[Lifecycle] list price read failed: {e}")
        return None


def on_invoice_payment_failed(db, user: dict, invoice: dict, sender=None) -> str:
    """Email 21 immediately. Email 23 if Stripe says this was the last retry.
    A first failure that is also the last retry sends both, in order."""
    if not money_protection_enabled():
        return 'skipped_disabled'
    if not user:
        return 'skip_no_user'
    episode = (invoice.get('subscription')
               or user.get('stripe_subscription_id')
               or invoice.get('id') or 'unknown')
    db.set_payment_dunning(user['id'], episode)
    next_attempt = invoice.get('next_payment_attempt')
    last_retry = next_attempt in (None, 0, '')
    last = 'duplicate'
    if not already_sent(db, user['id'], 'payment_failure', 'payment_21', episode):
        built = build_payment_failed_email(1, _first_name(user))
        last = _send_lifecycle(
            db, user, 'payment_failure', 'payment_21',
            episode_id=episode, trigger='stripe_payment_failed',
            subject=built['subject'], html_body=built['html_body'],
            text_body=built['text_body'], sender=sender)
    if last_retry and not already_sent(
            db, user['id'], 'payment_failure', 'payment_23', episode):
        built = build_payment_failed_email(
            3, _first_name(user), _service_end_label(invoice))
        last = _send_lifecycle(
            db, user, 'payment_failure', 'payment_23',
            episode_id=episode, trigger='stripe_last_retry',
            subject=built['subject'], html_body=built['html_body'],
            text_body=built['text_body'], sender=sender)
    return last


def on_invoice_paid(db, user: dict) -> str:
    """Close the dunning episode so Email 22 cannot fire after a recovery.
    Runs even when the money-protection flag is off — clearing a stamp is
    never a customer email."""
    if not user:
        return 'skip_no_user'
    try:
        db.clear_payment_dunning(user['id'])
    except Exception as e:
        print(f"[Lifecycle] clear dunning failed: {e}")
        return 'clear_failed'
    return 'cleared'


def process_payment_dunning(db, now: datetime = None, sender=None,
                            still_failing: Callable = None) -> dict:
    """Email 22, +3 days after Email 21, if the failure is still open."""
    counts = {}
    now = now or _now()
    try:
        rows = db.list_open_payment_dunning()
    except Exception as e:
        print(f"[Lifecycle] dunning query failed: {e}")
        return {'error': str(e)}
    for user in rows:
        episode = (user.get('payment_dunning_episode_id') or '').strip()
        if not episode:
            continue
        if already_sent(db, user['id'], 'payment_failure', 'payment_22', episode):
            continue
        if already_sent(db, user['id'], 'payment_failure', 'payment_23', episode):
            continue
        sent21 = last_sent_at(db, user['id'], 'payment_failure',
                              'payment_21', episode)
        if sent21 is None or (now - sent21) < PAYMENT_2_DELAY:
            continue
        if still_failing is not None:
            failing = still_failing(user)
        else:
            failing = True
        if not failing:
            continue
        built = build_payment_failed_email(2, _first_name(user))
        outcome = _send_lifecycle(
            db, user, 'payment_failure', 'payment_22',
            episode_id=episode, trigger='payment_failed_plus_3d',
            subject=built['subject'], html_body=built['html_body'],
            text_body=built['text_body'], sender=sender, now=now)
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts


def on_subscription_cancelled(db, user: dict, subscription: dict,
                              sender=None) -> str:
    if not money_protection_enabled():
        return 'skipped_disabled'
    if not user:
        return 'skip_no_user'
    episode = subscription.get('id') or user.get('id')
    end_label = _access_end_label(subscription)
    built = build_cancellation_email(_first_name(user), end_label)
    outcome = _send_lifecycle(
        db, user, 'cancellation', 'cancel_24',
        episode_id=episode, trigger='stripe_subscription_deleted',
        subject=built['subject'], html_body=built['html_body'],
        text_body=built['text_body'], sender=sender)
    try:
        db.clear_payment_dunning(user['id'])
    except Exception:
        pass
    return outcome


def process_money_protection(db=None, now: datetime = None, sender=None) -> dict:
    """Hourly bundle: reconnect 2/3, trial 14/15, payment 22."""
    if not money_protection_enabled():
        return {'skipped_disabled': True}
    from database import Database
    db = db or Database()
    out = {
        'reconnect': process_reconnect_sequence(db, now=now, sender=sender),
        'trial': process_trial_conversion_emails(db, now=now, sender=sender),
        'dunning': process_payment_dunning(db, now=now, sender=sender),
    }
    return out


def _service_end_label(invoice: dict) -> str:
    ts = invoice.get('period_end') or invoice.get('next_payment_attempt')
    return _unix_date_label(ts)


def _access_end_label(subscription: dict) -> str:
    ts = (subscription.get('current_period_end')
          or subscription.get('cancel_at')
          or subscription.get('ended_at'))
    return _unix_date_label(ts)


def _unix_date_label(ts) -> str:
    if not ts:
        return ''
    try:
        dt = datetime.fromtimestamp(int(ts), tz=timezone.utc)
        return f"{dt.strftime('%A, %B')} {dt.day}"
    except Exception:
        return ''
