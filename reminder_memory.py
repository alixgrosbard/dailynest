"""A to-do she was asked about again, and a to-do she already did.

Founder 2026-10-01: "Can we make memory work like an agent? Person gets a
reminder email to sign up for x or a reminder to RSVP... we have the context
and memory." Then: "Both. Tested for me."

Two jobs over the family's OPEN to-dos (action_items), run right after
carry-forward and before the finalizer, so every floor and fold still
applies to what this adds:

ASKED AGAIN. A newer email that re-asks about an open to-do from an earlier
email ("Reminder: RSVP for Aiden's party", "Last chance to sign up for ...")
tags that to-do in the letter -- "Asked again Oct 1 (first asked Sep 20)" --
and moves it to the top of the To do list. It never adds a second copy. If
the writer left the to-do out and it is still fresh, the stored row comes
back with the tag: a school asking twice is the strongest sign it matters.
The ask-again words and the to-do's own words must sit in the subject or in
one sentence; a newsletter that mentions chess in one paragraph and says
"reminder" about picture day in another is not a chess reminder.

ALREADY DONE. Proof she did it: a confirmation email (from the confirmation
search, never the day's ordinary mail) whose confirming sentence is in the
past tense, carries no ask ("please", "must", "by Friday"), is the same kind
of ask (an RSVP receipt never settles a payment), and names the same thing;
or her own reply in the to-do's own Gmail thread, sent to the person who
asked, with a plain answer and no hedge ("I'll check with Mark") and no
question back. The to-do leaves this letter and shows under "Already done"
with an undo link.

NOTHING IS WRITTEN UNTIL A LETTER SHIPS IT. Building a letter never marks a
to-do done -- builds fail, get killed by a restart, get parked and thrown
away. The "Already done" rows carry their ids into the delivered HTML, and
the NEXT build reads the last DELIVERED letter and closes exactly those
to-dos (`settle_shipped`). Her undo (`/reminder-memory/undo/<id>`) reopens
the to-do and marks it so this never closes it again.

Only asks a confirmation or a reply can settle are ever closed: RSVP,
reply, register, sign up, enroll, book, reserve, submit, complete a form,
pay. "Bring", "wear", "return", "buy" are never closed by mail. A to-do for
one kid is never settled by an email that names a different kid and not
this one. Removing the row from the letter takes the stored row's own id or
the same words for the same kid, nothing looser: "Register Jack for fall
soccer" never takes "Register for fall soccer travel team tryouts" with it.

REMINDER_MEMORY_ENABLED (unset = ON since 2026-10-10, Alix: "yes"; Render's
env list is full, so the default lives here; 0 = off) + the founder
allowlist below; REMINDER_MEMORY_ACCOUNTS may only narrow. Close mode
(REMINDER_MEMORY_AUTO_CLOSE) stays default OFF. OFF = byte-identical (the hook
returns before anything here runs). Gmail is read only on live builds.
This is the first code that reads her Sent folder: disclose it on the
privacy page before widening beyond the founder.
SUNSET: widen after two clean founder weeks graded off delivered HTML with
no to-do wrongly closed; delete the flag when it is the default.
"""
import json
import math
import os
import re
from datetime import date, datetime, timedelta, timezone
from email.utils import getaddresses, parsedate_to_datetime

REMINDER_MEMORY_ALLOWLIST = frozenset({'alixgrosbard@gmail.com'})

# Gmail budget per letter: a handful of reads, never a crawl.
MAX_SOURCE_LOOKUPS = 25
MAX_SENT = 30
MAX_CONFIRMATIONS = 15
LOOKBACK_DAYS = 4
TIMEOUT_SECONDS = 8
BUDGET_SECONDS = 45
# An undated to-do older than this is not brought back by a reminder,
# the same freshness the Remember block uses (UNDATED_TODO_FRESH_DAYS).
RESTORE_FRESH_DAYS = 14

_APP_STATE_PREFIX = 'reminder_memory:done:'
DONE_ID_ATTR = 'data-dn-done-id'

# The asks a confirmation or a reply can settle.
_CLOSABLE_RE = re.compile(
    r"\b(?:rsvp|r\.s\.v\.p|reply|respond|register|registration|sign[\s-]?up|"
    r"signup|enrol+|book|reserve|submit|complete|fill\s+out|pay|payment|"
    r"confirm\s+(?:attendance|your|whether|if))\b", re.IGNORECASE)
# The asks only a REPLY in the thread can settle (a reply cannot pay).
_REPLY_CLOSABLE_RE = re.compile(
    r"\b(?:rsvp|r\.s\.v\.p|reply|respond|let\s+\w+\s+know|confirm|"
    r"sign[\s-]?up|signup|count)\b", re.IGNORECASE)
# Never closed by mail, whatever else the title says.
_NEVER_CLOSE_RE = re.compile(
    r"\b(?:bring|wear|pack|return|buy|purchase|pick\s+up|drop\s+off|"
    r"practice|read|send\s+in)\b", re.IGNORECASE)

_ASK_AGAIN_RE = re.compile(
    r"\b(?:reminder|remind(?:ing)?\s+(?:you|everyone|families|parents)|"
    r"don'?t\s+forget|do\s+not\s+forget|last\s+chance|final\s+(?:call|"
    r"reminder|notice|days?)|deadline\s+(?:is|approaching|extended)|"
    r"due\s+(?:today|tomorrow|by|this|on)|closes?\s+(?:today|tomorrow|soon|"
    r"on|this)|still\s+(?:need|time|open|accepting|missing)|"
    r"(?:have\s+not|haven'?t)\s+(?:yet\s+)?(?:rsvp|signed|registered|"
    r"responded|replied|submitted|completed|heard)|please\s+(?:rsvp|"
    r"respond|reply|sign\s+up|register|complete|submit|let\s+us\s+know)|"
    r"spots?\s+(?:left|remaining)|filling\s+up|only\s+\d+\s+(?:spots?|"
    r"days?)\s+left|not\s+too\s+late)\b",
    re.IGNORECASE)

# Past tense, nothing in between: something already happened.
_CONFIRM_RE = re.compile(
    r"\b(?:(?:rsvp|registration|sign[\s-]?up|signup|enrol+ment|reservation|"
    r"booking|submission|payment|form)\s+(?:has\s+been|is|was)\s+"
    r"(?:confirmed|received|submitted|processed|successful)|"
    r"(?:rsvp|registration|enrol+ment|reservation|booking|payment)\s+"
    r"confirm(?:ation|ed)|"
    r"(?:payment|rsvp|registration|submission|form|enrol+ment)\s+"
    r"(?:received|confirmed)\b(?!\s+(?:by|before|no\s+later))|"
    r"you(?:'ve|\s+have)\s+(?:successfully\s+)?(?:replied|rsvp'?d|"
    r"registered|signed\s+up|enrolled|submitted)|"
    r"you\s+(?:successfully\s+)?(?:registered|signed\s+up|enrolled)\s+"
    r"(?:for|in)|"
    r"you\s+replied\s+(?:yes|no|maybe)|"
    r"thanks?(?:\s+you)?\s+for\s+(?:your\s+)?(?:rsvp|responding|replying|"
    r"signing\s+up|registering|registration|submission|payment|enrolling)|"
    r"you(?:'re|\s+are)\s+(?:all\s+set|confirmed)|"
    r"(?:successfully|is\s+now)\s+(?:registered|enrolled|submitted|"
    r"signed\s+up)|"
    r"(?:have|has)\s+reserved\s+(?:your|the)\s+spot|"
    r"receipt\s+for\s+your\s+payment|payment\s+receipt|"
    r"your\s+response\s+has\s+been\s+recorded|"
    r"thanks?(?:\s+you)?\s+for\s+filling\s+out)\b",
    re.IGNORECASE)
# A sentence that is a question, a condition or an instruction is not a
# receipt, whatever past-tense words it carries ("Have you responded?",
# "If you registered, you are all set", "Make sure you are registered").
_NOT_A_RECEIPT_RE = re.compile(
    r"\?|\b(?:if|once|after|when|unless|whether|make\s+sure|ensure|"
    r"have\s+you|did\s+you|has\s+your|yet|whose|everyone\s+who|"
    r"families\s+who|those\s+who|anyone\s+who|parents\s+who|too)\b",
    re.IGNORECASE)
# A group thank-you or a nudge to the rest of the class is not HER receipt.
_GROUP_BLAST_RE = re.compile(
    r"\b(?:anyone\s+(?:still|who|that)|still\s+to\s+(?:respond|reply|rsvp|"
    r"sign)|(?:have\s+not|haven'?t)\s+heard|for\s+(?:those|anyone)\s+"
    r"(?:still|who)|everyone|all\s+of\s+you|so\s+far)\b", re.IGNORECASE)
_FORWARDED_RE = re.compile(
    r"^\s*(?:fwd?|fw)\s*:|forwarded\s+message|begin\s+forwarded",
    re.IGNORECASE | re.MULTILINE)
# A different event than the one asked about ("information session",
# "tryouts"): a receipt for it settles nothing else.
_OTHER_EVENT_RE = re.compile(
    r"\b(?:info(?:rmation)?\s+session|tryouts?|open\s+house|orientation|"
    r"tour|preview|interest\s+meeting|waitlist|wait\s+list|webinar|"
    r"teams?\s+have\s+been\s+formed|picture\s+day|photos?|uniforms?|"
    r"clinic|tournament|meeting|volunteer\w*|snacks?|concession\w*|"
    r"carpool|fundraiser|order|kit|banquet|party)\b", re.IGNORECASE)
# A confirmation that is not one.
_NOT_DONE_RE = re.compile(
    r"\b(?:waitlist(?:ed)?|wait\s+list|pending|provisional|incomplete|"
    r"not\s+(?:yet\s+)?(?:confirmed|complete[d]?|registered|received)|"
    r"action\s+required|still\s+(?:need|requires?)|failed|declined|"
    r"unsuccessful|could\s+not|couldn'?t|expired|cancell?ed|"
    r"(?:will\s+be|being|under)\s+review(?:ed)?|not\s+guaranteed|"
    r"placed\s+on|deposit|installment|instalment|\d+\s+of\s+\d+|"
    r"(?:remaining|outstanding)\s+balance|balance\s+(?:of|due|remaining)|"
    r"outstanding|amount\s+due|next\s+payment|refund(?:ed)?|reversed|"
    r"voided|chargeback|held\s+for|hold\s+your\s+spot)\b",
    re.IGNORECASE)
# Ask wording: a sentence that still asks is not a receipt.
_ASKING_RE = re.compile(
    r"\b(?:please|must|need\s+to|needs\s+to|have\s+to|has\s+to|should|"
    r"by\s+(?:mon|tue|wed|thu|fri|sat|sun|today|tomorrow|tonight|the\s+\d|"
    r"\d|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)|deadline|"
    r"if\s+you\s+(?:have\s+not|haven'?t)|don'?t\s+forget|reminder)\b",
    re.IGNORECASE)

# Her reply has an answer in it, before any quoted text.
_ANSWER_RE = re.compile(
    r"\b(?:we'?ll\s+be\s+(?:there|at)|"
    r"(?:we|i)\s+will\s+be\s+there|count\s+(?:us|me)\s+in|"
    r"(?:will|can|would\s+love\s+to)\s+(?:attend|come|make\s+it|join)|"
    r"(?:we|i)(?:'re|\s+are|'ll|\s+will)\s+(?:be\s+)?attending|"
    r"sign\s+(?:us|me|him|her|them)\s+up|(?:we|i)'?d\s+love\s+to|"
    r"see\s+you\s+(?:there|then)|no,?\s+thank(?:s|\s+you)|"
    r"can'?t\s+(?:make\s+it|come|attend|join)|"
    r"(?:won'?t|will\s+not)\s+be\s+(?:able|there|attending)|"
    r"unable\s+to\s+(?:attend|make|come|join)|regrets|(?:will|must)\s+"
    r"decline)\b", re.IGNORECASE)
# A reply that has not decided yet.
_HEDGE_RE = re.compile(
    r"\b(?:check|get\s+back|let\s+you\s+know|not\s+sure|unsure|maybe|"
    r"might|possibly|probably|think|tbd|will\s+confirm|confirm\s+later|"
    r"ask(?:ing)?|see\s+if|figur\w*|hop(?:e|ing|efully)|tentativ\w*|"
    r"decid\w*|depend\w*|if|touch\s+base|talk\s+to|waiting|pending|"
    r"will\s+rsvp|need\s+to|have\s+to\s+(?:check|ask))\b",
    re.IGNORECASE)
_QUOTE_START_RE = re.compile(
    r"(?:\bOn\s.{0,120}?\bwrote:|-{2,}\s*Original Message|\bFrom:\s|"
    r"^\s*>)", re.IGNORECASE | re.MULTILINE)
_SENTENCE_RE = re.compile(r'(?<=[.!?])\s+|\n+')

# Ask verbs and filler that say nothing about WHICH thing.
_ASK_WORDS = frozenset({
    'rsvp', 'reply', 'respond', 'register', 'registration', 'sign', 'signup',
    'enroll', 'enrol', 'book', 'reserve', 'submit', 'complete', 'fill', 'pay',
    'payment', 'confirm', 'attendance', 'form', 'forms', 'online', 'link',
    'please', 'reminder', 'deadline', 'today', 'tomorrow',
})

_ASK_FAMILIES = (
    ('answer', re.compile(r"\b(?:rsvp|r\.s\.v\.p|reply|replied|respond|"
                          r"responded|responding|confirm|let\s+\w+\s+know|"
                          r"attending)\b", re.IGNORECASE)),
    ('enroll', re.compile(r"\b(?:register|registered|registering|"
                          r"registration|sign(?:ed|ing)?[\s-]?ups?|signups?|"
                          r"enrol+(?:ed|ing|ment)?)\b", re.IGNORECASE)),
    ('pay', re.compile(r"\b(?:pay|paid|payment|fee|deposit|tuition)\b",
                       re.IGNORECASE)),
    ('form', re.compile(r"\b(?:submit|submitted|submission|fill\s+out|"
                        r"form|permission|waiver)\b", re.IGNORECASE)),
    ('book', re.compile(r"\b(?:book|booked|booking|reserve|reserved|"
                        r"reservation|schedule)\b", re.IGNORECASE)),
    ('bring', re.compile(r"\b(?:bring|wear|pack|return|buy|purchase|"
                         r"send\s+in|pick\s+up|drop\s+off)\b",
                         re.IGNORECASE)),
)


def _truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def enabled_for(email):
    """Flag on (unset = ON) AND on the founder list; the env list can only
    narrow."""
    switch = os.environ.get('REMINDER_MEMORY_ENABLED')
    if switch is not None and str(switch).strip() and not _truthy(switch):
        return False
    addr = (email or '').strip().lower()
    if not addr or addr not in REMINDER_MEMORY_ALLOWLIST:
        return False
    raw = (os.environ.get('REMINDER_MEMORY_ACCOUNTS') or '').strip()
    if raw:
        narrowed = {a.strip().lower() for a in raw.split(',') if a.strip()}
        return addr in narrowed
    return True


def is_closable(task):
    task = str(task or '')
    return bool(_CLOSABLE_RE.search(task)) and not _NEVER_CLOSE_RE.search(task)


def ask_kind(text):
    """What KIND of thing a to-do (or an email) is about: answering,
    signing up, paying... "RSVP to the party" and "Buy a gift for the
    party" share a topic and are different to-dos."""
    return frozenset(name for name, rx in _ASK_FAMILIES
                     if rx.search(str(text or '')))


def _roster(children):
    return {str((c or {}).get('name') or '').strip().lower().split(' ')[0]
            for c in (children or []) if isinstance(c, dict)} - {''}


def _words(text):
    out = set()
    for word in re.findall(r"[a-z0-9']+", str(text or '').lower()):
        word = word.strip("'")
        if word.endswith("'s"):
            word = word[:-2]
        if word:
            out.add(word)
    return out


def todo_kids(todo, children=None):
    """The registered kids this to-do is about, from its label and words."""
    roster = _roster(children)
    label = str(todo.get('child_name') or todo.get('child') or '')
    named = {part.strip().lower().split(' ')[0]
             for part in re.split(r'[,&/+]|\band\b', label) if part.strip()}
    return ((named | _words(todo.get('task'))) & roster)


def kid_conflict(todo, text, children=None):
    """True when the text names another registered kid and not this
    to-do's kid: Jack's picnic RSVP never settles Lucie's."""
    mine = todo_kids(todo, children)
    if not mine:
        return False
    named = _words(text) & _roster(children)
    return bool(named) and not (named & mine)


def kid_unproven(todo, text, children=None):
    """When a sibling has the same to-do open, proof that CLOSES one of
    them has to name the kid: "Thanks for your RSVP to the class picnic"
    could be either child's. (`plan` sets `_sibling_twin`.)"""
    if not todo.get('_sibling_twin'):
        return False
    mine = todo_kids(todo, children)
    return bool(mine) and not (_words(text) & mine)


_SEASONS = frozenset({'fall', 'spring', 'summer', 'winter', 'autumn'})


def topic_tokens(task, child='', children=None):
    """The to-do's own words that say WHICH thing it is. A season is kept
    (the shared filter drops it): fall soccer is not winter soccer."""
    from source_link_repair import distinctive_tokens
    kids = _roster(children) | set(distinctive_tokens(str(child or '')))
    out = [w for w in _words(task) if w in _SEASONS]
    for token in distinctive_tokens(task):
        if token in kids or token in _ASK_WORDS or token in out:
            continue
        out.append(token)
    return out


def _haystack(text):
    words = [w[:-2] if w.endswith("'s") else w
             for w in re.findall(r"[a-z0-9']+", str(text or '').lower())]
    return ' %s ' % ' '.join(w.strip("'") for w in words)


def mentions_text(task, text, child='', children=None, every=False):
    """Does `text` name the same thing as the to-do? At least two of its
    own words; all of them when it has three or fewer, 70% otherwise.
    `every`: all of them, always. Closing a to-do takes every word, so a
    receipt for the soccer registration never settles the soccer
    tournament fee."""
    tokens = topic_tokens(task, child, children)
    if len(tokens) < 2:
        return False
    hay = _haystack(text)
    found = [t for t in tokens if (' %s ' % t) in hay]
    if every:
        return len(found) == len(tokens)
    need = len(tokens) if len(tokens) <= 3 else math.ceil(0.7 * len(tokens))
    return len(found) >= max(2, need)


def mentions(task, email, child='', children=None):
    em = email or {}
    return mentions_text(task, '%s %s %s' % (
        em.get('subject') or '', em.get('sender') or em.get('from') or '',
        em.get('body') or em.get('snippet') or ''), child, children)


def _sentences(email, limit=3000):
    em = email or {}
    subject = str(em.get('subject') or '').strip()
    body = str(em.get('body') or em.get('snippet') or '')[:limit]
    return subject, [s.strip() for s in _SENTENCE_RE.split(body) if s.strip()]


def _email_id(email):
    em = email or {}
    return str(em.get('gmail_id') or em.get('id') or em.get('message_id')
               or '').strip()


def email_day(email):
    """The day an email arrived, as an ISO date, or ''."""
    em = email or {}
    for key in ('received_at', 'internalDate', 'internal_date'):
        raw = str(em.get(key) or '').strip()
        if raw.isdigit():
            try:
                return datetime.fromtimestamp(
                    int(raw) / 1000, tz=timezone.utc).date().isoformat()
            except (OverflowError, ValueError, OSError):
                pass
    for key in ('source_timestamp', 'date'):
        raw = str(em.get(key) or '').strip()
        if not raw:
            continue
        if re.match(r'^\d{4}-\d{2}-\d{2}', raw):
            return raw[:10]
        try:
            return parsedate_to_datetime(raw).date().isoformat()
        except (TypeError, ValueError, IndexError):
            continue
    return ''


def _day(value):
    raw = str(value or '').strip()
    return raw[:10] if re.match(r'^\d{4}-\d{2}-\d{2}', raw) else ''


def _label(day_iso):
    try:
        return datetime.strptime(day_iso, '%Y-%m-%d').strftime('%b %-d')
    except (TypeError, ValueError):
        return ''


def _addresses(value):
    return {addr.lower() for _name, addr in getaddresses([str(value or '')])
            if '@' in addr}


def _reply_text(snippet):
    text = str(snippet or '')
    cut = _QUOTE_START_RE.search(text)
    return text[:cut.start()] if cut else text


# The ask itself has to be in the reminding sentence ("sign-ups close
# Friday"), and a closed or started thing is not being asked about.
_ASK_VERB_RE = re.compile(
    r"\b(?:rsvp|r\.s\.v\.p|reply|respond|register|registration|"
    r"sign[\s-]?ups?|signup|enrol+|book|reserve|submit|complete|fill\s+out|"
    r"pay|payment|return|let\s+us\s+know|confirm)\b", re.IGNORECASE)
_NOT_ASKING_RE = re.compile(
    r"\b(?:(?:is|are|now)\s+(?:closed|full)|sold\s+out|no\s+longer|"
    r"0\s+spots?|starts?|begins?|began|started|cancell?ed|waitlist|"
    r"thank\s+you\s+(?:to|for)|recap|results?)\b", re.IGNORECASE)


def find_asked_again(todo, emails, children=None, asked_day='',
                     asked_ms=0):
    """The emails, newer than the ask, that re-ask about this to-do: the
    ask-again words, an ask verb and the to-do's words together in the
    subject or in one sentence."""
    task = str(todo.get('task') or '')
    child = str(todo.get('child_name') or todo.get('child') or '')
    source = str(todo.get('source_email_id') or '').strip()
    asked = asked_day or _day(todo.get('created_at'))
    hits = []
    for email in emails or []:
        gid = _email_id(email)
        if not gid or gid == source:
            continue
        day = email_day(email)
        if not _after(email, day, asked, asked_ms, strict_day=True):
            continue
        subject, sentences = _sentences(email)
        if _CONFIRM_RE.search(subject):
            continue
        places = [subject] + sentences
        wanted = ask_kind(task) - {'bring'}
        if not any(_ASK_AGAIN_RE.search(place)
                   and _ASK_VERB_RE.search(place)
                   and (not wanted or wanted & ask_kind(place))
                   and not (_words(place) & _SEASONS
                            - (_words(task) & _SEASONS))
                   and not _NOT_ASKING_RE.search(place)
                   and mentions_text(task, place, child, children)
                   and not kid_conflict(todo, place, children)
                   for place in places):
            continue
        hits.append({'gmail_id': gid, 'subject': subject, 'day': day})
    return sorted(hits, key=lambda h: h['day'])


def _ms(email):
    raw = str((email or {}).get('internalDate') or (email or {}).get(
        'received_at') or '').strip()
    return int(raw) if raw.isdigit() else 0


def _after(email, day, asked_day, asked_ms, strict_day=False):
    """Newer than the ask: by the clock when both sides have one, else by
    the day (a same-day email only counts when we can see the clock)."""
    ms = _ms(email)
    if asked_ms and ms:
        return ms > asked_ms
    if not asked_day:
        return True
    if not day:
        return False
    return day > asked_day if (strict_day or not asked_ms) else day >= asked_day


def _confirming_sentence(todo, email, children=None):
    """The one sentence (the subject counts) that proves it was done. The
    whole email is refused when it is forwarded, written to a group, its
    subject asks or questions, or its opening says the thing is not
    settled (a waitlist, a balance due, a refund)."""
    task = str(todo.get('task') or '')
    child = str(todo.get('child_name') or todo.get('child') or '')
    subject, sentences = _sentences(email, limit=1500)
    body = str((email or {}).get('body') or (email or {}).get('snippet')
               or '')
    if ('?' in subject or _ASK_AGAIN_RE.search(subject)
            or _ASKING_RE.search(subject)
            or _FORWARDED_RE.search(subject + '\n' + body[:1500])
            or _GROUP_BLAST_RE.search(subject + '\n' + body[:1500])
            or _NOT_DONE_RE.search(subject + '\n' + body[:800])):
        return None
    wanted = ask_kind(task) - {'bring'}
    if not wanted:
        return None
    task_words = _words(task)
    kids = todo_kids(todo, children)
    if ('enroll' in wanted and not kids
            and len(_roster(children)) >= 2):
        return None  # one kid's receipt never settles a family sign-up
    needs_kid = bool(kids) and bool(wanted & {'enroll', 'pay', 'form'})
    for place in [subject] + sentences:
        if not _CONFIRM_RE.search(place):
            continue
        if (_NOT_A_RECEIPT_RE.search(place) or _ASKING_RE.search(place)
                or _ASK_AGAIN_RE.search(place)):
            continue
        scope = place if place == subject else subject + ' ' + place
        # Every kind of ask in the to-do, not just one of them.
        if not wanted <= ask_kind(scope):
            continue
        if any(not (_words(m.group(0)) <= task_words)
               for m in _OTHER_EVENT_RE.finditer(scope)):
            continue
        if not (_words(scope) & _SEASONS) <= (task_words & _SEASONS):
            continue
        # A receipt names its participant, often on its own line
        # ("Player: Jack"), so the kid may be anywhere in the opening.
        if needs_kid and not (_words(scope + ' ' + body[:1500]) & kids):
            continue
        if (mentions_text(task, scope, child, children, every=True)
                and not kid_conflict(todo, scope, children)
                and not kid_unproven(todo, scope, children)):
            return place
    return None


_REPLY_NOT_ANSWER_RE = re.compile(
    r"\b(?:got\s+it|got\s+the|received|thanks\s+for|thank\s+you\s+for|"
    r"interested|send\s+(?:me\s+)?(?:details|more|info)|more\s+info|"
    r"on\s+the|bring|drive|driving|carpool|volunteer|snacks?|juice)\b",
    re.IGNORECASE)


def find_done_proof(todo, confirmations, sent, children=None,
                    asked_day='', thread_id='', asker='', asked_ms=0):
    """Proof she already did this to-do, or None."""
    task = str(todo.get('task') or '')
    if not is_closable(task):
        return None
    source = str(todo.get('source_email_id') or '').strip()
    asked = asked_day or _day(todo.get('created_at'))
    for email in confirmations or []:
        gid = _email_id(email)
        if not gid or gid == source:
            continue
        day = email_day(email)
        if not _after(email, day, asked, asked_ms):
            continue
        sentence = _confirming_sentence(todo, email, children)
        if sentence:
            return {'how': 'confirmation', 'gmail_id': gid,
                    'subject': str(email.get('subject') or ''), 'day': day,
                    'quote': sentence[:200]}
    # Her reply only counts when we know who asked and she wrote to them.
    if thread_id and asker and _REPLY_CLOSABLE_RE.search(task):
        child = str(todo.get('child_name') or todo.get('child') or '')
        # Only her FIRST message back in the thread after the ask answers
        # it; a later one is about something else.
        mine = sorted(
            (m for m in sent or []
             if str(m.get('threadId') or m.get('thread_id') or '')
             == thread_id
             and _after(m, email_day(m), asked, asked_ms)),
            key=lambda m: (_ms(m), email_day(m)))
        if mine:
            message = mine[0]
            day = email_day(message)
            reply = _reply_text(message.get('snippet') or message.get('body'))
            answered = (
                asker in _addresses(message.get('to'))
                and '?' not in reply
                and not _HEDGE_RE.search(reply)
                and not _REPLY_NOT_ANSWER_RE.search(reply)
                and _ANSWER_RE.search(reply)
                # The reply has to name what it answers, every time.
                and mentions_text(task, reply, child, children)
                and not kid_conflict(todo, reply, children)
                and not kid_unproven(todo, reply, children))
            if answered:
                return {'how': 'reply', 'gmail_id': _email_id(message),
                        'subject': str(message.get('subject') or ''),
                        'day': day, 'quote': reply.strip()[:200]}
    return None


# ---------------------------------------------------------------------------
# Gmail reads (read-only scope, a bounded handful, one token, one budget)
# ---------------------------------------------------------------------------

class _Gmail:
    """Tiny read-only Gmail REST reader with a hard time budget."""

    def __init__(self, mailbox_user_id, budget_seconds=BUDGET_SECONDS):
        self.mailbox = str(mailbox_user_id or '')
        self.started = datetime.now(timezone.utc)
        self.budget = budget_seconds
        self.calls = 0
        self._token = None

    def _left(self):
        spent = (datetime.now(timezone.utc) - self.started).total_seconds()
        return self.budget - spent

    def _get(self, path, params):
        if self._left() < 1:
            return None
        try:
            import requests
            if self._token is None:
                from auth import get_user_credentials
                creds = get_user_credentials(
                    self.mailbox, refresh_timeout_seconds=min(
                        TIMEOUT_SECONDS, max(1, self._left())))
                self._token = str(getattr(creds, 'token', '') or '')
            if not self._token or self._left() < 1:
                return None
            self.calls += 1
            try:
                # Source capture does not store these reads yet; a build
                # that makes one is never called complete. Ids only, never
                # the search words.
                import source_capture
                source_capture.note_uncaptured(
                    'reminder_memory_gmail',
                    path.split('/', 1)[1] if '/' in path else '',
                    mailbox_user_id=self.mailbox,
                    kind=str((params or {}).get('format') or 'search'))
            except Exception:
                pass
            response = requests.get(
                'https://gmail.googleapis.com/gmail/v1/users/me/' + path,
                params=params,
                headers={'Authorization': f'Bearer {self._token}'},
                timeout=min(TIMEOUT_SECONDS, max(1, self._left())))
            if getattr(response, 'status_code', 0) != 200:
                return None
            return response.json()
        except Exception:
            return None

    def search(self, query, limit):
        data = self._get('messages', {'q': query, 'maxResults': limit})
        return [str(m.get('id')) for m in (data or {}).get('messages') or []
                if isinstance(m, dict) and m.get('id')]

    def meta(self, message_id):
        data = self._get('messages/' + str(message_id), {
            'format': 'metadata',
            'metadataHeaders': ['Subject', 'From', 'To', 'Cc', 'Date']})
        if not isinstance(data, dict):
            return None
        headers = _header_map(data)
        return {'gmail_id': str(data.get('id') or message_id),
                'threadId': str(data.get('threadId') or ''),
                'internalDate': str(data.get('internalDate') or ''),
                'subject': headers.get('subject', ''),
                'sender': headers.get('from', ''),
                'to': ', '.join(v for v in (headers.get('to', ''),
                                            headers.get('cc', '')) if v),
                'date': headers.get('date', ''),
                'snippet': _unescape(data.get('snippet') or '')}

    def full(self, message_id):
        data = self._get('messages/' + str(message_id), {'format': 'full'})
        if not isinstance(data, dict) or data.get('truncated'):
            return None
        try:
            from amendment_source_context import _body_only
            body, _raw_html = _body_only(data.get('payload') or {})
        except Exception:
            body = ''
        headers = _header_map(data)
        return {'gmail_id': str(data.get('id') or message_id),
                'threadId': str(data.get('threadId') or ''),
                'internalDate': str(data.get('internalDate') or ''),
                'subject': headers.get('subject', ''),
                'sender': headers.get('from', ''),
                'date': headers.get('date', ''),
                'body': str(body or '') or _unescape(data.get('snippet'))}


def _header_map(message):
    return {str(h.get('name') or '').lower(): str(h.get('value') or '')
            for h in (message.get('payload') or {}).get('headers') or []
            if isinstance(h, dict)}


def _unescape(text):
    import html
    return html.unescape(str(text or ''))


CONFIRMATION_QUERY = (
    '-in:sent -in:chats (confirmed OR confirmation OR receipt OR '
    '"successfully registered" OR "thank you for your rsvp" OR '
    '"thank you for your payment" OR "your response has been recorded" OR '
    '"you replied" OR "thank you for signing up" OR '
    '"thanks for signing up" OR "thank you for registering" OR '
    '"thanks for your rsvp" OR "you\'re all set" OR "you are all set" OR '
    '"payment received" OR "submission received")')


def gather_evidence(reader, todos, lookback_days=LOOKBACK_DAYS):
    """Read what the proof needs: each to-do's source thread and day, her
    sent mail, and recent confirmation emails. Bounded and read-only."""
    sources = {}
    for todo in todos[:MAX_SOURCE_LOOKUPS]:
        source = str(todo.get('source_email_id') or '').strip()
        if not source or source in sources:
            continue
        if not re.match(r'^[A-Za-z0-9]{6,}$', source):
            continue  # texts, uploads and forwards have no Gmail thread
        sources[source] = reader.meta(source) or {}
    sent = []
    for message_id in reader.search(
            f'in:sent newer_than:{int(lookback_days)}d', MAX_SENT):
        meta = reader.meta(message_id)
        if meta:
            sent.append(meta)
    confirmations = []
    for message_id in reader.search(
            f'newer_than:{int(lookback_days)}d {CONFIRMATION_QUERY}',
            MAX_CONFIRMATIONS):
        email = reader.full(message_id)
        if email:
            confirmations.append(email)
    return sources, sent, confirmations


# ---------------------------------------------------------------------------
# Applying it to a letter
# ---------------------------------------------------------------------------

def _row_ids(row):
    return {str(row.get(k)) for k in (
        '_state_item_id', '_carried_id', 'item_id', 'action_id', '_action_id',
        'id') if row.get(k)}


def _norm_task(text):
    text = re.sub(r'^\s*to do:\s*', '', str(text or ''), flags=re.I)
    return ' '.join(re.findall(r"[a-z0-9]+", text.lower()))


def _kid_label(value):
    label = str(value or '').strip().lower()
    return '' if label in ('', 'family', 'unknown', 'both', 'all') else label


_ROW_STOP = frozenset({
    'a', 'an', 'the', 'to', 'for', 'of', 'at', 'in', 'on', 'and', 'with',
    'by', 'your', 'our', 'his', 'her', 'their', 'from', 'this', 'that',
})


def _row_words(text, children=None):
    """Every word that says WHICH thing, short names and numbers kept:
    "Ian" and "Aiden" are the whole difference between two parties."""
    kids = _roster(children)
    text = re.sub(r'^\s*to do:\s*', '', str(text or ''), flags=re.I)
    text = re.sub(r'\s+(?:by|before|due)\s+[\w,]+(?:\s+\d{1,2})?\s*$', '',
                  text, flags=re.I)
    return {w for w in _words(text)
            if w not in _ROW_STOP and w not in _ASK_WORDS and w not in kids}


def _same_row(todo, row, children=None):
    """The letter row IS this stored to-do: its id, or the same words for
    the same kid. Never a row that says anything more or less."""
    item_id = str(todo.get('item_id') or '')
    if item_id and item_id in _row_ids(row):
        return True
    title = str(row.get('task') or row.get('title') or '')
    if not title:
        return False
    if _kid_label(row.get('child')) != _kid_label(todo.get('child_name')):
        return False
    task = str(todo.get('task') or '')
    if _norm_task(title) == _norm_task(task):
        return True
    if ask_kind(title) != ask_kind(task):
        return False
    mine = _row_words(task, children)
    return len(mine) >= 2 and _row_words(title, children) == mine


def _similar_row(todo, row, children=None):
    """Looser: enough to TAG a reworded row and not restore a twin."""
    if _same_row(todo, row, children):
        return True
    from carry_forward import topic_covered
    title = str(row.get('task') or row.get('title') or '')
    if not title or ask_kind(title) != ask_kind(todo.get('task')):
        return False
    if _kid_label(row.get('child')) != _kid_label(todo.get('child_name')):
        return False
    return topic_covered(str(todo.get('task') or ''), todo.get('child_name'),
                         [(title, row.get('child'), 'action')],
                         children=children, kind='action')


def auto_close_enabled():
    """REMINDER_MEMORY_AUTO_CLOSE (default OFF): hide a proven-done to-do
    and close it after delivery, instead of the default LOOKS DONE line.
    Three reviews on 2026-10-01 kept finding new receipt wordings that
    closed the wrong to-do, so the default only labels. SUNSET: decide
    after two founder weeks of "Looks done" lines graded right; then
    delete this switch and either the close path or the label path."""
    return _truthy(os.environ.get('REMINDER_MEMORY_AUTO_CLOSE'))


def looks_done_line(proof):
    when = _label((proof or {}).get('day') or '')
    how = ('you replied' if (proof or {}).get('how') == 'reply'
           else 'confirmation email')
    return 'Looks done: ' + how + (' ' + when if when else '')


def asked_again_line(first_day, again_day):
    again = _label(again_day)
    first = _label(first_day)
    if again and first and first != again:
        return f'Asked again {again} (first asked {first})'
    return f'Asked again {again}' if again else 'Asked again'


def _has_sibling_twin(todo, todos, children=None):
    """Another open to-do, for a different named kid, about the same
    thing ("RSVP for the class picnic" for Jack and for Lucie)."""
    mine = _kid_label(todo.get('child_name'))
    words = _row_words(todo.get('task'), children)
    for other in todos:
        if other is todo or other.get('item_id') == todo.get('item_id'):
            continue
        theirs = _kid_label(other.get('child_name'))
        if not theirs or theirs == mine:
            continue
        shared = words & _row_words(other.get('task'), children)
        if len(shared) >= 2 and len(shared) * 2 >= len(words):
            return True
    return False


def plan(todos, emails, sources, sent, confirmations, children=None,
         reopened=frozenset()):
    """Pure: what to tag and what to show as done. Each names its proof."""
    asked, done = [], []
    todos = [dict(t, _sibling_twin=_has_sibling_twin(t, todos, children))
             for t in todos]
    for todo in todos:
        item_id = str(todo.get('item_id') or '')
        source = str(todo.get('source_email_id') or '').strip()
        meta = sources.get(source) or {}
        asked_day = email_day(meta) or _day(todo.get('created_at'))
        asked_ms = _ms(meta)
        proof = None
        if item_id not in reopened:
            asker = sorted(_addresses(meta.get('sender')))
            proof = find_done_proof(
                todo, confirmations, sent, children=children,
                asked_day=asked_day, thread_id=meta.get('threadId') or '',
                asker=asker[0] if asker else '', asked_ms=asked_ms)
        if proof:
            done.append({'todo': todo, 'proof': proof})
            continue
        hits = find_asked_again(todo, emails, children=children,
                                asked_day=asked_day, asked_ms=asked_ms)
        if hits:
            asked.append({'todo': todo, 'hits': hits,
                          'first_day': asked_day,
                          'line': asked_again_line(asked_day,
                                                   hits[-1]['day'])})
    return {'asked_again': asked, 'done': done}


def _marked(db, item_id):
    try:
        return bool(db.get_app_state(_APP_STATE_PREFIX + item_id))
    except Exception:
        return True  # cannot tell: never close it


def _reopened(db, todos):
    return {str(t.get('item_id')) for t in todos
            if t.get('item_id') and _marked(db, str(t['item_id']))}


def _open_todos(db, user_id, today_iso):
    try:
        return [t for t in (db.get_open_action_items(
            user_id, as_of=today_iso) or []) if isinstance(t, dict)]
    except Exception as exc:
        print(f'[reminder-memory] open to-dos read failed: {exc}')
        return []


def shipped_done_ids(letter_html):
    return list(dict.fromkeys(re.findall(
        DONE_ID_ATTR + r'="([^"]+)"', str(letter_html or ''))))


def settle_shipped(db, user_id, today_iso, letter_html=None):
    """Close exactly the to-dos the last DELIVERED letter listed under
    Already done, once each. Live builds only; never on a build."""
    closed = []
    try:
        if letter_html is None:
            from carry_forward import last_letter
            _sent_at, letter_html = last_letter(db, user_id, today_iso)
        for item_id in shipped_done_ids(letter_html):
            if _marked(db, item_id):
                continue  # already settled, or she reopened it
            try:
                stored = db.get_action_item(item_id)
            except Exception:
                stored = None
            if not stored or str(stored.get('user_id') or '') != str(user_id):
                continue
            db.set_app_state(_APP_STATE_PREFIX + item_id, json.dumps(
                {'state': 'closed', 'at': today_iso}))
            db.mark_action_done(item_id)
            closed.append(item_id)
            print(f'[reminder-memory] closed after delivery: {item_id}')
    except Exception as exc:
        print(f'[reminder-memory] settle skipped (fail-open): {exc}')
    return closed


def reopen(db, item_id):
    """Her undo: open again, and never closed by this again."""
    db.set_app_state(_APP_STATE_PREFIX + str(item_id),
                     json.dumps({'state': 'reopened'}))
    db.mark_action_undone(str(item_id))


def _fresh_enough(todo, today_iso):
    deadline = _day(todo.get('deadline'))
    if deadline:
        return deadline >= today_iso
    created = _day(todo.get('created_at'))
    try:
        cutoff = (datetime.strptime(today_iso, '%Y-%m-%d')
                  - timedelta(days=RESTORE_FRESH_DAYS)).strftime('%Y-%m-%d')
    except ValueError:
        return False
    return bool(created) and created >= cutoff


def apply(db, user_id, parsed, emails, today_iso, children=None,
          persist=False, live_fetch=True, reader=None):
    """Tag re-asked to-dos and show done ones in this letter. Writes only
    to settle what an earlier DELIVERED letter already showed. Fail-open:
    any error returns the letter unchanged."""
    parsed = parsed if isinstance(parsed, dict) else {}
    original = dict(parsed)
    try:
        if persist:
            settle_shipped(db, user_id, today_iso)
        todos = [t for t in _open_todos(db, user_id, today_iso)
                 if _day(t.get('created_at')) < today_iso]
        if not todos:
            parsed['_reminder_memory'] = {'open': 0}
            return parsed
        sources, sent, confirmations = {}, [], []
        if live_fetch:
            reader = reader or _Gmail(user_id)
            sources, sent, confirmations = gather_evidence(reader, todos)
        result = plan(todos, list(emails or []), sources, sent,
                      confirmations, children=children,
                      reopened=_reopened(db, todos))
        actions = list(parsed.get('action_items') or [])
        removed = set()
        already_done = []
        looks_done = 0
        auto_close = auto_close_enabled()
        for entry in result['done']:
            todo, proof = entry['todo'], entry['proof']
            if not auto_close:
                # LOOKS DONE: the row stays; a gray line says why we think
                # she did it and she taps Done herself. Nothing is hidden
                # and nothing is written.
                line = looks_done_line(proof)
                for index, row in enumerate(actions):
                    if isinstance(row, dict) and (
                            _same_row(todo, row, children)
                            or _similar_row(todo, row, children)):
                        actions[index] = dict(row, _looks_done=True,
                                              _memory_line=line)
                        looks_done += 1
                print(f"[reminder-memory] looks done ({proof['how']}): "
                      f"{str(todo.get('task'))[:80]!r}")
                continue
            for index, row in enumerate(actions):
                if isinstance(row, dict) and _same_row(todo, row, children):
                    removed.add(index)
            already_done.append({
                'item_id': str(todo.get('item_id') or ''),
                'task': str(todo.get('task') or ''),
                'child': str(todo.get('child_name') or ''),
                'how': proof['how'], 'day': proof.get('day') or '',
                'subject': proof.get('subject') or ''})
            print(f"[reminder-memory] done ({proof['how']}): "
                  f"{str(todo.get('task'))[:80]!r}")
        kept = [row for index, row in enumerate(actions)
                if index not in removed]
        if removed and not kept and not (parsed.get('events') or []):
            # Never empty a letter: an empty letter is held, not sent.
            print('[reminder-memory] would empty the letter; nothing removed')
            already_done = []
            kept = actions
        actions = kept
        tagged = restored = 0
        from carry_forward import _letter_row
        done_ids = {str(e['todo'].get('item_id') or '')
                     for e in result['done']}
        for entry in result['asked_again']:
            todo = entry['todo']
            if str(todo.get('item_id') or '') in done_ids:
                continue
            indexes = [i for i, row in enumerate(actions)
                       if isinstance(row, dict)
                       and _similar_row(todo, row, children)]
            if not indexes:
                if not _fresh_enough(todo, today_iso):
                    continue
                row = _letter_row(todo, 'action', origin='reminder_memory')
                row['_carried_id'] = str(todo.get('item_id') or '')
                actions.append(row)
                indexes = [len(actions) - 1]
                restored += 1
            for index in indexes:
                actions[index] = dict(actions[index], _asked_again=True,
                                      _memory_line=entry['line'])
            tagged += 1
            print(f"[reminder-memory] asked again: "
                  f"{str(todo.get('task'))[:80]!r} ({entry['line']})")
        parsed['action_items'] = actions
        if already_done:
            parsed['_already_done'] = already_done
        parsed['_reminder_memory'] = {
            'open': len(todos), 'asked_again': tagged, 'restored': restored,
            'done': len(already_done), 'looks_done': looks_done, 'sent_read': len(sent),
            'confirmations_read': len(confirmations),
            'gmail_calls': getattr(reader, 'calls', 0) if reader else 0}
        print(f'[reminder-memory] uid={user_id} as_of={today_iso} '
              + ' '.join(f'{k}={v}' for k, v in sorted(
                  parsed['_reminder_memory'].items())))
    except Exception as exc:
        print(f'[reminder-memory] skipped (fail-open): {exc}')
        return original
    return parsed


def replay_report(db, user_id, today_iso=None, days=LOOKBACK_DAYS,
                  children=None, reader=None, max_inbox=40):
    """Read-only check on the family's real mail: what this WOULD tag and
    show as done today, with the proof for each. Writes nothing."""
    today_iso = today_iso or date.today().isoformat()
    todos = [t for t in _open_todos(db, user_id, today_iso)
             if _day(t.get('created_at')) < today_iso]
    reader = reader or _Gmail(user_id, budget_seconds=90)
    sources, sent, confirmations = gather_evidence(reader, todos, days)
    inbox = []
    for message_id in reader.search(
            f'newer_than:{int(days)}d -in:sent -in:chats', max_inbox):
        email = reader.full(message_id)
        if email:
            inbox.append(email)
    result = plan(todos, inbox, sources, sent, confirmations,
                  children=children, reopened=_reopened(db, todos))

    def _todo(t):
        return {'item_id': t.get('item_id'), 'task': t.get('task'),
                'child': t.get('child_name'), 'deadline': t.get('deadline'),
                'created': _day(t.get('created_at'))}
    return {
        'as_of': today_iso, 'days': days, 'open_todos': len(todos),
        'closable': sum(1 for t in todos if is_closable(t.get('task'))),
        'read': {'inbox': len(inbox), 'sent': len(sent),
                 'confirmations': len(confirmations),
                 'gmail_calls': reader.calls},
        'would_show_done': [dict(_todo(e['todo']), proof=e['proof'])
                            for e in result['done']],
        'asked_again': [dict(_todo(e['todo']), line=e['line'],
                             would_restore=_fresh_enough(e['todo'],
                                                         today_iso),
                             emails=e['hits'])
                        for e in result['asked_again']],
    }


def _proof_words(record):
    how = ('you replied' if record.get('how') == 'reply'
           else 'confirmation email')
    when = _label(record.get('day') or '')
    return how + (' ' + when if when else '')


def render_done_html(records, base_url, esc):
    if not records:
        return ''
    rows = []
    for record in records:
        item_id = str(record.get('item_id') or '')
        undo = ''
        if item_id and base_url:
            undo = (f' &middot; <a href="{esc(base_url)}/reminder-memory/undo/'
                    f'{esc(item_id)}" style="color:#4A7AE5;'
                    f'text-decoration:none;">Not done? Undo</a>')
        id_attr = f' {DONE_ID_ATTR}="{esc(item_id)}"' if item_id else ''
        rows.append(
            f'<div class="dn-row-detail"{id_attr} style="font-family:Nunito,'
            'Arial,sans-serif;font-size:14px;color:#3A3A44;'
            'margin:0 0 8px 0;">' + esc(record.get('task') or '')
            + '<br><span style="font-size:12px;color:#8A8A94;">'
            + esc(_proof_words(record)) + '</span>' + undo + '</div>')
    return ('<!--dn-eyebrow--><div class="dn-section-heading" '
            'data-dn-already-done="1" style="font-family:Nunito,Arial,'
            'sans-serif;font-size:12px;font-weight:800;color:#8A8A94;'
            'letter-spacing:2.4px;text-transform:uppercase;'
            'margin:26px 0 10px 0;">Already done</div>' + ''.join(rows))


def render_done_text(records, base_url):
    if not records:
        return []
    lines = ['', 'ALREADY DONE']
    for record in records:
        lines.append('- ' + str(record.get('task') or '')
                     + ' (' + _proof_words(record) + ')')
        if record.get('item_id') and base_url:
            lines.append('  Not done? ' + base_url + '/reminder-memory/undo/'
                         + str(record['item_id']))
    return lines
