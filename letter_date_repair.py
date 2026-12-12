"""Dates in a letter that its own email contradicts, repaired in code
(GitHub issue 655).

date_second_read.py (PR 647) fixes wrong dates a model flags and a quote
proves. It never drops a row, and it cannot see these without a verdict:

- A to-do whose own email gave a window that has already closed ("Raffle
  Ticket Turn-In (Oct. 14-15) ... next Wednesday and Thursday") was printed
  under the letter's own date. Closed window: the to-do leaves the letter.
  Open window: it keeps its real first day and its last day.
- A to-do whose email says "Due Oct. 15" sat on the letter's day, Oct 16.
  Its deadline is the day the email cues. It is never dropped here: the
  stale rule at render owns that.
- An event written "Oct 18-19" shown without its last day, with a detail
  line that invented "or 20".
- A weekly class whose detail said "through Nov 8" while its email lists
  Sundays to Dec 13.

Everything here reads the clause of the row's OWN email that is about that
row (date_second_read._units + _binds_row); one range per bound clause,
never one range for a whole multi-item email. A row with no source id, or
whose source is not in hand, is not touched.

Choosing the date is separate from reading one (issue 655, reopened). An
action's date is the deadline its sources state, not a later day the same
email gives the event. A later email replaces that date only when it is
the same item: it shares the item's own link, and the deadline sentence
does not name a different thing. The newest email's deadline wins. If
that day is already past by more than the stale grace and the row shows
a later day, the to-do leaves. If it is still upcoming, the row takes
that day, and the row then cites the email that stated it. A same-day
clock decides which email is newer. If the clock cannot, the row keeps
the date it already has. Two rows with the same name stay two rows unless
the emails prove they are one occurrence: they share that item's own
link, or one email states a day the other also states. Only a later
email may then replace the day. A second copy of an event on a day its
own email never states leaves, beside the copy on the day the email does
state. Nothing is kept between calls. The emails of one call are the
only mail it can see, so one account's letter cannot pick up another
account's date.
"""
import re
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime

import date_second_read as dsr

MAX_SPAN_DAYS = dsr.MAX_SPAN_DAYS
MAX_HORIZON_DAYS = 400

_CLOCK_SUFFIX_RE = re.compile(r'^\d{4}-\d{2}-\d{2}[ T]\d{1,2}:\d{2}')
_THROUGH_RE = re.compile(
    r'(?i)\b(?:through|thru)\s+'
    r'(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|'
    r'aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
    r'\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b')
_MONTHS = ('jan', 'feb', 'mar', 'apr', 'may', 'jun',
           'jul', 'aug', 'sep', 'oct', 'nov', 'dec')
# The number is a clock, not a day: "5 pm", "5:30", "5-7 pm", "5 to 7 pm".
_NOT_A_DAY_AFTER_RE = re.compile(
    r'(?i)^\s*(?:'
    r':\d|[ap]\.?m\b'
    r'|(?:-|–|—|\bto\b)\s*\d{1,2}(?:[:.]\d{2})?'
    r'(?:\s*[ap]\.?m\b|\s+(?:in\s+the\s+)?(?:morning|afternoon|evening|night)\b)'
    r')')
# "5 and 7 pm" is a clock range. "20 and 7 pm" is still a day.
_CLOCK_AND_RE = re.compile(
    r'(?i)^\s*\band\b\s*\d{1,2}(?:[:.]\d{2})?'
    r'(?:\s*[ap]\.?m\b|\s+(?:in\s+the\s+)?'
    r'(?:morning|afternoon|evening|night)\b)')
# Words that make the dates in front of them the to-do's own window
# ("Turn-In (Oct. 14–15)"), not the event the to-do is about.
_WINDOW_CUE_RE = re.compile(
    r'(?i)\b(?:turn[\s-]?ins?|submit(?:ted)?|due|deadline|return(?:ed)?|'
    r'drop[\s-]?offs?|hand[\s-]?ins?|bring|closes?|closing|rsvp|'
    r'by|before|until|no\s+later\s+than)\b')
# A day joined to the date in front of it: a bare day ("or 20", ", 17",
# "-20") or a month and a day ("or Oct 20").
_MONTH_ALT = (
    r'jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|'
    r'aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?')
_TAIL_TOKEN_RE = re.compile(
    r'(?i)\s*(?:,|\bor\b|\band\b|\bthrough\b|\bthru\b|&|/|-|–|—)'
    r'\s*(?:(?:,|\bor\b|\band\b|&)\s*)?'
    r'(?:(' + _MONTH_ALT + r')\.?\s+)?'
    r'(\d{1,2})(?:st|nd|rd|th)?\b')
# A time after the day. Any clock counts: "at 5 pm", "from 5 to 7 pm",
# "until 6 pm", "between 5 and 7 pm", "5-7 pm", "by noon", "5 in the evening".
# A bare "morning", "per", "for", or "at a time" is not a clock.
_DAYPART = r'(?:morning|afternoon|evening|night)\b'
_HOUR = r'\d{1,2}(?:[:.]\d{2})?'
_AMPM = r'[ap]\.?m\b'
_RANGE = r'(?:-|–|—|\bto\b|\band\b)'
_AT_CLOCK = (
    rf'(?:{_HOUR}(?:\s*{_AMPM})?(?:\s+(?:in\s+the\s+)?{_DAYPART})?'
    rf'|noon\b|midnight\b)')
_MARKED_CLOCK = (
    rf'(?:{_HOUR}\s*{_RANGE}\s*{_HOUR}'
    rf'(?:\s*{_AMPM}|\s+(?:in\s+the\s+)?{_DAYPART})'
    rf'|{_HOUR}\s*{_AMPM}'
    rf'|\d{{1,2}}[:.]\d{{2}}\b'
    rf'|noon\b|midnight\b'
    rf'|{_HOUR}\s+(?:in\s+the\s+)?{_DAYPART})')
_AT_TIME_RE = re.compile(
    r'(?i)^(?:'
    rf'(?:at|@)\s+{_AT_CLOCK}'
    r'|(?:from|by|until|till|til|starting|between)\b\s+'
    rf'(?:at\s+{_AT_CLOCK}|{_MARKED_CLOCK})'
    rf'|{_HOUR}\s*(?:-|–|—|\bto\b)\s*{_HOUR}'
    rf'(?:\s*{_AMPM}|\s+(?:in\s+the\s+)?{_DAYPART})'
    # The first hour was the day token: "5 to 7 pm", "5-7 pm".
    rf'|(?:-|–|—|\bto\b)\s*{_HOUR}'
    rf'(?:\s*{_AMPM}|\s+(?:in\s+the\s+)?{_DAYPART})'
    rf'|{_HOUR}\s*{_AMPM}'
    rf'|{_AMPM}'
    r'|(?:noon|midnight)\b'
    rf'|{_HOUR}\s+(?:in\s+the\s+)?{_DAYPART}'
    rf'|(?:in\s+the\s+)?{_DAYPART}\s+at\s+{_HOUR}'
    r')')


# ------------------------------------------------------------ small helpers

def _as_day(value):
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None


def _day(value):
    return dsr._day_of(value)


def _with_clock(old_value, new_day):
    """The new day, keeping a clock the old value carried."""
    old = str(old_value or '').strip()
    if _CLOCK_SUFFIX_RE.match(old):
        return new_day.isoformat() + old[10:]
    return new_day.isoformat()


def _is_curated(row):
    try:
        from curated_events import is_curated_row
        return bool(is_curated_row(row))
    except Exception:  # noqa: BLE001
        return False


def window_has_closed(row, today) -> bool:
    """True only for a row whose own last day is strictly before today. A
    deadline with no end_date is False: the 3-day stale grace stays for a
    single past due date."""
    try:
        if not isinstance(row, dict) or _is_curated(row):
            return False
        today = _as_day(today)
        if today is None:
            return False
        end = _day(row.get('end_date') or row.get('end_time'))
        return bool(end is not None and end < today)
    except Exception:  # noqa: BLE001
        return False


def action_range_suffix(row) -> str:
    """' to Oct 15' when the to-do's last day is after its deadline day."""
    try:
        if not isinstance(row, dict):
            return ''
        start = _day(row.get('deadline'))
        end = _day(row.get('end_date'))
        if start is None or end is None or end <= start:
            return ''
        return ' to ' + end.strftime('%b %-d')
    except Exception:  # noqa: BLE001
        return ''


def _hands_off(row, parent_fixed_ids):
    if not isinstance(row, dict) or row.get('_check_hidden'):
        return True
    if id(row) in parent_fixed_ids:
        return True
    if _is_curated(row):
        return True
    marks = ' '.join(str(row.get(k) or '') for k in
                     ('source', 'source_sender', 'source_subject')).lower()
    if ('published school calendar' in marks or 'school_calendar' in marks
            or row.get('_school_calendar') or row.get('_school_calendar_key')):
        return True
    return row.get('_source_backed_amendment_proof') is not None


def _index_emails(emails):
    by_id = {}
    for em in emails or []:
        if not isinstance(em, dict):
            continue
        for key in ('gmail_id', 'id'):
            gid = str(em.get(key) or '').strip()
            if gid and gid not in by_id:
                by_id[gid] = em
    return by_id


def _find_email(row, by_id, originals):
    """The email THIS row cites, by its own source id and no other. The
    in-window email wins; an original is used only when its id is the
    row's and, where the row names a mailbox, the mailbox is too."""
    gid = dsr._source_id(row)
    if not gid or gid.startswith(dsr._LOCAL_PREFIXES):
        return None
    em = by_id.get(gid)
    if isinstance(em, dict):
        return em
    mailbox = str(row.get('source_mailbox_user_id') or '').strip()
    found = []
    for key, orig in (originals or {}).items():
        if not isinstance(orig, dict):
            continue
        if isinstance(key, tuple):
            key_gid = str(key[1]) if len(key) > 1 else ''
            key_box = str(key[0] or '').strip()
        else:
            key_gid, key_box = str(key), ''
        if key_gid != gid:
            continue
        if mailbox and key_box and key_box != mailbox:
            continue
        if not any(orig is f for f in found):
            found.append(orig)
    return found[0] if len(found) == 1 else None


# --------------------------------------------------------- reading an email

def _names_row(unit, row, kind, email_text):
    """The strict bind, plus a subject line that names the thing when the
    only words it lacks are action verbs another sentence of the same
    email uses ("Bake Sale Forms (Due Oct. 15)" beside "Please submit the
    bake sale forms."). A sibling (boys / girls, varsity / JV) still does
    not match."""
    if dsr._binds_row(unit, row, kind, email_text):
        return True
    inst = dsr._instance_tokens(row, kind)
    if not inst:
        return False
    got = dsr._words(unit)
    missing = [w for w in inst if not dsr._covered(w, got)]
    if (not missing or not any(dsr._covered(w, got) for w in inst)
            or not all(w in dsr._CONTINUATION_WORDS for w in missing)):
        return False
    return dsr._siblings(dsr._instance_text(row, kind)) == dsr._siblings(unit)


def _deadlines(unit, row, email_text, anchor):
    """Deadlines this clause cues for this to-do. The strict reader wins.
    A subject line the strict reader cannot see, because the verb lives in
    another sentence, still contributes the deadlines written on that line."""
    found = dsr._cued_days_for(unit, row, 'action', email_text, anchor)
    if found or dsr._binds_row(unit, row, 'action', email_text):
        return found
    if _names_row(unit, row, 'action', email_text):
        return set(dsr._cued_days(unit, anchor))
    return set()


def _span_is_submission_window(unit, span, anchor):
    """The range is when this to-do happens, not when the event does.

    "Turn-In (Oct. 14–15)" is a window: a turn-in word sits in front of
    the range, and no other deadline is named outside it. "Register for
    fall camp October 24–25 by October 20" is not: October 20 is the
    deadline, and the range is the camp."""
    start, end = span
    if any(d < start or d > end for d in dsr._cued_days(unit, anchor)):
        return False
    for hit in dsr.find_dates(unit, anchor=anchor):
        if _day(hit.get('date')) != start:
            continue
        head = unit[:int(hit.get('start') or 0)]
        return bool(_WINDOW_CUE_RE.search(head))
    return False


def _usable_spans(bound, parse_anchor, email_day, windows_only=False):
    """Ranges in the bound clauses. A to-do keeps one only when the clause
    presents it as that to-do's own submission window."""
    spans = []
    if email_day is None:
        return spans
    for unit in bound:
        _days, rng = dsr._quote_days(unit, parse_anchor)
        if rng is None:
            continue
        start, end = rng
        if not (0 <= (end - start).days <= MAX_SPAN_DAYS and start >= email_day):
            continue
        if windows_only and not _span_is_submission_window(
                unit, (start, end), parse_anchor):
            continue
        if (start, end) not in spans:
            spans.append((start, end))
    return spans


def _unit_days(unit, anchor):
    """Every day a unit states, both ends of its range included."""
    days = set(dsr._sentence_days(unit, anchor) or [])
    qdays, rng = dsr._quote_days(unit, anchor)
    days.update(qdays)
    if rng:
        days.update(rng)
    return days


def _stated_days(units, anchor):
    out = set()
    for unit in units:
        out |= _unit_days(unit, anchor)
    return out


def _tidy(text):
    text = re.sub(r'[ \t]{2,}', ' ', text)
    text = re.sub(r'\s+([,.;:!?])', r'\1', text)
    return text.strip()


def _followed_by_day_context(rest):
    """True when the days are followed by nothing, the end of the
    clause, or a time ("at 5 pm", "from 5 to 7 pm"). Anything else
    is not a day."""
    rest = re.sub(r'^[(\[]\s*', '', (rest or '').lstrip())
    if not rest:
        return True
    if rest[0] in '.,;:!?':
        rest = re.sub(r'^[.,;:!?)\]]+\s*', '', rest)
        if not rest or rest[0].isupper():
            return True
    return bool(_AT_TIME_RE.match(rest))


def _tail_is_another_day(match, after):
    """True only when this number is positively a day.

    The default is to keep it. It is a day only when it is joined with
    "or", "and", a comma, a dash, or "through", and what follows is
    nothing, the end of the clause, another day, or a time ("or 20",
    "or 20 at 5 pm", "or 20 from 5 to 7 pm", "10, and 17"). "2 per
    family", "2 for $10", "2 morning sessions", "1st grade", and
    "2 water bottles" stay."""
    phrase = (match.group(0) or '') + (after or '')
    pos = 0
    found = 0
    while True:
        token = _TAIL_TOKEN_RE.match(phrase, pos)
        if not token:
            break
        found += 1
        pos = token.end()
    if not found:
        return False
    return _followed_by_day_context(phrase[pos:])


def _tail_date(match, base):
    """The day this tail names, or None when the number is not a day."""
    day_n = int(match.group(2))
    month_name = match.group(1)
    if month_name:
        month = _MONTHS.index(month_name[:3].lower()) + 1
        year = base.year
    else:
        month, year = base.month, base.year
    try:
        tail = date(year, month, day_n)
    except ValueError:
        return None
    if month_name and tail < base - timedelta(days=60):
        try:
            tail = date(year + 1, month, day_n)
        except ValueError:
            return None
    return tail


def _strip_unstated_tails(text, stated_md, anchor):
    """Delete a day the email never wrote. A number stays unless it is
    positively a day joined onto the date."""
    text = str(text or '')
    if not text:
        return text
    cuts = []
    for hit in dsr.find_dates(text, anchor=anchor):
        base = _day(hit.get('date'))
        if base is None:
            continue
        pos = int(hit.get('start', 0)) + len(str(hit.get('raw') or ''))
        while True:
            m = _TAIL_TOKEN_RE.match(text, pos)
            if not m:
                break
            # Judge this number with the rest of the list still attached,
            # so "1st, 2nd, and 3rd grade" is kept whole or not at all.
            if not _tail_is_another_day(m, text[m.end():]):
                break
            tail = _tail_date(m, base)
            if tail is None:
                break
            if _NOT_A_DAY_AFTER_RE.match(text[m.end():]):
                break
            # "5 and 7 pm" — a clock hour, not a second day. A day past
            # 12 ("or 20 and 7 pm") still comes off.
            hour = int(m.group(2))
            if 1 <= hour <= 12 and _CLOCK_AND_RE.match(text[m.end():]):
                break
            if (tail.month, tail.day) not in stated_md:
                cuts.append((m.start(), m.end()))
            pos = m.end()
    if not cuts:
        return text
    for a, b in sorted(set(cuts), reverse=True):
        text = text[:a] + text[b:]
    return _tidy(text)


def _written_through(text, start_day):
    """(match, day) of "through Nov 8" in a text, or None."""
    m = _THROUGH_RE.search(str(text or ''))
    if not m:
        return None
    mon = _MONTHS.index(m.group(1)[:3].lower()) + 1
    try:
        day = date(start_day.year, mon, int(m.group(2)))
        if day < start_day:
            day = date(start_day.year + 1, mon, int(m.group(2)))
    except ValueError:
        return None
    return m, day


def _run_end(bound, start_day, parse_anchor, letter_day):
    """Last day of an unbroken week-by-week run from the row's start,
    read from the bound clauses only. None when no later week is listed."""
    listed = set()
    horizon = letter_day + timedelta(days=MAX_HORIZON_DAYS)
    for unit in bound:
        for d in _unit_days(unit, parse_anchor):
            if (d.weekday() == start_day.weekday() and start_day <= d <= horizon):
                listed.add(d)
    cur = start_day
    while cur + timedelta(days=7) in listed:
        cur += timedelta(days=7)
    return cur if cur > start_day else None


# ------------------------------------------------------------------- actions

def _repair_action(parsed, row, em, letter_day, counts):
    text = dsr._email_text(em)
    email_day = dsr._email_day(em)
    parse_anchor = email_day or letter_day
    bound = [u for u in dsr._units(text) if _names_row(u, row, 'action', text)]
    if not bound:
        return
    spans = _usable_spans(bound, parse_anchor, email_day, windows_only=True)
    if len(spans) > 1:
        return
    if len(spans) == 1:
        start, end = spans[0]
        # A deadline the email states on its own ("by October 20") is the
        # to-do's day. The range must not replace it.
        stated_due = set()
        for unit in bound:
            stated_due |= _deadlines(unit, row, text, parse_anchor)
        current = _day(row.get('deadline'))
        if stated_due and (any(d < start or d > end for d in stated_due)
                           or (current in stated_due and current != start)):
            spans = []
    if len(spans) == 1:
        start, end = spans[0]
        if end < letter_day:
            for unit in bound:
                if any(d >= letter_day
                       for d in _deadlines(unit, row, text, parse_anchor)):
                    return
            items = parsed.get('action_items')
            if isinstance(items, list):
                for i, it in enumerate(items):
                    if it is row:
                        del items[i]
                        counts['closed'] += 1
                        break
            return
        new_deadline = _with_clock(row.get('deadline'), start)
        new_end = end.isoformat()
        changed = False
        if str(row.get('deadline') or '') != new_deadline:
            row['deadline'] = new_deadline
            changed = True
        if str(row.get('end_date') or '') != new_end:
            row['end_date'] = new_end
            changed = True
        if changed:
            counts['ranges'] += 1
        return

    if email_day is None:
        return
    cued = set()
    for unit in bound:
        cued |= _deadlines(unit, row, text, parse_anchor)
    if len(cued) != 1:
        return
    (target,) = cued
    current = _day(row.get('deadline'))
    if target >= letter_day or current != letter_day:
        return
    for unit in bound:
        days, rng = dsr._quote_days(unit, parse_anchor)
        if letter_day in days or letter_day in dsr._sentence_days(unit, parse_anchor):
            return
        if rng and rng[0] <= letter_day <= rng[1]:
            return
    row['deadline'] = _with_clock(row.get('deadline'), target)
    counts['redated'] += 1


# -------------------------------------------------------------------- events

def _repair_event(row, em, letter_day, counts):
    text = dsr._email_text(em)
    email_day = dsr._email_day(em)
    parse_anchor = email_day or letter_day
    units = dsr._units(text)
    bound = [u for u in units if dsr._binds_row(u, row, 'event', text)]
    row_day = _day(row.get('date'))
    stated = _stated_days(units, parse_anchor)
    stated_md = {(d.month, d.day) for d in stated}

    spans = _usable_spans(bound, parse_anchor, email_day)
    if row_day is not None and len(spans) == 1:
        start, end = spans[0]
        day_stated = dsr._states_day(text, row_day, parse_anchor, written=True)
        if row_day == start or not day_stated:
            changed = False
            cur_end = _day(row.get('end_date'))
            if cur_end is None or cur_end < end or cur_end not in stated:
                if cur_end != end:
                    row['end_date'] = end.isoformat()
                    changed = True
            if not day_stated and row_day != start:
                row['date'] = _with_clock(row.get('date'), start)
                row_day = start
                changed = True
            if changed:
                counts['ranges'] += 1

    text_changed = False
    for key in ('title', 'description'):
        old = row.get(key)
        if not isinstance(old, str) or not old:
            continue
        new = _strip_unstated_tails(old, stated_md, parse_anchor)
        if key == 'title' and not re.search(r'[A-Za-z0-9]', new):
            new = old
        if new != old:
            row[key] = new
            text_changed = True
    if text_changed:
        counts['ranges'] += 1

    if row_day is None:
        return
    run_end = _run_end(bound, row_day, parse_anchor, letter_day)
    if run_end is None:
        return
    moved = False
    for key in ('title', 'description'):
        old = row.get(key)
        if not isinstance(old, str):
            continue
        found = _written_through(old, row_day)
        if found and found[1] < run_end:
            m, _written = found
            from row_hygiene import _short_day
            row[key] = old[:m.start(1)] + _short_day(run_end) + old[m.end():]
            moved = True
    prev = _day(row.get('_series_last'))
    if prev != run_end:
        row['_series_last'] = run_end.isoformat()
        if prev is None or prev < run_end:
            moved = True
    if moved:
        counts['through'] += 1


# ------------------------------------------------------------------- the call

# A link is this item's own id when the path carries a number of four or
# more digits. A host, a short id, or a slug with no number is not an item.
# Query strings are stripped so a tracking suffix is not a second item.
_URL_RE = re.compile(r'https?://[^\s<>"\')\]]+', re.I)
_DATES_DIFFER = 'Dates differ in the emails.'
_GENERIC_CHILD = frozenset({'', 'family', 'both', 'unknown', 'all', 'everyone'})


def _stable_links(text):
    """Full paths that carry a long numeric id.

    A bare host, a short id, or a slug with no number is not one item.
    A footer that is only a name (`instagram.com/someschool`) never
    matches. Query strings are stripped so a tracking suffix is not a
    second item.
    """
    found = set()
    for raw in _URL_RE.findall(str(text or '')):
        base = raw.split('#', 1)[0].split('?', 1)[0].rstrip('.,);')
        path = base.split('://', 1)[-1].lower()
        slash = path.find('/')
        if slash < 0:
            continue
        if not re.search(r'/\d{4,}(?:/|$)', path[slash:]):
            continue
        found.add(path)
    return found


def _item_links(text, pool, row, kind):
    """Links in this email that name this row and nothing else.

    A link that also appears on mail which never uses the row's words
    is chrome (a footer, a course home), not this item.
    """
    inst = dsr._instance_tokens(row, kind)
    mine = _stable_links(text)
    if not mine or not inst:
        return set()
    good = set()
    for link in mine:
        chrome = False
        for em in pool:
            body = dsr._email_text(em)
            if link not in _stable_links(body):
                continue
            if not any(dsr._covered(w, dsr._email_words(body)) for w in inst):
                chrome = True
                break
        if not chrome:
            good.add(link)
    return good


def _covers_row(units, row, kind, email_text):
    """Clauses that together name this row.

    The same coverage rule as one clause (_binds_row): every word of the
    row is in the union, or absent from the whole email. A deadline in
    one sentence and the event's name in the next still name one to-do.
    """
    inst = dsr._instance_tokens(row, kind)
    if not inst:
        return []
    email_words = dsr._email_words(str(email_text or ''))
    relevant = []
    union = set()
    for unit in units or []:
        got = dsr._words(unit)
        if any(dsr._covered(w, got) for w in inst):
            relevant.append(unit)
            union |= got
    if not relevant:
        return []
    for w in inst:
        if dsr._covered(w, union):
            continue
        if any(ch.isdigit() for ch in w):
            return []
        if not dsr._covered(w, email_words):
            continue
        return []
    if not any(dsr._covered(w, union) for w in inst):
        return []
    return relevant


def _claim_is_another_item(clause, row, kind):
    """True when a word inside the row's own name belongs to something else.

    Words in front of the name are the email's label ("Assignment Due
    Date Changed:"). A word between the name and the date is a different
    item ("Lab Report Reflection"). Cue words and the row's own words
    are not that.
    """
    inst = dsr._instance_tokens(row, kind)
    if not inst:
        return True
    first = None
    for match in re.finditer(r'[a-z0-9]+', str(clause or '').lower()):
        if any(dsr._covered(w, {match.group(0)}) for w in inst):
            first = match.start()
            break
    if first is None:
        return True
    for word in dsr._words(str(clause)[first:]):
        if dsr._covered(word, inst):
            continue
        if any(ch.isdigit() for ch in word):
            continue
        # A short word ("now", "is") does not name a different item. The
        # same four-letter bar the rest of the letter uses for a word that
        # says which thing a row is.
        if len(word) < 4:
            continue
        if word in dsr._CUE_NOISE or word in dsr._CONTINUATION_WORDS:
            continue
        return True
    return False


def _deadline_days(units, row, kind, email_text, anchor):
    """Deadline days these clauses state for this row.

    A fully bound clause uses the strict reader. A clause that only
    carries some of the row's words still counts when the cue's own
    words name the row, so a deadline sitting in the next sentence is
    not thrown away.
    """
    inst = dsr._instance_tokens(row, kind)
    found = set()
    for unit in units or []:
        strict = _deadlines(unit, row, email_text, anchor)
        if strict or dsr._binds_row(unit, row, kind, email_text):
            found |= set(strict)
            continue
        for day, _start, _end, cue in dsr._abs_hits(unit, anchor):
            if not cue:
                continue
            if any(dsr._covered(w, dsr._words(cue)) for w in inst):
                found.add(day)
    return found


def _grace_days():
    try:
        from row_hygiene import STALE_TODO_GRACE_DAYS
        return int(STALE_TODO_GRACE_DAYS)
    except Exception:  # noqa: BLE001
        return 3


def _sent_at(em):
    """When this email was sent, including the clock. None if we cannot
    tell, so a missing clock never counts as newer than another email."""
    if not isinstance(em, dict):
        return None
    raw = em.get('date')
    if isinstance(raw, datetime):
        return raw
    text = str(raw or '').strip()
    if not text:
        return None
    try:
        return parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None


def _strictly_after(later, earlier):
    """True only when both clocks parsed and later is after earlier.
    Equal clocks, or a clock we could not read, are not an order."""
    if later is None or earlier is None:
        return False
    try:
        return later > earlier
    except TypeError:
        return False


def _emails_in_call(emails, originals):
    """The mail this call was handed, once each. Nothing else."""
    out = []
    seen = set()
    pool = list(emails or [])
    if isinstance(originals, dict):
        pool.extend(originals.values())
    for em in pool:
        if not isinstance(em, dict):
            continue
        gid = str(em.get('gmail_id') or em.get('id') or '').strip()
        key = gid or id(em)
        if key in seen:
            continue
        seen.add(key)
        out.append(em)
    return out


def _note_dates_differ(row):
    desc = str(row.get('description') or '')
    if _DATES_DIFFER.lower() in desc.lower():
        return False
    row['description'] = (desc + ' ' + _DATES_DIFFER).strip()
    return True


def _child_key(row):
    return str(row.get('child') or row.get('child_name') or '').strip().casefold()


def _children_can_share(rows):
    named = [c for c in (_child_key(r) for r in rows) if c not in _GENERIC_CHILD]
    return len(set(named)) <= 1


def _point_row_at_email(row, em):
    """The row cites the email that supports its date. The id it cited
    before is kept beside it."""
    new_id = str((em or {}).get('gmail_id') or (em or {}).get('id') or '').strip()
    if not new_id:
        return
    old = str(dsr._source_id(row) or '')
    if old and old != new_id:
        row['_earlier_source_id'] = old
    if row.get('source_email_id') and not row.get('gmail_id'):
        row['source_email_id'] = new_id
    else:
        row['gmail_id'] = new_id


def _drop_row(parsed, key, row):
    items = parsed.get(key)
    if not isinstance(items, list):
        return False
    for i, it in enumerate(items):
        if it is row:
            del items[i]
            return True
    return False


def _reconcile_actions(parsed, emails, by_id, originals, letter_day,
                       parent_fixed_ids, counts):
    """One deadline per to-do.

    The deadline the sources state is the to-do's day. A later day in the
    same email (the party, the letter's own day) is not. Another email
    replaces that day only when it shares this item's link, its deadline
    sentence is still about this item, and its send time is after the
    email the row cites. A tie, or a clock we cannot read, keeps the
    current date. The row then cites the email that won.
    """
    grace = _grace_days()
    pool = _emails_in_call(emails, originals)
    items = parsed.get('action_items')
    if not isinstance(items, list):
        return
    for row in list(items):
        try:
            if _hands_off(row, parent_fixed_ids):
                continue
            cited = _find_email(row, by_id, originals)
            if not isinstance(cited, dict):
                continue
            cited_text = dsr._email_text(cited)
            cited_links = _item_links(cited_text, pool, row, 'action')
            cited_at = _sent_at(cited)
            cited_due = None
            newer = []
            for em in pool:
                text = dsr._email_text(em)
                same = em is cited
                if not same and not (
                        cited_links and cited_links & _stable_links(text)):
                    continue
                anchor = dsr._email_day(em) or letter_day
                units = dsr._units(text)
                if same:
                    covered = _covers_row(units, row, 'action', text)
                else:
                    covered = [u for u in units
                               if not _claim_is_another_item(u, row, 'action')
                               and _covers_row([u], row, 'action', text)]
                if not covered:
                    continue
                dues = _deadline_days(covered, row, 'action', text, anchor)
                if len(dues) != 1:
                    continue
                due = next(iter(dues))
                if same:
                    cited_due = due
                    continue
                at = _sent_at(em)
                if not _strictly_after(at, cited_at):
                    continue
                newer.append((at, due, em))
            winning_em = None
            from_other = False
            if newer:
                newest_at = max(item[0] for item in newer)
                top = [item for item in newer if item[0] == newest_at]
                if len({item[1] for item in top}) == 1:
                    _at, newest_due, winning_em = top[0]
                    from_other = True
                elif cited_due is None:
                    continue
                else:
                    newest_due = cited_due
            elif cited_due is not None:
                newest_due = cited_due
            else:
                continue
            current = _day(row.get('deadline'))
            if current == newest_due:
                if from_other:
                    _point_row_at_email(row, winning_em)
                continue
            if newest_due < letter_day:
                # Only a row sitting on a later day. A blank day, or a
                # day already before this deadline, stays for the renderer.
                if current is None or current <= newest_due:
                    continue
                if (letter_day - newest_due).days > grace:
                    if _drop_row(parsed, 'action_items', row):
                        counts['closed'] += 1
                    continue
                row['deadline'] = _with_clock(row.get('deadline'), newest_due)
                if from_other:
                    _point_row_at_email(row, winning_em)
                counts['redated'] += 1
                continue
            # Still upcoming. Only a later email about this same item
            # replaces the day. The cited email's own future cue stays.
            if not from_other:
                continue
            row['deadline'] = _with_clock(row.get('deadline'), newest_due)
            _point_row_at_email(row, winning_em)
            counts['redated'] += 1
        except Exception as exc:  # noqa: BLE001
            print(f'[letter-dates] row skipped (fail-open): {type(exc).__name__}')


def _days_about(em, row, kind, anchor):
    text = dsr._email_text(em)
    covered = _covers_row(dsr._units(text), row, kind, text)
    days = set()
    for unit in covered:
        for hit in dsr.find_dates(unit, anchor=anchor):
            day = _day(hit.get('date'))
            if day is not None:
                days.add(day)
    return days


def _shared_item_link(row_a, em_a, row_b, em_b, kind, pool):
    """Both emails carry this row's own link. A footer that also sits on
    mail about something else does not count."""
    left = _item_links(dsr._email_text(em_a), pool, row_a, kind)
    right = _item_links(dsr._email_text(em_b), pool, row_b, kind)
    return bool(left and right and (left & right))


def _same_occurrence(row_a, em_a, days_a, row_b, em_b, days_b, kind, pool):
    """True when the two emails are about one occurrence, not two things
    that happen to share a name.

    A shared item link is one occurrence. So is one email stating a day
    the other email also states: it is talking about that occurrence, and
    it adds a day of its own. A matching name is not this. A short gap
    between the days is not this.
    """
    if not days_a or not days_b or days_a == days_b:
        return False
    if _shared_item_link(row_a, em_a, row_b, em_b, kind, pool):
        return True
    return bool(days_a & days_b)


def _chosen_update(older_days, newer_days):
    """The one day the later email states for this occurrence, or None
    when that email does not say exactly one day we can keep."""
    if len(newer_days) == 1:
        return next(iter(newer_days))
    added = newer_days - older_days
    if len(added) == 1:
        return next(iter(added))
    return None


def _collapse_pair(parsed, key, field, packed, kind, pool, counts):
    """Drop one of two rows only when they are one occurrence and the
    later email names exactly one day to keep. Otherwise leave both."""
    (row_a, em_a, days_a), (row_b, em_b, days_b) = packed
    if not _same_occurrence(row_a, em_a, days_a, row_b, em_b, days_b,
                            kind, pool):
        return
    at_a, at_b = _sent_at(em_a), _sent_at(em_b)
    if _strictly_after(at_b, at_a):
        chosen = _chosen_update(days_a, days_b)
        keeper, keeper_em, other = row_b, em_b, row_a
    elif _strictly_after(at_a, at_b):
        chosen = _chosen_update(days_b, days_a)
        keeper, keeper_em, other = row_a, em_a, row_b
    else:
        return
    if chosen is None:
        return
    if _day(keeper.get(field)) != chosen:
        keeper[field] = _with_clock(keeper.get(field), chosen)
        counts['redated'] += 1
    if str(dsr._source_id(keeper) or '') != str(
            keeper_em.get('gmail_id') or keeper_em.get('id') or ''):
        _point_row_at_email(keeper, keeper_em)
    if _drop_row(parsed, key, other):
        counts['closed'] += 1
    _note_dates_differ(keeper)


def _reconcile_events(parsed, emails, by_id, originals, letter_day,
                      parent_fixed_ids, counts):
    """Two emails, one event, two days: one row only when the emails
    prove it is one occurrence and the later email names the day.

    A matching name is not that proof. Three or more rows stay. So does
    a pair we cannot order, or that names two kids.
    """
    from event_reconcile import normalize_title_key
    items = parsed.get('events')
    if not isinstance(items, list):
        return
    groups = {}
    for row in items:
        if not isinstance(row, dict):
            continue
        key = normalize_title_key(row.get('title'))
        if not key:
            continue
        groups.setdefault(key, []).append(row)
    for group in groups.values():
        try:
            # A third row (another week, a protected calendar row, an
            # undated copy) means these are not one disagreement.
            if len(group) != 2 or not _children_can_share(group):
                continue
            if any(_hands_off(r, parent_fixed_ids) for r in group):
                continue
            packed = []
            sources = set()
            for row in group:
                em = _find_email(row, by_id, originals)
                if not isinstance(em, dict) or _day(row.get('date')) is None:
                    packed = []
                    break
                anchor = dsr._email_day(em) or letter_day
                about = _days_about(em, row, 'event', anchor)
                if not about:
                    packed = []
                    break
                sid = str(dsr._source_id(row) or '')
                if not sid or sid in sources:
                    packed = []
                    break
                sources.add(sid)
                packed.append((row, em, about))
            if len(packed) != 2:
                continue
            _collapse_pair(parsed, 'events', 'date', packed, 'event',
                           _emails_in_call(emails, originals), counts)
        except Exception as exc:  # noqa: BLE001
            print(f'[letter-dates] row skipped (fail-open): {type(exc).__name__}')


def _reconcile_action_pairs(parsed, emails, by_id, originals, letter_day,
                            parent_fixed_ids, counts):
    """Two to-do rows become one only when the emails prove one occurrence
    and the later email names the deadline. A shared name is not proof.
    """
    from event_reconcile import normalize_title_key
    items = parsed.get('action_items')
    if not isinstance(items, list):
        return
    groups = {}
    for row in items:
        if not isinstance(row, dict):
            continue
        name = row.get('task') or row.get('title')
        if not isinstance(name, str):
            continue
        key = normalize_title_key(name)
        if not key:
            continue
        groups.setdefault(key, []).append(row)
    for group in groups.values():
        try:
            if len(group) != 2 or not _children_can_share(group):
                continue
            if any(_hands_off(r, parent_fixed_ids) for r in group):
                continue
            packed = []
            sources = set()
            for row in group:
                em = _find_email(row, by_id, originals)
                if not isinstance(em, dict) or _day(row.get('deadline')) is None:
                    packed = []
                    break
                anchor = dsr._email_day(em) or letter_day
                about = _days_about(em, row, 'action', anchor)
                if not about:
                    packed = []
                    break
                sid = str(dsr._source_id(row) or '')
                if not sid or sid in sources:
                    packed = []
                    break
                sources.add(sid)
                packed.append((row, em, about))
            if len(packed) != 2:
                continue
            _collapse_pair(parsed, 'action_items', 'deadline', packed,
                           'action', _emails_in_call(emails, originals),
                           counts)
        except Exception as exc:  # noqa: BLE001
            print(f'[letter-dates] row skipped (fail-open): {type(exc).__name__}')


def _drop_unstated_event_copies(parsed, emails, by_id, originals, letter_day,
                                parent_fixed_ids, counts):
    """A second copy on a day its own email never states leaves.

    The email states one day, and one row is already on that day. Any
    other copy of the same name from that same email is a day the email
    did not give. A lone row is left where it is. Two stated days are
    two occurrences and both stay.
    """
    from event_reconcile import normalize_title_key
    items = parsed.get('events')
    if not isinstance(items, list):
        return
    groups = {}
    for row in items:
        if not isinstance(row, dict):
            continue
        name = row.get('title')
        if not isinstance(name, str):
            continue
        key = normalize_title_key(name)
        if not key:
            continue
        groups.setdefault(key, []).append(row)
    for group in groups.values():
        try:
            clusters = {}
            for row in group:
                if _hands_off(row, parent_fixed_ids):
                    continue
                sid = str(dsr._source_id(row) or '')
                em = _find_email(row, by_id, originals)
                if not sid or not isinstance(em, dict):
                    continue
                clusters.setdefault(sid, []).append((row, em))
            for cluster in clusters.values():
                if len(cluster) < 2 or not _children_can_share(
                        [r for r, _ in cluster]):
                    continue
                em = cluster[0][1]
                anchor = dsr._email_day(em) or letter_day
                about = _days_about(em, cluster[0][0], 'event', anchor)
                if len(about) != 1:
                    continue
                stated = next(iter(about))
                if not any(_day(r.get('date')) == stated for r, _ in cluster):
                    continue
                for row, _em in cluster:
                    if _day(row.get('date')) == stated:
                        continue
                    if _drop_row(parsed, 'events', row):
                        counts['closed'] += 1
        except Exception as exc:  # noqa: BLE001
            print(f'[letter-dates] row skipped (fail-open): {type(exc).__name__}')


def repair_letter_dates(parsed, emails, letter_day, originals=None,
                        parent_fixed_ids=None) -> dict:
    counts = {'closed': 0, 'redated': 0, 'ranges': 0, 'through': 0}
    letter_day = _as_day(letter_day)
    if letter_day is None or parent_fixed_ids is None or not isinstance(parsed, dict):
        return counts
    by_id = _index_emails(emails)
    for kind, key in (('event', 'events'), ('action', 'action_items')):
        rows = parsed.get(key)
        if not isinstance(rows, list):
            continue
        for row in list(rows):
            try:
                if _hands_off(row, parent_fixed_ids):
                    continue
                em = _find_email(row, by_id, originals)
                if not isinstance(em, dict):
                    continue
                if kind == 'action':
                    _repair_action(parsed, row, em, letter_day, counts)
                else:
                    _repair_event(row, em, letter_day, counts)
            except Exception as exc:  # noqa: BLE001
                print(f'[letter-dates] row skipped (fail-open): {type(exc).__name__}')
    _reconcile_actions(parsed, emails, by_id, originals, letter_day,
                       parent_fixed_ids, counts)
    _reconcile_action_pairs(parsed, emails, by_id, originals, letter_day,
                            parent_fixed_ids, counts)
    _reconcile_events(parsed, emails, by_id, originals, letter_day,
                      parent_fixed_ids, counts)
    _drop_unstated_event_copies(parsed, emails, by_id, originals, letter_day,
                                parent_fixed_ids, counts)
    if any(counts.values()):
        print(f"[letter-dates] closed={counts['closed']} "
              f"redated={counts['redated']} ranges={counts['ranges']} "
              f"through={counts['through']}")
    return counts
