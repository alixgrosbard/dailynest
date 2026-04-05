"""
Drip email templates for the DailyNest trial nurture sequence.
5 emails over 14 days, designed to reinforce value and drive conversion.
All emails come from "Alix at DailyNest" with a warm, personal tone.
"""


DRIP_SCHEDULE = {
    1: {'day_offset': 0, 'hour_offset': 2, 'trigger': 'after_first_digest'},
    2: {'day_offset': 3, 'hour_offset': 0},
    3: {'day_offset': 7, 'hour_offset': 0},
    4: {'day_offset': 10, 'hour_offset': 0},
    5: {'day_offset': 13, 'hour_offset': 0},
}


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
        5: _drip_5(greeting),
    }

    return templates.get(drip_number)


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

    return {
        'subject': 'How was your first digest?',
        'text_body': body,
        'html_body': _plain_html(body),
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

    return {
        'subject': 'What DailyNest caught for you this week',
        'text_body': body,
        'html_body': _plain_html(body),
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

    return {
        'subject': 'One week in. Here\'s your inbox by the numbers.',
        'text_body': body,
        'html_body': _plain_html(body),
    }


def _drip_4(greeting: str, emails_processed: int, events_found: int, action_items: int) -> dict:
    highlights = []
    if events_found > 0:
        highlights.append(f"{events_found} events found and organized")
    if action_items > 0:
        highlights.append(f"{action_items} action items surfaced before you missed them")
    if emails_processed > 0:
        highlights.append(f"{emails_processed} emails scanned so you didn't have to")

    if highlights:
        highlights_text = "During your trial, DailyNest caught:\n" + "\n".join(f"- {h}" for h in highlights)
    else:
        highlights_text = "DailyNest has been scanning your inbox and organizing everything into one daily briefing."

    body = f"""{greeting}

Your trial ends in 4 days.

{highlights_text}

Without DailyNest, these would have been buried in your inbox.

If you want to keep your digest running, you can subscribe here:
https://dailynest.io/billing

No pressure. Just don't want you to lose something that's working.

Alix

--
Alix at DailyNest
https://dailynest.io/settings - Manage preferences
https://dailynest.io/unsubscribe - Unsubscribe from these emails"""

    return {
        'subject': 'Your trial ends in 4 days',
        'text_body': body,
        'html_body': _plain_html(body),
    }


def _drip_5(greeting: str) -> dict:
    body = f"""{greeting}

Tomorrow is the last day of your free trial. After that, your daily digest will stop arriving.

Your school emails won't.

If you'd like to keep DailyNest:
https://dailynest.io/billing

Thanks for trying it out.

Alix

--
Alix at DailyNest
https://dailynest.io/settings - Manage preferences
https://dailynest.io/unsubscribe - Unsubscribe from these emails"""

    return {
        'subject': 'Tomorrow is the last day of your trial',
        'text_body': body,
        'html_body': _plain_html(body),
    }


def _plain_html(text: str) -> str:
    """Convert plain text email to simple HTML. No heavy formatting, just readable."""
    import html
    escaped = html.escape(text)
    # Convert URLs to links
    import re
    escaped = re.sub(
        r'(https?://[^\s<]+)',
        r'<a href="\1" style="color: #E8726A;">\1</a>',
        escaped
    )
    # Convert newlines to <br>
    escaped = escaped.replace('\n', '<br>\n')

    return f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"></head>
<body style="margin: 0; padding: 20px; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; font-size: 15px; line-height: 1.6; color: #333;">
{escaped}
</body>
</html>"""
