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
* The letter is printed by this module's own small renderer
  (`render_simple_letter`), not the legacy letter pipeline, so no fold,
  floor or date pass can edit a checked fact after the check. Every
  printed row carries `data-item`; the audit reads the HTML back by that
  attribute and fails on any checked item that is missing, doubled or
  changed, and on any row with no checked item (`display_mismatch`).
* One source bundle (`source_bundle_entry`) describes every email the
  model read, fresh or remembered, with an honest `evidence_complete`:
  True only when metadata positively shows nothing failed or was cut,
  None when it is not known. A letter that cites a source whose evidence
  is not complete is not eligible to count in the bake-off.
* Memory is a per-family SOURCE LEDGER kept in the run artifact: every
  email the model cited for any item (printed or not, open or resolved)
  and the emails that resolved it. It does not depend on what printed.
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
# The source ledger (memory): how long an entry is kept, and how long a
# resolved source's resolution email is still fetched.
LEDGER_KEEP_DAYS = 45
LEDGER_RESOLVER_DAYS = 21
LEDGER_MAX_FETCH_FAILURES = 3
LEDGER_FAILURE_DAYS = 21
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


_WEEKDAY_ALT = (r'(?:monday|tuesday|wednesday|thursday|friday|saturday|'
                r'sunday|mon|tues|tue|wed|thurs|thur|thu|fri|sat|sun)')
# Relative days, one phrase at a time, each resolved by the reader's own
# `_parse_relative` on that phrase alone (it returns one date per call).
_REL_PHRASES = (
    re.compile(r'\b(?:today|tonight)\b', re.I),
    re.compile(r'\btomorrow\b', re.I),
    re.compile(r'\byesterday\b', re.I),
    re.compile(r'\bthis\s+weekend\b', re.I),
    re.compile(r'\b(?:this|next|coming)\s+' + _WEEKDAY_ALT + r'\b', re.I),
)
_BARE_WEEKDAY_RE = re.compile(r'\b' + _WEEKDAY_ALT + r'\b', re.I)
# A weekday that names a repeating day ("every Thursday") is not a claim
# about one date.
_RECURRING_BEFORE_RE = re.compile(
    r'(?:\bevery|\beach|\bweekly|\bmost|\bon\s+all)\s*$', re.I)
_RECURRING_AFTER_RE = re.compile(r'^\s*s\b|^\s*(?:morning|afternoon|evening)s\b',
                                 re.I)
# Time words no reader here can pin to one day: stated, printed, counted.
_UNASSESSED_RE = re.compile(
    r'\b(?:(?:this|next|last|coming|following)\s+(?:week|month|year|'
    r'semester|term|season)|in\s+(?:a|an|\d+|one|two|three|four|five|six|'
    r'seven|ten)\s+(?:day|week|month)s?|later|soon|shortly|upcoming|'
    r'(?:early|mid|late)[- ](?:' + r'jan|feb|mar|apr|may|jun|jul|aug|sep|oct|'
    r'nov|dec' + r')[a-z]*)\b', re.I)
_MONTH_NOUN_RE = re.compile(
    r'\b(?:in|during|until|through|by)\s+(?:january|february|march|april|may|'
    r'june|july|august|september|october|november|december)\b', re.I)


def relative_dates(text, anchor):
    """(dates, bare, unassessed) for the relative words in `text`, read
    from `anchor` (the LETTER's day: the parent reads "tomorrow" on the day
    the letter is opened). Each phrase goes to `date_reader._parse_relative`
    on its own. `dates` are definite claims ("tomorrow", "this Friday").
    `bare` are bare weekday names ("Thursday") as {(weekday number, the
    next such day)}: a title like "Friday Folder" names a thing, not a
    day, so a bare weekday is a claim only when no day the item shows has
    that weekday. A weekday inside an absolute date ("Thursday, Oct 29") is
    part of that date, not a second claim; a repeating weekday ("every
    Thursday") and time words nothing here can pin down are `unassessed`,
    never a date. Pure."""
    import date_reader
    dates, bare, unassessed = set(), set(), []
    s = str(text or '')
    if not s:
        return dates, bare, unassessed
    try:
        for hit in date_reader.find_dates(s, anchor=anchor):
            raw = hit.get('raw') or ''
            at = int(hit.get('start') or 0)
            lead = re.search(_WEEKDAY_ALT + r'\.?,?\s*$', s[:at], re.I)
            lo = lead.start() if lead else at
            s = s[:lo] + ' ' * (at + len(raw) - lo) + s[at + len(raw):]
    except Exception:
        pass
    rest = s
    for rx in _REL_PHRASES:
        for m in rx.finditer(s):
            try:
                d = date_reader._parse_relative(m.group(0), anchor)
            except Exception:
                d = None
            if d is not None:
                dates.add(d.isoformat())
            rest = rest[:m.start()] + ' ' * (m.end() - m.start()) + rest[m.end():]
    for m in _BARE_WEEKDAY_RE.finditer(rest):
        before, after = rest[:m.start()], rest[m.end():]
        if _RECURRING_BEFORE_RE.search(before) or _RECURRING_AFTER_RE.search(
                after):
            unassessed.append(m.group(0))
            continue
        try:
            d = date_reader._parse_relative(m.group(0), anchor)
        except Exception:
            d = None
        if d is not None:
            bare.add((d.weekday(), d.isoformat()))
    for rx in (_UNASSESSED_RE, _MONTH_NOUN_RE):
        for m in rx.finditer(s):
            unassessed.append(m.group(0))
    return dates, bare, unassessed


def prose_claims(text, anchor):
    """(dates, clocks, unassessed, bare) a piece of prose states, read with
    the same readers that read the quotes (`date_reader`,
    `_clock_minutes`), anchored on the LETTER's day. `dates`: absolute
    dates and ranges, then every relative word ("tomorrow", "this Friday")
    resolved from that day. `bare`: bare weekday names, see
    `relative_dates`. `unassessed`: the time words no reader could pin to
    a day. Pure."""
    import date_reader
    dates = set()
    if not text:
        return dates, set(), [], set()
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
    rel, bare, unassessed = relative_dates(text, anchor)
    dates |= rel
    return dates, _clock_minutes(text), unassessed, bare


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
# Metadata the Gmail details dict carries about what was read and what was
# not; every one of these rides through `_window_email_from_details`.
_EVIDENCE_KEYS = _ATTACH_FLAGS + (
    'pdf_extraction_failed', 'pdf_no_text', 'attachment_extraction_status',
    'truncated', 'body_truncated')


def attachment_info(em):
    """(attachment count, failures list) for one email dict.

    An attachment's text rides inside the body under a marker, so the
    count is the markers present (or the `has_*` flags a Gmail details
    dict carries, whichever is larger). `failures` names what is known to
    be missing: extraction failed, an image-only PDF with no text, or
    extraction still pending."""
    em = em or {}
    body = str(em.get('body') or '')
    try:
        from attachment_text import MARKERS
    except Exception:
        MARKERS = ()
    n = max(sum(1 for m in MARKERS if m in body),
            sum(1 for k in _ATTACH_FLAGS if em.get(k)))
    failures = []
    if em.get('pdf_extraction_failed'):
        failures.append('pdf_extraction_failed')
    if em.get('pdf_no_text'):
        failures.append('pdf_no_text')
    if str(em.get('attachment_extraction_status') or '') == 'pending':
        failures.append('attachment_extraction_pending')
    if failures:
        n = max(n, 1)
    return n, failures


def evidence_state(em, text=None):
    """(attachments, attachment_failures, truncated, evidence_complete) for
    one email, as the writer or the judge READ it (`text`, defaulting to
    the body).

    `evidence_complete` is True ONLY when the metadata positively shows
    nothing failed and nothing was cut: no attachment failure, no
    truncation flag, no `[truncated]` marker in the text, and Gmail's own
    `attachment_extraction_status` is 'completed'. A known failure or cut
    is False. Metadata that is simply absent is None (unknown), never
    True."""
    em = em or {}
    attachments, failures = attachment_info(em)
    body = str(text if text is not None else em.get('body') or '')
    truncated = bool(em.get('truncated') or em.get('body_truncated')
                     or '[truncated]' in body)
    if failures or truncated:
        complete = False
    elif str(em.get('attachment_extraction_status') or '') == 'completed':
        complete = True
    else:
        complete = None
    return attachments, failures, truncated, complete


def source_bundle_entry(em, text=None, from_memory=None):
    """THE adapter from a Gmail message (the dict the daily gather and the
    memory fetch both produce) to the entry the writer reads and the judge
    grades against. Fresh and remembered mail go through this one function.
    `text` is what the model was shown (trimmed); the entry's flags describe
    that text."""
    em = em or {}
    body = str(text if text is not None else em.get('body') or '')
    attachments, failures, truncated, complete = evidence_state(em, body)
    sent = _sent_instant(em)
    return {
        'id': _email_id(em),
        'thread_id': str(em.get('thread_id') or em.get('threadId') or ''),
        'subject': str(em.get('subject') or ''),
        'sender': str(em.get('sender') or em.get('from') or ''),
        'sent': sent.isoformat() if sent else '',
        'body': body,
        'attachments': attachments,
        'attachment_failures': failures,
        'truncated': truncated,
        'evidence_complete': complete,
        'from_memory': bool(em.get('_from_memory') if from_memory is None
                            else from_memory),
    }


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
        for key in _EVIDENCE_KEYS:
            if key in details and key not in row:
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
    for key in _EVIDENCE_KEYS:
        if key in original:
            out[key] = original[key]
    return out


# ---------------------------------------------------------------------------
# The source ledger: memory that does not depend on what printed
# ---------------------------------------------------------------------------

def _title_words(title):
    stop = {'the', 'a', 'an', 'and', 'or', 'for', 'to', 'of', 'at', 'on',
            'in', 'by', 'with', 'is', 'your', 'our'}
    return frozenset(w for w in re.findall(r'[a-z0-9]+', str(title or '')
                                           .lower())
                     if w not in stop and len(w) > 1)


def obligation_key(item):
    """One obligation: the kid it is for plus the task's own words, so the
    same task for two children is two obligations."""
    kid = str((item or {}).get('kid') or '').strip().lower()
    key = _title_key((item or {}).get('title'))
    return f'{kid}|{key}' if key else ''


def _title_key(title):
    return ' '.join(sorted(_title_words(title)))


def ledger_from_ids(ids, today_iso):
    """A bootstrap ledger: every id seen once today, open."""
    return {str(g): {'first_seen': today_iso, 'last_seen': today_iso,
                     'status': 'open', 'resolved_by': [],
                     'fetch_failures': 0, 'first_failure': '', 'titles': [],
                     'thread': '', 'subject': ''}
            for g in ids if g and not str(g).startswith(_NO_FETCH_PREFIXES)}


def ledger_from_run(run, today_iso=''):
    """The source ledger a saved run carried forward. A run saved before
    the ledger existed gets one built from the ids of its checked items.
    Returns (ledger, titles) with titles the run's printed item titles."""
    if not isinstance(run, dict):
        return {}, []
    titles, ids = [], []
    for it in run.get('checked_items') or []:
        if not isinstance(it, dict):
            continue
        t = str(it.get('title') or '').strip()
        if it.get('printed') is not False and t and t.lower() not in [
                x.lower() for x in titles]:
            titles.append(t)
        gid = str(it.get('gmail_id') or '').strip()
        if gid and gid not in ids:
            ids.append(gid)
    ledger = run.get('source_ledger')
    if isinstance(ledger, dict):
        clean = {}
        for gid, e in ledger.items():
            if isinstance(e, dict) and gid:
                clean[str(gid)] = dict(
                    {'first_seen': '', 'last_seen': '', 'status': 'open',
                     'resolved_by': [], 'fetch_failures': 0,
                     'first_failure': '', 'titles': [], 'thread': '',
                     'subject': ''}, **e)
        return clean, titles
    return ledger_from_ids(ids, str(run.get('today') or today_iso)), titles


def update_ledger(prev, items, numbered, today_iso, fetch_ok=(),
                  fetch_failed=()):
    """The ledger after one run that gave a usable answer.

    * every email an item cites is recorded, printed or not, with the thread
      it sits in and the item titles that cite it;
    * an item that is current/moved keeps its source open; an item the
      email itself says is done, cancelled or expired (a proven
      `status_quote`) or that is already past marks its source resolved, and
      so does an earlier source the AI explicitly linked to that item
      (`resolves_ids`), with the citing email recorded as the resolver, but
      only when that source carried at most one open obligation
      (`open_titles`): one receipt never retires an email that asked for
      two things, and a receipt read again on a later day closes nothing
      more; a shared thread or a similar title never retires a source;
    * a remembered email that failed to fetch gains a failure; one that
      fetched clears them. An OPEN source is never dropped for failing (it
      is an unresolved obligation and stays in the plan); a resolved one is
      dropped after three failures or 21 days;
    * old entries age out.
    Pure: returns a new dict."""
    today = _day(today_iso) or _date.today()
    ledger = {g: dict(e, resolved_by=list(e.get('resolved_by') or []),
                      titles=list(e.get('titles') or []))
              for g, e in (prev or {}).items()}
    thread_of = {}
    for msg in (numbered or {}).values():
        thread_of[msg['id']] = _thread_key(msg['email'])
    for gid in fetch_ok:
        if gid in ledger:
            ledger[gid]['fetch_failures'] = 0
            ledger[gid]['first_failure'] = ''
    for gid in fetch_failed:
        e = ledger.get(gid)
        if e is not None:
            e['fetch_failures'] = int(e.get('fetch_failures') or 0) + 1
            e['first_failure'] = e.get('first_failure') or today_iso
    votes = {}
    open_now, closed_now = {}, {}
    links = []
    for it in items or []:
        gid = it.get('gmail_id')
        if not gid or gid.startswith(_NO_FETCH_PREFIXES):
            continue
        e = ledger.setdefault(gid, {
            'first_seen': today_iso, 'last_seen': today_iso,
            'status': 'open', 'resolved_by': [], 'fetch_failures': 0,
            'first_failure': '', 'titles': [], 'thread': '', 'subject': ''})
        e['first_seen'] = e.get('first_seen') or today_iso
        e['last_seen'] = today_iso
        e['subject'] = it.get('source_subject') or e.get('subject') or ''
        e['thread'] = thread_of.get(gid) or e.get('thread') or ''
        key = _title_key(it.get('title'))
        if key and key not in e['titles']:
            e['titles'] = (e['titles'] + [key])[-6:]
        status = it.get('status') or 'current'
        last = _day(it.get('end_date')) or _day(it.get('date'))
        over = ((status in _OVER_STATUSES and it.get('status_proven'))
                or (it.get('kind') != 'todo' and last is not None
                    and last < today)
                or it.get('drop_reason', '').startswith('status:'))
        votes.setdefault(gid, []).append('resolved' if over else 'open')
        # One obligation = this kid + this task: Lucie's form and Jack's
        # form from one email are two, and one receipt closes only its own.
        ob = obligation_key(it)
        if ob:
            (closed_now if over else open_now).setdefault(gid, set()).add(ob)
        if over and status in _OVER_STATUSES and it.get('status_proven'):
            # Another source is retired ONLY through the explicit link the
            # AI gave for this item (`resolves_ids`, emails it was shown).
            # A shared thread or a similar title proves nothing: one
            # newsletter thread can carry a fee and a permission slip.
            for other in it.get('resolves_ids') or []:
                if other != gid:
                    links.append((other, gid, ob))
            if gid not in e['resolved_by']:
                e['resolved_by'].append(gid)
    for gid, v in votes.items():
        e = ledger[gid]
        # The source's open obligations are REMEMBERED, not replaced by
        # today's list: a fee the letter forgot to mention today is still
        # owed. Only an item that is over (proven done, cancelled, expired,
        # or past) removes its own obligation.
        carried = set(e.get('open_titles') or ())
        still = (carried | open_now.get(gid, set())) - closed_now.get(
            gid, set())
        e['open_titles'] = sorted(still)
        was = e.get('status')
        e['status'] = 'open' if (still or 'open' in v) else 'resolved'
        if e['status'] == 'resolved' and was != 'resolved':
            e['resolved_on'] = today_iso
    for other, by, ob in links:
        oe = ledger.get(other)
        if oe is None:
            continue
        # A resolver email closes at most one obligation in a source, once:
        # reading the same receipt again tomorrow must not close the fee or
        # the other child's form it left open the first time.
        repeat = by in oe['resolved_by']
        if not repeat:
            oe['resolved_by'].append(by)
        legacy = oe.get('open_titles') is None
        carried = set((oe.get('titles') or []) if legacy
                      else oe['open_titles'])
        if other in votes:
            # Cited this run too: its own items already decided, but the
            # linked obligation is closed there as well.
            carried.discard(ob)
            oe['open_titles'] = sorted(carried)
            if not carried and oe['status'] != 'open':
                oe['status'] = 'resolved'
                oe['resolved_on'] = today_iso
            continue
        # A link closes ONE obligation: its own (same kid, same task). How
        # many remain never says which one a receipt settles, so nothing
        # else is closed, and replaying it is a no-op. Only a source saved
        # before obligations were recorded (no `open_titles`) falls back to
        # "its only one", and only the first time this receipt links there.
        if ob in carried:
            carried.discard(ob)
        elif legacy and len(carried) <= 1 and not repeat:
            carried = set()
        oe['open_titles'] = sorted(carried)
        if not carried and oe.get('status') != 'resolved':
            oe['status'] = 'resolved'
            oe['resolved_on'] = today_iso
    keep = {}
    for gid, e in ledger.items():
        fails = int(e.get('fetch_failures') or 0)
        if e.get('status') == 'open' and fails:
            # An open source we could not read is an unresolved obligation:
            # it is never aged or failed out. It stays in the plan, and each
            # run that cannot read it says so (`memory_unread`).
            keep[gid] = e
            continue
        seen = _day(e.get('last_seen')) or today
        if (today - seen).days > LEDGER_KEEP_DAYS:
            continue
        if fails >= LEDGER_MAX_FETCH_FAILURES:
            continue
        first = _day(e.get('first_failure'))
        if fails and first is not None and (today - first).days > (
                LEDGER_FAILURE_DAYS):
            continue
        keep[gid] = e
    return keep


def memory_plan(ledger, have_ids, today_iso, limit=None):
    """The ids to fetch for memory: first every open source and every
    source whose last fetch failed (retried), newest first; then, newest
    first, every source resolved in the last 21 days together with the
    emails that resolved it. A closure is not final for 21 days: the AI
    rereads the original beside its receipt (and can reopen it), and the
    judge still sees the evidence, so a wrong closure is detectable on
    later days. Ids today's window already holds are left out, and so are
    texts, uploads and forwards."""
    today = _day(today_iso) or _date.today()
    first, then = {}, {}

    def add(bucket, gid, e):
        if (not gid or gid in have_ids or gid.startswith(_NO_FETCH_PREFIXES)
                or gid in first or gid in then):
            return
        bucket[gid] = e.get('last_seen') or ''
    for gid, e in (ledger or {}).items():
        if e.get('status') == 'open' or int(e.get('fetch_failures') or 0):
            add(first, gid, e)
    for gid, e in (ledger or {}).items():
        when = _day(e.get('resolved_on')) or _day(e.get('last_seen')) or today
        if (today - when).days > LEDGER_RESOLVER_DAYS:
            continue
        if e.get('status') == 'resolved' and e.get('resolved_by'):
            add(then, gid, e)
        for r in e.get('resolved_by') or []:
            add(then, r, (ledger or {}).get(r) or e)
    # Newest first in each group; equal days keep the ledger's own order.
    order = (sorted(first, key=lambda g: first[g], reverse=True)
             + sorted(then, key=lambda g: then[g], reverse=True))
    return order[:limit] if limit else order


def memory_source(db, user_id, today_iso, previous_run=None):
    """Where memory comes from: (1) the source ledger of this engine's own
    last saved run for the family (a previous day); (2) only when there is
    none, yesterday's delivered letter (a bootstrap). Returns
    (ledger, source_name, titles)."""
    if isinstance(previous_run, dict):
        ledger, titles = ledger_from_run(previous_run, today_iso)
        return ledger, 'saved_run', titles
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
        return (ledger_from_ids(ids, today_iso),
                'bootstrap_delivered' if ids or titles else 'none', titles)
    except Exception as exc:
        print(f'[simple-letter] memory read failed (non-fatal): {exc}')
        return {}, 'none', []


def memory_emails(db, user_id, today_iso, have_ids, fetch_original=None,
                  max_fetches=MEMORY_MAX_FETCHES, seconds=MEMORY_SECONDS,
                  clock=time.time, previous_run=None, source=None):
    """The emails behind the ledger that today's window does not already
    hold, fetched fresh one at a time through the Gmail path the gather
    uses (so attachments come back too). Returns (emails, stats). Never
    raises. `stats['fetch_ok']` / `['fetch_failed']` name the ids that
    came back and the ones that did not (kept for a retry). `source` is a
    (ledger, name, titles) tuple from `memory_source`, read here when not
    given."""
    stats = {'memory_ids': 0, 'memory_fetched': 0, 'memory_failed': 0,
             'memory_incomplete': 0, 'memory_unread': 0,
             'memory_unread_ids': [], 'memory_source': 'none',
             'fetch_ok': [], 'fetch_failed': []}
    out = []
    ledger, name, _titles = source or memory_source(
        db, user_id, today_iso, previous_run)
    stats['memory_source'] = name
    ids = memory_plan(ledger, have_ids, today_iso)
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
            stats['fetch_failed'].append(gid)
            continue
        original = dict(original)
        original.setdefault('gmail_id', gid)
        em = _email_from_original(original)
        if source_bundle_entry(em)['evidence_complete'] is not True:
            stats['memory_incomplete'] += 1
        out.append(em)
        stats['memory_fetched'] += 1
        stats['fetch_ok'].append(gid)
    # Every planned memory source not read (failed, over the cap, out of
    # time) is part of the source manifest the letter did not see.
    stats['memory_unread'] = len(ids) - stats['memory_fetched']
    stats['memory_unread_ids'] = [g for g in ids
                                  if g not in stats['fetch_ok']]
    return out, stats


# ---------------------------------------------------------------------------
# 2. Prepare: trim, group by thread, order, number
# ---------------------------------------------------------------------------

def _inventory_row(em, text=None, **extra):
    entry = source_bundle_entry(em, text=text)
    row = {'id': entry['id'], 'subject': entry['subject'],
           'sender': entry['sender'], 'sent': entry['sent'],
           'attachments': entry['attachments'],
           'attachment_failures': entry['attachment_failures'],
           'truncated': entry['truncated'],
           'evidence_complete': entry['evidence_complete'],
           'from_memory': entry['from_memory'], 'n': 0, 'chars': 0,
           'dropped_for_budget': False, 'excluded': False}
    row.update(extra)
    return row


def prepare_emails(emails, user_email, tz, budget=PROMPT_CHAR_BUDGET):
    """Trimmed emails grouped into threads, newest thread last, messages
    oldest to newest inside a thread, oldest threads dropped first when
    over budget. Returns (threads, numbered, info):
      threads  [{'label', 'messages': [msg...]}]
      numbered {n: msg} for verification
    where msg = {'n', 'email', 'id', 'subject', 'sender', 'text', 'sent',
    'bundle'}; `bundle` is the source-bundle entry for exactly the text the
    model reads. info['inventory'] lists EVERY email considered, including
    the ones left out (excluded as generated/roundup, or dropped for
    budget)."""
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
                     'text': text, 'sent': _sent_instant(em),
                     'bundle': source_bundle_entry(em, text=text)})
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
                m['email'], text=m['text'], chars=len(m['text']),
                dropped_for_budget=True))
    numbered = {}
    n = 0
    for t_no, t in enumerate(threads, 1):
        t['label'] = f'THREAD {t_no}'
        for m in t['messages']:
            n += 1
            m['n'] = n
            numbered[n] = m
            inventory.append(_inventory_row(
                m['email'], text=m['text'], n=n, chars=len(m['text'])))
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
        '- When done, cancelled or expired, also give "resolves": the '
        'EMAIL numbers of EARLIER emails that asked for this same thing '
        '(the invitation a confirmation answers). Only ones about this '
        'exact item; leave it empty when unsure.',
        '- Give an old date (role old_date) only as a record of what '
        'changed; the item for the new date is its own item.',
        '- JSON only: {"items":[{"kind":"event|todo|change","title":"...",'
        '"kid":"name or blank","date":"YYYY-MM-DD or blank","end_date":"",'
        '"time":"h:mm AM/PM or blank","place":"","note":"one short line",'
        '"email":N,"date_quote":"...","role":"event_day","status":"current",'
        '"status_quote":"","resolves":[]}]}  "change" = a cancellation '
        'or schedule '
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


def _check_prose(out, letter_day, stats):
    """The title and note are second claims about the same facts. Read
    them with the same readers as the quotes, anchored on the LETTER's day
    (a parent reads "tomorrow" the day the letter is opened). A date or
    clock they state that the item's own verified date and time do not is
    unverified: a note is dropped, a title stays (it names the thing) and
    is counted. Prose the readers could not fully assess (a repeating
    weekday, "next week", "in November") is still printed and is counted
    `prose_unassessed` and listed on the item."""
    shown_days = _span_days(out['date'], out['end_date'])
    shown_clocks = _clock_minutes(out['time']) if out['time'] else set()
    for field in ('title', 'note'):
        text = out.get(field) or ''
        if not text:
            continue
        dates, clocks, unassessed, bare = prose_claims(text, letter_day)
        shown_weekdays = {d.weekday() for d in map(_day, shown_days) if d}
        # A bare weekday that names a day the item shows is not a
        # contradiction (it may be the thing's name): printed, unassessed.
        # One no shown day has is a claim the item does not make.
        for wd, resolved in sorted(bare):
            if wd in shown_weekdays:
                unassessed = list(unassessed) + ['a weekday name']
            else:
                dates = set(dates) | {resolved}
        extra_dates = sorted(dates - shown_days)
        extra_clocks = sorted(_format_minutes(m)
                              for m in clocks - shown_clocks)
        if extra_dates or extra_clocks:
            detail = ', '.join(extra_dates + extra_clocks)
            if field == 'note':
                _change(out, 'note', text, '',
                        'prose_claim_unverified: ' + detail)
                out['note'] = ''
                _bump(stats, 'prose_claim_unverified')
            else:
                _change(out, 'title', text, text,
                        'title_claim_unverified: ' + detail)
                _bump(stats, 'title_claim_unverified')
            continue
        if unassessed:
            out.setdefault('prose_unassessed', []).append(
                {'field': field, 'text': text,
                 'why': ', '.join(dict.fromkeys(unassessed))})
            _bump(stats, 'prose_unassessed')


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
        'evidence_complete': None, 'source_truncated': False,
        'attachment_failures': [], 'citation': 'resolved',
        'resolves_ids': [],
    }
    msg = numbered.get(item['email'])
    if msg is None:
        # The row names no email the model was shown: nothing backs it.
        # It is kept for the record, and the letter is not eligible.
        out['citation'] = 'unresolved'
        out['changes'].append({'field': 'email', 'old': item['email'],
                               'new': '', 'why': 'no_such_email'})
        _bump(stats, 'unresolved_citation')
    else:
        # An explicit link the AI gives to the earlier emails this item
        # settles. Only emails it was shown, never the item's own.
        for n in item.get('resolves') or []:
            other = numbered.get(n)
            if other is not None and other['id'] != msg['id'] and \
                    other['id'] not in out['resolves_ids']:
                out['resolves_ids'].append(other['id'])
    quote = item['date_quote']
    status_quote = item.get('status_quote') or ''
    evidence, quote_ok = '', False
    if msg is not None:
        out['gmail_id'] = msg['id']
        out['source_subject'] = msg['subject']
        bundle = msg.get('bundle') or {}
        out['evidence_complete'] = bundle.get('evidence_complete')
        out['source_truncated'] = bool(bundle.get('truncated'))
        out['attachment_failures'] = list(
            bundle.get('attachment_failures') or [])
        from letter_ledger_engine import evidence_of, quote_verifies
        evidence = evidence_of(
            {'subject': msg['subject'], 'sender': msg['sender'],
             'body': msg['text']}, cap=len(msg['text']) + 1)
        quote_ok = bool(quote) and quote_verifies(quote, evidence)
        # A status (done, cancelled, moved, expired) is proven only by the
        # email's own words FOR that status, never by the date quote: "return
        # the form by October 28" is a deadline, not proof the form went in.
        out['status_proven'] = bool(status_quote) and quote_verifies(
            status_quote, evidence)
    sent = msg['sent'] if msg is not None else None
    anchor = sent.astimezone(tz).date() if sent else None
    # Prose is read the way the parent reads it: from the letter's day.
    prose_anchor = _day(today_iso) or _date.today()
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
            'resolves': _email_numbers(it.get('resolves')),
        })
    return out


def _email_numbers(value):
    """A model's list of EMAIL numbers, as ints (anything else dropped)."""
    out = []
    for v in value if isinstance(value, list) else []:
        try:
            n = int(v)
        except (TypeError, ValueError):
            continue
        if n > 0 and n not in out:
            out.append(n)
    return out[:10]


# ---------------------------------------------------------------------------
# 6. What prints: one plan, one row view, one renderer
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


def plan_display(items, today_iso):
    """Decide which checked items are meant to be shown, stamping each with
    `printed` and, when left out, `drop_reason`:
    * an item whose role is `old_date` is the day something moved FROM; it
      is never printed as a day;
    * a to-do or event the AI marks done / expired (or a to-do it marks
      cancelled) leaves only when the email's own words for it were found
      (`status_proven`);
    * a cancelled or moved event is printed, with its status label;
    * a to-do has NO overdue cutoff of its own: it stays however late until
      an email says it is over;
    * an event or change whose last day is before today is past.
    Nothing else removes an item: the renderer prints exactly the items
    marked `printed`. Returns the drop counts."""
    today = _day(today_iso) or _date.today()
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
        it['printed'] = True
    return drops


def to_parsed(items, today_iso, email_count):
    """Checked items, planned for display, as the parsed dict the rest of
    the shadow reads: `events` and `action_items` mirror the printed items
    (for the judge's final-row matching and the bake-off report); the
    letter itself is printed from `_simple_items` by `render_simple_letter`.
    Returns (parsed, drops)."""
    drops = plan_display(items, today_iso)
    events, actions = [], []
    for it in items:
        if not it['printed']:
            continue
        if it['kind'] == 'todo':
            actions.append({
                'task': it['title'], 'deadline': it['date'],
                'child': it['kid'], 'urgency': 'medium',
                'description': it['note'],
                'source_subject': it['source_subject'],
                'gmail_id': it['gmail_id'], 'parent_actionable': 1})
            continue
        event = {
            'title': it['title'], 'date': it['date'],
            'end_date': it['end_date'], 'time': it['time'],
            'child': it['kid'], 'location': it['place'],
            'description': it['note'],
            'source_subject': it['source_subject'],
            'gmail_id': it['gmail_id'], 'source_quote': it['source_quote']}
        if (it.get('status') in ('cancelled', 'moved')
                and it.get('status_proven')):
            event['status'] = it['status']
        events.append(event)
    return {
        'summary': '', 'events': events, 'action_items': actions,
        'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
        '_email_count': email_count, '_simple_letter': True,
    }, drops


SECTIONS = (
    ('changes', 'Schedule changes'), ('today', 'Today'),
    ('tomorrow', 'Tomorrow'), ('later', 'Later'),
    ('confirm', 'Date to confirm'), ('todo', 'To do'))
_SECTION_NAMES = dict(SECTIONS)


def _fmt_day(iso, today):
    d = _day(iso)
    if d is None:
        return ''
    text = d.strftime('%a, %b ') + str(d.day)
    if d.year != today.year:
        text += f', {d.year}'
    return text


def date_text(item, today):
    """The date a row shows: 'Thu, Oct 29', or 'Thu, Oct 29 to Fri, Oct 30'
    for a span. One function, used to print and to audit."""
    first = _fmt_day(item.get('date'), today)
    last = _fmt_day(item.get('end_date'), today)
    if first and last and last != first:
        return f'{first} to {last}'
    return first


def status_text(item, today):
    """The visible label a row carries for its status. A proven
    cancellation or move reads plainly; one the email's words did not back
    says so. A change with no stated status reads 'Schedule change'."""
    status = item.get('status') or 'current'
    proven = bool(item.get('status_proven'))
    if status == 'cancelled':
        return 'Cancelled' if proven else 'Cancelled? Check the email'
    if status == 'moved':
        where = ''
        if item.get('date') and item.get('role') in ('new_date',
                                                     'event_day'):
            where = ' to ' + date_text(item, today)
        base = 'Moved' + where
        return base if proven else base + '? Check the email'
    if item.get('kind') == 'change':
        return 'Schedule change'
    return ''


def display_section(item, today):
    """Which section a printed item sits in. A change (or a cancelled or
    moved event) leads the letter, dated or not; a to-do goes in To do;
    an event with no checked date waits under 'Date to confirm'."""
    status = item.get('status') or 'current'
    if item.get('kind') == 'todo':
        return 'todo'
    if item.get('kind') == 'change' or status in ('cancelled', 'moved'):
        return 'changes'
    first = _day(item.get('date'))
    if first is None:
        return 'confirm'
    if first <= today:
        return 'today'
    if first == today + timedelta(days=1):
        return 'tomorrow'
    return 'later'


def row_view(item, today):
    """Everything a printed row shows, as plain strings. The renderer
    prints these; the audit recomputes them from the checked item and
    compares with what the HTML says."""
    return {
        'title': item.get('title') or '',
        'date': date_text(item, today),
        'time': item.get('time') or '',
        'place': item.get('place') or '',
        'status': status_text(item, today),
        'kid': item.get('kid') or '',
        'note': item.get('note') or '',
        'source': item.get('source_subject') or '',
        'section': display_section(item, today),
    }


_CSS = """
:root{--cream:#FDF8F3;--paper:#FFFFFF;--line:#E4DCD0;--ink:#2A2A33;
--dim:#4A4A52;--mute:#8A8A94;--blue:#4A7AE5;--blue-soft:#DCE7FB;
--coral:#E8726A;--coral-soft:#FBE6E1}
*{box-sizing:border-box}
body{margin:0;background:var(--cream);color:var(--ink);
font-family:'Nunito',-apple-system,'Segoe UI',Arial,sans-serif;
font-size:16px;line-height:1.5}
.sl-wrap{max-width:640px;margin:0 auto;padding:24px 16px 40px}
h1{font-family:'Fraunces',Georgia,serif;font-weight:600;font-size:30px;
line-height:1.15;color:var(--coral);margin:0 0 4px}
h1 em{color:var(--blue);font-style:italic}
.sl-date-line{color:var(--mute);font-size:14px;margin:0 0 20px}
.sl-eyebrow{font-size:12px;font-weight:800;letter-spacing:2.4px;
text-transform:uppercase;color:var(--coral);margin:24px 0 8px}
.sl-row{background:var(--paper);border:1px solid var(--line);
border-radius:12px;padding:12px 14px;margin:0 0 8px}
.sl-title{font-weight:800;font-size:16px}
.sl-when{color:var(--dim);font-size:14px;margin-top:2px}
.sl-when span+span:before{content:" \00b7 ";color:var(--mute)}
.sl-label{font-weight:800;color:var(--dim)}
.sl-status{display:inline-block;margin-top:6px;padding:2px 10px;
border-radius:999px;font-size:12px;font-weight:800;
background:var(--coral-soft);color:var(--coral)}
.sl-kid{display:inline-block;margin-top:6px;margin-left:6px;padding:2px 10px;
border-radius:999px;font-size:12px;font-weight:800;
background:var(--blue-soft);color:var(--blue)}
.sl-note{color:var(--dim);font-size:14px;margin-top:6px}
.sl-src{color:var(--mute);font-size:12px;margin-top:6px}
.sl-empty{color:var(--dim)}
"""


def _esc(text):
    return _html.escape('' if text is None else str(text), quote=True)


def _row_html(index, item, today):
    v = row_view(item, today)
    status = item.get('status') or 'current'
    attrs = {
        'data-item': index, 'data-kind': item.get('kind') or '',
        'data-section': v['section'], 'data-date': item.get('date') or '',
        'data-end': item.get('end_date') or '',
        'data-time': item.get('time') or '',
        'data-place': item.get('place') or '', 'data-status': status}
    open_tag = ' '.join(f'{k}="{_esc(val)}"' for k, val in attrs.items())
    bits = [f'<div class="sl-row" {open_tag}>',
            f'<div class="sl-title">{_esc(v["title"])}</div>']
    when = []
    if v['date']:
        label = ('<span class="sl-label">Due</span> '
                 if v['section'] == 'todo' else '')
        when.append(f'<span>{label}<span class="sl-date">'
                    f'{_esc(v["date"])}</span></span>')
    if v['time']:
        when.append(f'<span class="sl-time">{_esc(v["time"])}</span>')
    if v['place']:
        when.append(f'<span class="sl-place">{_esc(v["place"])}</span>')
    if when:
        bits.append('<div class="sl-when">' + ''.join(when) + '</div>')
    chips = ''
    if v['status']:
        chips += f'<span class="sl-status">{_esc(v["status"])}</span>'
    if v['kid']:
        chips += f'<span class="sl-kid">{_esc(v["kid"])}</span>'
    if chips:
        bits.append('<div>' + chips + '</div>')
    if v['note']:
        bits.append(f'<div class="sl-note">{_esc(v["note"])}</div>')
    if v['source']:
        bits.append('<div class="sl-src">From: '
                    f'<span class="sl-source">{_esc(v["source"])}</span>'
                    '</div>')
    bits.append('</div>')
    return ''.join(bits)


def _order_key(item, section):
    # Dated first (soonest first), undated after; ties keep the AI's order.
    return (item.get('date') or '9999-99-99', item.get('time') and 0 or 1)


def render_simple_html(items, today_iso, subject=''):
    """The letter, printed from the checked items marked `printed` and
    nothing else. Sections, in order: Schedule changes, Today, Tomorrow,
    Later (by date), Date to confirm, To do. A small self-contained page:
    inline CSS, no external assets."""
    today = _day(today_iso) or _date.today()
    by_section = {key: [] for key, _ in SECTIONS}
    for index, item in enumerate(items or []):
        if not item.get('printed'):
            continue
        by_section[display_section(item, today)].append((index, item))
    parts = ['<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
             '<meta name="viewport" content="width=device-width,'
             'initial-scale=1"><title>' + _esc(subject or 'Your daily '
                                               'briefing') + '</title>'
             '<style>' + _CSS + '</style></head><body>'
             '<div class="sl-wrap" data-simple-letter="1">'
             '<h1>Your daily <em>briefing.</em></h1>'
             f'<p class="sl-date-line">{_esc(today.strftime("%A, %B ") + str(today.day))}'
             '</p>']
    shown = 0
    for key, name in SECTIONS:
        rows = sorted(by_section[key], key=lambda p: _order_key(p[1], key))
        if not rows:
            continue
        parts.append(f'<section class="sl-section" data-section="{key}">'
                     f'<div class="sl-eyebrow">{_esc(name)}</div>')
        for index, item in rows:
            parts.append(_row_html(index, item, today))
            shown += 1
        parts.append('</section>')
    if not shown:
        parts.append('<p class="sl-empty">Nothing from the emails we read '
                     'belongs in this letter.</p>')
    parts.append('</div></body></html>')
    return ''.join(parts)


def render_simple_text(items, today_iso):
    """The plain-text twin: the same printed items, one line each."""
    today = _day(today_iso) or _date.today()
    lines = ['Your daily briefing', today.strftime('%A, %B ') + str(today.day),
             '']
    by_section = {key: [] for key, _ in SECTIONS}
    for index, item in enumerate(items or []):
        if item.get('printed'):
            by_section[display_section(item, today)].append((index, item))
    for key, name in SECTIONS:
        rows = sorted(by_section[key], key=lambda p: _order_key(p[1], key))
        if not rows:
            continue
        lines.append(name.upper())
        for _index, item in rows:
            v = row_view(item, today)
            bits = [v['title']]
            if v['status']:
                bits.append(f'[{v["status"]}]')
            for field in ('date', 'time', 'place', 'kid'):
                if v[field]:
                    bits.append(v[field])
            lines.append('- ' + ' | '.join(bits))
            if v['note']:
                lines.append('    ' + v['note'])
        lines.append('')
    return '\n'.join(lines).rstrip() + '\n'


def letter_subject(items, today_iso):
    """A plain subject: a schedule change leads when there is one, else the
    day. Never says the day is clear."""
    today = _day(today_iso) or _date.today()
    for item in items or []:
        if item.get('printed') and display_section(item, today) == 'changes':
            return 'Schedule change: ' + (item.get('title') or '')[:80]
    return 'Your daily briefing, ' + today.strftime('%a %b ') + str(today.day)


def simple_rows(items, today_iso=''):
    """The printed rows as the bake-off judge reads a letter, straight from
    the checked items (never parsed back out of HTML): the same date, time,
    place, status and note the letter shows."""
    today = _day(today_iso) or _date.today()
    out = []
    for item in items or []:
        if not item.get('printed'):
            continue
        todo = item.get('kind') == 'todo'
        date = item.get('date') or ''
        v = row_view(item, today)
        out.append({
            'title': item.get('title') or '', 'child': item.get('kid') or '',
            'time': item.get('time') or '', 'place': item.get('place') or '',
            'kind': 'action' if todo else 'event',
            'role': 'todo' if todo else 'event',
            'date': date, 'dated': bool(date), 'day': date,
            'end_date': item.get('end_date') or '',
            'detail': item.get('note') or '',
            'status': item.get('status') or 'current',
            'status_label': v['status'],
            'source_id': item.get('gmail_id') or '',
            'source_subject': item.get('source_subject') or '',
            '_raw': {'title': item.get('title') or '',
                     'task': item.get('title') or '', 'date': date,
                     'deadline': date, 'time': item.get('time') or '',
                     'child': item.get('kid') or '',
                     'end_date': item.get('end_date') or '',
                     'location': item.get('place') or ''}})
    return out


# ---------------------------------------------------------------------------
# 7. Audit: what the parent will SEE against what was checked, both ways
# ---------------------------------------------------------------------------

_FIELD_CLASSES = {'sl-title': 'title', 'sl-date': 'date', 'sl-time': 'time',
                  'sl-place': 'place', 'sl-status': 'status', 'sl-kid': 'kid',
                  'sl-note': 'note', 'sl-source': 'source'}


def parse_simple_rows(html):
    """Every `sl-row` in the letter, read back by its `data-item`:
    [{'item': int|None, 'attrs': {...}, 'fields': {...}, 'section': str}].
    Parses the HTML that was produced, not the items it was produced
    from."""
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.rows, self.section = [], ''
            self.row, self.depth, self.field_stack = None, 0, []

        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            classes = (a.get('class') or '').split()
            if self.row is None:
                if tag == 'section' and a.get('data-section'):
                    self.section = a['data-section']
                if tag == 'div' and 'sl-row' in classes:
                    raw = a.get('data-item')
                    try:
                        item = int(raw)
                    except (TypeError, ValueError):
                        item = None
                    self.row = {'item': item, 'attrs': a, 'section':
                                self.section, 'fields': {}}
                    self.depth = 1
                return
            if tag == 'div':
                self.depth += 1
            for c in classes:
                if c in _FIELD_CLASSES:
                    self.field_stack.append((tag, _FIELD_CLASSES[c]))
                    self.row['fields'].setdefault(_FIELD_CLASSES[c], '')
                    break

        def handle_endtag(self, tag):
            if self.row is None:
                return
            if self.field_stack and self.field_stack[-1][0] == tag:
                self.field_stack.pop()
            if tag == 'div':
                self.depth -= 1
                if self.depth == 0:
                    self.rows.append(self.row)
                    self.row = None
                    self.field_stack = []

        def handle_data(self, data):
            if self.row is not None and self.field_stack:
                name = self.field_stack[-1][1]
                self.row['fields'][name] += data

    parser = P()
    parser.feed(str(html or ''))
    parser.close()
    for r in parser.rows:
        fields = {name: '' for name in _FIELD_CLASSES.values()}
        fields.update({k: ' '.join(v.split())
                       for k, v in r['fields'].items()})
        r['fields'] = fields
    return parser.rows


def _expected_section_ok(section, item, today):
    """The section a row sits in must agree with its checked date."""
    first, last = _day(item.get('date')), (_day(item.get('end_date'))
                                           or _day(item.get('date')))
    if section == 'today':
        return first is not None and first <= today <= (last or first)
    if section == 'tomorrow':
        return first == today + timedelta(days=1)
    if section == 'later':
        return first is not None and first > today + timedelta(days=1)
    if section == 'confirm':
        return first is None and item.get('kind') != 'todo'
    if section == 'todo':
        return item.get('kind') == 'todo'
    if section == 'changes':
        return (item.get('kind') == 'change'
                or (item.get('status') in ('cancelled', 'moved')))
    return False


def audit_render(html, items, today_iso):
    """Read the printed letter back by `data-item` and compare it with the
    checked items, both ways.

    1. Every item intended for display (`printed`) appears EXACTLY once,
       with its title, date, end date, clock, place, status label and kid
       as checked (`missing_item`, `duplicate_item`, `wrong_*`). The date
       and clock are also re-read from the visible text with
       `date_reader` and `_clock_minutes`, so an attribute that was left
       right while the text changed still fails.
    2. No row exists without a checked item meant for display
       (`extra_row`): an unknown `data-item`, or an item that was left
       out.
    Any gap is a mismatch."""
    import date_reader
    today = _day(today_iso) or _date.today()
    items = list(items or [])
    rows = parse_simple_rows(html)
    mismatches, seen = [], {}
    for r in rows:
        idx = r['item']
        shown = {'item_index': idx,
                 'row': r['fields'].get('title', '')}
        if idx is None or not 0 <= idx < len(items):
            mismatches.append(dict(shown, kind='extra_row',
                                   why='no_checked_item'))
            continue
        item = items[idx]
        seen[idx] = seen.get(idx, 0) + 1
        if not item.get('printed'):
            mismatches.append(dict(shown, kind='extra_row',
                                   why=item.get('drop_reason')
                                   or 'left_out'))
            continue
        want = row_view(item, today)
        got = r['fields']
        for field, kind in (('title', 'wrong_title'), ('date', 'wrong_date'),
                            ('time', 'wrong_time'), ('place', 'wrong_place'),
                            ('status', 'wrong_status'), ('kid', 'wrong_kid')):
            if (got.get(field) or '') != want[field]:
                mismatches.append(dict(
                    shown, kind=kind, item=item.get('title'),
                    expected=want[field], shown_text=got.get(field) or ''))
        a = r['attrs']
        for attr, key in (('data-date', 'date'), ('data-end', 'end_date'),
                          ('data-time', 'time'), ('data-place', 'place')):
            if (a.get(attr) or '') != (item.get(key) or ''):
                mismatches.append(dict(
                    shown, kind='wrong_' + ('end_date' if key == 'end_date'
                                            else key),
                    item=item.get('title'), expected=item.get(key) or '',
                    shown_text=a.get(attr) or ''))
        if (a.get('data-status') or '') != (item.get('status') or 'current'):
            mismatches.append(dict(shown, kind='wrong_status',
                                   item=item.get('title'),
                                   expected=item.get('status') or 'current',
                                   shown_text=a.get('data-status') or ''))
        if got.get('date'):
            hits = {h['date'][:10] for h in date_reader.find_dates(
                got['date'], anchor=_day(item.get('date')) or today)
                if h.get('date')}
            if hits != _span_days_ends(item):
                mismatches.append(dict(
                    shown, kind='wrong_date', item=item.get('title'),
                    expected=sorted(_span_days_ends(item)),
                    shown_text=got['date'], why='re-read'))
        if (got.get('time') or item.get('time')) and _clock_minutes(
                got.get('time')) != _clock_minutes(item.get('time')):
            mismatches.append(dict(shown, kind='wrong_time',
                                   item=item.get('title'),
                                   expected=item.get('time') or '',
                                   shown_text=got.get('time') or '',
                                   why='re-read'))
        if not _expected_section_ok(r['section'], item, today):
            mismatches.append(dict(shown, kind='wrong_section',
                                   item=item.get('title'),
                                   shown_text=r['section']))
    expected = [i for i, it in enumerate(items) if it.get('printed')]
    for i in expected:
        n = seen.get(i, 0)
        if n == 0:
            mismatches.append({'kind': 'missing_item', 'item_index': i,
                               'item': items[i].get('title')})
        elif n > 1:
            mismatches.append({'kind': 'duplicate_item', 'item_index': i,
                               'item': items[i].get('title'), 'rows': n})
    return {'rows': len(rows), 'expected': len(expected),
            'matched': sum(1 for i in expected if seen.get(i) == 1),
            'mismatches': mismatches}


def _span_days_ends(item):
    """The first and last day a row's date text states (the two ends of a
    span, or the one day)."""
    first = (item.get('date') or '')[:10]
    last = (item.get('end_date') or '')[:10] or first
    return {d for d in (first, last) if d}


# ---------------------------------------------------------------------------
# The engine
# ---------------------------------------------------------------------------

def _evidence_word(v):
    if v is None:
        return 'unknown'
    return 'dropped' if v == 'dropped' else 'incomplete'


def ineligible_reasons(parsed):
    """Why this letter may not count in the bake-off (empty = eligible).

    A letter is eligible only when every check passed AND every source it
    cites was read completely: the model answered, the audit ran and found
    nothing, no title states an unverified date or clock, and every cited
    email's `evidence_complete` is True (not False, not unknown). The
    bake-off records the grade of an ineligible letter but never lets it
    pass."""
    parsed = parsed or {}
    reasons = []
    if parsed.get('error'):
        reasons.append('build_error: ' + str(parsed['error'])[:120])
        return reasons
    stats = parsed.get('_simple_stats') or {}
    items = parsed.get('_simple_items') or []
    if not items:
        reasons.append('no_items')
    audit = parsed.get('_simple_audit')
    if audit is None:
        reasons.append('audit_not_run')
    else:
        if audit.get('error') or stats.get('audit_error'):
            reasons.append('audit_error')
        n = len(audit.get('mismatches') or [])
        if n:
            reasons.append(f'display_mismatch: {n}')
    if stats.get('title_claim_unverified'):
        reasons.append('title_claim_unverified: '
                       f'{stats["title_claim_unverified"]}')
    unresolved = [it.get('title') for it in items
                  if not it.get('gmail_id')
                  or it.get('citation') == 'unresolved']
    if unresolved:
        # Every row must name an email the model was shown. A row that
        # cites nothing is unsupported however plausible it reads.
        reasons.append(f'unresolved_citation: {len(unresolved)}')
    # Completeness is measured from the intended source manifest: every
    # email the letter was meant to read (window and memory), whether or
    # not any row cites it. An unread attachment or an unfetched memory
    # source can hide an obligation no row mentions.
    trace = parsed.get('_simple_trace') or {}
    incomplete = {}
    for it in items:
        gid = it.get('gmail_id')
        if gid and it.get('evidence_complete') is not True:
            incomplete[gid] = it.get('evidence_complete')
    for row in trace.get('inventory') or []:
        gid = row.get('id')
        if not gid or row.get('excluded'):
            continue
        if row.get('dropped_for_budget'):
            incomplete[gid] = 'dropped'
        elif row.get('evidence_complete') is not True:
            incomplete.setdefault(gid, row.get('evidence_complete'))
    if incomplete:
        reasons.append('source_evidence_incomplete: ' + ', '.join(
            f'{g} ({_evidence_word(v)})'
            for g, v in sorted(incomplete.items())))
    unread = int(stats.get('memory_unread') or 0)
    if unread:
        reasons.append(f'memory_unavailable: {unread}')
    return reasons


def build_simple_letter(db, user_id, user_email, emails, children, today_iso,
                        model=None, fetch_original=None, client=None,
                        previous_run=_LOAD, parent_actions_list=None):
    """One model call over the family's emails -> a parsed dict with the
    checked items (`_simple_items`), `_simple_stats` and `_simple_trace`
    (every stage: source inventory, prompt, raw answer, checked items with
    the reason for each change, the source ledger). Never raises: any
    failure comes back as {'error': ...} (with the trace so far).
    `client`, `fetch_original`, `previous_run` and `parent_actions_list`
    are injectable for tests."""
    started = time.time()
    trace = {'version': 3, 'user': str(user_email or ''),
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
        trace['timezone'] = tz.key
        stats = {'quote_found': 0, 'quote_failed': 0, 'date_in_quote': 0,
                 'time_in_quote': 0, 'blanked_dates': 0, 'blanked_times': 0,
                 'prose_claim_unverified': 0, 'title_claim_unverified': 0,
                 'prose_unassessed': 0, 'display_mismatch': 0,
                 'unresolved_citation': 0, 'failures': 0}

        prev = (load_previous_run(user_email, today_iso, user_id=user_id)
                if previous_run is _LOAD else previous_run)
        have = {_email_id(e) for e in emails or [] if isinstance(e, dict)}
        have.discard('')
        source = memory_source(db, user_id, today_iso, prev)
        prev_ledger = source[0]
        # An answer that fails or comes back empty never overwrites the
        # ledger: it is carried forward as it was.
        trace['source_ledger'] = prev_ledger
        remembered, mem_stats = memory_emails(
            db, user_id, today_iso, have, fetch_original=fetch_original,
            source=source)
        fetch_ok = mem_stats.pop('fetch_ok')
        fetch_failed = mem_stats.pop('fetch_failed')
        unread_ids = mem_stats.pop('memory_unread_ids', [])
        stats.update(mem_stats)
        trace['memory'] = {'source': source[1], 'ids': memory_plan(
            prev_ledger, have, today_iso), 'fetch_ok': fetch_ok,
            'fetch_failed': fetch_failed, 'unread': unread_ids,
            'run': (prev or {}).get('stamp')
            if isinstance(prev, dict) else None}
        threads, numbered, info = prepare_emails(
            list(emails or []) + remembered, user_email, tz)
        trace['inventory'] = info.pop('inventory')
        stats.update(info)
        # The emails the model read that today's window did not hold: the
        # judge grades against these too.
        read_ids = {m['id'] for m in numbered.values()}
        parsed_sources = [e for e in remembered
                          if _email_id(e) in read_ids]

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
        stats['failures'] = (stats['title_claim_unverified']
                             + stats['unresolved_citation'])
        stats['seconds'] = round(time.time() - started, 1)
        if items:
            trace['source_ledger'] = update_ledger(
                prev_ledger, items, numbered, today_iso, fetch_ok,
                fetch_failed)
        else:
            trace['empty_answer'] = True
        trace['checked_items'] = items
        trace['prose_unassessed'] = [
            dict(u, item=i, title=it.get('title'))
            for i, it in enumerate(items)
            for u in it.get('prose_unassessed') or []]
        trace['stats'] = stats
        parsed['_simple_stats'] = stats
        parsed['_simple_items'] = items
        parsed['_simple_trace'] = trace
        parsed['_simple_draft'] = raw_draft(raw_items, numbered)
        parsed['_simple_sources'] = parsed_sources
        parsed['_today'] = today_iso
        parsed['_timezone'] = tz.key
        parsed['_model'] = model
        print('[simple-letter] ' + ' '.join(
            f'{k}={v}' for k, v in stats.items()))
        return parsed
    except Exception as exc:
        print(f'[simple-letter] failed: {type(exc).__name__}: {exc}')
        return {'error': f'{type(exc).__name__}: {exc}'[:300],
                '_simple_trace': trace}


def render_simple_letter(parsed, now=None):
    """(html, text, subject) printed by this module's own renderer from the
    checked items, then read back and audited both ways (`audit_render`).
    Nothing is sent or saved. The audit result goes into
    `parsed['_simple_audit']`, the stats (`display_rows`,
    `display_mismatch`, `failures`) and `parsed['_simple_eligibility']`.
    `now` is accepted for callers that pass a clock; the letter's day is
    `parsed['_today']`."""
    items = parsed.get('_simple_items') or []
    today_iso = parsed.get('_today') or (
        (now or datetime.now()).date().isoformat())
    subject = letter_subject(items, today_iso)
    html = render_simple_html(items, today_iso, subject)
    text = render_simple_text(items, today_iso)
    stats = parsed.setdefault('_simple_stats', {})
    try:
        audit = audit_render(html, items, today_iso)
    except Exception as exc:
        audit = {'error': f'{type(exc).__name__}: {exc}'[:200],
                 'rows': 0, 'matched': 0, 'expected': 0, 'mismatches': []}
        print(f'[simple-letter] audit failed: {audit["error"]}')
    stats['display_rows'] = audit.get('rows', 0)
    stats['display_mismatch'] = len(audit.get('mismatches') or [])
    stats['audit_error'] = 1 if audit.get('error') else 0
    # An audit that could not run is a failure, never a clean pass.
    stats['failures'] = (stats.get('title_claim_unverified', 0)
                         + stats.get('unresolved_citation', 0)
                         + stats['display_mismatch'] + stats['audit_error'])
    parsed['_simple_audit'] = audit
    reasons = ineligible_reasons(parsed)
    parsed['_simple_eligibility'] = {'eligible': not reasons,
                                     'reasons': reasons}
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
    art['eligibility'] = parsed.get('_simple_eligibility')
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
