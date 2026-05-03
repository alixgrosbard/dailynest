"""
Email sending service for DailyNest.
Uses Resend API to send digest emails instead of user's Gmail.
"""

import os
import requests


RESEND_API_URL = 'https://api.resend.com/emails'
FROM_EMAIL = os.environ.get('FROM_EMAIL', 'digest@dailynest.io')
FROM_NAME = os.environ.get('FROM_NAME', 'DailyNest')


def send_email(to: str, subject: str, html_body: str, text_body: str = None,
               extra_headers: dict = None):
    """Send an email via Resend API.

    Raises an exception if the send fails so callers can handle/log it.
    """
    api_key = os.environ.get('RESEND_API_KEY')
    if not api_key:
        raise RuntimeError(
            "RESEND_API_KEY not set. Cannot send email. "
            "Set this environment variable on Render."
        )

    payload = {
        'from': f'{FROM_NAME} <{FROM_EMAIL}>',
        'to': [to],
        'subject': subject,
        'html': html_body,
        'reply_to': 'hi@dailynest.io',
    }

    if text_body:
        payload['text'] = text_body

    if extra_headers:
        payload['headers'] = extra_headers

    response = requests.post(
        RESEND_API_URL,
        headers={
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json',
        },
        json=payload,
        timeout=30,
    )

    if response.status_code not in (200, 201):
        raise RuntimeError(
            f"Resend API error {response.status_code}: {response.text}"
        )

    print(f"Email sent to {to} via Resend (subject: {subject[:50]})")


def send_partner_invite(to_email: str, inviter_name: str, inviter_email: str):
    """Send a welcome email to a new digest recipient (co-parent, caretaker, etc.).

    Explains what DailyNest is and that their partner added them.
    """
    BLUE = '#4A7AE5'
    CORAL = '#E8726A'

    # Use the inviter's name if available, otherwise fall back to their email
    display_name = inviter_name or inviter_email

    subject = f"{display_name} added you to their DailyNest digest"

    html_body = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="margin: 0; padding: 0; background-color: #F2F2F7; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; -webkit-font-smoothing: antialiased;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #F2F2F7;">
<tr><td align="center" style="padding: 0;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width: 560px;">

<!-- Brand bar -->
<tr><td style="height: 4px; background-color: {BLUE}; border-radius: 0 0 4px 4px; font-size: 0; line-height: 0;">&nbsp;</td></tr>
<tr><td style="height: 20px; font-size: 0;">&nbsp;</td></tr>

<!-- Header -->
<tr><td style="padding: 0 20px 16px 20px;">
    <span style="font-size: 22px; font-weight: 800;"><span style="color: {BLUE};">Daily</span><span style="color: {CORAL};">Nest</span></span>
</td></tr>

<!-- Main content -->
<tr><td style="padding: 0 16px 24px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 14px;">
    <tr><td style="border-top: 3px solid {CORAL}; border-radius: 14px; padding: 28px 24px;">

        <div style="font-size: 20px; font-weight: 700; color: #1C1C1E; margin-bottom: 16px;">
            {display_name} added you to their DailyNest digest
        </div>

        <div style="font-size: 15px; line-height: 1.7; color: #3A3A3C; margin-bottom: 20px;">
            Great news — you're now in the loop. {display_name} uses DailyNest to automatically scan their family's school emails, activity updates, and calendar invites, and turn them into one simple daily summary.
        </div>

        <div style="font-size: 15px; line-height: 1.7; color: #3A3A3C; margin-bottom: 20px;">
            Starting now, you'll get the same daily digest they do — so you'll both know what's happening with the kids without having to ask "did you see that email?"
        </div>

        <div style="background-color: #F8F9FC; border-radius: 10px; padding: 18px 20px; margin-bottom: 20px;">
            <div style="font-size: 13px; font-weight: 700; text-transform: uppercase; letter-spacing: 1px; color: {BLUE}; margin-bottom: 10px;">What you'll get</div>
            <div style="font-size: 14px; line-height: 1.8; color: #3A3A3C;">
                &#x1F4CB; Action items and to-dos<br>
                &#x1F4C5; Upcoming events and schedule changes<br>
                &#x1F392; Things to pack or bring<br>
                &#x26A0;&#xFE0F; Urgent updates that need attention
            </div>
        </div>

        <div style="font-size: 15px; line-height: 1.7; color: #3A3A3C; margin-bottom: 24px;">
            No account needed on your end — the digest will arrive in your inbox automatically.
        </div>

        <div style="text-align: center; margin-bottom: 8px;">
            <a href="https://dailynest.io" style="display: inline-block; background-color: {BLUE}; color: #FFFFFF; font-size: 15px; font-weight: 600; padding: 12px 28px; border-radius: 8px; text-decoration: none;">Learn more about DailyNest</a>
        </div>

    </td></tr>
    </table>
</td></tr>

<!-- Footer -->
<tr><td style="padding: 4px 20px 0 20px;">
    <div style="height: 1px; background-color: #D1D1D6;"></div>
</td></tr>

<tr><td style="padding: 12px 20px 8px 20px;">
    <span style="font-size: 12px; font-weight: 700; color: {BLUE};">Daily</span><span style="font-size: 12px; font-weight: 700; color: {CORAL};">Nest</span>
    <span style="font-size: 12px; color: #AEAEB2;"> &middot; Your daily parent briefing</span>
    <div style="font-size: 11px; color: #C7C7CC; margin-top: 8px;"><a href="https://dailynest.io/settings" style="color: #C7C7CC; text-decoration: underline;">Manage preferences or unsubscribe</a></div>
</td></tr>

</table>
</td></tr>
</table>

</body>
</html>"""

    text_body = (
        f"{display_name} added you to their DailyNest digest\n\n"
        f"Great news — you're now in the loop. {display_name} uses DailyNest to "
        "automatically scan their family's school emails, activity updates, and "
        "calendar invites, and turn them into one simple daily summary.\n\n"
        "Starting now, you'll get the same daily digest they do — so you'll both "
        "know what's happening with the kids without having to ask \"did you see that email?\"\n\n"
        "What you'll get:\n"
        "- Action items and to-dos\n"
        "- Upcoming events and schedule changes\n"
        "- Things to pack or bring\n"
        "- Urgent updates that need attention\n\n"
        "No account needed on your end — the digest will arrive in your inbox automatically.\n\n"
        "Learn more: https://dailynest.io\n\n"
        "--\n"
        "DailyNest\n"
        "Manage preferences: https://dailynest.io/settings"
    )

    send_email(
        to=to_email,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
    )
    print(f"[Invite] Partner invite sent to {to_email} (invited by {inviter_email})")


def send_coparent_reminder(to_email: str, user_name: str):
    """Send a friendly reminder to add a co-parent or partner as a digest recipient.

    Sent once, 5 days after signup, only if the user has 0 recipients.
    """
    BLUE = '#4A7AE5'
    CORAL = '#E8726A'

    display_name = user_name or 'there'
    subject = "Share DailyNest with your co-parent"

    html_body = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="margin: 0; padding: 0; background-color: #F2F2F7; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; -webkit-font-smoothing: antialiased;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #F2F2F7;">
<tr><td align="center" style="padding: 0;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width: 560px;">

<!-- Brand bar -->
<tr><td style="height: 4px; background-color: {BLUE}; border-radius: 0 0 4px 4px; font-size: 0; line-height: 0;">&nbsp;</td></tr>
<tr><td style="height: 20px; font-size: 0;">&nbsp;</td></tr>

<!-- Header -->
<tr><td style="padding: 0 20px 16px 20px;">
    <span style="font-size: 22px; font-weight: 800;"><span style="color: {BLUE};">Daily</span><span style="color: {CORAL};">Nest</span></span>
</td></tr>

<!-- Main content -->
<tr><td style="padding: 0 16px 24px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 14px;">
    <tr><td style="border-top: 3px solid {CORAL}; border-radius: 14px; padding: 28px 24px;">

        <div style="font-size: 20px; font-weight: 700; color: #1C1C1E; margin-bottom: 16px;">
            Hey {display_name}, quick idea for you
        </div>

        <div style="font-size: 15px; line-height: 1.7; color: #3A3A3C; margin-bottom: 20px;">
            You've been using DailyNest for a few days now — love it! Did you know you can share your daily digest with your co-parent, caretaker, or anyone who helps with the kids?
        </div>

        <div style="font-size: 15px; line-height: 1.7; color: #3A3A3C; margin-bottom: 20px;">
            They'll get the same organized summary you do, so you're both in the loop. No more "did you see that email from the school?"
        </div>

        <div style="font-size: 15px; line-height: 1.7; color: #3A3A3C; margin-bottom: 24px;">
            It takes about 10 seconds — just add their email address and they'll start getting the digest too.
        </div>

        <div style="text-align: center; margin-bottom: 8px;">
            <a href="https://dailynest.io/settings/recipients" style="display: inline-block; background-color: {BLUE}; color: #FFFFFF; font-size: 15px; font-weight: 600; padding: 12px 28px; border-radius: 8px; text-decoration: none;">Add Your Co-Parent</a>
        </div>

    </td></tr>
    </table>
</td></tr>

<!-- Footer -->
<tr><td style="padding: 4px 20px 0 20px;">
    <div style="height: 1px; background-color: #D1D1D6;"></div>
</td></tr>

<tr><td style="padding: 12px 20px 8px 20px;">
    <span style="font-size: 12px; font-weight: 700; color: {BLUE};">Daily</span><span style="font-size: 12px; font-weight: 700; color: {CORAL};">Nest</span>
    <span style="font-size: 12px; color: #AEAEB2;"> &middot; Your daily parent briefing</span>
    <div style="font-size: 11px; color: #C7C7CC; margin-top: 8px;"><a href="https://dailynest.io/settings" style="color: #C7C7CC; text-decoration: underline;">Manage preferences or unsubscribe</a></div>
</td></tr>

</table>
</td></tr>
</table>

</body>
</html>"""

    text_body = (
        f"Hey {display_name}, quick idea for you\n\n"
        "You've been using DailyNest for a few days now — love it! "
        "Did you know you can share your daily digest with your co-parent, "
        "caretaker, or anyone who helps with the kids?\n\n"
        "They'll get the same organized summary you do, so you're both in the loop. "
        "No more \"did you see that email from the school?\"\n\n"
        "It takes about 10 seconds — just add their email address and "
        "they'll start getting the digest too.\n\n"
        "Add your co-parent: https://dailynest.io/settings/recipients\n\n"
        "--\n"
        "DailyNest\n"
        "Manage preferences: https://dailynest.io/settings"
    )

    send_email(
        to=to_email,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        extra_headers={
            'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
            'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
        }
    )
    print(f"[CoparentReminder] Reminder sent to {to_email}")


def send_customization_nudge(to_email: str, user_name: str):
    """Send the 'Make DailyNest Yours' customization nudge.

    Sent once, 3+ days after signup, to users who haven't added kids or priorities.
    """
    BLUE = '#4A7AE5'
    CORAL = '#E8726A'

    display_name = (user_name or '').split()[0] if user_name else 'there'
    subject = "Make DailyNest yours (takes 30 seconds each)"

    html_body = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="margin: 0; padding: 0; background-color: #F2F2F7; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; -webkit-font-smoothing: antialiased;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #F2F2F7;">
<tr><td align="center" style="padding: 0;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width: 560px;">

<!-- Brand bar -->
<tr><td style="height: 4px; background-color: {BLUE}; border-radius: 0 0 4px 4px; font-size: 0; line-height: 0;">&nbsp;</td></tr>
<tr><td style="height: 20px; font-size: 0;">&nbsp;</td></tr>

<!-- Header -->
<tr><td style="padding: 0 20px 16px 20px;">
    <span style="font-size: 22px; font-weight: 800;"><span style="color: {BLUE};">Daily</span><span style="color: {CORAL};">Nest</span></span>
</td></tr>

<!-- Main content -->
<tr><td style="padding: 0 16px 24px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 14px;">
    <tr><td style="border-top: 3px solid {CORAL}; border-radius: 14px; padding: 28px 24px;">

        <div style="font-size: 20px; font-weight: 700; color: #1C1C1E; margin-bottom: 16px;">
            Hey {display_name},
        </div>

        <div style="font-size: 15px; line-height: 1.7; color: #3A3A3C; margin-bottom: 16px;">
            You've gotten a few digests now. Want to make them even sharper?
        </div>

        <div style="font-size: 15px; line-height: 1.7; color: #3A3A3C; margin-bottom: 16px;">
            Three things most parents customize in the first week:
        </div>

        <div style="font-size: 15px; line-height: 1.7; color: #3A3A3C; margin-bottom: 12px;">
            <strong style="color: {BLUE};">1. Add your kids' names</strong> &rarr; we'll skip other families' kids that show up in class emails.
        </div>

        <div style="font-size: 15px; line-height: 1.7; color: #3A3A3C; margin-bottom: 12px;">
            <strong style="color: {BLUE};">2. Tell us what to watch for</strong> &rarr; food allergies, permission slips, Coach Miller's emails, whatever matters to you.
        </div>

        <div style="font-size: 15px; line-height: 1.7; color: #3A3A3C; margin-bottom: 20px;">
            <strong style="color: {BLUE};">3. Loop in your co-parent or caretaker</strong> &rarr; they get the same digest.
        </div>

        <div style="font-size: 15px; line-height: 1.7; color: #3A3A3C; margin-bottom: 24px;">
            Each one takes about 30 seconds. If the digest already feels right, ignore this email.
        </div>

        <div style="text-align: center; margin-bottom: 8px;">
            <a href="https://dailynest.io/settings" style="display: inline-block; background-color: {BLUE}; color: #FFFFFF; font-size: 15px; font-weight: 600; padding: 12px 28px; border-radius: 8px; text-decoration: none;">Open Settings</a>
        </div>

        <div style="font-size: 14px; line-height: 1.6; color: #3A3A3C; margin-top: 24px;">
            &mdash; Alix, founder of DailyNest
        </div>

    </td></tr>
    </table>
</td></tr>

<!-- Footer -->
<tr><td style="padding: 4px 20px 0 20px;">
    <div style="height: 1px; background-color: #D1D1D6;"></div>
</td></tr>

<tr><td style="padding: 12px 20px 8px 20px;">
    <span style="font-size: 12px; font-weight: 700; color: {BLUE};">Daily</span><span style="font-size: 12px; font-weight: 700; color: {CORAL};">Nest</span>
    <span style="font-size: 12px; color: #AEAEB2;"> &middot; Your daily parent briefing</span>
    <div style="font-size: 11px; color: #C7C7CC; margin-top: 8px;"><a href="https://dailynest.io/settings" style="color: #C7C7CC; text-decoration: underline;">Manage preferences or unsubscribe</a></div>
</td></tr>

</table>
</td></tr>
</table>

</body>
</html>"""

    text_body = (
        f"Hey {display_name},\n\n"
        "You've gotten a few digests now. Want to make them even sharper?\n\n"
        "Three things most parents customize in the first week:\n\n"
        "1. Add your kids' names -> we'll skip other families' kids that show up "
        "in class emails.\n\n"
        "2. Tell us what to watch for -> food allergies, permission slips, "
        "Coach Miller's emails, whatever matters to you.\n\n"
        "3. Loop in your co-parent or caretaker -> they get the same digest.\n\n"
        "Each one takes about 30 seconds. If the digest already feels right, "
        "ignore this email.\n\n"
        "Open Settings: https://dailynest.io/settings\n\n"
        "-- Alix, founder of DailyNest\n\n"
        "--\n"
        "DailyNest\n"
        "Manage preferences: https://dailynest.io/settings"
    )

    send_email(
        to=to_email,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
        extra_headers={
            'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
            'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
        }
    )
    print(f"[CustomizationNudge] Nudge sent to {to_email}")


def _build_rescue_v2_html(first_name: str, body_paragraph: str, finish_url: str) -> str:
    """Render the v2 brand-styled rescue email shared by the abandoned-billing
    and incomplete-onboarding auto-sends. Cream background, Fraunces serif
    headline with the signature coral-upright + blue-italic pattern, blue
    pill CTA, synthetic preview card. The caller supplies a case-specific
    body paragraph and CTA URL; everything else is identical between cases.
    The synthetic preview card is inline (no DigestSender dependency) so the
    email_service module stays self-contained.
    """
    base_url = 'https://dailynest.io'
    safe_first = first_name or 'there'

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

        <div style="margin:0 0 32px 0;line-height:0;">
          <img src="{base_url}/static/brand/logo-horizontal.svg" alt="DailyNest"
               width="168" height="44"
               style="display:block;width:168px;height:auto;max-width:168px;" />
        </div>

        <div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;margin:0 0 14px 0;">
          Finish setup
        </div>

        <h1 class="dn-headline" style="font-family:'Fraunces',Georgia,serif;font-weight:400;font-size:32px;line-height:1.18;color:#E8726A;margin:0 0 22px 0;letter-spacing:-0.5px;">
          You started signing up yesterday but didn't finish. <em style="font-style:italic;font-weight:400;color:#4A7AE5;">Your first digest is waiting.</em>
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
          14 days free. $20/month after. Cancel anytime.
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


def _build_rescue_v2_text(first_name: str, body_paragraph: str, finish_url: str) -> str:
    """Plain-text fallback. Mirrors the HTML copy without the preview card."""
    safe_first = first_name or 'there'
    return (
        f"Hi {safe_first},\n\n"
        "You started signing up for DailyNest yesterday but didn't finish. "
        "Your first digest is waiting.\n\n"
        f"{body_paragraph}\n\n"
        f"Finish setup: {finish_url}\n\n"
        "14 days free. $20/month after. Cancel anytime.\n\n"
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
        "first digest at the time you chose &mdash; school emails, soccer "
        "practice updates, schedule changes, all sorted by kid in one quick read."
    )
    body_text = (
        "You're a card-entry away. Add a payment method and you'll get your "
        "first digest at the time you chose — school emails, soccer practice "
        "updates, schedule changes, all sorted by kid in one quick read."
    )
    finish_url = 'https://dailynest.io/billing/setup-required'

    send_email(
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
        "card for your free trial, and you're done &mdash; school emails, "
        "soccer practice updates, schedule changes, all sorted by kid in one "
        "quick read."
    )
    body_text = (
        "Two minutes from here. Pick a time you'd like your digest, add a "
        "card for your free trial, and you're done — school emails, soccer "
        "practice updates, schedule changes, all sorted by kid in one quick "
        "read."
    )
    finish_url = 'https://dailynest.io'

    send_email(
        to=to_email,
        subject=subject,
        html_body=_build_rescue_v2_html(first_name, body_paragraph, finish_url),
        text_body=_build_rescue_v2_text(first_name, body_text, finish_url),
        extra_headers={
            'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
            'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
        }
    )
    print(f"[IncompleteOnboarding] Reminder sent to {to_email}")
