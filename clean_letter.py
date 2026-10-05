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
5. To do (bottom): real asks only (pay, sign, RSVP, reply, register, book,
   submit or return a form) with a due date within 14 days (an overdue one
   still owed counts), or with no due date at all ("Register Imogen for
   WyldLife Weekend Camp"). They go through the existing to-do cap
   untouched (todo_cap.most_urgent_v2: five, soonest first, undated after
   the dated ones, today and tomorrow never cut). An undated to-do that is
   not a real ask does not print.
6. A prep item ("Bring shoes", "Wear red", "Pack a snack", "Study for the
   quiz") never prints as its own row, whether the writer made it a to-do or
   an event: it prints only as the small gray line under its event, through
   the existing event_context nesting. If its event cannot be found, it does
   not print. A to-do that merely restates its event ("Complete 8th Grade
   ELA Unit 1 Test" under "8th Grade ELA: Unit 1 Test") does not print at
   all: it is not an ask and the event already says it.
7. No repeats: a school email's copy of a closure the published school
   calendar already shows on the same day prints once, as the calendar row;
   and the existing say-it-once passes (letter_standard.one_fact_one_row)
   run once more on exactly the printed rows.
8. Undated events print only if the writer marked them must-know.
9. Never empty: if the shape would print nothing while the letter had rows,
   the letter is left as it was.

Rows held back because they are not yet near (far-off events) are listed in
an invisible comment in the stored letter (``held_ids_comment``) so
carry_forward can still bring them back on a later morning: carry_forward
only carries rows it finds in the last DELIVERED letter, and a far-off row
the clean letter did not print would otherwise depend on the writer
retyping it from memory. The comment never rides to Resend
(letter_fit.mailed_html strips it).

Switch: ``CLEAN_LETTER``. Render's web service is at its 300-variable cap,
so the default lives here: unset = ON for the four accounts in ``ALLOWLIST``
only, ``CLEAN_LETTER=0`` turns it off for everyone, and
``CLEAN_LETTER_ACCOUNTS`` may only narrow the four. Every other family's
letter is byte-identical.
SUNSET: widen to the fleet after two clean weeks graded off delivered
Resend HTML; delete the switch once it is the only letter shape.
"""

from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta

ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
    'beckykatzdavis@gmail.com',
    'jpkafenbaum@gmail.com',
    'rachel.senio@gmail.com',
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
    """On for the four allowlisted accounts unless switched off. Read at
    call time. The env list can only narrow the four, never widen."""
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
    r"sign(?:ed)?|waiver|permission\s+slip)\b", re.I)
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
    """Pay, sign, RSVP, reply, register, book, submit or return a form.

    Conservative on purpose: "complete the unit test", "buy a costume",
    "read chapter 3" and "bring shoes" are not asks. Asked about again
    (reminder_memory) always counts, as it does for the to-do cap."""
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
    r"^(?:bring|wear|pack|dress|"
    r"send\s+in\b|send\s+(?:\w+\s+){1,2}(?:in|with)\b|"
    r"(?:study|practice|read|review)\s+(?:for|the|your|his|her|their|a|an|"
    r"at\s+home|\d|spelling|vocab\w*|math|words|lines|notes|chapters?|"
    r"pages?|books?|minutes?|daily|nightly|every|each)\b)", re.I)


def is_prep(item, kind='action') -> bool:
    """Only an instruction to bring, wear, pack, send in, dress, study,
    practice or read, with no real ask in it."""
    if not isinstance(item, dict):
        return False
    if is_real_ask(item):
        return False
    return bool(_PREP_RE.match(_core(_text(item, kind))))


def prep_event_as_action(event: dict) -> dict:
    """A writer event titled like an instruction, in to-do shape, so the
    existing event_context nesting can put it under its event."""
    out = dict(event)
    out['task'] = str(event.get('title') or '')
    out['deadline'] = str(event.get('date') or '')[:10] or None
    out['_clean_prep_event'] = True
    for key in ('title', 'date', 'end_date', 'time'):
        out.pop(key, None)
    return out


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


def is_must_know(item) -> bool:
    return str((item or {}).get('_editorial_layer') or '').strip() == 'must_know'


def important_far(item, day, today: date) -> bool:
    """Beyond this week, only a must-know row or a closure within 14 days."""
    if is_must_know(item):
        return True
    return (day is not None and day <= today + timedelta(days=IMPORTANT_DAYS)
            and is_closure(item))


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
    return {n for n in names if n not in _GENERIC_KIDS}


def _kids_compatible(a, b):
    ka, kb = _kids(a), _kids(b)
    return not ka or not kb or bool(ka & kb)


def closure_duplicates(events):
    """(gone, kept) pairs: a school email's copy of a closure the published
    calendar already prints on the same day (e.g. "Northwestern Middle
    School: Holiday" beside the calendar's "Holiday - schools closed").
    The published row stays. The email row goes only when it has no clock
    time and every word it says is closure vocabulary or already in the
    calendar row's title, so "Holiday - aftercare open 8-6" stays."""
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
        if any(event is p for p in published):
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
            if not _kids_compatible(event, cal):
                continue
            extra = (_tokens(_scl._after_prefix(title))
                     - _GENERIC_CLOSURE - _tokens(cal.get('title')))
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
def _row_id(item):
    for key in ('event_id', '_event_id', '_carried_id'):
        value = str((item or {}).get(key) or '').strip()
        if value and _ID_OK.match(value):
            return value
    return ''


def held_ids_comment(held) -> str:
    """Invisible list of far-off events held back today, for carry_forward."""
    ids = []
    for kind, item, reason in held or []:
        if kind != 'event' or reason != 'far_out':
            continue
        row_id = _row_id(item)
        if row_id and row_id not in ids:
            ids.append(row_id)
    if not ids:
        return ''
    return '<!--dn-clean-held:e=' + ','.join(ids) + '-->'


def held_event_ids(letter_html) -> list:
    """Event ids a delivered clean letter held back (see held_ids_comment)."""
    out = []
    for blob in _HELD_RE.findall(letter_html or ''):
        for part in blob.split(';'):
            key, _, values = part.partition('=')
            if key.strip() != 'e':
                continue
            for value in values.split(','):
                value = value.strip()
                if value and _ID_OK.match(value) and value not in out:
                    out.append(value)
    return out


def shape(sections, today: date, kid_names=(), org_names=(), clock_rank=None):
    """Return ``(sections, report)`` for the clean letter.

    ``sections`` is the renderer's ordered ``[(heading, [(kind, item)])]``
    after the schedule-change pull. ``report`` has ``held`` (rows not
    printed today, with a reason) and ``dropped`` (repeats, with the row
    that stayed). Fail-open: any error returns the sections unchanged."""
    report = {'held': [], 'dropped': [], 'fell_back': False}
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
                    if is_must_know(item):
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
        for drop, kept in closure_duplicates(events):
            gone[id(drop)] = drop
            report['dropped'].append((drop, kept, 'closure_twice'))
        events = [e for e in events if id(e) not in gone]
        try:
            import letter_standard as _ls
            kept_events, kept_actions, folded = _ls.one_fact_one_row(
                events, actions, kid_names, org_names)
            for drop, kept in folded:
                gone[id(drop)] = drop
                report['dropped'].append((drop, kept, 'same_fact'))
        except Exception as fold_error:
            print(f'[clean-letter] final fold skipped (non-fatal): {fold_error}')

        def keep(rows):
            return [(k, i) for k, i in rows if id(i) not in gone]

        change = keep(change or [])
        week_rows = keep([(k, i) for *_r, k, i in sorted(
            week, key=lambda r: r[:3])])
        coming_rows = keep([(k, i) for *_r, k, i in sorted(
            coming, key=lambda r: r[:3])])
        for _kind, item in week_rows + coming_rows:
            # A glance, not a full row; a row still carrying nested to-dos
            # keeps its full form so they are not lost.
            if not item.get('_context_actions'):
                item['_fit_mode'] = 'compact'
        out = []
        if change:
            out.append((_scl.heading_for(len(change)), change))
        for heading, rows in ((today_heading, keep(today_rows)),
                              ('Tomorrow', keep(tomorrow_rows)),
                              (THIS_WEEK, week_rows),
                              (COMING_UP, coming_rows),
                              (_UNDATED_HEADING, keep(undated)),
                              (_TODO_HEADING, keep(todo))):
            if rows:
                out.append((heading, rows))
        if not out and any(rows for _h, rows in sections):
            # Never empty a letter: one that would print nothing keeps
            # the shape it had.
            report['fell_back'] = True
            report['held'] = []
            return sections, report
        return out, report
    except Exception as e:
        print(f'[clean-letter] shape skipped (non-fatal): {e}')
        report['fell_back'] = True
        return sections, report
