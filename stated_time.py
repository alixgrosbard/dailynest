"""Put a stated clock back on a row that says "time to confirm".

Rule 12a tells the writer to use that phrase only when two different
start times are stated and the newest email does not pick one. A later
reminder, a receipt, or a stored row with no clock is not a second time.
The writer was treating a blank as a disagreement and dropping the clock
the email actually gave. A clock written in another zone ("1:00 PM
Pacific") was also shown as if it were already in the family's zone.

This pass runs on the letter about to send. It reads only the emails
handed to this call (this family's window, plus originals fetched for
these rows in this same call). Each email is split once, for this call
only, and nothing is kept afterward. An email that names a different
account is ignored. A clock in the next breath belongs to the event just
named when that breath names no other event. A noun in front of a clock
("dance at 6 PM", "the game at 6 PM", "bowling at 6 PM") is a different
event, including a word too generic to say which row it is. A sentence
that opens on a participle only to give the clock ("Beginning at 11am,
the students leave") is that time, and it stays with the event already
named. When the same sentence goes on to name an event ("Starting at
6 PM, the dance begins"), the clock belongs to the event it names.

A real clock the writer already chose is left alone, unless it is the
same clock with the zone dropped. An empty time stays empty. A true tie
stays "time to confirm".
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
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
                        budget_seconds=None):
    """Fill "time to confirm" from this call's emails, and put a dropped
    zone back on the same clock. Returns the same parsed dict. Stops when
    the time budget is spent; rows already repaired keep their repair."""
    if not isinstance(parsed, dict):
        return parsed
    budget = TIME_BUDGET_SECONDS if budget_seconds is None else budget_seconds
    deadline = time.monotonic() + max(0.0, float(budget))
    family_tz = str(family_timezone or '').strip()
    email_list = emails_for_this_letter(emails)
    restored = labeled = 0
    skipped = []
    try:
        # Built for this call and dropped when it returns. Not a cache
        # another family's letter can see.
        index = _LetterRead(email_list, deadline)
        restored, labeled = _repair_rows(parsed, index, family_tz, deadline)
    except _OutOfTime as stop:
        if len(stop.args) >= 2:
            restored, labeled = stop.args[0], stop.args[1]
            skipped = list(stop.args[2]) if len(stop.args) > 2 else []
        else:
            skipped = _pending_titles(parsed, None)
        shown = '; '.join(skipped[:12])
        extra = f'; skipped={len(skipped)}' + (f': {shown}' if shown else '')
        print(f'[stated-time] stopped: time budget spent '
              f'({budget:g}s); restored={restored} labeled={labeled}{extra}')
        return parsed
    if restored or labeled:
        print(f'[stated-time] restored={restored} labeled={labeled}')
    return parsed


def _pending_titles(parsed, start):
    """Row titles from `start` onward that this pass had not finished."""
    rows = list((parsed or {}).get('events') or [])
    if start is None:
        pending = rows
    else:
        pending = []
        seen = False
        for row in rows:
            if row is start:
                seen = True
            if seen:
                pending.append(row)
    titles = []
    for row in pending:
        if not _needs_clock(row):
            continue
        title = str(row.get('title') or '').strip()
        if title:
            titles.append(title)
    return titles


def _needs_clock(row):
    """A row this pass might still rewrite. An empty time is not waiting.
    A clock with no zone still is, in case the email stated one."""
    if _skip(row):
        return False
    phrase = bool(_PHRASE.match(str(row.get('time') or '')))
    have = '' if phrase else (dsr._clock_of(row.get('time')) or '')
    return bool(phrase or have)


def _repair_rows(parsed, index, family_tz, deadline):
    restored = labeled = 0
    for row in parsed.get('events') or []:
        if not _needs_clock(row):
            continue
        phrase = bool(_PHRASE.match(str(row.get('time') or '')))
        have = '' if phrase else (dsr._clock_of(row.get('time')) or '')
        try:
            readings = _readings(row, index, deadline)
        except _OutOfTime:
            raise _OutOfTime(restored, labeled, _pending_titles(parsed, row))
        chosen = _choose(readings)
        if not chosen:
            continue
        event_day = _event_day(row)
        if phrase:
            shown, local_day, date_hhmm = _display(chosen, event_day, family_tz)
            _write(row, shown, local_day, date_hhmm)
            restored += 1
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
    return restored, labeled


# ----------------------------------------------------------------- reading


def _check(deadline):
    if deadline is not None and time.monotonic() >= deadline:
        raise _OutOfTime()


class _LetterRead:
    """One letter's emails, split once. Dies with the call that built it."""

    def __init__(self, emails, deadline):
        self.slots = []
        self._tokens = {}
        self._sibs = {}
        for em in emails:
            _check(deadline)
            text = dsr._email_text(em)
            units = tuple(dsr._units(text))
            prepared = []
            for i, unit in enumerate(units):
                if i % 40 == 0:
                    _check(deadline)
                prepared.append(_prepare_clauses(unit))
            self.slots.append({
                'email': em,
                'text': text,
                'words': dsr._words(text),
                'units': units,
                'clauses': prepared,
                'zone': _global_zone_phrase(text),
                'unit_words': tuple(dsr._words(u) for u in units),
                'unit_sibs': tuple(dsr._siblings(u) for u in units),
            })

    def _row_bits(self, row):
        key = id(row)
        if key not in self._tokens:
            self._tokens[key] = dsr._instance_tokens(row, 'event')
            self._sibs[key] = dsr._siblings(dsr._instance_text(row, 'event'))
        return self._tokens[key], self._sibs[key]

    def about(self, slot, row):
        """This email may state this row's clock. Another account's mail
        never may, even when the words match."""
        email = slot['email']
        if not _same_account(email, row):
            return False
        if _owns(email, row):
            return True
        inst, row_sib = self._row_bits(row)
        if not inst:
            return False
        email_words = slot['words']
        if not any(dsr._covered(w, email_words) for w in inst):
            return False
        for got, sib in zip(slot['unit_words'], slot['unit_sibs']):
            if _binds_sets(inst, got, email_words, row_sib, sib):
                return True
        return False


def _binds_sets(inst, got, email_words, row_siblings, unit_siblings):
    """The same test as date_second_read._binds_row, on words already read."""
    if not inst:
        return False
    shared = 0
    for word in inst:
        if dsr._covered(word, got):
            shared += 1
            continue
        if any(ch.isdigit() for ch in word):
            return False
        if email_words is not None and not dsr._covered(word, email_words):
            continue
        return False
    if not shared:
        return False
    return row_siblings == unit_siblings


def _readings(row, index, deadline=None):
    out = []
    tokens, row_sib = index._row_bits(row)
    title_norm = dsr._norm(row.get('title') or '')
    for slot in index.slots:
        _check(deadline)
        if not index.about(slot, row):
            continue
        text = slot['text']
        when = _received(slot['email'])
        # A clock counts beside the event, or in the very next breath when
        # that breath names no other event. A noun in front of a clock is
        # a different event and ends the breath.
        found = []
        carry = False
        seen = 0
        tied_up = False
        for clauses in slot['clauses']:
            # A bare time earlier in THIS sentence can belong to the
            # event named later in it. It does not cross a sentence.
            pending = None
            for i, clause in enumerate(clauses):
                if seen % 80 == 0:
                    _check(deadline)
                seen += 1
                got = _take_clause(
                    clause, clauses[i + 1:], row, text, when,
                    slot['words'], tokens, row_sib, title_norm, carry,
                    slot['zone'])
                kind = got[0]
                if kind == 'tie':
                    tied_up = True
                    break
                if kind == 'keep':
                    continue
                if kind == 'clear':
                    pending = None
                    carry = False
                    continue
                if kind == 'clock':
                    if pending and not got[1]:
                        found.append(pending)
                    pending = None
                    carry = True
                    if got[1]:
                        found.append(got[1])
                    continue
                if kind == 'pure':
                    if carry and got[1]:
                        found.append(got[1])
                        carry = False
                    else:
                        pending = got[1]
                        if got[1] is None and got[2]:
                            tied_up = True
                            break
                    continue
                if kind == 'hold':
                    # The clock introduces the event named later in this
                    # sentence. The event named before does not take it.
                    pending = got[1]
                    continue
            if tied_up:
                break
        if tied_up:
            out.append(('tie', when, None))
            continue
        clocks = {s['hhmm'] for s in found}
        if len(clocks) > 1:
            out.append(('tie', when, None))
        elif len(clocks) == 1:
            out.append(('one', when, _best(found)))
    return out


def _take_clause(clause, later, row, email_text, when, email_words,
                 tokens, row_sib, title_norm, carry, global_zone):
    """What this clause does to the event being read.

    Returns (kind, clock_or_None, flag). kind is clock / pure / hold /
    keep / clear / tie. flag is only set when a pure breath was itself
    a tie.
    """
    if clause['intro']:
        got = _clocks_from_shape(
            clause['shape'], clause['text'], email_text, when, row,
            trust=True, global_zone=global_zone)
        if got == 'tie':
            return ('tie', None, False)
        if any(c['opens_named'] for c in later):
            return ('hold', got, False)
        if carry and got:
            return ('pure', got, False)
        if got:
            return ('pure', got, False)
        return ('keep', None, False)
    if _clause_about_row(clause, email_words, tokens, row_sib, title_norm):
        got = _clocks_from_shape(
            clause['shape'], clause['text'], email_text, when, row,
            trust=False, global_zone=global_zone)
        if got == 'tie':
            return ('tie', None, False)
        return ('clock', got, False)
    if clause['pure']:
        got = _clocks_from_shape(
            clause['shape'], clause['text'], email_text, when, row,
            trust=True, global_zone=global_zone)
        if got == 'tie':
            return ('pure', None, True)
        return ('pure', got, False)
    if not clause['activity'] and not _foreign_event_between(clause['text'], row):
        return ('keep', None, False)
    return ('clear', None, False)


def _clause_about_row(clause, email_words, tokens, row_sib, title_norm):
    """This one clause is about this event. "Class party" is stripped as
    generic before binding, so the title itself has to be written here."""
    if tokens and _binds_sets(
            tokens, clause['words'], email_words, row_sib, clause['sibs']):
        return True
    return len(title_norm) >= 3 and title_norm in clause['norm']


def _prepare_clauses(unit):
    """Split one unit once. The clocks and the words do not depend on
    which row is being read."""
    texts = _same_event_clauses(unit)
    clauses = []
    for text in texts:
        shape = _clock_shape(text)
        activity = _activity_words(text)
        clauses.append({
            'text': text,
            'words': dsr._words(text),
            'sibs': dsr._siblings(text),
            'norm': dsr._norm(text),
            'activity': activity,
            'opens_named': bool(_OPENS_NAMED_RE.match(text)),
            'intro': False,
            'pure': (not activity) and bool(shape['pieces']),
            'shape': shape,
        })
    for i, clause in enumerate(clauses):
        if i < len(clauses) - 1 and _INTRO_CLOCK_RE.match(clause['text']):
            clause['intro'] = True
    return clauses


# A comma, a semicolon, or a joining word starts a new event only when
# the next piece names one. A day or a date stays with this event only
# when that piece names no other event before the clock.
# "Saturday, October 17, 2026, 10:00 a.m." does not name another event.
# "Saturday, Sunday's dance at 6 PM" does. A time range has none of
# these separators, so "3:30–5:00 PM" stays whole.
_EVENT_SEP_RE = re.compile(
    r'(?i)(;|,|\b(?:and|but|while|whereas|or)\b)')
_ORDINAL_RE = re.compile(r'(?i)\b\d{1,2}(?:st|nd|rd|th)\b')
_WEEKDAY_ALT = (
    r'monday|tuesday|wednesday|thursday|friday|saturday|sunday|'
    r'mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun')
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


def _names_another_event(clause):
    """True when this piece names an event. A date or a clock does not."""
    return bool(_event_nouns(clause))


# A sentence-opening participle whose only job is the clock that
# follows it, with the sentence continuing after a comma:
# "Beginning at 11am, the students leave". "Bowling at 6 PM" is not
# this. Nothing continues after that clock, so the word is the event.
_INTRO_CLOCK_RE = re.compile(
    r'(?i)^([A-Za-z\']+ing)\s+(?:at|from|by)\s+'
    r'(?:'
    r'\d{1,2}(?::\d{2})?\s*[ap]\.m\.?'
    r'|\d{1,2}(?::\d{2})?\s*[ap]m'
    r'|noon|midnight'
    r'|\d{1,2}:\d{2}'
    r')\s*$')
# The rest of that sentence names an event of its own when it opens
# with one: "the dance begins", "Sunday's concert". "both students
# will leave" does not open with an event.
_OPENS_NAMED_RE = re.compile(
    r'(?i)^(?:'
    r'(?:' + _WEEKDAY_ALT + r")(?:'s)?\s+"
    r"|[A-Za-z]+'s\s+"
    r'|(?:the|a|an|our|your|their|its|this|that)\s+'
    r")([A-Za-z][A-Za-z']*)")


def _activity_words(clause):
    """Words that name a thing at all, including ones too generic to say
    which row ("game", "practice", "meeting"). A clock, a date, or a
    stop word does not. This is not the "which row" test."""
    text = _CLOCK_SPAN_RE.sub(' ', clause or '')
    text = _ZONE_PHRASE.sub(' ', text)
    text = _ORDINAL_RE.sub(' ', text)
    text = dsr._TITLE_DATE_RE.sub(' ', text.lower())
    out = set()
    for word in re.findall(r'[a-z0-9]+', text):
        if len(word) < 3 and not any(ch.isdigit() for ch in word):
            continue
        if word.isdigit():
            continue
        if word in dsr._STOP_TOKENS or word in dsr._WEEKDAY_WORDS or word in dsr._MONTH_WORDS:
            continue
        out.add(word)
    return out


def _event_nouns(clause):
    raw = clause or ''
    stripped = _CLOCK_SPAN_RE.sub(' ', raw)
    stripped = _ZONE_PHRASE.sub(' ', stripped)
    stripped = _ORDINAL_RE.sub(' ', stripped)
    return {w for w in dsr._words(stripped) if not w.isdigit()}


# date_second_read's clock pattern ends on a word boundary, which falls
# before the last period of "a.m." / "p.m.". The gap then starts with "."
# so "5:30 p.m. to 7:30 p.m." looks like two starts, and the copy drops
# the period. This span keeps that period with the abbreviation.
_CLOCK_SPAN_RE = re.compile(
    r'(?i)\b('
    r'\d{1,2}(?::\d{2})?\s*[ap]\.m\.'
    r'|\d{1,2}(?::\d{2})?\s*[ap]\.m'
    r'|\d{1,2}(?::\d{2})?\s*[ap]m'
    r'|noon|midnight'
    r'|\d{1,2}:\d{2}'
    r')(?![A-Za-z])')


def _abbr_period(text, end, matched):
    if (end < len(text) and text[end] == '.'
            and re.search(r'(?i)[ap]\.', matched or '')):
        return end + 1
    return end


def _with_zone(text, start, end):
    zone = _ZONE_TAIL.match(text[end:])
    if zone:
        end += zone.end()
    return text[start:end].strip()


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
    anchors = _anchors(text, row)
    if not anchors:
        return False
    for a_start, a_end in anchors:
        if a_end <= clock_start:
            gap = text[a_end:clock_start]
        elif clock_end <= a_start:
            gap = text[clock_end:a_start]
        else:
            continue
        if not _foreign_event_between(gap, row):
            return True
    return False


def _clock_shape(text):
    """The start clocks in one clause. Nothing here depends on the row,
    so a letter computes it once and every row reuses it."""
    if len(_same_event_clauses(text or '')) != 1:
        return {'pieces': []}
    text = text or ''
    pieces = []
    by_hhmm = {}
    covered = []
    for (a, b), start, _end in dsr._shared_meridiem_ranges(text):
        b = _abbr_period(text, b, text[a:b])
        covered.append((a, b))
        if start not in by_hhmm:
            by_hhmm[start] = len(pieces)
            pieces.append({'hhmm': start, 'a': a, 'b': b})
    prev_end = None
    for match in _CLOCK_SPAN_RE.finditer(text):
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
        prev_end = end
        if is_end:
            if pieces:
                pieces[-1]['b'] = end
            continue
        if hhmm not in by_hhmm:
            by_hhmm[hhmm] = len(pieces)
            pieces.append({'hhmm': hhmm, 'a': match.start(), 'b': end})
        else:
            piece = pieces[by_hhmm[hhmm]]
            if end - match.start() > piece['b'] - piece['a']:
                piece['a'] = match.start()
                piece['b'] = end
    kept = []
    for piece in pieces:
        verbatim = _with_zone(text, piece['a'], piece['b'])
        if verbatim:
            piece['verbatim'] = verbatim
            kept.append(piece)
    return {'pieces': kept}


def _clocks_from_shape(shape, text, email_text, when, row, trust,
                       global_zone=None):
    """`trust` is a breath that names no other event, so the row's name
    does not have to be repeated beside the clock. `global_zone` is the
    email's zone, already read once for this call."""
    pieces = shape['pieces']
    if not trust:
        pieces = [p for p in pieces
                  if _clock_belongs(text, p['a'], p['b'], row)]
    if len(pieces) > 1:
        return 'tie'
    if len(pieces) != 1:
        return None
    return _decorate(pieces[0]['verbatim'], email_text, when, pieces[0]['hhmm'],
                     global_zone)


def _clocks_of_clause(unit, email_text, when, row, trust=False):
    # Two events in one string have no single clock. The caller passes
    # one event's clause. A clock counts only when no other event is
    # named between this row and that clock.
    text = unit or ''
    return _clocks_from_shape(
        _clock_shape(text), text, email_text, when, row, trust)


def _decorate(verbatim, email_text, when, hhmm, global_zone=None):
    zone = _zone_phrase(verbatim)
    if not zone:
        if global_zone is None:
            global_zone = _global_zone_phrase(email_text)
        zone = global_zone
        if zone:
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
