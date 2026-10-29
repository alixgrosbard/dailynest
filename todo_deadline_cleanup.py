"""One-time repair of saved to-do deadlines that carry the EVENT's day.

The bug: a saved to-do like "RSVP to Charlie's party" got the party's day as
its deadline (Oct 31) while the family's own email said "RSVP by Oct 17".
The letter copies saved to-dos forward every morning, so the wrong day rides
along. This module holds the pure logic for the repair (no Flask, no Gmail):

  * `decide(...)`     what the source email proves about ONE to-do's deadline
  * `find_candidates` which saved to-dos are worth a look (read-only SQL)
  * `run_cleanup`     the runner: one family at a time, one email at a time,
                      with every safety gate checked before every Gmail read

The rule that keeps it honest: a deadline is only ever changed to a day the
family's own email writes, in a sentence that carries BOTH an ask word
(RSVP, reply, sign up, register ...) and a deadline cue (by, before, no later
than, deadline, due, until), outside any quoted reply. Anything less sure is
left exactly as it is.

Further rules (Astra's review of PR 707):
  * the sentence must name THIS to-do's own event (a distinctive word of the
    to-do or its event, in that same sentence), and must be a statement, never
    a question or a proposal;
  * a deadline that is already past is never written (the open-task list
    drops past deadlines, so the to-do would vanish): it is listed as
    'correct_but_past' for a person;
  * a truncated email, one with attachments, a newer saved row that disagrees,
    or a failed read is never "correct";
  * the scan is READ-ONLY. Writes happen only by applying a specific reviewed
    report, one compare-and-set UPDATE per row, and undo is the same;
  * a report whose families were not all checked is 'incomplete', never 'done'.

The route lives in web_server.py (`/admin/todo-deadline-cleanup`). Customer
email text (the proving quote) is kept in the report for REPORT_TTL_DAYS and
never logged.
"""

import datetime as _dt
import re
import secrets

import date_reader

# ---- constants -------------------------------------------------------------

REPORT_KEY = 'todo_deadline_cleanup:run:{run_id}'
UNDO_KEY = 'todo_deadline_cleanup:undo:{run_id}'
LOCK_KEY = 'todo_deadline_cleanup:lock'

MAX_GMAIL_READS = 500
HORIZON_DAYS = 90
REPORT_TTL_DAYS = 14
DEFAULT_TZ = 'America/New_York'   # only when users.timezone is missing/invalid

# Quiet window the run may read Gmail in (UTC): 02:00-07:00, and never inside
# the 07:15-07:50 backup band (kept explicit so widening the window later
# cannot walk into it).
QUIET_START_MIN = 2 * 60
QUIET_END_MIN = 7 * 60
BACKUP_START_MIN = 7 * 60 + 15
BACKUP_END_MIN = 7 * 60 + 50

RUN_ID_RE = re.compile(r'^[0-9A-Za-z\-]{6,48}$')
GMAIL_ID_RE = re.compile(r'^[0-9a-f]{10,24}$')

# Ask words. "book" must not be the book fair / book club / book report etc.
_BOOK = r'book(?!s\b)(?![\s\-]*(?:fair|club|report|bag|order|sale|swap|week|drive|list|character))'
ASK_RE = re.compile(
    r"\b(?:r\.?\s?s\.?\s?v\.?\s?p\.?(?:'?d)?|reply|respond|sign[\s\-]?up|"
    r"register(?:ed|ing)?|registration|" + _BOOK + r"|let\s+us\s+know|"
    r"confirm(?:ing)?\s+(?:your\s+)?attendance)\b",
    re.I)

# Ask families: a sentence must be the same KIND of ask as the to-do, so a
# newsletter's "register for the book fair by Oct 20" never re-dates an RSVP.
_GROUPS = (
    ('rsvp', re.compile(
        r"\b(?:r\.?\s?s\.?\s?v\.?\s?p|reply|respond|let\s+us\s+know|"
        r"confirm(?:ing)?\s+(?:your\s+)?attendance)", re.I)),
    ('signup', re.compile(
        r"\b(?:sign[\s\-]?up|register|registration|registered|registering)\b", re.I)),
    ('book', re.compile(r"\b" + _BOOK + r"\b", re.I)),
)

_WEEKDAY_RE_ALT = (r'(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|'
                   r'mon|tues|tue|wed|thurs|thur|thu|fri|sat|sun)')

# A deadline cue, then (maybe) "on"/"the"/a weekday, then the date phrase.
_CUE_RE = re.compile(
    r"\b(?P<cue>no\s+later\s+than|before|until|till|by|deadline(?:\s+(?:is|of))?|"
    r"due(?:\s+(?:on|by))?)\b\s*:?\s*",
    re.I)
_PREFIX_OK_RE = re.compile(
    r'^\s*(?:on\s+)?(?:the\s+)?(?:(?P<wd>' + _WEEKDAY_RE_ALT + r')\.?,?\s*)?'
    r'(?:the\s+)?$', re.I)
_REL_PHRASE_RE = re.compile(
    r'^\s*(?:on\s+)?(?:end\s+of\s+(?:the\s+)?day\s+)?'
    r'(?P<p>(?:(?:this|next|coming)\s+' + _WEEKDAY_RE_ALT + r'|tomorrow|today|tonight|'
    + _WEEKDAY_RE_ALT + r'))\b', re.I)

_WEEKDAY_INDEX = {
    'mon': 0, 'tue': 1, 'wed': 2, 'thu': 3, 'fri': 4, 'sat': 5, 'sun': 6}

_ABBREV = {
    'jan', 'feb', 'mar', 'apr', 'jun', 'jul', 'aug', 'sep', 'sept', 'oct',
    'nov', 'dec', 'mon', 'tue', 'tues', 'wed', 'thu', 'thur', 'thurs', 'fri',
    'sat', 'sun', 'mr', 'mrs', 'ms', 'dr', 'st', 'no', 'vs', 'etc', 'p', 'a',
    'e', 'v', 's',
}

STOPWORDS = frozenset("""
about after also another because before being between could does doing done
each ever every from have having here into just like make more most much need
next only other over please send some such than that their them then there
these they this those through today tomorrow under upon very want were what
when where which while will with would your yours class school rsvp reply
respond register registration book sign signup form
attendance confirm confirmed
""".split())

# A sentence that asks or proposes is not an authoritative statement.
_NOT_AUTHORITATIVE_RE = re.compile(
    r"\b(?:could|can|should|shall|would|may|might)\s+(?:we|i|they)\b|"
    r"\bhow\s+about\b|\bwhat\s+if\b|\bwould\s+(?:it|that)\b|"
    r"\b(?:is|was)\s+(?:it|that)\s+(?:ok|okay|alright|possible)\b|"
    r"\bdo\s+you\s+think\b|\bif\s+possible\b|\bmaybe\b|\bperhaps\b|"
    r"\btentative(?:ly)?\b|\bpropos(?:e|ed|al|ing)\b|\bsuggest(?:ed|ing|ion)?\b|"
    r"\binstead\b|\bhoping\b|\bwondering\b", re.I)


# ---- text helpers ----------------------------------------------------------

def _to_date(v):
    """date | datetime | 'YYYY-MM-DD...' -> date, or None."""
    if v is None:
        return None
    if isinstance(v, _dt.datetime):
        return v.date()
    if isinstance(v, _dt.date):
        return v
    s = str(v).strip()
    if len(s) >= 10 and re.match(r'^\d{4}-\d{2}-\d{2}', s):
        try:
            return _dt.date(int(s[:4]), int(s[5:7]), int(s[8:10]))
        except ValueError:
            return None
    return None


_ON_WROTE_RE = re.compile(r'(?im)^[ \t]*On\b[^\n]*(?:\n[^\n]*)?\bwrote:')
_ORIGINAL_RE = re.compile(r'(?im)^[ \t]*-{2,}\s*Original Message\s*-{2,}')
_HEADER_BLOCK_RE = re.compile(
    r'(?im)^[ \t]*From:[^\n]*\n(?:[^\n]*\n){0,4}?[ \t]*(?:Sent|Date|Subject|To):')


def strip_quoted(text):
    """Body text without quoted-reply tails: cut at "On ... wrote:" (it may
    wrap onto a second line), at "-----Original Message-----", and at a
    From:/Sent:/Subject: header block that follows body text; drop lines that
    start with '>'."""
    if not text:
        return ''
    t = str(text).replace('\r\n', '\n').replace('\r', '\n')
    cut = len(t)
    m = _ON_WROTE_RE.search(t)
    if m:
        cut = min(cut, m.start())
    m = _ORIGINAL_RE.search(t)
    if m:
        cut = min(cut, m.start())
    for m in _HEADER_BLOCK_RE.finditer(t):
        if t[:m.start()].strip():  # only AFTER real body text
            cut = min(cut, m.start())
            break
    t = t[:cut]
    return '\n'.join(ln for ln in t.split('\n')
                     if not ln.lstrip().startswith('>')).strip()


def split_sentences(text):
    """Sentences of already-unquoted text. A hard-wrapped line (the next line
    starts lowercase, or this one ends on a cue word) joins its neighbour;
    month and weekday abbreviations ("Oct. 17", "Wed. Oct 21") do not end a
    sentence."""
    lines = [ln.strip() for ln in (text or '').split('\n')]
    paras, cur = [], ''
    for i, ln in enumerate(lines):
        if not ln:
            if cur:
                paras.append(cur)
                cur = ''
            continue
        if not cur:
            cur = ln
            continue
        ends_clean = cur[-1] in '.!?:;'
        ends_on_cue = re.search(
            r'\b(?:by|before|until|till|on|due|than|deadline)$', cur, re.I)
        if (not ends_clean and ln[:1].islower()) or ends_on_cue:
            cur = cur + ' ' + ln
        else:
            paras.append(cur)
            cur = ln
    if cur:
        paras.append(cur)

    out = []
    for para in paras:
        start = 0
        for m in re.finditer(r'[.!?]+["\')\]]*\s+(?=["\'(\[]?[A-Z])', para):
            head = para[start:m.start()]
            last = re.split(r'\s+', head.strip())[-1:] or ['']
            word = re.sub(r'[^A-Za-z]', '', last[0]).lower()
            if m.group(0).startswith('.') and word in _ABBREV and len(word) <= 5:
                continue
            out.append(para[start:m.end()].strip())
            start = m.end()
        tail = para[start:].strip()
        if tail:
            out.append(tail)
    return [s for s in out if s]


def ask_groups(text):
    return {name for name, rx in _GROUPS if rx.search(text or '')}


def has_ask_word(text):
    return bool(ASK_RE.search(text or ''))


def _weekday_ok(wd_word, day):
    if not wd_word:
        return True
    return _WEEKDAY_INDEX.get(wd_word.lower()[:3]) == day.weekday()


def deadline_days_in_sentence(sentence, sent_date):
    """[(date, cue_text)] for each deadline-cued date in the sentence. The
    date must FOLLOW the cue. "before X" is X minus one day; by / no later
    than / deadline / due / until are X itself. A date whose written weekday
    disagrees with it ("Wed Oct 22") is not trusted and is skipped."""
    found = []
    sent_date = _to_date(sent_date)
    if sent_date is None:
        return found
    for cm in _CUE_RE.finditer(sentence):
        cue = re.sub(r'\s+', ' ', cm.group('cue').lower()).strip(' :')
        tail = sentence[cm.end():cm.end() + 60]
        tail = tail.split(';', 1)[0]
        day = None
        hits = date_reader.find_dates(tail, anchor=sent_date)
        if hits:
            h = hits[0]
            pm = _PREFIX_OK_RE.match(tail[:h['start']])
            if pm:
                try:
                    day = _dt.date.fromisoformat(h['date'][:10])
                except ValueError:
                    day = None
                if day is not None and not _weekday_ok(pm.group('wd'), day):
                    day = None
        else:
            rm = _REL_PHRASE_RE.match(tail)
            if rm:
                day = date_reader._parse_relative(rm.group('p'), sent_date)
        if day is None:
            continue
        if cue == 'before':
            day = day - _dt.timedelta(days=1)
        found.append((day, cue))
    return found


# ---- the decision ----------------------------------------------------------

def _kid_set(kid_names):
    return {str(k).strip().lower().split()[0] for k in (kid_names or ())
            if str(k).strip()}


def _is_question(sentence):
    return sentence.rstrip(' "\')]”’').endswith('?')


def is_authoritative(sentence):
    """A statement, not a question or a proposal."""
    return not _is_question(sentence) and not _NOT_AUTHORITATIVE_RE.search(sentence)


def names_obligation(sentence, task, event_title, kid_names=()):
    """True when the sentence carries a distinctive word of THIS to-do or of
    its event. The ask type alone ("please RSVP") says nothing about which
    obligation it is."""
    kids = _kid_set(kid_names)
    want = _tokens(task, kids) | _tokens(event_title, kids)
    return bool(want & _tokens(sentence, kids))


def decide(task, current_deadline, event_date, email_text, sent_date,
           event_title='', kid_names=()):
    """What the source email proves about one to-do's deadline.

    Returns {'action': 'correct', 'new': 'YYYY-MM-DD', 'quote': sentence}
    or {'action': 'no_deadline_stated' | 'ambiguous' | 'already_right' |
    'skip', 'reason': ...}. Pure."""
    cur = _to_date(current_deadline)
    ev = _to_date(event_date)
    sent = _to_date(sent_date)
    if cur is None or ev is None or sent is None:
        return {'action': 'skip', 'reason': 'missing_date_input'}

    body = strip_quoted(email_text)
    if not body:
        return {'action': 'no_deadline_stated', 'reason': 'empty_body'}
    task_groups = ask_groups(task)

    days = {}        # date -> first quoting sentence
    unnamed = None   # an ask+deadline sentence about some OTHER obligation
    hedged = None    # an ask+deadline sentence that is a question / proposal
    for sentence in split_sentences(body):
        if not has_ask_word(sentence):
            continue
        if task_groups and not (task_groups & ask_groups(sentence)):
            continue
        cued = deadline_days_in_sentence(sentence, sent)
        if not cued:
            continue
        if not names_obligation(sentence, task, event_title, kid_names):
            unnamed = unnamed or sentence
            continue
        if not is_authoritative(sentence):
            hedged = hedged or sentence
            continue
        for day, _cue in cued:
            days.setdefault(day, sentence)

    if not days:
        if hedged:
            return {'action': 'ambiguous', 'reason': 'not_a_statement',
                    'quote': hedged}
        if unnamed:
            return {'action': 'ambiguous',
                    'reason': 'sentence_does_not_name_this_event',
                    'quote': unnamed}
        return {'action': 'no_deadline_stated', 'reason': 'no_ask_with_deadline'}
    if len(days) > 1:
        return {'action': 'ambiguous',
                'reason': 'several_deadlines',
                'days': sorted(d.isoformat() for d in days)}
    (day, quote), = days.items()
    if day == cur:
        return {'action': 'already_right', 'reason': 'matches_current',
                'quote': quote}
    if day < sent:
        return {'action': 'skip', 'reason': 'before_email_sent',
                'found': day.isoformat(), 'quote': quote}
    if day > ev:
        return {'action': 'skip', 'reason': 'after_event',
                'found': day.isoformat(), 'quote': quote}
    return {'action': 'correct', 'new': day.isoformat(), 'quote': quote}


# ---- gates -----------------------------------------------------------------

def quiet_window_ok(now_utc):
    """True inside 02:00-07:00 UTC, never inside 07:15-07:50."""
    mins = now_utc.hour * 60 + now_utc.minute
    if BACKUP_START_MIN <= mins < BACKUP_END_MIN:
        return False
    return QUIET_START_MIN <= mins < QUIET_END_MIN


def is_gmail_id(source_email_id):
    return bool(GMAIL_ID_RE.match(str(source_email_id or '').strip()))


def family_tz(user):
    """(zone name, ZoneInfo) for the family's own clock; Eastern only when
    users.timezone is missing or not a real zone."""
    from zoneinfo import ZoneInfo
    name = str((user or {}).get('timezone') or '').strip()
    for cand in (name, DEFAULT_TZ):
        if not cand:
            continue
        try:
            return cand, ZoneInfo(cand)
        except Exception:  # noqa: BLE001
            continue
    return 'UTC', _dt.timezone.utc


def today_in(tz_name):
    """The calendar day it is now for the family's zone."""
    try:
        from zoneinfo import ZoneInfo
        return _dt.datetime.now(ZoneInfo(tz_name or DEFAULT_TZ)).date()
    except Exception:  # noqa: BLE001
        return _dt.date.today()


# ---- candidates ------------------------------------------------------------

def _stem(w):
    if len(w) > 4 and w.endswith('ies'):
        return w[:-3] + 'y'
    if len(w) > 4 and w.endswith('s') and not w.endswith('ss'):
        return w[:-1]
    return w


def _tokens(text, kid_names):
    """Distinctive words (4+ letters, lightly stemmed) of `text`, without
    stopwords, ask words or the kids' first names."""
    out = set()
    for w in re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", text or ''):
        w = re.sub(r"'s$", '', w.lower())
        if len(w) >= 4 and w not in STOPWORDS and w not in kid_names:
            out.add(_stem(w))
    return out


def _tokens_of(text, kid_names):
    return _tokens(text, _kid_set(kid_names))


def shares_distinctive_word(task, title, kid_names):
    return bool(_tokens_of(task, kid_names) & _tokens_of(title, kid_names))


def _columns(conn, table):
    # Portable (SQLite and Postgres): read the column names off an empty select.
    cur = conn.execute(f'SELECT * FROM {table} LIMIT 0')
    return {d[0] for d in (cur.description or ())}


def _newer_conflicts(cand_task, cand_created, cand_day, own_event_id, own_item_id,
                     other_items, other_events, kids):
    """Other saved rows about the same thing that are NEWER than the to-do and
    carry a different date: the email thread may have moved on."""
    want = _tokens(cand_task, kids)
    if not want:
        return []
    need = min(2, len(want))
    out = []

    def newer(created):
        return (not cand_created) or (not created) or str(created) > str(cand_created)

    for r in other_items:
        if r['item_id'] == own_item_id or not r['deadline']:
            continue
        if str(r['deadline'])[:10] == cand_day or not newer(r['created_at']):
            continue
        if len(want & _tokens(r['task'], kids)) >= need:
            out.append({'kind': 'todo', 'id': r['item_id'],
                        'date': str(r['deadline'])[:10]})
    for r in other_events:
        if r['event_id'] == own_event_id or not r['start_time']:
            continue
        if str(r['start_time'])[:10] == cand_day or not newer(r['created_at']):
            continue
        if len(want & _tokens(r['title'], kids)) >= need:
            out.append({'kind': 'event', 'id': r['event_id'],
                        'date': str(r['start_time'])[:10]})
    return out


def find_candidates(conn, user_id, today, kid_names=(), horizon_days=HORIZON_DAYS):
    """Read-only. Open ask-word to-dos whose deadline day (today .. +90 days)
    is the day of one of the same family's events that the to-do is about
    (two distinctive shared words, or one plus the same source email), with a
    Gmail-shaped source email id. Several matching events, or a newer saved
    row with a different date, are flagged 'pre' so no email is read for
    them. Returns (candidates, counts)."""
    conn.row_factory = _row_factory(conn)
    kids = _kid_set(kid_names)
    cols = _columns(conn, 'action_items')
    where = ["user_id = ?", "deadline IS NOT NULL", "deadline != ''",
             "substr(deadline,1,10) BETWEEN ? AND ?"]
    if 'done' in cols:
        where.append("COALESCE(done,0) = 0")
    if 'dismissed_at' in cols:
        where.append("dismissed_at IS NULL")
    if 'hidden_at' in cols:
        where.append("hidden_at IS NULL")
    created_sel = 'created_at' if 'created_at' in cols else 'NULL AS created_at'
    last = today + _dt.timedelta(days=horizon_days)
    rows = conn.execute(
        f"SELECT item_id, task, deadline, source_email_id, {created_sel} "
        "FROM action_items WHERE " + ' AND '.join(where) + " ORDER BY deadline",
        (user_id, today.isoformat(), last.isoformat())).fetchall()

    counts = {'open_in_window': len(rows), 'no_ask_word': 0,
              'non_gmail_source': 0, 'no_matching_event': 0,
              'several_matching_events': 0, 'newer_row_disagrees': 0}
    asked = []
    for r in rows:
        if not has_ask_word(r['task']):
            counts['no_ask_word'] += 1
            continue
        if not is_gmail_id(r['source_email_id']):
            counts['non_gmail_source'] += 1
            continue
        asked.append(r)
    if not asked:
        return [], counts

    ecols = _columns(conn, 'pending_events')
    days = sorted({str(a['deadline'])[:10] for a in asked})
    ewhere = ["user_id = ?", "substr(start_time,1,10) IN (%s)" % ','.join('?' * len(days))]
    if 'dismissed_at' in ecols:
        ewhere.append("dismissed_at IS NULL")
    if 'hidden_at' in ecols:
        ewhere.append("hidden_at IS NULL")
    esrc = 'source_email_id' if 'source_email_id' in ecols else 'NULL AS source_email_id'
    events = conn.execute(
        f"SELECT event_id, title, start_time, {esrc} FROM pending_events WHERE "
        + ' AND '.join(ewhere), (user_id, *days)).fetchall()
    by_day = {}
    for e in events:
        by_day.setdefault(str(e['start_time'])[:10], []).append(e)

    # Everything the family has saved, for the "did it move since" check.
    ecreated = 'created_at' if 'created_at' in ecols else 'NULL AS created_at'
    other_events = conn.execute(
        f"SELECT event_id, title, start_time, {ecreated} FROM pending_events "
        "WHERE user_id = ?", (user_id,)).fetchall()
    other_items = conn.execute(
        f"SELECT item_id, task, deadline, {created_sel} FROM action_items "
        "WHERE user_id = ?", (user_id,)).fetchall()

    out = []
    for a in asked:
        day = str(a['deadline'])[:10]
        want = _tokens(a['task'], kids)
        matches = []
        for e in by_day.get(day, []):
            shared = want & _tokens(e['title'], kids)
            same_src = bool(e['source_email_id']) and (
                str(e['source_email_id']).strip() == str(a['source_email_id']).strip())
            if len(shared) >= 2 or (len(shared) >= 1 and same_src):
                matches.append(e)
        if not matches:
            counts['no_matching_event'] += 1
            continue
        cand = {'item_id': a['item_id'], 'task': a['task'],
                'deadline': a['deadline'],
                'source_email_id': str(a['source_email_id']).strip(),
                'event_id': matches[0]['event_id'],
                'event_title': matches[0]['title'],
                'event_date': day, 'pre': None, 'conflicts': []}
        if len(matches) > 1:
            counts['several_matching_events'] += 1
            cand['pre'] = ('ambiguous', 'several_matching_events')
        else:
            cand['conflicts'] = _newer_conflicts(
                a['task'], a['created_at'], day, cand['event_id'], a['item_id'],
                other_items, other_events, kids)
            if cand['conflicts']:
                counts['newer_row_disagrees'] += 1
        out.append(cand)
    return out, counts


def _row_factory(conn):
    import sqlite3
    return sqlite3.Row


# ---- the scan (read-only) ---------------------------------------------------

def new_run_id(now=None):
    now = now or _dt.datetime.utcnow()
    return now.strftime('%Y%m%d%H%M%S') + '-' + secrets.token_hex(3)


def _stamp(d):
    return d.strftime('%Y-%m-%dT%H:%M:%SZ')


def _save(store, run_id, state):
    store.set_json(REPORT_KEY.format(run_id=run_id), state)


def _sent_date_from(payload, tz):
    """Calendar day the email was sent, on the FAMILY's clock, from Gmail's
    own stamp."""
    raw = (payload or {}).get('internal_date') or ''
    try:
        stamp = _dt.datetime.strptime(raw, '%Y-%m-%dT%H:%M:%SZ').replace(
            tzinfo=_dt.timezone.utc)
    except ValueError:
        return None
    try:
        return stamp.astimezone(tz).date()
    except Exception:  # noqa: BLE001
        return stamp.date()


def _email_verdict(payload, status, user_id, user_email, gid):
    """(ok, failure_reason, skip_reason). A read that failed is a FAILURE of
    the audit; an email we must not judge (someone else's, the family's own,
    partial) is a plain skip."""
    if status != 200 or not isinstance(payload, dict) or not payload:
        code = payload.get('error') if isinstance(payload, dict) else ''
        return False, f'email_unreadable:{code or status}', None
    if str(payload.get('user_id') or user_id) != str(user_id) or \
            str(payload.get('gmail_id') or gid) != str(gid):
        return False, 'email_ownership_mismatch', None
    sender = str(payload.get('from') or '').lower()
    if user_email and user_email.lower() in sender:
        return True, None, 'own_message'
    if payload.get('body_truncated'):
        return True, None, 'incomplete_source:body_truncated'
    if payload.get('attachments'):
        return True, None, 'incomplete_source:has_attachments'
    return True, None, None


def run_cleanup(db, users, *, run_id, store, fetch_email, in_flight,
                now_fn=None, today_fn=None, max_reads=MAX_GMAIL_READS, log=print):
    """READ-ONLY scan: walk `users` one family at a time, one Gmail read at a
    time, and save a report of what each saved to-do's source email proves.
    Nothing is written to any customer table; `apply_report` does that, for
    one specific reviewed report.

    `fetch_email(db, user_id, user_email, gmail_id)` -> (payload, status),
    the light reader. `in_flight(db)` -> (count|None, error). `today_fn(tz)`
    -> the family's calendar day. Everything injected so tests need neither
    Gmail nor a database of digests. Logs carry counts and ids only."""
    now_fn = now_fn or _dt.datetime.utcnow
    today_fn = today_fn or today_in
    started = now_fn()
    state = {'run_id': run_id, 'status': 'running', 'execute': False,
             'started_at': _stamp(started), 'finished_at': None,
             'expires_at': _stamp(started + _dt.timedelta(days=REPORT_TTL_DAYS)),
             'reads': 0, 'users_total': len(users), 'users_done': 0,
             'families_checked': 0, 'families_failed': 0,
             'failed_families': [], 'counts': {}, 'candidate_counts': {},
             'rows': [], 'stopped_reason': ''}
    _save(store, run_id, state)
    email_cache = {}   # (user_id, gmail_id) -> (payload, status)

    def stop(reason):
        state['status'] = reason
        state['stopped_reason'] = reason
        state['finished_at'] = _stamp(now_fn())
        _save(store, run_id, state)
        log(f'[todo-deadline-cleanup] run={run_id} stopped={reason} '
            f'reads={state["reads"]} rows={len(state["rows"])}')
        return state

    def gate():
        """Reason to stop before a Gmail read, or ''."""
        if not quiet_window_ok(now_fn()):
            return 'outside_quiet_window'
        n, err = in_flight(db)
        if err or n is None or n > 0:
            return 'paused_for_letters'
        if state['reads'] >= max_reads:
            return 'read_cap_reached'
        return ''

    def tally(decision):
        state['counts'][decision] = state['counts'].get(decision, 0) + 1

    for user in users:
        user_id, user_email = user['id'], user.get('email') or ''
        tz_name, tz = family_tz(user)
        today = today_fn(tz_name)
        failures = set()
        try:
            with db._connection() as conn:
                kids = [c.get('name') for c in db.get_user_children(user_id)]
                cands, ccounts = find_candidates(conn, user_id, today, kids)
        except Exception as e:  # noqa: BLE001 - one family never stops the run
            log(f'[todo-deadline-cleanup] run={run_id} user={user_id} '
                f'candidates_failed={type(e).__name__}')
            state['failed_families'].append(
                {'user_id': user_id, 'user_email': user_email,
                 'reasons': [f'candidates_failed:{type(e).__name__}']})
            state['families_failed'] += 1
            state['users_done'] += 1
            _save(store, run_id, state)
            continue
        for k, v in ccounts.items():
            state['candidate_counts'][k] = state['candidate_counts'].get(k, 0) + v

        for c in cands:
            gid = c['source_email_id']
            row = {'user_email': user_email, 'user_id': user_id, 'tz': tz_name,
                   'item_id': c['item_id'], 'task': c['task'],
                   'old_deadline': c['deadline'], 'event_title': c['event_title'],
                   'event_date': c['event_date'], 'gmail_id': gid,
                   'new_deadline': None, 'quote': ''}
            if c['pre']:
                row.update(decision=c['pre'][0], reason=c['pre'][1])
            else:
                key = (user_id, gid)
                if key not in email_cache:
                    reason = gate()
                    if reason:
                        return stop(reason)
                    try:
                        email_cache[key] = fetch_email(db, user_id, user_email, gid)
                    except Exception as e:  # noqa: BLE001
                        email_cache[key] = (
                            {'error': f'fetch_raised:{type(e).__name__}'}, 502)
                    state['reads'] += 1
                payload, status = email_cache[key]
                ok, failure, skip = _email_verdict(payload, status, user_id,
                                                   user_email, gid)
                sent = _sent_date_from(payload, tz) if ok else None
                if not ok:
                    failures.add(failure)
                    row.update(decision='skip', reason=failure)
                elif skip:
                    row.update(decision='incomplete_source'
                               if skip.startswith('incomplete') else 'skip',
                               reason=skip)
                elif sent is None:
                    failures.add('email_unreadable:no_sent_date')
                    row.update(decision='skip', reason='email_unreadable:no_sent_date')
                else:
                    d = decide(c['task'], c['deadline'], c['event_date'],
                               payload.get('body') or '', sent,
                               event_title=c['event_title'], kid_names=kids)
                    row.update(decision=d['action'], reason=d.get('reason', ''),
                               quote=d.get('quote', ''))
                    if d['action'] == 'correct':
                        new_day = _to_date(d['new'])
                        if new_day < today:
                            # The open-task list drops past deadlines, so
                            # writing this would make an unfinished to-do
                            # disappear. A person decides.
                            row.update(decision='correct_but_past',
                                       reason='proven_deadline_already_passed',
                                       proposed_deadline=d['new'])
                        elif c['conflicts']:
                            row.update(decision='needs_review',
                                       reason='newer_saved_row_disagrees',
                                       proposed_deadline=d['new'],
                                       conflicts=c['conflicts'])
                        else:
                            row['new_deadline'] = d['new']
            tally(row['decision'])
            state['rows'].append(row)
            if len(state['rows']) % 10 == 0:
                _save(store, run_id, state)
        if failures:
            state['failed_families'].append(
                {'user_id': user_id, 'user_email': user_email,
                 'reasons': sorted(failures)})
            state['families_failed'] += 1
        else:
            state['families_checked'] += 1
        state['users_done'] += 1
        _save(store, run_id, state)
        log(f'[todo-deadline-cleanup] run={run_id} user={user_id} '
            f'candidates={len(cands)} reads={state["reads"]} failed={bool(failures)}')

    state['status'] = 'incomplete' if state['failed_families'] else 'done'
    state['finished_at'] = _stamp(now_fn())
    _save(store, run_id, state)
    log(f'[todo-deadline-cleanup] run={run_id} {state["status"]} '
        f'reads={state["reads"]} families_checked={state["families_checked"]} '
        f'families_failed={state["families_failed"]} counts={state["counts"]}')
    return state


# ---- report access ------------------------------------------------------------

def report_expired(report, now):
    exp = (report or {}).get('expires_at') or ''
    try:
        return now >= _dt.datetime.strptime(exp, '%Y-%m-%dT%H:%M:%SZ')
    except ValueError:
        return True   # no readable expiry: treat as expired


def report_for_view(store, run_id, now):
    """The saved report, with the family's quoted sentences blanked (and the
    blanking saved) once it has passed its deletion time."""
    report = store.get_json(REPORT_KEY.format(run_id=run_id), None)
    if report is None:
        return None
    if report_expired(report, now) and not report.get('expired'):
        for r in report.get('rows') or []:
            r['quote'] = ''
        report['expired'] = True
        store.set_json(REPORT_KEY.format(run_id=run_id), report)
    elif report_expired(report, now):
        for r in report.get('rows') or []:
            r['quote'] = ''
    return report


# ---- apply / undo: one compare-and-set UPDATE per row -------------------------

_GUARD = ("COALESCE(done,0) = 0 AND dismissed_at IS NULL AND hidden_at IS NULL")


def _cas_deadline(db, user_id, item_id, expect, new):
    """Move `deadline` from `expect` to `new` only if the row is still exactly
    that, unfinished, not dismissed and not hidden, all in ONE statement, so a
    parent's edit that lands first is never overwritten. True only when
    exactly one row changed."""
    with db._connection() as conn:
        cur = conn.execute(
            "UPDATE action_items SET deadline = ? "
            "WHERE user_id = ? AND item_id = ? AND deadline = ? AND " + _GUARD,
            (new, user_id, item_id, expect))
        return cur.rowcount == 1


def _write_gate(db, now_fn, in_flight):
    if not quiet_window_ok(now_fn()):
        return 'outside_quiet_window'
    n, err = in_flight(db)
    if err or n is None or n > 0:
        return 'paused_for_letters'
    return ''


def _log_intent(store, run_id, entry):
    key = UNDO_KEY.format(run_id=run_id)
    log_ = [e for e in (store.get_json(key, []) or [])
            if not (e['user_id'] == entry['user_id'] and e['item_id'] == entry['item_id'])]
    log_.append(entry)
    store.set_json(key, log_)


def _drop_intent(store, run_id, user_id, item_id):
    key = UNDO_KEY.format(run_id=run_id)
    store.set_json(key, [e for e in (store.get_json(key, []) or [])
                         if not (e['user_id'] == user_id and e['item_id'] == item_id)])


def _apply(db, store, run_id, user_id, row):
    """Write one reviewed correction. The undo entry is logged as an intent
    first, then ONE compare-and-set UPDATE decides; the entry stays only if
    exactly that row changed. True / 'changed_since_read'."""
    entry = {'user_id': user_id, 'item_id': row['item_id'],
             'old': row['old_deadline'], 'new': row['new_deadline']}
    _log_intent(store, run_id, entry)
    if _cas_deadline(db, user_id, row['item_id'], row['old_deadline'],
                     row['new_deadline']):
        return True
    _drop_intent(store, run_id, user_id, row['item_id'])
    return 'changed_since_read'


def apply_report(db, store, run_id, *, in_flight, now_fn=None, today_fn=None,
                 log=print):
    """Apply ONE previously reviewed dry-run report: only its 'correct' rows,
    never a fresh scan. Needs the report to be complete ('done') and not
    expired; every write waits for the quiet window and no letter in flight,
    and re-checks that the new day is still today-or-later for the family."""
    now_fn = now_fn or _dt.datetime.utcnow
    today_fn = today_fn or today_in
    report = store.get_json(REPORT_KEY.format(run_id=run_id), None)
    if report is None:
        return {'error': 'no such run'}
    if report_expired(report, now_fn()):
        return {'error': 'report_expired'}
    if report.get('status') != 'done':
        return {'error': f'report_not_complete:{report.get("status")}'}
    out = {'run_id': run_id, 'applied': 0, 'skipped': 0, 'stopped': '', 'rows': []}
    for r in report.get('rows') or []:
        if r.get('decision') != 'correct' or not r.get('new_deadline'):
            continue
        res = {'item_id': r['item_id'], 'user_id': r['user_id']}
        if r.get('applied') is True:
            res['result'] = 'already_applied'
            out['skipped'] += 1
        else:
            reason = _write_gate(db, now_fn, in_flight)
            if reason:
                out['stopped'] = reason
                break
            new_day = _to_date(r['new_deadline'])
            if new_day is None or new_day < today_fn(r.get('tz')):
                res['result'] = 'now_past'
                out['skipped'] += 1
            else:
                result = _apply(db, store, run_id, r['user_id'], r)
                res['result'] = 'applied' if result is True else result
                if result is True:
                    r['applied'] = True
                    out['applied'] += 1
                else:
                    out['skipped'] += 1
        out['rows'].append(res)
    _save(store, run_id, report)
    log(f'[todo-deadline-cleanup] apply run={run_id} applied={out["applied"]} '
        f'skipped={out["skipped"]} stopped={out["stopped"] or "no"}')
    return out


def undo_run(db, store, run_id, execute, *, in_flight=None, now_fn=None,
             log=print):
    """Restore the old value for every row this run wrote, each by a
    compare-and-set that only fires if the deadline is still the value the run
    wrote (so a parent's later edit, done tap or dismissal wins). Executing
    needs the same quiet window and no-letters-in-flight gate as apply."""
    entries = store.get_json(UNDO_KEY.format(run_id=run_id), None)
    if entries is None:
        return {'error': 'no undo log for that run'}
    now_fn = now_fn or _dt.datetime.utcnow
    if execute and in_flight is None:
        return {'error': 'gate_missing'}
    out = {'run_id': run_id, 'execute': bool(execute), 'entries': len(entries),
           'restored': 0, 'skipped': 0, 'stopped': '', 'rows': []}
    for e in entries:
        row = {'item_id': e['item_id'], 'user_id': e['user_id'],
               'restore_to': e['old']}
        if not execute:
            cur = _current_deadline(db, e['user_id'], e['item_id'])
            row['current'] = cur
            row['result'] = ('would_restore' if cur == e['new']
                             else 'skipped_changed_since')
            if cur != e['new']:
                out['skipped'] += 1
        else:
            reason = _write_gate(db, now_fn, in_flight)
            if reason:
                out['stopped'] = reason
                break
            if _cas_deadline(db, e['user_id'], e['item_id'], e['new'], e['old']):
                row['result'] = 'restored'
                out['restored'] += 1
            else:
                row['result'] = 'skipped_changed_since'
                out['skipped'] += 1
        out['rows'].append(row)
    log(f'[todo-deadline-cleanup] undo run={run_id} execute={bool(execute)} '
        f'restored={out["restored"]} skipped={out["skipped"]} '
        f'stopped={out["stopped"] or "no"}')
    return out


def _current_deadline(db, user_id, item_id):
    with db._connection() as conn:
        r = conn.execute(
            "SELECT deadline FROM action_items WHERE item_id = ? AND user_id = ?",
            (item_id, user_id)).fetchone()
    return None if r is None else r[0]
