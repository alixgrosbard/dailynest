"""One lasting record per family item (letter accuracy slice 3, SHADOW).

The plan (Notion, "The plan to fix the letters", rows "Task state and
carry" and "Duplicate finalizer") says the letter forgets and repeats
because a stored row is not an item: a reminder email, a reworded copy or
our own rewrite becomes a new row, and a decision that two rows are one
thing lives for one run. This module is the item itself, built from
mentions in date order. Nothing in a send path imports it; it is read by
the shadow runner (``item_state_shadow.py``) and by the reversible
backfill plan (``item_state_migration.py``).

What one record is:
  * one id for an event and a SEPARATE id for its sign-up or payment
    deadline (a task), linked by ``for_item_id``;
  * one id per occurrence of a repeated class (a different day with no
    stated move is a different occurrence, never a change);
  * pickup and drop-off are different items, and so are separate
    purchases (a different order number or amount blocks a merge);
  * every fact keeps its role (event day, end day, start time, place,
    deadline), the message that stated it and when that message was sent;
    plus the kid or group, a condition, a status (open, cancelled, done,
    no_action) and a history of every change and refusal.

How a record may change (explicit updates only):
  * a newer message must STATE the change (moved / rescheduled / new
    date / new time / now at / extended / cancelled / confirmed / paid /
    no action needed). A different date or time without those words is a
    different occurrence; silence or a missing detail is never a change;
  * "newer" is proven by the message's own sent time. An older or
    undated message never overrides a fact;
  * the default is "stays open" and "stays two". Only a narrow, positive,
    unconditional receipt closes a task: one receipt form of the same ask
    type, the same item and people, the same kid named in its own words,
    the occurrence day stated in its words (or a shared thread or booking
    number), the same amount when either states one. Anything else closes
    nothing and is logged. Different stable ids never merge, and two items
    naming different people stay two;
  * Done, Hide, Undo and parent corrections are applied as parent actions
    and win: inference never reopens a parent-done or parent-hidden item
    and never overwrites a corrected field. A school update newer than the
    parent's fix is kept beside it as a visible conflict (both values, the
    source message), never silently dropped. Undo takes back the parent's
    last action, a correction included. A due date alone never ends a task.

Identity follows docs/letter-accuracy-root-cause.md ("Same fact, more
than one mention"): a stable source key (ICS UID plus occurrence day, or
the stored row id) wins; otherwise both mentions must state an identity
(distinctive words, generic nouns aside) and one must be inside the
other, with the same role words (pickup / drop-off), the same ask type,
compatible kids and no disagreeing schedule fact. When unsure, two items
stay two items.
"""

from __future__ import annotations

import hashlib
import html as _html
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

# --- vocabulary -------------------------------------------------------------

OPEN, CANCELLED, DONE, NO_ACTION = 'open', 'cancelled', 'done', 'no_action'
STATUSES = (OPEN, CANCELLED, DONE, NO_ACTION)

EVENT_DAY, END_DAY, START_TIME, PLACE, DEADLINE = (
    'event_day', 'end_day', 'start_time', 'place', 'deadline')
ROLES = (EVENT_DAY, END_DAY, START_TIME, PLACE, DEADLINE)

# Score tag for a match proven by a stable source key (an ICS UID plus its
# occurrence day). A sentinel object, so no word-overlap count can equal it.
STABLE = object()

GENERIC_NOUNS = frozenset("""
practice class game meeting rehearsal session event reminder activity
appointment update info information notice news newsletter
""".split())

_STOP = frozenset("""
a an the and or of to for in on at by with from about as is are be your our
my their his her its this that these those next before after due until up
out off into over all any some new please need needs today tomorrow tonight
week day days morning afternoon evening pm am re vs via per will has have
been was were it we you they them us me i if so do does did not no yes
monday tuesday wednesday thursday friday saturday sunday mon tue tues wed
thu thur thurs fri sat sun january february march april may june july
august september october november december jan feb mar apr jun jul aug sep
sept oct nov dec here there just also only every each
""".split())

# Ask verbs: they say what KIND of task it is, not which thing it is about.
_ASK_VERBS = frozenset("""
register sign signup enroll rsvp reply respond pay payment fee submit
complete fill return send bring buy order purchase book reserve confirm
renew approve upload download schedule
""".split())

_NUMBER_WORDS = {'one': '1', 'two': '2', 'three': '3', 'four': '4',
                 'five': '5', 'six': '6', 'seven': '7', 'eight': '8',
                 'nine': '9', 'ten': '10', 'single': '1', 'pair': '2'}

# Words that make a different item even when everything else agrees.
ROLE_WORDS = frozenset({'pickup', 'dropoff', 'arrival', 'dismissal'})
_SIBLING_WORDS = (frozenset({'boys', 'girls'}), frozenset({'varsity', 'jv'}),
                  frozenset({'upper', 'lower'}), frozenset({'adult', 'child'}))

_JOIN_PHRASES = (
    (re.compile(r'\bpick[\s-]*ups?\b'), 'pickup'),
    (re.compile(r'\bdrop[\s-]*offs?\b'), 'dropoff'),
    (re.compile(r'\bsign[\s-]*ups?\b'), 'signup'),
    (re.compile(r'\bchildren\b|\bkids?\b|\bchild\b'), 'child'),
    (re.compile(r'\badults?\b'), 'adult'),
)

# Ask types. A confirmation of one never closes another.
TASK_SIGNUP, TASK_RSVP, TASK_PAYMENT, TASK_PURCHASE, TASK_FORM = (
    'signup', 'rsvp', 'payment', 'purchase', 'form')
TASK_PICKUP, TASK_DROPOFF, TASK_OTHER = 'pickup', 'dropoff', 'other'
# Order matters: money first. "RSVP and pay $20" is a payment until paid;
# "Register and pay" is not settled by a registration receipt.
_TASK_TYPE_RES = (
    (TASK_PAYMENT, re.compile(r'\b(pay|paid|payment|fee|tuition|dues|invoice|'
                              r'balance|venmo)\b')),
    (TASK_PURCHASE, re.compile(r'\b(buy|order|purchase|tickets?)\b')),
    (TASK_SIGNUP, re.compile(r'\b(register|registration|registering|signup|'
                             r'enroll|enrollment|book|reserve|booking)\b')),
    (TASK_RSVP, re.compile(r'\brsvp\b')),
    (TASK_FORM, re.compile(r'\b(form|permission|slip|waiver|submit|'
                           r'fill out|sign)\b')),
    (TASK_PICKUP, re.compile(r'\bpickup\b')),
    (TASK_DROPOFF, re.compile(r'\bdropoff\b')),
)
_CONFIRM_CLOSES = {TASK_SIGNUP, TASK_RSVP, TASK_FORM}
_PAID_CLOSES = {TASK_PAYMENT, TASK_PURCHASE}

# --- explicit change words ---------------------------------------------------
# Only these let a newer message change a stated fact or a status.

# A date or clock token the change words must sit next to. "Wear sneakers
# instead of boots" or "picture day rescheduled" in a newsletter subject is
# not a stated change to THIS item's day.
_DAY_TOKEN = (r'(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)'
              r'[a-z]*\.?\s*\d{1,2}|\d{1,2}/\d{1,2}|\d{4}-\d{2}-\d{2}|'
              r'(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)'
              r'(?:day)?|tomorrow|next week)')
_CLOCK_TOKEN = r'(?:\d{1,2}(?::\d{2})?\s*(?:am|pm)|\d{1,2}:\d{2}|noon)'

_CANCEL_RE = re.compile(
    r"\b(cancel+ed|called off|will not be held|will not take place|"
    r"has been scrapped)\b")
_NOT_CANCELLED_RE = re.compile(
    r"\b(not|never|no longer) (been |be )?cancel+ed\b|"
    r"\bcancel+ed (classes|sessions) (will be|are) (made up|rescheduled)|"
    r"\b(make-?up|rain[- ]date|replacement)\b")
_POSTPONE_RE = re.compile(r'\b(postponed|delayed until further notice)\b')
_SENTENCE_SPLIT_RE = re.compile(r'(?<!\b[a-z])[.!?;\n]+\s*')


class _SameSentence:
    """A change word and a date (or clock) in the SAME sentence. "Wear
    sneakers instead of boots" has no date; "Game postponed because of
    the rain forecast, now Oct 31" has both."""

    def __init__(self, change, token):
        self.change = re.compile(change)
        self.token = re.compile(token)

    def search(self, ev):
        for sentence in _SENTENCE_SPLIT_RE.split(ev or ''):
            if self.change.search(sentence) and self.token.search(sentence):
                return True
        return False


_DATE_CHANGE_RE = _SameSentence(
    r"\b(moved|rescheduled|postponed|pushed back|changed|new date|"
    r"rain[- ]date|make-?up (date|day)|now (on |being held on |"
    r"scheduled for )?" + _DAY_TOKEN + r")", r"\b" + _DAY_TOKEN)
_TIME_CHANGE_RE = _SameSentence(
    r"\b(new time|now (starts? |begins? )?at|rescheduled|moved|changed|"
    r"will now (start|begin)|(starts?|begins?) (later|earlier))\b",
    _CLOCK_TOKEN)
_PLACE_CHANGE_RE = re.compile(
    r"\b(new location|location change|moved to the|now (held )?(at|in) the|"
    r"will now be (held )?(at|in) the)\b")
_DEADLINE_CHANGE_RE = _SameSentence(
    r"\b(extended|new deadline|now due|(deadline|due date) (has been )?"
    r"(moved|changed|extended))\b", r"\b" + _DAY_TOKEN)
_CONFIRM_RE = re.compile(
    r"\b(you(?:'| a)re (all )?(registered|signed up|"
    r"enrolled|booked)|registration (is )?(complete|confirmed)|"
    r"(rsvp|registration|booking|reservation|spot|sign-?up|signup|"
    r"enrollment) (is |has been )?confirmed|"
    r"thanks? (you )?for (registering|signing up|enrolling|your rsvp|"
    r"submitting|booking)|we(?:'ve| have)? received your (rsvp|form|"
    r"registration|submission)|rsvp (received|recorded)|"
    r"successfully (registered|submitted|signed up|enrolled|booked))\b")
_PAID_RE = re.compile(
    r"\b(payment (received|confirmed|successful|complete|processed)|"
    r"thanks? (you )?for your (payment|order|purchase)|"
    r"(receipt|confirmation) for your (payment|order|purchase)|"
    r"order (is )?(confirmed|complete|placed)|has been paid|paid in full)\b")
_NO_ACTION_RE = re.compile(
    r"\b(no action (is )?(needed|required)|nothing (you need )?to do)\b")
# A no-action note closes nothing when it is conditional or scoped to some
# families ("if you already submitted it", "for 5th grade", "for most").
_CONDITIONAL_RE = re.compile(
    r"\b(if|unless|except|only|most|some|many|several|certain|partial|"
    r"partially|in case|provided|as long as|grade|grades|families who|"
    r"students who|those who)\b")
# The ONLY wordings that can close a task, one ask type each.
_RECEIPT_FORMS = (
    # Sign-ups need SECOND-PERSON proof: "Fall soccer registration is
    # complete" means the sign-up period ended, not that she registered.
    (TASK_SIGNUP, re.compile(
        r"\b(you(?:'| a)re (?:all )?(?:registered|signed up|enrolled|booked)|"
        r"you(?:'ve| have) (?:been |successfully )?(?:registered|signed up|"
        r"enrolled|booked)|your (?:registration|sign-?up|signup|enrollment|"
        r"booking|reservation|spot) (?:is |has been )?(?:complete|confirmed)|"
        r"thanks? (?:you )?for (?:registering|signing up|enrolling|"
        r"booking))\b")),
    (TASK_RSVP, re.compile(
        r"\b(thanks? (?:you )?for your rsvp|rsvp (?:received|recorded|"
        r"confirmed))\b")),
    (TASK_PAYMENT, re.compile(
        r"\b(payment (?:received|confirmed|successful|complete|processed)|"
        r"thanks? (?:you )?for your payment|paid in full|has been paid|"
        r"payment of \$\s?[\d.,]+ (?:received|has been received|processed)|"
        r"received your \$\s?[\d.,]+ payment)\b"
        r"|\$\s?[\d.,]+ (?:paid|received)\b")),
    (TASK_PURCHASE, re.compile(
        r"\b(thanks? (?:you )?for your (?:order|purchase)|order (?:is )?"
        r"(?:confirmed|complete|placed))\b")),
    (TASK_FORM, re.compile(
        r"\b(we(?:'ve| have)? received your (?:form|submission|permission "
        r"slip)|form (?:received|submitted))\b")),
)
# A receipt's own timestamp ("received ... on 10/05 at 9:14 am") says when
# the receipt was made, not which occurrence it is for.
# Where a quoted or forwarded part begins: that part is never the receipt.
_QUOTED_RE = re.compile(
    r"(?:^|\n|\s)(?:on .{4,80}? wrote:|-{2,}\s*original message\s*-{2,}|"
    r"-{2,}\s*forwarded message\s*-{2,}|begin forwarded message:|"
    r"from:\s.{1,120}?\s(?:sent|date):)", re.I)


def receipt_body(text) -> str:
    """The receipt's own words: everything before a quoted reply or a
    forwarded message. Dates are NEVER stripped from it; the receipt's own
    send time comes from the message's metadata, not its body."""
    s = str(text or '')
    m = _QUOTED_RE.search(s)
    return s[:m.start()] if m else s


_KID_SPOT_RE = re.compile(
    r"\b([a-z]+)'s (?:registration|spot|sign-?up|signup|enrollment) "
    r"(?:is |has been )?(?:complete|confirmed)\b")
# Anything here anywhere in the receipt and it closes nothing.
_RECEIPT_DENY_RE = re.compile(
    r"\b(still (?:due|owed|outstanding|open|needed)|outstanding|owed|owing|"
    r"remaining|balance (?:due|of|remaining)|amount due|due now|"
    r"\$\s?0(?:\.00)?\b|declined|failed|refund(?:ed)?|reversed|void(?:ed)?|"
    r"cancel+(?:ed|ation)?|pending|incomplete|partial(?:ly)?|"
    r"not\b|no\b|never|unable|problem|issue|error)")
# Anything that says "not settled" defeats a confirmation in the same text.
_UNSETTLED_RE = re.compile(
    r"\b(not (yet )?(confirmed|registered|paid|complete)|unconfirmed|"
    r"pending|wait ?list(ed)?|under review|not guaranteed|unpaid|"
    r"payment (failed|declined)|if you (have not|haven'?t)|"
    r"please (confirm|register|pay|rsvp)|next step)\b"
    # Negative evidence never closes anything: "No payment received",
    # "we have not received your form", "registration was not completed".
    r"|\b(no|not|never|without|missing|yet to be|has not been|have not "
    r"been|hasn'?t been|haven'?t been|didn'?t|did not)\s+(\w+\s+){0,3}?"
    r"(payment|paid|received|registered|registration|rsvp|confirmed|"
    r"confirmation|submitted|completed?)\b")
_REFERENCE_RE = re.compile(
    r"\b(?:order|booking|confirmation|reservation|ticket|receipt|invoice)"
    r"\s*(?:#|no\.|no\b|number\b|num\b)\s*(?:is\s*)?:?\s*"
    r"([a-z0-9-]*\d[a-z0-9-]*)", re.I)
# A task whose title opens with an ask verb is an ask, even when its words
# mention a registration or a receipt ("Bring your receipt to ...").
_ASK_OPENING_RE = re.compile(
    r"^(?:[a-z]+:\s*)?(bring|sign|pay|register|submit|complete|return|send|"
    r"buy|order|rsvp|fill|book|reserve|renew|upload|schedule|enroll|confirm|"
    r"reply|respond|wear|pack|drop|pick|read|review|attend|join|call|email|"
    r"turn in|hand in|check|update|add|apply|get|make|bake|donate|"
    r"volunteer|vote|choose|select|purchase|print|label)\b")
# A kind noun only one title states still makes a different item when it
# names something attached to the main thing (the rehearsal before the
# concert, the tryout before the season). "Soccer" and "soccer practice"
# are one item.
_ATTACHED_NOUNS = frozenset({'rehearsal', 'tryout', 'clinic', 'meeting',
                             'orientation'})
# Generic nouns two titles must not disagree on: practice is not a game,
# a rehearsal is not the concert. 'Reminder' and 'update' are framing.
_KIND_NOUNS = frozenset("""
practice class game meeting rehearsal session appointment
lesson tryout tryouts clinic match tournament
""".split())
_AMOUNT_RE = re.compile(r'\$\s?(\d+(?:\.\d{2})?)')


def plain(text) -> str:
    """The compare form: entities decoded, lower case, one dash mark,
    'a.m.' -> 'am', whitespace collapsed (the doc's one compare rule)."""
    s = _html.unescape(str(text or '')).lower()
    s = re.sub(r'[‐-―−]', '-', s)
    s = s.replace('’', "'").replace(' ', ' ')
    s = re.sub(r'\b([ap])\.m\.', r'\1m', s)
    return re.sub(r'\s+', ' ', s).strip()


def _stem(word: str) -> str:
    if len(word) > 3 and word.endswith('ies'):
        return word[:-3] + 'y'
    if len(word) > 3 and word.endswith('s') and not word.endswith('ss'):
        return word[:-1]
    return word


_MONTH = (r'(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?')
_DATE_WORDS_RE = re.compile(
    r'\b\d{4}-\d{2}-\d{2}\b'
    r'|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b'
    r'|\b' + _MONTH + r'\s*\d{1,2}(?:st|nd|rd|th)?(?:\s*[-,]\s*\d{1,2}'
    r'(?:st|nd|rd|th)?)?(?:,?\s*\d{4})?\b'
    r'|\b\d{1,2}(?::\d{2})?\s*(?:am|pm)\b|\b\d{1,2}:\d{2}\b')

# Words a settle or change message uses that never say WHICH item.
_NOT_IDENTITY = frozenset("""
thank thanks received confirmed confirmation successfully registered
registering registration signed enrolled booked paid payment receipt
moved rescheduled postponed cancelled canceled cancellation changed change
new now instead time date location deadline extended reminder final last
chance still open
""".split())


def _joined(text: str) -> str:
    s = _DATE_WORDS_RE.sub(' ', plain(text))
    for pat, rep in _JOIN_PHRASES:
        s = pat.sub(rep, s)
    return s


def kid_names(kid_label) -> frozenset:
    """'Jack,Lucie' / 'Jack & Lucie' -> {'jack', 'lucie'}. Family/blank -> {}."""
    parts = re.split(r'\s*(?:,|&|\+|/|\band\b)\s*', plain(kid_label))
    return frozenset(p for p in (x.strip() for x in parts)
                     if p and p not in ('family', 'unknown', 'both', 'all',
                                        'none'))


def identity_words(title, kids=()) -> frozenset:
    """The distinctive words that say WHICH thing this is. Generic nouns,
    ask verbs, kid names, days and months are not identity. Numbers are
    (two child tickets is not one adult ticket)."""
    kidset = {plain(k) for k in kids}
    out = set()
    for raw in re.findall(r"[a-z0-9]+(?:'[a-z]+)?", _joined(title)):
        word = raw.split("'")[0]
        word = _NUMBER_WORDS.get(word, word)
        if (word in _STOP or word in GENERIC_NOUNS or word in kidset
                or word in _NOT_IDENTITY):
            continue
        if word in _ASK_VERBS and word not in ROLE_WORDS:
            continue
        if not word.isdigit() and len(word) < 2:
            continue
        out.add(_stem(word))
    return frozenset(out)


def task_type(title, text='') -> str:
    s = _joined(f'{title} {text}')
    for name, pat in _TASK_TYPE_RES:
        if pat.search(s):
            return name
    return TASK_OTHER


_PLACE_CLAUSE_RE = re.compile(r'\s(?:at|@|in)\s+.*$', re.I)


def core_identity(title, kids=()) -> frozenset:
    """The identity without a trailing place clause ("... at Lincoln
    Hall"): a place is a detail, not a different thing."""
    return identity_words(_PLACE_CLAUSE_RE.sub('', str(title or '')), kids)


_MONTHS = {m: i for i, m in enumerate(
    ('jan feb mar apr may jun jul aug sep oct nov dec').split(), start=1)}
_STATED_DAY_RE = re.compile(
    r'\b(\d{4})-(\d{2})-(\d{2})\b'
    r'|\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+'
    r'(\d{1,2})(?:st|nd|rd|th)?\b'
    r'|\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b')


def stated_days(text, sent_at='') -> set:
    """ISO days a message's own words state ('Oct 20', '10/20',
    '2026-10-20'). The year is the sent year, or the next one when the
    month is long past. Nothing guessed beyond that."""
    sent = as_time(sent_at)
    year = sent.year if sent else datetime.utcnow().year
    out = set()
    for m in _STATED_DAY_RE.finditer(plain(text)):
        try:
            if m.group(1):
                y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            elif m.group(4):
                y, mo, d = year, _MONTHS[m.group(4)[:3]], int(m.group(5))
            else:
                mo, d = int(m.group(6)), int(m.group(7))
                y = int(m.group(8)) if m.group(8) else year
                y = y + 2000 if y < 100 else y
            if sent and not m.group(1) and not m.group(8) \
                    and mo < sent.month - 6:
                y += 1
            out.add(datetime(y, mo, d).strftime('%Y-%m-%d'))
        except (ValueError, KeyError):
            continue
    return out


_SCHOOL_PREFIX_RE = re.compile(r'^\s*[^:]{1,25}:\s*')
_BARE_YEAR_RE = re.compile(r'\b(?:19|20)\d{2}\b')


_AUDIENCE_RE = re.compile(
    r"\b(grades?|\d+(?:st|nd|rd|th)|k|kindergarten|pre-?k|prek|preschool|"
    r"room|rm|division|lower|middle|upper|elementary|boys?|girls?|varsity|"
    r"jv|team|squad|class|cohort|section|period|\d+[a-z]|[a-z]\d+)\b")


def _title_prefix(title) -> str:
    m = _SCHOOL_PREFIX_RE.match(str(title or ''))
    return plain(m.group(0)).rstrip(': ') if m else ''


def presentation_free_identity(title, kids=()) -> frozenset:
    """Identity with presentation set aside: a short prefix before a colon
    ("PS 9: Picture Day") and a bare year ("ECFS Homecoming 2026"). The
    prefix's own words stay when the title has nothing after it."""
    t = str(title or '')
    rest = _SCHOOL_PREFIX_RE.sub('', t, count=1)
    if identity_words(rest, kids):
        t = rest
    return core_identity(_BARE_YEAR_RE.sub(' ', t), kids)


_DEADLINE_CUE_RE = re.compile(
    r"\b(by|due|deadline|before|no later than|until|closes?|ends?)\b"
    r"[^.;]{0,12}$")
AMBIGUOUS_DAY = '?ambiguous'


def task_event_days(text, sent_at='') -> set:
    """The EVENT days a task's own words name. A date after deadline wording
    ("by Oct 20", "due Oct 20", "no later than") is the deadline, not the
    occurrence. More than one remaining date means the roles cannot be told
    apart: the result is the ambiguous marker, which no receipt day
    matches, so a close that depends on the receipt's date is refused."""
    s = plain(text)
    event = set()
    for m in _STATED_DAY_RE.finditer(s):
        day = stated_days(m.group(0), sent_at)
        if not day:
            continue
        if _DEADLINE_CUE_RE.search(s[max(0, m.start() - 25):m.start()]):
            continue
        event |= day
    if len(event) > 1:
        return {AMBIGUOUS_DAY}
    return event


def kind_nouns(title) -> frozenset:
    """Practice, game, rehearsal, class...: what sort of occurrence this is."""
    return frozenset(_stem(w) for w in re.findall(r'[a-z]+', _joined(title))
                     if w in _KIND_NOUNS or _stem(w) in _KIND_NOUNS)


def reference_of(text) -> str:
    m = _REFERENCE_RE.search(str(text or ''))
    return m.group(1).lower() if m else ''


_SLOT_RE = re.compile(
    r"\b(session|week|slot|round|part|day|class|game|shift|period|block)"
    r"\s*#?\s*(\d{1,2})\b")


def occurrence_markers(text) -> frozenset:
    """Which occurrence a text names beyond its day: "session 2", "week 3",
    "slot 4", or a clock time ("10:30", "3pm")."""
    s = plain(text)
    out = {f'{m.group(1)}:{int(m.group(2))}' for m in _SLOT_RE.finditer(s)}
    for m in re.finditer(r'\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b|'
                         r'\b(\d{1,2}):(\d{2})\b', s):
        if m.group(3):
            h = int(m.group(1)) % 12 + (12 if m.group(3) == 'pm' else 0)
            out.add(f'time:{h:02d}:{m.group(2) or "00"}')
        else:
            out.add(f'time:{int(m.group(4)):02d}:{m.group(5)}')
    return frozenset(out)


_PER_HEAD_RE = re.compile(
    r"\b(per|each|a)\s+(child|kid|student|person|player|camper|family "
    r"member|attendee|ticket|head)\b|\beach\b|\bfor both\b|\bboth kids\b|"
    r"/\s?(child|kid|student|person|player|camper|head)\b")
_FOR_TWO_NAMES_RE = re.compile(
    r"\bfor\s+[A-Z][a-z]+\s*(?:,\s*[A-Z][a-z]+\s*)*(?:and|&)\s+[A-Z][a-z]+")


def _paid_in_full(task, words, amounts) -> bool:
    """A payment closes only when the receipt says the ASK's own amount was
    paid ("paid $40", "$40 received", "payment of $40") and states no other
    positive amount ("$20 of $40", "$10. Fee $40" never close), no zero
    amount, and the ask is not per child (two kids may owe it)."""
    if len(task.amounts) != 1:
        return False
    words_all = f'{task.title} {task.for_title} {task.detail}'
    # Per child, for two named kids, or tagged with more than one kid: a
    # single amount never proves the whole ask was paid.
    if _PER_HEAD_RE.search(plain(words_all)) \
            or _FOR_TWO_NAMES_RE.search(_html.unescape(words_all)) \
            or len(kid_names(task.kid)) > 1:
        return False
    ask = _money(next(iter(task.amounts)))
    if ask <= 0:
        return False
    if any(_money(a) != ask for a in amounts):
        return False
    s = plain(words)
    for m in _AMOUNT_RE.finditer(s):
        if _money(m.group(1)) != ask:
            continue
        before, after = s[max(0, m.start() - 25):m.start()], s[m.end():m.end() + 15]
        if re.search(r'(paid|payment of|payment received:?|received:?|'
                     r'received your|charged|thank you for your payment of)'
                     r'\s*$', before) \
                or re.match(r'\s*(paid|received|has been paid|was paid)\b',
                            after):
            return True
    return False


def _money(value) -> float:
    try:
        return float(str(value).replace(',', ''))
    except ValueError:
        return 0.0


def amounts_of(text) -> frozenset:
    """Money amounts, one spelling per value: "$40" and "$40.00" are both
    '40'."""
    out = set()
    for raw in _AMOUNT_RE.findall(str(text or '')):
        value = _money(raw)
        out.add(f'{value:g}' if value == int(value) else f'{value:.2f}')
    return frozenset(out)


# --- inputs ------------------------------------------------------------------

@dataclass
class Mention:
    """One thing one message said about one item, already extracted.

    ``sent_at`` is the message's own sent/received time (ISO). Without it
    a mention can create or support an item but can never change one."""
    kind: str                     # 'event' | 'task'
    title: str
    message_id: str = ''
    thread_id: str = ''
    ics_uid: str = ''
    sent_at: str = ''
    date: str = ''                # event day, or a task's deadline
    end_date: str = ''
    time: str = ''                # HH:MM
    place: str = ''
    kid: str = ''                 # kid or group label; '' = not stated
    kid_source: str = ''          # 'parent' when a parent set the kid; a
                                  # machine guess never names a kid for a
                                  # confirmation
    condition: str = ''
    text: str = ''                # the evidence words (description, quote)
    context: str = ''             # words around it (a newsletter subject);
                                  # never evidence of a change or a status
    previous_date: str = ''       # "moved FROM" day when the source says it
    for_title: str = ''           # a task's event, when the source ties it
    legacy_id: str = ''           # 'event:<id>' / 'action:<id>' (stored row)
    reference: str = ''           # order / booking number; read from text if ''
    amount: str = ''
    batch: str = ''               # the build that wrote this row; rows of
                                  # one build are never merged by fuzzy
                                  # identity with each other


@dataclass
class ParentAction:
    """Done / hide / undo / correct, by the parent. Always wins."""
    action: str                   # 'done' | 'hide' | 'undo' | 'correct'
    at: str = ''
    item_id: str = ''
    legacy_id: str = ''
    role: str = ''                # for 'correct': a role, or 'kid'
    value: str = ''


@dataclass
class Fact:
    value: str
    role: str
    message_id: str = ''
    sent_at: str = ''
    quote: str = ''


@dataclass
class Record:
    item_id: str
    kind: str
    title: str
    identity: frozenset
    role_words: frozenset
    kind_nouns: frozenset = frozenset()
    persons: frozenset = frozenset()
    ask_type: str = ''
    kid: str = ''
    condition: str = ''
    status: str = OPEN
    status_message_id: str = ''
    status_at: str = ''
    facts: dict = field(default_factory=dict)
    history: list = field(default_factory=list)
    source_keys: set = field(default_factory=set)
    legacy_ids: set = field(default_factory=set)
    message_ids: list = field(default_factory=list)
    for_item_id: str = ''
    for_title: str = ''
    detail: str = ''              # the row's own description and quote
    reference: str = ''
    amounts: frozenset = frozenset()
    parent_done_at: str = ''
    parent_hidden_at: str = ''
    parent_corrected: dict = field(default_factory=dict)
    parent_stack: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)
    batches: set = field(default_factory=set)
    created_batch: str = ''

    def fact(self, role) -> str:
        f = self.facts.get(role)
        return f.value if f else ''

    def day(self) -> str:
        return self.fact(EVENT_DAY if self.kind == 'event' else DEADLINE)

    def to_dict(self) -> dict:
        return {
            'item_id': self.item_id, 'kind': self.kind, 'title': self.title,
            'ask_type': self.ask_type, 'kid': self.kid,
            'condition': self.condition, 'status': self.status,
            'status_message_id': self.status_message_id,
            'facts': {r: {'value': f.value, 'message_id': f.message_id,
                          'sent_at': f.sent_at}
                      for r, f in sorted(self.facts.items())},
            'for_item_id': self.for_item_id, 'reference': self.reference,
            'legacy_ids': sorted(self.legacy_ids),
            'message_ids': list(self.message_ids),
            'parent_done_at': self.parent_done_at,
            'parent_hidden_at': self.parent_hidden_at,
            'parent_corrected': dict(self.parent_corrected),
            'conflicts': list(self.conflicts),
            'history': list(self.history),
        }


# --- helpers -----------------------------------------------------------------

def _day(value) -> str:
    s = str(value or '').strip()
    return s[:10] if re.match(r'^\d{4}-\d{2}-\d{2}', s) else ''


def _clock(value) -> str:
    s = str(value or '').strip()
    m = re.match(r'^(\d{1,2}):(\d{2})', s)
    return f'{int(m.group(1)):02d}:{m.group(2)}' if m else ''


def as_time(value):
    """A sent time as a naive UTC datetime, or None. Accepts '2026-10-01',
    '2026-10-01 09:00:00', ISO with 'T', a 'Z', an offset or microseconds,
    so two times compare as times, never as strings."""
    s = str(value or '').strip()
    if not s or not re.match(r'^\d{4}-\d{2}-\d{2}', s):
        return None
    s = s.replace('Z', '+00:00')
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        try:
            dt = datetime.fromisoformat(s[:19])
        except ValueError:
            try:
                dt = datetime.fromisoformat(s[:10])
            except ValueError:
                return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _newer(a: str, b: str) -> bool:
    """Is sent time ``a`` provably after ``b``? Unknown is never newer."""
    ta, tb = as_time(a), as_time(b)
    if ta is None:
        return False
    return tb is None or ta > tb


def _time_key(value):
    t = as_time(value)
    return (0, t) if t is not None else (1, datetime.max)


def _kids_compatible(a: str, b: str) -> bool:
    ka, kb = kid_names(a), kid_names(b)
    if not ka or not kb:
        return True
    return ka == kb


def _siblings_conflict(a: frozenset, b: frozenset) -> bool:
    """Boys vs girls, varsity vs JV, child vs adult: never one item. A
    word only one side states ("tickets" vs "child tickets") is a detail."""
    for pair in _SIBLING_WORDS:
        if (a & pair) and (b & pair) and (a & pair) != (b & pair):
            return True
    return False


def identities_match(a: frozenset, b: frozenset) -> bool:
    """Both state an identity and it is the SAME identity. A word only one
    side states ("Fall festival" vs "Fall festival bake sale", "Buy
    tickets" vs "Buy raffle tickets") is a different item, not a detail.
    Pass core identities (place clause removed) so "Concert at Lincoln
    Hall" is still the concert."""
    if not a or not b:
        return False
    if _siblings_conflict(a, b):
        return False
    return a == b


# First names that are also ordinary words; they only count when used the
# way a name is used (the repo's own name-shaped matcher).
_WORD_NAMES = frozenset("""
may june july august april summer autumn grace hope faith joy rose lily
sky river sunny angel will
""".split())


_POSSESSIVE_NAME_RE = re.compile(r"\b([A-Za-z]+)'s\b")
_FOR_NAME_RE = re.compile(
    r"\b(?:for|with|honoring|celebrating)\s+([A-Z][a-z]+)\b"
    r"(?=\s*(?:$|[,.;:!)(\-\u2013\u2014]|and\b|&))")
_PAREN_NAME_RE = re.compile(r"\(\s*([A-Za-z]+)\s*\)")
_NOT_A_POSSESSIVE = frozenset("""
it that what there here let who one everyone someone anyone nobody he she
today tomorrow week weekend month year school class team teacher world
""".split())
_TITLED_NAME_RE = re.compile(r"\b(?:Mr|Mrs|Ms|Mx|Dr|Coach|Miss)\.?\s+([A-Z][a-z]+)")
_NAME_BEFORE_RE = re.compile(r"\b([A-Z][a-z]+)\s+(?:birthday|bday|bat mitzvah|"
                             r"bar mitzvah|party|playdate)\b", re.I)


_NOT_A_NAME = frozenset("""
today tomorrow tonight week weekend month year school class team birthday
party family kid kids child children teacher grade pta mom dad parent
parents everyone camp club league season church temple library city town
district nurse office student students world earth valentine valentines
mother father st saint new last next this
monday tuesday wednesday thursday friday saturday sunday
january february march april june july september october november
december halloween thanksgiving christmas hanukkah easter
""".split())


def persons_in(title, kids=()) -> frozenset:
    """People a title names: a possessive name ("Mia's"), a titled name
    ("Coach Diaz"), a name before birthday/party/playdate, or a registered
    kid. Two items naming different people are different items."""
    raw = _html.unescape(str(title or '')).replace('\u2019', "'")
    out = set(kids_named_in(raw, kids))
    # A possessive is a name in any case, even when the name is also a word
    # ("Will's party", "mia's party"); only plain nouns are refused.
    out.update(m.group(1).lower() for m in _POSSESSIVE_NAME_RE.finditer(raw)
               if m.group(1).lower() not in _NOT_A_POSSESSIVE)
    # "Party for Will", "Birthday party (Mia)", "Coach Diaz".
    for pat in (_TITLED_NAME_RE, _FOR_NAME_RE, _PAREN_NAME_RE):
        out.update(m.group(1).lower() for m in pat.finditer(raw))
    for m in _NAME_BEFORE_RE.finditer(raw):
        word = m.group(1)
        if word[0].isupper() and word.lower() not in _STOP:
            out.add(word.lower())
    return frozenset(w for w in out if w not in _NOT_A_NAME
                     and w not in GENERIC_NOUNS and len(w) > 1
                     and w not in ('am', 'pm', 'tbd', 'optional', 'required',
                                   'free', 'all', 'grades', 'grade'))


def kids_named_in(text, kids) -> frozenset:
    """Registered kids a confirmation's own words name. Case-sensitive on
    the original text; a name that is also a word must be name-shaped."""
    out = set()
    raw = _html.unescape(str(text or ''))
    for kid in kids or ():
        name = str(kid or '').strip()
        if not name:
            continue
        low = name.lower()
        if low in _WORD_NAMES:
            try:
                from oneshot_digest import name_shaped_mention
                hit = name_shaped_mention(raw, name)
            except Exception:  # noqa: BLE001
                hit = False
        else:
            hit = bool(re.search(r'\b' + re.escape(name.title()) + r'\b',
                                 raw))
        if hit:
            out.add(low)
    return frozenset(out)


def _cancelled(ev: str) -> bool:
    """Cancelled, and not "cancelled ... rescheduled to Oct 31" (a move)
    or a make-up / rain date for another day."""
    return (bool(_CANCEL_RE.search(ev)) and not _NOT_CANCELLED_RE.search(ev)
            and not _DATE_CHANGE_RE.search(ev))


def _evidence(m: Mention) -> str:
    return plain(f'{m.title} {m.text}')


def _item_id(user_id, m: Mention, identity) -> str:
    if m.ics_uid:
        basis = f'{user_id}|ics|{m.ics_uid}|{m.date}'
    elif m.legacy_id:
        basis = f'{user_id}|legacy|{m.legacy_id}'
    else:
        basis = (f'{user_id}|{m.kind}|{m.message_id}|'
                 f'{" ".join(sorted(identity))}|{m.date}|{m.time}|'
                 f'{plain(m.kid)}')
    return 'it_' + hashlib.sha1(basis.encode('utf-8')).hexdigest()[:16]


# --- the state ---------------------------------------------------------------

class ItemState:
    """Every lasting item for one family, built mention by mention."""

    def __init__(self, user_id: str, kids=()):
        self.user_id = str(user_id or '')
        self.kids = tuple(kids or ())
        self.records: dict = {}
        self.unresolved: list = []
        self._legacy: dict = {}
        self._legacy_all: dict = {}
        self.unattached_actions: list = []

    # ---- lookups
    def resolve_legacy(self, legacy_id: str) -> str:
        return self._legacy.get(str(legacy_id or ''), '')

    def get(self, item_id: str):
        return self.records.get(item_id)

    def _kid_words(self, m: Mention) -> tuple:
        return tuple(self.kids) + tuple(kid_names(m.kid))

    # ---- building
    def apply(self, mentions, parent_actions=()):
        """Apply mentions oldest first (sent time, then message id), then
        every parent action in time order. Parent actions are applied
        last on purpose: whatever inference did, the parent wins."""
        def key(when, kind, ident):
            t = as_time(when)
            # Known times in time order, a mention before a parent action
            # at the same moment; a parent action whose time is unknown
            # goes last, so the parent still wins.
            known = 0 if t is not None else (1 if kind == 0 else 2)
            return (known, t or datetime.min, kind, str(when or ''), ident)
        timeline = ([(key(m.sent_at, 0, f'{m.message_id}|{m.legacy_id}'),
                      'mention', m) for m in mentions]
                    + [(key(a.at, 1, ''), 'parent', a)
                       for a in parent_actions])
        group = []
        for _, what, obj in sorted(timeline, key=lambda t: t[0]):
            if what == 'mention' and obj.batch and group \
                    and group[0].batch == obj.batch:
                group.append(obj)
                continue
            if group:
                self._add_group(group)
                group = []
            if what == 'mention':
                group = [obj]
            else:
                self.parent(obj)
        if group:
            self._add_group(group)
        self._link_tasks()
        return self

    def add(self, m: Mention) -> str:
        return self._add_group([m])[0]

    @staticmethod
    def _prep(m: Mention):
        m.date = _day(m.date)
        m.end_date = _day(m.end_date)
        m.time = _clock(m.time)
        m.previous_date = _day(m.previous_date)
        if not m.reference:
            m.reference = reference_of(f'{m.title} {m.text}')

    def _add_group(self, group) -> list:
        """Apply the rows ONE build wrote. Strict matches first (the same
        stored row, a stable id, the same words and schedule). Then, for
        what is left, a reworded match proven by its source, only ACROSS
        builds and only one-to-one: a previous record takes at most one of
        this build's rows and a row at most one record; two candidates on
        either side keep everything separate. Two rows the writer emitted
        in one build are never folded by fuzzy identity: it wrote two."""
        out, pending = [], []
        for m in group:
            if m.kind not in ('event', 'task'):
                out.append('')
                continue
            self._prep(m)
            ev = _evidence(m)
            # A confirmation, a payment receipt or a no-action note settles
            # a task; it never becomes a to-do of its own.
            settled = self._settle(m, ev)
            if settled is not None:
                out.append(settled)
                continue
            target = self._match(m, ev)
            if target == 'ambiguous':
                self.unresolved.append({'title': m.title, 'message_id':
                                        m.message_id,
                                        'why': 'ambiguous_match',
                                        'legacy_id': m.legacy_id})
                if m.legacy_id:
                    # A stored row a parent can tap is never dropped: it
                    # stays its own record, so its taps have a home.
                    out.append(self._create(m))
                else:
                    out.append('')
                continue
            if (target is not None and m.batch
                    and target.created_batch == m.batch
                    and kid_names(target.kid) != kid_names(m.kid)):
                # Same build, one row tagged and one not: the writer wrote
                # two rows, so they stay two.
                target = None
            if target is not None:
                self._update(target, m, ev)
                out.append(target.item_id)
                continue
            out.append(None)
            pending.append((len(out) - 1, m, ev))
        batch = group[0].batch if group else ''
        cands = {}
        if batch:
            for i, m, _ in pending:
                cands[i] = [r for r in self.records.values()
                            if r.created_batch != batch
                            and batch not in r.batches
                            and self._source_proven(r, m)]
        claims = {}
        for i, recs in cands.items():
            for r in recs:
                claims[r.item_id] = claims.get(r.item_id, 0) + 1
        for i, m, ev in pending:
            recs = cands.get(i) or []
            if len(recs) == 1 and claims[recs[0].item_id] == 1:
                self._update(recs[0], m, ev)
                out[i] = recs[0].item_id
            else:
                if len(recs) > 1 or any(claims[r.item_id] > 1 for r in recs):
                    self.unresolved.append({
                        'title': m.title, 'message_id': m.message_id,
                        'why': 'reworded_match_not_one_to_one'})
                out[i] = self._create(m)
        return out

    def _create(self, m: Mention) -> str:
        ident = identity_words(m.title, self._kid_words(m))
        rec = Record(
            item_id=_item_id(self.user_id, m, ident), kind=m.kind,
            title=m.title.strip(), identity=ident,
            role_words=ident & ROLE_WORDS, kind_nouns=kind_nouns(m.title),
            persons=persons_in(m.title, self.kids),
            ask_type=task_type(m.title, m.text) if m.kind == 'task' else '',
            kid=m.kid.strip(), condition=m.condition.strip(),
            reference=m.reference, for_title=m.for_title,
            detail=m.text.strip(),
            amounts=amounts_of(f'{m.title} {m.text}') | (
                frozenset([m.amount]) if m.amount else frozenset()))
        # Two different mentions can hash the same only when they are the
        # same stored row or the same ICS occurrence; otherwise salt.
        while rec.item_id in self.records:
            rec.item_id = 'it_' + hashlib.sha1(
                (rec.item_id + '+').encode()).hexdigest()[:16]
        if m.kind == 'event':
            self._set(rec, EVENT_DAY, m.date, m)
            self._set(rec, END_DAY, m.end_date if m.end_date != m.date
                      else '', m)
            self._set(rec, START_TIME, m.time, m)
            self._set(rec, PLACE, m.place, m)
        else:
            self._set(rec, DEADLINE, m.date, m)
        status_ev = _evidence(m)
        if m.kind == 'event' and _cancelled(status_ev):
            rec.status, rec.status_message_id, rec.status_at = (
                CANCELLED, m.message_id, m.sent_at)
        rec.created_batch = m.batch
        self._note(rec, m, 'created', '', rec.day())
        self._attach_keys(rec, m)
        self.records[rec.item_id] = rec
        return rec.item_id

    def _set(self, rec, role, value, m, change=False):
        if not value:
            return
        rec.facts[role] = Fact(value=value, role=role,
                               message_id=m.message_id, sent_at=m.sent_at,
                               quote=(m.text or m.title)[:200])

    def _note(self, rec, m, change, old, new, note=''):
        rec.history.append({'at': m.sent_at if m else '', 'message_id':
                            m.message_id if m else '', 'change': change,
                            'old': old, 'new': new, 'note': note})

    def _attach_keys(self, rec, m):
        if m.ics_uid:
            rec.source_keys.add(f'ics:{m.ics_uid}:{m.date}')
        if m.thread_id:
            rec.source_keys.add(f'thread:{m.thread_id}')
        if m.message_id and m.message_id not in rec.message_ids:
            rec.message_ids.append(m.message_id)
        if m.legacy_id:
            rec.legacy_ids.add(m.legacy_id)
            self._legacy.setdefault(m.legacy_id, rec.item_id)
            ids = self._legacy_all.setdefault(m.legacy_id, [])
            if rec.item_id not in ids:
                ids.append(rec.item_id)
        if m.batch:
            rec.batches.add(m.batch)

    # ---- identity
    def _candidates(self, m: Mention, ev: str, *, allow_change: bool):
        ident = identity_words(m.title, self._kid_words(m))
        roles = ident & ROLE_WORDS
        knouns = kind_nouns(m.title)
        ttype = task_type(m.title, m.text) if m.kind == 'task' else ''
        amounts = amounts_of(f'{m.title} {m.text}')
        out = []
        for rec in self.records.values():
            if rec.kind != m.kind:
                continue
            rec_uids = {k[4:].rsplit(':', 1)[0] for k in rec.source_keys
                        if k.startswith('ics:')}
            if m.ics_uid and rec_uids and m.ics_uid not in rec_uids:
                continue                   # two different stable ids
            if m.ics_uid and m.ics_uid in rec_uids:
                # Same UID: same series. Occurrence is the day unless the
                # source says it moved.
                if (f'ics:{m.ics_uid}:{m.date}' in rec.source_keys
                        or (allow_change and m.previous_date
                            and rec.day() == m.previous_date)):
                    out.append((STABLE, rec))
                continue
            if rec.role_words != roles:
                continue
            if occurrence_markers(rec.title) != occurrence_markers(m.title):
                continue                   # 2:00 pm and 3:00 pm slots
            ra = stated_days(rec.title, rec.history[0]['at'])
            mb = stated_days(m.title, m.sent_at)
            if ra and mb and ra != mb:
                continue                   # "the Oct 20 ..." / "the Oct 27 ..."
            if rec.kind_nouns != knouns and (
                    (rec.kind_nouns and knouns)
                    or (rec.kind_nouns ^ knouns) & _ATTACHED_NOUNS):
                continue
            if m.kind == 'task' and rec.ask_type != ttype:
                continue
            if not identities_match(core_identity(rec.title, self.kids),
                                    core_identity(m.title,
                                                  self._kid_words(m))):
                continue
            persons = persons_in(m.title, self.kids)
            if rec.persons and persons and rec.persons != persons:
                continue                   # Jack's party is not Mia's
            if not _kids_compatible(rec.kid, m.kid):
                continue
            if rec.reference and m.reference and rec.reference != m.reference:
                continue
            if rec.amounts and amounts and not (rec.amounts & amounts):
                continue
            out.append((len(rec.identity & ident), rec))
        return out, ident

    def _source_proven(self, rec, m) -> bool:
        """The same item reworded, proven by its SOURCE: the same email or
        thread, the same day (both stated and equal, or both unstated), the
        same kid and the same kind. Then one title's words may sit inside
        the other's, with a bare year set aside, and a prefix before a
        colon set aside only when exactly one side has one and it names no
        audience. An audience (grade, room, division, team, gender, class
        code) is never presentation: differing prefixes, or an audience
        word only one side states, keep two items. Used only across builds
        (see _add_group)."""
        shared = bool((m.message_id and m.message_id in rec.message_ids)
                      or (m.thread_id and f'thread:{m.thread_id}'
                          in rec.source_keys))
        if not shared or rec.kind != m.kind:
            return False
        if (rec.day() or '') != (m.date or ''):
            return False
        if kid_names(rec.kid) != kid_names(m.kid):
            return False
        pa, pb = _title_prefix(rec.title), _title_prefix(m.title)
        if pa and pb and pa != pb:
            return False
        if (pa and _AUDIENCE_RE.search(pa)) or (pb and _AUDIENCE_RE.search(pb)):
            if pa != pb:
                return False
        a = presentation_free_identity(rec.title, self.kids)
        b = presentation_free_identity(m.title, self._kid_words(m))
        if not a or not b or _siblings_conflict(a, b):
            return False
        if any(_AUDIENCE_RE.fullmatch(w) for w in a ^ b):
            return False
        return a <= b or b <= a

    def _schedule_agrees(self, rec, m) -> bool:
        """Every schedule fact both state agrees."""
        if rec.kind == 'event':
            pairs = ((rec.fact(EVENT_DAY), m.date),
                     (rec.fact(START_TIME), m.time))
        else:
            pairs = ((rec.fact(DEADLINE), m.date),)
        return all(not a or not b or a == b for a, b in pairs)

    def _change_covers(self, rec, m, ev) -> bool:
        """Does the message state a change for EVERY fact that differs? A
        new time alone never moves an item to another day."""
        if rec.kind != 'event':
            return bool(m.date and rec.day() and m.date != rec.day()
                        and _DEADLINE_CHANGE_RE.search(ev))
        day_diff = bool(m.date and rec.day() and m.date != rec.day())
        time_diff = bool(m.time and rec.fact(START_TIME)
                         and m.time != rec.fact(START_TIME))
        if not day_diff and not time_diff:
            return False
        if day_diff and not (_DATE_CHANGE_RE.search(ev) and (
                not m.previous_date or rec.day() == m.previous_date)):
            return False
        if time_diff and not day_diff and not _TIME_CHANGE_RE.search(ev):
            return False
        return True

    def _match(self, m: Mention, ev: str):
        if m.legacy_id and m.legacy_id in self._legacy:
            return self.records[self._legacy[m.legacy_id]]
        cands, ident = self._candidates(m, ev, allow_change=True)

        def agrees(score, rec):
            if score is STABLE:
                return True
            if not self._schedule_agrees(rec, m):
                return False
            # An untimed mention absorbs a timed item (or the reverse) only
            # when it names exactly the same thing: "Spring concert" never
            # absorbs "Spring concert dress rehearsal, 3pm".
            if rec.kind == 'event' and bool(rec.fact(START_TIME)) != bool(
                    m.time) and core_identity(rec.title, self.kids) != \
                    core_identity(m.title, self._kid_words(m)):
                return False
            return True
        agreeing = [(s, r) for s, r in cands if agrees(s, r)]
        if len(agreeing) > 1:
            # An exact kid match (blank = blank too) breaks a tie.
            exact = [(s, r) for s, r in agreeing
                     if kid_names(r.kid) == kid_names(m.kid)]
            if len(exact) == 1:
                return exact[0][1]
        if agreeing:
            return self._pick(agreeing)
        # A stated change may move an item off its old day or time.
        movers = [(s, r) for s, r in cands
                  if r.status == OPEN and self._change_covers(r, m, ev)]
        if movers:
            return self._pick(movers)
        return None

    @staticmethod
    def _pick(scored):
        stable = [r for s, r in scored if s is STABLE]
        if stable:
            return stable[0] if len(stable) == 1 else 'ambiguous'
        scored = sorted(scored, key=lambda p: -p[0])
        if len(scored) > 1 and scored[0][0] == scored[1][0]:
            return 'ambiguous'
        return scored[0][1]

    # ---- change
    def _update(self, rec, m, ev):
        before = len(rec.history)
        self._attach_keys(rec, m)
        if not m.kid and not rec.kid:
            pass
        elif m.kid and not rec.kid and 'kid' not in rec.parent_corrected:
            rec.kid = m.kid.strip()
        if m.text and m.text.strip() not in rec.detail:
            # Every mention's own words stay with the record ("per child"
            # may only arrive in a later reminder).
            rec.detail = f'{rec.detail} | {m.text.strip()}'.strip(' |')
        if m.kind == 'event':
            plan = ((EVENT_DAY, m.date, _DATE_CHANGE_RE),
                    (END_DAY, m.end_date if m.end_date != m.date else '',
                     _DATE_CHANGE_RE),
                    (START_TIME, m.time, _TIME_CHANGE_RE),
                    (PLACE, m.place, _PLACE_CHANGE_RE))
        else:
            plan = ((DEADLINE, m.date, _DEADLINE_CHANGE_RE),)
        for role, value, change_re in plan:
            if not value:
                continue                    # silence is never a change
            old = rec.fact(role)
            if not old:
                self._set(rec, role, value, m)
                self._note(rec, m, f'filled:{role}', '', value)
                continue
            if old == value:
                continue
            day_moved = role == START_TIME and any(
                h['change'] == 'changed:event_day' and h['message_id']
                == m.message_id for h in rec.history[before:])
            if not change_re.search(ev) and not day_moved:
                self._note(rec, m, f'refused:{role}', old, value,
                           'no stated change')
                continue
            if not _newer(m.sent_at, rec.facts[role].sent_at):
                self._note(rec, m, f'refused:{role}', old, value,
                           'not newer than the fact it would replace')
                continue
            if role in rec.parent_corrected:
                # Keep the parent's value, keep the school's value beside it,
                # and make the disagreement visible.
                self._note(rec, m, 'conflict_with_parent', old, value,
                           f'parent set {role}; parent value kept')
                rec.conflicts.append({
                    'role': role, 'parent_value': old, 'source_value': value,
                    'source_message_id': m.message_id,
                    'source_sent_at': m.sent_at})
                continue
            self._set(rec, role, value, m)
            self._note(rec, m, f'changed:{role}', old, value)
        moved_now = any(h['change'] == 'changed:event_day'
                        for h in rec.history[before:])
        if rec.kind == 'event':
            if _cancelled(ev) and not moved_now and not (
                    m.date and m.date != rec.day()):
                self._status(rec, m, CANCELLED)
            elif _POSTPONE_RE.search(ev) and not m.date:
                if _newer(m.sent_at, (rec.facts.get(EVENT_DAY)
                                      or Fact('', '')).sent_at):
                    old = rec.fact(EVENT_DAY)
                    rec.facts.pop(EVENT_DAY, None)
                    self._note(rec, m, 'postponed', old, '',
                               'new day not stated yet')
        if len(rec.history) == before:
            self._note(rec, m, 'supported', '', '')

    def _status(self, rec, m, status):
        if rec.status == status:
            return
        if rec.parent_done_at or rec.parent_hidden_at:
            self._note(rec, m, 'status_refused', rec.status, status,
                       'parent action wins')
            return
        since = rec.status_at if rec.status != OPEN else rec.history[0]['at']
        if not _newer(m.sent_at, since) and not (
                m.message_id and m.message_id == rec.history[0]['message_id']):
            self._note(rec, m, 'status_refused', rec.status, status,
                       'not proven newer than what it would replace')
            return
        old = rec.status
        rec.status, rec.status_message_id, rec.status_at = (
            status, m.message_id, m.sent_at)
        self._note(rec, m, f'status:{status}', old, status)

    # ---- confirmations
    def _settle(self, m: Mention, ev: str):
        """Close a task only on a narrow, positive, unconditional receipt.

        Default: stays open. A receipt closes exactly one open task when
        every one of these holds, and otherwise closes nothing and is
        logged (never a to-do of its own):
          * one positive receipt form, of one ask type, in its words, and
            nothing anywhere that says not settled (still due, outstanding,
            owed, $0, declined, refunded, pending, waitlist, a negation, a
            question mark);
          * the same ask type as the task (a registration receipt never
            settles "Register and pay");
          * the same item: the receipt title names exactly the task's
            identity words, no more and no fewer, and the same people;
          * the same kid, from its own words (a machine kid tag is not
            evidence) or a parent;
          * the same occurrence: when the task has a day, the receipt's own
            words state that day, or it shares a stable id (thread, booking
            number) with the task;
          * the same amount when either states one;
          * newer than the ask.
        Returns None when the message is not receipt-shaped at all."""
        if m.kind == 'event':
            return None
        # Only the receipt's own words count: a quoted reply or a forwarded
        # message inside it is never the receipt.
        ev = plain(f'{m.title} {receipt_body(m.text)}')
        title = plain(m.title)
        forms = {t for t, pat in _RECEIPT_FORMS if pat.search(ev)}
        # A registered kid's own spot: "Theo's spot is confirmed".
        kids_lower = {plain(k) for k in self.kids}
        if any(x.group(1) in kids_lower for x in _KID_SPOT_RE.finditer(ev)):
            forms.add(TASK_SIGNUP)
        no_action = bool(_NO_ACTION_RE.search(ev))
        if not forms and not no_action:
            return None
        if _ASK_OPENING_RE.match(title) and not (
                any(pat.search(title) for _, pat in _RECEIPT_FORMS)
                or _NO_ACTION_RE.search(title)):
            return None                    # an ask that mentions a receipt

        def refuse(why, keep=False):
            # Logged. A message refused for unsettled or conditional wording
            # goes on as an ordinary mention, so a real to-do with receipt
            # words in it ("registration complete, payment pending") is
            # kept. A clean receipt that matches no task is not a to-do.
            self.unresolved.append({'title': m.title, 'message_id':
                                    m.message_id, 'why': why})
            return None if keep else ''
        rest = _NO_ACTION_RE.sub(' ', ev)   # "No action needed" is the form
        if '?' in ev or _UNSETTLED_RE.search(rest) or \
                _RECEIPT_DENY_RE.search(rest):
            return refuse('receipt_not_unconditional', keep=True)
        if no_action and _CONDITIONAL_RE.search(rest):
            return refuse('no_action_conditional', keep=True)
        if no_action and forms or len(forms) > 1:
            return refuse('receipt_ambiguous_type', keep=True)
        status = NO_ACTION if no_action else DONE
        rtype = next(iter(forms)) if forms else ''
        conf_words = f'{m.title} {receipt_body(m.text)}'
        title_ident = identity_words(m.title, self._kid_words(m))
        # Every item word in the receipt's own receipt sentences must belong
        # to the task: "Payment received for spring soccer fee" names
        # "spring", so it is not the receipt for "Pay soccer fee".
        def item_words(sentence):
            for _, pat in _RECEIPT_FORMS:
                sentence = pat.sub(' ', sentence)
            sentence = _AMOUNT_RE.sub(' ', sentence)   # money is checked apart
            return identity_words(_NO_ACTION_RE.sub(' ', sentence),
                                  self._kid_words(m))
        sentences = (_SENTENCE_SPLIT_RE.split(plain(m.title))
                     + _SENTENCE_SPLIT_RE.split(plain(receipt_body(m.text))))
        sentence_ident = frozenset().union(*[
            item_words(sentence) for sentence in sentences
            if any(pat.search(sentence) for _, pat in _RECEIPT_FORMS)
            or _NO_ACTION_RE.search(sentence)] or [frozenset()])
        conf_people = persons_in(conf_words, self.kids)
        conf_amounts = amounts_of(conf_words) | (
            frozenset([m.amount]) if m.amount else frozenset())
        # The occurrence the RECEIPT names: its own words minus any separate
        # ask sentence ("Please upload the form by Oct 30" is the ask's day,
        # not the receipt's).
        receipt_words = ' . '.join(
            x for x in sentences
            if x and not _ASK_OPENING_RE.match(re.sub(r'^please\s+', '', x)))
        conf_days = stated_days(receipt_words, m.sent_at)
        # Session / week / slot numbers from the receipt's own words; a
        # clock time only from a receipt sentence itself ("Doors open at
        # 5 pm" elsewhere is not the occurrence).
        form_sentences = ' . '.join(
            x for x in sentences
            if x and any(pat.search(x) for _, pat in _RECEIPT_FORMS))
        conf_slots = frozenset(
            k for k in occurrence_markers(receipt_words)
            if not k.startswith('time:')) | frozenset(
            k for k in occurrence_markers(form_sentences)
            if k.startswith('time:'))
        named = (kid_names(m.kid) if m.kid_source == 'parent'
                 else frozenset()) | kids_named_in(conf_words, self.kids)
        self._link_tasks()

        def task_kids(r):
            return kids_named_in(r.title, self.kids) or kid_names(r.kid)

        def fits(r):
            if r.kind != 'task' or r.status != OPEN or r.parent_done_at \
                    or r.parent_hidden_at:
                return False
            if rtype and r.ask_type != rtype:
                return False
            if not r.identity or r.identity != title_ident:
                return False
            if not sentence_ident <= r.identity:
                return False
            if (r.persons - task_kids(r)) != (conf_people - named):
                return False
            if task_kids(r) != named:
                return False
            if r.reference and m.reference and r.reference != m.reference:
                return False
            stable = bool((m.reference and m.reference == r.reference)
                          or (m.thread_id and f'thread:{m.thread_id}'
                              in r.source_keys))
            # The occurrence is an EVENT day: the linked event's day, or a
            # day the task's own words name. A deadline is never the
            # occurrence (the Oct 20 sign-up deadline is not the Oct 20
            # class).
            days = ({self._linked_day(r)} - {''}) | task_event_days(
                f'{r.title} {r.for_title} {r.detail}', r.history[0]['at'])
            if conf_days and not conf_days <= days:
                return False               # any other stated day refuses
            if days and not stable and not (days & conf_days):
                return False
            # A receipt that names an occurrence (a day, a session, a slot,
            # a time) closes only a task that names the SAME occurrence:
            # "Thanks for signing up for the Oct 27 snack day" never closes
            # a snack-day sign-up whose day is not known to be Oct 27.
            if conf_days and not (days & conf_days):
                return False
            task_slots = occurrence_markers(f'{r.title} {r.for_title}')
            if conf_slots != task_slots:
                return False
            if (r.amounts or conf_amounts) and not (r.amounts & conf_amounts):
                return False
            if r.ask_type == TASK_PAYMENT:
                # A payment closes only on a positive paid amount equal to
                # the ask. Zero, partial or no amount never closes it.
                if not _paid_in_full(r, conf_words, conf_amounts):
                    return False
            return True
        # A separate ask in the same row ("Bring shin guards to the first
        # practice Oct 25", "Please upload the medical form by Oct 30") is
        # its own to-do, whatever the receipt part does.
        asks = [x.strip() for x in _SENTENCE_SPLIT_RE.split(
                    f'{m.title}. {receipt_body(m.text)}')
                if x.strip() and _ASK_OPENING_RE.match(
                    re.sub(r'^please\s+', '', plain(x)))]
        hits = [r for r in self.records.values() if fits(r)]
        if len(hits) != 1:
            refuse('receipt_matches_several' if hits
                   else 'receipt_matches_nothing')
            title_is_ask = (len(asks) == 1
                            and plain(asks[0]).rstrip('.') == plain(m.title)
                            .rstrip('.'))
            return self._keep_asks(m, asks, title_is_ask)
        rec = hits[0]
        title_is_ask = (len(asks) == 1
                        and plain(asks[0]).rstrip('.') == plain(m.title)
                        .rstrip('.'))
        if not _newer(m.sent_at, rec.history[0]['at']):
            self._note(rec, m, 'status_refused', rec.status, status,
                       'confirmation not newer than the ask')
            self.unresolved.append({'title': m.title, 'message_id':
                                    m.message_id,
                                    'why': 'receipt_not_newer_than_ask'})
            self._keep_asks(m, asks, title_is_ask)
            return rec.item_id
        if title_is_ask:
            # The stored row IS the ask: its taps belong to the ask.
            closer = Mention(kind=m.kind, title=m.title,
                             message_id=m.message_id, thread_id=m.thread_id,
                             sent_at=m.sent_at, batch=m.batch)
            self._attach_keys(rec, closer)
        else:
            # The row stands for the receipt, i.e. the task it closed.
            self._attach_keys(rec, m)
        self._status(rec, m, status)
        self._keep_asks(m, asks, title_is_ask)
        return rec.item_id

    def _keep_asks(self, m, asks, title_is_ask=False) -> str:
        """Each separate ask in a receipt row becomes (or supports) a to-do
        of its own, in the ask's own words; the receipt part is not one."""
        out = ''
        for sentence in asks:
            ask = Mention(kind='task', title=sentence, message_id=m.message_id,
                          thread_id=m.thread_id, sent_at=m.sent_at,
                          date=_day(next(iter(sorted(stated_days(
                              sentence, m.sent_at))), '')),
                          kid=m.kid, kid_source=m.kid_source, batch=m.batch)
            self._prep(ask)
            target = self._match(ask, _evidence(ask))
            if target in (None, 'ambiguous'):
                out = self._create(ask)
            else:
                self._update(target, ask, _evidence(ask))
                out = target.item_id
            # A tap never fans out: each stored id belongs to one record
            # (_legacy.setdefault). The receipt row's taps follow an ask
            # only when the row's own title IS that one ask; then they land
            # there even if the ask has other stored rows of its own.
            target_rec = self.records[out]
            if m.legacy_id and title_is_ask:
                self._attach_keys(target_rec,
                                  Mention(kind='task', title='',
                                          legacy_id=m.legacy_id))
        return out

    # ---- parent
    def parent(self, a: ParentAction):
        """Apply a parent's tap to the ONE record its row stands for; a tap
        never fans out. A tap on a row no record holds is reported, never
        dropped."""
        item_id = a.item_id or self.resolve_legacy(a.legacy_id)
        recs = [self.records[item_id]] if item_id in self.records else []
        if not recs:
            self.unattached_actions.append({
                'action': a.action, 'legacy_id': a.legacy_id,
                'item_id': a.item_id, 'at': a.at})
            return
        for rec in recs:
            self._parent_one(rec, a)

    def _parent_one(self, rec, a: ParentAction):
        entry = {'at': a.at, 'message_id': '', 'change': f'parent:{a.action}',
                 'old': '', 'new': a.value, 'note': a.role}
        if a.action == 'done':
            rec.parent_stack.append({'action': 'done',
                                     'prev': rec.parent_done_at})
            rec.parent_done_at = a.at or 'unknown'
        elif a.action == 'hide':
            rec.parent_stack.append({'action': 'hide',
                                     'prev': rec.parent_hidden_at})
            rec.parent_hidden_at = a.at or 'unknown'
        elif a.action == 'undo':
            self._undo(rec, entry)
        elif a.action == 'correct' and a.role:
            undo = {'action': 'correct', 'role': a.role, 'at': a.at,
                    'had': a.role in rec.parent_corrected,
                    'prev_corrected': rec.parent_corrected.get(a.role)}
            if a.role == 'kid':
                entry['old'] = undo['prev'] = rec.kid
                rec.kid = a.value
            elif a.role in ROLES:
                current = rec.facts.get(a.role)
                entry['old'] = rec.fact(a.role)
                undo['prev'] = current
                if (current and current.message_id != 'parent'
                        and current.value != a.value
                        and _newer(current.sent_at, a.at)):
                    # A school update the parent may not have seen.
                    rec.conflicts.append({
                        'role': a.role, 'parent_value': a.value,
                        'source_value': current.value,
                        'source_message_id': current.message_id,
                        'source_sent_at': current.sent_at,
                        'note': 'parent time unknown or older'})
                rec.facts[a.role] = Fact(value=a.value, role=a.role,
                                         message_id='parent', sent_at=a.at)
            rec.parent_corrected[a.role] = a.value
            rec.parent_stack.append(undo)
        rec.history.append(entry)

    @staticmethod
    def _undo(rec, entry):
        """Undo the parent's last action on this item, whatever it was: a
        Done, a Hide or a correction (the corrected value goes back)."""
        if not rec.parent_stack:
            rec.parent_done_at = ''
            rec.parent_hidden_at = ''
            return
        last = rec.parent_stack.pop()
        entry['note'] = last['action']
        if last['action'] == 'done':
            rec.parent_done_at = last['prev']
        elif last['action'] == 'hide':
            rec.parent_hidden_at = last['prev']
        else:
            role = last['role']
            # A school update that arrived after the fix (kept as a
            # conflict) is the newest stated value: Undo restores THAT,
            # never the stale value from before the fix.
            newer = [c for c in rec.conflicts if c['role'] == role
                     and _newer(c['source_sent_at'], last.get('at'))]
            if role != 'kid' and newer:
                c = max(newer, key=lambda c: _time_key(c['source_sent_at']))
                rec.facts[role] = Fact(value=c['source_value'], role=role,
                                       message_id=c['source_message_id'],
                                       sent_at=c['source_sent_at'])
                # The conflict stays on the record (it is history): a
                # second Undo of an earlier fix must find it again.
                c['resolved_by_undo'] = True
            elif role == 'kid':
                rec.kid = last['prev']
            elif last['prev'] is None:
                rec.facts.pop(role, None)
            else:
                rec.facts[role] = last['prev']
            if last['had']:
                rec.parent_corrected[role] = last['prev_corrected']
            else:
                rec.parent_corrected.pop(role, None)

    def _linked_day(self, rec) -> str:
        linked = self.records.get(rec.for_item_id) if rec.for_item_id else None
        return linked.day() if linked is not None else ''

    def _linked_last_day(self, rec) -> str:
        linked = self.records.get(rec.for_item_id) if rec.for_item_id else None
        if linked is None:
            return ''
        return linked.fact(END_DAY) or linked.fact(EVENT_DAY)

    # ---- event / task link
    def _link_tasks(self):
        events = [r for r in self.records.values() if r.kind == 'event']
        for rec in self.records.values():
            if rec.kind != 'task' or rec.for_item_id:
                continue
            want = identity_words(rec.for_title, self.kids) if rec.for_title \
                else rec.identity
            hits = [e for e in events
                    if identities_match(e.identity, want)
                    and _kids_compatible(e.kid, rec.kid)
                    and (not rec.day() or not e.day() or rec.day() <= e.day())]
            if len(hits) == 1:
                rec.for_item_id = hits[0].item_id

    # ---- reading
    def why_closed(self, rec, today_iso: str) -> str:
        """'' when the item belongs in today's active letter, else why not."""
        if rec.parent_hidden_at:
            return 'parent_hid'
        if rec.parent_done_at:
            return 'parent_done'
        if rec.status != OPEN:
            return rec.status
        if rec.kind == 'event':
            last = rec.fact(END_DAY) or rec.fact(EVENT_DAY)
            if last and last < today_iso:
                return 'expired'
        else:
            # A due date alone never proves an obligation ended: an unpaid
            # invoice is overdue, not gone. Only an RSVP or a sign-up for
            # an event that is itself over has expired.
            last = self._linked_last_day(rec)
            if (rec.ask_type in (TASK_RSVP, TASK_SIGNUP) and last
                    and last < today_iso):
                return 'expired'
        return ''

    def active(self, today_iso: str):
        return [r for r in self.records.values()
                if not self.why_closed(r, today_iso)]

    def snapshot(self) -> list:
        return [r.to_dict() for r in sorted(self.records.values(),
                                            key=lambda r: r.item_id)]


def build(user_id, mentions, parent_actions=(), kids=()) -> ItemState:
    return ItemState(user_id, kids=kids).apply(list(mentions),
                                               list(parent_actions))
