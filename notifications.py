"""
Founder-facing email notifications for the Chief of Staff content pipeline.

Two notifications, sent via Resend (same path as digest emails):
    - send_draft_ready_email      when a new blog draft lands in Notion
    - send_publish_reminder_email when a post is scheduled to go live today
    - send_this_weeks_post_email  weekly engine: the one post to ship/review

Recipient defaults to NOTIFY_EMAIL env var, falling back to alixgrosbard@gmail.com.
Plain text body, 2-3 sentences, no marketing voice.
"""

import os

from email_service import send_email


DEFAULT_NOTIFY_EMAIL = 'alixgrosbard@gmail.com'


def _recipient() -> str:
    return os.environ.get('NOTIFY_EMAIL', DEFAULT_NOTIFY_EMAIL).strip() or DEFAULT_NOTIFY_EMAIL


def send_draft_ready_email(blog_title: str, blog_page_url: str) -> None:
    """Sent once when a new draft is generated and Status flips to Ready for Review."""
    subject = f"New draft ready: \"{blog_title}\""
    text_body = (
        f"A new blog draft is ready for review.\n\n"
        f"\"{blog_title}\"\n\n"
        f"Open in Notion: {blog_page_url}\n"
    )
    html_body = _plain_html(text_body)
    send_email(_recipient(), subject, html_body, text_body=text_body)


def send_publish_reminder_email(blog_title: str, blog_page_url: str) -> None:
    """Sent the morning of a post's Target publish date."""
    subject = f"Heads up: \"{blog_title}\" goes live today"
    text_body = (
        f"This post is scheduled to publish today. "
        f"Take a final look or push it live when you're ready.\n\n"
        f"\"{blog_title}\"\n\n"
        f"Open in Notion: {blog_page_url}\n"
    )
    html_body = _plain_html(text_body)
    send_email(_recipient(), subject, html_body, text_body=text_body)


def send_this_weeks_post_email(pick) -> None:
    """One post for this week. Alix should not have to open the databases."""
    title = getattr(pick, "title", None) or "(untitled)"
    why = getattr(pick, "why", "") or ""
    url = getattr(pick, "page_url", "") or ""
    action = getattr(pick, "action", "") or ""
    if action == "publish":
        do_next = (
            "It's already approved. Open /admin, hit Publish on this row. "
            "That's the whole job this week."
        )
        subject = f"Publish this week: \"{title}\""
    elif action == "none":
        do_next = (
            "Nothing timely to say this week that we do not already have live. "
            "No hunting required — there is not a post this week."
        )
        subject = "No blog post this week"
    else:
        do_next = (
            "Open the draft, skim it, flip Status to Approved if it sounds "
            "like you. Then Publish on /admin, or leave it and I'll remind you. "
            "The Instagram slides are in the same email if you want to post them too."
        )
        subject = f"This week's post: \"{title}\""
    lines = [
        "You do not need to go looking in Notion this week. This is the one.",
        "",
        why,
        "",
        do_next,
    ]
    if title and action != "none":
        lines.extend(["", f"\"{title}\""])
    if url:
        lines.extend(["", f"Open in Notion: {url}"])
    ig_block = _instagram_email_block(pick)
    if ig_block:
        lines.extend(["", *ig_block])
    text_body = "\n".join(lines)
    html_body = _plain_html(text_body)
    send_email(_recipient(), subject, html_body, text_body=text_body)


def _instagram_email_block(pick) -> list:
    hook = getattr(pick, "ig_hook", None) or ""
    if not hook:
        return []
    lines = [
        "Instagram for this week (cream tile, coral + blue italic, no prices):",
        "",
    ]
    eyebrow = getattr(pick, "ig_eyebrow", None) or ""
    fmt = getattr(pick, "ig_format", None) or "tile"
    if eyebrow:
        lines.append(f"Eyebrow: {eyebrow}")
    lines.append(f"Format: {fmt}")
    lines.append(f"On the tile: {hook}")
    slides = getattr(pick, "ig_slides", None) or ()
    if slides:
        lines.append("Slides:")
        for i, slide in enumerate(slides, 1):
            lines.append(f"  {i}. {slide}")
    caption = getattr(pick, "ig_caption", None) or ""
    if caption:
        lines.extend(["", "Caption:", caption])
    return lines


def send_post_live_email(blog_title: str, live_url: str) -> None:
    """Luckie voice. Sent once the post is actually on the site."""
    subject = f"It's up: \"{blog_title}\""
    text_body = (
        f"It's up.\n\n"
        f"\"{blog_title}\" is on the site now.\n\n"
        f"{live_url}\n\n"
        f"The board card has the live link, so it won't look like it's still waiting."
    )
    html_body = _plain_html(text_body)
    send_email(_recipient(), subject, html_body, text_body=text_body)


def send_schedule_nudge_email(titles: list, board_url: str) -> None:
    """Weekly/midweek: pick one on the schedule column. Does not publish."""
    if not titles:
        return
    listed = "\n".join(f"- {t}" for t in titles)
    subject = "Pick one to put on the site this week"
    text_body = (
        f"Nothing is waiting in Publish this, so nothing went live on its own.\n\n"
        f"These are in Publish on schedule:\n{listed}\n\n"
        f"Drag one to Publish this when you want it up in minutes. "
        f"Leave it there if this week is not the week.\n\n"
        f"{board_url}"
    )
    html_body = _plain_html(text_body)
    send_email(_recipient(), subject, html_body, text_body=text_body)


def send_alert_email(subject: str, body: str, recipient: str = None) -> None:
    """Generic founder-facing operations alert. Used by cron services
    (via the /admin/notify endpoint) to surface failures that need
    Alix's attention. Plain-text body, no marketing voice. The cron
    that triggers this is responsible for building a useful subject
    line and an actionable body (which failed and why)."""
    to = (recipient or '').strip() or _recipient()
    html_body = _plain_html(body)
    send_email(to, subject, html_body, text_body=body)


def _plain_html(text: str) -> str:
    """Minimal HTML wrapper around plain text. No styling, no marketing voice."""
    import html
    import re
    escaped = html.escape(text)
    escaped = re.sub(
        r'(https?://[^\s<]+)',
        r'<a href="\1">\1</a>',
        escaped,
    ).replace('\n', '<br>\n')
    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8"></head>'
        '<body style="font-family: -apple-system, BlinkMacSystemFont, sans-serif; '
        'font-size: 15px; line-height: 1.6; color: #1C1C1E; padding: 20px;">'
        f'{escaped}'
        '</body></html>'
    )
