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

READER_VERSION = 3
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


# A "done" closes only the same obligation: its proof must name the same
# action as the to-do ("We received your payment" closes "Pay for the
# trip"; "Your registration is confirmed" does not).
_OBLIGATION_STEMS = {
    'pay': ('pay', 'paid', 'fee'), 'register': ('regist', 'enrol', 'signed up'),
    'enroll': ('enrol', 'regist'), 'sign': ('sign',), 'rsvp': ('rsvp', 'respon', 'repl'),
    'reply': ('repl', 'respon', 'rsvp'), 'return': ('return', 'receiv', 'turned in'),
    'submit': ('submit', 'receiv'), 'order': ('order', 'purchas'),
    'buy': ('buy', 'bought', 'purchas', 'order'), 'book': ('book', 'reserv'),
    'send': ('send', 'sent', 'receiv'), 'complete': ('complet', 'receiv', 'submit'),
    'bring': ('bring', 'brought'), 'donate': ('donat',), 'volunteer': ('volunt', 'signed up'),
}


def obligation_kinds(text: str) -> set:
    """Which kinds of obligation words appear anywhere in ``text`` (pay,
    register, rsvp, ...), by their stems."""
    low = _norm(text)
    return {kind for kind, stems in _OBLIGATION_STEMS.items()
            if any(re.search(r'\b' + re.escape(st), low) for st in stems)}


def same_obligation(label: str, quote: str, row_kids=None, kid_names=None,
                    same_sentence: bool = False) -> bool:
    """The proof of "done" is about the same obligation: the same kind
    (a payment is closed only by a payment, never by a registration) and
    the same kid (a sibling's receipt never closes this kid's task)."""
    mine = obligation_kinds(label)
    proof = obligation_kinds(quote)
    if not mine or not (mine & proof):
        return False
    if re.search(r'\b(?:refund|reimburs|cancel|declin|fail|bounc|revers|not received|'
                 r'outstanding|overdue|missing|still due)', _norm(quote)):
        return False
    # The same item, not just the same kind: an item word of the task's
    # own ("zoo", "trip", "gala") must be in the proof.
    import fact_copy as fc
    stems = {st for k in _OBLIGATION_STEMS.values() for st in k}
    item = {w for w in fc._content_words(label) if w not in fc._GENERIC_LABEL_WORDS
            and not any(w.startswith(st) for st in stems)}
    item -= {k.casefold() for k in (kid_names or [])}
    item = {w[:-2] if w.endswith("'s") else w for w in item}
    have = fc._content_words(quote)
    # ``same_sentence``: the proof sits in the item's own sentence, whose
    # words already name the item ("Thank you for your RSVP to the gala").
    if not same_sentence and (not item or not any(any(h.startswith(w[:5]) for h in have) for w in item)):
        return False
    named = {k for k in (kid_names or [])
             if re.search(r'(?<![\w-])' + re.escape(k) + r"(?![\w-])", quote or '')}
    want = {k for k in (row_kids or []) if k and k != 'Family'}
    if named and named != want:
        return False
    return True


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
    if status == 'open' and not row.get('_status_named') and not row.get('_newer_differs'):
        # The reader read this item as on, and the writer's status words
        # never named it: they were about something else.
        row.pop('_status_unproven', None)
        if copied != 'open':
            suffix = ': ' + fc.STATUS_TITLE.get(copied, '')
            if copied in fc.STATUS_TITLE and str(row.get(title_key) or '').endswith(suffix):
                row[title_key] = row[title_key][:-len(suffix)]
            row['_fact_copy_state'] = 'open'
            _count('writer_status_not_this_item')
        return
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
    elif copied == 'open' and row.get('_status_unproven') and status != row['_status_unproven']:
        # The writer said cancelled (or moved, or done) from words the
        # copier could not tie to this item: never shown as on, never hidden.
        note = NOTE.get(row['_status_unproven']) or NOTE['cancelled']
        _count('writer_status_unproven')
    if note:
        desc = str(row.get('description') or '')
        if note not in desc:
            row['description'] = (desc + '; ' if desc else '') + note
        row['_reader_note'] = note


def _status_in_own_sentence(reading: dict) -> bool:
    loc = (reading.get('_locs') or {}).get('status')
    unit = reading.get('_unit')
    return bool(loc and unit and unit[0] <= loc[0] and loc[1] <= unit[1] + 1)


def blank_field(row: dict, field: str, why: str, counts: dict, only=None) -> None:
    """Blank one field of a row (or, with ``only``, that one fact of it).
    The copier's own value is kept on the record (shadow report only), so
    an outage shows what went unchecked; it never prints."""
    counts[f'reader_blanked_{field}'] = int(counts.get(f'reader_blanked_{field}', 0)) + 1
    facts = row.get('_facts') or []
    dkey = 'deadline' if row.get('_fact_copy_kind') == 'action' else 'date'
    hit = [f for f in facts if f['field'] == field and (only is None or f is only)]
    unchecked = [f.get('value') for f in hit if not f.get('blanked')]
    row.setdefault('_blanked', []).append({'field': field, 'role': 'reader', 'reason': why,
                                           'unchecked_value': unchecked[0] if unchecked else None})
    for f in hit:
        f['blanked'] = True
        if field in ('amount', 'condition'):
            desc = str(row.get('description') or '')
            parts = [p for p in desc.split('; ') if p != f.get('value')]
            row['description'] = '; '.join(parts)
    if field == 'date':
        row[dkey] = None if dkey == 'deadline' else ''
        row['end_date'] = ''
    elif field in ('time', 'location', 'child'):
        row[field] = ''


_READ_FIELDS = ('date', 'time', 'location', 'child', 'amount', 'condition')


def blank_unpaired(row: dict, counts: dict, why: str = 'needs_second_reader') -> None:
    """With no reader, a fact prints only when its own quote holds this
    item's name alone and one value (``fact_copy.alone``); every other
    fact is blanked and counted, and the row stays."""
    for f in list(row.get('_facts') or []):
        if f['field'] in _READ_FIELDS and not f.get('alone') and not f.get('blanked'):
            blank_field(row, f['field'], why, counts, only=f if f['field'] == 'condition' else None)
            counts['blanked_needs_reader'] = int(counts.get('blanked_needs_reader', 0)) + 1


_ITEM_DROP = frozenset({'sign', 'return', 'submit', 'bring', 'register', 'rsvp', 'pay', 'complete',
                        'fill', 'out', 'send', 'turn', 'buy', 'reply', 'wear', 'pack',
                        'drop', 'off', 'pick', 'up', 'upload', 'email', 'call', 'label', 'donate',
                        'volunteer', 'enroll', 'the', 'your', 'our', 'her', 'his', 'their', 'my',
                        'its', 'this', 'next', 'please', 'all', 'each', 'every', 'no'})


_ORDINAL_WORDS = {'first': '1', 'second': '2', 'third': '3', 'fourth': '4', 'fifth': '5',
                  'sixth': '6', 'seventh': '7', 'eighth': '8', 'ninth': '9', 'tenth': '10',
                  'eleventh': '11', 'twelfth': '12'}
# Words a name may carry in front without being another item: who runs
# it, never what it is ("PTA Book Fair", "School picture day").
_PREFIX_WORDS = frozenset({'school', 'pta', 'pto', 'pto\'s', 'pta\'s'})
_GENERIC_ORG_WORDS = frozenset({'elementary', 'middle', 'high', 'school', 'academy', 'the', 'of',
                                'and', 'day', 'club', 'center', 'office', 'studio', 'parent',
                                'teacher', 'association'})


def _norm_token(w: str) -> str:
    w = w.casefold()
    w = re.sub(r"'s$|'$", '', w)
    m = re.match(r'^(\d+)(?:st|nd|rd|th)$', w)
    if m:
        return m.group(1)
    if w in _ORDINAL_WORDS:
        return _ORDINAL_WORDS[w]
    if len(w) > 3 and w.endswith('s') and not w.endswith('ss'):
        w = w[:-1]
    return w


def _tokens(text: str):
    """Words with their positions; a hyphen splits a word
    ("Parent-teacher" is "parent teacher")."""
    return [(m.group(0), m.start(), m.end()) for m in re.finditer(r"[A-Za-z0-9][A-Za-z0-9']*", text or '')]


def _dropped(tok: str, kids) -> bool:
    import fact_copy as fc
    return tok in kids or tok in fc._STOP or tok in _ITEM_DROP


def prefix_words(children=None, sender: str = '') -> frozenset:
    """The words a name may carry in front: school, PTA, PTO, the
    registered school's own name, the sender organisation's name."""
    out = set(_PREFIX_WORDS)
    import fact_copy as fc
    for c in children or []:
        for w, _a, _b in _tokens(str(c.get('school') or '')):
            if w.casefold() not in _GENERIC_ORG_WORDS:
                out.add(_norm_token(w))
    for w, _a, _b in _tokens(fc._sender_org(sender) if sender else ''):
        if w.casefold() not in _GENERIC_ORG_WORDS:
            out.add(_norm_token(w))
    return frozenset(out)


def item_words(name: str, kid_names=None, prefixes=None, keep_paren: str = None) -> frozenset:
    """An item's own words, for comparing two names of it: case, plurals,
    possessives, hyphens, ordinals ("4th" is "4"), kid names, articles and
    the to-do's verb set aside; a leading school / PTA / PTO / school name
    / sender name dropped as a prefix only; a trailing parenthetical
    dropped unless ``keep_paren`` (the quoted span) holds it."""
    name = str(name or '')
    m = re.search(r'\s*\(([^()]*)\)\s*$', name)
    if m and not (keep_paren and m.group(1).strip() and m.group(1).strip().casefold() in keep_paren.casefold()):
        name = name[:m.start()]
    kids = {k.casefold() for k in kid_names or []}
    toks = [_norm_token(w) for w, _a, _b in _tokens(name)]
    toks = [t for t in toks if not _dropped(t, kids)]
    pre = prefixes if prefixes is not None else _PREFIX_WORDS
    while len(toks) > 1 and toks[0] in pre:
        toks = toks[1:]
    return frozenset(toks)


def same_item(label: str, item: str, kid_names=None, prefixes=None) -> bool:
    """Same item: the two names' own words are equal, in both directions.
    A label contained in a longer name is another item ("Book fair setup"
    is not "Book fair")."""
    a, b = item_words(label, kid_names, prefixes), item_words(item, kid_names, prefixes)
    return bool(a) and a == b


def span_names_item(span: str, label: str, kid_names=None, prefixes=None) -> bool:
    """The reader's own quoted words name this item and only this item:
    a run of the span's words is the row's name (after ``item_words``
    normalisation), with only a prefix word, punctuation or a verb before
    it and only a verb, a connector or a day after it. "Book fair setup is
    Sunday" never names the book fair: "setup" is in the span."""
    import fact_copy as fc
    want = item_words(label, kid_names, prefixes, keep_paren=span)
    if not want:
        return False
    kids = {k.casefold() for k in kid_names or []}
    pre = prefixes if prefixes is not None else _PREFIX_WORDS
    raw = _tokens(span)

    def _joined(a, b):      # one name: only spaces, hyphens or an apostrophe between
        return bool(re.fullmatch(r"[\s\-']*", span[raw[a][2]:raw[b][1]]))

    for i in range(len(raw)):
        if _dropped(_norm_token(raw[i][0]), kids):
            continue
        got = set()
        for j in range(i, len(raw)):
            if j > i and not _joined(j - 1, j):
                break
            t = _norm_token(raw[j][0])
            if not _dropped(t, kids):
                got.add(t)
            if not got <= want:
                break
            if got != want:
                continue
            if not fc._AFTER_NAME_RE.match(span[raw[j][2]:]):
                break
            # Before it: a prefix word ("PTA", "School", the school's name)
            # may be skipped; then an article, a verb, punctuation or the
            # start. A word of content right before the name makes it
            # another item ("Spring book fair", "signed form").
            k, ok = i - 1, True
            while k >= 0 and _joined(k, k + 1):
                t = _norm_token(raw[k][0])
                if t in pre or span[max(0, raw[k][1] - 1):raw[k][1]] == '$':
                    k -= 1      # a prefix word, or an amount ("$40 chess fee")
                    continue
                ok = _dropped(t, kids)
                break
            if ok:
                return True
            break
    return False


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
        blank_field(row, field, why, counts)

    def _agreed(field, value):
        for f in facts:
            if f['field'] == field and not f.get('blanked'):
                f['reader_agreed'] = True
                f['reader_value'] = value

    if reading.get('_unreadable'):
        why = reading.get('_why') or 'reader_unreadable'
        for field in ('date', 'time', 'location', 'child', 'amount', 'condition'):
            if any(f['field'] == field and not f.get('blanked') for f in facts):
                _blank(field, why)
        if why == 'reader_unreadable':
            _count('reader_unreadable')
        settle_status(row, None, counts)
        return

    for field in reading.get('_unpaired_fields') or ():
        if any(f['field'] == field and not f.get('blanked') for f in facts):
            _blank(field, 'not_the_items_own_words')
    status = reading.get('status')
    row_kids = [k.strip() for k in str(row.get('child') or '').split(',') if k.strip()]
    ask_text = ' '.join(str(f.get('value') or '') for f in facts if f['field'] == 'ask')
    if kind == 'action' and status in ('done', 'no_action_needed') and \
            not same_obligation(f"{row.get('_label') or row.get('task') or ''} {ask_text}",
                                reading.get('_status_quote') or '', row_kids,
                                reading.get('_kid_names') or [],
                                same_sentence=_status_in_own_sentence(reading)):
        status = None
        _count('reader_done_other_obligation')
    if row.get('_changed_for_item') and reading.get('date_status') != 'changed':
        # The message says this item changed and the reader did not read
        # the change: its day, clock and place are not known.
        for field in ('date', 'time', 'location'):
            if any(f['field'] == field and not f.get('blanked') for f in facts):
                _blank(field, 'changed_but_reader_read_no_change')
    day = str(row.get(dkey) or '')[:10]
    if reading.get('date_status') == 'changed' and not reading.get('date'):
        # The item moved and its new day is not clearly stated.
        if day:
            _blank('date', 'reader_says_moved_no_new_day')
            day = ''
        if status not in ('cancelled', 'postponed', 'moved'):
            status = 'moved'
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
            want = sorted(re.findall(fc.AMOUNT_PATTERN, str(f.get('value') or '')))
            got = sorted(re.findall(fc.AMOUNT_PATTERN, str(reading.get('amount') or '')))
            # The number and its unit are one fact: "$20" is not "$20 per child".
            same_unit = _norm(fc.copy_amount(str(f.get('value') or ''))[0]) == \
                _norm(fc.copy_amount(str(reading.get('amount') or ''))[0])
            if want and want == got and same_unit:
                _agreed('amount', f.get('value'))
            else:
                _blank('amount', 'reader_disagrees')
    reader_conds = [_norm(c) for c in reading.get('conditions') or []]
    matched = set()
    for f in facts:
        if f['field'] == 'condition' and not f.get('blanked'):
            mine = _norm(f.get('value'))
            hit = [k for k, rc in enumerate(reader_conds) if rc and (rc in mine or mine in rc)]
            if hit:
                matched.update(hit)
                _agreed('condition', f.get('value'))
            else:
                _blank('condition', 'reader_disagrees')
    # A condition only the reader found ("This is only for students in the
    # band") is the email's own words and belongs to this item: it prints.
    for k, cond in enumerate(reading.get('conditions') or []):
        if k in matched or k >= len(reading.get('_cond_srcs') or []):
            continue
        sid, cs, ce = reading['_cond_srcs'][k]
        words = re.sub(r'\s+', ' ', cond).strip(' .')
        desc = str(row.get('description') or '')
        if words and words not in desc:
            row['description'] = (desc + '; ' if desc else '') + words
            facts.append({'field': 'condition', 'value': words, 'role': 'reader_condition',
                          'source': sid, 'start': cs, 'end': ce, 'quote': cond,
                          'tie': [cs, ce], 'reader_agreed': True, 'reader_value': words})
            _count('reader_condition_added')
    for alt in reading.get('_alternates') or []:
        # A rain date or an "if ..." day is a condition, never the day.
        words = re.sub(r'\s+', ' ', alt['quote']).strip(' .')
        desc = str(row.get('description') or '')
        if words and words not in desc:
            row['description'] = (desc + '; ' if desc else '') + words
            facts.append({'field': 'condition', 'value': words, 'role': 'reader_' + alt['kind'],
                          'source': alt['source'], 'start': alt['start'], 'end': alt['end'],
                          'quote': alt['quote'], 'tie': [alt['start'], alt['end']],
                          'reader_agreed': True, 'reader_value': words, 'alone': True})
            _count(f'reader_{alt["kind"]}_noted')
    settle_status(row, status, counts)
    if kind == 'action' and reading.get('asked') is False:
        desc = str(row.get('description') or '')
        if NOT_ASKED_NOTE not in desc:
            row['description'] = (desc + '; ' if desc else '') + NOT_ASKED_NOTE
        _count('reader_not_asked')


def reader_agrees(fact: dict, piece: str, anchor: Optional[date]) -> bool:
    """For ``fact_copy.second_reading``: a fact the reader reads must have
    been agreed at build time."""
    if fact.get('field') in ('date', 'time', 'location', 'child', 'amount', 'condition'):
        return bool(fact.get('reader_agreed'))
    return True


# ------------------------------------------- pass 1: the reader's own inventory

_GENERIC_SUBJECT_RE = re.compile(
    r"^\W*(?:students|families|parents|children|kids|everyone|all\b|you\b|your child|"
    r"each child|every child|please)\b", re.I)
_IMPERATIVE_RE = re.compile(
    r"^\W*(?:please\s+)?(?:bring|wear|pack|dress|arrive|remember|meet|send|sign|return|"
    r"submit|register|rsvp|pay|complete|fill out|turn in|order|buy|reply|label|drop off|"
    r"pick up|upload|email|call|donate|volunteer|enroll|book|note)\b", re.I)
_PRONOUN_RE = re.compile(r"^\W*(?:it|this|that|they|these|those)\b", re.I)


def _locate(text: str, quote, lo: int, hi: int):
    """Absolute ``(start, end)`` of ``quote`` inside ``text[lo:hi]``, or None."""
    import fact_copy as fc
    if not quote or len(_norm(quote)) < 3:
        return None
    hit = fc._find_quote(text[lo:hi], str(quote))
    return (lo + hit[0], lo + hit[1]) if hit else None


def _entry_words(what: str) -> set:
    import fact_copy as fc
    return {w for w in fc._content_words(what) if w not in fc._GENERIC_LABEL_WORDS}


def _names_entry(sentence: str, what: str) -> bool:
    """A sentence names the entry: it shares two of the entry's own words
    (or its only one)."""
    import fact_copy as fc
    mine = _entry_words(what)
    if not mine:
        return False
    return len(mine & fc._content_words(sentence)) >= min(2, len(mine))


def _one_item_paragraph(text: str, entry_unit, par) -> bool:
    import fact_copy as fc
    rest = text[par[0]:entry_unit[0]] + ' ' + text[entry_unit[1]:par[1]]
    return not (fc._DATE_MENTION_RE.search(rest) or fc._WEEKDAY_PLURAL_RE.search(rest)
                or re.search(r'\b(?:today|tomorrow|tonight)\b', rest, re.I))


def _lends(text: str, entry_unit, what: str, loc, field: str, item: str = '') -> bool:
    """A quote found at ``loc`` belongs to the entry only when it sits in
    the entry's own sentence; in a sentence anywhere in the part that names
    the entry ("Correction: the fall fair ... is cancelled"); in a pronoun
    sentence right after it ("It has been called off"); or, for a
    condition, an amount, a clock or a place, in a command or an
    everyone-sentence of the entry's one-item paragraph ("Bring the blue
    book", "Students should wear school colors"). Never in a sentence
    about something else ("Picture day is Friday" is not the book fair's)."""
    import fact_copy as fc
    unit = fc.sentence_bounds(text, loc[0])
    if loc[1] > unit[1] + 1:
        return False
    if unit == entry_unit:
        return True
    sentence = text[unit[0]:unit[1]]
    if _names_entry(sentence, what) or (item and _names_entry(sentence, item)):
        return True
    if 0 <= unit[0] - entry_unit[1] <= 3 and _PRONOUN_RE.match(sentence):
        return True
    if field == 'zone' and unit[1] <= entry_unit[0] and fc._ALL_TIMES_RE.search(sentence):
        return True      # "All session times are in Pacific Time." earlier in this part
    if field in ('condition', 'amount', 'start_time', 'end_time', 'place'):
        par = fc.paragraph_bounds(text, entry_unit[0])
        if par[0] <= unit[0] and unit[1] <= par[1] + 1 and _one_item_paragraph(text, entry_unit, par) \
                and (_GENERIC_SUBJECT_RE.match(sentence) or _IMPERATIVE_RE.match(sentence)):
            return True
    return False


def _names_one_word(text: str, loc, item: str) -> bool:
    """The sentence holding ``loc`` names the item by one of its own long
    words ("If it rains, the carnival will be ..."): enough for a rain or
    "if" day, which is only ever printed as a condition."""
    import fact_copy as fc
    lo, hi = fc.sentence_bounds(text, loc[0])
    have = {_norm_token(w) for w, _a, _b in _tokens(text[lo:hi])}
    return any(len(w) >= 5 and w in have for w in item_words(item))


def verify_entries(raw, text: str, lo: int, hi: int, sent, sent_for=None) -> List[dict]:
    """The reader's own inventory of one email part, kept only where code
    can check it: the entry's naming words are in the part, and each value
    is stated by a quote that is in the part AND belongs to that entry
    (``_lends``). A value that fails is unknown (None)."""
    out = []
    section = text[lo:hi]
    for e in raw if isinstance(raw, list) else []:
        if not isinstance(e, dict):
            continue
        quotes = e.get('quotes') if isinstance(e.get('quotes'), dict) else {}
        what_q = str(quotes.get('what') or e.get('what') or '')
        wloc = _locate(text, what_q, lo, hi)
        if wloc is None:
            continue
        import fact_copy as fc
        entry_unit = fc.sentence_bounds(text, wloc[0])
        if sent_for is not None:
            sent = sent_for(wloc[0])      # the part the entry sits in has its own day
        # The reader's own short name for the item; identity is decided by
        # comparing it with the row's name (``same_item``).
        item = str(e.get('item') or '').strip() or what_q
        entry = {'item': item[:160], 'what': what_q[:240], 'kind': 'todo' if str(e.get('kind') or '').lower() in
                 ('todo', 'to-do', 'task', 'obligation') else 'event',
                 '_loc': wloc, '_unit': entry_unit, '_unreadable': False, '_dropped': [],
                 '_locs': {}}

        def _q(*keys):
            for k in keys:
                q = quotes.get(k)
                loc = _locate(text, q, lo, hi)
                if loc and _lends(text, entry_unit, what_q, loc, k, item):
                    return str(q), loc
            return '', None

        status = str(e.get('status') or '').strip().lower()
        sq, sloc = _q('status')
        if sloc is not None:
            entry['_locs']['status'] = sloc
        if status == 'open':
            entry['status'] = 'open'
        elif status in READER_STATUSES and sloc is not None and len(_norm(sq)) >= 4:
            entry['status'] = status
        else:
            entry['status'] = None
            if status:
                entry['_dropped'].append('status')
        entry['_status_quote'] = sq

        def _field(name, ok, *keys):
            value = e.get(name)
            if value in (None, ''):
                entry[name] = None
                return
            q, loc = _q(*(keys or (name,)))
            if loc is not None and ok(q, str(value).strip()):
                entry[name] = str(value).strip()
                entry['_locs'][name] = loc
            else:
                entry[name] = None
                entry['_dropped'].append(name)

        _field('date', lambda q, v: _quote_states_date(q, v, sent))
        _field('end_date', lambda q, v: _quote_states_date(q, v, sent), 'end_date', 'date')
        # The latest stated day, and how it stands. "changed" with no day
        # means the item moved and its new day is unknown. Code still
        # checks that the reader's quote is in the email.
        ds = str(e.get('date_status') or 'stated').strip().lower()
        entry['date_status'] = 'stated'
        if ds == 'changed':
            q = quotes.get('date_status') or quotes.get('date')
            qloc = _locate(text, q, lo, hi)
            if qloc is not None:
                entry['date_status'] = 'changed'
                entry['_locs']['date_status'] = qloc
        alts = []
        for a in e.get('alternates') or []:
            if not isinstance(a, dict):
                continue
            akind = str(a.get('kind') or '').strip().lower()
            aloc = _locate(text, a.get('quote'), lo, hi)
            if akind in ('conditional', 'rain_date') and aloc is not None and \
                    (_lends(text, entry_unit, what_q, aloc, 'condition', item)
                     or _names_one_word(text, aloc, item)) and \
                    _quote_states_date(str(a.get('quote')), str(a.get('date') or ''), sent):
                alts.append({'kind': akind, 'date': str(a.get('date'))[:10],
                             'quote': text[aloc[0]:aloc[1]], '_loc': aloc})
        entry['_alternates_raw'] = alts
        _field('start_time', _quote_states_clock)
        _field('end_time', _quote_states_clock)
        _field('zone', lambda q, v: _norm(v) in _norm(q), 'zone', 'start_time')
        _field('place', lambda q, v: bool(_place_key(v)) and _place_key(v) in _place_key(q))
        _field('amount', lambda q, v: bool(re.findall(r'\$\s?\d', v)) and all(
            a.replace(' ', '') in q.replace(' ', '')
            for a in re.findall(fc.AMOUNT_PATTERN, v)))
        kids = e.get('kids')
        if kids is None:
            entry['kids'] = None
        elif isinstance(kids, list) and not kids:
            entry['kids'] = []
        else:
            q, loc = _q('kids')
            names = [k.strip() for k in kids if isinstance(k, str) and k.strip()] \
                if isinstance(kids, list) else []
            entry['kids'] = names if names and loc is not None and _quote_states_kids(q, names) else None
        conds, cond_locs = [], []
        for c in e.get('conditions') or []:
            loc = _locate(text, c, lo, hi)
            if loc and _lends(text, entry_unit, what_q, loc, 'condition', item):
                conds.append(str(c))
                cond_locs.append(loc)
        entry['conditions'] = conds
        entry['_cond_locs'] = cond_locs
        asked = e.get('asked')
        entry['asked'] = asked if isinstance(asked, bool) else None
        out.append(entry)
    # An entry whose own span holds another entry's item name is too wide
    # to say which item its values belong to: refused.
    import fact_copy as fc
    # A value or condition inside another entry's own naming span is that
    # entry's, never this one's ("... and the scrimmage is Thursday, Oct 29
    # for the travel team only").
    for e in out:
        others = [o['_loc'] for o in out if o is not e and not (o['_loc'][0] <= e['_loc'][0] and e['_loc'][1] <= o['_loc'][1])]

        def _foreign(loc, _o=others, _e=e):
            inside_own = _e['_loc'][0] <= loc[0] and loc[1] <= _e['_loc'][1]
            return not inside_own and any(a <= loc[0] and loc[1] <= b for a, b in _o)
        keep = [(c, loc) for c, loc in zip(e['conditions'], e['_cond_locs']) if not _foreign(loc)]
        e['_alternates_raw'] = [a for a in e.get('_alternates_raw') or [] if not _foreign(a['_loc'])]
        e['conditions'] = [c for c, _l in keep]
        e['_cond_locs'] = [loc for _c, loc in keep]
        for name, loc in list(e['_locs'].items()):
            if name != 'status' and _foreign(loc):
                e['_locs'].pop(name)
                e[name if name != 'date_status' else 'date_status'] = None
                e['_dropped'].append(name)
    # Two entries claim the same words when one's naming span holds the
    # other's: the wider one cannot say which item its values are for.
    kept = []
    for e in out:
        lo_e, hi_e = e['_loc']
        if any(o is not e and not same_item(o['item'], e['item'])
               and lo_e <= o['_loc'][0] and o['_loc'][1] <= hi_e
               and (o['_loc'][1] - o['_loc'][0]) < (hi_e - lo_e) for o in out):
            continue
        kept.append(e)
    return kept


# ------------------------------------------- pass 2: code matches the rows

def identity_holds(row: dict, e: dict, kid_names=None, prefixes=None) -> bool:
    """Code's own test that a writer row and an inventory entry are one
    item, whatever any model proposed: the reader's own verified quote
    (never its free-text label) names the row's item, alone
    (``span_names_item``)."""
    return span_names_item(e.get('what') or '', row.get('_label') or '', kid_names, prefixes)


def match_row(row: dict, entries: List[dict], chosen=None, kid_names=None, prefixes=None):
    """The one inventory entry this writer row is, or None. ``chosen`` is
    the match call's pick: it stands only when its name is the row's; on
    any conflict it is refused, never replaced by a guess."""
    cands = [e for e in entries if identity_holds(row, e, kid_names, prefixes)]
    if chosen is not None:
        return chosen if any(c is chosen for c in cands) else None
    return cands[0] if len(cands) == 1 else None


def apply(rows: List[dict], sources: Dict[str, dict], children: List[dict],
          reader: Callable, counts: dict) -> List[dict]:
    """Pass 1: for every email in the window (whether or not the writer used
    it), the reader builds its own inventory of the whole message, blind to
    the writer's rows; each forwarded or quoted part keeps its own send day.
    Pass 2: an optional match call (``reader.match``) proposes which entry
    each writer row is, and code accepts a pick only when the evidence
    places that entry at the row; without one, code matches by place and
    name. Then compare. A message whose call fails, is too long to read
    whole, is skipped by the cap or the time budget, or is stopped by
    ``reader.before_call`` (the send-window check), agrees with nothing.
    Returns the entries no row matched: what the writer left out."""
    import time
    import fact_copy as fc
    # One message is one source: its body and its attachments are read
    # together, so a correction in the body is seen beside the attachment.
    messages: Dict[str, List[str]] = {}
    for sid in sources:
        messages.setdefault(sid.split('#')[0], []).append(sid)
    by_msg: Dict[str, List[int]] = {m: [] for m in messages}
    for i, row in enumerate(rows):
        a = row.get('_anchor')
        if not a or a.get('source') not in sources:
            blank_unpaired(row, counts)
            settle_status(row, None, counts)
            continue
        by_msg[a['source'].split('#')[0]].append(i)
    kid_names = [str(c.get('name')) for c in children or [] if c.get('name')]
    max_calls = getattr(reader, 'max_calls', MAX_CALLS_PER_LETTER)
    budget = getattr(reader, 'time_budget', TIME_BUDGET_SECONDS)
    before_call = getattr(reader, 'before_call', None)
    matcher = getattr(reader, 'match', None)
    started = time.monotonic()
    calls = 0
    left_out: List[dict] = []
    seen_messages: List[tuple] = []

    def _may_call():
        if max_calls is not None and calls >= max_calls:
            return 'call cap'
        if budget is not None and time.monotonic() - started > budget:
            return 'time budget'
        if before_call is not None:
            try:
                if not before_call():
                    return 'send window'
            except Exception:  # noqa: BLE001
                return 'send window check failed'
        return ''

    # The emails the letter's rows cite are read first; the rest after, so
    # the call cap never takes a cited email's check away.
    order = sorted(by_msg, key=lambda m: (0 if by_msg[m] else 1))
    for mid in order:
        idxs = by_msg[mid]
        sids = sorted(messages[mid], key=lambda x: ('#' in x, x))
        parts_text, offsets, pos = [], {}, 0
        for sid in sids:
            offsets[sid] = pos
            parts_text.append(sources[sid]['text'])
            pos += len(sources[sid]['text']) + 2
        text = '\n\n'.join(parts_text)
        if not text.strip():
            continue
        body = sources[sids[0]]

        def _sent_for(p, _sids=sids, _offs=offsets):
            sid = max((x for x in _sids if _offs[x] <= p), key=lambda x: _offs[x])
            return fc.sent_at(sources[sid], p - _offs[sid])
        why = 'email too long to read whole' if len(text) > SECTION_MAX_CHARS else _may_call()
        raw = None
        if why:
            counts['reader_skipped_parts'] = int(counts.get('reader_skipped_parts', 0)) + 1
            counts.setdefault('reader_skip_reasons', []).append(why)
        else:
            calls += 1
            parts = []
            for sid in sids:
                for p0, d in (sources[sid].get('sections') or [(0, sources[sid].get('sent'))]):
                    parts.append({'starts_with': _norm(text[offsets[sid] + p0:offsets[sid] + p0 + 70]),
                                  'sent': d.isoformat() if d else None})
            try:
                raw = reader({'section': text, 'sent': body['sent'].isoformat() if body.get('sent') else None,
                              'parts': parts, 'subject': body.get('subject') or '', 'kids': kid_names})
                counts['reader_calls'] = int(counts.get('reader_calls', 0)) + 1
            except Exception as exc:  # noqa: BLE001
                print(f'[fact-reader] call failed (agrees with nothing): {type(exc).__name__}')
                counts['reader_failed_calls'] = int(counts.get('reader_failed_calls', 0)) + 1
                counts.setdefault('reader_failures', []).append(type(exc).__name__)
                if isinstance(exc, ReaderTruncated):
                    counts['reader_truncated'] = int(counts.get('reader_truncated', 0)) + 1
        inventory = raw.get('inventory') if isinstance(raw, dict) else None
        if not isinstance(inventory, list):
            for i in idxs:
                compare_row(rows[i], {'_unreadable': True}, counts)
            continue
        entries = verify_entries(inventory, text, 0, len(text), body.get('sent'), sent_for=_sent_for)
        prefixes = prefix_words(children, body.get('sender') or '')
        for e in entries:
            e['_kid_names'] = kid_names
            e['_cond_srcs'] = []
            for loc in e.get('_cond_locs') or []:
                sid = max((x for x in sids if offsets[x] <= loc[0]), key=lambda x: offsets[x])
                e['_cond_srcs'].append((sid, loc[0] - offsets[sid], loc[1] - offsets[sid]))
            e['_alternates'] = []
            for a in e.get('_alternates_raw') or []:
                loc = a['_loc']
                sid = max((x for x in sids if offsets[x] <= loc[0]), key=lambda x: offsets[x])
                e['_alternates'].append({'kind': a['kind'], 'date': a['date'], 'quote': a['quote'],
                                         'source': sid, 'start': loc[0] - offsets[sid],
                                         'end': loc[1] - offsets[sid]})
        counts['reader_entries'] = int(counts.get('reader_entries', 0)) + len(entries)
        for e in entries:
            # Each entry keeps its own part's sent day and whether it sits
            # in a quoted or forwarded part.
            e['_sent'] = _sent_for(e['_loc'][0])
            sid = max((x for x in sids if offsets[x] <= e['_loc'][0]), key=lambda x: offsets[x])
            e['_quoted'] = fc.in_quoted_part(sources[sid], e['_loc'][0] - offsets[sid])
        seen_messages.append((mid, body.get('sent'), entries, sids, dict(offsets), prefixes))
        picks = {}
        if matcher is not None and idxs and entries and not _may_call():
            calls += 1
            try:
                got = matcher({'entries': [{'n': k, 'item': e['item'], 'what': e['what'], 'kind': e['kind']}
                                           for k, e in enumerate(entries)],
                               'rows': [{'n': j, 'label': rows[i].get('_label') or '',
                                         'kind': 'todo' if rows[i].get('_fact_copy_kind') == 'action'
                                         else 'event', 'row_index': rows[i].get('_row_index', i)}
                                        for j, i in enumerate(idxs)]})
                counts['reader_match_calls'] = int(counts.get('reader_match_calls', 0)) + 1
                for j, k in (got or {}).items():
                    try:
                        j, k = int(j), (None if k is None else int(k))
                    except (TypeError, ValueError):
                        continue
                    if 0 <= j < len(idxs):
                        picks[idxs[j]] = entries[k] if k is not None and 0 <= k < len(entries) else False
            except Exception as exc:  # noqa: BLE001
                counts['reader_failed_calls'] = int(counts.get('reader_failed_calls', 0)) + 1
                counts.setdefault('reader_failures', []).append('match:' + type(exc).__name__)
        used = set()
        for i in idxs:
            off = offsets.get(rows[i]['_anchor']['source'], 0)
            if i in picks:
                e = (match_row(rows[i], entries, chosen=picks[i], kid_names=kid_names, prefixes=prefixes)
                     if picks[i] is not False else None)
                if picks[i] is not False and e is None:
                    counts['reader_match_refused'] = int(counts.get('reader_match_refused', 0)) + 1
            else:
                e = match_row(rows[i], entries, kid_names=kid_names, prefixes=prefixes)
            if e is None:
                counts['reader_no_matching_item'] = int(counts.get('reader_no_matching_item', 0)) + 1
                compare_row(rows[i], {'_unreadable': True, '_why': 'reader_no_matching_item'}, counts)
                continue
            used.add(id(e))
            compare_row(rows[i], dict(e, _unpaired_fields=_unpaired(rows[i], e, text, offsets)), counts)
        for e in entries:
            if id(e) not in used:
                left_out.append({'what': e['what'][:160], 'kind': e['kind'], 'date': e.get('date'),
                                 'quote': e['what'][:240], 'source': mid})
    _withdrawn(rows, seen_messages, counts, kid_names)
    _newer_moves(rows, seen_messages, sources, counts, kid_names)
    if left_out:
        counts['reader_left_out'] = len(left_out)
    return left_out


_FIELD_LOC = {'date': ('date', 'date'), 'time': ('start_time', 'time'), 'amount': ('amount', 'amount')}


def _unpaired(row: dict, e: dict, text: str, offsets: dict) -> List[str]:
    """Fields whose value sits in a sentence holding two or more values of
    its kind, where the reader's own words for this item do not hold that
    value, or the reader and the writer point at different words. Both
    readers misassigning a shared sentence is no agreement."""
    import fact_copy as fc
    out = []
    for f in row.get('_facts') or []:
        if f['field'] not in _FIELD_LOC or f.get('blanked'):
            continue
        key, kind = _FIELD_LOC[f['field']]
        rloc = e['_locs'].get(key)
        if not rloc:
            continue
        lo, hi = fc.sentence_bounds(text, rloc[0])
        if fc._clusters(text, lo, hi, kind) < 2:
            continue
        off = offsets.get(f.get('source'))
        inside = e['_loc'][0] <= rloc[0] and rloc[1] <= e['_loc'][1]
        same_words = off is not None and f['start'] + off < rloc[1] and rloc[0] < f['end'] + off
        if not (inside and same_words):
            out.append(f['field'])
    return out


WITHDRAWN_NOTE = 'check: may have been withdrawn'
# A withdrawal that is really about something still owed, or about a
# reminder rather than the request itself.
_NOT_A_WITHDRAWAL_RE = re.compile(
    r"\b(?:still|you (?:will )?(?:need|have) to|please (?:pay|send|return|submit)|ignore (?:it|this|that|the reminder)|"
    r"reminder|second|duplicate|last year|previous year|outstanding|overdue|due)\b", re.I)
# Words that pick out one group or one occasion: they must be the row's
# own or the withdrawal is about someone else's request.
_SCOPE_WORD_RE = re.compile(
    r"\b(?:\d{1,2}(?:st|nd|rd|th)\s+grade|grade\s+\d{1,2}|kindergarten|pre-?k|(?:mr|mrs|ms|dr)\.?\s+[A-Z][a-z]+(?:'s)?|"
    r"class|room\s+\d+|20\d\d|last\s+year|this\s+year|zoo|museum|farm|aquarium|[A-Z][a-z]+'s)\b")


def _withdrawn(rows: List[dict], by_message: List[tuple], counts: dict, kid_names) -> None:
    """A later email that seems to withdraw a request ("sent in error; no
    payment is needed") never closes the task in this shadow: closing
    reuses the reviewed narrow-close rules of item state (PR 687) once that
    lands. Until then a withdrawal that passes every check here only adds
    a neutral check line, and the task stays active. Refused outright: a
    quoted or forwarded part, a part not newer than the request (by its
    own sent day), a request whose day is unknown, still-owed or reminder
    wording, and any grade, class, teacher, trip or year word the row does
    not have."""
    import fact_copy as fc
    for row in rows:
        if row.get('_fact_copy_kind') != 'action' or row.get('_fact_copy_state') != 'open':
            continue
        a = row.get('_anchor') or {}
        mine = a.get('source', '').split('#')[0]
        sent = next((e_.get('_sent') for mid, _d, es, *_x in by_message if mid == mine for e_ in es), None) or \
            next((d for mid, d, _es, *_x in by_message if mid == mine), None)
        if not sent:
            continue
        label = row.get('_label') or ''
        own = ' '.join([label] + [str(f.get('quote') or '') for f in row.get('_facts') or []])
        own_scope = {m.group(0).casefold() for m in _SCOPE_WORD_RE.finditer(own)}
        for mid, _d, entries, *_x in by_message:
            if mid == mine:
                continue
            for e in entries:
                if e.get('_quoted') or not e.get('_sent') or e['_sent'] <= sent:
                    continue
                words = f"{e['what']} {e.get('_status_quote') or ''}"
                if not fc._name_in(e['what'], label) or _NOT_A_WITHDRAWAL_RE.search(words):
                    continue
                scope = {m.group(0).casefold() for m in _SCOPE_WORD_RE.finditer(words)}
                if scope - own_scope:
                    continue
                if e.get('status') == 'uncertain':
                    desc = str(row.get('description') or '')
                    if WITHDRAWN_NOTE not in desc:
                        row['description'] = (desc + '; ' if desc else '') + WITHDRAWN_NOTE
                    continue
                if e.get('status') in ('done', 'no_action_needed') and e.get('asked') is False and \
                        e.get('_status_quote') and same_obligation(
                            f"{label} {' '.join(str(f.get('value') or '') for f in row.get('_facts') or [] if f['field'] == 'ask')}",
                            words, [k for k in str(row.get('child') or '').split(',') if k.strip()],
                            kid_names, same_sentence=True):
                    desc = str(row.get('description') or '')
                    if WITHDRAWN_NOTE not in desc:
                        row['description'] = (desc + '; ' if desc else '') + WITHDRAWN_NOTE
                    row['_withdrawal_seen'] = {'source': mid, 'quote': e['_status_quote']}
                    counts['reader_withdrawal_flagged'] = int(counts.get('reader_withdrawal_flagged', 0)) + 1


_NEWER_FIELDS = {'date': 'date', 'time': 'start_time', 'amount': 'amount', 'location': 'place'}


def _row_value(row: dict, field: str) -> str:
    if field == 'date':
        return str(row.get('deadline' if row.get('_fact_copy_kind') == 'action' else 'date') or '')[:10]
    if field == 'amount':
        return next((str(f.get('value')) for f in row.get('_facts') or []
                     if f['field'] == 'amount' and not f.get('blanked')), '')
    return str(row.get(field) or '')


def _differs(field: str, mine: str, theirs: str) -> bool:
    import fact_copy as fc
    if not theirs:
        return False
    if not mine:
        return False
    if field == 'date':
        return mine[:10] != theirs[:10]
    if field == 'time':
        return not fc._same_clock(mine, theirs)
    if field == 'amount':
        return _norm(fc.copy_amount(mine)[0]) != _norm(fc.copy_amount(theirs)[0])
    return _place_key(mine) != _place_key(theirs)


def _newer_moves(rows: List[dict], by_message: List[tuple], sources: Dict[str, dict],
                 counts: dict, kid_names) -> None:
    """A newer email names this item (by the reader's own words for it)
    with another day, clock, amount or place. Each changed fact is handled
    on its own. It is replaced only when the reader read the change and its
    new value sits inside the reader's own words for the item AND inside
    the reader's quote of the change ("The book fair is now Friday, October
    30"); the new value is then copied from that quote. Otherwise that fact
    is blank and the row says it may have moved. Never the old value."""
    import fact_copy as fc
    for row in rows:
        a = row.get('_anchor') or {}
        if 'start' not in a:
            continue
        mine = a.get('source', '').split('#')[0]
        here = fc.sent_at(sources.get(a.get('source')) or {}, a.get('start', 0))
        if not here:
            continue
        newest = None
        for mid, _d, entries, sids, offsets, prefixes in by_message:
            if mid == mine:
                continue
            for e in entries:
                if e.get('_quoted') or not e.get('_sent') or e['_sent'] <= here:
                    continue
                if not identity_holds(row, e, kid_names, prefixes):
                    continue
                if newest is None or e['_sent'] > newest[0]['_sent']:
                    newest = (e, sids, offsets)
        flagged = list(row.get('_newer_fields') or [])
        fields = set(flagged)
        if newest is not None:
            e = newest[0]
            for field, key in _NEWER_FIELDS.items():
                if _differs(field, _row_value(row, field), str(e.get(key) or '')):
                    fields.add(field)
        if not fields:
            continue
        changed_any = False
        for field in sorted(fields):
            done = newest is not None and _replace(row, field, newest, sources, counts)
            if not done:
                if any(f['field'] == field and not f.get('blanked') for f in row.get('_facts') or []):
                    blank_field(row, field, 'newer_message_differs', counts)
                changed_any = True
        desc = [p for p in str(row.get('description') or '').split('; ') if p]
        if changed_any:
            if NOTE['moved'] not in desc:
                desc.append(NOTE['moved'])
        else:
            row.pop('_status_unproven', None)
            desc = [p for p in desc if p != NOTE['moved']]
        row['description'] = '; '.join(desc)


def _replace(row: dict, field: str, newest: tuple, sources: Dict[str, dict], counts: dict) -> bool:
    """Copy one changed fact from the reader's verified change, or False."""
    import fact_copy as fc
    e, sids, offsets = newest
    key = _NEWER_FIELDS[field]
    loc, sloc = e['_locs'].get(key), e['_locs'].get('date_status')
    if e.get('date_status') != 'changed' or not e.get(key) or not loc or not sloc:
        return False
    if not (e['_loc'][0] <= loc[0] and loc[1] <= e['_loc'][1] and sloc[0] <= loc[0] and loc[1] <= sloc[1]):
        return False
    sid = max((x for x in sids if offsets[x] <= loc[0]), key=lambda x: offsets[x])
    st, en = loc[0] - offsets[sid], loc[1] - offsets[sid]
    wst, wen = e['_loc'][0] - offsets[sid], e['_loc'][1] - offsets[sid]
    text = sources[sid]['text']
    if not fc._ITEM_CHANGE_RE.search(text[max(0, wst):wen]):
        return False
    piece = text[st:en]
    if field == 'date':
        v, end, _single, _why = fc.quote_value('date', piece, fc.sent_at(sources[sid], st), False, e[key])
        if not v or v != str(e[key])[:10]:
            return False
    elif field == 'time':
        v = fc.quote_value('time', piece, None, writer_value=e[key])[0]
        if not v or not fc._same_clock(v, e[key]):
            return False
        v = fc._with_zone(v, {'span': {'source': sid, 'start': st, 'end': en, 'text': piece}}, sources)
    elif field == 'amount':
        v = fc.copy_amount(piece)[0]
        if not v or _norm(v) != _norm(fc.copy_amount(str(e[key]))[0]):
            return False
    else:
        v = fc.copy_place({'source': sid, 'start': st, 'end': en, 'text': piece}, sources)[0]
        if not v or _place_key(v) != _place_key(e[key]):
            return False
    facts = row.setdefault('_facts', [])
    for f in facts:
        if f['field'] == field and not f.get('blanked'):
            f['blanked'] = True
            if field == 'amount':
                row['description'] = '; '.join(p for p in str(row.get('description') or '').split('; ')
                                               if p and p != f.get('value'))
    facts.append({'field': field, 'value': v, 'role': 'newer_change', 'source': sid, 'start': st, 'end': en,
                  'quote': piece, 'series': False, 'tie': [st, en], 'writer_value': e[key] if field != 'location' else None,
                  'writer_end_value': None, 'reader_agreed': True, 'reader_value': v, 'alone': True})
    if field == 'date':
        row['deadline' if row.get('_fact_copy_kind') == 'action' else 'date'] = v
        row['end_date'] = ''
    elif field == 'amount':
        desc = [p for p in str(row.get('description') or '').split('; ') if p]
        row['description'] = '; '.join([v] + desc)
    else:
        row[field] = v
    counts[f'reader_newer_{field}_applied'] = int(counts.get(f'reader_newer_{field}_applied', 0)) + 1
    return True


def no_reader(rows: List[dict], counts: dict) -> None:
    """With no reader, nothing confirms a copied change or a copied done:
    each stays open, in the letter, with its check line."""
    for row in rows:
        blank_unpaired(row, counts)
        settle_status(row, None, counts)


# ------------------------------------------------------------- readers


def canned_reader(answer) -> Callable:
    """A fixture's reader: ``{"inventory": [...]}`` (one inventory for the
    whole letter; each part keeps the entries whose words it holds), or
    ``{"fail": true}`` for a reader that fails."""
    def _read(req):
        if not isinstance(answer, dict) or answer.get('fail'):
            raise RuntimeError('canned reader failure')
        return {'inventory': list(answer.get('inventory') or [])}
    _read.vendor = 'canned'
    if isinstance(answer, dict) and isinstance(answer.get('matches'), dict):
        # ``{"matches": {writer_row_index: entry_index_in_the_inventory}}``
        def _match(req):
            out = {}
            for r in req['rows']:
                k = answer['matches'].get(str(r['row_index']))
                if k is None:
                    out[r['n']] = None
                    continue
                target = (answer.get('inventory') or [])[int(k)]
                hit = next((e['n'] for e in req['entries'] if e['what'] ==
                            str((target.get('quotes') or {}).get('what') or target.get('what'))[:240]), None)
                out[r['n']] = hit
            return out
        _read.match = _match
    return _read


def build_prompt(req: dict) -> str:
    """Pass 1 only: the reader is shown the email part and its send day,
    never the writer's rows, labels or chosen words."""
    parts = req.get('parts') or []
    part_lines = '\n'.join(
        f'- the part starting "{p["starts_with"]}" was sent {p["sent"] or "on an unknown day"}'
        for p in parts[1:])
    return f"""You read one email for a parent's school-week letter.
Read ONLY the email below. It was sent {req['sent'] or 'on an unknown day'}.
{('Its forwarded or quoted parts have their own send days:' + chr(10) + part_lines + chr(10)) if part_lines else ''}Count relative days ("this Friday", "tomorrow") from the send day of the
part the words sit in. If that day is unknown, a relative day has no date.
A reply above a quoted original can change it ("cancelled", "moved").
Kids on file: {', '.join(req['kids']) or '(none)'}.

List EVERY event and EVERY obligation (something a parent is asked to do)
this email supports. Keep separate things separate: two activities,
an event and its sign-up deadline, two occurrences, two children. For each
one give, from this email only:
- item: its short name as the email writes it ("Book fair", "Book fair
  setup"); two different things never share one name.
- what: the exact words that name it (copied), as short as you can.
- kind: event or todo.
- status: open, cancelled, postponed, moved, tentative (not final:
  "tentatively", "TBA", "to be confirmed"), uncertain (you cannot tell, or it
  applies to some people only), done or no_action_needed (already handled).
- date and end_date (YYYY-MM-DD) of THIS item as it stands NOW: the latest
  day the email states for it (after any correction or move), the event's
  own day or the to-do's deadline. Never a rain date, an "if" day, an old
  day, a booking day, an opening day or a season's last day. null when not
  stated as one day.
- date_status: "stated", or "changed" when the email says it moved or was
  corrected (with the new day in date, or date null if the new day is not
  clear). Quote the words under "date_status".
- alternates: any rain date or conditional day, as
  [{{"kind": "rain_date"|"conditional", "date": "YYYY-MM-DD", "quote": "exact words"}}].
  These are never the item's date.
- start_time and end_time ("4:00 PM"), zone exactly as written near that
  clock, place, amount ("$15"), kids (registered kids it is for, [] if none),
  conditions (exact words of any "only if", "for the U8 team only", what to
  wear or bring), asked (todos: true if the parent is asked to do it, false
  if optional, not needed or paid by someone else).
For every value, put the exact words that state it in "quotes" under the
same key. The words must be about THIS item. No quote, no value.

Return STRICT JSON only:
{{"inventory": [{{"item": str, "what": str, "kind": "event|todo", "status": str|null,
  "date": str|null, "end_date": str|null, "date_status": str,
  "alternates": [{{"kind": str, "date": str, "quote": str}}], "start_time": str|null,
  "end_time": str|null, "zone": str|null, "place": str|null,
  "amount": str|null, "kids": [str]|null, "conditions": [str],
  "asked": bool|null, "quotes": {{"what": str, "status": str, "date": str, "date_status": str,
  "end_date": str, "start_time": str, "end_time": str, "zone": str,
  "place": str, "amount": str, "kids": str}}}}]}}

EMAIL (subject: {req['subject']}):
{req['section']}
"""


class ReaderTruncated(ValueError):
    """The reader's answer was cut off at its output limit. A cut-off
    inventory is never repaired into a complete one: the email agrees with
    nothing and the cut is counted."""


def _truncated(resp) -> bool:
    if str(getattr(resp, 'stop_reason', '') or '').lower() in ('max_tokens', 'length'):
        return True
    raw = getattr(resp, '_raw', None)
    try:
        return str(raw.choices[0].finish_reason or '').lower() == 'length'
    except Exception:  # noqa: BLE001
        return False


def build_match_prompt(req: dict) -> str:
    """Pass 2: after the inventory exists, which entry is each writer row.
    Code accepts a pick only when the evidence places that entry at the row."""
    entries = '\n'.join(f'{e["n"]}. ({e["kind"]}) {e.get("item") or ""}: "{e["what"]}"'
                        for e in req['entries'])
    rows = '\n'.join(f'{r["n"]}. ({r["kind"]}) {r["label"]}' for r in req['rows'])
    return f"""Here is the list of events and obligations one email supports:
{entries}

And here are rows a writer proposed:
{rows}

For each row, which ONE entry is the same thing (same activity, same
occurrence, same child, same obligation)? If none is clearly the same,
say null. Never pair two different things that share a word.

Return STRICT JSON only: {{"matches": [{{"row": 0, "entry": 0}}]}}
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
        _account(resp)
        if _truncated(resp):
            raise ReaderTruncated('the reader\'s answer was cut off at its output limit')
        data = od._extract_json(od._response_text(resp))
        inventory = data.get('inventory') if isinstance(data, dict) else None
        if not isinstance(inventory, list):
            raise ValueError('second reader: unreadable answer')
        return {'inventory': inventory}

    def _account(resp):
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

    def _match(req):
        prompt = build_match_prompt(req)
        resp = od._messages_create(
            client, **od._oneshot_create_kwargs(model, prompt, max_tokens=2000))
        od._log_oneshot_call(resp, 'fact_reader.match', model, user_id)
        _account(resp)
        if _truncated(resp):
            raise ReaderTruncated('the match answer was cut off at its output limit')
        data = od._extract_json(od._response_text(resp))
        pairs = data.get('matches') if isinstance(data, dict) else None
        if not isinstance(pairs, list):
            raise ValueError('second reader: unreadable match')
        out = {}
        for p in pairs:
            if isinstance(p, dict):
                out[p.get('row')] = p.get('entry')
        return out

    _read.match = _match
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
