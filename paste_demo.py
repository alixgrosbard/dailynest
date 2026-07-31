"""The pre-auth paste demo behind /try.

A woman lands from an ad, pastes the raw text of a school email, and sees
her own email parsed into real digest rows. No account, no OAuth, nothing
asked for until after she has a finished result.

Two things make this different from every other parse path:

1. It is UNAUTHENTICATED and it spends Anthropic tokens, so the abuse
   surface is the design constraint, not an afterthought. Input length is
   capped, parses are rate-limited per IP and globally per process, and
   every call is logged under its own caller tag ('paste_demo') so the
   spend is sliceable against the rest of the bill.
2. There is no user. No user_id, no db, no registered kids, and nothing
   is persisted — the pasted text lives for the length of one request.

Extraction reuses the EXISTING user-submitted path
(ClaudeParser._parse_user_submitted_batch, the dedicated prompt behind
SMS_DEDICATED_EXTRACTION_PROMPT). Pasted text is the same shape of
problem as a texted photo or a save@ forward: she deliberately submitted
it, so the job is to extract, not to decide whether to skip.

After extraction, the result runs through the SAME post-extraction
pipeline production runs (ClaudeParser.run_post_extraction_pipeline) —
one pipeline, no mirror. The demo's promise is "this is what your digest
would show", and raw extraction is not that: the founder pasted a real
phase-in email ("Your child is in GROUP A") and got BOTH groups back,
while production's group scoping would have hidden the Group-B-only
rows. The pipeline runs in a no-user mode (db=None, user_id=None, no
registered kids — every user-dependent pass skips itself) and with
INBOX semantics (user_submitted=False), because the digest being
demonstrated is the inbox path. Rows the pipeline hides land in the
_hidden_* sidecars, which build_rows never reads — in the real product
they'd sit in the recoverable Hidden footer.

QUALITY FLOOR. A thin answer is worse than none — it proves we do not
know her family. If nothing dated and future survives normalization, the
caller shows the floor message instead of a near-empty digest.
"""

import os
import threading
import time
from collections import deque
from datetime import datetime, timedelta


# ---------------------------------------------------------------- limits

# Long enough for a wordy PTA newsletter, short enough that one paste
# cannot cost a meaningful amount of money.
MAX_INPUT_CHARS = 20000
MIN_INPUT_CHARS = 20

# Per-IP parses allowed in any rolling hour.
IP_PARSES_PER_HOUR = 5
# Global backstop for this process, in case a single actor spreads across
# addresses. Single web worker, so in-process counting is the whole fleet.
GLOBAL_PARSES_PER_HOUR = 200
RATE_WINDOW_SECONDS = 3600

# Never render more than this many rows — the demo is a taste, not the
# product, and a wall of rows reads as noise on a phone.
MAX_ROWS = 8

FLOOR_MESSAGE = ("There's nothing dated in this one. Try a different email "
                 "- one with a date, a deadline, or a sign-up in it.")

# Caller tag for claude_usage, so demo spend slices apart from real parses.
USAGE_CALLER = 'paste_demo'


def paste_demo_enabled() -> bool:
    """Fleet flag for /try. Default OFF; read at call time so a Render env
    flip takes effect without a redeploy. Same idiom as
    referral_codes.referral_flow_enabled."""
    v = (os.environ.get('PASTE_DEMO_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def preview_requested(args) -> bool:
    """?preview=1 forces the page on for the founder while the fleet flag
    is off. This is deliberately NOT a secret: the page is a demo, the only
    thing it protects is the launch date, and the rate limits apply to
    preview traffic exactly as they apply to everyone else."""
    try:
        v = (args.get('preview') or '').strip().lower()
    except Exception:
        return False
    return v in ('1', 'true', 'yes', 'on')


def demo_available(args) -> bool:
    return paste_demo_enabled() or preview_requested(args)


# ------------------------------------------------------------ rate limit

_LOCK = threading.Lock()
_IP_HITS = {}          # ip -> deque[timestamp]
_GLOBAL_HITS = deque()  # timestamps


def _prune(dq, cutoff):
    while dq and dq[0] < cutoff:
        dq.popleft()


def reserve_parse(ip, now=None):
    """Claim one parse slot for `ip`. Returns (ok, reason).

    reason is 'ip' or 'global' on refusal. Records the hit ONLY when
    granted, so a refused request doesn't deepen its own hole. Fails
    CLOSED: an unusable client address counts against a shared bucket
    rather than being waved through.
    """
    now = time.time() if now is None else now
    cutoff = now - RATE_WINDOW_SECONDS
    key = (ip or '').strip() or 'unknown'
    with _LOCK:
        _prune(_GLOBAL_HITS, cutoff)
        if len(_GLOBAL_HITS) >= GLOBAL_PARSES_PER_HOUR:
            return False, 'global'
        hits = _IP_HITS.setdefault(key, deque())
        _prune(hits, cutoff)
        if len(hits) >= IP_PARSES_PER_HOUR:
            return False, 'ip'
        hits.append(now)
        _GLOBAL_HITS.append(now)
        # Keep the map from growing without bound across a long uptime.
        if len(_IP_HITS) > 5000:
            for k in [k for k, v in _IP_HITS.items() if not v]:
                _IP_HITS.pop(k, None)
        return True, ''


def reset_rate_limits():
    """TEST SEAM. Production never calls this."""
    with _LOCK:
        _IP_HITS.clear()
        _GLOBAL_HITS.clear()


def client_ip(request) -> str:
    """First hop of X-Forwarded-For (Render sits behind a proxy, so
    remote_addr is the proxy for every visitor), falling back to
    remote_addr."""
    try:
        fwd = (request.headers.get('X-Forwarded-For') or '').strip()
        if fwd:
            return fwd.split(',')[0].strip()
        return (request.remote_addr or '').strip()
    except Exception:
        return ''


# ---------------------------------------------------------------- input

def validate_input(text):
    """(cleaned_text, error_message). error_message is '' when usable."""
    cleaned = (text or '').strip()
    if len(cleaned) < MIN_INPUT_CHARS:
        return '', ("Paste a bit more - the whole email works best, "
                    "headers and all.")
    if len(cleaned) > MAX_INPUT_CHARS:
        return '', (f"That's longer than we can read here "
                    f"({len(cleaned):,} characters, limit "
                    f"{MAX_INPUT_CHARS:,}). Paste one email instead of a "
                    f"whole thread.")
    return cleaned, ''


def source_label(text) -> str:
    """A short name for what she pasted, so the result reads as HERS.

    Deliberately conservative: the first non-empty line, only when it
    looks like a name or subject rather than prose. Returns '' when
    unsure — a wrong label is worse than no label.
    """
    for raw in (text or '').split('\n'):
        line = raw.strip().strip('*#').strip()
        if not line:
            continue
        for prefix in ('subject:', 'subj:', 'fwd:', 'fw:', 're:'):
            if line.lower().startswith(prefix):
                line = line[len(prefix):].strip()
        if not line or len(line) > 60 or len(line.split()) > 9:
            return ''
        # A line that is only a date, a time, or an address is not a name.
        if any(c in line for c in ('@', 'http')):
            return ''
        return line
    return ''


# -------------------------------------------------------------- parsing

def _build_parser():
    """A ClaudeParser configured exactly as the user-submitted path builds
    one, minus the user: no db, no user_id, no registered kids. Everything
    the dedicated prompt needs is the text itself."""
    from main import load_config
    from claude_parser import ClaudeParser

    config = load_config()
    parser = ClaudeParser(
        model=config.get('claude', {}).get('model', 'claude-sonnet-4-6'),
        known_children=[], user_id=None, db=None,
        timezone='America/New_York', user_submitted=True)
    # Distinct usage tag so /admin spend reporting can separate demo
    # traffic from paying-customer parses.
    parser._usage_caller = USAGE_CALLER
    return parser


def _stamp_source_fields(parsed, email):
    """Mirror the source-stamping parse_emails' merge loop does for a
    single-email batch. run_post_extraction_pipeline requires items to
    carry gmail_id/source_sender (group scoping keys hides by gmail_id;
    routing reads source_sender), and _parse_user_submitted_batch does
    not stamp them."""
    for key in ('events', 'action_items', 'schedule_changes',
                'items_to_bring'):
        for item in (parsed or {}).get(key) or []:
            if not isinstance(item, dict):
                continue
            item.setdefault('gmail_id', email.get('id', ''))
            item.setdefault('source_sender', email.get('sender', ''))
            item.setdefault('source_subject_full', email.get('subject', ''))
            item.setdefault('thread_id', '')
    return parsed


def _run_production_pipeline(parser, parsed, email):
    """Run the post-extraction pipeline production runs, in no-user mode.

    Two deliberate choices:
      - INBOX semantics (user_submitted=False for the pipeline only): the
        demo's promise is "this is what your digest would show", and the
        digest is the inbox path. The dedicated user-submitted prompt
        stays in charge of EXTRACTION; but the pipeline's user_submitted
        exemptions (group scoping's "a deliberate forward is never
        filtered", the camp narrowing) would misrepresent the product
        here — the founder's phase-in paste showed BOTH groups while
        production would have scoped to Group A.
      - Fail-open to the raw extraction: a pipeline error degrades the
        demo to pre-pipeline behavior, never to a 500 or a false floor.

    db=None / user_id=None / known_children=[] are handled inside the
    pipeline — every user-dependent pass guards on db/user and skips.
    A parser without the method (test fakes that only stub extraction)
    passes through untouched.
    """
    pipeline = getattr(parser, 'run_post_extraction_pipeline', None)
    if pipeline is None:
        return parsed
    try:
        parser.user_submitted = False
        return pipeline(parsed, [email]) or parsed
    except Exception as e:                                   # noqa: BLE001
        print(f"[paste-demo] pipeline failed open, showing raw "
              f"extraction: {type(e).__name__}: {e}")
        return parsed


def parse_pasted_text(text, parser_factory=None):
    """Extract with the dedicated user-submitted prompt, then run the
    production post-extraction pipeline over the result.

    parser_factory is the injectable seam the offline tests use; nothing
    in production passes it. Returns the parsed dict, or {} when the
    call failed — the caller treats {} as the quality floor, so an
    Anthropic outage shows "try a different email" rather than a stack
    trace.
    """
    email = {
        'id': 'paste-demo',
        'gmail_id': 'paste-demo',
        'subject': 'Pasted email',
        'body': text,
        'sender': 'paste-demo',
        'source_sender': 'paste-demo',
    }
    try:
        parser = (parser_factory or _build_parser)()
        parsed = parser._parse_user_submitted_batch([email]) or {}
    except Exception as e:                                   # noqa: BLE001
        print(f"[paste-demo] parse failed: {type(e).__name__}: {e}")
        return {}
    _stamp_source_fields(parsed, email)
    return _run_production_pipeline(parser, parsed, email)


# ------------------------------------------------------------- rendering

_KIND_LABELS = {
    'event': 'Event',
    'action': 'To do',
    'change': 'Schedule change',
    'bring': 'Bring',
}


def _date_label(iso, today_iso):
    """The small uppercase eyebrow above a row. Matches the digest's
    vocabulary (digest_sender._v2_date_eyebrow renders the same shape)."""
    try:
        d = datetime.strptime(iso[:10], '%Y-%m-%d').date()
        today = datetime.strptime(today_iso[:10], '%Y-%m-%d').date()
    except Exception:
        return ''
    if d == today:
        return 'Today'
    if d == today + timedelta(days=1):
        return 'Tomorrow'
    return d.strftime('%a, %b %-d')


def _pill_colors(kid, order):
    """Stable per-kid pill colors from the digest palette. Family/unknown
    gets the neutral household pill, same as a real digest row."""
    try:
        from digest_sender import KID_PILL_PALETTE, KID_PILL_FAMILY
    except Exception:                                        # noqa: BLE001
        return {'bg': '#DCE7FB', 'fg': '#3565C7'}
    name = (kid or '').strip().lower()
    if not name or name in ('family', 'unknown', 'both'):
        return dict(KID_PILL_FAMILY)
    if name not in order:
        order[name] = len(order)
    return dict(KID_PILL_PALETTE[order[name] % len(KID_PILL_PALETTE)])


_FIELDS = (
    ('events', 'event', 'title', 'date'),
    ('action_items', 'action', 'task', 'deadline'),
    ('schedule_changes', 'change', 'change', 'date'),
    ('items_to_bring', 'bring', 'item', 'date_needed'),
)


def build_rows(parsed, today_iso=None):
    """Normalize the parser's four lists into digest rows.

    Drops anything undated or already past — those are exactly the thin
    rows the quality floor exists to prevent. Sorted by date, capped at
    MAX_ROWS.
    """
    if today_iso is None:
        from time_utils import today_iso as _today
        today_iso = _today('America/New_York')
    rows = []
    order = {}
    for key, kind, title_field, date_field in _FIELDS:
        for item in (parsed or {}).get(key) or []:
            if not isinstance(item, dict):
                continue
            title = str(item.get(title_field) or '').strip()
            iso = str(item.get(date_field) or '')[:10]
            if len(title) < 3 or len(iso) != 10:
                continue
            if iso < today_iso:
                continue
            label = _date_label(iso, today_iso)
            if not label:
                continue
            kid = str(item.get('child') or '').strip() or 'Family'
            rows.append({
                'kind': kind,
                'kind_label': _KIND_LABELS[kind],
                'title': title,
                'date_iso': iso,
                'date_label': label,
                'kid': kid if kid.lower() not in ('unknown', 'both')
                       else 'Family',
                'colors': _pill_colors(kid, order),
            })
    rows.sort(key=lambda r: (r['date_iso'], r['kind']))
    return rows[:MAX_ROWS]


def run_demo(text, parser_factory=None, today_iso=None):
    """Full request body: validate, parse, normalize, apply the floor.

    Returns a JSON-ready dict. `ok` False with `message` set is always
    something safe to show her verbatim.
    """
    cleaned, err = validate_input(text)
    if err:
        return {'ok': False, 'reason': 'input', 'message': err}
    parsed = parse_pasted_text(cleaned, parser_factory=parser_factory)
    rows = build_rows(parsed, today_iso=today_iso)
    if not rows:
        return {'ok': True, 'floor': True, 'rows': [],
                'message': FLOOR_MESSAGE}
    return {'ok': True, 'floor': False, 'rows': rows,
            'source_label': source_label(cleaned),
            'count': len(rows)}
