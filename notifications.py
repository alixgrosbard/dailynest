"""
Founder-facing email notifications for the Chief of Staff content pipeline.

Two notifications, sent via Resend (same path as digest emails):
    - send_draft_ready_email      when a new blog draft lands in Notion
    - send_publish_reminder_email when a post is scheduled to go live today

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
