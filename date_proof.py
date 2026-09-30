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

Kill switch LETTER_DATE_PROOF (unset = ON). `0` = the pre-proof letter
byte for byte (the proof still runs in shadow and logs what it would have
done). SUNSET: permanent rule; retire the switch after two clean fleet
weeks with no wrong date in the Business Report's review findings and no
parent reporting a lost date.
"""

import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta

from date_reader import find_dates, parse_range, to_iso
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
    """LETTER_DATE_PROOF kill switch. Unset = ON; `0` = shadow only."""
    raw = (os.environ.get('LETTER_DATE_PROOF') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


# ----------------------------------------------------------------- reading

def _sentences(text):
    text = _ABBREV_DOT_RE.sub(lambda m: m.group(1), text or '')
    return [s.strip() for s in _SENTENCE_SPLIT_RE.split(text) if s and s.strip()]


def _day_of(value):
    return _parse_day(str(value or '')[:10])


def _abs_hits(sentence, anchor):
    """(day, cued) for every absolute date written in this sentence."""
    out = []
    for hit in find_dates(sentence, anchor=anchor):
        day = _day_of(hit.get('date'))
        if day is None:
            continue
        before = sentence[:hit.get('start', 0)]
        out.append((day, bool(_CUE_TAIL_RE.search(before[-60:]))))
    return out


def _range_days(sentence, anchor):
    rng = parse_range(sentence, anchor=anchor)
    if not rng:
        return set()
    start, end = _day_of(rng[0]), _day_of(rng[1])
    if start is None or end is None or end < start or (end - start).days > 120:
        return set()
    return {start + timedelta(days=i) for i in range((end - start).days + 1)}


def _relative_days(sentence, anchor):
    days = set()
    if _RELATIVE_RE.search(sentence):
        iso = to_iso(_RELATIVE_RE.search(sentence).group(0), anchor=anchor)
        day = _day_of(iso)
        if day is not None:
            days.add(day)
    return days


class _Reading:
    """What one email says, sentence by sentence, as sets of days."""

    def __init__(self, email):
        self.anchor = _email_day(email)
        self.text = _source_text(email) + '\n' + str(email.get('ics_prose') or '')
        self.sentences = _sentences(self.text)
        anchor = self.anchor or date.today()
        self.per_sentence = []
        self.all_days = set()
        for s in self.sentences:
            abs_hits = _abs_hits(s, anchor)
            rng = _range_days(s, anchor)
            rel = _relative_days(s, anchor) if self.anchor else set()
            self.per_sentence.append((s, abs_hits, rng, rel))
            self.all_days.update(d for d, _ in abs_hits)
            self.all_days.update(rng)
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

    def about(self, title):
        """Absolute dates on the sentences naming this row.

        Returns (cued, uncued, proof): deadline-cued days, other written
        days (single dates only, for correction) and every day those
        sentences support (ranges and relatives included, for proof)."""
        cued, uncued, proof = set(), set(), set()
        for s, abs_hits, rng, rel in self.per_sentence:
            if not _line_matches(s, title):
                continue
            for d, is_cued in abs_hits:
                (cued if is_cued else uncued).add(d)
                proof.add(d)
            proof.update(rng)
            proof.update(rel)
        return cued, uncued, proof


# ------------------------------------------------------------------ rules

def _title(row, kind):
    return str(row.get('title' if kind == 'event' else 'task') or '').strip()


def _date_key(kind):
    return 'date' if kind == 'event' else 'deadline'


def _corroborated(parsed, row, kind, day):
    """Another row in this letter says the same fact on `day`."""
    title = _title(row, kind)
    if len(distinctive_tokens(title)) < 1:
        return False
    for other_kind, key in (('event', 'events'), ('action', 'action_items')):
        for other in parsed.get(key) or []:
            if other is row or not isinstance(other, dict):
                continue
            if _day_of(other.get(_date_key(other_kind))) != day:
                continue
            if _line_matches(_title(other, other_kind), title):
                return True
    return False


def judge(row, kind, reading, parsed=None, fetched=False):
    """('proven'|'correct'|'undate'|'unknown', day_or_None, reason)."""
    day = _day_of(row.get(_date_key(kind)))
    if day is None:
        return 'unknown', None, 'no date'
    title = _title(row, kind)
    cued, uncued, proof = reading.about(title)

    if kind == 'action' and cued:
        if day in cued:
            return 'proven', None, 'stated deadline'
        if len(cued) == 1:
            return 'correct', next(iter(cued)), 'email states a different deadline'
        if reading.states(day) or fetched:
            return 'unknown', None, 'several deadlines on its words'
        return 'undate', None, 'deadline not in the email'

    if uncued or proof:
        if day in proof:
            return 'proven', None, 'date on its own words'
        if len(uncued) == 1:
            target = next(iter(uncued))
            if (reading.recurs and target.weekday() == day.weekday()
                    and day > target):
                return 'proven', None, 'a later date in a weekly series'
            if not reading.states(day):
                return 'correct', target, 'email states a different date'
            if parsed is not None and _corroborated(parsed, row, kind, target):
                return 'correct', target, 'email and another row agree'
            return 'undate', None, 'date belongs to something else in the email'
        if reading.states(day):
            return 'unknown', None, 'date elsewhere; its words carry other dates'
        if fetched:
            return 'unknown', None, 'not on its words in the original body'
        return 'undate', None, 'its words carry other dates, never this one'

    if reading.states(day):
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
    sender = str(row.get('source_sender') or '').lower()
    if 'published school calendar' in sender or row.get('_school_calendar_key'):
        return True
    return False


def _source_id(row):
    for key in ('gmail_id', 'source_email_id'):
        gid = str(row.get(key) or '').strip()
        if gid:
            return gid
    return ''


def _apply(row, kind, verdict, target, reason, act):
    key = _date_key(kind)
    before = str(row.get(key) or '')
    row['_date_proof'] = verdict
    if not act or verdict not in ('correct', 'undate'):
        return
    row['_date_proof_was'] = before
    row['_date_proof_reason'] = reason
    prior = [str(row.get(k) or '').strip() for k in
             ('_state_item_id', 'event_id', '_action_id', 'item_id')]
    row['_date_proof_prior_ids'] = [p for p in prior if p]
    if verdict == 'undate':
        row[key] = None
        row['_check_undated'] = 'date not in its email: ' + reason
        return
    iso = target.isoformat()
    if kind == 'event':
        clock = before[11:16] if len(before) > 10 else str(row.get('time') or '')[:5]
        row[key] = f'{iso} {clock}'.strip() if clock and re.match(r'\d{2}:\d{2}', clock) else iso
    else:
        row[key] = iso


# ---------------------------------------------------------------- fetching

# Only FAILED ids are remembered (bounded), so a dead id is not re-asked on
# the watchdog's retry. Email bodies are never kept in memory past a build.
_failed = set()
_cache_lock = threading.Lock()


def _fetch_originals(pointers, fetch_source, budget=FETCH_BUDGET_SECONDS):
    """{(mailbox, id): email} for as many pointers as the budget allows."""
    out = {}
    with _cache_lock:
        todo = [p for p in pointers if p not in _failed][:MAX_FETCHES]
    if not todo or fetch_source is None:
        return out
    pool = ThreadPoolExecutor(max_workers=FETCH_WORKERS)
    try:
        futures = {pool.submit(fetch_source, mb, gid): (mb, gid) for mb, gid in todo}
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
                _failed.add(p)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return out


# -------------------------------------------------------------------- run

def prove_letter_dates(parsed, emails, *, mailbox_user_id=None,
                       fetch_source=None, parent_fixed_ids=None, act=None):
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
                            'original' if is_fetched else 'window'))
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
    return counts


def parent_fixed_rows(db, user_id, parsed):
    """id() of every letter row whose date a parent set herself."""
    out = set()
    if not hasattr(db, 'get_parent_decisions_for_facts'):
        return out
    facts, rows = [], []
    for kind, key, title_key in (('event', 'events', 'title'),
                                 ('action', 'action_items', 'task')):
        for row in parsed.get(key) or []:
            if not isinstance(row, dict):
                continue
            dk = _date_key(kind)
            facts.append({'kind': kind, 'gmail_id': row.get('gmail_id'),
                          title_key: row.get(title_key),
                          'child': row.get('child'), dk: row.get(dk)})
            rows.append(row)
    try:
        for d in db.get_parent_decisions_for_facts(user_id, facts) or []:
            idx = d.get('fact_index')
            if isinstance(idx, int) and 0 <= idx < len(rows):
                out.add(id(rows[idx]))
    except Exception as exc:
        print(f'[date-proof] parent decisions unreadable, skipping all: {exc}')
        return {id(r) for r in rows}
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
            ids = set(row.get('_date_proof_prior_ids') or [])
            for k in ('event_id', '_action_id'):
                if row.get(k):
                    ids.add(str(row[k]))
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
