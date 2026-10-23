"""The simple letter (founder 2026-10-23): one model call reads the
family's emails and writes the whole letter. Code only checks the dates.

"Fix the wrong date issue. It can't be a patch. It must be holistic and
simple. AI is smart enough to read and summarize."

Today's pipeline is a writer plus dozens of code passes (carry-forward out
of a saved store, folds, floors, date checks). Wrong dates mostly come
from three places: a newer email moved a date and the letter kept the old
one; a saved row with no email behind it keeps printing; the wrong clock
time was lifted from an email (refreshments instead of the start, a
dismissal instead of a party, PST instead of ET).

This engine has no saved store. Its memory is the set of SOURCE EMAILS
behind yesterday's delivered letter, fetched again and read fresh with
today's mail. One model call sees every message, grouped by thread with the
newest last, and writes the letter. Then plain code verifies every date and
time against an exact quote from the email the model cited. A date that
cannot be verified is blanked (the row stays, "date to confirm"), never
guessed.

Shadow-only: reached from the admin writer bake-off, sends nothing and
saves nothing to the family. Never raises; failures come back as
{'error': ...}.
"""
import html as _html
import re
import time
from datetime import date as _date, datetime, timezone
from zoneinfo import ZoneInfo

# Prompt budget (characters of email text). Oldest threads go first.
PROMPT_CHAR_BUDGET = 300000
# Memory: emails behind yesterday's letter that today's window lacks.
MEMORY_MAX_FETCHES = 30
MEMORY_SECONDS = 45
MAX_TOKENS = 16000
# Days ahead the letter looks.
HORIZON_DAYS = 60
# A to-do still owed after its day keeps printing this many days.
TODO_GRACE_DAYS = 3
# How many of yesterday's titles are shown for continuity.
LAST_LETTER_TITLES = 80
# Texts, uploads and forwards keep no readable Gmail original to fetch.
_NO_FETCH_PREFIXES = ('sms-', 'upload-', 'fwd-')

_ID_ITEM_RE = re.compile(r'/email/item/[a-z]+/[^?\s"\'<>]+\?[^"\'<>\s]*?'
                         r'\bs=([0-9A-Za-z_-]{6,})')
_ID_DIRECT_RE = re.compile(r'/email/(?!item/)([0-9A-Za-z_-]{6,})(?=[?"\'<>&/\s])')
_REPLY_PREFIX_RE = re.compile(r'^\s*(?:(?:re|fwd?|fw)\s*:\s*)+', re.I)

# A zone name counts only right after a clock ("6 PM PST", "7:00 (Pacific)"),
# so "Central Park" or "at" never reads as a zone.
_CLOCK_BEFORE = r"(?i:\d|[ap]\.?m\.?)\s*[\(,]?\s*"
_TZ_WORDS = (
    # (regex of what an email writes after a clock, IANA zone)
    (_CLOCK_BEFORE + r'(?:PST|PDT|PT|Pacific)\b', 'America/Los_Angeles'),
    (_CLOCK_BEFORE + r'(?:MST|MDT|MT|Mountain)\b', 'America/Denver'),
    (_CLOCK_BEFORE + r'(?:CST|CDT|CT|Central)\b', 'America/Chicago'),
    (_CLOCK_BEFORE + r'(?:EST|EDT|ET|Eastern)\b', 'America/New_York'),
)
_CLOCK_AMPM_RE = re.compile(
    r'(?<![\d:])(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\b\.?', re.I)
# "6 to 9 PM", "6:00-9:00 pm": the first clock shares the last one's AM/PM.
_CLOCK_RANGE_RE = re.compile(
    r'(?<![\d:])(\d{1,2})(?::(\d{2}))?\s*(?:-|\u2013|\u2014|to|until)\s*'
    r'\d{1,2}(?::\d{2})?\s*([ap])\.?\s*m\b', re.I)
# A bare H:MM is a clock only when it cannot be read two ways (13:00 or
# 08:30). "9:00" with no AM/PM stays unproven.
_CLOCK_24_RE = re.compile(
    r'(?<![\d:])(0\d|1[3-9]|2[0-3]):([0-5]\d)(?![\d:]|\s*[ap]\.?\s*m)', re.I)
_NOON_RE = re.compile(r'\bnoon\b', re.I)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _norm(text):
    """Whitespace- and case-insensitive; punctuation kept."""
    return re.sub(r'\s+', ' ', str(text or '')).strip().lower()


def _email_id(em):
    em = em or {}
    return str(em.get('gmail_id') or em.get('id') or '').strip()


def _zone(name):
    try:
        return ZoneInfo(name or 'America/New_York')
    except Exception:
        return ZoneInfo('America/New_York')


def _sent_instant(em):
    """When an email was sent, as an aware datetime, or None. The Gmail
    receipt clock first (epoch ms), then the Date header, then ISO."""
    em = em or {}
    raw = str(em.get('received_at') or '').strip()
    if raw.isdigit():
        try:
            return datetime.fromtimestamp(int(raw) / 1000.0, timezone.utc)
        except Exception:
            pass
    for key in ('date', 'source_timestamp'):
        raw = str(em.get(key) or '').strip()
        if not raw:
            continue
        try:
            from email.utils import parsedate_to_datetime
            dt = parsedate_to_datetime(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except Exception:
            pass
        try:
            dt = datetime.fromisoformat(raw.replace('Z', '+00:00'))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except Exception:
            pass
    return None


def _thread_key(em):
    tid = str(em.get('thread_id') or em.get('threadId') or '').strip()
    if tid:
        return 'thread:' + tid
    subj = _REPLY_PREFIX_RE.sub('', str(em.get('subject') or ''))
    return 'subject:' + re.sub(r'\s+', ' ', subj).strip().lower()


def _day(value):
    try:
        return _date.fromisoformat(str(value or '')[:10])
    except Exception:
        return None


def _clock_minutes(text):
    """Every clock time written in `text`, as minutes after midnight."""
    found = set()
    s = str(text or '')
    for h, m, ap in _CLOCK_AMPM_RE.findall(s):
        hour = int(h)
        if not 1 <= hour <= 12:
            continue
        hour = hour % 12 + (12 if ap.lower() == 'p' else 0)
        found.add(hour * 60 + int(m or 0))
    for h, m, ap in _CLOCK_RANGE_RE.findall(s):
        hour = int(h)
        if not 1 <= hour <= 12:
            continue
        hour = hour % 12 + (12 if ap.lower() == 'p' else 0)
        found.add(hour * 60 + int(m or 0))
    for h, m in _CLOCK_24_RE.findall(s):
        found.add(int(h) * 60 + int(m))
    if _NOON_RE.search(s):
        found.add(12 * 60)
    return found


def _format_minutes(minutes):
    hour, minute = divmod(int(minutes), 60)
    suffix = 'AM' if hour < 12 else 'PM'
    return f'{(hour % 12) or 12}:{minute:02d} {suffix}'


def _zone_shifted_minutes(quote, minutes, day, family_zone):
    """If the quote names a time zone other than the family's, the same
    clocks as they read in the family's zone. The writer is told to
    convert; code accepts exactly that conversion and nothing else."""
    out = set()
    for pattern, zone_name in _TZ_WORDS:
        if not re.search(pattern, quote or ''):
            continue
        if zone_name == family_zone.key:
            continue
        try:
            src = ZoneInfo(zone_name)
        except Exception:
            continue
        base = day or _date.today()
        for m in minutes:
            try:
                stamp = datetime(base.year, base.month, base.day,
                                 m // 60, m % 60, tzinfo=src)
                local = stamp.astimezone(family_zone)
                out.add(local.hour * 60 + local.minute)
            except Exception:
                continue
    return out


def _names_foreign_zone(quote, family_zone):
    """True when the quote writes a clock in a zone that is not the
    family's."""
    for pattern, zone_name in _TZ_WORDS:
        if zone_name != family_zone.key and re.search(pattern, quote or ''):
            return True
    return False


def quote_dates(quote, anchor):
    """Every day the quote states, resolved from the sender's sent day:
    plain dates, ranges (both ends), and relative words (tomorrow, this
    Friday). Pure."""
    import date_reader
    found = set()
    if not quote or anchor is None:
        return found
    try:
        for hit in date_reader.find_dates(quote, anchor=anchor):
            if hit.get('date'):
                found.add(hit['date'][:10])
    except Exception:
        pass
    try:
        rng = date_reader.parse_range(quote, anchor=anchor)
        if rng:
            found.update(rng)
    except Exception:
        pass
    try:
        # Relative words and bare weekdays: only the email's own sent day
        # can resolve them, which is why the anchor is the SENT day.
        rel = date_reader._parse_relative(quote, anchor)
        if rel:
            found.add(rel.isoformat())
    except Exception:
        pass
    return found


# ---------------------------------------------------------------------------
# 1. Memory: the emails behind yesterday's delivered letter
# ---------------------------------------------------------------------------

def letter_email_ids(html):
    """Gmail ids a delivered letter links to, in order, no repeats.
    Both link shapes: /email/item/<kind>/<id>?...&s=<gmail_id> and
    /email/<gmail_id>?..."""
    text = _html.unescape(str(html or ''))
    hits = []
    for rx in (_ID_ITEM_RE, _ID_DIRECT_RE):
        for m in rx.finditer(text):
            hits.append((m.start(), m.group(1)))
    out = []
    for _, gid in sorted(hits):
        if gid.startswith(_NO_FETCH_PREFIXES) or gid in out:
            continue
        out.append(gid)
    return out


def _email_from_original(original):
    """A fetched original as the same dict shape the gather produces."""
    return {
        'gmail_id': str(original.get('gmail_id') or ''),
        'thread_id': str(original.get('thread_id')
                         or original.get('threadId') or ''),
        'sender': str(original.get('sender') or ''),
        'subject': str(original.get('subject') or ''),
        'date': str(original.get('date') or ''),
        'received_at': str(original.get('received_at') or ''),
        'source_timestamp': str(original.get('source_timestamp') or ''),
        'body': str(original.get('body') or ''),
        'raw_html': str(original.get('raw_html') or ''),
        '_from_memory': True,
    }


def memory_emails(db, user_id, today_iso, have_ids, fetch_original=None,
                  max_fetches=MEMORY_MAX_FETCHES, seconds=MEMORY_SECONDS,
                  clock=time.time):
    """The emails behind yesterday's letter that today's window does not
    already hold, fetched fresh one at a time. Returns (emails, stats).
    Never raises; a failed fetch is skipped."""
    stats = {'memory_ids': 0, 'memory_fetched': 0, 'memory_failed': 0}
    out = []
    try:
        import carry_forward
        _sent, html = carry_forward.last_letter(db, user_id, today_iso)
        ids = [g for g in letter_email_ids(html) if g not in have_ids]
    except Exception as exc:
        print(f'[simple-letter] memory read failed (non-fatal): {exc}')
        return out, stats
    stats['memory_ids'] = len(ids)
    if fetch_original is None:
        try:
            from amendment_source_context import fetch_original_source
            fetch_original = fetch_original_source
        except Exception:
            return out, stats
    started = clock()
    for gid in ids[:max_fetches]:
        if clock() - started > seconds:
            break
        try:
            original = fetch_original(user_id, gid)
        except Exception:
            original = None
        if not isinstance(original, dict) or not original.get('body'):
            stats['memory_failed'] += 1
            continue
        original = dict(original)
        original.setdefault('gmail_id', gid)
        out.append(_email_from_original(original))
        stats['memory_fetched'] += 1
    return out, stats


# ---------------------------------------------------------------------------
# 2. Prepare: trim, group by thread, order, number
# ---------------------------------------------------------------------------

def prepare_emails(emails, user_email, tz, budget=PROMPT_CHAR_BUDGET):
    """Trimmed emails grouped into threads, newest thread last, messages
    oldest to newest inside a thread, oldest threads dropped first when
    over budget. Returns (threads, numbered, info):
      threads  [{'label', 'messages': [msg...]}]
      numbered {n: msg} for verification
    where msg = {'n', 'email', 'id', 'subject', 'sender', 'text', 'sent'}."""
    import oneshot_digest
    kept = oneshot_digest._writer_source_emails(
        list(emails or []), user_email, True)
    msgs, seen = [], set()
    for em in kept:
        if not isinstance(em, dict):
            continue
        gid = _email_id(em)
        if gid and gid in seen:
            continue
        if gid:
            seen.add(gid)
        raw = em.get('body') or em.get('snippet') or ''
        try:
            text = oneshot_digest.trim_body(
                raw, oneshot_digest._writer_body_cap(em),
                oneshot_digest._writer_attach_cap(em))
        except Exception:
            text = str(raw)[:oneshot_digest.MAX_BODY_CHARS]
        msgs.append({'email': em, 'id': gid,
                     'subject': str(em.get('subject') or ''),
                     'sender': str(em.get('sender') or em.get('from') or ''),
                     'text': text, 'sent': _sent_instant(em)})
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    groups = {}
    for i, m in enumerate(msgs):
        m['_i'] = i
        groups.setdefault(_thread_key(m['email']), []).append(m)
    threads = []
    for key, members in groups.items():
        members.sort(key=lambda m: (m['sent'] or epoch, m['_i']))
        newest = members[-1]['sent'] or epoch
        size = sum(len(m['text']) + len(m['subject']) + len(m['sender']) + 120
                   for m in members)
        threads.append({'key': key, 'messages': members, 'newest': newest,
                        'size': size, '_i': members[-1]['_i']})
    threads.sort(key=lambda t: (t['newest'], t['_i']))
    dropped = 0
    total = sum(t['size'] for t in threads)
    while threads and total > budget and len(threads) > 1:
        total -= threads[0]['size']
        threads.pop(0)
        dropped += 1
    numbered = {}
    n = 0
    for t_no, t in enumerate(threads, 1):
        t['label'] = f'THREAD {t_no}'
        for m in t['messages']:
            n += 1
            m['n'] = n
            numbered[n] = m
    info = {'emails': n, 'threads': len(threads),
            'threads_dropped': dropped, 'chars': total}
    return threads, numbered, info


def _sent_label(sent, tz):
    if not sent:
        return 'unknown'
    try:
        return sent.astimezone(tz).strftime('%a %b %d, %Y %I:%M %p').replace(
            ' 0', ' ')
    except Exception:
        return 'unknown'


def _roster_lines(children):
    lines = []
    for c in children or []:
        name = str((c or {}).get('name') or '').strip()
        if not name:
            continue
        bits = [name]
        grade = str(c.get('grade') or '').strip()
        school = str(c.get('school') or '').strip()
        if grade:
            bits.append(f'grade {grade}')
        if school:
            bits.append(school)
        lines.append('- ' + ', '.join(bits))
    return lines or ['- (no kids on file)']


def build_prompt(today_iso, tz, children, threads, last_titles):
    today = _day(today_iso) or _date.today()
    lines = [
        'You write a family\'s daily school-and-activities briefing from '
        'their email.',
        f'Today is {today.strftime("%A, %B %d, %Y")}. The family\'s time zone '
        f'is {tz.key}.',
        'The kids:',
        *_roster_lines(children),
        '',
        'Rules:',
        f'- Write the letter a careful parent assistant would: things these '
        f'kids need or are doing in the next {HORIZON_DAYS} days, plus '
        'to-dos (forms, payments, RSVPs, sign-ups) still open. Leave out '
        'ads, parent-only errands, and things already past.',
        '- Every date, time and place must be copied from an email. If a '
        'later email in the same thread or on the same topic changes, '
        'moves or cancels something, use the latest one. If emails '
        'disagree and you cannot tell which is newer, leave the date '
        'blank.',
        '- Resolve relative words ("tomorrow", "this Friday", "next week") '
        'from the SENT date of the email that says them.',
        '- Never use an email\'s sent time, a reply header ("On Tue, Oct 20 '
        'at 7:54 PM ... wrote"), or a received time as an event time.',
        '- Use the start time of the thing itself, not arrival, '
        'refreshments, doors, dismissal or pickup, unless the item IS that '
        '(e.g. "early dismissal 12:30"). If the email gives a time in '
        'another time zone, convert it to the family\'s time zone.',
        '- A multi-day thing is one item with a start and end date. A '
        'weekly class is one item.',
        '- One item per real-world thing: never list the same thing twice.',
        '- For each item give "email" (the EMAIL number it came from, the '
        'newest one that states its date) and "date_quote": the exact words '
        '(5-25 words, copied character for character) from that email that '
        'state the date and, if given, the time.',
        '- JSON only: {"items":[{"kind":"event|todo|change","title":"...",'
        '"kid":"name or blank","date":"YYYY-MM-DD or blank","end_date":"",'
        '"time":"h:mm AM/PM or blank","place":"","note":"one short line",'
        '"email":N,"date_quote":"..."}]}  "change" = a cancellation or '
        'schedule change.',
        '',
    ]
    if last_titles:
        lines.append('LAST LETTER, for continuity only: never a source of '
                     'dates; check every item against the emails:')
        lines.extend('- ' + t for t in last_titles)
        lines.append('')
    lines.append('THE EMAILS (threads oldest to newest; inside a thread, '
                 'oldest message first):')
    for t in threads:
        lines.append('')
        first = t['messages'][0]['subject'] or '(no subject)'
        lines.append(f'=== {t["label"]}: {first} ===')
        for m in t['messages']:
            lines.append(f'EMAIL {m["n"]}')
            lines.append(f'From: {m["sender"]}')
            lines.append(f'Subject: {m["subject"]}')
            lines.append(f'Sent: {_sent_label(m["sent"], tz)}')
            lines.append(m['text'])
            lines.append('')
    return '\n'.join(lines)


# ---------------------------------------------------------------------------
# 5. Verify: code checks every date and time against an exact quote
# ---------------------------------------------------------------------------

def verify_item(item, numbered, tz, stats):
    """Check one model item against the email it cites. Returns a clean
    dict. A date or time the email's own words do not state is blanked;
    the row (title, note, kid) always stays."""
    out = {
        'kind': item['kind'], 'title': item['title'], 'kid': item['kid'],
        'date': item['date'], 'end_date': item['end_date'],
        'time': item['time'], 'place': item['place'], 'note': item['note'],
        'gmail_id': '', 'source_subject': '', 'source_quote': '',
    }
    msg = numbered.get(item['email'])
    quote = item['date_quote']
    quote_ok = False
    if msg is not None:
        out['gmail_id'] = msg['id']
        out['source_subject'] = msg['subject']
        from letter_ledger_engine import evidence_of, quote_verifies
        evidence = evidence_of(
            {'subject': msg['subject'], 'sender': msg['sender'],
             'body': msg['text']}, cap=len(msg['text']) + 1)
        quote_ok = bool(quote) and quote_verifies(quote, evidence)
        if not item['date'] and not item['time'] and not quote:
            # No date or time claimed, so nothing to prove. A place counts
            # only when the email says it.
            if out['place'] and _norm(out['place']) not in evidence:
                out['place'] = ''
            return out
    if not quote_ok:
        # Nothing the email says backs this row's date, time or place.
        stats['blanked_dates'] += 1 if item['date'] else 0
        stats['blanked_times'] += 1 if item['time'] else 0
        stats['quote_failed'] += 1 if quote else 0
        out['date'] = out['end_date'] = out['time'] = out['place'] = ''
        return out
    out['source_quote'] = quote
    if out['place'] and _norm(out['place']) not in evidence:
        # A place counts only when the email says it, in its words.
        out['place'] = ''
    sent = msg['sent']
    anchor = sent.astimezone(tz).date() if sent else None
    days = quote_dates(quote, anchor) if anchor else set()
    if out['date']:
        if out['date'] in days:
            stats['verified_dates'] += 1
            if out['end_date'] and out['end_date'] not in days:
                out['end_date'] = ''
        else:
            stats['blanked_dates'] += 1
            out['date'] = out['end_date'] = ''
            if out['time']:
                stats['blanked_times'] += 1
            out['time'] = ''
    elif out['end_date']:
        out['end_date'] = ''
    if out['time']:
        wanted = _clock_minutes(out['time'])
        written = _clock_minutes(quote)
        shifted = _zone_shifted_minutes(
            quote, written, _day(out['date']), tz)
        # A quote that names another zone ("1:00 PM PST") only proves the
        # converted clock; copying the unconverted one is the bug the
        # writer was told not to make.
        allowed = shifted if _names_foreign_zone(quote, tz) else written
        matched = wanted & allowed
        if matched:
            out['time'] = _format_minutes(min(matched))
        else:
            out['time'] = ''
            stats['blanked_times'] += 1
    return out


def _clean_items(data):
    """The model's items, coerced to plain strings. Anything that is not
    a titled item is dropped."""
    raw = data.get('items') if isinstance(data, dict) else None
    out = []
    for it in raw if isinstance(raw, list) else []:
        if not isinstance(it, dict):
            continue
        title = str(it.get('title') or '').strip()
        if not title:
            continue
        kind = str(it.get('kind') or 'event').strip().lower()
        if kind not in ('event', 'todo', 'change'):
            kind = 'event'
        try:
            email_no = int(it.get('email'))
        except (TypeError, ValueError):
            email_no = 0

        def _iso(value):
            d = _day(value) if re.match(r'^\d{4}-\d{2}-\d{2}',
                                        str(value or '').strip()) else None
            return d.isoformat() if d else ''
        out.append({
            'kind': kind, 'title': title,
            'kid': str(it.get('kid') or '').strip(),
            'date': _iso(it.get('date')), 'end_date': _iso(it.get('end_date')),
            'time': str(it.get('time') or '').strip(),
            'place': str(it.get('place') or '').strip(),
            'note': str(it.get('note') or '').strip(),
            'email': email_no,
            'date_quote': str(it.get('date_quote') or '').strip(),
        })
    return out


# ---------------------------------------------------------------------------
# 6. Map to the parsed dict the renderer eats
# ---------------------------------------------------------------------------

def to_parsed(items, today_iso, email_count):
    """Verified items as the parsed dict `render_oneshot_html` takes.
    Past events are dropped; an open to-do is kept whatever its date."""
    today = _day(today_iso) or _date.today()
    events, actions, dropped_past = [], [], 0
    for it in items:
        if it['kind'] == 'todo':
            due = _day(it['date'])
            if due is not None and (today - due).days > TODO_GRACE_DAYS:
                # The letter's usual grace for a to-do still owed after
                # its day; past that it is over.
                dropped_past += 1
                continue
            actions.append({
                'task': it['title'], 'deadline': it['date'],
                'child': it['kid'], 'urgency': 'medium',
                'description': it['note'],
                'source_subject': it['source_subject'],
                'gmail_id': it['gmail_id'], 'parent_actionable': 1,
            })
            continue
        last = _day(it['end_date']) or _day(it['date'])
        if last is not None and last < today:
            dropped_past += 1
            continue
        events.append({
            'title': it['title'], 'date': it['date'],
            'end_date': it['end_date'], 'time': it['time'],
            'child': it['kid'], 'location': it['place'],
            'description': it['note'],
            'source_subject': it['source_subject'],
            'gmail_id': it['gmail_id'], 'source_quote': it['source_quote'],
        })
    return {
        'summary': '', 'events': events, 'action_items': actions,
        'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
        '_email_count': email_count, '_one_brain_two_layer': True,
        '_simple_letter': True,
    }, dropped_past


# ---------------------------------------------------------------------------
# The engine
# ---------------------------------------------------------------------------

def build_simple_letter(db, user_id, user_email, emails, children, today_iso,
                        model=None, fetch_original=None, client=None):
    """One model call over the family's emails -> a parsed dict the 2.0
    renderer eats, with `_simple_stats`. Never raises: any failure comes
    back as {'error': ...}. `client` and `fetch_original` are injectable
    for tests."""
    started = time.time()
    try:
        import llm_client
        import oneshot_digest
        user = None
        try:
            user = db.get_user(user_id)
        except Exception:
            user = None
        tz = _zone((user or {}).get('timezone'))
        stats = {'verified_dates': 0, 'blanked_dates': 0,
                 'blanked_times': 0, 'quote_failed': 0}

        have = {_email_id(e) for e in emails or [] if isinstance(e, dict)}
        have.discard('')
        remembered, mem_stats = memory_emails(
            db, user_id, today_iso, have, fetch_original=fetch_original)
        stats.update(mem_stats)
        threads, numbered, info = prepare_emails(
            list(emails or []) + remembered, user_email, tz)
        stats.update(info)

        last_titles = []
        try:
            import carry_forward
            _sent, last_html = carry_forward.last_letter(
                db, user_id, today_iso)
            seen_titles = set()
            for r in oneshot_digest.bakeoff_rows(last_html):
                t = str(r.get('title') or '').strip()
                if t and t.lower() not in seen_titles:
                    seen_titles.add(t.lower())
                    last_titles.append(t)
        except Exception:
            last_titles = []
        last_titles = last_titles[:LAST_LETTER_TITLES]

        prompt = build_prompt(today_iso, tz, children, threads, last_titles)
        model = model or oneshot_digest._oneshot_model(None)
        client = client or oneshot_digest._oneshot_client(model)
        resp = oneshot_digest._messages_create(
            client, **oneshot_digest._oneshot_create_kwargs(
                model, prompt, max_tokens=MAX_TOKENS))
        oneshot_digest._log_oneshot_call(
            resp, 'simple_letter', model, user_id)
        data = oneshot_digest._extract_json(llm_client.response_text(resp))

        items = [verify_item(it, numbered, tz, stats)
                 for it in _clean_items(data)]
        stats['items'] = len(items)
        parsed, dropped_past = to_parsed(items, today_iso, info['emails'])
        stats['dropped_past'] = dropped_past
        stats['seconds'] = round(time.time() - started, 1)
        parsed['_simple_stats'] = stats
        parsed['_model'] = model
        print('[simple-letter] ' + ' '.join(
            f'{k}={v}' for k, v in stats.items()))
        return parsed
    except Exception as exc:
        print(f'[simple-letter] failed: {type(exc).__name__}: {exc}')
        return {'error': f'{type(exc).__name__}: {exc}'[:300]}


def render_simple_letter(db, user_id, parsed):
    """(html, text, subject) through the same 2.0 renderer a live letter
    uses. Nothing is sent or saved."""
    import oneshot_digest
    return oneshot_digest.render_oneshot_html(
        db, user_id, parsed, strict_shadow=True)
