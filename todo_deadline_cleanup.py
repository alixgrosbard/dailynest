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

The route lives in web_server.py (`/admin/todo-deadline-cleanup`). Customer
email text (the proving quote) is kept in the report but never logged.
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
""".split())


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

def decide(task, current_deadline, event_date, email_text, sent_date):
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

    days = {}   # date -> first quoting sentence
    for sentence in split_sentences(body):
        if not has_ask_word(sentence):
            continue
        if task_groups and not (task_groups & ask_groups(sentence)):
            continue
        for day, _cue in deadline_days_in_sentence(sentence, sent):
            days.setdefault(day, sentence)

    if not days:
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


def with_clock(old_deadline, new_day):
    """Write `new_day` keeping the old value's clock part ('... 23:59')."""
    old = str(old_deadline or '')
    m = re.match(r'^\d{4}-\d{2}-\d{2}([ T].*)$', old)
    return f'{new_day}{m.group(1)}' if m else new_day


# ---- gates -----------------------------------------------------------------

def quiet_window_ok(now_utc):
    """True inside 02:00-07:00 UTC, never inside 07:15-07:50."""
    mins = now_utc.hour * 60 + now_utc.minute
    if BACKUP_START_MIN <= mins < BACKUP_END_MIN:
        return False
    return QUIET_START_MIN <= mins < QUIET_END_MIN


def is_gmail_id(source_email_id):
    return bool(GMAIL_ID_RE.match(str(source_email_id or '').strip()))


# ---- candidates ------------------------------------------------------------

def _tokens(text, kid_names):
    out = set()
    for w in re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", text or ''):
        w = re.sub(r"'s$", '', w.lower())
        if len(w) >= 4 and w not in STOPWORDS and w not in kid_names:
            out.add(w)
    return out


def shares_distinctive_word(task, title, kid_names):
    return bool(_tokens(task, kid_names) & _tokens(title, kid_names))


def _columns(conn, table):
    # Portable (SQLite and Postgres): read the column names off an empty select.
    cur = conn.execute(f'SELECT * FROM {table} LIMIT 0')
    return {d[0] for d in (cur.description or ())}


def find_candidates(conn, user_id, today, kid_names=(), horizon_days=HORIZON_DAYS):
    """Read-only. Open ask-word to-dos whose deadline day (today .. +90 days)
    is the day of one of the same family's events that the to-do is about,
    with a Gmail-shaped source email id. Returns (candidates, counts)."""
    conn.row_factory = _row_factory(conn)
    kids = {str(k).strip().lower().split()[0] for k in (kid_names or ())
            if str(k).strip()}
    cols = _columns(conn, 'action_items')
    where = ["user_id = ?", "deadline IS NOT NULL", "deadline != ''",
             "substr(deadline,1,10) BETWEEN ? AND ?"]
    if 'done' in cols:
        where.append("COALESCE(done,0) = 0")
    if 'dismissed_at' in cols:
        where.append("dismissed_at IS NULL")
    if 'hidden_at' in cols:
        where.append("hidden_at IS NULL")
    last = today + _dt.timedelta(days=horizon_days)
    rows = conn.execute(
        "SELECT item_id, task, deadline, source_email_id FROM action_items "
        "WHERE " + ' AND '.join(where) + " ORDER BY deadline",
        (user_id, today.isoformat(), last.isoformat())).fetchall()

    counts = {'open_in_window': len(rows), 'no_ask_word': 0,
              'non_gmail_source': 0, 'no_matching_event': 0}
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
    ewhere = ["user_id = ?", "substr(start_time,1,10) IN (%s)" %
              ','.join('?' * len({str(a['deadline'])[:10] for a in asked}))]
    if 'dismissed_at' in ecols:
        ewhere.append("dismissed_at IS NULL")
    if 'hidden_at' in ecols:
        ewhere.append("hidden_at IS NULL")
    days = sorted({str(a['deadline'])[:10] for a in asked})
    events = conn.execute(
        "SELECT event_id, title, start_time FROM pending_events WHERE "
        + ' AND '.join(ewhere), (user_id, *days)).fetchall()
    by_day = {}
    for e in events:
        by_day.setdefault(str(e['start_time'])[:10], []).append(e)

    out = []
    for a in asked:
        day = str(a['deadline'])[:10]
        match = next((e for e in by_day.get(day, [])
                      if shares_distinctive_word(a['task'], e['title'], kids)),
                     None)
        if not match:
            counts['no_matching_event'] += 1
            continue
        out.append({'item_id': a['item_id'], 'task': a['task'],
                    'deadline': a['deadline'],
                    'source_email_id': str(a['source_email_id']).strip(),
                    'event_id': match['event_id'],
                    'event_title': match['title'],
                    'event_date': day})
    return out, counts


def _row_factory(conn):
    import sqlite3
    return sqlite3.Row


# ---- the runner ------------------------------------------------------------

def new_run_id(now=None):
    now = now or _dt.datetime.utcnow()
    return now.strftime('%Y%m%d%H%M%S') + '-' + secrets.token_hex(3)


def _save(store, run_id, state):
    store.set_json(REPORT_KEY.format(run_id=run_id), state)


def _sent_date_from(payload):
    """Local (ET) calendar day the email was sent, from Gmail's own clock."""
    raw = (payload or {}).get('internal_date') or ''
    try:
        stamp = _dt.datetime.strptime(raw, '%Y-%m-%dT%H:%M:%SZ').replace(
            tzinfo=_dt.timezone.utc)
    except ValueError:
        return None
    try:
        from zoneinfo import ZoneInfo
        return stamp.astimezone(ZoneInfo('America/New_York')).date()
    except Exception:
        return stamp.date()


def run_cleanup(db, users, *, run_id, execute, store, fetch_email,
                in_flight, now_fn=None, today_fn=None,
                max_reads=MAX_GMAIL_READS, log=print):
    """Walk `users` one family at a time, one Gmail read at a time.

    `fetch_email(db, user_id, user_email, gmail_id)` -> (payload, status),
    the light reader. `in_flight(db)` -> (count|None, error). Both and the
    clocks are injected so tests need neither Gmail nor a database of digests.
    Progress and the full report are saved under the run's app_state key.
    Logs carry counts and ids only, never email text."""
    now_fn = now_fn or _dt.datetime.utcnow
    today_fn = today_fn or _today_et
    state = {'run_id': run_id, 'status': 'running', 'execute': bool(execute),
             'started_at': now_fn().strftime('%Y-%m-%dT%H:%M:%SZ'),
             'finished_at': None, 'reads': 0, 'users_total': len(users),
             'users_done': 0, 'counts': {}, 'candidate_counts': {},
             'rows': [], 'stopped_reason': ''}
    _save(store, run_id, state)
    email_cache = {}   # gmail_id -> (payload, status): one read per email

    def stop(reason):
        state['status'] = reason
        state['stopped_reason'] = reason
        state['finished_at'] = now_fn().strftime('%Y-%m-%dT%H:%M:%SZ')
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

    today = today_fn()
    for user in users:
        user_id, user_email = user['id'], user.get('email') or ''
        try:
            with db._connection() as conn:
                kids = [c.get('name') for c in db.get_user_children(user_id)]
                cands, ccounts = find_candidates(conn, user_id, today, kids)
        except Exception as e:  # noqa: BLE001 - one family never stops the run
            log(f'[todo-deadline-cleanup] run={run_id} user={user_id} '
                f'candidates_failed={type(e).__name__}')
            state['users_done'] += 1
            continue
        for k, v in ccounts.items():
            state['candidate_counts'][k] = state['candidate_counts'].get(k, 0) + v

        for c in cands:
            gid = c['source_email_id']
            if gid not in email_cache:
                reason = gate()
                if reason:
                    return stop(reason)
                payload, status = fetch_email(db, user_id, user_email, gid)
                state['reads'] += 1
                email_cache[gid] = (payload, status)
            payload, status = email_cache[gid]
            row = {'user_email': user_email, 'user_id': user_id,
                   'item_id': c['item_id'], 'task': c['task'],
                   'old_deadline': c['deadline'], 'event_title': c['event_title'],
                   'event_date': c['event_date'], 'gmail_id': gid}
            sent = _sent_date_from(payload) if status == 200 else None
            if status != 200 or not payload or sent is None:
                code = (payload or {}).get('error') if isinstance(payload, dict) else ''
                row.update(decision='skip',
                           reason=f'email_unreadable:{code or status}',
                           new_deadline=None, quote='')
            else:
                d = decide(c['task'], c['deadline'], c['event_date'],
                           payload.get('body') or '', sent)
                row.update(decision=d['action'], reason=d.get('reason', ''),
                           new_deadline=None, quote=d.get('quote', ''))
                if d['action'] == 'correct':
                    row['new_deadline'] = with_clock(c['deadline'], d['new'])
            tally(row['decision'])

            if row['decision'] == 'correct' and execute:
                row['applied'] = _apply(db, store, run_id, user_id, row)
                if row['applied'] is True:
                    tally('applied')
            state['rows'].append(row)
            if len(state['rows']) % 10 == 0:
                _save(store, run_id, state)
        state['users_done'] += 1
        _save(store, run_id, state)
        log(f'[todo-deadline-cleanup] run={run_id} user={user_id} '
            f'candidates={len(cands)} reads={state["reads"]}')

    state['status'] = 'done'
    state['finished_at'] = now_fn().strftime('%Y-%m-%dT%H:%M:%SZ')
    _save(store, run_id, state)
    log(f'[todo-deadline-cleanup] run={run_id} done reads={state["reads"]} '
        f'counts={state["counts"]}')
    return state


def _current_deadline(db, user_id, item_id):
    with db._connection() as conn:
        r = conn.execute(
            "SELECT deadline FROM action_items WHERE item_id = ? AND user_id = ?",
            (item_id, user_id)).fetchone()
    return None if r is None else r[0]


def _apply(db, store, run_id, user_id, row):
    """Write one correction: re-check the stored value still equals the old
    one, log the undo entry FIRST, then write through the one method the Fix
    It links use. True / False / 'changed_since_read'."""
    if _current_deadline(db, user_id, row['item_id']) != row['old_deadline']:
        return 'changed_since_read'
    key = UNDO_KEY.format(run_id=run_id)
    log_ = store.get_json(key, []) or []
    log_.append({'user_id': user_id, 'item_id': row['item_id'],
                 'old': row['old_deadline'], 'new': row['new_deadline']})
    store.set_json(key, log_)
    return bool(db.update_item_attribution_and_date(
        user_id, 'action', row['item_id'], new_date=row['new_deadline']))


def undo_run(db, store, run_id, execute):
    """Restore every old value from the run's undo log. Skips a row whose
    stored deadline is no longer the value this run wrote."""
    entries = store.get_json(UNDO_KEY.format(run_id=run_id), None)
    if entries is None:
        return {'error': 'no undo log for that run'}
    out = {'run_id': run_id, 'execute': bool(execute), 'entries': len(entries),
           'restored': 0, 'skipped': 0, 'rows': []}
    for e in entries:
        cur = _current_deadline(db, e['user_id'], e['item_id'])
        row = {'item_id': e['item_id'], 'user_id': e['user_id'],
               'current': cur, 'restore_to': e['old']}
        if cur != e['new']:
            row['result'] = 'skipped_changed_since'
            out['skipped'] += 1
        elif not execute:
            row['result'] = 'would_restore'
        else:
            ok = db.update_item_attribution_and_date(
                e['user_id'], 'action', e['item_id'], new_date=e['old'])
            row['result'] = 'restored' if ok else 'write_failed'
            if ok:
                out['restored'] += 1
        out['rows'].append(row)
    return out


def _today_et():
    try:
        from zoneinfo import ZoneInfo
        return _dt.datetime.now(ZoneInfo('America/New_York')).date()
    except Exception:
        return _dt.date.today()
