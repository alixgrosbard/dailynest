"""A place in a letter must be written in that event's own email.

Fri Oct 16: 7 of 56 families got a wrong place. Three ways it happened:

* The writer's location was the sender's street address, which appears
  only under the signature, the mailing block, or unsubscribe.
* The writer's location was the school's name, while the event named a
  spot of its own ("84th sidewalk", "Alumni Field").
* A drop-off place and a pick-up place were collapsed into the pick-up,
  so the parent lost the place she needs first.

This module asks, row by row, in code, using only the emails already
gathered for THIS letter:

  1. Cut the sender's own signature or mailing block, and only that.
     It has to sit after the event's own passage, and it has to be the
     sender's sign-off or the school's own mailing lines. A sign-off
     that comes after a venue does not make that venue a footer. A
     school name earlier in the note does not either. A preview line
     is not the note when the body is there. A place has to be written
     in the event's own passage.
  2. When the event's own lines name a spot, the location has to be
     that spot. A route ("via Tibbett") does not beat a named venue.
  3. A location that is only a registered school name is kept when the
     event's own lines name the school. Otherwise it is cleared, or
     replaced with the spot the event named.
  4. A location whose words are not in the body at all is cleared.
     No venue stated means an empty location. Never a guess.
  5. Drop-off and pick-up on the same event both stay, drop-off first.
  6. A second row that existed only to carry the footer address is
     dropped once the real row already has the event. Same email, same
     child, and the same clock. A nearby time or a shared title is not
     enough, so two children's conferences both stay.

Nothing here is remembered. No module-level cache, no school directory,
no other family's mail. A row whose email is not in this letter is left
exactly as the writer wrote it. A published school-calendar row is left
alone: that location is the school day, not a guess from a footer.

Fail-open: one bad row does not change its neighbors.
"""

import re

_STOP = frozenset(
    'a an the at of and or for to in on from via with by st street ave '
    'avenue rd road dr drive ln lane pl place blvd court ct way'.split())

_MONTH = (
    r'(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|'
    r'aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)')
_WEEKDAY = (
    r'(?:mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|'
    r'sat(?:urday)?|sun(?:day)?)')

_FOOTER_MARK_RE = re.compile(
    r'(?i)(?:\bunsubscribe\b|\bview (?:this )?(?:email|message) in\b|'
    r"\byou(?:'re| are) receiving this\b|\bthis (?:email|message) was sent\b|"
    r'\bour mailing address\b|\bto stop receiving\b|'
    r'\bmanage (?:your )?(?:email )?preferences\b|'
    r'\bupdate (?:your )?preferences\b|\ball rights reserved\b|'
    r'\bprivacy policy\b|\bsent from my (?:iphone|ipad|android)\b|'
    r'\bemail preferences\b)')
_SIGN_OFF_RE = re.compile(
    r'(?i)^\s*(?:best|thanks|thank you|warmly|sincerely|regards|cheers|'
    r'yours truly|fondly),?\s*$')
_STREET_RE = re.compile(
    r'(?i)\b\d{1,6}\s+[A-Za-z0-9.\'#-]+(?:\s+[A-Za-z0-9.\'#-]+){0,5}\s+'
    r'(?:street|st|avenue|ave|road|rd|boulevard|blvd|drive|dr|lane|ln|'
    r'place|pl|court|ct|way|terrace|ter|parkway|pkwy|circle|cir)\b\.?')
_CITY_ZIP_RE = re.compile(
    r'(?i)\b[A-Za-z][A-Za-z.\'-]+(?:\s+[A-Za-z][A-Za-z.\'-]+)*,?\s+'
    r'[A-Z]{2}\s+\d{5}(?:-\d{4})?\b')
_PHONE_RE = re.compile(r'(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}')
_EVENTISH_RE = re.compile(
    r'(?i)\b(?:drop[\s-]?off|pick[\s-]?up|parade|havdalah|shabbat|practice|'
    r'class|game|party|rsvp|please|join|meet|arrive|bring|wear|field|gym|'
    r'auditorium|cafeteria|sidewalk|picnic|service|ceremony)\b')
_WHEN_RE = re.compile(
    r'(?i)^(?:' + _WEEKDAY + r'\.?|'
    r'\d{4}-\d{2}-\d{2}|'
    r'(?:' + _MONTH + r'\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:\s*,?\s*\d{4})?)|'
    r'(?:\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)?'
    r'(?:\s*[-–—]+\s*\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)?)?))$'
)
_CLOCK_RE = re.compile(r'(?i)\b(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)\b')
_DROP_RE = re.compile(
    r'(?i)\bdrop[\s-]?off\b[^.\n]{0,100}?\bat\s+(.+?)(?:\.|$)')
_PICK_RE = re.compile(
    r'(?i)\bpick[\s-]?up\b[^.\n]{0,100}?\bat\s+(.+?)(?:\.|$)')
_AT_RE = re.compile(r'\bat\s+(?:the\s+)?([A-Za-z0-9][^,.\n(;]{1,60})')
_WORD_RE = re.compile(r"[a-z0-9']+")
_TAG_RE = re.compile(r'(?i)<br\s*/?>|</p>|</div>|</tr>|</li>')
_HTML_RE = re.compile(r'<[^>]+>')


def _plain(text):
    text = str(text or '')
    text = _TAG_RE.sub('\n', text)
    text = _HTML_RE.sub(' ', text)
    text = text.replace('&nbsp;', ' ').replace('&amp;', '&')
    text = text.replace('&#39;', "'").replace('&quot;', '"')
    return text


def distinctive_tokens(text):
    out = []
    for tok in _WORD_RE.findall(str(text or '').lower()):
        if tok in _STOP:
            continue
        if len(tok) < 2:
            continue
        out.append(tok)
    return out


def _word_in(token, blob):
    return re.search(
        r'(?<![a-z0-9])' + re.escape(token) + r'(?![a-z0-9])', blob) is not None


def grounded(location, body):
    """Every distinctive word of `location` is a word in `body`."""
    toks = distinctive_tokens(location)
    if not toks:
        return False
    blob = str(body or '').lower()
    return all(_word_in(tok, blob) for tok in toks)


def _same_place(left, right):
    a, b = set(distinctive_tokens(left)), set(distinctive_tokens(right))
    if not a or not b:
        return False
    return a <= b or b <= a


def _clean_place(text):
    text = re.sub(r'\([^)]*\)', ' ', str(text or ''))
    text = re.sub(
        r'(?i)\b\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)\b', ' ', text)
    text = ' '.join(text.split()).strip(' ,;:-.')
    return text


def _is_when(chunk):
    return _WHEN_RE.match(' '.join(str(chunk or '').split())) is not None


# A sentence ("Picture day is Friday") is not a venue. "at WSCAH" still is.
_PROSE_RE = re.compile(
    r'(?i)\b(?:is|are|was|were|will|please|send|wear|bring|join|have|has|'
    r'meets?|moves?)\b')
_NOT_A_PLACE = frozenset(
    'noon morning afternoon evening tonight today tomorrow week weekend '
    'am pm'.split())


def _ok_place(text):
    text = _clean_place(text)
    if not text or len(text) < 2 or len(text) > 60:
        return ''
    low = ' ' + text.lower() + ' '
    if ' via ' in low:
        return ''
    if _PROSE_RE.search(text):
        return ''
    if len(text.split()) > 8 or _is_when(text):
        return ''
    if not re.search(r'[A-Za-z0-9]', text):
        return ''
    toks = distinctive_tokens(text)
    if not toks or set(toks) <= _NOT_A_PLACE:
        return ''
    return text


def _eventish(line):
    return _EVENTISH_RE.search(line or '') is not None


def _footerish(line):
    if _eventish(line):
        return False
    if _FOOTER_MARK_RE.search(line or ''):
        return True
    return _contact_line(line)


def _contact_line(line):
    if _eventish(line):
        return False
    if (_STREET_RE.search(line) or _CITY_ZIP_RE.search(line)
            or _PHONE_RE.search(line) or _SIGN_OFF_RE.match(line)):
        return True
    if re.search(r'(?i)\b(?:facebook|instagram|twitter|linkedin)\b', line):
        return True
    if re.search(r'https?://|www\.', line) and len(line) < 90:
        return True
    if re.search(r'@', line) and len(line) < 80:
        return True
    return False


def _short_org_line(line):
    line = (line or '').strip()
    if not line or len(line) > 60 or _eventish(line):
        return False
    if any(ch.isdigit() for ch in line):
        return False
    return len(line.split()) <= 6


def _note_text(email):
    """The subject and the body. The preview is not part of that.

    A preview pasted on after the body sits under the footer and was
    keeping the school's street in the event's passage. The preview is
    the note only when the body itself is missing.
    """
    if not isinstance(email, dict):
        return ''
    subject = str(email.get('subject') or '').strip()
    body = str(email.get('body') or '').strip()
    if not body:
        body = str(email.get('snippet') or '').strip()
    return '\n'.join(part for part in (subject, body) if part)


def split_body(text):
    """Return (body, footer). Header 'view in browser' stays in the body.

    The footer is the sender's signature or mailing block after the
    event. A sign-off ends that block: the venue above the sign-off
    stays. A street, a city, and a ZIP never prove a footer alone.
    """
    text = _plain(text)
    lines = text.splitlines()
    if not lines:
        return '', ''
    offsets, pos = [], 0
    for line in lines:
        offsets.append(pos)
        pos += len(line) + 1
    total = max(len(text), 1)
    cut = None
    for i, line in enumerate(lines):
        if not _FOOTER_MARK_RE.search(line) or _eventish(line):
            continue
        if offsets[i] < 500 and offsets[i] < total * 0.25:
            continue
        cut = i
        break
    trail = _trailing_start(lines)
    if trail is not None and (cut is None or trail < cut):
        cut = trail
    if cut is None:
        return text, ''
    return text[:offsets[cut]], text[offsets[cut]:]


def _sender_signature(line):
    """A sign-off, a phone, an email, or an unsubscribe line.

    A street, a city, a ZIP, or a short name above them is an address.
    That shape is how a venue is written. It is not sender evidence.
    """
    if _SIGN_OFF_RE.match(line or ''):
        return True
    if _PHONE_RE.search(line or ''):
        return True
    if _FOOTER_MARK_RE.search(line or ''):
        return True
    if re.search(r'(?i)\b(?:facebook|instagram|twitter|linkedin)\b', line or ''):
        return True
    if re.search(r'https?://|www\.', line or '') and len(line or '') < 90:
        return True
    if re.search(r'@', line or '') and len(line or '') < 80 and not _STREET_RE.search(line or ''):
        return True
    return False


def _trailing_name_line(line):
    """A short signature name. A sentence or "at the venue" is the event."""
    if not _short_org_line(line):
        return False
    if _PROSE_RE.search(line or ''):
        return False
    if re.search(r'(?i)\bat\b', line or ''):
        return False
    return True


def _trailing_start(lines):
    """Index of the sender's trailing signature or mailing block, or None.

    Walks up from the bottom. A sign-off is the top of that block: the
    venue written above the sign-off is the event, so the walk stops
    there. A name, a street, and a city are not evidence. The school's
    name has to be on this block, not earlier in the note.
    """
    i = len(lines) - 1
    start = None
    saw_sender = False
    names = 0
    while i >= 0:
        raw = lines[i].strip()
        if not raw:
            i -= 1
            continue
        # The sign-off is the sender's own signature. Anything above it
        # is the event's passage, even when it looks like an address.
        if _SIGN_OFF_RE.match(raw):
            saw_sender = True
            start = i
            break
        if _footerish(raw):
            if _sender_signature(raw):
                saw_sender = True
            start = i
            i -= 1
            continue
        # A signature name sits on the block, under the sign-off or
        # with the street. The name is not evidence by itself.
        if names < 4 and _trailing_name_line(raw):
            names += 1
            start = i
            i -= 1
            continue
        break
    if not saw_sender or start is None:
        return None
    return start


def _schools(children):
    names = []
    for child in children or []:
        if isinstance(child, dict):
            name = str(child.get('school') or '').strip()
            if name:
                names.append(name)
    return names


def _only_school(location, schools):
    loc = set(distinctive_tokens(location))
    if len(loc) < 1:
        return False
    for school in schools:
        toks = set(distinctive_tokens(school))
        if len(toks) < 1:
            continue
        if loc <= toks and (loc & toks):
            return True
    return False


def _minutes(text):
    match = _CLOCK_RE.search(str(text or ''))
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    ap = match.group(3).lower().replace('.', '')
    if ap == 'pm' and hour != 12:
        hour += 12
    if ap == 'am' and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None
    return hour * 60 + minute


def _child_key(row):
    raw = row.get('child')
    if raw is None or str(raw).strip() == '':
        raw = row.get('child_name')
    return re.sub(r'[^a-z0-9]', '', str(raw or '').lower())


def _same_child(left, right):
    return _child_key(left) == _child_key(right)


def _same_clock(left, right):
    a, b = _minutes(left.get('time')), _minutes(right.get('time'))
    return a is not None and a == b


def _day(row):
    raw = str(row.get('date') or '')[:10]
    return raw if re.match(r'\d{4}-\d{2}-\d{2}', raw) else ''


def _title(row, kind):
    if kind == 'action':
        return str(row.get('task') or row.get('title') or '').strip()
    return str(row.get('title') or '').strip()


def _line_matches(line, title):
    want = distinctive_tokens(title)
    if ':' in (title or ''):
        tail = distinctive_tokens(title.split(':', 1)[1])
        if len(tail) >= 2:
            want = tail
    if not want:
        return False
    blob = (line or '').lower()
    hits = sum(1 for tok in want if _word_in(tok, blob))
    need = 2 if len(want) >= 2 else 1
    return hits >= need


def _places_on_line(line, title):
    found = []
    stripped = re.sub(r'\([^)]*\)', ' ', line)
    chunks = [c.strip() for c in stripped.split(',') if c.strip()]
    for chunk in chunks:
        if _is_when(chunk):
            continue
        if _same_place(chunk, title) or set(distinctive_tokens(chunk)) <= set(
                distinctive_tokens(title)):
            if distinctive_tokens(chunk) and set(distinctive_tokens(chunk)) <= set(
                    distinctive_tokens(title)):
                continue
        place = _ok_place(chunk)
        if place:
            found.append(place)
    for match in _AT_RE.finditer(line):
        place = _ok_place(match.group(1))
        if place and not _is_when(place):
            found.append(place)
    return found


def stated_venue(body, title):
    """The spot the event's own lines name, or '' when they name none
    or name two different spots.

    A line that repeats the event name plus the spot ("Havdalah at
    WSCAH") is not itself the spot. The shortest phrase that names the
    same place wins, so the location is "WSCAH" and not the whole line.
    """
    lines = [ln.strip() for ln in str(body or '').splitlines() if ln.strip()]
    pieces = []
    for line in lines:
        pieces.extend(re.split(r'(?<=[.!?])\s+', line))
    ranked = []
    for piece in pieces:
        if not _line_matches(piece, title):
            continue
        for place in _places_on_line(piece, title):
            ranked.append(place)
    title_toks = set(distinctive_tokens(title))
    trimmed = []
    for place in ranked:
        place_toks = set(distinctive_tokens(place))
        # The event's own name, or that name plus a few extra words, is
        # not a place. "Picture day is Friday" must not become the venue.
        if title_toks and title_toks <= place_toks:
            continue
        trimmed.append(place)
    pool = trimmed
    distinct = []
    for place in pool:
        if not any(_same_place(place, prev) for prev in distinct):
            distinct.append(place)
    if len(distinct) != 1:
        return ''
    same = [place for place in pool if _same_place(place, distinct[0])]
    same.sort(key=lambda place: (len(distinctive_tokens(place)), len(place)))
    return same[0] if same else ''


_LOGISTICS_LINE_RE = re.compile(r'(?i)^\s*(?:drop[\s-]?off|pick[\s-]?up)\b')


def _without_logistics_words(title):
    return re.sub(
        r'(?i)\b(?:drop[\s-]?off|pick[\s-]?up)\b', ' ', str(title or ''))


def _logistics_pairs(body):
    """Each drop-off with the pick-up that follows it, before the next drop-off.

    The window includes the heading line just above the drop-off, so
    "Swimming outing" stays with the pool and not with the museum.
    """
    text = str(body or '')
    drops = list(_DROP_RE.finditer(text))
    picks = list(_PICK_RE.finditer(text))
    pairs = []
    for index, drop in enumerate(drops):
        later = [pick for pick in picks if pick.start() >= drop.end()]
        if not later:
            continue
        pick = later[0]
        nxt = drops[index + 1].start() if index + 1 < len(drops) else None
        if nxt is not None and pick.start() > nxt:
            continue
        start = _heading_start(text, drop.start())
        window = text[start:pick.end()]
        drop_place = _ok_place(drop.group(1)) or _clean_place(drop.group(1))[:60]
        pick_place = _ok_place(pick.group(1)) or _clean_place(pick.group(1))[:60]
        if drop_place and pick_place:
            pairs.append((window, drop_place, pick_place))
    return pairs


def _heading_start(text, drop_at):
    """Index of the event line above this drop-off, or the drop-off itself."""
    head = text[:drop_at]
    stripped = head.rstrip('\n')
    if not stripped:
        return drop_at
    newline = stripped.rfind('\n')
    prev = stripped[newline + 1:]
    if not prev.strip() or _LOGISTICS_LINE_RE.match(prev):
        return drop_at
    return newline + 1 if newline >= 0 else 0


def _logistics_for_title(body, title):
    """The drop-off and pick-up for this event, or ('', '') when it has none.

    Another event's pair in the same email is not used.
    """
    want = distinctive_tokens(_without_logistics_words(title))
    if not want:
        return '', ''
    need = 2 if len(want) >= 2 else 1
    matched = []
    for window, drop_place, pick_place in _logistics_pairs(body):
        blob = window.lower()
        hits = sum(1 for tok in want if _word_in(tok, blob))
        if hits >= need:
            matched.append((drop_place, pick_place))
    distinct = []
    for pair in matched:
        if not any(
                _same_place(pair[0], prev[0]) and _same_place(pair[1], prev[1])
                for prev in distinct):
            distinct.append(pair)
    if len(distinct) != 1:
        return '', ''
    return distinct[0]


def _place_name(place):
    """The venue, without the street address after the comma."""
    return _clean_place(str(place or '').split(',')[0])


def _row_mentions_logistics(row, drop, pick):
    blob = ' '.join(str(row.get(k) or '') for k in (
        'title', 'task', 'description', 'location'))
    low = blob.lower()
    if re.search(r'(?i)\bdrop[\s-]?off\b', blob) or re.search(
            r'(?i)\bpick[\s-]?up\b', blob):
        return True
    # The row can name the shop without repeating the street number.
    for place in (drop, pick):
        if grounded(place, low) or grounded(_place_name(place), low):
            return True
    return False


def _two_place_text(drop, pick):
    return 'Drop-off at %s, pick-up at %s' % (drop, pick)


def _already_two_places(location, drop, pick):
    text = str(location or '')
    low = text.lower()
    drop_at = low.find('drop')
    pick_at = low.find('pick')
    if drop_at < 0 or pick_at < 0 or drop_at > pick_at:
        return False
    return grounded(drop, text) and grounded(pick, text)


def _index_emails(emails):
    by_id = {}
    ordered = []
    for i, email in enumerate(emails or []):
        if not isinstance(email, dict):
            ordered.append(None)
            continue
        ordered.append(email)
        for key in ('gmail_id', 'id', 'source_email_id'):
            gid = str(email.get(key) or '').strip()
            if gid and gid not in by_id:
                by_id[gid] = email
        by_id.setdefault('num:%s' % (i + 1), email)
    return by_id, ordered


def _row_email(row, by_id):
    for key in ('gmail_id', 'source_email_id', '_source_email_id_claim'):
        gid = str(row.get(key) or '').strip()
        if gid and gid in by_id:
            return by_id[gid]
    try:
        num = int(row.get('source_email_num'))
    except (TypeError, ValueError):
        num = None
    if num:
        return by_id.get('num:%s' % num)
    return None


def _skip(row):
    if not isinstance(row, dict) or row.get('_check_hidden'):
        return True
    marks = ' '.join(str(row.get(k) or '') for k in (
        'source_sender', 'source_subject', 'source')).lower()
    if ('published school calendar' in marks or 'school_calendar' in marks
            or row.get('_school_calendar') or row.get('_school_calendar_key')):
        return True
    try:
        from curated_events import is_curated_row
        if is_curated_row(row):
            return True
    except Exception:
        pass
    return False


def _source_key(row, email):
    if not isinstance(email, dict):
        return ''
    for key in ('gmail_id', 'id', 'source_email_id'):
        gid = str(email.get(key) or '').strip()
        if gid:
            return gid
    num = row.get('source_email_num')
    return 'num:%s' % num if num else ''


def _title_is_echo(shorter, longer):
    """`shorter` is the same event as `longer`, or a clipped copy of it.

    "Havdalah" is an echo of "Fall Mitzvah Havdalah". "JV soccer" is not
    an echo of "Varsity soccer": neither title sits inside the other, so
    both rows stay.
    """
    a = set(distinctive_tokens(_title(shorter, 'event')))
    b = set(distinctive_tokens(_title(longer, 'event')))
    return bool(a) and bool(b) and a <= b


def _same_event(a, b, key_a, key_b):
    """The same appointment, not two events that share a title.

    A corrected place is not enough. The child and the clock have to
    match too, so Sam's conference is not dropped because Ari's is nearby.
    """
    if not key_a or key_a != key_b:
        return False
    day_a, day_b = _day(a), _day(b)
    if day_a and day_b and day_a != day_b:
        return False
    if not _same_child(a, b) or not _same_clock(a, b):
        return False
    return _title_is_echo(a, b) or _title_is_echo(b, a)


def _absorb_time(keep, dropped):
    if not str(keep.get('time') or '').strip() and str(
            dropped.get('time') or '').strip():
        keep['time'] = dropped.get('time')


def _scrub_footer(text, footer, body):
    if not text or not footer:
        return text
    cleaned = str(text)
    for match in _STREET_RE.finditer(footer):
        addr = match.group(0)
        if addr.lower() in str(body or '').lower():
            continue
        cleaned = re.sub(re.escape(addr), ' ', cleaned, flags=re.I)
    return ' '.join(cleaned.split()).strip(' ,;')


def _apply_row(row, kind, email, schools):
    """Correct one row. Returns 'kept', 'replaced', 'blanked',
    'two_places', or 'skipped'."""
    if _skip(row):
        return 'skipped'
    if email is None:
        return 'skipped'
    raw = _note_text(email)
    body, footer = split_body(raw)
    title = _title(row, kind)
    location = str(row.get('location') or '').strip()
    drop, pick = _logistics_for_title(body, title)
    if drop and pick and _row_mentions_logistics(row, drop, pick):
        if _already_two_places(location, drop, pick):
            return 'kept'
        row['location'] = _two_place_text(drop, pick)
        row['description'] = _scrub_footer(row.get('description'), footer, body)
        row['_place_proof'] = 'two_places'
        row['_place_rejected'] = True
        return 'two_places'

    stated = stated_venue(body, title)
    school_only = _only_school(location, schools)
    event_names_school = bool(
        school_only and any(
            _same_place(location, piece) or grounded(location, piece)
            for piece in re.split(r'(?<=[.!?\n])\s+', body)
            if _line_matches(piece, title)))
    in_body = bool(location) and grounded(location, body)
    route = bool(re.search(r'(?i)\bvia\b', location))

    def _set(new, how):
        row['location'] = new
        row['description'] = _scrub_footer(row.get('description'), footer, body)
        row['_place_proof'] = how
        row['_place_rejected'] = True

    # A place already written in the body stays, unless it is only the
    # school name or a directions line. Those are the two swaps the
    # letter was making. A spot the event names fills an empty or
    # ungrounded location. Two grounded spots are not a guess.
    if stated and not _same_place(location, stated):
        if not (in_body and not school_only and not route):
            _set(stated, 'replaced')
            return 'replaced'
    if school_only and not event_names_school and not (
            stated and _same_place(location, stated)):
        _set('', 'blanked')
        return 'blanked'
    if location and not in_body:
        _set(stated or '', 'replaced' if stated else 'blanked')
        return row['_place_proof']
    if location:
        row['description'] = _scrub_footer(row.get('description'), footer, body)
    return 'kept'


def _drop_footer_twins(events):
    """Drop a second row that only existed to carry a rejected place,
    when another row from the same email is the same event."""
    keys = []
    for row in events:
        keys.append(row.get('_place_source_key') or '')
    drop = set()
    for i, row in enumerate(events):
        if id(row) in drop or not row.get('_place_rejected'):
            continue
        for j, other in enumerate(events):
            if i == j or id(other) in drop:
                continue
            if not _same_event(row, other, keys[i], keys[j]):
                continue
            both = (row.get('_place_proof') == 'two_places'
                    and other.get('_place_proof') == 'two_places'
                    and _same_place(row.get('location'), other.get('location')))
            if not other.get('_place_rejected'):
                _absorb_time(other, row)
                drop.add(id(row))
                break
            if both or _same_place(row.get('location'), other.get('location')):
                later, earlier = (row, other) if i > j else (other, row)
                _absorb_time(earlier, later)
                drop.add(id(later))
                break
    if not drop:
        return events
    return [row for row in events if id(row) not in drop]


def prove_letter_places(parsed, emails, children=None):
    """Correct locations on `parsed` using only `emails`. Returns `parsed`.

    `emails` is this family's gathered mail for this letter. Nothing is
    stored on the module. A second call with another family's mail cannot
    see the first family's places.
    """
    if not isinstance(parsed, dict):
        return parsed
    by_id, _ordered = _index_emails(emails)
    schools = _schools(children)
    counts = {}
    for kind, key in (('event', 'events'), ('action', 'action_items')):
        rows = [r for r in (parsed.get(key) or []) if isinstance(r, dict)]
        resolved = []
        for row in rows:
            email = _row_email(row, by_id)
            resolved.append(email)
            row['_place_source_key'] = _source_key(row, email)
        for row, email in zip(rows, resolved):
            try:
                how = _apply_row(row, kind, email, schools)
            except Exception:
                how = 'skipped'
            counts[how] = counts.get(how, 0) + 1
        if kind == 'event':
            parsed[key] = _drop_footer_twins(rows)
        else:
            parsed[key] = rows
    for key in ('events', 'action_items'):
        for row in parsed.get(key) or []:
            if isinstance(row, dict):
                row.pop('_place_source_key', None)
                row.pop('_place_rejected', None)
                row.pop('_place_proof', None)
    parsed['_place_proof_counts'] = counts
    return parsed
