"""The answer key: real delivered letters, frozen, checked on every change.

Founder 2026-10-02 ("Yes we want that"), after the Sept 30 repeat fix nearly
hid Meg Roth's Walnut Grove closure and the only thing that caught it was a
replay somebody remembered to run by hand. When we fix one thing we sometimes
break another; this catches that before a parent sees it.

How it works, in plain words:

* ``tests/fixtures/letter_answer_key/letters.json`` holds the rows of real
  letters as Gmail showed them (read off Resend HTML), with each family
  known only by a label and nothing that identifies them (see Privacy).
* Each saved letter also holds its ANSWER: which rows print and which rows
  leave as a repeat, beside which kept row.
* ``tests/test_letter_answer_key.py`` runs the renderer's own "say it once"
  passes (``letter_standard.one_fact_one_row``, the same function the
  renderer calls) on every saved letter and fails if any row prints that
  used to leave, or leaves that used to print, or folds into a different row.
* A short hand-checked list of facts that must always come out a certain way
  sits beside it (``must.json``): a row that must print, two rows that must
  become one.

A change that SHOULD move a row (a real repeat newly caught) is approved by a
person reading the difference and saving the new answer:

    python letter_answer_key.py diff     # what changed, row by row
    python letter_answer_key.py approve  # save today's output as the answer

Adding letters (one Resend ``get-email`` dump per file, HTML part only):

    python letter_answer_key.py add dump1.txt dump2.txt ...

Privacy: no address, link, phone number, email address, @handle or long
account number is saved; real kid names become stand-in names and the
family's surname becomes "Family" before anything is written.

What it does NOT yet check (say so before leaning on it): the school names a
family registered (the renderer reads them from the roster; the key only
knows the places published calendars name), whether two rows came from the
same email (it treats every row as its own source, so the looser
same-source folds never fire), dates, kid tags, the to-do layout, and what
the writer chose to write. No saved letter currently exercises the bare
calendar-copy or canceled-original passes; their own tests cover them.

Nothing here sends, stores customer data elsewhere, or touches a database.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import date, datetime
from typing import Dict, List, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURE_DIR = os.path.join(HERE, 'tests', 'fixtures', 'letter_answer_key')
LETTERS_PATH = os.path.join(FIXTURE_DIR, 'letters.json')
MUST_PATH = os.path.join(FIXTURE_DIR, 'must.json')

# Link kinds a row can carry; everything else about a link (ids, tokens,
# the family's user id) is dropped before anything is saved.
LINK_EMAIL = 'email'            # dailynest.io/email/... (a proven source)
LINK_SEARCH = 'gmail_search'    # a Gmail subject search
LINK_CURATED = 'curated'        # a hand-added row (admin manual add)
LINK_CALENDAR = 'calendar'      # published school calendar
LINK_SOURCE = 'source'          # published calendar page / PDF


def _link_kind(links) -> str:
    for href, text in links or []:
        t = (text or '').strip().lower()
        h = href or ''
        if t == 'see calendar':
            return LINK_CALENDAR
        if t == 'see source':
            return LINK_SOURCE
        if t == 'see email':
            if 'admin%20manual%20add' in h or 'admin+manual+add' in h:
                return LINK_CURATED
            if 'dailynest.io/email/' in h:
                return LINK_EMAIL
            if 'mail.google.com' in h:
                return LINK_SEARCH
    return ''


_EMAIL_RE = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')
_URL_RE = re.compile(r'(?i)\b(?:https?://|www\.)\S+|\b[\w-]+\.(?:com|org|net|co|gle|ly|io|edu|us)/\S*')
_PHONE_RE = re.compile(r'(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)')
_HANDLE_RE = re.compile(r'(?<![\w.])@[A-Za-z][\w.]{2,}')
_LONG_NUMBER_RE = re.compile(r'(?<![\d:])\d{5,}(?![\d:])')

# Stand-in first names for real kids. A kid's real name is never saved; the
# same real name always becomes the same stand-in, so a family's letters
# still agree with each other and the comparator still sees a kid's name.
STAND_IN_NAMES = (
    'Avery', 'Bennett', 'Callum', 'Dahlia', 'Ellis', 'Finley', 'Greer',
    'Hollis', 'Imogen', 'Jasper', 'Keaton', 'Linden', 'Marlowe', 'Nolan',
    'Oakley', 'Perrin', 'Quincy', 'Rowan', 'Sloane', 'Tobin', 'Umber',
    'Vesper', 'Wilder', 'Xavi', 'Yardley', 'Zephyr', 'Arden', 'Briar',
    'Cassius', 'Delphine', 'Emrys', 'Fenwick', 'Gideon', 'Harlow', 'Ingram',
    'Juniper', 'Kestrel', 'Lennox', 'Merritt', 'Niven', 'Orrin', 'Pippin',
    'Rhodes', 'Saffron', 'Thatcher', 'Ulric', 'Valen', 'Wrenley', 'Yates',
)


def _stand_in(real: str, taken: set) -> str:
    import hashlib
    n = int(hashlib.sha256(real.strip().lower().encode()).hexdigest(), 16)
    for k in range(len(STAND_IN_NAMES)):
        name = STAND_IN_NAMES[(n + k) % len(STAND_IN_NAMES)]
        if name not in taken:
            return name
    return 'Kid%d' % len(taken)


def _scrub(text: str, swaps=()) -> str:
    """No email address, link, phone number, @handle, account or invoice
    number is saved, the family's or anyone else's; real kid names and the
    family's own surname are swapped for stand-ins."""
    t = _EMAIL_RE.sub('[email]', text or '')
    t = _URL_RE.sub('[link]', t)
    t = _PHONE_RE.sub('[phone]', t)
    t = _HANDLE_RE.sub('[handle]', t)
    t = _LONG_NUMBER_RE.sub('[number]', t)
    for real, fake in swaps:
        t = re.sub(r'(?i)\b%s\b' % re.escape(real), fake, t)
    return t


def _swaps_for(rows: List[dict], address: str = '') -> List[Tuple[str, str]]:
    """Real kid name -> stand-in, plus the family's surname (read off the
    address the letter went to, which is itself never saved) -> 'Family'."""
    kids = []
    for r in rows:
        for k in r.get('kids') or []:
            for part in re.split(r'\s*,\s*', k):
                part = part.strip()
                if part and part.lower() not in ('family', 'everyone', 'all', 'both') \
                        and part not in kids:
                    kids.append(part)
    taken, swaps = set(), []
    # Longest first, so "Stevie Rose" is swapped before "Stevie".
    for real in sorted(kids, key=len, reverse=True):
        fake = _stand_in(real, taken)
        taken.add(fake)
        swaps.append((real, fake))
        first = real.split()[0]
        if first != real and len(first) >= 3 and all(first != a for a, _ in swaps):
            swaps.append((first, fake))
    local = (address or '').split('@')[0]
    for piece in re.split(r'[._+\d-]+', local):
        if len(piece) >= 4 and piece.lower() not in {s.lower() for s, _ in swaps}:
            swaps.append((piece, 'Family'))
    return swaps


def _has_real_id(r) -> bool:
    rid = str(r.get('id') or '')
    if re.fullmatch(r'x\d+', rid):
        # A hand transcription invented the id; fall back to how the
        # renderer draws calendar rows (no Hide button, no stored id).
        return _link_kind(r.get('links')) not in (LINK_CALENDAR, LINK_SOURCE)
    return bool(rid)


def rows_from_html(html: str, sent_at: datetime, letter_day: date = None,
                   address: str = '') -> Tuple[str, List[dict]]:
    """The rows a parent saw, as plain facts, with nothing that identifies
    the family. Returns ``(letter_day, rows)``."""
    import letter_standard as ls
    letter = ls.parse(html, sent_at=sent_at, letter_day=letter_day)
    rows = []
    for r in letter['rows']:
        if r.get('in_hidden_footer'):
            continue
        rows.append({
            'kind': r['kind'],
            'title': r.get('title') or '',
            'date': r.get('date') or '',
            'end_date': r.get('end_date') or '',
            'time': r.get('time') or '',
            'kids': list(r.get('kids') or []),
            'description': r.get('description') or '',
            'link': _link_kind(r.get('links')),
            'compact': bool(r.get('compact')),
            # Whether the row carried a stored id (its Hide button). A bare
            # published-calendar copy has none, and one pass reads that.
            'has_id': _has_real_id(r),
        })
    swaps = _swaps_for(rows, address)
    for r in rows:
        r['title'] = _scrub(r['title'], swaps)
        r['description'] = _scrub(r['description'], swaps)
        r['kids'] = [_scrub(k, swaps) for k in r['kids']]
    day = letter['letter_day'].isoformat() if letter.get('letter_day') else ''
    return day, rows


def render_rows(saved: List[dict]) -> Tuple[List[dict], List[dict]]:
    """Saved rows -> the dicts the renderer hands its passes. Each dict keeps
    ``_key`` (its index in the saved letter) so results can be compared."""
    events, actions = [], []
    for i, r in enumerate(saved):
        detail = r.get('description') or ''
        loc = ''
        if ' · ' in detail:
            head, rest = detail.split(' · ', 1)
            if len(head) <= 80:
                loc, detail = head.strip(), rest.strip()
        d = {
            '_key': i,
            'kind': r['kind'],
            'title': r['title'],
            'task': r['title'],
            'date': r['date'] if r['kind'] == 'event' else '',
            'deadline': r['date'] if r['kind'] == 'action' else '',
            'end_date': r.get('end_date') or '',
            'time': (r.get('time') or '').split(' to ')[0].strip(),
            'child': ','.join(r.get('kids') or []),
            'location': loc,
            'description': detail,
        }
        link = r.get('link') or ''
        if (link in (LINK_CALENDAR, LINK_SOURCE)
                or 'published school calendar' in (r.get('description') or '').lower()):
            d['_school_calendar'] = True
            d['source'] = 'school_calendar'
            d['school_calendar_key'] = (loc or 'calendar').casefold()
        if r.get('has_id', True):
            d['id'] = 'r%d' % i
        if link == LINK_CURATED:
            d['source_sender'] = 'admin manual add'
        if link == LINK_EMAIL:
            d['source_email_id'] = 'src-r%d' % i
        (events if r['kind'] == 'event' else actions).append(d)
    return events, actions


def answer(letter: dict) -> dict:
    """What the renderer does to one saved letter today:
    ``{'prints': [row keys], 'leaves': {gone_key: kept_key}}``."""
    import letter_standard as ls
    events, actions = render_rows(letter['rows'])
    events, actions, dropped = ls.one_fact_one_row(
        events, actions, letter.get('kid_names') or [], letter.get('org_names') or [])
    prints = sorted(r['_key'] for r in list(events) + list(actions))
    leaves = {str(g['_key']): k.get('_key') for g, k in dropped}
    return {'prints': prints, 'leaves': leaves}


def kid_and_org_names(rows: List[dict]) -> Tuple[List[str], List[str]]:
    """What the renderer would get from the roster, read off the letter
    itself: the kid pills, and the places published calendars name."""
    kids = sorted({k for r in rows for k in (r.get('kids') or [])
                   if k.strip() and k.strip().lower() not in ('family', 'everyone', 'all', 'both')})
    orgs = set()
    for d in render_rows(rows)[0]:
        if d.get('_school_calendar') and d.get('location'):
            orgs.add(d['location'])
    return kids, sorted(orgs)


def load_letters() -> List[dict]:
    with open(LETTERS_PATH) as f:
        return json.load(f)['letters']


def save_letters(letters: List[dict]) -> None:
    os.makedirs(FIXTURE_DIR, exist_ok=True)
    payload = {
        'about': ('Real delivered DailyNest letters (rows read off Resend HTML), '
                  'addresses replaced by labels, links reduced to their kind. '
                  'See letter_answer_key.py.'),
        'letters': letters,
    }
    with open(LETTERS_PATH, 'w') as f:
        json.dump(payload, f, indent=1, ensure_ascii=False, sort_keys=False)
        f.write('\n')


def load_must() -> dict:
    with open(MUST_PATH) as f:
        return json.load(f)


def find_letter(letters, label):
    for L in letters:
        if L['label'] == label:
            return L
    raise KeyError('no saved letter labelled %r' % label)


def find_row(letter, title, day='', detail=''):
    """Index of the one row whose title contains ``title`` (on ``day``, and
    whose detail contains ``detail``, when given)."""
    hits = [i for i, r in enumerate(letter['rows'])
            if title.lower() in (r.get('title') or '').lower()
            and (not day or r.get('date') == day)
            and (not detail or detail.lower() in (r.get('description') or '').lower())]
    if len(hits) != 1:
        raise LookupError('%s: %d rows match %r %s %r'
                          % (letter['label'], len(hits), title, day, detail))
    return hits[0]


def differences(letter: dict) -> List[str]:
    """Plain-English lines for every row whose fate changed."""
    want, got = letter['answer'], answer(letter)
    out = []
    rows = letter['rows']

    def show(i):
        r = rows[int(i)]
        bits = [r.get('date') or 'no date', r.get('time') or '', ','.join(r.get('kids') or [])]
        return '%r (%s)' % (r['title'], ' '.join(b for b in bits if b))

    for i in sorted(set(want['prints']) - set(got['prints'])):
        kept = got['leaves'].get(str(i))
        out.append('NOW HIDDEN  %s  beside %s' % (show(i), show(kept) if kept is not None else '?'))
    for i in sorted(set(got['prints']) - set(want['prints'])):
        out.append('NOW SHOWN   %s  (used to fold into %s)' % (show(i), show(want['leaves'].get(str(i)))))
    for g in sorted(set(want['leaves']) & set(got['leaves']), key=int):
        if want['leaves'][g] != got['leaves'][g]:
            out.append('MOVED       %s  now folds into %s, not %s' % (
                show(g), show(got['leaves'][g]), show(want['leaves'][g])))
    return out


def _parse_resend_dump(text: str):
    to = re.search(r'- To: (\S+)', text).group(1)
    created = re.search(r'- Created: (\S+ \S+)', text).group(1)
    html = text.split('--- HTML Content ---', 1)[1]
    sent = datetime.fromisoformat(created.replace(' ', 'T')[:19] + '+00:00')
    return to.lower(), sent, html


def _family_label(letters, kids, sent_to_label):
    """Same family -> same label. A family is known by the address the
    letter went to (kept in memory only, never saved) or, across runs, by its
    kids' names. A household with no kid pill gets a new label."""
    if sent_to_label:
        return sent_to_label
    if kids:
        for L in letters:
            if set(L.get('kid_names') or []) == set(kids):
                return L['label'].split(' ')[0]
    used = {L['label'].split(' ')[0] for L in letters}
    n = 1
    while 'family-%02d' % n in used:
        n += 1
    return 'family-%02d' % n


def add_letter(letters, to, sent, html, by_address, letter_day=None):
    """Add one delivered letter. ``by_address`` maps an address to its label
    for this run only. Returns the new letter, or None for a copy already
    saved (a co-parent gets the same letter)."""
    day, rows = rows_from_html(html, sent, letter_day, address=to)
    kids, orgs = kid_and_org_names(rows)
    for L in letters:
        if L['letter_day'] == day and L['rows'] == rows:
            by_address.setdefault(to, L['label'].split(' ')[0])
            return None
    fam = _family_label(letters, kids, by_address.get(to))
    by_address[to] = fam
    label = '%s %s' % (fam, day)
    n = 2
    while any(L['label'] == label for L in letters):
        label = '%s %s #%d' % (fam, day, n)
        n += 1
    letter = {'label': label, 'letter_day': day, 'kid_names': kids,
              'org_names': orgs, 'rows': rows}
    letter['answer'] = answer(letter)
    letters.append(letter)
    return letter


def add_letters(paths: List[str]) -> int:
    letters = load_letters() if os.path.exists(LETTERS_PATH) else []
    by_address, added = {}, 0
    for p in paths:
        to, sent, html = _parse_resend_dump(open(p).read())
        if add_letter(letters, to, sent, html, by_address):
            added += 1
    save_letters(letters)
    return added


def main(argv):
    cmd = argv[1] if len(argv) > 1 else 'diff'
    if cmd == 'add':
        print('added %d letters' % add_letters(argv[2:]))
        return 0
    letters = load_letters()
    changed = 0
    for L in letters:
        lines = differences(L)
        if lines:
            changed += 1
            print(L['label'])
            for line in lines:
                print('   ' + line)
    if cmd == 'approve':
        for L in letters:
            L['answer'] = answer(L)
        save_letters(letters)
        print('saved today\'s output as the answer for %d letters (%d had changed)'
              % (len(letters), changed))
        return 0
    print('%d of %d letters changed' % (changed, len(letters)))
    return 1 if changed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
