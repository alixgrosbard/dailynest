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


def send_abandoned_billing_email(to_email: str, user_name: str):
    """
    Sent ~24h after a user finishes onboarding but bails on Stripe Checkout.
    Reminds them why DailyNest exists and points them at the retry link.
    Sent at most once per user (tracked via abandoned_billing_email_sent_at).
    """
    BLUE = '#4A7AE5'
    CORAL = '#E8726A'

    first_name = (user_name or '').split()[0] if user_name else ''
    greeting = f"Hi {first_name}," if first_name else "Hi there,"
    subject = "Your DailyNest setup is almost done"

    text_body = (
        f"{greeting}\n\n"
        "You set DailyNest up yesterday but didn't finish billing.\n\n"
        "Here's what you're a card-entry away from: DailyNest reads the "
        "school emails, the soccer practice emails, the ballet schedule "
        "changes, sorts them by kid, and sends you one briefing in the "
        "morning. Picture day, permission slips, half-days, the room "
        "parent's group thread. All pulled out and laid out so you can "
        "read it with coffee.\n\n"
        "14 days free. $20/month after. Cancel anytime in Settings.\n\n"
        "Finish setup: https://dailynest.io/billing/setup-required\n\n"
        "If you decided DailyNest isn't for you, no need to do anything. "
        "We won't email you about this again.\n\n"
        "Alix\n\n"
        "--\n"
        "DailyNest\n"
        "Manage preferences: https://dailynest.io/settings"
    )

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

<tr><td style="height: 4px; background-color: {BLUE}; border-radius: 0 0 4px 4px; font-size: 0; line-height: 0;">&nbsp;</td></tr>
<tr><td style="height: 20px; font-size: 0;">&nbsp;</td></tr>

<tr><td style="padding: 0 20px 16px 20px;">
    <span style="font-size: 22px; font-weight: 800;"><span style="color: {BLUE};">Daily</span><span style="color: {CORAL};">Nest</span></span>
</td></tr>

<tr><td style="padding: 0 16px 24px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 14px;">
    <tr><td style="border-top: 3px solid {CORAL}; border-radius: 14px; padding: 28px 24px;">

        <div style="font-size: 20px; font-weight: 700; color: #1C1C1E; margin-bottom: 16px;">
            {greeting}
        </div>

        <div style="font-size: 15px; line-height: 1.7; color: #3A3A3C; margin-bottom: 20px;">
            You set DailyNest up yesterday but didn't finish billing.
        </div>

        <div style="font-size: 15px; line-height: 1.7; color: #3A3A3C; margin-bottom: 20px;">
            Here's what you're a card-entry away from: DailyNest reads the school emails, the soccer practice emails, the ballet schedule changes, sorts them by kid, and sends you one briefing in the morning.
        </div>

        <div style="font-size: 15px; line-height: 1.7; color: #3A3A3C; margin-bottom: 24px;">
            Picture day, permission slips, half-days, the room parent's group thread. All pulled out and laid out so you can read it with coffee.
        </div>

        <div style="text-align: center; margin: 8px 0 16px;">
            <a href="https://dailynest.io/billing/setup-required" style="display: inline-block; background-color: {BLUE}; color: #FFFFFF; font-size: 15px; font-weight: 600; padding: 12px 28px; border-radius: 8px; text-decoration: none;">Finish setup</a>
        </div>

        <div style="font-size: 13px; line-height: 1.6; color: #7C7C8A; text-align: center; margin-bottom: 20px;">
            14 days free. $20/month after. Cancel anytime in Settings.
        </div>

        <div style="font-size: 14px; line-height: 1.6; color: #3A3A3C; margin-top: 24px;">
            If you decided DailyNest isn't for you, no need to do anything. We won't email you about this again.
        </div>

        <div style="font-size: 14px; line-height: 1.6; color: #3A3A3C; margin-top: 16px;">
            <span style="font-weight: 600;">Alix</span>
        </div>

    </td></tr>
    </table>
</td></tr>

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
    print(f"[AbandonedBilling] Reminder sent to {to_email}")
