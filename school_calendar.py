"""School calendar spine for Digest 2.0 (2026-08-15).

School-scoped shared ICS / published dates. Founder-only while
SCHOOL_CALENDAR_SPINE is off-by-default. Injects closure kinds into
the 2.0 Remember block so childcare-planning dates show 30 days out.

Sunset: widen allowlist to friendlies after the founder has 2 clean
weeks, then fleet once the coverage ledger is green for those schools;
the flag retires when calendar setup is a real onboarding surface.

Stress-test 2026-08-15: ECFS `?ical=1` is public but it is the WordPress
EVENTS calendar (coffee with principals), not the academic closure
calendar. Closures live on the public short calendar page
https://www.ecfs.org/ecfs-short-calendar/. A feed is preferred; a
school with published dates but no academic ICS uses set-dates
(source='web'). HTML / login-wall responses never get parsed.
"""
import os
import re
from datetime import datetime, timedelta
from urllib.parse import urlparse

FOUNDER_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
})

STRUCTURE_KINDS = frozenset({
    'no_school', 'half_day', 'pd_day', 'conference', 'first_last_day',
})
VALID_KINDS = STRUCTURE_KINDS | {'event', 'break'}
VALID_SOURCES = frozenset({'email_link', 'web', 'manual', 'user_upload'})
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
    ]
    urls = []
    for host in hosts:
        for path in paths:
            urls.append('https://%s%s' % (host, path))
    return urls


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


def refresh_for_user(db, user_id):
    """Fetch stale active ICS feeds for this user's schools. Non-fatal."""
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
        if not looks_like_ics_url(url):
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
        result = fetch_ics(url)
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
        try:
            n = db.replace_school_calendar_events(cal['id'], result.events)
            db.touch_school_calendar(
                cal['id'], status='active', last_error='', fetched=True)
            refreshed += 1
            print('[school-calendar] refreshed %s events=%s' % (
                cal.get('school_key'), n))
        except Exception as e:
            errors += 1
            print('[school-calendar] upsert failed (non-fatal): %s' % e)
    return {'refreshed': refreshed, 'skipped': skipped, 'errors': errors}


def apply_dates(db, school_key_raw, school_name, dates, source='web',
                feed_url=''):
    """Upsert a calendar row and its dated events. Returns the calendar dict."""
    key = school_key(school_key_raw) or school_key(school_name)
    if not key:
        raise ValueError('missing school_key')
    cal_id = db.upsert_school_calendar(
        school_key=key,
        school_name=school_name or school_key_raw,
        feed_url=feed_url or '',
        source=source if source in VALID_SOURCES else 'web',
        status='active',
    )
    rows = []
    for d in dates or []:
        date = (d.get('date') or '')[:10]
        title = (d.get('title') or '').strip()
        if not date or not title:
            continue
        kind = d.get('kind') or classify(title)
        if kind not in VALID_KINDS:
            kind = classify(title)
        rows.append({
            'date': date,
            'end_date': (d.get('end_date') or None),
            'title': title,
            'kind': kind,
            'raw_uid': d.get('raw_uid') or '',
        })
    db.replace_school_calendar_events(cal_id, rows, merge=True)
    db.touch_school_calendar(cal_id, status='active', last_error='', fetched=True)
    return db.get_school_calendar_by_key(key)


def coverage_rows(db):
    """Every distinct children.school on active users + resolved calendar."""
    return db.school_calendar_coverage()
