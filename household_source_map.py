"""Household source map — one upstream inventory before the writer.

A family's facts can live in Gmail, a shared Google Calendar, a school's
published calendar, childcare, or a program site. This layer collects
those sources and hands the writer candidate facts with provenance. It
does not write the letter, does not hide rows, and does not pick a
child. Two sources may disagree; both survive.

Default OFF, founder-only. Env HOUSEHOLD_SOURCE_MAP_ACCOUNTS may only
narrow. OFF is byte-identical. SUNSET: after two clean founder shadow
weeks, widen deliberately; retire when this is the only 2.0 gather path.

PR 275 is not this: that path minted rows after the writer and dropped
cancellation notices. Cancellations stay facts here.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta

FOUNDER_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
})

SOURCE_KINDS = (
    'inbox',
    'google_calendar',
    'school_calendar',
    'childcare',
    'after_school',
    'sports',
    'arts',
    'tutoring',
    'camps',
    'medical',
    'other',
)

SOURCE_KIND_LABELS = {
    'inbox': 'Inbox',
    'google_calendar': 'Google Calendar',
    'school_calendar': 'School calendar',
    'childcare': 'Childcare',
    'after_school': 'After-school',
    'sports': 'Sports',
    'arts': 'Arts',
    'tutoring': 'Tutoring',
    'camps': 'Camps',
    'medical': 'Medical',
    'other': 'Other',
}

SOURCE_LINK_LABELS = {
    'inbox': 'See email',
    'google_calendar': 'See calendar',
    'school_calendar': 'See school calendar',
    'childcare': 'See source',
    'after_school': 'See source',
    'sports': 'See source',
    'arts': 'See source',
    'tutoring': 'See source',
    'camps': 'See source',
    'medical': 'See source',
    'other': 'See source',
}

VALID_STATUS = frozenset({
    'active', 'needs_user', 'inaccessible', 'pending', 'empty',
})

MAX_FETCH_ATTEMPTS = 3
DISCOVER_MAX_DEPTH = 3
DISCOVER_FETCH_BUDGET = 12
FACT_HORIZON_DAYS = 60

_PROGRAM_TYPE_KIND = {
    'sleepaway': 'camps',
    'day_camp': 'camps',
    'sports_league_team': 'sports',
}

_NAME_KIND_HINTS = (
    ('childcare', ('childcare', 'daycare', 'day care', 'nanny')),
    ('after_school', ('after school', 'after-school', 'aftercare',
                      'after care')),
    ('arts', ('ballet', 'dance', 'music', 'piano', 'violin', 'theater',
              'theatre', 'choir')),
    ('tutoring', ('tutor', 'kumon', 'sylvan')),
    ('sports', ('soccer', 'baseball', 'basketball', 'football', 'lacrosse',
                'hockey', 'swim', 'tennis', 'gymnastics')),
    ('medical', ('pediatric', 'dentist', 'orthodont', 'therapy', 'doctor')),
    ('camps', ('camp',)),
)


def _truthy(raw):
    return (raw or '').strip().lower() in ('1', 'true', 'yes', 'on')


def _norm_email(email):
    return (email or '').strip().lower()


def _narrow_allowlist(allowed, env_name):
    raw = (os.environ.get(env_name) or '').strip()
    if not raw:
        return allowed
    wanted = {e.strip().lower() for e in raw.split(',') if e.strip()}
    return frozenset(e for e in wanted if e in allowed)


def source_map_flag_on():
    return _truthy(os.environ.get('HOUSEHOLD_SOURCE_MAP_ENABLED'))


def enabled_for(email):
    """True only for the default-off founder rollout."""
    if not source_map_flag_on():
        return False
    allowed = _narrow_allowlist(
        FOUNDER_ALLOWLIST, 'HOUSEHOLD_SOURCE_MAP_ACCOUNTS')
    return _norm_email(email) in allowed


def source_link_label(kind):
    kind = (kind or '').strip()
    return SOURCE_LINK_LABELS.get(kind) or 'See source'


def kind_label(kind):
    return SOURCE_KIND_LABELS.get((kind or '').strip()) or 'Source'


def _iso_day(raw, fallback=None):
    text = str(raw or '').strip()[:10]
    if re.match(r'^\d{4}-\d{2}-\d{2}$', text):
        return text
    return fallback


def _add_days(iso, days):
    day = datetime.strptime(iso[:10], '%Y-%m-%d').date()
    return (day + timedelta(days=days)).strftime('%Y-%m-%d')


def _parse_programs(raw):
    if isinstance(raw, list):
        return [p for p in raw if isinstance(p, dict)]
    if isinstance(raw, str) and raw.strip().startswith('['):
        try:
            import json
            parsed = json.loads(raw)
        except Exception:
            return []
        if isinstance(parsed, list):
            return [p for p in parsed if isinstance(p, dict)]
    return []


def kind_for_program(program):
    """Map a typed program or free-text activity onto a source kind."""
    if isinstance(program, str):
        name = program
        ptype = ''
    else:
        program = program or {}
        name = (program.get('name') or '').strip()
        ptype = (program.get('type') or '').strip().lower()
    if ptype in _PROGRAM_TYPE_KIND:
        return _PROGRAM_TYPE_KIND[ptype]
    blob = ('%s %s' % (name, ptype)).lower()
    for kind, needles in _NAME_KIND_HINTS:
        if any(n in blob for n in needles):
            return kind
    if ptype == 'class':
        return 'after_school'
    return 'other'


def seed_inventory(children, has_gmail=True, has_google_calendar=False):
    """Visible inventory: every kind, with what we already know.

    Inbox is active when Gmail is connected. Google Calendar is active
    only when a calendar grant exists. Roster schools and programs fill
    pending rows so the list is honest about what we have not read yet.
    """
    rows = []
    rows.append({
        'kind': 'inbox',
        'scope_key': 'gmail',
        'label': 'Gmail',
        'status': 'active' if has_gmail else 'needs_user',
        'url': '',
        'calendar_id': '',
        'attempt_count': 0,
    })
    rows.append({
        'kind': 'google_calendar',
        'scope_key': 'primary',
        'label': 'Google Calendar',
        'status': 'active' if has_google_calendar else 'needs_user',
        'url': '',
        'calendar_id': 'primary' if has_google_calendar else '',
        'attempt_count': 0,
    })
    seen = {('inbox', 'gmail'), ('google_calendar', 'primary')}
    for child in children or []:
        school = (child.get('school') or '').strip()
        if school:
            try:
                import school_calendar as _sc
                key = _sc.school_key(school) or school.lower()
            except Exception:
                key = school.lower()
            pair = ('school_calendar', key)
            if pair not in seen:
                seen.add(pair)
                rows.append({
                    'kind': 'school_calendar',
                    'scope_key': key,
                    'label': school,
                    'status': 'pending',
                    'url': '',
                    'calendar_id': '',
                    'attempt_count': 0,
                })
        programs = _parse_programs(child.get('programs'))
        names = [p.get('name') for p in programs if (p.get('name') or '').strip()]
        if not names:
            for field in ('camp', 'activities'):
                raw = child.get(field)
                if isinstance(raw, list):
                    names.extend([str(x) for x in raw if str(x).strip()])
                elif isinstance(raw, str) and raw.strip():
                    if raw.strip().startswith('['):
                        names.extend(
                            p.get('name') or p
                            for p in _parse_programs(raw)
                        )
                    else:
                        names.extend(
                            [n.strip() for n in raw.split(',') if n.strip()])
            programs = [{'name': n} for n in names if n]
        for program in programs:
            name = (program.get('name') or '').strip()
            if not name:
                continue
            kind = kind_for_program(program)
            key = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-') or kind
            pair = (kind, key)
            if pair in seen:
                continue
            seen.add(pair)
            rows.append({
                'kind': kind,
                'scope_key': key,
                'label': name,
                'status': 'pending',
                'url': '',
                'calendar_id': '',
                'attempt_count': 0,
            })
    listed = {r['kind'] for r in rows}
    for kind in SOURCE_KINDS:
        if kind in listed:
            continue
        rows.append({
            'kind': kind,
            'scope_key': kind,
            'label': kind_label(kind),
            'status': 'empty',
            'url': '',
            'calendar_id': '',
            'attempt_count': 0,
        })
    return rows


def record_attempt(source, ok, error=''):
    """Mark inaccessible only after measured failures. A first miss stays pending."""
    source = dict(source or {})
    count = int(source.get('attempt_count') or 0)
    if ok:
        source['status'] = 'active'
        source['attempt_count'] = 0
        source['last_error'] = ''
        source['last_ok_at'] = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
        return source
    count += 1
    source['attempt_count'] = count
    source['last_error'] = (error or '')[:200]
    if count >= MAX_FETCH_ATTEMPTS:
        source['status'] = 'inaccessible'
    elif source.get('status') not in ('active', 'inaccessible'):
        source['status'] = 'pending'
    return source


def fact(kind, scope, title, date, end_date='', time='', location='',
         recurrence='', status='active', child_hint='', provenance_url='',
         raw_uid='', source_label='', calendar_id=''):
    """One source claim. Never a letter row."""
    return {
        'kind': kind,
        'scope': scope,
        'title': (title or '').strip(),
        'date': _iso_day(date, ''),
        'end_date': _iso_day(end_date, ''),
        'time': (time or '').strip(),
        'location': (location or '').strip(),
        'recurrence': (recurrence or '').strip(),
        'status': (status or 'active').strip() or 'active',
        'child_hint': (child_hint or '').strip(),
        'provenance_url': (provenance_url or '').strip(),
        'raw_uid': (raw_uid or '').strip(),
        'source_label': (source_label or '').strip(),
        'calendar_id': (calendar_id or '').strip(),
    }


def _ranges_overlap(a, b):
    a_start = a.get('date') or ''
    b_start = b.get('date') or ''
    if not a_start or not b_start:
        return False
    a_end = a.get('end_date') or a_start
    b_end = b.get('end_date') or b_start
    return a_start <= b_end and b_start <= a_end


def reconcile_by_scope(facts):
    """Keep overlapping claims from different scopes. Never pick a winner.

    School closed Oct 5-12 and childcare open Oct 5-9 / closed Oct 12
    are three facts, not one merged closure.
    """
    kept = []
    seen = set()
    for item in facts or []:
        if not isinstance(item, dict):
            continue
        title = (item.get('title') or '').strip()
        if not title:
            continue
        key = (
            item.get('kind'), item.get('scope'), title.lower(),
            item.get('date') or '', item.get('end_date') or '',
            item.get('status') or 'active',
        )
        if key in seen:
            continue
        seen.add(key)
        kept.append(item)
    return kept


def overlapping_scopes(facts):
    """Pairs of facts that overlap in date and disagree by scope. Observational."""
    rows = [f for f in (facts or []) if (f.get('date') or '')]
    pairs = []
    for i, a in enumerate(rows):
        for b in rows[i + 1:]:
            if (a.get('kind'), a.get('scope')) == (b.get('kind'), b.get('scope')):
                continue
            if _ranges_overlap(a, b):
                pairs.append((a, b))
    return pairs


def _gcal_clock(ev):
    start = ev.get('start') or ev.get('originalStartTime') or {}
    if start.get('date'):
        return start.get('date')[:10], '', True
    raw = start.get('dateTime') or ''
    if not raw:
        return '', '', False
    iso = raw.replace('Z', '+00:00')
    try:
        dt = datetime.fromisoformat(iso)
        return dt.strftime('%Y-%m-%d'), dt.strftime('%-I:%M %p'), False
    except Exception:
        day = raw[:10]
        return day if re.match(r'^\d{4}-\d{2}-\d{2}$', day) else '', '', False


def fact_from_google_event(ev, calendar_label='Google Calendar',
                           calendar_id='primary'):
    """Preserve title, date, time, location, recurrence, updates, cancellations."""
    ev = ev or {}
    title = (ev.get('summary') or '').strip()
    if not title:
        return None
    day, clock, _all_day = _gcal_clock(ev)
    end = ev.get('end') or {}
    end_day = (end.get('date') or (end.get('dateTime') or '')[:10])
    if end_day == day:
        end_day = ''
    recurrence = ''
    rules = ev.get('recurrence') or []
    if rules:
        recurrence = ';'.join(str(r) for r in rules if r)
    elif ev.get('recurringEventId'):
        recurrence = 'instance'
    status = (ev.get('status') or 'confirmed').strip().lower()
    if status == 'cancelled':
        fact_status = 'cancelled'
    elif ev.get('updated') and ev.get('created') and ev.get('updated') != ev.get('created'):
        fact_status = 'updated'
    else:
        fact_status = 'active'
    return fact(
        kind='google_calendar',
        scope=calendar_id or 'primary',
        title=title,
        date=day,
        end_date=end_day if end_day and end_day != day else '',
        time=clock,
        location=(ev.get('location') or '').strip(),
        recurrence=recurrence,
        status=fact_status,
        provenance_url=(ev.get('htmlLink') or '').strip(),
        raw_uid=(ev.get('id') or '').strip(),
        source_label=calendar_label,
        calendar_id=calendar_id or 'primary',
    )


def gather_google_calendar(calendars, events_by_calendar):
    """Turn listed calendars + events into facts. Cancelled events stay."""
    facts = []
    for cal in calendars or []:
        cal_id = (cal.get('id') or 'primary').strip() or 'primary'
        label = (cal.get('summary') or cal.get('id') or 'Google Calendar').strip()
        for ev in events_by_calendar.get(cal_id) or []:
            row = fact_from_google_event(ev, calendar_label=label,
                                         calendar_id=cal_id)
            if row:
                facts.append(row)
    return facts


def facts_from_school_rows(rows, school_label='', provenance_url=''):
    facts = []
    for row in rows or []:
        title = (row.get('title') or '').strip()
        date = _iso_day(row.get('date'), '')
        if not title or not date:
            continue
        facts.append(fact(
            kind='school_calendar',
            scope=(row.get('school_key') or school_label or 'school'),
            title=title,
            date=date,
            end_date=row.get('end_date') or '',
            location='',
            status='active',
            provenance_url=provenance_url or row.get('feed_url') or '',
            raw_uid=row.get('raw_uid') or '',
            source_label=school_label or row.get('school_name') or 'School calendar',
        ))
    return facts


def discover_beyond_first_link(url, http_get=None, school_name='',
                               domain='', as_of=None):
    """Follow nested calendar pages past the first hop. Measured budget."""
    import school_calendar as _sc
    return _sc.follow_calendar_url(
        url, http_get=http_get, pdf_http_get=http_get,
        school_name=school_name, as_of=as_of,
        depth=0, max_depth=DISCOVER_MAX_DEPTH, domain=domain,
        _budget={'left': DISCOVER_FETCH_BUDGET})


def _candidate_urls_for_school(school_name):
    try:
        import school_calendar as _sc
    except Exception:
        return []
    key = _sc.school_key(school_name)
    domain = ''
    for slug, dom in (_sc.SCHOOL_DOMAINS or {}).items():
        if slug == key:
            domain = dom
            break
    if not domain and key:
        domain = key if '.' in (school_name or '') else ''
    urls = []
    if domain:
        urls.extend(list(_sc.SCHOOL_ICS_URLS.get(domain) or ()))
        urls.extend(list(_sc.SCHOOL_CALENDAR_PAGES.get(domain) or ()))
    return urls, domain


def discover_school_sources(school_name, http_get=None, as_of=None):
    """Try published pages until one yields dates. Inaccessible only later."""
    urls, domain = _candidate_urls_for_school(school_name)
    attempts = []
    for url in urls:
        hit = discover_beyond_first_link(
            url, http_get=http_get, school_name=school_name,
            domain=domain, as_of=as_of)
        attempts.append(hit)
        if hit.get('n_structure') or hit.get('kind') == 'feed':
            return hit, attempts
    return None, attempts


def remember_lines_from_facts(facts):
    """Writer-facing candidate facts. Not text the model must copy."""
    facts = reconcile_by_scope(facts)
    if not facts:
        return []
    lines = [
        'HOUSEHOLD SOURCE FACTS (connected calendars and published pages, '
        'not emails. Each line is one source\'s claim. Two sources can '
        'disagree; keep both — never pick a winner. A cancellation is a '
        'fact. Put source_kind, source_label, and source_url on every row '
        'you take from here. A later check may blank a kid name these '
        'lines disprove; it may never choose a kid.):',
    ]
    for item in facts:
        when = item.get('date') or ''
        end_d = item.get('end_date') or ''
        if end_d and end_d != when:
            when = '%s–%s' % (when, end_d)
        clock = item.get('time') or ''
        rec = item.get('recurrence') or ''
        loc = item.get('location') or ''
        status = item.get('status') or 'active'
        kind = item.get('kind') or 'other'
        label = item.get('source_label') or kind_label(kind)
        title = item.get('title') or ''
        extra = []
        if clock:
            extra.append(clock)
        if loc:
            extra.append(loc)
        if rec:
            extra.append(rec)
        if status and status != 'active':
            extra.append(status.upper())
        suffix = (' — ' + '; '.join(extra)) if extra else ''
        lines.append('- [%s · %s] %s%s%s' % (
            kind, label, (when + ' ' if when else ''), title, suffix))
    overlaps = overlapping_scopes(facts)
    if overlaps:
        lines.append(
            'Overlapping claims from different scopes are not a conflict '
            'to resolve here. Keep each scope\'s dates.')
    return lines


def _registered_names(children):
    names = []
    for child in children or []:
        name = (child.get('name') or '').strip()
        if name:
            names.append(name)
        for nick in child.get('nicknames') or []:
            if isinstance(nick, str) and nick.strip():
                names.append(nick.strip())
    return names


def _name_in_blob(name, blob):
    if not name:
        return False
    return re.search(r'\b%s\b' % re.escape(name), blob or '', re.I) is not None


def blank_disproven_child(row, children):
    """Remove a child name the row's own words disprove. Never choose another."""
    row = dict(row or {})
    field = 'child' if row.get('child') is not None else (
        'child_name' if row.get('child_name') is not None else 'child')
    kid = (row.get(field) or row.get('child')
           or row.get('child_name') or '').strip()
    if not kid or kid.lower() in ('unknown', 'family', 'both', 'none', '?'):
        return row, False
    names = _registered_names(children)
    if not any(kid.lower() == n.lower() for n in names):
        return row, False
    blob = ' '.join((
        row.get('title') or row.get('task') or '',
        row.get('description') or '',
        row.get('source_subject') or '',
        row.get('source_label') or '',
    ))
    if _name_in_blob(kid, blob):
        return row, False
    others = [n for n in names if n.lower() != kid.lower() and _name_in_blob(n, blob)]
    if not others:
        return row, False
    row[field] = 'Unknown'
    if field == 'child' and row.get('child_name'):
        row['child_name'] = 'Unknown'
    elif field == 'child_name' and row.get('child'):
        row['child'] = 'Unknown'
    return row, True


def blank_disproven_children(parsed, children):
    """Removal-only. Never fills a name."""
    parsed = parsed or {}
    for key in ('events', 'action_items', 'schedule_changes',
                'items_to_bring', 'coming_up'):
        rows = parsed.get(key) or []
        out = []
        for item in rows:
            if not isinstance(item, dict):
                out.append(item)
                continue
            updated, _ = blank_disproven_child(item, children)
            out.append(updated)
        parsed[key] = out
    return parsed


def prompt_schema_extra(email):
    if not enabled_for(email):
        return ''
    return ''',
      "source_kind": "inbox|google_calendar|school_calendar|childcare|after_school|sports|arts|tutoring|camps|medical|other",
      "source_label": str,
      "source_url": str'''


def extra_prompt_rule(email):
    if not enabled_for(email):
        return ''
    return (
        "15. HOUSEHOLD SOURCE FACTS in MEMORY are claims from connected "
        "calendars and published pages, not emails. Two sources can "
        "disagree (school closed Oct 5 to 12 while childcare is open "
        "Oct 5 to 9). Keep both — never pick a winner. A cancellation "
        "is a fact. Put source_kind, source_label, and source_url on "
        "every row taken from those facts. Keep source_email_num and "
        "See email when the row also came from mail."
    )


def row_source_links(item, email_url=''):
    """Mute-tier links. Always keep See email when a mail URL exists."""
    item = item or {}
    kind = (item.get('source_kind') or '').strip()
    src = (item.get('source_url') or item.get('provenance_url') or '').strip()
    links = []
    if email_url:
        links.append({'url': email_url, 'label': 'See email'})
    if kind and kind != 'inbox' and src and src != email_url:
        links.append({'url': src, 'label': source_link_label(kind)})
    elif not email_url and src:
        links.append({
            'url': src,
            'label': source_link_label(kind or 'other'),
        })
    return links


def _has_calendar_grant(db, user_id):
    try:
        tokens = db.get_user_tokens(user_id)
    except Exception:
        return False
    if not tokens:
        return False
    try:
        import calendar_connect as cc
        return cc.has_calendar_grant(
            tokens.get('scope') or tokens.get('scopes') or '')
    except Exception:
        return False


def _load_calendar_credentials(db, user_id):
    if not _has_calendar_grant(db, user_id):
        return None
    try:
        from token_manager import TokenManager
        return TokenManager(db).get_credentials(user_id)
    except Exception as e:
        print('[source-map] calendar credentials skipped (non-fatal): %s' % e)
        return None


def _fetch_google_facts(credentials, today_iso):
    if credentials is None:
        return [], 'needs_user'
    try:
        from calendar_client import CalendarClient
        client = CalendarClient(credentials)
        start = today_iso[:10]
        end = _add_days(start, FACT_HORIZON_DAYS)
        calendars, cal_err = client.list_calendars()
        if not calendars:
            calendars = [{'id': 'primary', 'summary': 'Primary'}]
            if cal_err:
                print('[source-map] calendar list: %s; reading primary' % cal_err)
        events_by_calendar = {}
        for cal in calendars:
            cal_id = (cal.get('id') or 'primary')
            events, ev_err = client.list_events(
                calendar_id=cal_id, time_min=start, time_max=end,
                show_deleted=True)
            if ev_err:
                print('[source-map] events %s: %s' % (cal_id, ev_err))
            events_by_calendar[cal_id] = events or []
        return gather_google_calendar(calendars, events_by_calendar), ''
    except Exception as e:
        print('[source-map] google calendar gather skipped (non-fatal): %s' % e)
        return [], str(e)[:200]


def assemble(db, user_id, user_email, today_iso, children=None,
             http_get=None, credentials=None):
    """Build inventory + facts for one household. Fail-soft. Never sends mail."""
    children = children if children is not None else (
        db.get_user_children(user_id) if db else [])
    has_gcal = credentials is not None or (
        db is not None and _has_calendar_grant(db, user_id))
    inventory = seed_inventory(
        children, has_gmail=True, has_google_calendar=has_gcal)
    facts = []
    try:
        rows = db.get_school_calendar_events_for_user(
            user_id, start=today_iso[:10],
            end=_add_days(today_iso[:10], FACT_HORIZON_DAYS)) if db else []
        school_name = ''
        for child in children or []:
            if (child.get('school') or '').strip():
                school_name = child.get('school').strip()
                break
        facts.extend(facts_from_school_rows(
            rows, school_label=school_name))
        if rows:
            for src in inventory:
                if src['kind'] == 'school_calendar':
                    src['status'] = 'active'
    except Exception as e:
        print('[source-map] stored school facts skipped (non-fatal): %s' % e)

    for src in inventory:
        if src['kind'] != 'school_calendar' or src.get('status') == 'active':
            continue
        if not (src.get('label') or '').strip():
            continue
        hit, attempts = discover_school_sources(
            src['label'], http_get=http_get, as_of=today_iso)
        ok = bool(hit and (hit.get('n_structure') or hit.get('kind') == 'feed'))
        error = ''
        if not ok:
            last = (attempts or [{}])[-1]
            error = last.get('outcome') or 'no_calendar'
        src.update(record_attempt(src, ok, error=error))
        if ok:
            src['url'] = hit.get('url') or ''
            facts.extend(facts_from_school_rows(
                hit.get('dates') or [],
                school_label=src.get('label') or '',
                provenance_url=src.get('url') or ''))

    if credentials is None and db is not None:
        credentials = _load_calendar_credentials(db, user_id)
    gcal_facts, gcal_err = _fetch_google_facts(credentials, today_iso)
    facts.extend(gcal_facts)
    for src in inventory:
        if src['kind'] != 'google_calendar':
            continue
        if gcal_facts:
            src.update(record_attempt(src, True))
        elif gcal_err:
            src.update(record_attempt(src, False, error=gcal_err))

    facts = reconcile_by_scope(facts)
    return {'inventory': inventory, 'facts': facts}


def persist_inventory(db, household_id, user_id, inventory, facts=None):
    if db is None or not household_id:
        return
    try:
        db.replace_household_sources(household_id, user_id, inventory)
        if facts is not None:
            db.replace_household_source_facts(household_id, facts)
    except Exception as e:
        print('[source-map] persist skipped (non-fatal): %s' % e)


def remember_lines(db, user_id, user_email, today_iso, children=None,
                   http_get=None, credentials=None, persist=True):
    if not enabled_for(user_email):
        return []
    assembled = assemble(
        db, user_id, user_email, today_iso, children=children,
        http_get=http_get, credentials=credentials)
    if persist and db is not None:
        try:
            user = db.get_user(user_id) if hasattr(db, 'get_user') else None
            household_id = (
                (user or {}).get('household_id') or user_id)
        except Exception:
            household_id = user_id
        persist_inventory(
            db, household_id, user_id,
            assembled.get('inventory') or [],
            assembled.get('facts') or [])
    return remember_lines_from_facts(assembled.get('facts') or [])


def inventory_payload(db, user_id, user_email):
    """Admin-visible inventory. Empty when the flag is off."""
    payload = {
        'flag_on': source_map_flag_on(),
        'enabled_for': enabled_for(user_email),
        'kinds': list(SOURCE_KINDS),
        'sources': [],
        'facts': [],
    }
    if db is None:
        return payload
    try:
        user = db.get_user(user_id) if hasattr(db, 'get_user') else None
        household_id = (user or {}).get('household_id') or user_id
        payload['sources'] = db.list_household_sources(household_id) or []
        payload['facts'] = db.list_household_source_facts(household_id) or []
    except Exception as e:
        payload['error'] = str(e)[:200]
    return payload
