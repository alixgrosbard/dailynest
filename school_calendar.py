"""School calendar spine for Digest 2.0 (2026-08-15).

School-scoped shared ICS / published dates / PDF ingest. Founder-only
while SCHOOL_CALENDAR_SPINE is off-by-default. Injects closure kinds
into the 2.0 Remember block so childcare-planning dates show 30 days
out. Gap C (2026-08-15 addendum): PDF ingest reuses link_fetcher —
no second extractor. Email ICS/webcal + one-hop HTML follow
(Ramapo-style "click here") are the coverage path; attached
PDFs are not. When a school has no stored calendar, discover
runs a tight live Gmail search after the census miss (not a
full inbox walk). Gap D: a once-per-user-per-school assurance
line, then silent unless the stored calendar actually changed.
The intro sentence is behind SCHOOL_CALENDAR_ASSURANCE (default
OFF) so spine dates can ship while the "days off" line stays out
of mail.

Sunset: D retires when coverage is universal enough that saying it
is no longer news (revisit at fleet). C does not retire; it is the
ingest surface. The flag itself still widens to friendlies after 2
clean founder weeks, then fleet once the coverage ledger is green.

Stress-test 2026-08-15: ECFS `?ical=1` is public but it is the WordPress
EVENTS calendar (coffee with principals), not the academic closure
calendar. Closures live on the public short calendar page
https://www.ecfs.org/ecfs-short-calendar/. A feed is preferred; a
school with published dates but no academic ICS uses set-dates
(source='web') or PDF ingest (source='pdf'). HTML / login-wall
responses never get parsed.
"""
import json
import os
import re
from datetime import datetime, timedelta, date as date_cls
from urllib.parse import urlparse, urljoin

FOUNDER_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
})

STRUCTURE_KINDS = frozenset({
    'no_school', 'half_day', 'pd_day', 'conference', 'first_last_day',
})
VALID_KINDS = STRUCTURE_KINDS | {'event', 'break'}
VALID_SOURCES = frozenset({
    'email_link', 'web', 'manual', 'user_upload', 'pdf',
})
VALID_STATUS = frozenset({'active', 'needs_user', 'error'})

FETCH_TIMEOUT_SEC = 15
FETCH_MAX_BYTES = 2 * 1024 * 1024
REFRESH_AFTER_DAYS = 6
REMEMBER_HORIZON_DAYS = 60
NOTICE_HORIZON_DAYS = 30

# Published 2026–27 ECFS short calendar (public page, fetched 2026-08-15).
# Used by admin preset=ecfs-2026-27 so tonight's digest has closures even
# though the public ICS is the events feed, not this list.
ECFS_SHORT_CALENDAR_2026_27 = (
    {'date': '2026-09-10', 'title': 'First day of school',
     'kind': 'first_last_day'},
    {'date': '2026-09-21', 'title': 'Yom Kippur - school closed',
     'kind': 'no_school'},
    {'date': '2026-10-12', 'title': "Indigenous Peoples' Day - school closed",
     'kind': 'no_school'},
    {'date': '2026-11-25', 'end_date': '2026-11-29',
     'title': 'Fall Recess - school closed', 'kind': 'no_school'},
    {'date': '2026-12-21', 'end_date': '2027-01-03',
     'title': 'Winter Recess - school closed', 'kind': 'no_school'},
    {'date': '2027-01-18', 'title': 'Martin Luther King Jr. Day - school closed',
     'kind': 'no_school'},
    {'date': '2027-02-15', 'title': "Presidents Day - school closed",
     'kind': 'no_school'},
    {'date': '2027-02-16',
     'title': 'Faculty/Staff professional development - no classes',
     'kind': 'pd_day'},
    {'date': '2027-03-09', 'title': 'Eid al-Fitr - school closed',
     'kind': 'no_school'},
    {'date': '2027-03-15', 'end_date': '2027-03-28',
     'title': 'Spring Recess - school closed', 'kind': 'no_school'},
    {'date': '2027-04-22', 'end_date': '2027-04-23',
     'title': 'Passover - school closed', 'kind': 'no_school'},
    {'date': '2027-05-07',
     'title': "Founder's Day - 12:30pm dismissal (MS/US)",
     'kind': 'half_day'},
    {'date': '2027-05-31', 'title': 'Memorial Day - school closed',
     'kind': 'no_school'},
    {'date': '2027-06-08', 'title': 'Last day of classes',
     'kind': 'first_last_day'},
)

PRESETS = {
    'ecfs-2026-27': {
        'school_key': 'ecfs.org',
        'school_name': 'Ethical Culture Fieldston School',
        'dates': ECFS_SHORT_CALENDAR_2026_27,
    },
}

# Known public ICS URLs (not date presets). Probe these first so the
# automatic path can succeed against a real school, not just ECFS.
# Concierge Google 2026-08-15: page_148.ics is the live public feed;
# calendar_378.ics stays as a fallback.
SCHOOL_ICS_URLS = {
    'horacemann.org': (
        'https://www.horacemann.org/calendar/page_148.ics',
        'https://www.horacemann.org/calendar/calendar_378.ics',
    ),
}

# Published HTML / PDF calendar pages from the agent Google sweep
# (spec (b) — not product automation). Discover follows these the
# same way it follows an email "click here": ICS nested on the page
# wins; otherwise extract dates and park as needs_user.
SCHOOL_CALENDAR_PAGES = {
    'ecfs.org': (
        'https://www.ecfs.org/ecfs-short-calendar/',
        'https://www.ecfs.org/family-portal/calendar/',
    ),
    'dalton.org': (
        'https://www.dalton.org/academic-calendar',
        'https://www.dalton.org/calendar',
    ),
    'brearley.org': (
        'https://www.brearley.org/academic-calendar/',
    ),
    'trinityschoolnyc.org': (
        'https://www.trinityschoolnyc.org/calendar-news-and-media/calendar',
    ),
    'horacemann.org': (
        'https://www.horacemann.org/pagecalpop.cfm?calview=grid&p=148&period=month',
    ),
    'riverdale.edu': (
        'https://www.riverdale.edu/wp-content/uploads/2026/02/2026-27-parent-calendar-REV-050726.pdf',
    ),
}

# Known domains for the coverage sweep. Key = school_key() output.
# Sweep may only use these to probe; it never invents a covered row
# without a successful ICS/PDF parse.
SCHOOL_DOMAINS = {
    'ethical-culture-fieldston-school': 'ecfs.org',
    'the-dalton-school': 'dalton.org',
    'the-brearley-school': 'brearley.org',
    'trinity-school': 'trinityschoolnyc.org',
    'the-spence-school': 'spenceschool.org',
    'the-chapin-school': 'chapin.edu',
    'the-nightingale-bamford-school': 'nightingale.org',
    'collegiate-school': 'collegiateschool.org',
    'riverdale-country-school': 'riverdale.edu',
    'horace-mann-school': 'horacemann.org',
    'saint-ann-s-school': 'saintannsny.org',
    'the-brownstone-school': 'thebrownstoneschool.org',
}

# Live Gmail hunt when census + processed_emails miss a calendar.
# Tight search, not a full inbox walk. Caps are per school / per sweep.
GMAIL_SCRAPE_DAYS = 365
GMAIL_SCRAPE_MAX_MESSAGES = 20
GMAIL_SCRAPE_MAX_USERS = 3
GMAIL_SCRAPE_SWEEP_BUDGET = 80
GMAIL_SCRAPE_QUERY_CAP = 2

_INLINE_ICS_RE = re.compile(
    r'BEGIN:VCALENDAR.*?END:VCALENDAR',
    re.I | re.S,
)

_CALENDAR_DOC_HINT = re.compile(
    r'calendar|school[\s_\-]*year|important[\s_\-]+dates|year[\s_\-]+at[\s_\-]+a[\s_\-]+glance',
    re.I,
)
_CLICK_HERE_RE = re.compile(
    r'click\s+here|tap\s+here|view\s+(it|this|here)|read\s+more|'
    r'see\s+(the\s+)?calendar|subscribe\s+here',
    re.I,
)
_PUBLISHED_CAL_PATH_RE = re.compile(
    r'academic[-_]?calendar|short[-_]?calendar|important[-_]?dates|'
    r'year[-_]?at[-_]?a[-_]?glance|parent[-_]?calendar',
    re.I,
)
_CLOSURE_HINT = re.compile(
    r'school closed|no school|schools closed|'
    r'professional development|first day of (school|classes)|'
    r'last day of (school|classes)|thanksgiving recess|winter recess',
    re.I,
)
_PDF_URL_RE = re.compile(
    r'(https?://[^\s<>"\']+\.pdf(?:\?[^\s<>"\']*)?)',
    re.I,
)
_PDF_HREF_RE = re.compile(
    r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
    re.I | re.S,
)
_PDF_ATTACH_RE = re.compile(
    r'\[([^\]]+\.pdf)\]',
    re.I,
)

_CLASSIFY = (
    ('half_day', (
        'half day', 'half-day', 'early dismissal', 'noon dismissal',
        '12:30 dismissal', '12:30pm dismissal', 'early release',
    )),
    ('pd_day', (
        'professional development', 'staff development',
        'faculty/staff', 'faculty and staff', 'no classes for students',
    )),
    ('conference', (
        'parent-teacher', 'parent teacher', 'conferences', 'conference day',
    )),
    ('first_last_day', (
        'first day of school', 'first day of classes', 'last day of classes',
        'last day of school', 'first day', 'last day',
    )),
    ('no_school', (
        'no school', 'school closed', 'schools closed', 'holiday',
        'recess', 'break', 'closed',
    )),
)


def _truthy(val):
    return (str(val or '').strip().lower() in ('1', 'true', 'yes', 'on'))


def school_calendar_spine_enabled():
    return _truthy(os.environ.get('SCHOOL_CALENDAR_SPINE'))


def school_calendar_assurance_enabled():
    """Gap D intro line ("We've got … calendar. N days off…"). Default
    OFF. Spine can be on (Remember / Coming Up dates still flow) while
    this stays off so the sentence never lands in mail and never stamps
    school_calendar_announcements. SUNSET: flip ON when the founder
    wants the intro in emails, then delete the flag once that is the
    default (coverage universal enough that saying it is no longer news).
    """
    return _truthy(os.environ.get('SCHOOL_CALENDAR_ASSURANCE'))


def _narrow_allowlist(allowed, env_name):
    raw = (os.environ.get(env_name) or '').strip()
    if not raw:
        return allowed
    wanted = {e.strip().lower() for e in raw.split(',') if e.strip()}
    return frozenset(e for e in wanted if e in allowed)


def enabled_for(email):
    if not school_calendar_spine_enabled():
        return False
    addr = (email or '').strip().lower()
    return addr in _narrow_allowlist(FOUNDER_ALLOWLIST, 'SCHOOL_CALENDAR_ACCOUNTS')


def school_key(raw):
    """Canonical key for a school name or domain. Shared across families."""
    s = (raw or '').strip()
    if not s:
        return ''
    low = re.sub(r'\s+', ' ', s.lower())
    if low.startswith('www.'):
        low = low[4:]
    domain_map = {
        'ecfs.org': 'ethical culture fieldston school',
        'ecfs': 'ethical culture fieldston school',
    }
    if low in domain_map:
        low = domain_map[low]
    try:
        from school_aliases import normalize_school_name
        canon = normalize_school_name(low) or low
    except Exception:
        canon = low
    slug = re.sub(r'[^a-z0-9]+', '-', canon.lower()).strip('-')
    return slug


def classify(summary):
    t = (summary or '').strip().lower()
    if not t:
        return 'event'
    for kind, needles in _CLASSIFY:
        if any(n in t for n in needles):
            return kind
    return 'event'


_URL_RE = re.compile(r'(webcal://[^\s<>"\']+|https?://[^\s<>"\']+)', re.I)


def find_calendar_urls(text):
    """Pull likely calendar URLs from an email body or page.

    Matches webcal / .ics / ical=1 explicitly, plus any http(s) URL
    sitting within 120 characters of 'calendar' or 'subscribe'.
    """
    text = text or ''
    found = []
    seen = set()

    def _add(raw):
        u = _rewrite_webcal((raw or '').rstrip('.,);]\'"'))
        if not u or u in seen:
            return
        seen.add(u)
        found.append(u)

    for m in _URL_RE.finditer(text):
        u = m.group(1)
        if looks_like_ics_url(u) or 'ical' in u.lower():
            _add(u)
    for m in re.finditer(r'(calendar|subscribe)', text, re.I):
        window = text[max(0, m.start() - 120): m.end() + 120]
        for um in _URL_RE.finditer(window):
            _add(um.group(1))
    return found


def find_calendar_page_urls(text):
    """ICS/webcal plus HTML calendar pages, including opaque 'click here'.

    Ramapo-style: the href is a newsletter shell, the inner text is
    'Click here', and 'calendar' sits in the surrounding window.
    """
    text = text or ''
    found = []
    seen = set()

    def _add(raw):
        u = _rewrite_webcal((raw or '').strip().rstrip('.,);]\'"'))
        if not u or u.lower() in seen:
            return
        low = u.lower()
        if low.startswith(('mailto:', 'tel:', 'javascript:')):
            return
        seen.add(low)
        found.append(u)

    for u in find_calendar_urls(text):
        _add(u)
    for href, inner in _PDF_HREF_RE.findall(text):
        inner_txt = re.sub(r'<[^>]+>', ' ', inner or '')
        if _CALENDAR_DOC_HINT.search(href) or _CALENDAR_DOC_HINT.search(inner_txt):
            _add(href)
    for m in _CLICK_HERE_RE.finditer(text):
        window = text[max(0, m.start() - 160): m.end() + 160]
        if not _CALENDAR_DOC_HINT.search(window):
            continue
        for href, _inner in _PDF_HREF_RE.findall(window):
            _add(href)
        for um in _URL_RE.finditer(window):
            _add(um.group(1))
    return found


def looks_like_ics_url(url):
    u = (url or '').lower()
    return any(tok in u for tok in (
        'ical=1', 'outlook-ical', '.ics', 'webcal://', 'calendar_ical',
        '/public/basic.ics',
    ))


def _rewrite_webcal(url):
    u = (url or '').strip()
    if u.lower().startswith('webcal://'):
        return 'https://' + u[9:]
    return u


def _url_is_fetchable(url):
    """Block SSRF: http(s) only, no localhost / private IPs."""
    try:
        p = urlparse(url)
    except Exception:
        return False
    if p.scheme not in ('http', 'https'):
        return False
    host = (p.hostname or '').lower()
    if not host or host in ('localhost', '127.0.0.1', '::1', '0.0.0.0'):
        return False
    if host.endswith('.local') or host.endswith('.internal'):
        return False
    if re.match(r'^\d+\.\d+\.\d+\.\d+$', host):
        parts = [int(x) for x in host.split('.')]
        if parts[0] == 10 or parts[0] == 127:
            return False
        if parts[0] == 192 and parts[1] == 168:
            return False
        if parts[0] == 172 and 16 <= parts[1] <= 31:
            return False
        if parts[0] == 169 and parts[1] == 254:
            return False
    return True


def parse_ics(text):
    """Minimal VEVENT walker. Skip RRULE in v1. No new dependency.

    Reuses ics_parser unfold/property helpers so folding and DATE vs
    datetime match the rest of the product.
    """
    from ics_parser import (
        _unfold_lines, _parse_property_line, _unescape, _parse_ics_value,
    )
    raw = text or ''
    if 'BEGIN:VCALENDAR' not in raw.upper():
        return []
    events = []
    current = None
    skip_until = None
    for line in _unfold_lines(raw):
        line = line.strip()
        if not line:
            continue
        if skip_until:
            if line == skip_until:
                skip_until = None
            continue
        if line.startswith('BEGIN:') and line not in ('BEGIN:VCALENDAR', 'BEGIN:VEVENT'):
            skip_until = 'END:' + line[6:]
            continue
        if line == 'BEGIN:VEVENT':
            current = {}
            continue
        if line == 'END:VEVENT':
            if current is not None:
                events.append(current)
                current = None
            continue
        if current is None:
            continue
        parsed = _parse_property_line(line)
        if not parsed:
            continue
        name, params, value = parsed
        if name == 'SUMMARY':
            current['summary'] = _unescape(value)
        elif name == 'UID':
            current['uid'] = value.strip()
        elif name == 'RRULE':
            current['rrule'] = value
        elif name == 'DTSTART':
            current['dtstart_raw'] = value
            current['dtstart_params'] = params
        elif name == 'DTEND':
            current['dtend_raw'] = value
            current['dtend_params'] = params

    out = []
    for ev in events:
        if ev.get('rrule'):
            continue
        start = _parse_ics_value(ev.get('dtstart_raw') or '', ev.get('dtstart_params') or {})
        if start is None:
            continue
        start_dt, all_day, _is_utc, _tzid = start
        date = start_dt.strftime('%Y-%m-%d')
        end_date = None
        end = _parse_ics_value(ev.get('dtend_raw') or '', ev.get('dtend_params') or {})
        if end is not None:
            end_dt, end_all, _e_utc, _e_tz = end
            if end_all or all_day:
                last = end_dt - timedelta(days=1)
                last_s = last.strftime('%Y-%m-%d')
                if last_s > date:
                    end_date = last_s
            else:
                last_s = end_dt.strftime('%Y-%m-%d')
                if last_s > date:
                    end_date = last_s
        title = (ev.get('summary') or '').strip() or '(untitled)'
        out.append({
            'date': date,
            'end_date': end_date,
            'title': title,
            'kind': classify(title),
            'raw_uid': (ev.get('uid') or '')[:200],
        })
    return out


class FetchResult:
    __slots__ = ('ok', 'events', 'status', 'error', 'content_type')

    def __init__(self, ok, events=None, status='active', error='', content_type=''):
        self.ok = ok
        self.events = events or []
        self.status = status
        self.error = error
        self.content_type = content_type


def fetch_ics(url, http_get=None):
    """GET an ICS URL. HTML / login wall → needs_user, never parsed."""
    url = _rewrite_webcal(url)
    if not _url_is_fetchable(url):
        return FetchResult(False, status='error', error='url_refused')
    getter = http_get or _default_http_get
    try:
        body, content_type, err = getter(url)
    except Exception as e:
        return FetchResult(False, status='error', error='fetch:%s' % type(e).__name__)
    if err:
        return FetchResult(False, status='error', error=err, content_type=content_type)
    sample = (body or '')[:2000].lstrip('\ufeff').lstrip()
    if 'BEGIN:VCALENDAR' not in sample.upper() and 'BEGIN:VCALENDAR' not in (body or '').upper():
        looks_html = bool(re.search(r'<html|<!doctype html', sample, re.I))
        return FetchResult(
            False,
            status='needs_user' if looks_html else 'error',
            error='html_login_wall' if looks_html else 'not_ics',
            content_type=content_type,
        )
    events = parse_ics(body)
    return FetchResult(True, events=events, status='active', content_type=content_type)


def _default_http_get(url):
    import requests
    resp = requests.get(
        url,
        timeout=FETCH_TIMEOUT_SEC,
        headers={'User-Agent': 'DailyNest/1.0 (+https://dailynest.io)'},
        allow_redirects=True,
        stream=True,
    )
    ctype = (resp.headers.get('Content-Type') or '').split(';')[0].strip()
    if resp.status_code >= 400:
        return '', ctype, 'http_%s' % resp.status_code
    chunks = []
    total = 0
    for chunk in resp.iter_content(chunk_size=65536):
        if not chunk:
            continue
        total += len(chunk)
        if total > FETCH_MAX_BYTES:
            return '', ctype, 'too_large'
        chunks.append(chunk)
    body = b''.join(chunks).decode('utf-8', 'replace')
    return body, ctype, ''


def site_probe_urls(domain):
    d = (domain or '').strip().lower()
    if d.startswith('www.'):
        d = d[4:]
    if not d or '.' not in d:
        return []
    hosts = [d, 'www.' + d]
    paths = [
        '/?ical=1',
        '/events/?ical=1',
        '/calendar/?ical=1',
        '/calendar/ical',
        '/calendar_ical.ics',
        '/calendar.ics',
        '/ical.ics',
    ]
    urls = []
    for known in SCHOOL_ICS_URLS.get(d, ()):
        urls.append(known)
    for host in hosts:
        for path in paths:
            urls.append('https://%s%s' % (host, path))
    out, seen = [], set()
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def probe_domain(domain, http_get=None):
    """First URL that parses as ICS wins. Empty list if none."""
    for url in site_probe_urls(domain):
        result = fetch_ics(url, http_get=http_get)
        if result.ok:
            return url, result
    return None, None


def _iso_today(as_of=None):
    if as_of:
        return str(as_of)[:10]
    return datetime.now().strftime('%Y-%m-%d')


def _add_days(iso, days):
    d = datetime.strptime(iso[:10], '%Y-%m-%d').date()
    return (d + timedelta(days=int(days))).strftime('%Y-%m-%d')


def remember_lines(db, user_id, today_iso, school_label=None):
    """Lines for the Remember block. Structure kinds only, next 60 days."""
    start = today_iso[:10]
    end = _add_days(start, REMEMBER_HORIZON_DAYS)
    try:
        rows = db.get_school_calendar_events_for_user(
            user_id, start=start, end=end, kinds=sorted(STRUCTURE_KINDS)) or []
    except Exception as e:
        print('[school-calendar] remember read failed (non-fatal): %s' % e)
        return []
    if not rows:
        return []
    lines = [
        'SCHOOL CALENDAR (published by the school — authoritative for',
        'closures and school-day structure):',
    ]
    for row in rows:
        date = (row.get('date') or '')[:10]
        end_d = (row.get('end_date') or '')[:10]
        title = (row.get('title') or '').strip()
        kind = (row.get('kind') or 'event')
        school = (row.get('school_name') or school_label or '').strip()
        if end_d and end_d != date:
            when = '%s–%s' % (date, end_d)
        else:
            when = date
        label = title
        if school and school.lower() not in title.lower():
            label = '%s (%s)' % (title, school)
        lines.append('- %s: %s [%s]' % (when, label, kind))
    lines.append(
        'Every no-school / half day / PD day / conference in the next '
        '%s days belongs in Coming Up. One entering that window for the '
        'first time (absent from yesterday\'s briefing) is called out as '
        'new. Never re-date these entries.' % NOTICE_HORIZON_DAYS
    )
    return lines


def refresh_for_user(db, user_id, http_get=None):
    """Fetch stale active ICS feeds for this user's schools. Non-fatal.

    Records added/removed/moved rows against the prior stored set
    BEFORE replacing, so Gap D has history to diff. An empty feed
    does not wipe stored dates.
    """
    try:
        cals = db.list_school_calendars_for_user(user_id) or []
    except Exception as e:
        print('[school-calendar] list for user failed (non-fatal): %s' % e)
        return {'refreshed': 0, 'skipped': 0, 'errors': 1}
    refreshed = skipped = errors = 0
    cutoff = datetime.utcnow() - timedelta(days=REFRESH_AFTER_DAYS)
    for cal in cals:
        if (cal.get('status') or '') != 'active':
            skipped += 1
            continue
        url = (cal.get('feed_url') or '').strip()
        # Inline Gmail ICS is a one-shot paste, not an HTTP feed.
        if url.lower().startswith('gmail:') or not looks_like_ics_url(url):
            skipped += 1
            continue
        last = cal.get('last_fetched_at') or ''
        if last:
            try:
                last_dt = datetime.strptime(str(last)[:19], '%Y-%m-%d %H:%M:%S')
            except ValueError:
                try:
                    last_dt = datetime.fromisoformat(str(last)[:19])
                except Exception:
                    last_dt = None
            if last_dt and last_dt > cutoff:
                skipped += 1
                continue
        result = fetch_ics(url, http_get=http_get)
        if not result.ok:
            errors += 1
            try:
                db.touch_school_calendar(
                    cal['id'], status=cal.get('status') or 'active',
                    last_error=result.error[:200])
            except Exception as e:
                print('[school-calendar] touch failed (non-fatal): %s' % e)
            print('[school-calendar] refresh miss cal=%s err=%s' % (
                cal.get('school_key'), result.error))
            continue
        if not result.events:
            skipped += 1
            try:
                db.touch_school_calendar(
                    cal['id'], last_error='empty_feed', fetched=True)
            except Exception:
                pass
            continue
        try:
            _commit_calendar_rows(
                db, cal['id'], result.events, merge=False,
                detect_removals=True)
            db.touch_school_calendar(
                cal['id'], status='active', last_error='', fetched=True)
            refreshed += 1
            print('[school-calendar] refreshed %s events=%s' % (
                cal.get('school_key'), len(result.events)))
        except Exception as e:
            errors += 1
            print('[school-calendar] upsert failed (non-fatal): %s' % e)
    return {'refreshed': refreshed, 'skipped': skipped, 'errors': errors}


def apply_dates(db, school_key_raw, school_name, dates, source='web',
                feed_url='', merge=True):
    """Upsert a calendar row and its dated events. Returns the calendar dict.

    Records change rows against the prior stored set (added / moved;
    removed only when merge=False) so the digest assurance line can
    report a real delta later. An empty prior set is an initial load
    — no change rows, the first-digest announcement covers it.
    """
    key = school_key(school_key_raw) or school_key(school_name)
    if not key:
        raise ValueError('missing school_key')
    prev = None
    try:
        prev = db.get_school_calendar_by_key(key)
    except Exception:
        prev = None
    prev_status = (prev or {}).get('status')
    cal_id = db.upsert_school_calendar(
        school_key=key,
        school_name=school_name or school_key_raw,
        feed_url=feed_url or '',
        source=source if source in VALID_SOURCES else 'web',
        status='active',
    )
    if prev_status and prev_status != 'active':
        try:
            db.clear_school_calendar_announcements(cal_id)
        except Exception as e:
            print('[school-calendar] announcement reset skipped: %s' % e)
    rows = _normalize_event_rows(dates)
    _commit_calendar_rows(
        db, cal_id, rows, merge=merge,
        detect_removals=(not merge))
    db.touch_school_calendar(cal_id, status='active', last_error='', fetched=True)
    return db.get_school_calendar_by_key(key)


def coverage_rows(db):
    """Every distinct children.school on active users + resolved calendar."""
    return db.school_calendar_coverage()


def _normalize_event_rows(dates):
    rows = []
    for d in dates or []:
        if not isinstance(d, dict):
            continue
        date = (d.get('date') or '')[:10]
        title = (d.get('title') or '').strip()
        if not date or not title:
            continue
        kind = d.get('kind') or classify(title)
        if kind not in VALID_KINDS:
            kind = classify(title)
        end_date = d.get('end_date') or None
        if end_date:
            end_date = str(end_date)[:10]
            if end_date == date:
                end_date = None
        rows.append({
            'date': date,
            'end_date': end_date,
            'title': title,
            'kind': kind,
            'raw_uid': (d.get('raw_uid') or '')[:200],
        })
    return rows


def _event_key(row):
    return ((row.get('date') or '')[:10], (row.get('title') or '').strip().lower())


def _title_key(title):
    return re.sub(r'\s+', ' ', (title or '').strip().lower())


def diff_calendar_events(old_rows, new_rows, detect_removals=True):
    """Compare two event lists. Structure kinds only.

    A same-title different-date pair is `moved` (not added+removed).
    Initial load (empty old_rows) returns [].
    """
    old = [r for r in (old_rows or [])
           if (r.get('kind') or classify(r.get('title'))) in STRUCTURE_KINDS]
    new = [r for r in (new_rows or [])
           if (r.get('kind') or classify(r.get('title'))) in STRUCTURE_KINDS]
    if not old:
        return []
    old_by_uid = {}
    new_by_uid = {}
    for r in old:
        uid = (r.get('raw_uid') or '').strip()
        if uid:
            old_by_uid[uid] = r
    for r in new:
        uid = (r.get('raw_uid') or '').strip()
        if uid:
            new_by_uid[uid] = r
    used_old = set()
    used_new = set()
    changes = []

    def _mark(old_r, new_r, change):
        if old_r is not None:
            used_old.add(id(old_r))
        if new_r is not None:
            used_new.add(id(new_r))
        title = ((new_r or old_r or {}).get('title') or '').strip()
        date = ((new_r or old_r or {}).get('date') or '')[:10]
        old_date = ((old_r or {}).get('date') or '')[:10] or None
        changes.append({
            'date': date,
            'old_date': old_date if change == 'moved' else (
                old_date if change == 'removed' else None),
            'title': title,
            'change': change,
        })

    for uid, old_r in old_by_uid.items():
        new_r = new_by_uid.get(uid)
        if not new_r:
            continue
        if (old_r.get('date') or '')[:10] != (new_r.get('date') or '')[:10]:
            _mark(old_r, new_r, 'moved')
        else:
            used_old.add(id(old_r))
            used_new.add(id(new_r))

    old_left = [r for r in old if id(r) not in used_old]
    new_left = [r for r in new if id(r) not in used_new]
    old_by_title = {}
    for r in old_left:
        old_by_title.setdefault(_title_key(r.get('title')), []).append(r)
    still_new = []
    for r in new_left:
        tk = _title_key(r.get('title'))
        cand = old_by_title.get(tk) or []
        match = None
        for o in cand:
            if (o.get('date') or '')[:10] == (r.get('date') or '')[:10]:
                match = o
                break
        if match is None and cand:
            match = cand[0]
            if (match.get('date') or '')[:10] != (r.get('date') or '')[:10]:
                cand.remove(match)
                _mark(match, r, 'moved')
                continue
        if match is not None:
            cand.remove(match)
            used_old.add(id(match))
            used_new.add(id(r))
        else:
            still_new.append(r)
    for r in still_new:
        _mark(None, r, 'added')
    if detect_removals:
        for r in old:
            if id(r) not in used_old:
                _mark(r, None, 'removed')
    return changes


def _commit_calendar_rows(db, cal_id, rows, merge=True, detect_removals=False):
    rows = _normalize_event_rows(rows)
    old = []
    try:
        old = db.get_school_calendar_events(cal_id) or []
    except Exception as e:
        print('[school-calendar] prior-rows read skipped: %s' % e)
    changes = diff_calendar_events(old, rows, detect_removals=detect_removals)
    if changes:
        try:
            db.insert_school_calendar_changes(cal_id, changes)
        except Exception as e:
            print('[school-calendar] change-row write skipped: %s' % e)
    db.replace_school_calendar_events(cal_id, rows, merge=merge)
    return changes


# ---------------------------------------------------------------------------
# Gap C — PDF / document ingest (reuses link_fetcher, no second extractor)
# ---------------------------------------------------------------------------

def looks_like_calendar_pdf(filename_or_url, link_text=''):
    """True when a PDF's filename, URL, or link text is a school calendar."""
    name = filename_or_url or ''
    blob = '%s %s' % (name, link_text or '')
    if not re.search(r'\.pdf(\b|\?|$)', name, re.I) and not re.search(
            r'\.pdf(\b|\?|$)', blob, re.I):
        return False
    return bool(_CALENDAR_DOC_HINT.search(blob))


def find_calendar_pdfs(text):
    """Pull likely calendar-PDF URLs and attachment filenames from a body.

    Hits: href/url ending in .pdf AND (filename OR link text) matching
    calendar | school year | important dates | year at a glance.
    Also `[School Calendar.pdf]` markers from gmail_client extraction.
    """
    text = text or ''
    found = []
    seen = set()

    def _add(url, link_text=''):
        u = (url or '').strip().rstrip('.,);]\'"')
        if not u or u.lower() in seen:
            return
        if looks_like_calendar_pdf(u, link_text):
            seen.add(u.lower())
            found.append(u)

    for href, inner in _PDF_HREF_RE.findall(text):
        inner_txt = re.sub(r'<[^>]+>', ' ', inner or '')
        _add(href, inner_txt)
    for m in _PDF_URL_RE.finditer(text):
        _add(m.group(1))
    for m in _PDF_ATTACH_RE.findall(text):
        _add(m)
    # URL sitting near a hint even if the filename is opaque (file.pdf).
    for m in _CALENDAR_DOC_HINT.finditer(text):
        window = text[max(0, m.start() - 160): m.end() + 160]
        for um in _PDF_URL_RE.finditer(window):
            _add(um.group(1), m.group(0))
    return found


def fetch_document_text(url, http_get=None):
    """Fetch a URL and extract text via link_fetcher. Never a second extractor.

    Returns (text, outcome). outcome is link_fetcher's fetch outcome or
    'empty_extract' when bytes arrived but no text came out.
    """
    url = _rewrite_webcal(url)
    if not _url_is_fetchable(url):
        return '', 'url_refused'
    try:
        from link_fetcher import fetch_content, extract_from_blob, _urllib_http_get
    except Exception as e:
        print('[school-calendar] link_fetcher import failed: %s' % e)
        return '', 'import_error'
    getter = http_get or _urllib_http_get
    try:
        ct, data, outcome = fetch_content(url, http_get=getter)
    except Exception as e:
        print('[school-calendar] fetch_content failed: %s' % type(e).__name__)
        return '', 'fetch_error'
    if outcome != 'fetched' or not data:
        return '', outcome or 'fetch_error'
    try:
        text = extract_from_blob(data, ct or '', url) or ''
    except Exception as e:
        print('[school-calendar] extract_from_blob failed: %s' % e)
        return '', 'extract_error'
    if not text.strip():
        return '', 'empty_extract'
    return text, 'ok'


def page_looks_like_published_calendar(text, url=''):
    """True when this page lists closures, not a marketing calendar hub."""
    blob = text or ''
    if not _CLOSURE_HINT.search(blob):
        return False
    path = (urlparse(url or '').path or '')
    if _PUBLISHED_CAL_PATH_RE.search(path) or _PUBLISHED_CAL_PATH_RE.search(url or ''):
        return True
    return bool(_CALENDAR_DOC_HINT.search(blob))


def _n_structure(dates):
    return len([d for d in (dates or []) if d.get('kind') in STRUCTURE_KINDS])


def _absolutize(raw, source_url='', domain=''):
    u = _rewrite_webcal((raw or '').strip())
    if not u:
        return ''
    if u.lower().startswith(('http://', 'https://')):
        return u
    if u.startswith('/') and domain:
        d = domain.lower()
        if d.startswith('www.'):
            d = d[4:]
        return 'https://%s%s' % (d, u)
    if (source_url or '').startswith('http'):
        return urljoin(source_url, u)
    return u


def _empty_follow(url, outcome=''):
    return {
        'url': url,
        'kind': 'miss',
        'dates': [],
        'n_structure': 0,
        'outcome': outcome,
        'followed': [],
    }


def follow_calendar_url(url, http_get=None, pdf_http_get=None, claude_call=None,
                        school_name='', as_of=None, depth=0, max_depth=1,
                        domain='', _seen=None, _budget=None):
    """ICS first, then one hop through an HTML calendar page.

    Nested ICS with structure kinds wins. A published-dates HTML page
    or calendar PDF is previewed (kind html_dates / pdf), never treated
    as an auto-apply feed. Caps fetches so a sweep cannot crawl a site.
    """
    url = _rewrite_webcal((url or '').strip())
    empty = _empty_follow(url)
    if not url or not _url_is_fetchable(url):
        empty['outcome'] = 'url_refused'
        return empty
    seen = _seen if _seen is not None else set()
    budget = _budget if _budget is not None else {'left': 8}
    key = url.lower().rstrip('/')
    if key in seen:
        empty['outcome'] = 'dup'
        return empty
    if budget.get('left', 0) <= 0:
        empty['outcome'] = 'budget'
        return empty
    seen.add(key)
    budget['left'] = budget.get('left', 0) - 1

    ics = fetch_ics(url, http_get=http_get)
    if ics.ok:
        n = _n_structure(ics.events)
        return {
            'url': url,
            'kind': 'feed' if n else 'ics_no_closures',
            'dates': ics.events or [],
            'n_structure': n,
            'outcome': 'ics',
            'followed': [],
        }

    text, outcome = fetch_document_text(url, http_get=pdf_http_get)
    if outcome != 'ok' or not (text or '').strip():
        empty['outcome'] = outcome or 'fetch_error'
        return empty

    path_l = (urlparse(url).path or '').lower()
    is_pdf = path_l.endswith('.pdf') or '.pdf?' in url.lower()
    if is_pdf:
        dates = extract_dates_from_text(
            text, school_name=school_name, as_of=as_of,
            claude_call=claude_call)
        n = _n_structure(dates)
        return {
            'url': url,
            'kind': 'pdf' if n else 'pdf_unparsed',
            'dates': dates,
            'n_structure': n,
            'outcome': 'pdf',
            'followed': [],
        }

    nested_hits = []
    if depth < max_depth:
        nested_urls = find_calendar_page_urls(text) + find_calendar_pdfs(text)
        seen_nested = set()
        for raw in nested_urls:
            abs_u = _absolutize(raw, url, domain=domain)
            if not abs_u or abs_u.lower().rstrip('/') == key:
                continue
            if abs_u.lower() in seen_nested:
                continue
            seen_nested.add(abs_u.lower())
            child = follow_calendar_url(
                abs_u, http_get=http_get, pdf_http_get=pdf_http_get,
                claude_call=claude_call, school_name=school_name,
                as_of=as_of, depth=depth + 1, max_depth=max_depth,
                domain=domain, _seen=seen, _budget=budget)
            nested_hits.append(child)
            if child.get('kind') == 'feed' and child.get('n_structure'):
                won = dict(child)
                won['via'] = url
                won['followed'] = nested_hits
                return won

    if page_looks_like_published_calendar(text, url):
        dates = extract_dates_from_text(
            text, school_name=school_name, as_of=as_of,
            claude_call=claude_call)
        n = _n_structure(dates)
        if n:
            return {
                'url': url,
                'kind': 'html_dates',
                'dates': dates,
                'n_structure': n,
                'outcome': 'html',
                'followed': nested_hits,
            }

    dated = [h for h in nested_hits
             if h.get('n_structure') and h.get('kind') in ('pdf', 'html_dates')]
    if dated:
        best = dict(max(dated, key=lambda h: h.get('n_structure') or 0))
        best['via'] = url
        best['followed'] = nested_hits
        return best

    empty['outcome'] = 'html_no_dates'
    empty['followed'] = nested_hits
    return empty


def academic_year_start(as_of=None):
    """August 1 of the school year in progress. Aug–Jul window."""
    if as_of is None:
        d = datetime.now().date()
    elif isinstance(as_of, date_cls) and not isinstance(as_of, datetime):
        d = as_of
    else:
        d = datetime.strptime(str(as_of)[:10], '%Y-%m-%d').date()
    year = d.year if d.month >= 8 else d.year - 1
    return date_cls(year, 8, 1)


def resolve_academic_date(year, month, day, as_of=None):
    """Turn a maybe-yearless date into ISO, or None if it cannot be resolved.

    Ambiguous year → school year in progress (Aug–Jul). A date that
    cannot be made into a real calendar day is dropped, never guessed.
    """
    try:
        month = int(month)
        day = int(day)
    except (TypeError, ValueError):
        return None
    if month < 1 or month > 12 or day < 1 or day > 31:
        return None
    if year:
        try:
            year = int(year)
        except (TypeError, ValueError):
            year = None
    if not year:
        start = academic_year_start(as_of)
        year = start.year if month >= 8 else start.year + 1
    try:
        return date_cls(int(year), month, day).strftime('%Y-%m-%d')
    except ValueError:
        return None


def _parse_dates_payload(raw):
    """Accept {dates:[...]} or a bare list. Drop unparseable input."""
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    if isinstance(raw, dict):
        dates = raw.get('dates')
        if isinstance(dates, list):
            return [x for x in dates if isinstance(x, dict)]
    return []


def _coerce_extracted_row(item, as_of=None):
    """Resolve one model row. Unresolvable dates are dropped, not guessed."""
    if not isinstance(item, dict):
        return None
    title = (item.get('title') or '').strip()
    if not title:
        return None
    date = (item.get('date') or '').strip()
    if re.match(r'^\d{4}-\d{2}-\d{2}$', date):
        iso = date
    else:
        month = item.get('month')
        day = item.get('day')
        year = item.get('year')
        if not month or not day:
            # "September 10" / "Sept 10" in the date field
            m = re.search(
                r'(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|'
                r'jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|'
                r'oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
                r'[.\s\-]+(\d{1,2})(?:[,\s]+(\d{4}))?',
                date, re.I)
            months = {
                'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'may': 5, 'jun': 6,
                'jul': 7, 'aug': 8, 'sep': 9, 'oct': 10, 'nov': 11, 'dec': 12,
            }
            if m:
                month = months[m.group(1)[:3].lower()]
                day = m.group(2)
                year = m.group(3)
            else:
                return None
        iso = resolve_academic_date(year, month, day, as_of=as_of)
        if not iso:
            return None
    end_iso = None
    end_raw = (item.get('end_date') or '').strip()
    if re.match(r'^\d{4}-\d{2}-\d{2}$', end_raw):
        end_iso = end_raw
    kind = item.get('kind') or classify(title)
    if kind not in VALID_KINDS:
        kind = classify(title)
    return {
        'date': iso,
        'end_date': end_iso,
        'title': title,
        'kind': kind,
        'raw_uid': (item.get('raw_uid') or '')[:200],
    }


def _claude_extract_dates(text, school_name='', as_of=None, claude_call=None):
    """One Claude call → apply_dates shape. Inject claude_call in tests."""
    today = _iso_today(as_of)
    start = academic_year_start(as_of)
    prompt = (
        'Extract school-calendar structure dates from this document. '
        'JSON only, no prose. Shape: {"dates":[{"date":"YYYY-MM-DD",'
        '"end_date":"YYYY-MM-DD or omit","title":"...","kind":'
        '"no_school|half_day|pd_day|conference|first_last_day|event|break"}]}. '
        'Only closures, half days, PD days, conferences, first/last day of '
        'school. Skip sports, concerts, PTA, coffee with the principal. '
        'If a date has no year, still emit YYYY-MM-DD using the school year '
        'in progress (starts August %s). If you cannot tell the day, skip '
        'the row. Never guess.\n\nSchool: %s\nToday: %s\n\nDocument:\n%s'
        % (start.year, school_name or '(unknown)', today,
           (text or '')[:50000])
    )

    def _default_call(user_text):
        import yaml
        model = 'claude-sonnet-4-6'
        try:
            with open('config.yaml') as f:
                model = (yaml.safe_load(f) or {}).get('claude', {}).get(
                    'model') or model
        except Exception:
            pass
        import anthropic
        client = anthropic.Anthropic(timeout=60.0)
        resp = client.messages.create(
            model=model,
            max_tokens=4000,
            messages=[{'role': 'user', 'content': user_text}],
        )
        parts = []
        for block in getattr(resp, 'content', None) or []:
            t = getattr(block, 'text', None)
            if t:
                parts.append(t)
        return '\n'.join(parts)

    caller = claude_call or _default_call
    try:
        raw_text = caller(prompt)
    except Exception as e:
        print('[school-calendar] extract call failed: %s' % type(e).__name__)
        return []
    t = (raw_text or '').strip()
    if t.startswith('```'):
        t = re.sub(r'^```[a-zA-Z]*\n?', '', t)
        t = re.sub(r'\n?```$', '', t).strip()
    parsed = None
    try:
        parsed = json.loads(t)
    except Exception:
        m = re.search(r'\{.*\}', t, re.DOTALL)
        if m:
            try:
                parsed = json.loads(m.group(0))
            except Exception:
                parsed = None
        if parsed is None:
            m = re.search(r'\[.*\]', t, re.DOTALL)
            if m:
                try:
                    parsed = json.loads(m.group(0))
                except Exception:
                    parsed = None
    rows = []
    for item in _parse_dates_payload(parsed):
        coerced = _coerce_extracted_row(item, as_of=as_of)
        if coerced:
            rows.append(coerced)
    return rows


def extract_dates_from_text(text, school_name='', as_of=None, claude_call=None):
    """PDF/document text → [{date, end_date, title, kind}]. Fail-open to []."""
    if not (text or '').strip():
        return []
    return _claude_extract_dates(
        text, school_name=school_name, as_of=as_of, claude_call=claude_call)


def ingest_document(db, school_key_raw, text, school_name='', source='pdf',
                    apply=False, feed_url='', as_of=None, claude_call=None):
    """Extract dates from already-extracted document text.

    apply=False (default) previews only — discover never auto-applies a
    PDF. apply=True stores via apply_dates with source='pdf' when at
    least one structure kind is present.
    """
    dates = extract_dates_from_text(
        text, school_name=school_name or school_key_raw,
        as_of=as_of, claude_call=claude_call)
    structure = [d for d in dates if d.get('kind') in STRUCTURE_KINDS]
    cal = None
    if apply and structure:
        cal = apply_dates(
            db, school_key_raw, school_name or school_key_raw, dates,
            source=source if source in VALID_SOURCES else 'pdf',
            feed_url=feed_url)
    return {
        'dates': dates,
        'n': len(dates),
        'n_structure': len(structure),
        'calendar': cal,
        'applied': bool(cal),
    }


def ingest_pdf_bytes(db, school_key_raw, raw_bytes, url='', school_name='',
                     apply=False, as_of=None, claude_call=None):
    """Bytes → link_fetcher.extract_from_blob → ingest_document."""
    from link_fetcher import extract_from_blob
    text = extract_from_blob(raw_bytes or b'', 'application/pdf', url or '')
    return ingest_document(
        db, school_key_raw, text, school_name=school_name,
        source='pdf', apply=apply, feed_url=url, as_of=as_of,
        claude_call=claude_call)


def guess_domain(school_name, key=None):
    """Best-effort public domain for a school. Empty if we do not know."""
    k = key or school_key(school_name)
    if k in SCHOOL_DOMAINS:
        return SCHOOL_DOMAINS[k]
    # already a domain?
    raw = (school_name or '').strip().lower()
    if raw.count('.') == 1 and ' ' not in raw and not raw.startswith('www.'):
        return raw
    if raw.startswith('www.') and ' ' not in raw:
        return raw[4:]
    return ''


def calendar_page_urls(domain):
    d = (domain or '').strip().lower()
    if d.startswith('www.'):
        d = d[4:]
    if not d or '.' not in d:
        return []
    hosts = [d, 'www.' + d]
    paths = [
        '/calendar',
        '/calendars',
        '/school-calendar',
        '/academic-calendar',
        '/academics/calendar',
        '/family-portal/calendar',
        '/ecfs-short-calendar',
    ]
    urls = []
    for host in hosts[:1]:  # apex first; www as fallback only on miss
        for path in paths:
            urls.append('https://%s%s' % (host, path))
    for path in paths[:3]:
        urls.append('https://www.%s%s' % (d, path))
    # unique, preserve order
    out, seen = [], set()
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out[:8]


def _page_text_via_link_fetcher(url, http_get=None):
    text, outcome = fetch_document_text(url, http_get=http_get)
    return text, outcome


def _follow_kwargs(http_get, pdf_http_get, claude_call, school, as_of, domain):
    return dict(
        http_get=http_get, pdf_http_get=pdf_http_get,
        claude_call=claude_call, school_name=school, as_of=as_of,
        domain=domain, max_depth=1,
    )


def _hit_summary(hit):
    return {
        'url': hit.get('url'),
        'kind': hit.get('kind'),
        'n_structure': hit.get('n_structure') or 0,
        'n': len(hit.get('dates') or []),
        'outcome': hit.get('outcome'),
        'origin': hit.get('origin'),
        'from': hit.get('from'),
        'via': hit.get('via'),
        'preview': (hit.get('dates') or [])[:10],
    }


def gmail_calendar_queries(domain=None, days=None):
    """Tight Gmail search strings for a school-calendar hunt."""
    try:
        n = int(days if days is not None else GMAIL_SCRAPE_DAYS)
    except (TypeError, ValueError):
        n = GMAIL_SCRAPE_DAYS
    n = max(1, min(n, 365))
    queries = [
        'newer_than:%sd (filename:ics OR ics OR webcal OR '
        '"academic calendar" OR "school calendar" OR "short calendar" OR '
        '"year calendar" OR "subscribe to" OR "add to calendar")' % n,
    ]
    host = (domain or '').strip().lower()
    if host.startswith('www.'):
        host = host[4:]
    if host:
        queries.append(
            'newer_than:%sd from:%s (calendar OR ics OR subscribe OR webcal)'
            % (n, host))
    return queries[:GMAIL_SCRAPE_QUERY_CAP]


def inline_ics_blocks(text):
    """VCALENDAR blobs already in a message body (incl. .ics attachments)."""
    raw = text or ''
    if 'BEGIN:VCALENDAR' not in raw.upper():
        return []
    return [m.group(0) for m in _INLINE_ICS_RE.finditer(raw)]


def _school_has_structure_calendar(db, key):
    """True when this school already has an active calendar with dates."""
    if not key or db is None:
        return False
    try:
        cal = db.get_school_calendar_by_key(key)
    except Exception:
        return False
    if not cal or (cal.get('status') or '') != 'active':
        return False
    try:
        rows = db.get_school_calendar_events(
            cal['id'], kinds=list(STRUCTURE_KINDS)) or []
    except Exception:
        return False
    return bool(rows)


def _gmail_user_ids(user_id, extra_user_ids, cap=GMAIL_SCRAPE_MAX_USERS):
    out = []
    seen = set()
    for uid in [user_id] + list(extra_user_ids or []):
        if not uid or uid in seen:
            continue
        seen.add(uid)
        out.append(uid)
        if len(out) >= max(1, int(cap or GMAIL_SCRAPE_MAX_USERS)):
            break
    return out


def _default_gmail_fetch(user_id, queries, max_messages=None):
    """Live Gmail list+get for calendar clues. Fail-open to []. Never writes.

    Body + raw HTML + .ics attachments only — skips PDF/OCR so a 20-message
    hunt cannot stall on newsletter images.
    """
    blobs = []
    cap = max(1, min(int(max_messages or GMAIL_SCRAPE_MAX_MESSAGES), 40))
    try:
        from auth import get_user_credentials
        from gmail_client import GmailClient
        from googleapiclient.discovery import build
        import google_auth_httplib2 as _gah
        import httplib2 as _httplib2
        creds = get_user_credentials(user_id)
        if not creds:
            print('[school-calendar] gmail scrape skip user=%s no creds' % user_id)
            return []
        gmail = GmailClient.__new__(GmailClient)
        gmail.credentials_dir = None
        gmail.creds = creds
        http = _gah.AuthorizedHttp(creds, http=_httplib2.Http(timeout=30))
        gmail.service = build('gmail', 'v1', http=http)
        seen = set()
        for q in queries or []:
            if len(blobs) >= cap:
                break
            try:
                listing = gmail.service.users().messages().list(
                    userId='me', q=q, maxResults=cap - len(blobs),
                ).execute()
            except Exception as e:
                print('[school-calendar] gmail list failed user=%s: %s' % (
                    user_id, e))
                continue
            for m in listing.get('messages') or []:
                mid = m.get('id')
                if not mid or mid in seen:
                    continue
                seen.add(mid)
                try:
                    message = gmail.service.users().messages().get(
                        userId='me', id=mid, format='full').execute()
                    payload = message.get('payload') or {}
                    headers = payload.get('headers') or []
                    subj = sender = ''
                    for header in headers:
                        name = (header.get('name') or '').lower()
                        if name == 'subject':
                            subj = header.get('value') or ''
                        elif name == 'from':
                            sender = header.get('value') or ''
                    body = ''
                    raw_html = ''
                    ics_text = ''
                    try:
                        body = gmail._extract_body(payload) or ''
                    except Exception:
                        body = ''
                    try:
                        raw_html = gmail._extract_raw_html(payload) or ''
                    except Exception:
                        raw_html = ''
                    try:
                        ics_text = gmail._extract_ics_attachments(
                            payload, mid) or ''
                    except Exception:
                        ics_text = ''
                    parts = [subj, sender, body, raw_html]
                    if ics_text:
                        parts.append(ics_text)
                    blobs.append({
                        'gmail_id': mid,
                        'label': 'gmail:%s' % mid,
                        'text': ' '.join(p for p in parts if p),
                    })
                except Exception as e:
                    print('[school-calendar] gmail get failed id=%s: %s' % (
                        mid, e))
                    continue
                if len(blobs) >= cap:
                    break
    except Exception as e:
        print('[school-calendar] gmail scrape failed user=%s: %s' % (
            user_id, e))
        return []
    return blobs


def scrape_gmail_for_calendar(user_id, domain=None, days=None,
                              gmail_fetch=None, max_messages=None,
                              budget=None):
    """Read-only Gmail hunt for one user. Returns blob dicts.

    Decrements budget['left'] by messages returned. Does not parse as a
    digest, persist events/actions, or send mail.
    """
    if not user_id:
        return []
    if budget is not None and int(budget.get('left') or 0) <= 0:
        return []
    cap = max(1, min(int(max_messages or GMAIL_SCRAPE_MAX_MESSAGES), 40))
    if budget is not None:
        cap = max(0, min(cap, int(budget.get('left') or 0)))
    if cap <= 0:
        return []
    fetch = gmail_fetch or _default_gmail_fetch
    try:
        blobs = fetch(
            user_id, gmail_calendar_queries(domain, days=days),
            max_messages=cap) or []
    except Exception as e:
        print('[school-calendar] gmail_fetch raised user=%s: %s' % (
            user_id, e))
        return []
    if not isinstance(blobs, list):
        blobs = []
    blobs = blobs[:cap]
    if budget is not None:
        budget['left'] = max(0, int(budget.get('left') or 0) - len(blobs))
    return blobs


def discover_school(db, school, domain=None, user_id=None, days=90,
                    execute=False, http_get=None, claude_call=None,
                    scan_pdfs=True, as_of=None, pdf_http_get=None,
                    scrape_gmail=True, extra_user_ids=None,
                    gmail_fetch=None, gmail_budget=None):
    """Census email links, then live Gmail if uncovered, then site-probe.

    Live Gmail only runs when this school has no active calendar with
    structure dates AND census did not already find an ICS. execute=True
    stores an ICS that has structure kinds as active (source=email_link
    when the winning URL came from mail, including inline Gmail ICS).
    A PDF or published-dates HTML page becomes needs_user, never
    auto-applied. scrape_gmail=False keeps the old census-only path.
    """
    school = (school or '').strip()
    domain = (domain or guess_domain(school) or '').strip()
    if domain.startswith('http'):
        domain = (urlparse(domain).hostname or domain)
    if domain.lower().startswith('www.'):
        domain = domain[4:]
    key = school_key(school or domain)
    follow_kw = _follow_kwargs(
        http_get, pdf_http_get, claude_call, school, as_of, domain)
    follow_seen = set()
    follow_budget = {'left': 10}
    hits = []
    seen_urls = set()

    def _take(url, origin, source_label=''):
        abs_url = _absolutize(url, domain=domain)
        if not abs_url:
            return None
        low = abs_url.lower().rstrip('/')
        if low in seen_urls:
            return None
        seen_urls.add(low)
        hit = follow_calendar_url(
            abs_url, _seen=follow_seen, _budget=follow_budget, **follow_kw)
        hit['origin'] = origin
        hit['from'] = source_label
        hits.append(hit)
        return hit

    def _has_email_feed():
        return next(
            (h for h in hits
             if h.get('origin') == 'email'
             and h.get('kind') == 'feed'
             and h.get('n_structure')),
            None)

    def _ingest_blob(source_label, text, inline_id=''):
        """Follow calendar URLs; also parse inline VCALENDAR blocks."""
        if _has_email_feed():
            return True
        for u in find_calendar_page_urls(text) + find_calendar_pdfs(text):
            if email_url_cap['n'] >= 8:
                break
            email_url_cap['n'] += 1
            hit = _take(u, 'email', source_label)
            if hit and hit.get('kind') == 'feed' and hit.get('n_structure'):
                return True
        if _has_email_feed():
            return True
        for block in inline_ics_blocks(text):
            dates = parse_ics(block)
            n = _n_structure(dates)
            if not n:
                continue
            uid = inline_id or source_label
            hits.append({
                'url': 'gmail:inline:%s' % uid,
                'kind': 'feed',
                'dates': dates,
                'n_structure': n,
                'outcome': 'inline_ics',
                'origin': 'email',
                'from': source_label,
                'followed': [],
            })
            return True
        return False

    # (a) Census + processed_emails — ICS/webcal and click-here HTML.
    email_url_cap = {'n': 0}
    if user_id:
        for source_label, text in _email_blobs_for_user(db, user_id, days=days):
            if _ingest_blob(source_label, text):
                break

    # (a1) Live Gmail when this school still has no calendar feed.
    gmail_meta = {
        'gmail_scraped': False,
        'gmail_n_messages': 0,
        'gmail_users': [],
        'gmail_skipped': '',
    }
    if scrape_gmail and not _has_email_feed():
        if _school_has_structure_calendar(db, key):
            gmail_meta['gmail_skipped'] = 'already_covered'
        else:
            ids = _gmail_user_ids(user_id, extra_user_ids)
            if not ids:
                gmail_meta['gmail_skipped'] = 'no_users'
            elif gmail_budget is not None and int(gmail_budget.get('left') or 0) <= 0:
                gmail_meta['gmail_skipped'] = 'budget'
            else:
                scrape_days = GMAIL_SCRAPE_DAYS
                for uid in ids:
                    if _has_email_feed():
                        break
                    if gmail_budget is not None and int(
                            gmail_budget.get('left') or 0) <= 0:
                        gmail_meta['gmail_skipped'] = 'budget'
                        break
                    blobs = scrape_gmail_for_calendar(
                        uid, domain=domain, days=scrape_days,
                        gmail_fetch=gmail_fetch,
                        budget=gmail_budget)
                    gmail_meta['gmail_scraped'] = True
                    gmail_meta['gmail_users'].append(uid)
                    gmail_meta['gmail_n_messages'] += len(blobs)
                    for blob in blobs:
                        if not isinstance(blob, dict):
                            continue
                        label = blob.get('label') or 'gmail:%s' % (
                            blob.get('gmail_id') or '')
                        if _ingest_blob(
                                label, blob.get('text') or '',
                                blob.get('gmail_id') or ''):
                            break

    # (a2) Site-probe ICS. Skip when email already found closures.
    probed_url, probed = (None, None)
    email_feed = _has_email_feed()
    if domain and not email_feed:
        probed_url, probed = probe_domain(domain, http_get=http_get)
    structure = []
    if probed and probed.ok:
        structure = [e for e in (probed.events or [])
                     if e.get('kind') in STRUCTURE_KINDS]

    # Known concierge pages + /calendar HTML. Skip when a feed already won.
    if scan_pdfs and not email_feed and not structure and domain:
        pages = list(SCHOOL_CALENDAR_PAGES.get(domain, ()))
        pages.extend(calendar_page_urls(domain)[:5])
        for page_url in pages:
            hit = _take(page_url, 'site', page_url)
            if hit and hit.get('kind') == 'feed' and hit.get('n_structure'):
                break

    feed_hit = next(
        (h for h in hits if h.get('kind') == 'feed' and h.get('n_structure')),
        None)
    html_hit = max(
        (h for h in hits if h.get('kind') == 'html_dates' and h.get('n_structure')),
        key=lambda h: h.get('n_structure') or 0, default=None)
    pdf_hits = [h for h in hits if h.get('kind') in ('pdf', 'pdf_unparsed')]
    pdf_struct = [h for h in pdf_hits if h.get('n_structure')]

    outcome = 'nothing'
    winner = None
    if email_feed:
        outcome = 'found_feed'
        winner = email_feed
    elif probed and probed.ok and structure:
        outcome = 'found_feed'
        winner = {
            'url': probed_url, 'kind': 'feed', 'dates': probed.events,
            'n_structure': len(structure), 'origin': 'web',
        }
    elif feed_hit:
        outcome = 'found_feed'
        winner = feed_hit
    elif html_hit:
        outcome = 'found_html'
        winner = html_hit
    elif pdf_struct:
        outcome = 'found_pdf'
        winner = max(pdf_struct, key=lambda h: h.get('n_structure') or 0)
    elif probed and probed.ok:
        outcome = 'ics_no_closures'
    elif pdf_hits:
        outcome = 'found_pdf_unparsed'

    stored = False
    cal = None
    reason = ''
    if execute and outcome == 'found_feed' and winner:
        source = 'email_link' if winner.get('origin') == 'email' else 'web'
        cal = apply_dates(
            db, school or domain, school or domain,
            winner.get('dates') or [], source=source,
            feed_url=winner.get('url') or '')
        stored = True
    elif execute and outcome in ('found_pdf', 'found_html') and winner:
        src = 'pdf' if outcome == 'found_pdf' else (
            'email_link' if winner.get('origin') == 'email' else 'web')
        cal_id = db.upsert_school_calendar(
            school_key=key,
            school_name=school or domain or key,
            feed_url=winner.get('url') or '',
            source=src if src in VALID_SOURCES else 'web',
            status='needs_user',
        )
        db.touch_school_calendar(
            cal_id, status='needs_user',
            last_error='%s_preview_n_structure=%s' % (
                outcome, winner.get('n_structure')))
        cal = db.get_school_calendar_by_key(key)
        reason = 'needs_user'
    elif execute:
        reason = (
            'no_structure_kinds' if (probed and probed.ok) else 'no_ics')

    return {
        'school': school or domain,
        'school_key': key,
        'domain': domain,
        'outcome': outcome,
        'site_probe_url': probed_url,
        'site_probe_ok': bool(probed and probed.ok),
        'site_probe_n': len(probed.events) if probed and probed.ok else 0,
        'site_probe_n_structure': len(structure),
        'site_probe_preview': (probed.events[:8] if probed and probed.ok else []),
        'email_links': [_hit_summary(h) for h in hits if h.get('origin') == 'email'],
        'followed': [_hit_summary(h) for h in hits],
        'pdfs': [_hit_summary(h) for h in pdf_hits],
        'winner': _hit_summary(winner) if winner else None,
        'execute': execute,
        'stored': stored,
        'reason': reason,
        'calendar': cal,
        'gmail_scraped': gmail_meta['gmail_scraped'],
        'gmail_n_messages': gmail_meta['gmail_n_messages'],
        'gmail_users': gmail_meta['gmail_users'],
        'gmail_skipped': gmail_meta['gmail_skipped'],
    }


def _email_blobs_for_user(db, user_id, days=90):
    """(label, text) pairs from census_bodies + processed_emails subjects."""
    blobs = []
    try:
        bodies = db.get_census_bodies(user_id) or {}
        if isinstance(bodies, dict):
            rows = list(bodies.values()) if bodies and not isinstance(
                next(iter(bodies.values()), None), str) else []
            if bodies and isinstance(next(iter(bodies.values()), None), dict):
                rows = list(bodies.values())
            elif bodies and isinstance(next(iter(bodies.values()), None), str):
                rows = [{'body': v, 'subject': k} for k, v in bodies.items()]
        else:
            rows = list(bodies)
        for row in rows:
            if not isinstance(row, dict):
                continue
            subj = row.get('subject') or ''
            body = row.get('body') or ''
            sender = row.get('sender') or ''
            blobs.append(('census:%s' % (row.get('gmail_id') or ''),
                          '%s %s %s' % (subj, sender, body)))
    except Exception as e:
        print('[school-calendar] census scan skipped: %s' % e)
    try:
        cutoff = '-%s days' % max(1, min(int(days or 90), 365))
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """SELECT subject, sender FROM processed_emails
                    WHERE user_id = ?
                      AND processed_at >= datetime('now', ?)
                    ORDER BY processed_at DESC LIMIT 400""",
                (user_id, cutoff))
            for subj, sender in cur.fetchall():
                blobs.append(('processed', '%s %s' % (subj or '', sender or '')))
    except Exception as e:
        print('[school-calendar] processed_emails scan skipped: %s' % e)
    return blobs


def sweep_uncovered(db, execute=False, limit=40, http_get=None,
                    claude_call=None, as_of=None, pdf_http_get=None,
                    scrape_gmail=True, gmail_fetch=None, gmail_budget=None):
    """Run discovery for every uncovered school. Dry default.

    Per-school outcome: found_feed / found_pdf / nothing (needs a human).
    execute=1 stores ICS-with-structure as active; PDF stays needs_user.
    Live Gmail is on by default for uncovered schools; pass
    scrape_gmail=False (or &gmail=0) to keep the census-only path.
    """
    rows = coverage_rows(db)
    uncovered = [r for r in rows if not r.get('covered')]
    results = []
    cap = max(1, min(int(limit or 40), 80))
    budget = gmail_budget
    if scrape_gmail and budget is None:
        budget = {'left': GMAIL_SCRAPE_SWEEP_BUDGET}
    for row in uncovered[:cap]:
        domain = guess_domain(row.get('school'), row.get('school_key'))
        user_id = None
        extra_user_ids = []
        try:
            ids = db.list_user_ids_for_school(row.get('school_key') or '') or []
            user_id = ids[0] if ids else None
            extra_user_ids = ids[1:]
        except Exception:
            user_id = None
        try:
            result = discover_school(
                db, row.get('school') or '', domain=domain,
                user_id=user_id, extra_user_ids=extra_user_ids,
                execute=execute, http_get=http_get,
                claude_call=claude_call, as_of=as_of,
                pdf_http_get=pdf_http_get, scrape_gmail=scrape_gmail,
                gmail_fetch=gmail_fetch, gmail_budget=budget)
        except Exception as e:
            result = {
                'school': row.get('school'),
                'school_key': row.get('school_key'),
                'outcome': 'error',
                'error': '%s: %s' % (type(e).__name__, e),
            }
        result['family_count'] = row.get('family_count')
        results.append(result)
        print('[school-calendar] sweep %s → %s' % (
            result.get('school_key'), result.get('outcome')))
    apply_outcomes = ('found_pdf', 'found_html')
    human_outcomes = ('nothing', 'ics_no_closures', 'error', 'found_pdf_unparsed')
    return {
        'n_uncovered': len(uncovered),
        'n_swept': len(results),
        'execute': execute,
        'by_outcome': _count_outcomes(results),
        'schools': results,
        'needs_apply': [r for r in results
                        if r.get('outcome') in apply_outcomes],
        'needs_human': [r for r in results
                        if r.get('outcome') in human_outcomes],
    }


def _count_outcomes(results):
    out = {}
    for r in results:
        k = r.get('outcome') or 'unknown'
        out[k] = out.get(k, 0) + 1
    return out


# ---------------------------------------------------------------------------
# Gap D — once-only assurance line, then change notices
# ---------------------------------------------------------------------------

def _school_possessive(name):
    n = (name or '').strip()
    n = re.sub(r'^The\s+', '', n, flags=re.I)
    n = re.sub(r'\s+School$', '', n, flags=re.I)
    if not n:
        return "the school's"
    if n.endswith('s'):
        return n + "'"
    return n + "'s"


def _mon_day(iso):
    try:
        d = datetime.strptime(str(iso)[:10], '%Y-%m-%d')
    except (TypeError, ValueError):
        return str(iso or '')[:10]
    return d.strftime('%b ') + str(d.day)


def _weekday_mon_day(iso):
    try:
        d = datetime.strptime(str(iso)[:10], '%Y-%m-%d')
    except (TypeError, ValueError):
        return str(iso or '')[:10]
    return d.strftime('%a %b ') + str(d.day)


_SMALL_COUNT = {
    2: 'Two', 3: 'Three', 4: 'Four', 5: 'Five',
    6: 'Six', 7: 'Seven', 8: 'Eight', 9: 'Nine', 10: 'Ten',
}


def _days_off_phrase(n):
    if n <= 0:
        return 'no days off in the next %s days.' % NOTICE_HORIZON_DAYS
    if n == 1:
        return 'One day off in the next %s days is below.' % NOTICE_HORIZON_DAYS
    word = _SMALL_COUNT.get(int(n), str(n))
    return '%s days off in the next %s days are below.' % (
        word, NOTICE_HORIZON_DAYS)


def announcement_copy(school_name, n_days_off):
    phrase = _days_off_phrase(n_days_off)
    phrase = phrase[0].upper() + phrase[1:]
    return "We've got %s calendar. %s" % (
        _school_possessive(school_name), phrase)


def change_copy(school_name, change_row):
    kind = (change_row.get('change') or '').strip()
    title = (change_row.get('title') or 'closure').strip()
    date = (change_row.get('date') or '')[:10]
    old_date = (change_row.get('old_date') or '')[:10]
    short_title = re.sub(r'\s+', ' ', title)
    if kind == 'moved' and old_date and date:
        return 'Heads up — the %s %s moved to %s.' % (
            _mon_day(old_date), short_title, _mon_day(date))
    school = re.sub(r'^The\s+', '', (school_name or '').strip(), flags=re.I)
    school = re.sub(r'\s+School$', '', school, flags=re.I) or 'The school'
    if kind == 'removed':
        return '%s removed a closure: %s.' % (
            school, _weekday_mon_day(old_date or date))
    return '%s added a closure: %s.' % (school, _weekday_mon_day(date))


def _structure_count_30d(db, calendar_id, today_iso):
    start = today_iso[:10]
    end = _add_days(start, NOTICE_HORIZON_DAYS)
    try:
        rows = db.get_school_calendar_events(
            calendar_id, start=start, end=end,
            kinds=sorted(STRUCTURE_KINDS)) or []
    except Exception:
        return 0
    return len(rows)


def assurance_lines(db, user_id, today_iso, stamp=False):
    """Deterministic copy for the top of the digest. Never model-written.

    Returns a list of plain sentences. Empty when there is no active
    calendar, or when every school is past its one-time announcement
    and no unreported change exists. stamp=True writes announced_at /
    reported_at — live 2.0 send only, never shadows.
    """
    try:
        cals = db.list_school_calendars_for_user(user_id) or []
    except Exception as e:
        print('[school-calendar] assurance list failed: %s' % e)
        return []
    lines = []
    for cal in cals:
        if (cal.get('status') or '') != 'active':
            continue
        cal_id = cal.get('id')
        name = (cal.get('school_name') or cal.get('school_key') or '').strip()
        announced = False
        try:
            announced = db.school_calendar_announced(user_id, cal_id)
        except Exception as e:
            print('[school-calendar] announcement read skipped: %s' % e)
        if not announced:
            if not school_calendar_assurance_enabled():
                # Hold the intro (and the stamp). Change notices wait until
                # the first real announcement; that is intentional.
                continue
            n = _structure_count_30d(db, cal_id, today_iso)
            lines.append(announcement_copy(name, n))
            if stamp:
                try:
                    db.stamp_school_calendar_announcement(user_id, cal_id)
                except Exception as e:
                    print('[school-calendar] announcement stamp skipped: %s' % e)
            continue
        try:
            pending = db.list_unreported_school_calendar_changes(cal_id) or []
        except Exception as e:
            print('[school-calendar] change read skipped: %s' % e)
            pending = []
        if not pending:
            continue
        ids = []
        for ch in pending:
            lines.append(change_copy(name, ch))
            if ch.get('id') is not None:
                ids.append(ch['id'])
        if stamp and ids:
            try:
                db.mark_school_calendar_changes_reported(ids)
            except Exception as e:
                print('[school-calendar] change stamp skipped: %s' % e)
    return lines

