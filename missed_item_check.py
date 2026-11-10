"""A second pass before every send: what do the emails state that the
letter does not?

Founder, 2026-11-10: the bar is "zero missed important dates or reminders;
wording can be imperfect, nothing important can be left out."

Every pre-send reader we have looks only at rows that are ALREADY in the
letter, beside the emails those rows cite. The nightly grader is told to
ignore omissions (its sources are only the emails the letter links to). So
an email that produced no row is never shown to any second reader, and a
missed deadline is invisible both before and after the send.
`first_letter_read.second_read` looks for MISSING items, but only on a
family's first two letters. This is that omission check for every ordinary
letter, narrowed to important, dated, near-term items (today through
HORIZON_DAYS).

It WATCHES by default: it records what it would have added and changes
nothing, because every earlier acting check in this repo (the date check on
2026-09-30, the date second read on 2026-10-17) made letters worse before it
was measured. `MISSED_ITEM_CHECK=act` is the only value that adds rows; a
stray "1" or "true" means watch. Code, not the model, decides what counts as
proven: the quote must be in the cited email, the date must be stated in
that quote, the date must be in the window, and the item must not already be
in the letter (hidden rows included) or handled by the parent.

Fail-open everywhere: any failure leaves the letter exactly as it was.
SUNSET: flip to act for the fleet after two clean weeks of watch-only
examples in the morning note; delete the switch when acting is the default.
"""
import hashlib
import json
import os
import re
from datetime import date, datetime, timedelta

FLAG = 'MISSED_ITEM_CHECK'      # unset/unknown = shadow; 'act' = add proven rows; 0/false/no/off = off
KIND = 'missed_item_check'      # digest_quality_events kind
CALLER = 'missed_item_check'    # spend-log caller
CHANGER = 'missed_item_check'   # letter_change_alarm changer
HORIZON_DAYS = 21
MAX_EMAILS = 30
CHUNK = 15
MAX_CALLS = 2
BODY_CHARS = 6000
MAX_TOKENS = 3000
TIMEOUT_SECONDS = 90.0
MAX_PROVEN = 6      # more proven findings than this in one letter = reader not trusted that morning
MAX_ADD = 4
MAX_ITEMS_STORED = 6
ADDED_MARK = '_missed_item_added'

_WORD_OVERLAP = 0.6
_STOPWORDS = frozenset((
    'this', 'that', 'with', 'from', 'your', 'have', 'will', 'there', 'their',
    'about', 'please', 'school', 'class', 'event', 'reminder', 'update',
    'today', 'tomorrow', 'week', 'next', 'form', 'forms', 'day', 'sign',
    'send', 'bring', 'wear', 'date', 'time', 'info', 'information',
    'parents', 'families', 'students', 'student', 'kids', 'children',
))

_PROMPT = """You are the second reader of a family's DailyNest briefing.
Today is {today}. The LETTER below was written from the EMAILS below. Your
ONLY job: find an IMPORTANT, DATED kid item that these emails state and the
LETTER does not contain.

Important means a parent would be upset to have missed it: school closed,
early dismissal, late start, a schedule change or cancellation, a
conference, performance, game, practice change, field trip, picture day,
appointment, a party the child is invited to; or a deadline or ask with a
date: RSVP by, form or permission slip due, payment due, sign-up closes,
bring or wear something on a named day.

The date must be between {today} and {last_day}. Report nothing undated,
nothing already in the letter in other words (rows marked "hidden on
purpose" count as in the letter), nothing listed as handled by the parent,
no marketing, no adult-only or optional community events, no other family's
child, nothing that already happened. If nothing is missing, return an empty
list; that is the normal answer.

For each item give: kind ("event" or "action"), title (short, names the
school or program), date (YYYY-MM-DD), time ("" if none), child (a kid on
file, or ""), source_email_num, and source_quote: 5 to 25 words copied
EXACTLY from that email INCLUDING the words that state the date.

Answer with ONE JSON object and nothing else: {{"missing": [...]}}

KIDS ON FILE:
{kids}

--- LETTER ---
{letter}

--- ALREADY HANDLED BY THE PARENT (do not report) ---
{handled}

--- EMAILS ({n} total) ---
{emails}
"""


# ------------------------------------------------------------ switch

def scope():
    """'off', 'shadow' or 'act', read at call time. Only the exact word
    'act' acts: a stray '1' or 'true' must never start adding rows."""
    raw = (os.environ.get(FLAG, '') or '').strip().lower()
    if raw in ('0', 'false', 'no', 'off'):
        return 'off'
    if raw == 'act':
        return 'act'
    return 'shadow'


# ------------------------------------------------------------ helpers

def _parse_day(value):
    try:
        return datetime.strptime(str(value or '')[:10], '%Y-%m-%d').date()
    except ValueError:
        return None


def _kid_names(children):
    out = []
    for c in children or []:
        n = str((c or {}).get('name') or '').strip()
        if n:
            out.append(n)
    return out


def _words(text, kid_names_low):
    """Distinctive words of a title: lowercase alphanumerics of length 4+,
    minus filler and the words in `kid_names_low`. Callers pass the kids'
    names AND the words of their schools and programs there: a name proves
    nothing, and neither does the school when every row that day says it."""
    toks = re.findall(r'[a-z0-9]+', str(text or '').lower())
    return {t for t in toks
            if len(t) >= 4 and t not in _STOPWORDS and t not in kid_names_low}


def _title_words(title, skip_low):
    """A title's own words with the organisation set aside. Rows here are
    written "School: the thing", and a school is often named by initials
    that are not on file ("ECFS"), so the part before a colon and any
    ALL-CAPS token are dropped before comparing. Without this, "ECFS:
    Picture Day" and "ECFS book fair" share a word and one would hide the
    other."""
    text = str(title or '')
    head, sep, tail = text.partition(':')
    if sep and re.search(r'[A-Za-z]{3,}', tail):
        text = tail
    text = ' '.join(t for t in text.split()
                    if not re.fullmatch(r'[A-Z][A-Z0-9&.\-]{1,5}', t.strip('()[],.')))
    return _words(text, skip_low)


def _skip_words(children):
    """Kid names plus every word of their school, camp and activity names.
    Two rows on one day that share only the school's name are not the same
    thing ("ECFS: Picture Day" and "ECFS book fair")."""
    out = set()
    for c in children or []:
        c = c or {}
        for k in ('name', 'nickname', 'school', 'camp', 'activities'):
            out.update(re.findall(r'[a-z0-9]+', str(c.get(k) or '').lower()))
    return out


def _covers(probe_words, haystack):
    """At least 60% of the probe's distinctive words appear in the text."""
    if not probe_words:
        return False
    hay = set(re.findall(r'[a-z0-9]+', str(haystack or '').lower()))
    hit = sum(1 for w in probe_words if w in hay)
    return hit / float(len(probe_words)) >= _WORD_OVERLAP


def _is_ours(em):
    blob = ' '.join(str(em.get(k) or '') for k in ('sender', 'from')).lower()
    return 'dailynest.io' in blob


def _candidate_emails(emails, children):
    cands = [e for e in (emails or [])
             if isinstance(e, dict) and (e.get('body') or '').strip()
             and not _is_ours(e)]
    if not cands:
        return []
    import oneshot_digest as od
    kid_names = [n.lower() for n in _kid_names(children)]
    tokens = []
    for c in children or []:
        for k in ('school', 'camp'):
            v = str((c or {}).get(k) or '').strip().lower()
            if len(v) >= 3:
                tokens.append(v)
    try:
        scored = [(od._kid_relevance_score(e, kid_names, tokens), i, e)
                  for i, e in enumerate(cands)]
        keep = sorted(scored, key=lambda t: (-t[0], t[1]))[:MAX_EMAILS]
        keep.sort(key=lambda t: t[1])
        return [e for _, _, e in keep]
    except Exception:  # noqa: BLE001
        return cands[:MAX_EMAILS]


def _kid_lines(children):
    try:
        import first_letter_read as flr
        return flr.kid_lines(children)
    except Exception:  # noqa: BLE001
        return '- (none on file)'


def _letter_lines(parsed):
    """Every row the letter holds, hidden ones included but marked, so the
    reader does not report what the letter already decided to tuck away."""
    out = []
    for kind, key, title_key, date_key in (
            ('event', 'events', 'title', 'date'),
            ('action', 'action_items', 'task', 'deadline')):
        for row in parsed.get(key) or []:
            if not isinstance(row, dict):
                continue
            bits = [kind.upper(),
                    str(row.get(date_key) or '').strip()[:10] or 'undated']
            if row.get('time'):
                bits.append(str(row['time']))
            bits.append(str(row.get(title_key) or '').strip())
            if row.get('child'):
                bits.append(f"[{row['child']}]")
            if row.get('location'):
                bits.append(f"@ {row['location']}")
            if row.get('description'):
                bits.append(f"- {str(row['description']).strip()[:160]}")
            line = ' | '.join(bits)
            if row.get('_check_hidden'):
                line += ' (hidden on purpose)'
            out.append(line)
    return '\n'.join(out) or '(empty letter)'


def _handled_items(db, user_id):
    """(title, date) pairs the parent dismissed or marked done. Fail-open:
    any problem is an empty list."""
    out = []
    if db is None or user_id is None:
        return out
    try:
        fn = getattr(db, 'get_dismissed_items_detailed', None)
        if callable(fn):
            for r in fn(user_id, days=60) or []:
                t = str((r or {}).get('title') or '').strip()
                if t:
                    out.append((t, str((r or {}).get('item_date') or '')[:10]))
    except Exception as e:  # noqa: BLE001
        print(f'[missed-item-check] dismissed list unreadable: {e}')
    try:
        fn = getattr(db, 'get_done_actions', None)
        if callable(fn):
            for r in fn(user_id, limit=40) or []:
                t = str((r or {}).get('task') or (r or {}).get('title')
                        or '').strip()
                if t:
                    out.append((t, str((r or {}).get('deadline') or '')[:10]))
    except Exception as e:  # noqa: BLE001
        print(f'[missed-item-check] done list unreadable: {e}')
    return out[:80]


def _handled_lines(handled):
    lines = [f'- {t[:80]}' + (f' ({d})' if d else '') for t, d in handled[:40]]
    return '\n'.join(lines) or '(none)'


def _email_blocks(chunk):
    import oneshot_digest as od
    blocks = []
    for i, em in enumerate(chunk, 1):
        body = od.trim_body(
            em.get('body') or '',
            min(BODY_CHARS, od._writer_body_cap(em)),
            od._writer_attach_cap(em))
        blocks.append(
            f"--- EMAIL {i} ---\n"
            f"From: {em.get('sender') or em.get('from') or ''}\n"
            f"Date: {em.get('date') or ''}\n"
            f"Subject: {em.get('subject') or ''}\n"
            f"Body:\n{body}")
    return '\n\n'.join(blocks)


def _same_inputs_already_checked(db, user_id, today, ranked):
    """True when this family's same set of emails was already checked for
    this day. One app_state row per family (the key carries no date, so the
    table does not grow). `claim_app_state` is True when the stored value
    is absent or different, which is exactly "not checked yet". Any
    problem answers False: when unsure, check."""
    try:
        if db is None or user_id is None or not hasattr(db, 'claim_app_state'):
            return False
        ids = sorted(str(e.get('gmail_id') or e.get('id') or '') for e in ranked)
        digest = hashlib.sha1('|'.join(ids).encode('utf-8')).hexdigest()[:16]
        fresh = db.claim_app_state(f'missed_item_check:last:{user_id}',
                                   f'{today.isoformat()}:{digest}')
        return not fresh
    except Exception as e:  # noqa: BLE001
        print(f'[missed-item-check] repeat guard unreadable, checking: {e}')
        return False


def _plan(ranked, children):
    """The writer's own planner, so there is one size ladder. A plan that
    cannot be bounded returns None: never slice by count."""
    import oneshot_digest as od
    stamped = [dict(em, _writer_body_cap=BODY_CHARS) for em in ranked]
    try:
        stamped, bounds = od.plan_writer_chunks(
            stamped, CHUNK, max_chunks=MAX_CALLS, caller=CALLER,
            children=children)
        chunks = [stamped[a:b] for a, b in bounds if b > a]
        return chunks or None
    except Exception as e:  # noqa: BLE001
        print(f'[missed-item-check] chunk plan failed ({e})')
        return None


def _date_stated(quote, subject, claimed, anchor):
    """True when the claimed date is one the quote (or subject + quote)
    actually writes."""
    import date_reader
    for text in (quote, f'{subject or ""} {quote}'):
        try:
            for hit in date_reader.find_dates(text, anchor=anchor) or []:
                if str((hit or {}).get('date') or '')[:10] == claimed:
                    return True
            if str(date_reader.to_iso(text, anchor=anchor) or '')[:10] == claimed:
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _already_in_letter(parsed, kind, title, date_iso, kid_low):
    import oneshot_digest as od
    key = od._one_brain_twin_title(title)
    probe_words = _title_words(title, kid_low)
    try:
        from row_hygiene import are_duplicates
    except Exception:  # noqa: BLE001
        are_duplicates = None
    for rkind, rows_key, tk, dk in (
            ('event', 'events', 'title', 'date'),
            ('action', 'action_items', 'task', 'deadline')):
        for row in parsed.get(rows_key) or []:
            if not isinstance(row, dict):
                continue
            have = row.get(tk) or ''
            if od._one_brain_twin_title(have) == key:
                return True
            if rkind == kind and are_duplicates is not None:
                try:
                    probe = ({'title': title, 'date': date_iso}
                             if kind == 'event'
                             else {'task': title, 'deadline': date_iso})
                    # (ra, rb, kind): the row, then the probe, then the kind.
                    if are_duplicates(row, probe, kind):
                        return True
                except Exception:  # noqa: BLE001
                    pass
            if str(row.get(dk) or '')[:10] == date_iso:
                text = ' '.join(str(row.get(k) or '') for k in
                                (tk, 'description', 'location'))
                if _covers(probe_words, text):
                    return True
                # Same day and the row's own short title is mostly inside
                # the proposal's ("ECFS: Picture Day" vs "Fall picture day
                # at Fieldston"): the same thing in other words.
                # One shared word is enough only when the shorter title IS
                # one word; otherwise two rows that happen to share a word
                # on the same day would hide a real miss.
                row_words = _title_words(have, kid_low)
                shared = row_words & probe_words
                smaller = min(len(row_words), len(probe_words))
                if shared and (len(shared) >= 2 or smaller == 1) \
                        and len(shared) / float(smaller) >= 0.5:
                    return True
    return False


def _verify(item, chunk, parsed, handled, children, today, kid_low, kids_ok):
    """Returns (clean_item, None) or (None, reason)."""
    import oneshot_digest as od
    kind = 'event' if str(item.get('kind') or '').lower() == 'event' else 'action'
    title = str(item.get('title') or '').strip()
    if not title:
        return None, 'no title'
    try:
        num = int(item.get('source_email_num') or 0)
    except (TypeError, ValueError):
        num = 0
    if not (1 <= num <= len(chunk)):
        return None, 'no source email'
    em = chunk[num - 1]
    quote = str(item.get('source_quote') or '').strip()
    if not od._quote_verified(quote, [em.get('subject') or '',
                                      em.get('body') or '']):
        return None, 'quote not in the cited email'
    claimed = str(item.get('date') or '').strip()[:10]
    day = _parse_day(claimed)
    if day is None:
        return None, 'no date'
    if day < today:
        return None, 'already happened'
    if day > today + timedelta(days=HORIZON_DAYS):
        return None, 'too far out'
    anchor = None
    try:
        anchor = od._email_day(em)
    except Exception:  # noqa: BLE001
        anchor = None
    if not isinstance(anchor, date):
        anchor = today
    if not _date_stated(quote, em.get('subject') or '', claimed, anchor):
        return None, 'date not stated in the quote'
    if _already_in_letter(parsed, kind, title, claimed, kid_low):
        return None, 'already in the letter'
    probe_words = _title_words(title, kid_low)
    for h_title, _h_date in handled:
        if _covers(probe_words, h_title):
            return None, 'handled by the parent'
    child = str(item.get('child') or '').strip()
    if child and child.lower() not in kids_ok:
        child = ''
    urgent = day <= today + timedelta(days=1)
    return {
        'kind': kind, 'title': title, 'date': claimed,
        'time': str(item.get('time') or '').strip(), 'child': child,
        'quote': quote,
        'gmail_id': str(em.get('gmail_id') or em.get('id') or ''),
        'subject': str(em.get('subject') or ''),
        'sender': str(em.get('sender') or em.get('from') or ''),
        'num': num, 'urgent': urgent,
    }, None


# ------------------------------------------------------------ the run

def _record(db, user_id, user_email, summary, items_added):
    payload = {
        'mode': summary['mode'], 'emails': summary['emails'],
        'calls': summary['calls'], 'proposed': summary['proposed'],
        'proven_n': len(summary['proven']),
        'refused_n': len(summary['refused']),
        'added_n': len(summary['added']),
        'distrusted': summary['distrusted'], 'error': summary['error'],
        'items': [{
            'kind': it['kind'], 'title': it['title'][:80], 'date': it['date'],
            'urgent': bool(it['urgent']), 'quote': it['quote'][:160],
            'gmail_id': it['gmail_id'], 'subject': it['subject'][:120],
            'added': it['title'] in items_added,
        } for it in summary['proven'][:MAX_ITEMS_STORED]],
    }
    try:
        if db is not None and hasattr(db, 'log_quality_event'):
            db.log_quality_event(
                user_id=user_id, user_email=user_email, kind=KIND,
                detail=json.dumps(payload, sort_keys=True),
                severity='warn' if summary['proven'] else 'info')
    except Exception as e:  # noqa: BLE001
        print(f'[missed-item-check] record skipped (non-fatal): {e}')
    line = (f"[missed-item-check] user={user_email or user_id} "
            f"mode={summary['mode']} emails={summary['emails']} "
            f"calls={summary['calls']} proposed={summary['proposed']} "
            f"proven={len(summary['proven'])} "
            f"refused={len(summary['refused'])} "
            f"added={len(summary['added'])} "
            f"urgent={sum(1 for i in summary['proven'] if i['urgent'])}")
    if summary['error']:
        line += f" error={summary['error']}"
    print(line)


def _append_rows(parsed, items):
    added = []
    for it in items:
        row = {
            'child': it['child'], 'time': it['time'], 'location': '',
            'description': '', 'source_email_num': it['num'],
            'source_subject': it['subject'], 'source_sender': it['sender'],
            'gmail_id': it['gmail_id'], 'source_email_id': it['gmail_id'],
            'source_quote': it['quote'],
            ADDED_MARK: True, '_origin': 'missed_item_check',
        }
        if it['kind'] == 'event':
            row['title'] = it['title']
            row['date'] = it['date']
            parsed.setdefault('events', []).append(row)
        else:
            row['task'] = it['title']
            row['deadline'] = it['date']
            parsed.setdefault('action_items', []).append(row)
        added.append(it['title'])
    return added


def check_letter(db, parsed, emails, children, today_iso, *, user_id=None,
                 user_email='', client=None, model=None, mode=None):
    """Ask what the emails state that the letter does not. Never raises;
    in shadow mode never touches `parsed`."""
    mode = mode or scope()
    summary = {'mode': mode, 'emails': 0, 'calls': 0, 'proposed': 0,
               'proven': [], 'refused': [], 'added': [],
               'distrusted': False, 'error': None}
    if mode == 'off' or not isinstance(parsed, dict):
        return summary
    try:
        today = _parse_day(today_iso) or date.today()
        ranked = _candidate_emails(emails, children)
        summary['emails'] = len(ranked)
        if not ranked:
            _record(db, user_id, user_email, summary, set())
            return summary
        if mode == 'shadow' and _same_inputs_already_checked(
                db, user_id, today, ranked):
            # A letter is often built more than once a day (an early build,
            # then the slot, then a retry). Watching the same emails twice
            # buys nothing and costs a model call. Acting mode never skips:
            # every build starts again from the writer's rows.
            summary['skipped'] = 'same emails already checked today'
            print(f"[missed-item-check] user={user_email or user_id} "
                  f"mode=shadow skipped: same emails already checked today")
            return summary
        chunks = _plan(ranked, children)
        if not chunks:
            summary['error'] = 'no bounded plan'
            _record(db, user_id, user_email, summary, set())
            return summary

        import oneshot_digest as od
        kid_low = {n.lower() for n in _kid_names(children)}
        skip_low = kid_low | _skip_words(children)
        handled = _handled_items(db, user_id)
        if client is None:
            from llm_client import make_check_client
            client = make_check_client(timeout=TIMEOUT_SECONDS)
        model = model or od.check_model_name()
        last_day = (today + timedelta(days=HORIZON_DAYS)).isoformat()
        seen = set()

        for chunk in chunks[:MAX_CALLS]:
            prompt = _PROMPT.format(
                today=today.isoformat(), last_day=last_day,
                kids=_kid_lines(children), letter=_letter_lines(parsed),
                handled=_handled_lines(handled), n=len(chunk),
                emails=_email_blocks(chunk))
            try:
                resp = od._messages_create(
                    client, **od._oneshot_create_kwargs(
                        model, prompt, max_tokens=MAX_TOKENS))
                summary['calls'] += 1
                od._log_oneshot_call(resp, CALLER, model, user_id)
                data = od._extract_json(od._response_text(resp))
            except Exception as e:  # noqa: BLE001
                summary['error'] = str(e)[:200] or 'call failed'
                try:
                    od.record_check_outage(od.plain_check_error(e))
                except Exception:  # noqa: BLE001
                    pass
                break
            missing = data.get('missing') if isinstance(data, dict) else None
            if not isinstance(missing, list):
                # An unreadable answer is not a clean result.
                summary['error'] = 'unreadable answer'
                break
            for raw in missing:
                if not isinstance(raw, dict):
                    continue
                summary['proposed'] += 1
                clean, why = _verify(raw, chunk, parsed, handled, children,
                                     today, skip_low, kid_low)
                if clean is None:
                    summary['refused'].append({
                        'title': str(raw.get('title') or '')[:80], 'why': why})
                    continue
                key = (clean['title'].lower(), clean['date'])
                if key in seen:
                    continue
                seen.add(key)
                summary['proven'].append(clean)

        if len(summary['proven']) > MAX_PROVEN:
            # A reader finding this much is not trusted this morning.
            summary['distrusted'] = True

        if mode == 'act' and summary['proven'] and not summary['distrusted']:
            pick = sorted(summary['proven'], key=lambda i: i['date'])[:MAX_ADD]
            summary['added'] = _append_rows(parsed, pick)
            try:
                new = od.finalize_one_brain_letter(
                    parsed, children, today_iso=today_iso)
                if isinstance(new, dict) and new is not parsed:
                    parsed.clear()
                    parsed.update(new)
            except Exception as e:  # noqa: BLE001
                print(f'[missed-item-check] re-finalize skipped: {e}')
            try:
                import letter_change_alarm
                letter_change_alarm.record(
                    db, user_id, user_email, CHANGER, 'act',
                    # 'fill_date' is the alarm's "filled in" bucket; any
                    # other reason with a date would be counted as a date
                    # that MOVED, which this is not.
                    [(i['kind'], i['title'], None, i['date'],
                      'fill_date: added, the emails state it and the '
                      'letter did not', '')
                     for i in pick], live=True)
            except Exception as e:  # noqa: BLE001
                print(f'[missed-item-check] alarm record skipped: {e}')
        _record(db, user_id, user_email, summary, set(summary['added']))
    except Exception as e:  # noqa: BLE001
        summary['error'] = (summary['error'] or str(e))[:200]
        print(f'[missed-item-check] failed open, letter unchanged: {e}')
        try:
            _record(db, user_id, user_email, summary, set())
        except Exception:  # noqa: BLE001
            pass
    return summary


# ------------------------------------------------------------ the report

def note_examples(db, day):
    """What the check found for the morning note. `day` is a date; builds
    can run the evening before in UTC, so both days are read."""
    empty = {'checked': 0, 'could_not_check': 0, 'items': []}
    try:
        days = [(day - timedelta(days=1)).isoformat(), day.isoformat()]
        rows = db.get_quality_events_for_days(days, [KIND]) or []
        checked = bad = 0
        items, seen = [], set()
        for row in rows:
            try:
                d = json.loads(row.get('detail') or '{}')
            except (TypeError, ValueError):
                continue
            if not isinstance(d, dict):
                continue
            if d.get('error'):
                bad += 1
                continue
            checked += 1
            email = str(row.get('user_email') or '')
            for it in d.get('items') or []:
                key = (email.lower(), str(it.get('title') or '').lower(),
                       str(it.get('date') or ''))
                if key in seen:
                    continue
                seen.add(key)
                items.append({
                    'email': email, 'user_id': row.get('user_id'),
                    'title': it.get('title'), 'date': it.get('date'),
                    'urgent': bool(it.get('urgent')),
                    'quote': it.get('quote'), 'gmail_id': it.get('gmail_id'),
                    'subject': it.get('subject'), 'mode': d.get('mode'),
                    'added': bool(it.get('added')),
                })
        items.sort(key=lambda i: (not i['urgent'], str(i['date'] or '')))
        return {'checked': checked, 'could_not_check': bad, 'items': items}
    except Exception as e:  # noqa: BLE001
        print(f'[missed-item-check] note_examples failed: {e}')
        return empty
