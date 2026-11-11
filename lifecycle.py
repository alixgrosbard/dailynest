"""CRM lifecycle emails (spec 2026-08-12).

Money-protection (Emails 7–9, 14–15, 21–24) is behind
CRM_MONEY_PROTECTION_ENABLED.

Onboarding + incomplete-signup + catch-up dry-run (Emails 1–6, 10–12)
is behind CRM_ONBOARDING_LIFECYCLE_ENABLED. Catch-up Email 6 never
sends unless CRM_CATCHUP_EMAIL_ENABLED is also on — the hourly job
still logs who would get it (the dry-run).

Alix's two check-in notes live in this module too
(FOUNDER_CHECKIN_ENABLED). They wait until she has had three and seven
real briefings — a quiet-start placeholder is not a briefing and does
not tick. New onboarding customers only — never the 2.0 LIVE_ALLOWLIST
friends (they've been members for months; "thanks for trying it out" is
the wrong letter). Exempt from CRM_EMAILS_PAUSED.
When it applies, Email 2 waits a day so the notes never share a morning
with the buttons email.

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
import json
import os
import uuid
from datetime import date, datetime, timedelta, timezone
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

DASHBOARD_URL = 'https://dailynest.io/dashboard'
SETTINGS_URL = 'https://dailynest.io/settings'
DASHBOARD_CTA = 'Open my Dashboard'
CONTINUE_SETUP_URL = 'https://dailynest.io/auth/login'
FINISH_ONBOARD_URL = 'https://dailynest.io/onboard/children'

ONBOARD_EPISODE = 'onboarding'
SIGNUP_EPISODE = 'signup'
CATCHUP_EPISODE = 'catchup'

EMAIL2_DELAY = timedelta(hours=2)
EMAIL3_DELAY = timedelta(days=4)
EMAIL4_DELAY = timedelta(days=9)
# Alix's note waits +2h after the briefing that earns it (see the block
# below). It no longer shares Email 2's first-morning slot, so Email 2 does
# not need its old 24h stand-off.
FOUNDER_CHECKIN_DELAY = timedelta(hours=2)
FOUNDER_CHECKIN_CAMPAIGN = 'founder_checkin'
FOUNDER_CHECKIN_EPISODE = 'v1'
# ONE NOTE, AFTER SEVEN BRIEFINGS (founder 2026-08-30).
#
# First she caught the timing: "I signed up as a new customer. Got this
# email before I got my first digest." From Resend: signup 12:17 UTC,
# QUIET-START letter at 12:54 ("Quiet so far. That won't last.", the email
# that REPLACES an empty first briefing), Alix note at 15:14. The +2h clock
# behaved exactly as written — the thing it counted was a placeholder, not a
# briefing, so "thanks for trying it out" landed before she had seen one.
# Fixed at the source: the placeholder no longer ticks at all (digest_sender
# marks the takeover, main.py skips the tick).
#
# Then: "merge them and send one at the later date. warm the note up a
# little." So the two notes are now one, on the later of the two clocks.
#
# THE STEP KEY IS NEW ('checkin') because the copy is new, but a customer
# who already had EITHER of the old notes must not get this one on top —
# they have already heard from Alix. LEGACY_CHECKIN_STEPS is that guard.
# The old keys stay in the ledger as history; nothing writes them again.
FOUNDER_CHECKIN_TICKS = 7
FOUNDER_CHECKIN_STEP = 'checkin'
LEGACY_CHECKIN_STEPS = ('digest_1', 'digest_5')
EMAIL10_DELAY = timedelta(hours=2)
EMAIL11_DELAY = timedelta(hours=12)
EMAIL12_DELAY = timedelta(hours=2)
CATCHUP_SKIP_TIPS_IF_TRIAL_WITHIN = timedelta(days=10)
# Founder: catch-up around 10/11am local, not a midnight dump.
CATCHUP_SEND_HOURS = (10, 11)


def money_protection_enabled() -> bool:
    """Default OFF, read at call time. Rollback = unset."""
    try:
        return (os.environ.get('CRM_MONEY_PROTECTION_ENABLED') or '').strip().lower() in (
            '1', 'true', 'yes', 'on')
    except Exception:
        return False


def onboarding_lifecycle_enabled() -> bool:
    """Default OFF, read at call time. Emails 1–6 and 10–12.
    Rollback = unset. Does not unpause CRM_EMAILS_PAUSED."""
    try:
        return (os.environ.get('CRM_ONBOARDING_LIFECYCLE_ENABLED') or '').strip().lower() in (
            '1', 'true', 'yes', 'on')
    except Exception:
        return False


def catchup_email_enabled() -> bool:
    """Email 6 actually sends. Default OFF. Chained in spirit to the
    onboarding flag: a catch-up send still requires onboarding_lifecycle
    to be on (the processor checks both). Dry-run logs run whenever
    onboarding is on."""
    try:
        return (os.environ.get('CRM_CATCHUP_EMAIL_ENABLED') or '').strip().lower() in (
            '1', 'true', 'yes', 'on')
    except Exception:
        return False


def founder_checkin_enabled() -> bool:
    """Alix's digest-1 / digest-5 notes for NEW onboarding customers.
    Default OFF. Does not send to 2.0 LIVE_ALLOWLIST friends (they have
    no onboarding_completed_at). Rollback = unset. Exempt from
    CRM_EMAILS_PAUSED. Sunset: retire once this is the only first-week
    human path, or keep as a never-send kill switch."""
    try:
        return (os.environ.get('FOUNDER_CHECKIN_ENABLED') or '').strip().lower() in (
            '1', 'true', 'yes', 'on')
    except Exception:
        return False


def _first_name(user: dict) -> str:
    """First name for a greeting, or 'there' when we don't really have one.

    Google hands us a display_name, but for 20 of 74 active customers
    (measured 2026-08-31) that name IS their email localpart, so every
    lifecycle letter opened "Hi savannahdboyd,". A handle is worse than no
    name: "Hi there," reads like a person wrote it, "Hi savannahdboyd,"
    reads like a mail merge. Anything carrying a digit, a dot or an
    underscore is a handle for the same reason.
    """
    raw = (user.get('display_name') or '').strip()
    if not raw:
        return 'there'
    first = raw.split()[0]
    localpart = (user.get('email') or '').split('@')[0].strip()
    if localpart and first.lower() == localpart.lower():
        return 'there'
    if any(ch.isdigit() or ch in '._' for ch in first):
        return 'there'
    return first


def _parse_dt(value) -> Optional[datetime]:
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
        return parsed
    except Exception:
        return None


def _now() -> datetime:
    return datetime.utcnow()


def _utc_naive(value: datetime = None) -> datetime:
    """Normalize injected clocks for lifecycle delay arithmetic.

    Database lifecycle timestamps are stored as UTC-naive strings. A caller
    may provide either an aware UTC/local datetime or a naive UTC datetime;
    normalize both before subtracting delays so a timezone marker cannot
    accidentally bypass or crash a reminder.
    """
    current = value if value is not None else _now()
    if current.tzinfo is not None:
        return current.astimezone(timezone.utc).replace(tzinfo=None)
    return current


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
    # A customer provider call which returned ambiguously must not be reclaimed
    # after its short claim lease. A stale claim has no proof that the provider
    # rejected it, so close it as unknown rather than sending twice.
    if campaign in {'reconnect', 'signup'}:
        existing = db.get_lifecycle_send(user['id'], campaign, step, episode_id or '')
        if existing and (existing.get('send_status') or '') == 'claimed':
            previous = _parse_dt(existing.get('created_at'))
            current = _parse_dt(created_at)
            if previous and current and current - previous >= timedelta(minutes=15):
                try:
                    db.update_lifecycle_send_status(
                        user['id'], campaign, step, episode_id or '', 'unknown',
                        expected_created_at=existing.get('created_at'))
                except Exception:
                    pass
                return False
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
                    now: datetime = None,
                    from_name: str = None) -> str:
    """Claim the unique row, send, stamp provider id. Duplicate claims skip."""
    routine_window_steps = {
        'reconnect': {'reconnect_1', 'reconnect_2', 'reconnect_3'},
        'signup': {'signup_10', 'signup_11', 'signup_12'},
        'founder_checkin': {'checkin'},
        'trial': {'trial_14_no_card'},
        'payment_failure': {'payment_22'},
    }
    if step in routine_window_steps.get(campaign, set()):
        window_now = _utc_naive(now)
        if not _is_morning_send_hour(user.get('timezone'), window_now):
            return 'outside_customer_window'
        now = window_now
    from recovery_delivery import (persist_send_status, provider_message_id,
                                   send_exception_status, send_result_status)
    created = _utc_naive(now).isoformat()
    frozen_eligibility = json.dumps({
        'eligibility': 'eligible',
        'recipient_email': user.get('email') or '',
        'subject': subject,
    }, sort_keys=True, separators=(',', ':'))
    if not record_send(db, user, campaign, step, episode_id=episode_id,
                       trigger=trigger, send_status='claimed',
                       eligibility=frozen_eligibility, created_at=created):
        return 'duplicate'
    sender = sender or _resend_send
    from email_service import signed_unsubscribe_url
    unsub_url = signed_unsubscribe_url(user['id'])
    html_body = _with_unsubscribe_footer(html_body, unsub_url)
    text_body = (text_body or '') + f"\n\nUnsubscribe: {unsub_url}\n"
    try:
        send_kwargs = dict(
            to=user['email'],
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            extra_headers={
                'List-Unsubscribe': f'<{unsub_url}>',
                'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
            },
            idempotency_key=f"lc:{user['id']}:{campaign}:{step}:{episode_id}",
        )
        if from_name:
            send_kwargs['from_name'] = from_name
        result = sender(**send_kwargs)
        provider_id = provider_message_id(result)
        if send_result_status(result) == 'suppressed':
            persist_send_status(
                db, user_id=user['id'], campaign=campaign, step=step,
                episode_id=episode_id or '', send_status='suppressed',
                provider_message_id=provider_id,
                expected_created_at=created)
            return 'send_suppressed'
        if not provider_id:
            persist_send_status(
                db, user_id=user['id'], campaign=campaign, step=step,
                episode_id=episode_id or '', send_status='unknown',
                expected_created_at=created)
            return 'send_unknown'
        persisted = persist_send_status(
            db, user_id=user['id'], campaign=campaign, step=step,
            episode_id=episode_id or '', send_status='sent',
            provider_message_id=provider_id, expected_created_at=created)
        return 'sent' if persisted else 'send_unknown'
    except Exception as e:
        print(f"[Lifecycle] send failed {campaign}/{step} "
              f"{user.get('email')}: {e}")
        status = send_exception_status(e)
        persist_send_status(
            db, user_id=user['id'], campaign=campaign, step=step,
            episode_id=episode_id or '', send_status=status,
            expected_created_at=created)
        return {'failed': 'send_failed', 'suppressed': 'send_suppressed',
                'unknown': 'send_unknown'}[status]


def _resend_send(**kwargs):
    from email_service import send_email
    return send_email(**kwargs)


def _with_unsubscribe_footer(html_body: str, unsub_url: str) -> str:
    """Visible Unsubscribe control. The header alone is not a button."""
    if not unsub_url or '/unsubscribe?u=' in (html_body or ''):
        return html_body
    safe = html.escape(unsub_url, quote=True)
    footer = (
        '<div style="height:1px;line-height:1px;font-size:0;background:#E4DCD0;'
        'margin:28px 0 18px;">&nbsp;</div>'
        '<p style="font-family:Nunito,sans-serif;font-size:12px;color:#8a8a94;'
        'line-height:1.5;margin:0 0 8px 0;">'
        f'<a href="{safe}" style="color:#8a8a94;text-decoration:underline;">'
        'Unsubscribe</a></p>'
    )
    if '</body>' in html_body:
        return html_body.replace('</body>', footer + '</body>', 1)
    return html_body + footer


def _is_morning_send_hour(timezone_str: str, now: datetime = None) -> bool:
    """10:00-11:59 in the customer's own timezone, any day of the week.

    Onboarding letters ride this instead of firing the moment their delay
    expires. Weekends included on purpose: a Saturday signup should not
    wait until Monday to hear from us.
    """
    import pytz
    if now is None:
        now_utc = datetime.now(pytz.utc)
    elif now.tzinfo is None:
        now_utc = pytz.utc.localize(now)
    else:
        now_utc = now
    tz_name = (timezone_str or '').strip() or 'America/New_York'
    try:
        local = now_utc.astimezone(pytz.timezone(tz_name))
    except Exception:
        try:
            local = now_utc.astimezone(pytz.timezone('America/New_York'))
        except Exception:
            return False
    return local.hour in ANNOUNCE_SEND_HOURS


def _is_catchup_send_hour(timezone_str: str, now: datetime = None) -> bool:
    """True during 10:00–11:59 local, Monday–Friday.

    Same fail-closed timezone pattern as drip_scheduler rescue emails.
    A miss waits for the next hourly tick; we do not stamp a send."""
    import pytz
    if now is None:
        now_utc = datetime.now(pytz.utc)
    elif now.tzinfo is None:
        now_utc = pytz.utc.localize(now)
    else:
        now_utc = now
    tz_name = (timezone_str or '').strip() or 'America/New_York'
    try:
        local_dt = now_utc.astimezone(pytz.timezone(tz_name))
    except Exception:
        try:
            local_dt = now_utc.astimezone(pytz.timezone('America/New_York'))
        except Exception:
            return False
    if local_dt.weekday() >= 5:
        return False
    return local_dt.hour in CATCHUP_SEND_HOURS


# ---------------------------------------------------------------------------
# Copy + branded shell (approved 2026-08-12; button labels corrected 2026-08-13)
# ---------------------------------------------------------------------------

def _shell_html(first_name: str, paragraphs: list, cta_label: str,
                cta_url: str, sign_off: str = 'The DailyNest team') -> str:
    safe = html.escape(first_name or 'there')
    body = ''.join(
        f'<p style="font-family:\'Fraunces\',Georgia,serif;font-size:17px;'
        f'line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;">'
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
          {html.escape(sign_off)}
        </p>
      </td></tr>
    </table>
  </td></tr>
</table>
</body></html>"""


def _shell_text(first_name: str, paragraphs: list, cta_label: str,
                cta_url: str, sign_off: str = 'The DailyNest team') -> str:
    body = '\n\n'.join(paragraphs)
    return (
        f"Hi {first_name or 'there'},\n\n"
        f"{body}\n\n"
        f"{cta_label}: {cta_url}\n\n"
        f"{sign_off}\n"
    )


def build_reconnect_email(step: int, first_name: str, inbox_email: str,
                          never_connected: bool = False) -> dict:
    inbox = inbox_email or 'your Gmail'
    if never_connected:
        # 2026-08-17: email-first signups who never attached Google get swept
        # into this sequence by the dead-token backfill, and the standard copy
        # ("DailyNest can no longer access...") claims we lost access we never
        # had. Same three-step cadence and stop rule, honest framing: this is
        # a first CONNECT, not a reconnect. The CTA URL is unchanged on
        # purpose — the ordinary Google door adopts an unclaimed account by
        # email (auth._adopt_unclaimed_account), so the same link works.
        if step == 1:
            paras = [
                "Your DailyNest setup is saved: your kids, your schedule, "
                "your digest time.",
                f"The last step is connecting {html.escape(inbox)}, the "
                "inbox where school and activity email arrives. Your first "
                "digest follows from there.",
                "It takes about a minute.",
            ]
            text = [
                "Your DailyNest setup is saved: your kids, your schedule, "
                "your digest time.",
                f"The last step is connecting {inbox}, the inbox where "
                "school and activity email arrives. Your first digest "
                "follows from there.",
                "It takes about a minute.",
            ]
            subject = 'Connect your Gmail to start DailyNest'
        elif step == 2:
            paras = [
                "A quick reminder that your Gmail isn't connected to "
                "DailyNest yet.",
                "Until it's connected, we can't see the school and activity "
                "email your digest is built from.",
            ]
            text = list(paras)
            subject = 'Your first digest is waiting on Gmail'
        elif step == 3:
            paras = [
                "One last reminder: your Gmail isn't connected to DailyNest "
                "yet.",
                "We won't keep emailing you about it.",
                "Whenever you're ready, connect Gmail and your first digest "
                "will be on its way.",
            ]
            text = list(paras)
            subject = 'Last reminder to connect DailyNest'
        else:
            raise ValueError(f'bad reconnect step {step}')
        return {
            'subject': subject,
            'html_body': _shell_html(first_name, paras, 'Connect Gmail',
                                     RECONNECT_URL, sign_off='DailyNest'),
            'text_body': _shell_text(first_name, text, 'Connect Gmail',
                                     RECONNECT_URL, sign_off='DailyNest'),
        }
    if step == 1:
        paras = [
            f"DailyNest can’t read new school and activity email from {html.escape(inbox)} until you reconnect Gmail.",
            "Your kids, settings, and schedule are saved.",
            "Tap Reconnect Gmail, choose that inbox on Google, and approve access. Once connected, new email from that inbox will be available for your next scheduled Digest.",
        ]
        text = [
            f"DailyNest can't read new school and activity email from {inbox} until you reconnect Gmail.",
            "Your kids, settings, and schedule are saved.",
            "Tap Reconnect Gmail, choose that inbox on Google, and approve access. Once connected, new email from that inbox will be available for your next scheduled Digest.",
        ]
        subject = 'DailyNest needs your Gmail reconnected'
    elif step == 2:
        paras = [
            f"A quick reminder that DailyNest still can’t access {html.escape(inbox)}.",
            "Tap Reconnect Gmail, choose that inbox on Google, and approve access. Your saved setup is still here. Once connected, new email will be available for your next scheduled Digest.",
        ]
        text = [
            f"A quick reminder that DailyNest still can't access {inbox}.",
            "Tap Reconnect Gmail, choose that inbox on Google, and approve access. Your saved setup is still here. Once connected, new email will be available for your next scheduled Digest.",
        ]
        subject = 'Your Gmail is still disconnected from DailyNest'
    elif step == 3:
        paras = [
            f"One last reminder: {html.escape(inbox)} is still disconnected from DailyNest.",
            "We won’t keep emailing you about it.",
            "Whenever you’re ready, choose that inbox on Google and approve Gmail access. Your saved setup will still be here, and the next scheduled Digest can use new school and activity email after reconnection succeeds.",
        ]
        text = [
            f"One last reminder: {inbox} is still disconnected from DailyNest.",
            "We won't keep emailing you about it.",
            "Whenever you're ready, choose that inbox on Google and approve Gmail access. Your saved setup will still be here, and the next scheduled Digest can use new school and activity email after reconnection succeeds.",
        ]
        subject = 'Last reminder to reconnect DailyNest'
    else:
        raise ValueError(f'bad reconnect step {step}')
    return {
        'subject': subject,
        'html_body': _shell_html(first_name, paras, 'Reconnect Gmail', RECONNECT_URL,
                                 sign_off='DailyNest'),
        'text_body': _shell_text(first_name, text, 'Reconnect Gmail', RECONNECT_URL,
                                 sign_off='DailyNest'),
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


def _reconnect_service_hold(db, user: dict) -> Optional[str]:
    """Read current stop state before authorizing a cached reconnect candidate."""
    try:
        current = db.get_user(user.get('id'))
    except Exception:
        return 'service_state_unknown'
    if not current:
        return 'service_state_unknown'
    return 'service_stopped' if current.get('digests_stopped_at') else None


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
    service_hold = _reconnect_service_hold(db, user)
    if service_hold:
        return 'skip_' + service_hold
    if not user.get('reauth_required_at'):
        return 'skip_not_paused'
    if _non_gmail_waitlist_opt_out(db, user):
        return 'skip_non_gmail_waitlist'
    # The renewal operator owns established, continuing-service Gmail
    # recovery once enabled. A single sender must own the 10 a.m. window.
    from gmail_renewal_outreach import owns_recovery
    if owns_recovery(db, user):
        return 'handled_by_renewal_recovery'
    # Routine reconnect reminders belong in the customer's 10:00–11:59
    # local window. Return before episode creation, lifecycle claim, or
    # founder receipt so the next hourly tick can try again cleanly.
    now = _utc_naive(now)
    if not _is_morning_send_hour(user.get('timezone'), now):
        return 'outside_customer_window'
    episode = (user.get('reconnect_episode_id') or '').strip()
    if not episode:
        episode = db.ensure_reconnect_episode(user['id'])
        user['reconnect_episode_id'] = episode
    step = next_reconnect_step(db, user, now=now)
    if step is None:
        return 'waiting_or_done'
    # Never-connected (email-first signup, google_id still 'pending:') gets
    # the connect-framed copy; a real dead token keeps the reconnect copy.
    # POSITIVE evidence only: the pending: prefix must actually be present.
    # A row that simply lacks the google_id key (a narrower SELECT upstream)
    # keeps the reconnect copy — for a genuinely disconnected customer it is
    # exactly right, and for a never-connected one it is merely imprecise,
    # so missing data must never flip everyone to the connect letter.
    _gid = (user.get('google_id') or '').strip()
    _never_connected = _gid.startswith('pending:')
    built = build_reconnect_email(step, _first_name(user),
                                  user.get('email') or '',
                                  never_connected=_never_connected)
    outcome = _send_lifecycle(
        db, user, 'reconnect', f'reconnect_{step}',
        episode_id=episode, trigger='gmail_disconnected',
        subject=built['subject'], html_body=built['html_body'],
        text_body=built['text_body'], sender=sender, now=now)
    if outcome in ('sent', 'send_failed', 'send_unknown', 'send_suppressed'):
        try:
            from founder_notify import queue_recovery_alert
            next_step = ({1: ('Nothing now. DailyNest will send the next reminder if Gmail is still '
                              + ('not connected.' if _never_connected else 'disconnected.')),
                          2: ('Nothing now. DailyNest will send the final reminder if Gmail is still '
                              + ('not connected.' if _never_connected else 'disconnected.')),
                          3: 'Automatic reminders have stopped. Follow up personally if needed.'}.get(step))
            recovery_step = ({1: 'First Gmail setup reminder',
                              2: 'Second Gmail setup reminder',
                              3: 'Final Gmail setup reminder'} if _never_connected else
                             {1: 'First Gmail reconnect reminder',
                              2: 'Second Gmail reconnect reminder',
                              3: 'Final Gmail reconnect reminder'}).get(
                                  step, 'Gmail reconnect reminder')
            if outcome == 'send_failed':
                next_step = 'DailyNest will retry this reminder; check Admin if it keeps failing.'
            elif outcome == 'send_unknown':
                next_step = 'DailyNest could not confirm the provider receipt; it will not resend automatically.'
            elif outcome == 'send_suppressed':
                next_step = 'The provider suppressed this reminder; DailyNest will not resend it automatically.'
            queue_recovery_alert(
                db, user, recovery_step=recovery_step,
                subject=built['subject'],
                result={'sent': 'sent', 'send_failed': 'failed',
                        'send_unknown': 'unknown',
                        'send_suppressed': 'suppressed'}[outcome],
                next_step=next_step, now=now, event_step=f'reconnect_{step}')
        except Exception as exc:
            print(f"[Lifecycle] founder recovery receipt failed for {user.get('email')}: {exc}")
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
        # str() first: trial_ends_at is TEXT on SQLite (already a string, so
        # str() is a no-op) but a datetime on the Postgres twin, and slicing
        # a datetime directly raises. str(datetime(...))[:10] renders the
        # same 'YYYY-MM-DD' as the stored text, so the episode id is
        # unchanged either way (2026-09-09, Postgres migration).
        episode = str(user.get('trial_ends_at') or 'once')[:10]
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

    # EMAIL 15 DELETED (Alix, 2026-09-06). "Your DailyNest membership
    # starts tomorrow" told a customer with a card on file something she
    # had already agreed to, the day before it happened, and Stripe's own
    # receipt lands the next day anyway. Email 14 (no card, 7 days out) is
    # the only trial letter that asks for something.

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


# ---------------------------------------------------------------------------
# Onboarding Emails 1–5, catch-up 6 (dry-run), incomplete signup 10–12
# ---------------------------------------------------------------------------

def _disconnected(user: dict) -> bool:
    return bool(user.get('reauth_required_at'))


def _grandfathered(user: dict) -> bool:
    try:
        import complimentary
        if complimentary.is_complimentary((user or {}).get('email')):
            return True
    except Exception:                                  # noqa: BLE001
        pass
    return bool((user or {}).get('grandfathered'))


def _trial_ends_soon(user: dict, now: datetime) -> bool:
    ends = _parse_dt(user.get('trial_ends_at'))
    if ends is None:
        return False
    return timedelta(0) < (ends - now) <= CATCHUP_SKIP_TIPS_IF_TRIAL_WITHIN


def _has_gmail(db, user_id: str) -> bool:
    try:
        return bool(db.get_user_tokens(user_id))
    except Exception:
        return False


def _non_gmail_waitlist_opt_out(db, user: dict) -> bool:
    """True when a never-connected account chose to wait for another inbox.

    Requiring a pending Google id means a person who later connects Gmail is
    not permanently blocked by an older waitlist row. A lookup failure stops
    the reminder because avoiding an unwanted email is the safer outcome.
    """
    user = user or {}
    if not (user.get('google_id') or '').strip().startswith('pending:'):
        return False
    email = (user.get('email') or '').strip()
    if not email:
        return False
    try:
        return bool(db.is_provider_notify_waitlisted(email))
    except Exception as exc:
        print(f"[Lifecycle] provider waitlist lookup failed for {email}: {exc}")
        return True


def _first_digest_at(db, user_id: str) -> Optional[datetime]:
    try:
        rows = db.get_user_digest_history(user_id, limit=50)
    except Exception:
        return None
    times = [_parse_dt(r.get('sent_at')) for r in (rows or [])]
    times = [t for t in times if t is not None]
    return min(times) if times else None


def never_connected_signup_eligible(db, user: dict) -> bool:
    """True only with positive evidence that Gmail was never connected."""
    if not user or _inactive(user) or not (user.get('email') or '').strip():
        return False
    if _grandfathered(user):
        return False
    if _disconnected(user):
        return False
    google_id = (user.get('google_id') or '').strip()
    if not google_id.startswith('pending:'):
        return False
    if _non_gmail_waitlist_opt_out(db, user):
        return False
    try:
        if db.get_user_tokens(user['id']):
            return False
    except Exception:
        return False
    try:
        history = db.get_user_digest_history(user['id'], limit=1)
    except Exception:
        return False
    return not bool(history)


def _household_sharing_configured(db, user: dict) -> bool:
    hid = user.get('household_id')
    if hid:
        try:
            n = db.count_active_household_members(hid)
            if n >= 2:
                return True
        except Exception:
            pass
    try:
        recips = db.get_user_recipients(user['id']) or []
        if recips:
            return True
    except Exception:
        pass
    return False


def signed_unsubscribe_url_for(user_id: str, base_url: str = None) -> str:
    """Tokenized one-click unsubscribe, for callers outside this module."""
    try:
        from email_service import signed_unsubscribe_url
        return signed_unsubscribe_url(user_id)
    except Exception:
        return f"{(base_url or 'https://dailynest.io').rstrip('/')}/unsubscribe"


def stamp_onboarding_completed(db, user_id: str, now: datetime = None) -> None:
    try:
        db.stamp_onboarding_completed(user_id, now or _now())
    except Exception as e:
        print(f"[Lifecycle] stamp onboarding_completed_at failed {user_id}: {e}")


def maybe_send_welcome(db, user: dict, sender=None, now: datetime = None) -> str:
    """Email 1. Hooked at onboarding complete. No backfill sweep."""
    if not onboarding_lifecycle_enabled():
        return 'skipped_disabled'
    if not user or not user.get('email'):
        return 'skip_no_user'
    if _disconnected(user):
        return 'suppressed_disconnected'
    stamp_onboarding_completed(db, user['id'], now)
    user = db.get_user(user['id']) or user
    built = build_welcome_email(_first_name(user))
    return _send_lifecycle(
        db, user, 'onboarding', 'onboard_1',
        episode_id=ONBOARD_EPISODE, trigger='onboarding_complete',
        subject=built['subject'], html_body=built['html_body'],
        text_body=built['text_body'], sender=sender, now=now,
        from_name=TOUR_FROM_NAME)


TOUR_FROM_NAME = "Alix at DailyNest"
TOUR_SIGN_OFF = "Alix"

TOUR_THINGS = [
    "Turn on texting, so you can send us a photo of a flyer or the class "
    "WhatsApp thread",
    "Upload a schedule you want in your briefings",
    "Update your kids, their schools and grades",
    "Change the time your briefing arrives",
    "Add recipients",
    "Pause it while you're away",
    "Add senders to watch or ignore",
]


def build_welcome_email(first_name: str, returning: bool = False) -> dict:
    """ONE letter (Alix, 2026-09-06). The welcome and the tour were the same
    email trying to be two, so they are now one: sent the moment onboarding
    finishes for a new customer, and once to existing customers who never
    got it. Only the subject and two lines differ.

    Copy is Alix's, verbatim, with one addition she did not cut: the
    read-only Gmail line. That reassurance belongs at the moment somebody
    hands us their inbox, and the tour is now that moment.
    """
    # Alix, 2026-09-07: an existing customer should hear that we know
    # they are not new -- "we made some updates and improved DailyNest
    # over the summer." A brand-new customer keeps the shorter opener.
    if returning:
        lead = ("We made some updates and improved DailyNest over the "
                "summer. A few things worth knowing to get the most out "
                "of it.")
    else:
        lead = "A few things worth knowing to get the most out of DailyNest."
    where = ("Everything about your account lives in your Dashboard. You can "
             "access it anytime by logging in at DailyNest.io or clicking the "
             "link at the bottom of every daily briefing.")
    html_list = '<br>'.join(f"\u2022 {html.escape(t)}" for t in TOUR_THINGS)
    text_list = '\n'.join(f"- {t}" for t in TOUR_THINGS)
    # "And more." was cut 2026-09-07: the list already implies it.
    privacy = ("DailyNest has read-only access to Gmail, and your data is "
               "never sold.")
    if returning:
        close = ("You can always reply to a briefing with questions or "
                 "feedback.")
    else:
        close = ("Your first briefing arrives at your next scheduled "
                 "delivery time. You can always reply to it with questions "
                 "or feedback.")
    return {
        'subject': 'DailyNest Tour' if returning else 'Welcome to DailyNest',
        'html_body': _shell_html(
            first_name, [lead, where, html_list, privacy, close],
            'Open my Dashboard', DASHBOARD_URL, sign_off=TOUR_SIGN_OFF),
        'text_body': _shell_text(
            first_name, [lead, where, text_list, privacy, close],
            'Open my Dashboard', DASHBOARD_URL, sign_off=TOUR_SIGN_OFF),
    }

# EMAIL 2 DELETED (Alix, 2026-09-06). It was the tour, sent hours after
# the welcome. The welcome IS the tour now, so this was the same letter
# twice. Nothing waits on the first briefing any more.


def build_texting_email(first_name: str) -> dict:
    paras = [
        "Not everything kid-related arrives by email.",
        "A screenshot from the class WhatsApp.",
        "A flyer on the school door.",
        "A text from another parent.",
        "Something you suddenly remember at 10:30 p.m.",
        "You can send those things to DailyNest too.",
        "Text a screenshot, photo or quick note, and DailyNest can pull the useful information into the same system as your school emails.",
    ]
    text = [
        "Not everything kid-related arrives by email.",
        "A screenshot from the class WhatsApp.",
        "A flyer on the school door.",
        "A text from another parent.",
        "Something you suddenly remember at 10:30 p.m.",
        "You can send those things to DailyNest too.",
        "Text a screenshot, photo or quick note, and DailyNest can pull the useful information into the same system as your school emails.",
    ]
    return {
        'subject': 'The stuff that never makes it to Gmail',
        'html_body': _shell_html(first_name, paras, 'Set up texting', DASHBOARD_URL),
        'text_body': _shell_text(first_name, text, 'Set up texting', DASHBOARD_URL),
    }


def build_household_email(first_name: str) -> dict:
    paras = [
        "DailyNest doesn’t have to be a one-parent operation.",
        "You can send the same DailyNest briefing to a partner or other caregiver so everyone is looking at the same information.",
        "And if kid-related email goes to another parent’s Gmail too, that inbox can be connected separately so DailyNest can use information from both.",
        "Two different things:",
        "<strong>Receive the briefing:</strong> no Gmail connection required.",
        "<strong>Add another inbox:</strong> that person needs to connect their Gmail.",
        "Less “I thought you saw that email.”",
    ]
    text = [
        "DailyNest doesn't have to be a one-parent operation.",
        "You can send the same DailyNest briefing to a partner or other caregiver so everyone is looking at the same information.",
        "And if kid-related email goes to another parent's Gmail too, that inbox can be connected separately so DailyNest can use information from both.",
        "Two different things:",
        "Receive the briefing: no Gmail connection required.",
        "Add another inbox: that person needs to connect their Gmail.",
        'Less "I thought you saw that email."',
    ]
    return {
        'subject': 'Share the load',
        'html_body': _shell_html(first_name, paras, 'Set up my household', DASHBOARD_URL),
        'text_body': _shell_text(first_name, text, 'Set up my household', DASHBOARD_URL),
    }


def build_checkup_email(first_name: str) -> dict:
    paras = [
        "Now that DailyNest has been running for a couple of weeks, it’s worth checking four things:",
        "• Are all the right children listed?",
        "• Are the important school and activity senders showing up?",
        "• Is the briefing arriving at the right time?",
        "• Should anyone else receive it?",
        "It takes about a minute.",
    ]
    text = [
        "Now that DailyNest has been running for a couple of weeks, it's worth checking four things:",
        "- Are all the right children listed?",
        "- Are the important school and activity senders showing up?",
        "- Is the briefing arriving at the right time?",
        "- Should anyone else receive it?",
        "It takes about a minute.",
    ]
    return {
        'subject': 'A 60-second DailyNest checkup',
        'html_body': _shell_html(first_name, paras, DASHBOARD_CTA, DASHBOARD_URL),
        'text_body': _shell_text(first_name, text, DASHBOARD_CTA, DASHBOARD_URL),
    }


def build_catchup_email(first_name: str) -> dict:
    paras = [
        "We paused our onboarding emails for a few weeks while we made some updates, so you may have started using DailyNest without getting the usual tips.",
        "Here are the most useful things to know:",
        "<strong>Your briefing is yours to control.</strong><br>See email, hide things that aren’t useful, and change your delivery time anytime.",
        "<strong>You can text DailyNest too.</strong><br>Send a screenshot, flyer, photo or quick reminder when kid information comes from somewhere other than Gmail.",
        "<strong>You can share the load.</strong><br>Add someone to receive the same briefing, or connect another parent’s Gmail if important information goes there too.",
        "And if anything ever looks wrong, reply to a DailyNest email. A real person will see it.",
        "We’ll send a few short tips over the next couple of weeks, then get out of your inbox.",
    ]
    text = [
        "We paused our onboarding emails for a few weeks while we made some updates, so you may have started using DailyNest without getting the usual tips.",
        "Here are the most useful things to know:",
        "Your briefing is yours to control.\nSee email, hide things that aren't useful, and change your delivery time anytime.",
        "You can text DailyNest too.\nSend a screenshot, flyer, photo or quick reminder when kid information comes from somewhere other than Gmail.",
        "You can share the load.\nAdd someone to receive the same briefing, or connect another parent's Gmail if important information goes there too.",
        "And if anything ever looks wrong, reply to a DailyNest email. A real person will see it.",
        "We'll send a few short tips over the next couple of weeks, then get out of your inbox.",
    ]
    return {
        'subject': 'A few DailyNest things you may have missed',
        'html_body': _shell_html(first_name, paras, DASHBOARD_CTA, DASHBOARD_URL),
        'text_body': _shell_text(first_name, text, DASHBOARD_CTA, DASHBOARD_URL),
    }


def build_gmail_not_connected_email(first_name: str, step: int) -> dict:
    if step == 1:
        paras = [
            "You started setting up DailyNest but haven’t connected Gmail yet.",
            "That’s the step that lets DailyNest find school and activity email and turn it into your daily briefing.",
            "Pick up where you left off.",
        ]
        text = [
            "You started setting up DailyNest but haven't connected Gmail yet.",
            "That's the step that lets DailyNest find school and activity email and turn it into your daily briefing.",
            "Pick up where you left off.",
        ]
        subject = 'Finish setting up DailyNest'
        cta = 'Continue setup'
    else:
        paras = [
            "If you’d still like to try DailyNest, your setup is waiting.",
            "Connect Gmail, finish the few setup steps, and your first briefing will arrive at your next scheduled delivery time.",
        ]
        text = [
            "If you'd still like to try DailyNest, your setup is waiting.",
            "Connect Gmail, finish the few setup steps, and your first briefing will arrive at your next scheduled delivery time.",
        ]
        subject = 'Still want to try DailyNest?'
        cta = 'Finish setting up DailyNest'
    return {
        'subject': subject,
        'html_body': _shell_html(first_name, paras, cta, CONTINUE_SETUP_URL),
        'text_body': _shell_text(first_name, text, cta, CONTINUE_SETUP_URL),
    }


def build_onboarding_unfinished_email(first_name: str) -> dict:
    paras = [
        "Gmail is connected. There are just a couple of setup steps left before DailyNest can start sending your briefing.",
        "Pick up exactly where you left off.",
    ]
    text = [
        "Gmail is connected. There are just a couple of setup steps left before DailyNest can start sending your briefing.",
        "Pick up exactly where you left off.",
    ]
    return {
        'subject': "You're almost done setting up DailyNest",
        'html_body': _shell_html(first_name, paras, 'Finish setup', FINISH_ONBOARD_URL),
        'text_body': _shell_text(first_name, text, 'Finish setup', FINISH_ONBOARD_URL),
    }


def _send_onboard_step(db, user, step, trigger, builder, sender, now) -> str:
    built = builder(_first_name(user))
    return _send_lifecycle(
        db, user, 'onboarding', step,
        episode_id=ONBOARD_EPISODE, trigger=trigger,
        subject=built['subject'], html_body=built['html_body'],
        text_body=built['text_body'], sender=sender, now=now)


def founder_checkin_applies(user: dict) -> bool:
    """New onboarding customers when FOUNDER_CHECKIN_ENABLED is on.
    Never longtime members (no onboarding_completed_at), including the
    2.0 LIVE_ALLOWLIST friends. Founder 2026-08-15: "thanks for trying
    it out" is a new-user note, not a 2.0-morning note."""
    if not user or not user.get('email'):
        return False
    if _disconnected(user) or user.get('digests_stopped_at'):
        return False
    if user.get('email_unsubscribed_at'):
        return False
    return bool(founder_checkin_enabled() and user.get('onboarding_completed_at'))


def _local_ymd(user: dict, now: datetime = None) -> str:
    import pytz
    now = now or _now()
    if now.tzinfo is None:
        now_utc = pytz.utc.localize(now)
    else:
        now_utc = now
    tz_name = (user.get('timezone') or 'America/New_York').strip()
    try:
        local = now_utc.astimezone(pytz.timezone(tz_name))
    except Exception:
        local = now_utc.astimezone(pytz.timezone('America/New_York'))
    return local.strftime('%Y-%m-%d')


def note_founder_checkin_digest(db, user: dict, now: datetime = None) -> str:
    """One tick per local send-day. Call after a REAL briefing lands.
    Callers must not tick a quiet-start placeholder ("Quiet so far. That
    won't last."): it replaces an empty first briefing, so counting it is
    what put the Alix note in front of a customer who had not yet seen a
    briefing (founder 2026-08-30). Does not email. Fail-open."""
    now = now or _now()
    try:
        if not founder_checkin_applies(user):
            return 'skipped'
        day = _local_ymd(user, now)
        if already_sent(db, user['id'], FOUNDER_CHECKIN_CAMPAIGN,
                        'digest_day', day):
            return 'duplicate'
        ok = record_send(
            db, user, FOUNDER_CHECKIN_CAMPAIGN, 'digest_day',
            episode_id=day, trigger='digest_sent',
            send_status='sent', eligibility='tick',
            created_at=now.isoformat())
        return 'ticked' if ok else 'duplicate'
    except Exception as e:
        print(f"[founder-checkin] tick skipped {user.get('email')}: {e}")
        return 'error'


CHECKIN_SUBJECT = 'Checking in from Alix'

# The merged note (founder 2026-08-30: "warm the note up a little"). It is
# the old two rolled into one, greeted by name and signed by hand.
#
# Two standing constraints it still honours: we never say Alix read, looked
# at or scanned anything (the old copy was written that way on purpose), and
# no em dashes in customer mail.
CHECKIN_PARAS = (
    "It's Alix, the founder of DailyNest. You've had a few briefings now, "
    "so I wanted to say hello and see how it's going.",
    "If a name is wrong, a date is off, or something just doesn't look "
    "right, hit reply. It comes straight to me and we'll fix it.",
    "Thanks for giving it a try. I'm really glad you're here.",
)


def build_founder_checkin_email(first_name: str = 'there',
                                unsub_url: str = None) -> dict:
    """Founder-approved check-in copy. No 'I read your briefing'."""
    from drip_emails import (_branded_shell, _greeting_block, _para,
                             _signoff_alix)
    safe_first = (first_name or '').strip() or 'there'
    content = (
        _greeting_block(f"Hi {html.escape(safe_first)},")
        + ''.join(_para(p) for p in CHECKIN_PARAS)
        + _signoff_alix()
    )
    text = (f"Hi {safe_first},\n\n"
            + "\n\n".join(CHECKIN_PARAS)
            + "\n\nAlix")
    return {
        'subject': CHECKIN_SUBJECT,
        'html_body': _branded_shell(content, unsubscribe_url=unsub_url),
        'text_body': text,
    }


def _send_founder_checkin_step(db, user: dict, trigger: str,
                               sender=None, now: datetime = None) -> str:
    from email_service import signed_unsubscribe_url
    unsub = signed_unsubscribe_url(user['id'])
    built = build_founder_checkin_email(_first_name(user), unsub_url=unsub)
    return _send_lifecycle(
        db, user, FOUNDER_CHECKIN_CAMPAIGN, FOUNDER_CHECKIN_STEP,
        episode_id=FOUNDER_CHECKIN_EPISODE, trigger=trigger,
        subject=built['subject'], html_body=built['html_body'],
        text_body=built['text_body'], sender=sender, now=now,
        from_name='Alix at DailyNest')


def _last_checkin_at(db, user_id: str):
    """When Alix's note last went out, under the merged key or either of
    the two it replaced. The checkup email (5) reads this so the two never
    land inside 48 hours of each other."""
    stamps = []
    for step in (FOUNDER_CHECKIN_STEP,) + LEGACY_CHECKIN_STEPS:
        at = last_sent_at(db, user_id, FOUNDER_CHECKIN_CAMPAIGN, step,
                          FOUNDER_CHECKIN_EPISODE)
        if at:
            stamps.append(at)
    return max(stamps) if stamps else None


def _checkin_already_heard_from_alix(db, user_id: str) -> bool:
    """True once this customer has had the note, under its own key or
    either of the two it replaced. A customer mid-flight on the old
    two-note sequence has already heard from Alix; the merged note is not
    a second helping for them."""
    for step in (FOUNDER_CHECKIN_STEP,) + LEGACY_CHECKIN_STEPS:
        if already_sent(db, user_id, FOUNDER_CHECKIN_CAMPAIGN, step,
                        FOUNDER_CHECKIN_EPISODE):
            return True
    return False


def process_founder_checkin(db, now: datetime = None, sender=None) -> dict:
    """One note, +2h after the seventh briefing. No catch-up: ticks only
    exist for sends after this shipped. A quiet-start placeholder never
    ticks, so the note cannot land before she has seen real briefings."""
    counts = {}
    now = now or _now()
    for user in db.get_active_users():
        if not founder_checkin_applies(user):
            continue
        if _checkin_already_heard_from_alix(db, user['id']):
            continue
        ticks = db.list_lifecycle_sends(
            user['id'], FOUNDER_CHECKIN_CAMPAIGN, 'digest_day')
        if len(ticks) < FOUNDER_CHECKIN_TICKS:
            continue
        t = _parse_dt(ticks[FOUNDER_CHECKIN_TICKS - 1].get('created_at'))
        if t and (now - t) >= FOUNDER_CHECKIN_DELAY:
            out = _send_founder_checkin_step(
                db, user, 'briefing_7_plus_2h', sender=sender, now=now)
            counts[out] = counts.get(out, 0) + 1
    return counts


def process_onboarding_tips(db, now: datetime = None, sender=None) -> dict:
    """Emails 2–5 for users who completed onboarding after this shipped
    (onboarding_completed_at set). Email 1 is hook-only, never backfilled."""
    counts = {}
    now = now or _now()
    for user in db.get_active_users():
        if not user.get('onboarding_complete'):
            continue
        if _disconnected(user) or user.get('digests_stopped_at'):
            continue
        clock = _parse_dt(user.get('onboarding_completed_at'))
        if clock is None:
            continue
        if already_sent(db, user['id'], 'onboarding', 'catchup_6', CATCHUP_EPISODE):
            # Pause-cohort path owns 3–5 after Email 6; don't also fire
            # the new-customer clock.
            continue
        # 10:00-11:59 in HER timezone, or wait for the next tick (Alix,
        # 2026-09-06: "what if it's the 7pm send? they get it at 9pm?").
        # The gate was written that day and never called; Patricia Ryfa
        # got "Share the load" at 9:26pm ET on 2026-09-08 (Resend).
        if not _is_morning_send_hour(user.get('timezone'), now):
            continue
        if (now - clock) >= EMAIL3_DELAY:
            if user.get('sms_opted_in_at'):
                pass
            elif not already_sent(db, user['id'], 'onboarding', 'onboard_3', ONBOARD_EPISODE):
                out = _send_onboard_step(
                    db, user, 'onboard_3', 'onboarding_plus_4d',
                    build_texting_email, sender, now)
                counts[out] = counts.get(out, 0) + 1
        if (now - clock) >= EMAIL4_DELAY:
            if _household_sharing_configured(db, user):
                pass
            elif not already_sent(db, user['id'], 'onboarding', 'onboard_4', ONBOARD_EPISODE):
                out = _send_onboard_step(
                    db, user, 'onboard_4', 'onboarding_plus_9d',
                    build_household_email, sender, now)
                counts[out] = counts.get(out, 0) + 1
    return counts


def process_catchup(db, now: datetime = None, sender=None) -> dict:
    """Email 6. Default dry-run: log candidates, send nothing.

    Eligible: already got a briefing, never got Email 1 (pause cohort),
    not disconnected, not canceled, no open payment-dunning episode.
    After a real send, Emails 3–5 follow from the catch-up timestamp
    (not 1–2). If trial ends within 10 days, send 6 only."""
    now = now or _now()
    candidates = []
    for user in db.get_active_users():
        if not user.get('onboarding_complete'):
            continue
        if _disconnected(user) or user.get('digests_stopped_at'):
            continue
        if user.get('payment_dunning_episode_id'):
            continue
        if already_sent(db, user['id'], 'onboarding', 'onboard_1', ONBOARD_EPISODE):
            continue
        if already_sent(db, user['id'], 'onboarding', 'catchup_6', CATCHUP_EPISODE):
            continue
        if user.get('email_unsubscribed_at'):
            continue
        if _first_digest_at(db, user['id']) is None:
            continue
        candidates.append(user)
    print(f"[lifecycle-catchup] DRY_RUN n={len(candidates)} "
          f"execute={catchup_email_enabled()}")
    sent = {}
    if not catchup_email_enabled():
        return {'dry_run': len(candidates), 'would_send': [
            u.get('email') for u in candidates]}
    for user in candidates:
        if not _is_catchup_send_hour(user.get('timezone'), now):
            continue
        built = build_catchup_email(_first_name(user))
        out = _send_lifecycle(
            db, user, 'onboarding', 'catchup_6',
            episode_id=CATCHUP_EPISODE, trigger='crm_restart_catchup',
            subject=built['subject'], html_body=built['html_body'],
            text_body=built['text_body'], sender=sender, now=now)
        sent[out] = sent.get(out, 0) + 1
    # Post-catch-up tips 3–5 from Email 6 send time, same 10–11am local window.
    for user in db.get_active_users():
        sent6 = last_sent_at(db, user['id'], 'onboarding', 'catchup_6', CATCHUP_EPISODE)
        if sent6 is None:
            continue
        if _disconnected(user) or user.get('digests_stopped_at'):
            continue
        if user.get('email_unsubscribed_at'):
            continue
        if not _is_catchup_send_hour(user.get('timezone'), now):
            continue
        if _trial_ends_soon(db.get_user(user['id']) or user, now):
            continue
        if (now - sent6) >= EMAIL3_DELAY and not user.get('sms_opted_in_at'):
            if not already_sent(db, user['id'], 'onboarding', 'onboard_3', ONBOARD_EPISODE):
                out = _send_onboard_step(
                    db, user, 'onboard_3', 'catchup_plus_4d',
                    build_texting_email, sender, now)
                sent[out] = sent.get(out, 0) + 1
        if (now - sent6) >= EMAIL4_DELAY and not _household_sharing_configured(db, user):
            if not already_sent(db, user['id'], 'onboarding', 'onboard_4', ONBOARD_EPISODE):
                out = _send_onboard_step(
                    db, user, 'onboard_4', 'catchup_plus_9d',
                    build_household_email, sender, now)
                sent[out] = sent.get(out, 0) + 1
    sent['dry_run'] = 0
    return sent


def process_incomplete_signup(db, now: datetime = None, sender=None) -> dict:
    """Emails 10–12. Replaces the 24h incomplete-onboarding rescue when
    the onboarding flag is on. Does not send the old abandoned-billing
    card-ask (that stays its own processor; card-free already no-ops it)."""
    counts = {}
    now = _utc_naive(now)
    for user in db.get_active_users():
        if _grandfathered(user) or not user.get('email'):
            continue
        # All three incomplete-signup reminders share the same customer-local
        # window. Deferring here happens before any claim or founder notice.
        if not _is_morning_send_hour(user.get('timezone'), now):
            continue
        created = _parse_dt(user.get('created_at'))
        if created is None:
            continue
        has_gmail = _has_gmail(db, user['id'])
        onboarded = bool(user.get('onboarding_complete'))
        if not has_gmail:
            if not never_connected_signup_eligible(db, user):
                continue
            if (now - created) < EMAIL10_DELAY:
                continue
            if not already_sent(db, user['id'], 'signup', 'signup_10', SIGNUP_EPISODE):
                built = build_gmail_not_connected_email(_first_name(user), 1)
                out = _send_lifecycle(
                    db, user, 'signup', 'signup_10',
                    episode_id=SIGNUP_EPISODE, trigger='no_gmail_plus_2h',
                    subject=built['subject'], html_body=built['html_body'],
                    text_body=built['text_body'], sender=sender, now=now)
                if out in ('sent', 'send_failed', 'send_unknown', 'send_suppressed'):
                    try:
                        from founder_notify import queue_recovery_alert
                        queue_recovery_alert(
                            db, user, recovery_step='Gmail setup reminder 1',
                            subject=built['subject'],
                            result={'sent': 'sent', 'send_failed': 'failed',
                                    'send_unknown': 'unknown',
                                    'send_suppressed': 'suppressed'}[out],
                            next_step=('Nothing now. DailyNest will send the second setup reminder if Gmail is still not connected.'
                                       if out == 'sent' else
                                       'DailyNest could not confirm the provider receipt; it will not resend automatically.'
                                       if out == 'send_unknown' else
                                       'The provider suppressed this reminder; DailyNest will not resend it automatically.'
                                       if out == 'send_suppressed' else
                                       'DailyNest will retry this reminder; check Admin if it keeps failing.'),
                            now=now, event_step='signup_10')
                    except Exception as exc:
                        print(f"[Lifecycle] founder setup receipt failed for {user.get('email')}: {exc}")
                counts[out] = counts.get(out, 0) + 1
                continue
            sent10 = last_sent_at(db, user['id'], 'signup', 'signup_10', SIGNUP_EPISODE)
            if sent10 and (now - sent10) >= EMAIL11_DELAY:
                if not already_sent(db, user['id'], 'signup', 'signup_11', SIGNUP_EPISODE):
                    built = build_gmail_not_connected_email(_first_name(user), 2)
                    out = _send_lifecycle(
                        db, user, 'signup', 'signup_11',
                        episode_id=SIGNUP_EPISODE, trigger='no_gmail_next_morning',
                        subject=built['subject'], html_body=built['html_body'],
                        text_body=built['text_body'], sender=sender, now=now)
                    if out in ('sent', 'send_failed', 'send_unknown', 'send_suppressed'):
                        try:
                            from founder_notify import queue_recovery_alert
                            queue_recovery_alert(
                                db, user, recovery_step='Gmail setup reminder 2',
                                subject=built['subject'],
                                result={'sent': 'sent', 'send_failed': 'failed',
                                        'send_unknown': 'unknown',
                                        'send_suppressed': 'suppressed'}[out],
                                next_step=('Automatic setup reminders have stopped. Follow up personally if needed.'
                                           if out == 'sent' else
                                           'DailyNest could not confirm the provider receipt; it will not resend automatically.'
                                           if out == 'send_unknown' else
                                           'The provider suppressed this reminder; DailyNest will not resend it automatically.'
                                           if out == 'send_suppressed' else
                                           'DailyNest will retry this reminder; check Admin if it keeps failing.'),
                                now=now, event_step='signup_11')
                        except Exception as exc:
                            print(f"[Lifecycle] founder setup receipt failed for {user.get('email')}: {exc}")
                    counts[out] = counts.get(out, 0) + 1
            continue
        if onboarded:
            continue
        if (now - created) < EMAIL12_DELAY:
            continue
        if already_sent(db, user['id'], 'signup', 'signup_12', SIGNUP_EPISODE):
            continue
        built = build_onboarding_unfinished_email(_first_name(user))
        out = _send_lifecycle(
            db, user, 'signup', 'signup_12',
            episode_id=SIGNUP_EPISODE, trigger='gmail_onboarding_unfinished',
            subject=built['subject'], html_body=built['html_body'],
            text_body=built['text_body'], sender=sender, now=now)
        if out in ('sent', 'send_failed', 'send_unknown', 'send_suppressed'):
            try:
                from founder_notify import queue_recovery_alert
                queue_recovery_alert(
                    db, user, recovery_step='onboarding reminder',
                    subject=built['subject'],
                    result={'sent': 'sent', 'send_failed': 'failed',
                            'send_unknown': 'unknown',
                            'send_suppressed': 'suppressed'}[out],
                    next_step=('This setup reminder was submitted. Delivery is unconfirmed.'
                               if out == 'sent' else
                               'DailyNest could not confirm the provider receipt; it will not resend automatically.'
                               if out == 'send_unknown' else
                               'The provider suppressed this reminder; DailyNest will not resend it automatically.'
                               if out == 'send_suppressed' else
                               'DailyNest will retry this reminder; check Admin if it keeps failing.'),
                    now=now, event_step='signup_12')
            except Exception as exc:
                print(f"[Lifecycle] founder onboarding receipt failed for {user.get('email')}: {exc}")
        counts[out] = counts.get(out, 0) + 1
    return counts


def process_onboarding_lifecycle(db=None, now: datetime = None, sender=None) -> dict:
    """Hourly bundle: Alix check-in (new users only; cheap no-op otherwise)
    plus session-4 CRM when CRM_ONBOARDING_LIFECYCLE_ENABLED."""
    from database import Database
    db = db or Database()
    now = now or _now()
    out = {
        'founder_checkin': process_founder_checkin(db, now=now, sender=sender),
        # The three dated Tuesday letters. Own flag, own schedule; runs
        # whether or not the onboarding sequence below is enabled.
        'announce': process_announcement_schedule(db, now=now, sender=sender),
    }
    if not onboarding_lifecycle_enabled():
        out['skipped_disabled'] = True
        return out
    out['tips'] = process_onboarding_tips(db, now=now, sender=sender)
    out['catchup'] = process_catchup(db, now=now, sender=sender)
    out['incomplete'] = process_incomplete_signup(db, now=now, sender=sender)
    return out


# ---------------------------------------------------------------------------
# One-off feature announcements to EXISTING customers (2026-08-31)
#
# The onboarding sequence teaches texting (Email 3) and nothing teaches the
# schedule upload at all, so a customer who signed up before that sequence
# shipped has never been told about either. This is a one-shot letter per
# feature, deliberately NOT a new recurring drip.
#
# Sends through _send_lifecycle, so it inherits the unique-claim (a re-run
# can never double-send), the signed unsubscribe footer + List-Unsubscribe
# header, and the Resend idempotency key.
#
# NOT gated on CRM_EMAILS_PAUSED: that flag guards the automated nurture
# sequence. This is a founder-triggered one-off with an explicit execute
# step, the same posture as the 2026-07 SMS beta announcement.
#
# SUNSET: delete the builders, the processor and the admin route once both
# letters have gone out. A one-shot announcement has no steady state.
# ---------------------------------------------------------------------------
ANNOUNCE_CAMPAIGN = 'announce'
ANNOUNCE_EPISODE = '2026-08'
UPLOAD_URL = 'https://dailynest.io/upload'

# variant -> (step key, builder). The step key is half the idempotency key,
# so changing it re-sends to everyone. Don't.
ANNOUNCE_VARIANTS = ('upload_schedule', 'texting', 'recipient', 'dashboard')

# The Tuesday run (Alix, 2026-08-31). One letter a week, 10:00-11:59 in the
# customer's own timezone, three weeks, then done. A date that is missed —
# the box is down, the flag is off — is simply not sent: this is a seasonal
# announcement, not a queue, and a late "before the school year" letter is
# worse than none. Dates are the schedule; the claim is what stops a repeat.
ANNOUNCE_SCHEDULE = {
    date(2026, 9, 8): 'dashboard',      # the tour: everything, in one place
    date(2026, 9, 15): 'texting',       # the thing nobody knows we do
    date(2026, 9, 22): 'recipient',     # one line, and it makes them stickier
}
# 'upload_schedule' is BUILT and deliberately NOT on the schedule (Alix,
# 2026-09-06). The tour's own bullet — "Upload a schedule you want in your
# briefings" — already says the whole thing, and school calendars land in
# late August, so a late-September letter arrives after its moment. It stays
# available for a hand-run next August. Three letters, three Tuesdays, done.
ANNOUNCE_SEND_HOURS = (10, 11)


def _texting_number_label() -> str:
    """The number a parent texts, as a person would write it. Read at send
    time so a Twilio number change never ships a stale digit."""
    raw = (os.environ.get('TWILIO_PHONE_NUMBER') or '+18336325313').strip()
    digits = ''.join(ch for ch in raw if ch.isdigit())
    if len(digits) == 11 and digits.startswith('1'):
        d = digits[1:]
        return f"({d[:3]}) {d[3:6]}-{d[6:]}"
    return raw


def build_texting_announcement_email(first_name: str,
                                     signed_up: bool = False) -> dict:
    """Everyone gets this one (Alix, 2026-09-01): it is a how-to for the
    fall, not a sign-up pitch. The ending is the only thing that changes —
    a parent who already texts us gets the number; one who doesn't gets
    the setup button."""
    paras = [
        "Not everything about your kids arrives by email.",
        "The class WhatsApp thread. A flyer that came home in a backpack. "
        "A sign-up sheet taped to the school door. Something another parent "
        "mentions at pickup.",
        "Snap a photo, take a screenshot, or just type the thing you want "
        "to remember, and text it to DailyNest. We pull out the dates and "
        "the to-dos, and they land in your briefing alongside your school "
        "email.",
    ]
    if signed_up:
        number = _texting_number_label()
        paras.append(f"Your number is already set up. Text {number} any "
                     f"time, day or night.")
        cta_label, cta_url = 'See how it works', DASHBOARD_URL
    else:
        cta_label, cta_url = 'Set up texting', DASHBOARD_URL
    return {
        'subject': 'Text us the class WhatsApp thread',
        'html_body': _shell_html(first_name, paras, cta_label, cta_url,
                                 sign_off=TOUR_SIGN_OFF),
        'text_body': _shell_text(first_name, paras, cta_label, cta_url,
                                 sign_off=TOUR_SIGN_OFF),
    }


def build_upload_schedule_announcement_email(first_name: str) -> dict:
    paras = [
        "This year's school calendar, weekend soccer schedule, dance recital "
        "dates.",
        "If you have a schedule sitting in a PDF or behind a portal, you "
        "don't have to type it into your calendar manually.",
        "Upload it once, as a PDF or a screenshot, and we pull out every "
        "date. Those days then show up in your briefing as they get close, "
        "with everything else that week.",
    ]
    return {
        'subject': 'Upload the schedule once',
        'html_body': _shell_html(first_name, paras, 'Upload a schedule',
                                 UPLOAD_URL, sign_off=TOUR_SIGN_OFF),
        'text_body': _shell_text(first_name, paras, 'Upload a schedule',
                                 UPLOAD_URL, sign_off=TOUR_SIGN_OFF),
    }


def build_recipient_announcement_email(first_name: str) -> dict:
    """For a household where the briefing goes to one person only."""
    paras = [
        "Right now your briefing goes to you and nobody else.",
        "It can go to a partner, a sitter, a grandparent, anyone who does "
        "pickup or needs to know about picture day. They get the same email "
        "at the same time, and they don't need a DailyNest account.",
        "Less \u201cI thought you saw that email.\u201d",
    ]
    return {
        'subject': 'Add someone to your briefing',
        'html_body': _shell_html(first_name, paras, 'Add someone',
                                 DASHBOARD_URL, sign_off=TOUR_SIGN_OFF),
        'text_body': _shell_text(first_name, paras, 'Add someone',
                                 DASHBOARD_URL, sign_off=TOUR_SIGN_OFF),
    }


def build_dashboard_announcement_email(first_name: str) -> dict:
    """The Sep 8 letter for existing customers: the same tour, subject
    'DailyNest Tour'."""
    return build_welcome_email(first_name, returning=True)


ANNOUNCE_BUILDERS = {
    'texting': build_texting_announcement_email,
    'upload_schedule': build_upload_schedule_announcement_email,
    'recipient': build_recipient_announcement_email,
    'dashboard': build_dashboard_announcement_email,
}


def build_announcement(db, variant: str, user: dict) -> dict:
    """One letter for one customer. The checkup reads their own account
    back to them, so it needs the rows, not just a first name."""
    if variant == 'checkup':
        try:
            children = db.get_user_children(user['id'])
        except Exception:
            children = []
        try:
            recipients = db.get_user_recipients(user['id'])
        except Exception:
            recipients = []
        return build_checkup_for_customer(user, children, recipients)
    if variant == 'texting':
        return build_texting_announcement_email(
            _first_name(user), signed_up=bool(user.get('sms_opted_in_at')))
    return ANNOUNCE_BUILDERS[variant](_first_name(user))


def announcement_recipients(db, variant: str, now: datetime = None,
                            min_account_age_days: int = 14) -> list:
    """Active, onboarded customers who should get this one-off letter.

    Every exclusion here is someone the letter would be wrong for:
      - half-signed-up accounts (the rescue funnel owns those)
      - anyone who unsubscribed or stopped their digest
      - a dead Gmail token (the reconnect sequence owns them; a feature
        letter on top of "your inbox is broken" reads badly)
      - accounts younger than min_account_age_days, who are still inside
        the onboarding sequence and would get this on top of it
      - for the texting letter, anyone who already got onboarding Email 3,
        which says the same thing
    Already-sent is NOT filtered here: the unique claim in _send_lifecycle
    is the authority, so a crashed run resumes without double-sending.
    """
    now = now or _now()
    return [u for u in db.get_active_users()
            if announcement_exclusion(db, variant, u, now,
                                      min_account_age_days) is None]


def announcement_exclusion(db, variant: str, user: dict, now: datetime,
                           min_account_age_days: int = 14):
    """Why this customer is NOT getting this letter, in plain words, or
    None if they are.

    This is the single definition of the audience: announcement_recipients
    is a filter over it, and the queue page reports it. A page computed any
    other way is decoration -- it could say one thing while the sender did
    another, which is exactly the gap that let Aug 31 happen.
    """
    if not user.get('onboarding_complete'):
        return 'never finished signing up'
    if user.get('email_unsubscribed_at'):
        return 'unsubscribed'
    if user.get('digests_stopped_at'):
        return 'stopped their briefings'
    if _disconnected(user):
        return 'Gmail is disconnected'
    created = _parse_dt(user.get('created_at'))
    if created is not None and (now - created).days < min_account_age_days:
        return (f'joined {(now - created).days} days ago, still inside the '
                f'new-customer sequence')
    if not (user.get('email') or '').strip():
        return 'no email address on file'
    # Don't say the same thing twice: onboarding Email 5 is the checkup.
    # The texting letter is deliberately NOT twinned with Email 3: that
    # one was a sign-up pitch, this one is a how-to for the fall, and
    # Alix wants it in front of people who already text us too.
    if variant == 'recipient':
        try:
            if db.get_user_recipients(user['id']):
                return 'already shares their briefing with someone'
        except Exception:
            return 'could not read their recipients, so assumed shared'
    # The welcome IS the tour (Alix, 2026-09-07: "make sure users who get
    # the new welcome email don't get the tour"). The 14-day age rule
    # already keeps most of them out; this is the explicit one, so a
    # customer who got the welcome on day 1 never sees the same letter
    # again under a second subject, however old the account gets.
    _twin = {'recipient': 'onboard_4', 'dashboard': 'onboard_1'}.get(variant)
    if _twin and already_sent(db, user['id'], 'onboarding', _twin,
                              ONBOARD_EPISODE):
        return 'already got the same thing as a new customer'
    if already_sent(db, user['id'], ANNOUNCE_CAMPAIGN, variant,
                    ANNOUNCE_EPISODE):
        return 'already got this letter'
    return None


# ---------------------------------------------------------------------------
# THE QUEUE: what goes out in the next seven days, and to whom.
#
# On 31 August a letter reached 38 customers and the only thing anyone could
# have read beforehand was a log line saying n=1. The number was true and
# useless: it counted people due for that letter and said nothing about the
# three follow-ons riding off its send date. Nobody could have caught it,
# because there was nowhere to look.
#
# This is the somewhere to look. It answers one question -- who gets what in
# the next seven days, and why -- and it is built out of the SAME functions
# that decide the real sends (announcement_exclusion, the Email 3/4 clocks,
# the flag readers). It cannot report an audience the sender would not use,
# because it does not have its own idea of the audience.
#
# It also reports every person NOT getting each letter, grouped by reason.
# That half is the point: "why is nobody excluded" is the question that
# catches a broken filter, and "why is EVERYONE getting this" is the question
# that would have caught Aug 31.
#
# Read-only. It sends nothing and writes nothing.
# ---------------------------------------------------------------------------
QUEUE_HORIZON_DAYS = 7


def _queue_person(user):
    return {'email': user.get('email'), 'name': _first_name(user)}


def queue_next_7_days(db=None, now: datetime = None,
                      horizon_days: int = QUEUE_HORIZON_DAYS,
                      min_account_age_days: int = 14) -> dict:
    """Every letter due in the window, with its real audience."""
    from database import Database
    db = db or Database()
    now = now or _now()
    horizon = now + timedelta(days=horizon_days)

    try:
        users = list(db.get_active_users())
    except Exception as e:
        return {'error': f'could not read the customer list: {e}'}

    letters = []

    # ---- the one-off Tuesday letters -------------------------------- #
    announce_on = feature_announce_enabled()
    for when, variant in sorted(ANNOUNCE_SCHEDULE.items()):
        when_dt = datetime(when.year, when.month, when.day)
        if not (now.date() <= when <= horizon.date()):
            continue
        going, held = [], {}
        for user in users:
            why = announcement_exclusion(db, variant, user, when_dt,
                                         min_account_age_days)
            if why is None:
                going.append(_queue_person(user))
            else:
                held.setdefault(why, []).append(user.get('email'))
        letters.append({
            'date': when.isoformat(),
            'what': variant,
            'subject': _queue_subject(db, variant, going, users),
            'sends_in_their_morning': '10am-noon, their own timezone',
            'will_actually_send': announce_on,
            'blocked_by': None if announce_on else 'FEATURE_ANNOUNCE_ENABLED is off',
            'going_to': going,
            'count': len(going),
            'not_going_to': {k: {'count': len(v), 'who': sorted(v)}
                             for k, v in sorted(held.items())},
        })

    # ---- the new-customer letters, per person ----------------------- #
    onboarding_on = onboarding_lifecycle_enabled()
    incomplete_due = {'signup_10': [], 'signup_11': []}
    for user in users:
        if not never_connected_signup_eligible(db, user):
            continue
        created = _parse_dt(user.get('created_at'))
        if created is None:
            continue
        try:
            sent10 = last_sent_at(
                db, user['id'], 'signup', 'signup_10', SIGNUP_EPISODE)
        except Exception:
            continue
        if sent10 is None:
            step, when_dt = 'signup_10', created + EMAIL10_DELAY
        else:
            try:
                sent11 = last_sent_at(
                    db, user['id'], 'signup', 'signup_11', SIGNUP_EPISODE)
            except Exception:
                continue
            if sent11 is not None:
                continue
            step, when_dt = 'signup_11', sent10 + EMAIL11_DELAY
        if when_dt <= horizon:
            person = _queue_person(user)
            person['date'] = max(now, when_dt).date().isoformat()
            incomplete_due[step].append(person)
    for step, label in (('signup_10', 'finish setup'),
                        ('signup_11', 'finish setup reminder')):
        due = incomplete_due[step]
        if due:
            letters.append({
                'date': min(p['date'] for p in due),
                'what': f'new customer: {label}',
                'subject': build_gmail_not_connected_email(
                    'there', 1 if step == 'signup_10' else 2)['subject'],
                'sends_in_their_morning': '10am-noon, their own timezone',
                'will_actually_send': onboarding_on,
                'blocked_by': (None if onboarding_on else
                               'CRM_ONBOARDING_LIFECYCLE_ENABLED is off'),
                'going_to': sorted(due, key=lambda p: p['date']),
                'count': len(due),
                'not_going_to': {},
            })
    for step, delay, label in (('onboard_3', EMAIL3_DELAY, 'texting'),
                               ('onboard_4', EMAIL4_DELAY, 'household')):
        due = []
        for user in users:
            if not user.get('onboarding_complete'):
                continue
            if _disconnected(user) or user.get('digests_stopped_at'):
                continue
            clock = _parse_dt(user.get('onboarding_completed_at'))
            if clock is None:
                continue
            when_dt = clock + delay
            if not (now <= when_dt <= horizon):
                continue
            if already_sent(db, user['id'], 'onboarding', step, ONBOARD_EPISODE):
                continue
            person = _queue_person(user)
            person['date'] = when_dt.date().isoformat()
            due.append(person)
        if due:
            letters.append({
                'date': min(p['date'] for p in due),
                'what': f'new customer: {label}',
                'subject': None,
                'sends_in_their_morning': '10am-noon, their own timezone',
                'will_actually_send': onboarding_on,
                'blocked_by': (None if onboarding_on
                               else 'CRM_ONBOARDING_LIFECYCLE_ENABLED is off'),
                'going_to': sorted(due, key=lambda p: p['date']),
                'count': len(due),
                'not_going_to': {},
            })

    letters.sort(key=lambda l: l['date'])
    total = sum(l['count'] for l in letters if l['will_actually_send'])
    return {
        'today': now.date().isoformat(),
        'through': horizon.date().isoformat(),
        'customers_considered': len(users),
        'letters_due': len(letters),
        'people_who_will_actually_get_mail': total,
        'letters': letters,
        'switches': {
            'FEATURE_ANNOUNCE_ENABLED': announce_on,
            'CRM_ONBOARDING_LIFECYCLE_ENABLED': onboarding_on,
            'CRM_CATCHUP_EMAIL_ENABLED': catchup_email_enabled(),
            'FOUNDER_CHECKIN_ENABLED': founder_checkin_enabled(),
        },
    }


def _queue_subject(db, variant, going, users):
    """The subject line, built for a real person on the list so it is the
    one they will actually receive -- the texting letter has two endings."""
    try:
        if going:
            addr = going[0]['email']
            for u in users:
                if (u.get('email') or '') == addr:
                    return build_announcement(db, variant, u)['subject']
        return build_announcement(db, variant, {'email': 'x@example.com',
                                                'display_name': 'Sarah'})['subject']
    except Exception:
        return None


def process_feature_announcement(db=None, variant: str = 'texting',
                                 execute: bool = False, limit: int = None,
                                 min_account_age_days: int = 14,
                                 now: datetime = None, sender=None) -> dict:
    """One-off feature letter. DRY RUN unless execute=True."""
    if variant not in ANNOUNCE_VARIANTS:
        return {'error': f'unknown variant {variant}',
                'variants': list(ANNOUNCE_VARIANTS)}
    from database import Database
    db = db or Database()
    now = now or _now()
    users = announcement_recipients(
        db, variant, now=now, min_account_age_days=min_account_age_days)
    if limit:
        users = users[:limit]
    if not execute:
        return {'variant': variant, 'dry_run': True, 'eligible': len(users),
                'would_send': [u.get('email') for u in users]}
    counts = {}
    for user in users:
        built = build_announcement(db, variant, user)
        outcome = _send_lifecycle(
            db, user, ANNOUNCE_CAMPAIGN, variant,
            episode_id=ANNOUNCE_EPISODE, trigger=f'announce_{variant}',
            subject=built['subject'], html_body=built['html_body'],
            text_body=built['text_body'], sender=sender, now=now,
            from_name=TOUR_FROM_NAME)
        counts[outcome] = counts.get(outcome, 0) + 1
    return {'variant': variant, 'dry_run': False, 'attempted': len(users),
            'counts': counts}


# ---------------------------------------------------------------------------
# The 60-second checkup, for a customer who has been here a while (2026-08-31)
#
# Email 5 (build_checkup_email) asks four generic questions and names nothing,
# which is fine two weeks in but weak for someone who signed up in the spring:
# the answer to "are all the right children listed?" is only useful if we show
# her what we have. This variant reads the account back to her — kids, grades,
# school, delivery time, who else gets it — so a wrong row is visible without
# opening anything.
#
# Timed for back-to-school on purpose: grades and schools go stale exactly
# once a year, and this is the week.
#
# Every value here is customer-entered, so every value is escaped.
# ---------------------------------------------------------------------------
def _kid_line(child: dict) -> str:
    """'Brooks — 7th grade at Heritage', degrading as fields go missing."""
    from database import grade_label_for
    name = (child.get('name') or '').strip()
    grade = grade_label_for(child.get('grade'))
    school = (child.get('school') or '').strip()
    if grade and school:
        tail = f"{grade} at {school}"
    elif grade:
        tail = grade
    elif school:
        tail = f"{school} (no grade on file)"
    else:
        tail = 'no grade or school on file'
    return f"{name} — {tail}"


def _digest_time_label(raw) -> str:
    """'19:00' -> '7:00 PM'. Falls back to whatever is stored."""
    text = str(raw or '').strip()
    try:
        hh, mm = text.split(':')[:2]
        hour = int(hh)
        suffix = 'AM' if hour < 12 else 'PM'
        display = hour % 12 or 12
        return f"{display}:{int(mm):02d} {suffix}"
    except Exception:
        return text or 'your usual time'


def build_checkup_for_customer(user: dict, children: list,
                               recipients: list = None) -> dict:
    """The checkup with this family's own details read back to them."""
    kids = [c for c in (children or []) if (c.get('name') or '').strip()]
    kid_lines = [_kid_line(c) for c in kids]
    recipients = [r for r in (recipients or [])
                  if (r.get('email') or '').strip()]

    if kid_lines:
        roster_html = ('<strong>On file for your family:</strong><br>'
                       + '<br>'.join(html.escape(l) for l in kid_lines))
        roster_text = ('On file for your family:\n'
                       + '\n'.join(kid_lines))
    else:
        roster_html = roster_text = (
            "We don't have any children on file for you yet, which means "
            "your briefing is working with less than it could be.")

    time_label = _digest_time_label(user.get('digest_time'))
    if recipients:
        names = [(r.get('name') or r.get('email') or '').strip()
                 for r in recipients]
        who = ', '.join(html.escape(n) for n in names)
        who_text = ', '.join(names)
        delivery_html = (f"Your briefing arrives at {html.escape(time_label)}, "
                         f"and it also goes to {who}.")
        delivery_text = (f"Your briefing arrives at {time_label}, and it also "
                         f"goes to {who_text}.")
    else:
        delivery_html = (f"Your briefing arrives at {html.escape(time_label)}, "
                         f"and you're the only one getting it.")
        delivery_text = delivery_html

    closing = ("If a grade moved up, a school changed, or someone else should "
               "be seeing this too, it takes about a minute to fix.")
    opening = ("The school year just turned over, so it's worth thirty "
               "seconds on what DailyNest has on file for your family.")

    return {
        'subject': 'A 60-second checkup before the school year',
        'html_body': _shell_html(
            _first_name(user), [opening, roster_html, delivery_html, closing],
            'Check my details', DASHBOARD_URL),
        'text_body': _shell_text(
            _first_name(user), [opening, roster_text, delivery_text, closing],
            'Check my details', DASHBOARD_URL),
    }


def feature_announce_enabled() -> bool:
    """FEATURE_ANNOUNCE_ENABLED. Default OFF: the Tuesday run does not send.

    Read at call time, so unsetting it in Render stops the remaining weeks
    without a deploy. Deliberately NOT chained to CRM_EMAILS_PAUSED — that
    flag guards the automated nurture sequence, and these are three dated
    letters Alix approved one at a time.
    """
    try:
        return (os.environ.get('FEATURE_ANNOUNCE_ENABLED') or '').strip(
        ).lower() in ('1', 'true', 'yes', 'on')
    except Exception:
        return False


def _is_announce_send_hour(timezone_str: str, now: datetime = None) -> bool:
    """True during 10:00-11:59 in the customer's own timezone.

    Same fail-closed shape as _is_catchup_send_hour, minus the weekday test:
    the schedule already names the day, and a Tuesday cannot be a weekend.
    """
    import pytz
    if now is None:
        now_utc = datetime.now(pytz.utc)
    elif now.tzinfo is None:
        now_utc = pytz.utc.localize(now)
    else:
        now_utc = now
    tz_name = (timezone_str or '').strip() or 'America/New_York'
    try:
        local_dt = now_utc.astimezone(pytz.timezone(tz_name))
    except Exception:
        try:
            local_dt = now_utc.astimezone(pytz.timezone('America/New_York'))
        except Exception:
            return False
    return (local_dt.date() == _scheduled_local_date(now_utc)
            and local_dt.hour in ANNOUNCE_SEND_HOURS)


def _scheduled_local_date(now_utc) -> Optional[date]:
    """The scheduled date this moment could belong to.

    A customer in Los Angeles hits 10am local at 17:00 UTC the same day, so
    the UTC date is the right key; a customer far enough east that their
    10am falls on the previous UTC day is covered by checking both.
    """
    today = now_utc.date()
    for candidate in (today, today + timedelta(days=1)):
        if candidate in ANNOUNCE_SCHEDULE:
            return candidate
    return None


def scheduled_variant_for(now: datetime = None) -> Optional[str]:
    """Which letter, if any, this moment belongs to."""
    import pytz
    if now is None:
        now_utc = datetime.now(pytz.utc)
    elif now.tzinfo is None:
        now_utc = pytz.utc.localize(now)
    else:
        now_utc = now
    scheduled = _scheduled_local_date(now_utc)
    return ANNOUNCE_SCHEDULE.get(scheduled) if scheduled else None


def process_announcement_schedule(db=None, now: datetime = None,
                                  sender=None) -> dict:
    """Hourly. On a scheduled Tuesday, send that week's letter to the
    customers whose local clock is in the 10am window right now.

    Everything that makes this safe is already in place: the unique claim
    means a customer can be reached once and only once per letter, the
    eligibility pass drops anyone who unsubscribed, stopped, or is too new,
    and a letter's own twin check drops anyone the onboarding sequence
    already told.
    """
    variant = scheduled_variant_for(now)
    if variant is None:
        return {'scheduled': False}
    if not feature_announce_enabled():
        return {'scheduled': True, 'variant': variant, 'skipped_disabled': True}
    from database import Database
    db = db or Database()
    due = [u for u in announcement_recipients(db, variant, now=now)
           if _is_announce_send_hour(u.get('timezone'), now)]
    counts = {}
    for user in due:
        built = build_announcement(db, variant, user)
        outcome = _send_lifecycle(
            db, user, ANNOUNCE_CAMPAIGN, variant,
            episode_id=ANNOUNCE_EPISODE, trigger=f'announce_{variant}',
            subject=built['subject'], html_body=built['html_body'],
            text_body=built['text_body'], sender=sender, now=now,
            from_name=TOUR_FROM_NAME)
        counts[outcome] = counts.get(outcome, 0) + 1
    if counts:
        print(f"[announce] {variant} {counts}")
    return {'scheduled': True, 'variant': variant, 'due': len(due),
            'counts': counts}
