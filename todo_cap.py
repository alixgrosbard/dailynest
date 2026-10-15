"""The To do list at the bottom of a letter shows the five most urgent.

Founder 2026-09-28, after Ashley Deitch cancelled with "To do · 18 open"
at the bottom of every letter: "Show only the five most urgent, period.
No dashboard. Just to dos, and they stay at the bottom of the email."

This caps only the bottom list (undated to-dos). A dated to-do already sits
on its own day in the calendar above and is not touched. Nothing is hidden
or stored differently: a to-do that misses the cut today is still open and
comes back the morning it outranks the others. No "N more" line, no pointer
to the dashboard.

Most urgent first:
  0. a to-do about the family's own kid before a school-wide one
     (founder 2026-10-13),
  1. the writer's urgency (high, medium, low),
  2. a must-know row before a worth-knowing one,
  3. a real ask (RSVP, pay, sign, form, reply, book, confirm) before a
     reminder,
  4. the writer's own order.

Kill switch TODO_CAP, unset = ON, `0` = the full list. The number is
TODO_CAP_COUNT (unset = 5, clamped 1-20). SUNSET: keep the rule; retire
the switch after two clean fleet weeks.
"""

import os
import re
from datetime import date, datetime, timedelta

DEFAULT_COUNT = 5

_REAL_ASK_RE = re.compile(
    r'\b(?:rsvp|pay|payment|deposit|sign|submit|form|waiver|permission|'
    r'register|registration|enroll|reply|respond|book|schedule|confirm|'
    r'return|complete|order|buy|purchase)\b',
    re.I)

_URGENCY_RANK = {'high': 0, 'medium': 1, 'low': 2}


def enabled():
    raw = (os.environ.get('TODO_CAP') or '')
    return raw.strip().lower() not in ('0', 'false', 'no', 'off')


def cap_count():
    raw = (os.environ.get('TODO_CAP_COUNT') or '').strip()
    if not raw:
        return DEFAULT_COUNT
    try:
        return max(1, min(int(raw), 20))
    except ValueError:
        return DEFAULT_COUNT


# Wording that only a notice for the whole school uses. Deliberately much
# narrower than attribution_rules.is_all_school_title (which also catches
# library books, conferences and registration, all of which are often a
# child's own task; Astra's review of PR 637).
_WHOLE_SCHOOL_RE = re.compile(
    r"\b(?:all[- ]school|school[- ]?wide|whole[- ]school|all[- ]grades?|"
    r"every\s+grade|pta|pto|"
    r"parent[- ]teacher\s+(?:association|organi[sz]ation)|"
    r"town\s+hall)\b", re.I)


def _names_in(task, names):
    for name in names:
        name = str(name or '').strip()
        if (len(name) > 1 and name.lower() not in
                ('family', 'unknown', 'both', 'all')
                and re.search(r'\b' + re.escape(name) + r"(?:'s)?\b",
                              task, re.I)):
            return True
    return False


def kid_rank(item, kid_names=()):
    """1 for a whole-school to-do, 0 for everything else.

    Founder 2026-10-13: "weight items that aren't school-wide." Only
    wording a notice for the whole school uses counts (All School, PTA,
    town hall, every grade). A blank kid tag is NOT school-wide: the
    kid-tag rule leaves a tag blank whenever it is unsure, and those rows
    include tuition, forms and homework that are the family's own. A to-do
    whose words name one of the family's kids is never school-wide,
    whatever its tag says (blank, Family, Unknown): `kid_names` is the
    registered roster, checked on its own, and the row's tag is checked
    too."""
    item = item if isinstance(item, dict) else {}
    task = str(item.get('task') or item.get('title') or '')
    if not _WHOLE_SCHOOL_RE.search(task):
        return 0
    label = str(item.get('child') or item.get('child_name') or '')
    tagged = re.split(r'[,&/+]|\band\b', label, flags=re.I)
    if _names_in(task, list(kid_names or ())) or _names_in(task, tagged):
        return 0
    return 1


def urgency_key(item, position, kid_names=()):
    item = item if isinstance(item, dict) else {}
    urgency = _URGENCY_RANK.get(
        str(item.get('urgency') or '').strip().lower(), 1)
    must_know = 0 if item.get('_editorial_layer') == 'must_know' else 1
    task = str(item.get('task') or item.get('title') or '')
    real_ask = 0 if _REAL_ASK_RE.search(task) else 1
    # Asked about again (reminder_memory, founder-only): the school
    # asking twice outranks the writer's own urgency guess.
    asked_again = (0 if item.get('_asked_again')
                   else 2 if item.get('_looks_done') else 1)
    return (asked_again, kid_rank(item, kid_names), urgency, must_know, real_ask,
            position)


def most_urgent(rows, count=None, kid_names=()):
    """Keep the `count` most urgent rows, shown in urgency order.

    `rows` is the renderer's list of (kind, item) pairs. Off = unchanged.
    """
    rows = list(rows or [])
    if not enabled():
        return rows
    count = cap_count() if count is None else count
    ranked = sorted(range(len(rows)),
                    key=lambda i: urgency_key(rows[i][1], i, kid_names))
    return [rows[i] for i in ranked[:count]]


# ---- Layout v2 (founder 2026-09-29, preview first) ------------------------
# "The right context in small font under the event, plus 5 or less
# important to-dos under the events." A to-do that only prepares for an
# event (bring, wear, arrive, stay) becomes one small gray line under that
# event with no buttons. A real ask (pay, sign, RSVP, form, reply) goes to
# the To do list at the bottom, dated or not, soonest first. Five at most,
# except that anything due today or tomorrow always shows.
# Founder picked this layout off the side-by-side preview the same day:
# "the to dos are at the very bottom after all of the events. but there
# is still clear context in grey under each event." Kill switch, unset =
# ON, `0` = the old nested rows. SUNSET: retire the switch after two clean
# fleet weeks graded off delivered HTML; keep the layout.


def layout_v2_enabled():
    raw = (os.environ.get('TODO_LAYOUT_V2') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


_LEADING_TODO_RE = re.compile(r'^\s*to do:\s*', re.I)


def is_real_ask(item):
    # Asked about again (reminder_memory): always its own To do row, never
    # folded into an event's prep line where its tag would be lost.
    if (item or {}).get('_asked_again'):
        return True
    task = str((item or {}).get('task') or '')
    return bool(_REAL_ASK_RE.search(task))


def context_line(actions):
    """One small line from the prep to-dos under an event."""
    parts = []
    for action in actions or []:
        text = _LEADING_TODO_RE.sub('', str(action.get('task') or '')).strip()
        text = text.rstrip('.')
        if text and text not in parts:
            parts.append(text)
    return ' · '.join(parts)


def _day(value):
    try:
        return datetime.strptime(str(value or '')[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


# Row hygiene hides a to-do three days after its date, so a to-do overdue
# up to that long is still owed and still prints.
OVERDUE_GRACE_DAYS = 3


def prep_needs_own_row(action, event, today):
    """A prep to-do linked to a LATER event whose OWN deadline is today,
    tomorrow or overdue within the three-day grace prints as a dated To do
    row, never only as the gray line under its event (founder 2026-10-06):
    the gray line carries no date, so the costume is due today and the
    letter would only say the concert is Saturday. Dates and the explicit
    event link only, no words. A to-do due the same day as its event, or
    after it, stays the gray line. An event with no day has nothing the
    deadline could be later than, so the to-do's own deadline is the only
    date there is and it prints."""
    today = today if isinstance(today, date) else date.today()
    due = _day((action or {}).get('deadline'))
    if due is None:
        return False
    if not (today - timedelta(days=OVERDUE_GRACE_DAYS)
            <= due <= today + timedelta(days=1)):
        return False
    event_day = _day((event or {}).get('date'))
    return event_day is None or due < event_day


_RSVP_RE = re.compile(r'\b(?:rsvp|r\.s\.v\.p\.?)', re.I)


def moot_after_its_day(item, today):
    """An event RSVP whose RSVP day has passed (Alix's letter 2026-10-10:
    "RSVP for the All School Town Hall", last day was Friday, took one of
    the five slots on Saturday while Lucie's two sign-ups from Friday's
    Pre-K newsletter were cut). RSVPs only: a reply, a response or a
    confirm can still be owed after its date (Astra's review of PR 631:
    "Respond to White Hawks... investigation questions" keeps its place),
    and so can a form, a payment or a signature (an RSVP that also asks
    for one of those is still owed, carry_forward.still_owed_after_day,
    imported by name)."""
    today = today if isinstance(today, date) else date.today()
    due = _day((item or {}).get('deadline'))
    if due is None or due >= today:
        return False
    task = str((item or {}).get('task') or '')
    if not _RSVP_RE.search(task):
        return False
    try:
        from carry_forward import still_owed_after_day
    except Exception:
        return False
    return not still_owed_after_day(task)


def new_asks_always_show_enabled():
    """Kill switch NEW_ASKS_ALWAYS_SHOW, unset = ON, `0` = the plain five.
    Alix 2026-10-11, off her Oct 10 letter: Lucie's lunch-guest and
    Mystery Reader sign-ups from Friday's Pre-K newsletter never printed
    while five older asks did. "Teacher updates with specific dates are
    critically important... actual items that a parent has to do. That is
    literally what DailyNest is made for." SUNSET: retire the switch after
    two clean fleet weeks graded off delivered Resend HTML; keep the rule."""
    raw = (os.environ.get('NEW_ASKS_ALWAYS_SHOW') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


# Alix 2026-10-14, off her Oct 13 letter: the lunch-guest and Mystery
# Reader sign-ups were written again and cut again, because "new" lasted
# one morning and they had arrived four days earlier. A new ask is kept
# past the five-limit for a week, then it competes like any other.
NEW_ASK_DAYS = 7


def first_seen_recently(first_seen, letter_day, days=NEW_ASK_DAYS):
    """True when a to-do was first seen less than `days` days before the
    letter's day. `first_seen` is a date or datetime; None is never
    recent."""
    if first_seen is None or letter_day is None:
        return False
    seen = first_seen.date() if hasattr(first_seen, 'date') else first_seen
    try:
        age = (letter_day - seen).days
    except TypeError:
        return False
    return 0 <= age < days


def most_urgent_v2(rows, today, count=None, is_new=None, kid_names=()):
    """Soonest due first, then undated by urgency. Five at most, but a
    to-do due today or tomorrow (or overdue) is never cut, and neither is
    one from mail that arrived since the last letter (`is_new`, a
    predicate the renderer supplies; it has never been shown, so the
    five-limit must not hide it on its first morning). An RSVP whose day
    has passed (moot_after_its_day) goes after every live one, asked
    again or not, and prints only if a slot is left."""
    rows = list(rows or [])
    count = cap_count() if count is None else count
    new = set()
    if is_new is not None and new_asks_always_show_enabled():
        for i in range(len(rows)):
            try:
                if is_new(rows[i][1]):
                    new.add(i)
            except Exception:
                pass
    today = today if isinstance(today, date) else date.today()
    tomorrow = today + timedelta(days=1)
    moot = {i for i in range(len(rows))
            if moot_after_its_day(rows[i][1], today)}

    def key(i):
        item = rows[i][1]
        due = _day(item.get('deadline'))
        # Asked about again leads the list, ahead of the due-date order.
        # A to-do that looks done goes last, and a moot one after that.
        asked_again = (3 if i in moot
                       else 0 if item.get('_asked_again')
                       else 2 if item.get('_looks_done') else 1)
        # A to-do about the family's own kid comes ahead of a school-wide
        # one; inside each, soonest due first.
        kid = kid_rank(item, kid_names)
        return ((asked_again, kid, 0, due) if due
                else (asked_again, kid, 1, date.max),) + urgency_key(
                    item, i, kid_names)

    ranked = sorted(range(len(rows)), key=key)
    keep = []
    for rank, i in enumerate(ranked):
        due = _day(rows[i][1].get('deadline'))
        if rank < count or (i not in moot
                            and ((due is not None and due <= tomorrow)
                                 or i in new)):
            keep.append(rows[i])
    return keep
