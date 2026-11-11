"""
Email sending service for DailyNest.
Uses Resend API to send digest emails instead of user's Gmail.
"""

import os
import time
import threading
import hmac
import hashlib
import html as html_lib
import re
import requests


RESEND_API_URL = 'https://api.resend.com/emails'
FROM_EMAIL = os.environ.get('FROM_EMAIL', 'digest@dailynest.io')
FROM_NAME = os.environ.get('FROM_NAME', 'DailyNest')


def gmail_renewal_link(user_id: str, expiry_date: str = '',
                       base_url: str = 'https://dailynest.io') -> str:
    """The account-bound, signed one-tap link (`/renew-gmail/<token>`).

    One minting site for the warning emails, the in-letter banner and the
    dashboard button, so every surface opens the same Google screen for
    the same account. The payload carries the deadline when one is known,
    which is how the callback knows which cycle it closes."""
    from itsdangerous import URLSafeTimedSerializer
    from urllib.parse import quote

    secret = os.environ.get('SECRET_KEY')
    if not secret:
        raise RuntimeError('SECRET_KEY is required for Gmail renewal links')
    payload = {'user_id': str(user_id), 'expiry_date': expiry_date} if expiry_date else str(user_id)
    token = URLSafeTimedSerializer(secret, salt='gmail-renewal-v1').dumps(payload)
    return f"{base_url.rstrip('/')}/renew-gmail/{quote(token, safe='')}"


def gmail_renewal_email(user_id: str, first_name: str = '', kid_name: str = '',
                        base_url: str = 'https://dailynest.io',
                        expiry_date: str = '') -> dict:
    """Return the short, account-specific renewal message for an existing user."""
    url = gmail_renewal_link(user_id, expiry_date=expiry_date, base_url=base_url)
    greeting = f"Hi {first_name.strip().split()[0]}," if first_name.strip() else 'Hi,'
    greeting_html = html_lib.escape(greeting)
    child = ' '.join(kid_name.split())
    school_emails = (f"{child}’s school and activity emails" if child
                     else 'school and activity emails')
    subject = 'Keep your daily briefing coming'
    text = (f"{greeting}\n\nGoogle may send you an email saying DailyNest’s access "
            f"to your Gmail will expire soon. It’s a 6-month routine check-in.\n\n"
            f"To keep {school_emails} in your briefing, tap below and confirm "
            f"with Google.\n\nKeep my briefing coming: {url}\n\n"
            f"Questions? Just reply here.\n\nDailyNest")
    html = (f'<div style="font-family:Arial,sans-serif;font-size:16px;line-height:1.5;'
            f'color:#222;max-width:520px;margin:auto"><p>{greeting_html}</p>'
            f'<p>Google may send you an email saying DailyNest’s access to your '
            f'Gmail will expire soon. It’s a 6-month routine check-in.</p>'
            f'<p>To keep {html_lib.escape(school_emails)} in your briefing, '
            f'tap below and confirm with Google.</p>'
            f'<p><a href="{html_lib.escape(url, quote=True)}" '
            f'style="display:inline-block;background:#25483f;color:#fff;padding:14px 22px;'
            f'border-radius:6px;text-decoration:none;font-weight:bold">Keep my briefing coming</a></p>'
            f'<p>Questions? Just reply here.</p><p>DailyNest</p></div>')
    return {'subject': subject, 'html': html, 'text': text, 'url': url}


def build_gmail_renewal_outreach_email(user_id: str, stage: int,
                                       first_name: str = '', kid_name: str = '',
                                       expiry_date: str = '',
                                       deadline_unknown: bool = False) -> dict:
    """Build the founder-reviewed renewal sequence with an account-bound link.

    Alix authorized campaign operation on October 20. Stage release switches
    remain available to stop either follow-up independently.
    """
    if stage not in (1, 2, 3) or not expiry_date:
        raise ValueError('stage and expiry_date are required')
    renewal_url = gmail_renewal_email(
        user_id, base_url='https://dailynest.io', expiry_date=expiry_date)['url']
    child = ' '.join((kid_name or '').split())
    possessive = f"{child}'s" if child else 'your'
    name = (first_name or '').strip().split(' ')[0] or 'there'
    if stage == 1:
        subject = 'Keep your DailyNest emails coming'
        preview = f"A quick Google check-in for {possessive} DailyNest emails"
        lead = ("Google may email you about a six month check-in for DailyNest's "
                "Gmail access. If Google's access lapses, your DailyNest emails stop.")
    elif stage == 2:
        subject = _one_line(f"Still need your OK for {possessive} DailyNest emails")
        preview = "Renew DailyNest's Gmail access with Google"
        lead = ("Google's deadline to renew DailyNest's Gmail access is coming up. "
                "If it lapses, your DailyNest emails stop.")
    else:
        subject = _one_line(f"Last reminder: {possessive} DailyNest emails could stop soon")
        preview = "Renew DailyNest's Gmail access with Google"
        lead = ("Last reminder: renew DailyNest's Gmail access with Google before "
                "it ends. If it lapses, your DailyNest emails stop.")
    if deadline_unknown and stage == 2:
        lead = ('A quick reminder to confirm DailyNest’s Gmail access with Google '
                'so your emails keep coming.')
    elif deadline_unknown and stage == 3:
        subject = 'One last reminder to keep DailyNest connected'
        lead = 'One last reminder to confirm DailyNest’s Gmail access with Google.'
    instruction = ('On Google\'s screen, check "ongoing access" if offered so Google '
                   'won\'t ask again, then tap Continue.')
    confirmed = ('\n\nAlready confirmed with Google? You’re all set.'
                 if stage in (2, 3) else '')
    text = (f"Hi {name},\n\n{lead}\n\nTap below so {possessive} emails keep coming.\n\n"
            f"Keep DailyNest coming: {renewal_url}\n"
            f"Button not working? Tap here: {renewal_url}\n\n{instruction}{confirmed}\n\n"
            "Questions? Just reply here.\n\nDailyNest")
    safe = lambda value: html_lib.escape(value, quote=True)
    html = (f'<div style="display:none;max-height:0;overflow:hidden">{safe(preview)}</div>'
            '<div style="font-family:Arial,sans-serif;font-size:16px;line-height:1.5;'
            'color:#222;max-width:520px;margin:auto">'
            f'<p>Hi {safe(name)},</p><p>{safe(lead)}</p>'
            f'<p>Tap below so {safe(possessive)} emails keep coming.</p>'
            f'<p><a href="{safe(renewal_url)}" style="display:inline-block;'
            'background:#4A7AE5;color:#fff;padding:14px 22px;border-radius:30px;'
            'text-decoration:none;font-weight:bold">Keep DailyNest coming</a></p>'
            f'<p>Button not working? <a href="{safe(renewal_url)}">Tap here</a></p>'
            f'<p>{safe(instruction)}</p>'
            + (f'<p>{safe(confirmed.strip())}</p>' if confirmed else '')
            + '<p>Questions? Just reply here.</p>'
            '<p>DailyNest</p></div>')
    return {'subject': subject, 'preview': preview, 'html': html,
            'text': text, 'url': renewal_url}


def build_gmail_recovery_email(user_id, stage, first_name='', event_date=''):
    """An explicit reconnection rescue; event_date is not a Google deadline."""
    if stage not in (1, 2) or not event_date:
        raise ValueError('recovery stage and event date required')
    url = gmail_renewal_email(user_id, expiry_date=event_date)['url']
    name = (first_name or '').strip().split(' ')[0] or 'there'
    subject = 'Reconnect Gmail to restart your DailyNest emails'
    preview = 'A quick step to get your DailyNest emails coming again'
    lead = ('DailyNest has lost access to your Gmail, so your DailyNest emails have stopped. '
            'Tap below to reconnect.')
    instruction = ('On Google\'s screen, check "ongoing access" if offered so Google won\'t '
                   'ask again, then tap Continue.')
    confirmed = 'Already confirmed with Google? You’re all set.' if stage == 2 else ''
    text = (f'Hi {name},\n\n{lead}\n\nReconnect DailyNest: {url}\n'
            f'Button not working? Tap here: {url}\n\n{instruction}\n\n'
            + (confirmed + '\n\n' if confirmed else '')
            + 'Questions? Just reply here.\n\nDailyNest')
    safe = lambda value: html_lib.escape(value, quote=True)
    html = (f'<div style="display:none;max-height:0;overflow:hidden">{safe(preview)}</div>'
            '<div style="font-family:Arial,sans-serif;font-size:16px;line-height:1.5;'
            'color:#222;max-width:520px;margin:auto">'
            f'<p>Hi {safe(name)},</p><p>{safe(lead)}</p>'
            f'<p><a href="{safe(url)}" style="display:inline-block;background:#4A7AE5;'
            'color:#fff;padding:14px 22px;border-radius:30px;text-decoration:none;'
            'font-weight:bold">Reconnect DailyNest</a></p>'
            f'<p>Button not working? <a href="{safe(url)}">Tap here</a></p>'
            f'<p>{safe(instruction)}</p>'
            + (f'<p>{safe(confirmed)}</p>' if confirmed else '')
            + '<p>Questions? Just reply here.</p><p>DailyNest</p></div>')
    return {'subject': subject, 'preview': preview, 'text': text, 'html': html, 'url': url}


def signed_unsubscribe_url(user_id: str, base_url: str = 'https://dailynest.io') -> str:
    """Build a tamper-proof per-user one-click unsubscribe URL.

    Mirrors the HMAC signed-link pattern used for the digest "View source
    email" / On Deck links (digest_sender.signed_email_url): the token binds
    this user_id to the server SECRET_KEY so a leaked link can't be forged
    for, or replayed against, a different account.

    URL format: {base_url}/unsubscribe?u={user_id}&t={hmac}

    This opt-out governs marketing/announcement emails only, never the paid
    daily digest.
    """
    if not user_id:
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"unsub:{user_id}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return f"{base_url.rstrip('/')}/unsubscribe?u={user_id}&t={sig}"


def verify_unsubscribe_token(user_id: str, token: str) -> bool:
    """Counterpart used by the /unsubscribe route."""
    if not user_id or not token:
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"unsub:{user_id}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def holder_unsubscribe_fix_enabled() -> bool:
    """HOLDER_UNSUBSCRIBE_FIX (kill switch, unset = ON since 2026-10-07).
    Gates the ACCOUNT HOLDER's unsubscribe path end to end.

    Founder 2026-10-07: every customer email carries a working unsubscribe
    link. With the flag off, a holder's tokenized link only reached the
    announcement-only page ("Your daily digest keeps arriving as usual"), so
    it could not stop the emails it sat under. Set `0` to restore that.

    Two defects ship today, both confirmed from the bytes of a real delivered
    digest (2026-07-29, rjbrummer@gmail.com had to email the founder because
    the button did nothing):

      1. The v2 digest footer renders a BARE `{base}/unsubscribe` with no
         ?u=&t=, and the route requires both, so every account holder who
         clicks it gets "This link didn't work".
      2. Even tokenized, /unsubscribe only governs ANNOUNCEMENT blasts. Its
         own copy says "Your daily digest keeps arriving as usual". A parent
         who wants the DIGEST to stop has no way to stop it.

    ON (default): the holder's footer link carries their signed token, the
    holder's List-Unsubscribe header points at the same working URL, and the
    /unsubscribe page becomes a GET-safe choice page (pause for a vacation /
    pause for summer / cancel last, with a why-survey and a free-year stay
    offer) whose POST applies exactly one action.

    OFF (`0`): every rendered byte, every header, and every route branch is
    what shipped before 2026-10-07, including the GET-mutates behavior for
    announcement-email links. Rollback is setting this one var to 0.

    Read at call time so a Render env flip takes effect on the next digest and
    the next request, no redeploy. Same idiom as RECIPIENT_UNSUBSCRIBE_ENABLED.
    Deliberately SEPARATE from that flag: the recipient path shipped first and
    must be able to stay on while this one is rolled back.
    """
    v = (os.environ.get('HOLDER_UNSUBSCRIBE_FIX') or '').strip().lower()
    return v not in ('0', 'false', 'no', 'off')


def recipient_unsubscribe_enabled() -> bool:
    """RECIPIENT_UNSUBSCRIBE_ENABLED. Gates the VISIBLE in-body
    "Unsubscribe" footer link in a digest RECIPIENT's copy.

    Kill switch (2026-08-25): unset / empty = ON. A partner clicking
    Unsubscribe used to land on "This link didn't work" because the
    footer still pointed at the account-holder /unsubscribe page
    (akafenbaum / Jordan, 2026-08-25). Set to 0/false/no/off to restore
    that dead footer. Rollback = 0.

    ON = a recipient's copy gets their own tokenized
    /unsubscribe/recipient link, which actually stops their digest.

    Deliberately does NOT gate the per-recipient List-Unsubscribe HEADER — that
    shipped 2026-07-03 and is already live; darkening it here would be a
    regression on deploy rather than on rollback.

    Read at call time so a Render env flip takes effect on the next digest, no
    redeploy. Sunset: delete once this is the only footer, or keep as a
    never-rewrite kill switch.
    """
    v = (os.environ.get('RECIPIENT_UNSUBSCRIBE_ENABLED') or '').strip().lower()
    return v not in ('0', 'false', 'no', 'off')


def signed_recipient_unsubscribe_url(recipient_id: str,
                                     base_url: str = 'https://dailynest.io') -> str:
    """Build a tamper-proof one-click unsubscribe URL for a DIGEST RECIPIENT
    (a co-parent / nanny who receives someone's digest but has no account).

    Distinct from signed_unsubscribe_url (keyed to a user_id, governs marketing
    only): this is keyed to the digest_recipients row id and, when followed,
    DEACTIVATES that recipient (is_active=0) so the digest stops. It is the
    self-serve opt-out a recipient never had — the digest's old List-Unsubscribe
    pointed at /settings, which needs the account holder's login. Bound to
    SECRET_KEY so a leaked link can't be forged for another recipient.

    URL format: {base_url}/unsubscribe/recipient?r={recipient_id}&t={hmac}
    """
    if not recipient_id:
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"unsub-recipient:{recipient_id}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return f"{base_url.rstrip('/')}/unsubscribe/recipient?r={recipient_id}&t={sig}"


def verify_recipient_unsubscribe_token(recipient_id: str, token: str) -> bool:
    """Counterpart used by the /unsubscribe/recipient route."""
    if not recipient_id or not token:
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"unsub-recipient:{recipient_id}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


# ---------------------------------------------------------------------------
# EVERY CUSTOMER EMAIL CARRIES AN UNSUBSCRIBE LINK (founder, 2026-10-07)
# ---------------------------------------------------------------------------
# One visible link at the bottom of the HTML, one line in the plain-text part,
# and the List-Unsubscribe headers, in every email that reaches a customer or a
# digest recipient. Founder-only alerts are the only exception. The tokens are
# the two that already existed (signed_unsubscribe_url for an account holder,
# signed_recipient_unsubscribe_url for a co-parent); nothing new is signed.
#
# The daily letter has its own per-recipient swap in digest_sender
# (apply_holder_unsubscribe_footer / apply_recipient_unsubscribe_footer). Every
# other customer email goes through send_customer_email below, so a template
# that ships a bare link, or none, still leaves the building with a working one.
# A NEW customer email must be sent with send_customer_email and be added to
# tests/test_every_customer_email_unsubscribes.py.

BARE_UNSUBSCRIBE_URL = 'https://dailynest.io/unsubscribe'

# An unsubscribe href with no query string: the bare link several templates
# print. A signed link has ?u=&t= or ?r=&t= and is never touched.
_BARE_UNSUB_HREF_RE = re.compile(
    r'''(href\s*=\s*)(["'])(?:https?://[^"'?#\s]*)?/unsubscribe/?\2''',
    re.IGNORECASE)
_BARE_UNSUB_TEXT_RE = re.compile(
    r'https?://(?:www\.)?dailynest\.io/unsubscribe/?(?![\w?/=&.-])',
    re.IGNORECASE)
_UNSUB_ANY_RE = re.compile(r'/unsubscribe', re.IGNORECASE)


def unsubscribe_url_for_email(email: str, user_id: str = None,
                              base_url: str = 'https://dailynest.io') -> str:
    """The signed unsubscribe link for the person behind an email address.

    An account holder gets their own holder link (the choice page that can
    pause or stop their emails). An address that is not an account but is on
    exactly one active digest_recipients row gets that recipient's link, which
    stops only their own copy. An address with neither (an invitee, a waitlist
    signup) gets its own address link, which opts that address out of invite /
    waitlist / sample mail. Several recipient rows, or any lookup error, get
    the bare /unsubscribe page, which mails them working links when they type
    their address. Never raises."""
    uid = (user_id or '').strip()
    if uid:
        return signed_unsubscribe_url(uid, base_url) or BARE_UNSUBSCRIBE_URL
    addr = (email or '').strip().lower()
    if not addr:
        return BARE_UNSUBSCRIBE_URL
    try:
        from database import Database
        db = Database()
        holder = db.get_user_by_email_ci(addr)
        if holder and holder.get('id'):
            return signed_unsubscribe_url(holder['id'], base_url) \
                or BARE_UNSUBSCRIBE_URL
        rows = [r for r in (db.get_active_recipients_by_email(addr) or [])
                if r.get('id')]
        if len(rows) == 1:
            return signed_recipient_unsubscribe_url(rows[0]['id'], base_url) \
                or BARE_UNSUBSCRIBE_URL
        if len(rows) > 1:
            # On several families' digests: the bare page lists every one.
            return BARE_UNSUBSCRIBE_URL
    except Exception as e:  # noqa: BLE001 - a lookup must never stop a send
        print(f"[unsubscribe] address lookup skipped (non-fatal): {e}")
        return BARE_UNSUBSCRIBE_URL
    # No account, no recipient row: an invitee, a waitlist address. Their own
    # signed link records the opt-out against the address itself.
    return signed_address_unsubscribe_url(addr, base_url) or BARE_UNSUBSCRIBE_URL


def unsubscribe_headers(url: str) -> dict:
    """List-Unsubscribe (+ the RFC 8058 one-click marker when the link is
    signed). A bare link cannot take a one-click POST (no token to check), so
    it carries the plain header only; advertising one-click there made the
    mail client's Unsubscribe button fail."""
    url = (url or '').strip() or BARE_UNSUBSCRIBE_URL
    headers = {'List-Unsubscribe': f'<{url}>'}
    if 't=' in url:
        headers['List-Unsubscribe-Post'] = 'List-Unsubscribe=One-Click'
    return headers


def _merged_unsubscribe_headers(extra_headers: dict, url: str) -> dict:
    """extra_headers with a working List-Unsubscribe. A header a caller
    already pointed at a signed link is kept; a bare link, /settings or a
    mailto is replaced by `url`."""
    merged = dict(extra_headers or {})
    current = str(merged.get('List-Unsubscribe') or '')
    if '/unsubscribe' in current and 't=' in current:
        return merged
    merged.pop('List-Unsubscribe', None)
    merged.pop('List-Unsubscribe-Post', None)
    merged.update(unsubscribe_headers(url))
    return merged


def _unsubscribe_footer_html(url: str, label: str = 'Unsubscribe') -> str:
    """The footer line appended when a template has no unsubscribe link at
    all. Small, the letter footer's mute color, nothing else."""
    safe = html_lib.escape(url, quote=True)
    return (
        '<div style="font-family:Nunito,Arial,sans-serif;font-size:12px;'
        'color:#8A8A94;line-height:1.6;text-align:center;'
        'padding:18px 16px 24px;">'
        f'<a href="{safe}" style="color:#8A8A94;text-decoration:none;">'
        f'{html_lib.escape(label)}</a></div>'
    )


def with_unsubscribe(html_body, text_body, url: str):
    """Make an email's HTML and text both carry `url`. Returns (html, text).

    A bare /unsubscribe link already in the template is pointed at `url`
    (design untouched). A template with no unsubscribe link gets one small
    footer line. A text part with no unsubscribe line gets one. A missing text
    part stays missing: Resend derives it from the HTML, link included.
    Anything already pointing at a signed link is left alone."""
    url = (url or '').strip()
    if not url:
        return html_body, text_body
    out_html, out_text = html_body, text_body
    try:
        if isinstance(out_html, str) and out_html:
            safe = html_lib.escape(url, quote=True)
            out_html = _BARE_UNSUB_HREF_RE.sub(
                lambda m: f'{m.group(1)}{m.group(2)}{safe}{m.group(2)}',
                out_html)
            if not _UNSUB_ANY_RE.search(out_html):
                footer = _unsubscribe_footer_html(url)
                idx = out_html.lower().rfind('</body>')
                out_html = (out_html[:idx] + footer + out_html[idx:]
                            if idx != -1 else out_html + footer)
        if isinstance(out_text, str) and out_text:
            out_text = _BARE_UNSUB_TEXT_RE.sub(lambda m: url, out_text)
            if not _UNSUB_ANY_RE.search(out_text):
                out_text = out_text.rstrip('\n') + f"\n\nUnsubscribe: {url}\n"
    except Exception as e:  # noqa: BLE001 - never break a send
        print(f"[unsubscribe] footer skipped (non-fatal): {e}")
        return html_body, text_body
    return out_html, out_text


def send_customer_email(to: str, subject: str, html_body: str,
                        text_body: str = None, extra_headers: dict = None,
                        unsubscribe_url: str = None, user_id: str = None,
                        suppressible: bool = False, **kwargs):
    """send_email for anything that reaches a customer or a digest recipient.

    Same arguments and return value as send_email, plus the unsubscribe
    link for THIS person: pass `unsubscribe_url` when the caller already has
    it, `user_id` when it knows the account, else it is found from the address.
    The HTML gets a visible link (the template's own bare one is repointed, or
    one footer line is added), the text gets a line, and the List-Unsubscribe
    headers are set. Founder-only alerts keep using send_email.

    suppressible=True is for mail to people who may have no account
    (household-invite, partner-invite, waitlist): an address that opted out
    through its address link is skipped with a log line and the call returns
    {'skipped': 'suppressed'} instead of a Resend response."""
    if suppressible and address_suppressed(to):
        print(f"[unsubscribe] skipped {subject[:40]!r}: {to} opted out")
        return {'skipped': 'suppressed'}
    url = (unsubscribe_url or '').strip() or unsubscribe_url_for_email(
        to, user_id=user_id)
    html_body, text_body = with_unsubscribe(html_body, text_body, url)
    return send_email(
        to=to, subject=subject, html_body=html_body, text_body=text_body,
        extra_headers=_merged_unsubscribe_headers(extra_headers, url),
        **kwargs)


def signed_address_unsubscribe_url(email: str,
                                   base_url: str = 'https://dailynest.io') -> str:
    """Tamper-proof one-click unsubscribe URL for an ADDRESS that has no
    account: a household-invite or partner-invite target, a waitlist signup.
    Same HMAC-over-SECRET_KEY scheme as the holder and recipient links, bound
    to the lower-cased address, so a leaked link opts out that one address and
    nothing else.

    URL format: {base_url}/unsubscribe/address?e={email}&t={hmac}
    """
    from urllib.parse import quote
    addr = (email or '').strip().lower()
    if not addr:
        return ''
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"unsub-address:{addr}".encode('utf-8')
    sig = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return (f"{base_url.rstrip('/')}/unsubscribe/address"
            f"?e={quote(addr, safe='')}&t={sig}")


def verify_address_unsubscribe_token(email: str, token: str) -> bool:
    """Counterpart used by the /unsubscribe/address route."""
    addr = (email or '').strip().lower()
    if not addr or not token:
        return False
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    payload = f"unsub-address:{addr}".encode('utf-8')
    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def address_suppressed(email: str) -> bool:
    """True iff this address opted out of invite / waitlist / sample mail
    through its address link. Fails CLOSED (a database error skips the send;
    an invite can be re-sent, an unwanted email cannot be recalled)."""
    addr = (email or '').strip().lower()
    if not addr:
        return False
    try:
        from database import Database
        return bool(Database().is_email_suppressed(addr))
    except Exception as e:  # noqa: BLE001
        print(f"[unsubscribe] suppression check failed (skipping send): {e}")
        return True


def send_unsubscribe_rescue_email(to_email, holder_url=None, recipient_links=None,
                                  address_url=None):
    """Mail working unsubscribe links after someone typed their address
    on the bare /unsubscribe page.

    Already-sent briefing footers point at /unsubscribe with no token
    (Jordan's partner, 2026-08-25). This is how those letters become
    usable without waiting for tomorrow's send. Caller looks up the
    address; this only sends. Empty inputs send nothing.
    """
    to_email = (to_email or '').strip()
    holder_url = (holder_url or '').strip()
    address_url = (address_url or '').strip()
    links = [l for l in (recipient_links or []) if l and l.get('url')]
    if not to_email or (not holder_url and not links and not address_url):
        return False

    pills = []
    if holder_url:
        safe_holder = html_lib.escape(holder_url, quote=True)
        pills.append(
            '<p style="font-family:Nunito,sans-serif;font-size:16px;'
            'color:#2D2A26;line-height:1.6;margin:0 0 16px;">'
            'This address has a DailyNest account. Tap below to pause '
            'or stop your briefing.</p>'
            f'<p style="margin:0 0 24px;"><a href="{safe_holder}" '
            'style="font-family:Nunito,sans-serif;font-size:15px;'
            'font-weight:700;color:#FFFFFF;background:#4A7AE5;'
            'text-decoration:none;border-radius:999px;padding:13px 26px;'
            'display:inline-block;">Stop my DailyNest emails</a></p>'
        )
    if address_url and not holder_url and not links:
        safe_addr = html_lib.escape(address_url, quote=True)
        pills.append(
            '<p style="font-family:Nunito,sans-serif;font-size:16px;'
            'color:#2D2A26;line-height:1.6;margin:0 0 16px;">'
            'Tap below and DailyNest will not email this address again '
            'about invitations, the waitlist or samples.</p>'
            f'<p style="margin:0 0 24px;"><a href="{safe_addr}" '
            'style="font-family:Nunito,sans-serif;font-size:15px;'
            'font-weight:700;color:#FFFFFF;background:#4A7AE5;'
            'text-decoration:none;border-radius:999px;padding:13px 26px;'
            'display:inline-block;">Stop DailyNest emails to this address'
            '</a></p>'
        )
    for item in links:
        url = html_lib.escape(item['url'], quote=True)
        label = html_lib.escape((item.get('label') or '').strip())
        who = f' from {label}' if label else ''
        pills.append(
            '<p style="font-family:Nunito,sans-serif;font-size:16px;'
            'color:#2D2A26;line-height:1.6;margin:0 0 16px;">'
            f'A parent added this address to their briefing{who}. '
            'Tap below to stop receiving it. Their briefing stays on.</p>'
            f'<p style="margin:0 0 24px;"><a href="{url}" '
            'style="font-family:Nunito,sans-serif;font-size:15px;'
            'font-weight:700;color:#FFFFFF;background:#4A7AE5;'
            'text-decoration:none;border-radius:999px;padding:13px 26px;'
            'display:inline-block;">Stop this briefing</a></p>'
        )
    html_body = (
        '<!doctype html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<title>DailyNest</title></head>'
        '<body style="background:#FDF8F3;margin:0;padding:48px 20px;">'
        '<div style="max-width:520px;margin:0 auto;background:#FFFFFF;'
        'border:1px solid #E4DCD0;border-radius:16px;padding:32px;">'
        '<h1 style="font-family:Fraunces,Georgia,serif;font-weight:400;'
        'color:#E8726A;font-size:28px;margin:0 0 16px;">'
        'Confirm you want off</h1>'
        + ''.join(pills) +
        '<p style="font-family:Nunito,sans-serif;font-size:14px;'
        'color:#6B6660;">Did not ask for this? Ignore it. Nothing '
        'changes until you tap a button.</p>'
        '</div></body></html>'
    )
    text_bits = ['Confirm you want off DailyNest emails.\n']
    if holder_url:
        text_bits.append(f'Stop your DailyNest emails: {holder_url}\n')
    if address_url and not holder_url and not links:
        text_bits.append(f'Stop DailyNest emails to this address: {address_url}\n')
    for item in links:
        text_bits.append(f"Stop this briefing: {item['url']}\n")
    text_bits.append('\nDid not ask for this? Ignore it.')
    send_email(
        to=to_email,
        subject='Confirm you want to stop DailyNest emails',
        html_body=html_body,
        text_body=''.join(text_bits),
    )
    print(f"[unsub-rescue] sent confirm links to {to_email}")
    return True


# Resend's account default is ~5 requests/second. The Sunday Lookahead
# scheduler fires every per-user job in parallel, so we'd burst well past
# that without any throttle. A simple process-wide spacing lock keeps us
# under the limit and removes the need for callers to sleep between sends.
_RESEND_MIN_INTERVAL_SEC = 0.25  # 4 req/s ceiling, leaves slack on bursts
_resend_send_lock = threading.Lock()
_resend_last_send_at = 0.0


def _resend_throttle():
    """Block until the next send is allowed under the global rate cap."""
    global _resend_last_send_at
    with _resend_send_lock:
        now = time.monotonic()
        wait = (_resend_last_send_at + _RESEND_MIN_INTERVAL_SEC) - now
        if wait > 0:
            time.sleep(wait)
        _resend_last_send_at = time.monotonic()


class ResendDuplicateBlockedError(RuntimeError):
    """Resend returned 409 invalid_idempotent_request.

    Resend uses this response when the same idempotency key is presented with
    a different payload. It is not proof that the first request delivered.
    Callers must keep the incident visible for review rather than treating it
    as a successful or harmless duplicate.
    (2026-07-10 postmortem item d: reclassify blocked duplicates.)
    """


def send_email(to: str, subject: str, html_body: str, text_body: str = None,
               extra_headers: dict = None,
               from_email: str = None, from_name: str = None,
               idempotency_key: str = None, reply_to: str = None,
               retry_max_wait_seconds: float = None):
    """Send an email via Resend API.

    Raises an exception if the send fails so callers can handle/log it.
    Includes 429 retry-with-backoff because Resend caps the account at ~5
    requests/second and parallel digest sends will otherwise stack up.

    from_email / from_name override the default FROM_EMAIL / FROM_NAME
    on a per-send basis. Used for the demo-funnel briefings which
    ship from briefing@dailynest.io to differentiate from real digest
    sends. The override sender must be a verified Resend identity
    on the same domain.

    idempotency_key — optional. When passed, sent as the
    `Idempotency-Key` header on Resend's POST /emails. Resend
    deduplicates: same key + same payload returns the original
    response without re-sending. Closes the watchdog auto-retry
    duplicate-send risk: a retried digest job with the same key
    won't deliver twice. Recommended shape: deterministic hash of
    (user_id, ymd_local_send_date, recipient_email, trigger_source).
    """
    from delivery_guard import assert_delivery_allowed
    assert_delivery_allowed()
    api_key = os.environ.get('RESEND_API_KEY')
    if not api_key:
        raise RuntimeError(
            "RESEND_API_KEY not set. Cannot send email. "
            "Set this environment variable on Render."
        )

    sender_email = (from_email or FROM_EMAIL).strip()
    sender_name = (from_name or FROM_NAME).strip()
    payload = {
        'from': f'{sender_name} <{sender_email}>',
        'to': [to],
        'subject': subject,
        'html': html_body,
        'reply_to': (reply_to or 'hi@dailynest.io').strip(),
    }

    if text_body:
        payload['text'] = text_body

    if extra_headers:
        payload['headers'] = extra_headers

    request_headers = {
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json',
    }
    if idempotency_key:
        # Truncated to 256 chars per Resend's documented limit on
        # Idempotency-Key. Same key + same payload returns the
        # original send's response without re-delivering.
        request_headers['Idempotency-Key'] = str(idempotency_key)[:256]

    max_attempts = 5
    last_response = None
    for attempt in range(1, max_attempts + 1):
        _resend_throttle()
        response = requests.post(
            RESEND_API_URL,
            headers=request_headers,
            json=payload,
            timeout=30,
        )
        last_response = response

        if response.status_code in (200, 201):
            print(f"Email sent to {to} via Resend (subject: {subject[:50]})")
            # Return the Resend response payload so callers can capture
            # the message id. {"id": "...", ...} on success per Resend
            # API. Old callers ignoring the return value still work
            # (function used to return None). New callers consult the
            # 'id' field to thread Resend's message_id back to the
            # digest_history row for webhook reconciliation.
            try:
                return response.json()
            except Exception:
                return {}

        # Retry only on rate-limit and transient 5xx. Permanent errors
        # (4xx other than 429) raise immediately so callers see them.
        if response.status_code == 429 or 500 <= response.status_code < 600:
            retry_after = response.headers.get('Retry-After')
            try:
                wait = float(retry_after) if retry_after else 0
            except (TypeError, ValueError):
                wait = 0
            if wait <= 0:
                # Exponential backoff: 1s, 2s, 4s, 8s
                wait = 2 ** (attempt - 1)
            if retry_max_wait_seconds is not None:
                try:
                    wait = min(wait, max(0.0, float(retry_max_wait_seconds)))
                except (TypeError, ValueError):
                    pass
            print(
                f"[Resend] {response.status_code} on attempt {attempt}/{max_attempts} "
                f"for {to}; sleeping {wait}s before retry"
            )
            if attempt < max_attempts:
                time.sleep(wait)
                continue

        # 409 with invalid_idempotent_request means the idempotency key was
        # reused with a different payload. It is not delivery evidence.
        if response.status_code == 409:
            try:
                err_name = response.json().get('name', '')
            except Exception:
                err_name = ''
            if err_name == 'invalid_idempotent_request':
                raise ResendDuplicateBlockedError(
                    f"Resend 409 duplicate-blocked payload mismatch "
                    f"(delivery unproven): {response.text}"
                )
        raise RuntimeError(
            f"Resend API error {response.status_code}: {response.text}"
        )

    # Loop exhausted on retryable errors
    detail = last_response.text if last_response is not None else 'no response'
    code = last_response.status_code if last_response is not None else 'unknown'
    raise RuntimeError(
        f"Resend API error {code} after {max_attempts} attempts: {detail}"
    )


def send_partner_invite(to_email: str, inviter_name: str, inviter_email: str):
    """Send a welcome email to a new digest recipient (co-parent, caretaker, etc.).

    Brand v2 styling: cream background, Fraunces display headline with
    signature coral-upright + blue-italic pattern, Nunito body, branded
    footer matching the daily digest. Wraps the shared `_branded_shell`
    from drip_emails.py so all transactional surfaces look like one
    product.
    """
    from drip_emails import (
        _branded_shell, _greeting_block, _para, _cta_button, _signoff_alix,
    )

    display_name = inviter_name or inviter_email
    # Person-typed: a subject must not carry line breaks, and every HTML use
    # below goes through safe_name.
    subject = _one_line(f"{display_name} added you to their DailyNest briefing")
    safe_name = html_lib.escape(str(display_name))

    headline = (
        "<h1 style=\"font-family:'Fraunces',Georgia,serif;font-weight:400;"
        "font-size:36px;line-height:1.12;letter-spacing:-0.7px;color:#E8726A;"
        "margin:0 0 22px 0;\">"
        f"{safe_name} added you. "
        "<em style=\"font-style:italic;font-weight:400;color:#4A7AE5;\">"
        "You're in the loop.</em>"
        "</h1>"
    )

    content = (
        headline
        + _para(
            f"{safe_name} uses DailyNest to turn the family's school, "
            "sports, and activity emails into one calm daily briefing."
        )
        + _para(
            "Starting today, you'll get the same briefing in your own "
            "inbox. No app, no account. School pickups, permission "
            "slips, picture-day reminders, all in one place."
        )
        + _para(
            "<em style=\"font-style:italic;color:#4A7AE5;\">"
            "Both of you, on the same page, every morning.</em>"
        )
        + _cta_button("https://dailynest.io", "Learn more about DailyNest")
        + _signoff_alix()
    )

    html_body = _branded_shell(content)

    text_body = (
        f"{display_name} added you to their DailyNest briefing.\n\n"
        f"{display_name} uses DailyNest to turn the family's school, sports, "
        "and activity emails into one calm daily briefing.\n\n"
        "Starting today, you'll get the same briefing in your own inbox "
        "-- no app, no account. School pickups, permission slips, picture-"
        "day reminders, all in one place.\n\n"
        "Both of you, on the same page, every morning.\n\n"
        "Learn more: https://dailynest.io\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest\n"
        "Manage preferences: https://dailynest.io/settings"
    )

    result = send_customer_email(
        to=to_email,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        suppressible=True,
    )
    if isinstance(result, dict) and result.get('skipped'):
        return result
    print(f"[Invite] Partner invite sent to {to_email} (invited by {inviter_email})")


def send_household_invite(inviter_name: str, partner_first_name: str,
                          partner_email: str, token: str, base_url: str):
    """Send the branded household-pairing invite to the partner's email.

    Different from send_partner_invite, which is for the recipient-flow
    (adding someone who just receives the digest by email). This invite
    begins the household-pairing flow: the partner clicks the CTA →
    OAuths their Gmail → becomes a real household member with their
    own connected inbox folded into the household's digest.

    Brand v2 styling via the shared `_branded_shell` helper so the
    invite looks like every other transactional surface (cream bg,
    Fraunces display headline, blue pill CTA, branded footer).
    """
    from drip_emails import (
        _branded_shell, _greeting_block, _para, _cta_button,
    )

    display_name = inviter_name or "Your partner"
    greeting_name = partner_first_name or "there"
    pair_url = f"{base_url.rstrip('/')}/pair/{token}"

    subject = _one_line(f"{display_name} added you to their DailyNest household.")
    safe_name = html_lib.escape(str(display_name))
    safe_greeting = html_lib.escape(str(greeting_name))

    headline = (
        "<h1 style=\"font-family:'Fraunces',Georgia,serif;font-weight:400;"
        "font-size:36px;line-height:1.12;letter-spacing:-0.7px;color:#E8726A;"
        "margin:0 0 22px 0;\">"
        f"{safe_name} added you to their "
        "<em style=\"font-style:italic;font-weight:400;color:#4A7AE5;\">"
        "DailyNest household.</em>"
        "</h1>"
    )

    trust_line = (
        "<p style=\"font-family:'Nunito',Arial,sans-serif;font-size:13px;"
        "line-height:1.5;color:#7A7A82;margin:12px 0 0 0;\">"
        "Read-only Gmail access. You can revoke anytime."
        "</p>"
    )

    content = (
        headline
        + _greeting_block(f"Hi {safe_greeting},")
        + _para(
            f"{safe_name} uses DailyNest to keep on top of kid emails. "
            "School, activities, appointments. Pickup changes, "
            "picture days, permission slips, soccer schedules. They added "
            "you so DailyNest can include your inbox too. You'll both get "
            "one daily summary."
        )
        + _cta_button(pair_url, "Connect my Gmail")
        + trust_line
    )

    html_body = _branded_shell(content)

    return send_customer_email(
        to=partner_email,
        subject=subject,
        html_body=html_body,
        suppressible=True,
    )


def _build_rescue_v2_html(
    first_name: str, body_paragraph: str, finish_url: str,
    headline_lead: str = "You started signing up yesterday but didn't finish.",
    headline_em: str = "Your first digest is waiting.",
) -> str:
    """Render the v2 brand-styled rescue email shared by the abandoned-billing
    and incomplete-onboarding auto-sends. Cream background, Fraunces serif
    headline with the signature coral-upright + blue-italic pattern, blue
    pill CTA, synthetic preview card. The caller supplies a case-specific
    body paragraph and CTA URL; everything else is identical between cases.

    headline_lead / headline_em parameterize the two-tone headline. They
    default to the abandoned-billing copy. incomplete-onboarding overrides
    headline_em because, since first digests now fire only AFTER onboarding,
    nothing is actually "waiting" for someone who never finished — so the
    blue phrase becomes a forward promise instead of a false claim.

    The synthetic preview card is inline (no DigestSender dependency) so the
    email_service module stays self-contained.
    """
    base_url = 'https://dailynest.io'
    safe_first = html_lib.escape(first_name or 'there')

    preview_card = """
        <div style="font-family:Nunito,-apple-system,sans-serif;font-size:14px;line-height:1.55;color:#1a1a1f;">
          <div style="margin:0 0 16px 0;padding-bottom:14px;border-bottom:1px solid #F0E8DC;">
            <div style="font-family:'Fraunces',Georgia,serif;font-size:15px;color:#1a1a1f;margin:0 0 4px 0;font-weight:500;">
              Today &middot; Early dismissal at 12:00 PM
            </div>
            <div style="font-size:13px;color:#8a8a94;">Parent-teacher conferences. Pickup at noon.</div>
          </div>
          <div style="margin:0 0 16px 0;padding-bottom:14px;border-bottom:1px solid #F0E8DC;">
            <div style="font-family:'Fraunces',Georgia,serif;font-size:15px;color:#1a1a1f;margin:0 0 4px 0;font-weight:500;">
              Action &middot; Sign field-trip permission slip
            </div>
            <div style="font-size:13px;color:#8a8a94;">Due Friday.</div>
          </div>
          <div>
            <div style="font-family:'Fraunces',Georgia,serif;font-size:15px;color:#1a1a1f;margin:0 0 4px 0;font-weight:500;">
              Coming up &middot; Sophia's birthday party
            </div>
            <div style="font-size:13px;color:#8a8a94;">Saturday, 2:00 PM at Bouncerland.</div>
          </div>
        </div>
    """

    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<meta name="color-scheme" content="light only"><meta name="supported-color-schemes" content="light only">
<title>DailyNest</title>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;0,500;1,400&family=Nunito:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>
  body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
  body {{ margin: 0 !important; padding: 0 !important; width: 100% !important; }}
  @media only screen and (max-width: 600px) {{
    .dn-container {{ width: 100% !important; }}
    .dn-pad {{ padding-left: 22px !important; padding-right: 22px !important; }}
    .dn-headline {{ font-size: 26px !important; }}
  }}
</style></head>
<body style="margin:0;padding:0;background:#FDF8F3;font-family:Nunito,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#FDF8F3;">
  <tr><td align="center" style="padding:40px 16px;">
    <table role="presentation" class="dn-container" width="560" cellpadding="0" cellspacing="0" border="0" style="width:560px;max-width:100%;">
      <tr><td class="dn-pad" style="padding:0 28px;">

        <div style="margin:0 0 32px 0;">
          <img src="{base_url}/static/brand/logo-horizontal-336.png" alt="DailyNest"
               width="168" height="44"
               style="display:block;width:168px;height:auto;max-width:168px;" />
        </div>

        <div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;margin:0 0 14px 0;">
          Finish setup
        </div>

        <h1 class="dn-headline" style="font-family:'Fraunces',Georgia,serif;font-weight:400;font-size:32px;line-height:1.18;color:#E8726A;margin:0 0 22px 0;letter-spacing:-0.5px;">
          {headline_lead} <em style="font-style:italic;font-weight:400;color:#4A7AE5;">{headline_em}</em>
        </h1>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;">
          Hi {safe_first},
        </p>
        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 22px 0;font-weight:400;">
          {body_paragraph}
        </p>

        <div style="margin:8px 0 26px 0;">
          <a href="{finish_url}" style="display:inline-block;background:#4A7AE5;color:white;font-family:Nunito,sans-serif;font-size:14px;font-weight:700;padding:13px 28px;border-radius:100px;text-decoration:none;letter-spacing:0.2px;">
            Finish setup &rarr;
          </a>
          <span style="display:inline-block;margin-left:14px;font-family:'Fraunces',Georgia,serif;font-style:italic;font-size:14px;color:#8a8a94;vertical-align:middle;">Takes two minutes.</span>
        </div>

        <div style="background:white;border:1px solid #E4DCD0;border-radius:14px;padding:22px 26px 26px;margin:8px 0 24px 0;">
          <div style="font-family:Nunito,sans-serif;font-size:11px;font-weight:800;color:#8a8a94;letter-spacing:2.4px;text-transform:uppercase;margin:0 0 14px 0;">
            What your first digest looks like
          </div>
          {preview_card}
        </div>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:14px;line-height:1.6;color:#8a8a94;margin:0 0 6px 0;font-weight:400;font-style:italic;">
          2 weeks free. Then $9.99/month, billed annually. Cancel anytime.
        </p>

        <div style="height:1px;line-height:1px;font-size:0;background:#E4DCD0;margin:36px 0 22px;">&nbsp;</div>

        <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="width:100%;">
          <tr><td style="font-family:Nunito,sans-serif;font-size:12px;color:#8a8a94;line-height:1.5;">
            <a href="https://dailynest.io" style="color:#8a8a94;text-decoration:none;">dailynest.io</a>
            &nbsp; &middot; &nbsp;
            <a href="{base_url}/unsubscribe" style="color:#8a8a94;text-decoration:none;">Unsubscribe</a>
          </td></tr>
        </table>

      </td></tr>
    </table>
  </td></tr>
</table>
</body></html>"""


def _build_rescue_v2_text(
    first_name: str, body_paragraph: str, finish_url: str,
    intro_line: str = "You started signing up for DailyNest yesterday but didn't finish. Your first digest is waiting.",
) -> str:
    """Plain-text fallback. Mirrors the HTML copy without the preview card.
    intro_line defaults to the abandoned-billing copy; incomplete-onboarding
    overrides it to drop the false 'waiting' promise."""
    safe_first = first_name or 'there'
    return (
        f"Hi {safe_first},\n\n"
        f"{intro_line}\n\n"
        f"{body_paragraph}\n\n"
        f"Finish setup: {finish_url}\n\n"
        "2 weeks free. Then $9.99/month, billed annually. Cancel anytime.\n\n"
        "If you decided DailyNest isn't for you, no need to do anything. "
        "We won't email you about this again.\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest\n"
        "https://dailynest.io  ·  Unsubscribe: https://dailynest.io/unsubscribe"
    )


def send_abandoned_billing_email(to_email: str, user_name: str):
    """
    Sent ~24h after a user finishes onboarding but bails on Stripe Checkout.
    Reminds them why DailyNest exists and points them at the retry link.
    Sent at most once per user (tracked via abandoned_billing_email_sent_at).
    Uses the v2 brand rescue template with billing-specific copy + CTA.
    """
    first_name = (user_name or '').split()[0] if user_name else ''
    subject = "Your DailyNest setup is one card-entry away"
    body_paragraph = (
        "You're a card-entry away. Add a payment method and you'll get your "
        "first digest at the time you chose. School emails, soccer "
        "practice updates, schedule changes, all pulled into one quick read."
    )
    body_text = (
        "You're a card-entry away. Add a payment method and you'll get your "
        "first digest at the time you chose. School emails, soccer practice "
        "updates, schedule changes, all pulled into one quick read."
    )
    finish_url = 'https://dailynest.io/billing/setup-required'

    send_customer_email(
        to=to_email,
        subject=subject,
        html_body=_build_rescue_v2_html(first_name, body_paragraph, finish_url),
        text_body=_build_rescue_v2_text(first_name, body_text, finish_url),
        extra_headers={
            'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
            'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
        }
    )
    print(f"[AbandonedBilling] Reminder sent to {to_email}")


def send_incomplete_onboarding_email(to_email: str, user_name: str):
    """
    Sent ~24h after a user signs in with Google but never finishes the
    onboarding flow (never submits /onboard/schedule, so no digest_time
    is set and they never reach Stripe Checkout).
    Different from the abandoned-billing email: that one is for people
    who finished onboarding but bailed at billing. This one is for people
    who bailed earlier — before even picking a digest time.
    Sent at most once per user (tracked via incomplete_onboarding_email_sent_at).
    Uses the v2 brand rescue template with onboarding-specific copy + CTA.
    """
    first_name = (user_name or '').split()[0] if user_name else ''
    subject = "Your DailyNest setup is two minutes away"
    body_paragraph = (
        "Two minutes from here. Pick a time you'd like your digest, add a "
        "card for your free trial, and you're done. School emails, "
        "soccer practice updates, schedule changes, all pulled into one "
        "quick read."
    )
    body_text = (
        "Two minutes from here. Pick a time you'd like your digest, add a "
        "card for your free trial, and you're done. School emails, soccer "
        "practice updates, schedule changes, all pulled into one quick "
        "read."
    )
    finish_url = 'https://dailynest.io'

    # First digests now fire only AFTER onboarding completes, so nothing is
    # "waiting" for someone who never finished. Reword the blue headline
    # phrase into an honest forward promise instead.
    headline_lead = "You signed up yesterday but didn't pick a time."
    headline_em = "Finish setup and your first digest goes out within minutes."
    intro_line = (
        "You signed up for DailyNest yesterday but didn't finish setting up. "
        "Finish setup and your first digest goes out within minutes."
    )

    send_customer_email(
        to=to_email,
        subject=subject,
        html_body=_build_rescue_v2_html(
            first_name, body_paragraph, finish_url,
            headline_lead=headline_lead, headline_em=headline_em,
        ),
        text_body=_build_rescue_v2_text(first_name, body_text, finish_url, intro_line=intro_line),
        extra_headers={
            'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
            'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
        }
    )
    print(f"[IncompleteOnboarding] Reminder sent to {to_email}")


# ===========================================================================
# GRADE ASK (2026-08-03, roadmap item 3 — BUILT TO APPROVAL, never auto-sent)

def _grade_pill_link(url: str, label: str) -> str:
    """One tappable grade pill for the ask email. White card pill with the
    warm border + blue Nunito 700 label — a row of 13 full-blue CTAs would
    shout; this reads as a picker.

    Sizing is a correctness concern, not a cosmetic one: a mis-tap on this
    row WRITES a grade. 12px padding + 20px line-height lands ~46px, over
    the 44px iOS / 48dp Android minimums (the first cut was ~39px). Still
    ~4 pills per row at 320px, so no layout cost."""
    return (
        f'<a href="{url}" style="display:inline-block;background:#FFFFFF;'
        'border:1px solid #E4DCD0;color:#4A7AE5;font-family:Nunito,sans-serif;'
        'font-size:14px;font-weight:700;padding:12px 15px;line-height:20px;'
        'border-radius:100px;'
        f'text-decoration:none;margin:0 8px 10px 0;">{label}</a>'
    )


def build_grade_ask_email(first_name: str, kid_rows: list):
    """Render the one-tap grade ask. Returns (subject, html_body, text_body).

    kid_rows: [{'name': 'Eleanor', 'links': [('K', url), ('1st', url), ...]}]
    — one entry per kid MISSING a grade, links pre-signed by the caller
    (grade_ask.signed_grade_set_url, mode='ask'). Multi-kid parents get all
    kids in this ONE email.

    Copy asks for the FALL grade, and that is a correctness requirement,
    not a style choice. The ask goes out in early August, before target-geo
    schools start, so "what grade is she in this school year" can honestly
    be answered with the year that just ENDED. And the answer would stick:
    the write path stamps children.grade_confirmed_at, and
    database.plan_grade_advance_for_child SKIPS any kid confirmed within
    GRADE_ADVANCE_IDEMPOTENCE_DAYS (305) with reason
    'parent_confirmed_this_season' — so a low August answer suppresses the
    September auto-advance and leaves the kid one grade low until June.
    Asking "starting this fall" is the only phrasing that cannot be
    answered with the old year. The pill header carries it too, because a
    skimmer reads that line at the moment of the tap.

    Calm, founder-voiced, one sentence of why, no pricing. PURE BUILDER in
    the sense that it never sends (that is the admin route's job, and only
    with founder approval) — but it fails LOUD on an empty/nameless
    kid_rows rather than building a nonsense email (the earlier claim of
    purity hid an IndexError on that input).
    """
    if not any((k.get('name') or '').strip() for k in (kid_rows or [])):
        raise ValueError(
            'build_grade_ask_email: kid_rows must contain at least one '
            'named kid — the caller filters to kids missing a grade and '
            'must not call this with an empty cohort')
    # Kid names and the parent's first name are customer-supplied and land
    # in HTML (and the Subject header) by f-string, with no autoescaping
    # anywhere in this builder. An apostrophe is common and a stray angle
    # bracket would break the markup, so escape at the boundary. The SUBJECT
    # keeps the raw text (a header is not HTML; escaping there would show a
    # literal &amp; to the reader) and is newline-stripped so a name can
    # never inject a header.
    from html import escape as _esc

    def _hdr(s):
        return ' '.join((s or '').split())

    safe_first = _esc((first_name or '').strip() or 'there')
    raw_names = [(k.get('name') or '').strip() for k in kid_rows
                 if (k.get('name') or '').strip()]
    names = [_esc(n) for n in raw_names]
    def _join_names(seq):
        if len(seq) == 1:
            return seq[0]
        if len(seq) == 2:
            return f"{seq[0]} or {seq[1]}"
        return ", ".join(seq[:-1]) + f", or {seq[-1]}"

    if len(names) == 1:
        subject = _hdr(f"What grade is {raw_names[0]} starting this fall?")
        # "each of them" is ungrammatical for one kid; same meaning, named.
        tap_line = f"Tap the grade {names[0]} starts this fall."
    else:
        subject = "What grade is each kid starting this fall?"
        tap_line = "Tap the grade each of them starts this fall."
    name_list = _join_names(names)          # HTML body (escaped)
    raw_name_list = _join_names(raw_names)  # plain-text body (unescaped)

    kid_blocks = []
    for k in kid_rows:
        kname = _esc((k.get('name') or '').strip())
        if not kname:
            continue
        # &nbsp; between pills: Outlook's Word engine ignores inline-block,
        # border-radius and margins, flattening the row into touching words.
        # A real space character collapses; the entity survives.
        pills = '&nbsp;'.join(_grade_pill_link(url, label)
                              for (label, url) in (k.get('links') or []) if url)
        kid_blocks.append(
            '<div style="background:#FFFFFF;border:1px solid #E4DCD0;'
            'border-radius:14px;padding:18px 20px 12px;margin:0 0 14px 0;">'
            '<div style="font-family:Nunito,sans-serif;font-size:16px;'
            'font-weight:800;color:#1A1A1F;margin:0 0 12px 0;">'
            f'{kname} is starting&hellip;</div>'
            f'<div>{pills}</div>'
            '</div>'
        )

    # Escape hatch. The picker is K-12, but the product's own vocabulary
    # (web_server.GRADE_LABELS) runs down to Pre-K / preschool / not-in-
    # school-yet, and the advance planner handles those negative grades. A
    # parent with a preschool sibling has no correct pill, and combined with
    # the 305-day confirm lock a guessed "K" is worse than no tap at all.
    # Lives in the HTML body, not just the plain-text part — almost nobody
    # reads the text part.
    escape_line = (
        '<p style="font-family:Nunito,sans-serif;font-size:13px;'
        'line-height:1.5;color:#8a8a94;margin:2px 0 0 0;">'
        'Not in school yet? '
        '<a href="https://dailynest.io/settings/children" '
        'style="color:#8a8a94;text-decoration:underline;">Tell us here.</a>'
        '</p>'
    )

    headline = (
        "<h1 style=\"font-family:'Fraunces',Georgia,serif;font-weight:400;"
        "font-size:30px;line-height:1.18;letter-spacing:-0.5px;color:#E8726A;"
        "margin:0 0 22px 0;\">"
        "One tap, and school emails land "
        "<em style=\"font-style:italic;font-weight:400;color:#4A7AE5;\">"
        "under the right kid.</em>"
        "</h1>"
    )
    eyebrow = (
        '<div style="font-family:Nunito,sans-serif;font-size:12px;'
        'font-weight:800;color:#E8726A;letter-spacing:2.4px;'
        'text-transform:uppercase;margin:0 0 14px 0;">Quick one</div>'
    )
    from drip_emails import _branded_shell, _para, _signoff_alix
    content = (
        eyebrow
        + headline
        + _para(f"Hi {safe_first},")
        + _para(
            f"We don't have a grade on file for {name_list}. The grade is "
            "what keeps each school email under the right kid's name."
        )
        + _para(
            f"{tap_line} No login, no form. "
            "Tapped the wrong one? The next page lets you fix it."
        )
        + ''.join(kid_blocks)
        + escape_line
        + _signoff_alix()
    )
    html_body = _branded_shell(content)

    # Plain-text part uses the RAW names: an escaped entity would render
    # literally as "O&#x27;Brien" in a text-only client.
    text_lines = [
        f"Hi {(first_name or '').strip() or 'there'},",
        "",
        f"We don't have a grade on file for {raw_name_list}. The grade is what "
        "keeps each school email under the right kid's name.",
        "",
        "The full version of this email has one-tap buttons for the grade "
        "each kid is STARTING THIS FALL. If you don't see them, you can set "
        "grades anytime at https://dailynest.io/settings/children, or just "
        "reply with each kid's fall grade and I'll set it for you.",
        "",
        "Not in school yet? Tell us at "
        "https://dailynest.io/settings/children and we'll set it correctly.",
        "",
        "Alix",
    ]
    return subject, html_body, "\n".join(text_lines)


def send_grade_ask_email(to_email: str, subject: str, html_body: str,
                         text_body: str = None,
                         idempotency_key: str = None):
    """Thin send wrapper so the admin route has one obvious call. The
    founder-approval gate lives in the route (dry-run default, execute=1,
    one parent at a time, one-shot users.grade_ask_sent_at stamp).

    idempotency_key (review S3): the route passes a per-user key folded
    with a hash of the actual payload, so Resend itself deduplicates a
    retry after an ambiguous failure when the payload is unchanged, and
    simply sends fresh (never errors) when it isn't. That is what makes
    the route's release-claim-on-any-failure safe — the earlier design
    tried to classify exceptions into pre-send vs post-send and got it
    wrong (a Resend duplicate-blocked error subclasses RuntimeError, so
    the taxonomy would have released exactly the case it existed to hold)."""
    result = send_customer_email(
        to=to_email,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        idempotency_key=idempotency_key,
        extra_headers={
            'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
            'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
        }
    )
    print(f"[GradeAsk] Sent to {to_email}")
    return result


# ===========================================================================
# TRIAL-ENDING NOTICE (2026-07-31)
#
# Founder: "let the user get 30 days (so the mailbox gets better) then send an
# email leading up to the 30 days, saying the free trial is about to end."
# This is the email that arrives BEFORE the entitlement gate stops the digest,
# so the first thing a customer notices is not the product going quiet.
#
# THREE PIECES OF COPY, TWO AUDIENCES. Getting this wrong is the whole risk:
#   'no_card'       — 4 days out, no card on file. The ask.
#   'no_card_final' — 1 day out, still no card. Shorter, same ask.
#   'card_on_file'  — 4 days out, card already on file. She WILL be charged
#                     automatically, so "enter a credit card to continue"
#                     would be false and would read as a scam or a billing
#                     error. This variant is a courtesy notice instead: the
#                     date, the amount, and how to cancel. There is no
#                     second reminder for this case; one notice is enough
#                     and a second would nag about something already handled.
# ===========================================================================

# Where each variant's CTA points. The no-card CTA is the same page the
# dashboard's trial banner links to (login_required, re-opens Checkout, and
# bounces anyone who already has a customer id). The card-on-file CTA points
# at the settings page that hosts the Manage-subscription form, because
# /billing/portal is POST-only and can't be linked from an email.
TRIAL_ENDING_ADD_CARD_URL = 'https://dailynest.io/billing/setup-required'
TRIAL_ENDING_MANAGE_URL = 'https://dailynest.io/settings/account'

# Stated only in the no-card variant, where the customer hasn't picked a
# cadence yet. The card-on-file variant never uses this: it states the real
# amount read off her actual Stripe subscription, or it doesn't send.
#
# Monthly frame, no annual total (founder rule 2026-07-31). Nothing is being
# charged to this reader, so there is no charge to name honestly; the only
# thing "$119" does here is make the same price read as expensive.
TRIAL_ENDING_PRICE_FINEPRINT = (
    "$9.99 a month, billed annually. Or $12.99 a month if you'd rather pay "
    "monthly. Cancel anytime."
)


def trial_ending_email_enabled() -> bool:
    """TRIAL_ENDING_EMAIL_ENABLED — default OFF, read at call time so a Render
    env flip takes effect on the next hourly pass with no redeploy. Ships dark
    so the founder can preview both variants before either goes near a
    customer. Rollback = unset the env var."""
    return (os.environ.get('TRIAL_ENDING_EMAIL_ENABLED') or '').strip().lower() \
        in ('1', 'true', 'yes', 'on')


def trial_end_label(trial_end_dt, timezone_str: str = None) -> str:
    """Format a trial end for customer-facing copy: 'Friday, August 8'.

    trial_ends_at is stored naive (auth.py writes datetime.now().isoformat()
    on a UTC server), so it's rendered in the CUSTOMER'S timezone the same way
    billing.get_subscription_status does. Otherwise a late-night Pacific signup
    reads a date one day later than the day her digests actually stop. Falls
    back to the raw naive date if the timezone is missing or unusable."""
    def _fmt(d):
        # No %-d: not portable. Build the day number by hand.
        return f"{d.strftime('%A, %B')} {d.day}"
    if trial_end_dt is None:
        return ''
    tz_name = (timezone_str or '').strip()
    if tz_name:
        try:
            import pytz
            aware = (pytz.utc.localize(trial_end_dt)
                     if trial_end_dt.tzinfo is None else trial_end_dt)
            return _fmt(aware.astimezone(pytz.timezone(tz_name)))
        except Exception:
            pass
    return _fmt(trial_end_dt)


def _build_trial_ending_html(first_name: str, eyebrow: str, headline_lead: str,
                             headline_em: str, paragraphs, cta_label: str,
                             cta_url: str, fine_print: str) -> str:
    """Brand-v2 shell for the trial-ending notices. Same chrome as the rescue
    template (cream page, horizontal logo, coral eyebrow, Fraunces headline
    with the coral-upright + blue-italic pattern, blue pill CTA, muted
    footer); no synthetic preview card, because by day 26 she has seen the
    real thing about two dozen times."""
    base_url = 'https://dailynest.io'
    safe_first = html_lib.escape(first_name or 'there')
    body_html = ''.join(
        f"""
        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 20px 0;font-weight:400;">
          {p}
        </p>""" for p in paragraphs)

    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<meta name="color-scheme" content="light only"><meta name="supported-color-schemes" content="light only">
<title>DailyNest</title>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;0,500;1,400&family=Nunito:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>
  body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
  body {{ margin: 0 !important; padding: 0 !important; width: 100% !important; }}
  @media only screen and (max-width: 600px) {{
    .dn-container {{ width: 100% !important; }}
    .dn-pad {{ padding-left: 22px !important; padding-right: 22px !important; }}
    .dn-headline {{ font-size: 26px !important; }}
  }}
</style></head>
<body style="margin:0;padding:0;background:#FDF8F3;font-family:Nunito,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#FDF8F3;">
  <tr><td align="center" style="padding:40px 16px;">
    <table role="presentation" class="dn-container" width="560" cellpadding="0" cellspacing="0" border="0" style="width:560px;max-width:100%;">
      <tr><td class="dn-pad" style="padding:0 28px;">

        <div style="margin:0 0 32px 0;">
          <img src="{base_url}/static/brand/logo-horizontal-336.png" alt="DailyNest"
               width="168" height="44"
               style="display:block;width:168px;height:auto;max-width:168px;" />
        </div>

        <div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;margin:0 0 14px 0;">
          {eyebrow}
        </div>

        <h1 class="dn-headline" style="font-family:'Fraunces',Georgia,serif;font-weight:400;font-size:32px;line-height:1.18;color:#E8726A;margin:0 0 22px 0;letter-spacing:-0.5px;">
          {headline_lead} <em style="font-style:italic;font-weight:400;color:#4A7AE5;">{headline_em}</em>
        </h1>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;">
          Hi {safe_first},
        </p>
{body_html}

        <div style="margin:8px 0 26px 0;">
          <a href="{cta_url}" style="display:inline-block;background:#4A7AE5;color:white;font-family:Nunito,sans-serif;font-size:14px;font-weight:700;padding:13px 28px;border-radius:100px;text-decoration:none;letter-spacing:0.2px;">
            {cta_label} &rarr;
          </a>
        </div>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:14px;line-height:1.6;color:#8a8a94;margin:0 0 6px 0;font-weight:400;font-style:italic;">
          {fine_print}
        </p>

        <div style="height:1px;line-height:1px;font-size:0;background:#E4DCD0;margin:36px 0 22px;">&nbsp;</div>

        <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="width:100%;">
          <tr><td style="font-family:Nunito,sans-serif;font-size:12px;color:#8a8a94;line-height:1.5;">
            <a href="https://dailynest.io" style="color:#8a8a94;text-decoration:none;">dailynest.io</a>
            &nbsp; &middot; &nbsp;
            <a href="{base_url}/unsubscribe" style="color:#8a8a94;text-decoration:none;">Unsubscribe</a>
          </td></tr>
        </table>

      </td></tr>
    </table>
  </td></tr>
</table>
</body></html>"""


def _build_trial_ending_text(first_name: str, paragraphs, cta_label: str,
                             cta_url: str, fine_print: str) -> str:
    """Plain-text mirror of the HTML copy."""
    safe_first = first_name or 'there'
    body = '\n\n'.join(paragraphs)
    return (
        f"Hi {safe_first},\n\n"
        f"{body}\n\n"
        f"{cta_label}: {cta_url}\n\n"
        f"{fine_print}\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest\n"
        "https://dailynest.io  ·  Unsubscribe: https://dailynest.io/unsubscribe"
    )


def build_trial_ending_email(variant: str, first_name: str,
                             trial_end_label_str: str,
                             charge_label: str = None) -> dict:
    """Return {'subject', 'html_body', 'text_body'} for one trial-ending
    variant. Pure — no DB, no network — so the copy is testable and the admin
    preview renders exactly what a customer would receive.

    variant: 'no_card' | 'no_card_final' | 'card_on_file'
    charge_label: REQUIRED for 'card_on_file', e.g. '$9.99 a month, billed
    annually as one payment of $119'. It is read off the customer's real Stripe
    subscription by the caller; this function refuses to invent one, because a
    wrong amount in a you-will-be-charged email is worse than no email. This is
    the ONE surface where the annual total is allowed to appear, because it is
    the number about to hit her statement.
    """
    ends = trial_end_label_str

    if variant == 'card_on_file':
        if not charge_label:
            raise ValueError(
                "card_on_file variant requires a charge_label read from the "
                "customer's real subscription")
        return {
            'subject': f"Your DailyNest trial ends {ends}",
            'html_body': _build_trial_ending_html(
                first_name,
                eyebrow='Heads up',
                headline_lead=f"Your free trial ends {ends}.",
                headline_em="Here's what happens next.",
                paragraphs=[
                    f"There's nothing for you to do. On {ends} the card you "
                    f"already have on file gets charged {charge_label}, and "
                    "your digest keeps arriving exactly as it has been.",
                    f"If you'd rather not continue, cancel before {ends} and "
                    "you won't be charged. It takes two clicks.",
                ],
                cta_label='Manage your subscription',
                cta_url=TRIAL_ENDING_MANAGE_URL,
                fine_print='Questions about any of this? Just reply to this email.',
            ),
            'text_body': _build_trial_ending_text(
                first_name,
                paragraphs=[
                    f"There's nothing for you to do. On {ends} the card you "
                    f"already have on file gets charged {charge_label}, and "
                    "your digest keeps arriving exactly as it has been.",
                    f"If you'd rather not continue, cancel before {ends} and "
                    "you won't be charged. It takes two clicks.",
                ],
                cta_label='Manage your subscription',
                cta_url=TRIAL_ENDING_MANAGE_URL,
                fine_print='Questions about any of this? Just reply to this email.',
            ),
        }

    if variant == 'no_card_final':
        paragraphs = [
            f"Quick note. Your free 2 weeks end on {ends}. After that the "
            "digests stop unless there's a card on file.",
            "If you'd rather stop here, you don't have to do anything. They "
            "end on their own and you're never charged.",
        ]
        return {
            'subject': "Your DailyNest trial ends tomorrow",
            'html_body': _build_trial_ending_html(
                first_name,
                eyebrow='Your free trial',
                headline_lead="Your free trial ends tomorrow.",
                headline_em="Add a card to keep your mornings.",
                paragraphs=paragraphs,
                cta_label='Add a card',
                cta_url=TRIAL_ENDING_ADD_CARD_URL,
                fine_print=TRIAL_ENDING_PRICE_FINEPRINT,
            ),
            'text_body': _build_trial_ending_text(
                first_name, paragraphs, 'Add a card',
                TRIAL_ENDING_ADD_CARD_URL, TRIAL_ENDING_PRICE_FINEPRINT),
        }

    if variant == 'no_card':
        paragraphs = [
            f"Your free 2 weeks end on {ends}. Add a card before then and "
            "nothing changes. Your digest keeps landing at the time you "
            "picked, with the same school emails, the same practice updates, "
            "the same permission slips you'd otherwise be digging for.",
            f"If you don't add one, the digests stop on {ends}. You won't be "
            "charged, nothing you've saved goes away, and you can pick it "
            "back up whenever you want.",
        ]
        return {
            'subject': f"Your free trial ends {ends}",
            'html_body': _build_trial_ending_html(
                first_name,
                eyebrow='Your free trial',
                headline_lead="Your free trial is nearly up.",
                headline_em="Add a card to keep your mornings.",
                paragraphs=paragraphs,
                cta_label='Add a card',
                cta_url=TRIAL_ENDING_ADD_CARD_URL,
                fine_print=TRIAL_ENDING_PRICE_FINEPRINT,
            ),
            'text_body': _build_trial_ending_text(
                first_name, paragraphs, 'Add a card',
                TRIAL_ENDING_ADD_CARD_URL, TRIAL_ENDING_PRICE_FINEPRINT),
        }

    raise ValueError(f"unknown trial-ending variant {variant!r}")


def send_trial_ending_email(to_email: str, user_name: str, variant: str,
                            trial_end_label_str: str,
                            charge_label: str = None):
    """Send one trial-ending notice. Caller owns variant selection and the
    once-ever stamp (see drip_scheduler.process_trial_ending_emails)."""
    first_name = (user_name or '').split()[0] if user_name else ''
    email = build_trial_ending_email(
        variant, first_name, trial_end_label_str, charge_label=charge_label)
    send_customer_email(
        to=to_email,
        subject=email['subject'],
        html_body=email['html_body'],
        text_body=email['text_body'],
        extra_headers={
            'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
            'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
        }
    )
    print(f"[TrialEnding] {variant} notice sent to {to_email}")


# ===========================================================================
# SIGNUP CONFIRMATION (2026-07-31)
#
# The founder paid, landed on the dashboard, and got nothing. The only
# "welcome" we had was drip 1, scheduled two hours AFTER the first digest, so
# the sequence read: pay, silence, digest, welcome. Backwards. Nothing closed
# the loop on the purchase or said when the regular digest starts.
#
# This is the transactional confirmation that fires at payment. It answers
# exactly two questions: am I set up, and when does the next one come. The
# time it names is computed from the customer's real digest_time /
# digest_frequency / digest_days / timezone, never a hardcoded 7 AM.
# ===========================================================================

SIGNUP_CONFIRMATION_DASHBOARD_URL = 'https://dailynest.io/dashboard'


def signup_confirmation_enabled() -> bool:
    """SIGNUP_CONFIRMATION_EMAIL — default OFF, read at call time so a Render
    env flip takes effect on the next signup with no redeploy. Rollback =
    unset the env var; the send site then no-ops and nothing else changes."""
    return (os.environ.get('SIGNUP_CONFIRMATION_EMAIL') or '').strip().lower() \
        in ('1', 'true', 'yes', 'on')


def first_digest_on_schedule_enabled() -> bool:
    """Lazy proxy to the SINGLE definition in digest_safety_gate (the
    first-touch redesign flag, 2026-08-04). Proxied rather than re-read here
    so the flag can never mean two things in two modules. Fail-closed to
    False = the pre-redesign copy, matching the flag's default."""
    try:
        from digest_safety_gate import (
            first_digest_on_schedule_enabled as _canonical)
        return _canonical()
    except Exception:
        return False


_WEEKDAY_KEYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')


def _clock_label(hour: int, minute: int) -> str:
    """'7 AM', '7:30 AM', '12 PM'. Minutes only appear when they're nonzero,
    which is how a person says it out loud."""
    suffix = 'AM' if hour < 12 else 'PM'
    h12 = hour % 12
    if h12 == 0:
        h12 = 12
    return f"{h12}:{minute:02d} {suffix}" if minute else f"{h12} {suffix}"


def _parse_digest_times(digest_time: str, digest_frequency: str):
    """Parse users.digest_time into [(hour, minute), ...] the same way
    scheduler.py does, including the twice-daily +8h fallback. Kept in lockstep
    with the scheduler on purpose: a confirmation email that names a different
    time than the cron actually fires at is worse than no email."""
    times = [t.strip() for t in (digest_time or '').split(',') if t.strip()]
    parsed = []
    for t in times:
        try:
            h, m = map(int, t.split(':')[:2])
        except (ValueError, TypeError):
            continue
        if 0 <= h <= 23 and 0 <= m <= 59:
            parsed.append((h, m))
    if not parsed:
        parsed = [(7, 0)]
    if digest_frequency == 'twice_daily' and len(parsed) == 1:
        h, m = parsed[0]
        parsed.append(((h + 8) % 24, m))
    return parsed


def next_digest_phrase(digest_time: str = None, digest_frequency: str = None,
                       digest_days: str = None, timezone_str: str = None,
                       now=None) -> dict:
    """Work out when this customer's next SCHEDULED digest fires and describe
    it in her own words and her own timezone.

    Returns {'when', 'cadence', 'time_label', 'next_at'}:
      when       'tomorrow at 7 AM' / 'today at 7 PM' / 'Monday at 7 AM'
      cadence    'every day' / 'every weekday' / 'every Monday' / 'twice a day'
      time_label '7 AM' or '7 AM and 3 PM' for twice-daily
      next_at    the tz-aware datetime we picked, for tests and logging

    `now` is naive UTC (what the server has) unless it's tz-aware. Everything
    downstream is computed in the customer's timezone, so a 9 PM Pacific signup
    is told "tomorrow", not the UTC-date answer of "today".
    """
    import pytz
    from datetime import datetime as _dt, timedelta as _td

    freq = (digest_frequency or 'daily').strip() or 'daily'
    days = (digest_days or 'everyday').strip() or 'everyday'
    parsed = _parse_digest_times(digest_time, freq)

    tz_name = (timezone_str or '').strip() or 'America/New_York'
    try:
        tz = pytz.timezone(tz_name)
    except Exception:
        tz = pytz.timezone('America/New_York')

    if now is None:
        now = _dt.now(pytz.utc)
    if now.tzinfo is None:
        now = pytz.utc.localize(now)
    local_now = now.astimezone(tz)

    # Which weekdays fire, mirroring scheduler._schedule_household_digest.
    if freq == 'weekly':
        wanted = {days if days in _WEEKDAY_KEYS else 'mon'}
    elif days == 'weekdays':
        wanted = set(_WEEKDAY_KEYS[:5])
    else:
        wanted = set(_WEEKDAY_KEYS)

    next_at = None
    for day_delta in range(0, 9):
        cand_date = (local_now + _td(days=day_delta)).date()
        if _WEEKDAY_KEYS[cand_date.weekday()] not in wanted:
            continue
        for h, m in sorted(parsed):
            cand = tz.localize(_dt(cand_date.year, cand_date.month,
                                   cand_date.day, h, m))
            if cand > local_now:
                next_at = cand
                break
        if next_at:
            break

    time_label = ' and '.join(_clock_label(h, m) for h, m in sorted(parsed))

    if next_at is None:
        # Unreachable with a sane schedule, but never let a scheduling edge
        # case produce a confident wrong day. Degrade to the vaguer true thing.
        return {'when': f"at {time_label}", 'cadence': 'on your schedule',
                'time_label': time_label, 'next_at': None}

    at_label = _clock_label(next_at.hour, next_at.minute)
    days_out = (next_at.date() - local_now.date()).days
    if days_out == 0:
        when = f"today at {at_label}"
    elif days_out == 1:
        when = f"tomorrow at {at_label}"
    else:
        when = f"{next_at.strftime('%A')} at {at_label}"

    if freq == 'weekly':
        weekday = list(wanted)[0]
        cadence = f"every {_dt.strptime(weekday, '%a').strftime('%A')}"
    elif freq == 'twice_daily':
        cadence = 'twice a day'
    elif days == 'weekdays':
        cadence = 'every weekday'
    else:
        cadence = 'every day'

    return {'when': when, 'cadence': cadence, 'time_label': time_label,
            'next_at': next_at}


def arrival_cadence_phrase(cadence: str, time_label: str) -> str:
    """Turn next_digest_phrase()'s `cadence` into the phrase the arrival
    sentence uses, and say "every morning" only when it IS every morning.

    The founder-approved line is "it arrives every morning at {her time}". That
    sentence is true for the 7 AM default and false for the 7 PM customers we
    still have (and for weekdays-only, and for twice-daily). Rather than write
    two copies of the email, the phrase degrades to the accurate cadence
    next_digest_phrase already computed: "every weekday", "twice a day",
    "every Monday".
    """
    c = (cadence or '').strip()
    t = (time_label or '').upper()
    if c == 'every day' and 'PM' not in t and '12 AM' not in t:
        return 'every morning'
    return c or 'on your schedule'


def build_signup_confirmation_email(first_name: str, when: str, cadence: str,
                                    time_label: str) -> dict:
    """Return {'subject', 'html_body', 'text_body'} for the post-payment
    confirmation. Pure — no DB, no clock, no network — so the copy is testable
    and the admin preview renders byte-identical to what a customer receives.

    `when` / `cadence` / `time_label` come from next_digest_phrase(). This
    function refuses to invent a time, for the same reason the trial-ending
    builder refuses to invent a charge amount: a wrong time in a here-is-when-
    it-arrives email is worse than not sending one. (`when` is kept in the
    signature because the caller computes it and the admin preview reports it,
    even though the founder-approved copy names only the recurring time.)

    Founder-approved copy, 2026-08-01. Two things in it are load-bearing:
      - the second line says "nothing that already landed gets missed", NOT
        "it'll be fuller than a normal day". The fullness claim becomes a
        broken promise the moment the 30-day catch-up comes back thin, which
        is exactly what happened to the founder in July.
      - "your dashboard" is a real link, not a noun. She is being told where
        to change the time; a sentence that names a place with no way to reach
        it is the same as no sentence.
    """
    arrival = arrival_cadence_phrase(cadence, time_label)
    safe_first = (first_name or '').strip().split()[0] \
        if (first_name or '').strip() else ''
    dash = SIGNUP_CONFIRMATION_DASHBOARD_URL
    fine_print = ("$0 today. $9.99/month, billed annually, after your 2 weeks. "
                  "Cancel anytime from your dashboard.")

    lines = [
        (f"Your first briefing lands in your inbox within the hour. After "
         f"that it arrives {arrival} at {time_label}."),
        ("It looks back over the last 30 days, so nothing that already "
         "landed gets missed."),
    ]
    headline_lead = "That's everything," if safe_first else "That's everything."
    headline_em = f"{html_lib.escape(safe_first)}." if safe_first else ''
    reply_line = None
    # FIRST_DIGEST_ON_SCHEDULE_ENABLED (first-touch redesign, 2026-08-04):
    # under the on-schedule flow "within the hour" is a false promise — the
    # first briefing arrives with the next scheduled run, after her first
    # month of mail has been pulled together. Outcome-framed on purpose
    # (repo rule: never describe reading her mail; write the outcome —
    # no scanning/backfill/engineering vocabulary). `when` comes from
    # schedule_phrase_for_user via the caller, the same source every other
    # surface that names her digest time uses, so it cannot drift from the
    # cron. Flag OFF = the copy above, byte-identical.
    if first_digest_on_schedule_enabled():
        # Founder edit, 2026-08-05: plain welcome instead of "that's
        # everything" (a callback to nothing, on a first email with no
        # prior context), and the cadence sentence dropped — one clean
        # line about the first briefing, not two claims about timing.
        headline_lead = "Welcome to DailyNest."
        headline_em = ''
        lines = [
            f"Your first briefing arrives {when}.",
            ("It looks back over the last 30 days, so nothing that already "
             "landed gets missed."),
        ]
        # reply_to is 'hi@dailynest.io' on every send (email_service.
        # send_email), so this is a real, working invitation, not a
        # dead-end promise.
        reply_line = "Reply to this email with any questions."
    closing_html = (
        'Want it at a different time, or someone else on it too? Both live '
        f'on <a href="{dash}" style="color:#4A7AE5;font-weight:600;'
        'text-decoration:none;">your dashboard</a>.')
    closing_text = ("Want it at a different time, or someone else on it too? "
                    f"Both live on your dashboard: {dash}")
    trailing_html = [closing_html] + ([reply_line] if reply_line else [])
    trailing_text = [closing_text] + ([reply_line] if reply_line else [])

    return {
        'subject': "You're set. First briefing on its way.",
        'html_body': _connect_email_shell(
            eyebrow="You're in",
            headline_lead=headline_lead,
            headline_em=headline_em,
            paragraphs=lines + trailing_html,
            cta_label='Open your dashboard',
            cta_url=dash,
            footnote=fine_print,
        ),
        'text_body': (
            (f"{headline_lead} {headline_em}\n\n".replace('  ', ' ')
             if headline_em else f"{headline_lead}\n\n")
            + '\n\n'.join(lines) + '\n\n'
            + '\n\n'.join(trailing_text) + '\n\n'
            + fine_print + '\n\n'
            "--\n"
            "DailyNest\n"
            "https://dailynest.io  ·  Manage preferences: "
            "https://dailynest.io/settings"
        ),
    }


def schedule_phrase_for_user(user: dict, db=None, now=None) -> dict:
    """next_digest_phrase() for a user row, reading the schedule the cron will
    ACTUALLY fire on.

    Prefers the households row, because that (not the users row) is what
    scheduler._schedule_household_digest reads. They're synced at onboarding by
    sync_household_schedule_from_primary, but if they ever disagree the
    household row is the one that's true, and naming a time the cron won't
    honor is the single worst thing a "here's when it arrives" line can do.

    The timezone always comes off the USER: the household row carries a
    placeholder NY default for solo households that never re-synced.

    One implementation on purpose. Three surfaces now name her digest time (the
    signup confirmation, the first-briefing banner, the quiet-start email) and
    they must not be able to disagree with each other.
    """
    src = user or {}
    hh_id = src.get('household_id')
    if hh_id and db is not None:
        try:
            hh = db.fetch_household(hh_id)
            if hh and hh.get('digest_time'):
                src = hh
        except Exception as e:
            print(f"[schedule-phrase] household schedule read failed: {e!r}")
    return next_digest_phrase(
        digest_time=src.get('digest_time'),
        digest_frequency=src.get('digest_frequency'),
        digest_days=src.get('digest_days'),
        timezone_str=(user or {}).get('timezone'),
        # `now` lets a caller that already has an anchored clock (the digest
        # render, which freezes "now" in her timezone for the whole email)
        # use the SAME instant here. None keeps the live-clock behavior the
        # signup path has always had.
        now=now,
    )


# ===========================================================================
# QUIET-START EMAIL (2026-08-01)
#
# The first briefing with nothing in it. It happened to the founder in July:
# summer is quiet, the 30-day catch-up came back empty, and a blank digest as
# a first impression reads as a product that doesn't work rather than a school
# calendar that hasn't started yet.
#
# Deliberately FIRST-BRIEFING ONLY. "There wasn't much in the last 30 days" is
# a first-run sentence; on a random empty Tuesday in October it would be wrong,
# and the routine quiet digest already has its own voice (see
# digest_sender.QUIET_SUMMARY_LINE). This does not touch that path.
#
# Voice deliberately echoes FALL_CHECK_INTRO above, which the founder approved:
# same avalanche list, same "we'll catch every one of them" close, so the two
# read as one product.
# ===========================================================================

QUIET_START_SUBJECT = "Quiet so far. That won't last."

# The avalanche sentence. Shared with nothing today, but kept as a constant so
# a future edit can't drift the HTML and text parts apart.
_QUIET_START_AVALANCHE = (
    "That changes fast. Supply lists, forms, picture day, early dismissals, "
    "all at once, and we'll catch every one of them.")


def build_quiet_start_email(first_name: str, time_label: str,
                            cadence: str = 'every day',
                            is_summer: bool = True) -> dict:
    """Return {'subject', 'html_body', 'text_body'} for the empty first
    briefing. Pure, like every other builder here.

    `is_summer` exists because the approved first clause names the season.
    "Summer's quiet, so there wasn't much in the last 30 days" is the reason
    this email was written, and it is false for a November signup, so the
    caller passes the real answer from HER local month and the clause drops.
    Everything after it is season-neutral and never changes.
    """
    safe_first = (first_name or '').strip().split()[0] \
        if (first_name or '').strip() else ''
    arrival = arrival_cadence_phrase(cadence, time_label)

    opener = ("Summer's quiet, so there wasn't much in the last 30 days."
              if is_summer else "There wasn't much in the last 30 days.")
    if arrival == 'every morning':
        when_line = (f"Your briefing arrives at {time_label} each morning "
                     f"from here.")
    else:
        when_line = f"From here, your briefing arrives {arrival} at {time_label}."

    paragraphs = [f"{opener} {_QUIET_START_AVALANCHE}", when_line]
    return {
        'subject': QUIET_START_SUBJECT,
        'html_body': _connect_email_shell(
            eyebrow='Your first briefing',
            headline_lead=("Nothing needs you yet," if safe_first
                           else "Nothing needs you yet."),
            headline_em=(f"{html_lib.escape(safe_first)}." if safe_first else ''),
            paragraphs=paragraphs,
        ),
        'text_body': (
            (f"Nothing needs you yet, {safe_first}.\n\n" if safe_first
             else "Nothing needs you yet.\n\n")
            + '\n\n'.join(paragraphs) + '\n\n'
            "--\n"
            "DailyNest\n"
            "https://dailynest.io  ·  Manage preferences: "
            "https://dailynest.io/settings"
        ),
    }


def send_quiet_start_email(to_email: str, first_name: str, time_label: str,
                           cadence: str = 'every day',
                           is_summer: bool = True,
                           unsubscribe_url: str = 'https://dailynest.io/unsubscribe'):
    """Mail the quiet-start email. Carries the same List-Unsubscribe headers
    the digest itself does, because it is standing in for a digest send."""
    email = build_quiet_start_email(first_name, time_label, cadence, is_summer)
    send_customer_email(
        to=to_email,
        subject=email['subject'],
        html_body=email['html_body'],
        text_body=email['text_body'],
        extra_headers={
            'List-Unsubscribe': f'<{unsubscribe_url}>',
            'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
        },
    )
    print(f"[QuietStart] empty first briefing replaced for {to_email}")


def send_signup_confirmation_email(to_email: str, user_name: str, when: str,
                                   cadence: str, time_label: str):
    """Send the post-payment confirmation. Caller owns the flag check and the
    send-once claim (see web_server._send_signup_confirmation_async)."""
    first_name = (user_name or '').split()[0] if user_name else ''
    email = build_signup_confirmation_email(first_name, when, cadence,
                                            time_label)
    send_customer_email(
        to=to_email,
        subject=email['subject'],
        html_body=email['html_body'],
        text_body=email['text_body'],
    )
    print(f"[SignupConfirmation] sent to {to_email} (next digest {when})")


# ===========================================================================
# RE-AUTH RESCUE reconnect email (2026-07-06, jsedlis revoked-token incident)
# ===========================================================================

# force_consent=1 forces the FULL Google consent screen. Critical for a
# revoked/deleted-token user: a silent re-auth (returning-user fast path) can
# come back with NO refresh_token, so the user would "reconnect" and still be
# broken — the exact failure this feature exists to fix. force_consent=1 is the
# honored mechanism (auth_google only honors ?prompt=none; every other prompt
# value must route through ?force_consent=1 — see web_server.auth_google).
REAUTH_RECONNECT_URL = 'https://dailynest.io/auth/google?force_consent=1'


def reauth_rescue_enabled() -> bool:
    """Default-OFF gate for the AUTO reconnect email (REAUTH_RESCUE_ENABLED),
    read at call time so a Render env flip takes effect on the next sweep with
    no redeploy. The pause + resume are unconditional (correctness); only the
    email is gated. The /admin/preview-reauth endpoint ignores this flag."""
    return (os.environ.get('REAUTH_RESCUE_ENABLED', '') or '').strip().lower() \
        in ('1', 'true', 'yes', 'on')


def reauth_rescue_accounts() -> frozenset:
    """REAUTH_RESCUE_ACCOUNTS: comma-separated emails. When SET, the AUTO
    reconnect email goes ONLY to these accounts even with
    REAUTH_RESCUE_ENABLED on; unset = every eligible account (the
    behaviour before 2026-09-01). Built for the seven paying families
    whose Gmail died 2026-08-29 with nobody telling them, so the flip can
    reach exactly them without opening the fleet. Read at call time.
    The manual /admin/preview-reauth send ignores this, as it ignores
    the master flag. SUNSET: delete once the fleet-wide auto send has
    been on two clean weeks, or keep as the named-only rollback."""
    raw = os.environ.get('REAUTH_RESCUE_ACCOUNTS', '') or ''
    return frozenset(a.strip().lower() for a in raw.split(',') if a.strip())


def reauth_rescue_allows(email: str) -> bool:
    """True when the auto reconnect email may go to this address under
    the named-account list (no list = everyone)."""
    accounts = reauth_rescue_accounts()
    if not accounts:
        return True
    return (email or '').strip().lower() in accounts


def reauth_rescue_scope() -> str:
    """'named' when REAUTH_RESCUE_ACCOUNTS narrows the auto send to a
    list, else 'fleet'. Resolved live by /admin/flags (enum)."""
    return 'named' if reauth_rescue_accounts() else 'fleet'


def _build_reauth_rescue_html(first_name: str, inbox_email: str = '') -> str:
    """Canonical reconnect body plus the legacy path's visible controls."""
    from lifecycle import build_reconnect_email, _with_unsubscribe_footer
    body = build_reconnect_email(
        1, first_name, inbox_email or 'your Gmail')['html_body']
    body = _with_unsubscribe_footer(
        body, 'https://dailynest.io/unsubscribe')
    manage = ('<p style="font-family:Nunito,sans-serif;font-size:12px;">'
              '<a href="https://dailynest.io/settings">Manage preferences</a>'
              '</p>')
    return body.replace('</body>', manage + '</body>', 1)

def _build_reauth_rescue_text(first_name: str, inbox_email: str = '') -> str:
    """Canonical reconnect text plus the legacy path's visible controls."""
    from lifecycle import build_reconnect_email
    body = build_reconnect_email(
        1, first_name, inbox_email or 'your Gmail')['text_body']
    return (body + '\nManage preferences: https://dailynest.io/settings\n'
            'Unsubscribe: https://dailynest.io/unsubscribe\n')

def send_reauth_reconnect_email(to_email: str, user_name: str = ''):
    """Send the branded reconnect email. This function ALWAYS sends (no flag
    check) so the founder-QA preview endpoint can reach any address; callers on
    the automatic path gate on reauth_rescue_enabled() themselves."""
    first_name = (user_name or '').split()[0] if user_name else ''
    from lifecycle import build_reconnect_email
    built = build_reconnect_email(1, first_name, to_email)
    result = send_customer_email(
        to=to_email,
        subject=built['subject'],
        html_body=_build_reauth_rescue_html(first_name, to_email),
        text_body=_build_reauth_rescue_text(first_name, to_email),
        extra_headers={
            'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
            'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
        }
    )
    print(f"[ReauthRescue] Reconnect email sent to {to_email}")
    return result


# ===========================================================================
# Recipient-removed notice to the ACCOUNT HOLDER (2026-07-29)
# ===========================================================================
# Sent when a co-parent / nanny takes THEMSELVES off a digest through their own
# tokenized unsubscribe link. Never sent for a support-initiated removal via
# /admin/recipient/unsubscribe: telling a holder "they removed themselves" when
# support did it on a phoned-in request misattributes a person's action.
#
# Deliberately narrow. It states who, what, when, and where to undo it. It
# carries NO digest content, does not speculate about why, and does not frame
# the removal as an error. The holder can add them back; that is their call to
# make with the information, not ours to editorialize.

RECIPIENTS_SETTINGS_URL = 'https://dailynest.io/settings/recipients'


def build_recipient_removed_notice(holder_name: str, recipient_name: str,
                                   recipient_email: str, removed_on: str,
                                   settings_url: str = RECIPIENTS_SETTINGS_URL):
    """Render the notice for ONE removal. Returns (subject, html, text) so it
    can be previewed verbatim without sending (same shape as
    build_grade_advance_email).

    `removed_on` is a pre-formatted date string ("July 29, 2026") — the caller
    owns the timezone, since only it knows the holder's.
    """
    safe_first = (holder_name or '').strip().split()[0] \
        if (holder_name or '').strip() else 'there'
    who = (recipient_name or '').strip()
    addr = (recipient_email or '').strip()
    # "Ricky (ricky@x.com)" when we have a name, just the address when we don't.
    subject_who = f"{who} ({addr})" if who and addr else (who or addr or 'A recipient')
    on_part = f" on {removed_on}" if (removed_on or '').strip() else ""
    sentence = (f"{subject_who} removed themselves from your DailyNest "
                f"digest{on_part}. You can add them back any time in Settings.")

    subject = 'A recipient removed themselves from your digest'
    text = (
        f"Hi {safe_first},\n\n"
        f"{sentence}\n\n"
        f"Settings: {settings_url}\n\n"
        "--\n"
        "DailyNest\n"
        "https://dailynest.io"
    )
    html = f"""<!doctype html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<meta name="color-scheme" content="light only"><meta name="supported-color-schemes" content="light only">
<title>DailyNest</title>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;0,500;1,400&family=Nunito:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>
  body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
  body {{ margin: 0 !important; padding: 0 !important; width: 100% !important; }}
  @media only screen and (max-width: 600px) {{
    .dn-container {{ width: 100% !important; }}
    .dn-pad {{ padding-left: 22px !important; padding-right: 22px !important; }}
    .dn-headline {{ font-size: 26px !important; }}
  }}
</style></head>
<body style="margin:0;padding:0;background:#FDF8F3;font-family:Nunito,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#FDF8F3;">
  <tr><td align="center" style="padding:40px 16px;">
    <table role="presentation" class="dn-container" width="560" cellpadding="0" cellspacing="0" border="0" style="width:560px;max-width:100%;">
      <tr><td class="dn-pad" style="padding:0 28px;">

        <div style="margin:0 0 32px 0;">
          <img src="https://dailynest.io/static/brand/logo-horizontal-336.png" alt="DailyNest"
               width="168" height="44"
               style="display:block;width:168px;height:auto;max-width:168px;" />
        </div>

        <div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;margin:0 0 14px 0;">
          Digest recipients
        </div>

        <h1 class="dn-headline" style="font-family:'Fraunces',Georgia,serif;font-weight:400;font-size:32px;line-height:1.18;color:#E8726A;margin:0 0 22px 0;letter-spacing:-0.5px;">
          Your digest list <em style="font-style:italic;font-weight:400;color:#4A7AE5;">changed.</em>
        </h1>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 24px 0;font-weight:400;">
          Hi {_esc(safe_first)},
        </p>
        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 24px 0;font-weight:400;">
          {_esc(sentence)}
        </p>

        <div style="margin:8px 0 30px 0;">
          <a href="{settings_url}" style="display:inline-block;background:#4A7AE5;color:white;font-family:Nunito,sans-serif;font-size:14px;font-weight:700;padding:13px 28px;border-radius:100px;text-decoration:none;letter-spacing:0.2px;">
            Open Settings &rarr;
          </a>
        </div>

        <div style="height:1px;line-height:1px;font-size:0;background:#E4DCD0;margin:36px 0 22px;">&nbsp;</div>

        <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="width:100%;">
          <tr><td style="font-family:Nunito,sans-serif;font-size:12px;color:#8a8a94;line-height:1.5;">
            <a href="https://dailynest.io" style="color:#8a8a94;text-decoration:none;">dailynest.io</a>
            &nbsp; &middot; &nbsp;
            <a href="https://dailynest.io/settings" style="color:#8a8a94;text-decoration:none;">Manage preferences</a>
          </td></tr>
        </table>

      </td></tr>
    </table>
  </td></tr>
</table>
</body></html>"""
    return subject, html, text


def send_recipient_removed_notice(to_email: str, holder_name: str,
                                  recipient_name: str, recipient_email: str,
                                  removed_on: str):
    """Send the notice. Callers gate on the flag + on the DB write actually
    having flipped the row, so this function just sends.

    Transactional, like the digest itself: it is not governed by the marketing
    opt-out, because it reports a change to the account the holder pays for.
    """
    subject, html, text = build_recipient_removed_notice(
        holder_name, recipient_name, recipient_email, removed_on)
    send_customer_email(to=to_email, subject=subject, html_body=html, text_body=text)
    print(f"[recipient-removed] notice sent to {to_email}")


# ===========================================================================
# September grade auto-advance announce email (admin batch, 2026-08)
# ===========================================================================
# The batch auto-advances every kid one grade for the new school year and sends
# ONE branded email per family listing what changed, so the parent can fix any
# wrong line by replying (lands at hi@) or in Settings. Silence = accepted.

GRADE_ADVANCE_SETTINGS_URL = 'https://dailynest.io/settings/children'


def build_grade_advance_email(first_name: str, kid_lines,
                              settings_url: str = GRADE_ADVANCE_SETTINGS_URL):
    """Render the grade-advance announce email for ONE family. Returns
    (subject, html, text) so the admin endpoint can PREVIEW the exact rendered
    copy in dry-run without sending.

    `kid_lines` is a mixed list of per-kid dicts from
    Database.plan_grade_advance_for_child. Each kid is routed to one of three
    surfaces, in this order:

      1. CONFIRMATION LINES (a bulleted list): every advancing kid, PLUS every
         skipped kid whose skip_reason is 'parent_confirmed_this_season' (the
         parent already set the grade, so we state the current grade and show
         the school so they can catch a wrong/missing one). Rendering:
           - with school:   'Jack is starting 2nd grade at ECFS.'
           - no school:     'Jack is starting 2nd grade (we don't have their
                            school yet, add it on your dashboard so nothing
                            gets missed).'
      2. UNKNOWN-GRADE NUDGE (one short paragraph, only if any): skipped kids
         with skip_reason 'grade_unknown' or 'not_in_school_yet'. One sentence
         lists all their first names.

    An unknown-grade kid with NO confirmation kids still produces a valid email
    (the nudge paragraph carries it). Brand voice, no em-dashes, no exclamation
    points. Subject is a suggestion the founder can edit before the batch."""
    safe_first = (first_name or '').strip().split()[0] \
        if (first_name or '').strip() else 'there'
    subject = 'Quick check: grades for the new school year'

    surfaces = _render_grade_kid_surfaces(kid_lines)
    html = _build_grade_advance_html(
        safe_first, surfaces['kid_block_html'], surfaces['unknown_para_html'],
        settings_url)
    text = _build_grade_advance_text(
        safe_first, surfaces['text_lines'], surfaces['unknown_para_text'],
        settings_url)
    return subject, html, text


def _render_grade_kid_surfaces(kid_lines):
    """Shared three-surface router for the fall grade emails (the September
    grade-advance announce AND the early fall-check preview). Takes a mixed
    list of per-kid dicts from Database.plan_grade_advance_for_child and
    returns the rendered pieces both email shells drop in:

        {'text_lines': [..], 'kid_block_html': str,
         'unknown_para_text': str, 'unknown_para_html': str}

    Routing (order matters):
      1. CONFIRMATION LINES — every advancing kid, PLUS every skipped kid whose
         skip_reason is 'parent_confirmed_this_season' (parent already set the
         grade, so we state the current grade + school so they can catch a
         wrong/missing one). Rendering per kid:
           - with school:   'Jack is starting 2nd grade at ECFS.'
           - grade only:    '... (we don't have their school yet, add it ...)'
           - school only:   'Jack is set for the new year at ECFS.'
      2. UNKNOWN-GRADE NUDGE — skipped kids with skip_reason 'grade_unknown'
         or 'not_in_school_yet'. One sentence listing all their first names.
      Any other skip reason (already_advanced_this_season, at_top_grade,
      out_of_range) has nothing to say -> dropped.

    Callers own the intro sentence, subject, and shell so the two emails can
    diverge in voice while sharing the exact per-kid routing. No em-dashes,
    no exclamation points."""
    confirm_kids = []
    unknown_names = []
    for k in (kid_lines or []):
        name = (k.get('first_name') or k.get('name') or '').strip()
        if not name:
            continue
        reason = (k.get('skip_reason') or '') if k.get('skipped') else ''
        if reason in ('grade_unknown', 'not_in_school_yet'):
            unknown_names.append(name)
        elif (not k.get('skipped')) or reason == 'parent_confirmed_this_season':
            confirm_kids.append(k)

    # Build the confirmation sentences (advancing + parent-confirmed).
    text_lines = []
    html_rows = []
    for k in confirm_kids:
        name = (k.get('first_name') or k.get('name') or '').strip()
        school = (k.get('school') or '').strip()
        label = _grade_label_mid_sentence((k.get('new_label') or '').strip())
        # Defensive: the planner always stamps new_label, but a blank one must
        # never render "starting  at ECFS" in a fleet email.
        if label and school:
            sentence = f"{name} is starting {label} at {school}."
        elif label:
            sentence = (f"{name} is starting {label} (we don't have their "
                        f"school yet, add it on your dashboard so nothing "
                        f"gets missed).")
        elif school:
            sentence = f"{name} is set for the new year at {school}."
        else:
            continue
        text_lines.append(f"  - {sentence}")
        # One-tap confirm links, when the caller supplied the ids needed to
        # sign them. Falls back to a plain sentence otherwise, so the older
        # September announce path (which has no user_id on the kid dict) and
        # any test fixture keep rendering exactly as before.
        row_actions = ''
        uid = (k.get('user_id') or '').strip()
        cid = str(k.get('child_id') or k.get('id') or '').strip()
        if uid and cid:
            from digest_sender import signed_grade_confirm_url
            base = 'https://dailynest.io'
            yes_url = signed_grade_confirm_url(base, uid, cid, 'confirm')
            no_url = signed_grade_confirm_url(base, uid, cid, 'update')
            if yes_url and no_url:
                row_actions = (
                    "<div style=\"margin:7px 0 0 0;\">"
                    f"<a href=\"{yes_url}\" style=\"font-family:Nunito,sans-serif;"
                    "font-size:13px;font-weight:700;color:#4A7AE5;"
                    "text-decoration:none;margin-right:16px;\">That's right</a>"
                    f"<a href=\"{no_url}\" style=\"font-family:Nunito,sans-serif;"
                    "font-size:13px;font-weight:700;color:#8A8A94;"
                    "text-decoration:none;\">Update</a>"
                    "</div>"
                )
        html_rows.append(
            "<li style=\"font-family:'Fraunces',Georgia,serif;font-size:17px;"
            "line-height:1.6;color:#1a1a1f;margin:0 0 8px 0;\">"
            f"{_esc(sentence)}{row_actions}</li>"
        )

    kid_block_html = (
        "<ul style=\"margin:0 0 22px 0;padding:0 0 0 20px;\">"
        + ''.join(html_rows) + "</ul>"
    ) if html_rows else ''

    # Build the unknown-grade nudge paragraph (one sentence, all names joined).
    unknown_para_text = ''
    unknown_para_html = ''
    if unknown_names:
        joined = _join_names(unknown_names)
        # Keep pronouns neutral: we don't store one, so say "theirs" rather
        # than guessing "her"/"his".
        if len(unknown_names) == 1:
            unknown_para_text = (
                f"We don't have a grade for {joined}. Tell us what "
                f"{joined} is starting this year (or that they're not in "
                f"school yet) and we'll make sure nothing of theirs gets "
                f"missed.")
        else:
            unknown_para_text = (
                f"We don't have grades for {joined}. Tell us what "
                f"they're each starting this year (or that they're not in "
                f"school yet) and we'll make sure nothing of theirs gets "
                f"missed.")
        unknown_para_html = (
            "<p style=\"font-family:'Fraunces',Georgia,serif;font-size:17px;"
            "line-height:1.6;color:#1a1a1f;margin:0 0 22px 0;font-weight:400;\">"
            f"{_esc(unknown_para_text)}</p>"
        )

    return {
        'text_lines': text_lines,
        'kid_block_html': kid_block_html,
        'unknown_para_text': unknown_para_text,
        'unknown_para_html': unknown_para_html,
    }


def _grade_label_mid_sentence(label: str) -> str:
    """Case a grade label for mid-sentence prose: 'Kindergarten' ->
    'kindergarten', 'Daycare or preschool' -> 'daycare or preschool', but
    'Pre-K' and digit labels ('2nd grade') stay as-is."""
    if not label or label == 'Pre-K' or label[0].isdigit():
        return label
    return label[0].lower() + label[1:]


def _join_names(names):
    """Join first names naturally for prose: 'A', 'A and B', 'A, B, and C'."""
    names = [n for n in names if n]
    if not names:
        return ''
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return ", ".join(names[:-1]) + f", and {names[-1]}"


def _possessive(name: str) -> str:
    """Possessive of a first name in house copy style: names ending in s still
    get 's ('Silas' -> 'Silas's'), everyone else gets 's ('Jack' -> 'Jack's')."""
    name = (name or '').strip()
    if not name:
        return name
    return name + "'s"


def _fall_check_subject(kid_lines) -> str:
    """Personalize the fall-check subject with the kids' first names:
    'Quick check: Jack and Lucie's info for fall'. Dedup (case-insensitive),
    preserve roster order, and cap at 3 names -> 4+ falls back to the generic
    subject (reads like a mail merge otherwise). Empty names -> generic. Names
    of all-unknown-grade kids still count (they're named in the ask sentence).
    Only the LAST name in the join takes the possessive: 'Jack and Lucie's',
    'Jack, Lucie, and Silas's'."""
    names = []
    seen = set()
    for k in (kid_lines or []):
        name = (k.get('first_name') or k.get('name') or '').strip()
        if not name:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        names.append(name)
    if not names or len(names) > 3:
        return FALL_CHECK_SUBJECT
    if len(names) == 1:
        joined = _possessive(names[0])
    elif len(names) == 2:
        joined = f"{names[0]} and {_possessive(names[1])}"
    else:
        joined = ", ".join(names[:-1]) + f", and {_possessive(names[-1])}"
    return f"The school email avalanche is coming. Quick check on {joined} info."


def _one_line(value) -> str:
    """A header value with no CR/LF (subjects built from person-typed names)."""
    return re.sub(r'[\r\n]+', ' ', str(value or '')).strip()


def _esc(s: str) -> str:
    """Minimal HTML escaping for the kid sentences (names/schools are
    user-supplied)."""
    return (str(s or '')
            .replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))


def _build_grade_advance_html(first_name: str, kid_block_html: str,
                              unknown_para_html: str,
                              settings_url: str,
                              headline_lead: str = None,
                              headline_em: str = None,
                              intro_line: str = None,
                              intro_line_2: str = None,
                              closing_line: str = None,
                              cta_label: str = None,
                              cta_url: str = None,
                              extras_html: str = '',
                              hide_bottom_cta: bool = False) -> str:
    """Branded shell mirroring _build_reauth_rescue_html (cream bg, Fraunces
    two-tone headline, blue pill CTA to Settings, unsubscribe footer). No
    preview card / pricing line. No em-dashes.

    headline_lead / headline_em / intro_line default to the September
    grade-advance copy; the early fall-check email passes its own so both
    emails share this shell without duplicating chrome. closing_line /
    cta_label / cta_url likewise default to the Settings copy.

    hide_bottom_cta (default False, every existing caller unaffected):
    when True, the fixed-position button at the bottom is omitted, so a
    caller can place its own CTA earlier inside extras_html instead."""
    base_url = 'https://dailynest.io'
    safe_first = html_lib.escape(first_name or 'there')
    closing_line = closing_line or \
        "If anything's off, just reply to this email or fix it in Settings."
    cta_label = cta_label or 'Open Settings &rarr;'
    cta_url = cta_url or settings_url
    if headline_lead is None:
        headline_lead = "A new school year."
    if headline_em is None:
        headline_em = "A quick check before it starts."
    if intro_line is None:
        intro_line = _grade_advance_intro(bool(kid_block_html))
    intro_2_html = (
        '<p style="font-family:\'Fraunces\',Georgia,serif;font-size:17px;'
        'line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;">'
        + intro_line_2 + '</p>'
    ) if intro_line_2 else ''
    bottom_cta_html = '' if hide_bottom_cta else (
        '<div style="margin:8px 0 30px 0;">'
        '<a href="' + cta_url + '" style="display:inline-block;'
        'background:#4A7AE5;color:white;font-family:Nunito,sans-serif;'
        'font-size:14px;font-weight:700;padding:13px 28px;'
        'border-radius:100px;text-decoration:none;letter-spacing:0.2px;">'
        + cta_label + '</a></div>'
    )
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<meta name="color-scheme" content="light only"><meta name="supported-color-schemes" content="light only">
<title>DailyNest</title>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;0,500;1,400&family=Nunito:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>
  body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
  body {{ margin: 0 !important; padding: 0 !important; width: 100% !important; }}
  @media only screen and (max-width: 600px) {{
    .dn-container {{ width: 100% !important; }}
    .dn-pad {{ padding-left: 22px !important; padding-right: 22px !important; }}
    .dn-headline {{ font-size: 26px !important; }}
  }}
</style></head>
<body style="margin:0;padding:0;background:#FDF8F3;font-family:Nunito,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#FDF8F3;">
  <tr><td align="center" style="padding:40px 16px;">
    <table role="presentation" class="dn-container" width="560" cellpadding="0" cellspacing="0" border="0" style="width:560px;max-width:100%;">
      <tr><td class="dn-pad" style="padding:0 28px;">

        <div style="margin:0 0 32px 0;">
          <img src="{base_url}/static/brand/logo-horizontal-336.png" alt="DailyNest"
               width="168" height="44"
               style="display:block;width:168px;height:auto;max-width:168px;" />
        </div>

        <div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;margin:0 0 14px 0;">
          New school year
        </div>

        <h1 class="dn-headline" style="font-family:'Fraunces',Georgia,serif;font-weight:400;font-size:32px;line-height:1.18;color:#E8726A;margin:0 0 22px 0;letter-spacing:-0.5px;">
          {headline_lead} <em style="font-style:italic;font-weight:400;color:#4A7AE5;">{headline_em}</em>
        </h1>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;">
          Hi {safe_first},
        </p>
        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;">
          {intro_line}
        </p>
        {intro_2_html}

        {kid_block_html}
        {unknown_para_html}
        {extras_html}

        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 24px 0;font-weight:400;">
          {closing_line}
        </p>

        {bottom_cta_html}

        <div style="height:1px;line-height:1px;font-size:0;background:#E4DCD0;margin:36px 0 22px;">&nbsp;</div>

        <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="width:100%;">
          <tr><td style="font-family:Nunito,sans-serif;font-size:12px;color:#8a8a94;line-height:1.5;">
            <a href="https://dailynest.io" style="color:#8a8a94;text-decoration:none;">dailynest.io</a>
            &nbsp; &middot; &nbsp;
            <a href="{settings_url}" style="color:#8a8a94;text-decoration:none;">Manage preferences</a>
            &nbsp; &middot; &nbsp;
            <a href="{base_url}/unsubscribe" style="color:#8a8a94;text-decoration:none;">Unsubscribe</a>
          </td></tr>
        </table>

      </td></tr>
    </table>
  </td></tr>
</table>
</body></html>"""


def _build_grade_advance_text(first_name: str, text_lines, unknown_para_text,
                              settings_url: str, intro: str = None,
                              intro_2: str = '',
                              closing_line: str = None,
                              extras_text: str = '',
                              cta_label_text: str = None,
                              cta_url: str = None,
                              hide_bottom_cta: bool = False) -> str:
    """Plain-text fallback for the grade-advance email. No em-dashes.

    `intro` defaults to the September grade-advance opener; the early
    fall-check email passes its own. `intro_2` is an optional second
    paragraph (empty string = no-op, byte-identical to before).
    `hide_bottom_cta` (default False, every existing caller unaffected):
    when True, the fixed bottom "label: url" line is omitted, so a caller
    can place its own CTA earlier inside extras_text instead."""
    safe_first = first_name or 'there'
    if intro is None:
        intro = _grade_advance_intro(bool(text_lines))
    body = "\n".join(text_lines) if text_lines else ''
    parts = [f"Hi {safe_first},", "", intro, ""]
    if intro_2:
        parts.append(intro_2)
        parts.append("")
    if body:
        parts.append(body)
        parts.append("")
    if unknown_para_text:
        parts.append(unknown_para_text)
        parts.append("")
    if extras_text:
        parts.append(extras_text)
        parts.append("")
    parts.append(closing_line or
                 "If anything's off, just reply to this email or fix it in Settings.")
    parts.append("")
    if not hide_bottom_cta:
        parts.append(f"{cta_label_text or 'Open Settings'}: {cta_url or settings_url}")
        parts.append("")
    parts.append("--")
    parts.append("DailyNest")
    parts.append(
        f"https://dailynest.io  ·  Manage preferences: {settings_url}"
        "  ·  Unsubscribe: https://dailynest.io/unsubscribe")
    return "\n".join(parts)


def _grade_advance_intro(has_confirm_lines: bool) -> str:
    """Intro sentence, adaptive: 'we moved everyone up' only reads right when at
    least one kid actually advanced or is being confirmed. A nudge-only family
    (all kids unknown-grade) gets a softer opener."""
    if has_confirm_lines:
        return ("We moved everyone up a grade for the new school year. "
                "Quick check before school starts:")
    return ("A new school year's about to start, and we want to make sure "
            "we've got your kids right:")


def send_grade_advance_email(to_email: str, first_name: str, kid_lines,
                             settings_url: str = GRADE_ADVANCE_SETTINGS_URL):
    """Send the grade-advance announce email to ONE family. Reply-To is
    hi@dailynest.io (send_email default), so replies reach a human. Always
    sends — the admin endpoint owns the gating (dry-run vs execute)."""
    subject, html, text = build_grade_advance_email(
        first_name, kid_lines, settings_url)
    send_customer_email(
        to=to_email,
        subject=subject,
        html_body=html,
        text_body=text,
        extra_headers={
            'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
            'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
        }
    )
    print(f"[GradeAdvance] Announce email sent to {to_email}")


# ===========================================================================
# Early fall-check email (2026-08, sent BEFORE the Aug-18 grade-advance batch)
# Decoupled from the auto-advance so it can go out sooner: it PREVIEWS each
# kid's fall state (read-only, mutates nothing) and asks the parent to confirm.
# Reuses the shared three-surface router + branded shell, with its own calmer
# intro + subject. Parents confirm by replying or via Settings (which now
# stamps grade_confirmed_at, so the later batch skips them).
# ===========================================================================

FALL_CHECK_SUBJECT = "The school email avalanche is coming. One quick check first."

FALL_CHECK_INTRO = (
    "Believe it or not, summer is almost over, and the back-to-school email "
    "avalanche is already starting. Phase-in schedules, holiday lists, "
    "forms, picture day, all at once.")

FALL_CHECK_URGENCY_LINE = (
    "To send accurate digests, we need to know more about what's "
    "important to you.")

FALL_CHECK_INTRO_2 = (
    "We need to confirm your kid's new grade and make sure they haven't "
    "switched schools. " + FALL_CHECK_URGENCY_LINE + " Here's what we have:")


# Surfaces named in the fall-check email. Every URL here was verified live
# before being written, 2026-07-30 / 2026-08-01: /texting -> 200,
# /upload -> ungated for every signed-in customer, /settings/children has a
# real #add-child card, /settings/account has a real #sms-optin card.
# Forwarding is deliberately absent. forward_in.forward_in_enabled() is
# False, so a forwarded email would land nowhere; add it once that flag is
# on and tested end to end.
FALL_CHECK_EDIT_URL = 'https://dailynest.io/settings/children'
FALL_CHECK_SMS_URL = 'https://dailynest.io/settings/account#sms-optin'
FALL_CHECK_TEXTING_URL = 'https://dailynest.io/texting'
FALL_CHECK_UPLOAD_URL = 'https://dailynest.io/upload'
FALL_CHECK_ADD_CHILD_URL = 'https://dailynest.io/settings/children#add-child'

FALL_CHECK_EDIT_LINE_TEXT = (
    "Click here if anything looks wrong and edit in your dashboard: "
    + FALL_CHECK_EDIT_URL)

FALL_CHECK_EXTRAS_TEXT = (
    "We spent the summer making the digest itself sharper, and building a "
    "way to capture things that never show up as an email at all.\n\n"
    "Text us\n"
    "Text reminders are sent to you the evening before something needs "
    "you. And you can now send DailyNest a photo of a flyer, a "
    "screenshot of the parent WhatsApp thread, or anything else you "
    "don't want to forget, and it lands in your digest. Opt in on "
    "your dashboard: "
    + FALL_CHECK_SMS_URL + "\n\n"
    "Upload the calendar they never emailed you. The paper year-at-a-"
    "glance from the folder, the class list PDF, the sports schedule. "
    "Send us the file and every date in it lands in your digest: "
    + FALL_CHECK_UPLOAD_URL
)


def _fall_check_card_html(title, body, href, cta, badge=''):
    """One capability card. Coral rule, matching the brand pullquote
    pattern. Inline styles only, no em-dashes. Optional small blue 'New'
    badge next to the title for a feature customers have not seen before."""
    badge_html = (
        ' <span style="display:inline-block;background:#EAF0FC;color:#4A7AE5;'
        'font-family:Nunito,sans-serif;font-size:10.5px;font-weight:800;'
        'letter-spacing:0.4px;text-transform:uppercase;padding:2px 7px;'
        'border-radius:100px;vertical-align:middle;">' + badge + '</span>'
    ) if badge else ''
    return (
        '<div style="border-left:3px solid #E8726A;padding:2px 0 2px 16px;'
        'margin:0 0 20px 0;">'
        '<p style="font-family:Nunito,sans-serif;font-size:15px;'
        'font-weight:800;color:#1a1a1f;margin:0 0 5px 0;">' + title
        + badge_html + '</p>'
        '<p style="font-family:Nunito,sans-serif;font-size:14.5px;'
        'line-height:1.55;color:#3A3A44;margin:0 0 8px 0;">' + body + '</p>'
        '<a href="' + href + '" style="font-family:Nunito,sans-serif;'
        'font-size:13.5px;font-weight:700;color:#4A7AE5;'
        'text-decoration:none;">' + cta + ' &rarr;</a>'
        '</div>')


def _fall_check_edit_line_html() -> str:
    """Small text link under the kid list for whole-account edits (add a
    school, fix a name, add another kid) that the per-kid one-tap confirm
    links do not cover. Deliberately understated, plain text link rather
    than a button, so it does not compete with the per-kid confirm/update
    links above it."""
    return (
        '<p style="font-family:Nunito,sans-serif;font-size:13.5px;'
        'line-height:1.5;margin:2px 0 8px 0;">'
        '<a href="' + FALL_CHECK_EDIT_URL + '" style="color:#4A7AE5;'
        'font-weight:700;text-decoration:none;">Click here if anything '
        'looks wrong and edit in your dashboard</a>'
        '</p>')


FALL_CHECK_SUMMER_LINE = (
    "We spent the summer making the digest itself sharper, and building a "
    "way to capture things that never show up as an email at all.")

FALL_CHECK_SMS_CARD_TITLE = 'Text us'
FALL_CHECK_SMS_CARD_BODY = (
    "Text reminders are sent to you the evening before something needs "
    "you. And you can now send DailyNest a photo of a flyer, a "
    "screenshot of the parent WhatsApp thread, or anything else you "
    "don't want to forget, and it lands in your digest.")

FALL_CHECK_UPLOAD_CARD_TITLE = 'Upload the calendar they never emailed you'
FALL_CHECK_UPLOAD_CARD_BODY = (
    "The paper year-at-a-glance from the folder. The class list PDF. "
    "The sports schedule. Send us the file and every date in it "
    "lands in your digest.")


def _fall_check_extras_html() -> str:
    """SMS card first (the thing being highlighted this send), upload
    second. Inline styles only, no em-dashes."""
    return (
        '<p style="font-family:\'Fraunces\',Georgia,serif;font-size:17px;'
        'line-height:1.6;color:#1a1a1f;margin:26px 0 16px 0;font-weight:400;">'
        + FALL_CHECK_SUMMER_LINE + '</p>'
        + _fall_check_card_html(
            FALL_CHECK_SMS_CARD_TITLE, FALL_CHECK_SMS_CARD_BODY,
            FALL_CHECK_SMS_URL, 'Opt in on your dashboard', badge='New')
        + _fall_check_card_html(
            FALL_CHECK_UPLOAD_CARD_TITLE, FALL_CHECK_UPLOAD_CARD_BODY,
            FALL_CHECK_UPLOAD_URL, 'Upload a document'))


FALL_CHECK_EXTRAS_HTML = _fall_check_extras_html()
FALL_CHECK_EDIT_LINE_HTML = _fall_check_edit_line_html()


def build_fall_check_email(first_name: str, kid_lines,
                           settings_url: str = GRADE_ADVANCE_SETTINGS_URL):
    """Render the EARLY fall-check email for ONE family. Returns
    (subject, html, text) so the admin endpoint can PREVIEW the rendered copy
    in dry-run without sending.

    Same per-kid routing as the September announce (shared
    _render_grade_kid_surfaces), but the intro is a calmer heads-up and the
    headline/subject are the fall-check copy. Advancing kids read
    'Jack is starting 2nd grade at ECFS.' because the caller feeds the
    read-only plan output through the confirmation surface. No em-dashes,
    no exclamation points."""
    safe_first = (first_name or '').strip().split()[0] \
        if (first_name or '').strip() else 'there'
    subject = _fall_check_subject(kid_lines)

    surfaces = _render_grade_kid_surfaces(kid_lines)
    # Founder-requested closing (2026-07-19): reply OR the dashboard (the new
    # home shows each kid and links the editors), and an explicit ask to add
    # any child we don't know about.
    closing = ("If anything's off, or we're missing a child, just reply to "
               "this email or update it from your dashboard.")
    dash_url = 'https://dailynest.io/dashboard'
    # Two capabilities most customers do not know they have (founder call
    # 2026-07-30). BOTH are verified live before being named here: /texting
    # returns 200 and /upload is ungated for every signed-in customer.
    # Forwarding is deliberately NOT mentioned. forward_in.forward_in_enabled()
    # is False, so a forwarded email would land nowhere. Add it here only
    # after FORWARD_IN_ENABLED is flipped on and tested end to end.
    html = _build_grade_advance_html(
        safe_first, surfaces['kid_block_html'], surfaces['unknown_para_html'],
        settings_url,
        headline_lead="Summer's almost over.",
        headline_em="The school email avalanche is coming.",
        intro_line=FALL_CHECK_INTRO,
        intro_line_2=FALL_CHECK_INTRO_2,
        closing_line=closing,
        cta_label='Open your dashboard &rarr;',
        cta_url=dash_url,
        extras_html=FALL_CHECK_EDIT_LINE_HTML + FALL_CHECK_EXTRAS_HTML,
    )
    text = _build_grade_advance_text(
        safe_first, surfaces['text_lines'], surfaces['unknown_para_text'],
        settings_url, intro=FALL_CHECK_INTRO,
        intro_2=FALL_CHECK_INTRO_2,
        closing_line=closing,
        extras_text=FALL_CHECK_EDIT_LINE_TEXT + "\n\n" + FALL_CHECK_EXTRAS_TEXT,
        cta_label_text='Open your dashboard',
        cta_url=dash_url)
    return subject, html, text


FALL_CHECK_NO_KIDS_SUBJECT = "Add your kids before the school email avalanche hits"

FALL_CHECK_NO_KIDS_INTRO = (
    "Believe it or not, summer is almost over, and the back-to-school email "
    "avalanche is about to start. Right now there is nobody on your account "
    "for us to watch for, so nothing is landing in your digest. "
    + FALL_CHECK_URGENCY_LINE)

FALL_CHECK_NO_KIDS_CALLOUT = (
    "Add your kids and we will start reading their school email for you.")

FALL_CHECK_NO_KIDS_CLOSING = (
    "Takes about a minute per kid: name, school, grade. Reply to this "
    "email if you would rather we help you set it up.")


def _fall_check_callout_html(sentence: str) -> str:
    """A single sentence set apart in its own bordered box, same coral
    left-rule as the capability cards but no title/CTA of its own. Used
    when a sentence needs to read as a standalone callout rather than
    trailing off the end of a paragraph."""
    return (
        '<div style="border-left:3px solid #E8726A;padding:10px 0 10px 16px;'
        'margin:0 0 20px 0;">'
        '<p style="font-family:Nunito,sans-serif;font-size:15px;'
        'font-weight:700;color:#1a1a1f;line-height:1.5;margin:0;">'
        + sentence + '</p></div>')


def _fall_check_button_html(label: str, url: str, footnote: str = '') -> str:
    """Same blue pill button the shared shell renders at the bottom, built
    standalone so a caller can place it anywhere inside extras_html instead
    (paired with hide_bottom_cta=True on the shell call). Optional italic
    footnote line directly beneath it (e.g. 'or reply to this email').
    No negative margins — those render inconsistently across email
    clients, so spacing is carried entirely by the footnote paragraph's
    own bottom margin when one is present."""
    btn_margin_bottom = '10px' if footnote else '26px'
    footnote_html = (
        '<p style="font-family:\'Fraunces\',Georgia,serif;font-style:italic;'
        'font-size:14px;color:#8a8a94;margin:0 0 26px 0;">'
        + footnote + '</p>'
    ) if footnote else ''
    return (
        '<div style="margin:8px 0 ' + btn_margin_bottom + ' 0;">'
        '<a href="' + url + '" style="display:inline-block;'
        'background:#4A7AE5;color:white;font-family:Nunito,sans-serif;'
        'font-size:14px;font-weight:700;padding:13px 28px;'
        'border-radius:100px;text-decoration:none;letter-spacing:0.2px;">'
        + label + '</a></div>' + footnote_html)


def build_fall_check_no_kids_email(first_name: str) -> tuple:
    """Render the fall-check email for a family with ZERO children on the
    account. These users were previously skipped by admin_fall_check_email
    entirely (silently, via `if not children: continue`), so they never
    heard from us before school started. This is the founder-requested fix
    (2026-08-01): a distinct email, not the confirm-your-kids copy with an
    empty kid block, because there is nothing to confirm and the ask is
    different (add, not verify).

    Layout per founder direction (2026-08-03, then corrected same day): the
    'add your kids' ask is its own bold boxed callout, not the tail of the
    intro paragraph, and comes FIRST. The 'Go to Dashboard' button (same
    /settings/children#add-child target, relabeled) sits right after the
    callout, with an italic 'or reply to this email' line directly beneath
    it. Both the SMS and Upload cards use the SAME title/body as the
    has-kids email (FALL_CHECK_SMS_CARD_*/FALL_CHECK_UPLOAD_CARD_*) rather
    than separate wording, per 'the text copy should be the same as the
    original version' — this now includes Upload, which the first version
    of this variant deliberately left out and the founder asked back in.

    Returns (subject, html, text), matching build_fall_check_email's
    contract so the admin endpoint can preview or send either variant
    through the same code path."""
    safe_first = (first_name or '').strip().split()[0] \
        if (first_name or '').strip() else 'there'
    dashboard_label = 'Go to Dashboard'
    callout_html = _fall_check_callout_html(FALL_CHECK_NO_KIDS_CALLOUT)
    button_html = _fall_check_button_html(
        dashboard_label + ' &rarr;', FALL_CHECK_ADD_CHILD_URL,
        footnote='or reply to this email')
    sms_card_html = _fall_check_card_html(
        FALL_CHECK_SMS_CARD_TITLE, FALL_CHECK_SMS_CARD_BODY,
        FALL_CHECK_SMS_URL, 'Opt in on your dashboard', badge='New')
    upload_card_html = _fall_check_card_html(
        FALL_CHECK_UPLOAD_CARD_TITLE, FALL_CHECK_UPLOAD_CARD_BODY,
        FALL_CHECK_UPLOAD_URL, 'Upload a document')
    extras_html = callout_html + button_html + sms_card_html + upload_card_html

    button_text = (
        dashboard_label + ': ' + FALL_CHECK_ADD_CHILD_URL
        + '\nor reply to this email')
    sms_text = (
        FALL_CHECK_SMS_CARD_TITLE + '\n' + FALL_CHECK_SMS_CARD_BODY
        + ' Opt in on your dashboard: ' + FALL_CHECK_SMS_URL)
    upload_text = (
        FALL_CHECK_UPLOAD_CARD_TITLE + '\n' + FALL_CHECK_UPLOAD_CARD_BODY
        + ' Upload a document: ' + FALL_CHECK_UPLOAD_URL)
    extras_text = (
        FALL_CHECK_NO_KIDS_CALLOUT + "\n\n" + button_text + "\n\n"
        + sms_text + "\n\n" + upload_text)

    html = _build_grade_advance_html(
        safe_first, '', '',
        GRADE_ADVANCE_SETTINGS_URL,
        headline_lead="Summer's almost over.",
        headline_em="Add your kids before the emails start.",
        intro_line=FALL_CHECK_NO_KIDS_INTRO,
        closing_line=FALL_CHECK_NO_KIDS_CLOSING,
        hide_bottom_cta=True,
        extras_html=extras_html,
    )
    text = _build_grade_advance_text(
        safe_first, [], '',
        GRADE_ADVANCE_SETTINGS_URL, intro=FALL_CHECK_NO_KIDS_INTRO,
        closing_line=FALL_CHECK_NO_KIDS_CLOSING,
        extras_text=extras_text,
        hide_bottom_cta=True)
    return FALL_CHECK_NO_KIDS_SUBJECT, html, text


def send_fall_check_no_kids_email(to_email: str, first_name: str):
    """Send the zero-kids fall-check variant. Same transport as
    send_fall_check_email; only the rendered copy differs."""
    subject, html, text = build_fall_check_no_kids_email(first_name)
    send_customer_email(
        to=to_email,
        subject=subject,
        html_body=html,
        text_body=text,
        extra_headers={
            'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
            'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
        }
    )
    print(f"[FallCheck] No-kids fall-check email sent to {to_email}")


def send_fall_check_email(to_email: str, first_name: str, kid_lines,
                          settings_url: str = GRADE_ADVANCE_SETTINGS_URL):
    """Send the early fall-check email to ONE family. Reuses the same Resend
    transport + List-Unsubscribe headers as send_grade_advance_email; only the
    rendered copy differs. Always sends — the admin endpoint owns dry vs
    execute gating."""
    subject, html, text = build_fall_check_email(
        first_name, kid_lines, settings_url)
    send_customer_email(
        to=to_email,
        subject=subject,
        html_body=html,
        text_body=text,
        extra_headers={
            'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
            'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
        }
    )
    print(f"[FallCheck] Early fall-check email sent to {to_email}")


# ===========================================================================
# Win-back note from Alix (June 2026 — DISARMED, segment-preview first)
# Founder-approved 2026-06-13 personal note to the most-disengaged customers
# after a rough patch of broken digests. The send lane lives in
# scripts/winback_campaign.py (manual, dry-run by default). This builder is
# the branded email; Reply-To routes to hi@dailynest.io via send_email's
# fixed reply_to, so "just reply, it comes straight to me" lands where the
# founder reads it.
# ===========================================================================

WINBACK_SUBJECT = "A note from Alix at DailyNest"


def _build_winback_v2_html(first_name: str) -> str:
    """The win-back note, in the shared brand-v2 letter shell (same chrome as
    the drip flow + partner invite). Plain personal letter: greeting, four
    body paragraphs, signed 'Alix'. No CTA button, no preview card — it's a
    note, not a funnel step. Copy is locked (founder voice); do not reword.
    """
    from drip_emails import _branded_shell, _greeting_block, _para, _signoff_alix

    safe_first = html_lib.escape(first_name or 'there')
    content = (
        _greeting_block(f"Hi {safe_first},")
        + _para(
            "I'll be honest: over the past couple of weeks, some of your daily "
            "digests weren't good enough. A few had repeated items, missing camp "
            "dates, or didn't show up at all. That's on me, and I'm sorry.")
        + _para(
            "Here's what changed this week. DailyNest now reads your school and "
            "camp emails a new way. It pulls out the real things (picture day, "
            "the first day of camp, the form that's due) and leaves the noise "
            "out. And nothing reaches your inbox now unless it passes a quality "
            "check first.")
        + _para(
            "Your next few digests should feel different. If anything still "
            "looks off, just reply. It comes straight to me.")
        + _para("Thanks for sticking with us.")
        + _signoff_alix()
    )
    return _branded_shell(content)


def _build_winback_text(first_name: str) -> str:
    """Plain-text fallback for the win-back note. Same locked copy."""
    safe_first = first_name or 'there'
    return (
        f"Hi {safe_first},\n\n"
        "I'll be honest: over the past couple of weeks, some of your daily "
        "digests weren't good enough. A few had repeated items, missing camp "
        "dates, or didn't show up at all. That's on me, and I'm sorry.\n\n"
        "Here's what changed this week. DailyNest now reads your school and "
        "camp emails a new way. It pulls out the real things (picture day, the "
        "first day of camp, the form that's due) and leaves the noise out. And "
        "nothing reaches your inbox now unless it passes a quality check "
        "first.\n\n"
        "Your next few digests should feel different. If anything still looks "
        "off, just reply. It comes straight to me.\n\n"
        "Thanks for sticking with us.\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest\n"
        "https://dailynest.io  ·  Unsubscribe: https://dailynest.io/unsubscribe"
    )


def send_winback_email(to_email: str, user_name: str = None):
    """Send the win-back note to ONE customer. Reply-To is hi@dailynest.io
    (set by send_email), the founder's real reply address. Called only from
    scripts/winback_campaign.py --execute with an explicit recipient list —
    never wired into any boot hook or cron.

    HARD APPROVAL GATE (founder directive 2026-06-13: "Don't send email until
    I explicitly approve"): customer-campaign sends are BLOCKED in code until
    the founder sets WINBACK_APPROVED=1 in the environment. This is enforced
    here, not just by the script's --execute flag, so no code path can email
    a customer the win-back without her explicit env approval. Does NOT affect
    the daily product digest or founder-own test sends (different paths)."""
    if (os.environ.get('WINBACK_APPROVED') or '').strip().lower() not in (
            '1', 'true', 'yes', 'on'):
        raise RuntimeError(
            'Win-back send BLOCKED: WINBACK_APPROVED is not set. The founder '
            'must explicitly approve (set WINBACK_APPROVED=1 in Render env) '
            'before any customer win-back email can be sent.')
    first_name = (user_name or '').split()[0] if user_name else ''
    send_customer_email(
        to=to_email,
        subject=WINBACK_SUBJECT,
        html_body=_build_winback_v2_html(first_name),
        text_body=_build_winback_text(first_name),
        extra_headers={
            'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
            'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
        },
    )
    print(f"[Winback] Note sent to {to_email}")


# ===========================================================================
# Mother's Day referral email (May 2026 campaign)
# ===========================================================================

def _build_mothers_day_referral_v2_html(first_name: str, referral_url: str) -> str:
    """V2 brand-styled Mother's Day referral email. Sent to existing customers
    so they can share a unique link with friends. Recipient who clicks the link
    lands on /mothers-day with cohort=mothersday_2026 (30-day trial) and
    ?ref=<sender_user_id> for attribution.
    """
    base_url = 'https://dailynest.io'
    safe_first = html_lib.escape(first_name or 'there')

    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<meta name="color-scheme" content="light only"><meta name="supported-color-schemes" content="light only">
<title>DailyNest</title>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;0,500;1,400&family=Nunito:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>
  body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
  body {{ margin: 0 !important; padding: 0 !important; width: 100% !important; }}
  @media only screen and (max-width: 600px) {{
    .dn-container {{ width: 100% !important; }}
    .dn-pad {{ padding-left: 22px !important; padding-right: 22px !important; }}
    .dn-headline {{ font-size: 26px !important; }}
  }}
</style></head>
<body style="margin:0;padding:0;background:#FDF8F3;font-family:Nunito,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#FDF8F3;">
  <tr><td align="center" style="padding:40px 16px;">
    <table role="presentation" class="dn-container" width="560" cellpadding="0" cellspacing="0" border="0" style="width:560px;max-width:100%;">
      <tr><td class="dn-pad" style="padding:0 28px;">

        <div style="margin:0 0 32px 0;">
          <img src="{base_url}/static/brand/logo-horizontal-336.png" alt="DailyNest"
               width="168" height="44"
               style="display:block;width:168px;height:auto;max-width:168px;" />
        </div>

        <div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;margin:0 0 14px 0;">
          Mother's Day gift
        </div>

        <h1 class="dn-headline" style="font-family:'Fraunces',Georgia,serif;font-weight:400;font-size:32px;line-height:1.18;color:#E8726A;margin:0 0 22px 0;letter-spacing:-0.5px;">
          A referral link, <em style="font-style:italic;font-weight:400;color:#4A7AE5;">not flowers.</em>
        </h1>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;">
          Hi {safe_first},
        </p>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;">
          Mother's Day gift ideas that don't work: another candle, brunch with a 90-minute wait, a gift card she'll forget to use.
        </p>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;">
          Mother's Day gifts that <em style="font-style:italic;color:#4A7AE5;">do</em> work: not having to read every email from the school.
        </p>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 22px 0;font-weight:400;">
          You probably know the mom who texted you last week asking when the spring concert is because she missed the email. Send her this:
        </p>

        <div style="margin:8px 0 18px 0;">
          <a href="{referral_url}" style="display:inline-block;background:#4A7AE5;color:white;font-family:Nunito,sans-serif;font-size:14px;font-weight:700;padding:13px 28px;border-radius:100px;text-decoration:none;letter-spacing:0.2px;">
            See what she'll get &rarr;
          </a>
        </div>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:14px;line-height:1.5;color:#8a8a94;margin:0 0 8px 0;font-weight:400;">
          Or copy your link directly:
        </p>
        <div style="background:white;border:1px solid #E4DCD0;border-radius:10px;padding:14px 18px;margin:0 0 26px 0;">
          <a href="{referral_url}" style="font-family:Nunito,'SF Mono',Menlo,Consolas,monospace;font-size:13px;color:#4A7AE5;text-decoration:none;word-break:break-all;line-height:1.5;">
            {referral_url}
          </a>
        </div>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;">
          Thirty days of DailyNest, free, for any parent you send this to. No card charged today. Cancel in two clicks from the dashboard.
        </p>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 28px 0;font-weight:400;">
          Send it to one person. Send it to your group chat. Send it to her.
        </p>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:15px;line-height:1.5;color:#8a8a94;margin:0 0 6px 0;font-weight:400;font-style:italic;">
          DailyNest
        </p>

        <div style="height:1px;line-height:1px;font-size:0;background:#E4DCD0;margin:36px 0 22px;">&nbsp;</div>

        <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="width:100%;">
          <tr><td style="font-family:Nunito,sans-serif;font-size:12px;color:#8a8a94;line-height:1.5;">
            <a href="https://dailynest.io" style="color:#8a8a94;text-decoration:none;">dailynest.io</a>
            &nbsp; &middot; &nbsp;
            <a href="{base_url}/unsubscribe" style="color:#8a8a94;text-decoration:none;">Unsubscribe</a>
          </td></tr>
        </table>

      </td></tr>
    </table>
  </td></tr>
</table>
</body></html>"""


def _build_mothers_day_referral_v2_text(first_name: str, referral_url: str) -> str:
    """Plain-text fallback for clients that don't render HTML."""
    safe_first = first_name or 'there'
    return (
        f"Hi {safe_first},\n\n"
        "Mother's Day gift ideas that don't work: another candle, brunch with "
        "a 90-minute wait, a gift card she'll forget to use.\n\n"
        "Mother's Day gifts that do work: not having to read every email from "
        "the school.\n\n"
        "You probably know the mom who texted you last week asking when the "
        "spring concert is because she missed the email. Send her this:\n\n"
        f"{referral_url}\n\n"
        "Thirty days of DailyNest, free, for any parent you send this to. No "
        "card charged today. Cancel in two clicks from the dashboard.\n\n"
        "Send it to one person. Send it to your group chat. Send it to her.\n\n"
        "-- DailyNest\n\n"
        "--\n"
        "DailyNest\n"
        "https://dailynest.io  ·  Unsubscribe: https://dailynest.io/unsubscribe"
    )


def send_mothers_day_referral_email(to_email: str, user_name: str, referral_url: str):
    """Send the Mother's Day referral email to one customer. The referral_url
    should be that customer's unique referral link (i.e., dailynest.io/mothers-day?ref=<their_user_id>),
    which they then share with friends. Friends who sign up via that link get
    the 30-day cohort trial AND the customer gets credit via referrer_id."""
    first_name = (user_name or '').split()[0] if user_name else ''
    subject = "mother's day gift idea that doesn't involve brunch"
    send_customer_email(
        to=to_email,
        subject=subject,
        html_body=_build_mothers_day_referral_v2_html(first_name, referral_url),
        text_body=_build_mothers_day_referral_v2_text(first_name, referral_url),
        extra_headers={
            'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
            'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
        }
    )
    print(f"[MothersDayReferral] Sent to {to_email} with link {referral_url}")


def _build_lup_announcement_v2_html(first_name: str) -> str:
    """v2 brand-styled heads-up announcement for the LUP (Learned User
    Patterns) feature ramp. Sent ONLY to the small allowlist of friendly
    early users (Becky, Jordan) before LUP filtering kicks in for them.

    Mirrors the rescue/referral shell: cream bg, Fraunces serif headline
    with coral upright + blue italic, blue pill CTA. The 'preview card'
    slot shows what the actual in-digest activation footer will look like
    so they recognize it when it appears."""
    base_url = 'https://dailynest.io'
    safe_first = html_lib.escape(first_name or 'there')
    settings_url = f"{base_url}/settings/learning"

    # Mock the real activation footer. Style mirrors
    # DigestSender._lup_render_activation_footer exactly (linear-gradient
    # bg, same border, same copy) so the recipient sees an accurate
    # preview of the line that will appear in their digest.
    footer_preview = (
        '<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
        'style="width:100%;background:linear-gradient(135deg, #EEF2FF 0%, #FFF1F0 100%);'
        'border:1px solid #D6DFFF;border-radius:12px;padding:6px 18px 14px;">\n'
        '<tr><td style="font-family:Nunito,sans-serif;font-size:13.5px;'
        'color:#4A4A52;line-height:1.6;padding-top:18px;">\n'
        '  <span style="color:#E8726A;font-weight:700;">Heads up.</span> '
        'we noticed you skip <strong>Fundraising events</strong>. Starting today, '
        "we'll leave those out of your morning. "
        '<span style="color:#4A7AE5;font-weight:600;">Undo anytime in Settings</span>.\n'
        '</td></tr>\n'
        '</table>'
    )
    # Note: mdash here is part of the live in-digest footer rendering. The
    # brand "no em-dashes" rule applies to body copy, not to the literal
    # rendering of the product's own UI element being previewed.

    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<meta name="color-scheme" content="light only"><meta name="supported-color-schemes" content="light only">
<title>DailyNest</title>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;0,500;1,400&family=Nunito:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>
  body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
  body {{ margin: 0 !important; padding: 0 !important; width: 100% !important; }}
  @media only screen and (max-width: 600px) {{
    .dn-container {{ width: 100% !important; }}
    .dn-pad {{ padding-left: 22px !important; padding-right: 22px !important; }}
    .dn-headline {{ font-size: 26px !important; }}
  }}
</style></head>
<body style="margin:0;padding:0;background:#FDF8F3;font-family:Nunito,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#FDF8F3;">
  <tr><td align="center" style="padding:40px 16px;">
    <table role="presentation" class="dn-container" width="560" cellpadding="0" cellspacing="0" border="0" style="width:560px;max-width:100%;">
      <tr><td class="dn-pad" style="padding:0 28px;">

        <div style="margin:0 0 32px 0;">
          <img src="{base_url}/static/brand/logo-horizontal-336.png" alt="DailyNest"
               width="168" height="44"
               style="display:block;width:168px;height:auto;max-width:168px;" />
        </div>

        <div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;margin:0 0 14px 0;">
          Early access
        </div>

        <h1 class="dn-headline" style="font-family:'Fraunces',Georgia,serif;font-weight:400;font-size:32px;line-height:1.18;color:#E8726A;margin:0 0 22px 0;letter-spacing:-0.5px;">
          DailyNest just learned something. <em style="font-style:italic;font-weight:400;color:#4A7AE5;">Heads up before you see it.</em>
        </h1>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;">
          Hey {safe_first},
        </p>
        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;">
          Small note before this lands. I'm turning on a new behavior in your digest first, before opening it up more broadly. It's just a small testing group right now.
        </p>
        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 22px 0;font-weight:400;">
          DailyNest has been quietly watching which items you've been dismissing. Once it sees enough of a pattern, it'll start leaving those types of items out of your morning digest automatically. The first time that happens for any pattern, you'll see one line at the bottom of the digest:
        </p>

        <div style="margin:0 0 26px 0;">
          {footer_preview}
        </div>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 14px 0;font-weight:500;">
          Two promises built in:
        </p>
        <ol style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 26px 22px;padding:0;font-weight:400;">
          <li style="margin-bottom:8px;">Permission slips, deadlines, and anything time-sensitive are never filtered.</li>
          <li>Everything DailyNest has learned about your patterns is visible in Settings, and you can revoke any pattern with one tap.</li>
        </ol>

        <div style="margin:8px 0 26px 0;">
          <a href="{settings_url}" style="display:inline-block;background:#4A7AE5;color:white;font-family:Nunito,sans-serif;font-size:14px;font-weight:700;padding:13px 28px;border-radius:100px;text-decoration:none;letter-spacing:0.2px;">
            Open Settings &rarr;
          </a>
        </div>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;">
          If anything feels wrong once it kicks in, just reply and let me know. Otherwise it should just quietly make your mornings cleaner.
        </p>
        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 6px 0;font-weight:400;">
          Thanks for being an early user.
        </p>
        <p style="font-family:'Fraunces',Georgia,serif;font-style:italic;font-size:17px;line-height:1.6;color:#4A7AE5;margin:0 0 6px 0;font-weight:400;">
          Alix
        </p>

        <div style="height:1px;line-height:1px;font-size:0;background:#E4DCD0;margin:36px 0 22px;">&nbsp;</div>

        <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="width:100%;">
          <tr><td style="font-family:Nunito,sans-serif;font-size:12px;color:#8a8a94;line-height:1.5;">
            <a href="https://dailynest.io" style="color:#8a8a94;text-decoration:none;">dailynest.io</a>
            &nbsp; &middot; &nbsp;
            <a href="{base_url}/unsubscribe" style="color:#8a8a94;text-decoration:none;">Unsubscribe</a>
          </td></tr>
        </table>

      </td></tr>
    </table>
  </td></tr>
</table>
</body></html>"""


def _build_lup_announcement_v2_text(first_name: str) -> str:
    """Plain-text fallback for the LUP heads-up announcement."""
    safe_first = first_name or 'there'
    return (
        f"Hey {safe_first},\n\n"
        "Small note before this lands. I'm turning on a new behavior in "
        "your digest first, before opening it up more broadly. It's just "
        "a small testing group right now.\n\n"
        "DailyNest has been quietly watching which items you've been "
        "dismissing. Once it sees enough of a pattern, it'll start leaving "
        "those types of items out of your morning digest automatically. "
        "The first time that happens for any pattern, you'll see one line "
        "at the bottom of the digest:\n\n"
        "  Heads up: we noticed you skip [pattern label]. Starting today, "
        "we'll leave those out of your morning. Undo anytime in Settings.\n\n"
        "Two promises built in:\n"
        "  1. Permission slips, deadlines, and anything time-sensitive "
        "are never filtered.\n"
        "  2. Everything DailyNest has learned about your patterns is "
        "visible at https://dailynest.io/settings/learning, and you can "
        "revoke any pattern with one tap.\n\n"
        "If anything feels wrong once it kicks in, just reply and let me "
        "know. Otherwise it should just quietly make your mornings cleaner.\n\n"
        "Thanks for being an early user.\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest\n"
        "https://dailynest.io  ·  Unsubscribe: https://dailynest.io/unsubscribe"
    )


def _build_household_announcement_html(user, household):
    """Branded v2 HTML for the household-pairing announcement email.

    Sent once to every existing primary customer when the feature ships. Pricing
    line varies by user state (grandfathered vs paid annual).
    """
    from drip_emails import (
        _branded_shell, _greeting_block, _para, _cta_button, _signoff_alix,
    )

    is_grandfathered = (household and household.get('billing_tier') == 'grandfathered')
    first_name = (user.get('display_name') or 'there').split()[0]

    headline = (
        "<h1 style=\"font-family:'Fraunces',Georgia,serif;font-weight:400;"
        "font-size:36px;line-height:1.12;letter-spacing:-0.7px;color:#E8726A;"
        "margin:0 0 22px 0;\">"
        "Now you can add "
        "<em style=\"font-style:italic;font-weight:400;color:#4A7AE5;\">"
        "another inbox.</em>"
        "</h1>"
    )

    pricing_block = (
        _para("As a founding customer, this is included at no extra cost.")
        if is_grandfathered else
        _para(
            "The household tier is $25/month (billed annually) or $28/month. "
            "Since you're on the annual plan, we'll charge the prorated difference "
            "(a few dollars depending on how much of your year is left) when your "
            "partner accepts."
        )
    )

    content = (
        headline
        + _greeting_block(f"Hi {html_lib.escape(first_name)},")
        + _para(
            "If you and your partner both get kid emails. School, activities, "
            "appointments, pickup changes, soccer schedules, picture day reminders. "
            "DailyNest can now see both of your inboxes and roll everything into one "
            "daily digest."
        )
        + _para(
            "This is different from adding a recipient. A recipient gets a copy of your "
            "digest by email (good for a caretaker, grandparent, or partner who just wants "
            "the daily summary). A partner shares their inbox AND gets their own DailyNest "
            "account. You'll both see the same events, action items, and dismissals."
        )
        + pricing_block
        + _cta_button("https://dailynest.io/dashboard", "Open my dashboard")
        + _signoff_alix()
    )
    return _branded_shell(content)


def send_household_announcement(user, household):
    """Send the one-time household-pairing announcement to a primary user."""
    html = _build_household_announcement_html(user, household)
    subject = "Now you can add another inbox"
    return send_customer_email(to=user['email'], subject=subject, html_body=html,
                               user_id=user.get('id'))


SMS_BETA_SUBJECT = "Join the SMS Beta"
SMS_BETA_PREHEADER = ("A new look, a to-do list that earns its place, and "
                      "texts at exactly the right moment.")


def build_sms_beta_announcement_html(user):
    """Branded HTML for the 2026-07 'Join the SMS Beta' announcement.
    Copy approved verbatim by Alix 2026-07-18 (light mechanical edits only:
    the opt-in link became a CTA button; bold feature leads)."""
    from drip_emails import (_branded_shell, _greeting_block, _para,
                             _cta_button)
    first_name = (user.get('display_name') or 'there').split()[0]
    unsub_url = signed_unsubscribe_url(user.get('id', ''))

    def _feature(lead, rest):
        return _para(f"<strong>{lead}</strong> {rest}")

    content = (
        f'<span style="display:none;max-height:0;overflow:hidden;">'
        f'{SMS_BETA_PREHEADER}</span>'
        + _greeting_block(f"Hi {html_lib.escape(first_name)},")
        + _para(
            "While school emails have slowed down, we've been rebuilding "
            "DailyNest and adding new features to help you keep track of "
            "everything you need to remember.")
        + _feature(
            "A text at exactly the right moment.",
            "Now in beta: DailyNest texts you the night before, around 8, "
            "when tomorrow needs something. A jersey for theme day. A "
            "permission slip due at drop-off. Most nights it's silent; when "
            "it buzzes, it matters. And soon it works both ways: text back "
            "or send a voice note \"return library books Friday\" and it'll "
            "be in Friday's digest. You're invited to join the beta group.")
        + _cta_button("https://dailynest.io/dashboard",
                      "Opt in from your dashboard")
        + _para("<strong>Also new in DailyNest:</strong>")
        + _feature(
            "A cleaner digest.",
            "Your daily email got a redesign and now includes a to-do "
            "list. Some things don't have a date, they just need a parent: "
            "the form nobody set a deadline for, the lotion rule from camp. "
            "Your digest keeps a short list of these until they're handled, "
            "and it hides the fake ones, so what's there is real.")
        + _feature(
            "Vacation pause.",
            "Heading out? Pause your digest from your dashboard and it "
            "stays quiet until the date you pick, then resumes on its own. "
            "No unsubscribing, no pile-up email on your return day.")
        + _para("<strong>Next up:</strong>")
        + _feature(
            "Get anything into your digest.",
            "Some things never hit your inbox: the flyer taped to the camp "
            "door, the schedule in the class WhatsApp, the form your "
            "co-parent got instead of you. Soon you can snap a photo and "
            "text it to us, or forward the email to save@dailynest.io, and "
            "it lands in your digest either way.")
        + _para("Thanks for being an early user.")
        + _para("Alix")
    )
    return _branded_shell(content, unsubscribe_url=unsub_url)


SUMMER_CAMP_SUBJECT = "Help us prepare for summer"


def build_summer_camp_email(user):
    """Branded HTML + plaintext for the one-time summer "tell us your camps"
    blast. Returns (html, text).

    Asks the parent to add their kids' camps/programs to the Kids Profile (or
    reply), explains we read schedules behind links, and sets the expectation
    that login-gated camps need a forwarded PDF or the uploader. Regular
    classes/activities are picked up as usual.
    """
    from drip_emails import _branded_shell, _greeting_block, _para, _cta_button

    first_name = (user.get('display_name') or 'there').split()[0]
    unsub_url = signed_unsubscribe_url(user.get('id', ''))

    content = (
        _greeting_block(f"Hi {html_lib.escape(first_name)},")
        + _para(
            "Camp season's kicking off, and your inbox is about to fill up with "
            "schedules, packing lists, and forms."
        )
        + _para(
            "<strong>There's one quick thing that makes summer coverage much "
            "sharper: tell us which camps and programs your kids are in.</strong> "
            "It works for whatever your summer looks like, sleepaway, day camp, a "
            "specialty program, or a few different ones across the weeks. Just list "
            "them all."
        )
        + _para("The easiest way is right in your Kids Profile:")
        + _cta_button("https://dailynest.io/settings/children", "Add your camps")
        + _para(
            "Prefer not to click around? <strong>Just reply to this email</strong> "
            "with the camp names and which kid, and we'll take care of it for you."
        )
        + _para(
            "One heads-up: a handful of camps keep everything behind a login or "
            "portal, and that's the one place we can't always reach. If yours is "
            "like that, <strong>just forward the schedule or PDF to yourself once "
            "it lands, to the same inbox DailyNest reads, or drop it into our "
            "uploader at <a href=\"https://dailynest.io/upload\" "
            "style=\"color:#4A7AE5;\">dailynest.io/upload</a>.</strong> Either way, "
            "we'll pull the dates, deadlines, and pack lists into your morning "
            "email. Still stuck? Just reply and we'll sort it out."
        )
        + _para(
            "Your regular classes and activities? We pick those up as usual, "
            "nothing to add. This is just about summer camps and programs."
        )
        + _para("Alix")
    )
    html = _branded_shell(content, unsubscribe_url=unsub_url)

    text = (
        f"Hi {first_name},\n\n"
        "Camp season's kicking off, and your inbox is about to fill up with "
        "schedules, packing lists, and forms.\n\n"
        "There's one quick thing that makes summer coverage much sharper: tell us "
        "which camps and programs your kids are in. Sleepaway, day camp, a "
        "specialty program, or a few different ones across the weeks. Just list "
        "them all.\n\n"
        "Add them in your Kids Profile: https://dailynest.io/settings/children\n"
        "Or just reply to this email with the camp names and which kid, and we'll "
        "take care of it for you.\n\n"
        "One heads-up: a handful of camps keep everything behind a login or portal, "
        "and that's the one place we can't always reach. If yours is like that, "
        "forward the schedule or PDF to yourself (the inbox DailyNest reads), or "
        "drop it into our uploader at https://dailynest.io/upload. Either way, "
        "we'll pull the dates, deadlines, and pack lists into your morning email. "
        "Still stuck? Just reply and we'll sort it out.\n\n"
        "Your regular classes and activities? We pick those up as usual, nothing "
        "to add. This is just about summer camps and programs.\n\n"
        "Alix\n\n"
        f"Unsubscribe: {unsub_url}"
    )
    return html, text


def send_summer_camp_email(user):
    """Send the one-time summer camp blast to a single user dict
    (needs id, email, display_name)."""
    html, text = build_summer_camp_email(user)
    unsub_url = signed_unsubscribe_url(user.get('id', ''))
    return send_customer_email(
        to=user['email'],
        subject=SUMMER_CAMP_SUBJECT,
        html_body=html,
        text_body=text,
        extra_headers={
            'List-Unsubscribe': f'<{unsub_url}>',
            'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
        },
        idempotency_key=f"summercamp:{user.get('id', '')}",
        user_id=user.get('id'),
    )


# ---------------------------------------------------------------------------
# FORWARD-IN confirmation reply (save@dailynest.io)
# ---------------------------------------------------------------------------

def _build_forward_in_confirmation(kind: str, detail: dict):
    """Build the short 'Got it' reply a customer gets after forwarding an email
    to save@dailynest.io. Returns (subject, html, text).

    kind:
      'added'        -> named what we extracted (detail has 'events'/'actions')
      'miss'         -> honest miss: read it, found no date or to-do
      'rate_limited' -> they've hit today's forwarding limit

    Voice: calm, capable friend. Short. No em-dashes, no emojis.
    """
    detail = detail or {}

    if kind == 'rate_limited':
        subject = "You've hit today's forwarding limit"
        line = ("Thanks for sending this over. You've hit today's forwarding "
                "limit, so we didn't process this one. Forward it again tomorrow "
                "and we'll pull it in.")
    elif kind == 'added':
        events = int(detail.get('events') or 0)
        actions = int(detail.get('actions') or 0)
        parts = []
        if events:
            parts.append(f"{events} event{'s' if events != 1 else ''}")
        if actions:
            parts.append(f"{actions} to-do{'s' if actions != 1 else ''}")
        what = ' and '.join(parts) if parts else 'what you sent'
        subject = 'Got it'
        line = (f"Got it. We pulled {what} out of what you forwarded and added "
                f"{'them' if (events + actions) != 1 else 'it'} to your next "
                f"briefing. Nothing else to do.")
    else:  # 'miss'
        subject = 'Got it'
        line = ("Got it. We read it but didn't find a date or a to-do, so there "
                "was nothing to add to your briefing. It's saved to your timeline "
                "if you need it.")

    text = f"{line}\n\nAlix"

    html = (
        '<div style="font-family:Nunito,Arial,sans-serif;font-size:16px;'
        'color:#2D2A26;line-height:1.6;max-width:520px;margin:0 auto;'
        'padding:24px;">'
        f'<p style="margin:0 0 16px;">{line}</p>'
        '<p style="margin:0;color:#8A8178;">Alix</p>'
        '</div>'
    )
    return subject, html, text


def send_forward_in_confirmation(to_email: str, kind: str, detail: dict = None):
    """Send the forward-in confirmation reply. Called only when processing
    actually ran for a matched user (never to unmatched forwarders). Sends from
    the save@ address so the reply threads naturally with what they forwarded."""
    subject, html, text = _build_forward_in_confirmation(kind, detail)
    save_addr = os.environ.get('FORWARD_IN_ADDRESS', 'save@dailynest.io')
    return send_customer_email(
        to=to_email,
        subject=subject,
        html_body=html,
        text_body=text,
        from_email=save_addr,
        from_name='DailyNest',
    )


# ===========================================================================
# Mailed connect link (2026-07-31, email-first signup)
# ===========================================================================
# Two emails, both transactional, both to the address ON THE ACCOUNT.
#
#   send_connect_link_email      the link itself. She taps it from her Mail
#                                app, which opens her real default browser,
#                                where Google can see her saved password.
#   send_gmail_connected_email   "your Gmail was connected". Not decoration:
#                                if a forwarded link ever attaches the wrong
#                                mailbox, this is how the account holder finds
#                                out within seconds instead of never.

def _connect_email_shell(eyebrow: str, headline_lead: str, headline_em: str,
                         paragraphs, cta_label: str = None,
                         cta_url: str = None, footnote: str = None) -> str:
    """The standard branded shell (cream bg, Fraunces two-tone headline, blue
    pill CTA, footer), same structure as _build_reauth_rescue_html. Shared by
    both connect emails so they can't drift apart."""
    base_url = 'https://dailynest.io'
    body_html = ''.join(
        f'<p style="font-family:\'Fraunces\',Georgia,serif;font-size:17px;'
        f'line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;">'
        f'{p}</p>'
        for p in paragraphs
    )
    cta_html = ''
    if cta_label and cta_url:
        cta_html = (
            f'<div style="margin:8px 0 30px 0;">'
            f'<a href="{cta_url}" style="display:inline-block;background:#4A7AE5;'
            f'color:white;font-family:Nunito,sans-serif;font-size:14px;'
            f'font-weight:700;padding:13px 28px;border-radius:100px;'
            f'text-decoration:none;letter-spacing:0.2px;">{cta_label} &rarr;</a>'
            f'</div>'
        )
    foot_html = ''
    if footnote:
        foot_html = (
            f'<p style="font-family:Nunito,sans-serif;font-size:13px;'
            f'line-height:1.5;color:#8a8a94;margin:0 0 8px 0;">{footnote}</p>'
        )
    # A one-clause headline ("You're almost set.") has no second half to set in
    # blue italic. Emitting an empty <em> would leave a trailing space inside
    # the h1; omit the element entirely. Byte-identical whenever headline_em is
    # non-empty, which is every pre-existing caller.
    headline_html = headline_lead
    if headline_em:
        headline_html = (
            f'{headline_lead} <em style="font-style:italic;font-weight:400;'
            f'color:#4A7AE5;">{headline_em}</em>'
        )
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<meta name="color-scheme" content="light only"><meta name="supported-color-schemes" content="light only">
<title>DailyNest</title>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;0,500;1,400&family=Nunito:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>
  body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
  body {{ margin: 0 !important; padding: 0 !important; width: 100% !important; }}
  @media only screen and (max-width: 600px) {{
    .dn-container {{ width: 100% !important; }}
    .dn-pad {{ padding-left: 22px !important; padding-right: 22px !important; }}
    .dn-headline {{ font-size: 26px !important; }}
  }}
</style></head>
<body style="margin:0;padding:0;background:#FDF8F3;font-family:Nunito,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#FDF8F3;">
  <tr><td align="center" style="padding:40px 16px;">
    <table role="presentation" class="dn-container" width="560" cellpadding="0" cellspacing="0" border="0" style="width:560px;max-width:100%;">
      <tr><td class="dn-pad" style="padding:0 28px;">

        <div style="margin:0 0 32px 0;">
          <img src="{base_url}/static/brand/logo-horizontal-336.png" alt="DailyNest"
               width="168" height="44"
               style="display:block;width:168px;height:auto;max-width:168px;" />
        </div>

        <div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;margin:0 0 14px 0;">
          {eyebrow}
        </div>

        <h1 class="dn-headline" style="font-family:'Fraunces',Georgia,serif;font-weight:400;font-size:32px;line-height:1.18;color:#E8726A;margin:0 0 22px 0;letter-spacing:-0.5px;">
          {headline_html}
        </h1>

        {body_html}
        {cta_html}
        {foot_html}

        <div style="height:1px;line-height:1px;font-size:0;background:#E4DCD0;margin:36px 0 22px;">&nbsp;</div>

        <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="width:100%;">
          <tr><td style="font-family:Nunito,sans-serif;font-size:12px;color:#8a8a94;line-height:1.5;">
            <a href="https://dailynest.io" style="color:#8a8a94;text-decoration:none;">dailynest.io</a>
            &nbsp; &middot; &nbsp;
            <a href="{base_url}/settings" style="color:#8a8a94;text-decoration:none;">Manage preferences</a>
          </td></tr>
        </table>

      </td></tr>
    </table>
  </td></tr>
</table>
</body></html>"""


# Founder, 2026-08-01. Names no child on purpose: a subject built around one
# kid's name is wrong for every parent with two.
CONNECT_LINK_SUBJECT = "One tap and your briefings start"

# The fine print under the button. Two jobs: the link is single-use and short-
# lived (so a forwarded copy is not a standing key to her mailbox), and someone
# who did not sign up needs a way out that costs her nothing.
CONNECT_LINK_FINE_PRINT = (
    "This link is just for you and works for the next 7 days. Didn't mean to "
    "sign up? Ignore this and nothing happens.")


def build_connect_link_email(first_name: str, connect_url: str):
    """Returns (subject, html, text) for the connect-link email.

    Written for someone who signed up thirty seconds ago on her phone and is
    now looking at her inbox. It says what the link does, what she gets, and
    how long she has. No em dashes.

    NO FIRST-NAME GREETING, and `first_name` is accepted only so the two
    senders don't have to change shape. This email goes out BEFORE Google, and
    display_name is set from Google (auth.py) or, on the email-first path, from
    the local part of the typed address. So "Hi" here would either be blank or
    address her as "sarah.k.jones". Name-free is the honest version until the
    attach happens; every email after it may use the real name.
    """
    paragraphs = [
        ("Tap below to connect Gmail. It opens in your normal browser, so "
         "it's usually one tap."),
    ]
    html = _connect_email_shell(
        eyebrow='Connect Gmail',
        headline_lead="You're almost set.",
        headline_em='',
        paragraphs=paragraphs,
        cta_label='Connect Gmail',
        cta_url=connect_url,
        footnote=CONNECT_LINK_FINE_PRINT,
    )
    text = (
        "You're almost set.\n\n"
        "Tap the link below to connect Gmail. It opens in your normal "
        "browser, so it's usually one tap.\n\n"
        f"{connect_url}\n\n"
        f"{CONNECT_LINK_FINE_PRINT}\n\n"
        "--\n"
        "DailyNest\n"
        "https://dailynest.io  ·  Manage preferences: https://dailynest.io/settings"
    )
    return CONNECT_LINK_SUBJECT, html, text


def send_connect_link_email(to_email: str, user_name: str, connect_url: str):
    """Mail the connect link. Always to the address on the ACCOUNT — callers
    must never pass an address taken from a form."""
    subject, html, text = build_connect_link_email(user_name, connect_url)
    send_customer_email(to=to_email, subject=subject, html_body=html, text_body=text)
    print(f"[Connect] connect link emailed to {to_email}")


GMAIL_CONNECTED_SUBJECT = "Your Gmail is connected to DailyNest"


def build_gmail_connected_email(first_name: str, connected_email: str):
    """Returns (subject, html, text) for the post-attach confirmation.

    It names the mailbox that was connected, because the one thing this email
    exists to catch is the wrong mailbox being attached from a forwarded link.
    Someone who did not do this needs to recognise that in one glance.
    """
    safe_first = (first_name or '').strip().split()[0] \
        if (first_name or '').strip() else 'there'
    # Time-true second sentence (first-touch redesign, 2026-08-04): under
    # FIRST_DIGEST_ON_SCHEDULE_ENABLED nothing is "on its way" the minute
    # she connects — the first briefing arrives at her scheduled time. This
    # stays a security notice, not a second welcome, so it names no specific
    # clock time (the signup confirmation owns that). Flag OFF = the
    # original sentence, byte-identical.
    if first_digest_on_schedule_enabled():
        first_briefing_line = "Your first briefing arrives at your scheduled time."
    else:
        first_briefing_line = "Your first briefing is on its way."
    paragraphs = [
        f"Hi {safe_first},",
        f"<strong>{html_lib.escape(str(connected_email or ''))}</strong> is now connected to your DailyNest "
        f"account. {first_briefing_line}",
        ("If that wasn't you, disconnect it from your settings and email "
         "support@dailynest.io. We'll sort it out."),
    ]
    html = _connect_email_shell(
        eyebrow='Connected',
        headline_lead="Your Gmail is connected.",
        headline_em="Nothing else to do.",
        paragraphs=paragraphs,
        cta_label='Open DailyNest',
        cta_url='https://dailynest.io/dashboard',
    )
    text = (
        f"Hi {safe_first},\n\n"
        f"{connected_email} is now connected to your DailyNest account. "
        f"{first_briefing_line}\n\n"
        "If that wasn't you, disconnect it from your settings and email "
        "support@dailynest.io. We'll sort it out.\n\n"
        "https://dailynest.io/dashboard\n\n"
        "--\n"
        "DailyNest\n"
        "https://dailynest.io  ·  Manage preferences: https://dailynest.io/settings"
    )
    return GMAIL_CONNECTED_SUBJECT, html, text


def send_gmail_connected_email(to_email: str, user_name: str,
                               connected_email: str):
    """Send the "your Gmail was connected" confirmation to the ACCOUNT address
    (which is not necessarily the mailbox that was just connected — that
    difference is the entire point)."""
    subject, html, text = build_gmail_connected_email(user_name, connected_email)
    send_customer_email(to=to_email, subject=subject, html_body=html, text_body=text)
    print(f"[Connect] connected-confirmation emailed to {to_email}")
