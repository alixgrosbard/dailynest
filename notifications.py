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
    """Drafts land on the Blog board. No founder email (2026-08-28)."""
    from founder_notify import note_quiet
    note_quiet('blog_draft_ready', f'New draft ready: "{blog_title}"')


def send_publish_reminder_email(blog_title: str, blog_page_url: str) -> None:
    """Publish date lives on the board. No founder email (2026-08-28)."""
    from founder_notify import note_quiet
    note_quiet('blog_publish_reminder',
               f'Heads up: "{blog_title}" goes live today')


def send_this_weeks_post_email(pick) -> None:
    """The weekly pick is on the Blog board. No founder email (2026-08-28)."""
    from founder_notify import note_quiet
    title = getattr(pick, "title", None) or "(untitled)"
    action = getattr(pick, "action", "") or ""
    if action == "publish":
        subject = f'Publish this week: "{title}"'
    elif action == "none":
        subject = "No blog post this week"
    else:
        subject = f'This week\'s post: "{title}"'
    note_quiet('blog_weekly_pick', subject)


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
    """The board card already has the live link. No founder email (2026-08-28)."""
    from founder_notify import note_quiet
    note_quiet('blog_live', f'It\'s up: "{blog_title}"')


def send_schedule_nudge_email(titles: list, board_url: str) -> None:
    """Schedule column is the board. No founder email (2026-08-28)."""
    if not titles:
        return
    from founder_notify import note_quiet
    note_quiet('blog_schedule_nudge',
               'Pick one to put on the site this week')


def send_alert_email(subject: str, body: str, recipient: str = None, *,
                     db=None, html_body: str = None, kind: str = 'incident',
                     incident_key: str = None, sender=None, now=None):
    """Queue and submit one founder operations alert.

    A durable outbox row is created before the provider call. A temporary
    provider failure therefore returns a durable ``queued`` result; a failure
    to create or read back that row raises so legacy callers cannot consume a
    success marker while silently losing the alarm.
    """
    from founder_ops import send_founder_alert
    result = send_founder_alert(
        subject, body, recipient=recipient, db=db,
        html_body=html_body if html_body is not None else _plain_html(body),
        kind=kind, incident_key=incident_key, sender=sender, now=now)
    if result.get('status') == 'failed' or not result.get('durable'):
        raise RuntimeError(result.get('error') or 'founder alert outbox failed')
    return result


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
