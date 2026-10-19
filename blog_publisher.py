"""
DailyNest blog publisher — "Approve & Publish."

Takes an Approved row from the Blog Posts Notion database, parses its
"## Current Draft (...)" section into a blog_posts.py entry, and commits
that entry to blog_posts.py on main via the GitHub Contents API (no git
binary or push credentials needed on the Render dyno).

Live-within-minutes: after the GitHub commit, the same entry is written
to the database overlay (blog_live.py) so the running site can
serve it before the next batched deploy. Notion Live URL is written only
after that overlay write succeeds, so the board does not lie.

Staggering: publish_post() refuses to publish (unless force=True) if the
last 'published' draft_events row is less than MIN_DAYS_BETWEEN_PUBLISHES
old. The Blog-board drag path passes force=True — she chose now.

Entry points:
    preview_publish(page_id) -> dict   # dry run, no side effects
    publish_post(page_id, force=False) -> dict   # commits + overlay + Notion
    publish_waiting_board_cards() -> dict  # drag-to-live tick (flagged)
"""

import base64
import json
import os
import re
from datetime import datetime, timezone
from typing import Dict, Optional, Tuple

import pytz
import requests

from notion_api import NotionClient

BLOG_POSTS_DATABASE_ID = "524287e64eca44aea3e08dbc0ac2b3fd"

GITHUB_REPO = "alixgrosbard/dailynest"
GITHUB_BRANCH = "main"
GITHUB_API_BASE = "https://api.github.com"
BLOG_POSTS_PATH = "blog_posts.py"
BLOG_POSTS_ANCHOR = "BLOG_POSTS = [\n"

MIN_DAYS_BETWEEN_PUBLISHES = 3

DASHBOARD_TZ = pytz.timezone('America/New_York')

_ONISH = frozenset({"1", "true", "yes", "on"})

# Token-missing mail: at most once per process per six hours so the
# 5-minute tick cannot flood the founder inbox.
_TOKEN_ALERT_COOLDOWN_SEC = 6 * 3600
_last_token_alert_at = 0.0


def github_token_configured() -> bool:
    return bool((os.environ.get("GITHUB_TOKEN") or "").strip())


def publish_now_enabled() -> bool:
    """Drag-to-live tick. Default OFF. Flip BLOG_PUBLISH_NOW_ENABLED=1
    after Gate 2 (one real publish) has been confirmed on the site.
    Sunset: ON 2 clean weeks of drag-to-live, then this is the only
    publish path, or keep as a never-on kill switch."""
    raw = (os.environ.get("BLOG_PUBLISH_NOW_ENABLED") or "").strip().lower()
    return raw in _ONISH

CURRENT_DRAFT_RE = re.compile(r'^##\s*Current Draft\s*\([^)]*\)\s*$', re.MULTILINE)
ESCAPE_RE = re.compile(r'\\([$*_\[\]()#\\])')
BOLD_RE = re.compile(r'\*\*(.+?)\*\*')
LINK_RE = re.compile(r'\[([^\]]+)\]\((https?://[^\)]+)\)')


# ============ PARSING ============

def _extract_latest_draft(page_markdown: str) -> Optional[Tuple[Optional[str], str]]:
    """
    Find the LAST "## Current Draft (date)" section on the page (in case a
    post was redrafted) and split it into (title, body_markdown). The
    title is the heading immediately under "Current Draft" if there is
    one — Claude's drafts lead with their own headline, e.g. "## Sense is
    a good product..." — otherwise title is None and the caller falls
    back to the row's own title.
    """
    matches = list(CURRENT_DRAFT_RE.finditer(page_markdown))
    if not matches:
        return None
    draft_block = page_markdown[matches[-1].end():].strip('\n')
    lines = draft_block.split('\n')
    idx = 0
    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    if idx >= len(lines):
        return None
    m = re.match(r'^#{1,2}\s+(.*)$', lines[idx].strip())
    if m:
        return m.group(1).strip(), '\n'.join(lines[idx + 1:]).strip('\n')
    return None, '\n'.join(lines[idx:]).strip('\n')


def _inline_md_to_html(text: str) -> str:
    text = ESCAPE_RE.sub(r'\1', text)
    text = text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    text = BOLD_RE.sub(r'<strong>\1</strong>', text)
    text = LINK_RE.sub(r'<a href="\2">\1</a>', text)
    return text


def _md_to_html(md: str) -> str:
    html_parts, para_buf, list_buf = [], [], []

    def flush_para():
        if para_buf:
            text = ' '.join(l.strip() for l in para_buf if l.strip())
            if text:
                html_parts.append(f"<p>{_inline_md_to_html(text)}</p>")
            para_buf.clear()

    def flush_list():
        if list_buf:
            items = ''.join(f"<li>{_inline_md_to_html(t)}</li>" for t in list_buf)
            html_parts.append(f"<ul>\n{items}\n</ul>")
            list_buf.clear()

    for raw in md.split('\n'):
        stripped = raw.strip()
        if not stripped:
            flush_para()
            flush_list()
            continue
        m2 = re.match(r'^##\s+(.*)$', stripped)
        m3 = re.match(r'^###\s+(.*)$', stripped)
        mbul = re.match(r'^[-*]\s+(.*)$', stripped)
        if m2:
            flush_para(); flush_list()
            html_parts.append(f"<h2>{_inline_md_to_html(m2.group(1))}</h2>")
        elif m3:
            flush_para(); flush_list()
            html_parts.append(f"<h3>{_inline_md_to_html(m3.group(1))}</h3>")
        elif mbul:
            flush_para()
            list_buf.append(mbul.group(1))
        else:
            flush_list()
            para_buf.append(stripped)
    flush_para()
    flush_list()
    return '\n\n'.join(html_parts)


def _make_meta_description(body_md: str) -> str:
    """First real paragraph of the draft, plain-texted and capped ~155 chars."""
    for block in body_md.split('\n\n'):
        block = block.strip()
        if not block or block.startswith('#') or block.startswith('-'):
            continue
        plain = ESCAPE_RE.sub(r'\1', block)
        plain = BOLD_RE.sub(r'\1', plain)
        plain = LINK_RE.sub(r'\1', plain)
        plain = ' '.join(plain.split())
        if len(plain) <= 155:
            return plain
        cut = plain[:155].rsplit(' ', 1)[0]
        return cut.rstrip('.,;:') + '...'
    return ''


def _slugify(title: str) -> str:
    s = title.lower().replace('’', '').replace("'", '')
    s = re.sub(r'[^a-z0-9]+', '-', s).strip('-')
    s = re.sub(r'-{2,}', '-', s)
    # Cut on a word, not mid-word. A hard 70-character slice produced the
    # public URLs that ended in "have-t" and "includi".
    limit = 100
    if len(s) <= limit:
        return s
    cut = s[:limit]
    if '-' in cut:
        cut = cut.rsplit('-', 1)[0]
    return cut.rstrip('-')


def build_post_entry(row_title: str, page_markdown: str, publish_date: str) -> Dict:
    extracted = _extract_latest_draft(page_markdown)
    if not extracted:
        raise ValueError(
            "No '## Current Draft (...)' section on this page — nothing to publish."
        )
    title, body_md = extracted
    if not title:
        title = re.sub(r'^\s*\d+\.\s*', '', row_title).strip()
    if not body_md.strip():
        raise ValueError("Draft section is empty.")
    content_html = _md_to_html(body_md)
    if not content_html:
        raise ValueError("Draft parsed to empty content — check the page formatting.")
    return {
        'slug': _slugify(title),
        'title': title,
        'date': publish_date,
        'meta_description': _make_meta_description(body_md),
        'content': content_html,
    }


# ============ STAGGERING ============

def get_last_publish_date(db) -> Optional[str]:
    import sqlite3
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            "SELECT event_date FROM draft_events "
            "WHERE event_type = 'published' ORDER BY event_date DESC LIMIT 1"
        )
        row = cur.fetchone()
        return row['event_date'][:10] if row else None


def check_cooldown(db) -> Dict:
    last = get_last_publish_date(db)
    if not last:
        return {'ok': True, 'days_since_last': None, 'days_remaining': 0, 'last_published': None}
    last_dt = datetime.strptime(last, '%Y-%m-%d').replace(tzinfo=timezone.utc)
    days_since = (datetime.now(timezone.utc) - last_dt).days
    remaining = max(0, MIN_DAYS_BETWEEN_PUBLISHES - days_since)
    return {
        'ok': remaining == 0,
        'days_since_last': days_since,
        'days_remaining': remaining,
        'last_published': last,
    }


# ============ GITHUB COMMIT ============

def _github_headers() -> Dict:
    token = (os.environ.get('GITHUB_TOKEN') or '').strip()
    if not token:
        raise RuntimeError(
            "GITHUB_TOKEN not set. Add a fine-grained PAT (contents:write on "
            "alixgrosbard/dailynest only) to the web service's Render env vars."
        )
    return {'Authorization': f'Bearer {token}', 'Accept': 'application/vnd.github+json'}


def _github_get_blog_posts_file() -> Tuple[str, str]:
    url = f"{GITHUB_API_BASE}/repos/{GITHUB_REPO}/contents/{BLOG_POSTS_PATH}?ref={GITHUB_BRANCH}"
    resp = requests.get(url, headers=_github_headers(), timeout=20)
    resp.raise_for_status()
    data = resp.json()
    return base64.b64decode(data['content']).decode('utf-8'), data['sha']


def _github_put_blog_posts_file(new_content: str, sha: str, message: str) -> Dict:
    url = f"{GITHUB_API_BASE}/repos/{GITHUB_REPO}/contents/{BLOG_POSTS_PATH}"
    payload = {
        'message': message,
        'content': base64.b64encode(new_content.encode('utf-8')).decode('ascii'),
        'sha': sha,
        'branch': GITHUB_BRANCH,
    }
    resp = requests.put(url, headers=_github_headers(), json=payload, timeout=20)
    resp.raise_for_status()
    data = resp.json()
    return {
        'commit_sha': data.get('commit', {}).get('sha'),
        'commit_url': data.get('commit', {}).get('html_url'),
    }


def _entry_source(entry: Dict) -> str:
    def lit(v):
        return json.dumps(v, ensure_ascii=False)

    content = entry['content']
    if '"""' in content:
        content_field = f'        "content": {lit(content)},\n'
    else:
        content_field = f'        "content": """\n{content}\n""",\n'

    return (
        "    {\n"
        f'        "slug": {lit(entry["slug"])},\n'
        f'        "title": {lit(entry["title"])},\n'
        f'        "date": {lit(entry["date"])},\n'
        f'        "meta_description": {lit(entry["meta_description"])},\n'
        + content_field +
        "    },\n"
    )


def _insert_entry(source: str, entry_src: str) -> str:
    idx = source.find(BLOG_POSTS_ANCHOR)
    if idx == -1:
        raise ValueError(
            "Could not find 'BLOG_POSTS = [' in blog_posts.py — file shape "
            "changed, needs a manual look before publishing again."
        )
    insert_at = idx + len(BLOG_POSTS_ANCHOR)
    return source[:insert_at] + entry_src + source[insert_at:]


# ============ ENTRY POINTS ============

def _load_row(notion: NotionClient, page_id: str) -> Tuple[Dict, str]:
    row = notion.get_database_row(page_id)
    content_md = notion.get_page_content(page_id)
    return row, content_md


def preview_publish(page_id: str, notion: Optional[NotionClient] = None, db=None) -> Dict:
    """Dry run: parse the row into a post entry, report cooldown state. No writes."""
    from database import Database
    notion = notion or NotionClient()
    db = db or Database()
    row, content_md = _load_row(notion, page_id)
    status = (row['properties'].get('Status') or '').strip()

    result = {
        'page_id': page_id,
        'row_title': row['title'],
        'status': status,
        'is_approved': status.lower() == 'approved',
        'cooldown': check_cooldown(db),
        'github_token_set': github_token_configured(),
        'publish_now_enabled': publish_now_enabled(),
    }
    if status.lower() != 'approved':
        result['error'] = f"Status is '{status}', not Approved — nothing to publish."
        return result
    try:
        today = datetime.now(DASHBOARD_TZ).strftime('%Y-%m-%d')
        result['entry'] = build_post_entry(row['title'], content_md, today)
        result['placeholders'] = _placeholder_warnings(result['entry'])
        result['live_url_after_publish'] = (
            f"https://dailynest.io/blog/{result['entry']['slug']}"
        )
    except Exception as e:
        result['error'] = str(e)
    return result


def _placeholder_warnings(entry: Dict) -> list:
    """Catch leftover [X], $X, Verify before publish, working headline."""
    blob = " ".join([
        entry.get("title") or "",
        entry.get("meta_description") or "",
        entry.get("content") or "",
    ])
    hits = []
    if re.search(r"\[X\]|\$\[X\]", blob, re.I):
        hits.append("price_placeholder")
    if re.search(r"working headline|verify before publish|placeholder", blob, re.I):
        hits.append("draft_notes_in_body")
    if re.search(r"try dailynest free for\s*(\[x\]|x)\s*days", blob, re.I):
        hits.append("trial_placeholder")
    return hits


def publish_post(page_id: str, notion: Optional[NotionClient] = None, db=None,
                  force: bool = False) -> Dict:
    """
    Publish an Approved row: commit a new blog_posts.py entry to main via
    the GitHub API, flip the Notion row to Published, and log a
    'published' draft_event (which also feeds the admin dashboard's
    last-blog-post freshness card and this module's own cooldown check).
    """
    from database import Database
    notion = notion or NotionClient()
    db = db or Database()
    row, content_md = _load_row(notion, page_id)
    status = (row['properties'].get('Status') or '').strip()
    if status.lower() != 'approved':
        return {'status': 'error', 'error': f"Status is '{status}', not Approved."}

    cooldown = check_cooldown(db)
    if not cooldown['ok'] and not force:
        return {
            'status': 'cooldown',
            'cooldown': cooldown,
            'message': (
                f"Last post published {cooldown['days_since_last']} day(s) ago. "
                f"Stagger requires {MIN_DAYS_BETWEEN_PUBLISHES} — "
                f"wait {cooldown['days_remaining']} more day(s), or pass force=1."
            ),
        }

    if not github_token_configured():
        return {
            'status': 'error',
            'error': (
                "GITHUB_TOKEN is not set on the web service. "
                "Add a fine-grained PAT (contents:write on alixgrosbard/dailynest) "
                "in Render, then try again. Nothing was written."
            ),
            'github_token_set': False,
        }

    today = datetime.now(DASHBOARD_TZ).strftime('%Y-%m-%d')
    try:
        entry = build_post_entry(row['title'], content_md, today)
    except Exception as e:
        return {'status': 'error', 'error': str(e)}

    try:
        source, sha = _github_get_blog_posts_file()
    except Exception as e:
        return {'status': 'error', 'error': f"Could not read blog_posts.py from GitHub: {e}"}

    if json.dumps(entry['slug']) in source:
        return {
            'status': 'error',
            'error': f"Slug '{entry['slug']}' already exists in blog_posts.py — looks already published.",
        }

    try:
        new_source = _insert_entry(source, _entry_source(entry))
    except Exception as e:
        return {'status': 'error', 'error': str(e)}

    try:
        commit = _github_put_blog_posts_file(
            new_source, sha,
            f"Publish blog post: {entry['title']}\n\n"
            f"Staged from Notion Blog Posts pipeline (row: {row['title']}).",
        )
    except Exception as e:
        return {'status': 'error', 'error': f"GitHub commit failed: {e}"}

    live_url = f"https://dailynest.io/blog/{entry['slug']}"
    overlay = None
    try:
        from blog_live import save_overlay_entry
        overlay = save_overlay_entry(entry)
    except Exception as e:
        print(f"[blog_publisher] Overlay write failed after GitHub commit: {e}")
        overlay = {'error': str(e)}

    overlay_ok = bool(overlay) and not overlay.get('error')
    if overlay_ok:
        try:
            notion.set_db_property(page_id, 'Status', 'Published', 'select')
            try:
                notion.set_db_property(page_id, 'Column', 'Live', 'select')
            except Exception:
                pass
            notion.set_db_property(page_id, 'Live URL', live_url, 'url')
        except Exception as e:
            print(f"[blog_publisher] Notion status update failed after successful commit: {e}")
        from founder_notify import note_quiet
        note_quiet('blog_live', f'It\'s up: "{entry["title"]}"')
        print(f"[blog_publisher] live on the board url={live_url}")
    else:
        print(
            "[blog_publisher] Left Notion card unflipped — overlay did not "
            "write, so the live URL would have been a lie."
        )

    db.insert_draft_event(
        blog_page_id=page_id,
        blog_title=entry['title'],
        event_type='published',
        notes=f"slug={entry['slug']} commit={commit.get('commit_sha')} overlay={overlay_ok}",
    )

    return {
        'status': 'published' if overlay_ok else 'committed_not_live',
        'title': entry['title'],
        'slug': entry['slug'],
        'commit_sha': commit.get('commit_sha'),
        'commit_url': commit.get('commit_url'),
        'live_url': live_url if overlay_ok else None,
        'live_url_after_deploy': live_url,
        'overlay': overlay,
        'github_token_set': True,
        'note': (
            'On the site now. The board card has the live link.'
            if overlay_ok else
            'Committed to main, but the live overlay did not write. '
            'The card was left in Publish this so the board does not lie.'
        ),
    }


def _alert_token_missing(alerter=None) -> None:
    global _last_token_alert_at
    import time
    now = time.time()
    if now - _last_token_alert_at < _TOKEN_ALERT_COOLDOWN_SEC:
        return
    msg = (
        "A post is sitting in Publish this, but I cannot put it on the "
        "site. The GitHub token is missing on the web service. Add it in "
        "Render (contents:write on the DailyNest repo), then drag the card "
        "again — or tap Publish on /admin.\n\n"
        "Nothing was written. The card is still in Publish this."
    )
    if alerter:
        try:
            result = alerter("Couldn't publish: GitHub token missing", msg)
            if isinstance(result, dict) and result.get('durable'):
                _last_token_alert_at = time.time()
            return
        except Exception as e:
            print(f"[blog_publisher] token-missing alerter failed: {e}")
    try:
        from notifications import send_alert_email
        result = send_alert_email(
            "Couldn't publish: GitHub token missing", msg,
            kind='blog_publish', incident_key='blog-publish:token-missing')
        if isinstance(result, dict) and result.get('durable'):
            _last_token_alert_at = time.time()
    except Exception as e:
        print(f"[blog_publisher] token-missing email failed: {e}")


def publish_waiting_board_cards(notion=None, db=None, alerter=None,
                                publisher=None) -> Dict:
    """5-minute tick. One Publish this card, if the flag is on.

    Default OFF (BLOG_PUBLISH_NOW_ENABLED). Safety net if the Notion
    drag signal is missed: the daily board processor still publishes.
    """
    if not publish_now_enabled():
        return {'status': 'skipped', 'reason': 'flag_off'}
    from content_engine import (
        BLOG_POSTS_DATABASE_ID, board_publish_rows, pipeline_status,
        PUBLISHABLE_STATUSES, _sorted_by_number,
    )
    if notion is None:
        notion = NotionClient()
    from database import Database
    db = db or Database()
    publisher = publisher or publish_post

    blog_rows = _sorted_by_number(notion.query_database_pages(BLOG_POSTS_DATABASE_ID))
    pubs = board_publish_rows(blog_rows)
    if not pubs:
        return {'status': 'idle'}
    if not github_token_configured():
        _alert_token_missing(alerter)
        return {
            'status': 'error',
            'error': 'GITHUB_TOKEN not set',
            'github_token_set': False,
        }

    row = pubs[0]
    title = row.get('title') or '(untitled)'
    status = pipeline_status(row)
    if status not in PUBLISHABLE_STATUSES:
        return {
            'status': 'blocked',
            'title': title,
            'error': (
                f'"{title}" is in Publish this but is not a finished draft '
                f'(status is {status}).'
            ),
        }
    if status == 'Ready for Review':
        try:
            notion.set_db_property(row['id'], 'Status', 'Approved', 'select')
        except Exception as e:
            print(f"[blog_publisher] Approve-before-publish failed: {e}")
    try:
        result = publisher(row['id'], notion=notion, db=db, force=True)
    except Exception as e:
        result = {'status': 'error', 'error': str(e)}
    result['page_id'] = row['id']
    result['row_title'] = title
    return result
