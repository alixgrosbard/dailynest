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
from urllib.parse import urlparse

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
MD_LINK_RE = re.compile(r'\[([^\[\]]+)\]\(((?:[^()\s]|\([^()\s]*\))+)\)')
META_LIMIT = 155
_ALLOWED_LINK_SCHEMES = frozenset({'http', 'https', 'mailto'})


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


def _html_escape(text: str) -> str:
    return (text.replace('\x00', '')
            .replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;')
            .replace('"', '&quot;'))


def _is_internal_host(host: str) -> bool:
    host = (host or '').lower().rstrip('.')
    return host == 'dailynest.io' or host.endswith('.dailynest.io')


def _is_notion_page_host(host: str) -> bool:
    host = (host or '').lower().rstrip('.')
    return any(host == d or host.endswith('.' + d) for d in ('notion.so', 'notion.com'))


def _classify_link(url: str) -> Optional[Tuple[str, bool]]:
    """Return (href, external) for a link we are willing to publish.

    Internal DailyNest links come back as a site path. External http(s)
    links stay absolute. javascript:, data:, and anything else is refused
    (None), so the words stay and the address does not.
    """
    raw = (url or '').strip()
    if not raw or any(ord(ch) < 32 for ch in raw):
        return None
    if raw.startswith('//') or '\\' in raw:
        return None
    if raw.startswith(('/', '#', '?')):
        if any(ch in raw for ch in '<>"\''):
            return None
        return raw, False
    parsed = urlparse(raw)
    scheme = (parsed.scheme or '').lower()
    if scheme not in _ALLOWED_LINK_SCHEMES:
        return None
    if parsed.username or parsed.password:
        return None
    if scheme == 'mailto':
        if '@' not in (parsed.path or ''):
            return None
        return raw, False
    host = parsed.hostname or ''
    if not host:
        return None
    path = parsed.path or ''
    if parsed.params:
        path += ';' + parsed.params
    tail = ''
    if parsed.query:
        tail += '?' + parsed.query
    if parsed.fragment:
        tail += '#' + parsed.fragment
    if _is_notion_page_host(host):
        return None
    if _is_internal_host(host):
        rel = path or '/'
        if not rel.startswith('/'):
            rel = '/' + rel
        return rel + tail, False
    return raw, True


def _safe_anchor(label: str, url: str) -> str:
    label_html = BOLD_RE.sub(r'<strong>\1</strong>', _html_escape(label))
    decided = _classify_link(url)
    if decided is None:
        return label_html
    href, external = decided
    href_attr = _html_escape(href)
    if external:
        # Same tab. The other site does not get our page, and does not get control of it.
        return f'<a href="{href_attr}" rel="noopener noreferrer">{label_html}</a>'
    return f'<a href="{href_attr}">{label_html}</a>'


def _inline_md_to_html(text: str) -> str:
    text = text.replace('\x00', '').replace('\ue000', '').replace('\ue001', '')
    text = ESCAPE_RE.sub(r'\1', text)
    pieces = []
    links = []
    pos = 0
    for match in MD_LINK_RE.finditer(text):
        pieces.append(text[pos:match.start()])
        links.append((match.group(1), match.group(2)))
        pieces.append(f'\ue000L{len(links) - 1}\ue001')
        pos = match.end()
    pieces.append(text[pos:])
    html = BOLD_RE.sub(r'<strong>\1</strong>', _html_escape(''.join(pieces)))

    def put(match):
        label, url = links[int(match.group(1))]
        return _safe_anchor(label, url)

    html = re.sub(r'\ue000L(\d+)\ue001', put, html)
    return html.replace('\ue000', '').replace('\ue001', '')


def _md_to_html(md: str) -> str:
    """One Notion paragraph is one line. Do not glue the next line on."""
    html_parts, list_buf = [], []

    def flush_list():
        if list_buf:
            items = ''.join(f"<li>{_inline_md_to_html(t)}</li>" for t in list_buf)
            html_parts.append(f"<ul>\n{items}\n</ul>")
            list_buf.clear()

    for raw in md.split('\n'):
        stripped = raw.strip()
        if not stripped:
            flush_list()
            continue
        m2 = re.match(r'^##\s+(.*)$', stripped)
        m3 = re.match(r'^###\s+(.*)$', stripped)
        mbul = re.match(r'^[-*]\s+(.*)$', stripped)
        if m2:
            flush_list()
            html_parts.append(f"<h2>{_inline_md_to_html(m2.group(1))}</h2>")
        elif m3:
            flush_list()
            html_parts.append(f"<h3>{_inline_md_to_html(m3.group(1))}</h3>")
        elif mbul:
            list_buf.append(mbul.group(1))
        else:
            flush_list()
            html_parts.append(f"<p>{_inline_md_to_html(stripped)}</p>")
    flush_list()
    return '\n\n'.join(html_parts)


def _plain_inline(text: str) -> str:
    text = text.replace('\x00', '')
    text = ESCAPE_RE.sub(r'\1', text)
    text = BOLD_RE.sub(r'\1', text)
    text = MD_LINK_RE.sub(r'\1', text)
    return ' '.join(text.split())


def _first_prose_line(body_md: str) -> str:
    for raw in body_md.split('\n'):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if re.match(r'^[-*]\s+', line) or re.match(r'^\d+\.\s+', line):
            continue
        if line.startswith('>'):
            continue
        return line
    return ''


_NON_TERMINAL_ABBREV = frozenset(
    "mr mrs ms mx dr prof fr rev sr jr st ave rd blvd".split()
)


def _ends_in_abbreviation(plain: str, period_idx: int) -> bool:
    start = period_idx
    while start > 0 and plain[start - 1].isalpha():
        start -= 1
    word = plain[start:period_idx]
    if not word:
        return False
    if word.lower() in _NON_TERMINAL_ABBREV:
        return True
    return len(word) == 1 and word.isupper()


def _trim_meta(plain: str, limit: int = META_LIMIT) -> str:
    """Keep a whole sentence when one fits, otherwise stop on a word."""
    if len(plain) <= limit:
        return plain
    best = -1
    for match in re.finditer(r'[.!?]', plain):
        end = match.end()
        if end > limit:
            break
        if match.group() == '.' and match.start() > 0 and plain[match.start() - 1].isdigit():
            continue
        if match.group() == '.' and _ends_in_abbreviation(plain, match.start()):
            continue
        if end < len(plain) and plain[end] not in ' \t':
            continue
        best = end
    if best != -1:
        return plain[:best].rstrip()
    cut = plain[:limit].rsplit(' ', 1)[0]
    return cut.rstrip('.,;:') + '...'


def _make_meta_description(body_md: str) -> str:
    """The first paragraph only, never the paragraph after it."""
    line = _first_prose_line(body_md)
    if not line:
        return ''
    return _trim_meta(_plain_inline(line))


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


def _slug_from_live_url(url: str) -> str:
    path = urlparse(url or '').path
    match = re.search(r'/blog/([^/?#]+)', path)
    return match.group(1) if match else ''


def _entry_span(source: str, slug: str) -> Optional[Tuple[int, int]]:
    """Byte span of the dict whose slug field is exactly this slug."""
    needle = '"slug": ' + json.dumps(slug)
    idx = source.find(needle)
    if idx == -1:
        return None
    start = source.rfind('\n    {', 0, idx)
    if start == -1:
        return None
    end = source.find('\n    },\n', idx)
    if end == -1:
        return None
    return start + 1, end + len('\n    },\n')


def _existing_entry_date(source: str, slug: str) -> Optional[str]:
    span = _entry_span(source, slug)
    if not span:
        return None
    window = source[span[0]:span[1]]
    match = re.search(r'"date": "(\d{4}-\d{2}-\d{2})"', window)
    return match.group(1) if match else None


def _replace_entry(source: str, entry: Dict) -> str:
    span = _entry_span(source, entry['slug'])
    if span is None:
        raise ValueError(
            f"Slug '{entry['slug']}' is not in blog_posts.py, so nothing was rewritten."
        )
    start, end = span
    return source[:start] + _entry_source(entry) + source[end:]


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


def republish_post(page_id: str, notion: Optional[NotionClient] = None, db=None,
                    execute: bool = False) -> Dict:
    """Rebuild a post that is already Published, from its Notion page.

    Dry run unless execute is true. A dry run reads the page and returns
    the entry it would write. It does not touch GitHub, the overlay, or
    Notion. The public address and the original date stay put.
    """
    from database import Database
    notion = notion or NotionClient()
    db = db or Database()
    row, content_md = _load_row(notion, page_id)
    status = (row['properties'].get('Status') or '').strip()
    if status.lower() != 'published':
        return {
            'status': 'error',
            'error': f"Status is '{status}', not Published. This only refreshes a post that is already live.",
        }

    today = datetime.now(DASHBOARD_TZ).strftime('%Y-%m-%d')
    try:
        entry = build_post_entry(row['title'], content_md, today)
    except Exception as e:
        return {'status': 'error', 'error': str(e)}

    live_slug = _slug_from_live_url(row['properties'].get('Live URL') or '')
    if live_slug:
        entry['slug'] = live_slug
    live_url = f"https://dailynest.io/blog/{entry['slug']}"
    preview = {
        'status': 'dry_run',
        'execute': False,
        'title': entry['title'],
        'slug': entry['slug'],
        'meta_description': entry['meta_description'],
        'content': entry['content'],
        'live_url': live_url,
        'page_id': page_id,
        'row_title': row['title'],
    }
    if not execute:
        return preview

    if not github_token_configured():
        return {
            'status': 'error',
            'error': (
                "GITHUB_TOKEN is not set on the web service. "
                "Nothing was written."
            ),
            'github_token_set': False,
        }

    try:
        source, sha = _github_get_blog_posts_file()
    except Exception as e:
        return {'status': 'error', 'error': f"Could not read blog_posts.py from GitHub: {e}"}

    kept_date = _existing_entry_date(source, entry['slug'])
    if not kept_date:
        return {
            'status': 'error',
            'error': (
                f"Slug '{entry['slug']}' is not in blog_posts.py, so nothing was rewritten."
            ),
        }
    entry['date'] = kept_date

    try:
        new_source = _replace_entry(source, entry)
    except Exception as e:
        return {'status': 'error', 'error': str(e)}

    if new_source.count(json.dumps(entry['slug'])) != source.count(json.dumps(entry['slug'])):
        return {
            'status': 'error',
            'error': f"Refusing to rewrite '{entry['slug']}': the slug count would change.",
        }

    try:
        commit = _github_put_blog_posts_file(
            new_source, sha,
            f"Republish blog post: {entry['title']}\n\n"
            f"Refreshed from the Notion page (row: {row['title']}).",
        )
    except Exception as e:
        return {'status': 'error', 'error': f"GitHub commit failed: {e}"}

    overlay = None
    try:
        from blog_live import save_overlay_entry
        overlay = save_overlay_entry(entry)
    except Exception as e:
        print(f"[blog_publisher] Overlay write failed after republish commit: {e}")
        overlay = {'error': str(e)}

    overlay_ok = bool(overlay) and not overlay.get('error')
    try:
        db.insert_draft_event(
            blog_page_id=page_id,
            blog_title=entry['title'],
            event_type='republished',
            notes=f"slug={entry['slug']} commit={commit.get('commit_sha')} overlay={overlay_ok}",
        )
    except Exception as e:
        print(f"[blog_publisher] republish event log failed: {e}")

    if overlay_ok:
        note = (
            'Saved on main. A post already on the site shows the new words '
            'on the next ship. Nothing was mailed.'
        )
    else:
        note = (
            'Saved on main, but the spare copy did not save. A post already '
            'on the site shows the new words on the next ship. Nothing was mailed.'
        )
    return {
        'status': 'committed' if overlay_ok else 'committed_overlay_failed',
        'execute': True,
        'title': entry['title'],
        'slug': entry['slug'],
        'date': entry['date'],
        'meta_description': entry['meta_description'],
        'commit_sha': commit.get('commit_sha'),
        'commit_url': commit.get('commit_url'),
        'live_url': live_url,
        'overlay': overlay,
        'note': note,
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
