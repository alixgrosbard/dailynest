"""Four Letter Standard rules, scored REPORT-ONLY.

Astra's plan note (2026-10-19): `docs/LETTER_STANDARD.md` still listed
missed asks, actionable deadlines, current times and repeated preparation
as "proposed, not yet checked". Measurement comes first in the letter
rebuild, so each now has a deterministic checker. None of them changes a
letter, hides a row, folds a row or counts in the score: they are read by
the nightly grader (`letter_standard_nightly.py`) and reported beside the
score in the morning business report and the morning note.

The rules, same ids as the doc:

- **nothing_missed** -- a kid ask with a dated deadline, written in an
  email the build read, reaches the letter.
- **dated_ask_is_todo** -- a real ask or an earlier deadline never hides
  in an event's small gray prep line, where it has no button and no date.
- **latest_time_only** -- a row never prints a time its own detail says
  was replaced, nor a time for a session its detail says is skipped.
- **prep_once** -- a prep note is said once: not in an event's detail and
  again in its gray line or as a bottom to-do.

Every check returns ``{'checked': bool, 'reason': str, 'findings': [...]}``.
``checked`` is False whenever the rule cannot be judged from what is
available (no record of the source emails, an attachment that was never
transcribed, an email the writer saw shortened, a letter whose markup the
check cannot read). A letter that was not checked is never a clean letter:
the report counts it apart.

Pure: no network, no database, no model call. A check that crashes is
``checked: False`` with the error as its reason, never a clean result.
"""

from __future__ import annotations

import html as _htmllib
import re
from datetime import date
from typing import Iterable, List, Optional

import letter_standard as ls

RULES = {
    'nothing_missed': (True, "A kid ask with a dated deadline, written in an "
                             "email we read, reaches the letter."),
    'dated_ask_is_todo': (True, "A real ask, or a deadline earlier than its "
                                "event, is a To do, never only a gray prep "
                                "line under the event."),
    'latest_time_only': (True, "A row shows the current time, never a time "
                               "its own detail says was replaced or a time "
                               "for a session its detail says is skipped."),
    'prep_once': (True, "A prep note appears once: not in an event's detail "
                        "and again as its gray line or a bottom to-do."),
}
RULE_IDS = tuple(RULES)

MAX_FINDINGS_PER_RULE = 10
MAX_QUOTE = 240

# The gray line the one-brain renderer prints inside an event row
# (digest_sender: LAYOUT V2 context line). Segments are joined by ' · '.
_GRAY_RE = re.compile(
    r'<span style="font-size:12px;color:#8A8A94;">(.*?)</span>', re.S)
_DETAIL_DIV_RE = re.compile(r'<div class="dn-row-detail">(.*?)</div>', re.S)


def _result(checked, reason='', findings=None):
    findings = list(findings or [])
    # The list kept on the record is capped; `count` is the true number.
    return {'checked': bool(checked), 'reason': reason or '',
            'count': len(findings),
            'findings': findings[:MAX_FINDINGS_PER_RULE]}


def _row_ref(row):
    if not row:
        return None
    return {'idx': row.get('idx'), 'kind': row.get('kind'),
            'title': row.get('title'), 'date': row.get('date')}


def _finding(rule, detail, row=None, words='', source=None):
    return {'rule': rule, 'detail': detail, 'row': _row_ref(row),
            'source_words': (words or '')[:MAX_QUOTE],
            'source': source}


def _plain(fragment: str) -> str:
    return re.sub(r'\s+', ' ', _htmllib.unescape(
        re.sub(r'<[^>]+>', ' ', fragment or '')).replace('\xa0', ' ')).strip()


# ---------------------------------------------------------------------------
# Reading the gray line off the delivered HTML
# ---------------------------------------------------------------------------

def gray_segments(raw_html: str, row: dict) -> Optional[List[str]]:
    """The gray prep line inside one event row, split into its notes.

    [] when the row has none, None when the row's markup cannot be read
    (the caller then marks the rule not checked)."""
    span = row.get('span')
    if not raw_html or not span:
        return None
    own = raw_html[span[0]:span[1]]
    nested = own.find(ls._ROW_OPEN, len(ls._ROW_OPEN))
    if nested >= 0:
        own = own[:nested]
    out = []
    for dm in _DETAIL_DIV_RE.finditer(own):
        for gm in _GRAY_RE.finditer(dm.group(1)):
            for part in _plain(gm.group(1)).split(' · '):
                part = part.strip()
                if part:
                    out.append(part)
    return out


def own_detail(raw_html: str, row: dict) -> Optional[str]:
    """An event's detail text with the gray line taken out."""
    span = row.get('span')
    if not raw_html or not span:
        return None
    own = raw_html[span[0]:span[1]]
    nested = own.find(ls._ROW_OPEN, len(ls._ROW_OPEN))
    if nested >= 0:
        own = own[:nested]
    parts = [_plain(_GRAY_RE.sub(' ', dm.group(1)))
             for dm in _DETAIL_DIV_RE.finditer(own)]
    return ' '.join(p for p in parts if p)


def _prepare(letter, raw_html):
    """Attach `_gray` and `_own_detail` to each event row. Rows without
    readable markup get None for both."""
    for r in letter.get('rows') or []:
        if r.get('kind') != 'event':
            continue
        if '_gray' in r:
            continue
        r['_gray'] = gray_segments(raw_html, r) if raw_html else None
        r['_own_detail'] = own_detail(raw_html, r) if raw_html else None


# ---------------------------------------------------------------------------
# dated_ask_is_todo
# ---------------------------------------------------------------------------

# Handing something in, beyond the renderer's own real-ask words
# (todo_cap._REAL_ASK_RE, read by name below).
_HAND_IN_RE = re.compile(
    r'\b(?:send(?:ing)?\s+in|turn(?:ing)?\s+in|hand(?:ing)?\s+in|'
    r'drop(?:ping)?\s+off|upload|sign\s+up)\b', re.I)
_DEADLINE_CUE_RE = re.compile(
    r'\b(?:by|due|deadline|before|no later than)\b', re.I)


def _real_ask_words(text):
    try:
        import todo_cap
        if todo_cap._REAL_ASK_RE.search(text or ''):
            return True
    except Exception:  # noqa: BLE001
        pass
    return bool(_HAND_IN_RE.search(text or ''))


def _earlier_deadline(text, event_day: Optional[str], anchor: Optional[date]):
    """A date after a deadline cue in `text` that falls before the event."""
    if not event_day:
        return None
    import date_reader
    for m in _DEADLINE_CUE_RE.finditer(text or ''):
        tail = text[m.end():m.end() + 40]
        hit = date_reader.find_first_date(tail, anchor=anchor)
        if hit and hit['date'] < event_day:
            return hit['date']
    return None


def check_dated_ask_is_todo(letter, raw_html=None) -> dict:
    rows = letter.get('rows') or []
    if not rows:
        return _result(False, 'the letter has no rows')
    _prepare(letter, raw_html)
    events = [r for r in rows if r.get('kind') == 'event']
    if any(r.get('_gray') is None for r in events):
        return _result(False, "the gray prep lines could not be read off "
                              "this letter's markup")
    anchor = letter.get('letter_day')
    findings = []
    for r in events:
        for seg in r['_gray']:
            if _real_ask_words(seg):
                findings.append(_finding(
                    'dated_ask_is_todo',
                    "a real ask sits only in the gray line under %r: %r"
                    % (r.get('title'), seg), r, seg))
                continue
            early = _earlier_deadline(seg, r.get('date'), anchor)
            if early:
                findings.append(_finding(
                    'dated_ask_is_todo',
                    "a deadline (%s) before its event (%s) sits only in the "
                    "gray line under %r: %r"
                    % (early, r.get('date'), r.get('title'), seg), r, seg))
    return _result(True, '', findings)


# ---------------------------------------------------------------------------
# latest_time_only
# ---------------------------------------------------------------------------

_CLOCK = r'(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?\b'
_CLOCK_RE = re.compile(_CLOCK, re.I)
# "4-5 PM" / "4 to 5:30 pm": the START shares the end's am/pm.
_RANGE_RE = re.compile(
    r'(\d{1,2})(?::(\d{2}))?\s*(?:([ap])\.?\s*m\.?)?\s*(?:-|–|—|to)\s*'
    r'\d{1,2}(?::\d{2})?\s*([ap])\.?\s*m\.?\b', re.I)
_NEW_TIME_RE = re.compile(
    r'\b(?:(?:moved|changed|rescheduled|pushed|shifted|switched)\s+'
    r'(?:back\s+|up\s+|forward\s+)?to|now\s+(?:at|starts\s+at|begins\s+at|'
    r'runs\s+at)|new\s+time(?:\s+is|:)?|will\s+now\s+(?:start|begin)\s+at)'
    r'\s+', re.I)
_OLD_TIME_RE = re.compile(
    r'\b(?:rather\s+than|instead\s+of|moved\s+from|changed\s+from|'
    r'rescheduled\s+from|no\s+longer\s+at|originally\s+(?:at|scheduled\s+for)|'
    r'not\s+at)\s+', re.I)
_SKIPPED_RE = re.compile(
    r"\b(?:skipped|skipping|not\s+meeting|not\s+this\s+week|"
    r"no\s+(?:class|classes|practice|session|lesson|lessons|rehearsal|game|"
    r"meeting|club)\s+(?:this|that|on|today|tomorrow|next)\b|"
    r"(?:canceled|cancelled)\s+(?:this|that)\s+week)", re.I)
_TITLE_STATUS_RE = re.compile(
    r'\b(?:cancel(?:l)?ed|canceled|no\s+\w+|skipped|postponed|not\s+meeting|'
    r'closed)\b', re.I)


_BARE_CLOCK_RE = re.compile(r'(\d{1,2}):(\d{2})\b(?!\s*[ap]\.?\s*m)', re.I)


def _clock_at(text, pos=0, loose=False):
    """(hour24, minute) of the clock starting at `pos`, or None. With
    `loose`, a bare "10:30" (no AM/PM, colon required) reads as
    (hour % 12, minute, None): compared on the 12-hour dial only."""
    seg = text[pos:pos + 30]
    rm = _RANGE_RE.match(seg)
    if not rm and not _CLOCK_RE.match(seg) and loose:
        bm = _BARE_CLOCK_RE.match(seg)
        if bm:
            h, mnt = int(bm.group(1)), int(bm.group(2))
            if 1 <= h <= 12 and mnt <= 59:
                return (h % 12, mnt, None)
        return None
    if rm:
        ap = (rm.group(3) or rm.group(4)).lower()
        h, mnt = int(rm.group(1)), int(rm.group(2) or 0)
    else:
        cm = _CLOCK_RE.match(seg)
        if not cm:
            return None
        ap = cm.group(3).lower()
        h, mnt = int(cm.group(1)), int(cm.group(2) or 0)
    if not 1 <= h <= 12 or mnt > 59:
        return None
    h = (h % 12) + (12 if ap == 'p' else 0)
    return (h, mnt)


def _first_clock(text):
    if not text:
        return None
    rm = _RANGE_RE.search(text)
    cm = _CLOCK_RE.search(text)
    if rm and (not cm or rm.start() <= cm.start()):
        return _clock_at(text, rm.start())
    return _clock_at(text, cm.start()) if cm else None


def _same_clock(a, b):
    if a is None or b is None:
        return False
    if len(a) == 3 or len(b) == 3:
        return (a[0] % 12, a[1]) == (b[0] % 12, b[1])
    return a == b


def _fmt(clock):
    h, m = clock[0], clock[1]
    if len(clock) == 3:
        return '%d:%02d' % (h or 12, m)
    return '%d:%02d %s' % (((h - 1) % 12) + 1, m, 'PM' if h >= 12 else 'AM')


_WEEKDAY_RE = re.compile(
    r'\b(mon|tue|tues|wed|weds|thu|thur|thurs|fri|sat|sun)(?:day|nesday|'
    r'urday|sday|rsday)?s?\b\.?', re.I)
_WEEKDAY_NUM = {'mon': 0, 'tue': 1, 'tues': 1, 'wed': 2, 'weds': 2,
                'thu': 3, 'thur': 3, 'thurs': 3, 'fri': 4, 'sat': 5,
                'sun': 6}
_CLAUSE_SPLIT_RE = re.compile(r'[.;!?]\s+|[;·]|\s+-\s+|\s+(?:but|while)\s+',
                              re.I)
# "No class on Election Day": an occasion we cannot place on a date.
_ON_OCCASION_RE = re.compile(r'\bon\s+(?:the\s+)?[A-Z][a-z]+', re.S)


def _clauses(text):
    return [c.strip() for c in _CLAUSE_SPLIT_RE.split(text or '') if c.strip()]


def clause_is_about_row(clause, row, letter_day) -> bool:
    """Does this clause of a row's detail speak about THIS row's day?

    A weekday or a date in the clause must be the row's own; "next week",
    "this week", "today" and "tomorrow" must contain the row's day; "on
    <a named occasion>" we cannot place is not this row. A clause with no
    day words at all is about the row it sits under."""
    try:
        day = date.fromisoformat(str(row.get('date') or '')[:10])
    except ValueError:
        day = None
    low = clause.lower()
    weekdays = {_WEEKDAY_NUM[m.group(1).lower()]
                for m in _WEEKDAY_RE.finditer(clause)
                if m.group(1).lower() in _WEEKDAY_NUM}
    import date_reader
    dates = {h['date'] for h in date_reader.find_dates(
        clause, anchor=letter_day or day or date.today())}
    if weekdays or dates:
        if day is None:
            return False
        if dates and day.isoformat() not in dates:
            return False
        if weekdays and day.weekday() not in weekdays:
            return False
        return True
    if letter_day is not None and day is not None:
        monday = letter_day.toordinal() - letter_day.weekday()
        if 'next week' in low:
            return monday + 7 <= day.toordinal() <= monday + 13
        if 'this week' in low:
            return monday <= day.toordinal() <= monday + 6
        if re.search(r'\btomorrow\b', low):
            return day.toordinal() == letter_day.toordinal() + 1
        if re.search(r'\btoday\b|\btonight\b', low):
            return day == letter_day
    elif re.search(r'\b(?:next week|this week|today|tomorrow|tonight)\b',
                   low):
        return False
    if _ON_OCCASION_RE.search(clause):
        return False
    return True


def check_latest_time_only(letter, raw_html=None) -> dict:
    rows = letter.get('rows') or []
    if not rows:
        return _result(False, 'the letter has no rows')
    letter_day = letter.get('letter_day')
    findings = []
    for r in rows:
        printed = _first_clock(r.get('time') or '') or _first_clock(
            r.get('title') or '')
        if not printed:
            continue
        detail = r.get('description') or ''
        title_status = bool(_TITLE_STATUS_RE.search(r.get('title') or ''))
        for clause in _clauses(detail):
            if not clause_is_about_row(clause, r, letter_day):
                continue
            hit = None
            for m in _NEW_TIME_RE.finditer(clause):
                new = _clock_at(clause, m.end(), loose=True)
                if new and not _same_clock(new, printed):
                    hit = ("%r prints %s but its own detail says the time is "
                           "now %s" % (r.get('title'), _fmt(printed),
                                       _fmt(new)))
                    break
            if hit is None:
                for m in _OLD_TIME_RE.finditer(clause):
                    old = _clock_at(clause, m.end(), loose=True)
                    if old and _same_clock(old, printed):
                        hit = ("%r prints %s, the time its own detail says "
                               "was replaced" % (r.get('title'),
                                                 _fmt(printed)))
                        break
            if hit is None and not title_status and _SKIPPED_RE.search(clause):
                hit = ("%r prints %s for a session its own detail says is "
                       "skipped" % (r.get('title'), _fmt(printed)))
            if hit:
                findings.append(_finding('latest_time_only', hit, r, clause))
                break
    return _result(True, '', findings)


# ---------------------------------------------------------------------------
# prep_once
# ---------------------------------------------------------------------------

_FILLER = frozenset({
    'a', 'an', 'the', 'and', 'or', 'for', 'to', 'of', 'in', 'on', 'at', 'by',
    'your', 'their', 'his', 'her', 'with', 'please', 'be', 'sure', 'is',
    'are', 'will', 'should', 'need', 'needs', 'do', 'it', 'this', 'that',
    'day', 'kids', 'child', 'children', 'student', 'students'})
_PREP_RE = re.compile(
    r'\b(?:bring|brings|wear|wears|pack|packs|dress|dressed|send|label|'
    r'arrive|charge|remember)\b', re.I)


def _note_tokens(text, kid_names=()):
    kids = {k.lower() for k in kid_names}
    toks = []
    for w in re.findall(r"[a-z0-9']+", (text or '').lower()):
        w = w.strip("'")
        if w.endswith("'s"):
            w = w[:-2]
        if not w or w in _FILLER or w in kids:
            continue
        if len(w) > 3 and w.endswith('s') and not w.endswith('ss'):
            w = w[:-1]
        toks.append(w)
    return set(toks)


def same_note(a, b, kid_names=()) -> bool:
    """The same sentence, punctuation, filler and kid names aside: every
    word of the shorter note (at least 3) is in the longer one, and the
    shorter is at least 60% of the longer."""
    ta, tb = _note_tokens(a, kid_names), _note_tokens(b, kid_names)
    small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if len(small) < 3 or not small <= big:
        return False
    return len(small) / len(big) >= 0.6


def _sentences(text):
    return [s.strip() for s in re.split(r'[.;!?·]\s*', text or '')
            if s.strip()]


def _kids_compatible(a, b):
    ka = {k.lower() for k in (a.get('kids') or []) if k.lower() != 'family'}
    kb = {k.lower() for k in (b.get('kids') or []) if k.lower() != 'family'}
    return not ka or not kb or bool(ka & kb)


def _todo_fits_event(todo, event):
    due, day = todo.get('date') or '', event.get('date') or ''
    return not due or not day or due <= day


def _is_prep_todo(todo):
    title = todo.get('title') or ''
    return bool(_PREP_RE.search(title)) and not _real_ask_words(title)


def check_prep_once(letter, raw_html=None, roster=None) -> dict:
    rows = letter.get('rows') or []
    if not rows:
        return _result(False, 'the letter has no rows')
    _prepare(letter, raw_html)
    kid_names = ls.roster_names(roster) if roster else []
    events = [r for r in rows if r.get('kind') == 'event']
    # Same test as dated_ask_is_todo: a letter whose gray lines cannot be
    # read is not checked for either rule, so the two always agree.
    if any(r.get('_gray') is None for r in events):
        return _result(False, "the gray prep lines could not be read off "
                              "this letter's markup")
    todos = [r for r in rows if r.get('kind') == 'action'
             and not r.get('nested') and _is_prep_todo(r)]
    findings = []
    for ev in events:
        gray = ev.get('_gray')
        detail = ev.get('_own_detail') or ''
        sentences = _sentences(detail)
        for seg in gray or []:
            hit = next((s for s in sentences if same_note(seg, s, kid_names)),
                       None)
            if hit:
                findings.append(_finding(
                    'prep_once', "under %r the gray line repeats the event's "
                    "own detail: %r" % (ev.get('title'), seg), ev, hit))
        for td in todos:
            if not _kids_compatible(td, ev) or not _todo_fits_event(td, ev):
                continue
            notes = list(gray or []) + sentences
            hit = next((n for n in notes
                        if same_note(td.get('title'), n, kid_names)), None)
            if hit:
                findings.append(_finding(
                    'prep_once', "the to-do %r repeats what %r already says: "
                    "%r" % (td.get('title'), ev.get('title'), hit), td, hit))
    return _result(True, '', findings)


# ---------------------------------------------------------------------------
# nothing_missed
# ---------------------------------------------------------------------------

_ASK_RE = re.compile(
    r'\b(?:rsvp|sign(?:ed)?(?!\s+up)|pay|submit|register|return|turn\s+in|'
    r'send\s+in|hand\s+in|upload|complete|fill\s+out|reply|respond|'
    r'sign\s+up|enroll|order)\b', re.I)
_SALE_RE = re.compile(
    r'%\s*off|\bdiscount|\bpromo|\bcoupon|\bsale\b|\bshop\b|\bfree shipping',
    re.I)
_SENTENCE_SPLIT_RE = re.compile(r'(?<=[.!?])\s+|\n+')


def _ask_tokens(text):
    try:
        import source_link_repair
        return set(source_link_repair.distinctive_tokens(text))
    except Exception:  # noqa: BLE001
        return {w for w in re.findall(r'[a-z0-9]+', (text or '').lower())
                if len(w) >= 4}


def source_coverage(sources) -> tuple:
    """(usable, reason). Usable only when we know every email the writer
    read, whole, attachments included."""
    if not sources or not isinstance(sources, dict):
        return False, 'no record of the emails this letter was built from'
    emails = sources.get('emails')
    if not isinstance(emails, list) or not emails:
        return False, 'no record of the emails this letter was built from'
    plan = sources.get('writer_plan') or {}
    if isinstance(plan, dict):
        try:
            if int(plan.get('dropped') or 0) or int(plan.get('shortened') or 0):
                return False, ('the writer saw some emails shortened or left '
                               'some out')
        except (TypeError, ValueError):
            pass
    for e in emails:
        if not isinstance(e, dict) or e.get('unreadable'):
            return False, 'an email in the record could not be read'
        if e.get('writer_text_cut'):
            return False, 'an email was cut before the writer read it'
        if e.get('pdf_extraction_failed') or e.get('pdf_no_text'):
            return False, 'an attachment was never transcribed'
        status = e.get('attachment_extraction_status')
        if status is None:
            return False, ('the record does not say whether attachments '
                           'were read')
        if status != 'completed':
            return False, 'an attachment was never transcribed'
    return True, ''


def _kid_terms(roster):
    names = [n for n in ls.roster_names(roster) if len(n) >= 3]
    schools = []
    for c in ls._roster_children(roster):
        s = str(c.get('school') or '').strip()
        if len(s) >= 4:
            schools.append(s)
    return names, schools


def _email_is_kid_mail(email, names, schools):
    text = ' '.join(str(email.get(k) or '') for k in
                    ('subject', 'sender', 'writer_text'))
    if ls._names_in(text, names):
        return True
    low = text.lower()
    return any(s.lower() in low for s in schools)


_SENTENCE_RE = re.compile(r'[^.!?\n]+[.!?]*')


def find_asks(email, anchor: Optional[date]):
    """Sentences in one email that ask the family to do something by a
    date that has not passed yet, with where each sits in the text the
    writer read (character offset and length)."""
    import date_reader
    text = str(email.get('writer_text') or '')
    out = []
    for sm in _SENTENCE_RE.finditer(text):
        raw = sm.group(0)
        sent = raw.strip()
        if not sent or len(sent) > 400 or not _ASK_RE.search(sent):
            continue
        if _SALE_RE.search(sent):
            continue
        due = None
        for m in _DEADLINE_CUE_RE.finditer(sent):
            hit = date_reader.find_first_date(
                sent[m.end():m.end() + 40], anchor=anchor)
            if hit:
                due = hit['date']
                break
        if not due or (anchor and due < anchor.isoformat()):
            continue
        offset = sm.start() + (len(raw) - len(raw.lstrip()))
        out.append({'sentence': sent, 'due': due, 'offset': offset,
                    'length': len(sent)})
    return out


def _row_text(r):
    return ' '.join([r.get('title') or r.get('task') or '',
                     r.get('description') or ''] +
                    list(r.get('_gray') or []))


def ask_reached(ask, rows) -> bool:
    toks = _ask_tokens(ask['sentence'])
    for r in rows:
        shared = toks & _ask_tokens(_row_text(r))
        if len(shared) >= 2:
            return True
        if shared and ask['due'] in (r.get('date'), r.get('deadline')):
            return True
    return False


def _kept_rows(sources):
    """Rows the build kept (the capture's `letter_rows`, before render)."""
    out = []
    kept = (sources or {}).get('letter_rows') or {}
    if isinstance(kept, dict):
        for items in kept.values():
            out += [r for r in items or [] if isinstance(r, dict)]
    return out


def _handled_rows(sources):
    """To-dos and events the parent already tapped Done or Hide on."""
    return [{'title': str(t)} for t in (sources or {}).get('handled') or []
            if t]


def check_nothing_missed(letter, sources=None, roster=None) -> dict:
    """An ask is MISSED only when nothing about the letter accounts for it.

    Two kinds of absence are counted apart, never as misses: an ask the
    build kept but the letter did not print (the five-item To do list, or
    another render rule: `held_back`), and an ask the parent already
    tapped Done or Hide on (`handled`). Findings carry the email id and the
    sentence's position in the text the writer read, never the words: the
    capture holds the text for 21 days and the quality table keeps no copy.
    """
    rows = letter.get('rows') or []
    if not rows:
        return _result(False, 'the letter has no rows')
    usable, reason = source_coverage(sources)
    if not usable:
        return _result(False, reason)
    if not roster:
        return _result(False, 'no registered kids to tell kid mail from '
                              'other mail')
    names, schools = _kid_terms(roster)
    anchor = letter.get('letter_day')
    kept, handled = _kept_rows(sources), _handled_rows(sources)
    findings, held_back, done = [], 0, 0
    for email in sources['emails']:
        if not _email_is_kid_mail(email, names, schools):
            continue
        for ask in find_asks(email, anchor):
            if len(_ask_tokens(ask['sentence'])) < 2:
                continue   # nothing specific enough to look for
            if ask_reached(ask, rows):
                continue
            if handled and ask_reached(ask, handled):
                done += 1
                continue
            if kept and ask_reached(ask, kept):
                held_back += 1
                continue
            findings.append(_finding(
                'nothing_missed',
                "an ask due %s in email %s (characters %d-%d of the text "
                "the writer read) is in no row of the letter"
                % (ask['due'], email.get('id'), ask['offset'],
                   ask['offset'] + ask['length']),
                None, '',
                {'id': email.get('id'), 'offset': ask['offset'],
                 'length': ask['length']}))
    res = _result(True, '', findings)
    res['held_back'] = held_back
    res['handled'] = done
    return res


# ---------------------------------------------------------------------------
# All four
# ---------------------------------------------------------------------------

def grade_letter(letter, raw_html=None, roster=None, sources=None) -> dict:
    """The four report-only rules for one parsed letter. Never raises."""
    out = {}
    checks = (
        ('nothing_missed', lambda: check_nothing_missed(letter, sources,
                                                        roster)),
        ('dated_ask_is_todo', lambda: check_dated_ask_is_todo(letter,
                                                              raw_html)),
        ('latest_time_only', lambda: check_latest_time_only(letter,
                                                            raw_html)),
        ('prep_once', lambda: check_prep_once(letter, raw_html, roster)),
    )
    for rule, fn in checks:
        try:
            out[rule] = fn()
        except Exception as e:  # noqa: BLE001
            out[rule] = _result(False, 'check crashed: %s' % e)
    return out


def grade(html: str, roster=None, sent_at=None, letter_day=None,
          sources=None) -> dict:
    """Parse a delivered letter and run the four rules."""
    try:
        letter = ls.parse(html or '', sent_at=sent_at, letter_day=letter_day)
    except Exception as e:  # noqa: BLE001
        return {rule: _result(False, 'could not read the letter: %s' % e)
                for rule in RULE_IDS}
    return grade_letter(letter, raw_html=html or '', roster=roster,
                        sources=sources)


def letter_from_rows(rows: Iterable[dict], letter_day=None) -> dict:
    """A parsed-letter shape from answer-key rows (no markup)."""
    out = []
    for i, r in enumerate(rows or []):
        row = dict(r)
        row.setdefault('description', '')
        row.setdefault('kids', [])
        row['idx'] = i
        row['deadline'] = row.get('date') if row.get('kind') == 'action' else ''
        row.setdefault('nested', False)
        out.append(row)
    if isinstance(letter_day, str) and letter_day:
        letter_day = date.fromisoformat(letter_day[:10])
    return {'rows': out, 'letter_day': letter_day}


def summarize(results: Iterable[dict]) -> dict:
    """Per rule: letters checked, not checked (with why), and findings."""
    out = {rule: {'checked': 0, 'not_checked': 0, 'letters_with_findings': 0,
                  'findings': 0, 'not_checked_reasons': {}}
           for rule in RULE_IDS}
    out['nothing_missed'].update({'held_back': 0, 'handled': 0})
    for res in results:
        for rule in RULE_IDS:
            r = (res or {}).get(rule)
            s = out[rule]
            if not isinstance(r, dict):
                s['not_checked'] += 1
                why = ((res or {}).get('error')
                       or 'graded before this check existed')
                s['not_checked_reasons'][why] = s['not_checked_reasons'].get(
                    why, 0) + 1
                continue
            if r.get('checked'):
                s['checked'] += 1
                n = r.get('count')
                if not isinstance(n, int):
                    n = len(r.get('findings') or [])
                s['findings'] += n
                for extra in ('held_back', 'handled'):
                    if extra in s:
                        s[extra] += int(r.get(extra) or 0)
                if n:
                    s['letters_with_findings'] += 1
            else:
                s['not_checked'] += 1
                why = r.get('reason') or 'unknown'
                s['not_checked_reasons'][why] = s['not_checked_reasons'].get(
                    why, 0) + 1
    return out


_LABELS = {
    'nothing_missed': 'Missed asks',
    'dated_ask_is_todo': 'Asks hidden in a gray prep line',
    'latest_time_only': 'Old times shown after a change',
    'prep_once': 'Prep notes said twice',
}


def report_lines(summary: Optional[dict]) -> List[str]:
    """Plain-English lines, every number with checked / not checked."""
    if not isinstance(summary, dict) or not summary:
        return ["Four newer rules (missed asks, asks in gray lines, old "
                "times, prep said twice) could not be read for yesterday."]
    lines = ["Four newer rules, report-only (they do not count in the score "
             "yet):"]
    for rule in RULE_IDS:
        s = summary.get(rule) or {}
        checked, nc = s.get('checked', 0), s.get('not_checked', 0)
        if not checked:
            why = max((s.get('not_checked_reasons') or {}).items(),
                      key=lambda kv: kv[1], default=('', 0))[0]
            lines.append("%s: no letter could be checked (%d not checked%s)."
                         % (_LABELS[rule], nc, (': ' + why) if why else ''))
            continue
        lines.append("%s: %d found in %d of %d letters checked; %d letters "
                     "not checked." % (_LABELS[rule], s.get('findings', 0),
                                       s.get('letters_with_findings', 0),
                                       checked, nc))
        if rule == 'nothing_missed' and (s.get('held_back') or s.get('handled')):
            lines.append("Not counted as missed: %d the letter kept but did "
                         "not print (the five-item To do list or another "
                         "layout rule), %d the parent already marked Done or "
                         "Hide." % (s.get('held_back', 0), s.get('handled', 0)))
    return lines


def measure_answer_key(path=None) -> dict:
    """Run the four rules over the saved answer-key letters (rows only, no
    markup, no source emails). A measurement on saved letters, not a
    fleet rate."""
    import json
    import os
    path = path or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                'tests', 'fixtures', 'letter_answer_key',
                                'letters.json')
    with open(path, encoding='utf-8') as fh:
        letters = json.load(fh)['letters']
    results, found = [], []
    for item in letters:
        letter = letter_from_rows(item.get('rows') or [],
                                  item.get('letter_day'))
        roster = list(item.get('kid_names') or [])
        res = grade_letter(letter, raw_html=None, roster=roster or None)
        results.append(res)
        for rule, r in res.items():
            for f in r.get('findings') or []:
                found.append((item.get('label'), rule, f['detail']))
    return {'letters': len(letters), 'summary': summarize(results),
            'findings': found}


if __name__ == '__main__':  # python letter_standard_report.py
    out = measure_answer_key()
    print('answer-key letters:', out['letters'])
    for rule, s in out['summary'].items():
        print('%-18s checked=%d not_checked=%d letters_with_findings=%d '
              'findings=%d %s' % (rule, s['checked'], s['not_checked'],
                                  s['letters_with_findings'], s['findings'],
                                  s['not_checked_reasons']))
    for label, rule, detail in out['findings']:
        print('  %s | %s | %s' % (label, rule, detail))
