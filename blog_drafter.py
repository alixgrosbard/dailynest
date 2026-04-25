"""
DailyNest blog drafter.

Picks the next Queued blog topic from the Notion pipeline, writes a draft
using Claude (with Luckie's voice doc + Maya's strategy doc as guardrails),
appends the draft to the Notion page, and flips the Status to
"Ready for Review".

Entry points:
    get_next_queued_post() -> Optional[dict]
    draft_blog_post(blog_page_id) -> dict

The Render cron job (cron_blog_drafter.py — added in Phase 3) wraps these.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Dict, List, Optional

import anthropic
import pytz

from notion_api import NotionClient


# Notion page IDs (constants, not secrets — fine to have in code).
BLOG_PIPELINE_PARENT_ID = "34d4f2f99ec58123a56bee1ed30d2a10"
VOICE_DOC_ID = "34d4f2f99ec581f18d67ee51f4920145"
STRATEGY_DOC_ID = "34d4f2f99ec581aa97c2c103c6707f73"

# Same Opus 4.7 the briefing uses (matches BRIEFING_MODEL in briefing_generator.py).
# The Phase 2 spec named claude-opus-4-5-20250929, which doesn't exist as a public
# snapshot ID — using 4.7 to keep both Chief of Staff features on one model.
BLOG_DRAFTING_MODEL = "claude-opus-4-7"

# All known pipeline statuses, in the order shown on the dashboard.
KNOWN_STATUSES = [
    'Queued', 'Drafting', 'Ready for Review',
    'Approved', 'Scheduled', 'Published', 'Blocked',
]

# Status values per the spec. Comparison is case-insensitive and tolerates
# parenthetical context like "Blocked (pending Alix's decision)".
STATUS_QUEUED = "queued"
STATUS_DRAFTING = "drafting"
STATUS_READY = "ready for review"
STATUS_BLOCKED = "blocked"

# Alix is in NYC, so "today" on the dashboard means today in ET.
DASHBOARD_TZ = pytz.timezone('America/New_York')


def get_next_queued_post(notion: Optional[NotionClient] = None) -> Optional[Dict]:
    """
    Walk the blog pipeline parent in display order. Return the first child
    page whose Status starts with "Queued". Skips Blocked, Drafting, etc.
    Returns {'id': ..., 'title': ...} or None if nothing is ready to draft.
    """
    notion = notion or NotionClient()
    for child in notion.list_child_pages(BLOG_PIPELINE_PARENT_ID):
        status = (notion.get_page_property(child['id'], 'Status') or '').strip().lower()
        if status.startswith(STATUS_QUEUED):
            return child
    return None


def draft_blog_post(blog_page_id: str, notion: Optional[NotionClient] = None) -> Dict:
    """
    Generate a draft for the given blog page and write it back to Notion.

    Returns {'status': 'drafted'|'skipped'|'error', 'title': ..., 'detail': ...}.

    Side effects on the Notion page:
        - Appends "## Current Draft (YYYY-MM-DD)" + body
        - Sets Status to "Ready for Review"
        - Sets Draft assigned date to today (UTC date)
    """
    notion = notion or NotionClient()

    # Pull all the inputs we need: the topic guidance, plus voice + strategy docs.
    blog_guidance = notion.get_page_content(blog_page_id)
    voice_rules = notion.get_page_content(VOICE_DOC_ID)
    strategy = notion.get_page_content(STRATEGY_DOC_ID)
    title = _extract_title(blog_guidance)

    prompt = _build_prompt(title, blog_guidance, voice_rules, strategy)

    client = anthropic.Anthropic(timeout=300.0)
    response = client.messages.create(
        model=BLOG_DRAFTING_MODEL,
        max_tokens=4000,
        messages=[{"role": "user", "content": prompt}],
    )
    body = response.content[0].text.strip()

    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    draft_section = f"\n---\n## Current Draft ({today})\n\n{body}\n"
    notion.update_page_content(blog_page_id, draft_section)

    notion.set_page_property(blog_page_id, 'Status', 'Ready for Review')
    notion.set_page_property(blog_page_id, 'Draft assigned date', today)

    return {
        'status': 'drafted',
        'title': title or '(untitled)',
        'detail': f'{len(body.split())} word draft written',
    }


# ============ CRON ENTRY-POINT FUNCTIONS ============


def draft_next_post() -> Dict:
    """
    Run by the weekly blog-drafter cron. Picks the next Queued post,
    drafts it, logs a 'drafted' event, and emails Alix. Safe to call
    when nothing is queued (returns 'nothing_to_draft').
    """
    notion = NotionClient()
    next_post = get_next_queued_post(notion)
    if not next_post:
        return {'status': 'nothing_to_draft', 'message': 'No queued posts.'}

    result = draft_blog_post(next_post['id'], notion)

    # Log the draft event regardless of email outcome — the draft is real.
    from database import Database
    Database().insert_draft_event(
        blog_page_id=next_post['id'],
        blog_title=next_post['title'],
        event_type='drafted',
        notes=result.get('detail'),
    )

    page_url = f"https://www.notion.so/{next_post['id'].replace('-', '')}"
    email_status = 'sent'
    try:
        from notifications import send_draft_ready_email
        send_draft_ready_email(next_post['title'], page_url)
    except Exception as e:
        print(f"[blog_drafter] Notification failed: {e}")
        email_status = f'failed: {e}'

    return {
        'status': 'drafted',
        'title': next_post['title'],
        'page_id': next_post['id'],
        'page_url': page_url,
        'detail': result.get('detail'),
        'email': email_status,
    }


def send_publish_reminders() -> Dict:
    """
    Run by the daily publish-reminder cron. For every post whose Target
    publish date is today (NYC time) and Status is Approved or Scheduled,
    send a reminder email — but only if we haven't already sent one today.
    """
    notion = NotionClient()
    summary = get_pipeline_summary(notion)
    if not summary.get('available'):
        return {'status': 'error', 'error': summary.get('error')}

    from database import Database
    db = Database()

    sent: List[Dict] = []
    skipped: List[Dict] = []
    failed: List[Dict] = []

    for post in summary.get('publishing_today', []):
        if db.has_event_today(post['id'], 'publish_reminder_sent'):
            skipped.append({'title': post['title'], 'reason': 'already sent today'})
            continue

        try:
            from notifications import send_publish_reminder_email
            send_publish_reminder_email(post['title'], post['url'])
            db.insert_draft_event(
                blog_page_id=post['id'],
                blog_title=post['title'],
                event_type='publish_reminder_sent',
                notes=f"Reminder for {datetime.now(DASHBOARD_TZ).strftime('%Y-%m-%d')}",
            )
            sent.append({'title': post['title'], 'page_id': post['id']})
        except Exception as e:
            print(f"[blog_drafter] Publish reminder failed for {post['title']}: {e}")
            failed.append({'title': post['title'], 'error': str(e)})

    return {
        'status': 'done',
        'sent': sent,
        'skipped': skipped,
        'failed': failed,
        'total_publishing_today': len(summary.get('publishing_today', [])),
    }


# ============ DASHBOARD PIPELINE SUMMARY ============


def get_pipeline_summary(notion: Optional[NotionClient] = None) -> Dict:
    """
    Summarize the blog pipeline for the admin dashboard.

    Returns:
        {
            'available': True,
            'total': int,
            'counts': {'Queued': N, 'Drafting': N, ...},   # all known statuses
            'ready_for_review': [{'id', 'title', 'url'}, ...],   # up to 3, newest-ish first
            'publishing_today': [{'id', 'title', 'url', 'status'}, ...],
        }

    On any Notion error (missing key, network failure, page access revoked)
    returns {'available': False, 'error': '...'} so the dashboard renders a
    quiet fallback instead of 500'ing.
    """
    try:
        notion = notion or NotionClient()
        children = notion.list_child_pages(BLOG_PIPELINE_PARENT_ID)
    except Exception as e:
        return {'available': False, 'error': str(e)}

    # Fetch Status + Target publish date for all 11 pages in parallel.
    pages: List[Dict] = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {
            pool.submit(
                notion.get_page_properties,
                child['id'],
                ['Status', 'Target publish date'],
            ): child for child in children
        }
        for fut in as_completed(futures):
            child = futures[fut]
            try:
                props = fut.result()
            except Exception:
                props = {'Status': None, 'Target publish date': None}
            pages.append({
                'id': child['id'],
                'title': child['title'],
                'url': f"https://www.notion.so/{child['id'].replace('-', '')}",
                'status_raw': props.get('Status'),
                'status': _normalize_status(props.get('Status')),
                'target_date_raw': props.get('Target publish date'),
            })

    # Restore display order (parallel fetches lose it).
    order = {c['id']: i for i, c in enumerate(children)}
    pages.sort(key=lambda p: order.get(p['id'], 9999))

    counts = {s: 0 for s in KNOWN_STATUSES}
    for p in pages:
        if p['status'] in counts:
            counts[p['status']] += 1

    ready_for_review = [
        {'id': p['id'], 'title': p['title'], 'url': p['url']}
        for p in pages if p['status'] == 'Ready for Review'
    ][:3]

    today_str = datetime.now(DASHBOARD_TZ).strftime('%Y-%m-%d')
    publishing_today = [
        {'id': p['id'], 'title': p['title'], 'url': p['url'], 'status': p['status']}
        for p in pages
        if p['target_date_raw']
        and today_str in p['target_date_raw']
        and p['status'] in ('Approved', 'Scheduled')
    ]

    return {
        'available': True,
        'total': len(pages),
        'counts': counts,
        'ready_for_review': ready_for_review,
        'publishing_today': publishing_today,
    }


# ============ INTERNALS ============


def _normalize_status(value: Optional[str]) -> str:
    """Map a raw status value to one of the KNOWN_STATUSES (or pass through)."""
    if not value:
        return 'Unknown'
    cleaned = value.strip().split('(')[0].strip().lower()
    for status in KNOWN_STATUSES:
        if cleaned == status.lower():
            return status
    return value.strip().split('(')[0].strip() or 'Unknown'


def _extract_title(blog_guidance: str) -> str:
    """Pull a usable title out of the page content (best-effort, optional)."""
    for line in blog_guidance.split('\n'):
        line = line.strip()
        if line.startswith('# '):
            return line[2:].strip()
    return ''


def _build_prompt(title: str, blog_guidance: str, voice_rules: str, strategy: str) -> str:
    """Assemble the drafting prompt sent to Claude."""
    return f"""You are drafting a blog post for DailyNest. Apply Luckie's voice rules strictly. Apply the screenshot test and the Page Six test before you finalize.

The strategy doc gives you context about the audience and the competitive landscape. The voice doc gives you the editorial rules. The page-specific guidance tells you what THIS piece needs to do. The voice rules are non-negotiable.

# Voice rules (non-negotiable)
{voice_rules}

# Strategic context
{strategy}

# This piece
Title: {title}

Strategic guidance for this piece:
{blog_guidance}

# Output format
Write the blog post body in markdown. Do NOT include the title at the top — the Notion page already has it. Use ## for section headings. Stay within the page's target word count. After the body, do not add commentary, meta notes, or self-evaluation. Output the post and only the post.
"""
