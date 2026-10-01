"""Nightly per-school web search for a public calendar (2026-09-27).

A registered school with no useful near-term dates on file (no calendar,
or one the family's own mail never carried the year for) gets ONE web
search a night, run through the existing school_calendar pipeline for
verification and storage. Customers are never emailed; the founder gets
one combined daily report.

Reuses school_calendar.py end to end: `discover_school` still does the
email/ICS/PDF following, `page_dates_trustworthy` still decides whether a
page's dates are safe to store, `apply_dates` / `_apply_discovery_candidate`
still write the row. This module's only job is finding the RIGHT domain
for a school with no lead at all, with a web search instead of a family's
inbox, and refusing to trust that search past what the identity, state
and campus checks below can prove.

The search runs on ChatGPT (OpenAI's built-in web search) since
2026-09-29, when the Anthropic account was switched off and the first
practice run never searched. `SCHOOL_CALENDAR_SEARCH_VENDOR=anthropic`
puts it back on Anthropic's web search. Only the finding step changed;
every check on what gets saved is the same.

Default OFF (`SCHOOL_CALENDAR_WEB_SEARCH`). A second switch
(`SCHOOL_CALENDAR_WEB_SEARCH_EXECUTE`) has to be on too before a review
is queued. The nightly run never saves a calendar on its own (founder
2026-09-30: she confirms the school is right, and the email includes
the calendar link). With the switch on, each calendar that passes the
checks is parked for her: the nightly email links to a page that shows
who typed the school, what was found, the calendar link, and the days.
Right school saves exactly those days. Wrong means that website is not
suggested again this school year. More than one match: she picks, and
that one is checked the next night (still not saved until she says
Right). With the switch off the whole run is a dry rehearsal: it
searches, verifies, and reports what it WOULD ask her to confirm, and
touches no table, no location overlay, and no search-memory cooldown.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import re
import secrets
import sqlite3
import time
from datetime import datetime, date as date_cls
from urllib.parse import urlparse

import school_calendar

_TRUTHY = ('1', 'true', 'yes', 'on')

# Words that carry no identity of their own, on top of school_calendar's
# own generic-word list -- "PS" and "Preschool" name a KIND of school, not
# a particular one.
_VAGUE_EXTRA = frozenset({'ps', 'preschool'})

# Hosts that are never a school's own site, however plausible the search
# result looks. A bare "google.com" is refused too; only a sites.google.com
# page whose PATH names the school is ever trusted (a hosted site can
# belong to anybody).
_REFUSED_HOSTS = (
    'facebook.com', 'instagram.com', 'greatschools.org', 'niche.com',
    'wikipedia.org', 'yelp.com', 'twitter.com', 'x.com', 'linkedin.com',
    'youtube.com', 'tiktok.com', 'pinterest.com',
    # School-messaging and mail platforms: a family's inbox is full of
    # mail from these, so a sender-domain match on one proves nothing
    # about which school it is.
    'parentsquare.com', 'schoolmessenger.com', 'brightwheel.com',
    'remind.com', 'konstella.com', 'bloomz.com', 'bloomz.net',
    'seesaw.me', 'classdojo.com', 'procareconnect.com', 'finalsite.net',
    'finalsite.com', 'blackbaud.com', 'myschoolapp.com', 'veracross.com',
    'mailchimp.com', 'mcsv.net', 'constantcontact.com', 'sendgrid.net',
    'amazonaws.com', 'microsoft.com', 'outlook.com', 'office.com',
    'eventbrite.com', 'signupgenius.com', 'paperlesspost.com',
    'evite.com', 'smore.com', 'canva.com', 'wixsite.com',
    'squarespace.com',
)

# A rough US timezone -> candidate-state map. Multi-zone states appear
# under every zone they actually touch (TX/FL/IN/TN/KY and similar), per
# the design note; this is a consistency check, not a census.
_TZ_STATES = {
    'America/New_York': {
        'NY', 'NJ', 'CT', 'MA', 'PA', 'ME', 'NH', 'VT', 'RI', 'DE', 'MD',
        'VA', 'WV', 'NC', 'SC', 'GA', 'FL', 'OH', 'MI', 'IN', 'KY', 'DC',
        'TN',
    },
    'America/Detroit': {'MI'},
    'America/Chicago': {
        'IL', 'WI', 'MN', 'IA', 'MO', 'AR', 'LA', 'MS', 'AL', 'TN', 'OK',
        'KS', 'NE', 'SD', 'ND', 'TX', 'IN', 'MI', 'KY', 'FL',
    },
    'America/Denver': {'CO', 'WY', 'MT', 'UT', 'NM', 'ID'},
    'America/Boise': {'ID'},
    'America/Phoenix': {'AZ'},
    'America/Los_Angeles': {'CA', 'WA', 'OR', 'NV'},
    'America/Anchorage': {'AK'},
    'Pacific/Honolulu': {'HI'},
}

MIN_FEED_STRUCTURE = school_calendar.MIN_TRUSTED_STRUCTURE

_WEB_SEARCH_TOOL_TYPES = ('web_search_20260209', 'web_search_20250305')

_UNDETERMINED_PROVIDER_MARKERS = (
    ('missing_api_key', ('anthropic_api_key', 'openai_api_key')),
    ('account_disabled', ('organization has been disabled',
                          'organization_on_hold', 'account_deactivated')),
    ('rate_limited', ('rate limit', '429')),
    ('no_credit', ('credit', 'billing', 'insufficient')),
    ('auth_error', ('authentication', 'invalid x-api-key', '401')),
    ('timeout', ('timed out', 'timeout')),
)

_PLAIN_PROVIDER_ERROR = {
    'missing_api_key': 'the API key is missing',
    'account_disabled': 'the AI account is switched off',
    'auth_error': 'the AI account could not be reached',
    'no_credit': 'the AI account has no credit',
    'rate_limited': 'the AI is being rate limited',
    'timeout': 'the search timed out',
}


# ---------------------------------------------------------------------------
# flags, read at call time
# ---------------------------------------------------------------------------

def _truthy(val):
    return str(val or '').strip().lower() in _TRUTHY


def _env_int(name, default, lo, hi):
    try:
        v = int((os.environ.get(name) or '').strip())
    except (TypeError, ValueError):
        v = int(default)
    return max(lo, min(v, hi))


def web_search_enabled():
    """The nightly tick runs at all. Default OFF."""
    return _truthy(os.environ.get('SCHOOL_CALENDAR_WEB_SEARCH'))


def web_search_execute_enabled():
    """The run may actually store a calendar. NOT chained to the flag
    above on purpose -- the on-demand admin route honours this alone,
    same idiom as COVERAGE_SWEEP_EXECUTE. Default OFF = dry run."""
    return _truthy(os.environ.get('SCHOOL_CALENDAR_WEB_SEARCH_EXECUTE'))


def max_schools():
    return _env_int('SCHOOL_CALENDAR_SEARCH_MAX_SCHOOLS', 20, 1, 60)


def max_seconds():
    return _env_int('SCHOOL_CALENDAR_SEARCH_MAX_SECONDS', 1200, 60, 3000)


def search_vendor():
    """Who runs the search: 'openai' (ChatGPT, the default since
    2026-09-29, when the Anthropic account was switched off and Alix
    said "Rebuild it for ChatGPT") or 'anthropic' (the original path,
    kept as the one-switch rollback)."""
    raw = (os.environ.get('SCHOOL_CALENDAR_SEARCH_VENDOR') or '').strip().lower()
    return 'anthropic' if raw == 'anthropic' else 'openai'


def search_model():
    raw = (os.environ.get('SCHOOL_CALENDAR_SEARCH_MODEL') or '').strip()
    if raw:
        return raw
    if search_vendor() == 'anthropic':
        return 'claude-sonnet-4-6'
    # The model the letter double-check already runs on, so the search
    # rides an account and model we know answer.
    try:
        import llm_client
        return llm_client.check_openai_model()
    except Exception:
        return 'gpt-5.6-sol'


# ---------------------------------------------------------------------------
# small date helpers
# ---------------------------------------------------------------------------

def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date_cls):
        return value
    return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()


def _as_iso(value):
    return _as_date(value).strftime('%Y-%m-%d')


def in_season(today):
    """False June 1 - Aug 14 inclusive. A summer night has nothing worth
    an unattended search: nobody's near-term dates are missing school,
    they are missing summer."""
    d = _as_date(today)
    if d.month in (6, 7):
        return False
    if d.month == 8 and d.day <= 14:
        return False
    return True


def _season_label(today):
    start = school_calendar.academic_year_start(_as_date(today))
    return '%s-%s' % (start.year, start.year + 1)


# ---------------------------------------------------------------------------
# thinness
# ---------------------------------------------------------------------------

def school_needs_search(db, cal, today):
    """A school is THIN when BOTH: nothing structural in the next 60
    days, AND fewer than 3 structure-kind dates from today through July
    31 of the current academic year. No calendar, or an inactive one, is
    thin by definition."""
    if not cal or (cal.get('status') or '') != 'active' or not cal.get('id'):
        return True
    today_iso = _as_iso(today)
    near_end = school_calendar._add_days(today_iso, 60)
    try:
        near = db.get_school_calendar_events(
            cal['id'], start=today_iso, end=near_end,
            kinds=sorted(school_calendar.STRUCTURE_KINDS)) or []
    except Exception:
        return True
    if near:
        return False
    start = school_calendar.academic_year_start(_as_date(today))
    year_end = date_cls(start.year + 1, 7, 31).strftime('%Y-%m-%d')
    try:
        season = db.get_school_calendar_events(
            cal['id'], start=today_iso, end=year_end,
            kinds=sorted(school_calendar.STRUCTURE_KINDS)) or []
    except Exception:
        return True
    return len(season) < 3


# ---------------------------------------------------------------------------
# who to search for tonight
# ---------------------------------------------------------------------------

def _name_too_vague(name):
    words = re.findall(r'[a-z0-9]+', (name or '').lower())
    if not words:
        return True
    distinctive = [w for w in words
                   if w not in school_calendar._GENERIC_SCHOOL_WORDS
                   and w not in _VAGUE_EXTRA]
    return not distinctive


def _best_spelling(names):
    """Most common typed spelling; ties broken alphabetically."""
    if not names:
        return ''
    return sorted(names.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


def _group_schools(db):
    """{school_key: {'names': {spelling: count}, 'user_ids': set,
    'timezones': set, 'grades': set}} over every registered school on an
    active user -- the same population `school_calendar_coverage` reads."""
    groups = {}
    try:
        with db._connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                SELECT c.user_id, TRIM(c.school) AS school,
                       c.current_grade, c.grade
                  FROM children c
                  JOIN users u ON u.id = c.user_id
                 WHERE TRIM(COALESCE(c.school, '')) != ''
                   AND u.is_active = 1
            """).fetchall()
    except Exception as e:
        print('[school-calendar-search] school grouping skipped: %s' % e)
        return {}
    for r in rows:
        school = (r['school'] or '').strip()
        try:
            key = school_calendar.school_key(school)
        except Exception:
            key = ''
        if not key:
            continue
        g = groups.setdefault(key, {'names': {}, 'user_ids': set(),
                                     'timezones': set(), 'grades': set()})
        g['names'][school] = g['names'].get(school, 0) + 1
        g['user_ids'].add(r['user_id'])
        grade = r['current_grade'] if 'current_grade' in r.keys() else None
        if grade in (None, ''):
            grade = r['grade'] if 'grade' in r.keys() else None
        if grade not in (None, ''):
            g['grades'].add(str(grade))
    for g in groups.values():
        for uid in g['user_ids']:
            try:
                user = db.get_user(uid) or {}
            except Exception:
                user = {}
            tz = (user.get('timezone') or '').strip()
            if tz:
                g['timezones'].add(tz)
    return groups


def _sender_domains_for_group(db, user_ids):
    out = set()
    for uid in user_ids or ():
        try:
            out |= school_calendar.sender_domains_for_user(db, uid)
        except Exception:
            pass
    return out


def _recently_searched(entry, today_iso):
    if not entry:
        return False
    ts = str(entry.get('searched_at') or '')[:10]
    if not ts:
        return False
    try:
        last = datetime.strptime(ts, '%Y-%m-%d').date()
        today_d = datetime.strptime(today_iso, '%Y-%m-%d').date()
    except ValueError:
        return False
    return (today_d - last).days < 14


def search_targets(db, today, include_skipped=False):
    """Every distinct registered school worth an unattended search
    tonight, most families first. A school that is not thin, was
    searched in the last 14 days, or whose typed name has no
    distinctive word left after the generic ones are stripped ("PS",
    "Elementary", "School", "Preschool") is left out -- unless
    `include_skipped`, for the admin dry list, which keeps it with a
    `skip_reason` and no wasted `sender_domains` lookup.
    """
    groups = _group_schools(db)
    memory = _load_memory()
    today_iso = _as_iso(today)
    out = []
    for key, g in groups.items():
        name = _best_spelling(g['names'])
        reason = ''
        if len(name) < 2 or _name_too_vague(name):
            reason = 'name_too_vague'
        else:
            try:
                cal = school_calendar.find_calendar(
                    db, name, user_ctx=school_calendar.ANY_FAMILY)
            except Exception:
                cal = None
            if not school_needs_search(db, cal, today_iso):
                reason = 'not_thin'
            elif _recently_searched(memory.get(key), today_iso):
                reason = 'recently_searched'
        entry = memory.get(key) if isinstance(memory.get(key), dict) else {}
        pending = _fresh_check_next(entry, today_iso)
        # She already picked a school. Check that one even inside the
        # two-week cooldown. A school that is no longer thin still waits.
        if pending and reason == 'recently_searched':
            reason = ''
        row = {
            'school_key': key,
            'school': name,
            'user_ids': sorted(g['user_ids']),
            'family_count': len(g['user_ids']),
            'timezones': sorted(g['timezones']),
            'grades': sorted(g['grades']),
            'skip_reason': reason,
        }
        if pending and not reason:
            row['check_next'] = pending
        if not reason:
            row['sender_domains'] = sorted(
                _sender_domains_for_group(db, g['user_ids']))
        if reason and not include_skipped:
            continue
        out.append(row)
    out.sort(key=lambda r: (-r['family_count'], r['school']))
    return out


# ---------------------------------------------------------------------------
# search memory -- one JSON value in app_state, never raises
# ---------------------------------------------------------------------------

def _disk_dir():
    """The persistent disk next to DATABASE_PATH, or the system temp dir
    when there is none (tests, local runs) -- same idiom as
    weather_line._legacy_disk_cache_path and coverage_sweep._marker_dir. Only
    the one-time carry-over reads of the old files use it now."""
    base = os.environ.get('DATABASE_PATH') or ''
    folder = os.path.dirname(base) if base else ''
    if not folder or not os.path.isdir(folder):
        import tempfile
        folder = tempfile.gettempdir()
    return folder


_MEMORY_KEY = 'memory:school_calendar_search'
_LAST_RUN_KEY = 'report:school_calendar_search_last'


def _memory_path():
    """The pre-app_state memory file. Read once, only to carry an old
    memory into the table; nothing writes it any more."""
    return os.path.join(_disk_dir(), 'school_calendar_searches.json')


def _load_memory():
    try:
        import app_state
        app_state.migrate_legacy_json_file(_MEMORY_KEY, _memory_path())
        data = app_state.get_json(_MEMORY_KEY, {})
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_memory(memory):
    try:
        import app_state
        app_state.set_json(_MEMORY_KEY, memory)
    except Exception as e:
        print('[school-calendar-search] memory not saved (non-fatal): %s' % e)


def _run_now_marker_path():
    """The pre-app_state dot-file. Read once, only to carry an old value
    into the table; nothing writes it any more."""
    return os.path.join(_disk_dir(), '.school_calendar_search_run_now')


_RUN_NOW_KEY = 'run_now:school_calendar_search'
_DAY_KEY = 'day_claim:school_calendar_search'


def pending_run_now_token():
    """SCHOOL_CALENDAR_WEB_SEARCH_RUN_NOW if it has not been honoured
    yet, else ''. Peeked before the quiet-window test and spent only
    after it passes, so a token set during a send wave still fires
    overnight instead of being consumed by a run that never happened."""
    token = (os.environ.get('SCHOOL_CALENDAR_WEB_SEARCH_RUN_NOW') or '').strip()
    if not token:
        return ''
    try:
        import app_state
        app_state.migrate_legacy_file(_RUN_NOW_KEY, _run_now_marker_path())
        if app_state.get(_RUN_NOW_KEY) == token:
            return ''
    except Exception:
        pass
    return token


def consume_run_now(token):
    if not token:
        return False
    try:
        import app_state
        return bool(app_state.claim(_RUN_NOW_KEY, str(token)))
    except Exception:
        return False


def _day_claim_path():
    """The pre-app_state dot-file for the day claim (migration read only)."""
    return os.path.join(_disk_dir(), '.school_calendar_search_day')


def claim_today(now_utc=None):
    """One sweep a night, however often the tick fires."""
    day = (now_utc or datetime.utcnow()).strftime('%Y-%m-%d')
    try:
        import app_state
        app_state.migrate_legacy_file(_DAY_KEY, _day_claim_path())
        return bool(app_state.claim(_DAY_KEY, day))
    except Exception:
        return True


def _quiet_window(now_utc):
    """Reuse the measured quiet band, same idiom as coverage_sweep."""
    try:
        from digest_qa import quiet_window_state
        return quiet_window_state(now_utc)
    except Exception as e:
        print('[school-calendar-search] quiet-window read failed, allowing: %s' % e)
        return True, 'quiet-window helper unavailable'


# ---------------------------------------------------------------------------
# the web search itself
# ---------------------------------------------------------------------------

def _states_for_timezones(timezones):
    out = set()
    for tz in timezones or ():
        out |= _TZ_STATES.get(tz, set())
    return out


def _build_prompt(school, hints, as_of=None):
    tz_list = sorted(set(hints.get('timezones') or ()))
    states = sorted(_states_for_timezones(tz_list))
    grades = sorted(str(g) for g in (hints.get('grades') or ()) if g not in (None, ''))
    domains = sorted(hints.get('sender_domains') or ())
    year = _season_label(as_of or datetime.utcnow().date())
    lines = [
        'A parent has a child registered at a school she typed as '
        '"%s".' % school,
        'Find that school\'s OFFICIAL website and its current %s academic '
        'calendar: days off, holidays, half days, and conferences.' % year,
    ]
    if states:
        lines.append('The family most likely lives in one of these states: '
                     '%s.' % ', '.join(states))
    if grades:
        lines.append('Registered grade(s): %s.' % ', '.join(grades))
    if domains:
        lines.append("Email domains DailyNest has already seen from this "
                     "family's inbox: %s." % ', '.join(domains))
    lines.append(
        'List EVERY plausible distinct school with that name you actually '
        'find, so a person can tell them apart if there is more than one '
        '(a common name is a real school in many states). Never invent a '
        'URL you did not find. Reply with ONLY a JSON object, no other '
        'text, of exactly this shape:\n'
        '{"candidates": [{"name": "", "official_website": "", '
        '"street_address": "", "city": "", "state": "XX", "zip": "", '
        '"campuses": [], "calendar_urls": [], '
        '"calendar_is_login_only": false}], "notes": ""}')
    return '\n'.join(lines)


def _client_for_search(client=None):
    if client is not None:
        return client
    import anthropic
    key = (os.environ.get('ANTHROPIC_API_KEY') or '').strip()
    if not key:
        raise RuntimeError('ANTHROPIC_API_KEY is missing')
    # Deliberately the plain SDK, never llm_client.make_client -- that
    # can remap to Grok when ONESHOT_XAI_ENABLED is on, and a nightly
    # background search has no business riding a live-letter vendor
    # flip. Retries are ours to control (max_retries=0): a 400 rejecting
    # the tool type needs the SAME request retried with the OTHER tool
    # type, not the SDK silently retrying the same doomed one.
    return anthropic.Anthropic(api_key=key, timeout=90.0, max_retries=0)


def _rejects_tool_type(exc):
    """A 400 naming the tool itself, not some other bad-request cause."""
    status = getattr(exc, 'status_code', None)
    msg = str(exc).lower()
    looks_400 = status == 400 or (status is None and '400' in msg)
    if not looks_400:
        return False
    return 'web_search' in msg or 'tool' in msg or 'invalid_request' in msg


def _classify_provider_error(exc):
    msg = str(exc).lower()
    for label, markers in _UNDETERMINED_PROVIDER_MARKERS:
        if any(m in msg for m in markers):
            return label
    try:
        import llm_client
        if llm_client.is_timeout_error(exc):
            return 'timeout'
    except Exception:
        pass
    return 'error: %s' % exc


def _send_with_pauses(client, model, system, messages, tools, max_tokens):
    """Resend on stop_reason='pause_turn' (the server paused a long
    multi-search turn and wants the accumulated content back), at most
    twice more -- three calls total."""
    import claude_usage
    msgs = list(messages)
    resp = None
    for _ in range(3):
        resp = claude_usage.timed_create(
            client, 'school_calendar_search', model=model, system=system,
            max_tokens=max_tokens, tools=tools, messages=msgs)
        if getattr(resp, 'stop_reason', None) != 'pause_turn':
            return resp
        msgs = msgs + [{'role': 'assistant', 'content': resp.content}]
    return resp


def _collect_seen_urls(resp):
    """Every URL a `web_search_tool_result` block actually returned. A
    server-tool error arrives as that block's `.content` being an
    object with `.error_code` rather than a list -- never a URL, never
    raised, just skipped."""
    urls = []
    for block in getattr(resp, 'content', None) or []:
        if getattr(block, 'type', None) != 'web_search_tool_result':
            continue
        content = getattr(block, 'content', None)
        if isinstance(content, (list, tuple)):
            for item in content:
                url = getattr(item, 'url', None)
                if url:
                    urls.append(url)
    return urls


def _final_text(resp):
    blocks = [b for b in (getattr(resp, 'content', None) or [])
             if getattr(b, 'type', None) == 'text']
    if not blocks:
        return ''
    return getattr(blocks[-1], 'text', '') or ''


def _parse_json_object(text):
    text = (text or '').strip()
    text = re.sub(r'^```(?:json)?\s*', '', text)
    text = re.sub(r'\s*```\s*$', '', text)
    start = text.find('{')
    end = text.rfind('}')
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except Exception:
        return None


_SEARCH_SYSTEM = ('You research K-12 schools using web search. You report '
                  'only what you actually found, and you never invent a URL.')


def web_search(school, hints, client=None, model=None, as_of=None,
               vendor=None):
    """One model call with that vendor's own web search tool.

    Returns (parsed_dict_or_None, seen_urls, error). `error` is set only
    when the PROVIDER failed (auth, credit, rate limit, timeout, a
    missing key, a switched-off account); a call that succeeds but
    returns no parseable JSON is not a provider error -- it reads as
    `not_found` downstream. `seen_urls` is only what the search itself
    returned, so verify() can refuse a site the model made up."""
    hints = hints or {}
    vendor = vendor or search_vendor()
    model = model or search_model()
    prompt = _build_prompt(school, hints, as_of=as_of)
    if vendor == 'anthropic':
        return _anthropic_web_search(prompt, client, model)
    return _openai_web_search(prompt, client, model)


# ---------------------------------------------------------------------------
# ChatGPT (OpenAI Responses API, built-in web_search tool)
# ---------------------------------------------------------------------------

def _openai_client_for_search(client=None):
    if client is not None:
        return client
    import openai
    key = (os.environ.get('OPENAI_API_KEY') or '').strip()
    if not key:
        raise RuntimeError('OPENAI_API_KEY is missing')
    # Retries are ours (max_retries=0), same reason as the Anthropic path.
    return openai.OpenAI(api_key=key, timeout=180.0, max_retries=0)


def _openai_rejects_include(exc):
    """A 400 about the `include` field alone: retry without the sources."""
    status = getattr(exc, 'status_code', None)
    msg = str(exc).lower()
    return (status == 400 or '400' in msg) and 'include' in msg


def _openai_seen_urls(resp):
    """Every URL the search returned or opened, plus every page the
    answer cites. Never the model's own prose."""
    urls = []
    for item in getattr(resp, 'output', None) or []:
        kind = getattr(item, 'type', None)
        if kind == 'web_search_call':
            action = getattr(item, 'action', None)
            for src in getattr(action, 'sources', None) or []:
                url = getattr(src, 'url', None)
                if url:
                    urls.append(url)
            url = getattr(action, 'url', None)
            if url:
                urls.append(url)
        elif kind == 'message':
            for part in getattr(item, 'content', None) or []:
                for ann in getattr(part, 'annotations', None) or []:
                    if getattr(ann, 'type', None) == 'url_citation':
                        url = getattr(ann, 'url', None)
                        if url:
                            urls.append(url)
    return urls


def _openai_final_text(resp):
    text = getattr(resp, 'output_text', None)
    if isinstance(text, str) and text.strip():
        return text
    parts = []
    for item in getattr(resp, 'output', None) or []:
        if getattr(item, 'type', None) != 'message':
            continue
        for part in getattr(item, 'content', None) or []:
            if getattr(part, 'type', None) == 'output_text':
                parts.append(getattr(part, 'text', '') or '')
    return ''.join(parts)


def _openai_web_search(prompt, client, model):
    import claude_usage
    try:
        openai_client = _openai_client_for_search(client)
    except Exception as e:
        return None, [], _classify_provider_error(e)
    kwargs = dict(
        model=model, instructions=_SEARCH_SYSTEM, input=prompt,
        tools=[{'type': 'web_search'}],
        include=['web_search_call.action.sources'],
        # A reasoning model spends its thinking out of this same budget.
        max_output_tokens=16000,
    )
    resp = None
    for _ in range(2):
        started = time.monotonic()
        try:
            resp = openai_client.responses.create(**kwargs)
        except Exception as e:
            claude_usage.log_failure(e, 'school_calendar_search', model=model,
                                     provider='openai', started=started)
            if 'include' in kwargs and _openai_rejects_include(e):
                kwargs.pop('include')
                continue
            return None, [], _classify_provider_error(e)
        claude_usage.log(resp, 'school_calendar_search', model=model,
                         provider='openai', started=started)
        break
    if resp is None:
        return None, [], 'error: no response'
    return _parse_json_object(_openai_final_text(resp)), _openai_seen_urls(resp), None


# ---------------------------------------------------------------------------
# Anthropic (the original path; SCHOOL_CALENDAR_SEARCH_VENDOR=anthropic)
# ---------------------------------------------------------------------------

def _anthropic_web_search(prompt, client, model):
    try:
        anthropic_client = _client_for_search(client)
    except Exception as e:
        return None, [], _classify_provider_error(e)

    system = _SEARCH_SYSTEM
    messages = [{'role': 'user', 'content': prompt}]

    resp = None
    last_err = None
    for tool_type in _WEB_SEARCH_TOOL_TYPES:
        tools = [{'type': tool_type, 'name': 'web_search', 'max_uses': 5}]
        try:
            resp = _send_with_pauses(
                anthropic_client, model, system, messages, tools, 4000)
            last_err = None
            break
        except Exception as e:
            last_err = e
            if not _rejects_tool_type(e):
                break
    if last_err is not None:
        return None, [], _classify_provider_error(last_err)

    seen_urls = _collect_seen_urls(resp)
    parsed = _parse_json_object(_final_text(resp))
    return parsed, seen_urls, None


# ---------------------------------------------------------------------------
# verification -- pure, no network
# ---------------------------------------------------------------------------

def _hostname(url):
    try:
        p = urlparse(url if '://' in (url or '') else 'https://' + (url or ''))
        return (p.hostname or '').lower()
    except Exception:
        return ''


def _url_path(url):
    try:
        p = urlparse(url if '://' in (url or '') else 'https://' + (url or ''))
        return (p.path or '').lower()
    except Exception:
        return ''


def _official_domain(url):
    if not url or not isinstance(url, str):
        return ''
    host = _hostname(url)
    if not host:
        host = url.strip().lower()
    host = host.strip().lower()
    if host.startswith('www.'):
        host = host[4:]
    if not host or '.' not in host:
        return ''
    return host


def _refused_host(url, domain, school):
    d = (domain or '').lower()
    if not d:
        return True
    if d in school_calendar._PERSONAL_MAIL_DOMAINS:
        return True
    if any(d == h or d.endswith('.' + h) for h in _REFUSED_HOSTS):
        return True
    if d == 'google.com' or d.endswith('.google.com'):
        if 'sites.google.com' not in d:
            return True
        words = [w for w in re.findall(r'[a-z0-9]+', (school or '').lower())
                 if w not in school_calendar._GENERIC_SCHOOL_WORDS]
        path = _url_path(url)
        if not words or not any(w in path for w in words):
            return True
    return False


def _identity_ok(website_url, school, hints, seen_hosts=()):
    """school_calendar.inbox_school_domain([domain], school) recognizes
    it (a curated preset / guessed domain, or the school's own
    distinctive name inside the host), OR the family's own mail comes
    from that domain AND the search itself returned a page on it. The
    second half needs both: a sender match alone would let any
    organisation the family hears from pass as their school, and a
    model-named site the search never showed is a guess."""
    domain = _official_domain(website_url)
    if not domain or _refused_host(website_url, domain, school):
        return False
    if school_calendar.inbox_school_domain([domain], school):
        return True
    sender_domains = hints.get('sender_domains') or ()
    if school_calendar._domain_hit(sender_domains, [domain]):
        if any(_domain_match(h, domain) for h in (seen_hosts or ())):
            return True
    return False


def _state_consistent(state, timezones):
    state = (state or '').strip().upper()
    if not state:
        return True
    for tz in timezones or ():
        allowed = _TZ_STATES.get(tz)
        if allowed is None:
            continue
        if state not in allowed:
            return False
    return True


def _campus_matches(campuses, school):
    words = set(re.findall(r'[a-z0-9]+', (school or '').lower()))
    for camp in campuses or ():
        camp_words = set(
            w for w in re.findall(r'[a-z0-9]+', str(camp or '').lower())
            if w not in school_calendar._GENERIC_SCHOOL_WORDS)
        if camp_words and camp_words & words:
            return True
    return False


def _domain_match(host, domain):
    h = (host or '').lower()
    if h.startswith('www.'):
        h = h[4:]
    d = (domain or '').lower()
    return bool(d) and (h == d or h.endswith('.' + d))


def _same_site(host, domain):
    """The official host, a subdomain of it, or its parent (a school at
    lincoln.district.org whose calendar lives on district.org). A parent
    must itself look like a site (two labels or more), never a bare
    'org'."""
    h = (host or '').lower()
    if h.startswith('www.'):
        h = h[4:]
    if _domain_match(h, domain):
        return True
    d = (domain or '').lower()
    return bool(h) and h.count('.') >= 1 and d.endswith('.' + h)


def _urls_on_site(urls, domain):
    kept = []
    for u in urls or []:
        if isinstance(u, str) and u.strip() and _same_site(_hostname(u), domain):
            kept.append(u.strip())
    return kept


def _search_choice(cand, domain, label):
    """One school a founder can pick when the search found more than one."""
    cand = cand or {}
    return {
        'name': label or cand.get('name') or domain,
        'domain': domain or '',
        'website': cand.get('official_website') or '',
        'state': (cand.get('state') or '').strip().upper(),
        'calendar_urls': _urls_on_site(cand.get('calendar_urls'), domain),
    }


def verify(school, hints, parsed, seen_urls):
    """Decide whether a web-search reply proves ONE right school.

    outcome in: verified / ambiguous / wrong_state / no_official_site /
    login_only / not_found. A 'verified' result never fabricates a
    calendar URL: each one is kept only when it sits on the official
    domain or was itself returned by the search tool.
    """
    hints = hints or {}
    parsed = parsed if isinstance(parsed, dict) else {}
    candidates = [c for c in (parsed.get('candidates') or []) if isinstance(c, dict)]
    seen_urls = set(seen_urls or ())
    seen_hosts = {_hostname(u) for u in seen_urls if u}
    timezones = hints.get('timezones') or ()

    identity_pass = []
    for cand in candidates:
        website = cand.get('official_website') or ''
        if _identity_ok(website, school, hints, seen_hosts):
            identity_pass.append((cand, _official_domain(website)))

    if not identity_pass:
        return {'outcome': 'no_official_site' if candidates else 'not_found'}

    state_pass = [(c, d) for c, d in identity_pass
                  if _state_consistent(c.get('state'), timezones)]
    if not state_pass:
        return {'outcome': 'wrong_state',
                'candidates': ['%s (%s)' % (c.get('name') or d,
                                            c.get('state') or '?')
                               for c, d in identity_pass]}

    campus_pass = []
    for cand, domain in state_pass:
        campuses = cand.get('campuses') or []
        if isinstance(campuses, list) and len(campuses) > 1:
            if not _campus_matches(campuses, school):
                continue
        campus_pass.append((cand, domain))

    if not campus_pass:
        names = []
        choices = []
        for c, d in state_pass:
            for camp in (c.get('campuses') or []):
                label = '%s: %s' % (c.get('name') or d, camp)
                names.append(label)
                choices.append(_search_choice(c, d, label))
        return {'outcome': 'ambiguous', 'candidates': names,
                'choices': choices}
    if len(campus_pass) > 1:
        choices = [_search_choice(c, d, c.get('name') or d)
                   for c, d in campus_pass]
        return {'outcome': 'ambiguous',
                'candidates': [c.get('name') or d for c, d in campus_pass],
                'choices': choices}

    cand, domain = campus_pass[0]
    calendar_urls, dropped = [], 0
    for u in (cand.get('calendar_urls') or []):
        if not isinstance(u, str) or not u.strip():
            continue
        # On the school's own site only. A page elsewhere that the search
        # happened to show may be another school's calendar; an embedded
        # Google Doc on the school's own page is still followed, one hop,
        # by discover_school itself.
        if _same_site(_hostname(u), domain):
            calendar_urls.append(u)
        else:
            dropped += 1

    if cand.get('calendar_is_login_only') and not calendar_urls:
        return {'outcome': 'login_only', 'domain': domain,
                'name': cand.get('name') or school}

    zip_raw = str(cand.get('zip') or '')[:5]
    return {
        'outcome': 'verified',
        'domain': domain,
        'name': cand.get('name') or school,
        'city': cand.get('city') or '',
        'state': (cand.get('state') or '').strip().upper(),
        'zip': zip_raw if re.match(r'^\d{5}$', zip_raw) else '',
        'calendar_urls': calendar_urls,
        'dropped_urls': dropped,
        'street_address': cand.get('street_address') or '',
    }


def zip_verified(zip_code, domain, http_get=None):
    """Does the exact 5-digit ZIP appear in the official homepage, /contact
    or /about text? Reuses school_calendar.fetch_document_text so a test
    can stub it exactly the way tests/test_school_calendar.py already
    does, with no fake HTTP transport required."""
    zip_code = str(zip_code or '')[:5]
    if not re.match(r'^\d{5}$', zip_code) or not domain:
        return False
    for path in ('', '/contact', '/about'):
        url = 'https://%s%s' % (domain, path)
        try:
            text, outcome = school_calendar.fetch_document_text(
                url, http_get=http_get)
        except Exception:
            continue
        if outcome == 'ok' and zip_code in (text or ''):
            return True
    return False


# ---------------------------------------------------------------------------
# store what verified
# ---------------------------------------------------------------------------

def _feed_trustworthy(dates, as_of):
    """A feed found by SEARCH must carry at least three days off, half
    days or conferences inside THIS school year (Aug 1 - Jul 31), even
    though discover_school's own feed path asks for none -- a search
    result is not as trusted as mail the family actually received. A
    real ICS feed spans several years and hundreds of rows, so the
    page rule's 80-row cap is not applied here; a feed of last year
    alone fails."""
    start = school_calendar.academic_year_start(
        _as_date(as_of) if as_of else datetime.utcnow().date())
    lo = start.strftime('%Y-%m-%d')
    hi = date_cls(start.year + 1, 7, 31).strftime('%Y-%m-%d')
    n = 0
    for d in dates or []:
        if not isinstance(d, dict):
            continue
        if d.get('kind') not in school_calendar.STRUCTURE_KINDS:
            continue
        day = str(d.get('date') or '')[:10]
        if lo <= day <= hi:
            n += 1
    return n >= MIN_FEED_STRUCTURE


def _public_dates(dates):
    """The days the review page shows and Right school writes back.
    Nothing else from the crawl rides along."""
    out = []
    for d in dates or []:
        if not isinstance(d, dict):
            continue
        day = str(d.get('date') or '')[:10]
        if not day:
            continue
        row = {
            'date': day,
            'title': str(d.get('title') or '')[:180],
            'kind': str(d.get('kind') or '')[:40],
        }
        end = str(d.get('end_date') or '')[:10]
        if end and end != day:
            row['end_date'] = end
        out.append(row)
        if len(out) >= 120:
            break
    return out


def fetch_and_store(db, school, verified, execute, as_of, http_get=None,
                    pdf_http_get=None, claude_call=None):
    """Follow the verified domain/URLs through discover_school. A
    passing calendar is NOT stored here, even when execute is on: the
    founder confirms it first. Thinness is re-checked BOTH before doing
    any of this work (a school that gained upcoming dates since the
    nightly list was built needs no search at all) AND again right
    before the result is offered (a slow discovery run must not offer a
    calendar another job already filled) -- a calendar with upcoming
    structure dates is never overwritten either way."""
    verified = verified or {}
    today_iso = _as_iso(as_of) if as_of else _as_iso(datetime.utcnow().date())

    def _still_thin():
        try:
            existing = school_calendar.find_calendar(
                db, school, user_ctx=school_calendar.ANY_FAMILY)
        except Exception:
            existing = None
        return school_needs_search(db, existing, today_iso)

    if not _still_thin():
        return {'outcome': 'skipped_no_longer_thin', 'stored': False}

    domain = verified.get('domain') or ''
    extra_pages = list(verified.get('calendar_urls') or [])
    result = school_calendar.discover_school(
        db, school, domain=domain or None, execute=False,
        include_candidate=True, http_get=http_get, pdf_http_get=pdf_http_get,
        claude_call=claude_call, as_of=as_of, extra_pages=extra_pages)
    outcome = result.get('outcome')
    winner = result.get('_candidate')

    if not _still_thin():
        return {'outcome': 'skipped_no_longer_thin', 'stored': False}

    ready_dates = None
    source_url = ''
    n_structure = 0
    if outcome == 'found_feed' and winner:
        dates = winner.get('dates') or []
        if not _feed_trustworthy(dates, as_of):
            return {'outcome': 'failed_check', 'stored': False,
                    'reason': 'feed_year_or_count',
                    'source_url': winner.get('url')}
        ready_dates = dates
        source_url = winner.get('url') or ''
        n_structure = winner.get('n_structure') or 0
    elif outcome in ('found_pdf', 'found_html') and winner:
        cleaned = school_calendar.clean_page_dates(winner.get('dates'))
        if not school_calendar.page_dates_trustworthy(cleaned, as_of):
            return {'outcome': 'failed_check', 'stored': False,
                    'reason': 'page_year_or_count',
                    'source_url': winner.get('url')}
        ready_dates = cleaned
        source_url = winner.get('url') or ''
        n_structure = school_calendar._n_structure(cleaned)
    elif outcome in ('found_pdf', 'found_html', 'found_pdf_unparsed'):
        return {'outcome': 'no_dates_on_page', 'stored': False}
    else:
        return {'outcome': 'nothing', 'stored': False}

    # A passing calendar is never written here. Execute only means the
    # founder can be asked; Right school on the review page is the save.
    payload = {
        'stored': False,
        'n': len(ready_dates),
        'n_structure': n_structure,
        'source_url': source_url,
        'dates': _public_dates(ready_dates),
        'found_name': verified.get('name') or '',
        'domain': domain,
        'city': verified.get('city') or '',
        'state': verified.get('state') or '',
        'zip': verified.get('zip') or '',
        'zip_ok': False,
    }
    if not execute:
        payload['outcome'] = 'would_save'
        return payload
    zip_code = verified.get('zip')
    if zip_code and domain and zip_verified(zip_code, domain, http_get=http_get):
        payload['zip_ok'] = True
    payload['outcome'] = 'needs_confirm'
    return payload


# ---------------------------------------------------------------------------
# founder confirms before anything is saved
# ---------------------------------------------------------------------------

_REVIEWS_KEY = 'reviews:school_calendar_confirm'


def _season_end_iso(today):
    start = school_calendar.academic_year_start(_as_date(today))
    return date_cls(start.year + 1, 7, 31).strftime('%Y-%m-%d')


def _load_reviews():
    try:
        import app_state
        data = app_state.get_json(_REVIEWS_KEY, {})
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_reviews(reviews):
    try:
        import app_state
        app_state.set_json(_REVIEWS_KEY, reviews)
    except Exception as e:
        print('[school-calendar-search] review not saved (non-fatal): %s' % e)


def _prune_reviews(reviews):
    """Drop finished reviews after 30 days and pending ones after 90,
    so a nightly queue cannot grow without a bound."""
    today = datetime.utcnow().date()
    for tok in list(reviews.keys()):
        row = reviews.get(tok)
        if not isinstance(row, dict):
            reviews.pop(tok, None)
            continue
        try:
            created = datetime.strptime(
                str(row.get('created_at') or '')[:10], '%Y-%m-%d').date()
        except ValueError:
            continue
        age = (today - created).days
        pending = (row.get('status') or '') == 'pending'
        if (pending and age > 90) or (not pending and age > 30):
            reviews.pop(tok, None)


def _review_secret():
    return os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')


def review_sig(token):
    payload = ('school_cal_review:%s' % (token or '')).encode('utf-8')
    return hmac.new(_review_secret(), payload, hashlib.sha256).hexdigest()[:32]


def verify_review_token(token, sig):
    if not token or not sig:
        return False
    return hmac.compare_digest(review_sig(token), str(sig))


def signed_review_url(token, base_url=None):
    if not token:
        return ''
    base = (base_url or os.environ.get('BASE_URL') or 'https://dailynest.io').rstrip('/')
    return '%s/school-calendar/review/%s?t=%s' % (base, token, review_sig(token))


def _put_review(review):
    reviews = _load_reviews()
    token = review.get('token') or ''
    key = review.get('school_key') or ''
    kind = review.get('kind') or ''
    if review.get('status') == 'pending':
        for tok, old in list(reviews.items()):
            if (tok != token and isinstance(old, dict)
                    and old.get('school_key') == key
                    and old.get('kind') == kind
                    and old.get('status') == 'pending'):
                old['status'] = 'replaced'
    reviews[token] = review
    _prune_reviews(reviews)
    _save_reviews(reviews)
    return review


def get_review(token):
    row = _load_reviews().get(token or '')
    return row if isinstance(row, dict) else None


def families_who_typed(db, user_ids, school_key):
    """Who typed this school, so the review page can say which family."""
    out = []
    seen = set()
    for uid in user_ids or ():
        try:
            user = db.get_user(uid) or {}
        except Exception:
            user = {}
        email = (user.get('email') or '').strip()
        spellings = []
        try:
            kids = db.get_user_children(uid) or []
        except Exception:
            kids = []
        for kid in kids:
            if not isinstance(kid, dict):
                continue
            school = (kid.get('school') or '').strip()
            if not school:
                continue
            try:
                kid_key = school_calendar.school_key(school)
            except Exception:
                kid_key = ''
            if school_key and kid_key != school_key:
                continue
            if school not in spellings:
                spellings.append(school)
        mark = (email, tuple(spellings))
        if mark in seen:
            continue
        seen.add(mark)
        if email or spellings:
            out.append({'email': email, 'schools': spellings})
    return out


def _active_rejected_domains(entry, today):
    today_iso = _as_iso(today)
    out = set()
    if not isinstance(entry, dict):
        return out
    for row in entry.get('rejected') or []:
        if not isinstance(row, dict):
            continue
        domain = (row.get('domain') or '').strip().lower()
        until = str(row.get('until') or '')
        if domain and until and today_iso <= until:
            out.add(domain)
    return out


def _check_next_payload(choice):
    choice = choice or {}
    return {
        'domain': choice.get('domain') or '',
        'name': choice.get('name') or '',
        'website': choice.get('website') or '',
        'state': choice.get('state') or '',
        'calendar_urls': list(choice.get('calendar_urls') or []),
        'picked_at': datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S'),
    }


def _fresh_check_next(entry, today_iso):
    """A pick older than 7 days is dropped. She can be asked again."""
    if not isinstance(entry, dict):
        return None
    pending = entry.get('check_next')
    if not isinstance(pending, dict) or not pending.get('domain'):
        return None
    picked = str(pending.get('picked_at') or '')[:10]
    try:
        age = (datetime.strptime(today_iso, '%Y-%m-%d').date()
               - datetime.strptime(picked, '%Y-%m-%d').date()).days
    except ValueError:
        return pending
    if age > 7:
        return None
    return pending


def _without_rejected(school_key, found, today):
    """A website she already called wrong is not offered again this year."""
    found = found or {}
    entry = _load_memory().get(school_key)
    rejected = _active_rejected_domains(entry, today)
    if not rejected:
        return found
    outcome = found.get('outcome')
    if outcome == 'verified':
        domain = (found.get('domain') or '').strip().lower()
        if domain in rejected:
            return {'outcome': 'already_wrong', 'domain': domain}
        return found
    if outcome != 'ambiguous':
        return found
    choices = [c for c in (found.get('choices') or [])
               if (c.get('domain') or '').strip().lower() not in rejected]
    if not choices:
        return {'outcome': 'already_wrong'}
    if len(choices) == 1:
        return {'outcome': 'check_remaining', 'choice': choices[0]}
    return {
        'outcome': 'ambiguous',
        'candidates': [c.get('name') or '' for c in choices],
        'choices': choices,
    }


def queue_confirm_review(db, target, stored):
    target = target or {}
    stored = stored or {}
    token = secrets.token_urlsafe(18)
    review = {
        'token': token,
        'kind': 'confirm',
        'status': 'pending',
        'created_at': datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S'),
        'school_key': target.get('school_key') or '',
        'typed_school': target.get('school') or '',
        'found_name': stored.get('found_name') or '',
        'domain': stored.get('domain') or '',
        'city': stored.get('city') or '',
        'state': stored.get('state') or '',
        'zip': stored.get('zip') or '',
        'zip_ok': bool(stored.get('zip_ok')),
        'source_url': stored.get('source_url') or '',
        'dates': list(stored.get('dates') or []),
        'families': families_who_typed(
            db, target.get('user_ids') or [], target.get('school_key') or ''),
        'url': signed_review_url(token),
    }
    return _put_review(review)


def queue_pick_review(db, target, choices):
    target = target or {}
    token = secrets.token_urlsafe(18)
    review = {
        'token': token,
        'kind': 'pick',
        'status': 'pending',
        'created_at': datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S'),
        'school_key': target.get('school_key') or '',
        'typed_school': target.get('school') or '',
        'choices': list(choices or []),
        'families': families_who_typed(
            db, target.get('user_ids') or [], target.get('school_key') or ''),
        'url': signed_review_url(token),
    }
    return _put_review(review)


def _record_checked(target, found, today, execute, row, summary, db,
                    http_get, pdf_http_get, claude_call):
    """Read the calendar for one already-chosen school. Never saves it."""
    target = target or {}
    found = found or {}
    school = target.get('school') or found.get('name') or ''
    stored = fetch_and_store(
        db, school, found, execute, today,
        http_get=http_get, pdf_http_get=pdf_http_get,
        claude_call=claude_call)
    row.update(stored)
    row['domain'] = found.get('domain') or stored.get('domain') or ''
    row['city'] = found.get('city') or stored.get('city') or ''
    row['state'] = found.get('state') or stored.get('state') or ''
    row['zip'] = found.get('zip') or stored.get('zip') or ''
    outcome = stored.get('outcome')
    if outcome == 'needs_confirm':
        review = queue_confirm_review(db, target, stored)
        row['review_url'] = review.get('url') or ''
        summary['to_confirm'] = summary.get('to_confirm', 0) + 1
    elif outcome == 'saved':
        summary['saved'] += 1
    elif outcome == 'failed_check':
        summary['failed_check'] += 1
    elif outcome in (
            'login_only', 'not_found', 'no_official_site',
            'wrong_state', 'nothing', 'no_dates_on_page'):
        summary['no_public_calendar'] += 1


def _reject_domain(school_key, domain, name, today):
    domain = (domain or '').strip().lower()
    if not school_key or not domain:
        return
    memory = _load_memory()
    entry = memory.get(school_key)
    if not isinstance(entry, dict):
        entry = {}
    rejected = [r for r in (entry.get('rejected') or [])
                if isinstance(r, dict) and (r.get('domain') or '') != domain]
    rejected.append({
        'domain': domain,
        'name': name or domain,
        'until': _season_end_iso(today),
    })
    entry['rejected'] = rejected
    memory[school_key] = entry
    _save_memory(memory)


def _save_confirmed_calendar(db, review):
    """Write exactly the days on the review. No second crawl."""
    typed = review.get('typed_school') or review.get('school_key') or ''
    today = datetime.utcnow().date()
    try:
        existing = school_calendar.find_calendar(
            db, typed, user_ctx=school_calendar.ANY_FAMILY)
    except Exception:
        existing = None
    if not school_needs_search(db, existing, today):
        review['status'] = 'skipped'
        return 'This school already has dates, so nothing new was saved.'
    dates = review.get('dates') or []
    if not dates:
        review['status'] = 'skipped'
        return 'There were no days to save.'
    school_calendar.apply_dates(
        db, typed, review.get('found_name') or typed, dates,
        source='web', feed_url=review.get('source_url') or '')
    if review.get('zip_ok') and review.get('zip') and review.get('domain'):
        try:
            import school_location
            school_location.remember_school_location(
                typed, review.get('zip'),
                city=review.get('city') or '',
                state=review.get('state') or '',
                source='search')
        except Exception as e:
            print('[school-calendar-search] location save skipped: %s' % e)
    review['status'] = 'saved'
    return 'Saved. These days will show up in their letters.'


def _mark_wrong(review):
    _reject_domain(
        review.get('school_key') or '',
        review.get('domain') or '',
        review.get('found_name') or review.get('typed_school') or '',
        datetime.utcnow().date())
    review['status'] = 'wrong'
    return "Got it. That school won't be suggested again this school year."


def _pick_for_tomorrow(review, choice_index):
    choices = review.get('choices') or []
    try:
        index = int(choice_index)
    except (TypeError, ValueError):
        index = -1
    if index < 0 or index >= len(choices):
        return ''
    choice = choices[index]
    memory = _load_memory()
    key = review.get('school_key') or ''
    entry = memory.get(key) if isinstance(memory.get(key), dict) else {}
    entry['check_next'] = _check_next_payload(choice)
    if key:
        memory[key] = entry
        _save_memory(memory)
    review['status'] = 'picked'
    review['picked_name'] = choice.get('name') or ''
    return 'I will check %s tomorrow night. Nothing is saved yet.' % (
        choice.get('name') or 'that school')


def act_on_review(db, token, action, choice_index=None):
    """Right school saves the snapshot. Wrong suppresses that website.
    A pick is checked the next night. A second tap does not save twice."""
    review = get_review(token)
    if not review:
        return None
    status = review.get('status') or ''
    if status != 'pending':
        return review
    action = (action or '').strip().lower()
    message = ''
    if review.get('kind') == 'confirm' and action == 'right':
        message = _save_confirmed_calendar(db, review)
    elif review.get('kind') == 'confirm' and action == 'wrong':
        message = _mark_wrong(review)
    elif review.get('kind') == 'pick' and action == 'pick':
        message = _pick_for_tomorrow(review, choice_index)
        if not message:
            return review
    else:
        return review
    review['message'] = message
    _put_review(review)
    return review


def _esc(value):
    return html.escape(str(value or ''), quote=True)


def _day_line(row):
    day = str((row or {}).get('date') or '')
    end = str((row or {}).get('end_date') or '')
    title = str((row or {}).get('title') or '').strip()
    when = day
    if end:
        when = '%s to %s' % (day, end)
    if title:
        return '%s - %s' % (when, title)
    return when


def review_page(review, token):
    """The page behind the nightly email's link. GET shows it.
    The buttons post; opening the link does not save anything."""
    review = review or {}
    token_e = _esc(token)
    sig = _esc(review_sig(token))
    status = review.get('status') or 'pending'
    kind = review.get('kind') or 'confirm'
    headline = 'Is this the right school?'
    if status == 'saved':
        headline = 'Saved.'
    elif status == 'wrong':
        headline = 'Marked wrong.'
    elif status == 'picked':
        headline = 'I will check that one tomorrow night.'
    elif status == 'skipped':
        headline = 'Nothing new was saved.'
    elif status == 'replaced':
        headline = 'A newer review replaced this one.'
    elif kind == 'pick':
        headline = 'Which school is it?'

    parts = [
        '<!DOCTYPE html><html><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<title>DailyNest</title></head>',
        '<body style="margin:0;background:#FDF8F3;color:#1A1A1F;',
        'font-family:Nunito,Helvetica,sans-serif">',
        '<div style="max-width:560px;margin:48px auto;padding:0 24px">',
        '<div style="font-family:Fraunces,Georgia,serif;font-size:28px;',
        'color:#E8726A;margin-bottom:16px">%s</div>' % _esc(headline),
    ]
    if review.get('message') and status != 'pending':
        parts.append('<p style="font-size:16px;line-height:1.5">%s</p>'
                     % _esc(review.get('message')))

    families = review.get('families') or []
    if families:
        parts.append('<p style="font-size:15px;line-height:1.5"><b>Who typed it</b></p><ul>')
        for fam in families:
            email = fam.get('email') or 'a family'
            schools = fam.get('schools') or []
            typed = ', '.join(schools) if schools else (review.get('typed_school') or '')
            line = email
            if typed:
                line = '%s typed %s' % (email, typed)
            parts.append('<li>%s</li>' % _esc(line))
        parts.append('</ul>')
    elif review.get('typed_school'):
        parts.append('<p>Typed school: %s</p>' % _esc(review.get('typed_school')))

    if kind == 'confirm':
        found = review.get('found_name') or review.get('domain') or ''
        where = ', '.join(p for p in (
            review.get('city') or '', review.get('state') or '') if p)
        parts.append('<p style="font-size:15px;line-height:1.5"><b>School found</b><br>%s'
                     % _esc(found))
        if where:
            parts.append('<br>%s' % _esc(where))
        parts.append('</p>')
        url = review.get('source_url') or ''
        if url:
            parts.append(
                '<p><a href="%s" style="color:#4A7AE5">Open the calendar</a></p>'
                % _esc(url))
        days = review.get('dates') or []
        parts.append('<p style="font-size:15px"><b>Days off</b></p>')
        if days:
            parts.append('<ul>')
            for row in days:
                parts.append('<li>%s</li>' % _esc(_day_line(row)))
            parts.append('</ul>')
        else:
            parts.append('<p>No days were read.</p>')
        if status == 'pending':
            parts.append(
                '<form method="POST" action="/school-calendar/review/%s" '
                'style="margin:20px 0">' % token_e)
            parts.append('<input type="hidden" name="t" value="%s">' % sig)
            parts.append('<input type="hidden" name="action" value="right">')
            parts.append(
                '<button type="submit" style="background:#4A7AE5;color:#fff;'
                'border:0;border-radius:100px;padding:12px 22px;font-weight:700;'
                'font-size:15px">Right school</button></form>')
            parts.append(
                '<form method="POST" action="/school-calendar/review/%s">' % token_e)
            parts.append('<input type="hidden" name="t" value="%s">' % sig)
            parts.append('<input type="hidden" name="action" value="wrong">')
            parts.append(
                '<button type="submit" style="background:transparent;color:#1A1A1F;'
                'border:1px solid #E4DCD0;border-radius:100px;padding:10px 18px;'
                'font-size:15px">Wrong school</button></form>')
    else:
        parts.append(
            '<p>More than one match. Pick the right one and it is checked '
            'tomorrow night. Nothing is saved yet.</p>')
        if status == 'pending':
            for i, choice in enumerate(review.get('choices') or []):
                label = choice.get('name') or choice.get('domain') or 'This school'
                site = choice.get('website') or ''
                parts.append(
                    '<form method="POST" action="/school-calendar/review/%s" '
                    'style="margin:16px 0">' % token_e)
                parts.append('<input type="hidden" name="t" value="%s">' % sig)
                parts.append('<input type="hidden" name="action" value="pick">')
                parts.append('<input type="hidden" name="choice" value="%s">' % i)
                parts.append('<div style="margin-bottom:8px"><b>%s</b>' % _esc(label))
                if site:
                    parts.append('<br><a href="%s" style="color:#4A7AE5">%s</a>'
                                 % (_esc(site), _esc(site)))
                parts.append('</div>')
                parts.append(
                    '<button type="submit" style="background:#4A7AE5;color:#fff;'
                    'border:0;border-radius:100px;padding:10px 18px;font-weight:700">'
                    'This is the one</button></form>')
        elif review.get('picked_name'):
            parts.append('<p>%s</p>' % _esc(review.get('picked_name')))

    parts.append('</div></body></html>')
    return ''.join(parts)


# ---------------------------------------------------------------------------
# one night's work
# ---------------------------------------------------------------------------

def run_nightly(db, now_utc=None, execute=None, schools=None, client=None,
                http_get=None, pdf_http_get=None, claude_call=None,
                model=None):
    """One school at a time, most families first, until the school cap
    or the wall clock. Never raises -- one school's own failure is
    recorded as that school's row and the night goes on.

    Per-school search memory (cooldown) is written only when `execute`;
    the consecutive-provider-error counter always updates, dry run or
    not, because that is what the report's "search is not working"
    section reads even on a rehearsal night.
    """
    now = now_utc or datetime.utcnow()
    today = now.date()
    if execute is None:
        execute = web_search_execute_enabled()
    model = model or search_model()
    memory = _load_memory()
    failures = int(memory.get('_failures') or 0)

    targets = schools if schools is not None else (
        search_targets(db, today) if in_season(today) else [])

    summary = {
        'dry_run': not execute, 'season': _season_label(today),
        'schools': [], 'saved': 0, 'to_confirm': 0, 'ambiguous': 0,
        'failed_check': 0, 'no_public_calendar': 0, 'provider_errors': 0,
        'stopped_by': '',
    }

    started = time.monotonic()
    consecutive_errors = 0
    cap = max_schools()
    budget = max_seconds()

    for target in (targets or [])[:cap]:
        if time.monotonic() - started >= budget:
            summary['stopped_by'] = 'time'
            break
        school = target.get('school') or ''
        key = target.get('school_key') or ''
        row = {'school': school, 'school_key': key,
               'family_count': target.get('family_count') or 0}
        try:
            hints = {
                'timezones': target.get('timezones') or (),
                'grades': target.get('grades') or (),
                'sender_domains': target.get('sender_domains') or (),
            }
            pending = target.get('check_next')
            if pending:
                # She picked this one last night. Read its calendar.
                # Do not search the web again, and do not save it.
                failures = 0
                consecutive_errors = 0
                found = {
                    'outcome': 'verified',
                    'domain': pending.get('domain') or '',
                    'name': pending.get('name') or school,
                    'city': '',
                    'state': pending.get('state') or '',
                    'zip': '',
                    'calendar_urls': list(pending.get('calendar_urls') or []),
                }
                _record_checked(target, found, today, execute, row, summary,
                                db, http_get, pdf_http_get, claude_call)
            else:
                parsed, seen_urls, err = web_search(
                    school, hints, client=client, model=model, as_of=today)
                if err:
                    row.update(outcome='provider_error', detail=err)
                    failures += 1
                    consecutive_errors += 1
                    summary['provider_errors'] += 1
                else:
                    failures = 0
                    consecutive_errors = 0
                    found = _without_rejected(
                        key, verify(school, hints, parsed, seen_urls), today)
                    outcome = found.get('outcome')
                    if outcome == 'verified':
                        _record_checked(
                            target, found, today, execute, row, summary,
                            db, http_get, pdf_http_get, claude_call)
                    elif outcome == 'check_remaining':
                        if execute:
                            entry = memory.get(key) if isinstance(
                                memory.get(key), dict) else {}
                            entry['check_next'] = _check_next_payload(
                                found.get('choice') or {})
                            memory[key] = entry
                        row.update(outcome='check_tomorrow',
                                   detail=(found.get('choice') or {}).get('name') or '')
                    elif outcome == 'already_wrong':
                        row.update(outcome='already_wrong',
                                   domain=found.get('domain') or '')
                    else:
                        if outcome == 'ambiguous' and execute and found.get('choices'):
                            review = queue_pick_review(
                                db, target, found.get('choices') or [])
                            row['review_url'] = review.get('url') or ''
                        row.update(outcome=outcome,
                                   candidates=found.get('candidates') or [])
                        if outcome == 'ambiguous':
                            summary['ambiguous'] += 1
                        elif outcome == 'wrong_state':
                            summary['failed_check'] += 1
                        else:
                            summary['no_public_calendar'] += 1
        except Exception as e:
            row.update(outcome='error',
                       detail='%s: %s' % (type(e).__name__, e))
            failures += 1
            consecutive_errors += 1
            summary['provider_errors'] += 1
        summary['schools'].append(row)
        # A night the AI account was down is not a search: no cooldown,
        # so the school is tried again tomorrow.
        if execute and row.get('outcome') not in ('provider_error', 'error'):
            # Merge. A plain replace would forget a "wrong school" mark
            # and a pick she just made for tomorrow night.
            entry = memory.get(key) if isinstance(memory.get(key), dict) else {}
            if row.get('outcome') != 'check_tomorrow':
                entry.pop('check_next', None)
            entry.update({
                'searched_at': now.strftime('%Y-%m-%dT%H:%M:%S'),
                'outcome': row.get('outcome') or '',
                'detail': row.get('detail') or '',
                'domain': row.get('domain') or '',
                'city': row.get('city') or '',
                'state': row.get('state') or '',
                'zip': row.get('zip') or '',
                'source_url': row.get('source_url') or '',
                'season': summary['season'],
            })
            memory[key] = entry
        if consecutive_errors >= 2:
            summary['stopped_by'] = 'provider_errors'
            break

    memory['_failures'] = failures
    _save_memory(memory)
    summary['failures_consecutive'] = failures
    return summary


# ---------------------------------------------------------------------------
# the founder's one combined report
# ---------------------------------------------------------------------------

def report_email(summary):
    """(subject, body) or None when there is nothing worth a word."""
    summary = summary or {}
    schools = summary.get('schools') or []
    dry_run = bool(summary.get('dry_run', True))

    saved = [s for s in schools if s.get('outcome') == 'saved']
    to_confirm = [s for s in schools if s.get('outcome') == 'needs_confirm']
    would = [s for s in schools if s.get('outcome') == 'would_save']
    check_tomorrow = [s for s in schools if s.get('outcome') == 'check_tomorrow']
    ambiguous = [s for s in schools if s.get('outcome') == 'ambiguous']
    failed_check = [s for s in schools
                    if s.get('outcome') in ('failed_check', 'wrong_state')]
    nothing_public = [s for s in schools if s.get('outcome') in (
        'login_only', 'not_found', 'no_official_site', 'nothing',
        'no_dates_on_page')]
    provider_errors = [s for s in schools
                       if s.get('outcome') in ('provider_error', 'error')]
    not_working = bool(provider_errors) or \
        int(summary.get('failures_consecutive') or 0) >= 3

    if not schools and not not_working:
        return None

    lines = []
    if dry_run:
        lines.append('DRY RUN: nothing was saved.')
        lines.append('')

    if saved:
        lines.append('Saved (now in their letters):')
        for s in saved:
            n = s.get('n_structure') or s.get('n') or 0
            families = s.get('family_count') or 0
            lines.append('- %s -- %s famil%s, %s day%s off%s' % (
                s.get('school') or '?', families,
                'y' if families == 1 else 'ies', n, '' if n == 1 else 's',
                (' -- ' + s['source_url']) if s.get('source_url') else ''))
        lines.append('')

    def _confirm_lines(heading, rows):
        lines.append(heading)
        for s in rows:
            n = s.get('n_structure') or s.get('n') or 0
            families = s.get('family_count') or 0
            lines.append('- %s -- %s famil%s, %s day%s off' % (
                s.get('school') or '?', families,
                'y' if families == 1 else 'ies', n, '' if n == 1 else 's'))
            if s.get('source_url'):
                lines.append('  Calendar: %s' % s['source_url'])
            if s.get('review_url'):
                lines.append('  Review: %s' % s['review_url'])
        lines.append('')

    if to_confirm:
        _confirm_lines(
            'Please confirm (nothing is saved until you say so):', to_confirm)
    if would:
        _confirm_lines('Would ask you to confirm:', would)

    if check_tomorrow:
        if dry_run:
            lines.append('Would check the one remaining match tomorrow night:')
        else:
            lines.append('One match left. It is checked tomorrow night:')
        for s in check_tomorrow:
            lines.append('- %s%s' % (
                s.get('school') or '?',
                (' -- ' + s['detail']) if s.get('detail') else ''))
        lines.append('')

    if ambiguous:
        lines.append('Needs you: which school is it?')
        for s in ambiguous:
            names = [str(n) for n in (s.get('candidates') or [])]
            lines.append('- %s -- found more than one%s' % (
                s.get('school') or '?',
                (': ' + ', '.join(names)) if names else ''))
            if s.get('review_url'):
                lines.append('  Pick one (checked tomorrow night): %s'
                             % s['review_url'])
        lines.append('')

    if failed_check:
        lines.append('Found a page but it failed a check:')
        plain = {'feed_year_or_count': 'wrong year or too few days off',
                'page_year_or_count': 'wrong year or too few days off'}
        for s in failed_check:
            if s.get('outcome') == 'wrong_state':
                names = ', '.join(str(n) for n in (s.get('candidates') or []))
                lines.append('- %s -- the school we found is in a different '
                             'state from the family%s' % (
                                 s.get('school') or '?',
                                 (': ' + names) if names else ''))
                continue
            reason = s.get('reason') or ''
            lines.append('- %s -- %s%s' % (
                s.get('school') or '?', plain.get(reason, 'did not look right'),
                (' -- ' + s['source_url']) if s.get('source_url') else ''))
        lines.append('')

    if nothing_public:
        lines.append('Nothing public (login only or not found):')
        for s in nothing_public:
            why = {'login_only': 'calendar is behind a parent login',
                   'no_official_site': 'could not confirm the school website',
                   'not_found': 'search found nothing',
                   'nothing': 'no calendar on the school website',
                   'no_dates_on_page': 'calendar page had no dates we could read',
                   }.get(s.get('outcome'), '')
            lines.append('- %s%s' % (s.get('school') or '?',
                                     (' -- ' + why) if why else ''))
        lines.append('')

    if not_working:
        lines.append('Search is not working:')
        detail = ''
        for s in provider_errors:
            detail = s.get('detail') or detail
        plain = _PLAIN_PROVIDER_ERROR.get(
            detail, detail or 'the AI ran into a problem several nights running')
        lines.append('- %s' % plain)
        lines.append('')

    if not lines:
        return None
    body = '\n'.join(lines).strip()
    ask = len(to_confirm) + len(would) + len(saved)
    subject = 'School calendar search: %s to confirm' % ask
    if ambiguous:
        subject += ', %s needs you' % len(ambiguous)
    return subject, body


def _last_run_path():
    """The pre-app_state last-run file. Read once, only to carry an old
    report into the table; nothing writes it any more."""
    return os.path.join(_disk_dir(), 'school_calendar_search_last.json')


def save_last_run(summary):
    """Keep the most recent run so the admin page can show it after an
    on-demand run finished in the background."""
    try:
        import app_state
        # default=str: a summary can carry dates; round-trip them as text
        # exactly as the old file did.
        app_state.set(_LAST_RUN_KEY, json.dumps(
            summary, default=str, sort_keys=True))
    except Exception as e:
        print('[school-calendar-search] last run not saved (non-fatal): %s' % e)


def load_last_run():
    try:
        import app_state
        app_state.migrate_legacy_json_file(_LAST_RUN_KEY, _last_run_path())
        return app_state.get_json(_LAST_RUN_KEY)
    except Exception:
        return None


def send_report(summary, now=None):
    """Send the one combined report, at most once (the caller's own day
    claim covers that). Returns the send result, or None when there was
    nothing to say."""
    built = report_email(summary)
    if not built:
        return None
    subject, body = built
    from notifications import send_alert_email
    day = (now or datetime.utcnow()).strftime('%Y-%m-%d')
    return send_alert_email(subject, body, kind='report',
                            incident_key='school-calendar-search:%s' % day)
