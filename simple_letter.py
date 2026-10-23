"""The simple letter (founder 2026-10-23): one model call reads the
family's emails and writes the whole letter. Code only checks the facts.

"Fix the wrong date issue. It can't be a patch. It must be holistic and
simple. AI is smart enough to read and summarize."

Today's pipeline is a writer plus dozens of code passes (carry-forward out
of a saved store, folds, floors, date checks). Wrong dates mostly come
from three places: a newer email moved a date and the letter kept the old
one; a saved row with no email behind it keeps printing; the wrong clock
time was lifted from an email (refreshments instead of the start, a
dismissal instead of a party, PST instead of ET).

This engine has no saved store. Its memory is the set of SOURCE EMAILS
behind its own last run (or, the first time, yesterday's delivered letter),
fetched again through the same Gmail path as fresh mail, so attachment text
comes back too, and read fresh with today's mail. One model call sees every
message, grouped by thread with the newest last, and writes the letter.

The division of labour (Astra's review of PR 700):

* The AI interprets: which date is the event day and which is the old one,
  whether something moved or was cancelled, what the parent already did.
* Code checks provenance, literally and by name: the quote is in the email
  (`quote_found`), the date is in the quote (`date_in_quote`), the clock is
  in the quote (`time_in_quote`). It never claims the meaning is right.
* Dates and times live ONLY in the structured fields. A date or clock in
  the title or note is a second claim, so it is read with the same
  readers; a note that states one the item does not is dropped
  (`prose_claim_unverified`), a title that does is counted
  (`title_claim_unverified`).
* After the letter renders, the printed rows are read back and compared
  with the checked items (`display_mismatch`). Nothing that edits facts
  runs between the check and the print (`_render_only`).
* Meaning is measured independently, by the bake-off judge and by the
  fixed-input cases in `letter_facts_eval.py` (`LETTER_FACTS_ENGINE=simple`).

Shadow-only: reached from the admin writer bake-off, sends nothing and
saves nothing to the family. Every stage of a run is kept in one JSON
artifact beside the HTML. Never raises; failures come back as
{'error': ...}.
"""
import hashlib
import html as _html
import json
import re
import time
from datetime import date as _date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

# Prompt budget (characters of email text). Oldest threads go first.
PROMPT_CHAR_BUDGET = 300000
# Memory: emails behind the last run that today's window lacks.
MEMORY_MAX_FETCHES = 30
MEMORY_SECONDS = 45
MAX_TOKENS = 16000
# Days ahead the letter looks.
HORIZON_DAYS = 60
# How many of the last run's titles are shown for continuity.
LAST_LETTER_TITLES = 80
# What the parent did (marked done, hid) in this many days is shown to the AI.
PARENT_ACTION_DAYS = 30
PARENT_ACTION_LINES = 60
# Texts, uploads and forwards keep no readable Gmail original to fetch.
_NO_FETCH_PREFIXES = ('sms-', 'upload-', 'fwd-')
# What the AI says each item's date IS, and where the item stands.
ROLES = ('event_day', 'deadline', 'new_date', 'old_date', 'sign_up', 'other')
STATUSES = ('current', 'moved', 'cancelled', 'done', 'expired')
_OVER_STATUSES = ('done', 'cancelled', 'expired')
_LOAD = object()        # "read the last saved run yourself"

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


def _bump(stats, key, n=1):
    stats[key] = stats.get(key, 0) + n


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


def _zone_names(quote):
    """The IANA zones a quote writes right after a clock."""
    return [zone_name for pattern, zone_name in _TZ_WORDS
            if re.search(pattern, quote or '')]


def _zone_shifted_minutes(quote, minutes, day, family_zone):
    """If the quote names a time zone other than the family's, the same
    clocks as they read in the family's zone. Used by the bake-off judge
    to tell a correct conversion from a wrong time."""
    out = set()
    for zone_name in _zone_names(quote):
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


def candidate_instants(quote, days, clocks, family_zone):
    """Every (YYYY-MM-DD, minutes) instant the quote can state, as it reads
    on the family's clock.

    A quote that names another zone ("October 29 at 10:00 PM Pacific")
    states an instant, not a date and a clock: the day can change with the
    conversion (10 PM Pacific is 1 AM Eastern the NEXT day). So the
    candidates are every (quote date, written clock) in the SOURCE zone,
    converted to the family's zone, and an item is accepted only when its
    (date, time) pair is one of them. With no zone named, or the family's
    own zone named, the written pairs stand as written."""
    names = _zone_names(quote)
    foreign = [z for z in names if z != family_zone.key]
    pairs = set()
    if not foreign or family_zone.key in names:
        for d in days:
            for m in clocks:
                pairs.add((d, m))
    for zone_name in foreign:
        try:
            src = ZoneInfo(zone_name)
        except Exception:
            continue
        for d in days:
            day = _day(d)
            if day is None:
                continue
            for m in clocks:
                try:
                    stamp = datetime(day.year, day.month, day.day,
                                     m // 60, m % 60, tzinfo=src)
                    local = stamp.astimezone(family_zone)
                    pairs.add((local.date().isoformat(),
                               local.hour * 60 + local.minute))
                except Exception:
                    continue
    return pairs


def quote_dates(quote, anchor):
    """Every day the quote states, resolved from the sender's sent day:
    plain dates and ranges (both ends). A relative word ("tomorrow", "this
    Friday") is read ONLY when the quote holds no absolute date at all, so
    "Thursday, October 29" never also yields the 22nd. Pure."""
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
    if found:
        return found
    try:
        # Relative words and bare weekdays: only the email's own sent day
        # can resolve them, which is why the anchor is the SENT day.
        rel = date_reader._parse_relative(quote, anchor)
        if rel:
            found.add(rel.isoformat())
    except Exception:
        pass
    return found


def prose_claims(text, anchor):
    """(dates, clocks) a piece of prose states, read with the same readers
    that read the quotes: `date_reader` and `_clock_minutes`."""
    import date_reader
    dates = set()
    if not text:
        return dates, set()
    try:
        for hit in date_reader.find_dates(text, anchor=anchor):
            if hit.get('date'):
                dates.add(hit['date'][:10])
    except Exception:
        pass
    try:
        rng = date_reader.parse_range(text, anchor=anchor)
        if rng:
            dates.update(rng)
    except Exception:
        pass
    return dates, _clock_minutes(text)


def _span_days(start, end):
    first = _day(start)
    if first is None:
        return set()
    last = _day(end) or first
    out, cur = set(), first
    while cur <= last and len(out) < 400:
        out.add(cur.isoformat())
        cur += timedelta(days=1)
    return out


# ---------------------------------------------------------------------------
# Evidence an email carries: its attachments
# ---------------------------------------------------------------------------

_ATTACH_FLAGS = ('has_pdf', 'has_ics', 'has_docx', 'has_xlsx', 'has_image')


def attachment_info(em):
    """(attachment count, evidence_complete) for one email dict.

    An attachment's text rides inside the body under a marker, so the
    count is the markers present (or the `has_*` flags a Gmail details
    dict carries, whichever is larger). `evidence_complete` is False when
    an attachment exists but no text came back for it: extraction failed,
    an image-only PDF, or extraction still pending."""
    em = em or {}
    body = str(em.get('body') or '')
    try:
        from attachment_text import MARKERS
    except Exception:
        MARKERS = ()
    n = max(sum(1 for m in MARKERS if m in body),
            sum(1 for k in _ATTACH_FLAGS if em.get(k)))
    failed = bool(em.get('pdf_extraction_failed'))
    no_text = bool(em.get('pdf_no_text'))
    pending = str(em.get('attachment_extraction_status') or '') == 'pending'
    if failed or no_text:
        n = max(n, 1)
    return n, not (failed or no_text or pending)


# ---------------------------------------------------------------------------
# 0. What the parent already did
# ---------------------------------------------------------------------------

def parent_actions(db, user_id, today_iso, days=PARENT_ACTION_DAYS,
                   limit=PARENT_ACTION_LINES):
    """Items the parent marked done or hid in the last `days` days, newest
    first: [{'what': 'done'|'hid', 'title', 'kid', 'date', 'when'}].
    Read-only context for the AI; code never drops anything because of it.
    Never raises."""
    out = []
    today = _day(today_iso) or _date.today()
    cutoff = (today - timedelta(days=days)).isoformat()
    try:
        for r in db.get_dismissed_items_detailed(user_id, days=days,
                                                 limit=limit) or []:
            out.append({'what': 'hid', 'title': str(r.get('title') or ''),
                        'kid': str(r.get('kid') or ''),
                        'date': str(r.get('item_date') or ''),
                        'when': str(r.get('dismissed_at') or '')[:10]})
    except Exception as exc:
        print(f'[simple-letter] dismissed items unreadable (non-fatal): {exc}')
    try:
        for r in db.get_done_actions(user_id, limit=limit) or []:
            when = str(r.get('done_at') or '')[:10]
            if when and when < cutoff:
                continue
            out.append({'what': 'done', 'title': str(r.get('task') or ''),
                        'kid': str(r.get('child_name') or ''),
                        'date': str(r.get('deadline') or '')[:10],
                        'when': when})
    except Exception as exc:
        print(f'[simple-letter] done items unreadable (non-fatal): {exc}')
    out = [r for r in out if r['title']]
    out.sort(key=lambda r: r['when'], reverse=True)
    return out[:limit]


# ---------------------------------------------------------------------------
# 1. Memory: the emails behind the last run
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


def make_gmail_fetch(user_id):
    """fetch(user_id, gmail_id) -> an email dict read through the SAME Gmail
    path the daily gather uses (`GmailClient._get_email_details`), so a
    remembered email carries its attachment, PDF and calendar text exactly
    as a fresh one does. One client, built on first use, bound to the
    mailbox like the gather's. Returns None for an email that cannot be
    read; raises only what the caller's loop already catches."""
    holder = {}

    def fetch(_uid, gmail_id):
        import oneshot_digest
        gmail = holder.get('client')
        if gmail is None:
            from auth import get_user_credentials
            from gmail_client import GmailClient
            creds = get_user_credentials(user_id)
            if not creds:
                return None
            gmail = GmailClient(credentials=creds)
            oneshot_digest._bind_mailbox_user(gmail, user_id)
            holder['client'] = gmail
        details = gmail._get_email_details(gmail_id)
        if not details:
            return None
        row = oneshot_digest._window_email_from_details(gmail_id, details)
        if not row:
            return None
        for key in _ATTACH_FLAGS + ('pdf_extraction_failed', 'pdf_no_text',
                                    'attachment_extraction_status'):
            if key in details:
                row[key] = details[key]
        return row

    return fetch


def _email_from_original(original):
    """A fetched original as the same dict shape the gather produces."""
    out = {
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
    for key in _ATTACH_FLAGS + ('pdf_extraction_failed', 'pdf_no_text',
                                'attachment_extraction_status'):
        if key in original:
            out[key] = original[key]
    out['_attachments'], out['_evidence_complete'] = attachment_info(out)
    return out


def memory_source(db, user_id, today_iso, previous_run=None):
    """Where the remembered emails come from, in order: (1) the checked
    items of this engine's own last saved run for the family, from a
    previous day; (2) only when there is none, yesterday's delivered letter
    (a bootstrap). Returns (ids, source, titles)."""
    if isinstance(previous_run, dict):
        ids, titles = [], []
        for it in previous_run.get('checked_items') or []:
            if not isinstance(it, dict) or it.get('printed') is False:
                continue
            gid = str(it.get('gmail_id') or '').strip()
            if gid and not gid.startswith(_NO_FETCH_PREFIXES) and (
                    gid not in ids):
                ids.append(gid)
            t = str(it.get('title') or '').strip()
            if t and t.lower() not in [x.lower() for x in titles]:
                titles.append(t)
        return ids, 'saved_run', titles
    try:
        import carry_forward
        import oneshot_digest
        _sent, html = carry_forward.last_letter(db, user_id, today_iso)
        titles, seen = [], set()
        for r in oneshot_digest.bakeoff_rows(html):
            t = str(r.get('title') or '').strip()
            if t and t.lower() not in seen:
                seen.add(t.lower())
                titles.append(t)
        ids = letter_email_ids(html)
        return ids, ('bootstrap_delivered' if ids or titles else 'none'), titles
    except Exception as exc:
        print(f'[simple-letter] memory read failed (non-fatal): {exc}')
        return [], 'none', []


def memory_emails(db, user_id, today_iso, have_ids, fetch_original=None,
                  max_fetches=MEMORY_MAX_FETCHES, seconds=MEMORY_SECONDS,
                  clock=time.time, previous_run=None, source=None):
    """The emails behind the last run that today's window does not already
    hold, fetched fresh one at a time through the Gmail path the gather
    uses (so attachments come back too). Returns (emails, stats). Never
    raises; a failed fetch is skipped. `source` is a (ids, name, titles)
    tuple from `memory_source`, read here when not given."""
    stats = {'memory_ids': 0, 'memory_fetched': 0, 'memory_failed': 0,
             'memory_incomplete': 0, 'memory_source': 'none'}
    out = []
    ids, name, _titles = source or memory_source(
        db, user_id, today_iso, previous_run)
    stats['memory_source'] = name
    ids = [g for g in ids if g not in have_ids]
    stats['memory_ids'] = len(ids)
    if fetch_original is None:
        fetch_original = make_gmail_fetch(user_id)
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
        em = _email_from_original(original)
        if not em['_evidence_complete']:
            stats['memory_incomplete'] += 1
        out.append(em)
        stats['memory_fetched'] += 1
    return out, stats


# ---------------------------------------------------------------------------
# 2. Prepare: trim, group by thread, order, number
# ---------------------------------------------------------------------------

def _inventory_row(em, **extra):
    attachments, complete = attachment_info(em)
    sent = _sent_instant(em)
    row = {'id': _email_id(em), 'subject': str(em.get('subject') or ''),
           'sender': str(em.get('sender') or em.get('from') or ''),
           'sent': sent.isoformat() if sent else '',
           'attachments': attachments, 'evidence_complete': complete,
           'from_memory': bool(em.get('_from_memory')), 'n': 0, 'chars': 0,
           'dropped_for_budget': False, 'excluded': False}
    row.update(extra)
    return row


def prepare_emails(emails, user_email, tz, budget=PROMPT_CHAR_BUDGET):
    """Trimmed emails grouped into threads, newest thread last, messages
    oldest to newest inside a thread, oldest threads dropped first when
    over budget. Returns (threads, numbered, info):
      threads  [{'label', 'messages': [msg...]}]
      numbered {n: msg} for verification
    where msg = {'n', 'email', 'id', 'subject', 'sender', 'text', 'sent'}.
    info['inventory'] lists EVERY email considered, including the ones
    left out (excluded as generated/roundup, or dropped for budget)."""
    import oneshot_digest
    everything = [e for e in (emails or []) if isinstance(e, dict)]
    kept = oneshot_digest._writer_source_emails(
        list(emails or []), user_email, True)
    kept_ids = {id(e) for e in kept}
    inventory = [_inventory_row(e, excluded=True)
                 for e in everything if id(e) not in kept_ids]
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
        gone = threads.pop(0)
        total -= gone['size']
        dropped += 1
        for m in gone['messages']:
            inventory.append(_inventory_row(
                m['email'], chars=len(m['text']), dropped_for_budget=True))
    numbered = {}
    n = 0
    for t_no, t in enumerate(threads, 1):
        t['label'] = f'THREAD {t_no}'
        for m in t['messages']:
            n += 1
            m['n'] = n
            numbered[n] = m
            inventory.append(_inventory_row(
                m['email'], n=n, chars=len(m['text'])))
    info = {'emails': n, 'threads': len(threads),
            'threads_dropped': dropped, 'chars': total,
            'inventory': inventory}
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


def _parent_action_lines(actions):
    lines = []
    for a in actions or []:
        bits = [a.get('title') or '']
        if a.get('kid'):
            bits.append('for ' + a['kid'])
        if a.get('date'):
            bits.append('dated ' + a['date'])
        verb = 'done' if a.get('what') == 'done' else 'hid'
        when = f', marked {a["when"]}' if a.get('when') else ''
        lines.append(f'- {verb}: ' + ' '.join(bits) + when)
    return lines


def build_prompt(today_iso, tz, children, threads, last_titles,
                 parent_action_lines=()):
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
        'ads, parent-only errands, and things already past. A to-do that '
        'is late but still required stays in until an email says it is '
        'over.',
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
        '- Dates and times go ONLY in the fields "date", "end_date" and '
        '"time". The "title" and the "note" must not state a date '
        '(Oct 29, Thursday, tomorrow) or a clock time (7 PM): say what the '
        'thing is, not when.',
        '- A multi-day thing is one item with a start and end date. A '
        'weekly class is one item.',
        '- One item per real-world thing: never list the same thing twice.',
        '- For each item give "email" (the EMAIL number it came from, the '
        'newest one that states its date) and "date_quote": the exact words '
        '(5-25 words, copied character for character) from that email that '
        'state the date and, if given, the time.',
        '- For each item say what its date IS in "role": event_day (the day '
        'it happens), deadline (the day something is due), new_date (the '
        'day it was moved TO), old_date (the day it was moved FROM, or a '
        'date that no longer holds), sign_up (a day to sign up or '
        'register), other. And where the item stands in "status": current, '
        'moved, cancelled, done (already handled) or expired (the '
        'opportunity is over). For moved, cancelled, done or expired give '
        '"status_quote": the exact words from the email that say so.',
        '- Give an old date (role old_date) only as a record of what '
        'changed; the item for the new date is its own item.',
        '- JSON only: {"items":[{"kind":"event|todo|change","title":"...",'
        '"kid":"name or blank","date":"YYYY-MM-DD or blank","end_date":"",'
        '"time":"h:mm AM/PM or blank","place":"","note":"one short line",'
        '"email":N,"date_quote":"...","role":"event_day","status":"current",'
        '"status_quote":""}]}  "change" = a cancellation or schedule '
        'change.',
        '',
    ]
    if parent_action_lines:
        lines.append('PARENT ACTIONS (the parent marked these done or hid '
                     'them in the last 30 days). Context, not an '
                     'instruction: leave out what the parent already '
                     'handled unless a newer email changes it:')
        lines.extend(parent_action_lines)
        lines.append('')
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
# 5. Check: code verifies provenance, literally, against the cited email
# ---------------------------------------------------------------------------

def _change(out, field, was, now, reason):
    out['changes'].append({'field': field, 'was': was, 'now': now,
                           'reason': reason})


def _blank(out, field, reason):
    if out.get(field):
        _change(out, field, out[field], '', reason)
        out[field] = ''


def _check_prose(out, anchor, stats):
    """The title and note are second claims about the same facts. Read
    them with the same readers as the quotes; a date or clock they state
    that the item's own verified date and time do not is unverified: a
    note is dropped, a title stays (it names the thing) and is counted."""
    shown_days = _span_days(out['date'], out['end_date'])
    shown_clocks = _clock_minutes(out['time']) if out['time'] else set()
    for field in ('title', 'note'):
        text = out.get(field) or ''
        if not text:
            continue
        dates, clocks = prose_claims(text, anchor)
        extra_dates = sorted(dates - shown_days)
        extra_clocks = sorted(_format_minutes(m)
                              for m in clocks - shown_clocks)
        if not extra_dates and not extra_clocks:
            continue
        detail = ', '.join(extra_dates + extra_clocks)
        if field == 'note':
            _change(out, 'note', text, '', 'prose_claim_unverified: ' + detail)
            out['note'] = ''
            _bump(stats, 'prose_claim_unverified')
        else:
            _change(out, 'title', text, text,
                    'title_claim_unverified: ' + detail)
            _bump(stats, 'title_claim_unverified')


def verify_item(item, numbered, tz, stats, today_iso=''):
    """Check one model item against the email it cites. Returns a clean
    dict. A date or time the email's own words do not state is blanked; the
    row (title, kid) always stays. This is a LITERAL check, and its stats
    say so: `quote_found` (the quote is in the email), `date_in_quote` (the
    date is one the quote states), `time_in_quote` (the clock is one the
    quote states, converted to the family's zone when it names another).
    Whether the date means what the AI says it means is measured by the
    bake-off judge, not claimed here. Every change is recorded with its
    field and reason in `changes`."""
    out = {
        'kind': item['kind'], 'title': item['title'], 'kid': item['kid'],
        'date': item['date'], 'end_date': item['end_date'],
        'time': item['time'], 'place': item['place'], 'note': item['note'],
        'gmail_id': '', 'source_subject': '', 'source_quote': '',
        'role': item.get('role') or '', 'status': item.get('status')
        or 'current', 'status_proven': False, 'changes': [],
    }
    msg = numbered.get(item['email'])
    quote = item['date_quote']
    status_quote = item.get('status_quote') or ''
    evidence, quote_ok = '', False
    if msg is not None:
        out['gmail_id'] = msg['id']
        out['source_subject'] = msg['subject']
        from letter_ledger_engine import evidence_of, quote_verifies
        evidence = evidence_of(
            {'subject': msg['subject'], 'sender': msg['sender'],
             'body': msg['text']}, cap=len(msg['text']) + 1)
        quote_ok = bool(quote) and quote_verifies(quote, evidence)
        out['status_proven'] = quote_ok or (
            bool(status_quote) and quote_verifies(status_quote, evidence))
    sent = msg['sent'] if msg is not None else None
    anchor = sent.astimezone(tz).date() if sent else None
    prose_anchor = anchor or _day(today_iso) or _date.today()
    if msg is not None and not item['date'] and not item['time'] \
            and not quote:
        # No date or time claimed, so nothing to prove. A place counts
        # only when the email says it.
        if out['place'] and _norm(out['place']) not in evidence:
            _blank(out, 'place', 'place_not_in_email')
        _check_prose(out, prose_anchor, stats)
        return out
    if quote:
        _bump(stats, 'quote_found' if quote_ok else 'quote_failed')
    if not quote_ok:
        # Nothing the email says backs this row's date, time or place.
        why = 'no_such_email' if msg is None else 'quote_not_in_email'
        if item['date']:
            _bump(stats, 'blanked_dates')
        if item['time']:
            _bump(stats, 'blanked_times')
        for field in ('date', 'end_date', 'time', 'place'):
            _blank(out, field, why)
        _check_prose(out, prose_anchor, stats)
        return out
    out['source_quote'] = quote
    if out['place'] and _norm(out['place']) not in evidence:
        # A place counts only when the email says it, in its words.
        _blank(out, 'place', 'place_not_in_email')
    days = quote_dates(quote, anchor) if anchor else set()
    written = _clock_minutes(quote)
    pairs = None
    if out['time'] and [z for z in _zone_names(quote) if z != tz.key]:
        # The quote states an instant in another zone. The candidates are
        # every (quote date, written clock) in that zone, converted; the
        # item's (date, time) must be one of them.
        base = days or ({anchor.isoformat()} if anchor else set())
        pairs = candidate_instants(quote, base, written, tz)
    date_pool = {d for d, _m in pairs} if pairs else days
    if out['date']:
        if out['date'] in date_pool:
            _bump(stats, 'date_in_quote')
            if out['end_date'] and out['end_date'] not in (days | date_pool):
                _blank(out, 'end_date', 'end_date_not_in_quote')
        else:
            _bump(stats, 'blanked_dates')
            if out['time']:
                _bump(stats, 'blanked_times')
            for field in ('date', 'end_date', 'time'):
                _blank(out, field, 'date_not_in_quote' if field != 'time'
                       else 'date_not_in_quote (time depends on the day)')
    elif out['end_date']:
        _blank(out, 'end_date', 'end_date_without_date')
    if out['time']:
        wanted = _clock_minutes(out['time'])
        if pairs is not None:
            if out['date']:
                matched = {m for m in wanted if (out['date'], m) in pairs}
            else:
                matched = wanted & {m for _d, m in pairs}
            why = ('time_zone_unconverted' if wanted & written and not matched
                   else 'time_not_in_quote')
        else:
            matched = wanted & written
            why = 'time_not_in_quote'
        if matched:
            out['time'] = _format_minutes(min(matched))
            _bump(stats, 'time_in_quote')
        else:
            _bump(stats, 'blanked_times')
            _blank(out, 'time', why)
    _check_prose(out, prose_anchor, stats)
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
        role = str(it.get('role') or '').strip().lower().replace(' ', '_')
        status = str(it.get('status') or '').strip().lower()
        if status == 'canceled':
            status = 'cancelled'
        out.append({
            'kind': kind, 'title': title,
            'kid': str(it.get('kid') or '').strip(),
            'date': _iso(it.get('date')), 'end_date': _iso(it.get('end_date')),
            'time': str(it.get('time') or '').strip(),
            'place': str(it.get('place') or '').strip(),
            'note': str(it.get('note') or '').strip(),
            'email': email_no,
            'date_quote': str(it.get('date_quote') or '').strip(),
            'role': role if role in ROLES else '',
            'status': status if status in STATUSES else 'current',
            'status_quote': str(it.get('status_quote') or '').strip(),
        })
    return out


# ---------------------------------------------------------------------------
# 6. Map to the parsed dict the renderer eats
# ---------------------------------------------------------------------------

def raw_draft(raw_items, numbered):
    """The model's answer BEFORE any check, as the writer-draft shape the
    bake-off judge reads (`bakeoff_draft_rows`). The judge compares this
    with the checked letter, so a check that blanks facts the email states
    shows up as a loss instead of a win."""
    events, actions = [], []
    for it in raw_items or []:
        msg = numbered.get(it['email'])
        base = {'child': it['kid'], 'description': it['note'],
                'gmail_id': msg['id'] if msg else '',
                'source_subject': msg['subject'] if msg else ''}
        if it['kind'] == 'todo':
            actions.append(dict(base, task=it['title'],
                                deadline=it['date'], time=it['time']))
        else:
            events.append(dict(base, title=it['title'], date=it['date'],
                               end_date=it['end_date'], time=it['time'],
                               location=it['place']))
    return {'events': events, 'action_items': actions}


def to_parsed(items, today_iso, email_count):
    """Verified items as the parsed dict `render_oneshot_html` takes.

    Each item is stamped `printed` and, when left out, `drop_reason`:
    * an item whose role is `old_date` is the day something moved FROM; it
      is never printed as a day;
    * a to-do or event the AI marks done / expired (or a to-do it marks
      cancelled) leaves only when the email's own words for it were found
      (`status_proven`);
    * a cancelled or moved event is printed as a change, with its status;
    * a to-do has NO overdue cutoff of its own: it stays however late until
      an email says it is over;
    * an event whose last day is before today is past.
    Returns (parsed, drops)."""
    today = _day(today_iso) or _date.today()
    events, actions = [], []
    drops = {'past': 0, 'old_date': 0, 'status': 0}
    for it in items:
        it['printed'] = False
        it['drop_reason'] = ''
        status = it.get('status') or 'current'
        if it.get('role') == 'old_date':
            drops['old_date'] += 1
            it['drop_reason'] = 'old_date'
            continue
        if it['kind'] == 'todo':
            if status in _OVER_STATUSES and it.get('status_proven'):
                drops['status'] += 1
                it['drop_reason'] = 'status:' + status
                continue
            actions.append({
                'task': it['title'], 'deadline': it['date'],
                'child': it['kid'], 'urgency': 'medium',
                'description': it['note'],
                'source_subject': it['source_subject'],
                'gmail_id': it['gmail_id'], 'parent_actionable': 1,
            })
            it['printed'] = True
            continue
        if status in ('done', 'expired') and it.get('status_proven'):
            drops['status'] += 1
            it['drop_reason'] = 'status:' + status
            continue
        last = _day(it['end_date']) or _day(it['date'])
        if last is not None and last < today:
            drops['past'] += 1
            it['drop_reason'] = 'past'
            continue
        event = {
            'title': it['title'], 'date': it['date'],
            'end_date': it['end_date'], 'time': it['time'],
            'child': it['kid'], 'location': it['place'],
            'description': it['note'],
            'source_subject': it['source_subject'],
            'gmail_id': it['gmail_id'], 'source_quote': it['source_quote'],
        }
        if status in ('cancelled', 'moved') and it.get('status_proven'):
            event['status'] = status
        events.append(event)
        it['printed'] = True
    return {
        'summary': '', 'events': events, 'action_items': actions,
        'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
        '_email_count': email_count, '_one_brain_two_layer': True,
        '_simple_letter': True,
        # Nothing that edits facts runs between the check and the print.
        '_render_only': True,
    }, drops


# ---------------------------------------------------------------------------
# 7. Audit: what the parent will SEE against what was checked
# ---------------------------------------------------------------------------

def audit_render(html, items, today_iso):
    """Read the final HTML rows back (`digest_qa_checks.parse_rendered_rows`
    via `oneshot_digest.bakeoff_rows`) and compare each displayed row's day
    and clock with the checked item it came from, matched by title. A
    displayed row with no checked item, a row whose only match was left
    out, a day the item does not hold, or a clock the item does not hold
    is a `display_mismatch`. This is the backstop for any render pass that
    still edits facts after the check."""
    import oneshot_digest as od
    rows = od.bakeoff_rows(html)
    mismatches = []
    matched = 0
    for r in rows:
        title = r.get('title') or ''
        shown_date = od._iso_from_day_label(r.get('day'), today_iso)
        shown_clocks = _clock_minutes(r.get('time'))
        best, best_score = None, 0.0
        for it in items or []:
            words_r, words_i = od._bakeoff_words(title), od._bakeoff_words(
                it.get('title'))
            if words_r and words_r == words_i:
                score = 2.0
            else:
                score = od._bakeoff_overlap(title, it.get('title'))
                if score < 0.6:
                    continue
            score += 0.5 * bool(it.get('printed'))
            if shown_date and shown_date in _span_days(
                    it.get('date'), it.get('end_date')):
                score += 0.3
            if score > best_score:
                best, best_score = it, score
        shown = {'row': title, 'day': shown_date, 'time': r.get('time') or ''}
        if best is None:
            mismatches.append(dict(shown, kind='no_checked_item'))
            continue
        matched += 1
        want = {'item': best.get('title'), 'date': best.get('date') or '',
                'end_date': best.get('end_date') or '',
                'time': best.get('time') or ''}
        if not best.get('printed'):
            mismatches.append(dict(
                shown, **want, kind='left_out_item_displayed',
                why=best.get('drop_reason') or ''))
            continue
        if shown_date:
            if not best.get('date'):
                mismatches.append(dict(shown, **want,
                                       kind='date_shown_for_undated_item'))
            elif shown_date not in _span_days(best['date'],
                                              best.get('end_date')):
                mismatches.append(dict(shown, **want, kind='wrong_date'))
        if shown_clocks:
            item_clocks = _clock_minutes(best.get('time'))
            if not item_clocks:
                mismatches.append(dict(shown, **want,
                                       kind='time_shown_for_item_without_time'))
            elif not (shown_clocks & item_clocks):
                mismatches.append(dict(shown, **want, kind='wrong_time'))
    return {'rows': len(rows), 'matched': matched,
            'mismatches': mismatches}


# ---------------------------------------------------------------------------
# The engine
# ---------------------------------------------------------------------------

def build_simple_letter(db, user_id, user_email, emails, children, today_iso,
                        model=None, fetch_original=None, client=None,
                        previous_run=_LOAD, parent_actions_list=None):
    """One model call over the family's emails -> a parsed dict the 2.0
    renderer eats, with `_simple_stats` and `_simple_trace` (every stage:
    source inventory, prompt, raw answer, checked items with the reason for
    each change). Never raises: any failure comes back as {'error': ...}
    (with the trace so far). `client`, `fetch_original`, `previous_run` and
    `parent_actions_list` are injectable for tests."""
    started = time.time()
    trace = {'version': 2, 'user': str(user_email or ''),
             'user_id': str(user_id), 'today': today_iso}
    try:
        import llm_client
        import oneshot_digest
        user = None
        try:
            user = db.get_user(user_id)
        except Exception:
            user = None
        tz = _zone((user or {}).get('timezone'))
        stats = {'quote_found': 0, 'quote_failed': 0, 'date_in_quote': 0,
                 'time_in_quote': 0, 'blanked_dates': 0, 'blanked_times': 0,
                 'prose_claim_unverified': 0, 'title_claim_unverified': 0,
                 'display_mismatch': 0, 'failures': 0}

        prev = (load_previous_run(user_email, today_iso, user_id=user_id)
                if previous_run is _LOAD else previous_run)
        have = {_email_id(e) for e in emails or [] if isinstance(e, dict)}
        have.discard('')
        source = memory_source(db, user_id, today_iso, prev)
        remembered, mem_stats = memory_emails(
            db, user_id, today_iso, have, fetch_original=fetch_original,
            source=source)
        stats.update(mem_stats)
        trace['memory'] = {'source': source[1], 'ids': source[0],
                           'run': (prev or {}).get('stamp')
                           if isinstance(prev, dict) else None}
        threads, numbered, info = prepare_emails(
            list(emails or []) + remembered, user_email, tz)
        trace['inventory'] = info.pop('inventory')
        stats.update(info)

        actions = (parent_actions_list if parent_actions_list is not None
                   else parent_actions(db, user_id, today_iso))
        trace['parent_actions'] = actions
        last_titles = source[2][:LAST_LETTER_TITLES]
        prompt = build_prompt(today_iso, tz, children, threads, last_titles,
                              _parent_action_lines(actions))
        model = model or oneshot_digest._oneshot_model(None)
        client = client or oneshot_digest._oneshot_client(model)
        kwargs = oneshot_digest._oneshot_create_kwargs(
            model, prompt, max_tokens=MAX_TOKENS)
        trace.update(
            model=model,
            settings={k: v for k, v in kwargs.items()
                      if k not in ('messages', 'system')},
            prompt_chars=len(prompt),
            prompt_sha256=hashlib.sha256(
                prompt.encode('utf-8')).hexdigest())
        resp = oneshot_digest._messages_create(client, **kwargs)
        oneshot_digest._log_oneshot_call(
            resp, 'simple_letter', model, user_id)
        raw_text = llm_client.response_text(resp)
        trace['raw_text'] = raw_text
        data = oneshot_digest._extract_json(raw_text)

        raw_items = _clean_items(data)
        trace['raw_items'] = raw_items
        items = [verify_item(it, numbered, tz, stats, today_iso)
                 for it in raw_items]
        stats['items'] = len(items)
        parsed, drops = to_parsed(items, today_iso, info['emails'])
        stats['dropped_past'] = drops['past']
        stats['dropped_old_date'] = drops['old_date']
        stats['dropped_status'] = drops['status']
        stats['failures'] = stats['title_claim_unverified']
        stats['seconds'] = round(time.time() - started, 1)
        trace['checked_items'] = items
        trace['stats'] = stats
        parsed['_simple_stats'] = stats
        parsed['_simple_items'] = items
        parsed['_simple_trace'] = trace
        parsed['_simple_draft'] = raw_draft(raw_items, numbered)
        parsed['_today'] = today_iso
        parsed['_model'] = model
        print('[simple-letter] ' + ' '.join(
            f'{k}={v}' for k, v in stats.items()))
        return parsed
    except Exception as exc:
        print(f'[simple-letter] failed: {type(exc).__name__}: {exc}')
        return {'error': f'{type(exc).__name__}: {exc}'[:300],
                '_simple_trace': trace}


def render_simple_letter(db, user_id, parsed, now=None):
    """(html, text, subject) through the same 2.0 renderer a live letter
    uses, then the post-render audit. Nothing is sent or saved. The audit
    result goes into `parsed['_simple_audit']` and the stats
    (`display_rows`, `display_mismatch`, `failures`)."""
    import oneshot_digest
    html, text, subject = oneshot_digest.render_oneshot_html(
        db, user_id, parsed, strict_shadow=True, now=now)
    stats = parsed.setdefault('_simple_stats', {})
    try:
        audit = audit_render(html, parsed.get('_simple_items') or [],
                             parsed.get('_today') or '')
    except Exception as exc:
        audit = {'error': f'{type(exc).__name__}: {exc}'[:200],
                 'rows': 0, 'matched': 0, 'mismatches': []}
        print(f'[simple-letter] audit failed: {audit["error"]}')
    stats['display_rows'] = audit.get('rows', 0)
    stats['display_mismatch'] = len(audit.get('mismatches') or [])
    stats['audit_error'] = 1 if audit.get('error') else 0
    # An audit that could not run is a failure, never a clean pass.
    stats['failures'] = (stats.get('title_claim_unverified', 0)
                         + stats['display_mismatch'] + stats['audit_error'])
    parsed['_simple_audit'] = audit
    if stats['display_mismatch']:
        print('[simple-letter] display_mismatch ' + json.dumps(
            audit['mismatches'][:5], separators=(',', ':'), default=str))
    return html, text, subject


# ---------------------------------------------------------------------------
# Every stage kept: the JSON artifact beside the HTML
# ---------------------------------------------------------------------------

def build_artifact(parsed, html='', subject=''):
    """One JSON-able record of a whole run: source inventory, parent
    actions, model and settings, prompt length and hash, the raw answer,
    the parsed raw items, the checked items with a reason for every
    change, the stats, the post-render audit and the final HTML's hash."""
    parsed = parsed or {}
    art = dict(parsed.get('_simple_trace') or {})
    art['stats'] = parsed.get('_simple_stats') or art.get('stats') or {}
    art['audit'] = parsed.get('_simple_audit')
    art['subject'] = subject
    art['html_sha256'] = hashlib.sha256(
        (html or '').encode('utf-8')).hexdigest() if html else ''
    if parsed.get('error'):
        art['error'] = parsed['error']
    art.setdefault('today', parsed.get('_today'))
    return art


def _run_tag(user_email):
    """`<local part>-<hash of the whole address>`: the local part alone is
    shared by every jen@... in the world, and a family's memory must never
    be read from another family's run."""
    email = str(user_email or '').strip().lower()
    local = re.sub(r'[^a-z0-9._-]+', '', email.split('@')[0])[:40] or 'user'
    return f'{local}-{hashlib.sha1(email.encode("utf-8")).hexdigest()[:8]}'


def save_run(user_email, artifact, now=None):
    """Store the artifact as `<stamp>_<family>.simple.json` in the same
    report store the shadow HTML lives in. Never raises; returns where it
    landed or None."""
    try:
        import oneshot_digest
        import report_store
        stamp = (now or datetime.now()).strftime('%Y-%m-%dT%H%M%S')
        artifact = dict(artifact or {}, stamp=stamp)
        key = (f'{oneshot_digest.SHADOW_REPORT_NAMESPACE}/'
               f'{stamp}_{_run_tag(user_email)}.simple.json')
        return report_store.put(
            key, json.dumps(artifact, sort_keys=True, default=str),
            'application/json',
            fallback_dir=oneshot_digest.shadow_artifact_dir())
    except Exception as exc:
        print(f'[simple-letter] run not saved (non-fatal): {exc}')
        return None


def load_previous_run(user_email, today_iso, tries=8, user_id=None):
    """The newest saved run for this family from a PREVIOUS day (its own
    `today` is before `today_iso`), or None. A run is the family's only if
    it names the same address (and the same account id, when given), not
    merely the same file name. Never raises."""
    try:
        import oneshot_digest
        import report_store
        suffix = f'_{_run_tag(user_email)}.simple.json'
        folder = oneshot_digest.shadow_artifact_dir()
        items = report_store.list(
            f'{oneshot_digest.SHADOW_REPORT_NAMESPACE}/', limit=1000,
            fallback_dir=folder, recursive=False)
        keys = sorted((i['key'] for i in items
                       if i['key'].endswith(suffix)), reverse=True)
        for key in keys[:tries]:
            data = report_store.get(key, fallback_dir=folder)
            if data is None:
                continue
            try:
                run = json.loads(data.decode('utf-8', errors='replace'))
            except ValueError:
                continue
            if not isinstance(run, dict) or run.get('checked_items') is None:
                continue
            if str(run.get('user') or '').strip().lower() != str(
                    user_email or '').strip().lower():
                continue
            if user_id is not None and str(run.get('user_id') or '') != str(
                    user_id):
                continue
            if str(run.get('today') or '') < str(today_iso or ''):
                return run
    except Exception as exc:
        print(f'[simple-letter] last run unreadable (non-fatal): {exc}')
    return None
