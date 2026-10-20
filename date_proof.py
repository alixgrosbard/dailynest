"""Every date in a letter must be written in the email it came from.

Founder 2026-09-30: "DAILY NEST MUST NEVER GET A DATE WRONG. That is the
absolute bare minimum of things it must do well."

Two rows from the Business Report for 2026-09-28, both read off the
delivered Resend HTML of 2026-09-28 and 2026-09-29 (Pace Academy):

  * Lindsay Britt: "Pace Academy: Noble Knights' Day" on Sat Oct 3, with a
    "Wear Noble Knights T-shirts" to-do due Oct 3. The school's day is
    Thursday Oct 22, and the same letter ALSO carried "LS Noble Knights'
    Day" on Oct 22 from the school's own calendar.
  * Jkorver: "Complete the Fathers & Special Friends Day Google Form" due
    Wed Oct 7. Oct 7 is the EVENT. The form was due Sep 30 (Lindsay's
    letter, same school, same week, carried the right Sep 30 deadline).

The writer is a model. It copied a date that was in the mail but belonged
to something else, and nothing downstream asked whether the email says
that date for this row. This module asks, row by row, in code:

  1. Find the sentences of the source email that name this row (the same
     two-distinctive-word matcher `missing_dates` uses to FILL a date).
  2. A to-do whose sentence says "by / due / deadline / no later than /
     until <date>" has that date as its deadline. One such date and the
     row says something else: the row takes the stated deadline.
  3. An event (or a to-do with no stated deadline) whose sentences state
     a date: the row's date must be one of them. It is not, the row's
     date is written nowhere else in the email, and the sentences state
     exactly one date: the row takes that date. It is not and the
     picture is ambiguous: the row keeps its words and loses the date
     ("date to confirm"), unless another row in the same letter says the
     same fact on the stated date, which corroborates the correction.
  4. No sentence names the row: the date must at least appear somewhere
     in the email (any spelling date_reader can read, a range it falls
     inside, a relative day resolved against the email's own send date,
     a weekday named within two weeks of that send date). It does not:
     the row loses the date.

Never invents: a correction is always a date the email itself states on
the row's own words. An undated row is annoying; a wrong date sends a
parent to the wrong place on the wrong day. When this module cannot tell,
it leaves the row exactly as the writer wrote it and counts it.

Rows copied from the family's store whose email is no longer in today's
window are re-checked against the ORIGINAL email, fetched by its exact
id (bounded: `MAX_FETCHES` per letter, one at a time, inside
`FETCH_BUDGET_SECONDS`). A
fetched original has no attachment text, so a date merely ABSENT from it
proves nothing and is left alone; only a date the body contradicts is
changed. That is how a wrong date already sitting in the store gets fixed
the next morning instead of riding forward forever.

Skipped: a date a parent set, a curated row, a published-calendar row
(the calendar is the authority), a row whose source is a machine
round-up (its own module owns that), and a row with no source email.

LETTER_DATE_PROOF: unset = shadow since 2026-10-05; `1` acts. Shadow = the pre-proof letter
byte for byte (the proof still runs in shadow and logs what it would have
done). SUNSET: permanent rule; retire the switch after two clean fleet
weeks with no wrong date in the Business Report's review findings and no
parent reporting a lost date.
"""

import os
import re
import threading
import time
import contextvars
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta

from date_reader import _MONTH_ALT, find_dates, parse_range, to_iso
from missing_dates import _email_day, _line_matches, _parse_day, _source_text
from roundup_source import distinctive_tokens, is_roundup

MAX_FETCHES = 30
FETCH_BUDGET_SECONDS = 45.0
# One at a time: every fetch refreshes the family's Google token, and two
# refreshes racing on one account is how a token write gets lost.
FETCH_WORKERS = 1
WEEKDAY_PROXIMITY_DAYS = 14
_CACHE_MAX = 500

_WEEKDAYS = ('monday', 'tuesday', 'wednesday', 'thursday', 'friday',
             'saturday', 'sunday')

# A deadline cue sitting right in front of a date. Between the cue and the
# date only a weekday, a clock time, "on", "the end of (the day)" or a
# colon may appear, so "Stop by the table on Oct 7" is NOT a deadline.
_CUE_TAIL_RE = re.compile(
    r"(?i)\b(?:due|deadline|by|no\s+later\s+than|before|until|closes?|"
    r"closing|submit(?:ted)?\s+by|return(?:ed)?\s+by|rsvp\s+by)\b"
    r"(?:\s*[:\-–—]\s*|\s+|,\s*)"
    r"(?:(?:the\s+end\s+of\s+(?:the\s+)?(?:day\s+)?(?:on\s+)?)|"
    r"(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?\.?,?\s+)|"
    r"(?:\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?,?\s+(?:on\s+)?)|"
    r"(?:noon|midnight),?\s+(?:on\s+)?|"
    r"(?:on\s+))*$")

# Abbreviation dots that would otherwise end a "sentence" in the middle of
# "Wed. Oct. 7". date_reader reads "Oct 7" without the dot.
_ABBREV_DOT_RE = re.compile(
    r'(?i)\b(jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|mon|tue|tues|'
    r'wed|thu|thur|thurs|fri|sat|sun|mr|mrs|ms|dr|st|a\.m|p\.m)\.')
_SENTENCE_SPLIT_RE = re.compile(r'(?<=[.!?])\s+(?=[A-Z"“])|\s+[•|·]\s+|\n+')
_ORDINAL_RE = re.compile(r'\b(\d{1,2})(?:st|nd|rd|th)\b', re.I)
_LOOSE_MD_RE = re.compile(r'\b(\d{1,2})[.\-](\d{1,2})\b')
_RECUR_RE = re.compile(r'(?i)\b(?:every|each|weekly|mondays|tuesdays|'
                       r'wednesdays|thursdays|fridays|saturdays|sundays)\b')
_RELATIVE_RE = re.compile(
    r'(?i)\b(?:today|tonight|tomorrow|this\s+weekend|'
    r'(?:this|next|coming)\s+(?:monday|tuesday|wednesday|thursday|friday|'
    r'saturday|sunday))\b')


def enabled():
    """LETTER_DATE_PROOF. Unset = SHADOW (logs only, letter untouched);
    `1` = act. Flipped 2026-10-05: acting moved two of Jen Himmel's January
    ski lessons onto a past day and erased ~70 real dates, which then
    vanished from letters. Render's env-var cap is full, so the safe value
    lives here."""
    raw = (os.environ.get('LETTER_DATE_PROOF') or '').strip().lower()
    return raw in ('1', 'true', 'yes', 'on')


# ----------------------------------------------------------------- reading

# Reply-chain and forwarded-message header lines carry a date that is the
# day somebody WROTE, never the day of anything ("On Mon, Sep 21, 2026 at
# 3:00 PM Coach Smith wrote:"). They are dropped before reading.
_HEADER_LINE_RE = re.compile(
    r'(?im)^\s*(?:>\s*)*(?:on\s.{4,200}\bwrote:\s*$|'
    r'(?:from|sent|date|to|cc|subject):\s.*$|-{3,}\s*forwarded message\s*-{3,}.*$)')
_QUOTE_PREFIX_RE = re.compile(r'(?m)^\s*(?:>\s*)+')
# "Oct 3, 10, 17 and 24" / "October 3rd, 10th & 17th": one month, many days.
_DAY_LIST_RE = re.compile(
    r'(?i)\b(' + _MONTH_ALT + r')\.?\s+(\d{1,2})(?:st|nd|rd|th)?'
    r'((?:\s*(?:,|and|&|,\s*and)\s*\d{1,2}(?:st|nd|rd|th)?\b)+)')
_RANGE_GAP_RE = re.compile(
    r'(?i)^\W*(?:-|–|—|to|through|thru|until|till)\W*'
    r'(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?\.?,?\s*)?$')
# Words that tie a day to something other than a written date: a weekday,
# a holiday ("the Saturday after Thanksgiving"), a series. A sentence with
# any of these can prove a date but never justify moving one.
_SOFT_RE = re.compile(
    r'(?i)\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|'
    r'mondays|tuesdays|wednesdays|thursdays|fridays|saturdays|sundays|'
    r'tues|thurs|every|each|weekly|\d{1,2}(?:st|nd|rd|th)|'
    r'today|tonight|tomorrow|weekend|next\s+week|this\s+week)\b')
_HOLIDAY_RE = re.compile(r'\b(?:[Aa]fter|[Bb]efore|[Ff]ollowing)\s+(?:the\s+)?[A-Z][a-z]+')
_WEEKDAY_BEFORE_DATE_RE = re.compile(
    r'(?i)\b(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?\.?,?\s*$')


def _is_soft(sentence, hits):
    """A day word that is NOT just the weekday printed in front of a date."""
    keep, pos = [], 0
    for _, start, end, _ in hits:
        head = sentence[pos:start]
        keep.append(_WEEKDAY_BEFORE_DATE_RE.sub('', head))
        pos = end
    keep.append(sentence[pos:])
    rest = ' '.join(keep)
    return bool(_SOFT_RE.search(rest) or _HOLIDAY_RE.search(rest))


def _clean(text):
    text = _HEADER_LINE_RE.sub('', text or '')
    return _QUOTE_PREFIX_RE.sub('', text)


def _sentences(text):
    text = _ABBREV_DOT_RE.sub(lambda m: m.group(1), text or '')
    return [s.strip() for s in _SENTENCE_SPLIT_RE.split(text) if s and s.strip()]


def _day_of(value):
    return _parse_day(str(value or '')[:10])


def _abs_hits(sentence, anchor):
    """(day, start, end, cue_text) for every absolute date in the sentence.
    cue_text is the clause in front of a deadline cue, '' when uncued."""
    out = []
    prev_end = None
    for hit in find_dates(sentence, anchor=anchor):
        day = _day_of(hit.get('date'))
        if day is None:
            continue
        start = hit.get('start', 0)
        before = sentence[:start]
        # "open Oct 6 until Oct 9" is a range, not a deadline of Oct 9.
        in_range = (prev_end is not None and
                    bool(_RANGE_GAP_RE.match(sentence[prev_end:start])))
        prev_end = start + len(hit.get('raw') or '')
        cue = None if in_range else _CUE_TAIL_RE.search(before[-60:])
        clause = ''
        if cue:
            head = before[:len(before) - len(before[-60:]) + cue.start()]
            clause = re.split(r'[;()—–]|\s-\s|[.!?]\s', head)[-1]
            clause = (clause + ' ' + cue.group(0)).strip()
        out.append((day, start, start + len(hit.get('raw') or ''), clause))
    return out


def _range_days(sentence, hits, anchor):
    days = set()
    rng = parse_range(sentence, anchor=anchor)
    pairs = []
    if rng:
        pairs.append((_day_of(rng[0]), _day_of(rng[1])))
    for (d1, _, e1, _), (d2, s2, _, _) in zip(hits, hits[1:]):
        if _RANGE_GAP_RE.match(sentence[e1:s2]):
            pairs.append((d1, d2))
    for start, end in pairs:
        if start and end and start <= end and (end - start).days <= 120:
            days.update(start + timedelta(days=i)
                        for i in range((end - start).days + 1))
    return days


def _list_days(sentence, anchor):
    days = set()
    for m in _DAY_LIST_RE.finditer(sentence):
        month = m.group(1)
        for num in [m.group(2)] + re.findall(r'\d{1,2}', m.group(3)):
            day = _day_of(to_iso(f'{month} {num}', anchor=anchor))
            if day is not None:
                days.add(day)
    return days


def _relative_days(sentence, anchor):
    days = set()
    for m in _RELATIVE_RE.finditer(sentence):
        day = _day_of(to_iso(m.group(0), anchor=anchor))
        if day is not None:
            days.add(day)
    return days


class _Reading:
    """What one email says, sentence by sentence, as sets of days."""

    def __init__(self, email):
        self.anchor = _email_day(email)
        self.text = _clean(_source_text(email) + '\n' +
                           str(email.get('ics_prose') or ''))
        self.sentences = _sentences(self.text)
        anchor = self.anchor or date.today()
        self.per_sentence = []
        self.all_days = set()
        for s in self.sentences:
            hits = _abs_hits(s, anchor)
            extra = _range_days(s, hits, anchor) | _list_days(s, anchor)
            rel = _relative_days(s, anchor) if self.anchor else set()
            soft = _is_soft(s, hits) or bool(_list_days(s, anchor))
            self.per_sentence.append((s, hits, extra | rel, soft))
            self.all_days.update(h[0] for h in hits)
            self.all_days.update(extra)
            self.all_days.update(rel)
        low = self.text.lower()
        self.ordinals = {int(m.group(1)) for m in _ORDINAL_RE.finditer(self.text)}
        self.loose_md = {(int(a), int(b)) for a, b in _LOOSE_MD_RE.findall(self.text)}
        self.weekdays = {w for w in _WEEKDAYS if re.search(r'\b%ss?\b' % w, low)}
        self.recurs = bool(_RECUR_RE.search(self.text))

    def states(self, day):
        """Generous: does this email say this day in any readable way?"""
        if day in self.all_days:
            return True
        if (day.month, day.day) in self.loose_md:
            return True
        if day.day in self.ordinals and self.anchor and \
                abs((day - self.anchor).days) <= 60:
            return True
        wd = _WEEKDAYS[day.weekday()]
        if wd in self.weekdays:
            if self.recurs:
                return True
            if self.anchor and 0 <= (day - self.anchor).days <= WEEKDAY_PROXIMITY_DAYS:
                return True
        return False

    def about(self, title, action_words=frozenset(), title_tokens=frozenset()):
        """What the sentences naming this row say.

        own_cued: deadlines cued in a clause that carries this to-do's own
        admin verb/noun AND one of its own distinctive words (so "order
        your T-shirt by Oct 5" is not the deadline of "Wear your T-shirt").
        single: plain written dates. proof: every day those sentences
        support. soft: a weekday, holiday, series or list sits there."""
        own_cued, single, proof = set(), set(), set()
        soft = False
        for s, hits, extra, is_soft in self.per_sentence:
            if not _line_matches(s, title):
                continue
            soft = soft or is_soft
            for day, _, _, clause in hits:
                proof.add(day)
                if clause:
                    words = set(re.findall(r'[a-z0-9]+', clause.lower()))
                    if (words & action_words) and (words & title_tokens):
                        own_cued.add(day)
                    continue
                single.add(day)
            proof.update(extra)
        return own_cued, single, proof, soft


# ------------------------------------------------------------------ rules

def _title(row, kind):
    return str(row.get('title' if kind == 'event' else 'task') or '').strip()


def _date_key(kind):
    return 'date' if kind == 'event' else 'deadline'


# A to-do's own admin verb or object. Its deadline is the date cued by one
# of these ("complete the form by Sep 30"), never a date cued for some
# other ask in the same sentence ("order your T-shirt by Oct 5").
_ACTION_WORDS = frozenset({
    'form', 'forms', 'rsvp', 'order', 'signup', 'sign', 'register',
    'registration', 'pay', 'payment', 'return', 'submit', 'complete',
    'fill', 'permission', 'slip', 'application', 'apply', 'deposit', 'fee',
    'fees', 'book', 'reserve', 'purchase', 'buy', 'enroll', 'enrollment',
    'survey', 'questionnaire', 'waiver', 'upload', 'renew',
})


def _words(text):
    return set(re.findall(r'[a-z0-9]+', (text or '').lower()))


def _same_fact_titles(a, b):
    """Two titles naming the same thing: one's distinctive words are all
    in the other, and the other adds nothing longer than two letters
    ("LS Noble Knights' Day" / "Noble Knights' Day", never "Picture Day
    retakes" / "Picture Day")."""
    ta = distinctive_tokens(a.split(':', 1)[-1])
    tb = distinctive_tokens(b.split(':', 1)[-1])
    if not ta or not tb:
        return False
    small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return small <= big and all(len(t) <= 2 for t in big - small)


def _sibling_on(parsed, row, kind, day):
    """Another row in this letter names the same thing on `day`."""
    title = _title(row, kind)
    for other_kind, key in (('event', 'events'), ('action', 'action_items')):
        for other in parsed.get(key) or []:
            if other is row or not isinstance(other, dict):
                continue
            if _day_of(other.get(_date_key(other_kind))) != day:
                continue
            if _same_fact_titles(_title(other, other_kind), title):
                return True
    return False


def judge(row, kind, reading, parsed=None, fetched=False):
    """('proven'|'correct'|'undate'|'unknown', day_or_None, reason).

    Moving a date is the one thing here that could itself put a wrong date
    in a letter, so it needs the strongest proof: the date is written on
    the row's own words, as a plain date (no weekday word, holiday, list
    or series in that sentence), on or after the email was sent. Anything
    weaker leaves the row as written or drops the date. A fetched original
    (no attachment text) never moves a date on its own evidence."""
    day = _day_of(row.get(_date_key(kind)))
    if day is None:
        return 'unknown', None, 'no date'
    title = _title(row, kind)
    action_words = (_words(title) & _ACTION_WORDS) if kind == 'action' else set()
    own_cued, single, proof, soft = reading.about(
        title, frozenset(action_words), frozenset(distinctive_tokens(title)))
    sent = reading.anchor

    def can_move_to(target):
        return sent is None or target >= sent

    if kind == 'action' and own_cued:
        if day in own_cued:
            return 'proven', None, 'stated deadline'
        if len(own_cued) == 1:
            target = next(iter(own_cued))
            # The email itself says "<this to-do's own ask> by <date>":
            # affirmative evidence, good enough even from a fetched original.
            if can_move_to(target):
                return 'correct', target, 'email states this deadline'
            return ('unknown' if fetched else 'undate'), None, \
                'email states a different deadline'
        return ('unknown' if fetched or reading.states(day) else 'undate'), \
            None, 'several deadlines on its words'

    if day in proof:
        return 'proven', None, 'date on its own words'
    if soft:
        # A weekday, holiday, list or series sits on its words: we cannot
        # read it well enough to say the date is wrong.
        return 'unknown', None, 'its words carry a day we cannot read'
    stated = reading.states(day)
    if len(single) == 1:
        target = next(iter(single))
        # Another row in this letter already says the same thing on the
        # target day: these are two occurrences (a 2pm and a 7pm show),
        # never one fact on the wrong day. Leave both alone.
        sibling = parsed is not None and _sibling_on(parsed, row, kind, target)
        # Move a date only when the row's own date is written NOWHERE in
        # the email and the email writes exactly one plain date on the
        # row's own words. First live morning (2026-09-30): every move
        # that leaned on "another row agrees" was wrong (a second show
        # moved onto the first; two to-do deadlines moved onto the event
        # day), so agreement between rows is never a reason to move.
        # A to-do moves only to a deadline cued for its own ask (above);
        # a plain date on its words is the EVENT's day, not its deadline.
        if (kind == 'event' and not stated and not fetched and not sibling
                and can_move_to(target)):
            return 'correct', target, 'email states a different date'
        if fetched:
            return 'unknown', None, 'original names another date'
        # The email ties these words to another day and this row's day to
        # something else (or to a second occurrence we cannot tell apart).
        # Never guess which: drop the date, keep the row.
        return 'undate', None, 'email gives its words a different date'
    if single:
        if stated or fetched:
            return 'unknown', None, 'its words carry other dates'
        return 'undate', None, 'its words carry other dates, never this one'
    if stated:
        return 'proven', None, 'date in the email'
    if fetched:
        # A fetched original carries no attachment or linked-page text,
        # so a date merely absent from it is not evidence of anything.
        return 'unknown', None, 'not in the original body'
    return 'undate', None, 'date not in the email'


def _skip(row, parent_fixed_ids):
    if not isinstance(row, dict) or row.get('_check_hidden'):
        return True
    if row.get('_date_proof'):
        return True
    if row.get('_source_backed_amendment_proof') is not None:
        return True
    if id(row) in parent_fixed_ids:
        return True
    try:
        from curated_events import is_curated_row
        if is_curated_row(row):
            return True
    except Exception:
        pass
    marks = ' '.join(str(row.get(k) or '') for k in
                     ('source_sender', 'source_subject', 'source')).lower()
    if ('published school calendar' in marks or 'school_calendar' in marks
            or row.get('_school_calendar') or row.get('_school_calendar_key')):
        return True
    return False


# Ids DailyNest minted for things that never were a Gmail message: a text
# to DailyNest, a save@ forward, a dashboard upload. Never asked of Gmail.
_LOCAL_PREFIXES = ('sms-', 'fwd-', 'upload-')


def _source_id(row):
    for key in ('gmail_id', 'source_email_id'):
        gid = str(row.get(key) or '').strip()
        if gid:
            return gid
    return ''


def _stored_ids(row):
    """Ids of the stored row this letter row IS -- never a guess. A writer
    `_state_item_id` counts only once persist accepted it."""
    ids = []
    if row.get('_state_id_accepted') and row.get('_state_item_id'):
        ids.append(str(row['_state_item_id']))
    for k in ('_carried_id', 'event_id', '_action_id'):
        if row.get(k):
            ids.append(str(row[k]))
    return [i for i in dict.fromkeys(ids) if i.strip()]


def _clock(row, before):
    if len(before) > 10 and re.match(r'^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}', before):
        return before.replace('T', ' ')[11:16]
    try:
        from oneshot_digest import _parse_clock_to_hhmm
        return _parse_clock_to_hhmm(row.get('time'))
    except Exception:
        return ''


def _apply(row, kind, verdict, target, reason, act):
    key = _date_key(kind)
    before = str(row.get(key) or '')
    row['_date_proof'] = verdict
    if not act or verdict not in ('correct', 'undate'):
        return
    row['_date_proof_was'] = before
    row['_date_proof_reason'] = reason
    row['_date_proof_prior_ids'] = _stored_ids(row)
    old_day = _day_of(before)
    if verdict == 'undate':
        row[key] = None
        for end_key in ('end_date', 'end_time'):
            if row.get(end_key):
                row[end_key] = None
        row['_check_undated'] = 'date not in its email: ' + reason
        return
    iso = target.isoformat()
    if kind == 'event':
        clock = _clock(row, before)
        row[key] = f'{iso} {clock}' if clock else iso
        # Keep a multi-day row's length; never leave its end before its start.
        for end_key in ('end_date', 'end_time'):
            end_raw = str(row.get(end_key) or '')
            end_day = _day_of(end_raw)
            if end_day is None or old_day is None:
                continue
            shifted = end_day + (target - old_day)
            row[end_key] = shifted.isoformat() + end_raw[10:]
    else:
        row[key] = iso


# ---------------------------------------------------------------- fetching

# Only FAILED ids are remembered, for an hour, so a dead id is not re-asked
# on the watchdog's retry. Email bodies are never kept past a build.
_FAILED_TTL_SECONDS = 3600
_failed = {}
_cache_lock = threading.Lock()


def _fetch_originals(pointers, fetch_source, budget=FETCH_BUDGET_SECONDS):
    """{(mailbox, id): email} for as many pointers as the budget allows.
    One at a time; the build waits for an in-flight fetch to finish (each
    has its own 15 s timeout) so no token refresh outlives the proof."""
    out = {}
    now = time.monotonic()
    with _cache_lock:
        for p, at in list(_failed.items()):
            if now - at > _FAILED_TTL_SECONDS:
                _failed.pop(p, None)
        todo = [p for p in pointers if p not in _failed][:MAX_FETCHES]
    if not todo or fetch_source is None:
        return out
    pool = ThreadPoolExecutor(max_workers=FETCH_WORKERS)
    try:
        # Each fetch runs in a copy of the build's context, so whatever the
        # build carries (source capture names every original fetched by
        # id) still sees it on the worker thread.
        futures = {pool.submit(contextvars.copy_context().run,
                               fetch_source, mb, gid): (mb, gid)
                   for mb, gid in todo}
        done, _ = wait(futures, timeout=budget)
        for fut in done:
            p = futures[fut]
            try:
                got = fut.result()
            except Exception:
                got = None
            if isinstance(got, dict) and str(got.get('body') or '').strip():
                out[p] = got
                continue
            with _cache_lock:
                if len(_failed) >= _CACHE_MAX:
                    _failed.clear()
                _failed[p] = time.monotonic()
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    return out


# -------------------------------------------------------------------- run

def prove_letter_dates(parsed, emails, *, mailbox_user_id=None,
                       fetch_source=None, parent_fixed_ids=None, act=None,
                       local_source=None):
    """Check every dated row against its own email. Mutates `parsed`.

    Returns a summary dict (also logged as one `[date-proof]` line)."""
    parsed = parsed if isinstance(parsed, dict) else {}
    act = enabled() if act is None else act
    parent_fixed_ids = parent_fixed_ids or set()
    by_id = {}
    for em in emails or []:
        if isinstance(em, dict):
            gid = str(em.get('gmail_id') or em.get('id') or '').strip()
            if gid and gid not in by_id:
                by_id[gid] = em

    work = []
    wanted = set()
    for kind, key in (('event', 'events'), ('action', 'action_items')):
        for row in parsed.get(key) or []:
            if _skip(row, parent_fixed_ids):
                continue
            if _day_of(row.get(_date_key(kind))) is None:
                continue
            gid = _source_id(row)
            if not gid:
                continue
            if gid in by_id:
                work.append((kind, row, by_id[gid], False))
                continue
            if gid.startswith(_LOCAL_PREFIXES):
                # A save@ forward keeps its full text on file; read it the
                # careful way (like a fetched original: no date moves just
                # because a date is missing). Texts and uploads keep no
                # readable text, so they stay as written.
                local = None
                if local_source is not None and gid.startswith('fwd-'):
                    try:
                        local = local_source(gid)
                    except Exception:
                        local = None
                if isinstance(local, dict) and str(local.get('body') or '').strip():
                    work.append((kind, row, dict(local, gmail_id=gid), 'local'))
                else:
                    work.append((kind, row, None, 'local'))
                continue
            mailbox = str(row.get('source_mailbox_user_id') or mailbox_user_id or '').strip()
            if mailbox and fetch_source is not None:
                wanted.add((mailbox, gid))
                work.append((kind, row, (mailbox, gid), True))

    fetched = _fetch_originals(sorted(wanted), fetch_source) if wanted else {}
    readings = {}
    counts = {'proven': 0, 'correct': 0, 'undate': 0, 'unknown': 0,
              'unreachable': 0}
    changed = []
    # Events first, so a to-do can be corroborated by its corrected event.
    for kind, row, src, is_fetched in sorted(work, key=lambda w: w[0] != 'event'):
        if is_fetched == 'local':
            email = src
        else:
            email = fetched.get(src) if is_fetched else src
        if not isinstance(email, dict) or is_roundup(email):
            counts['unreachable'] += 1
            continue
        key = str(email.get('gmail_id') or id(email))
        reading = readings.get(key)
        if reading is None:
            reading = readings[key] = _Reading(email)
        try:
            verdict, target, reason = judge(row, kind, reading, parsed,
                                            fetched=is_fetched)
        except Exception as exc:  # fail-open: the row stays as written
            print(f'[date-proof] judge failed (row kept): {exc}')
            continue
        counts[verdict] += 1
        if verdict in ('correct', 'undate'):
            changed.append((kind, _title(row, kind)[:60],
                            str(row.get(_date_key(kind)) or '')[:10],
                            target.isoformat() if target else None, reason,
                            {'local': 'forward', True: 'original'}.get(
                                is_fetched, 'window')))
        _apply(row, kind, verdict, target, reason, act)

    mode = 'act' if act else 'SHADOW'
    print(f"[date-proof] {mode} proven={counts['proven']} "
          f"corrected={counts['correct']} undated={counts['undate']} "
          f"unknown={counts['unknown']} unreachable={counts['unreachable']} "
          f"fetched={len(fetched)}/{len(wanted)}")
    for kind, title, was, now, reason, where in changed:
        print(f"[date-proof] {mode} {kind} {title!r} {was} -> "
              f"{now or 'date to confirm'} ({reason}; {where})")
    counts['changed'] = changed
    # The originals fetched for store-carried rows, so the second read
    # (date_second_read.py) can read the same emails without a second
    # round of Gmail fetches.
    counts['originals'] = fetched
    return counts


def parent_fixed_rows(db, user_id, parsed):
    """id() of every letter row whose date a parent set herself.

    Asked the way apply_saved_parent_decisions asks (day plus clock, then
    the date-only legacy form) and deliberately wider: any match on either
    form, and an unreadable answer, means hands off."""
    out = set()
    if not hasattr(db, 'get_parent_decisions_for_facts'):
        return out
    try:
        from oneshot_digest import _day_and_clock
    except Exception:
        def _day_and_clock(value, _time=''):
            return str(value or '')[:10] or None
    rows = []
    for kind, key, title_key in (('event', 'events', 'title'),
                                 ('action', 'action_items', 'task')):
        for row in parsed.get(key) or []:
            if isinstance(row, dict):
                rows.append((kind, title_key, row))
    for legacy in (False, True):
        facts = []
        for kind, title_key, row in rows:
            dk = _date_key(kind)
            when = row.get(dk)
            if kind == 'event':
                when = _day_and_clock(when, row.get('time'))
            if legacy:
                when = str(when or '')[:10] or None
            facts.append({'kind': kind, 'gmail_id': row.get('gmail_id'),
                          title_key: row.get(title_key),
                          'child': row.get('child'), dk: when})
        try:
            for d in db.get_parent_decisions_for_facts(user_id, facts) or []:
                idx = d.get('fact_index')
                if isinstance(idx, int) and 0 <= idx < len(rows):
                    out.add(id(rows[idx][2]))
        except Exception as exc:
            print(f'[date-proof] parent decisions unreadable, skipping all: {exc}')
            return {id(r) for _, _, r in rows}
    return out


def store_corrections(db, user_id, parsed):
    """Write a corrected date onto the stored row(s) it came from, so the
    wrong date cannot ride forward from the store. Undated rows are left
    in the store as they are (tomorrow's proof re-checks them)."""
    if not hasattr(db, 'update_item_attribution_and_date'):
        return 0
    n = 0
    for kind, key in (('event', 'events'), ('action', 'action_items')):
        for row in parsed.get(key) or []:
            if not isinstance(row, dict) or row.get('_date_proof') != 'correct':
                continue
            if not row.get('_date_proof_was'):
                continue
            new = str(row.get(_date_key(kind)) or '').strip()
            if not new:
                continue
            ids = set(row.get('_date_proof_prior_ids') or []) | set(_stored_ids(row))
            for item_id in ids:
                try:
                    if db.update_item_attribution_and_date(
                            user_id, kind, item_id, new_date=new):
                        n += 1
                except Exception as exc:
                    print(f'[date-proof] store update failed id={item_id}: {exc}')
    if n:
        print(f'[date-proof] stored {n} corrected date(s) uid={user_id}')
    return n


# ------------------------------------------------ 2026-09-30 store repair

# The first live morning of this check (2026-09-30) moved three stored dates
# on "another row agrees" evidence, and all three were wrong; that rule is
# gone. These put those stored rows back, and fix the rows the Business Report
# for 2026-09-28 proved wrong in two families' letters. Founder approved the
# write 2026-09-30. Every repair names the family, the exact stored words AND
# the exact wrong date (plus clock, where two shows share a title), so it
# changes nothing unless the row still holds that wrong value: safe on every
# boot, a no-op once done. SUNSET: delete after 2026-10-23, when every date
# here has passed.
REPAIRS_2026_09_30 = (
    # (user_id, kind, title, wrong date, wrong clock or None, right date or 'hide')
    # 2026-10-04: the check moved Jen Himmel's January ski lessons onto Oct 2
    # (the booking email's own date), and the letter then dropped them as past.
    ('33e497f1-d45a-4a88-84b7-e03a60b33271', 'event',
     # The store keeps the row's own words (no org prefix), so matched loosely;
     # only these lessons sit on Oct 2.
     '%full%day%ski%', '2026-10-02', None, '2027-01-17'),
    ('33e497f1-d45a-4a88-84b7-e03a60b33271', 'event',
     '%half%day%ski%', '2026-10-02', None, '2027-01-18'),
    ('1ce2798e-6493-42ea-a214-0f08d95b3e27', 'event',
     'Pace Academy: The Rules of Comedy', '2026-10-08', '14:00', '2026-10-09'),
    ('33e497f1-d45a-4a88-84b7-e03a60b33271', 'action',
     'Register for the RSS Central Park Fun Run', '2026-10-24', None, '2026-10-09'),
    ('626d9056-1ec0-4723-8466-7157fb6b2d5d', 'action',
     # The stored row's own words differ from the letter's; matched by the
     # two names any wording of it carries (a '%' title is a LIKE pattern).
     '%Cast of Characters%Color War%', '2026-11-21', None, '2026-09-30'),
    ('1ce2798e-6493-42ea-a214-0f08d95b3e27', 'action',
     'Complete the Fathers & Special Friends Day Google Form',
     '2026-10-07', None, '2026-09-30'),
    ('e57c4c34-0fd3-4a99-a6cd-5d6bab72a6f0', 'event',
     "Pace Academy: Noble Knights' Day", '2026-10-03', None, 'hide'),
    ('e57c4c34-0fd3-4a99-a6cd-5d6bab72a6f0', 'action',
     "Wear Noble Knights T-shirts for LS Noble Knights' Day",
     '2026-10-03', None, '2026-10-22'),
    # 2026-10-05, read off the original emails (/admin/date-check/why): the
    # Himmel family ski trip moved from Mar 14-20 to Mar 21-27, 2027 ("Updated
    # invitation ... Old: Sunday Mar 14 - Saturday Mar 20"). The letter was
    # showing the OLD week and the new one sat hidden. Show the new week,
    # hide the old one. Not a date-check error; found while checking Jen's.
    ('33e497f1-d45a-4a88-84b7-e03a60b33271', 'event',
     'Himmel Family Ski Trip', '2027-03-14', None, 'hide'),
    ('33e497f1-d45a-4a88-84b7-e03a60b33271', 'event',
     'Himmel Family Ski Trip', '2027-03-21', None, 'unhide'),
)

# A hide a parent made herself is never undone by a repair.
_PARENT_HIDE_REASONS = frozenset({'parked_edit', 'user', 'user_dismiss', 'parent'})


def run_store_repairs(db, repairs=REPAIRS_2026_09_30):
    """Apply REPAIRS to the store. Returns the number of rows changed.
    Only the date part moves; a stored clock is kept. Fail-open: any error is
    logged and the boot carries on."""
    changed = 0
    try:
        found = []
        with db._connection() as conn:
            cur = conn.cursor()
            for uid, kind, title, wrong, clock, right in repairs:
                if kind == 'event' and right == 'unhide':
                    # The right row exists but sits hidden: bring it back,
                    # unless the parent hid it herself.
                    cur.execute(
                        "SELECT event_id, start_time, hidden_reason FROM pending_events "
                        "WHERE user_id = ? AND title = ? "
                        "AND substr(start_time, 1, 10) = ? "
                        "AND dismissed_at IS NULL AND hidden_at IS NOT NULL",
                        (uid, title, wrong))
                    for item_id, stored, why in cur.fetchall():
                        if str(why or '').strip().lower() in _PARENT_HIDE_REASONS:
                            print(f'[date-proof] repair unhide skipped (parent hid it) '
                                  f'{item_id}')
                            continue
                        found.append((uid, kind, item_id, title, str(stored or ''),
                                      'unhide'))
                    continue
                if kind == 'event':
                    cur.execute(
                        "SELECT event_id, start_time FROM pending_events "
                        "WHERE user_id = ? AND title "
                        + ("LIKE ? " if '%' in title else "= ? ") +
                        "AND substr(start_time, 1, 10) = ? "
                        "AND dismissed_at IS NULL AND hidden_at IS NULL",
                        (uid, title, wrong))
                else:
                    cur.execute(
                        "SELECT item_id, deadline FROM action_items "
                        "WHERE user_id = ? AND task "
                        + ("LIKE ? " if '%' in title else "= ? ") +
                        "AND substr(deadline, 1, 10) = ? "
                        "AND dismissed_at IS NULL",
                        (uid, title, wrong))
                rows = cur.fetchall()
                if not rows:
                    # Say what IS stored under these words, so a miss can
                    # be told apart from a repair already done.
                    table, col, id_col, title_col = (
                        ('pending_events', 'start_time', 'event_id', 'title')
                        if kind == 'event' else
                        ('action_items', 'deadline', 'item_id', 'task'))
                    cur.execute(
                        f"SELECT {id_col}, {col}, dismissed_at FROM {table} "
                        f"WHERE user_id = ? AND {title_col} "
                        + ("LIKE ?" if '%' in title else "= ?"),
                        (uid, title))
                    stored_rows = cur.fetchall()
                    # And what sits on the wrong day, so a stored row under
                    # other words can be found from the log alone.
                    cur.execute(
                        f"SELECT {id_col}, {title_col} FROM {table} "
                        f"WHERE user_id = ? AND substr({col}, 1, 10) = ?",
                        (uid, wrong))
                    print(f'[date-proof] repair no match uid={uid} {kind} '
                          f'{title!r} wrong={wrong} stored={stored_rows!r} '
                          f'on_wrong_day={cur.fetchall()[:20]!r}')
                for item_id, stored in rows:
                    stored = str(stored or '')
                    if clock and stored[11:16] != clock:
                        continue
                    found.append((uid, kind, item_id, title, stored, right))
        for uid, kind, item_id, title, stored, right in found:
            try:
                if right == 'unhide':
                    ok = db.unhide_event(uid, item_id, source='machine')
                elif right == 'hide':
                    ok = (db.mark_event_hidden(uid, item_id, 'date_wrong')
                          if kind == 'event' else
                          db.mark_action_hidden(uid, item_id, 'date_wrong'))
                else:
                    try:
                        ok = db.update_item_attribution_and_date(
                            uid, kind, item_id, new_date=right + stored[10:])
                    except Exception as exc:
                        # The right-dated copy is already stored (the store
                        # refuses two identical rows): the wrong copy is the
                        # duplicate, so it goes to the Hidden footer instead.
                        if kind != 'event' or 'UNIQUE' not in str(exc):
                            raise
                        ok = db.mark_event_hidden(uid, item_id, 'date_wrong')
                        right = 'hide (right date already stored)'
                if ok:
                    changed += 1
                    print(f'[date-proof] repair uid={uid} {kind} {title!r} '
                          f'{stored} -> {right}')
            except Exception as exc:
                print(f'[date-proof] repair failed {kind} {item_id}: {exc}')
    except Exception as exc:
        print(f'[date-proof] store repair skipped: {exc}')
    return changed


# ------------------------------------- 2026-10-05 restore of erased dates

# From 2026-09-30 to 2026-10-05 03:23 UTC the acting check erased dates
# ("date to confirm"). A row the writer minted fresh that morning was then
# stored UNDATED (start_time / deadline ''), and an undated stored row never
# comes back: Coming Up and carry-forward read dated rows only. A store-
# carried row was never touched (the store keeps its own date), so only the
# fresh undated copies need their date back.
#
# Every entry below is one `[date-proof] act <kind> '<title>' <date> -> date
# to confirm` line from the Render logs of a LIVE build (fetched originals,
# a surface-parity line naming the family), for a date on or after
# 2026-10-05. Writer bake-off runs (persist=False, nothing stored) are left
# out, as are known-wrong dates, Jen Himmel's ski lessons, Nora Murphy's
# South High meeting, and rows whose one undated store row stood for
# several dates (nurse shifts, a week of closures). Titles are the stored
# words exactly; more than one title means the writer re-worded the same
# fact on another morning, and at most ONE row per entry gets the date.
#
# A row changes only if it is that family's, has exactly one of those
# titles, has no date at all, and is not dismissed, done or hidden; and
# only if no open row with those words already sits on the right day.
# Only the date is written. Safe on every boot, a no-op once done.
# SUNSET: delete after 2026-11-30, when every date here has passed.

# Evidence: "date not in the email" (the writer read a weekday or a
# schedule; the check could not find the literal date).
RESTORES_2026_10_05_NOT_IN_EMAIL = (
    # (user_id, kind, (stored title, ...), right date)
    ('3d473776-4d3f-486e-9aa1-0ab693125bd8', 'event',      # emily.silnicki
     ('PS 9: Picture Day volunteer (first shift)',), '2026-10-07'),
    ('41c6f0d2-5e08-4330-a352-1ea2f92043a9', 'event',      # zrousou
     ('OLPH Soccer: 9am Session',), '2026-10-10'),
    ('41c6f0d2-5e08-4330-a352-1ea2f92043a9', 'event',      # zrousou
     ('BT Celtics vs. BT Diplomats',
      'OLPH Soccer: BT Celtics vs. BT Diplomats'), '2026-10-10'),
    ('f6501c4c-655b-44a8-8910-98cede9c3a9c', 'event',      # karina.rousou
     ('OLPH Soccer: 9am Session',), '2026-10-10'),
    ('f6501c4c-655b-44a8-8910-98cede9c3a9c', 'event',      # karina.rousou
     ('OLPH Soccer: BT Celtics vs. Diplomats',), '2026-10-10'),
    ('b00bb9b6-a9d9-4a66-8dec-2a348d3da0fc', 'event',      # mark.anfang
     ('Scarsdale High School: Parent-Teacher Conferences',), '2026-10-14'),
    ('a348a8ac-d129-4e20-9757-f025172f9f94', 'event',      # blairfrosenberg
     ('Central Park Tennis Center: 4:45 class',), '2026-10-07'),
    ('2cd756ee-5f65-44d6-9843-b2e0a01802cc', 'event',      # karyn.marciniak
     ('7th birthday party',), '2026-10-17'),
    ('d9e9ca5b-8b6e-4c20-b3bc-8cf192fc47d3', 'event',      # marisasrose
     ('Riverside Elementary: Riverside Rhythms',), '2026-10-06'),
    ('7c84775c-8d37-4227-a70d-bd2dd3be14dc', 'event',      # meg.r.roth
     ('WGES: 2nd Grade Field Trip',), '2026-10-29'),
)

# Evidence: "email gives its words a different date" / "its words carry
# other dates". The check's own false-move rate on this class was high
# (Jen Himmel's ski lessons), but the email did name another date, so these
# are less certain than the list above.
RESTORES_2026_10_05_OTHER_DATE = (
    ('c3654bef-7f40-41f7-a8ea-eddb9f5090b6', 'event',      # francesmfontaine
     ('6th Metro Latrell: 55 Swish Fall Festival',), '2026-10-17'),
    ('c3654bef-7f40-41f7-a8ea-eddb9f5090b6', 'event',      # francesmfontaine
     ('6th Metro Latrell: Zero Gravity Clash of the Champions',), '2026-10-24'),
    ('3d473776-4d3f-486e-9aa1-0ab693125bd8', 'event',      # emily.silnicki
     ('Carlotta: Wednesday lesson',), '2026-10-07'),
    ('61e15560-8a18-46a0-9ce0-d609f0ddf1ea', 'action',     # allison.hamilton33
     ("Pay Carter's November FBC Weekday Preschool tuition",
      "Pay Carter's November FBCWP tuition"), '2026-10-12'),
    ('33e497f1-d45a-4a88-84b7-e03a60b33271', 'event',      # jen.k.himmel
     ('Private soccer: start at The Jewish Center',), '2026-10-11'),
    ('7c84775c-8d37-4227-a70d-bd2dd3be14dc', 'event',      # meg.r.roth
     ('GMSCheer: no Sunday classes',), '2026-10-11'),
    ('1ce2798e-6493-42ea-a214-0f08d95b3e27', 'event',      # jkorver79
     ('Pace Academy: Fall Fair',), '2026-10-17'),
    ('b00bb9b6-a9d9-4a66-8dec-2a348d3da0fc', 'action',     # mark.anfang
     ('Get Taylor to her PSAT testing location by 8:15 AM',), '2026-10-07'),
    ('3e1f594c-1b02-406b-80d0-fe7bec011e8d', 'event',      # krissi85de
     ('Harrison Bands: Friday Night Practice',), '2026-11-06'),
    ('7c84775c-8d37-4227-a70d-bd2dd3be14dc', 'event',      # meg.r.roth
     ('Phone call with Dr. Brady',), '2026-10-05'),
)

# Only the first list ships (PM review 2026-10-05): the second list's dates
# came from the same rule that moved Jen Himmel's lessons, so each needs its
# email read first (/admin/date-check/why) before it is restored.
RESTORES_2026_10_05 = RESTORES_2026_10_05_NOT_IN_EMAIL


def run_erased_date_restores(db, restores=RESTORES_2026_10_05):
    """Give RESTORES their date back. Returns the number of rows changed.
    Fail-open: any error is logged and the boot carries on."""
    changed = 0
    try:
        plan = []
        with db._connection() as conn:
            cur = conn.cursor()
            for uid, kind, titles, right in restores:
                titles = tuple(titles)
                if kind == 'event':
                    table, id_col, title_col, date_col, extra = (
                        'pending_events', 'event_id', 'title', 'start_time', '')
                else:
                    table, id_col, title_col, date_col, extra = (
                        'action_items', 'item_id', 'task', 'deadline',
                        'AND COALESCE(done, 0) = 0 ')
                marks = ', '.join('?' for _ in titles)
                # Any row with these words already on that day, open or
                # not, means skip: a parent's Dismiss (of the dated twin or
                # of a row this restore dated on an earlier boot) must never
                # be undone by dating another copy.
                lmarks = ', '.join('lower(?)' for _ in titles)
                cur.execute(
                    f"SELECT {id_col} FROM {table} WHERE user_id = ? "
                    f"AND lower({title_col}) IN ({lmarks}) "
                    f"AND substr(COALESCE({date_col}, ''), 1, 10) = ?",
                    (uid, *titles, right))
                if cur.fetchone():
                    print(f'[date-proof] restore not needed uid={uid} {kind} '
                          f'{titles[0]!r}: already on {right}')
                    continue
                cur.execute(
                    f"SELECT {id_col}, {title_col} FROM {table} "
                    f"WHERE user_id = ? AND {title_col} IN ({marks}) "
                    f"AND TRIM(COALESCE({date_col}, '')) = '' "
                    "AND dismissed_at IS NULL AND hidden_at IS NULL "
                    + extra +
                    "ORDER BY created_at DESC",
                    (uid, *titles))
                rows = cur.fetchall()
                if not rows:
                    print(f'[date-proof] restore no match uid={uid} {kind} '
                          f'{titles[0]!r} -> {right}')
                    continue
                plan.append((uid, kind, rows[0][0], rows[0][1], right,
                             len(rows)))
        for uid, kind, item_id, title, right, n in plan:
            try:
                ok = db.update_item_attribution_and_date(
                    uid, kind, item_id, new_date=right)
            except Exception as exc:
                print(f'[date-proof] restore failed {kind} {item_id}: {exc}')
                continue
            if ok:
                changed += 1
                print(f'[date-proof] restore uid={uid} {kind} {title!r} '
                      f'date to confirm -> {right}'
                      + (f' (1 of {n} undated copies)' if n > 1 else ''))
    except Exception as exc:
        print(f'[date-proof] erased-date restore skipped: {exc}')
    return changed
