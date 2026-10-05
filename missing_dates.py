"""Put a real date back on a row that arrived undated.

W0 — Mark Anfang, delivered 2026-08-27 (Resend HTML, id e17f0615).
The opener already knew the days ("Saturday is Jay's preseason
scrimmage", "Thursday is the East River imaging appointment") and the
same season schedule dated Week 2 (Sep 19) and Game 6 (Oct 17). Game 1
vs Yonkers Force and the imaging row rendered as Ongoing — a clock on
the imaging row, no day. The date was in the mail. The row dropped it.

Never invent. A row whose source mail has no date stays undated. A
wrong Saturday sends a mother to the wrong field; an undated row is
only annoying. Round-up mail is never a source here — that class is
another machine's summary, not the original.

SUNSET for MISSING_DATES_W0: retire (make unconditional, delete the
flag) once ON two clean weeks of 2.0 letters with near-term undated
rows down from the ~10/letter baseline and no parent reporting a
wrong newly-filled date.
"""
import os
import re
from datetime import datetime, timedelta

from camp_milestone_evidence import cited_source_id
from date_reader import find_dates, to_iso
from roundup_source import distinctive_tokens, is_roundup


def guard_enabled():
    """MISSING_DATES_W0 (default OFF). Fill an undated 2.0 row when the
    cited source mail states exactly one date next to this row's own
    words. Read at call time. OFF is byte-identical (still logs a
    shadow of what it would fill). SUNSET: retire once ON two clean
    weeks with near-term undated rows down and no wrong filled date."""
    raw = (os.environ.get('MISSING_DATES_W0') or '')
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


_RELATIVE_LINE_RE = re.compile(
    r'(?i)\b(today|tonight|tomorrow|yesterday|'
    r'this\s+(?:saturday|sunday|monday|tuesday|wednesday|thursday|friday|'
    r'weekend)|'
    r'next\s+(?:saturday|sunday|monday|tuesday|wednesday|thursday|friday)|'
    r'this\s+weekend)\b'
)
_WEEKDAY_WORD_RE = re.compile(
    r'(?i)\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b'
)


def _parse_day(value):
    """A calendar day from an email Date header, ISO or RFC 2822.

    `gmail_client._get_email_details` stores the `Date:` header VERBATIM,
    so production rows carry 'Wed, 27 Aug 2026 06:12:03 -0400'. ISO-only
    parsing returned None for every real email, which made _email_anchor
    always None: the relative-date path ("this Saturday") could not run
    in production, and abs_anchor silently degraded to today. Only the
    ISO test fixtures exercised it, so the suite passed on a dead path.
    """
    raw = str(value or '').strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw[:10], '%Y-%m-%d').date()
    except ValueError:
        pass
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(raw)
        return dt.date() if dt is not None else None
    except (TypeError, ValueError, IndexError):
        return None


def _email_day(email):
    """The email's calendar day. Prod Gmail `date` is RFC 2822
    (`Wed, 27 Aug 2026 06:12:03 -0400`); tests often pass ISO.
    Same parser the rest of 2.0 already uses."""
    try:
        from oneshot_digest import _email_day as _oneshot_email_day
        return _oneshot_email_day(email)
    except Exception:
        return _parse_day((email or {}).get('date'))


def _email_anchor(email, today):
    """The email's own day, for resolving a relative on a matching line.

    Relative from stale mail is how a July thread mints a wrong
    Saturday, so an email older than 10 days from today cannot
    resolve a relative. Absolute dates on the same line still work.
    """
    d = _email_day(email)
    if d is None:
        return None
    if today is not None and abs((d - today).days) > 10:
        return None
    return d


def _row_title(row, kind):
    if kind == 'action':
        return (row.get('task') or row.get('title') or '').strip()
    return (row.get('title') or '').strip()


def _date_key(kind):
    return 'deadline' if kind == 'action' else 'date'


def _row_has_day(row, kind):
    key = _date_key(kind)
    raw = row.get(key) or row.get('start_time') or ''
    return _parse_day(raw) is not None


def _source_text(email):
    if not isinstance(email, dict):
        return ''
    return '\n'.join(str(email.get(k) or '') for k in (
        'subject', 'body', 'snippet'))


def _match_tokens(title):
    """Tokens that say WHICH row, not which program.

    'Scarsdale Raider Football: Game 1 vs. Yonkers Force (Home)' shares
    the left half with every other game on that schedule. Matching on
    the whole title lets the JV Home line (another Saturday) steal
    Game 1's date. Prefer the right of a colon when it has two
    distinctive words; otherwise the full title.
    """
    want = distinctive_tokens(title)
    if ':' in (title or ''):
        inst = distinctive_tokens(title.split(':', 1)[1])
        if len(inst) >= 2:
            return inst
    return want


def _line_matches(line, title):
    """True when this line is about THIS row, not a sibling on the
    same schedule.

    Two distinctive tokens when the title has them (Game 1 vs Yonkers
    Force must not take Game 6's Yonkers Saturday). One token when
    that is all the title has (Picture Day, Chess Club) — otherwise
    those rows never match their own line.
    """
    want = _match_tokens(title)
    if not want:
        return False
    hits = 0
    low = (line or '').lower()
    for tok in want:
        if not tok:
            continue
        # Word-shaped, not a substring: "force" must not hit "workforce".
        if re.search(r'(?<![a-z0-9])' + re.escape(tok) + r'(?![a-z0-9])', low):
            hits += 1
    need = 2 if len(want) >= 2 else 1
    return hits >= need


def _dates_on_line(line, anchor):
    """Absolute dates on this line. Empty when the line has none.

    Never invents: find_dates returns nothing unless a real date
    token is in the text.
    """
    if not line or anchor is None:
        return []
    out = []
    seen = set()
    for hit in find_dates(line, anchor=anchor):
        day = (hit.get('date') or '')[:10]
        if day and day not in seen:
            seen.add(day)
            out.append({'date': day, 'time': hit.get('time') or ''})
    return out


def _relative_on_line(line, anchor):
    """One relative ('this Saturday', 'tomorrow') on a matching line,
    resolved against a RECENT email's own day. Two weekday words means
    a schedule, not a day — refuse."""
    if not line or anchor is None:
        return []
    if not _RELATIVE_LINE_RE.search(line):
        return []
    if len(set(m.group(0).lower() for m in _WEEKDAY_WORD_RE.finditer(line))) > 1:
        return []
    iso = to_iso(line, anchor=anchor)
    if not iso:
        return []
    return [{'date': iso[:10], 'time': iso[11:] if len(iso) > 10 else ''}]


def _unique_fill(cands, today):
    """Exactly one future-or-today date among the candidates, or None."""
    days = []
    times = {}
    for c in cands:
        day = (c.get('date') or '')[:10]
        if not day:
            continue
        parsed = _parse_day(day)
        if parsed is None:
            continue
        if today is not None and parsed < today:
            continue
        if day not in times:
            days.append(day)
            times[day] = c.get('time') or ''
        elif c.get('time') and not times[day]:
            times[day] = c['time']
    if len(days) != 1:
        return None
    day = days[0]
    return {'date': day, 'time': times.get(day) or ''}


def _fill_from_email(title, email, today):
    """The one date this email states for this title, or None."""
    if not title or not isinstance(email, dict):
        return None
    if is_roundup(email):
        return None
    text = _source_text(email)
    if not text:
        return None
    # Absolute dates always use the email day (or today) as the
    # year-less anchor. Relative dates need a recent email.
    abs_anchor = _email_day(email) or today
    if abs_anchor is None:
        return None
    rel_anchor = _email_anchor(email, today)

    line_hits = []
    for line in text.splitlines():
        if not _line_matches(line, title):
            continue
        line_hits.extend(_dates_on_line(line, abs_anchor))
        if rel_anchor is not None:
            line_hits.extend(_relative_on_line(line, rel_anchor))
    # Matching lines only. A whole-mail unique-future-date was how
    # Game 1, read in late October, took the JV Saturday (Oct 24)
    # because Sep 5 had passed. If the day is on a different line
    # than this row's words, the row stays undated — that is the
    # plan's trade. Imaging still fills when name and day share a
    # paragraph (one line).
    return _unique_fill(line_hits, today)


def _emails_by_id(emails):
    out = {}
    for em in emails or []:
        if not isinstance(em, dict):
            continue
        gid = str(em.get('gmail_id') or em.get('id') or '').strip()
        if gid and gid not in out:
            out[gid] = em
    return out


def _source_email_for(row, emails, by_id, title):
    gid = cited_source_id(row)
    if gid and gid in by_id:
        return by_id[gid]
    hits = []
    for em in emails or []:
        if not isinstance(em, dict) or is_roundup(em):
            continue
        blob = '\n'.join((
            str(em.get('subject') or ''),
            _source_text(em),
        ))
        if any(_line_matches(line, title) for line in blob.splitlines()):
            hits.append(em)
    if len(hits) == 1:
        return hits[0]
    return None


def recover_missing_dates(parsed, emails, today_iso=None, is_store_floor=None):
    """Fill undated rows in place when the source mail states the day.

    OFF still walks and logs `[missing-dates] SHADOW would_fill=` so
    the flip is a read, then returns the parsed blob unchanged.
    """
    parsed = parsed or {}
    today = _parse_day(today_iso)
    if is_store_floor is None:
        def is_store_floor(_row):
            return False
    emails = [em for em in (emails or []) if isinstance(em, dict)]
    by_id = _emails_by_id(emails)
    would = []

    for kind, key in (('event', 'events'), ('action', 'action_items')):
        for row in (parsed.get(key) or []):
            if not isinstance(row, dict) or is_store_floor(row):
                continue
            if row.get('_check_hidden'):
                continue
            if _row_has_day(row, kind):
                continue
            title = _row_title(row, kind)
            if not title:
                continue
            em = _source_email_for(row, emails, by_id, title)
            filled = _fill_from_email(title, em, today) if em else None
            if not filled:
                continue
            would.append((kind, title, filled['date'], filled.get('time') or ''))
            if not guard_enabled():
                continue
            key_name = _date_key(kind)
            day = filled['date']
            clock = (str(row.get('time') or '').strip()
                     or filled.get('time') or '')
            if kind == 'event':
                try:
                    from oneshot_digest import _day_and_clock
                    row[key_name] = _day_and_clock(day, clock) or day
                except Exception:
                    row[key_name] = f'{day} {clock}'.strip() if clock else day
                if clock and not row.get('time'):
                    row['time'] = clock
            else:
                row[key_name] = day
            row['_missing_date_filled'] = filled['date']
            # Counted so a sudden pile of changed dates sounds an alarm
            # (letter_change_alarm.py). Only a fill that really happened.
            try:
                import letter_change_alarm
                letter_change_alarm.note(
                    parsed, 'near_term_fill', 'act', kind, title, '', day,
                    'source mail states this day on the row\'s own words',
                    'letter')
            except Exception:
                pass

    if would:
        titles = [t[1][:50] for t in would]
        if guard_enabled():
            print('[missing-dates] filled=%d titles=%s' % (len(would), titles))
        else:
            print('[missing-dates] SHADOW would_fill=%d titles=%s'
                  % (len(would), titles))
    return parsed
