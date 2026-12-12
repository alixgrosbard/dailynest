"""Put a stated clock back on a row that says "time to confirm".

Rule 12a tells the writer to use that phrase only when two different
start times are stated and the newest email does not pick one. A later
reminder, a receipt, or a stored row with no clock is not a second time.
The writer was treating a blank as a disagreement and dropping the clock
the email actually gave. A clock written in another zone ("1:00 PM
Pacific") was also shown as if it were already in the family's zone.

This pass runs on the letter about to send. It reads only the emails
handed to this call (this family's window, plus originals fetched for
these rows in this same call). It keeps nothing afterward, and an email
that names a different account is ignored.

A clock applies only to the day it was stated for. The sentence is split
into day names and clock times, in the order written. Days listed
together share one clock, whether it is written after the list
("Tuesday and Thursday at 4") or before it ("at 4 on Tuesday and
Thursday"). A day that has its own clock does not take the next day's
time. A day written directly after a clock belongs to that clock, with
or without "on" ("at 4 Tuesday"). Two different
clocks for one day stay uncertain. A newer email about another
day's session does not lend its time. A bare weekday is the next such
day on or after that email's own date, in the family's time zone.
"Tuesdays" is that weekday. A short form such as "sat" counts only when
it is capitalized, or followed by a period or a date. The same clock
written on two days stays on both. A clock with no day still counts.

A real clock the writer already chose is left alone, unless it is the
same clock with the zone dropped, or a newer email says the event moved
to a new time (below). An empty time stays empty. A true tie stays "time
to confirm".

Two more rules. A statement inside a forwarded copy is as old as the
email that was forwarded, not as old as the forward, so a stale copy that
arrives late cannot undo a change.

And a newer email can move the time. That is read by its own strict
reader, not the one above: a sentence that starts with the row's own name
and says it "has moved to 11:00 AM" (or "is now at"), for the row's own
day, from the same address that gave the old time, while the row still
shows the one time every earlier email gave. The sentence has to name one
occurrence: a dated sentence, or an event that has only one day and one
session. Anything after the clock ("for fifth graders only", "at the
North Campus") must be something the row itself says, and a number counts
with the word it belongs to: "Room 202" is not "Room 101", "Grade 5" is
not "Grade 4", and "5th grade" is "Grade 5". Words inside a
forwarded block were written by the address on that block's own From line,
not by whoever forwarded it. A move changes nothing unless the row,
the correction, every email read as evidence and any twin row all carry
the same mailbox owner stamp (no other owner named), and the correction
and each of those emails has its own message id. Anything else named between the name and the
verb ("planning meeting", "setup", "rain date"), a maybe, a second
session, or another day is not a move.
"""

from __future__ import annotations

import bisect
import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr, parsedate_to_datetime
from zoneinfo import ZoneInfo

import date_second_read as dsr

_PHRASE = re.compile(r'(?i)^\s*time to confirm\s*[.!]?\s*$')
_DAY = re.compile(r'^(\d{4}-\d{2}-\d{2})')
_ZONE_TAIL = re.compile(
    r'(?i)^\s*(?:\(\s*)?(?:'
    r'(?:pacific|eastern|central|mountain|alaska|hawaii|atlantic)'
    r'(?:\s+(?:standard|daylight))?(?:\s+time)?'
    r'|(?:PST|PDT|MST|MDT|CST|CDT|EST|EDT|AKST|AKDT|HST|UTC|GMT|'
    r'PT|ET|CT|MT|AKT|HT)'
    r')\b\)?')
_ZONE_PHRASE = re.compile(
    r'(?i)\b((?:pacific|eastern|central|mountain|alaska|hawaii|atlantic)'
    r'(?:\s+(?:standard|daylight))?(?:\s+time)?'
    r'|(?:PST|PDT|MST|MDT|CST|CDT|EST|EDT|AKST|AKDT|HST|UTC|GMT|'
    r'PT|ET|CT|MT|AKT|HT))\b')

# A named zone with no standard/daylight word follows that place's own
# clock, including the fall-back. An explicit PST/PDT does not.
_NAMED_ZONE = {
    'pacific': 'America/Los_Angeles',
    'pt': 'America/Los_Angeles',
    'eastern': 'America/New_York',
    'et': 'America/New_York',
    'central': 'America/Chicago',
    'ct': 'America/Chicago',
    'mountain': 'America/Denver',
    'mt': 'America/Denver',
    'alaska': 'America/Anchorage',
    'akt': 'America/Anchorage',
    'hawaii': 'Pacific/Honolulu',
    'ht': 'Pacific/Honolulu',
    'atlantic': 'America/Halifax',
}
_FIXED_HOURS = {
    'pst': -8, 'pdt': -7,
    'est': -5, 'edt': -4,
    'cst': -6, 'cdt': -5,
    'mst': -7, 'mdt': -6,
    'akst': -9, 'akdt': -8,
    'hst': -10,
    'utc': 0, 'gmt': 0,
}
_FIXED_NAME = {
    ('pacific', 'standard'): -8, ('pacific', 'daylight'): -7,
    ('eastern', 'standard'): -5, ('eastern', 'daylight'): -4,
    ('central', 'standard'): -6, ('central', 'daylight'): -5,
    ('mountain', 'standard'): -7, ('mountain', 'daylight'): -6,
    ('alaska', 'standard'): -9, ('alaska', 'daylight'): -8,
    ('hawaii', 'standard'): -10, ('hawaii', 'daylight'): -10,
    ('atlantic', 'standard'): -4, ('atlantic', 'daylight'): -3,
}
_FAMILY_LABEL = {
    'America/New_York': 'ET',
    'America/Detroit': 'ET',
    'America/Indiana/Indianapolis': 'ET',
    'America/Chicago': 'CT',
    'America/Denver': 'MT',
    'America/Boise': 'MT',
    'America/Phoenix': 'MT',
    'America/Los_Angeles': 'PT',
    'America/Anchorage': 'AKT',
    'Pacific/Honolulu': 'HT',
    'UTC': 'UTC',
}


def emails_for_this_letter(emails, originals=None):
    """The emails this call may read. Nothing is stored."""
    pool = []
    seen = set()
    extra = []
    if isinstance(originals, dict):
        extra = [v for v in originals.values() if isinstance(v, dict)]
    for em in list(emails or []) + extra:
        if not isinstance(em, dict):
            continue
        key = str(em.get('gmail_id') or em.get('id') or '').strip() or str(id(em))
        if key in seen:
            continue
        seen.add(key)
        pool.append(em)
    return pool


# The whole pass gets this long per letter, then stops and the letter goes
# out as written. On Oct 17 this pass ran for hours on long emails and
# held every evening letter (CPU pinned from 2:12pm ET).
TIME_BUDGET_SECONDS = 20.0


class _OutOfTime(Exception):
    pass


def repair_stated_times(parsed, emails, family_timezone=None,
                        budget_seconds=None, parent_fixed_ids=None,
                        on_move=None, same_fact=None):
    """Fill "time to confirm" from this call's emails, and put a dropped
    zone back on the same clock. Returns the same parsed dict. Stops when
    the time budget is spent; rows already repaired keep their repair.

    `parent_fixed_ids` is the set of id(row) a parent fixed herself.
    None means unknown, and then the "moved to" rule stays off. A set
    (even an empty one) turns it on for rows not in it.

    `same_fact(a, b)` is the letter's own "one fact, one row" test. When
    given, a row the letter already treats as the same fact as a moved row
    (same old clock, same day) moves with it. None means no twin step."""
    if not isinstance(parsed, dict):
        return parsed
    budget = TIME_BUDGET_SECONDS if budget_seconds is None else budget_seconds
    deadline = time.monotonic() + max(0.0, float(budget))
    family_tz = str(family_timezone or '').strip()
    email_list = emails_for_this_letter(emails)
    restored = labeled = moved = 0
    try:
        restored, labeled, moved = _repair_rows(
            parsed, email_list, family_tz, deadline, parent_fixed_ids, on_move,
            same_fact)
    except _OutOfTime as stop:
        restored, labeled, moved = stop.args
        print(f'[stated-time] stopped: time budget spent '
              f'({budget:.0f}s); restored={restored} labeled={labeled}'
              + _moved_note(moved, parent_fixed_ids))
        return parsed
    if restored or labeled or moved:
        print(f'[stated-time] restored={restored} labeled={labeled}'
              + _moved_note(moved, parent_fixed_ids))
    return parsed


def _moved_note(moved, parent_fixed_ids):
    """The move count is printed only when the move rule ran, so a caller
    that passes no new argument logs exactly what it always logged."""
    return f' moved={moved}' if parent_fixed_ids is not None else ''


def _repair_rows(parsed, email_list, family_tz, deadline,
                 parent_fixed_ids=None, on_move=None, same_fact=None):
    restored = labeled = moved = 0
    applied = []
    rule_on = parent_fixed_ids is not None
    events = [r for r in parsed.get('events') or [] if isinstance(r, dict)]
    ctx = {
        'rows': events, 'emails': email_list, 'tz': family_tz,
        'deadline': deadline, 'cache': {},
        # What each row said before this pass changed anything, so a row
        # that moved earlier in the pass does not look like a second session.
        'seen': {id(r): (_event_day(r), dsr._clock_of(r.get('time')) or '')
                 for r in events} if rule_on else {},
    }

    def _movable(row):
        return (rule_on
                and id(row) not in parent_fixed_ids
                and not row.get('end_time')
                and _holds_one_clock(row.get('time')))

    def _try_move(row, readings, have, event_day):
        if event_day is None:
            return False
        move = _explicit_move(
            readings,
            _move_statements(row, email_list, family_tz, deadline, event_day,
                             ctx['cache']),
            have, row,
            lambda stmt: _move_applies(stmt, row, have, event_day, ctx))
        if not move:
            return False
        before = dict(row)
        if not _apply_move(row, move, have, event_day, family_tz, on_move):
            return False
        applied.append((before, row, move, have, event_day))
        return True

    for row in parsed.get('events') or []:
        if _skip(row):
            continue
        phrase = bool(_PHRASE.match(str(row.get('time') or '')))
        have = '' if phrase else (dsr._clock_of(row.get('time')) or '')
        if not phrase and not have:
            continue
        try:
            readings = _readings(row, email_list, family_tz, deadline,
                                 by_age=rule_on)
            event_day = _event_day(row)
            if not phrase and _movable(row) and _try_move(
                    row, readings, have, event_day):
                moved += 1
                continue
        except _OutOfTime:
            raise _OutOfTime(restored, labeled, moved)
        chosen = _choose(readings)
        if not chosen:
            continue
        if phrase:
            shown, local_day, date_hhmm = _display(chosen, event_day, family_tz)
            _write(row, shown, local_day, date_hhmm)
            restored += 1
            if _movable(row):
                try:
                    if _try_move(row, readings,
                                 dsr._clock_of(row.get('time')) or '',
                                 event_day):
                        moved += 1
                except _OutOfTime:
                    raise _OutOfTime(restored, labeled, moved)
            continue
        if chosen['hhmm'] != have or not chosen.get('zone'):
            continue
        if _zone_phrase(row.get('time')):
            continue
        local = _as_family(chosen['hhmm'], chosen.get('spec'), event_day, family_tz)
        if local and local['same']:
            continue
        shown, local_day, date_hhmm = _display(chosen, event_day, family_tz)
        if shown.strip() == str(row.get('time') or '').strip():
            continue
        _write(row, shown, local_day, date_hhmm)
        labeled += 1
    if applied and same_fact is not None and rule_on:
        for before, row, move, have, event_day in applied:
            for other in parsed.get('events') or []:
                try:
                    _check(deadline)
                    if _moves_with(other, row, before, move, have, event_day,
                                   parent_fixed_ids, same_fact, ctx
                                   ) and _apply_move(
                            other, move, have, event_day, family_tz, on_move):
                        moved += 1
                except _OutOfTime:
                    raise _OutOfTime(restored, labeled, moved)
    return restored, labeled, moved


def _moves_with(other, row, before, move, have, event_day, parent_fixed_ids,
                same_fact, ctx):
    """True when `other` is the same fact as a row that just moved, still
    at the old clock on the same day, and the email's words reach it under
    the same limits as the first row."""
    if other is row or _skip(other) or id(other) in parent_fixed_ids:
        return False
    if other.get('_time_moved_from') is not None or other.get('end_time'):
        return False
    if not _holds_one_clock(other.get('time')):
        return False
    if dsr._clock_of(other.get('time')) != have:
        return False
    if _event_day(other) != event_day:
        return False
    if not _verified_owner([other, before, move['email']]):
        return False
    try:
        if not same_fact(before, other):
            return False
    except Exception:
        return False
    if not _move_applies(move, other, have, event_day, ctx):
        return False
    readings = _readings(other, ctx['emails'], ctx['tz'], ctx['deadline'],
                         by_age=True)
    return _evidence_ok(readings, move, have, other)


# ----------------------------------------------------------------- reading


def _check(deadline):
    if deadline is not None and time.monotonic() > deadline:
        raise _OutOfTime()


def _readings(row, emails, family_tz='', deadline=None, by_age=False):
    out = []
    for email in emails:
        _check(deadline)
        text = dsr._email_text(email)
        if not _about(email, row, text):
            continue
        when = _received(email)
        # A clock counts only beside the event it belongs to. A comma,
        # a semicolon, or a joining word can start the next event.
        # The whole sentence, not the comma-and split. "Monday at 3,
        # Wednesday at 4, and Friday at 5" is one list of days. A second
        # event in that sentence still splits below.
        clauses = []
        for unit in dsr._clauses(text):
            clauses.extend(_same_event_clauses(unit))
        tied = []
        for n, c in enumerate(clauses):
            if n % 50 == 0:
                _check(deadline)
            if _tied_to_row(c, row, text):
                tied.append(c)
        groups = (_by_age(email, text, when, tied, family_tz) if by_age
                  else [(when, tied, _sender_address(email))])
        for group_when, group, sender in groups:
            kind, stmt = _for_this_day(
                group, text, group_when, row, _event_day(row), family_tz,
                deadline)
            if kind == 'tie':
                out.append(('tie', group_when, None, email, sender))
            elif kind == 'one':
                out.append(('one', group_when, stmt, email, sender))
    return out


_FORWARD_SUBJECT_RE = re.compile(r'(?i)^\s*fwd?\s*:')


def _is_forward(email, text):
    return bool(_FORWARD_SUBJECT_RE.match(str(email.get('subject') or ''))
                or 'forwarded message' in text.lower())


def _family_zone(family_tz):
    try:
        return ZoneInfo(family_tz) if family_tz else timezone.utc
    except Exception:
        return timezone.utc


def _by_age(email, text, when, tied, family_tz):
    """[(when, clauses, sender address)]. A plain email is one group, as it
    always was. In a forward, the words inside the forwarded block are as
    old as the original (None when that date cannot be read) and were
    written by the address on the block's own From line; the forwarder's
    own words are as old as the forward and come from the forwarder."""
    sender = _sender_address(email)
    plain = [(when, tied, sender)]
    if not tied or not _is_forward(email, text):
        return plain
    try:
        from verified_reader import forwarded_origin
        tz = _family_zone(family_tz)
        own, inside, origins, senders = [], [], set(), set()
        for clause in tied:
            origin, within = forwarded_origin(clause, email, tz)
            if within:
                inside.append(clause)
                origins.add(origin)
                senders.add(_block_sender_address(clause, email))
            else:
                own.append(clause)
    except Exception:
        return plain
    if not inside:
        return plain
    origin = next(iter(origins)) if len(origins) == 1 else None
    block_sender = next(iter(senders)) if len(senders) == 1 else ''
    groups = []
    if own:
        groups.append((when, own, sender))
    groups.append((origin, inside, block_sender))
    return groups


def _sentence_age_and_sender(email, text, when, sentence, family_tz):
    """(when, sender address) of this one sentence. Inside a forwarded block
    it is the original's date (None when unreadable) and the block's own
    From address ('' when unreadable); anywhere else the email's."""
    sender = _sender_address(email)
    if not _is_forward(email, text):
        return when, sender
    try:
        from verified_reader import forwarded_origin
        origin, within = forwarded_origin(
            sentence, email, _family_zone(family_tz))
    except Exception:
        return when, sender
    if not within:
        return when, sender
    return origin, _block_sender_address(sentence, email)


_BLOCK_FROM_RE = re.compile(
    r'(?i)[\s\-_=*>:]*from:\s*(.{1,200}?)\s*'
    r'(?:\b(?:date|sent|to|cc|bcc|subject|reply-to):|$)')


def _block_sender_address(sentence, email):
    """The address on the From line of the forwarded block this sentence
    sits in, found the way verified_reader.forwarded_origin finds the
    block's date. '' when there is no readable From line."""
    try:
        from verified_reader import (
            _FWD_MARK_RE, _is_forward_subject, msg_text, norm)
        nt = norm(msg_text(email))
        at = nt.find(norm(sentence))
        if at < 0:
            return ''
        marks = [mk.end() for mk in _FWD_MARK_RE.finditer(nt[:at])]
        if not marks and _is_forward_subject(email.get('subject')):
            marks = [mk.start() for mk in re.finditer(r'\bfrom:', nt[:at])][-1:]
        if not marks:
            return ''
        window = nt[marks[-1]:marks[-1] + 700]
        head = _BLOCK_FROM_RE.match(window)
        if not head:
            return ''
        address = parseaddr(head.group(1))[1]
    except Exception:
        return ''
    return _clean_address(address)


# A comma, a semicolon, or a joining word starts a new event only when
# the next piece names one. A day or a date stays with this event only
# when that piece names no other event before the clock.
# "Saturday, October 17, 2026, 10:00 a.m." does not name another event.
# "Saturday, Sunday's dance at 6 PM" does. A time range has none of
# these separators, so "3:30–5:00 PM" stays whole.
_EVENT_SEP_RE = re.compile(
    r'(?i)(;|,|\b(?:and|but|while|whereas|or)\b)')
_ORDINAL_RE = re.compile(r'(?i)\b\d{1,2}(?:st|nd|rd|th)\b')
_WEEKDAY_WORD = (
    r'monday|tuesday|wednesday|thursday|friday|saturday|sunday|'
    r'mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun')
# A plural ("Tuesdays") is that same weekday.
_WEEKDAY_ALT = r'(?:' + _WEEKDAY_WORD + r')s?'
_SHORT_WEEKDAYS = frozenset({
    'mon', 'tue', 'tues', 'wed', 'thu', 'thur', 'thurs', 'fri', 'sat', 'sun'})
_BARE_WEEKDAY_RE = re.compile(r'(?i)\b(' + _WEEKDAY_ALT + r')\b')
_QUALIFIED_DAY_RE = re.compile(
    r'(?i)\b(?:this|next|coming)\s+' + _WEEKDAY_ALT + r'\b')
# Opens with a date or a clock. That alone does not keep the piece:
# "Sunday's dance starts at 6 PM" opens with a day and names a dance.
_CONTINUATION_RE = re.compile(
    r'(?i)^(?:(?:at|on|from)\s+)?'
    r'(?:'
    r'(?:' + _WEEKDAY_ALT + r'|'
    r'january|february|march|april|may|june|july|august|september|'
    r'october|november|december|'
    r'jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\b'
    r'|\d{4}\b'
    r'|\d{1,2}(?:st|nd|rd|th)\b'
    r'|\d{1,2}:\d{2}(?:\s*[ap]\.?m\.?)?'
    r'|\d{1,2}\s*[ap]\.?m\.?'
    r'|noon\b|midnight\b'
    r')')


def _same_event_clauses(unit):
    """One clause per event. Date commas and bare clocks stay put."""
    text = str(unit or '').strip()
    if not text:
        return []
    cuts = []
    for match in _EVENT_SEP_RE.finditer(text):
        if _separator_starts_new_event(text[match.end():]):
            cuts.append((match.start(), match.end()))
    clauses = []
    start = 0
    for sep_at, sep_end in cuts:
        piece = text[start:sep_at].strip(' ,;')
        if piece:
            clauses.append(piece)
        start = sep_end
    tail = text[start:].strip(' ,;')
    if tail:
        clauses.append(tail)
    return clauses


def _leading_piece(text):
    """The words up to the next separator, not the events after that."""
    match = _EVENT_SEP_RE.search(text or '')
    piece = text[:match.start()] if match else (text or '')
    return piece.strip()


def _separator_starts_new_event(rest):
    """Split when the next piece names an event. A date opening stays
    only when nothing else is named before its clock."""
    piece = _leading_piece(rest)
    if not piece:
        return False
    if _CONTINUATION_RE.match(piece):
        return _names_another_event(_before_clock(piece))
    return _names_another_event(piece)


def _before_clock(piece):
    """The words in front of the first clock. Empty when the clock is first."""
    match = _CLOCK_SPAN_RE.search(piece or '')
    return piece[:match.start()] if match else (piece or '')


# Words that only introduce a clock. They are not a second event.
# "Thursday beginning at 5:30" is still Thursday. "Sunday's dance" is not.
_CLOCK_INTRO_WORDS = frozenset({
    'about', 'approximately', 'approx', 'around',
    'begin', 'beginning', 'begins',
    'start', 'starting', 'starts',
    'from', 'will', 'is',
})


def _names_another_event(clause):
    """True when this piece names an event. A date, a clock, or a word
    that only introduces a clock does not."""
    return bool(set(_event_nouns(clause)) - _CLOCK_INTRO_WORDS)


def _event_nouns(clause):
    stripped = _CLOCK_SPAN_RE.sub(' ', clause or '')
    stripped = _ZONE_PHRASE.sub(' ', stripped)
    stripped = _ORDINAL_RE.sub(' ', stripped)
    return {w for w in dsr._words(stripped) if not w.isdigit()}


def _tied_to_row(clause, row, email_text):
    """This one clause is about this event. A sentence that continues
    into a different event is not this event's clause."""
    if len(_same_event_clauses(clause)) != 1:
        return False
    if dsr._binds_row(clause, row, 'event', email_text):
        return True
    # "Class party" is stripped as generic before binding, so the title
    # itself has to be written in this clause. Not in the sentence that
    # merely contains it and then a different event's clock.
    title = dsr._norm(row.get('title') or '')
    return len(title) >= 3 and title in dsr._norm(clause)


# date_second_read's clock pattern ends on a word boundary, which falls
# before the last period of "a.m." / "p.m.". The gap then starts with "."
# so "5:30 p.m. to 7:30 p.m." looks like two starts, and the copy drops
# the period. This span keeps that period with the abbreviation.
_CLOCK_SRC = (
    r'\b('
    r'\d{1,2}(?::\d{2})?\s*[ap]\.m\.'
    r'|\d{1,2}(?::\d{2})?\s*[ap]\.m'
    r'|\d{1,2}(?::\d{2})?\s*[ap]m'
    r'|noon|midnight'
    r'|\d{1,2}:\d{2}'
    r')(?![A-Za-z])')
_CLOCK_SPAN_RE = re.compile(r'(?i)' + _CLOCK_SRC)


def _abbr_period(text, end, matched):
    if (end < len(text) and text[end] == '.'
            and re.search(r'(?i)[ap]\.', matched or '')):
        return end + 1
    return end


def _clock_end(text, end):
    """A clock token runs through its zone label ("5:30 PM Pacific")."""
    zone = _ZONE_TAIL.match(text[end:])
    return end + zone.end() if zone else end


def _with_zone(text, start, end):
    return text[start:_clock_end(text, end)].strip()


# A name that sits in front of a clock belongs to whatever event that
# name is. "Sunday's dance", "the dance", and ", dance" are events.
# "October 17" and "in the gym" are not.
_EVENT_CUE = (
    r'(?:'
    r'\b(?:' + _WEEKDAY_ALT + r")(?:'s)?\s+"
    r"|[A-Za-z]+'s\s+"
    r"|(?<![A-Za-z'])\b(?:the|a|an|our|your|their|its|this|that)\s+"
    r'|[,;]\s*'
    r'|\b(?:and|but|while|whereas|or)\b\s+'
    r')')
_EVENT_NAMING_RE = re.compile(
    r'(?i)' + _EVENT_CUE + r'(?:' + _EVENT_CUE + r")?([A-Za-z][A-Za-z']*)")
_DET_START_RE = re.compile(
    r'(?i)^(?:the|a|an|our|your|their|its|this|that)\b')
_LOCATIVE_BEFORE_RE = re.compile(
    r'(?i)\b(?:in|at|on|from|to|into|inside|near|by)\s+$')


def _anchors(text, row):
    """Where this row's own name sits in the clause."""
    title = str((row or {}).get('title') or '').strip()
    if not title or not text:
        return []
    parts = [re.escape(p) for p in re.findall(r"[A-Za-z0-9']+", title)]
    found = []
    if parts:
        pat = r'(?i)\b' + r'\s+'.join(parts) + r'\b'
        found = [(m.start(), m.end()) for m in re.finditer(pat, text)]
    if found:
        return found
    for word in dsr._words(title):
        for match in re.finditer(r'(?i)\b' + re.escape(word) + r'\b', text):
            found.append((match.start(), match.end()))
    return found


def _is_foreign_noun(word, row):
    nouns = _event_nouns(word)
    if not nouns:
        return False
    own = _event_nouns(str((row or {}).get('title') or ''))
    return not any(dsr._covered(w, own) for w in nouns)


def _foreign_event_between(between, row):
    """True when another event is named in this stretch."""
    text = (between or '').replace('\u2019', "'").replace('\u2018', "'")
    if not text.strip():
        return False
    for match in _EVENT_NAMING_RE.finditer(text):
        word = match.group(1) or ''
        if not _is_foreign_noun(word, row):
            continue
        if (_DET_START_RE.match(match.group(0) or '')
                and _LOCATIVE_BEFORE_RE.search(text[:match.start()])):
            continue
        return True
    return False


def _clock_belongs(text, clock_start, clock_end, row):
    """A clock is this row's only when no other event sits between the
    row's name and the clock. No name, or another event in every gap,
    leaves the time to confirm."""
    return _belongs_at(_belongs_scan(text, row), clock_start, clock_end)


def _belongs_scan(text, row, deadline=None):
    """One pass over the clause. Each later clock asks this instead of
    rereading the words in front of it."""
    _check(deadline)
    return (
        _anchors(text, row),
        _false_short_spans(text, deadline),
        _foreign_spans(text, row, deadline),
    )


def _belongs_at(scan, clock_start, clock_end, deadline=None):
    anchors, false_days, foreign = scan
    if not anchors:
        return False
    for n, (a_start, a_end) in enumerate(anchors):
        if n % 32 == 0:
            _check(deadline)
        if a_end <= clock_start:
            lo, hi = a_end, clock_start
        elif clock_end <= a_start:
            lo, hi = clock_end, a_start
        else:
            continue
        if _gap_has_false_short(false_days, lo, hi):
            continue
        if _gap_has_foreign(foreign, lo, hi):
            continue
        return True
    return False


def _gap_has_false_short(spans, lo, hi):
    """A lowercase short weekday blocks this gap unless the date after
    it sits wholly inside the gap. The old check only saw the gap, so a
    date that runs past the clock does not excuse the word."""
    if not spans:
        return False
    starts = [start for start, _word_end, _date_end in spans]
    i = bisect.bisect_left(starts, lo)
    while i < len(spans) and spans[i][0] < hi:
        _start, word_end, date_end = spans[i]
        if word_end <= hi and (date_end is None or date_end > hi):
            return True
        i += 1
    return False


def _gap_has_foreign(spans, lo, hi):
    """Another event blocks the gap only when the whole naming sits
    inside it. A match that began before the gap is not this gap's."""
    if not spans:
        return False
    starts = [start for start, _end in spans]
    i = bisect.bisect_left(starts, lo)
    while i < len(spans) and spans[i][0] < hi:
        if spans[i][1] <= hi:
            return True
        i += 1
    return False


def _false_short_spans(text, deadline=None):
    """Lowercase 'sat' and 'sun' that are not a real day by themselves.

    (start, end, date_end or None). A date glued on afterwards is kept
    so a later gap can excuse the word only when it contains that date.
    """
    raw = text or ''
    spans = []
    seen = 0
    for match in _BARE_WEEKDAY_RE.finditer(raw):
        stem = _weekday_stem(match.group(1))
        if stem not in _SHORT_WEEKDAYS:
            continue
        if match.group(0)[:1].isupper():
            continue
        if raw[match.end():match.end() + 1] == '.':
            continue
        if seen % 32 == 0:
            _check(deadline)
        seen += 1
        spans.append((
            match.start(), match.end(), _immediate_date_end(raw, match.end())))
    return spans


def _immediate_date_end(text, end):
    """Where the date right after `end` finishes, or None."""
    rest = text[end:]
    gap = re.match(r'^[\s,.]*', rest)
    skip = gap.end() if gap else 0
    hits = dsr.find_dates(rest[skip:], anchor=datetime(2000, 1, 1).date())
    if not hits or int(hits[0].get('start') or 0) != 0:
        return None
    return end + skip + len(str(hits[0].get('raw') or ''))


def _foreign_spans(text, row, deadline=None):
    """(start, end) of other events named in this clause, in order.

    A curly apostrophe is folded without shifting any later index, the
    same way the gap check used to read the stretch between two points.
    """
    raw = text or ''
    norm = raw.replace('\u2019', "'").replace('\u2018', "'")
    spans = []
    seen = 0
    for match in _EVENT_NAMING_RE.finditer(norm):
        if seen % 32 == 0:
            _check(deadline)
        seen += 1
        word = match.group(1) or ''
        if not _is_foreign_noun(word, row):
            continue
        if (_DET_START_RE.match(match.group(0) or '')
                and _LOCATIVE_BEFORE_RE.search(norm[:match.start()])):
            continue
        spans.append((match.start(), match.end()))
    return spans


def _clocks_of_clause(unit, email_text, when, row, deadline=None):
    # Two events in one string have no single clock. The caller passes
    # one event's clause. A clock counts only when no other event is
    # named between this row and that clock. The same time on a later
    # day is a second clock, so this keeps every position. A session
    # folds repeats of one time after the days are assigned.
    if len(_same_event_clauses(unit)) != 1:
        return []
    text = unit or ''
    _check(deadline)
    scan = _belongs_scan(text, row, deadline)
    pieces = []
    covered = []
    for n, ((a, b), start, _end) in enumerate(dsr._shared_meridiem_ranges(text)):
        if n % 32 == 0:
            _check(deadline)
        b = _abbr_period(text, b, text[a:b])
        covered.append((a, b))
        if not _belongs_at(scan, a, b, deadline):
            continue
        pieces.append((a, b, start))
    prev_end = None
    last_plain = None
    for n, match in enumerate(_CLOCK_SPAN_RE.finditer(text)):
        if n % 32 == 0:
            _check(deadline)
        if any(a <= match.start() < b for a, b in covered):
            continue
        end = _abbr_period(text, match.end(), match.group(1))
        hhmm = dsr._clock_of(match.group(1))
        if not hhmm:
            prev_end = end
            continue
        before = text[:match.start()]
        is_end = False
        if prev_end is not None and dsr._RANGE_JOIN_RE.match(text[prev_end:match.start()]):
            is_end = True
        elif dsr._END_CUE_RE.search(before[-24:]):
            is_end = True
        # Another event between this row and this clock: the clock is
        # not this row's. Leave it out rather than guess.
        if not _belongs_at(scan, match.start(), end, deadline):
            prev_end = None
            continue
        if is_end:
            if last_plain is not None:
                left, _right, start_hhmm = pieces[last_plain]
                pieces[last_plain] = (left, end, start_hhmm)
            prev_end = end
            continue
        pieces.append((match.start(), end, hhmm))
        last_plain = len(pieces) - 1
        prev_end = end
    # A zone named once for the whole email ("all times Pacific") is the
    # same on every clock, so it is read once.
    global_zone = _global_zone_phrase(email_text) if pieces else ''
    found = []
    for n, (left, right, hhmm) in enumerate(pieces):
        if n % 32 == 0:
            _check(deadline)
        verbatim = _with_zone(text, left, right)
        if not verbatim:
            continue
        stmt = _decorate(verbatim, when, hhmm, global_zone)
        stmt['start'] = left
        stmt['end'] = _clock_end(text, right)
        found.append(stmt)
    found.extend(_bare_hours(text, found, when, row, scan, deadline))
    return found


# "at 4" and "Friday at 6" are clocks even with no minutes and no AM/PM.
# A date ("October 17") and a minutes clock ("4:00") are not this.
_BARE_HOUR_RE = re.compile(
    r'(?i)(?:\b(?:at|from|around|about|approximately)|[@:])\s*'
    r'(\d{1,2})\b(?!\s*[:.]\d)(?!\s*[ap]\.?\s*m\b)')


def _bare_hours(text, found, when, row, scan, deadline=None):
    """Bare hours keep their place so a later clock cannot move onto them.

    With no AM or PM the hour is not a time we can show. It still belongs
    to the day it follows.
    """
    covered = [(int(c.get('start') or 0), int(c.get('end') or 0)) for c in found]
    out = []
    for n, match in enumerate(_BARE_HOUR_RE.finditer(text or '')):
        if n % 32 == 0:
            _check(deadline)
        start, end = match.start(1), match.end(1)
        if any(a <= start < b for a, b in covered):
            continue
        try:
            hour = int(match.group(1))
        except ValueError:
            continue
        if not 1 <= hour <= 12:
            continue
        if not _belongs_at(scan, start, end, deadline):
            continue
        out.append({
            'hhmm': '',
            'verbatim': match.group(1),
            'zone': '',
            'spec': None,
            'when': when,
            'start': start,
            'end': end,
            'unclear': True,
        })
    return out


def _for_this_day(clauses, email_text, when, row, event_day, family_tz='',
                  deadline=None):
    """Clocks in this email that were stated for this row's day.

    A written date has to be that exact day. A bare weekday is the next
    such day on or after this email's own date in the family's time zone,
    so a later week does not fit an earlier row. A clock with no day still
    counts, unless this email states the event only on other days. Nothing
    is stored, and the caller has already dropped every other account's mail.
    """
    email_day = _local_day(when, family_tz)
    anchor = email_day or event_day
    kept = []
    saw_tie = False
    saw_this = False
    saw_other = False
    undated = []
    undated_tie = False
    for clause in clauses:
        _check(deadline)
        for session in _sessions(
                clause, email_text, when, row, anchor, email_day, deadline):
            clocks = session['clocks']
            fit = _fits(session['days'], event_day)
            distinct = {c['hhmm'] for c in clocks}
            if fit is None:
                if clocks and all(c.get('unclear') for c in clocks):
                    continue
                if len(distinct) > 1:
                    undated_tie = True
                elif clocks:
                    undated.append(_best(clocks))
                continue
            if not fit:
                saw_other = True
                continue
            if clocks and all(c.get('unclear') for c in clocks):
                # "Tuesday at 4" with no AM/PM. The day keeps the blank
                # rather than a clock that was written for another day.
                saw_this = True
                continue
            saw_this = True
            if len(distinct) > 1:
                saw_tie = True
            elif clocks:
                kept.append(_best(clocks))
    if event_day is not None and saw_other and not saw_this:
        undated = []
        undated_tie = False
    kept.extend(undated)
    if undated_tie:
        saw_tie = True
    if saw_tie:
        return 'tie', None
    distinct = {c['hhmm'] for c in kept}
    if len(distinct) > 1:
        return 'tie', None
    if len(distinct) == 1:
        return 'one', _best(kept)
    return None, None


def _sessions(clause, email_text, when, row, anchor, email_day, deadline=None):
    """One session per day, with the clocks written for that day.

    Day names and clock times are tokens in written order. Days listed
    together before a clock, with no clock between them, share that
    clock. A day written directly after a clock, with or without "on",
    belongs to that clock when no earlier day is still waiting. A clock
    written right after a waiting day stays with that day ("Thursday
    at 5:30, Friday at 6"). Further
    days listed with it, and no clock of their own, share that clock
    ("at 4 on Tuesday and Thursday"). Another clock before the next day
    stays with those same days ("4 or 5"). A day that already has a
    clock does not take the next one. Clocks with no
    day stay together. Two different clocks on one day stay in that
    session so the caller can leave the time unconfirmed.
    """
    text = str(clause or '')
    _check(deadline)
    days = [
        {'start': start, 'end': end, 'kind': kind, 'value': value}
        for start, end, kind, value in _day_marks(clause, anchor, email_day)
    ]
    _check(deadline)
    clocks = _clocks_of_clause(clause, email_text, when, row, deadline)
    tokens = [('day', day['start'], day) for day in days]
    tokens.extend(
        ('clock', int(clock.get('start') or 0), clock) for clock in clocks)
    tokens.sort(key=lambda item: (item[1], 0 if item[0] == 'day' else 1))
    grouped = {}
    order = []
    undated = []
    pending = []
    opened = set()
    # The days that took the previous clock. A later clock with no day
    # of its own stays with them ("Tuesday at 4 or 5").
    last = []

    def _give(day, clock):
        key = (day['kind'], day['value'])
        if key not in grouped:
            grouped[key] = {
                'days': [(day['kind'], day['value'])],
                'clocks': [],
            }
            order.append(key)
        grouped[key]['clocks'].append(clock)

    for n, (kind, _pos, payload) in enumerate(tokens):
        if n % 32 == 0:
            _check(deadline)
        if kind == 'day':
            if payload['start'] in opened:
                continue
            pending.append(payload)
            continue
        follow = _following_day(text, payload, days)
        sitting = [
            day for day in pending if _clock_sits_on(text, payload, day)]
        if sitting:
            # "Thursday at 5:30, Friday at 6": the 5:30 sits on Thursday.
            # A comma makes Friday look like this clock's day, but Thursday
            # already has the clock. Days still waiting from the earlier
            # list, with no clock of their own, keep that earlier time.
            head = sitting[0]
            before = [day for day in pending if day['start'] < head['start']]
            if before and last and _listed_together(text, last[-1], before[0]):
                before = _share_listed(text, before, last, grouped, _give)
            owners = before + sitting
            for day in owners:
                _give(day, payload)
            last = list(owners)
            pending = [
                day for day in pending
                if day['start'] > sitting[-1]['start']]
            continue
        if follow is not None and not pending:
            _give(follow, payload)
            opened.add(follow['start'])
            last = [follow]
            continue
        if follow is not None and pending and last:
            # "at 4 on Tuesday and Thursday and at 5:30 on Friday":
            # Thursday is still in the earlier list. Finish that list
            # before this clock opens Friday. A day that is still
            # waiting for its own clock keeps this one instead.
            pending = _share_listed(text, pending, last, grouped, _give)
            if not pending:
                _give(follow, payload)
                opened.add(follow['start'])
                last = [follow]
                continue
        if pending:
            for day in pending:
                _give(day, payload)
            last = list(pending)
            pending = []
            continue
        if last:
            for day in last:
                _give(day, payload)
            continue
        undated.append(payload)
    _share_listed(text, pending, last, grouped, _give)
    sessions = [grouped[key] for key in order]
    if undated:
        sessions.append({'days': [], 'clocks': undated})
    for session in sessions:
        session['clocks'] = _one_clock_each(session['clocks'])
    return sessions


def _clock_sits_on(text, clock, day):
    """True when this clock follows this day, before the next day.

    The words between them ("at", "from", "starting", "around", a colon,
    a dash) only introduce the time. "and" or "or", or another day,
    means the clock was written for what comes after.
    """
    if int(clock.get('start') or 0) < int(day['end']):
        return False
    gap = text[int(day['end']):int(clock.get('start') or 0)]
    if _BARE_WEEKDAY_RE.search(gap):
        return False
    if re.search(r'(?i)\b(?:and|or)\b', gap):
        return False
    return True


def _share_listed(text, pending, last, grouped, give):
    """A waiting day only a comma or "and" away from the day that just
    took a clock shares that clock. The rest stay waiting."""
    prev = last[-1] if last else None
    rest = []
    sharing = True
    for day in pending:
        if sharing and prev is not None and _listed_together(text, prev, day):
            key = (prev['kind'], prev['value'])
            for clock in list(grouped.get(key, {}).get('clocks') or []):
                give(day, clock)
            prev = day
        else:
            sharing = False
            rest.append(day)
    return rest


def _listed_together(text, earlier, later):
    """True when only a comma, "and", "or", or "on" sits between two days."""
    if int(later['start']) < int(earlier['end']):
        return False
    gap = text[int(earlier['end']):int(later['start'])]
    return bool(re.match(
        r'(?i)^[\s,]*(?:(?:and|or)\b\s*)?(?:on\s+)?$', gap))


def _following_day(text, clock, days):
    """The day written directly after this clock, with or without "on".

    Only space, a comma, or "on" may sit between them. A timezone label
    is already part of the clock. "and Thursday" is a later day, not
    this clock's.
    """
    end = int(clock.get('end') or 0)
    tail = _ZONE_TAIL.match(text[end:])
    at = end + tail.end() if tail else end
    gap = re.match(r'(?i)^[\s,]*(?:on\s+)?', text[at:])
    if not gap:
        return None
    return _day_at(text, days, at + gap.end())


def _day_at(text, days, at):
    """The day token at this index. A weekday that only labels the date
    after it ("on Thursday, October 15") resolves to that date."""
    if at is None:
        return None
    for day in days:
        if day['start'] == at:
            return day
    later = [day for day in days if day['start'] > at]
    if not later:
        return None
    nxt = min(later, key=lambda day: day['start'])
    gap = text[at:nxt['start']]
    if re.match(r'(?i)^(?:' + _WEEKDAY_ALT + r')?[\s,.]*$', gap):
        return nxt
    return None


def _one_clock_each(clocks):
    """One copy of each time inside a session. The same time on another
    day is a different session and stays."""
    grouped = {}
    order = []
    for clock in clocks or []:
        hhmm = clock.get('hhmm')
        if hhmm not in grouped:
            order.append(hhmm)
            grouped[hhmm] = []
        grouped[hhmm].append(clock)
    return [_best(grouped[hhmm]) for hhmm in order]


def _local_day(when, family_tz):
    """The calendar day of this email where the family lives.

    A receipt stamp is UTC, so Tuesday evening in New York is already
    Wednesday there. Weekdays use this day. Which email is newer still
    uses the original stamp.
    """
    if when is None:
        return None
    zone = str(family_tz or '').strip()
    if zone and when.tzinfo is not None:
        try:
            return when.astimezone(ZoneInfo(zone)).date()
        except Exception:
            pass
    return when.date()


def _fits(days, event_day):
    """True when these days include the row's day, False when they are
    other days, None when no day was stated. A row with no day of its own
    is not refused a clock."""
    if event_day is None:
        return True
    if not days:
        return None
    explicit = [value for kind, value in days if kind == 'date']
    if explicit:
        return event_day in explicit
    return event_day.weekday() in [value for kind, value in days if kind == 'weekday']


def _weekday_stem(word):
    text = str(word or '').lower()
    if text.endswith('s') and text[:-1] in dsr._READER_WEEKDAYS:
        text = text[:-1]
    return text if text in dsr._READER_WEEKDAYS else ''


def _next_weekday(email_day, week_index):
    """The next such weekday on or after this email's own date."""
    return email_day + timedelta(days=(week_index - email_day.weekday()) % 7)


def _date_follows(text, end, date_at):
    """True when only space, a comma, or a period sits before that date."""
    return bool(re.match(r'^[\s,.]*$', text[end:date_at]))


def _followed_by_date(text, end):
    return _immediate_date_end(text, end) is not None


def _false_short_day_in(text):
    """'sat' and 'sun' inside a sentence are not Saturday and Sunday."""
    for match in _BARE_WEEKDAY_RE.finditer(text or ''):
        stem = _weekday_stem(match.group(1))
        if stem not in _SHORT_WEEKDAYS:
            continue
        if match.group(0)[:1].isupper():
            continue
        if text[match.end():match.end() + 1] == '.':
            continue
        if _followed_by_date(text, match.end()):
            continue
        return True
    return False


def _day_marks(clause, anchor, email_day):
    """(start, end, 'date'|'weekday', value) for days this clause states.

    A weekday that only labels the date after it ("Saturday, October 17")
    is not a second day. A bare weekday, including a plural, is the next
    such day on or after this email's own date. "this Thursday" and
    "next Thursday" are that exact day.
    """
    text = str(clause or '')
    explicit = []
    if anchor is not None:
        for hit in dsr.find_dates(text, anchor=anchor):
            day = dsr._day_of(hit.get('date'))
            raw = str(hit.get('raw') or '')
            if day is None or not raw:
                continue
            start = int(hit.get('start') or 0)
            explicit.append((start, start + len(raw), day))
        from date_reader import to_iso
        for match in _QUALIFIED_DAY_RE.finditer(text):
            if any(a <= match.start() < b or a < match.end() <= b
                   for a, b, _day in explicit):
                continue
            day = dsr._day_of(to_iso(match.group(0), anchor=anchor))
            if day is None:
                continue
            explicit.append((match.start(), match.end(), day))
    covered = [(a, b) for a, b, _day in explicit]
    marks = [(start, end, 'date', day) for start, end, day in explicit]
    for match in _BARE_WEEKDAY_RE.finditer(text):
        start, end = match.start(), match.end()
        if any(a <= start < b or a < end <= b for a, b in covered):
            continue
        # "Sunday's dance" names the event. It is not a session on Sunday.
        if re.match(r"(?i)^['\u2019]s\b", text[end:]):
            continue
        stem = _weekday_stem(match.group(1))
        week = dsr._READER_WEEKDAYS.get(stem)
        if week is None:
            continue
        followed = False
        later = [item for item in explicit if item[0] >= end]
        if later:
            nxt = min(later)
            followed = _date_follows(text, end, nxt[0])
        # "sat" inside a sentence is not Saturday. A capital, a period
        # ("Sat."), or a written date after it is.
        if stem in _SHORT_WEEKDAYS and not (
                match.group(0)[:1].isupper()
                or text[end:end + 1] == '.'
                or followed):
            continue
        if followed:
            continue
        if email_day is None:
            continue
        marks.append((start, end, 'date', _next_weekday(email_day, week)))
    marks.sort(key=lambda item: item[0])
    return marks


def _decorate(verbatim, when, hhmm, global_zone=''):
    zone = _zone_phrase(verbatim)
    if not zone and global_zone:
        zone = global_zone
        verbatim = f'{verbatim} {zone}'
    return {
        'hhmm': hhmm,
        'verbatim': verbatim.strip(),
        'zone': zone or '',
        'spec': _zone_spec(zone) if zone else None,
        'when': when,
    }


def _choose(readings):
    ones = [r for r in readings if r[0] == 'one']
    ties = [r for r in readings if r[0] == 'tie']
    if not ones:
        return None
    clocks = {r[2]['hhmm'] for r in ones}
    if len(clocks) == 1 and not ties:
        return _best([r[2] for r in ones])
    if any(r[1] is None for r in ones + ties):
        return None
    newest = max(r[1] for r in ones + ties)
    top_ones = [r for r in ones if r[1] == newest]
    top_ties = [r for r in ties if r[1] == newest]
    if top_ties or len({r[2]['hhmm'] for r in top_ones}) != 1:
        return None
    return _best([r[2] for r in top_ones])


# A move is read by its own strict reader, not the generic one. Overwriting
# a real time is the worst thing this file does, so the sentence has to
# be about this row by name, say it moved TO a clock, and name nothing
# else in between. A second session added by a later email, a rain plan,
# or "the planning meeting has moved" also names a new clock and is not
# this event moving.
_NOT_A_MOVE_RE = re.compile(
    r'(?i)\b(?:second|another|additional|added|adding|also|extra|both|each|'
    r'either|if|unless|in\s+case|in\s+the\s+event|weather|rain(?:s|y|ing)?|'
    r'tentative(?:ly)?|might|could|possibly|proposed|considering)\b'
    r'|(?-i:\bmay\b)|\?')
_MONTH_WORD = (
    r'(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|'
    r'aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)')
_BETWEEN_NAME_AND_VERB = (
    r'(?:[\s,]'
    r'|\bon\b|\b(?:this|next|coming)\b'
    r'|\b' + _WEEKDAY_ALT + r'\b\.?'
    r'|\b' + _MONTH_WORD + r'\b\.?\s*\d{1,2}(?:st|nd|rd|th)?\b'
    r'|\b\d{4}\b|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b'
    r'|\b(?:has|have|had|is|was|been|being|will|be|now)\b)*')
_MOVED_TO = (
    r'(?:moved|rescheduled|changed|pushed\s+back|pushed|shifted|switched)'
    r'(?:\s+from\s+(?P<old>' + _CLOCK_SRC + r'))?'
    r'\s+to\s+(?:(?:start|begin)\s+at\s+)?')
_IS_NOW = r'(?:is|will)\s+now(?:\s+(?:start|begin|be))?(?:\s+at)?\s+'
_RANGE_AFTER_RE = re.compile(
    r'(?i)^\s*(?:[-\u2013\u2014]|to\b|until\b|till\b|through\b|thru\b)\s*'
    r'(?:\d|noon\b|midnight\b)')


# The sentence has to BEGIN with the row's name, after nothing but these
# notice words. The list is closed on purpose: a place, a grade or another
# school in front of the name ("At Lincoln, the ...", "For fifth graders,
# the ...") scopes the sentence to something else.
_MOVE_LEAD_INS = (
    'please note a change', 'please note', 'note', 'reminder', 'a reminder',
    'a quick reminder', 'update', 'an update', 'a quick update',
    'a quick note', 'a change', 'time change', 'schedule change',
    'change of time', 'correction', 'heads up', 'fyi', 'important')
_MOVE_LEAD = (
    r'[\s"\'\u201c\u201d\u2018\u2019(\[]*'
    r'(?:(?:' + '|'.join(
        re.escape(w) for w in sorted(_MOVE_LEAD_INS, key=len, reverse=True))
    + r')\b(?:\s+that\b)?\s*[:,\-\u2013\u2014]?\s*)*'
    r'(?:(?:the|our|this|your)\s+)?')


def _move_sentence_re(name):
    """The sentence shape for a row called `name`, or None when the name is
    too short to stand on its own."""
    words = name.split()
    if len(name) < 4 or not words:
        return None
    phrase = r'\s+'.join(re.escape(w) for w in words)
    return re.compile(
        r'(?i)' + _MOVE_LEAD + phrase + r'(?![\w\'\u2019])'
        + _BETWEEN_NAME_AND_VERB + r'\s*'
        r'(?:' + _MOVED_TO + r'|' + _IS_NOW + r')'
        r'(?P<new>' + _CLOCK_SRC + r')')


def _move_name(row):
    title = str(row.get('title') or '').strip()
    return title.split(':', 1)[1].strip() if ':' in title else title


def _squeeze(text):
    return ' '.join(str(text or '').lower().split())


def _held(email, cache):
    """[text, squeezed text, sentences or None] for one email, read once."""
    held = cache.get(id(email))
    if held is None:
        text = dsr._email_text(email)
        held = cache[id(email)] = [text, _squeeze(text), None]
    return held


def _sentences_of(held):
    if held[2] is None:
        held[2] = dsr._clauses(held[0])
    return held[2]


# Words that may follow the new clock without being a restriction.
_SCOPE_STOP = frozenset(
    'for only at in the of a an and all on to our this just next coming'.split())
_WEEKDAY_FULL_RE = re.compile(
    r'(?i)\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)s?\b')
_PLAIN_TAIL_RE = re.compile(
    r'(?i)\b(?:on|this|next|coming)\b|[\s,.!?"\'\u201c\u201d\u2018\u2019()\[\]]')


_ABBREVIATION_RE = re.compile(
    r'(?i)(?:\b(?:st|dr|mt|mr|mrs|ms|jr|sr|ave|blvd|rd|ft|no|vs|etc|inc)'
    r'|\b[a-z]|[ap]\.m)\.$')


def _sentence_end(text, at):
    """Where the sentence that holds index `at` stops: just past its closing
    mark, or at a line break. A period after "a.m.", "St." or an initial,
    or before a lowercase word or a digit, does not end it. A clock that
    itself ends in "a.m." / "p.m." is already followed by its closing mark
    when a new sentence or line starts right after it."""
    if at and text[at - 1] == '.' and _AM_PM_PERIOD_RE.search(text[:at]):
        gap = text[at:at + 12]
        if not gap.strip() or '\n' in gap[:len(gap) - len(gap.lstrip())] or (
                gap.lstrip()[:1].isupper()):
            return at
    for match in re.finditer(r'[.!?]+["\'\u201d\u2019)\]]*(?=\s|$)|\n', text[at:]):
        stop = at + match.end()
        if text[at + match.start()] == '\n':
            return at + match.start()
        if text[at + match.start()] == '.' and _ABBREVIATION_RE.search(
                text[:at + match.start() + 1]):
            continue
        nxt = text[stop:stop + 12].lstrip()[:1]
        if nxt and (nxt.islower() or nxt.isdigit()):
            continue
        return stop
    return len(text)


_TOKEN_RE = re.compile(r'[a-z0-9]+')
_RANGE_GAP_RE = re.compile(r'\s*[-\u2013]\s*|\s+(?:to|through)\s+')
_DIGITS_RE = re.compile(r'(\d+)([a-z]*)')
_ORDINAL_SUFFIXES = frozenset(('st', 'nd', 'rd', 'th'))
_ORDINAL_WORDS = {
    w: str(n) for n, w in enumerate(
        'first second third fourth fifth sixth seventh eighth ninth tenth '
        'eleventh twelfth'.split(), 1)}
_CARDINAL_WORDS = {
    w: str(n) for n, w in enumerate(
        'one two three four five six seven eight nine ten eleven '
        'twelve'.split(), 1)}


def _number_of(token):
    """(normalized number, written as an ordinal) for a token that is a
    number, else None: "5th" and "fifth" are 5, "05" is 5, "5b" stays 5b."""
    if token in _ORDINAL_WORDS:
        return _ORDINAL_WORDS[token], True
    if token in _CARDINAL_WORDS:
        return _CARDINAL_WORDS[token], False
    hit = _DIGITS_RE.fullmatch(token)
    if hit:
        digits, suffix = str(int(hit.group(1))), hit.group(2)
        if suffix in _ORDINAL_SUFFIXES:
            return digits, True
        return digits + suffix, False
    if any(c.isdigit() for c in token):
        return token, False
    return None


def _qualifier_of(word):
    if word in ('graders', 'grader', 'grades'):
        return 'grade'
    # "rooms" is "room"; "campus" and "class" are not plurals.
    if len(word) > 3 and word.endswith('s') and not word.endswith(('ss', 'us')):
        return word[:-1]
    return word


def _scope_items(text, keep_qualifiers):
    """The plain words of a text, and its numbers each tied to the word that
    names them ("Room 202", "Grade 5", "5th grade", "fifth graders", "Rooms
    201-202"), as one set. A number with no such word is ('', number): it
    matches that number under any word. A word that names a number is a
    plain word only when `keep_qualifiers`, as on a row, so "the North
    Campus" is still carried by a row at "North Campus 2"."""
    lowered = text.lower()
    tokens = [(m.group(), m.start(), m.end())
              for m in _TOKEN_RE.finditer(lowered)]
    groups = []
    i = 0
    while i < len(tokens):
        found = _number_of(tokens[i][0])
        if found is None:
            i += 1
            continue
        first, number, ordinal = i, found[0], found[1]
        while i + 1 < len(tokens):
            nxt = _number_of(tokens[i + 1][0])
            gap = lowered[tokens[i][2]:tokens[i + 1][1]]
            if nxt is None or not _RANGE_GAP_RE.fullmatch(gap):
                break
            number += '-' + nxt[0]
            ordinal = ordinal or nxt[1]
            i += 1
        groups.append((first, i, number, ordinal))
        i += 1
    in_number = {j for first, last, _n, _o in groups
                 for j in range(first, last + 1)}
    claimed = set()
    numbered = set()
    for first, last, number, ordinal in groups:
        qualifier = ''
        before, after = first - 1, last + 1
        if (before >= 0 and before not in in_number
                and before not in claimed
                and tokens[before][0].isalpha()
                and tokens[before][0] not in _SCOPE_STOP):
            qualifier = tokens[before][0]
            claimed.add(before)
        elif (ordinal and after < len(tokens) and after not in in_number
                and tokens[after][0].isalpha()
                and tokens[after][0] not in _SCOPE_STOP):
            qualifier = tokens[after][0]
            claimed.add(after)
        numbered.add((_qualifier_of(qualifier) if qualifier else '', number))
    items = set(numbered)
    for j, (token, _s, _e) in enumerate(tokens):
        if (token.isalpha() and j not in in_number and token not in _SCOPE_STOP
                and (keep_qualifiers or j not in claimed)):
            items.add(token)
    return items


def _tail_scope(sentence, at, stop, marks):
    """What the sentence says after the new clock, as a set of items the row
    itself would have to carry: plain words, and numbers with the word they
    belong to ("Room 202", "Grade 5"), which count as one thing. Spaces,
    commas, "on", "this", "next", "coming", the days already read, and the
    closing mark are nothing. Anything else is a restriction ("for fifth
    graders only", "at the North Campus"). None when the rest is neither
    nothing nor readable items, so the sentence is not a move statement."""
    tail = list(sentence[at:stop])
    for start, end, _kind, _value in marks:
        for i in range(max(start, at), min(end, stop)):
            tail[i - at] = ' '
    tail = _WEEKDAY_FULL_RE.sub(' ', ''.join(tail))
    if not _PLAIN_TAIL_RE.sub('', tail):
        return frozenset()
    items = _scope_items(tail, keep_qualifiers=False)
    return frozenset(items) if items else None


def _row_items(row):
    text = f"{row.get('title') or ''} {row.get('location') or ''}"
    return _scope_items(text, keep_qualifiers=True)


def _scope_on_row(scope, row):
    have = _row_items(row)
    for item in scope:
        if isinstance(item, tuple) and not item[0]:
            if not any(isinstance(h, tuple) and h[1] == item[1]
                       for h in have):
                return False
        elif item not in have:
            return False
    return True


def _move_statements(row, emails, family_tz, deadline, event_day, cache=None):
    """Sentences, in emails from this family's own mailbox, that say this
    row's event moved to a new clock on this row's own day. `cache` holds
    each email's text and sentences between rows."""
    pattern = _move_sentence_re(_move_name(row))
    if pattern is None or event_day is None:
        return []
    name = _squeeze(_move_name(row))
    cache = {} if cache is None else cache
    found = []
    seen = 0
    for email in emails:
        _check(deadline)
        if not _same_account(email, row):
            continue
        if not _verified_owner([row, email]) or not _message_id(email):
            continue
        held = _held(email, cache)
        text, lowered, _pieces = held
        if name not in lowered:
            continue
        pieces = _sentences_of(held)
        when = _received(email)
        email_day = _local_day(when, family_tz)
        anchor = email_day or event_day
        for sentence in pieces:
            seen += 1
            if seen % 50 == 0:
                _check(deadline)
            hit = pattern.match(sentence)
            if not hit or _NOT_A_MOVE_RE.search(sentence):
                continue
            start, end = hit.start('new'), hit.end('new')
            end = _abbr_period(sentence, end, hit.group('new'))
            new_hhmm = dsr._clock_of(hit.group('new'))
            old = hit.group('old')
            old_hhmm = dsr._clock_of(old) if old else ''
            if not new_hhmm or (old and not old_hhmm):
                continue
            if _RANGE_AFTER_RE.match(_clock_tail(sentence, end)):
                continue
            marks = _day_marks(sentence, anchor, email_day)
            if any(mark[3] != event_day for mark in marks):
                continue
            after = _clock_end(sentence, end)
            stop = _sentence_end(sentence, after)
            scope = _tail_scope(sentence, after, stop, marks)
            if scope is None:
                continue
            age, sender = _sentence_age_and_sender(
                email, text, when, sentence, family_tz)
            if age is None or not sender:
                continue
            stmt = _decorate(_with_zone(sentence, start, end), age, new_hhmm,
                             _global_zone_phrase(text))
            stmt.update(clause=sentence, email=email, old=old_hhmm,
                        sender=sender, scope=scope,
                        dated=any(mark[0] < stop for mark in marks))
            found.append(stmt)
    return found


def _clock_tail(sentence, end):
    return sentence[_clock_end(sentence, end):]


def _verified_owner(records):
    from source_link_repair import verified_owner
    return verified_owner(records)


def _message_id(email):
    from source_link_repair import message_id
    return message_id(email)


def _same_email(a, b):
    ida, idb = _email_id(a), _email_id(b)
    return ida == idb if ida and idb else a is b


def _clean_address(address):
    address = str(address or '').strip().lower()
    return address if '@' in address else ''


def _sender_address(email):
    return _clean_address(parseaddr(str(email.get('sender') or ''))[1])


def _has_phrase(text, phrase):
    return re.search(
        r"(?<![\w'\u2019])" + re.escape(phrase) + r"(?![\w'\u2019])",
        text) is not None


def _same_name(a, b):
    """Two squeezed event names that are the same event: equal, or one
    holds the other as whole words ("PTO Walkathon" / "Walkathon")."""
    if not a or not b:
        return False
    return a == b or _has_phrase(a, b) or _has_phrase(b, a)


def _move_applies(move, row, have, event_day, ctx):
    """The statement is about this row: every word it puts after the clock
    is on the row, every number with the word it belongs to ("Room 202") is
    on the row too, and it names one occurrence of the event."""
    if not _scope_on_row(move['scope'], row):
        return False
    return _names_one_occurrence(row, move, have, event_day, ctx)


def _is_the_moved_event(other, clock, move, ctx):
    """The writer's own row for the correction: at the new clock, and
    citing the move's email or one received after it. A session that was
    already at that time before the move cites something older, or
    nothing, and is not this."""
    if clock != move['hhmm']:
        return False
    ids = _row_ids(other)
    if not ids:
        return False
    for email in ctx['emails']:
        if _email_id(email) not in ids or not _same_account(email, other):
            continue
        if _same_email(email, move['email']):
            return True
        when = _received(email)
        if when is not None and move['when'] is not None and when >= move['when']:
            return True
    return False


def _names_one_occurrence(row, move, have, event_day, ctx):
    """A dated sentence moves only its own day. An undated one moves an
    event only when that event has one day and one session: no other row
    of the same name on another day, or at another time on this day, and no
    email that puts the name on another day."""
    dated = bool(move['dated'])
    name = _squeeze(_move_name(row))
    if not name:
        return False
    for other in ctx['rows']:
        if other is row:
            continue
        if not _same_name(name, _squeeze(_move_name(other))):
            continue
        day, clock = ctx['seen'].get(id(other)) or (
            _event_day(other), dsr._clock_of(other.get('time')) or '')
        if day == event_day:
            if (clock and clock != have
                    and not _is_the_moved_event(other, clock, move, ctx)):
                return False
        elif not dated:
            return False
    return dated or not _name_on_another_day(row, name, event_day, ctx)


def _name_on_another_day(row, name, event_day, ctx):
    deadline = ctx['deadline']
    seen = 0
    for email in ctx['emails']:
        _check(deadline)
        if not _same_account(email, row):
            continue
        held = _held(email, ctx['cache'])
        if name not in held[1]:
            continue
        when = _received(email)
        email_day = _local_day(when, ctx['tz'])
        anchor = email_day or event_day
        for sentence in _sentences_of(held):
            seen += 1
            if seen % 50 == 0:
                _check(deadline)
            if not _has_phrase(_squeeze(sentence), name):
                continue
            if any(mark[3] != event_day
                   for mark in _day_marks(sentence, anchor, email_day)):
                return True
    return False


def _explicit_move(readings, moves, have, row, applies=None):
    """The move statement to apply to this row, or None.

    The newest move says one clock, different from the row's, and (when
    `applies` is given) every newest statement is about this row. The
    other emails' readings pass `_evidence_ok`."""
    if not have or not moves:
        return None
    newest = max(m['when'] for m in moves)
    top = [m for m in moves if m['when'] == newest]
    if len({m['hhmm'] for m in top}) != 1 or top[0]['hhmm'] == have:
        return None
    move = _best(top)
    if move['old'] and move['old'] != have:
        return None
    if not _evidence_ok(readings, move, have, row):
        return None
    if applies is not None and not all(applies(m) for m in top):
        return None
    return move


def _evidence_ok(readings, move, have, row):
    """Every other email's reading of the row is either older and says
    exactly the row's clock, or is at or after the move and says exactly
    the move's clock (a reminder that agrees with it). At least one older
    reading came from the move's own sender address. Each of those emails
    must be from the same verified mailbox owner as the row and the
    correction, and have its own message id, different from the
    correction's."""
    address = move['sender']
    newest = move['when']
    correction = move['email']
    correction_id = _message_id(correction)
    others = [r for r in readings if r[3] is not correction]
    if not address or not others or not correction_id:
        return False
    older_from_sender = False
    for kind, when, stmt, email, sender in others:
        other_id = _message_id(email)
        if not other_id or other_id == correction_id:
            return False
        if not _verified_owner([row, correction, email]):
            return False
        if kind != 'one' or when is None:
            return False
        if when < newest:
            if stmt['hhmm'] != have:
                return False
            older_from_sender = older_from_sender or sender == address
        elif stmt['hhmm'] != move['hhmm']:
            return False
    return older_from_sender


def _holds_one_clock(text):
    text = str(text or '')
    if len(_CLOCK_SPAN_RE.findall(text)) != 1:
        return False
    return not list(dsr._shared_meridiem_ranges(text))


def _apply_move(row, move, have, event_day, family_tz, on_move):
    """True when the row moved. A callback that answers exactly False
    refuses the move, and then nothing about the row changes."""
    old_time = row.get('time')
    shown, local_day, date_hhmm = _display(move, event_day, family_tz)
    if on_move and on_move(row, move['email']) is False:
        return False
    _write(row, shown, local_day, date_hhmm)
    row['_time_moved_from'] = old_time
    row['source_quote'] = move['clause']
    description = row.get('description')
    if isinstance(description, str) and description:
        row['description'] = drop_time_clause(description, have)
    if not on_move:
        row['_time_moved_by'] = _email_id(move['email'])
    return True


# ------------------------------------------------- the old time clause

_SPLIT_RE = re.compile(r'(?<=[.!?])\s+|\n+')
_AM_PM_PERIOD_RE = re.compile(r'(?i)[ap]\.m\.$')
_LEAD_IN_RE = re.compile(
    r'(?i)(?:(?<![\w])(?:doors\s+open|gates\s+open|kicks?\s+off|takes\s+place|'
    r'starts?|begins?|opens?|is|runs|held|scheduled)\s+)?'
    r'(?:(?<![\w])(?:at|from|for)\s+|@\s*)?$')
_RANGE_TO_END_RE = re.compile(
    r'(?i)^\s*(?:[-\u2013\u2014]|to\b|until\b|till\b|through\b|thru\b)\s*')
_RANGE_FROM_START_RE = re.compile(
    r'(?i)(?:' + _CLOCK_SRC + r')\s*(?:[-\u2013\u2014]|to|until|till|through|thru)\s*$')
_DANGLING_RE = re.compile(r'^(?:\s|[,;:\-\u2013\u2014])+|^(?:and\b)\s*', re.I)
_DANGLING_END_RE = re.compile(
    r'(?:\s|[,;:\-\u2013\u2014]|(?<![\w])and(?![\w]))+$', re.I)
_END_MARKS_RE = re.compile(r'^[\s.!?"\'\u201d\u2019)\]]*$')
_JOIN_PUNCT = ',;:.!?)]\u201d\u2019'


def _sentence_pieces(text):
    """[[sentence, separator after it]]: the separators are kept as written.
    A sentence does not end at "a.m." when a lowercase word, a digit or a
    dash follows ("10:00 a.m. to 1:00 p.m.")."""
    pieces = []
    at = 0
    for match in _SPLIT_RE.finditer(text):
        before = text[at:match.start()]
        after = text[match.end():match.end() + 1]
        if ('\n' not in match.group() and _AM_PM_PERIOD_RE.search(before)
                and after and (after.islower() or after.isdigit()
                               or after in '-\u2013\u2014')):
            continue
        pieces.append([before, match.group()])
        at = match.end()
    pieces.append([text[at:], ''])
    return pieces


def _cut_one_clock(sentence, hhmm):
    """The sentence with the first time phrase that states `hhmm` removed,
    or None when it states no such clock (or only as the end of a range)."""
    for match in _CLOCK_SPAN_RE.finditer(sentence):
        if dsr._clock_of(match.group(1)) != hhmm:
            continue
        if _RANGE_FROM_START_RE.search(sentence[:match.start()]):
            continue
        end = _clock_end(sentence, _abbr_period(
            sentence, match.end(), match.group(1)))
        reach = _RANGE_TO_END_RE.match(sentence[end:])
        if reach:
            second = _CLOCK_SPAN_RE.match(sentence, end + reach.end())
            if second:
                end = _clock_end(sentence, _abbr_period(
                    sentence, second.end(), second.group(1)))
        start = match.start()
        lead = _LEAD_IN_RE.search(sentence[:start])
        if lead:
            start = lead.start()
        left, right = sentence[:start], sentence[end:]
        if not right.strip() and sentence[end - 1:end] == '.' and (
                _AM_PM_PERIOD_RE.search(sentence[:end])):
            right = '.'
        return left, right
    return None


def _tidy_cut(left, right, original):
    gap = left[:len(left) - len(left.lstrip())]
    at_start = not left.strip()
    core_left, core_right = left.strip(), right.strip()
    if at_start:
        while True:
            more = _DANGLING_RE.sub('', core_right)
            if more == core_right:
                break
            core_right = more
        text = core_right
    elif not core_right or _END_MARKS_RE.match(core_right):
        trimmed = _DANGLING_END_RE.sub('', core_left)
        text = trimmed + core_right.strip() if trimmed else core_right
    else:
        if core_left[-1:] in ',;:' and core_right[:1] in ',;:':
            core_right = core_right[1:].lstrip()
        if core_right[:1] in _JOIN_PUNCT or not core_right:
            text = core_left + core_right
        else:
            text = core_left + ' ' + core_right
    if not any(ch.isalnum() for ch in text):
        return ''
    if at_start:
        first = next((i for i, ch in enumerate(text) if ch.isalpha()), None)
        first_before = original.lstrip()[:1]
        if first is not None and not first_before.islower():
            text = text[:first] + text[first].upper() + text[first + 1:]
    return gap + text


def drop_time_clause(text, hhmm):
    """`text` with only the time phrase that states `hhmm` taken out of each
    sentence that states it. Removal only: nothing is added or reordered,
    sentences that never state the clock are returned exactly as written,
    and a sentence left with nothing but punctuation goes."""
    if not isinstance(text, str) or not text or not hhmm:
        return text
    if not any(dsr._clock_of(m.group(1)) == hhmm
               for m in _CLOCK_SPAN_RE.finditer(text)):
        return text
    pieces = _sentence_pieces(text)
    out = []
    for n, (sentence, sep) in enumerate(pieces):
        changed = sentence
        for _ in range(6):
            cut = _cut_one_clock(changed, hhmm)
            if cut is None:
                break
            changed = _tidy_cut(cut[0], cut[1], changed)
            if not changed:
                break
        if changed == sentence:
            out.append([sentence, sep])
        elif changed:
            out.append([changed, sep])
        elif out and not any(s for s, _sep in pieces[n + 1:]):
            out[-1][1] = sep
    return ''.join(sentence + sep for sentence, sep in out)


def _best(statements):
    def key(stmt):
        return (
            1 if stmt.get('zone') else 0,
            stmt.get('when') or datetime.min.replace(tzinfo=timezone.utc),
            len(stmt.get('verbatim') or ''),
        )
    return max(statements, key=key)


# ----------------------------------------------------------------- display


def _display(statement, event_day, family_tz):
    """(words, local day, local HH:MM). A zone change can cross midnight."""
    verbatim = statement['verbatim']
    spec = statement.get('spec')
    if not spec:
        hhmm = None if statement.get('zone') else statement['hhmm']
        return verbatim, event_day, hhmm
    local = _as_family(statement['hhmm'], spec, event_day, family_tz)
    if not local:
        return verbatim, event_day, None
    if local['same'] or not local.get('label'):
        hhmm = statement['hhmm'] if local['same'] else None
        return verbatim, event_day, hhmm
    extra = f"({local['pretty']} {local['label']})"
    shown = verbatim if extra.lower() in verbatim.lower() else f'{verbatim} {extra}'
    return shown, local['day'], local['hhmm']


def _as_family(hhmm, spec, event_day, family_tz):
    if not spec or not family_tz or not event_day or not hhmm:
        return None
    try:
        fam = ZoneInfo(family_tz)
    except Exception:
        return None
    try:
        hour, minute = int(hhmm[:2]), int(hhmm[3:5])
        if spec[0] == 'fixed':
            src = timezone(timedelta(hours=spec[1]))
        else:
            src = ZoneInfo(spec[1])
        start = datetime(event_day.year, event_day.month, event_day.day,
                         hour, minute, tzinfo=src)
        there = start.astimezone(fam)
    except Exception:
        return None
    label = _FAMILY_LABEL.get(family_tz)
    pretty = ''
    if label:
        pretty = datetime.strptime(there.strftime('%H:%M'), '%H:%M').strftime('%-I:%M %p')
    return {
        'same': start.utcoffset() == there.utcoffset(),
        'hhmm': there.strftime('%H:%M'),
        'day': there.date(),
        'label': label,
        'pretty': pretty,
    }


def _write(row, shown, day, date_hhmm):
    row['time'] = shown
    raw = str(row.get('date') or '')
    match = _DAY.match(raw)
    if not match:
        return
    if hasattr(day, 'isoformat'):
        day_s = day.isoformat()
    else:
        day_s = match.group(1)
    if date_hhmm:
        row['date'] = f'{day_s} {date_hhmm}'
    elif day_s != match.group(1) or len(raw) > 10:
        # A zone we could not convert must not stay on the date as if it
        # were already the family's clock. A converted day still moves.
        row['date'] = day_s


def _zone_spec(phrase):
    text = re.sub(r'\s+', ' ', str(phrase or '').strip().lower())
    text = text.replace(' time', '').strip()
    if text in _FIXED_HOURS:
        return ('fixed', _FIXED_HOURS[text])
    parts = text.split()
    if len(parts) >= 2 and (parts[0], parts[1]) in _FIXED_NAME:
        return ('fixed', _FIXED_NAME[(parts[0], parts[1])])
    if text in _NAMED_ZONE:
        return ('iana', _NAMED_ZONE[text])
    return None


def _zone_phrase(text):
    match = _ZONE_PHRASE.search(str(text or ''))
    return match.group(1) if match else ''


def _global_zone_phrase(text):
    match = dsr._GLOBAL_TZ_RE.search(str(text or ''))
    if not match:
        return ''
    return _zone_phrase(match.group(0))


# ------------------------------------------------------------------- whose


def _skip(row):
    if not isinstance(row, dict) or row.get('_check_hidden'):
        return True
    if row.get('_parent_decision_id'):
        return True
    if row.get('_school_calendar') or row.get('_school_calendar_key'):
        return True
    marks = ' '.join(str(row.get(k) or '') for k in (
        'source_sender', 'source_subject', 'source')).lower()
    if 'published school calendar' in marks or 'school_calendar' in marks:
        return True
    try:
        from curated_events import is_curated_row
        if is_curated_row(row):
            return True
    except Exception:
        pass
    return False


def _email_id(email):
    for key in ('gmail_id', 'id', 'message_id'):
        value = str(email.get(key) or '').strip()
        if value:
            return value
    return ''


def _row_ids(row):
    found = set()
    for key in ('gmail_id', 'source_email_id'):
        value = str(row.get(key) or '').strip()
        if value:
            found.add(value)
    return found


def _mailbox(record, keys):
    for key in keys:
        value = str(record.get(key) or '').strip()
        if value:
            return value
    return ''


def _same_account(email, row):
    box = _mailbox(email, ('source_mailbox_user_id', 'mailbox_user_id', 'user_id'))
    row_box = _mailbox(row, ('source_mailbox_user_id',))
    return not (box and row_box and box != row_box)


def _norm_subject(text):
    return re.sub(r'\s+', ' ', str(text or '')).strip().lower()


def _owns(email, row):
    if not _same_account(email, row):
        return False
    eid = _email_id(email)
    if eid and eid in _row_ids(row):
        return True
    want = _norm_subject(row.get('source_subject'))
    have = _norm_subject(email.get('subject'))
    if not want or not have:
        return False
    if have == want:
        return True
    return min(len(have), len(want)) >= 12 and (want in have or have in want)


def _about(email, row, text):
    if not _same_account(email, row):
        return False
    if _owns(email, row):
        return True
    return any(dsr._binds_row(u, row, 'event', text) for u in dsr._units(text))


def _received(email):
    raw = email.get('received_at')
    if raw in (None, ''):
        raw = email.get('internal_date')
    text = str(raw or '').strip()
    if text.isdigit():
        number = int(text)
        if number > 10 ** 12:
            number /= 1000.0
        if number > 10 ** 8:
            return datetime.fromtimestamp(number, tz=timezone.utc)
    for key in ('received_at', 'date'):
        text = str(email.get(key) or '').strip()
        if not text or text.isdigit():
            continue
        try:
            parsed = parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError, OverflowError):
            parsed = None
        if parsed is not None:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed
        try:
            parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
        except ValueError:
            parsed = None
        if parsed is not None:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed
    return None


def _event_day(row):
    match = _DAY.match(str(row.get('date') or ''))
    if not match:
        return None
    try:
        return datetime.strptime(match.group(1), '%Y-%m-%d').date()
    except ValueError:
        return None
