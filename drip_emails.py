"""
Drip email templates for the DailyNest trial nurture sequence.
4 emails over 10 days, designed to reinforce value and drive conversion.
All emails come from "Alix at DailyNest" with a warm, personal tone.
"""


DRIP_SCHEDULE = {
    1: {'day_offset': 0, 'hour_offset': 2, 'trigger': 'after_first_digest'},
    2: {'day_offset': 3, 'hour_offset': 0},
    3: {'day_offset': 7, 'hour_offset': 0},
    4: {'day_offset': 10, 'hour_offset': 0},
}


# Brand v2 colors. See static/brand/BRAND.md.
_BLUE = '#4A7AE5'
_CORAL = '#E8726A'
_INK = '#1A1A1F'
_TEXT = '#3A3A3C'
_TEXT_MUTE = '#AEAEB2'


def get_drip_email(drip_number: int, user_stats: dict = None, user_name: str = None) -> dict:
    """
    Return the drip email template for the given drip number.

    user_stats should include:
        - emails_processed: int
        - events_found: int
        - action_items: int (items_extracted from digests)
        - digests_sent: int

    Returns dict with 'subject', 'text_body', and 'html_body'.
    """
    stats = user_stats or {}
    first_name = (user_name or '').split()[0] if user_name else ''
    greeting = f"Hi {first_name}," if first_name else "Hi there,"

    emails_processed = stats.get('emails_processed', 0)
    events_found = stats.get('events_found', 0)
    action_items = stats.get('action_items', 0)
    digests_sent = stats.get('digests_sent', 0)

    templates = {
        1: _drip_1(greeting, emails_processed),
        2: _drip_2(greeting, emails_processed, action_items),
        3: _drip_3(greeting, emails_processed, events_found, action_items),
        4: _drip_4(greeting, emails_processed, events_found, action_items),
    }

    return templates.get(drip_number)


def _branded_shell(content_html: str) -> str:
    """Wrap drip body content in the v2 branded email shell.

    Same visual treatment as the co-parent + customization nudges in email_service.py:
    soft gray outer bg, blue brand bar, two-tone DailyNest wordmark, white card with
    coral top-rule, footer with manage-prefs/unsubscribe links.
    """
    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="margin: 0; padding: 0; background-color: #F2F2F7; font-family: 'Nunito', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; -webkit-font-smoothing: antialiased;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #F2F2F7;">
<tr><td align="center" style="padding: 0;">

<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width: 560px;">

<!-- Brand bar -->
<tr><td style="height: 4px; background-color: {_BLUE}; border-radius: 0 0 4px 4px; font-size: 0; line-height: 0;">&nbsp;</td></tr>
<tr><td style="height: 20px; font-size: 0;">&nbsp;</td></tr>

<!-- Header -->
<tr><td style="padding: 0 20px 16px 20px;">
    <span style="font-size: 22px; font-weight: 800;"><span style="color: {_BLUE};">Daily</span><span style="color: {_CORAL};">Nest</span></span>
</td></tr>

<!-- Main content -->
<tr><td style="padding: 0 16px 24px 16px;">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FFFFFF; border-radius: 14px;">
    <tr><td style="border-top: 3px solid {_CORAL}; border-radius: 14px; padding: 28px 24px;">
{content_html}
    </td></tr>
    </table>
</td></tr>

<!-- Footer -->
<tr><td style="padding: 4px 20px 0 20px;">
    <div style="height: 1px; background-color: #D1D1D6;"></div>
</td></tr>

<tr><td style="padding: 12px 20px 8px 20px;">
    <span style="font-size: 12px; font-weight: 700; color: {_BLUE};">Daily</span><span style="font-size: 12px; font-weight: 700; color: {_CORAL};">Nest</span>
    <span style="font-size: 12px; color: {_TEXT_MUTE};"> &middot; Your daily parent briefing</span>
    <div style="font-size: 11px; color: #C7C7CC; margin-top: 8px;">
        <a href="https://dailynest.io/settings" style="color: #C7C7CC; text-decoration: underline;">Manage preferences</a>
        <span style="margin: 0 4px;">&middot;</span>
        <a href="https://dailynest.io/unsubscribe" style="color: #C7C7CC; text-decoration: underline;">Unsubscribe</a>
    </div>
</td></tr>

</table>
</td></tr>
</table>

</body>
</html>"""


def _greeting_block(greeting: str) -> str:
    return f"""        <div style="font-size: 20px; font-weight: 700; color: {_INK}; margin-bottom: 16px;">
            {greeting}
        </div>
"""


def _para(text: str, margin: str = '16px') -> str:
    return f"""        <div style="font-size: 15px; line-height: 1.7; color: {_TEXT}; margin-bottom: {margin};">
            {text}
        </div>
"""


def _signoff(name: str = 'Alix') -> str:
    return f"""        <div style="font-size: 14px; line-height: 1.6; color: {_TEXT}; margin-top: 24px;">
            Talk soon,<br>
            <span style="font-weight: 600;">{name}</span>
        </div>
"""


def _drip_1(greeting: str, emails_processed: int) -> dict:
    count_line = f"Your first digest covered {emails_processed} emails from your inbox." if emails_processed > 0 else "Your first digest just went out."

    body = f"""{greeting}

Your first DailyNest digest just landed. How was it?

{count_line}

If anything looked off, or if there's a sender we missed, just reply to this email. I read every one.

Talk soon,
Alix

--
Alix at DailyNest
https://dailynest.io/settings - Manage preferences
https://dailynest.io/unsubscribe - Unsubscribe from these emails"""

    content = (
        _greeting_block(greeting)
        + _para("Your first DailyNest digest just landed. How was it?")
        + _para(count_line)
        + _para("If anything looked off, or if there's a sender we missed, just reply to this email. I read every one.", margin='24px')
        + _signoff()
    )

    return {
        'subject': 'How was your first digest?',
        'text_body': body,
        'html_body': _branded_shell(content),
    }


def _drip_2(greeting: str, emails_processed: int, action_items: int) -> dict:
    emails_line = f"{emails_processed} emails" if emails_processed > 0 else "your school and activity emails"
    actions_line = f" and surfaced {action_items} action items for you" if action_items > 0 else ""

    body = f"""{greeting}

Quick check-in. In the last 3 days, DailyNest processed {emails_line}{actions_line}.

Here's what that looks like without DailyNest: 3 days of scrolling, hoping you didn't miss the permission slip buried under a thread about spirit week.

We pull out what matters so you don't have to dig.

If you want to add or remove any senders from your digest, you can do that anytime in your settings.

Alix

--
Alix at DailyNest
https://dailynest.io/settings - Manage preferences
https://dailynest.io/unsubscribe - Unsubscribe from these emails"""

    content = (
        _greeting_block(greeting)
        + _para(f"Quick check-in. In the last 3 days, DailyNest processed <strong>{emails_line}{actions_line}</strong>.")
        + _para("Here's what that looks like without DailyNest: 3 days of scrolling, hoping you didn't miss the permission slip buried under a thread about spirit week.")
        + _para("We pull out what matters so you don't have to dig.")
        + _para("If you want to add or remove any senders from your digest, you can do that anytime in your settings.", margin='24px')
        + f"""        <div style="font-size: 14px; line-height: 1.6; color: {_TEXT}; margin-top: 24px;">
            <span style="font-weight: 600;">Alix</span>
        </div>
"""
    )

    return {
        'subject': 'What DailyNest caught for you this week',
        'text_body': body,
        'html_body': _branded_shell(content),
    }


def _drip_3(greeting: str, emails_processed: int, events_found: int, action_items: int) -> dict:
    # Estimate time saved: ~2 min per email scanned (reading, deciding, extracting)
    time_saved = max(emails_processed * 2, 10)

    body = f"""{greeting}

One week in. Here's your inbox by the numbers.

Emails processed: {emails_processed}
Events found: {events_found}
Action items surfaced: {action_items}
Estimated time saved: ~{time_saved} minutes

That's {time_saved} minutes you spent with your kids instead of scrolling email.

Your digest runs quietly in the background so nothing slips through. No more "wait, when was that field trip?" moments.

Alix

--
Alix at DailyNest
https://dailynest.io/settings - Manage preferences
https://dailynest.io/unsubscribe - Unsubscribe from these emails"""

    stats_rows = [
        ("Emails processed", str(emails_processed)),
        ("Events found", str(events_found)),
        ("Action items surfaced", str(action_items)),
        ("Estimated time saved", f"~{time_saved} minutes"),
    ]
    stats_html = "".join(
        f"""        <tr>
            <td style="padding: 8px 0; font-size: 14px; color: {_TEXT};">{label}</td>
            <td style="padding: 8px 0; font-size: 14px; font-weight: 700; color: {_INK}; text-align: right;">{value}</td>
        </tr>
"""
        for label, value in stats_rows
    )
    stats_block = f"""        <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background-color: #FDF8F3; border-radius: 10px; padding: 12px 18px; margin-bottom: 20px;">
{stats_html}        </table>
"""

    content = (
        _greeting_block(greeting)
        + _para("One week in. Here's your inbox by the numbers.")
        + stats_block
        + _para(f"That's <strong>{time_saved} minutes</strong> you spent with your kids instead of scrolling email.")
        + _para("Your digest runs quietly in the background so nothing slips through. No more &ldquo;wait, when was that field trip?&rdquo; moments.", margin='24px')
        + f"""        <div style="font-size: 14px; line-height: 1.6; color: {_TEXT}; margin-top: 24px;">
            <span style="font-weight: 600;">Alix</span>
        </div>
"""
    )

    return {
        'subject': 'One week in. Here\'s your inbox by the numbers.',
        'text_body': body,
        'html_body': _branded_shell(content),
    }


def _drip_4(greeting: str, emails_processed: int, events_found: int, action_items: int) -> dict:
    body = f"""{greeting}

Quick tip: did you know you can add your co-parent, a grandparent, or a caregiver as a digest recipient? They'll get the same daily briefing you do. Everyone stays on the same page without anyone having to forward emails around.

You can add recipients in your settings:
https://dailynest.io/settings

Also, if there's a sender DailyNest is missing (a coach who emails from a personal address, a class parent who organizes via Gmail), you can add them as a watched sender so nothing slips through.

Alix

--
Alix at DailyNest
https://dailynest.io/settings - Manage preferences"""

    cta_block = f"""        <div style="text-align: center; margin: 8px 0 24px;">
            <a href="https://dailynest.io/settings" style="display: inline-block; background-color: {_BLUE}; color: #FFFFFF; font-size: 15px; font-weight: 600; padding: 12px 28px; border-radius: 8px; text-decoration: none;">Open Settings</a>
        </div>
"""

    content = (
        _greeting_block(greeting)
        + _para("Quick tip: did you know you can add your co-parent, a grandparent, or a caregiver as a digest recipient? They'll get the same daily briefing you do. Everyone stays on the same page without anyone having to forward emails around.")
        + cta_block
        + _para("Also, if there's a sender DailyNest is missing (a coach who emails from a personal address, a class parent who organizes via Gmail), you can add them as a watched sender so nothing slips through.", margin='24px')
        + f"""        <div style="font-size: 14px; line-height: 1.6; color: {_TEXT}; margin-top: 24px;">
            <span style="font-weight: 600;">Alix</span>
        </div>
"""
    )

    return {
        'subject': 'A tip most parents miss',
        'text_body': body,
        'html_body': _branded_shell(content),
    }
