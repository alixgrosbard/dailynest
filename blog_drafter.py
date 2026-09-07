"""
DailyNest blog drafter.

Sunday cron uses the weekly content engine
(`content_engine.run_weekly_engine`) by default: one fresh growth play
plus Instagram. The old next-Queued-row path is still here as
`draft_next_post()` / `&legacy=1`.

Entry points:
    run_blog_cron() -> dict
    get_next_queued_post() -> Optional[dict]
    draft_blog_post(post_dict) -> dict

The Render cron job (cron_blog_drafter.py) wraps `run_blog_cron`.
"""

import re
from datetime import datetime, timezone
from typing import Dict, List, Optional

import anthropic
import pytz

from notion_api import NotionClient
import llm_client


# Notion IDs (constants, not secrets — fine to have in code).
# Legacy plain-page parent (kept for reference/cleanup; pipeline now lives
# in the Blog posts database below).
BLOG_PIPELINE_PARENT_ID = "34d4f2f99ec58123a56bee1ed30d2a10"
# The Blog posts database created Apr 26 2026.
BLOG_POSTS_DATABASE_ID = "524287e64eca44aea3e08dbc0ac2b3fd"
VOICE_DOC_ID = "34d4f2f99ec581f18d67ee51f4920145"
STRATEGY_DOC_ID = "34d4f2f99ec581aa97c2c103c6707f73"

# "1. What is..." → 1. Used to keep the pipeline in display order even
# though Notion sorts row titles alphabetically (1, 10, 11, 2, 3, ...).
TITLE_NUMBER_RE = re.compile(r'^\s*(\d+)\.')

# Same Opus 4.7 the briefing uses (matches BRIEFING_MODEL in briefing_generator.py).
# The Phase 2 spec named claude-opus-4-5-20250929, which doesn't exist as a public
# snapshot ID — using 4.7 to keep both Chief of Staff features on one model.
from models import OPUS_MODEL

BLOG_DRAFTING_MODEL = OPUS_MODEL

# All known pipeline statuses, in the order shown on the dashboard.
# "Draft Next" is the manual jump-the-line flag: when set on any row, the
# drafter picks that row first, ahead of Queued posts.
KNOWN_STATUSES = [
    'Queued', 'Draft Next', 'Drafting', 'Ready for Review',
    'Approved', 'Scheduled', 'Published', 'Blocked',
]

# Status values per the spec. Comparison is case-insensitive and tolerates
# parenthetical context like "Blocked (pending Alix's decision)".
STATUS_QUEUED = "queued"
STATUS_DRAFT_NEXT = "draft next"
STATUS_DRAFTING = "drafting"
STATUS_READY = "ready for review"
STATUS_BLOCKED = "blocked"

# Alix is in NYC, so "today" on the dashboard means today in ET.
DASHBOARD_TZ = pytz.timezone('America/New_York')


def get_next_queued_post(notion: Optional[NotionClient] = None) -> Optional[Dict]:
    """
    Pick the next blog post to draft. Selection order:
      1. Any row with Status = "Draft Next" (manual override / jump the line)
      2. Otherwise the first Queued row in numeric title order

    Returns {'id', 'title', 'url'} or None if nothing is ready to draft.
    """
    notion = notion or NotionClient()
    rows = _sorted_by_number(notion.query_database_pages(BLOG_POSTS_DATABASE_ID))

    # Pass 1: manual override.
    for row in rows:
        status = (row['properties'].get('Status') or '').strip().lower()
        if status == STATUS_DRAFT_NEXT:
            return {'id': row['id'], 'title': row['title'], 'url': row['url']}

    # Pass 2: first Queued in numeric order.
    for row in rows:
        status = (row['properties'].get('Status') or '').strip().lower()
        if status.startswith(STATUS_QUEUED):
            return {'id': row['id'], 'title': row['title'], 'url': row['url']}
    return None


def _sorted_by_number(rows: List[Dict]) -> List[Dict]:
    """Sort database rows by the leading number in the title (1, 2, ..., 11)."""
    def key(row: Dict) -> int:
        m = TITLE_NUMBER_RE.match(row.get('title', ''))
        return int(m.group(1)) if m else 9999
    return sorted(rows, key=key)


def draft_blog_post(post: Dict, notion: Optional[NotionClient] = None) -> Dict:
    """
    Generate a draft for the given blog post (database row) and write the
    draft back to Notion.

    `post` is the dict returned by get_next_queued_post: {'id', 'title', 'url'}.

    Returns {'status': 'drafted'|'error', 'title': ..., 'detail': ...}.

    Side effects on the Notion page:
        - Appends "## Current Draft (YYYY-MM-DD)" + body
        - Sets Status property to "Ready for Review"
        - Sets Draft assigned date property to today (UTC date)
    """
    notion = notion or NotionClient()
    blog_page_id = post['id']
    title = post['title']

    # Pull all the inputs we need: the topic guidance, plus voice + strategy docs.
    blog_guidance = notion.get_page_content(blog_page_id)
    voice_rules = notion.get_page_content(VOICE_DOC_ID)
    strategy = notion.get_page_content(STRATEGY_DOC_ID)

    prompt = _build_prompt(title, blog_guidance, voice_rules, strategy)

    client = llm_client.make_client(timeout=llm_client.client_timeout(300.0))
    response = client.messages.create(
        model=BLOG_DRAFTING_MODEL,
        max_tokens=4000,
        messages=[{"role": "user", "content": prompt}],
    )
    try:
        from claude_usage import log as _log_claude
        _log_claude(response, caller='blog_drafter', model=BLOG_DRAFTING_MODEL)
    except Exception:
        pass
    body = llm_client.response_text(response).strip()

    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    draft_section = f"\n---\n## Current Draft ({today})\n\n{body}\n"
    notion.update_page_content(blog_page_id, draft_section)

    notion.set_db_property(blog_page_id, 'Status', 'Ready for Review', 'select')
    notion.set_db_property(blog_page_id, 'Draft assigned date', today, 'date')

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

    result = draft_blog_post(next_post, notion)

    # Log the draft event regardless of email outcome — the draft is real.
    from database import Database
    Database().insert_draft_event(
        blog_page_id=next_post['id'],
        blog_title=next_post['title'],
        event_type='drafted',
        notes=result.get('detail'),
    )

    page_url = next_post.get('url') or f"https://www.notion.so/{next_post['id'].replace('-', '')}"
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
    Run by the daily publish-reminder cron. Always processes Alix's Blog
    board first (one Publish this, then one Draft this). Then, for every
    post whose Target publish date is today (NYC time) and Status is
    Approved or Scheduled, send a reminder email — but only if we haven't
    already sent one today.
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
    nudge = None
    board = None

    try:
        from content_engine import process_blog_board
        board = process_blog_board(notion=notion, db=db)
    except Exception as e:
        print(f"[blog_drafter] Blog board processor failed: {e}")
        board = {'status': 'error', 'error': str(e)}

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

    if not sent:
        try:
            from content_engine import content_engine_enabled, maybe_midweek_nudge
            if content_engine_enabled():
                nudge = maybe_midweek_nudge(notion=notion, db=db)
        except Exception as e:
            print(f"[blog_drafter] Midweek content nudge failed: {e}")
            nudge = {'status': 'error', 'error': str(e)}

    return {
        'status': 'done',
        'sent': sent,
        'skipped': skipped,
        'failed': failed,
        'total_publishing_today': len(summary.get('publishing_today', [])),
        'this_weeks_nudge': nudge,
        'board': board,
    }


def run_blog_cron() -> Dict:
    """Sunday Render cron. Content engine by default; old draft-next if the
    kill switch is off."""
    from content_engine import content_engine_enabled, run_weekly_engine
    if not content_engine_enabled():
        return draft_next_post()
    from database import Database
    return run_weekly_engine(db=Database(), allow_write=True)


# ============ DASHBOARD PIPELINE SUMMARY ============


def get_pipeline_summary(notion: Optional[NotionClient] = None) -> Dict:
    """
    Summarize the blog pipeline for the admin dashboard.

    Returns:
        {
            'available': True,
            'total': int,
            'counts': {'Queued': N, 'Drafting': N, ...},   # all known statuses
            'ready_for_review': [{'id', 'title', 'url'}, ...],   # up to 3
            'publishing_today': [{'id', 'title', 'url', 'status'}, ...],
            'approved': [{'id', 'title', 'url'}, ...],   # Approved, publish-ready
        }

    On any Notion error (missing key, database access revoked) returns
    {'available': False, 'error': '...'} so the dashboard renders a quiet
    fallback instead of 500'ing.
    """
    try:
        notion = notion or NotionClient()
        rows = notion.query_database_pages(BLOG_POSTS_DATABASE_ID)
    except Exception as e:
        return {'available': False, 'error': str(e)}

    rows = _sorted_by_number(rows)

    counts = {s: 0 for s in KNOWN_STATUSES}
    ready_for_review: List[Dict] = []
    publishing_today: List[Dict] = []
    approved: List[Dict] = []
    today_str = datetime.now(DASHBOARD_TZ).strftime('%Y-%m-%d')

    for row in rows:
        props = row.get('properties', {})
        status = _normalize_status(props.get('Status'))
        if status in counts:
            counts[status] += 1
        if status == 'Ready for Review':
            ready_for_review.append({
                'id': row['id'], 'title': row['title'], 'url': row['url'],
            })
        if status == 'Approved':
            approved.append({
                'id': row['id'], 'title': row['title'], 'url': row['url'],
            })
        target = props.get('Target publish date')
        if target and today_str in target and status in ('Approved', 'Scheduled'):
            publishing_today.append({
                'id': row['id'], 'title': row['title'],
                'url': row['url'], 'status': status,
            })

    cooldown = None
    try:
        import blog_publisher
        from database import Database
        cooldown = blog_publisher.check_cooldown(Database())
    except Exception:
        pass

    this_weeks_pick = None
    try:
        from content_engine import pick_for_dashboard
        this_weeks_pick = pick_for_dashboard(rows)
    except Exception:
        this_weeks_pick = None

    return {
        'available': True,
        'total': len(rows),
        'counts': counts,
        'ready_for_review': ready_for_review[:3],
        'publishing_today': publishing_today,
        'approved': approved,
        'publish_cooldown': cooldown,
        'this_weeks_pick': this_weeks_pick,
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
