"""One-time repair of saved to-do deadlines that carry the EVENT's day.

The bug: a saved to-do like "RSVP to Charlie's party" got the party's day as
its deadline (Oct 31) while the family's own email said "RSVP by Oct 17".
The letter copies saved to-dos forward every morning, so the wrong day rides
along. This module holds the pure logic for the repair (no Flask, no Gmail):

  * `decide(...)`     what the source email proves about ONE to-do's deadline
  * `find_candidates` which saved to-dos are worth a look (read-only SQL)
  * `run_cleanup`     the runner: one family at a time, one email at a time,
                      with every safety gate checked before every Gmail read

The rule that keeps it honest: a deadline is only ever changed to a day the
family's own email writes, in a sentence that carries BOTH an ask word
(RSVP, reply, sign up, register ...) and a deadline cue (by, before, no later
than, deadline, due, until), outside any quoted reply. Anything less sure is
left exactly as it is.

Further rules (Astra's review of PR 707):
  * the sentence must name THIS to-do's own event (a distinctive word of the
    to-do or its event, in that same sentence), and must be a statement, never
    a question or a proposal;
  * a corrected deadline is only proposed when the REAL open-items query
    (database.get_open_action_items) would still list the to-do on the next
    letter day; otherwise it is listed as 'correct_but_past' for a person.
    The repair never blanks a deadline;
  * the clause must be about this to-do's OWN event: every distinctive word
    of the to-do, no other event noun the to-do lacks, an affirmative
    instruction (never "you do not need to RSVP"), and not another
    registered child's;
  * a sentence that withdraws, corrects or supersedes an instruction ("ignore
    the previous instruction", "correction:") never supplies a deadline, and
    any other date for the same obligation makes the email ambiguous;
  * the clause must be provably about this to-do's OCCURRENCE: its part of day,
    clock time, session / group, ordinal, weekday and any explicit day must
    agree with the to-do and its paired event; two occurrences in the email
    and no way to tie the to-do to one is ambiguous;
  * a correction row states whether the to-do's own event row exists and stays
    listed (an unanswered RSVP leaves the to-do list after its deadline by
    design; the event keeps showing). With no surviving event row it is held;
  * a truncated email, one with attachments, a newer saved row that disagrees,
    or a failed read is never "correct";
  * the scan is READ-ONLY. Writes happen only by applying a specific reviewed
    report, one compare-and-set UPDATE per row (deadline, task text, source
    email and open/hidden state must all still be what the scan saw), and
    undo is the same. The undo journal entry is written BEFORE the row; the
    UPDATE and an ownership record (app_state, same database) commit in ONE
    transaction, so "this run wrote it" is proven by the record, never by the
    value matching. A parent typing the same day is not ours and undo leaves it;
  * only the ORIGINAL source email is read. Later emails (an extension, a
    cancellation) are NOT checked, and every row and the report say so;
  * a report whose families were not all checked is 'incomplete', never 'done'.

The route lives in web_server.py (`/admin/todo-deadline-cleanup`). Customer
email text (the proving quote) is kept in the report for REPORT_TTL_DAYS and
never logged.
"""

import datetime as _dt
import json
import re
import secrets

import date_reader

# ---- constants -------------------------------------------------------------

REPORT_KEY = 'todo_deadline_cleanup:run:{run_id}'
UNDO_KEY = 'todo_deadline_cleanup:undo:{run_id}'
LOCK_KEY = 'todo_deadline_cleanup:lock'
# One small record per committed write, kept in app_state (same database as
# action_items) and written in the SAME transaction as the deadline UPDATE.
OWNER_KEY = 'todo_deadline_cleanup:own:{run_id}:{user_id}:{item_id}'

MAX_GMAIL_READS = 500
HORIZON_DAYS = 90
REPORT_TTL_DAYS = 14
DEFAULT_TZ = 'America/New_York'   # only when users.timezone is missing/invalid

# Quiet window the run may read Gmail in (UTC): 02:00-07:00, and never inside
# the 07:15-07:50 backup band (kept explicit so widening the window later
# cannot walk into it).
QUIET_START_MIN = 2 * 60
QUIET_END_MIN = 7 * 60
BACKUP_START_MIN = 7 * 60 + 15
BACKUP_END_MIN = 7 * 60 + 50

RUN_ID_RE = re.compile(r'^[0-9A-Za-z\-]{6,48}$')
GMAIL_ID_RE = re.compile(r'^[0-9a-f]{10,24}$')

# Ask words. "book" must not be the book fair / book club / book report etc.
_BOOK = r'book(?!s\b)(?![\s\-]*(?:fair|club|report|bag|order|sale|swap|week|drive|list|character))'
ASK_RE = re.compile(
    r"\b(?:r\.?\s?s\.?\s?v\.?\s?p\.?(?:'?d)?|reply|respond|sign[\s\-]?up|"
    r"register(?:ed|ing)?|registration|" + _BOOK + r"|let\s+us\s+know|"
    r"confirm(?:ing)?\s+(?:your\s+)?attendance)\b",
    re.I)

# Ask families: a sentence must be the same KIND of ask as the to-do, so a
# newsletter's "register for the book fair by Oct 20" never re-dates an RSVP.
_GROUPS = (
    ('rsvp', re.compile(
        r"\b(?:r\.?\s?s\.?\s?v\.?\s?p|reply|respond|let\s+us\s+know|"
        r"confirm(?:ing)?\s+(?:your\s+)?attendance)", re.I)),
    ('signup', re.compile(
        r"\b(?:sign[\s\-]?up|register|registration|registered|registering)\b", re.I)),
    ('book', re.compile(r"\b" + _BOOK + r"\b", re.I)),
)

_WEEKDAY_RE_ALT = (r'(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|'
                   r'mon|tues|tue|wed|thurs|thur|thu|fri|sat|sun)')

# A deadline cue, then (maybe) "on"/"the"/a weekday, then the date phrase.
_CUE_RE = re.compile(
    r"\b(?P<cue>no\s+later\s+than|before|until|till|by|deadline(?:\s+(?:is|of))?|"
    r"due(?:\s+(?:on|by))?)\b\s*:?\s*",
    re.I)
_PREFIX_OK_RE = re.compile(
    r'^\s*(?:on\s+)?(?:the\s+)?(?:(?P<wd>' + _WEEKDAY_RE_ALT + r')\.?,?\s*)?'
    r'(?:the\s+)?$', re.I)
_REL_PHRASE_RE = re.compile(
    r'^\s*(?:on\s+)?(?:end\s+of\s+(?:the\s+)?day\s+)?'
    r'(?P<p>(?:(?:this|next|coming)\s+' + _WEEKDAY_RE_ALT + r'|tomorrow|today|tonight|'
    + _WEEKDAY_RE_ALT + r'))\b', re.I)

_WEEKDAY_INDEX = {
    'mon': 0, 'tue': 1, 'wed': 2, 'thu': 3, 'fri': 4, 'sat': 5, 'sun': 6}

_ABBREV = {
    'jan', 'feb', 'mar', 'apr', 'jun', 'jul', 'aug', 'sep', 'sept', 'oct',
    'nov', 'dec', 'mon', 'tue', 'tues', 'wed', 'thu', 'thur', 'thurs', 'fri',
    'sat', 'sun', 'mr', 'mrs', 'ms', 'dr', 'st', 'no', 'vs', 'etc', 'p', 'a',
    'e', 'v', 's',
}

STOPWORDS = frozenset("""
about after also another because before being between could does doing done
each ever every from have having here into just like make more most much need
next only other over please send some such than that their them then there
these they this those through today tomorrow under upon very want were what
when where which while will with would your yours class school rsvp reply
respond register registration book sign signup form
attendance confirm confirmed
""".split())

# A sentence that asks or proposes is not an authoritative statement.
_NOT_AUTHORITATIVE_RE = re.compile(
    r"\b(?:could|can|should|shall|would|may|might)\s+(?:we|i|they)\b|"
    r"\bhow\s+about\b|\bwhat\s+if\b|\bwould\s+(?:it|that)\b|"
    r"\b(?:is|was)\s+(?:it|that)\s+(?:ok|okay|alright|possible)\b|"
    r"\bdo\s+you\s+think\b|\bif\s+possible\b|\bmaybe\b|\bperhaps\b|"
    r"\btentative(?:ly)?\b|\bpropos(?:e|ed|al|ing)\b|\bsuggest(?:ed|ing|ion)?\b|"
    r"\binstead\b|\bhoping\b|\bwondering\b", re.I)

# "You do not need to RSVP by Nov 3" gives a date but not an instruction.
_NEGATED_RE = re.compile(
    r"\b(?:do\s+not|don'?t|does\s+not|doesn'?t|did\s+not|didn'?t|need\s+not|"
    r"no\s+need|not\s+(?:need|required|necessary|needed|have\s+to|expected)|"
    r"(?:is|are|isn'?t|aren'?t|was|wasn'?t)\s+(?:not\s+)?(?:required|needed|necessary)|"
    r"won'?t\s+need|will\s+not\s+need|no\s+longer|optional|unnecessary|"
    r"cannot|can'?t|never|unless|already\s+(?:rsvp|replied|registered|signed|responded)|"
    r"(?:have|has|had)\s*n'?o?t\s+yet)\b", re.I)

# A sentence that takes back, corrects or replaces an instruction is not the
# current instruction, even when it carries a date: "Ignore the previous
# instruction to RSVP by Nov 3", "Correction: RSVP by Nov 5". It never supplies
# a deadline, and any other date the email gives for the same obligation makes
# the whole email ambiguous.
_WITHDRAWN_RE = re.compile(
    r"\b(?:ignore|disregard|scratch\s+that|cancel(?:l?ed|l?ing|l?ation)?|"
    r"supersed\w*|correction|corrected|instead\s+of|postponed|rescheduled|"
    r"(?:previous|earlier|prior|original)\s+(?:instruction|message|email|"
    r"notice|invitation|deadline)s?|"
    r"(?:was|were|is|are)\s+(?:incorrect|wrong|a\s+mistake|an\s+error|in\s+error)|"
    r"(?:has|have)\s+(?:now\s+)?changed|"
    r"(?:new|revised|updated|extended)\s+(?:rsvp\s+)?deadline)\b", re.I)

# Words that name a KIND of event. A clause naming one the to-do does not
# ("museum fundraiser" for a "museum trip" to-do) is about something else.
EVENT_NOUNS = frozenset("""
trip fundraiser party picnic concert show game recital dance play conference
festival dinner lunch brunch breakfast tournament practice workshop camp
assembly performance meeting celebration ceremony gala auction sale carnival
banquet retreat lesson fair tour sleepover playdate race walk parade mixer
potluck bonfire hike outing excursion graduation exhibit exhibition
""".split())

_CONTRACTION_HEADS = frozenset(
    "let she who how one its her his our you can".split())

# One clause = the stretch a single instruction lives in.
_CLAUSE_SPLIT_RE = re.compile(
    r";|\s+(?:but|however|while|whereas)\s+|,\s+(?:and|but|or)\s+(?=[A-Za-z])",
    re.I)


# ---- text helpers ----------------------------------------------------------

def _to_date(v):
    """date | datetime | 'YYYY-MM-DD...' -> date, or None."""
    if v is None:
        return None
    if isinstance(v, _dt.datetime):
        return v.date()
    if isinstance(v, _dt.date):
        return v
    s = str(v).strip()
    if len(s) >= 10 and re.match(r'^\d{4}-\d{2}-\d{2}', s):
        try:
            return _dt.date(int(s[:4]), int(s[5:7]), int(s[8:10]))
        except ValueError:
            return None
    return None


_ON_WROTE_RE = re.compile(r'(?im)^[ \t]*On\b[^\n]*(?:\n[^\n]*)?\bwrote:')
_ORIGINAL_RE = re.compile(r'(?im)^[ \t]*-{2,}\s*Original Message\s*-{2,}')
_HEADER_BLOCK_RE = re.compile(
    r'(?im)^[ \t]*From:[^\n]*\n(?:[^\n]*\n){0,4}?[ \t]*(?:Sent|Date|Subject|To):')


def strip_quoted(text):
    """Body text without quoted-reply tails: cut at "On ... wrote:" (it may
    wrap onto a second line), at "-----Original Message-----", and at a
    From:/Sent:/Subject: header block that follows body text; drop lines that
    start with '>'."""
    if not text:
        return ''
    t = str(text).replace('\r\n', '\n').replace('\r', '\n')
    cut = len(t)
    m = _ON_WROTE_RE.search(t)
    if m:
        cut = min(cut, m.start())
    m = _ORIGINAL_RE.search(t)
    if m:
        cut = min(cut, m.start())
    for m in _HEADER_BLOCK_RE.finditer(t):
        if t[:m.start()].strip():  # only AFTER real body text
            cut = min(cut, m.start())
            break
    t = t[:cut]
    return '\n'.join(ln for ln in t.split('\n')
                     if not ln.lstrip().startswith('>')).strip()


def split_sentences(text):
    """Sentences of already-unquoted text. A hard-wrapped line (the next line
    starts lowercase, or this one ends on a cue word) joins its neighbour;
    month and weekday abbreviations ("Oct. 17", "Wed. Oct 21") do not end a
    sentence."""
    lines = [ln.strip() for ln in (text or '').split('\n')]
    paras, cur = [], ''
    for i, ln in enumerate(lines):
        if not ln:
            if cur:
                paras.append(cur)
                cur = ''
            continue
        if not cur:
            cur = ln
            continue
        ends_clean = cur[-1] in '.!?:;'
        ends_on_cue = re.search(
            r'\b(?:by|before|until|till|on|due|than|deadline)$', cur, re.I)
        if (not ends_clean and ln[:1].islower()) or ends_on_cue:
            cur = cur + ' ' + ln
        else:
            paras.append(cur)
            cur = ln
    if cur:
        paras.append(cur)

    out = []
    for para in paras:
        start = 0
        for m in re.finditer(r'[.!?]+["\')\]]*\s+(?=["\'(\[]?[A-Z])', para):
            head = para[start:m.start()]
            last = re.split(r'\s+', head.strip())[-1:] or ['']
            word = re.sub(r'[^A-Za-z]', '', last[0]).lower()
            if m.group(0).startswith('.') and word in _ABBREV and len(word) <= 5:
                continue
            out.append(para[start:m.end()].strip())
            start = m.end()
        tail = para[start:].strip()
        if tail:
            out.append(tail)
    return [s for s in out if s]


def ask_groups(text):
    return {name for name, rx in _GROUPS if rx.search(text or '')}


def has_ask_word(text):
    return bool(ASK_RE.search(text or ''))


def _weekday_ok(wd_word, day):
    if not wd_word:
        return True
    return _WEEKDAY_INDEX.get(wd_word.lower()[:3]) == day.weekday()


def deadline_days_in_sentence(sentence, sent_date):
    """[(date, cue_text)] for each deadline-cued date in the sentence. The
    date must FOLLOW the cue. "before X" is X minus one day; by / no later
    than / deadline / due / until are X itself. A date whose written weekday
    disagrees with it ("Wed Oct 22") is not trusted and is skipped."""
    found = []
    sent_date = _to_date(sent_date)
    if sent_date is None:
        return found
    for cm in _CUE_RE.finditer(sentence):
        cue = re.sub(r'\s+', ' ', cm.group('cue').lower()).strip(' :')
        tail = sentence[cm.end():cm.end() + 60]
        tail = tail.split(';', 1)[0]
        day = None
        hits = date_reader.find_dates(tail, anchor=sent_date)
        if hits:
            h = hits[0]
            pm = _PREFIX_OK_RE.match(tail[:h['start']])
            if pm:
                try:
                    day = _dt.date.fromisoformat(h['date'][:10])
                except ValueError:
                    day = None
                if day is not None and not _weekday_ok(pm.group('wd'), day):
                    day = None
        else:
            rm = _REL_PHRASE_RE.match(tail)
            if rm:
                day = date_reader._parse_relative(rm.group('p'), sent_date)
        if day is None:
            continue
        if cue == 'before':
            day = day - _dt.timedelta(days=1)
        found.append((day, cue))
    return found


# ---- the decision ----------------------------------------------------------

def _kid_set(kid_names):
    return {str(k).strip().lower().split()[0] for k in (kid_names or ())
            if str(k).strip()}


def _is_question(sentence):
    return sentence.rstrip(' "\')]”’').endswith('?')


def is_authoritative(sentence):
    """A statement, not a question or a proposal."""
    return not _is_question(sentence) and not _NOT_AUTHORITATIVE_RE.search(sentence)


def _kids_named(text, kids):
    """Registered kids (first names, lowercase) a text names."""
    words = {re.sub(r"'s$", '', w.lower())
             for w in re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", text or '')}
    return {k for k in kids if k in words}


def _owners(text):
    """Words written as possessives ("Zoe's"), 3+ letters, not stopwords or
    contractions ("let's", "she's")."""
    return {m.lower() for m in re.findall(r"\b([A-Za-z]{3,})'s\b", text or '')
            if m.lower() not in STOPWORDS and m.lower() not in _CONTRACTION_HEADS}


def clauses_of(sentence):
    """The independent clauses of a sentence (split at ';', 'but', 'however'
    and ', and'). A bare comma does not split: "RSVP to the trip, by Nov 3"
    is one instruction."""
    return [c.strip() for c in _CLAUSE_SPLIT_RE.split(sentence or '')
            if c and c.strip()]


def is_negated(sentence):
    """"You do not need to RSVP", "optional", "no need to" ... carry a date
    but are not an instruction to do the thing by it."""
    return bool(_NEGATED_RE.search(sentence or ''))


def is_withdrawn(sentence):
    """A sentence that withdraws, corrects or supersedes an instruction."""
    return bool(_WITHDRAWN_RE.search(sentence or ''))


def own_event_check(clause, task, event_title, kid_names=()):
    """None when the clause is about THIS to-do's own event, else the reason
    it is not: 'sentence_does_not_name_this_event' (some distinctive word of
    the to-do is missing), 'names_other_event' (it names a kind of event the
    to-do does not), 'names_other_child' (a different registered child)."""
    kids = _kid_set(kid_names)
    # Whose event ("Maya's") is checked separately below, so the name itself
    # is not a word the email has to repeat ("Maya is turning 8! ... RSVP for
    # the party by Oct 17").
    task_owners = {_stem(o) for o in _owners(task)}
    want = ((_tokens(task, kids) - task_owners)
            or (_tokens(event_title, kids) - {_stem(o) for o in _owners(event_title)}))
    have = _tokens(clause, kids)
    if not want or not want <= have:
        return 'sentence_does_not_name_this_event'
    own = _tokens(task, kids) | _tokens(event_title, kids)
    if (have & EVENT_NOUNS) - own:
        return 'names_other_event'
    # "Zoe's party" is not "Maya's party": a possessive owner in the clause
    # that neither the to-do nor its event names is another family's event.
    own_owners = {_stem(o) for o in _owners(task) | _owners(event_title)}
    owners = {_stem(o) for o in _owners(clause)} - kids
    if owners - own - own_owners:
        return 'names_other_event'
    task_kids = _kids_named(task, kids)
    clause_kids = _kids_named(clause, kids)
    if clause_kids and ((task_kids and not (task_kids & clause_kids)) or
                        (not task_kids and len(kids) > 1)):
        return 'names_other_child'
    return None


def names_obligation(sentence, task, event_title, kid_names=()):
    """True when the clause is about this to-do's own event (see
    own_event_check)."""
    return own_event_check(sentence, task, event_title, kid_names) is None


# ---- which OCCURRENCE: prove the binding, do not guess it -------------------
#
# Two trips ("morning" and "afternoon"), two sessions, two Saturdays: a clause
# that dates one of them must not date the to-do for the other. The binding is
# proven from structure: the qualifiers (part of day, clock time, session /
# group / grade, ordinal, weekday, an explicit day) the clause carries must
# AGREE with the ones the to-do and its paired event carry. A clause with a
# qualifier the to-do cannot be tied to is not proof when the email describes
# more than one occurrence.

_CLOCK_RE = re.compile(
    r"\b(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>[ap])\.?\s?m\b\.?|\bnoon\b",
    re.I)
_CLOCK_RANGE_RE = re.compile(
    r"\b(?P<a>\d{1,2}(?::\d{2})?)\s*(?P<aap>[ap]\.?\s?m\b\.?)?\s*"
    r"(?:-|\u2013|\u2014|to|until|till)\s*"
    r"(?P<b>\d{1,2}(?::\d{2})?)\s*(?P<bap>[ap]\.?\s?m\b\.?)", re.I)
_PART_WORDS = {'morning': {'morning'}, 'afternoon': {'afternoon'},
               'evening': {'evening'}, 'night': {'evening'}, 'noon': {'afternoon'}}
_PART_RE = re.compile(r"\b(morning|afternoon|evening|night|noon)s?\b", re.I)
_BARE_AMPM_RE = re.compile(r"(?<![\d:])\b(a\.?m\.?|p\.?m\.?)(?=\s|[,.;:)]|$)", re.I)
_WEEKDAY_FULL_RE = re.compile(
    r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)s?\b", re.I)
_WEEKDAY_ORDER = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday',
                  'saturday', 'sunday')
_ORDINALS = {'first': 1, '1st': 1, 'second': 2, '2nd': 2, 'third': 3, '3rd': 3,
             'fourth': 4, '4th': 4, 'fifth': 5, '5th': 5}
_GROUP_NOUNS = r"(?:session|group|section|team|class|level|period|wave|bus|shift|slot|round|division|cohort|grade)"
_ORDINAL_RE = re.compile(
    r"\b(?P<o>first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th)\s+"
    r"(?:\w+\s+){0,2}?(?:" + '|'.join(sorted(EVENT_NOUNS)) + r"|" + _GROUP_NOUNS +
    r"|day|time|showing)\b(?!\s*grade)", re.I)
_GROUP_RE = re.compile(r"\b(?i:(?P<n>" + _GROUP_NOUNS + r"))\s*#?\s*(?P<v>[A-Za-z]|\d{1,2})\b")
_GRADE_ORD_RE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)[\s\-]+grade", re.I)

# A deadline phrase may carry its own clock or part of day ("by Oct 17 at 5pm",
# "by tomorrow evening"); that is the deadline's hour, not an occurrence.
_TRAIL_RE = re.compile(
    r"^(?:\s*,?\s*(?:at\s+)?\d{1,2}(?::\d{2})?\s*[ap]\.?\s?m\b\.?|"
    r"\s*,?\s*(?:at\s+|by\s+)?(?:noon|midnight|morning|afternoon|evening|tonight)\b|"
    r"\s+end\s+of\s+(?:the\s+)?day\b|\s+eod\b)", re.I)

QUALIFIER_KINDS = ('part', 'clock', 'ordinal', 'group', 'weekday')
# Kinds that name ONE of several siblings by their nature ("second trip",
# "Group B"): present on the clause only, they cannot be tied to this to-do.
SIBLING_KINDS = ('ordinal', 'group')


def _clock_key(h, m, ap):
    h = int(h) % 12
    if ap.lower() == 'p':
        h += 12
    return h * 60 + int(m or 0)


def _part_of(minutes):
    if minutes < 12 * 60:
        return 'morning'
    if minutes < 17 * 60:
        return 'afternoon'
    return 'evening'


def occurrence_marks(text):
    """{kind: set} of the occurrence qualifiers a text carries. A time range
    counts for its START only ("9 AM - 3 PM" is one trip, not two)."""
    marks = {k: set() for k in QUALIFIER_KINDS}
    t = text or ''

    def add_clock(minutes):
        marks['clock'].add(minutes)
        marks['part'].add(_part_of(minutes))

    def range_sub(m):
        a, aap, b, bap = m.group('a'), m.group('aap'), m.group('b'), m.group('bap')
        ap = (aap or bap)[0].lower()
        ah, am = (a.split(':') + ['0'])[:2]
        bh = int(b.split(':')[0])
        if not aap and int(ah) > bh and ap == 'p':
            ap = 'a'     # "11-1 pm" starts in the morning
        add_clock(_clock_key(ah, am, ap))
        return ' '
    t = _CLOCK_RANGE_RE.sub(range_sub, t)
    for m in _CLOCK_RE.finditer(t):
        if m.group(0).lower() == 'noon':
            add_clock(12 * 60)
        else:
            add_clock(_clock_key(m.group('h'), m.group('m'), m.group('ap')))
    t_noclock = _CLOCK_RE.sub(' ', t)
    for m in _PART_RE.finditer(t_noclock):
        marks['part'] |= _PART_WORDS[m.group(1).lower()]
    for m in _BARE_AMPM_RE.finditer(t_noclock):
        marks['part'] |= ({'morning'} if m.group(1).lower().startswith('a')
                          else {'afternoon', 'evening'})
    for m in _WEEKDAY_FULL_RE.finditer(t):
        marks['weekday'].add(_WEEKDAY_ORDER.index(m.group(1).lower()))
    for m in _ORDINAL_RE.finditer(t):
        marks['ordinal'].add(_ORDINALS[m.group('o').lower()])
    for m in _GROUP_RE.finditer(t):
        v = m.group('v')
        if v.isdigit() or v.isupper():
            marks['group'].add(f"{m.group('n').lower()} {v.lower()}")
    for m in _GRADE_ORD_RE.finditer(t):
        marks['group'].add(f'grade {m.group(1)}')
    return marks


def _merge_marks(*many):
    out = {k: set() for k in QUALIFIER_KINDS}
    for m in many:
        for k in QUALIFIER_KINDS:
            out[k] |= m.get(k, set())
    return out


def _marks_from_start(event_start, event_day):
    """Occurrence qualifiers a stored event carries: its weekday, and its
    clock time unless that is midnight (a date with no time of day)."""
    marks = {k: set() for k in QUALIFIER_KINDS}
    if event_day is not None:
        marks['weekday'].add(event_day.weekday())
    s = str(event_start or '')
    m = re.match(r'^\d{4}-\d{2}-\d{2}[T ](\d{2}):(\d{2})', s)
    if m:
        minutes = int(m.group(1)) * 60 + int(m.group(2))
        if minutes:
            marks['clock'].add(minutes)
            marks['part'].add(_part_of(minutes))
    return marks


def strip_deadline_phrases(text, sent_date):
    """`text` without each "<cue> <date>" phrase (and the hour or part of day
    riding on it), so a deadline's own weekday, date or clock is never read
    as a statement about WHICH occurrence."""
    sent_date = _to_date(sent_date)
    spans = []
    for cm in _CUE_RE.finditer(text or ''):
        tail = text[cm.end():cm.end() + 60].split(';', 1)[0]
        end = None
        hits = date_reader.find_dates(tail, anchor=sent_date) if sent_date else []
        if hits:
            h = hits[0]
            if _PREFIX_OK_RE.match(tail[:h['start']]):
                end = cm.end() + h['start'] + len(h['raw'])
        else:
            rm = _REL_PHRASE_RE.match(tail)
            if rm:
                end = cm.end() + rm.end('p')
        if end is not None:
            tm = _TRAIL_RE.match(text[end:])
            if tm:
                end += tm.end()
            spans.append((cm.start(), end))
    out = text or ''
    for a, b in sorted(spans, reverse=True):
        out = out[:a] + ' ' + out[b:]
    return out


def _event_sentences(sentences, want):
    """Sentences that name this event (a distinctive word of the to-do or its
    event), plus the one before and after each: the stretch of the email that
    describes the occurrence(s)."""
    keep = set()
    for i, s in enumerate(sentences):
        if want & _tokens(s, set()):
            keep.update(j for j in (i - 1, i, i + 1) if 0 <= j < len(sentences))
    return [sentences[i] for i in sorted(keep)]


def occurrence_check(clause, task, event_title, event_day, event_start,
                     sent_date, sentences, kid_names=()):
    """None when the clause is provably about THIS to-do's occurrence, else
    'other_occurrence' (it names a day, time, session or ordinal the to-do /
    its event contradicts) or 'unbound_occurrence' (it carries a qualifier the
    to-do cannot be tied to, and the email describes more than one
    occurrence)."""
    core = strip_deadline_phrases(clause, sent_date)
    # An explicit day written in the clause outside its deadline phrase is the
    # occurrence's own day.
    # The FULL resolved date is compared, year included: "the museum trip on
    # November 7, 2027" is not the November 7, 2026 trip. A year-less date is
    # resolved from the email's own day (date_reader), and a resolution that
    # does not land on the saved event's day is held, never trusted.
    if event_day is not None:
        for h in date_reader.find_dates(core, anchor=_to_date(sent_date)):
            if h['date'][:10] != event_day.isoformat()[:10]:
                return 'other_occurrence'
    cm = occurrence_marks(core)
    own = _merge_marks(occurrence_marks(task), occurrence_marks(event_title),
                       _marks_from_start(event_start, event_day))
    kids = _kid_set(kid_names)
    want = (_tokens(task, kids) | _tokens(event_title, kids))
    near = None
    for kind in QUALIFIER_KINDS:
        if not cm[kind]:
            continue
        if own[kind]:
            if not (cm[kind] & own[kind]):
                return 'other_occurrence'
            continue
        if kind in SIBLING_KINDS:
            return 'unbound_occurrence'
        if near is None:
            near = _merge_marks(*(occurrence_marks(strip_deadline_phrases(s, sent_date))
                                  for s in _event_sentences(sentences, want)))
        if len(near[kind] | cm[kind]) > 1:
            return 'unbound_occurrence'
    return None


# A withdrawal can sit in the NEXT sentence: "Please RSVP by Nov 3. Disregard
# that instruction." / "That deadline was wrong." The sentences right after the
# one that gave the date are read too; one that takes something back and does
# not clearly talk about a DIFFERENT event holds the whole email.
FOLLOW_SENTENCES = 3
_FOLLOWUP_TAKEBACK_RE = re.compile(
    r"\b(?:never\s*mind|forget\s+(?:it|that|this|about)|please\s+ignore|"
    r"(?:is|are|was|were)\s+(?:no\s+longer|not)\s+(?:valid|needed|required|"
    r"applicable|in\s+effect)|void)\b", re.I)
_BACKREF_RE = re.compile(
    r"\b(?:that|this|it|those|these|them|above|previous|earlier|prior|former|"
    r"original|last)\b", re.I)


def later_withdrawal(sentences, index, task, event_title, kid_names=()):
    """The sentence within FOLLOW_SENTENCES after `sentences[index]` that takes
    that instruction back, else None. A takeback is a withdrawal / correction
    sentence (see _WITHDRAWN_RE), a "never mind", or a negation that points
    back ("you do not need to do that"). It is set aside only when it clearly
    describes ANOTHER kind of event (the bake sale was cancelled) and points
    back at nothing; an unclear reference holds."""
    kids = _kid_set(kid_names)
    own = _tokens(task, kids) | _tokens(event_title, kids)
    for s in sentences[index + 1:index + 1 + FOLLOW_SENTENCES]:
        takes_back = (is_withdrawn(s) or bool(_FOLLOWUP_TAKEBACK_RE.search(s))
                      or (is_negated(s) and bool(_BACKREF_RE.search(s))))
        if not takes_back:
            continue
        have = _tokens(s, kids)
        other_event = (have & EVENT_NOUNS) - own
        if other_event and not (have & own - EVENT_NOUNS):
            continue
        return s
    return None


# Which "why not" to show when nothing qualified (first one present wins).
_REASON_ORDER = ('not_a_statement', 'negated_or_optional', 'withdrawn_or_superseded',
                 'other_occurrence', 'unbound_occurrence', 'names_other_child',
                 'names_other_event', 'sentence_does_not_name_this_event')


def decide(task, current_deadline, event_date, email_text, sent_date,
           event_title='', kid_names=(), event_start=''):
    """What the source email proves about one to-do's deadline.

    Returns {'action': 'correct', 'new': 'YYYY-MM-DD', 'quote': sentence}
    or {'action': 'no_deadline_stated' | 'ambiguous' | 'already_right' |
    'skip', 'reason': ...}. Pure.

    A sentence that withdraws, corrects or supersedes an instruction never
    supplies a deadline, and any other date the email gives for the same
    obligation makes the whole email ambiguous ('conflicting_dates_in_source'
    or 'withdrawn_or_superseded'). A clause must also be provably about this
    to-do's own occurrence (see occurrence_check)."""
    cur = _to_date(current_deadline)
    ev = _to_date(event_date)
    sent = _to_date(sent_date)
    if cur is None or ev is None or sent is None:
        return {'action': 'skip', 'reason': 'missing_date_input'}

    body = strip_quoted(email_text)
    if not body:
        return {'action': 'no_deadline_stated', 'reason': 'empty_body'}
    task_groups = ask_groups(task)

    days = {}        # date -> first quoting sentence
    withdrawn = {}   # date|None -> first withdrawing sentence about this obligation
    why = {}         # reason -> first quoting sentence (nothing qualified)
    day_at = {}      # date -> index of the sentence that gave it
    sentences = split_sentences(body)
    for si, sentence in enumerate(sentences):
        negated = is_negated(sentence)
        retracted = is_withdrawn(sentence)
        for clause in clauses_of(sentence):
            if not has_ask_word(clause):
                continue
            if task_groups and not (task_groups & ask_groups(clause)):
                continue
            cued = deadline_days_in_sentence(clause, sent)
            if not cued and not retracted:
                continue
            problem = own_event_check(clause, task, event_title, kid_names)
            if problem:
                if cued:
                    why.setdefault(problem, sentence)
                continue
            if negated:
                if cued:
                    why.setdefault('negated_or_optional', sentence)
                continue
            if retracted:
                # Taking an instruction back about THIS obligation poisons the
                # email whichever occurrence the clause thinks it means.
                for day, _cue in (cued or [(None, '')]):
                    withdrawn.setdefault(day, sentence)
                continue
            problem = occurrence_check(clause, task, event_title, ev, event_start,
                                       sent, sentences, kid_names)
            if problem:
                why.setdefault(problem, sentence)
                continue
            if not is_authoritative(sentence):
                why.setdefault('not_a_statement', sentence)
                continue
            for day, _cue in cued:
                if day not in days:
                    days[day] = sentence
                    day_at[day] = si

    # The instruction may be taken back in the sentences right after it.
    for day, si in day_at.items():
        later = later_withdrawal(sentences, si, task, event_title, kid_names)
        if later:
            withdrawn.setdefault(day, later)

    if withdrawn:
        seen = {d for d in list(days) + list(withdrawn) if d is not None}
        quote = next(iter(withdrawn.values()))
        if len(seen) > 1:
            return {'action': 'ambiguous', 'reason': 'conflicting_dates_in_source',
                    'days': sorted(d.isoformat() for d in seen), 'quote': quote}
        return {'action': 'ambiguous', 'reason': 'withdrawn_or_superseded',
                'quote': quote}
    if not days:
        for reason in _REASON_ORDER:
            if reason in why:
                return {'action': 'ambiguous', 'reason': reason,
                        'quote': why[reason]}
        return {'action': 'no_deadline_stated', 'reason': 'no_ask_with_deadline'}
    if len(days) > 1:
        return {'action': 'ambiguous',
                'reason': 'several_deadlines',
                'days': sorted(d.isoformat() for d in days)}
    (day, quote), = days.items()
    if day == cur:
        return {'action': 'already_right', 'reason': 'matches_current',
                'quote': quote}
    if day < sent:
        return {'action': 'skip', 'reason': 'before_email_sent',
                'found': day.isoformat(), 'quote': quote}
    if day > ev:
        return {'action': 'skip', 'reason': 'after_event',
                'found': day.isoformat(), 'quote': quote}
    return {'action': 'correct', 'new': day.isoformat(), 'quote': quote}


# ---- gates -----------------------------------------------------------------

def quiet_window_ok(now_utc):
    """True inside 02:00-07:00 UTC, never inside 07:15-07:50."""
    mins = now_utc.hour * 60 + now_utc.minute
    if BACKUP_START_MIN <= mins < BACKUP_END_MIN:
        return False
    return QUIET_START_MIN <= mins < QUIET_END_MIN


def is_gmail_id(source_email_id):
    return bool(GMAIL_ID_RE.match(str(source_email_id or '').strip()))


def family_tz(user):
    """(zone name, ZoneInfo) for the family's own clock; Eastern only when
    users.timezone is missing or not a real zone."""
    from zoneinfo import ZoneInfo
    name = str((user or {}).get('timezone') or '').strip()
    for cand in (name, DEFAULT_TZ):
        if not cand:
            continue
        try:
            return cand, ZoneInfo(cand)
        except Exception:  # noqa: BLE001
            continue
    return 'UTC', _dt.timezone.utc


def today_in(tz_name):
    """The calendar day it is now for the family's zone."""
    try:
        from zoneinfo import ZoneInfo
        return _dt.datetime.now(ZoneInfo(tz_name or DEFAULT_TZ)).date()
    except Exception:  # noqa: BLE001
        return _dt.date.today()


def open_items_grace_days():
    """How many days past its deadline the REAL open-items query still lists
    an unfinished to-do (database.get_open_action_items). Read off that
    function's own default so the two can never drift apart."""
    try:
        import inspect
        import database
        p = inspect.signature(
            database.Database.get_open_action_items).parameters['overdue_grace_days']
        return int(p.default)
    except Exception:  # noqa: BLE001 - the value today; a miss never loosens the rule
        return 0


def kept_by_open_items_query(deadline_day, as_of):
    """True when get_open_action_items(as_of=...) lists an unfinished to-do
    with this deadline: its window starts at as_of minus the grace days."""
    return deadline_day >= as_of - _dt.timedelta(days=open_items_grace_days())


def stays_listed_for_next_letter(new_day, today):
    """A corrected deadline is only worth writing when the real query still
    lists the to-do on the NEXT letter day (today + 1). Anything sooner would
    make an unfinished obligation vanish from letters; a person decides."""
    return kept_by_open_items_query(new_day, today + _dt.timedelta(days=1))


# Columns beyond task + source email that are part of a to-do's identity
# (recorded at scan time when the table has them; checked again at write time).
IDENTITY_OPTIONAL = ('child_name', 'item_type')

# ---- candidates ------------------------------------------------------------

def _stem(w):
    if len(w) > 4 and w.endswith('ies'):
        return w[:-3] + 'y'
    if len(w) > 4 and w.endswith('s') and not w.endswith('ss'):
        return w[:-1]
    return w


def _tokens(text, kid_names):
    """Distinctive words (4+ letters, lightly stemmed) of `text`, without
    stopwords, ask words or the kids' first names."""
    out = set()
    for w in re.findall(r"[A-Za-z]+(?:'[A-Za-z]+)?", text or ''):
        w = re.sub(r"'s$", '', w.lower())
        if len(w) >= 4 and w not in STOPWORDS and w not in kid_names:
            out.add(_stem(w))
    return out


def _tokens_of(text, kid_names):
    return _tokens(text, _kid_set(kid_names))


def shares_distinctive_word(task, title, kid_names):
    return bool(_tokens_of(task, kid_names) & _tokens_of(title, kid_names))


def _columns(conn, table):
    # Portable (SQLite and Postgres): read the column names off an empty select.
    cur = conn.execute(f'SELECT * FROM {table} LIMIT 0')
    return {d[0] for d in (cur.description or ())}


def _newer_related(cand_task, cand_created, cand_source, own_event_id,
                   own_item_id, cand_day, other_items, other_events, kids):
    """Other saved rows about the same thing that are NEWER than the to-do
    (known creation time, later than its own) and came from a different
    email. They may be a later update the old email does not know about.
    Returns [{'kind','id','date','different_date'}]."""
    want = _tokens(cand_task, kids)
    if not want:
        return []
    need = min(2, len(want))
    out = []

    def newer(created):
        return bool(created) and ((not cand_created) or str(created) > str(cand_created))

    def other_source(src):
        return not (src and cand_source and str(src).strip() == str(cand_source).strip())

    for r in other_items:
        if r['item_id'] == own_item_id or not newer(r['created_at']) \
                or not other_source(r['source_email_id']):
            continue
        if len(want & _tokens(r['task'], kids)) >= need:
            d = str(r['deadline'] or '')[:10]
            out.append({'kind': 'todo', 'id': r['item_id'], 'date': d,
                        'different_date': bool(d) and d != cand_day})
    for r in other_events:
        if r['event_id'] == own_event_id or not newer(r['created_at']) \
                or not other_source(r['source_email_id']):
            continue
        if len(want & _tokens(r['title'], kids)) >= need:
            d = str(r['start_time'] or '')[:10]
            out.append({'kind': 'event', 'id': r['event_id'], 'date': d,
                        'different_date': bool(d) and d != cand_day})
    return out


def find_candidates(conn, user_id, today, kid_names=(), horizon_days=HORIZON_DAYS):
    """Read-only. Open ask-word to-dos whose deadline day (today .. +90 days)
    is the day of one of the same family's events that the to-do is about
    (two distinctive shared words, or one plus the same source email), with a
    Gmail-shaped source email id. Several matching events, or a newer saved
    row with a different date, are flagged 'pre' so no email is read for
    them. Returns (candidates, counts)."""
    conn.row_factory = _row_factory(conn)
    kids = _kid_set(kid_names)
    cols = _columns(conn, 'action_items')
    where = ["user_id = ?", "deadline IS NOT NULL", "deadline != ''",
             "substr(deadline,1,10) BETWEEN ? AND ?"]
    if 'done' in cols:
        where.append("COALESCE(done,0) = 0")
    if 'dismissed_at' in cols:
        where.append("dismissed_at IS NULL")
    if 'hidden_at' in cols:
        where.append("hidden_at IS NULL")
    created_sel = 'created_at' if 'created_at' in cols else 'NULL AS created_at'
    ident_cols = [c for c in IDENTITY_OPTIONAL if c in cols]
    ident_sel = ''.join(f', {c}' for c in ident_cols)
    last = today + _dt.timedelta(days=horizon_days)
    rows = conn.execute(
        f"SELECT item_id, task, deadline, source_email_id, {created_sel}{ident_sel} "
        "FROM action_items WHERE " + ' AND '.join(where) + " ORDER BY deadline",
        (user_id, today.isoformat(), last.isoformat())).fetchall()

    counts = {'open_in_window': len(rows), 'no_ask_word': 0,
              'non_gmail_source': 0, 'no_matching_event': 0,
              'several_matching_events': 0, 'newer_row_disagrees': 0}
    asked = []
    for r in rows:
        if not has_ask_word(r['task']):
            counts['no_ask_word'] += 1
            continue
        if not is_gmail_id(r['source_email_id']):
            counts['non_gmail_source'] += 1
            continue
        asked.append(r)
    if not asked:
        return [], counts

    ecols = _columns(conn, 'pending_events')
    days = sorted({str(a['deadline'])[:10] for a in asked})
    ewhere = ["user_id = ?", "substr(start_time,1,10) IN (%s)" % ','.join('?' * len(days))]
    if 'dismissed_at' in ecols:
        ewhere.append("dismissed_at IS NULL")
    if 'hidden_at' in ecols:
        ewhere.append("hidden_at IS NULL")
    esrc = 'source_email_id' if 'source_email_id' in ecols else 'NULL AS source_email_id'
    events = conn.execute(
        f"SELECT event_id, title, start_time, {esrc} FROM pending_events WHERE "
        + ' AND '.join(ewhere), (user_id, *days)).fetchall()
    by_day = {}
    for e in events:
        by_day.setdefault(str(e['start_time'])[:10], []).append(e)

    # Everything the family has saved, for the "did it move since" check.
    ecreated = 'created_at' if 'created_at' in ecols else 'NULL AS created_at'
    other_events = conn.execute(
        f"SELECT event_id, title, start_time, {ecreated}, {esrc} FROM pending_events "
        "WHERE user_id = ?", (user_id,)).fetchall()
    other_items = conn.execute(
        f"SELECT item_id, task, deadline, {created_sel}, source_email_id "
        "FROM action_items WHERE user_id = ?", (user_id,)).fetchall()

    out = []
    for a in asked:
        day = str(a['deadline'])[:10]
        want = _tokens(a['task'], kids)
        matches = []
        for e in by_day.get(day, []):
            shared = want & _tokens(e['title'], kids)
            same_src = bool(e['source_email_id']) and (
                str(e['source_email_id']).strip() == str(a['source_email_id']).strip())
            if len(shared) >= 2 or (len(shared) >= 1 and same_src):
                matches.append(e)
        if not matches:
            counts['no_matching_event'] += 1
            continue
        cand = {'item_id': a['item_id'], 'task': a['task'],
                'deadline': a['deadline'],
                'source_email_id': str(a['source_email_id']).strip(),
                'event_id': matches[0]['event_id'],
                'event_title': matches[0]['title'],
                'event_start': str(matches[0]['start_time'] or ''),
                'event_date': day, 'pre': None, 'conflicts': [],
                'superseded': [],
                'identity': {'task': a['task'],
                             'source_email_id': str(a['source_email_id']).strip(),
                             **{c: a[c] for c in ident_cols}}}
        if len(matches) > 1:
            counts['several_matching_events'] += 1
            cand['pre'] = ('ambiguous', 'several_matching_events')
        else:
            related = _newer_related(
                a['task'], a['created_at'], a['source_email_id'],
                cand['event_id'], a['item_id'], day, other_items, other_events,
                kids)
            cand['superseded'] = related
            cand['conflicts'] = [r for r in related if r['different_date']]
            if cand['conflicts']:
                counts['newer_row_disagrees'] += 1
            elif related:
                counts['possibly_superseded'] = counts.get('possibly_superseded', 0) + 1
        out.append(cand)
    return out, counts


def _row_factory(conn):
    import sqlite3
    return sqlite3.Row


# Said on every report and every row: the scan reads only the email each to-do
# was saved from, so "no change needed" or "change to X" is never an all-clear.
LIMITS = (
    'Only the ORIGINAL email each to-do was saved from was read. Later emails '
    '(an extension, a cancellation, a reply) were NOT checked, so a proposed '
    'date is a suspect for review, never an approved edit.',
    'A corrected to-do stays in letters through its corrected deadline and '
    'then leaves them the next day (the existing rule that a past-deadline '
    'to-do is not listed), so each correction shortens how long it shows.',
    'An unanswered RSVP is NOT kept on the to-do list after its deadline '
    '(founder decision 2026-10-29): the event itself keeps showing as an '
    'ordinary event. Each correction row states whether its event is returned '
    'by the same stored-event query the letter uses, as of the day after the '
    'corrected deadline; if it is not, the row is held for a person.',
    'UNDO CANNOT TELL WHO WROTE THE CURRENT VALUE LAST. The to-do list has no '
    'edit-time column and not every edit path leaves a trace, so if a parent '
    'changes a corrected deadline and later sets it back to the very value this '
    'run wrote, undo would still restore the old value over her choice. Undo '
    'therefore refuses to execute unless force_undo_unverified=1 is passed '
    'after a person has read the would-restore rows.',
)

def _same_title(a, b):
    return ' '.join(str(a or '').lower().split()) == ' '.join(str(b or '').lower().split())


def _selected_for_next_letter(db, user_id, event_id, title, day, new_day):
    """Run the query the letter itself uses for stored events
    (`get_week_ahead_events`, then `build_remember_block`'s own title / window /
    cap rules) as of the day AFTER the corrected deadline, and say whether this
    event is in what comes back. That query drops hidden and dismissed rows,
    rows labelled for a child the family has not registered, and rows outside
    the window, so a stored row existing proves nothing. Returns
    (ok, why). Fails closed."""
    as_of = new_day + _dt.timedelta(days=1)
    days_out = (day - as_of).days
    try:
        import oneshot_digest as od
        horizon = int(od.REMEMBER_EVENT_HORIZON_DAYS)
        cap = int(od.REMEMBER_OPEN_CAP)
    except Exception:  # noqa: BLE001 - cannot read the letter's own rules
        return False, 'letter_rules_unreadable'
    # Wide enough to reach the event itself, so a far-off event is judged by
    # the filters, not by being far away today.
    ask = max(horizon, days_out + 1)
    try:
        rows = list(db.get_week_ahead_events(
            user_id, as_of=as_of.isoformat(), horizon_days=ask) or [])
    except Exception as e:  # noqa: BLE001 - fail closed
        return False, f'selection_unreadable:{type(e).__name__}'
    pos = 0
    for ev in rows:
        if not str(ev.get('title') or '').strip():
            continue
        ev_day = str(ev.get('start_time') or '')[:10]
        if days_out <= horizon:
            if not od._date_within_horizon(ev_day, as_of.isoformat(), horizon):
                continue
            pos += 1
        is_it = (str(ev.get('event_id') or '') == str(event_id or '') or
                 (ev_day == day.isoformat() and _same_title(ev.get('title'), title)))
        if is_it:
            if days_out <= horizon and pos > cap:
                return False, 'event_beyond_remember_cap'
            return True, ''
    return False, 'event_not_selected_next_letter'


_SELECTION_WHYS = ('event_not_selected_next_letter', 'event_beyond_remember_cap',
                   'letter_rules_unreadable')


def survival_reason(es):
    """The held reason for a failed event_survival: the selection failures keep
    their own name, everything else is 'no_event_row_survives'."""
    why = (es or {}).get('why') or ''
    if why in _SELECTION_WHYS or why.startswith('selection_unreadable'):
        return why
    return 'no_event_row_survives'


def event_survival(db, user_id, event_id, new_day):
    """Does the to-do's OWN event reach the next letters once the to-do's
    deadline moves to `new_day`? A corrected RSVP leaves the open-task list
    after its deadline (founder decision 2026-10-29: the party then shows as an
    ordinary event), so the event is what keeps the occasion in the letter.
    survives = the row exists, is not dismissed or hidden, its day is on or
    after the new deadline, AND the real stored-event selection the letter
    uses, run as of the day after the new deadline, returns it (so an event
    labelled for a child outside the family's roster is held, never relabelled
    or unhidden to pass). Read-only; any error is 'not survives'."""
    out = {'event_id': event_id, 'exists': False, 'listed_through': None,
           'survives': False, 'why': ''}
    try:
        with db._connection() as conn:
            cols = _columns(conn, 'pending_events')
            extra = [c for c in ('dismissed_at', 'hidden_at') if c in cols]
            sel = ', '.join(['start_time', 'title'] + extra)
            r = conn.execute(
                f"SELECT {sel} FROM pending_events WHERE event_id = ? AND user_id = ?",
                (event_id, user_id)).fetchone()
    except Exception as e:  # noqa: BLE001 - fail closed
        out['why'] = f'event_unreadable:{type(e).__name__}'
        return out
    if r is None:
        out['why'] = 'event_row_missing'
        return out
    out['exists'] = True
    day = _to_date(str(r[0] or '')[:10])
    if any(v for v in list(r)[2:]):
        out['why'] = 'event_dismissed_or_hidden'
    elif day is None:
        out['why'] = 'event_undated'
    elif day < new_day:
        out['why'] = 'event_before_new_deadline'
    elif day == new_day:
        # The event IS the deadline day: nothing remains to carry after it.
        out['listed_through'] = day.isoformat()
        out['survives'] = True
    else:
        ok, why = _selected_for_next_letter(db, user_id, event_id, r[1], day,
                                            new_day)
        if ok:
            out['listed_through'] = day.isoformat()
            out['survives'] = True
        else:
            out['why'] = why
    return out


# ---- the scan (read-only) ---------------------------------------------------

def new_run_id(now=None):
    now = now or _dt.datetime.utcnow()
    return now.strftime('%Y%m%d%H%M%S') + '-' + secrets.token_hex(3)


def _stamp(d):
    return d.strftime('%Y-%m-%dT%H:%M:%SZ')


def _save(store, run_id, state):
    store.set_json(REPORT_KEY.format(run_id=run_id), state)


def _sent_date_from(payload, tz):
    """Calendar day the email was sent, on the FAMILY's clock, from Gmail's
    own stamp."""
    raw = (payload or {}).get('internal_date') or ''
    try:
        stamp = _dt.datetime.strptime(raw, '%Y-%m-%dT%H:%M:%SZ').replace(
            tzinfo=_dt.timezone.utc)
    except ValueError:
        return None
    try:
        return stamp.astimezone(tz).date()
    except Exception:  # noqa: BLE001
        return stamp.date()


def _email_verdict(payload, status, user_id, user_email, gid):
    """(ok, failure_reason, skip_reason). A read that failed is a FAILURE of
    the audit; an email we must not judge (someone else's, the family's own,
    partial) is a plain skip."""
    if status != 200 or not isinstance(payload, dict) or not payload:
        code = payload.get('error') if isinstance(payload, dict) else ''
        return False, f'email_unreadable:{code or status}', None
    if str(payload.get('user_id') or user_id) != str(user_id) or \
            str(payload.get('gmail_id') or gid) != str(gid):
        return False, 'email_ownership_mismatch', None
    sender = str(payload.get('from') or '').lower()
    if user_email and user_email.lower() in sender:
        return True, None, 'own_message'
    if payload.get('body_truncated'):
        return True, None, 'incomplete_source:body_truncated'
    if payload.get('attachments'):
        return True, None, 'incomplete_source:has_attachments'
    return True, None, None


def run_cleanup(db, users, *, run_id, store, fetch_email, in_flight,
                now_fn=None, today_fn=None, max_reads=MAX_GMAIL_READS, log=print):
    """READ-ONLY scan: walk `users` one family at a time, one Gmail read at a
    time, and save a report of what each saved to-do's source email proves.
    Nothing is written to any customer table; `apply_report` does that, for
    one specific reviewed report.

    `fetch_email(db, user_id, user_email, gmail_id)` -> (payload, status),
    the light reader. `in_flight(db)` -> (count|None, error). `today_fn(tz)`
    -> the family's calendar day. Everything injected so tests need neither
    Gmail nor a database of digests. Logs carry counts and ids only."""
    now_fn = now_fn or _dt.datetime.utcnow
    today_fn = today_fn or today_in
    started = now_fn()
    state = {'run_id': run_id, 'status': 'running', 'execute': False,
             'started_at': _stamp(started), 'finished_at': None,
             'expires_at': _stamp(started + _dt.timedelta(days=REPORT_TTL_DAYS)),
             'reads': 0, 'users_total': len(users), 'users_done': 0,
             'families_checked': 0, 'families_failed': 0,
             'failed_families': [], 'counts': {}, 'candidate_counts': {},
             'rows': [], 'stopped_reason': '',
             'later_emails_checked': False, 'limits': list(LIMITS)}
    _save(store, run_id, state)
    email_cache = {}   # (user_id, gmail_id) -> (payload, status)

    def stop(reason):
        state['status'] = reason
        state['stopped_reason'] = reason
        state['finished_at'] = _stamp(now_fn())
        state['summary'] = summary_line(state)
        _save(store, run_id, state)
        log(f'[todo-deadline-cleanup] run={run_id} stopped={reason} '
            f'reads={state["reads"]} rows={len(state["rows"])}')
        return state

    def gate():
        """Reason to stop before a Gmail read, or ''."""
        if not quiet_window_ok(now_fn()):
            return 'outside_quiet_window'
        n, err = in_flight(db)
        if err or n is None or n > 0:
            return 'paused_for_letters'
        if state['reads'] >= max_reads:
            return 'read_cap_reached'
        return ''

    def tally(decision):
        state['counts'][decision] = state['counts'].get(decision, 0) + 1

    for user in users:
        user_id, user_email = user['id'], user.get('email') or ''
        tz_name, tz = family_tz(user)
        today = today_fn(tz_name)
        failures = set()
        try:
            with db._connection() as conn:
                kids = [c.get('name') for c in db.get_user_children(user_id)]
                cands, ccounts = find_candidates(conn, user_id, today, kids)
        except Exception as e:  # noqa: BLE001 - one family never stops the run
            log(f'[todo-deadline-cleanup] run={run_id} user={user_id} '
                f'candidates_failed={type(e).__name__}')
            state['failed_families'].append(
                {'user_id': user_id, 'user_email': user_email,
                 'reasons': [f'candidates_failed:{type(e).__name__}']})
            state['families_failed'] += 1
            state['users_done'] += 1
            _save(store, run_id, state)
            continue
        for k, v in ccounts.items():
            state['candidate_counts'][k] = state['candidate_counts'].get(k, 0) + v

        for c in cands:
            gid = c['source_email_id']
            row = {'user_email': user_email, 'user_id': user_id, 'tz': tz_name,
                   'item_id': c['item_id'], 'task': c['task'],
                   'event_id': c['event_id'],
                   'old_deadline': c['deadline'], 'event_title': c['event_title'],
                   'event_date': c['event_date'], 'gmail_id': gid,
                   'new_deadline': None, 'quote': '',
                   'identity': c['identity'], 'later_updates_checked': False,
                   'possibly_superseded': c['superseded']}
            if c['pre']:
                row.update(decision=c['pre'][0], reason=c['pre'][1])
            else:
                key = (user_id, gid)
                if key not in email_cache:
                    reason = gate()
                    if reason:
                        return stop(reason)
                    try:
                        email_cache[key] = fetch_email(db, user_id, user_email, gid)
                    except Exception as e:  # noqa: BLE001
                        email_cache[key] = (
                            {'error': f'fetch_raised:{type(e).__name__}'}, 502)
                    state['reads'] += 1
                payload, status = email_cache[key]
                ok, failure, skip = _email_verdict(payload, status, user_id,
                                                   user_email, gid)
                sent = _sent_date_from(payload, tz) if ok else None
                if not ok:
                    failures.add(failure)
                    row.update(decision='skip', reason=failure)
                elif skip:
                    row.update(decision='incomplete_source'
                               if skip.startswith('incomplete') else 'skip',
                               reason=skip)
                elif sent is None:
                    failures.add('email_unreadable:no_sent_date')
                    row.update(decision='skip', reason='email_unreadable:no_sent_date')
                else:
                    d = decide(c['task'], c['deadline'], c['event_date'],
                               payload.get('body') or '', sent,
                               event_title=c['event_title'], kid_names=kids,
                               event_start=c.get('event_start', ''))
                    row.update(decision=d['action'], reason=d.get('reason', ''),
                               quote=d.get('quote', ''))
                    if d['action'] == 'correct':
                        new_day = _to_date(d['new'])
                        if not stays_listed_for_next_letter(new_day, today):
                            # The open-task list would stop listing this
                            # unfinished to-do before the parent can act, so
                            # nothing is written; a person decides.
                            row.update(decision='correct_but_past',
                                       reason='proven_deadline_too_soon_to_keep_listed',
                                       proposed_deadline=d['new'])
                        elif c['conflicts']:
                            row.update(decision='needs_review',
                                       reason='newer_saved_row_disagrees',
                                       proposed_deadline=d['new'],
                                       conflicts=c['conflicts'])
                        elif c['superseded']:
                            row.update(decision='needs_review',
                                       reason='possibly_superseded',
                                       proposed_deadline=d['new'])
                        else:
                            es = event_survival(db, user_id, c['event_id'], new_day)
                            row['event_survives'] = es
                            if not es['survives']:
                                # The to-do leaves the list after its deadline
                                # BY DESIGN (the party shows as an event). If
                                # there is no event row to carry it, nothing
                                # would show: a person decides.
                                row.update(decision='needs_review',
                                           reason=survival_reason(es),
                                           proposed_deadline=d['new'])
                            else:
                                row['new_deadline'] = d['new']
                                row['listed_through'] = d['new']
                                row['listing_shortened_days'] = (
                                    _to_date(c['event_date']) - new_day).days
            tally(row['decision'])
            state['rows'].append(row)
            if len(state['rows']) % 10 == 0:
                _save(store, run_id, state)
        if failures:
            state['failed_families'].append(
                {'user_id': user_id, 'user_email': user_email,
                 'reasons': sorted(failures)})
            state['families_failed'] += 1
        else:
            state['families_checked'] += 1
        state['users_done'] += 1
        _save(store, run_id, state)
        log(f'[todo-deadline-cleanup] run={run_id} user={user_id} '
            f'candidates={len(cands)} reads={state["reads"]} failed={bool(failures)}')

    state['status'] = 'incomplete' if state['failed_families'] else 'done'
    state['finished_at'] = _stamp(now_fn())
    state['summary'] = summary_line(state)
    _save(store, run_id, state)
    log(f'[todo-deadline-cleanup] run={run_id} {state["status"]} '
        f'reads={state["reads"]} families_checked={state["families_checked"]} '
        f'families_failed={state["families_failed"]} counts={state["counts"]}')
    return state


def summary_line(state):
    """One plain sentence a reviewer reads first. Always says later emails
    were not checked."""
    c = state.get('counts') or {}
    return (f'{c.get("correct", 0)} correction(s) proposed, '
            f'{c.get("needs_review", 0)} need a person, '
            f'{c.get("correct_but_past", 0)} held because the corrected day is '
            f'too soon to keep the to-do listed, {c.get("ambiguous", 0)} '
            f'uncertain. Families checked: {state.get("families_checked", 0)}, '
            f'failed: {state.get("families_failed", 0)}. '
            'Later emails were NOT checked: this is not an all-clear.')


# ---- report access ------------------------------------------------------------

def report_expired(report, now):
    exp = (report or {}).get('expires_at') or ''
    try:
        return now >= _dt.datetime.strptime(exp, '%Y-%m-%dT%H:%M:%SZ')
    except ValueError:
        return True   # no readable expiry: treat as expired


def report_for_view(store, run_id, now):
    """The saved report, with the family's quoted sentences blanked (and the
    blanking saved) once it has passed its deletion time."""
    report = store.get_json(REPORT_KEY.format(run_id=run_id), None)
    if report is None:
        return None
    if report_expired(report, now) and not report.get('expired'):
        for r in report.get('rows') or []:
            r['quote'] = ''
        report['expired'] = True
        store.set_json(REPORT_KEY.format(run_id=run_id), report)
    elif report_expired(report, now):
        for r in report.get('rows') or []:
            r['quote'] = ''
    return report


# ---- apply / undo: one compare-and-set UPDATE per row -------------------------
#
# Who wrote a value? A matching value alone proves nothing (a parent can type
# the same day), so every write leaves a durable OWNERSHIP RECORD in app_state
# (same database as action_items) committed in the SAME transaction as the
# deadline UPDATE: the UPDATE's compare-and-set and the record land together
# or not at all. Order of events for ONE row, so any interruption is recoverable:
#   1. the undo journal entry (state 'intent', with a random write token) is
#      written FIRST;
#   2. ONE transaction: the compare-and-set UPDATE, then (only if exactly one
#      row changed) the ownership record carrying the token; commit together;
#   3. the journal entry is marked 'applied' and the report row 'applied'.
# A retry that finds the row already holding the new value calls it 'recovered'
# ONLY when the committed ownership record for this run, item and token exists;
# otherwise it is changed_since_scan and is never touched. Undo is one
# transaction too: it restores only while the ownership record still exists
# (the UPDATE requires it) and deletes the record as it restores.

_GUARD = ("COALESCE(done,0) = 0 AND dismissed_at IS NULL AND hidden_at IS NULL")
_IDENTITY_COLS = ('task', 'source_email_id') + IDENTITY_OPTIONAL


def _identity_clause(identity):
    """(sql, params): every identity column the scan recorded must still be
    exactly that. NULL and '' compare equal."""
    if not identity or 'task' not in identity or 'source_email_id' not in identity:
        return None, ()
    sql, params = [], []
    for col in _IDENTITY_COLS:
        if col in identity:
            sql.append(f"COALESCE({col}, '') = ?")
            params.append('' if identity[col] is None else str(identity[col]))
    return ' AND '.join(sql), tuple(params)


def _owner_value(token, old, new):
    return json.dumps({'token': token, 'old': old, 'new': new}, sort_keys=True)


_OWNER_UPSERT = (
    "INSERT INTO app_state (key, value, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP) "
    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
    "updated_at = excluded.updated_at")


def _cas_deadline(db, user_id, item_id, expect, new, identity, *,
                  own_write=None, require_own=None):
    """Move `deadline` from `expect` to `new` only if the row is still exactly
    what the scan saw (same task text, source email and other identity
    columns), unfinished, not dismissed and not hidden, all in ONE statement,
    so a parent's edit that lands first is never overwritten. True only when
    exactly one row changed. A blank new value is refused outright.

    `own_write=(key, value)`: write that ownership record in the SAME
    transaction, after the UPDATE succeeded (a failure of either rolls both
    back). `require_own=(key, value)`: the UPDATE only fires while that exact
    record exists, and the record is deleted in the same transaction."""
    if _to_date(new) is None:
        return False
    id_sql, id_params = _identity_clause(identity)
    if id_sql is None:
        return False
    sql = ("UPDATE action_items SET deadline = ? "
           "WHERE user_id = ? AND item_id = ? AND deadline = ? AND "
           + id_sql + " AND " + _GUARD)
    params = [new, user_id, item_id, expect, *id_params]
    if require_own:
        sql += (" AND EXISTS (SELECT 1 FROM app_state "
                "WHERE key = ? AND value = ?)")
        params += list(require_own)
    with db._connection() as conn:
        cur = conn.execute(sql, tuple(params))
        if cur.rowcount != 1:
            return False
        if own_write:
            conn.execute(_OWNER_UPSERT, tuple(own_write))
        if require_own:
            conn.execute("DELETE FROM app_state WHERE key = ? AND value = ?",
                         tuple(require_own))
        return True


def _read_owner(db, key):
    with db._connection() as conn:
        r = conn.execute("SELECT value FROM app_state WHERE key = ?",
                         (key,)).fetchone()
    return None if r is None else r[0]


def _owned_by_entry(db, run_id, user_id, item_id, entry):
    """(key, raw value) when the committed ownership record for this run and
    item matches the journal entry's token, old and new value; else None."""
    if not entry or not entry.get('token'):
        return None
    key = OWNER_KEY.format(run_id=run_id, user_id=user_id, item_id=item_id)
    raw = _read_owner(db, key)
    if raw is None:
        return None
    try:
        rec = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if rec.get('token') == entry['token'] and rec.get('old') == entry.get('old') \
            and rec.get('new') == entry.get('new'):
        return key, raw
    return None


def _current_row(db, user_id, item_id, identity):
    """The row as it is now: deadline, identity columns and open state."""
    cols = [c for c in _IDENTITY_COLS if c in (identity or {})]
    sel = ', '.join(['deadline'] + cols + ['done', 'dismissed_at', 'hidden_at'])
    with db._connection() as conn:
        r = conn.execute(
            f"SELECT {sel} FROM action_items WHERE item_id = ? AND user_id = ?",
            (item_id, user_id)).fetchone()
    if r is None:
        return None
    vals = list(r)
    out = {'deadline': vals[0]}
    for i, c in enumerate(cols):
        out[c] = vals[1 + i]
    out['done'], out['dismissed_at'], out['hidden_at'] = vals[-3:]
    return out


def _changed_field(cur, identity):
    """Name of the first thing that differs from what the scan saw, or ''."""
    for col in _IDENTITY_COLS:
        if col in (identity or {}):
            if ('' if cur.get(col) is None else str(cur[col])) != \
                    ('' if identity[col] is None else str(identity[col])):
                return col
    if cur.get('done') or cur.get('dismissed_at') or cur.get('hidden_at'):
        return 'state'
    return ''


def _write_gate(db, now_fn, in_flight):
    if not quiet_window_ok(now_fn()):
        return 'outside_quiet_window'
    n, err = in_flight(db)
    if err or n is None or n > 0:
        return 'paused_for_letters'
    return ''


def _journal(store, run_id):
    return store.get_json(UNDO_KEY.format(run_id=run_id), []) or []


def _journal_entry(store, run_id, user_id, item_id):
    for e in _journal(store, run_id):
        if e['user_id'] == user_id and e['item_id'] == item_id:
            return e
    return None


def _log_intent(store, run_id, entry):
    """Write the undo entry BEFORE the row is touched. An entry already there
    for the same change is kept as it is (never downgraded)."""
    existing = _journal_entry(store, run_id, entry['user_id'], entry['item_id'])
    if existing and existing.get('old') == entry['old'] \
            and existing.get('new') == entry['new'] and existing.get('token'):
        return existing
    log_ = [e for e in _journal(store, run_id)
            if not (e['user_id'] == entry['user_id'] and e['item_id'] == entry['item_id'])]
    log_.append(entry)
    store.set_json(UNDO_KEY.format(run_id=run_id), log_)
    return entry


def _set_state(store, run_id, user_id, item_id, state):
    key = UNDO_KEY.format(run_id=run_id)
    log_ = _journal(store, run_id)
    for e in log_:
        if e['user_id'] == user_id and e['item_id'] == item_id:
            e['state'] = state
    store.set_json(key, log_)


def _drop_unapplied_intent(store, run_id, db, user_id, item_id, entry):
    """Remove an 'intent' entry whose write did not happen. NEVER removes one
    whose committed ownership record exists: that write happened, so it is
    marked applied instead. A row that merely holds the same value is not
    proof (a parent can type it). Returns 'dropped' | 'applied'."""
    if _owned_by_entry(db, run_id, user_id, item_id, entry):
        _set_state(store, run_id, user_id, item_id, 'applied')
        return 'applied'
    key = UNDO_KEY.format(run_id=run_id)
    store.set_json(key, [e for e in _journal(store, run_id)
                         if not (e['user_id'] == user_id and e['item_id'] == item_id
                                 and e.get('state') == 'intent')])
    return 'dropped'


def _apply(db, store, run_id, user_id, row, info=None):
    """Write one reviewed correction. Returns True (written now), 'recovered'
    (an earlier interrupted run already wrote it; recorded, journal kept),
    'changed_since_scan', or 'blank_deadline_refused'. `info` (a dict)
    receives {'changed': <field>} for a changed_since_scan."""
    info = info if info is not None else {}
    new, old = row.get('new_deadline'), row.get('old_deadline')
    identity = row.get('identity') or {}
    if _to_date(new) is None or not old:
        return 'blank_deadline_refused'
    if _identity_clause(identity)[0] is None:
        info['changed'] = 'identity_not_recorded'
        return 'changed_since_scan'
    item_id = row['item_id']
    cur = _current_row(db, user_id, item_id, identity)
    if cur is None:
        info['changed'] = 'row_missing'
        return 'changed_since_scan'
    entry = _journal_entry(store, run_id, user_id, item_id)

    if str(cur['deadline'] or '') == str(new):
        # Already holds the new value. Ours only if the committed ownership
        # record says this run put it there and nothing else about the row
        # has moved; a matching value alone is someone else's edit.
        field = _changed_field(cur, identity)
        if entry and entry.get('old') == old and entry.get('new') == new \
                and not field \
                and _owned_by_entry(db, run_id, user_id, item_id, entry):
            _set_state(store, run_id, user_id, item_id, 'applied')
            return 'recovered'
        info['changed'] = field or 'deadline'
        return 'changed_since_scan'

    if str(cur['deadline'] or '') != str(old):
        info['changed'] = 'deadline'
        return 'changed_since_scan'
    field = _changed_field(cur, identity)
    if field:
        info['changed'] = field
        return 'changed_since_scan'

    entry = _log_intent(store, run_id, {
        'user_id': user_id, 'item_id': item_id, 'old': old, 'new': new,
        'identity': identity, 'state': 'intent', 'token': secrets.token_hex(8)})
    own = (OWNER_KEY.format(run_id=run_id, user_id=user_id, item_id=item_id),
           _owner_value(entry['token'], old, new))
    if _cas_deadline(db, user_id, item_id, old, new, identity, own_write=own):
        try:
            _set_state(store, run_id, user_id, item_id, 'applied')
        except Exception:  # noqa: BLE001 - the 'intent' entry still undoes it
            pass
        return True
    if _drop_unapplied_intent(store, run_id, db, user_id, item_id,
                              entry) == 'applied':
        return 'recovered'
    info['changed'] = 'row_changed_during_write'
    return 'changed_since_scan'


def apply_report(db, store, run_id, *, in_flight, now_fn=None, today_fn=None,
                 log=print):
    """Apply ONE previously reviewed dry-run report: only its 'correct' rows,
    never a fresh scan. Needs the report to be complete ('done') and not
    expired; every write waits for the quiet window and no letter in flight,
    and re-checks that the new day still keeps the to-do listed for the
    family. The report is saved after every row so a retry resumes."""
    now_fn = now_fn or _dt.datetime.utcnow
    today_fn = today_fn or today_in
    report = store.get_json(REPORT_KEY.format(run_id=run_id), None)
    if report is None:
        return {'error': 'no such run'}
    if report_expired(report, now_fn()):
        return {'error': 'report_expired'}
    if report.get('status') != 'done':
        return {'error': f'report_not_complete:{report.get("status")}'}
    out = {'run_id': run_id, 'applied': 0, 'recovered': 0, 'skipped': 0,
           'stopped': '', 'rows': []}
    for r in report.get('rows') or []:
        if r.get('decision') != 'correct' or not r.get('new_deadline'):
            continue
        res = {'item_id': r['item_id'], 'user_id': r['user_id']}
        if r.get('applied') is True:
            res['result'] = 'already_applied'
            out['skipped'] += 1
            out['rows'].append(res)
            continue
        reason = _write_gate(db, now_fn, in_flight)
        if reason:
            out['stopped'] = reason
            break
        new_day = _to_date(r['new_deadline'])
        if new_day is None or not stays_listed_for_next_letter(
                new_day, today_fn(r.get('tz'))):
            res['result'] = 'now_past'
            out['skipped'] += 1
            out['rows'].append(res)
            continue
        es = event_survival(db, r['user_id'], r.get('event_id') or
                            (r.get('event_survives') or {}).get('event_id'),
                            new_day)
        if not es['survives']:
            res['result'] = survival_reason(es)
            out['skipped'] += 1
            out['rows'].append(res)
            continue
        info = {}
        try:
            result = _apply(db, store, run_id, r['user_id'], r, info)
        except Exception as e:  # noqa: BLE001 - e.g. the journal could not be written
            res['result'] = f'journal_failed:{type(e).__name__}'
            out['rows'].append(res)
            out['stopped'] = res['result']
            break
        if result is True or result == 'recovered':
            r['applied'] = True
            res['result'] = 'applied' if result is True else 'already_applied'
            out['applied' if result is True else 'recovered'] += 1
            out['rows'].append(res)
            try:
                _save(store, run_id, report)
            except Exception as e:  # noqa: BLE001 - retry sees the row and the journal
                out['stopped'] = f'report_save_failed:{type(e).__name__}'
                break
            continue
        res['result'] = result
        if info.get('changed'):
            res['changed'] = info['changed']
        out['skipped'] += 1
        out['rows'].append(res)
    try:
        _save(store, run_id, report)
    except Exception as e:  # noqa: BLE001
        out['stopped'] = out['stopped'] or f'report_save_failed:{type(e).__name__}'
    log(f'[todo-deadline-cleanup] apply run={run_id} applied={out["applied"]} '
        f'recovered={out["recovered"]} skipped={out["skipped"]} '
        f'stopped={out["stopped"] or "no"}')
    return out


def undo_run(db, store, run_id, execute, *, in_flight=None, now_fn=None,
             log=print, force_undo_unverified=False):
    """Restore the old value for every row this run wrote, each by a
    compare-and-set that only fires if the deadline is still the value the run
    wrote AND the row is still the same to-do (task text, source email) the
    scan saw, so a parent's later edit, done tap or dismissal wins. Executing
    needs the same quiet window and no-letters-in-flight gate as apply.

    LIMIT (see LIMITS): the compare-and-set proves the value and the run's
    ownership record, not that this run is still the LATEST writer. A parent's
    edit that returns to the run's value is invisible (the table has no
    revision column and not every edit path leaves a trace), so executing
    needs `force_undo_unverified=True`; without it the rows are refused and a
    dry run lists them as needing the override."""
    entries = store.get_json(UNDO_KEY.format(run_id=run_id), None)
    if entries is None:
        return {'error': 'no undo log for that run'}
    now_fn = now_fn or _dt.datetime.utcnow
    if execute and in_flight is None:
        return {'error': 'gate_missing'}
    out = {'run_id': run_id, 'execute': bool(execute), 'entries': len(entries),
           'restored': 0, 'skipped': 0, 'stopped': '', 'rows': [],
           'force_undo_unverified': bool(force_undo_unverified),
           'limit': LIMITS[-1]}
    for e in entries:
        row = {'item_id': e['item_id'], 'user_id': e['user_id'],
               'restore_to': e['old']}
        identity = e.get('identity') or {}
        cur = _current_row(db, e['user_id'], e['item_id'], identity)
        row['current'] = None if cur is None else cur['deadline']
        holds_new = cur is not None and str(cur['deadline'] or '') == str(e['new'])
        field = '' if cur is None else _changed_field(cur, identity)
        if e.get('state') == 'undone' or (
                cur is not None and str(cur['deadline'] or '') == str(e['old'])):
            row['result'] = ('already_restored' if e.get('state') == 'undone'
                             else 'never_applied' if e.get('state') == 'intent'
                             else 'already_at_old_value')
            out['skipped'] += 1
        elif field or not holds_new:
            row['result'] = 'skipped_changed_since'
            out['skipped'] += 1
        else:
            owned = _owned_by_entry(db, run_id, e['user_id'], e['item_id'], e)
            if not owned:
                # The row holds the value, but no committed write of this run
                # put it there: it is the parent's (or someone's) own edit.
                row['result'] = 'skipped_not_written_by_this_run'
                out['skipped'] += 1
            elif not execute:
                row['result'] = 'would_restore'
                row['requires_force_undo_unverified'] = True
            elif not force_undo_unverified:
                row['result'] = 'refused_undo_unverified'
                out['skipped'] += 1
            else:
                reason = _write_gate(db, now_fn, in_flight)
                if reason:
                    out['stopped'] = reason
                    break
                if _cas_deadline(db, e['user_id'], e['item_id'], e['new'],
                                 e['old'], identity, require_own=owned):
                    row['result'] = 'restored'
                    out['restored'] += 1
                    try:
                        _set_state(store, run_id, e['user_id'], e['item_id'],
                                   'undone')
                    except Exception:  # noqa: BLE001 - CAS makes a second undo a no-op
                        pass
                else:
                    row['result'] = 'skipped_changed_since'
                    out['skipped'] += 1
        out['rows'].append(row)
    log(f'[todo-deadline-cleanup] undo run={run_id} execute={bool(execute)} '
        f'restored={out["restored"]} skipped={out["skipped"]} '
        f'stopped={out["stopped"] or "no"}')
    return out
