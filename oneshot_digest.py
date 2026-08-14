"""One-shot digest experiment (2026-08-14).

The founder's quality bar, verbatim: "someone going into Claude, asking it to
review their Gmail account and telling them what is important about their
kids. Claude would spit out something beautiful and accurate. That is the
quality we need every single day."

This module is the honest prototype of that: ONE Claude call over the user's
raw email window that produces the whole briefing, plus a comparison harness
against what the current multi-module pipeline stored for the same window.
The prompt is deliberately SHORT (~60 lines of rules vs the pipeline's
~9,500-line extraction prompt) — the brevity IS the experiment.

Admin-only. Zero customer-facing surface, no scheduler wiring, no DB writes.
Entry point: GET /admin/oneshot-preview (web_server.py). See
docs/ONESHOT_DIGEST_EXPERIMENT.md for how to run it and what "wins" mean.

NOTE: the Anthropic API is hard-capped as of 2026-08-14 (every call fails
until the founder raises the spend limit), so run_oneshot accepts an injected
`client` and injected `emails` for offline testing; the live path activates
unchanged once the cap is raised.
"""

import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

# Keep the most recent N emails when the window is bigger than one call can
# reasonably carry. ~120 emails x ~2500 chars of body is ~75k tokens of
# input — comfortably inside the model's context, generous enough that a
# normal week is never truncated.
MAX_EMAILS = 120
MAX_BODY_CHARS = 2500
MAX_OUTPUT_TOKENS = 8000

VALID_URGENCIES = ('low', 'medium', 'high')


# --------------------------------------------------------------------------
# Body trimming
# --------------------------------------------------------------------------

def _strip_quoted_tail(body: str) -> str:
    """Cut quoted reply history so only the message's new content rides in.

    Prefers the battle-tested ClaudeParser._strip_quoted_reply (same marker
    definitions the pipeline uses); falls back to a simple local heuristic if
    that import is unavailable. Fail-open: returns the input on any error.
    """
    if not body:
        return body or ''
    try:
        from claude_parser import ClaudeParser
        return ClaudeParser._strip_quoted_reply(body)
    except Exception:
        pass
    try:
        cut = len(body)
        for rx in (re.compile(r'(?im)^[ \t]*On\b.{1,200}?\bwrote:[ \t]*$'),
                   re.compile(r'(?im)^[ \t]*-{2,}[ \t]*Original Message[ \t]*-{2,}')):
            m = rx.search(body)
            if m and m.start() < cut:
                cut = m.start()
        s = body[:cut]
        lines = s.split('\n')
        while lines and not lines[-1].strip():
            lines.pop()
        while lines and lines[-1].lstrip().startswith('>'):
            lines.pop()
        return '\n'.join(lines)
    except Exception:
        return body


def trim_body(body: str, max_chars: int = MAX_BODY_CHARS) -> str:
    """Trim one email body for the one-shot prompt: strip the quoted-reply
    tail, drop base64/tracking-URL noise, collapse whitespace, cap length."""
    text = _strip_quoted_tail(body or '')
    try:
        # Long unbroken tokens are base64 blobs / tracking strings — never prose.
        text = re.sub(r'\S{200,}', ' ', text)
        # Very long URLs carry no meaning for the model; keep a marker.
        text = re.sub(r'https?://\S{80,}', '[link]', text)
        # Collapse whitespace runs but keep paragraph structure readable.
        text = re.sub(r'[ \t]+', ' ', text)
        text = re.sub(r'\n{3,}', '\n\n', text)
        text = text.strip()
    except Exception:
        text = (text or '').strip()
    if len(text) > max_chars:
        text = text[:max_chars] + ' [truncated]'
    return text


# --------------------------------------------------------------------------
# Prompt
# --------------------------------------------------------------------------

def _child_line(child: dict) -> str:
    """One compact roster line per kid: name, nicknames, school, grade,
    camp/programs, activities."""
    parts = [child.get('name') or '?']
    nicknames = child.get('nicknames') or []
    if isinstance(nicknames, str):
        nicknames = [nicknames]
    if nicknames:
        parts.append(f"(also called: {', '.join(str(n) for n in nicknames)})")
    if child.get('grade'):
        parts.append(f"grade: {child['grade']}")
    if child.get('school'):
        parts.append(f"school: {child['school']}")
    if child.get('class_name'):
        parts.append(f"class: {child['class_name']}")
    if child.get('camp'):
        parts.append(f"camp/programs: {child['camp']}")
    programs = child.get('programs') or []
    if programs and not child.get('camp'):
        names = []
        for p in programs:
            if isinstance(p, dict):
                names.append(p.get('name') or '')
            else:
                names.append(str(p))
        names = [n for n in names if n]
        if names:
            parts.append(f"programs: {', '.join(names)}")
    activities = child.get('activities') or []
    if isinstance(activities, str):
        activities = [activities]
    if activities:
        parts.append(f"activities: {', '.join(str(a) for a in activities)}")
    return '- ' + ' — '.join(parts)


def build_oneshot_prompt(user_profile, children, emails, today_iso) -> str:
    """The whole experiment in one string: a short, human-sized brief.

    Rule block deliberately stays under ~60 lines — if this can't match the
    pipeline without growing back into a rule swamp, that's the finding.
    """
    user_profile = user_profile or {}
    parent_name = (user_profile.get('display_name') or '').strip().split()
    parent_first = parent_name[0] if parent_name else 'the parent'

    kid_lines = [_child_line(c) for c in (children or []) if c.get('name')]
    kid_names = [c.get('name') for c in (children or []) if c.get('name')]
    kids_block = '\n'.join(kid_lines) if kid_lines else '- (no kids registered)'

    email_blocks = []
    for i, em in enumerate(emails or [], 1):
        email_blocks.append(
            f"--- EMAIL {i} ---\n"
            f"From: {em.get('sender', '')}\n"
            f"Subject: {em.get('subject', '')}\n"
            f"Date: {em.get('date', '')}\n"
            f"Body:\n{trim_body(em.get('body', ''))}"
        )
    emails_block = '\n\n'.join(email_blocks) if email_blocks else '(no emails)'

    child_values = ', '.join(f"'{n}'" for n in kid_names) or "(none registered)"

    return f"""You are a sharp family chief-of-staff reviewing this parent's inbox. \
Today is {today_iso}. You work for {parent_first}. Kids on file:
{kids_block}

Read every email below and produce the daily briefing a capable human \
assistant would hand this parent: what is coming up for the kids, and what \
the parent needs to do.

Return STRICT JSON, nothing else, exactly this shape:
{{
  "summary": "2-3 warm, concrete sentences about what matters right now",
  "events": [
    {{"title": str, "date": "YYYY-MM-DD or null", "time": "e.g. 3:30 PM or ''",
      "child": str, "location": str, "source_subject": str}}
  ],
  "action_items": [
    {{"task": str, "deadline": "YYYY-MM-DD or null", "child": str,
      "urgency": "low|medium|high", "source_subject": str}}
  ]
}}

Rules:
1. Only include things a parent of THESE kids would actually act on:
   kid events, deadlines, RSVPs, permission slips, payments for enrolled
   programs, schedule changes, things to bring, kid medical appointments.
2. Never invent dates. If an email gives no date, use null — do not guess.
3. "child" must be one of the registered names ({child_values}),
   'Family' (applies to the whole household), or 'Unknown'. Never guess a
   kid from weak evidence; prefer 'Unknown' over a wrong name.
4. Ignore marketing, promotions, newsletters with nothing actionable,
   receipts/order confirmations, social-media notifications, and adult or
   civic content (elections, town councils, galas, fundraising asks) unless
   a specific kid is directly involved.
5. Write titles the way a capable human assistant would: specific and
   complete ("Soccer team photo day — wear uniform"), never a bare subject
   line, never 'Fwd:'/'Re:' prefixes, no trailing dates in titles.
6. Deduplicate: one entry per real-world event or task, even if several
   emails mention it. Prefer the most recent, most complete version.
7. An event with an associated to-do (RSVP, sign, pay) appears in BOTH
   lists: once as the event, once as the action item.
8. Past events (before {today_iso}) only matter if there is still something
   to do; otherwise leave them out.
9. "source_subject" is the subject line of the email each item came from.

EMAILS ({len(email_blocks)} total, most recent window):

{emails_block}"""


# --------------------------------------------------------------------------
# JSON extraction (same approach as digest_spotcheck._extract_json)
# --------------------------------------------------------------------------

def _extract_json(text):
    """Pull the JSON object out of a model reply, tolerating ```json fences
    and leading/trailing prose. Raises on no parseable object. Mirrors
    digest_spotcheck._extract_json (kept local so this module imports light)."""
    t = (text or '').strip()
    if t.startswith('```'):
        t = re.sub(r'^```[a-zA-Z]*\n?', '', t)
        t = re.sub(r'\n?```$', '', t).strip()
    try:
        return json.loads(t)
    except Exception:
        m = re.search(r'\{.*\}', t, re.DOTALL)
        if not m:
            raise
        return json.loads(m.group(0))


# --------------------------------------------------------------------------
# Normalization into the pipeline's parsed_data shape
# --------------------------------------------------------------------------

def _normalize_date(value):
    """ISO YYYY-MM-DD or None. Never invents — anything unparseable is None."""
    if not value:
        return None
    s = str(value).strip()
    if re.match(r'^\d{4}-\d{2}-\d{2}$', s):
        try:
            datetime.strptime(s, '%Y-%m-%d')
            return s
        except ValueError:
            return None
    for fmt in ('%Y-%m-%dT%H:%M:%S', '%Y/%m/%d', '%m/%d/%Y', '%B %d, %Y', '%b %d, %Y'):
        try:
            return datetime.strptime(s[:19] if 'T' in s else s, fmt).strftime('%Y-%m-%d')
        except ValueError:
            continue
    return None


def _normalize_child(value, children):
    """Clamp the model's child value to a registered name, 'Family', or
    'Unknown'. Nickname matches resolve to the registered name."""
    s = (str(value or '')).strip()
    if not s:
        return 'Unknown'
    low = s.lower()
    if low in ('family', 'both', 'all', 'everyone', 'household'):
        return 'Family'
    if low == 'unknown':
        return 'Unknown'
    for c in (children or []):
        name = (c.get('name') or '').strip()
        if name and low == name.lower():
            return name
        nicknames = c.get('nicknames') or []
        if isinstance(nicknames, str):
            nicknames = [nicknames]
        for n in nicknames:
            if str(n).strip().lower() == low:
                return name
    return 'Unknown'


def _normalize_parsed(data, children):
    """Shape the model's JSON into parsed_data EXACTLY as the pipeline emits
    it (keys: summary, events, action_items, schedule_changes, items_to_bring,
    coming_up) so the existing renderer can render it unchanged."""
    events = []
    for e in (data.get('events') or []):
        if not isinstance(e, dict):
            continue
        title = (str(e.get('title') or '')).strip()
        if not title:
            continue
        events.append({
            'title': title,
            'date': _normalize_date(e.get('date')),
            'time': (str(e.get('time') or '')).strip(),
            'child': _normalize_child(e.get('child'), children),
            'location': (str(e.get('location') or '')).strip(),
            'description': (str(e.get('description') or '')).strip(),
            'source_subject': (str(e.get('source_subject') or '')).strip(),
        })

    action_items = []
    for a in (data.get('action_items') or []):
        if not isinstance(a, dict):
            continue
        task = (str(a.get('task') or a.get('title') or '')).strip()
        if not task:
            continue
        urgency = (str(a.get('urgency') or '')).strip().lower()
        if urgency not in VALID_URGENCIES:
            urgency = 'medium'
        action_items.append({
            'task': task,
            'deadline': _normalize_date(a.get('deadline')),
            'child': _normalize_child(a.get('child'), children),
            'urgency': urgency,
            'source_subject': (str(a.get('source_subject') or '')).strip(),
        })

    return {
        'summary': (str(data.get('summary') or '')).strip(),
        'events': events,
        'action_items': action_items,
        'schedule_changes': [],
        'items_to_bring': [],
        'coming_up': [],
    }


# --------------------------------------------------------------------------
# Gmail fetch (same plumbing the pipeline uses: token_manager + gmail_client)
# --------------------------------------------------------------------------

def _config_model():
    """Model from config.yaml claude.model — same source main.py reads."""
    try:
        import yaml
        config_path = Path(__file__).parent / 'config.yaml'
        with open(config_path) as f:
            cfg = yaml.safe_load(f) or {}
        return (cfg.get('claude') or {}).get('model') or 'claude-sonnet-4-6'
    except Exception:
        return 'claude-sonnet-4-6'


def _fetch_window_emails(user_id, days, cap=MAX_EMAILS):
    """Fetch the raw email window the way the pipeline does (token_manager
    credentials -> GmailClient), but WITHOUT the scanner's classification —
    the whole point is that the one Claude call decides what matters.

    Keeps the most recent `cap` messages (Gmail lists newest-first). Skips
    DailyNest's own digests to avoid a feedback loop. Raises on auth/API
    failure; run_oneshot converts that into an {'error': ...} result.
    """
    from auth import get_user_credentials
    from gmail_client import GmailClient

    creds = get_user_credentials(user_id)
    if not creds:
        raise ValueError(f'Could not load OAuth credentials for user {user_id}. '
                         f'Please re-authenticate.')
    gmail = GmailClient(credentials=creds)

    after_ts = int((datetime.now() - timedelta(days=days)).timestamp())
    try:
        # Reuse the scanner's query (skips the Social tab, keeps the
        # school-platform carve-outs) so the window matches the pipeline's.
        from smart_scanner import SmartScanner
        query = SmartScanner._build_scan_query(after_ts)
    except Exception:
        query = f'after:{after_ts} -category:social'

    ids = []
    page_token = None
    while len(ids) < cap:
        resp = gmail.service.users().messages().list(
            userId='me', q=query, maxResults=min(200, cap - len(ids)),
            pageToken=page_token,
        ).execute()
        ids.extend(m['id'] for m in (resp.get('messages') or []))
        page_token = resp.get('nextPageToken')
        if not page_token:
            break
    ids = ids[:cap]  # newest-first; keep the most recent slice

    emails = []
    for mid in ids:
        details = gmail._get_email_details(mid)
        if not details:
            continue
        sender = (details.get('sender') or '').lower()
        if 'dailynest' in sender:
            continue
        emails.append({
            'sender': details.get('sender', ''),
            'subject': details.get('subject', ''),
            'date': details.get('date', ''),
            'body': details.get('body', ''),
        })
    return emails


# --------------------------------------------------------------------------
# The one call
# --------------------------------------------------------------------------

def run_oneshot(db, user_id, days=7, model=None, client=None, emails=None):
    """One Claude call over the user's email window -> parsed_data dict
    shaped exactly like the pipeline's, or {'error': ...} on any failure.

    `client` and `emails` are injectable for offline testing (the Anthropic
    API is hard-capped as of 2026-08-14); production callers pass neither.
    Never raises.
    """
    try:
        user = db.get_user(user_id)
        if not user:
            return {'error': f'user {user_id} not found'}
        children = [c for c in (db.get_user_children(user_id) or [])
                    if c.get('name')]

        if emails is None:
            emails = _fetch_window_emails(user_id, days)
        if len(emails) > MAX_EMAILS:
            emails = emails[:MAX_EMAILS]

        if not emails:
            return {
                'summary': '', 'events': [], 'action_items': [],
                'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
                '_email_count': 0, '_model': model or _config_model(),
            }

        today_iso = datetime.now().strftime('%Y-%m-%d')
        prompt = build_oneshot_prompt(user, children, emails, today_iso)
        model = model or _config_model()

        if client is None:
            import anthropic
            client = anthropic.Anthropic(timeout=180.0)  # ANTHROPIC_API_KEY env var

        resp = client.messages.create(
            model=model,
            max_tokens=MAX_OUTPUT_TOKENS,
            temperature=0,
            messages=[{'role': 'user', 'content': prompt}],
        )
        text = resp.content[0].text
        data = _extract_json(text)
        if not isinstance(data, dict):
            return {'error': 'model returned JSON that is not an object'}

        parsed = _normalize_parsed(data, children)
        parsed['_email_count'] = len(emails)
        parsed['_model'] = model
        try:
            usage = getattr(resp, 'usage', None)
            parsed['_usage'] = {
                'input_tokens': int(getattr(usage, 'input_tokens', 0) or 0),
                'output_tokens': int(getattr(usage, 'output_tokens', 0) or 0),
            }
        except Exception:
            pass
        return parsed
    except Exception as e:
        return {'error': f'{type(e).__name__}: {e}'}


# --------------------------------------------------------------------------
# Comparison harness
# --------------------------------------------------------------------------

def _tokens(title):
    return set(re.findall(r'[a-z0-9]+', (title or '').lower()))


def _titles_match(a, b, threshold=0.6):
    """Fuzzy title match: lowercase token-set overlap (intersection over the
    smaller set) >= threshold."""
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    return len(ta & tb) / min(len(ta), len(tb)) >= threshold


def _match_lists(oneshot_titles, pipeline_titles):
    """Greedy one-to-one fuzzy matching between two title lists."""
    both = []
    remaining = list(pipeline_titles)
    only_oneshot = []
    for t in oneshot_titles:
        hit = next((p for p in remaining if _titles_match(t, p)), None)
        if hit is not None:
            both.append({'oneshot': t, 'pipeline': hit})
            remaining.remove(hit)
        else:
            only_oneshot.append(t)
    return both, only_oneshot, remaining


def compare(oneshot_parsed, pipeline_parsed):
    """Human-eyeball comparison: counts per list, titles only in one-shot,
    only in pipeline, and in both (fuzzy token-set overlap >= 0.6)."""
    result = {'counts': {}, 'events': {}, 'action_items': {}}

    for key, title_field in (('events', 'title'), ('action_items', 'task')):
        def _titles(parsed):
            out = []
            for it in (parsed.get(key) or []):
                t = (it.get(title_field) or it.get('title') or it.get('task')
                     or '').strip()
                if t:
                    out.append(t)
            return out

        os_titles = _titles(oneshot_parsed or {})
        pl_titles = _titles(pipeline_parsed or {})
        both, only_os, only_pl = _match_lists(os_titles, pl_titles)
        result['counts'][key] = {'oneshot': len(os_titles),
                                 'pipeline': len(pl_titles),
                                 'in_both': len(both)}
        result[key] = {'in_both': both,
                       'only_in_oneshot': only_os,
                       'only_in_pipeline': only_pl}
    return result


def stored_window_parsed(db, user_id, days=7):
    """Cheap pipeline-side comparator: what the CURRENT pipeline actually
    stored (pending_events + action_items) for rows created in the window.
    Not a fresh extraction run — label the comparison accordingly."""
    since = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S')
    events, actions = [], []
    try:
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT title, start_time, child_name FROM pending_events "
                "WHERE user_id = ? AND created_at >= ? "
                "AND dismissed_at IS NULL", (user_id, since))
            for title, start_time, child in cur.fetchall():
                events.append({'title': title or '',
                               'date': (start_time or '')[:10] or None,
                               'child': child or ''})
            cur.execute(
                "SELECT task, deadline, child_name FROM action_items "
                "WHERE user_id = ? AND created_at >= ? "
                "AND dismissed_at IS NULL", (user_id, since))
            for task, deadline, child in cur.fetchall():
                actions.append({'task': task or '',
                                'deadline': (deadline or '')[:10] or None,
                                'child': child or ''})
    except Exception as e:
        print(f'[oneshot] stored-window read failed (non-fatal): {e}')
    return {'summary': '', 'events': events, 'action_items': actions,
            'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}


# --------------------------------------------------------------------------
# Async job wrapper (2026-08-14)
# --------------------------------------------------------------------------
# The web service is ONE gunicorn sync worker. /admin/oneshot-preview used
# to run Gmail fetch + a Claude call + optional v2 render ON that worker.
# Measured live 2026-08-14: the request held the worker for 21-34s (then
# 499s as the browser gave up), /health queued behind it, Render marked
# the instance unhealthy and restarted it. That restart loop is what made
# the site "keep going down" after the overnight deploy storm.
#
# Same shape as activity_routing_bench.start_bench_async (2026-08-08):
# start_oneshot_async returns a run_id immediately; get_oneshot_status
# polls the in-memory result. A second start for the same user while a
# run is in flight reuses that run_id so a refresh-storm does not stack
# Claude calls. Bounded store; lost on process restart (admin-only).
_JOBS = {}
_JOBS_LOCK = threading.Lock()
_JOBS_MAX = 20


def reset_oneshot_jobs():
    """Test helper. Production never calls this."""
    with _JOBS_LOCK:
        _JOBS.clear()


def start_oneshot_async(user_id, days=7, user_email=''):
    """Kick off run_oneshot() in a background thread. Returns (run_id,
    reused). Never blocks on Gmail or Claude. `reused` is True when an
    in-flight job for this user was already running (refresh coalesce)."""
    with _JOBS_LOCK:
        for rid, job in _JOBS.items():
            if (job.get('user_id') == user_id
                    and job.get('status') == 'running'):
                return rid, True
        run_id = uuid.uuid4().hex[:12]
        _JOBS[run_id] = {
            'status': 'running',
            'result': None,
            'started_at': time.time(),
            'user_id': user_id,
            'user_email': user_email or '',
            'days': days,
        }
        if len(_JOBS) > _JOBS_MAX:
            oldest = min(_JOBS, key=lambda k: _JOBS[k]['started_at'])
            if oldest != run_id and _JOBS[oldest].get('status') != 'running':
                del _JOBS[oldest]

    def _run():
        try:
            # Fresh Database() in this thread. Connections are per-call and
            # not shared across threads (see ARCHITECTURE_REVIEW_2026-06-13).
            from database import Database
            result = run_oneshot(Database(), user_id, days=days)
            status = 'done'
        except Exception as e:  # noqa: BLE001
            result = {'error': f'{type(e).__name__}: {e}'}
            status = 'error'
        with _JOBS_LOCK:
            prior = _JOBS.get(run_id) or {}
            _JOBS[run_id] = {
                'status': status,
                'result': result,
                'started_at': prior.get('started_at', time.time()),
                'user_id': prior.get('user_id', user_id),
                'user_email': prior.get('user_email', user_email or ''),
                'days': prior.get('days', days),
            }

    threading.Thread(target=_run, daemon=True,
                     name=f'oneshot-preview-{run_id}').start()
    return run_id, False


def get_oneshot_status(run_id):
    """{'status': 'running'|'done'|'error', 'result': ..., 'elapsed_s': ...,
    'user_id', 'user_email', 'days'} or None if unknown/expired."""
    run_id = (run_id or '').strip()
    if not run_id:
        return None
    with _JOBS_LOCK:
        job = _JOBS.get(run_id)
        if job is None:
            return None
        out = dict(job)
    out['elapsed_s'] = round(time.time() - out.pop('started_at'), 1)
    return out
