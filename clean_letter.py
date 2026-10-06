"""The clean letter: every printed item is important and appears once.

Founder, Oct 5 2026, after grading letters of 30 to 50 items each: "TOO MANY
ITEMS. God this shouldn't be this hard." Then, the same day: "Not
necessarily fewer if the family genuinely has that many important things to
flag. Just CLEANER." and "No repeats. No standalone events that say things
like 'Bring shoes'."

So this is a render-time SHAPE of the one-brain letter, not a count cap.
Nothing is deleted from the store, nothing goes to the Hidden footer, and
nothing is marked done or dismissed: a row that does not print today simply
is not printed, and comes back as its day gets close.

The shape (``shape`` below, applied at the end of
``DigestSender._one_brain_chronological_sections`` so the HTML, the text
twin, the subject and the preview all read the same rows):

1. Schedule change(s) stay at the top, unchanged (schedule_change_lead.py).
2. Today (Tonight in an evening letter) and Tomorrow: every event, in full.
3. This week (day+2 through day+6): every event, as a compact row, sorted
   by day. No cap.
4. Coming up (beyond day+6): ONLY an important item, as a compact row: a
   school closure / no-school day within 14 days, or a writer must-know row.
   Every other far-off event does not print in the daily letter.
5. To do (bottom): every to-do EXCEPT pure prep and homework, dated within
   14 days (an overdue one still owed counts) or undated, through the
   existing to-do cap untouched (todo_cap.most_urgent_v2: five, soonest
   first, undated after the dated ones, today and tomorrow never cut). A
   must-know to-do always prints at any date; if the cap would cut one it
   follows the five. The test is inverted on purpose: a list of "real ask"
   verbs misses asks ("Order yearbook", "Schedule Jack's physical", "Venmo
   the coach"), and a missed ask is a lost to-do. Pure prep (bring, wear,
   pack, dress, send in, return library books, study, practice, read) and
   homework turn-ins ("Complete the unit test", "make a sign") are the only
   things held back, and never a to-do with a real ask in it.
6. Only a TO-DO can be prep. An event row is always an event, whatever it is
   titled ("Dress Rehearsal for the Fall Play", "Pack 12: Pack Meeting",
   "Field Day: wear sneakers" print as events). ONE narrow exception, for
   the founder's "no standalone 'Bring shoes' events": an event nests as the
   gray line under another event only when its FULL title starts with a prep
   phrase (bring but not "bring your child", wear, pack a/your/lunch/snack,
   dress in/up/as/nicely, send in; word-bounded), it is not must-know, it has
   no clock time, and a different event PRINTS the same day that it provably
   belongs to (``nest_prep_events``). Otherwise it prints as an event. A prep to-do nests as the
   small gray line under its event through event_context. With no printed
   event to sit under, it prints in To do when it is due today or tomorrow
   (nothing due those days prints nowhere); otherwise it waits. A to-do that
   merely restates its event ("Complete 8th Grade ELA Unit 1 Test" under
   "8th Grade ELA: Unit 1 Test") adds nothing and is not printed unless its
   event is not printed and it is due today or tomorrow.
7. No repeats: a school email's copy of a closure the published school
   calendar already shows on the same day prints once, as the calendar row,
   but only when the two are provably the same school (same name or alias
   after school_key normalization), never on a kid in common, the email row
   is not must-know, and its WHOLE title and description say nothing the
   calendar row does not ("Chess Club: no class (holiday)", "Aftercare:
   closed for the holiday", "ECFS: Holiday / Aftercare open 8-6" all stay).
   The existing say-it-once passes (letter_standard.one_fact_one_row) run
   once more on exactly the printed rows.
8. Undated events print only if the writer marked them must-know, they are
   a school closure or break ("Fall Recess (school closed through Nov 29)"),
   or their end date is today or later; they print under "Date to confirm".
9. Never empty: if the shape would print nothing while the letter had rows,
   the letter is left as it was.

Nothing is marked compact unless the whole shape succeeds (all or nothing).
Every row not printed (far-off, undated or past events, a repeat or prep event
that folded into another row, every to-do that waits or is cut by the cap) is
listed in an invisible comment in the stored letter (``held_ids_comment``) so
carry_forward can still bring them back on a later morning: carry_forward
only carries rows it finds in the last DELIVERED letter, and a far-off row
the clean letter did not print would otherwise depend on the writer
retyping it from memory. The comment never rides to Resend
(letter_fit.mailed_html strips it).

Switch: ``CLEAN_LETTER``. Render's web service is at its 300-variable cap,
so the default lives here: unset = ON for the accounts in ``ALLOWLIST``
(the founder alone for now), ``CLEAN_LETTER=0`` turns it off for everyone, and
``CLEAN_LETTER_ACCOUNTS`` may only narrow the list. Every other family's
letter is byte-identical.
SUNSET: widen to the fleet after two clean weeks graded off delivered
Resend HTML; delete the switch once it is the only letter shape.
"""

from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta

# Founder only until she has seen it on her own letter (2026-10-05: "show me
# how this would work for me before anyone else"). Becky, Jordan and Rachel
# were the planned next three; add them back on her yes.
ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
})

FLAG = 'CLEAN_LETTER'
ACCOUNTS_ENV = 'CLEAN_LETTER_ACCOUNTS'

THIS_WEEK = 'This week'
COMING_UP = 'Coming up'

# Day+2 through day+6 is "this week"; a closure is worth a glance this many
# days out; a real ask is a to-do this many days before it is due.
WEEK_LAST_DAY = 6
IMPORTANT_DAYS = 14
TODO_DAYS = 14

_FALSY = ('0', 'false', 'no', 'off')
_UNDATED_HEADING = 'Date to confirm'
_TODO_HEADING = 'To do'
_GENERIC_KIDS = frozenset({'', 'family', 'both', 'unknown', 'none', '?', 'all'})

_HELD_RE = re.compile(r'<!--dn-clean-held:([^>]*)-->')
_ID_OK = re.compile(r'^[A-Za-z0-9_-]{1,80}$')


def enabled_for(email) -> bool:
    """On for the allowlisted accounts unless switched off. Read at
    call time. The env list can only narrow, never widen."""
    addr = (email or '').strip().lower()
    if not addr or addr not in ALLOWLIST:
        return False
    if (os.environ.get(FLAG) or '').strip().lower() in _FALSY:
        return False
    raw = (os.environ.get(ACCOUNTS_ENV) or '').strip()
    if raw:
        wanted = {e.strip().lower() for e in raw.split(',') if e.strip()}
        return addr in wanted
    return True


# ---------------------------------------------------------------- what is it
def _text(item, kind=None) -> str:
    item = item if isinstance(item, dict) else {}
    if kind == 'event':
        return str(item.get('title') or '')
    return str(item.get('task') or item.get('title') or '')


_PREFIX_RE = re.compile(r'^\s*[^:]{1,60}:\s+(?=\S)')
_LEAD_FILLER_RE = re.compile(
    r"^\s*(?:reminder\s*[:\-]\s*|remember\s+to\s+|don'?t\s+forget\s+to\s+|"
    r"please\s+|to\s+do\s*:\s*)", re.I)


def _core(text: str) -> str:
    """The instruction itself: an "Org:" or kid prefix and a leading
    "Reminder:" / "Please" set aside."""
    out = str(text or '').strip()
    for _ in range(2):
        out = _LEAD_FILLER_RE.sub('', out)
        out = _PREFIX_RE.sub('', out, count=1)
    return out.strip()


_ASK_RE = re.compile(
    r"\b(?:rsvp|r\.s\.v\.p|pay(?!\s+attention)|payment|payments|deposit|"
    r"tuition|fees?\s+(?:due|owed|by)|register|registration|re-?enroll|"
    r"enroll|enrollment|sign[\s-]?up|signup|reply|respond|signature|"
    r"sign(?:ed)?|waiver|permission\s+slip|venmo|zelle|paypal|cash\s?app|"
    r"opt\s+(?:in|out)|add\s+funds|buy\s+tickets?|online\s+check[\s-]?in)\b",
    re.I)
# An ask led by its verb ("Order yearbook by Oct 10", "Schedule Jack's
# physical", "Renew membership"). Read on the core, so an "Org:" prefix does
# not hide it.
_ASK_LEAD_RE = re.compile(
    r"^(?:order|purchase|schedule|confirm|submit|upload|apply|renew|update|"
    r"fill\s+(?:out|in)|check[\s-]in|opt\s+(?:in|out)|add\s+funds)\b", re.I)
_SIGN_NOUN_RE = re.compile(
    r"\b(?:make|making|made|draw|paint|bring|hold|carry|poster|a|the)\s+"
    r"(?:a\s+|the\s+)?signs?\b(?!\s+(?:up|the|and|this|your|his|her))", re.I)
_BOOK_RE = re.compile(
    r"(?:^|\bto\s+)book\b(?!\s+(?:report|fair|club|order|swap|drive|bag|"
    r"look|list|bin|exchange))", re.I)
_FORM_RE = re.compile(
    r"\b(?:submit|return|turn\s+in|hand\s+in|send\s+in|send\s+back|"
    r"fill\s+out|fill\s+in|complete|upload|sign)\b[^.;]*?\b(?:form|forms|"
    r"application|applications|paperwork|questionnaire|survey|contract|"
    r"slip|waiver|documents?)\b", re.I)


def is_real_ask(item) -> bool:
    """Pay, sign, RSVP, reply, register, book, order, schedule, confirm,
    submit, upload, apply, renew, update, opt in, add funds, return a form.

    Used to keep an ask OFF the gray prep line and to veto the prep and
    homework tests below. It is no longer the gate for the To do list (the
    list is "everything but pure prep or homework"), so a miss here costs a
    Done button on a gray line, never a lost to-do. "Complete the unit
    test", "read chapter 3" and "bring shoes" are still not asks. Asked
    about again (reminder_memory) always counts, as it does for the to-do
    cap."""
    if not isinstance(item, dict):
        return False
    if item.get('_asked_again'):
        return True
    text = _text(item)
    if not text.strip():
        return False
    core = _core(text)
    if _FORM_RE.search(text):
        return True
    if _BOOK_RE.search(core):
        return True
    if _ASK_LEAD_RE.match(core):
        return True
    match = _ASK_RE.search(text)
    if not match:
        return False
    word = match.group(0).lower()
    if word in ('sign', 'signed') and _SIGN_NOUN_RE.search(text):
        # "Make a sign for the game" is not "sign the form".
        if not _ASK_RE.search(_SIGN_NOUN_RE.sub(' ', text)):
            return False
    return True


_PREP_RE = re.compile(
    r"^(?:(?:bring|wear|pack|dress)\b|"
    r"send\s+in\b|send\s+(?:\w+\s+){1,2}(?:in|with)\b|"
    r"return\s+(?:(?:[\w']+\s+){0,3}?library\s+books?|"
    r"(?:the\s+|your\s+|his\s+|her\s+|their\s+)?books?)\b|"
    r"(?:study|practice|read|review)\s+(?:for|the|your|his|her|their|a|an|"
    r"at\s+home|\d|spelling|vocab\w*|math|words|lines|notes|chapters?|"
    r"pages?|books?|minutes?|daily|nightly|every|each)\b)", re.I)
# Homework and turn-in style items the letter holds back ("Complete 8th
# Grade ELA Unit 1 Test"). Never a form: a form is an ask.
_HOMEWORK_RE = re.compile(
    r"^(?:(?:complete|finish|do|work\s+on|write|memorize|prepare|prep)\s+"
    r"[\w\s#.\-']{0,60}?\b(?:test|quiz|exam|homework|assignment|worksheet|"
    r"reading|essay|chapters?|unit)\b|book\s+report\b|make\s+a\s+sign\b)",
    re.I)


def is_must_know(item) -> bool:
    return str((item or {}).get('_editorial_layer') or '').strip() == 'must_know'


def is_prep(item, kind='action') -> bool:
    """Pure prep: an instruction to bring, wear, pack, send in, dress,
    return library books, study, practice or read, with no real ask in it.

    ONLY A TO-DO CAN BE PREP. An event row is always an event, whatever it
    is titled ("Dress Rehearsal for the Fall Play", "Pack 12: Pack Meeting",
    "Field Day: wear sneakers and bring water" are events). A must-know row
    is never prep."""
    if kind == 'event' or not isinstance(item, dict):
        return False
    if is_must_know(item) or is_real_ask(item):
        return False
    return bool(_PREP_RE.match(_core(_text(item, kind))))


def is_homework(item) -> bool:
    if not isinstance(item, dict) or is_must_know(item) or is_real_ask(item):
        return False
    return bool(_HOMEWORK_RE.match(_core(_text(item))))


def is_holdback(item) -> bool:
    """A to-do the letter keeps off the To do list (it is the gray line
    under its event, or nothing): pure prep or homework, no real ask, never
    a must-know row."""
    return is_prep(item) or is_homework(item)


_STOP = frozenset("""
a an the and or of to for in on at by with from your his her their our my
complete completed finish take attend do prepare prep sit study review
for is are be this that due today tomorrow
""".split())


def _tokens(text, drop=()):
    words = re.findall(r"[a-z0-9]+", str(text or '').lower())
    out = set()
    for word in words:
        if word in _STOP or word in drop:
            continue
        if len(word) > 3 and word.endswith('s') and not word.endswith('ss'):
            word = word[:-1]
        out.add(word)
    return out


def restates_event(action, event, kid_names=()) -> bool:
    """A to-do whose own words are all already in its event's title
    ("Complete Physical Science Chemistry Quiz #2" under "Physical Science:
    Chemistry Quiz #2"). Structural: every distinctive word, no new one."""
    try:
        drop = {str(n or '').strip().lower() for n in kid_names or () if n}
        mine = _tokens(_text(action), drop)
        theirs = _tokens(_text(event, 'event'), drop)
        return len(mine) >= 2 and mine <= theirs
    except Exception:
        return False


def _day(item, kind):
    value = str((item or {}).get('date' if kind == 'event' else 'deadline')
                or '').strip()
    try:
        return datetime.strptime(value[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def todo_in_window(item, today: date) -> bool:
    """A to-do with no due date, or one due no more than TODO_DAYS away
    (overdue counts: the standard already dropped anything more than three
    days late). The caller decides whether it is a real ask; the existing
    cap puts undated ones after the dated ones."""
    value = str((item or {}).get('deadline') or '').strip()
    if not value:
        return True
    due = _day(item, 'action')
    if due is None:
        # An unreadable date is not "far off": treat it as undated.
        return True
    return due <= today + timedelta(days=TODO_DAYS)


# The ordinary letter keeps a to-do that is overdue for up to three days
# (row hygiene hides it after that), so the clean letter does too.
OVERDUE_GRACE_DAYS = 3


def due_soon(item, today: date) -> bool:
    """Due today or tomorrow, or overdue within the ordinary letter's
    grace: the days nothing may print nowhere."""
    due = _day(item, 'action')
    return (due is not None
            and today - timedelta(days=OVERDUE_GRACE_DAYS) <= due
            <= today + timedelta(days=1))


def due_before_event(action, event, today: date) -> bool:
    """A due-soon to-do whose deadline is earlier than its event's day.
    Its gray line would only show on the event's day, after it is due, so it
    is a To do row instead."""
    due = _day(action, 'action')
    day = _day(event, 'event')
    return (due is not None and day is not None and due < day
            and due_soon(action, today))


def todo_prints(item, today: date) -> bool:
    """Does an UN-NESTED to-do print in the To do list (before the cap)?

    Everything prints unless it is pure prep or homework: a to-do that is
    only "bring / wear / pack / dress / return library books" or "complete
    the unit test" has no event to be the gray line under, so it waits,
    EXCEPT when it is due today or tomorrow (nothing due those days prints
    nowhere). A must-know to-do always prints, at any date. Everything else
    prints when it is undated or due within TODO_DAYS (overdue included)."""
    if is_must_know(item) or (item or {}).get('_asked_again'):
        return True
    if is_holdback(item):
        return due_soon(item, today)
    return todo_in_window(item, today)


def cap_keeping_must_know(rows, today: date):
    """The existing to-do cap (todo_cap.most_urgent_v2, unchanged: five,
    soonest first, today and tomorrow never cut), plus every must-know to-do
    the cap would have cut: a row the writer marked must-know is never lost
    to the cap, it just follows the five."""
    import todo_cap
    rows = list(rows or [])
    kept = todo_cap.most_urgent_v2(rows, today)
    kept_ids = {id(item) for _k, item in kept}
    extra = {id(item) for _k, item in rows
             if is_must_know(item) and id(item) not in kept_ids}
    if not extra:
        return kept
    ordered = todo_cap.most_urgent_v2(rows, today, count=len(rows))
    return [row for row in ordered
            if id(row[1]) in kept_ids or id(row[1]) in extra]


def is_closure(item) -> bool:
    try:
        import letter_fit as _lf
        if _lf.is_school_closure(item):
            return True
    except Exception:
        pass
    try:
        import schedule_change_lead as _scl
        return bool(_scl.is_closure(item) or _scl.is_planned_day_off(item))
    except Exception:
        return False


_UNDATED_CLOSURE_RE = re.compile(
    r"\b(?:holiday|closed|closure|no\s+school|no\s+classes|day\s+off|break|"
    r"recess|vacation)\b", re.I)


def _end_day(item):
    value = str((item or {}).get('end_date') or '').strip()
    try:
        return datetime.strptime(value[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def undated_prints(item, today: date) -> bool:
    """An event with no start day prints (under Date to confirm) when it is
    must-know, when it is a school closure or break (the published-calendar
    kinds, the shared closure tests, or closure words in its title), or when
    its end date is today or later: a "through Nov 29" row must never
    vanish just because nobody gave it a first day."""
    if is_must_know(item):
        return True
    end = _end_day(item)
    if end is not None and end >= today:
        return True
    if is_closure(item):
        return True
    return bool(_UNDATED_CLOSURE_RE.search(str((item or {}).get('title') or '')))


def important_far(item, day, today: date) -> bool:
    """Beyond this week, only a must-know row or a closure within 14 days."""
    if is_must_know(item):
        return True
    return (day is not None and day <= today + timedelta(days=IMPORTANT_DAYS)
            and is_closure(item))


# ------------------------------------------------- a standalone prep EVENT
# Founder: no standalone events that say "Bring shoes". An event row is
# always an event, with ONE narrow exception: its FULL title starts with a
# prep phrase, it is not must-know, it has no clock time of its own, and a
# different event prints the SAME day that it provably belongs to. Then it
# is the gray line under that event. Any condition failing, or no printed
# parent, and it prints as the ordinary event it is (nothing is lost).
_PREP_EVENT_RE = re.compile(
    r"^\s*(?:bring\b(?!\s+(?:(?:your|a|the)\s+)?"
    r"(?:child|children|kids?|daughters?|sons?|friends?)\b)|wear\b|"
    r"pack\s+(?:a|your|lunch|snack)\b|"
    r"dress\s+(?:in|up|as|nicely)\b|send\s+in\b)", re.I)
_PREP_VERBS = frozenset(
    'bring wear pack dress send in up as nicely lunch snack'.split())
_GENERIC_WORDS = frozenset('day school class club game event'.split())


def is_prep_event(event) -> bool:
    if not isinstance(event, dict) or is_must_know(event):
        return False
    if str(event.get('time') or '').strip():
        return False
    # A row that says more than its title (a description, a place) is a
    # real event: nesting it would drop that.
    if (str(event.get('description') or '').strip()
            or str(event.get('location') or '').strip()):
        return False
    if _day(event, 'event') is None:
        return False
    return bool(_PREP_EVENT_RE.match(str(event.get('title') or '')))


def prep_event_parent(prep, parents, kid_names=(), org_names=()):
    """The one same-day printed event this prep event belongs to, or None.
    Reuses event_context's own to-do-to-event matching (kids may not
    disagree, status words may not differ), then accepts a single
    distinctive shared word because the day is already the same
    ("Bring shoes for gym" / "Gym class"). Ambiguous means no parent."""
    day = _day(prep, 'event')
    title = str(prep.get('title') or '')
    prep_kids = _kids(prep)
    same_day = [p for p in parents
                if p is not prep and _day(p, 'event') == day
                and not is_closure(p) and not is_prep_event(p)
                # The gray line carries no kid of its own: nest only where
                # the kid is already the parent's.
                and (not prep_kids or prep_kids <= _kids(p))]
    if not same_day:
        return None
    action = {'task': title, 'child': prep.get('child'),
              'deadline': prep.get('date')}
    try:
        import event_context as _ec
        target = _ec._named_event_target(action, same_day, kid_names,
                                         org_names)
        if target is not None:
            return target
        compatible = [p for p in same_day
                      if _ec._compatible_or_unlabelled(p, action)]
    except Exception:
        return None
    drop = {str(n or '').strip().lower() for n in kid_names or () if n}
    for org in org_names or ():
        drop |= _tokens(org)
    mine = {w for w in _tokens(title, drop)
            if w not in _PREP_VERBS and w not in _GENERIC_WORDS
            and len(w) >= 3 and not w.isdigit()}
    found = []
    for parent in compatible:
        theirs = _tokens(str(parent.get('title') or ''), drop)
        if mine & theirs:
            found.append(parent)
    return found[0] if len(found) == 1 else None


def nest_prep_events(row_lists, kid_names=(), org_names=(), undo=None):
    """``row_lists`` are the printed ``[(kind, item)]`` lists, in place.
    Returns [(prep_event, parent)] nested; the prep rows are removed from
    their lists and the parent carries the gray line."""
    events = [i for rows in row_lists for k, i in rows if k == 'event']
    nested = []
    for prep in [e for e in events if is_prep_event(e)]:
        parent = prep_event_parent(prep, events, kid_names, org_names)
        if parent is None:
            continue
        nested.append((prep, parent))
    if not nested:
        return []
    gone = {id(prep) for prep, _p in nested}
    for rows in row_lists:
        rows[:] = [(k, i) for k, i in rows if id(i) not in gone]
    for prep, parent in nested:
        if undo is not None:
            undo.append((parent, '_context_line' in parent,
                         parent.get('_context_line')))
        try:
            import todo_cap as _todo_cap
            line = _todo_cap.context_line(
                [{'task': str(prep.get('title') or '')}])
        except Exception:
            line = str(prep.get('title') or '')
        existing = str(parent.get('_context_line') or '').strip()
        if line and line not in existing:
            parent['_context_line'] = (existing + ' · ' + line
                                       if existing else line)
    return nested


# ---------------------------------------------------------------- repeats
_CLOSURE_WORDS_RE = re.compile(
    r"\b(?:holiday|closed|closure|no\s+school|no\s+classes|day\s+off|break|"
    r"recess)\b", re.I)
_GENERIC_CLOSURE = frozenset("""
holiday holidays school schools closed closure no class classe day off
break recess observed observance all grade
""".split())


def _kids(item):
    raw = str((item or {}).get('child') or '')
    names = {part.strip().lower() for part in re.split(
        r",|&|\band\b|\+|/|·", raw) if part.strip()}
    for name in (item or {}).get('_school_calendar_children') or ():
        names.add(str(name or '').strip().lower())
    return {n for n in names if n and n not in _GENERIC_KIDS}


def _school_keys(item, published: bool):
    """The school keys a row provably names. A published calendar row says
    which school it is (``_school_calendar_key``, its location). A school
    email's row says it in the "School:" in front of the colon or in its
    place; a row that says neither names no school."""
    try:
        from school_calendar import school_key
    except Exception:
        return set()
    names = []
    if published:
        names += [item.get('_school_calendar_key'),
                  item.get('school_calendar_key'), item.get('school_key'),
                  item.get('school_name')]
    names.append(item.get('location'))
    title = str(item.get('title') or '')
    head, sep, tail = title.partition(':')
    if sep and tail.strip() and len(head) <= 60:
        names.append(head)
    keys = set()
    for name in names:
        try:
            key = school_key(str(name or ''))
        except Exception:
            key = ''
        if key:
            keys.add(key)
    return keys


def _matching_school_words(email_row, published_row):
    """The words of the school name the email row and the published row
    share (the "School:" before the colon, its place), or None when they are
    not provably the same school. A kid in common proves nothing: Jack's
    chess club, ballet and aftercare all name Jack."""
    try:
        from school_calendar import school_key
    except Exception:
        return None
    cal_keys = _school_keys(published_row, True)
    if not cal_keys:
        return None
    words = set()
    found = False
    title = str(email_row.get('title') or '')
    head, sep, tail = title.partition(':')
    names = [email_row.get('location')]
    if sep and tail.strip() and len(head) <= 60:
        names.append(head)
    for name in names:
        try:
            key = school_key(str(name or ''))
        except Exception:
            key = ''
        if key and key in cal_keys:
            found = True
            words |= _tokens(str(name or ''))
    return words if found else None


def closure_duplicates(events):
    """(gone, kept) pairs: a school email's copy of a closure the published
    calendar already prints on the same day (e.g. "Northwestern Middle
    School: Holiday" beside the calendar's "Holiday - schools closed").
    The published row stays. The email row goes only when it provably names
    the SAME school (``school_key``, never a kid in common), is not
    must-know, has no clock time, and says nothing the calendar row does
    not: every word of its WHOLE title and its description, the school's own
    name aside, is closure vocabulary or already in the calendar row's
    title. "Chess Club: no class (holiday)", "Aftercare: closed for the
    holiday" and "ECFS: Holiday" with "Aftercare open 8-6" all stay."""
    try:
        import schedule_change_lead as _scl
    except Exception:
        return []
    published = [e for e in events
                 if isinstance(e, dict) and _scl._published_calendar_row(e)
                 and is_closure(e)]
    if not published:
        return []
    out = []
    for event in events:
        if not isinstance(event, dict):
            continue
        if any(event is p for p in published) or is_must_know(event):
            continue
        if str(event.get('time') or '').strip():
            continue
        title = str(event.get('title') or '')
        if not (_CLOSURE_WORDS_RE.search(title) or is_closure(event)):
            continue
        day = _day(event, 'event')
        for cal in published:
            if day is None or _day(cal, 'event') != day:
                continue
            school_words = _matching_school_words(event, cal)
            if school_words is None:
                continue
            said = _tokens(title + ' ' + str(event.get('description') or ''))
            extra = (said - school_words - _GENERIC_CLOSURE
                     - _tokens(cal.get('title')))
            if not extra:
                out.append((event, cal))
                break
    return out


def same_day_word_pairs(rows, kid_names=(), org_names=()):
    """For a person to judge: printed rows on the same day whose titles
    share a distinctive word (kid names, school names and filler aside)."""
    drop = {str(n or '').lower() for n in kid_names or ()}
    for org in org_names or ():
        drop |= _tokens(org)
    drop |= {'day', 'school', 'class', 'grade'}
    seen = []
    pairs = []
    for kind, item in rows:
        day = _day(item, kind)
        if day is None:
            continue
        # The "Org:" prefix every school row carries is not a shared fact.
        words = {w for w in _tokens(_core(_text(item, kind)), drop)
                 if len(w) >= 4 and not w.isdigit()}
        for other_kind, other, other_words, other_day in seen:
            if other_day == day and words & other_words:
                pairs.append((_text(other, other_kind), _text(item, kind),
                              day.isoformat(), sorted(words & other_words)))
        seen.append((kind, item, words, day))
    return pairs


# ---------------------------------------------------------------- the shape
def _row_id(item, kind='event'):
    keys = (('event_id', '_event_id', '_carried_id') if kind == 'event'
            else ('action_id', '_action_id', 'item_id', '_state_item_id',
                  '_carried_id'))
    for key in keys:
        value = str((item or {}).get(key) or '').strip()
        if value and _ID_OK.match(value):
            return value
    return ''


def held_ids_comment(held) -> str:
    """Invisible list of every row held back today (far-off, undated or past
    events, repeats and prep events that folded into another row, to-dos
    that wait), for carry_forward: ``e=`` event ids, ``a=`` to-do ids."""
    ids = {'event': [], 'action': []}
    for kind, item, _reason in held or []:
        row_id = _row_id(item, kind)
        if row_id and kind in ids and row_id not in ids[kind]:
            ids[kind].append(row_id)
    parts = []
    if ids['event']:
        parts.append('e=' + ','.join(ids['event']))
    if ids['action']:
        parts.append('a=' + ','.join(ids['action']))
    if not parts:
        return ''
    return '<!--dn-clean-held:' + ';'.join(parts) + '-->'


def _held_ids(letter_html, wanted) -> list:
    out = []
    for blob in _HELD_RE.findall(letter_html or ''):
        for part in blob.split(';'):
            key, _, values = part.partition('=')
            if key.strip() != wanted:
                continue
            for value in values.split(','):
                value = value.strip()
                if value and _ID_OK.match(value) and value not in out:
                    out.append(value)
    return out


def held_event_ids(letter_html) -> list:
    """Event ids a delivered clean letter held back (see held_ids_comment)."""
    return _held_ids(letter_html, 'e')


def held_action_ids(letter_html) -> list:
    """To-do ids a delivered clean letter held back."""
    return _held_ids(letter_html, 'a')


def _swap_plan(before, after, key):
    """Reconcile a pass's returned list with the rows handed to it: which
    rows are gone, and which rows were replaced by a new copy (a merged
    break keeps its first day as a copy with an end date). None when a new
    row cannot be placed, so the caller uses no part of the pass."""
    after_ids = {id(x) for x in after}
    before_ids = {id(x) for x in before}
    pool = {}
    for row in before:
        if id(row) not in after_ids:
            pool.setdefault(key(row), []).append(row)
    swap = {}
    for row in after:
        if id(row) in before_ids:
            continue
        candidates = pool.get(key(row)) or []
        if not candidates:
            return None
        swap[id(candidates.pop(0))] = row
    gone = {id(row) for row in before
            if id(row) not in after_ids and id(row) not in swap}
    return gone, swap


def _event_key(item):
    return (str(item.get('title') or ''), str(item.get('date') or '')[:10])


def _action_key(item):
    return (str(item.get('task') or item.get('title') or ''),
            str(item.get('deadline') or '')[:10])


def _undo_lines(line_undo):
    """Put back every gray line a prep event was nested into, newest first,
    so the fallback letter does not print a prep title twice."""
    for parent, had, old in reversed(line_undo):
        if had:
            parent['_context_line'] = old
        else:
            parent.pop('_context_line', None)
    del line_undo[:]


def shape(sections, today: date, kid_names=(), org_names=(), clock_rank=None):
    """Return ``(sections, report)`` for the clean letter.

    ``sections`` is the renderer's ordered ``[(heading, [(kind, item)])]``
    after the schedule-change pull. ``report`` has ``held`` (rows not
    printed today, with a reason) and ``dropped`` (repeats, with the row
    that stayed). Fail-open: any error returns the sections unchanged."""
    report = {'held': [], 'dropped': [], 'rescued': [], 'fell_back': False}
    marked = []     # (item, had_fit_mode, old_fit_mode): all-or-nothing
    line_undo = []  # (parent, had_context_line, old): all-or-nothing
    try:
        import schedule_change_lead as _scl
        sections = list(sections or [])
        rank = clock_rank or (lambda _item: 0)
        week_end = today + timedelta(days=WEEK_LAST_DAY)
        change = None
        today_rows, tomorrow_rows, week, coming, undated, todo = (
            [], [], [], [], [], [])
        today_heading = 'Today'
        order = 0
        for heading, rows in sections:
            if _scl.is_heading(heading):
                change = list(rows)
                continue
            for kind, item in rows:
                order += 1
                if heading in ('Today', 'Tonight'):
                    today_heading = heading
                    today_rows.append((kind, item))
                elif heading == 'Tomorrow':
                    tomorrow_rows.append((kind, item))
                elif heading == _TODO_HEADING:
                    todo.append((kind, item))
                elif kind != 'event':
                    # Defensive: under the forced layout every to-do is in
                    # To do already.
                    report['held'].append((kind, item, 'not_in_todo'))
                elif heading == _UNDATED_HEADING:
                    if undated_prints(item, today):
                        undated.append((kind, item))
                    else:
                        report['held'].append((kind, item, 'undated'))
                elif heading == 'Earlier':
                    report['held'].append((kind, item, 'earlier'))
                else:
                    day = _day(item, kind)
                    if day is not None and day <= week_end:
                        week.append((day, rank(item), order, kind, item))
                    elif important_far(item, day, today):
                        coming.append((day or date.max, rank(item), order,
                                       kind, item))
                    else:
                        report['held'].append((kind, item, 'far_out'))

        printed = ((change or []) + today_rows + tomorrow_rows
                   + [(k, i) for *_r, k, i in week]
                   + [(k, i) for *_r, k, i in coming] + undated + todo)
        events = [i for k, i in printed if k == 'event']
        actions = [i for k, i in printed if k == 'action']
        gone = {}
        swap = {}
        for drop, kept in closure_duplicates(events):
            gone[id(drop)] = drop
            report['dropped'].append((drop, kept, 'closure_twice'))
            report['held'].append(('event', drop, 'closure_twice'))
        events = [e for e in events if id(e) not in gone]
        try:
            import letter_standard as _ls
            kept_events, kept_actions, folded = _ls.one_fact_one_row(
                events, actions, kid_names, org_names)
            # Use the lists the pass RETURNS, not the rows handed to it: a
            # merged break comes back as a copy of its first day with an end
            # date, and the later days leave.
            event_plan = _swap_plan(events, kept_events, _event_key)
            action_plan = _swap_plan(actions, kept_actions, _action_key)
            if event_plan is None or action_plan is None:
                raise RuntimeError('a merged row could not be placed')
            for ids in (event_plan[0], action_plan[0]):
                for row_id in ids:
                    gone[row_id] = True
            swap.update(event_plan[1])
            swap.update(action_plan[1])
            for drop, kept in folded:
                report['dropped'].append((drop, kept, 'same_fact'))
        except Exception as fold_error:
            print(f'[clean-letter] final fold skipped (non-fatal): {fold_error}')

        def keep(rows):
            return [(k, swap.get(id(i), i)) for k, i in rows
                    if id(i) not in gone]

        change = keep(change or [])
        week_rows = keep([(k, i) for *_r, k, i in sorted(
            week, key=lambda r: r[:3])])
        coming_rows = keep([(k, i) for *_r, k, i in sorted(
            coming, key=lambda r: r[:3])])
        today_k, tomorrow_k, undated_k = (
            keep(today_rows), keep(tomorrow_rows), keep(undated))
        # A standalone prep event ("Bring shoes for gym") nests under the
        # same-day event it belongs to, only when that event prints.
        for prep, parent in nest_prep_events(
                [today_k, tomorrow_k, week_rows, coming_rows], kid_names,
                org_names, undo=line_undo):
            report['dropped'].append((prep, parent, 'prep_event'))
            report['held'].append(('event', prep, 'prep_event'))
        # A prep to-do nested as the gray line under an event that does not
        # print today (held far out, or folded away) would print nowhere.
        # One due today or tomorrow (or just overdue) prints in To do.
        printed_ids = {id(i) for rows in (change, today_k, tomorrow_k,
                                          week_rows, coming_rows, undated_k)
                       for k, i in rows if k == 'event'}
        printed_ids |= {old_id for old_id, new_row in swap.items()
                        if id(new_row) in printed_ids}
        todo_rows = keep(todo)
        todo_ids = {id(i) for _k, i in todo_rows}
        rescued = []
        for heading, rows in sections:
            if _scl.is_heading(heading):
                continue
            for kind, item in rows:
                if kind != 'event' or id(item) in printed_ids:
                    continue
                for action in item.get('_clean_prep_actions') or ():
                    if (id(action) not in todo_ids
                            and (due_soon(action, today)
                                 or is_must_know(action))):
                        todo_ids.add(id(action))
                        rescued.append(('action', action))
                        report['rescued'].append(
                            (action, item, 'event_not_printed'))
        if rescued:
            todo_rows = todo_rows + rescued
            try:
                import todo_cap as _todo_cap
                if _todo_cap.enabled():
                    todo_rows = cap_keeping_must_know(todo_rows, today)
            except Exception as cap_error:
                print(f'[clean-letter] rescue cap skipped (non-fatal): '
                      f'{cap_error}')
        out = []
        if change:
            out.append((_scl.heading_for(len(change)), change))
        for heading, rows in ((today_heading, today_k),
                              ('Tomorrow', tomorrow_k),
                              (THIS_WEEK, week_rows),
                              (COMING_UP, coming_rows),
                              (_UNDATED_HEADING, undated_k),
                              (_TODO_HEADING, todo_rows)):
            if rows:
                out.append((heading, rows))
        if not out and any(rows for _h, rows in sections):
            # Never empty a letter: one that would print nothing keeps
            # the shape it had (and no row is left marked compact, and no
            # prep title is left on a gray line as well as in its row).
            _undo_lines(line_undo)
            report['fell_back'] = True
            report['held'] = []
            return sections, report
        # Marked last, and undone on any failure: the hold-back of detail is
        # all or nothing, never a half-compacted letter.
        for in_week, rows in ((True, week_rows), (False, coming_rows)):
            for _kind, item in rows:
                marked.append((item, '_fit_mode' in item,
                               item.get('_fit_mode')))
                # A glance, not a full row. A row that still carries nested
                # to-dos or a gray prep line, a grouped game (it folded its
                # coach update and snack duty into one row) and, this week,
                # a must-know row stay in full, as letter_fit keeps them.
                full = bool(item.get('_context_actions')
                            or item.get('_context_line')
                            or item.get('_context_event_titles')
                            or item.get('_game_source_members')
                            or (in_week and is_must_know(item)))
                if full:
                    if item.get('_fit_mode') == 'compact':
                        item['_fit_mode'] = 'full'
                else:
                    item['_fit_mode'] = 'compact'
        return out, report
    except Exception as e:
        print(f'[clean-letter] shape skipped (non-fatal): {e}')
        for item, had, old in marked:
            if had:
                item['_fit_mode'] = old
            else:
                item.pop('_fit_mode', None)
        _undo_lines(line_undo)
        report['fell_back'] = True
        report['held'] = []
        return sections, report
