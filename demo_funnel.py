"""
Demo funnel — 3-briefing sample digest sequence.

Top-of-funnel email-capture flow that runs from /mothers-day:
  1. User submits email → we fire Briefing #1 immediately (~2 min).
  2. Briefing #2 fires at 6:47 AM ET the next morning.
  3. Briefing #3 fires at 6:47 AM ET the morning after.
  Each briefing has a "Connect Gmail and start 2 weeks free" CTA that
  hops to /mothers-day/connect?t=<signed_token>&b=<n>, where the token
  authenticates the lead identity and pre-fills email via Google's
  login_hint OAuth parameter.

Dispatch lives in two places:
  - Briefing #1: in-process daemon thread spawned from /mothers-day/lead.
  - Briefings #2/#3: APScheduler job inside web_server's _start_scheduler
    that calls run_scheduled_sends() every 15 min and gates on
    "current ET hour >= 6 and minute >= 47" so we don't deliver at
    midnight UTC.

Conversion attribution is on the demo_funnel_leads row:
  - clicked_oauth_from_briefing — the briefing N whose CTA was clicked first.
  - conversion_briefing — the briefing N attributed to the actual OAuth
    completion. Set by auth.handle_oauth_callback when it sees a
    matching demo_funnel_lead row for the email.
"""

from __future__ import annotations

import os
import hmac
import hashlib
import base64
from datetime import datetime
from typing import Dict, Optional

# Brand tokens — keep in sync with templates/base.html. Inlined here so
# the email HTML doesn't rely on any external CSS (gmail strips it).
COLOR_CREAM = '#FDF8F3'
COLOR_PAPER = '#FFFFFF'
COLOR_INK = '#1A1A1F'
COLOR_TEXT_DIM = '#4A4A52'
COLOR_TEXT_MUTE = '#8A8A94'
COLOR_LINE = '#E4DCD0'
COLOR_CORAL = '#E8726A'
COLOR_BLUE = '#4A7AE5'
COLOR_BLUE_DEEP = '#3D66C8'
COLOR_LILY = ('#F6E0DD', '#6E2C28')   # bg, text — kid pill
COLOR_ETHAN = ('#DDE6F0', '#2C4A6E')
COLOR_FAMILY = ('#E8E4DC', '#5A4A3A')

# PNG, not SVG: this is an email shell and Gmail does not render SVG in email.
# Generated from logo-horizontal.svg by scripts/build_logo_png.py.
LOGO_URL = 'https://dailynest.io/static/brand/logo-horizontal-336.png'

DEFAULT_BASE_URL = os.environ.get('PUBLIC_BASE_URL', 'https://dailynest.io')


# ============================================================
# Signed token for /mothers-day/connect URLs
# ============================================================

def _hmac_secret() -> bytes:
    """Use SECRET_KEY (Flask session secret) as the HMAC key. Same
    secret rotation cadence as the rest of the app."""
    secret = os.environ.get('SECRET_KEY') or 'dev-secret-not-for-prod'
    return secret.encode('utf-8')


def token_for_lead(lead: Dict) -> str:
    """Build a signed token authenticating a demo-funnel lead. Embeds
    lead id + email; HMAC-signed so the URL can't be forged. Compact
    base64 for clean URLs."""
    payload = f"{lead['id']}:{lead['email']}".encode('utf-8')
    sig = hmac.new(_hmac_secret(), payload, hashlib.sha256).digest()[:16]
    blob = payload + b'|' + sig
    return base64.urlsafe_b64encode(blob).decode('ascii').rstrip('=')


def verify_lead_token(token: str, db) -> Optional[Dict]:
    """Verify a signed token and return the matching lead dict, or
    None on any failure. Constant-time comparison so we don't leak
    timing info on tampered tokens."""
    if not token:
        return None
    try:
        # Restore base64 padding stripped by token_for_lead
        padding = '=' * (-len(token) % 4)
        blob = base64.urlsafe_b64decode(token + padding)
        payload, sep, sig = blob.rpartition(b'|')
        if sep != b'|' or not payload or not sig:
            return None
        expected = hmac.new(_hmac_secret(), payload, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(expected, sig):
            return None
        parts = payload.decode('utf-8').split(':', 1)
        if len(parts) != 2:
            return None
        lead_id = int(parts[0])
        email = parts[1]
    except Exception:
        return None
    lead = db.get_demo_funnel_lead(lead_id)
    if not lead:
        return None
    if (lead.get('email') or '').lower() != email.lower():
        return None
    return lead


def connect_url_for_lead(lead: Dict, briefing_num: int,
                         base_url: str = None) -> str:
    """Build the /mothers-day/connect URL for a given lead + briefing."""
    base = (base_url or DEFAULT_BASE_URL).rstrip('/')
    token = token_for_lead(lead)
    return f"{base}/mothers-day/connect?t={token}&b={briefing_num}"


def stop_url_for_lead(lead: Dict, base_url: str = None) -> str:
    """Build the /mothers-day/stop URL for opting out of the demo
    sequence. One-click — no confirmation required, just stamps the
    lead row and shows a confirmation page."""
    base = (base_url or DEFAULT_BASE_URL).rstrip('/')
    token = token_for_lead(lead)
    return f"{base}/mothers-day/stop?t={token}"


def unsubscribe_headers_for_lead(lead: Dict, base_url: str = None) -> dict:
    """List-Unsubscribe headers for a demo briefing: the lead's own signed
    stop link (the same one printed in the footer), with the RFC 8058
    one-click marker. /mothers-day/stop accepts the POST."""
    from email_service import unsubscribe_headers
    return unsubscribe_headers(stop_url_for_lead(lead, base_url))


# ============================================================
# Briefing content — fictional Lily/Ethan family
# ============================================================
#
# Identical content for every lead. Three days of a typical school
# week so the recipient can see what a real morning would look like.
# Copy is authored to match brand voice (calm, capable friend; no
# em-dashes; no exclamation points; contractions; no SaaS adjectives).

BRIEFING_CONTENT = {
    1: {
        'subject': 'Your first briefing — see what your mornings could look like',
        'preheader': 'A real DailyNest briefing, on us. No Gmail connection needed.',
        'date_eyebrow': 'TUESDAY · MAY 5',
        'hero_coral': 'Three things on the radar today.',
        'hero_blue': "You're set.",
        'narrative': "Lily has early dismissal at noon for parent-teacher conferences. Ethan needs his permission slip signed for Friday's museum trip. Soccer practice is on as scheduled.",
        'today': [
            {
                'kid': 'Lily', 'kind': 'event',
                'title': 'Early dismissal at 12:00 PM',
                'meta': 'Parent-teacher conferences. Pickup at the main entrance.',
                'pill_label': 'SCHOOL', 'time': '12:00 PM',
            },
            {
                'kid': 'Ethan', 'kind': 'action',
                'title': 'Sign field trip permission slip',
                'meta': 'Due Friday. Natural History Museum.',
                'pill_label': 'SCHOOL',
            },
            {
                'kid': 'Ethan', 'kind': 'event',
                'title': 'Soccer practice',
                'meta': 'Field 4. Coach Diane reminded everyone to bring water.',
                'pill_label': 'SPORTS', 'time': '3:30 PM',
            },
        ],
        'this_week': [
            {
                'kid': 'Ethan', 'when': 'FRI', 'kind': 'event',
                'title': 'Field trip — Natural History Museum',
                'meta': '', 'pill_label': 'SCHOOL',
            },
            {
                'kid': 'Lily', 'when': 'FRI', 'kind': 'event',
                'title': 'Annual checkup, 4:15 PM with Dr. Nguyen',
                'meta': '', 'pill_label': 'MEDICAL',
            },
            {
                'kid': 'Lily', 'when': 'SAT', 'kind': 'event',
                'title': "Birthday party at Maya's, 2-4 PM",
                'meta': "RSVP'd yes. Address in source email.",
                'pill_label': 'SOCIAL',
            },
        ],
        'closer_narrative': "This was a sample briefing, built from a fictional family, sent so you can see the format. Tomorrow morning at 6:47am, we'll send another one.",
        'cta_lead': 'Want one for your real inbox? Connect your Gmail and we\'ll send you the real thing every morning, free for 2 weeks.',
        'cta_label': 'Start free trial',
        'cta_fineprint': 'Free for 2 weeks. No charge until your trial ends. Cancel in two clicks.',
    },
    2: {
        'subject': 'Wednesday — One thing changed, two things to handle',
        'preheader': "Soccer's rained out. Spring concert tickets opened. Picture day's Friday.",
        'date_eyebrow': 'WEDNESDAY · MAY 6',
        'hero_coral': "Soccer's off.",
        'hero_blue': 'The week just got easier.',
        'narrative': "Coach Diane canceled tonight's practice. Spring concert ticket sales opened this morning. Picture day is Friday and Ethan still needs the order form.",
        'today': [
            {
                'kid': 'Ethan', 'kind': 'action',
                'title': 'Picture day order form',
                'meta': 'Friday. Cash or check, no online option this year.',
                'pill_label': 'SCHOOL',
            },
            {
                'kid': 'Ethan', 'kind': 'event',
                'title': 'Soccer practice canceled',
                'meta': 'Field conditions. Coach Diane said make-up TBD.',
                'pill_label': 'SPORTS',
            },
            {
                'kid': 'Lily', 'kind': 'event',
                'title': 'Spring concert tickets on sale',
                'meta': 'Tickets are $8. Concert is May 22nd at 7 PM.',
                'pill_label': 'SCHOOL',
            },
        ],
        'this_week': [
            {
                'kid': 'Family', 'when': 'FRI', 'kind': 'event',
                'title': 'Picture day',
                'meta': "Lily's wearing the green dress. Ethan, your call.",
                'pill_label': 'SCHOOL',
            },
            {
                'kid': 'Ethan', 'when': 'FRI', 'kind': 'event',
                'title': 'Field trip — Natural History Museum',
                'meta': 'Permission slip due. Lunch packed. $5 for gift shop.',
                'pill_label': 'SCHOOL',
            },
            {
                'kid': 'Lily', 'when': 'FRI', 'kind': 'event',
                'title': 'Annual checkup, 4:15 PM',
                'meta': '', 'pill_label': 'MEDICAL',
            },
            {
                'kid': 'Lily', 'when': 'SAT', 'kind': 'event',
                'title': "Birthday party at Maya's, 2-4 PM",
                'meta': '', 'pill_label': 'SOCIAL',
            },
        ],
        'closer_narrative': "Day two of your sample briefings. One more tomorrow. This is what every Wednesday could look like. No scrolling, no missed picture day, no 47 emails.",
        'cta_lead': "Connect your Gmail and we'll send you the real thing every morning. Free for 2 weeks, no charge until your trial ends.",
        'cta_label': 'Start free trial',
        'cta_fineprint': 'Free for 2 weeks. No charge until your trial ends. Cancel in two clicks.',
    },
    3: {
        'subject': 'Thursday — Picture day eve, and one thing you almost missed',
        'preheader': 'Order form due today. Field trip lunch reminder. Snack week starts Monday.',
        'date_eyebrow': 'THURSDAY · MAY 7',
        'hero_coral': "Picture day's tomorrow.",
        'hero_blue': "You're ahead of it.",
        'narrative': "Order form is due today. Tomorrow's field trip needs a packed lunch and $5 cash. Heads up: you're snack parent next week.",
        'today': [
            {
                'kid': 'Ethan', 'kind': 'action',
                'title': 'Picture day order form due TODAY',
                'meta': 'Last call. Office closes at 3 PM.',
                'pill_label': 'SCHOOL',
            },
            {
                'kid': 'Ethan', 'kind': 'action',
                'title': "Pack lunch for tomorrow's field trip",
                'meta': "School isn't providing one. Pack extra water.",
                'pill_label': 'SCHOOL',
            },
        ],
        'this_week': [
            {
                'kid': 'Family', 'when': 'FRI', 'kind': 'event',
                'title': 'Picture day',
                'meta': 'Combs and clean shirts ready.',
                'pill_label': 'SCHOOL',
            },
            {
                'kid': 'Ethan', 'when': 'FRI', 'kind': 'event',
                'title': 'Field trip',
                'meta': 'Bus leaves at 9 AM sharp.',
                'pill_label': 'SCHOOL',
            },
            {
                'kid': 'Lily', 'when': 'FRI', 'kind': 'event',
                'title': 'Checkup, 4:15 PM', 'meta': '',
                'pill_label': 'MEDICAL',
            },
            {
                'kid': 'Lily', 'when': 'SAT', 'kind': 'event',
                'title': "Maya's birthday party", 'meta': '',
                'pill_label': 'SOCIAL',
            },
            {
                'kid': "Lily's class", 'when': 'NEXT WEEK', 'kind': 'action',
                'title': "You're snack parent",
                'meta': 'Sign-up sheet went out yesterday. Goldfish and grapes are easy wins.',
                'pill_label': 'SCHOOL',
            },
        ],
        'closer_narrative': "Last one. We hope you've enjoyed the view from the other side. Three days from now, this could be your real inbox. Sorted, scannable, signed off before your second cup.",
        'cta_lead': "Connect your Gmail and the next briefing is your real one. Free for 2 weeks, then $9.99 a month, billed annually. Cancel anytime.",
        'cta_label': 'Start free trial',
        'cta_fineprint': 'Free for 2 weeks. No charge until your trial ends. Cancel in two clicks.',
    },
}


# ============================================================
# HTML builders
# ============================================================

def _kid_pill_colors(kid: str) -> tuple:
    k = (kid or '').strip().lower()
    if k == 'lily':
        return COLOR_LILY
    if k == 'ethan':
        return COLOR_ETHAN
    return COLOR_FAMILY


def _kid_pill(kid: str) -> str:
    bg, fg = _kid_pill_colors(kid)
    return (
        f'<span style="display:inline-block;background:{bg};color:{fg};'
        f'font-family:Nunito,sans-serif;font-size:10px;font-weight:700;'
        f'padding:2px 8px;border-radius:100px;margin-right:6px;'
        f'letter-spacing:0.3px;vertical-align:1px;">{kid}</span>'
    )


def _category_pill(label: str) -> str:
    """Small category eyebrow above the title (SCHOOL / SPORTS / etc.)."""
    palette = {
        'SCHOOL': ('#E6EBFA', '#3858B5'),
        'SPORTS': ('#FFF1D6', '#8a5b16'),
        'SOCIAL': ('#FCE6E4', '#A8423A'),
        'MEDICAL': ('#E6F4EC', '#2A8A56'),
        'DANCE': ('#F4E6EE', '#8B4A6B'),
    }
    bg, fg = palette.get(label.upper(), ('#F4EDE4', '#6B5840'))
    return (
        f'<span style="display:inline-block;background:{bg};color:{fg};'
        f'font-family:Nunito,sans-serif;font-size:9px;font-weight:800;'
        f'padding:2px 8px;border-radius:100px;letter-spacing:1px;'
        f'text-transform:uppercase;margin-right:8px;'
        f'vertical-align:1px;">{label.upper()}</span>'
    )


def _affordances_for(kind: str) -> str:
    """Sample affordance row matching the live digest's two-tier
    pattern. For demo briefings the links don't need to function —
    they're visual reference only. Render as styled text spans, no
    href. (Future: wire dismiss to a unsubscribe-style endpoint.)"""
    if kind == 'action':
        primary = 'Mark done'
    else:
        primary = '+ Add to calendar'
    return (
        '<div style="margin-top:8px;font-family:Nunito,sans-serif;line-height:1.5;">'
        '<span style="white-space:nowrap;">'
        f'<span style="font-size:11px;font-weight:700;color:{COLOR_BLUE};'
        f'letter-spacing:0.3px;">{primary}</span>'
        f'<span style="color:#C9C2B5;font-size:11px;margin:0 6px;">·</span>'
        f'<span style="font-size:11px;font-weight:700;color:{COLOR_BLUE};'
        f'letter-spacing:0.3px;">Who\'s got it?</span>'
        '</span>'
        '<span style="display:inline-block;width:14px;"></span>'
        '<span style="white-space:nowrap;">'
        f'<span style="font-size:11px;font-weight:600;color:{COLOR_TEXT_MUTE};'
        f'letter-spacing:0.3px;">Source email</span>'
        f'<span style="color:#C9C2B5;font-size:11px;margin:0 6px;">·</span>'
        f'<span style="font-size:11px;font-weight:600;color:{COLOR_TEXT_MUTE};'
        f'letter-spacing:0.3px;">Dismiss</span>'
        '</span>'
        '</div>'
    )


def _row_today(item: Dict) -> str:
    """Render a Today section row."""
    kid = item.get('kid', 'Family')
    title = item.get('title', '')
    meta = item.get('meta', '')
    cat = item.get('pill_label', '')
    time_str = item.get('time', '')
    when = time_str if time_str else 'TODAY'
    # Header line: category pill + kid pill + title (Fraunces)
    body_html = ''
    if cat:
        body_html += _category_pill(cat)
    body_html += _kid_pill(kid)
    body_html += (
        f'<span style="font-family:\'Fraunces\',Georgia,serif;font-size:15px;'
        f'line-height:1.4;color:{COLOR_INK};font-weight:400;">{title}</span>'
    )
    if meta:
        body_html += (
            f'<div style="font-family:\'Fraunces\',Georgia,serif;font-size:13px;'
            f'line-height:1.45;color:{COLOR_TEXT_DIM};margin-top:4px;'
            f'font-weight:400;">{meta}</div>'
        )
    body_html += _affordances_for(item.get('kind', 'event'))
    return (
        '<tr><td style="padding:14px 0;border-bottom:1px solid '
        f'{COLOR_LINE};vertical-align:top;">'
        f'<div style="font-family:Nunito,sans-serif;font-size:10px;'
        f'font-weight:800;color:{COLOR_TEXT_MUTE};letter-spacing:1.6px;'
        f'text-transform:uppercase;margin:0 0 6px 0;">{when}</div>'
        f'{body_html}</td></tr>'
    )


def _row_week(item: Dict) -> str:
    """Render a Coming Up This Week section row."""
    kid = item.get('kid', 'Family')
    title = item.get('title', '')
    meta = item.get('meta', '')
    cat = item.get('pill_label', '')
    when = item.get('when', '')
    body_html = ''
    if cat:
        body_html += _category_pill(cat)
    body_html += _kid_pill(kid)
    body_html += (
        f'<span style="font-family:\'Fraunces\',Georgia,serif;font-size:15px;'
        f'line-height:1.4;color:{COLOR_INK};font-weight:400;">{title}</span>'
    )
    if meta:
        body_html += (
            f'<div style="font-family:\'Fraunces\',Georgia,serif;font-size:13px;'
            f'line-height:1.45;color:{COLOR_TEXT_DIM};margin-top:4px;'
            f'font-weight:400;">{meta}</div>'
        )
    body_html += _affordances_for(item.get('kind', 'event'))
    return (
        '<tr><td style="padding:14px 0;border-bottom:1px solid '
        f'{COLOR_LINE};vertical-align:top;">'
        f'<div style="font-family:Nunito,sans-serif;font-size:10px;'
        f'font-weight:800;color:{COLOR_TEXT_MUTE};letter-spacing:1.6px;'
        f'text-transform:uppercase;margin:0 0 6px 0;">{when}</div>'
        f'{body_html}</td></tr>'
    )


def _section_eyebrow(label: str) -> str:
    return (
        f'<div style="font-family:Nunito,sans-serif;font-size:11px;'
        f'font-weight:800;color:{COLOR_CORAL};letter-spacing:2.4px;'
        f'text-transform:uppercase;margin:32px 0 12px 0;">{label}</div>'
    )


def build_briefing_html(briefing_num: int, lead: Dict,
                        base_url: str = None) -> str:
    """Build the full HTML body for a sample-digest briefing email.

    Standalone (does not use _branded_shell from drip_emails.py)
    because we want this to render as a digest, not as a letter."""
    if briefing_num not in BRIEFING_CONTENT:
        raise ValueError(f'unknown briefing_num: {briefing_num}')
    c = BRIEFING_CONTENT[briefing_num]
    cta_url = connect_url_for_lead(lead, briefing_num, base_url)
    stop_url = stop_url_for_lead(lead, base_url)

    today_rows = ''.join(_row_today(it) for it in c['today'])
    week_rows = ''.join(_row_week(it) for it in c['this_week'])

    cta_lead_html = ''
    if c.get('cta_lead'):
        cta_lead_html = (
            f'<p style="font-family:\'Fraunces\',Georgia,serif;font-size:17px;'
            f'line-height:1.5;color:{COLOR_INK};font-weight:400;'
            f'margin:32px 0 16px 0;text-align:center;">{c["cta_lead"]}</p>'
        )

    # Sample-briefing banner at the top — clarifies to a 7am-coffee
    # reader that this isn't a real digest, before they parse the
    # content. Quiet typography so it informs without competing.
    sample_banner = (
        f'<div style="background:#FFF8EE;border:1px solid #F2DEAE;'
        f'border-radius:10px;padding:11px 14px;margin:0 0 24px 0;">'
        f'<p style="font-family:\'Fraunces\',Georgia,serif;font-style:italic;'
        f'font-size:13px;line-height:1.45;color:{COLOR_TEXT_DIM};margin:0;">'
        f'This is a sample DailyNest briefing built from a fictional family. '
        f'<strong style="font-weight:500;color:{COLOR_INK};font-style:normal;">'
        f'Day {briefing_num} of 3.</strong>'
        f'</p></div>'
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="x-apple-disable-message-reformatting">
<meta name="color-scheme" content="light only">
<meta name="supported-color-schemes" content="light only">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;0,500;1,400&family=Nunito:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<style>
  body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
  table, td {{ mso-table-lspace: 0pt; mso-table-rspace: 0pt; }}
  body {{ margin: 0 !important; padding: 0 !important; width: 100% !important; }}
  @media only screen and (max-width: 600px) {{
    .dn-container {{ width: 100% !important; }}
    .dn-pad {{ padding-left: 22px !important; padding-right: 22px !important; }}
  }}
</style>
</head>
<body style="margin:0;padding:0;background:{COLOR_CREAM};font-family:Nunito,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;">

<!-- Preheader (hidden but pulled into inbox preview) -->
<div style="display:none;font-size:1px;line-height:1px;max-height:0;max-width:0;opacity:0;overflow:hidden;">
{c.get('preheader', '')}
</div>

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:{COLOR_CREAM};">
<tr><td align="center" style="padding:36px 16px;">
<table role="presentation" class="dn-container" width="560" cellpadding="0" cellspacing="0" border="0" style="width:560px;max-width:100%;">
<tr><td class="dn-pad" style="padding:0 28px;">

  <div style="margin:0 0 24px 0;">
    <img src="{LOGO_URL}" alt="DailyNest" width="168" height="44"
         style="display:block;width:168px;height:auto;max-width:168px;" />
  </div>

  {sample_banner}

  <div style="font-family:Nunito,sans-serif;font-size:11px;font-weight:800;color:{COLOR_TEXT_MUTE};letter-spacing:1.8px;text-transform:uppercase;margin:0 0 14px 0;">
    {c['date_eyebrow']}
  </div>

  <h1 style="font-family:'Fraunces',Georgia,serif;font-weight:400;font-size:30px;line-height:1.15;letter-spacing:-0.7px;color:{COLOR_CORAL};margin:0 0 18px 0;">
    {c['hero_coral']} <em style="font-style:italic;font-weight:400;color:{COLOR_BLUE};">{c['hero_blue']}</em>
  </h1>

  <p style="font-family:'Fraunces',Georgia,serif;font-size:15px;line-height:1.55;color:{COLOR_TEXT_DIM};margin:0 0 8px 0;font-weight:400;">
    {c['narrative']}
  </p>

  {_section_eyebrow('Today')}
  <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="width:100%;border-collapse:collapse;">
    {today_rows}
  </table>

  {_section_eyebrow('Coming up this week')}
  <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="width:100%;border-collapse:collapse;">
    {week_rows}
  </table>

  <p style="font-family:'Fraunces',Georgia,serif;font-style:italic;font-size:14.5px;line-height:1.6;color:{COLOR_TEXT_DIM};margin:36px 0 8px 0;font-weight:400;">
    {c['closer_narrative']}
  </p>

  {cta_lead_html}

  <div style="text-align:center;margin:18px 0 14px 0;">
    <a href="{cta_url}" style="display:inline-block;background:{COLOR_BLUE};color:white;font-family:Nunito,sans-serif;font-size:15px;font-weight:700;padding:15px 28px;border-radius:100px;text-decoration:none;letter-spacing:0.2px;box-shadow:0 4px 14px rgba(74,122,229,0.24);">{c['cta_label']}</a>
  </div>

  <p style="font-family:Nunito,sans-serif;font-size:12px;color:{COLOR_TEXT_MUTE};text-align:center;margin:0 0 4px 0;font-weight:500;">
    {c['cta_fineprint']}
  </p>

  <p style="font-family:Nunito,sans-serif;font-size:12.5px;color:{COLOR_TEXT_MUTE};text-align:center;margin:18px 0 0 0;font-weight:500;">
    Not feeling it? <a href="{stop_url}" style="color:{COLOR_TEXT_MUTE};text-decoration:underline;font-weight:600;">Skip the rest of the samples</a>
  </p>

  <div style="height:1px;line-height:1px;font-size:0;background:{COLOR_LINE};margin:40px 0 18px;">&nbsp;</div>
  <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="width:100%;">
    <tr><td style="font-family:Nunito,sans-serif;font-size:12px;color:{COLOR_TEXT_MUTE};font-weight:500;line-height:1.55;">
      You're getting this because you asked for a sample DailyNest briefing.
      <a href="{stop_url}" style="color:{COLOR_TEXT_MUTE};text-decoration:underline;">Stop these samples</a>.
    </td></tr>
    <tr><td style="font-family:Nunito,sans-serif;font-size:12px;color:{COLOR_TEXT_MUTE};padding-top:6px;">
      <a href="{DEFAULT_BASE_URL}" style="color:{COLOR_TEXT_MUTE};text-decoration:none;">dailynest.io</a>
    </td></tr>
  </table>

</td></tr></table></td></tr></table>
</body>
</html>"""


# ============================================================
# Send dispatcher
# ============================================================

def send_demo_briefing(lead_id: int, briefing_num: int) -> bool:
    """Send a single demo briefing to a lead. Marks the lead row on
    success or failure. Returns True on success."""
    from database import Database
    from email_service import send_email

    db = Database()
    lead = db.get_demo_funnel_lead(lead_id)
    if not lead:
        print(f"[demo_funnel] send_demo_briefing: lead {lead_id} not found")
        return False
    if lead.get('status') != 'demo_funnel':
        print(f"[demo_funnel] send_demo_briefing: lead {lead_id} status="
              f"{lead.get('status')}, skipping briefing #{briefing_num}")
        return False
    from email_service import address_suppressed
    if address_suppressed(lead.get('email')):
        print(f"[demo_funnel] briefing #{briefing_num} skipped for lead "
              f"{lead_id}: that address opted out")
        return False
    sent_at = lead.get(f'briefing_{briefing_num}_sent_at')
    if sent_at:
        print(f"[demo_funnel] briefing #{briefing_num} already sent for lead "
              f"{lead_id} at {sent_at}; skipping")
        return False

    content = BRIEFING_CONTENT.get(briefing_num)
    if not content:
        print(f"[demo_funnel] unknown briefing_num: {briefing_num}")
        return False

    try:
        html = build_briefing_html(briefing_num, lead)
        # Send from briefing@dailynest.io so demo briefings live in a
        # separate inbox lane from real digests. Requires that
        # briefing@dailynest.io be a verified Resend sender on the
        # dailynest.io domain — falls back to default FROM_EMAIL if
        # the override fails.
        send_email(
            to=lead['email'],
            subject=content['subject'],
            html_body=html,
            from_email='briefing@dailynest.io',
            from_name='DailyNest',
            extra_headers=unsubscribe_headers_for_lead(lead),
        )
        db.mark_demo_funnel_briefing_sent(lead_id, briefing_num)
        print(f"[demo_funnel] sent briefing #{briefing_num} to {lead['email']} "
              f"(lead_id={lead_id})")
        return True
    except Exception as e:
        msg = str(e)
        print(f"[demo_funnel] briefing #{briefing_num} send FAILED for "
              f"lead {lead_id}: {msg}")
        try:
            db.mark_demo_funnel_briefing_sent(lead_id, briefing_num, error=msg)
        except Exception:
            pass
        return False


def _is_within_send_window() -> bool:
    """Gate scheduled briefing sends to 6:47 AM ET or later. The
    scheduler runs every ~15 min so we want to release sends only
    after the morning hour the user expects. Anything between 06:47
    ET and 11:00 ET counts as 'morning send'."""
    try:
        import pytz
        et = pytz.timezone('America/New_York')
        now_et = datetime.now(et)
    except Exception:
        # Fallback: rough UTC offset (EDT = UTC-4 in May)
        from datetime import timedelta as _td
        now_et = datetime.utcnow() - _td(hours=4)
    hour = now_et.hour
    minute = now_et.minute
    if hour < 6:
        return False
    if hour == 6 and minute < 47:
        return False
    if hour > 11:
        # Don't deliver mid-day if the morning slot was missed —
        # next day's tick will catch up.
        return False
    return True


def run_scheduled_sends():
    """Scheduler entrypoint — called every 15 min by APScheduler.
    Finds demo-funnel leads due for briefing #2 or #3 and dispatches
    them, gated on the morning send window. No-op outside 06:47 -
    11:00 ET."""
    if not _is_within_send_window():
        return

    from database import Database
    db = Database()
    sent_total = 0
    for briefing_num in (2, 3):
        try:
            due = db.get_demo_funnel_leads_due(briefing_num)
        except Exception as e:
            print(f"[demo_funnel] get_demo_funnel_leads_due({briefing_num}) failed: {e}")
            continue
        for lead in due:
            ok = send_demo_briefing(lead['id'], briefing_num)
            if ok:
                sent_total += 1
    if sent_total:
        print(f"[demo_funnel] run_scheduled_sends dispatched {sent_total} briefings")
