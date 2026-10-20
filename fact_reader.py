"""The independent second reader for the fact-copy shadow path.

Shadow only, like ``fact_copy``: nothing in a send path imports this
module, and it is off unless a caller passes a reader to
``fact_copy.build_letter`` (the shadow route with ``&reader=1``, the
offline script with ``--reader``, or a letter-facts case with canned
answers).

Why it exists (PR 689, review round 4): with a perfect writer the copier
is clean, but the writer was the only second reader, so a cancellation
the copier's forms miss, a reversal, or an error the writer and the copier
make the same way still printed. This reader is a model from ANOTHER
vendor than the writer (the letter checker's house, ``make_check_client``
/ ``deep_review_model``). It is shown only the email part the row was
copied from, with that part's own send date, and answers field by field,
quoting its evidence. Code checks every quote is in that part.

The rule:
- a copied day, last day, clock (with its zone), place or kid prints only
  when this reader read the same value; otherwise it is blank, the row
  stays;
- the reader never fills a fact the copier left blank;
- a status the two disagree on, or one the reader calls cancelled,
  postponed, moved, tentative or uncertain, prints as a neutral line
  ("check: may be cancelled"), never as "on" and never hidden;
- a reader that fails, or answers in a way code cannot check, agrees with
  nothing: every fact it should have read is blank and counted.
"""
from __future__ import annotations

import json
import re
from datetime import date
from typing import Callable, Dict, List, Optional

READER_VERSION = 2
READER_STATUSES = ('open', 'cancelled', 'postponed', 'moved', 'tentative', 'uncertain',
                   'done', 'no_action_needed')
NOTE = {
    'cancelled': 'check: may be cancelled',
    'uncertain': 'check: may be cancelled',
    'postponed': 'check: may have moved',
    'moved': 'check: may have moved',
    'tentative': 'check: day not final',
    'done': 'check: may already be done',
    'no_action_needed': 'check: may already be done',
}
NOT_ASKED_NOTE = 'check: may not be needed'
SECTION_MAX_CHARS = 60000
ITEMS_PER_CALL = 8
MAX_CALLS_PER_LETTER = 40
TIME_BUDGET_SECONDS = 300
MAX_TOKENS = 8000
_WEEKDAY_NUM = {'monday': 0, 'tuesday': 1, 'wednesday': 2, 'thursday': 3, 'friday': 4,
                'saturday': 5, 'sunday': 6}


def _norm(s) -> str:
    return re.sub(r'\s+', ' ', str(s or '')).strip().casefold()


def _place_key(s) -> str:
    s = re.sub(r'[^\w\s]', ' ', _norm(s))
    s = re.sub(r'^(?:the|at|in|on)\s+', '', re.sub(r'\s+', ' ', s).strip())
    return s


def section_for(src: dict, start: int):
    """``(lo, hi, sent_day)`` of the whole part of ``src`` holding
    ``start``: the email's own words, or a forwarded or quoted part with
    its own date. Never cut: a part longer than ``SECTION_MAX_CHARS`` is
    refused by ``apply`` (and counted), not read in part, because a closing
    correction is exactly what a cut drops."""
    text = src.get('text') or ''
    parts = list(src.get('sections') or [(0, src.get('sent'))])
    lo, sent, hi = 0, src.get('sent'), len(text)
    for i, (p, d) in enumerate(parts):
        if p <= start:
            lo, sent = p, d
            hi = parts[i + 1][0] if i + 1 < len(parts) else len(text)
    return lo, hi, sent


def _in_section(quote, section: str) -> bool:
    q = _norm(quote)
    return len(q) >= 3 and q in _norm(section)


# Each check below asks one question: do these words, which really are in
# the email, actually state this value? A quote that is in the email but
# says nothing about the value ("Coach" for a place, "a" for a day) is no
# evidence.

def _quote_states_date(quote: str, value: str, sent: Optional[date]) -> bool:
    try:
        want = date.fromisoformat(str(value)[:10])
    except ValueError:
        return False
    import date_reader
    if any(h.get('date') == want.isoformat()
           for h in date_reader.find_dates(quote, anchor=sent)):
        return True
    low = _norm(quote)
    if sent is None:
        return False
    if re.search(r'\btomorrow\b', low):
        return (want - sent).days == 1
    if re.search(r'\b(?:today|tonight)\b', low):
        return want == sent
    named = {n for w, n in _WEEKDAY_NUM.items() if re.search(r'\b' + w + r'\b', low)}
    return bool(named) and want.weekday() in named and 0 <= (want - sent).days <= 14


def _clock_parts(text: str):
    for m in re.finditer(r'\b(\d{1,2})(?::(\d{2}))?\s*(?:(a|p)\.?\s*m\b\.?)?', text, re.I):
        yield int(m.group(1)), int(m.group(2) or 0), (m.group(3) or '').lower()
    if re.search(r'\bnoon\b', text, re.I):
        yield 12, 0, 'p'


def _quote_states_clock(quote: str, value: str) -> bool:
    m = re.match(r'^\s*(\d{1,2}):(\d{2})\s*([AP])M', str(value or ''), re.I)
    if not m:
        return False
    h, mn, ap = int(m.group(1)), int(m.group(2)), m.group(3).lower()
    return any(qh == h and qm == mn and qap in ('', ap) for qh, qm, qap in _clock_parts(quote))


def _quote_states_kids(quote: str, kids: List[str]) -> bool:
    if all(re.search(r'(?<![\w-])' + re.escape(k) + r'(?![\w-])', quote) for k in kids):
        return True
    return bool(re.search(r'\b(?:grades?|graders?|kindergarten|pre-?k)\b', quote, re.I))


def verify(reply: dict, section: str, sent: Optional[date] = None) -> dict:
    """The reader's answer with every field whose quote is not in the
    section, or does not state that value, turned into ``None`` (unknown).
    A status that is unknown or unproven is ``None`` too: it makes no check
    line. "open" and an empty kid list need no quote: they say nothing is
    stated."""
    if not isinstance(reply, dict):
        return {'_unreadable': True}
    quotes = reply.get('quotes') if isinstance(reply.get('quotes'), dict) else {}
    out = {'_unreadable': False, '_dropped': []}

    def _q(*keys):
        for k in keys:
            if quotes.get(k) and _in_section(quotes.get(k), section):
                return str(quotes[k])
        return ''

    status = str(reply.get('status') or '').strip().lower()
    if status == 'open':
        out['status'] = 'open'
    elif status in READER_STATUSES and len(_norm(_q('status')).split()) >= 1 \
            and len(_norm(_q('status'))) >= 4:
        out['status'] = status
    else:
        out['status'] = None
        if status:
            out['_dropped'].append('status')

    def _field(name, ok):
        value = reply.get(name)
        if value in (None, ''):
            out[name] = None
            return
        if ok(str(value).strip()):
            out[name] = str(value).strip()
        else:
            out[name] = None
            out['_dropped'].append(name)

    _field('date', lambda v: _quote_states_date(_q('date'), v, sent))
    _field('end_date', lambda v: _quote_states_date(_q('end_date', 'date'), v, sent))
    _field('start_time', lambda v: _quote_states_clock(_q('start_time'), v))
    _field('end_time', lambda v: _quote_states_clock(_q('end_time'), v))
    _field('zone', lambda v: _norm(v) in _norm(_q('zone', 'start_time')))
    _field('place', lambda v: _place_key(v) and _place_key(v) in _place_key(_q('place')))
    _field('amount', lambda v: bool(re.findall(r'\$\s?\d', v)) and all(
        a.replace(' ', '') in _q('amount').replace(' ', '')
        for a in re.findall(r'\$\s?\d[\d,]*(?:\.\d{2})?', v)))
    kids = reply.get('kids')
    if kids is None:
        out['kids'] = None
    elif isinstance(kids, list) and not kids:
        out['kids'] = []
    elif isinstance(kids, list) and all(isinstance(k, str) for k in kids) \
            and _quote_states_kids(_q('kids'), [k.strip() for k in kids if k.strip()]):
        out['kids'] = [k.strip() for k in kids if k.strip()]
    else:
        out['_dropped'].append('kids')
        out['kids'] = None
    asked = reply.get('asked')
    out['asked'] = asked if isinstance(asked, bool) else None
    out['_status_quote'] = _q('status')
    return out


# A "done" closes only the same obligation: its proof must name the same
# action as the to-do ("We received your payment" closes "Pay for the
# trip"; "Your registration is confirmed" does not).
_OBLIGATION_STEMS = {
    'pay': ('pay', 'paid'), 'register': ('regist', 'enrol', 'signed up'),
    'enroll': ('enrol', 'regist'), 'sign': ('sign',), 'rsvp': ('rsvp', 'respon', 'repl'),
    'reply': ('repl', 'respon', 'rsvp'), 'return': ('return', 'receiv', 'turned in'),
    'submit': ('submit', 'receiv'), 'order': ('order', 'purchas'),
    'buy': ('buy', 'bought', 'purchas', 'order'), 'book': ('book', 'reserv'),
    'send': ('send', 'sent', 'receiv'), 'complete': ('complet', 'receiv', 'submit'),
    'bring': ('bring', 'brought'), 'donate': ('donat',), 'volunteer': ('volunt', 'signed up'),
}


def same_obligation(label: str, quote: str) -> bool:
    words = re.findall(r"[a-z]+", _norm(label))
    if not words:
        return False
    stems = _OBLIGATION_STEMS.get(words[0]) or (words[0][:4],)
    low = _norm(quote)
    return any(re.search(r'\b' + re.escape(st), low) for st in stems)


def _zone_key(z) -> str:
    z = _norm(z).replace(' time', '').replace('standard', '').replace('daylight', '').strip()
    return {'pacific': 'pt', 'pst': 'pt', 'pdt': 'pt', 'eastern': 'et', 'est': 'et',
            'edt': 'et', 'central': 'ct', 'cst': 'ct', 'cdt': 'ct', 'mountain': 'mt',
            'mst': 'mt', 'mdt': 'mt'}.get(z, z)


def _clock_and_zone(clock: str):
    m = re.match(r'^\s*(\d{1,2}:\d{2}\s*[AP]M)\s*(.*)$', str(clock or ''), re.I)
    if not m:
        return str(clock or ''), ''
    return m.group(1), m.group(2).strip()


def settle_status(row: dict, status: Optional[str], counts: dict) -> None:
    """The status rule, run on every row, with or without a reader.

    A copied change (cancelled, postponed, moved) or a copied done prints
    only when the reader read the same status. Anything else (the reader
    off, failed, unsure, or saying something different) keeps the row
    open, in the letter, with a neutral check line. A status the reader
    states on its own (cancelled, moved, not final) adds its check line to
    an open row. An unknown status adds nothing."""
    import fact_copy as fc
    kind = row.get('_fact_copy_kind')
    title_key = 'task' if kind == 'action' else 'title'
    copied = row.get('_fact_copy_state') or 'open'

    def _count(key):
        counts[key] = int(counts.get(key, 0)) + 1

    note = ''
    if copied in fc.STATUS_TITLE and status != copied:
        suffix = ': ' + fc.STATUS_TITLE[copied]
        if str(row.get(title_key) or '').endswith(suffix):
            row[title_key] = row[title_key][:-len(suffix)]
        row['_fact_copy_state'] = 'open'
        note = NOTE.get(status or '') if status in ('cancelled', 'uncertain', 'postponed', 'moved',
                                                    'tentative') else ''
        note = note or NOTE[copied if copied != 'cancelled' else 'cancelled']
        _count('status_not_confirmed')
    elif copied in ('done', 'no_action_needed') and status != copied:
        row['_fact_copy_state'] = 'open'
        note = NOTE['done']
        _count('done_not_confirmed')
    elif copied == 'open' and status in ('cancelled', 'uncertain', 'postponed', 'moved', 'tentative'):
        note = NOTE[status]
        _count(f'reader_status_{status}')
    if note:
        desc = str(row.get('description') or '')
        if note not in desc:
            row['description'] = (desc + '; ' if desc else '') + note
        row['_reader_note'] = note


def compare_row(row: dict, reading: dict, counts: dict) -> None:
    """Keep each copied fact only when the reading agrees, then settle the
    status. Mutates ``row``; never removes it."""
    import fact_copy as fc

    def _count(key):
        counts[key] = int(counts.get(key, 0)) + 1

    kind = row.get('_fact_copy_kind')
    dkey = 'deadline' if kind == 'action' else 'date'
    facts = row.get('_facts') or []
    row['_reader'] = {k: v for k, v in reading.items() if not k.startswith('_') or k == '_status_quote'}

    def _blank(field, why):
        _count(f'reader_blanked_{field}')
        row.setdefault('_blanked', []).append({'field': field, 'role': 'reader', 'reason': why})
        for f in facts:
            if f['field'] == field:
                f['blanked'] = True
                if field == 'amount':
                    desc = str(row.get('description') or '')
                    parts = [p for p in desc.split('; ') if p != f.get('value')]
                    row['description'] = '; '.join(parts)
        if field == 'date':
            row[dkey] = None if dkey == 'deadline' else ''
            row['end_date'] = ''
        elif field in ('time', 'location', 'child'):
            row[field] = ''

    def _agreed(field, value):
        for f in facts:
            if f['field'] == field and not f.get('blanked'):
                f['reader_agreed'] = True
                f['reader_value'] = value

    if reading.get('_unreadable'):
        for field in ('date', 'time', 'location', 'child', 'amount'):
            if any(f['field'] == field for f in facts):
                _blank(field, 'reader_unreadable')
        _count('reader_unreadable')
        settle_status(row, None, counts)
        return

    status = reading.get('status')
    if kind == 'action' and status in ('done', 'no_action_needed') and \
            not same_obligation(row.get('_label') or row.get('task') or '',
                                reading.get('_status_quote') or ''):
        status = None
        _count('reader_done_other_obligation')
    day = str(row.get(dkey) or '')[:10]
    if day:
        if status == 'tentative':
            _blank('date', 'reader_not_final')
        elif str(reading.get('date') or '')[:10] != day or \
                str(reading.get('end_date') or '')[:10] != str(row.get('end_date') or '')[:10]:
            _blank('date', 'reader_disagrees')
        else:
            _agreed('date', day)
    clock = str(row.get('time') or '')
    if clock:
        c_clock, c_zone = _clock_and_zone(clock)
        if not fc._same_clock(c_clock, reading.get('start_time') or ''):
            _blank('time', 'reader_disagrees')
        elif _zone_key(c_zone) != _zone_key(reading.get('zone') or ''):
            _blank('time', 'reader_zone_disagrees')
        else:
            _agreed('time', clock)
    place = str(row.get('location') or '')
    if place:
        if reading.get('place') and _place_key(reading['place']) == _place_key(place):
            _agreed('location', place)
        else:
            _blank('location', 'reader_disagrees')
    kid = str(row.get('child') or '')
    if kid and kid != 'Family':
        want = sorted(k.strip().casefold() for k in kid.split(',') if k.strip())
        got = reading.get('kids')
        if got is not None and sorted(k.casefold() for k in got) == want:
            _agreed('child', kid)
        else:
            _blank('child', 'reader_disagrees')
    for f in facts:
        if f['field'] == 'amount' and not f.get('blanked'):
            want = sorted(re.findall(r'\$\s?\d[\d,]*(?:\.\d{2})?', str(f.get('value') or '')))
            got = sorted(re.findall(r'\$\s?\d[\d,]*(?:\.\d{2})?', str(reading.get('amount') or '')))
            if want and want == got:
                _agreed('amount', f.get('value'))
            else:
                _blank('amount', 'reader_disagrees')
    settle_status(row, status, counts)
    if kind == 'action' and reading.get('asked') is False:
        desc = str(row.get('description') or '')
        if NOT_ASKED_NOTE not in desc:
            row['description'] = (desc + '; ' if desc else '') + NOT_ASKED_NOTE
        _count('reader_not_asked')


def reader_agrees(fact: dict, piece: str, anchor: Optional[date]) -> bool:
    """For ``fact_copy.second_reading``: a fact the reader reads must have
    been agreed at build time."""
    if fact.get('field') in ('date', 'time', 'location', 'child', 'amount'):
        return bool(fact.get('reader_agreed'))
    return True


def verify_inventory(entries, section: str, sent: Optional[date]) -> List[dict]:
    """The reader's own inventory, kept only where its words are in the
    email part (and its day, if it gives one, is stated by its quote)."""
    out = []
    for e in entries if isinstance(entries, list) else []:
        if not isinstance(e, dict):
            continue
        quotes = e.get('quotes') if isinstance(e.get('quotes'), dict) else {}
        what_q = str(quotes.get('what') or '')
        if not _in_section(what_q, section):
            continue
        day = e.get('date')
        if day and not (_in_section(quotes.get('date'), section)
                        and _quote_states_date(str(quotes.get('date')), str(day), sent)):
            day = None
        out.append({'what': str(e.get('what') or what_q)[:160],
                    'kind': 'todo' if str(e.get('kind') or '').lower() in ('todo', 'to-do', 'task') else 'event',
                    'date': day, 'quote': what_q[:240], 'matches': e.get('matches')})
    return out


def apply(rows: List[dict], sources: Dict[str, dict], children: List[dict],
          reader: Callable, counts: dict) -> List[dict]:
    """Ask the reader about every row, a few rows per call, one email part
    per call, and apply what it read. A call that fails, is skipped by the
    per-letter cap or time budget, or is stopped by ``reader.before_call``
    (the send-window check) agrees with nothing in its rows."""
    import time
    groups: Dict[tuple, List[int]] = {}
    for i, row in enumerate(rows):
        a = row.get('_anchor')
        if not a or a.get('source') not in sources:
            settle_status(row, None, counts)
            continue
        lo, hi, _sent = section_for(sources[a['source']], a['start'])
        groups.setdefault((a['source'], lo, hi), []).append(i)
    kid_names = [str(c.get('name')) for c in children or [] if c.get('name')]
    max_calls = getattr(reader, 'max_calls', MAX_CALLS_PER_LETTER)
    budget = getattr(reader, 'time_budget', TIME_BUDGET_SECONDS)
    before_call = getattr(reader, 'before_call', None)
    started = time.monotonic()
    calls = 0
    left_out: List[dict] = []
    for (sid, lo, hi), idxs in groups.items():
        src = sources[sid]
        section = src['text'][lo:hi]
        sent = section_for(src, rows[idxs[0]]['_anchor']['start'])[2]
        for k in range(0, len(idxs), ITEMS_PER_CALL):
            chunk = idxs[k:k + ITEMS_PER_CALL]
            requests = [{
                'row_index': rows[i].get('_row_index', i), 'n': n,
                'kind': 'todo' if rows[i].get('_fact_copy_kind') == 'action' else 'event',
                'label': rows[i].get('_label') or '',
            } for n, i in enumerate(chunk)]
            why = ''
            if len(section) > SECTION_MAX_CHARS:
                why = 'email part too long to read whole'
            elif max_calls is not None and calls >= max_calls:
                why = 'call cap'
            elif budget is not None and time.monotonic() - started > budget:
                why = 'time budget'
            elif before_call is not None:
                try:
                    if not before_call():
                        why = 'send window'
                except Exception:  # noqa: BLE001
                    why = 'send window check failed'
            replies = None
            if why:
                counts['reader_skipped_parts'] = int(counts.get('reader_skipped_parts', 0)) + 1
                counts.setdefault('reader_skip_reasons', []).append(why)
            else:
                calls += 1
                try:
                    replies = reader({'section': section,
                                      'sent': sent.isoformat() if sent else None,
                                      'subject': src.get('subject') or '', 'kids': kid_names,
                                      'items': requests})
                    counts['reader_calls'] = int(counts.get('reader_calls', 0)) + 1
                except Exception as exc:  # noqa: BLE001
                    print(f'[fact-reader] call failed (agrees with nothing): {type(exc).__name__}')
                    counts['reader_failed_calls'] = int(counts.get('reader_failed_calls', 0)) + 1
                    counts.setdefault('reader_failures', []).append(type(exc).__name__)
            if isinstance(replies, dict):
                # The reader's own inventory: entries no writer row matched
                # are what the writer left out (reported, never added).
                for entry in verify_inventory(replies.get('inventory'), section, sent):
                    if entry['matches'] in (None, '', 'none'):
                        entry['source'] = sid
                        left_out.append(entry)
                replies = replies.get('items')
            if not isinstance(replies, list):
                replies = []
            replies = replies[:len(chunk)] + [None] * max(0, len(chunk) - len(replies))
            for i, reply in zip(chunk, replies):
                compare_row(rows[i], verify(reply, section, sent) if isinstance(reply, dict)
                            else {'_unreadable': True}, counts)
    if left_out:
        counts['reader_left_out'] = len(left_out)
    return left_out


def no_reader(rows: List[dict], counts: dict) -> None:
    """With no reader, nothing confirms a copied change or a copied done:
    each stays open, in the letter, with its check line."""
    for row in rows:
        settle_status(row, None, counts)


# ------------------------------------------------------------- readers


def canned_reader(replies: List[dict]) -> Callable:
    """Answers from a fixture: one reply per writer row, by row index."""
    def _read(req):
        return [replies[it['row_index']] if 0 <= it['row_index'] < len(replies) else None
                for it in req['items']]
    _read.vendor = 'canned'
    return _read


def build_prompt(req: dict) -> str:
    """The reader is told only what each item is called (the writer's
    label). It is never shown which words the writer picked, so it finds
    the item in the email itself."""
    items = '\n'.join(f'{it["n"]}. ({it["kind"]}) {it["label"]}' for it in req['items'])
    return f"""You check facts in one email for a parent's school-week letter.
Read ONLY the email part below. It was sent {req['sent'] or 'on an unknown day'}.
Count relative days ("this Friday", "tomorrow") from that send day. If the
send day is unknown, a relative day has no date.
Kids on file: {', '.join(req['kids']) or '(none)'}.

FIRST, build your own inventory: list every event and every obligation
(something a parent must do) this email part supports, whatever the items
below say, each with what it is, kind (event or todo), its own day, and the
exact words that name it. Then for each item below say which inventory
entry it is ("matches" on the inventory entry = the item's number), or
none.

Each item below is named only by a short label. Find it in this email part
yourself. If the part does not mention it, give status null and every
value null. For each item say what THIS EMAIL PART states:
- status: open, cancelled, postponed, moved, tentative (not final: "tentatively",
  "TBA", "to be confirmed"), uncertain (you cannot tell, or it applies to
  some people only), done or no_action_needed (for a to-do already handled).
- date and end_date (YYYY-MM-DD) of the item itself: the event's own day,
  or the to-do's deadline. Never a rain date, an old day, a booking day, an
  opening day or the last day of a season. null when not stated as one day.
- start_time and end_time ("4:00 PM"), and zone exactly as written near
  that clock ("ET", "Pacific", "California time"), or null.
- place, amount ("$15"), or null. kids: registered kids this item is for,
  [] if none named. asked (to-dos only): true if the email asks the parent
  to do it, false if it says it is optional or not needed, null otherwise.
For every value you give, put the exact words from the email part that
state it in "quotes" under the same key. No quote, no value.

Items:
{items}

Return STRICT JSON only:
{{"inventory": [{{"what": str, "kind": "event|todo", "date": str|null, "matches": int|null,
  "quotes": {{"what": str, "date": str}}}}],
  "items": [{{"n": 0, "status": str|null, "date": str|null, "end_date": str|null,
  "start_time": str|null, "end_time": str|null, "zone": str|null,
  "place": str|null, "amount": str|null, "kids": [str]|null, "asked": bool|null,
  "quotes": {{"status": str, "date": str, "end_date": str, "start_time": str,
  "end_time": str, "zone": str, "place": str, "amount": str, "kids": str}}}}]}}

EMAIL PART (subject: {req['subject']}):
{req['section']}
"""


def make_reader(client=None, model=None, writer_model=None, user_id=None) -> Callable:
    """The real reader: the letter checker's house, never the writer's.

    The vendor check reads the two models actually used: the reader's
    ``model`` and the model that wrote the rows (``writer_model``, else the
    configured writer). Either one unknown, or both from one house, raises,
    with or without a ``client``: a reader from the writer's house would
    agree with the writer's mistakes, which is the failure this exists to
    catch. Every call goes to the spend log; a reply with no usage is
    priced as unknown, never $0."""
    import llm_client
    import oneshot_digest as od
    model = model or od.deep_review_model()
    reader_vendor = od._model_vendor(model)
    writer = writer_model
    if not writer:
        try:
            writer = od._oneshot_model(None)
        except Exception:  # noqa: BLE001
            writer = ''
    writer_vendor = od._model_vendor(writer)
    if reader_vendor is None:
        raise RuntimeError(f'second reader model has no known vendor: {model}')
    if writer_vendor is None:
        raise RuntimeError('the writer\'s model is unknown, so the second reader cannot '
                           'prove it is another vendor')
    if reader_vendor == writer_vendor:
        raise RuntimeError(f'the second reader ({model}) is the writer\'s vendor ({writer})')
    if client is None:
        try:
            client = llm_client.make_check_client(timeout=60.0, max_retries=1)
        except TypeError:
            client = llm_client.make_check_client(timeout=60.0)
    usage = {'calls': 0, 'input_tokens': 0, 'output_tokens': 0, 'usd': 0.0,
             'priced': True, 'model': model, 'vendor': reader_vendor,
             'writer_model': writer, 'writer_vendor': writer_vendor}

    def _read(req):
        resp = od._messages_create(
            client, **od._oneshot_create_kwargs(model, build_prompt(req), max_tokens=MAX_TOKENS))
        od._log_oneshot_call(resp, 'fact_reader', model, user_id)
        u = llm_client.usage_summary(resp)
        usage['calls'] += 1
        it, ot = u.get('input_tokens'), u.get('output_tokens')
        usage['input_tokens'] += int(it or 0)
        usage['output_tokens'] += int(ot or 0)
        cost = None
        if it is not None and ot is not None:
            try:
                from llm_pricing import estimate_usd
                cost = estimate_usd(model, it, ot)
            except Exception:  # noqa: BLE001
                cost = None
        if cost is None:
            usage['priced'] = False
            usage['usd'] = None
        elif usage['usd'] is not None:
            usage['usd'] += cost
        data = od._extract_json(od._response_text(resp))
        items = data.get('items') if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ValueError('second reader: unreadable answer')
        by_n = {}
        for item in items:
            if isinstance(item, dict):
                try:
                    by_n[int(str(item.get('n')).strip())] = item
                except (TypeError, ValueError):
                    continue
        return {'items': [by_n.get(it['n']) for it in req['items']],
                'inventory': data.get('inventory') if isinstance(data, dict) else None}

    _read.vendor = reader_vendor
    _read.usage = usage
    _read.max_calls = MAX_CALLS_PER_LETTER
    _read.time_budget = TIME_BUDGET_SECONDS
    _read.before_call = None
    return _read


def estimate_cost(rows: int, parts: int, model: str, section_tokens: int = 1500,
                  per_item_out: int = 120) -> Optional[float]:
    """A list-price estimate for one letter: one call per email part, each
    carrying the part (about ``section_tokens``) plus ~800 tokens of
    instructions, and about ``per_item_out`` output tokens per row."""
    from llm_pricing import estimate_usd
    return estimate_usd(model, parts * (section_tokens + 800), rows * per_item_out)


def dumps(reading: dict) -> str:
    return json.dumps(reading, default=str)
