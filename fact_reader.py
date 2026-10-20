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

READER_VERSION = 1
READER_STATUSES = ('open', 'cancelled', 'postponed', 'moved', 'tentative', 'uncertain')
NOTE = {
    'cancelled': 'check: may be cancelled',
    'uncertain': 'check: may be cancelled',
    'postponed': 'check: may have moved',
    'moved': 'check: may have moved',
    'tentative': 'check: day not final',
}
SECTION_MAX_CHARS = 8000
QUOTE_FIELDS = ('status', 'date', 'end_date', 'start_time', 'end_time',
                'zone', 'place', 'kids')


def _norm(s) -> str:
    return re.sub(r'\s+', ' ', str(s or '')).strip().casefold()


def section_for(src: dict, start: int):
    """``(lo, hi, sent_day)`` of the part of ``src`` holding ``start``: the
    email's own words, or a forwarded or quoted part with its own date."""
    text = src.get('text') or ''
    parts = list(src.get('sections') or [(0, src.get('sent'))])
    lo, sent, hi = 0, src.get('sent'), len(text)
    for i, (p, d) in enumerate(parts):
        if p <= start:
            lo, sent = p, d
            hi = parts[i + 1][0] if i + 1 < len(parts) else len(text)
    if hi - lo > SECTION_MAX_CHARS:
        lo = max(lo, start - SECTION_MAX_CHARS // 2)
        hi = min(hi, lo + SECTION_MAX_CHARS)
    return lo, hi, sent


def _in_section(quote: str, section: str) -> bool:
    q = _norm(quote)
    return bool(q) and q in _norm(section)


def verify(reply: dict, section: str) -> dict:
    """The reader's answer with every field whose quote is not in the
    section turned into ``None`` (unknown). An "open" status and an empty
    kid list need no quote: they say nothing is stated."""
    if not isinstance(reply, dict):
        return {'_unreadable': True}
    quotes = reply.get('quotes') if isinstance(reply.get('quotes'), dict) else {}
    out = {'_unreadable': False, '_dropped': []}
    status = str(reply.get('status') or '').strip().lower()
    if status not in READER_STATUSES:
        status = 'uncertain'
    if status != 'open' and not _in_section(quotes.get('status'), section):
        out['_dropped'].append('status')
        status = 'uncertain'
    out['status'] = status
    for field in ('date', 'end_date', 'start_time', 'end_time', 'zone', 'place'):
        value = reply.get(field)
        if value in (None, ''):
            out[field] = None
            continue
        quote = quotes.get(field)
        if field == 'zone' and not quote:
            quote = quotes.get('start_time')
        if field == 'end_date' and not quote:
            quote = quotes.get('date')
        if not _in_section(quote, section):
            out['_dropped'].append(field)
            out[field] = None
            continue
        out[field] = str(value).strip()
    kids = reply.get('kids')
    if kids is None:
        out['kids'] = None
    elif isinstance(kids, list) and not kids:
        out['kids'] = []
    elif isinstance(kids, list) and _in_section(quotes.get('kids'), section):
        out['kids'] = [str(k).strip() for k in kids if str(k).strip()]
    else:
        out['_dropped'].append('kids')
        out['kids'] = None
    return out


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


def compare_row(row: dict, reading: dict, counts: dict) -> None:
    """Keep each copied fact only when the reading agrees; add the neutral
    status line. Mutates ``row``; never removes it."""
    import fact_copy as fc

    def _count(key):
        counts[key] = int(counts.get(key, 0)) + 1

    kind = row.get('_fact_copy_kind')
    dkey = 'deadline' if kind == 'action' else 'date'
    facts = row.get('_facts') or []
    row['_reader'] = {k: v for k, v in reading.items() if not k.startswith('_')}

    def _blank(field, why):
        _count(f'reader_blanked_{field}')
        row.setdefault('_blanked', []).append({'field': field, 'role': 'reader', 'reason': why})
        for f in facts:
            if f['field'] == field:
                f['blanked'] = True
        if field == 'date':
            row[dkey] = None if dkey == 'deadline' else ''
            row['end_date'] = ''
        elif field == 'time':
            row['time'] = ''
        elif field == 'location':
            row['location'] = ''
        elif field == 'child':
            row['child'] = ''

    def _agreed(field, value):
        for f in facts:
            if f['field'] == field and not f.get('blanked'):
                f['reader_agreed'] = True
                f['reader_value'] = value

    if reading.get('_unreadable'):
        for field in ('date', 'time', 'location', 'child'):
            if any(f['field'] == field for f in facts):
                _blank(field, 'reader_unreadable')
        _count('reader_unreadable')
        return

    status = reading.get('status') or 'uncertain'
    copied_status = row.get('_fact_copy_state') or 'open'
    # Day and last day.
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
        r_zone = reading.get('zone') or ''
        if not fc._same_clock(c_clock, reading.get('start_time') or ''):
            _blank('time', 'reader_disagrees')
        elif _zone_key(c_zone) != _zone_key(r_zone):
            _blank('time', 'reader_zone_disagrees')
        else:
            _agreed('time', clock)
    place = str(row.get('location') or '')
    if place:
        rp = _norm(reading.get('place'))
        if rp and (rp in _norm(place) or _norm(place) in rp):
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
    # Status: agreement keeps it; anything else is a neutral line.
    title_key = 'task' if kind == 'action' else 'title'
    note = ''
    if status != copied_status or status in ('tentative', 'uncertain'):
        if copied_status in fc.STATUS_TITLE:
            # Never print a copied change the reader does not see.
            suffix = ': ' + fc.STATUS_TITLE[copied_status]
            if str(row.get(title_key) or '').endswith(suffix):
                row[title_key] = row[title_key][:-len(suffix)]
            row['_fact_copy_state'] = 'open'
            note = NOTE.get(status) or NOTE['cancelled']
            _count('reader_status_not_confirmed')
        elif status in NOTE:
            note = NOTE[status]
            _count(f'reader_status_{status}')
    if note:
        desc = str(row.get('description') or '')
        if note not in desc:
            row['description'] = (desc + '; ' if desc else '') + note
        row['_reader_note'] = note


def reader_agrees(fact: dict, piece: str, anchor: Optional[date]) -> bool:
    """For ``fact_copy.second_reading``: a fact the reader reads must have
    been agreed at build time."""
    if fact.get('field') in ('date', 'time', 'location', 'child'):
        return bool(fact.get('reader_agreed'))
    return True


def apply(rows: List[dict], sources: Dict[str, dict], children: List[dict],
          reader: Callable, counts: dict) -> None:
    """Ask the reader about every row, one call per email part, and apply
    what it read. A failed call agrees with nothing in that part."""
    groups: Dict[tuple, List[int]] = {}
    for i, row in enumerate(rows):
        a = row.get('_anchor')
        if not a or a.get('source') not in sources:
            continue
        lo, hi, sent = section_for(sources[a['source']], a['start'])
        groups.setdefault((a['source'], lo, hi), []).append(i)
    kid_names = [str(c.get('name')) for c in children or [] if c.get('name')]
    for (sid, lo, hi), idxs in groups.items():
        src = sources[sid]
        section = src['text'][lo:hi]
        sent = section_for(src, rows[idxs[0]]['_anchor']['start'])[2]
        requests = [{
            'row_index': rows[i].get('_row_index', i), 'n': n,
            'kind': 'todo' if rows[i].get('_fact_copy_kind') == 'action' else 'event',
            'label': rows[i].get('_label') or rows[i].get('title') or rows[i].get('task') or '',
            'named_by': rows[i]['_anchor'].get('quote') or '',
        } for n, i in enumerate(idxs)]
        try:
            replies = reader({'section': section, 'sent': sent.isoformat() if sent else None,
                              'subject': src.get('subject') or '', 'kids': kid_names,
                              'items': requests})
            counts['reader_calls'] = int(counts.get('reader_calls', 0)) + 1
        except Exception as exc:  # noqa: BLE001
            print(f'[fact-reader] call failed (agrees with nothing): {type(exc).__name__}')
            counts['reader_failed_calls'] = int(counts.get('reader_failed_calls', 0)) + 1
            replies = [None] * len(idxs)
        replies = list(replies or []) + [None] * max(0, len(idxs) - len(replies or []))
        for i, reply in zip(idxs, replies):
            compare_row(rows[i], verify(reply, section) if reply is not None
                        else {'_unreadable': True}, counts)


# ------------------------------------------------------------- readers


def canned_reader(replies: List[dict]) -> Callable:
    """Answers from a fixture: one reply per writer row, by row index."""
    def _read(req):
        return [replies[it['row_index']] if 0 <= it['row_index'] < len(replies) else None
                for it in req['items']]
    _read.vendor = 'canned'
    return _read


def build_prompt(req: dict) -> str:
    items = '\n'.join(
        f'{it["n"]}. ({it["kind"]}) {it["label"]} -- named by: "{it["named_by"]}"'
        for it in req['items'])
    return f"""You check facts in one email for a parent's school-week letter.
Read ONLY the email part below. It was sent {req['sent'] or 'on an unknown day'}.
Count relative days ("this Friday", "tomorrow") from that send day. If the
send day is unknown, a relative day has no date.
Kids on file: {', '.join(req['kids']) or '(none)'}.

For each item, say what THIS EMAIL PART states about that item:
- status: open, cancelled, postponed, moved, tentative (not final: "tentatively",
  "TBA", "to be confirmed") or uncertain (you cannot tell, or it applies to
  some people only).
- date and end_date (YYYY-MM-DD) of the item itself: the event's own day,
  or the to-do's deadline. Never a rain date, an old day, a booking day, an
  opening day or the last day of a season. null when not stated as one day.
- start_time and end_time ("4:00 PM"), and zone exactly as written near
  that clock ("ET", "Pacific", "California time"), or null.
- place, or null. kids: registered kids this item is for, [] if none named.
For every value you give, put the exact words from the email part that
state it in "quotes" under the same key. No quote, no value.

Items:
{items}

Return STRICT JSON only:
{{"items": [{{"n": 0, "status": str, "date": str|null, "end_date": str|null,
  "start_time": str|null, "end_time": str|null, "zone": str|null,
  "place": str|null, "kids": [str]|null, "quotes": {{"status": str, "date": str,
  "start_time": str, "end_time": str, "zone": str, "place": str, "kids": str}}}}]}}

EMAIL PART (subject: {req['subject']}):
{req['section']}
"""


def make_reader(client=None, model=None) -> Callable:
    """The real reader: the letter checker's house, never the writer's.
    Raises when the checker is switched off or is the writer's own vendor:
    a reader from the writer's house would agree with the writer's
    mistakes, which is the failure this exists to catch."""
    import llm_client
    import oneshot_digest as od
    if client is None:
        if llm_client.check_vendor_is_writer_vendor():
            raise RuntimeError('the second reader must not be the writer\'s vendor')
        client = llm_client.make_check_client(timeout=120.0)
    model = model or od.deep_review_model()
    usage = {'calls': 0, 'input_tokens': 0, 'output_tokens': 0, 'usd': 0.0,
             'priced': True, 'model': model}

    def _read(req):
        resp = od._messages_create(
            client, **od._oneshot_create_kwargs(model, build_prompt(req), max_tokens=4000))
        u = llm_client.usage_summary(resp)
        usage['calls'] += 1
        usage['input_tokens'] += int(u.get('input_tokens') or 0)
        usage['output_tokens'] += int(u.get('output_tokens') or 0)
        try:
            from llm_pricing import estimate_usd
            cost = estimate_usd(model, u.get('input_tokens') or 0, u.get('output_tokens') or 0)
        except Exception:  # noqa: BLE001
            cost = None
        if cost is None:
            usage['priced'] = False
        else:
            usage['usd'] += cost
        data = od._extract_json(od._response_text(resp))
        items = data.get('items') if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ValueError('second reader: unreadable answer')
        by_n = {it.get('n'): it for it in items if isinstance(it, dict)}
        return [by_n.get(it['n']) for it in req['items']]

    _read.vendor = 'check'
    _read.usage = usage
    return _read


def estimate_cost(rows: int, parts: int, model: str, section_tokens: int = 1500,
                  per_item_out: int = 120) -> Optional[float]:
    """A list-price estimate for one letter: one call per email part, each
    carrying the part (about ``section_tokens``) plus ~700 tokens of
    instructions, and about ``per_item_out`` output tokens per row."""
    from llm_pricing import estimate_usd
    return estimate_usd(model, parts * (section_tokens + 700), rows * per_item_out)


def dumps(reading: dict) -> str:
    return json.dumps(reading, default=str)
