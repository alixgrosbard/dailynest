"""Row hygiene for Digest 2.0 letters — pure text logic, no Flask, no DB.

Five defects graded off letters DELIVERED 2026-09-01 23:01 UTC (Resend HTML):

1. STALE TO-DO — "Upload Emmie's eye examination form, 2026-08-05" shipped
   as an open to-do on Sep 1. Events already age out; to-dos did not.
   A to-do dated more than ``STALE_TODO_GRACE_DAYS`` before the family's
   local today goes to the Hidden footer (reason ``stale_todo``).
2. SAME ROW TWICE — Dana Lever: "RSVP for the My Gym Open House (free, but
   required to attend)" AND "RSVP for Jasper at My Gym City Point Back to
   School Open House". Grace Ormond: two Pier 40 baseball-camp
   registration rows. Same kid (or one blank), same source email OR same
   sender domain, >= 60% of significant tokens shared: the shorter twin
   folds into the Hidden footer (reason ``duplicate_fold``), the more
   specific title survives. Betty's three health forms (three DIFFERENT
   kids, one title) stay three.
3. FRAGMENT TITLES — "their own invitation status, or modify your RSVP",
   "Setup steps", "birthday party". Hidden footer, reason
   ``fragment_title``. A title naming a registered kid or school is NEVER
   a fragment (north star: never filter plausible kid content).
4. DANGLING PRONOUN — "Send a book to Jasper's Epic inbox to celebrate his
   reading progress" rendered as "Send a book to Epic inbox to celebrate
   his reading progress". The possessive strip must keep the name when a
   pronoun still refers to it.
5. SCHOOL NAME TWICE — "Ethical Culture Fieldston School: ECFS:
   Kindergarten Transition Day (8:30 Am–11:30 Am, No Lunch)". Collapse
   ``X: X:`` and ``X: <initialism of X>:`` to one, and put AM/PM back in
   upper case after the de-SHOUT pass.

Every removal is a RECOVERABLE hide (the caller marks the row hidden with
the reason so it shows on the Hidden page); nothing here deletes.
Curated rows (``/admin/add-event``) are never hidden or folded away.

Kill switch ``ROW_HYGIENE_ENABLED`` (unset = ON). OFF is byte-identical.
SUNSET: delete this module and the flag when the letter ledger's
admission rules replace it (the ledger will own stale / duplicate /
fragment admission at mint time, so a render-time pass is redundant).
"""

from __future__ import annotations

import os
import functools
import re
from datetime import date as _date, datetime as _dt
from typing import Iterable, List, Optional, Sequence, Tuple

FLAG = 'ROW_HYGIENE_ENABLED'

REASON_STALE = 'stale_todo'
REASON_DUPLICATE = 'duplicate_fold'
REASON_FRAGMENT = 'fragment_title'

STALE_TODO_GRACE_DAYS = 3
DUPLICATE_OVERLAP = 0.6


def enabled() -> bool:
    """ROW_HYGIENE_ENABLED — kill switch, unset = ON. Read at call time."""
    return (os.environ.get(FLAG, '') or '').strip().lower() \
        not in ('0', 'false', 'no', 'off')


# ---------------------------------------------------------------------------
# Shared vocabulary
# ---------------------------------------------------------------------------

GENERIC_KID_LABELS = frozenset({'', 'family', 'unknown', 'both', 'none'})

STOPWORDS = frozenset({
    'a', 'an', 'the', 'and', 'or', 'but', 'nor', 'for', 'to', 'of', 'in',
    'on', 'at', 'by', 'with', 'from', 'into', 'onto', 'as', 'is', 'are',
    'was', 'were', 'be', 'been', 'this', 'that', 'these', 'those', 'it',
    'its', 'your', 'you', 'our', 'we', 'us', 'their', 'they', 'them',
    'his', 'her', 'him', 'he', 'she', 'my', 'me', 'i', 'please', 'now',
    'today', 'tomorrow', 'week', 'weeks', 'day', 'days', 'time', 'up',
    'out', 'off', 'if', 'so', 'then', 'than', 'via', 'per', 'all', 'any',
    'each', 'every', 'new', 'due', 'about', 'more', 'other', 'own',
    'required', 'free', 'attend', 'still', 'also', 'here', 'there',
})

# Words that cannot start a whole title. A title opening with one of
# these is the tail of a sentence the writer cut in the wrong place.
LEADING_FRAGMENT_WORDS = frozenset({
    'their', 'theirs', 'his', 'hers', 'its', 'them', 'they', 'or', 'and',
    'but', 'nor', 'to', 'of', 'for', 'with', 'in', 'on', 'at', 'by',
    'from', 'into', 'onto', 'than', 'that', 'which', 'who', 'whom',
    'whose', 'is', 'are', 'was', 'were', 'be', 'been', 'also', 'then',
    'so', 'as', 'via', 'per',
})

# Trailing tokens that leave a title hanging mid-thought.
TRAILING_FRAGMENT_WORDS = frozenset({'or', 'and', 'but', 'to', 'of', 'for',
                                     'with', 'the', 'a', 'an'})

# Imperative verbs a real to-do opens with. A one- or two-word title that
# carries one of these is an instruction, not a fragment.
ACTION_VERBS = frozenset({
    'submit', 'sign', 'pay', 'bring', 'register', 'rsvp', 'send', 'return',
    'complete', 'upload', 'order', 'buy', 'pick', 'pickup', 'drop',
    'dropoff', 'confirm', 'fill', 'schedule', 'book', 'call', 'email',
    'review', 'read', 'check', 'wear', 'attend', 'join', 'volunteer',
    'donate', 'renew', 'update', 'reply', 'respond', 'turn', 'print',
    'label', 'pack', 'prepare', 'arrive', 'mark', 'save', 'note', 'add',
    'cancel', 'reschedule', 'enroll', 'enrol', 'apply', 'download',
    'install', 'watch', 'visit', 'meet', 'collect', 'mail', 'finish',
    'start', 'reserve', 'purchase', 'deliver', 'set', 'get', 'go', 'come',
    'take', 'make', 'give', 'let', 'ask', 'tell', 'remind', 'plan',
    'decide', 'choose', 'select', 'vote', 'accept', 'decline', 'approve',
    'verify', 'provide', 'share', 'post', 'log', 'login', 'create',
    'activate', 'measure', 'try', 'practice', 'rehearse', 'perform',
    'celebrate', 'tip', 'thank', 'welcome', 'record', 'photograph',
})

# Kid-logistics nouns: a short title carrying one of these is a real row
# ("Soccer practice", "Picture day", "Playdate"), even without a proper
# noun or verb. Deliberately does NOT contain "party" — "birthday party"
# on its own names nobody and nothing, and shipped tonight as a fragment.
ACTIVITY_NOUNS = frozenset({
    'practice', 'practices', 'game', 'games', 'class', 'classes', 'lesson',
    'lessons', 'rehearsal', 'rehearsals', 'recital', 'tryout', 'tryouts',
    'camp', 'school', 'preschool', 'daycare', 'tournament', 'match',
    'meet', 'scrimmage', 'concert', 'performance', 'assembly',
    'conference', 'conferences', 'appointment', 'checkup', 'pickup',
    'dropoff', 'orientation', 'deadline', 'payment', 'tuition', 'form',
    'forms', 'permission', 'slip', 'picture', 'pictures', 'photo',
    'photos', 'trip', 'closure', 'closed', 'holiday', 'dismissal',
    'playdate', 'sleepover', 'audition', 'auditions', 'clinic', 'session',
    'sessions', 'swim', 'soccer', 'baseball', 'basketball', 'football',
    'hockey', 'lacrosse', 'tennis', 'gymnastics', 'dance', 'ballet',
    'karate', 'taekwondo', 'piano', 'violin', 'chess', 'robotics',
    'tutoring', 'homework', 'exam', 'test', 'quiz', 'fieldtrip',
    'vaccination', 'vaccine', 'physical', 'dentist', 'doctor', 'pediatrician',
    'graduation', 'ceremony', 'showcase', 'fair', 'carnival', 'fundraiser',
    'bake', 'sale', 'aftercare', 'afterschool', 'enrichment', 'club',
    'scouts', 'troop', 'uniform', 'supplies', 'gear', 'lunch', 'snack',
})

# The pronouns that would be left pointing at nothing once a possessive
# name is stripped from a sentence.
DANGLING_PRONOUNS = frozenset({
    'his', 'her', 'hers', 'him', 'their', 'theirs', 'them', 'himself',
    'herself', 'themselves',
})

# Mailboxes shared by unrelated families. Same-domain is not "same
# sender" for these; only the same message id counts.
GENERIC_MAIL_DOMAINS = frozenset({
    'gmail.com', 'googlemail.com', 'yahoo.com', 'hotmail.com',
    'outlook.com', 'live.com', 'icloud.com', 'me.com', 'mac.com',
    'aol.com', 'msn.com', 'comcast.net', 'verizon.net', 'att.net',
})

_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9'’]*")
_YEAR_RE = re.compile(r'(?:19|20)\d\d')
_PAREN_RE = re.compile(r'\([^)]*\)|\[[^\]]*\]')
_EMAIL_DOMAIN_RE = re.compile(r'@([A-Za-z0-9.-]+\.[A-Za-z]{2,})')

# ---------------------------------------------------------------------------
# ONE FACT, ONE ROW — the paraphrase fold (founder 2026-09-03).
#
# Graded off the letters DELIVERED 2026-09-03 (Resend HTML): seven of eight
# said the same fact in two wordings. Kristin's "Pay Charlie's $2.50
# Harrison High cafeteria balance" / "Pay Charlie's HHS cafeteria balance
# ($2.50)" / "Pay Charlie's $2.50 cafeteria balance"; Marisa's OT call three
# times at 11:00 on Sep 9; "GYFL Flag Football: season start" next to
# "GYFL Flag Football season starts"; "LMMS: Rally for Childhood Cancer
# Week" next to "LMMS Rally Week". An exact-title fold cannot see any of
# those. The rule below folds two rows that agree on the DAY (and the clock
# time when both carry one), the KID, and most of their meaningful words —
# and refuses when anything says they are two facts: two dates, two clock
# times, two named kids, two different organisations in front of the colon
# (LMMS vs Harrison), or a status word on one side only (a CANCELED 7th
# grade concert is not the 8th grade concert that still happens).
# ---------------------------------------------------------------------------

# A row that says the event changed is never the same fact as the row that
# says it happens. One side carrying any of these and the other none is
# proof of two facts.
STATUS_WORDS = frozenset({
    'cancel', 'canceled', 'cancelled', 'cancellation', 'postpone',
    'postponed', 'reschedule', 'rescheduled', 'moved', 'delayed', 'delay',
    'makeup', 'retake', 'retakes', 'rain', 'rainout',
})

# Verbs that mean "be there / carry it there": a to-do opening with one of
# these next to an event with the same words on the same day IS that
# event (Kristin: "Band glove pick-up at Spirit Shack · 6:00 PM" next to
# "Pick up band gloves at the Spirit Shack after practice"). A to-do that
# opens with an ask (RSVP, register, pay, sign, confirm...) is a different
# thing to do than attending, and stays its own row.
DOING_VERBS = frozenset({
    'pick', 'pickup', 'bring', 'attend', 'go', 'drop', 'dropoff', 'take',
    'wear', 'arrive', 'come', 'meet', 'watch',
})

# Overlap floors (share of the SMALLER title's significant words).
SAME_DAY_SAME_TIME_OVERLAP = 0.5   # day + clock agree: one kid cannot be in
                                   # two places at 11:00, so the words confirm
SAME_DAY_OVERLAP = 0.6             # day agrees and one title's words are a
                                   # subset of the other's (an elaboration)
SUBSTITUTION_OVERLAP = 0.75        # day agrees but each side has a word the
                                   # other lacks: a swap, so the bar is higher
                                   # and the swapped word may not be a fact noun
UNDATED_OVERLAP = 0.8              # no day to agree on: words must nearly match

# A swapped word from this set makes two facts, not two wordings:
# "medical form" / "permission form", "OT call" / "OT meeting" on two
# different days, "field trip" / "lunch money". ACTIVITY_NOUNS plus the
# paperwork and money nouns a same-day swap most often turns on.
FACT_NOUNS = frozenset({
    'medical', 'dental', 'health', 'consent', 'immunization', 'immunizations',
    'deposit', 'fee', 'fees', 'invoice', 'bill', 'balance', 'refund',
    'meeting', 'call', 'breakfast', 'dinner', 'party', 'picnic', 'bus',
    'carpool', 'money', 'ticket', 'tickets', 'waiver', 'registration',
    'application', 'essay', 'contract', 'survey', 'photo', 'photos',
    'cleats', 'cleat', 'shirt', 'jersey', 'uniform',
})

# The nouns whose swap makes two facts. "form" is deliberately NOT one:
# "Register for Pier 40 camp" / "Complete Pier 40 camp registration form"
# is one fact with the paperwork named on one side; the swapped noun that
# matters there would be the camp, not the form.
SWAP_VETO_NOUNS = frozenset(
    (FACT_NOUNS | ACTIVITY_NOUNS) - {'form', 'forms', 'slip'})
_PAYMENT_UNSETTLED_RE = re.compile(
    r"\b(?:not|no|never|unpaid|pending|overdue|failed|failure|refund(?:ed|s)?|"
    r"disput(?:e|ed)|declin(?:e|ed)|outstanding|awaiting|unconfirmed|remaining|"
    r"partial(?:ly)?|unsettled|reversed|reversal|owed|owing)\b|\b[a-z]+n['’]t\b",
    re.IGNORECASE)
_PAYMENT_NUMBER_RE = re.compile(
    r'\d+(?:[.,]\d+)*|[$€£]|\b(?:zero|one|two|three|four|five|six|seven|eight|'
    r'nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|'
    r'eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|'
    r'hundred|thousand|million|dollars?|pounds?|euros?|usd|gbp|eur)\b', re.I)
# Two rows minutes apart on one day, one title inside the other, are one
# fact (Jen Himmel 2026-09-20: "All School Shabbat" at 8:25 under
# "All School Shabbat and Friday Classroom Drop-Off" at 8:15 -- the
# drop-off window and the service, from two emails). Wider than this and
# a morning and an afternoon session stay two rows.
NEAR_CLOCK_MINUTES = 30

# A weekday on a row that already carries that day's date is the date said
# twice ("Danceworks: Tuesday Ballet/Tap" next to "Danceworks: Ballet/Tap
# class", Erica Cohn 2026-09-20). Only ever dropped when BOTH rows are on
# the SAME day, so two weekdays can never be collapsed into one.
WEEKDAY_WORDS = frozenset({
    'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday',
    'sunday', 'mon', 'tue', 'tues', 'wed', 'weds', 'thu', 'thur', 'thurs',
    'fri', 'sat', 'sun',
})

# Words that say a thing is STARTING, or name the container it happens in.
# A swap made only of these is two wordings of one fact ("Fourth
# Universalist: RE classes begin" / "Fourth Universalist: first Sunday of
# Religious Education", Karyn Marciniak 2026-09-20). A swap carrying any
# word outside this set keeps the higher substitution bar and the fact-noun
# veto, so "Ballet class" and "Ballet recital" stay two rows.
# "meeting" is deliberately NOT here: it is a fact noun on purpose (an
# "OT call" and an "OT meeting" are two things), and "open" is left out
# because an Open House is a real event, not a word about starting.
WORDING_WORDS = frozenset({
    'first', 'begin', 'begins', 'beginning', 'begun', 'start', 'starts',
    'starting', 'opening', 'opens', 'kickoff', 'class', 'classes',
    'session', 'sessions',
})

CROSS_KIND_OVERLAP = 0.8           # an event folding into its own to-do
UNDATED_MIN_TOKENS = 3
CROSS_KIND_MIN_TOKENS = 3

_ORG_PREFIX_RE = re.compile(r'^\s*([^:]{2,60}?)\s*:\s+\S')
_CLOCK_RE = re.compile(
    r'(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?', re.IGNORECASE)
_CLOCK24_RE = re.compile(r'^(\d{1,2}):(\d{2})$')


# ---------------------------------------------------------------------------
# Row accessors (shape-tolerant; every 2.0 row is a dict)
# ---------------------------------------------------------------------------

def row_title(row, kind: str) -> str:
    if not isinstance(row, dict):
        return ''
    if kind == 'action':
        return str(row.get('task') or row.get('title') or '').strip()
    return str(row.get('title') or row.get('task') or '').strip()


def row_date(row, kind: str) -> str:
    """ISO date (YYYY-MM-DD) of the row, or ''."""
    if not isinstance(row, dict):
        return ''
    if kind == 'action':
        keys = ('deadline', 'date', 'start_time')
    else:
        keys = ('date', 'start_time', 'deadline')
    for k in keys:
        v = row.get(k)
        if v:
            s = str(v).strip()
            if re.match(r'^\d{4}-\d{2}-\d{2}', s):
                return s[:10]
    return ''


def row_kid(row) -> str:
    if not isinstance(row, dict):
        return ''
    return str(row.get('child') or row.get('child_name') or '').strip()


def kid_set(value: str) -> frozenset:
    """Normalized first-name tokens of a kid label; empty for generic labels."""
    out = set()
    for part in re.split(r'[,&/]|\band\b', (value or '').lower()):
        part = part.strip()
        if not part or part in GENERIC_KID_LABELS:
            continue
        first = part.split()[0].strip(".,'’")
        if first and first not in GENERIC_KID_LABELS:
            out.add(first)
    return frozenset(out)


def is_curated(row) -> bool:
    """Mirror of curated_events.is_curated_row, kept import-free so this
    module stays pure. Imported by name when available so the two cannot
    drift on what counts as a hand-checked row."""
    try:
        from curated_events import is_curated_row
        return bool(is_curated_row(row))
    except Exception:
        pass
    if not isinstance(row, dict):
        return False
    if row.get('_curated'):
        return True
    return (str(row.get('source_sender') or '').strip().lower()
            == 'admin manual add')


def sender_domain(source_sender: str) -> str:
    """Registrable domain of a sender string, '' when generic or absent."""
    m = _EMAIL_DOMAIN_RE.search(source_sender or '')
    if not m:
        return ''
    labels = [l for l in m.group(1).lower().split('.') if l]
    if len(labels) < 2:
        return ''
    dom = '.'.join(labels[-2:])
    if dom in GENERIC_MAIL_DOMAINS:
        return ''
    return dom


def source_id(row) -> str:
    if not isinstance(row, dict):
        return ''
    return str(row.get('gmail_id') or row.get('source_email_id') or '').strip()


_INITIALISM_SKIP = frozenset({'the', 'of', 'and', 'for', 'at', 'in', 'on',
                              'a', 'an', '&'})


def initialisms(org: str) -> frozenset:
    """Candidate initialisms of an org name: all words, and with articles
    / connectives skipped. Lowercase. ("ECFS" for Ethical Culture
    Fieldston School.)"""
    words = [w for w in re.split(r'[^A-Za-z0-9]+', org or '') if w]
    if len(words) < 2:
        return frozenset()
    out = set()
    out.add(''.join(w[0] for w in words).lower())
    kept = [w for w in words if w.lower() not in _INITIALISM_SKIP]
    if len(kept) >= 2:
        out.add(''.join(w[0] for w in kept).lower())
    return frozenset(a for a in out if len(a) >= 2)


# ---------------------------------------------------------------------------
# FIX 1 — stale to-dos
# ---------------------------------------------------------------------------

def _parse_iso(s: str) -> Optional[_date]:
    try:
        return _dt.strptime((s or '')[:10], '%Y-%m-%d').date()
    except Exception:
        return None


def is_stale_todo(row, today_iso: str,
                  grace_days: int = STALE_TODO_GRACE_DAYS) -> bool:
    """A to-do whose date is more than ``grace_days`` before the family's
    local today. Undated rows are never stale. Curated rows are exempt."""
    if not isinstance(row, dict) or is_curated(row):
        return False
    today = _parse_iso(today_iso)
    when = _parse_iso(row_date(row, 'action'))
    if not today or not when:
        return False
    return (today - when).days > int(grace_days)


# ---------------------------------------------------------------------------
# FIX 3 — fragment titles
# ---------------------------------------------------------------------------

_ORG_GENERIC_WORDS = frozenset({
    'school', 'schools', 'academy', 'elementary', 'middle', 'high',
    'preschool', 'nursery', 'daycare', 'day', 'camp', 'camps', 'center',
    'centre', 'the', 'of', 'and', 'for', 'country', 'primary', 'lower',
    'upper', 'program', 'programs', 'club', 'kids', 'children', 'family',
    'community', 'public', 'private', 'city', 'town', 'district', 'summer',
    'street', 'avenue', 'park', 'new', 'york', 'north', 'south', 'east',
    'west', 'little', 'big', 'first', 'saint', 'st',
})


def _names_any(title: str, names: Iterable[str], loose: bool = False) -> bool:
    """True when ``title`` names one of ``names``. Kid names match the full
    name or first name; with ``loose`` (schools / orgs) any distinctive
    word of the name (>= 4 chars, not a generic org word) or its
    initialism counts."""
    low = ' ' + re.sub(r"[^a-z0-9'’]+", ' ', (title or '').lower()) + ' '
    for n in names or ():
        n = (n or '').strip().lower()
        if not n:
            continue
        cands = {n, n.split()[0]}
        if loose:
            cands.update(w for w in re.split(r'[^a-z0-9]+', n)
                         if len(w) >= 4 and w not in _ORG_GENERIC_WORDS)
        for cand in cands:
            if len(cand) < 2:
                continue
            if f' {cand} ' in low or f" {cand}'s " in low \
                    or f" {cand}’s " in low:
                return True
        # Initialism of a multi-word school ("ECFS" for Ethical Culture
        # Fieldston School) names it just as surely.
        for acr in initialisms(n):
            if len(acr) >= 3 and f' {acr} ' in low:
                return True
    return False


def is_fragment_title(title: str, kid_names: Iterable[str] = (),
                      school_names: Iterable[str] = ()) -> bool:
    """True when a title is the tail or stub of a sentence.

    A title naming a registered kid or school is never a fragment.
    """
    t = (title or '').strip()
    if not t:
        return False
    if _names_any(t, kid_names) or _names_any(t, school_names, loose=True):
        return False
    words = [w for w in t.split() if w]
    if not words:
        return False
    first = words[0].strip("\"'“”‘’(),.;:!?").lower()
    if first in LEADING_FRAGMENT_WORDS:
        return True
    if t.endswith(','):
        return True
    last = words[-1].strip("\"'“”‘’(),.;:!?").lower()
    if len(words) >= 2 and last in TRAILING_FRAGMENT_WORDS \
            and not t[-1] in '.!?':
        return True
    if len(words) <= 2 and t[0].islower():
        # Capitalised stubs ('Family funday', 'Setup steps') stay: a wrong
        # hide of a real row costs more than a bland one (north star).
        core = [w.strip("\"'“”‘’(),.;:!?") for w in words]
        core = [w for w in core if w]
        if not core:
            return False
        lows = [w.lower() for w in core]
        if any(w in ACTION_VERBS for w in lows):
            return False
        if any(w in ACTIVITY_NOUNS for w in lows):
            return False
        if any(ch.isdigit() for ch in t):
            return False
        if _has_proper_noun(core):
            return False
        return True
    return False


def _has_proper_noun(words: Sequence[str]) -> bool:
    """A capitalised word after the first, an acronym anywhere, or a
    first word that is capitalised alongside another capitalised word.
    Sentence-initial capitalisation alone proves nothing."""
    if not words:
        return False
    caps = [w[:1].isupper() for w in words]
    if any(len(w) >= 2 and w.isupper() for w in words):
        return True
    if any(caps[1:]):
        return True
    # A capitalised possessive ("Ava's birthday") names a person even in
    # first position.
    if caps[0] and re.search(r"['’]s$", words[0]):
        return True
    return False


# ---------------------------------------------------------------------------
# FIX 2 — duplicate rows
# ---------------------------------------------------------------------------

def _stem(tok: str) -> str:
    for suf in ('ations', 'ation', 'ings', 'ing', 'ies', 'ers', 'er', 'es',
                'ed'):
        if len(tok) - len(suf) >= 4 and tok.endswith(suf):
            return tok[:-len(suf)]
    # A plain plural is the same word. "class" keeps its double s (it is
    # not a plural), and a three-letter word like "bus" keeps its own.
    if tok.endswith('s') and not tok.endswith('ss') and len(tok) - 1 >= 3:
        return tok[:-1]
    return tok


def significant_tokens(title: str, kid_names: Iterable[str] = (),
                       org_names: Iterable[str] = ()) -> frozenset:
    """Lowercased, stemmed content words of a title: stopwords, kid names,
    org-name words and parenthetical qualifiers removed."""
    t = _PAREN_RE.sub(' ', title or '')
    drop = set(STOPWORDS)
    for n in kid_names or ():
        for w in _WORD_RE.findall((n or '').lower()):
            drop.add(w.strip("'’"))
            drop.add(w.split("'")[0].split('’')[0])
    for n in org_names or ():
        for w in _WORD_RE.findall((n or '').lower()):
            drop.add(w.strip("'’"))
        # The school's initials are the school ("HHS" for Harrison High
        # School): presentation, not a fact.
        drop.update(initialisms(n or ''))
    out = set()
    for w in _WORD_RE.findall(t.lower()):
        w = w.split("'")[0].split('’')[0]
        if len(w) < 2 or w in drop:
            continue
        # A bare year is presentation ("ECFS Homecoming 2026" next to
        # "ECFS Homecoming", Meg Vlasto 2026-09-20): the date column
        # already says which year. A row number or grade keeps its digits.
        if _YEAR_RE.fullmatch(w):
            continue
        out.add(_stem(w))
    return frozenset(out)


def _same_kid_or_blank(a: str, b: str) -> bool:
    ka, kb = kid_set(a), kid_set(b)
    if not ka or not kb:
        return True
    return ka == kb


def _same_source(ra, rb) -> bool:
    ia, ib = source_id(ra), source_id(rb)
    if ia and ib and ia == ib:
        return True
    da = sender_domain(str((ra or {}).get('source_sender') or ''))
    db_ = sender_domain(str((rb or {}).get('source_sender') or ''))
    return bool(da and db_ and da == db_)


def same_fact_title(title: str) -> str:
    """Exact title identity with a/an/the and punctuation treated as
    presentation noise. Not fuzzy: every other word must match. The same
    key the one-brain finalizer uses (`oneshot_digest._one_brain_twin_title`,
    imported by name when available so the two cannot drift)."""
    try:
        from oneshot_digest import _one_brain_twin_title
        return _one_brain_twin_title(title)
    except Exception:  # noqa: BLE001
        words = re.findall(r'[a-z0-9]+', str(title or '').casefold())
        return ' '.join(w for w in words if w not in ('a', 'an', 'the'))


def token_overlap(a: frozenset, b: frozenset) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / float(min(len(a), len(b)))


def row_clock(row) -> str:
    """The row's clock time as HH:MM (24h), or '' when it has none or the
    text cannot be read as a clock. "3:45 PM", "3:45 p.m.", "15:45" and
    "3pm" all read as the same minute; anything else is ''."""
    if not isinstance(row, dict):
        return ''
    raw = str(row.get('time') or '').strip()
    if not raw:
        for k in ('start_time', 'date'):
            v = str(row.get(k) or '')
            m = re.search(r'[T ](\d{1,2}):(\d{2})', v)
            if m:
                return f"{int(m.group(1)):02d}:{m.group(2)}"
        return ''
    m = _CLOCK_RE.search(raw)
    if m:
        h = int(m.group(1)) % 12
        if m.group(3).lower() == 'p':
            h += 12
        return f"{h:02d}:{m.group(2) or '00'}"
    m = _CLOCK24_RE.match(raw)
    if m:
        return f"{int(m.group(1)):02d}:{m.group(2)}"
    return ''


def org_prefix(title: str) -> str:
    """The organisation in front of the colon ("LMMS Band: fall concert"
    -> "lmms band"), lowercased, or '' when the title has none."""
    m = _ORG_PREFIX_RE.match(title or '')
    if not m:
        return ''
    return m.group(1).strip().lower()


class OrgNames(list):
    """The family's registered school names, plus which registered kid
    attends which school. A plain list of names, so every caller that
    already passes ``org_names`` keeps working; a caller that built it
    from the roster (``org_names_from_children``) lets the comparator
    prove "Mason: picture day" and "PS 267: Picture Day" are the same
    row because Mason is registered at PS 267. A plain list has no
    kid-to-school facts and simply never gets that proof."""

    kid_schools: dict
    roster_kids: frozenset

    def __init__(self, names=(), kid_schools=None, roster_kids=None):
        super().__init__(names)
        self.kid_schools = dict(kid_schools or {})
        # Every registered kid's first name, school on file or not.
        self.roster_kids = frozenset(roster_kids or self.kid_schools)


def org_names_from_children(children) -> 'OrgNames':
    """Registered schools (sorted, de-duplicated) and each kid's school,
    read off the roster rows (``children``). Fail-soft: a row without a
    name or school adds nothing."""
    names, kid_schools, roster = set(), {}, set()
    for child in children or []:
        if not isinstance(child, dict):
            continue
        first_name = str(child.get('name') or '').strip().casefold().split()
        if first_name:
            roster.add(first_name[0])
        school = str(child.get('school') or '').strip()
        if not school:
            continue
        names.add(school)
        first = str(child.get('name') or '').strip().casefold().split()
        if first:
            kid_schools.setdefault(first[0], set()).add(school)
    return OrgNames(sorted(names), kid_schools, roster)


_TRAILING_SCHOOL_RE = re.compile(r'\s+school$', re.I)


def _name_aliases(name: str) -> List[str]:
    """Every way a parent's registered school name can be said: the whole
    string, the name without its parenthetical, the parenthetical alone
    (when it is an acronym or carries a number: "PS 267"), and the name
    without a trailing "School". "East Side Elementary School (PS 267)" is
    one school named four ways, not four schools (Jordan Kafenbaum,
    Resend HTML 2026-10-04)."""
    full = ' '.join(str(name or '').split())
    if not full:
        return []
    out = [full]
    inner = re.findall(r'\(([^)]*)\)', full)
    base = ' '.join(_PAREN_RE.sub(' ', full).split())
    if base and base != full:
        out.append(base)
    for part in inner:
        part = ' '.join(part.split())
        if not part:
            continue
        # "(PS 267)", "(GCDS)": an acronym or a numbered school. A plain
        # word in brackets ("(Elementary)") is not a name.
        if re.search(r'\d', part) or re.fullmatch(r'[A-Z]{2,6}', part):
            out.append(part)
    for cand in list(out):
        short = _TRAILING_SCHOOL_RE.sub('', cand)
        if short != cand and len(short.split()) >= 2:
            out.append(short)
    return out


@functools.lru_cache(maxsize=256)
def _alias_map(org_key: tuple) -> dict:
    """alias (lowercase) -> canonical key, for a tuple of registered names."""
    from school_aliases import normalize_school_name

    mapping = {}
    bases = {}
    for name in org_key:
        canon = normalize_school_name(' '.join(str(name or '').lower().split())
                                      ).casefold()
        if not canon:
            continue
        for alias in _name_aliases(name):
            mapping.setdefault(alias.casefold(), canon)
            # The name without its level word: "Walnut Grove" for "Walnut
            # Grove Elementary", so "Walnut Grove Kindergarten:" reads as
            # that school's kindergarten (Meg Roth, Resend HTML
            # 2026-10-04). Two words at least, one of them distinctive.
            words = alias.casefold().split()
            # The registered name's initials, with an implied "School":
            # "WGES" for "Walnut Grove Elementary".
            if not any(ch.isdigit() for ch in alias):
                for ini in _prefix_initials(re.findall(r'[a-z0-9]+', alias.casefold())):
                    bases.setdefault(ini, set()).add(canon)
            if words and words[-1] == 'school':
                words = words[:-1]
            if len(words) >= 3 and words[-1] in _LEVEL_WORDS:
                base = ' '.join(words[:-1])
                if (words[0] not in _ORG_GENERIC_WORDS
                        and any(w not in _ORG_GENERIC_WORDS and len(w) >= 4
                                for w in words[:-1])):
                    bases.setdefault(base, set()).add(canon)
    for base, canons in bases.items():
        # Two registered schools sharing the base ("Lincoln Elementary" and
        # "Lincoln Middle") make it nobody's.
        if len(canons) == 1 and base not in mapping:
            mapping[base] = next(iter(canons))
    return mapping


def _registered_aliases(org_names: Iterable[str] = ()) -> dict:
    return _alias_map(tuple(str(n or '') for n in (org_names or ())))


def _keep_orgs(org_names):
    """A list copy that keeps the kid-to-school facts an ``OrgNames`` carries."""
    if isinstance(org_names, OrgNames):
        return org_names
    return list(org_names or ())


def _school_prefix(prefix: str, org_names: Iterable[str] = ()) -> Tuple[str, str]:
    """Resolve an exact school alias, keeping any grade/campus/activity suffix.

    Use the same explicit alias registry as school calendars, without their
    generic school-tail folding: similar institution names are not proof.
    A registered school answers to every way it was typed (see
    ``_name_aliases``). Longest match wins so a short alias cannot eat part
    of the official name.
    """
    from school_aliases import is_known_alias, normalize_school_name

    words = (prefix or '').strip().split()
    registered = _registered_aliases(org_names)
    for end in range(len(words), 0, -1):
        name = ' '.join(words[:end])
        if is_known_alias(name):
            return normalize_school_name(name).casefold(), ' '.join(words[end:])
        canon = registered.get(name.lower())
        if canon:
            return canon, ' '.join(words[end:])
    return '', ''


def strip_org_prefix(title: str, org_names: Iterable[str] = ()) -> str:
    """Remove the organization, retaining a known school's scope qualifiers."""
    m = _ORG_PREFIX_RE.match(title or '')
    if not m:
        return title or ''
    _, qualifier = _school_prefix(org_prefix(title), org_names)
    body = (title or '')[m.end(1):].lstrip(' :').strip()
    return ' '.join(part for part in (qualifier, body) if part)


def _prefix_words(prefix: str) -> List[str]:
    return [w.split("'")[0].split('’')[0]
            for w in _WORD_RE.findall((prefix or '').lower())]


# Organisations that are not schools but reach letters under two names.
# One by one, the way school_aliases does schools; never a general rule.
ORG_ALIASES = {
    'swfs': 'stephen wise free synagogue',
    'stephen wise': 'stephen wise free synagogue',
    'stephen wise free synagogue': 'stephen wise free synagogue',
}


def _org_alias(prefix: str) -> str:
    """The canonical name for a prefix that starts with a known
    organisation ("swfs religious school" -> stephen wise free synagogue)."""
    words = _prefix_words(prefix)
    for end in range(len(words), 0, -1):
        hit = ORG_ALIASES.get(' '.join(words[:end]))
        if hit:
            return hit
    return ''


# A school-level last word whose initialism is often written with an
# implied "School" after it: "WGES" for "Walnut Grove Elementary" (Meg
# Roth, Resend HTML 2026-10-04).
_LEVEL_WORDS = frozenset({'elementary', 'middle', 'high', 'primary',
                          'intermediate', 'junior', 'senior'})


def _prefix_initials(words: Sequence[str]) -> frozenset:
    """The initials of an organisation's words, plus the same initials with
    an implied "School" when the name ends in a school level and does not
    already say School. Three letters at least."""
    if len(words) < 2:
        return frozenset()
    ini = ''.join(w[0] for w in words)
    out = {ini}
    if words[-1] in _LEVEL_WORDS:
        out.add(ini + 's')
    return frozenset(i for i in out if len(i) >= 3)


def _leading_initials_side(title_a: str, title_b: str):
    """0 when ``title_a`` is the SHORT all-caps organisation and ``title_b``
    the longer name whose leading words it abbreviates, 1 for the reverse,
    None when neither is. The NAME SHAPE only: it proves nothing about who
    sent either row (see ``leading_initials_identity``)."""
    for side, (short_title, long_title) in enumerate(((title_a, title_b),
                                                      (title_b, title_a))):
        m = _ORG_PREFIX_RE.match(short_title or '')
        if not m:
            continue
        raw = m.group(1).strip()
        if not (raw.isalpha() and raw.isupper() and 2 <= len(raw) <= 5):
            continue
        long_words = _prefix_words(org_prefix(long_title))
        if len(long_words) < 2:
            continue
        initials = raw.lower()
        count = len(initials)
        if (count <= len(long_words)
                and ''.join(w[0] for w in long_words[:count]) == initials):
            return side
        kept = [w for w in long_words if w not in _INITIALISM_SKIP]
        if (count <= len(kept)
                and ''.join(w[0] for w in kept[:count]) == initials):
            return side
    return None


def _leading_initials_org(title_a: str, title_b: str) -> bool:
    """One title's organisation is a SHORT ALL-CAPS token and it is exactly
    the initials of the LEADING words of the other title's longer
    organisation: "EC" in front of the colon and "Ethical Culture Fieldston
    School" (E, C, the first two words) on the other (founder's Oct 5
    letter, Oct 8: "EC: Pre-K Open School Night" printed beside "Ethical
    Culture Fieldston School: Pre-K Open School Night"). The full-initials
    rule (_prefix_initials) never saw it: it wants every word's initial and
    three letters at least, and "ECFS" is not "EC". Read off the title as
    written: a lowercase "ec" is a word, not initials. The initials of
    "Eastchester Middle" are EM, so "EC" is not that school, and two long
    names ("Early Childhood", "Ethical Culture Fieldston School") never
    match each other on initials.

    This is the NAME SHAPE only. Two schools can share initials ("EC" is
    also East Coast Academy), so the shape alone never proves anything:
    ``leading_initials_identity`` has to vouch for the two ROWS before
    ``leading_ok`` lets any comparator count it (Astra's review of PR 612)."""
    return _leading_initials_side(title_a, title_b) is not None


# Words that make a capitalised phrase read as an organisation's name.
_ORG_NAME_WORDS = frozenset({
    'school', 'academy', 'elementary', 'middle', 'high', 'prep', 'preschool',
    'college', 'university', 'institute', 'montessori', 'church', 'temple',
    'synagogue', 'jcc', 'ymca', 'center', 'centre', 'club', 'league', 'camp',
    'daycare', 'conservatory',
})
_ORG_PHRASE_RE = re.compile(
    r"\b((?:[A-Z][\w'’&.-]*\s+){1,4}(?:"
    + '|'.join(w.upper() if w in ('jcc', 'ymca') else w.capitalize()
               for w in sorted(_ORG_NAME_WORDS)) + r")\b)")
# Capitalised words that open an ordinary event name, not an organisation.
_ORG_PHRASE_NOISE = frozenset({
    'open', 'pre-k', 'prek', 'pk', 'kindergarten', 'parent', 'parents',
    'back', 'night', 'family', 'families', 'all', 'every', 'next', 'last',
    'this', 'that', 'our', 'your', 'their', 'fall', 'spring', 'winter',
    'summer', 'after', 'before', 'early', 'late', 'welcome', 'meet',
    'greet', 'info', 'information', 'orientation', 'curriculum', 'grade',
    'class', 'classes', 'new', 'at', 'to', 'in', 'on', 'for', 'and', 'with',
    'first', 'second', 'third', 'fourth', 'fifth', 'lower', 'upper',
})


def _distinctive_org_words(text: str) -> frozenset:
    out = set()
    for w in re.findall(r"[a-z0-9][a-z0-9'’-]*", str(text or '').lower()):
        w = w.split("'")[0].split('’')[0]
        if (len(w) < 2 or w in _ORG_GENERIC_WORDS or w in _ORG_NAME_WORDS
                or w in _ORG_PHRASE_NOISE or w.isdigit()):
            continue
        out.add(w)
    return frozenset(out)


# Words that end a run of words read as one organisation's name when the
# text is lowercase (nothing to tell a name from a sentence but the words).
_ORG_RUN_STOP = _ORG_PHRASE_NOISE | frozenset({
    'the', 'a', 'an', 'of', 'is', 'are', 'was', 'were', 'be', 'by', 'from',
    'as', 'we', 'you', 'will', 'can', 'may', 'has', 'have', 'its', 'it',
    'his', 'her', 'my', 'please', 'join', 'visit', 'see', 'via', 'near',
})
_LOWER_WORD_RE = re.compile(r"[a-z0-9][a-z0-9'’-]*")
_CLAUSE_BREAK_RE = re.compile(r'[.;:,!?()\[\]|·–—]+')


def _row_own_text(row, own_title: str) -> str:
    """What the row itself says: its title after any organisation prefix,
    its detail, its place and the sender's own subject line."""
    row = row if isinstance(row, dict) else {}
    parts = [str(row.get('description') or ''),
             str(row.get('location') or ''),
             str(row.get('source_subject') or '')]
    m = _ORG_PREFIX_RE.match(own_title or '')
    parts.append((own_title or '')[m.end(1) + 1:] if m else (own_title or ''))
    return ' . '.join(p for p in parts if p)


def _alias_in_text(alias: str, folded: str) -> bool:
    """A registered school's name or alias appears in the text as whole
    words, any case. A single short word ("ecf") is not a name."""
    alias = ' '.join(str(alias or '').split())
    if not alias or (' ' not in alias and len(alias) < 4):
        return False
    return re.search(r'(?<![a-z0-9])' + re.escape(alias) + r'(?![a-z0-9])',
                     folded) is not None


def _lowercase_org_phrases(folded: str):
    """Organisation-shaped runs in case-folded text: a school, academy or
    club word with the words just before it, up to a word that cannot be
    part of a name ("east coast academy parent meeting" -> "east coast
    academy"). Capitalisation is gone, so only the words decide; a run
    with nothing distinctive in it ("our school", "high school") is not a
    name. Used only to RULE OUT a fold, never to prove identity."""
    # A name never runs across a field, a sentence or a clause.
    for segment in _CLAUSE_BREAK_RE.split(folded):
        words = _LOWER_WORD_RE.findall(segment)
        for i, w in enumerate(words):
            if w not in _ORG_NAME_WORDS:
                continue
            run = []
            j = i - 1
            while j >= 0 and len(run) < 4 and words[j] not in _ORG_RUN_STOP:
                run.insert(0, words[j])
                j -= 1
            if run:
                yield ' '.join(run + [w])


def _row_names_other_org(row, own_title: str, canon: str, org_names=(),
                         own_prefix: str = '') -> bool:
    """True when the row's OWN text (its title after the colon, its detail,
    its place, the sender's subject) names an organisation other than the
    one the pair is about: ``canon`` when it is a registered school, else
    the words of ``own_prefix``. Any capitalisation:

      * a registered school of this family that is not ``canon``, by name
        or alias ("east coast academy" typed in lowercase counts);
      * a capitalised phrase ending in a school or club word;
      * a lowercase run of words ending in a school or club word.

    A phrase whose distinctive words are all inside the school's own name
    is that school. Detection only: it can keep two rows apart, it never
    proves two rows are one."""
    text = _row_own_text(row, own_title)
    if not text:
        return False
    folded = ' '.join(text.casefold().split())
    aliases = _registered_aliases(org_names)
    own_words = set()
    for alias, c in aliases.items():
        if canon and c == canon:
            own_words |= _distinctive_org_words(alias)
    if not canon:
        own_words |= _distinctive_org_words(own_prefix)
    for alias, c in aliases.items():
        if canon and c != canon and _alias_in_text(alias, folded):
            return True
    phrases = [hit.group(1) for hit in _ORG_PHRASE_RE.finditer(text)]
    phrases.extend(_lowercase_org_phrases(folded))
    for phrase in phrases:
        distinct = _distinctive_org_words(phrase)
        if not distinct:
            continue
        if canon and aliases.get(' '.join(phrase.lower().split())) == canon:
            continue
        if own_words and distinct <= own_words:
            continue
        return True
    return False


def _registered_names_by_canon(org_names) -> dict:
    from school_aliases import normalize_school_name

    out = {}
    for name in org_names or ():
        n = ' '.join(str(name or '').split())
        canon = normalize_school_name(n.lower()).casefold() if n else ''
        if canon:
            out[n] = canon
    return out


def _school_names(org_names, canon: str) -> frozenset:
    """Every way a registered school is named: how the family typed it
    (``_registered_aliases``) plus the shared alias registry's names for the
    same school ("Ethical Culture" for Ethical Culture Fieldston School).
    Nothing new is kept here."""
    from school_aliases import _SCHOOL_ALIASES, normalize_school_name

    out = {a for a, c in _registered_aliases(org_names).items() if c == canon}
    out |= {a for a in _SCHOOL_ALIASES
            if normalize_school_name(a).casefold() == canon}
    return frozenset(out)


def _school_domains(org_names, canon: str) -> frozenset:
    """The sender domains the published school presets know for a
    registered school: ``school_calendar.PRESETS`` already lists them
    (ecfs.org for Ethical Culture Fieldston). Nothing new is kept here, and
    a school with no preset has no domain."""
    if not canon:
        return frozenset()
    try:
        from school_calendar import preset_for_school
    except Exception:  # noqa: BLE001
        return frozenset()
    out = set()
    for name, c in _registered_names_by_canon(org_names).items():
        if c != canon:
            continue
        try:
            preset = preset_for_school(name)
        except Exception:  # noqa: BLE001
            preset = None
        out.update(str(d).lower().strip()
                   for d in ((preset or {}).get('domains') or ()) if d)
    return frozenset(out)


def _domain_is(domain: str, wanted) -> bool:
    return bool(domain) and any(domain == d or domain.endswith('.' + d)
                                for d in wanted)


def leading_initials_identity(ra, rb, title_a: str, title_b: str,
                              org_names=()) -> bool:
    """The two ROWS are provably the same organisation's, which is what a
    leading-initials name match ("EC" / "Ethical Culture Fieldston School")
    needs before it may fold or nest anything. Initials are shared between
    schools ("EC" is also East Coast Academy), so the name shape never
    counts alone, and "no conflict found" is never proof (Astra, PR 612).

    Step 1, conflict first, before any shortcut and in any capitalisation:
    if either row's own title, detail, place or source subject names an
    organisation other than the longer name's (a registered school that is
    not it, or any school / academy / club phrase that is not it), the
    answer is False, whatever else agrees.

    Step 2, positive identity, at least one of:
      (a) the same source email id;
      (b) the same sender domain, both present;
      (c) the short row's OWN words (detail, place, source subject) name
          the longer name's registered school, by full name or alias;
      (d) the short row's sender domain is that registered school's own
          (the published school presets list it).

    Anything else is unresolved, and unresolved means two rows. False when
    the titles are not a leading-initials pair at all."""
    side = _leading_initials_side(title_a, title_b)
    if side is None or not isinstance(ra, dict) or not isinstance(rb, dict):
        return False
    short_row, long_row = (ra, rb) if side == 0 else (rb, ra)
    short_title, long_title = ((title_a, title_b) if side == 0
                               else (title_b, title_a))
    long_prefix = org_prefix(long_title)
    school, scope = _school_prefix(long_prefix, org_names)
    registered = set(_registered_aliases(org_names).values())
    canon = school if (school and not scope and school in registered) else ''
    # 1. Conflict first.
    for row, title in ((short_row, short_title), (long_row, long_title)):
        if _row_names_other_org(row, title, canon, org_names, long_prefix):
            return False
    # 2. Positive identity.
    ia, ib = source_id(ra), source_id(rb)
    if ia and ia == ib:
        return True
    da = sender_domain(str(ra.get('source_sender') or ''))
    db_ = sender_domain(str(rb.get('source_sender') or ''))
    if da and db_ and da == db_:
        return True
    if not canon:
        return False
    folded = ' '.join(_row_own_text(short_row, short_title).casefold().split())
    if any(_alias_in_text(alias, folded) for alias in _school_names(org_names, canon)):
        return True
    short_domain = sender_domain(str(short_row.get('source_sender') or ''))
    return _domain_is(short_domain, _school_domains(org_names, canon))


def sender_domains_conflict(ra, rb) -> bool:
    """Both rows name a sender domain and they are different ones. An
    absent domain is no evidence either way."""
    da = sender_domain(str((ra or {}).get('source_sender') or ''))
    db_ = sender_domain(str((rb or {}).get('source_sender') or ''))
    return bool(da and db_ and da != db_)


def orgs_conflict_for_rows(ra, rb, title_a: str, title_b: str,
                           org_names=()) -> bool:
    """``org_prefixes_conflict`` for two ROWS: a leading-initials name match
    counts only when ``leading_initials_identity`` vouches for the pair."""
    return org_prefixes_conflict(
        title_a, title_b, org_names,
        leading_ok=leading_initials_identity(ra, rb, title_a, title_b,
                                             org_names))


def _same_org_proven(title_a: str, title_b: str, org_names=(),
                     leading_ok: bool = False) -> bool:
    """Both titles name an organisation before the colon and it is provably
    the same one: the same words, a known school or organisation alias, or
    one side is the other's initials. "Same first word" is not proof
    ("Lincoln Elementary" is not "Lincoln Middle")."""
    pa, pb = org_prefix(title_a), org_prefix(title_b)
    if not pa or not pb:
        return False
    if _prefix_words(pa) == _prefix_words(pb):
        return True
    school_a, _ = _school_prefix(pa, org_names)
    school_b, _ = _school_prefix(pb, org_names)
    if school_a and school_a == school_b:
        return True
    if _org_alias(pa) and _org_alias(pa) == _org_alias(pb):
        return True
    wa, wb = _prefix_words(pa), _prefix_words(pb)
    # Three letters at least, and never a numbered school: "PS 321" is
    # not "Packer School", "MS 51" is not "Montessori School".
    return bool(wa and wb and ((len(wb) == 1 and wb[0] in _prefix_initials(wa))
                               or (len(wa) == 1 and wa[0] in _prefix_initials(wb))
                               or (leading_ok
                                   and _leading_initials_org(title_a, title_b))))


def _initials_only_org_match(title_a: str, title_b: str, org_names=(),
                             leading_ok: bool = False) -> bool:
    """The two organisations before the colon are the same ONLY because one
    is the other's initials ("WGES" for "Walnut Grove Elementary School"):
    no shared words, no registered school, no named alias vouches for it."""
    pa, pb = org_prefix(title_a), org_prefix(title_b)
    if not pa or not pb:
        return False
    wa, wb = _prefix_words(pa), _prefix_words(pb)
    if not wa or not wb or wa == wb:
        return False
    school_a, _ = _school_prefix(pa, org_names)
    school_b, _ = _school_prefix(pb, org_names)
    if school_a and school_a == school_b:
        return False
    if _org_alias(pa) and _org_alias(pa) == _org_alias(pb):
        return False
    return bool((len(wb) == 1 and wb[0] in _prefix_initials(wa))
                or (len(wa) == 1 and wa[0] in _prefix_initials(wb))
                or (leading_ok
                    and _leading_initials_org(title_a, title_b)))


def org_prefixes_conflict(title_a: str, title_b: str,
                          org_names: Iterable[str] = (),
                          leading_ok: bool = False) -> bool:
    """True when BOTH titles name an organisation before the colon and
    those organisations are different ones. "LMMS Band" vs "Harrison HS
    Band" conflict; "Harrison HS Band" vs "Harrison High School Band" do
    not (same first word); "St. Paul's Day School" vs "SPDS" do not (one
    is the other's initials). A title with no prefix never conflicts —
    the words decide."""
    pa, pb = org_prefix(title_a), org_prefix(title_b)
    if not pa or not pb or pa == pb:
        return False
    school_a, _ = _school_prefix(pa, org_names)
    school_b, _ = _school_prefix(pb, org_names)
    if school_a and school_b:
        return school_a != school_b
    wa, wb = _prefix_words(pa), _prefix_words(pb)
    if not wa or not wb:
        return False
    numbers_a = {w for w in wa if any(ch.isdigit() for ch in w)}
    numbers_b = {w for w in wb if any(ch.isdigit() for ch in w)}
    if numbers_a and numbers_b and numbers_a != numbers_b:
        # "PS 267" is not "PS 321" however alike the first word looks.
        return True
    if wa[0] == wb[0]:
        return False
    ia = ''.join(w[0] for w in wa)
    ib = ''.join(w[0] for w in wb)
    if (wb[0] == ia or wa[0] == ib
            or (len(wb) == 1 and wb[0] in _prefix_initials(wa))
            or (len(wa) == 1 and wa[0] in _prefix_initials(wb))
            or (leading_ok
                and _leading_initials_org(title_a, title_b))):
        # "Champions Martial Arts" and "CMA Upper West Side" (Karyn
        # Marciniak 2026-09-20): one side leads with the other's initials
        # and the rest names a branch, not a different organisation.
        return False
    if _org_alias(pa) and _org_alias(pa) == _org_alias(pb):
        # "SWFS" and "Stephen Wise" (Meg Vlasto, Resend HTML 2026-09-30).
        # Named one by one in ORG_ALIASES; initials alone are not proof
        # ("SAR Academy" is not "Saint Ann's").
        return False
    sa, sb = set(wa), set(wb)
    shorter, longer = (sa, sb) if len(sa) <= len(sb) else (sb, sa)
    if (shorter < longer and len(longer) - len(shorter) <= 2
            and any(len(w) >= 4 for w in shorter)):
        # "KidStrong" and "LCLJ KidStrong" (Jordan Kafenbaum, Resend HTML
        # 2026-10-03): one name wholly inside the other, plus a place or a
        # qualifier. Only the prefix stops conflicting; the day, the clock,
        # the kids and the words still have to agree before anything folds.
        return False
    return True


def status_conflict(title_a: str, title_b: str) -> bool:
    """One side says canceled / postponed / moved and the other does not:
    two facts, never one."""
    sa = {w for w in _WORD_RE.findall((title_a or '').lower())} & STATUS_WORDS
    sb = {w for w in _WORD_RE.findall((title_b or '').lower())} & STATUS_WORDS
    return bool(sa) != bool(sb)


# A cancellation REPLACES the event it cancels. status_conflict keeps a
# canceled row and a live row apart on purpose (two facts), but when both
# describe the same event on the same day the live one is simply out of
# date: Alix's Saturday letter (Resend HTML 2026-09-26) led with "ECFS
# Homecoming · 11:30 AM" directly above "Ethical Culture Fieldston
# School: Homecoming canceled". Only cancel words. Postponed, moved, and
# rescheduled name a new date, so the original day stays
# (tests/test_calendar_duplicate_keys.py: "Veterans Day holiday postponed"
# stays beside the published holiday).
CANCEL_WORDS = frozenset({
    'cancel', 'canceled', 'cancelled', 'cancellation',
})
_CANCEL_STEMS = frozenset(_stem(w) for w in CANCEL_WORDS) | CANCEL_WORDS
# A single remaining word must be this long to prove the pair is one
# event ("Homecoming" is; "Game" or "Party" is not).
CANCEL_ONE_WORD_MIN_LEN = 5


def _cancel_words(title: str) -> set:
    return {w for w in _WORD_RE.findall((title or '').lower())} & CANCEL_WORDS


def canceled_twin(live, canceled, kid_names: Iterable[str] = (),
                  org_names: Iterable[str] = ()) -> bool:
    """True when ``canceled`` is the cancellation of ``live``: both events,
    the same day, the canceled title says cancel and the live
    one carries no status word at all, the kids do not disagree, the
    organisations before the colon do not conflict, and once the status
    words are set aside the two titles say the same thing (identical
    content words, or the live row's two or more words all inside the
    canceled title). A one-word match must be a long word."""
    if not (isinstance(live, dict) and isinstance(canceled, dict)):
        return False
    if is_curated(live):
        return False
    # A day the school's own published calendar states is the school's
    # record, not an event somebody can call off in passing: a "Veterans
    # Day holiday canceled" email does not remove the published holiday.
    if (live.get('_school_calendar') or live.get('school_calendar_key')
            or live.get('_school_calendar_key')
            or live.get('source') == 'school_calendar'):
        return False
    day = row_date(live, 'event')
    if not day or day != row_date(canceled, 'event'):
        return False
    lt, ct = row_title(live, 'event'), row_title(canceled, 'event')
    if not _cancel_words(ct):
        return False
    if {w for w in _WORD_RE.findall(lt.lower())} & STATUS_WORDS:
        return False
    if not _kids_compatible(effective_kid(live, 'event', kid_names),
                            effective_kid(canceled, 'event', kid_names)):
        return False
    if orgs_conflict_for_rows(live, canceled, lt, ct, org_names):
        return False
    # Compare with the organisation set aside on both sides, and again
    # with it kept on both sides: "West Side Little League game" names its
    # league in the words while "West Side Little League: Saturday games
    # cancelled" names it before the colon.
    for strip in (True, False):
        live_tokens = significant_tokens(
            strip_org_prefix(lt, org_names) if strip else lt,
            kid_names, org_names) - _CANCEL_STEMS
        canceled_tokens = significant_tokens(
            strip_org_prefix(ct, org_names) if strip else ct,
            kid_names, org_names) - _CANCEL_STEMS
        if not live_tokens or not canceled_tokens:
            continue
        if live_tokens == canceled_tokens:
            if len(live_tokens) == 1:
                (word,) = tuple(live_tokens)
                if len(word) >= CANCEL_ONE_WORD_MIN_LEN:
                    return True
                continue
            return True
        if len(live_tokens) >= 2 and live_tokens <= canceled_tokens:
            return True
    return False


def drop_canceled_originals(events: List[dict], kid_names: Iterable[str] = (),
                            org_names: Iterable[str] = ()):
    """Return ``(kept, dropped)``: every live event whose same-day
    cancellation is also in the list leaves; the canceled row stays. The
    list order is kept. Never drops a canceled row, and never drops a
    row that is its own cancellation's only record."""
    rows = [r for r in (events or []) if isinstance(r, dict)]
    canceled = [r for r in rows if _cancel_words(row_title(r, 'event'))]
    if not canceled:
        return list(events or []), []
    canceled_ids = {id(r) for r in canceled}
    dropped_ids = set()
    dropped = []
    for row in rows:
        if id(row) in canceled_ids:
            continue
        for cancel_row in canceled:
            if canceled_twin(row, cancel_row, kid_names, org_names):
                dropped_ids.add(id(row))
                dropped.append((row, cancel_row))
                break
    kept = [r for r in (events or []) if id(r) not in dropped_ids]
    return kept, dropped


def _is_bare_calendar_copy(row) -> bool:
    """A published-calendar row minted from the school's year, not from
    any email and not yet stored: no id, no source email, and the stock
    "Published school calendar" detail."""
    if not isinstance(row, dict):
        return False
    if row.get('id') or row.get('event_id') or row.get('_event_id'):
        return False
    if row.get('gmail_id') or row.get('source_email_id'):
        return False
    if not (row.get('_school_calendar') or row.get('source') == 'school_calendar'):
        return False
    return (str(row.get('description') or '').strip().casefold()
            in ('', 'published school calendar'))


def _schools_disagree(a, b) -> bool:
    """Both rows name a school, and they are not the same one.

    A holiday title is shared across schools ("Indigenous Peoples' Day -
    school closed"). Dropping a bare calendar copy is only safe when the
    row that stays is that same school. A different location or a
    different calendar key means the other school's day stays.
    """
    def key(row):
        return str(row.get('_school_calendar_key')
                   or row.get('school_calendar_key') or '').strip().casefold()

    def place(row):
        return ' '.join(str(row.get('location') or '').split()).casefold()

    ka, kb = key(a), key(b)
    if ka and kb and ka != kb:
        return True
    pa, pb = place(a), place(b)
    return bool(pa and pb and pa != pb)


_HALF_DAY_RE = re.compile(r'(?i)\bhalf[\s-]?day\b|\bearly\s+(?:dismissal|release)\b')


def closure_copy_twin(copy_row, other, kid_names: Iterable[str] = (),
                      org_names: Iterable[str] = ()) -> bool:
    """A published-calendar day off and the school's own email about the
    same day: both say the school is closed, on the same day, at the same
    school (a registered school answers to every way it was typed), for
    kids that agree. "PS 267: Italian Heritage/Indigenous Peoples' Day -
    schools closed" from the calendar beside "PS 267: No school (Italian
    Heritage / Indigenous Peoples' Day)" from the email (Jordan Kafenbaum,
    Resend HTML 2026-10-04): the titles share no words once the
    parenthetical is set aside, but both are the same day off. Never a
    closure with a non-closure, a half day with a full day, a different
    school, or a calendar span longer than the email's days."""
    if not (is_published_calendar_row(copy_row)
            and not is_published_calendar_row(other) and not is_curated(other)):
        return False
    try:
        from schedule_change_lead import is_closure
    except Exception:  # noqa: BLE001
        return False
    if not (is_closure(copy_row) and is_closure(other)):
        return False
    day = row_date(copy_row, 'event')
    if not day or row_date(other, 'event') != day:
        return False
    if (_span_end(copy_row) or day) != (_span_end(other) or day):
        return False
    ca, cb = row_clock(copy_row), row_clock(other)
    if ca and cb and ca != cb:
        return False
    if (bool(_HALF_DAY_RE.search(row_title(copy_row, 'event')))
            != bool(_HALF_DAY_RE.search(row_title(other, 'event')))):
        return False
    school = _whole_school_of(copy_row, 'event', org_names, loose=True)
    if not school or school != _whole_school_of(other, 'event', org_names,
                                                loose=True):
        return False
    return _kids_compatible(effective_kid(copy_row, 'event', kid_names),
                            effective_kid(other, 'event', kid_names))


def drop_calendar_copies(events: List[dict], kid_names: Iterable[str] = (),
                         org_names: Iterable[str] = ()):
    """Return ``(kept, dropped)``: a bare published-calendar copy leaves
    when another row in the letter already says the same day with the same
    title for kids that agree, at the same school. The last line of "one
    fact, one row" at render time (Alix, Resend HTML 2026-09-26:
    "Indigenous Peoples' Day - school closed" twice on Oct 12, once from
    her own store and once straight from the school's calendar).

    A published day off also leaves when the school's own email says the
    same closure in other words (``closure_copy_twin``); the email row
    stays and takes the kid the calendar row named when it has none."""
    rows = [r for r in (events or []) if isinstance(r, dict)]
    dropped_ids, dropped = set(), []
    for copy_row in rows:
        if not _is_bare_calendar_copy(copy_row):
            continue
        key = (same_fact_title(row_title(copy_row, 'event')),
               row_date(copy_row, 'event'))
        if not key[0] or not key[1]:
            continue
        for other in rows:
            if other is copy_row or id(other) in dropped_ids:
                continue
            if (same_fact_title(row_title(other, 'event')),
                    row_date(other, 'event')) != key:
                continue
            if _schools_disagree(copy_row, other):
                continue
            if not _kids_compatible(effective_kid(copy_row, 'event', kid_names),
                                    effective_kid(other, 'event', kid_names)):
                continue
            dropped_ids.add(id(copy_row))
            dropped.append((copy_row, other))
            break
    for copy_row in rows:
        if id(copy_row) in dropped_ids or not is_published_calendar_row(copy_row):
            continue
        for other in rows:
            if (other is copy_row or id(other) in dropped_ids
                    or not closure_copy_twin(copy_row, other, kid_names, org_names)):
                continue
            if not row_kid(other) and row_kid(copy_row):
                other['child'] = row_kid(copy_row)
            dropped_ids.add(id(copy_row))
            dropped.append((copy_row, other))
            break
    return [r for r in (events or []) if id(r) not in dropped_ids], dropped


def is_published_calendar_row(row) -> bool:
    """A row the school's published calendar put in the letter, stored or
    not (a stored one carries its calendar key)."""
    if not isinstance(row, dict):
        return False
    return bool(row.get('_school_calendar') or row.get('source') == 'school_calendar'
                or row.get('school_calendar_key') or row.get('_school_calendar_key'))


def _span_end(row) -> str:
    end = str((row or {}).get('end_date') or '').strip()[:10]
    return end if re.match(r'^\d{4}-\d{2}-\d{2}$', end) else ''


# How a closure is said, not what is closed: "MEA break - no school" and
# "MEA break (no school)" are the same break.
_CLOSURE_WORDS = frozenset({'no', 'school', 'schools', 'closed', 'closure', 'off',
                            'clos', 'close'})
_DISTRICT_RE = re.compile(
    r'\b(?:public schools|school district|county schools|unified school|isd|usd)\b')


def _span_schools_disagree(day_row, span, kid_names=()) -> bool:
    """The softer school test for a day inside a published break.

    A public district's calendar covers the kid's school in it when the
    same named kid is on both rows: "Keewaydin Elementary" and
    "Minneapolis Public Schools" (Emily Arsenault). Any other calendar
    (a religious school, a studio) has to be the same place, one name
    wholly inside the other on word boundaries: "Whitlow Elementary" and
    "Whitlow Elementary (Forsyth County Schools)" (Allison Hamilton), never
    "PS 12" inside "PS 123"."""
    if not _schools_disagree(day_row, span):
        return False

    def place(row):
        return ' '.join(str(row.get('location') or '').split()).casefold()

    pa, pb = place(day_row), place(span)
    ka = kid_set(row_kid(day_row))
    if (ka and ka == kid_set(row_kid(span)) and _DISTRICT_RE.search(pb)
            and not _DISTRICT_RE.search(pa)):
        return False
    if not (pa and pb):
        return True

    def inside(small, large):
        return re.search(r'(?<![a-z0-9])' + re.escape(small) + r'(?![a-z0-9])', large)

    return not (inside(pa, pb) or inside(pb, pa))


# Words that say the day is off, or name when, never a place or a thing
# the parent would lose.
_DETAIL_PLAIN_CAPS = frozenset({
    'no', 'school', 'schools', 'closed', 'students', 'student', 'the', 'fall',
    'winter', 'spring', 'break', 'holiday', 'recess', 'vacation', 'day', 'days',
    'week', 'weekend', 'break', 'published', 'calendar', 'all', 'there', 'is',
    'january', 'february', 'march', 'april', 'may', 'june', 'july', 'august',
    'september', 'october', 'november', 'december', 'jan', 'feb', 'mar', 'apr',
    'jun', 'jul', 'aug', 'sep', 'sept', 'oct', 'nov', 'dec', 'monday', 'tuesday',
    'wednesday', 'thursday', 'friday', 'saturday', 'sunday', 'mon', 'tue', 'wed',
    'thu', 'fri', 'sat', 'sun', 'parent', 'parents', 'families', 'family',
})
_DETAIL_EXCEPTION_RE = re.compile(
    r"(?i)\b(?:open|opens|except|but|only|half[- ]day|early dismissal|"
    r"dismissal|camp|care|center|centre|kid zone)\b")


def _day_row_adds_detail(day_row, span) -> bool:
    """The day row's own detail says something the break row does not, so
    dropping it would lose it. Replay of 102 delivered letters (Sept
    28-30): Meg Roth's "No school Oct 12-16 at Walnut Grove Elementary and
    Grassland Middle" was the only line naming Walnut Grove, beside a span
    for Grassland only; Nora Murphy's conference rows carried the hours
    ("Tue 11:30am-7:30pm; Kid Zone likely open"); a children's center
    staying open. Any of these keeps the row: a clock time, an exception
    word (open, except, only, camp, care, dismissal...), or a capitalised
    name that the break's own title, place and detail never say."""
    detail = str((day_row or {}).get('description') or '')
    if not detail.strip():
        return False
    span_clock = row_clock(span)
    for m in _CLOCK_IN_TEXT_RE.finditer(detail):
        if not (m.group(2) or m.group(3)):
            continue
        # The span's own clock is not news ("early dismissal 12:50 for K-5"
        # beside the conference day's 12:50, Walnut Acres Nov 2).
        found = row_clock({'time': m.group(0).strip()})
        if span_clock and found == span_clock:
            continue
        return True
    span_text = ' '.join(str((span or {}).get(f) or '')
                         for f in ('title', 'location', 'description')).casefold()
    for m in _DETAIL_EXCEPTION_RE.finditer(detail):
        # An exception the span itself names is not news ("early dismissal"
        # on both the conference day and the span that says so).
        if m.group(0).casefold() not in span_text:
            return True
    known = set()
    for field in ('title', 'location', 'description'):
        known |= {w.casefold() for w in _WORD_RE.findall(str((span or {}).get(field) or ''))}
    known |= {w.casefold() for w in _WORD_RE.findall(row_title(day_row, 'event'))}
    known |= {w.casefold() for w in _WORD_RE.findall(str((day_row or {}).get('location') or ''))}
    for sentence in re.split(r'[.;!?]\s+', detail):
        words = _WORD_RE.findall(sentence)
        for i, word in enumerate(words):
            if not word[:1].isupper():
                continue
            low = word.casefold().split("'")[0].split('’')[0]
            if i == 0 and low in _DETAIL_PLAIN_CAPS:
                continue
            if low in _DETAIL_PLAIN_CAPS or low in known or word.casefold() in known:
                continue
            if i == 0 and len(words) > 1:
                # A sentence's first word is capitalised anyway.
                continue
            return True
    return False


_DATE_WORDS = frozenset({
    'january', 'february', 'march', 'april', 'may', 'june', 'july', 'august',
    'september', 'october', 'november', 'december', 'jan', 'feb', 'mar', 'apr',
    'jun', 'jul', 'aug', 'sep', 'sept', 'oct', 'nov', 'dec', 'monday', 'tuesday',
    'wednesday', 'thursday', 'friday', 'saturday', 'sunday', 'mon', 'tue', 'tues',
    'wed', 'thu', 'thur', 'thurs', 'fri', 'sat', 'sun'})


def _day_adds_words(day_row, span) -> bool:
    """The day row's detail has a content word the break row (its title,
    place and detail) never says, so absorbing it would lose that fact.
    "Camp Ramapo" Oct 12-16 at 9:00 and the Oct 14 row whose detail is
    "Field trip to the aquarium; bring a bag lunch": the trip is not in the
    span. Month and weekday names are the date said again, never news; a
    closure word is how a closure is said, not what it is."""
    detail = str((day_row or {}).get('description') or '')
    if not detail.strip():
        return False
    known = set()
    for field in ('title', 'location', 'description'):
        known |= {_stem(w.casefold())
                  for w in _WORD_RE.findall(str((span or {}).get(field) or ''))}
    known |= {_stem(w.casefold()) for w in _WORD_RE.findall(row_title(day_row, 'event'))}
    for word in _WORD_RE.findall(detail):
        low = word.casefold().strip("'’")
        if (not low or low in STOPWORDS or low in _CLOSURE_WORDS
                or low in _DATE_WORDS or low.endswith(("'s", "’s"))
                and low[:-2] in known):
            continue
        low = low.split("'")[0].split('’')[0]
        if _stem(low) in known or low in STOPWORDS or low in _CLOSURE_WORDS:
            continue
        return True
    return False


def drop_days_inside_published_span(events: List[dict],
                                    kid_names: Iterable[str] = (),
                                    org_names: Iterable[str] = ()):
    """Return ``(kept, dropped_pairs)``. A row for one day of a published
    school break that says the same thing as the break leaves; the break
    row, which carries every day, stays.

    Founder 2026-09-30 ("stop letters saying the same thing twice"),
    graded off that morning's Resend HTML: Allison Hamilton's letter showed
    "Fall Break - no school" Sep 28 to Oct 2 AND "FBCWP: Fall Break - no
    school" on Sep 30, for both schools; Mary Ayres had Shelton's parent
    conferences on Oct 22, on Oct 23, and as the Oct 22-23 span; Emily
    Arsenault had the MEA break the same way. This replaces the older
    rule that a partial writer row stays beside its published span.

    The same comparator as every other fold decides "says the same thing"
    (the span is read as if it were on the day row's own date), so a
    different school, grade, kid, clock time or status word keeps both.
    Only a day inside the span; a range row must sit wholly inside it."""
    rows = [r for r in (events or []) if isinstance(r, dict)]
    # Any multi-day row is a span: the school's published calendar, or an
    # email's own "Oct 13-14". A span that is not published has to prove it
    # is the same thing as the day (both days off, or the same clock and
    # every word inside), below.
    spans = [r for r in rows
             if _span_end(r) and row_date(r, 'event')
             and _span_end(r) > row_date(r, 'event')]
    dropped_ids, dropped = set(), []
    for day_row in rows:
        if day_row in spans or is_published_calendar_row(day_row) or is_curated(day_row):
            continue
        day = row_date(day_row, 'event')
        if not day:
            continue
        own_end = _span_end(day_row) or day
        for span in spans:
            start, end = row_date(span, 'event'), _span_end(span)
            if not (start <= day <= end and start <= own_end <= end):
                continue
            if _span_schools_disagree(day_row, span, kid_names):
                continue
            # The day row may say nothing the break does not: no clock of
            # its own, and every word inside the break's words. "Winter
            # Break Camp" at 9:00 and "Parent-teacher conference" at 3:30
            # are real things that happen during a break, and they stay.
            clock = row_clock(day_row)
            if clock and clock != row_clock(span):
                continue
            if not is_published_calendar_row(span):
                try:
                    from schedule_change_lead import is_closure as _is_closure
                except Exception:  # noqa: BLE001
                    continue
                if not ((_is_closure(day_row) and _is_closure(span))
                        or (clock and clock == row_clock(span))):
                    continue
            words_day = significant_tokens(
                strip_org_prefix(row_title(day_row, 'event'), org_names), kid_names, org_names)
            words_span = significant_tokens(
                strip_org_prefix(row_title(span, 'event'), org_names), kid_names, org_names)
            words_day = frozenset(words_day) - _CLOSURE_WORDS
            words_span = frozenset(words_span) - _CLOSURE_WORDS
            if not words_day or not words_day <= words_span:
                continue
            # A span the family's email wrote itself ("Camp Ramapo, Oct
            # 12-16") is not the school's calendar: a day row beneath it
            # may add no word of its own, or it is a real day and stays.
            if _day_row_adds_detail(day_row, span) or (
                    not is_published_calendar_row(span)
                    and _day_adds_words(day_row, span)):
                continue
            probe = dict(span)
            probe.pop('end_date', None)
            probe['date'] = day
            probe_row = dict(day_row)
            probe_row.pop('end_date', None)
            try:
                same = are_duplicates(probe_row, probe, 'event', kid_names, org_names)
            except Exception:  # noqa: BLE001
                same = False
            if same:
                dropped_ids.add(id(day_row))
                dropped.append((day_row, span))
                break
    return [r for r in (events or []) if id(r) not in dropped_ids], dropped


# The detail has to say the time CHANGED, not just mention another time
# ("Sessions at 10:30 and 3:30" is two sessions).
def drop_duplicate_calendar_spans(events: List[dict], kid_names: Iterable[str] = (),
                                  org_names: Iterable[str] = ()):
    """Return ``(kept, dropped_pairs)``. Two published-calendar rows for one
    break, from two calendar sources, are one fact: the same school, the
    same days, both days off. "Conferences, no school E-5" and
    "Conferences - school closed" (Oct 13-14), and the MEA break Oct 15-16
    (Resend HTML, Oct 3-4). The first row stays."""
    try:
        from schedule_change_lead import is_closure
    except Exception:  # noqa: BLE001
        return list(events or []), []
    rows = [r for r in (events or []) if isinstance(r, dict)]
    dropped_ids, dropped = set(), []
    for i, keep in enumerate(rows):
        if id(keep) in dropped_ids or not is_published_calendar_row(keep):
            continue
        for twin in rows[i + 1:]:
            if id(twin) in dropped_ids or not is_published_calendar_row(twin):
                continue
            day = row_date(keep, 'event')
            if not day or row_date(twin, 'event') != day:
                continue
            if (_span_end(keep) or day) != (_span_end(twin) or day):
                continue
            if not (is_closure(keep) and is_closure(twin)):
                continue
            if bool(_HALF_DAY_RE.search(row_title(keep, 'event'))) != bool(
                    _HALF_DAY_RE.search(row_title(twin, 'event'))):
                continue
            school = _whole_school_of(keep, 'event', org_names)
            place_a = ' '.join(str(keep.get('location') or '').split()).casefold()
            place_b = ' '.join(str(twin.get('location') or '').split()).casefold()
            if not ((school and school == _whole_school_of(twin, 'event', org_names))
                    or (place_a and place_a == place_b)):
                continue
            if not _kids_compatible(effective_kid(keep, 'event', kid_names),
                                    effective_kid(twin, 'event', kid_names)):
                continue
            dropped_ids.add(id(twin))
            dropped.append((twin, keep))
            absorb_twin(keep, twin, 'event', take_kid=False, org_names=org_names)
    return [r for r in (events or []) if id(r) not in dropped_ids], dropped


def _common_detail(rows) -> str:
    """The sentences every row's detail says, in the first row's words."""
    def sentences(row):
        text = str((row or {}).get('description') or '')
        return [t.strip() for t in re.split(r'(?<=[.;!?])\s+', text) if t.strip()]

    def key(sentence):
        return ' '.join(re.findall(r'[a-z0-9]+', sentence.casefold()))

    first, rest = sentences(rows[0]), [{key(x) for x in sentences(r)} for r in rows[1:]]
    kept = [sent for sent in first if key(sent) and all(key(sent) in r for r in rest)]
    return ' '.join(kept)


# ---------------------------------------------------------------------------
# What a folded twin still has to say
# ---------------------------------------------------------------------------
# A fold keeps ONE row. The words only the other copy had (the school's "light
# blue background; dress however comfortable" under the parent's "Dolma will
# make sure he knows what to wear"), and the kid only the other copy named
# ("Dribbl makeup - Julian" folded into the dated Dribbl row), must ride on the
# survivor, or the fold quietly deletes a fact. These helpers never change
# WHICH rows fold; they only decide what the surviving row says.

DETAIL_SOFT_CAP = 300   # add twin sentences while the detail stays this short
DETAIL_HARD_CAP = 400   # the longest a detail grows by adding LATER twin sentences
DETAIL_FIRST_CAP = 480  # the twin's first new sentence still fits up to this
_BLANK_KID_LABELS = frozenset({'', 'unknown', 'none', '?', 'n/a'})


def _detail_key(text: str) -> frozenset:
    return frozenset(_stem(t) for t in re.findall(r'[a-z0-9]+', (text or '').casefold())
                     if t not in STOPWORDS)


def _detail_sentences(text: str) -> List[str]:
    parts = [t.strip() for t in re.split(r'(?<=[.;!?])\s+|\n+', str(text or '')) if t.strip()]
    return parts


def clean_detail(text) -> str:
    """A detail line that reads as a sentence: no leading or dangling
    punctuation, the first letter capitalised, one closing period. Words are
    never added or removed."""
    t = ' '.join(str(text or '').split()).strip()
    t = t.lstrip(' ;:,-\u2013\u2014.')
    t = t.rstrip(' ;:,-\u2013\u2014')
    if not t:
        return ''
    if t[0].islower():
        t = t[0].upper() + t[1:]
    if t[-1] not in '.!?':
        t += '.'
    return t


_MONTH_NUM = {'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'may': 5, 'jun': 6,
              'jul': 7, 'aug': 8, 'sep': 9, 'oct': 10, 'nov': 11, 'dec': 12}
_MONTH_PAT = (r'(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|'
              r'july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|'
              r'dec(?:ember)?)')
_MD_RE = re.compile(
    r'(?i)\b' + _MONTH_PAT + r'\.?\s+(\d{1,2})(?:st|nd|rd|th)?'
    r'(?:\s*[-\u2013]\s*(\d{1,2}))?\b')
_DM_RE = re.compile(
    r'(?i)\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?' + _MONTH_PAT + r'\b')
_ISO_RE = re.compile(r'\b\d{4}-(\d{2})-(\d{2})\b')
# Not a fraction: "1/2 day", "3/4 hour" are amounts, not Jan 2 or Mar 4.
_SLASH_RE = re.compile(r'(?<![\d/])(\d{1,2})/(\d{1,2})(?![\d/])'
                       r'(?!\s*-?\s*(?:days?|hours?|hrs?|miles?|cups?|inch|of)\b)', re.I)


def _sentence_month_days(sentence: str) -> set:
    """Every (month, day) a sentence states: "Oct 5", "Oct 5-7" (each day),
    "5th of October", "2026-10-05", "10/5". Empty when it states no date."""
    out = set()
    text = str(sentence or '')
    for m in _MD_RE.finditer(text):
        month = _MONTH_NUM.get(m.group(1)[:3].lower())
        first = int(m.group(2))
        last = int(m.group(3)) if m.group(3) else first
        if month and 1 <= first <= last <= 31:
            out.update((month, d) for d in range(first, last + 1))
    for m in _DM_RE.finditer(text):
        month = _MONTH_NUM.get(m.group(2)[:3].lower())
        if month and 1 <= int(m.group(1)) <= 31:
            out.add((month, int(m.group(1))))
    for m in _ISO_RE.finditer(text):
        out.add((int(m.group(1)), int(m.group(2))))
    for m in _SLASH_RE.finditer(text):
        month, day = int(m.group(1)), int(m.group(2))
        if 1 <= month <= 12 and 1 <= day <= 31:
            out.add((month, day))
    return out


def _states_other_date(sentence: str, survivor, kind: str) -> bool:
    """The sentence states a date and none of its dates is the survivor's
    day (or inside its span). Such a sentence is about another day's
    occurrence and must not be hung on this row."""
    day = _parse_iso(row_date(survivor, kind))
    if not day:
        return False
    stated = _sentence_month_days(sentence)
    if not stated:
        return False
    end = _parse_iso(_span_end(survivor)) or day
    for month, d in stated:
        try:
            when = _date(day.year, month, d)
        except ValueError:
            continue
        if day <= when <= end:
            return False
    return True


def merge_detail(survivor, twin, kind: str) -> str:
    """The survivor's detail plus every sentence only the twin said.

    A twin sentence is skipped when its words are all already in the
    survivor's detail or title, or when it only repeats the survivor's own
    date and time (the header already shows them). If the survivor's detail
    is wholly inside the twin's, the twin's wording replaces it. Kept
    sentences join as separate sentences, once each. Fail-open: the
    survivor's own text on any error."""
    old = str((survivor or {}).get('description') or '').strip()
    try:
        new = str((twin or {}).get('description') or '').strip()
        if not new:
            return old
        try:
            from description_hygiene import strip_when_echo
            day = row_date(survivor, kind)
            new = strip_when_echo(new, day, (survivor or {}).get('time')) or ''
        except Exception:  # noqa: BLE001
            pass
        new = new.strip()
        # A twin sentence that states a different date than the survivor's
        # is about another day's occurrence: never hung on this row.
        new = ' '.join(t for t in _detail_sentences(new)
                       if not _states_other_date(t, survivor, kind)).strip()
        if not new:
            return old
        if not old:
            return new
        old_key = _detail_key(old)
        title_key = _detail_key(row_title(survivor, kind))
        new_key = _detail_key(new)
        if old_key and (old_key <= new_key or old_key <= title_key):
            # The survivor's own detail is wholly inside the twin's, or only
            # restates the title: nothing is lost by taking the twin's.
            return new
        have = set(old_key) | set(title_key)
        added: List[str] = []
        for sentence in _detail_sentences(new):
            key = _detail_key(sentence)
            if not key or key <= have:
                continue
            added.append(sentence)
            have |= key
        if not added:
            return old
        merged = old
        count = 0
        for sentence in added:
            body = merged.rstrip()
            if body and body[-1] not in '.!?':
                body = body.rstrip(' ;:,') + '.'
            sentence = sentence.strip()
            if sentence[0].islower():
                sentence = sentence[0].upper() + sentence[1:]
            candidate = body + ' ' + sentence
            # The twin's first new sentence always gets room (up to the
            # first-sentence cap); later ones only while the detail is short.
            limit = DETAIL_SOFT_CAP if count else DETAIL_FIRST_CAP
            if len(candidate) > limit:
                break
            merged, count = candidate, count + 1
        return merged
    except Exception:  # noqa: BLE001
        return old


def carry_kid_evidence(survivor, twin) -> None:
    """The survivor wears a kid the twin named, so the twin's own words come
    with it: the kid-tag rule keeps a name only when THIS ROW's words prove
    it, and a folded row's words are gone. Only the twin's own title, detail
    and cited source travel (``_kid_evidence``), and only when the twin's
    kid is one the survivor now wears, so the rule judges the same words it
    would have judged on the twin. Never names a kid."""
    try:
        if not (isinstance(survivor, dict) and isinstance(twin, dict)):
            return
        twin_kids = kid_set(row_kid(twin))
        if not twin_kids or not twin_kids <= kid_set(row_kid(survivor)):
            return
        parts = []
        for field in ('title', 'task', 'description', 'location',
                      'source_subject', 'source_quote', '_kid_evidence'):
            value = ' '.join(str(twin.get(field) or '').split())
            if value:
                parts.append(value)
        carried = ' '.join(parts)
        if not carried:
            return
        existing = str(survivor.get('_kid_evidence') or '')
        if carried in existing:
            return
        survivor['_kid_evidence'] = (existing + ' ' + carried).strip()[:800]
    except Exception:  # noqa: BLE001
        return


def _fill_schedule(survivor, twin, kind: str) -> None:
    """The survivor takes the clock time, place and last day only the twin
    had ("Louie: Homecoming" folded with "ECFS: Homecoming 11:30 AM,
    Fieldston campus"). A filled value is never overwritten; two different
    clock times mean the rows should not have folded, so nothing is
    touched then."""
    s_clock, t_clock = row_clock(survivor), row_clock(twin)
    if s_clock and t_clock and s_clock != t_clock:
        return
    took_clock = False
    if not s_clock and t_clock and not str(survivor.get('time') or '').strip():
        value = str(twin.get('time') or '').strip() or str(
            twin.get('start_time') or '').strip()
        if not value or not _CLOCK_RE.search(value) and not _CLOCK24_RE.match(value):
            value = t_clock
        survivor['time'] = value
        took_clock = True
    if (took_clock or (s_clock and s_clock == t_clock)) and not str(
            survivor.get('end_time') or '').strip() and str(
            twin.get('end_time') or '').strip():
        survivor['end_time'] = twin['end_time']
    if not str(survivor.get('location') or '').strip() and str(
            twin.get('location') or '').strip():
        survivor['location'] = twin['location']
    day = row_date(survivor, kind)
    if (day and day == row_date(twin, kind) and not _span_end(survivor)
            and _span_end(twin)):
        survivor['end_date'] = twin['end_date']


def absorb_twin(survivor, twin, kind: str, take_kid: bool = True,
                org_names=None) -> None:
    """Give the survivor what only the twin said: the detail sentences it
    lacks, the clock time / place / last day it lacks, and (when the
    survivor names no kid) the kid the twin named, with the twin's words as
    the evidence the kid-tag rule needs. No id, no title, no date: those
    stay the survivor's.

    ``org_names`` (an ``OrgNames`` built from the roster) lets it see that
    the survivor is a whole-school row at a school several registered kids
    attend: then no single kid's name or evidence is carried onto it."""
    try:
        if not (isinstance(survivor, dict) and isinstance(twin, dict)):
            return
        import row_origin
        row_origin.merge_origin(survivor, twin)
        merged = merge_detail(survivor, twin, kind)
        if merged != str(survivor.get('description') or '').strip():
            survivor['description'] = merged
        try:
            keep_folded_wording(survivor, twin, kind)
        except Exception:  # noqa: BLE001
            pass
        try:
            _fill_schedule(survivor, twin, kind)
        except Exception:  # noqa: BLE001
            pass
        if org_names is not None and schoolwide_for_several_kids(
                survivor, kind, org_names):
            return
        if (take_kid and str(row_kid(survivor)).lower() in _BLANK_KID_LABELS
                and kid_set(row_kid(twin))):
            survivor['child'] = row_kid(twin)
        carry_kid_evidence(survivor, twin)
    except Exception:  # noqa: BLE001
        return


def _closure_days_tied(a, b, kid_names=(), org_names=()) -> bool:
    """Two single-day closures are one break only when something ties them
    to one place: the same sender domain, the same location, the same named
    school (a registered one, or the same organisation in front of the
    colon), or the same named kid. A bare "No school" on Oct 12 from one
    school and a bare "No school" on Oct 13 from another (blank kid, no
    location) are two schools' days, not one two-day break."""
    da, db_ = (sender_domain(str(a.get('source_sender') or '')),
               sender_domain(str(b.get('source_sender') or '')))
    if da and da == db_:
        return True
    pa = ' '.join(str(a.get('location') or '').split()).casefold()
    pb = ' '.join(str(b.get('location') or '').split()).casefold()
    if pa and pa == pb:
        return True
    school = _whole_school_of(a, 'event', org_names)
    if school and school == _whole_school_of(b, 'event', org_names):
        return True
    prefix = org_prefix(row_title(a, 'event')).casefold().strip()
    if prefix and prefix == org_prefix(row_title(b, 'event')).casefold().strip():
        return True
    ka, kb = kid_set(row_kid(a)), kid_set(row_kid(b))
    return bool(ka and ka == kb)


def merge_consecutive_closure_days(events: List[dict], kid_names: Iterable[str] = (),
                                   org_names: Iterable[str] = ()):
    """Return ``(kept, dropped_pairs)``. The same day off printed once per
    day ("Heritage: Fall Break (no school)" on Oct 12 and again on Oct 13)
    is one break: the first day's row stays, as a COPY whose end date is the
    last day, and the later days leave. Only identical titles, consecutive
    days, no clock of their own, the same kids, and never a curated row."""
    try:
        from schedule_change_lead import is_closure
    except Exception:  # noqa: BLE001
        return list(events or []), []
    rows = [r for r in (events or []) if isinstance(r, dict)]
    singles = sorted(
        (r for r in rows if row_date(r, 'event') and not _span_end(r)
         and not row_clock(r) and not is_curated(r) and is_closure(r)),
        key=lambda r: row_date(r, 'event'))
    dropped_ids, dropped, replace = set(), [], {}
    used = set()
    for first in singles:
        if id(first) in used:
            continue
        key = same_fact_title(row_title(first, 'event'))
        if not key:
            continue
        chain, last = [first], row_date(first, 'event')
        for other in singles:
            if other is first or id(other) in used:
                continue
            if same_fact_title(row_title(other, 'event')) != key:
                continue
            day = row_date(other, 'event')
            prev, cur = _parse_iso(last), _parse_iso(day)
            if not prev or not cur:
                continue
            gap = (cur - prev).days
            # The next day, or Friday to Monday: a break written one row per
            # school day ("Old Orchard: Fall Break" Oct 2, 5, 6).
            if not (gap == 1 or (gap == 3 and prev.weekday() == 4)):
                continue
            # A later day that says something the first does not (the
            # conference hours for that day) keeps its own row, and so does
            # a first day whose own detail the later day lacks: the merged
            # row prints only what was true for every day.
            if _day_row_adds_detail(other, first) or _day_row_adds_detail(first, other):
                continue
            if _schools_disagree(first, other) or not _kids_compatible(
                    effective_kid(first, 'event', kid_names),
                    effective_kid(other, 'event', kid_names)):
                continue
            if not _closure_days_tied(first, other, kid_names, org_names):
                continue
            chain.append(other)
            last = day
        if len(chain) < 2:
            continue
        merged = dict(first, end_date=last)
        # Only text true for every day: a detail that two days share stays,
        # a day-specific one ("Conferences 8-12") would now span the break.
        merged['description'] = clean_detail(_common_detail([first] + chain[1:]))
        ids = [source_id(first)] + [source_id(o) for o in chain[1:]]
        extra = [i for i in dict.fromkeys(ids) if i and i != source_id(first)]
        if extra:
            # Day one's link stays; the other days' emails ride along so the
            # footer and Hide can address them too.
            merged['_merged_source_ids'] = extra
        if not row_kid(merged):
            for other in chain[1:]:
                if row_kid(other):
                    merged['child'] = row_kid(other)
                    break
        replace[id(first)] = merged
        for other in chain:
            used.add(id(other))
        for other in chain[1:]:
            dropped_ids.add(id(other))
            dropped.append((other, merged))
    out = []
    for r in events or []:
        if id(r) in dropped_ids:
            continue
        out.append(replace.get(id(r), r))
    return out, dropped


_CHANGE_CUE_RE = re.compile(
    r'(?i)\b(?:rather than|instead(?: of)?|moved to|changed to|now (?:at|starts?)|'
    r'new (?:start )?time|rescheduled)\b')
_CONDITIONAL_RE = re.compile(
    r'(?i)\b(?:if|in case|rain|weather|unless|otherwise|backup|tentative)\b')


def _replaced_clock(detail: str, clock: str) -> bool:
    """The detail says ``clock`` (HH:MM) is the time that was replaced."""
    try:
        h, m = int(clock[:2]), clock[3:5]
    except (TypeError, ValueError):
        return False
    h12 = h % 12 or 12
    when = (r'%d(?::00)?' % h12) if m == '00' else (r'%d:%s' % (h12, m))
    return bool(re.search(
        r'(?i)\b(?:rather than|instead of|moved from|changed from)\s+(?:the\s+)?'
        + when + r'(?![0-9])', detail or ''))


_CLOCK_IN_TEXT_RE = re.compile(r'\b(\d{1,2})(?::(\d{2}))?\s*(?:([ap])\.?\s*m\b\.?)?', re.I)


def _clocks_named(text: str, meridiem_hint: str) -> set:
    out = set()
    for m in _CLOCK_IN_TEXT_RE.finditer(text or ''):
        if not m.group(2) and not m.group(3):
            continue  # a bare number is not a time
        h = int(m.group(1))
        if not 1 <= h <= 12:
            continue
        half = (m.group(3) or meridiem_hint or '').lower()
        mins = m.group(2) or '00'
        if half in ('a', 'p'):
            out.add(f"{(h % 12) + (12 if half == 'p' else 0):02d}:{mins}")
        else:
            out.add(f"{h % 12:02d}:{mins}")
            out.add(f"{(h % 12) + 12:02d}:{mins}")
    return out


def drop_superseded_times(events: List[dict], kid_names: Iterable[str] = (),
                          org_names: Iterable[str] = ()):
    """Return ``(kept, dropped_pairs)``. Two rows for one event on one day
    at two clock times, where one row's own detail names the OTHER row's
    time as the real one: the row that says it was changed leaves.

    Blair Zaretsky, Resend HTML 2026-09-30: "ColorPop Workshop: Noa's
    weekday party" at 10:30 AM, detail "Blake confirmed a 3:30 start
    rather than 10:30", beside "ColorPop Workshop: Noa's party" at 3:30 PM.
    Nothing is guessed: the detail has to state BOTH clocks with a word
    that says one replaced the other ("rather than", "instead of", "moved
    to"), and the two rows have to be one fact by the
    shared comparator once the clock is set aside."""
    rows = [r for r in (events or []) if isinstance(r, dict)]
    dropped_ids, dropped = set(), []
    for stale in rows:
        if id(stale) in dropped_ids or is_curated(stale):
            continue
        cs, day = row_clock(stale), row_date(stale, 'event')
        if not cs or not day:
            continue
        detail = str(stale.get('description') or '')
        for other in rows:
            if other is stale or id(other) in dropped_ids:
                continue
            co = row_clock(other)
            if not co or co == cs or row_date(other, 'event') != day:
                continue
            if _CONDITIONAL_RE.search(detail) or _CONDITIONAL_RE.search(
                    str(other.get('description') or '')):
                # "In case of rain, 11:00 instead of 9:00" is a backup
                # plan, not a change: the 9:00 game is still on.
                continue
            named = _clocks_named(detail, '')
            if co not in named or not _replaced_clock(detail, cs):
                # It has to name the other time and say this row's own time
                # was replaced ("rather than 10:30", "moved from 9:00"), so
                # "Lucie's moved to 10:00" never drops Jack's 9:00 row.
                continue
            other_detail = str(other.get('description') or '')
            if cs in _clocks_named(other_detail, '') and _CHANGE_CUE_RE.search(other_detail):
                continue  # each row says the other moved: undecided, keep both
            probe = dict(stale)
            probe['time'] = str(other.get('time') or '')
            try:
                same = are_duplicates(probe, other, 'event', kid_names, org_names)
            except Exception:  # noqa: BLE001
                same = False
            if same:
                dropped_ids.add(id(stale))
                dropped.append((stale, other))
                break
    return [r for r in (events or []) if id(r) not in dropped_ids], dropped


def effective_kid(row, kind: str, kid_names: Iterable[str] = ()) -> frozenset:
    """The kid a row is about: the pill when it names one, else a
    registered kid named in the title itself ("Pay Charlie's cafeteria
    balance" with a blank pill is Charlie's row). Empty for a generic
    row."""
    ks = kid_set(row_kid(row))
    if ks:
        return ks
    words = {w.split("'")[0].split('’')[0]
             for w in _WORD_RE.findall(row_title(row, kind).lower())}
    found = set()
    for n in kid_names or ():
        first = str(n or '').strip().lower().split()
        if first and first[0] in words:
            found.add(first[0])
    return frozenset(found)


def _kids_compatible(ka: frozenset, kb: frozenset) -> bool:
    if not ka or not kb:
        return True
    return ka == kb


def leading_verb(title: str) -> str:
    words = _WORD_RE.findall((title or '').lower())
    return words[0].split("'")[0] if words else ''


_WORDING_STEMS = frozenset(
    {w for w in WORDING_WORDS} | {_stem(w) for w in WORDING_WORDS})
_WEEKDAY_STEMS = frozenset(
    {w for w in WEEKDAY_WORDS} | {_stem(w) for w in WEEKDAY_WORDS})
_UPPER_ACRONYM_RE = re.compile(r'\b([A-Z]{2,5})\b')
_CAP_WORD_RE = re.compile(r"\b([A-Z][A-Za-z'’]+)\b")


def acronym_expansions(acronym_title: str, spelled_title: str) -> dict:
    """{acronym -> the words it stands for}, read off the two titles.

    "Register your student for 2026-2027 RE" and "Register for 2026-2027
    Religious Education" are one fact said twice (Karyn Marciniak
    2026-09-20), and so are "RSM Upper West Side" and "UWS Evaluation".
    An initialism is only recognised when it is UPPERCASE in its own title
    and the other title spells it out in consecutive Capitalised words, so
    a lowercase coincidence can never stand in for a real word.
    """
    out = {}
    acronyms = {m.group(1) for m in _UPPER_ACRONYM_RE.finditer(acronym_title or '')}
    if not acronyms:
        return out
    caps = _CAP_WORD_RE.findall(spelled_title or '')
    if len(caps) < 2:
        return out
    for acronym in acronyms:
        letters = acronym.lower()
        for start in range(len(caps)):
            end = start + len(letters)
            if end > len(caps):
                break
            window = caps[start:end]
            if ''.join(w[0].lower() for w in window) == letters:
                out[letters] = tuple(w.lower() for w in window)
                break
    return out


def _expand_acronyms(tokens: frozenset, expansions: dict,
                     kid_names=(), org_names=()) -> frozenset:
    """Replace a recognised initialism with the words it stands for."""
    if not expansions:
        return tokens
    out = set(tokens)
    for acronym, words in expansions.items():
        stem = _stem(acronym)
        if acronym not in out and stem not in out:
            continue
        out.discard(acronym)
        out.discard(stem)
        out |= significant_tokens(' '.join(words), kid_names, org_names)
    return frozenset(out)


def _clock_minutes(clock: str):
    m = re.match(r'^(\d{1,2}):(\d{2})$', clock or '')
    if not m:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def clocks_are_minutes_apart(ca: str, cb: str,
                             window: int = NEAR_CLOCK_MINUTES) -> bool:
    """True when two clock times sit inside the same short window."""
    ma, mb = _clock_minutes(ca), _clock_minutes(cb)
    if ma is None or mb is None:
        return False
    return abs(ma - mb) <= window


def _framing_verbs(ra, rb, kind: str) -> frozenset:
    """The imperative each to-do opens with. "Meet the bus" and "Be at the
    bus stop" are the same errand; the opening verb is how the writer said
    it, not a second fact (Jen Himmel 2026-09-20). Same rule the source-link
    gate already applies to an imperative verb."""
    out = set()
    for row in (ra, rb):
        verb = leading_verb(row_title(row, kind))
        if verb:
            out.add(verb)
            out.add(_stem(verb))
    return frozenset(out)


def _distinctive_undated_twin(ra, rb, kind: str, ta: frozenset,
                              tb: frozenset) -> bool:
    """One side has no date and its words are wholly inside the other's.

    "Blake's 5th Birthday" next to "Blake's 5th Birthday at Snapology" on
    October 4 (Erica Cohn 2026-09-20) is the party written twice, once
    without its place. A pure subset only -- no swapped word -- of at
    least three words, one of which is a name or a number, so a short
    generic to-do can never be eaten by a longer one.
    """
    small, large = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if len(small) < UNDATED_MIN_TOKENS or not (small < large):
        return False
    titles = (row_title(ra, kind), row_title(rb, kind))
    distinctive = set()
    for title in titles:
        for word in _CAP_WORD_RE.findall(title or ''):
            distinctive.add(_stem(word.lower()))
    for token in small:
        if token in distinctive or any(ch.isdigit() for ch in token):
            return True
    return False


_PLACE_TAIL_RE = re.compile(r"(?i)(?:\bat\b|\bin\b|@)\s+(.+)$")


def _undated_short_twin(ra, rb, kind: str, full_a: str, full_b: str,
                        ta: frozenset, tb: frozenset, kid_names,
                        da: str, db_: str) -> bool:
    """A short undated row folding into a dated one, at main's bar.

    The undated title must carry at least three content words (the kid's
    name counts) and a name or a number, and the dated row may add ONLY a
    place ("at Dalton"), an organisation prefix or a registered kid's name:
    "Dribbl makeup -- Julian" is "Dribbl makeup at Dalton" without its
    place, while "Piano lesson" is not "Piano lesson recital" and "Soccer
    practice" is not "Soccer practice team photos" (the extra words are
    another fact). Exactly one side is undated."""
    if bool(da) == bool(db_):
        return False
    undated_a = not da
    full_u, full_d = (full_a, full_b) if undated_a else (full_b, full_a)
    row_d = rb if undated_a else ra
    small, large = (ta, tb) if undated_a else (tb, ta)
    if not small or not (small <= large):
        return False
    kid_firsts = {str(n or '').split()[0].casefold()
                  for n in kid_names or () if str(n or '').strip()}
    content = [w.casefold() for w in _WORD_RE.findall(full_u or '')
               if w.casefold() not in STOPWORDS]
    if len(content) < UNDATED_MIN_TOKENS:
        return False
    named = (any(ch.isdigit() for w in content for ch in w)
             or any(w in kid_firsts for w in content)
             or bool(_CAP_WORD_RE.search(full_u or '')))
    if not named:
        return False
    return _dated_extras_are_only_place(row_d, full_d, large - small, kid_firsts)


def _dated_extras_are_only_place(row_d, full_d: str, extras, kid_firsts) -> bool:
    """Every word the dated row adds over its undated twin is a place
    ("at Dalton", or its location), its organisation prefix, or a
    registered kid's name."""
    allowed = {_stem(w) for w in kid_firsts}
    m = _PLACE_TAIL_RE.search(full_d or '')
    if m:
        allowed |= {_stem(w.casefold()) for w in _WORD_RE.findall(m.group(1))}
    prefix = org_prefix(full_d or '')
    if prefix:
        allowed |= {_stem(w.casefold()) for w in _WORD_RE.findall(prefix)}
    allowed |= {_stem(w.casefold())
                for w in _WORD_RE.findall(str((row_d or {}).get('location') or ''))}
    return set(extras) <= allowed


_HYPHEN_COMPOUND_RE = re.compile(r"\b([A-Za-z]+)-([A-Za-z]+)\b")
_ORDINAL_WORDS = {
    'first': '1st', 'second': '2nd', 'third': '3rd', 'fourth': '4th',
    'fifth': '5th', 'sixth': '6th', 'seventh': '7th', 'eighth': '8th',
    'ninth': '9th', 'tenth': '10th', 'eleventh': '11th', 'twelfth': '12th',
}
# One card, three names: "Confirm NEDA credit card on file" and "Confirm
# NEDA payment card is on file" (Emily Schiller, Resend HTML 2026-09-30).
_CARD_WORDS = ('credit', 'payment', 'debit')


def _words_of(title: str) -> set:
    return {w.casefold() for w in _WORD_RE.findall(title or '')}


def spelled_alike(title_a: str, title_b: str) -> Tuple[str, str]:
    """The two titles with spelling-only differences made the same, and
    only where the other title actually uses the other spelling, so a word
    is never changed on its own (Sept 30 letters, Resend HTML):
    "make-up game" / "makeup game" (Emily Schiller), "First Grade" / "1st
    Grade" (Meg Vlasto), "credit card" / "payment card" (Emily Schiller).
    Nothing else about either title moves."""
    a, b = str(title_a or ''), str(title_b or '')

    def _join(src, other_words):
        def repl(m):
            joined = m.group(1) + m.group(2)
            return joined if joined.casefold() in other_words else m.group(0)
        return _HYPHEN_COMPOUND_RE.sub(repl, src)

    a, b = _join(a, _words_of(b)), _join(b, _words_of(a))

    def _ordinals(src, other_words):
        def repl(m):
            digit = _ORDINAL_WORDS[m.group(0).casefold()]
            return digit if digit in other_words else m.group(0)
        return re.sub(r'(?i)\b(?:' + '|'.join(_ORDINAL_WORDS) + r')\b', repl, src)

    a, b = _ordinals(a, _words_of(b)), _ordinals(b, _words_of(a))

    def _card(src):
        m = re.search(r'(?i)\b(' + '|'.join(_CARD_WORDS) + r')\s+card\b', src)
        return m.group(1).casefold() if m else ''

    ca, cb = _card(a), _card(b)
    if ca and cb and ca != cb:
        b = re.sub(r'(?i)\b' + cb + r'(\s+card)\b', ca + r'\1', b, count=1)
    return a, b


def without_kid_prefix(title: str, kid_names: Iterable[str] = ()) -> str:
    """A registered kid's name before the colon is who the row is for, not
    an organisation: "Charlie: meeting with Dr. Korth" is the same meeting
    as "Dr. Joshua Korth: meeting with Charlie" (Meg Vlasto, Resend HTML
    2026-09-30). The colon goes; every word stays."""
    m = _ORG_PREFIX_RE.match(title or '')
    if not m:
        return title or ''
    names = {str(n or '').strip().casefold().split()[0]
             for n in kid_names or () if str(n or '').strip()}
    words = [w.split("'")[0].split('’')[0] for w in _WORD_RE.findall(m.group(1).casefold())]
    if not words or not names or not all(w in names or w in ('and',) for w in words):
        return title or ''
    return (title or '')[:m.end(1)] + ' ' + (title or '')[m.end(1):].lstrip(' :')


def _calendar_vouches(cal, other, org_names) -> bool:
    """A published calendar row ties a one-word pair together only for its
    own school: the other row names no organisation, or names this school.
    "Soccer: Picture day" is not the school calendar's "Picture Day"."""
    if not is_published_calendar_row(cal) or is_published_calendar_row(other):
        return False
    prefix = org_prefix(row_title(other, 'event'))
    if not prefix:
        return True
    where = ' '.join(_prefix_words(str(cal.get('location') or '')))
    words = _prefix_words(prefix)
    if where and words and re.search(
            r'(?<![a-z0-9])' + re.escape(' '.join(words)) + r'(?![a-z0-9])', where):
        return True
    school, _ = _school_prefix(prefix, org_names)
    cal_school, _ = _school_prefix(' '.join(_prefix_words(
        str(cal.get('location') or ''))), org_names)
    return bool(school and school == cal_school)


def _whole_school_of(row, kind, org_names, loose=False) -> str:
    """The registered school a row is about as a whole: the one named in
    front of the colon, else the whole location. '' when it names none, or
    names a part of one ("PS 267 Band")."""
    school, scope = _school_prefix(org_prefix(row_title(row, kind)), org_names)
    if school and not scope:
        return school
    place = ' '.join(str((row or {}).get('location') or '').split())
    if place:
        school, scope = _school_prefix(place, org_names)
        # ``loose``: a location that names the school and a program inside it
        # ("Eisenhower / Kid Zone") is still that school, for a day the
        # whole school is closed.
        if school and (not scope or loose):
            return school
    return ''


def _roster_kids_at_school(school: str, org_names) -> int:
    """How many registered kids attend ``school`` (a canonical, casefolded
    school key as ``_whole_school_of`` returns it), read off the roster's
    kid-to-school facts. 0 when the roster carries none."""
    kid_schools = getattr(org_names, 'kid_schools', None)
    if not kid_schools or not school:
        return 0
    try:
        from school_aliases import normalize_school_name
    except Exception:  # noqa: BLE001
        return 0
    count = 0
    for schools in kid_schools.values():
        attends = {normalize_school_name(' '.join(str(s).lower().split())).casefold()
                   for s in schools}
        if school in attends:
            count += 1
    return count


def schoolwide_for_several_kids(row, kind, org_names) -> bool:
    """The row is a whole-school row (its school's name in front of the
    colon, or its whole location) at a school TWO OR MORE registered kids
    attend. Such a row is every one of those kids' row: no single kid's
    name may be pinned on it by a fold (Julian must not lose Picture Day
    because Mason's note folded into it)."""
    try:
        school = _whole_school_of(row, kind, org_names)
        return bool(school) and _roster_kids_at_school(school, org_names) >= 2
    except Exception:  # noqa: BLE001
        return False


def _kid_at_named_school(ra, rb, kind, kid_names, org_names) -> bool:
    """One row is the school's (its name in front of the colon) and the
    other is a single registered kid's, and that kid attends that school
    on the family's roster: "Mason: picture day" and "PS 267: Picture Day"
    (Jordan Kafenbaum 2026-10-04). Needs the roster's kid-to-school facts
    (``OrgNames``); a plain list proves nothing."""
    kid_schools = getattr(org_names, 'kid_schools', None)
    if not kid_schools:
        return False
    for school_row, kid_row in ((ra, rb), (rb, ra)):
        if not org_prefix(row_title(school_row, kind)):
            continue
        school = _whole_school_of(school_row, kind, org_names)
        kids = effective_kid(kid_row, kind, kid_names)
        if not school or len(kids) != 1:
            continue
        # The school row must not name a different kid of its own.
        if not _kids_compatible(effective_kid(school_row, kind, kid_names), kids):
            continue
        from school_aliases import normalize_school_name
        attends = {normalize_school_name(' '.join(s.lower().split())).casefold()
                   for s in kid_schools.get(next(iter(kids)), ())}
        if school in attends:
            # A school-wide day at a school several registered kids attend
            # is every one of their days, not this one kid's: keep both
            # rows rather than pin the day on one sibling.
            if _roster_kids_at_school(school, org_names) >= 2:
                continue
            # A sibling with no school on file might attend it too, so the
            # day might be theirs as well: keep both rows rather than guess.
            # The roster's first names, not kid_names: nicknames are never
            # keys in kid_schools and would read as an unknown sibling.
            known = {str(k).casefold() for k in kid_schools}
            others = set(getattr(org_names, 'roster_kids', ()) or ())
            if others - known - {str(k).casefold() for k in kids}:
                continue
            return True
    return False


_LEADING_ACRONYM_RE = re.compile(r'^\s*([A-Z]{2,6})\b')


def _registered_short_forms(org_names) -> dict:
    """{initials -> canonical school} for the family's REGISTERED schools
    only: the initials of every multi-word name the alias registry (or the
    roster) knows that school by. "EC" is Ethical Culture, a name
    ``school_aliases`` already maps to ECFS (Alix and Neha, Resend HTML
    2026-10-04: "EC Photo Day" beside "Ethical Culture: Photo Day"). Never
    global: an "EC" in a family with no such school proves nothing. An
    initialism two registered schools share is dropped."""
    from school_aliases import _SCHOOL_ALIASES, normalize_school_name

    hits = {}
    for name in org_names or ():
        canon = normalize_school_name(' '.join(str(name or '').lower().split()))
        if not canon:
            continue
        names = {a.casefold() for a in _name_aliases(name)}
        names |= {alias for alias, target in _SCHOOL_ALIASES.items()
                  if target == canon and ' ' in alias and '.' not in alias}
        for n in names:
            words = [w for w in re.split(r'[^a-z0-9]+', n) if w]
            if len(words) < 2 or any(ch.isdigit() for w in words for ch in w):
                continue
            hits.setdefault(''.join(w[0] for w in words), set()).add(canon.casefold())
    return {ini: next(iter(c)) for ini, c in hits.items() if len(c) == 1}


def _leading_school(row, kind, org_names) -> str:
    """The registered school a title opens with: its name before the colon
    (whole, no grade or program after it), or, with no colon, an UPPERCASE
    initialism of one of that school's names ("EC Photo Day"). ''
    otherwise."""
    title = row_title(row, kind)
    prefix = org_prefix(title)
    if prefix:
        school, scope = _school_prefix(prefix, org_names)
        return school if school and not scope else ''
    m = _LEADING_ACRONYM_RE.match(title or '')
    if not m:
        return ''
    return _registered_short_forms(org_names).get(m.group(1).lower(), '')


def _one_word_evidence(ra, rb, kind, kid_names, org_names, ca, cb) -> bool:
    """When two rows share only one meaningful word, the word is not
    enough, and neither is the kid (one kid has many practices and tests
    a day). One of these has to tie them together as well: one source
    email or sender, the same clock on both, the school's own published
    calendar row, or both titles naming a provably same organisation."""
    if _same_source(ra, rb):
        return True
    if ca and cb and ca == cb:
        return True
    if _calendar_vouches(ra, rb, org_names) or _calendar_vouches(rb, ra, org_names):
        return True
    if _kid_at_named_school(ra, rb, kind, kid_names, org_names):
        return True
    school_a = _leading_school(ra, kind, org_names)
    if (school_a and school_a == _leading_school(rb, kind, org_names)
            and (org_prefix(row_title(ra, kind)) or org_prefix(row_title(rb, kind)))):
        # One title names a registered school before its colon and the
        # other opens with that school's initials and no colon: "EC Photo
        # Day" / "Ethical Culture: Photo Day" (the colon-on-both case is
        # _same_org_proven below; two colon-less titles stay as they were).
        return True
    ta_, tb_ = row_title(ra, kind), row_title(rb, kind)
    return _same_org_proven(
        ta_, tb_, org_names,
        leading_ok=leading_initials_identity(ra, rb, ta_, tb_, org_names))


_TEMPORAL_TAIL_RE = re.compile(
    r"(?i)\s+(?:before|after|prior\s+to|ahead\s+of|until)\s+"
    r"(?:the|your|his|her|their|an?)\s+[\w' -]+$")


def _without_temporal_tail(title: str) -> str:
    """"Complete Dr. Lane intake forms before the appointment": the tail
    says WHEN, not what, and its noun ("appointment") must not make the
    to-do a different fact from "Complete Dr. Lane patient intake forms"
    (Oct 18, one email)."""
    stripped = _TEMPORAL_TAIL_RE.sub('', title or '')
    return stripped if len(_WORD_RE.findall(stripped)) >= 2 else (title or '')


def _prefix_shares_distinctive_word(prefix_a: str, prefix_b: str) -> bool:
    """Two organisation prefixes that share a distinctive word (four letters
    or more, not a generic school word): "RE@Fourth U" and "Fourth
    Universalist" share "fourth". Proof only for rows from ONE email."""
    wa = {w for w in _prefix_words(prefix_a)
          if len(w) >= 4 and w not in _ORG_GENERIC_WORDS and w not in STOPWORDS}
    wb = {w for w in _prefix_words(prefix_b)
          if len(w) >= 4 and w not in _ORG_GENERIC_WORDS and w not in STOPWORDS}
    return bool(wa & wb)


def _prefix_words_nested(prefix_a: str, prefix_b: str) -> bool:
    sa, sb = set(_prefix_words(prefix_a)), set(_prefix_words(prefix_b))
    if not sa or not sb:
        return False
    small, large = (sa, sb) if len(sa) <= len(sb) else (sb, sa)
    return small <= large


def _unstripped_overlap_fold(ra, rb, kind, kid_names, full_a, full_b,
                             da, db_, ca, cb, same_source) -> bool:
    """The stripper fallback. When taking the organisation, school and kid
    out of both titles leaves fewer than two words on a side, the strip has
    eaten the fact: "Ethical Culture Photo Day" next to "ECFS: Ethical
    Culture Photo Day" (Vlasto, Oct 27: one carried from the store, one
    written fresh) and "Hyman Fine: Picture Day" next to "Hyman Fine
    Elementary: Picture Day" (Casey, Oct 7). Compare the titles as written
    (lowercased, punctuation and stopwords aside) on the same day, with the
    existing thresholds and the same fact-noun veto."""
    if not (da and db_ and da == db_):
        return False
    fa = significant_tokens(_without_temporal_tail(full_a) if kind == 'action'
                            else full_a, (), ())
    fb = significant_tokens(_without_temporal_tail(full_b) if kind == 'action'
                            else full_b, (), ())
    # Three words as written on each side: a two-word title ("ECFS
    # Homecoming") is still ambiguous without its clock (a parade and a
    # dance), the 2026-09-20 pin in test_one_word_title_needs_the_clock.
    if len(fa) < 3 or len(fb) < 3:
        return False
    num_a = {w for w in _WORD_RE.findall(full_a) if w.isdigit() and not _YEAR_RE.fullmatch(w)}
    num_b = {w for w in _WORD_RE.findall(full_b) if w.isdigit() and not _YEAR_RE.fullmatch(w)}
    if num_a and num_b and num_a != num_b:
        return False
    only_a, only_b = fa - fb, fb - fa
    swapped = bool(only_a) and bool(only_b)
    swapped_words = (only_a | only_b) - _framing_verbs(ra, rb, kind)
    if swapped and swapped_words <= _WORDING_STEMS:
        swapped = False
    if swapped and (swapped_words & SWAP_VETO_NOUNS):
        return False
    overlap = token_overlap(fa, fb)
    if ca and cb:
        return overlap >= SAME_DAY_SAME_TIME_OVERLAP
    return overlap >= (SUBSTITUTION_OVERLAP if swapped else SAME_DAY_OVERLAP)


def are_duplicates(ra, rb, kind: str, kid_names: Iterable[str] = (),
                   org_names: Iterable[str] = (),
                   threshold: float = DUPLICATE_OVERLAP) -> bool:
    """One fact, one row. True when two rows of one kind are the same
    fact said once or twice over.

    Never a fold: two different dates; two different clock times; two
    different named kids (a named kid may fold with a blank one); two
    different organisations in front of the colon; a status word
    (canceled, postponed, moved) on one side only.

    Then, by how much the rows agree on WHEN:
      same day AND same clock  -> >= 50% of the smaller title's words
      same day                 -> >= 60%
      no day on either side, or a day on only one -> >= 80%, at least three
        words each, AND a named kid both rows share or one source email /
        sender domain — "RSVP for the open house" from two gyms stays two
        open houses.
    The same source email or sender domain keeps its older, looser 60%
    fold whatever the dates say. Exact same-fact titles on the same day
    fold as before."""
    if not isinstance(ra, dict) or not isinstance(rb, dict):
        return False
    ta_raw, tb_raw = row_title(ra, kind), row_title(rb, kind)
    if not ta_raw or not tb_raw:
        return False
    ta_raw = without_kid_prefix(ta_raw, kid_names)
    tb_raw = without_kid_prefix(tb_raw, kid_names)
    ta_raw, tb_raw = spelled_alike(ta_raw, tb_raw)
    if kind == 'action':
        ta_raw, tb_raw = _without_temporal_tail(ta_raw), _without_temporal_tail(tb_raw)
    full_a, full_b = ta_raw, tb_raw          # as written, before any strip
    ka, kb = effective_kid(ra, kind, kid_names), effective_kid(rb, kind, kid_names)
    if not _kids_compatible(ka, kb):
        return False
    da, db_ = row_date(ra, kind), row_date(rb, kind)
    if da and db_ and da != db_:
        return False
    ca, cb = row_clock(ra), row_clock(rb)
    near_clock = False
    if ca and cb and ca != cb:
        # Two clock times on one day are two occurrences (a 9am and a
        # 5pm mini-camp), the same rule the one-brain exact fold keeps.
        # Minutes apart is different: the drop-off window and the service
        # it opens are one fact from two emails (Jen Himmel 2026-09-20,
        # 8:15 and 8:25). Such a pair still has to prove itself on its
        # words below -- one title wholly inside the other, both naming
        # the organisation -- or it stays two rows.
        if not (da and db_ and da == db_ and clocks_are_minutes_apart(ca, cb)):
            return False
        near_clock = True
    # One fact is one row, whatever said it (founder 2026-09-02): the
    # same words on the same DAY are one row even from two senders (an
    # invitation next to its reminder, a school next to the district).
    if da and db_ and da == db_ and not near_clock:
        k1 = same_fact_title(ta_raw)
        if k1 and k1 == same_fact_title(tb_raw):
            return True
    if _school_level_split(ta_raw, tb_raw):
        return False
    if status_conflict(ta_raw, tb_raw):
        return False
    orgs = _keep_orgs(org_names)
    prefix_a, prefix_b = org_prefix(ta_raw), org_prefix(tb_raw)
    # "EC" and "Ethical Culture Fieldston School" are one organisation only
    # when the ROWS say so (same source, same sender domain, or the long
    # name is this family's own school and the short row names no other):
    # initials are shared between schools (Astra, PR 612).
    lead_ok = leading_initials_identity(ra, rb, ta_raw, tb_raw, orgs)
    if _initials_only_org_match(ta_raw, tb_raw, orgs, leading_ok=lead_ok):
        # Initials alone are only as good as the senders agree: "WGES" from
        # westgate.k12.us is not "Walnut Grove Elementary" from
        # walnutgrove.org. With no sender domain on a side, the old rule.
        if sender_domains_conflict(ra, rb):
            return False
    if org_prefixes_conflict(ta_raw, tb_raw, orgs, leading_ok=lead_ok):
        # One email can name its organisation two ways: "RE@Fourth U" and
        # "Fourth Universalist" (Marciniak, Oct 4). Same source and a shared
        # distinctive word is enough for the prefix; the words still decide.
        if not (source_id(ra) and source_id(ra) == source_id(rb)
                and _prefix_shares_distinctive_word(prefix_a, prefix_b)):
            return False
    school_a, scope_a = _school_prefix(org_prefix(ta_raw), orgs)
    school_b, scope_b = _school_prefix(org_prefix(tb_raw), orgs)
    same_school = bool(school_a and school_a == school_b)
    # Provably the same organisation (same words, an alias, or one side the
    # other's initials), read before the prefix is stripped below. A shared
    # first word is not proof: "Greenwich Pediatric Dental" is not
    # "Greenwich Orthodontics".
    proven_org = _same_org_proven(ta_raw, tb_raw, orgs, leading_ok=lead_ok)
    # When BOTH titles name the organisation before the colon and it is
    # the same one ("St. Paul's Day School:" / "SPDS:"), the prefix is
    # presentation and the words after it are the fact. With a prefix on
    # one side only, every word counts.
    if org_prefix(ta_raw) and org_prefix(tb_raw):
        ta_raw, tb_raw = strip_org_prefix(ta_raw, orgs), strip_org_prefix(tb_raw, orgs)
    if same_school:
        from grade_utils import title_explicit_grade

        # Scope before the colon is still a fact. "ECFS Pre-K:" must
        # find Pre-K on the other side, even if it moved into the body.
        words_a, words_b = set(_prefix_words(ta_raw)), set(_prefix_words(tb_raw))
        if ((set(_prefix_words(scope_a)) - STOPWORDS) - words_b
                or (set(_prefix_words(scope_b)) - STOPWORDS) - words_a):
            return False
        numbers_a = {w for w in words_a if any(ch.isdigit() for ch in w)}
        numbers_b = {w for w in words_b if any(ch.isdigit() for ch in w)}
        if numbers_a and numbers_b and numbers_a != numbers_b:
            return False
        grade_a, grade_b = title_explicit_grade(ta_raw), title_explicit_grade(tb_raw)
        if grade_a and grade_b and grade_a != grade_b:
            return False
    ta = significant_tokens(ta_raw, kid_names, orgs)
    tb = significant_tokens(tb_raw, kid_names, orgs)
    if (bool(prefix_a) != bool(prefix_b) and da and db_ and da == db_
            and not near_clock):
        # Only one title names who sent it. When the rest of that title
        # is word for word the other one, the name was the only
        # difference: "St. Paul's: Columbus Day (No School)" beside the
        # school calendar's "Columbus Day (school closed)" (Marisa Rose,
        # Resend HTML 2026-09-30).
        bare_a = significant_tokens(strip_org_prefix(ta_raw, orgs), kid_names, orgs)
        bare_b = significant_tokens(strip_org_prefix(tb_raw, orgs), kid_names, orgs)
        if ((prefix_a and bare_a and bare_a == tb) or (prefix_b and bare_b and bare_b == ta)) \
                and (len(ta if prefix_b else tb) >= 2
                     or _one_word_evidence(ra, rb, kind, kid_names, orgs, ca, cb)):
            return True
    # An initialism stands for the words the other title spells out.
    ta = _expand_acronyms(ta, acronym_expansions(ta_raw, tb_raw),
                          kid_names, orgs)
    tb = _expand_acronyms(tb, acronym_expansions(tb_raw, ta_raw),
                          kid_names, orgs)
    if da and db_ and da == db_:
        # Both rows are on the same day, so a weekday in either title is
        # that day written twice, never a second fact.
        ta = frozenset(t for t in ta if t not in _WEEKDAY_STEMS)
        tb = frozenset(t for t in tb if t not in _WEEKDAY_STEMS)
    if (kind == 'action'
            and leading_verb(row_title(ra, kind)) == 'confirm'
            and leading_verb(row_title(rb, kind)) == 'confirm'
            and (('payment' in ta and 'paid' in tb)
                 or ('paid' in ta and 'payment' in tb))):
        # "Confirm payment" and "Confirm it was paid" ask the same
        # question. This is only a comparison spelling, never source proof
        # or a rewrite of a Pay command or payment-status assertion.
        named_a, named_b = kid_set(row_kid(ra)), kid_set(row_kid(rb))
        if len(named_a) != 1 or named_a != named_b or not da or da != db_:
            return False
        blobs = [row_title(row, kind) + ' ' + str(row.get('description') or '')
                 for row in (ra, rb)]
        if any(_PAYMENT_UNSETTLED_RE.search(blob)
               or set(_WORD_RE.findall(blob.lower())) & STATUS_WORDS
               for blob in blobs):
            return False
        # Preserve amounts, currencies and numeric qualifiers, including a
        # value provided on only one side. Nothing here guesses equivalence.
        numbers = [set(_PAYMENT_NUMBER_RE.findall(blob.lower())) for blob in blobs]
        if numbers[0] != numbers[1]:
            return False
        ta = frozenset('payment' if word == 'paid' else word for word in ta)
        tb = frozenset('payment' if word == 'paid' else word for word in tb)
        protected = {_stem(word) for word in SWAP_VETO_NOUNS}
        if (ta ^ tb) & protected:
            return False
    if near_clock:
        # Both titles must name the organisation, read before the strip
        # above rebinds them, so two unattributed rows minutes apart are
        # never folded on their words alone.
        if not (prefix_a and prefix_b):
            return False
        small, large = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
        return bool(small) and small < large
    if (da and db_ and da == db_ and ca and cb and ca == cb
            and source_id(ra) and source_id(ra) == source_id(rb)
            and proven_org):
        # One email, one day, one clock, kids that agree, and one title
        # wholly inside the other once the organisation and the kid's name
        # are set aside, even when that leaves nothing: "Greenwich
        # Pediatric Dental: Oliver" beside "Greenwich Pediatric Dental:
        # Oliver's appointment" (Becky Katz Davis, Resend HTML 2026-10-03,
        # both Oct 16 at 9:30 from the same message). The empty set is
        # inside everything, so the old one-word floor below could never
        # see it.
        small, large = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
        if small <= large and len(large) - len(small) <= 2:
            return True
    prefixes_ok = (not (prefix_a and prefix_b) or proven_org
                   or _prefix_words_nested(prefix_a, prefix_b)
                   or (source_id(ra) and source_id(ra) == source_id(rb)
                       and _prefix_shares_distinctive_word(prefix_a, prefix_b)))
    if (min(len(ta), len(tb)) < 2 and prefixes_ok
            and _unstripped_overlap_fold(ra, rb, kind, kid_names, full_a, full_b,
                                         da, db_, ca, cb, _same_source(ra, rb))):
        return True
    if min(len(ta), len(tb)) < 2:
        # A title that is the school plus one word ("ECFS Homecoming")
        # leaves one token once the school is dropped, and used to be
        # unfoldable with anything (Meg Vlasto 2026-09-20: it sat beside
        # "ECFS Homecoming 2026", same day, same 11:30 clock). One word is
        # proof only when the day AND the clock agree and the short title
        # is inside the longer one with at most two extra words.
        if (ta and ta == tb and da and db_ and da == db_
                and _one_word_evidence(ra, rb, kind, kid_names, orgs, ca, cb)):
            # The same one word once each organisation's name is set
            # aside, on the same day, for kids that agree, with no clock
            # disagreeing: "GCDS: PSAT" / "GCDS: PSAT (Grades 10-11)"
            # (Mark Anfang), "St. Paul's: Columbus Day (No School)" /
            # "Columbus Day (school closed)" (Marisa Rose), "New England
            # Dance Academy: closed" / "NEDA: closed" (Emily Schiller),
            # all Resend HTML 2026-09-30. One shared word is thin, so
            # something else has to tie the rows together
            # (_one_word_evidence): "Soccer: practice" and a bare
            # "Practice" stay two rows.
            return True
        if not (ta and tb and da and db_ and ca and cb):
            return False
        small, large = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
        return small <= large and len(large) - len(small) <= 2
    overlap = token_overlap(ta, tb)
    same_source = _same_source(ra, rb)
    only_a, only_b = ta - tb, tb - ta
    swapped = bool(only_a) and bool(only_b)
    swapped_words = (only_a | only_b) - _framing_verbs(ra, rb, kind)
    if swapped and swapped_words <= _WORDING_STEMS:
        # Everything that differs only says the thing is starting, or
        # names the container it happens in. That is one fact in two
        # wordings, so it is judged at the same-day bar, not the
        # substitution bar. Any word outside that set keeps both.
        swapped = False
    swapped_fact = swapped and bool(swapped_words & SWAP_VETO_NOUNS)
    if same_school and swapped_fact:
        # Recognizing an alias must not turn different school forms or
        # activities into twins merely because their deadline clocks agree.
        return False
    if da and db_ and ca and cb:
        # Same day, same clock, same kid or blank: one kid cannot be in
        # two places at once, so half the words is proof.
        return overlap >= SAME_DAY_SAME_TIME_OVERLAP
    if swapped_fact:
        # "Bring soccer cleats" / "Bring soccer shirt", "Return picture
        # day form" / "Return field trip form": one email listing two
        # real things stays two rows, whatever else matches. Dropping a
        # real item is the cardinal sin; a duplicate is only a nuisance.
        return False
    if same_source:
        return overlap >= (SUBSTITUTION_OVERLAP if swapped else threshold)
    if da and db_:
        return overlap >= (SUBSTITUTION_OVERLAP if swapped else SAME_DAY_OVERLAP)
    # Undated on at least one side: the words have to carry the whole
    # proof, and something has to tie the two rows to one family fact.
    if min(len(ta), len(tb)) < UNDATED_MIN_TOKENS:
        # The kid's name is what makes a short title distinctive when both
        # rows are that one kid's and the clock agrees: "Dribbl makeup at
        # Dalton" on Oct 10 at 10:30 and the undated "Dribbl makeup --
        # Julian" at 10:30 (Jordan Kafenbaum, Resend HTML 2026-10-04). Two
        # words, no swap, same single kid, same clock: one class.
        return bool(not swapped_fact and ka and ka == kb and len(ka) == 1
                    and ca and cb and ca == cb
                    and _undated_short_twin(ra, rb, kind, full_a, full_b,
                                            ta, tb, kid_names, da, db_))
    if swapped_fact:
        return False
    if not ((ka and kb and ka == kb) or same_source):
        # Nothing ties the two rows to one family fact except the words,
        # so the words have to be conclusive: one title wholly inside the
        # other, nothing swapped, and a name or a number in the shorter.
        return _distinctive_undated_twin(ra, rb, kind, ta, tb)
    if bool(da) != bool(db_):
        # One row has no day. When ITS words sit wholly inside the dated
        # row's, what the dated row adds has to be a place, its
        # organisation or a kid's name: "Piano lesson" is not "Piano lesson
        # recital" however many words they share.
        undated_a = not da
        small, large = (ta, tb) if undated_a else (tb, ta)
        if small and small < large:
            kid_firsts = {str(n or '').split()[0].casefold()
                          for n in kid_names or () if str(n or '').strip()}
            if not _dated_extras_are_only_place(
                    rb if undated_a else ra, full_b if undated_a else full_a,
                    large - small, kid_firsts):
                return False
    return overlap >= UNDATED_OVERLAP


_LEADING_CAPS_RE = re.compile(r"^\s*([A-Z]{2,5})\b\s+(\S.*)$")


def undated_twin_of_dated(und, dated, kind: str = 'event',
                          kid_names: Iterable[str] = (),
                          org_names: Iterable[str] = ()) -> bool:
    """An EVENT with no day that is the same fact as a dated event.

    ``are_duplicates`` refuses this pair for one reason only: it wants a
    named kid or one source email to tie an undated row to a dated one, or
    one title strictly inside the other. Alix's Oct 5 letter printed "EC
    Halloween Costume Swap" (8:25 AM, no date) in "Date to confirm" right
    beside the same swap with its date, and the founder's rule is "we
    should know those dates": the undated row IS the dated one.

    The narrowest change that lets it fold, events only, exactly one side
    undated: the kids are compatible, no clock time disagrees, no status
    word (canceled, moved) differs, the ORGANISATION agrees, and every
    significant word of the undated title is inside the dated one (at least
    ``UNDATED_MIN_TOKENS`` of them), with whatever the dated row adds being
    only a place, its organisation or a kid's name (the same bar the
    existing short-twin rule uses, so "Piano lesson" is not "Piano lesson
    recital").

    The organisation agrees when: neither title names one before the colon;
    or both do and it is provably the same one (``_same_org_proven``, which
    includes the leading-initials rule: "EC" is Ethical Culture Fieldston
    School); or only the dated title names one and the undated title opens
    with a short ALL-CAPS token that is that organisation's initials, an
    alias, or a word of its name ("EC Halloween Costume Swap" beside
    "Fieldston EC: Halloween Costume Swap"). An undated title that names an
    organisation the dated one does not is never a twin. Never a cancel
    pair, never a curated row."""
    if kind != 'event' or not isinstance(und, dict) or not isinstance(dated, dict):
        return False
    if row_date(und, kind) or not row_date(dated, kind):
        return False
    tu_raw = without_kid_prefix(row_title(und, kind), kid_names)
    td_raw = without_kid_prefix(row_title(dated, kind), kid_names)
    if not tu_raw or not td_raw:
        return False
    if not _kids_compatible(effective_kid(und, kind, kid_names),
                            effective_kid(dated, kind, kid_names)):
        return False
    cu, cd = row_clock(und), row_clock(dated)
    if cu and cd and cu != cd:
        return False
    tu_raw, td_raw = spelled_alike(tu_raw, td_raw)
    if status_conflict(tu_raw, td_raw):
        return False
    # The same conflict guard are_duplicates applies: two explicit sender
    # domains that differ are two senders, whatever the words say.
    if sender_domains_conflict(und, dated):
        return False
    orgs = _keep_orgs(org_names)
    pu, pd = org_prefix(tu_raw), org_prefix(td_raw)
    drop_token = ''
    if pu and pd:
        if not (_prefix_words(pu) == _prefix_words(pd)
                or _same_org_proven(
                    tu_raw, td_raw, orgs,
                    leading_ok=leading_initials_identity(
                        und, dated, tu_raw, td_raw, orgs))):
            return False
    elif pu and not pd:
        return False
    elif pd and not pu:
        m = _LEADING_CAPS_RE.match(tu_raw)
        if m:
            token = m.group(1)
            synthetic = f'{token}: {m.group(2)}'
            if (_same_org_proven(synthetic, td_raw, orgs)
                    or leading_initials_identity(und, dated, synthetic,
                                                 td_raw, orgs)
                    or token.lower() in _prefix_words(pd)):
                drop_token = token
    rest_u = tu_raw
    if pu and pd:
        rest_u = strip_org_prefix(tu_raw, orgs)
    elif drop_token:
        rest_u = _LEADING_CAPS_RE.match(tu_raw).group(2)
    rest_d = strip_org_prefix(td_raw, orgs) if pd else td_raw
    tok_u = significant_tokens(rest_u, kid_names, orgs)
    tok_d = significant_tokens(rest_d, kid_names, orgs)
    if len(tok_u) < UNDATED_MIN_TOKENS or not (tok_u <= tok_d):
        return False
    kid_firsts = {str(n or '').split()[0].casefold()
                  for n in kid_names or () if str(n or '').strip()}
    return _dated_extras_are_only_place(dated, td_raw, tok_d - tok_u, kid_firsts)


def is_carried_row(row) -> bool:
    """A row carry-forward brought back from the store, not one the writer
    wrote this morning."""
    return bool(isinstance(row, dict) and (
        row.get('_carried') or row.get('_carried_id') or row.get('_from_store')))


def carried_rewrite_pairs(rows: List[dict], kind: str,
                          kid_names: Iterable[str] = (),
                          org_names: Iterable[str] = ()):
    """``[(carried, fresh), ...]``: yesterday's row carry-forward brought
    back, and the row the writer wrote this morning from the SAME source
    email about the same day. "RE@Fourth U: K-5 class" (carried) beside
    "Fourth Universalist: K-5 RE class" (rewritten), Marciniak Oct 4; the
    Ethical Culture Photo Day carried beside the fresh "ECFS: ..." row
    (Vlasto Oct 27). The store repeat.

    One email can mint several same-day rows for one kid (a form, a payment,
    a trip slip), so the source id is not enough on its own: the titles as
    written must also share at least half their words, with no swapped fact
    noun, and each row may pair with only one other. Curated rows never."""
    items = [r for r in (rows or []) if isinstance(r, dict)]
    fresh_rows = [r for r in items if not is_carried_row(r) and not is_curated(r)]
    carried_rows = [r for r in items if is_carried_row(r) and not is_curated(r)]
    matches = {}
    for x in carried_rows:
        sx = source_id(x)
        if not sx:
            continue
        for w in fresh_rows:
            if source_id(w) != sx:
                continue
            dx, dw = row_date(x, kind), row_date(w, kind)
            if not dx or dx != dw:
                continue
            if not _kids_compatible(effective_kid(x, kind, kid_names),
                                    effective_kid(w, kind, kid_names)):
                continue
            cx, cw = row_clock(x), row_clock(w)
            if cx and cw and cx != cw:
                continue
            tx, tw = row_title(x, kind), row_title(w, kind)
            if not tx or not tw or status_conflict(tx, tw):
                continue
            # The same bar every other fold meets: one source email can mint
            # several same-day rows ("Spirit Week: Pajama Day" and "Spirit
            # Week: Crazy Hair Day"; "Book Fair opens" and "Book Fair family
            # night 6pm"), and a looser word-overlap test folded the carried
            # one away. No swapped content word, the same clock or none.
            if not are_duplicates(x, w, kind, kid_names, org_names):
                continue
            matches.setdefault(id(x), []).append(w)
    pairs, taken = [], set()
    claims = {}
    for x in carried_rows:
        found = matches.get(id(x)) or []
        if len(found) == 1:
            claims.setdefault(id(found[0]), []).append(x)
    for x in carried_rows:
        found = matches.get(id(x)) or []
        if len(found) != 1:
            continue
        w = found[0]
        if len(claims.get(id(w), [])) != 1 or id(w) in taken:
            continue
        taken.add(id(w))
        pairs.append((x, w))
    return pairs


def event_is_its_own_todo(event, action, kid_names: Iterable[str] = (),
                          org_names: Iterable[str] = ()) -> bool:
    """An EVENT and a TO-DO that are the same fact: same day, same kid or
    one blank, the to-do opens with a be-there verb (pick up, bring,
    attend, drop off, wear...), and nearly every meaningful word matches.
    "Band glove pick-up at Spirit Shack" + "Pick up band gloves at the
    Spirit Shack after practice" is one row. "ASVAB career assessment" +
    "Sign up for the ASVAB" is two: signing up is not attending."""
    if not isinstance(event, dict) or not isinstance(action, dict):
        return False
    te, ta_ = row_title(event, 'event'), row_title(action, 'action')
    if not te or not ta_:
        return False
    if leading_verb(ta_) not in DOING_VERBS:
        return False
    de, da = row_date(event, 'event'), row_date(action, 'action')
    if not de or not da or de != da:
        return False
    if not _kids_compatible(effective_kid(event, 'event', kid_names),
                            effective_kid(action, 'action', kid_names)):
        return False
    if status_conflict(te, ta_) or orgs_conflict_for_rows(event, action, te, ta_, org_names):
        return False
    ce, ca = row_clock(event), row_clock(action)
    if ce and ca and ce != ca:
        return False
    orgs = list(org_names or ())
    se = significant_tokens(te, kid_names, orgs)
    sa = significant_tokens(ta_, kid_names, orgs)
    if min(len(se), len(sa)) < CROSS_KIND_MIN_TOKENS:
        return False
    return token_overlap(se, sa) >= CROSS_KIND_OVERLAP


def fold_events_into_todos(events: List[dict], actions: List[dict],
                           kid_names: Iterable[str] = (),
                           org_names: Iterable[str] = ()):
    """Return (events_kept, folded) where folded is a list of
    (event, action) pairs: the event was that to-do's own row and the
    to-do survives. A curated event is never folded. The to-do gains the
    event's clock time and place when it has none (the caller merges)."""
    kept: List[dict] = []
    folded: List[Tuple[dict, dict]] = []
    kid_names = list(kid_names or ())
    org_names = _keep_orgs(org_names)
    for ev in events or []:
        if not isinstance(ev, dict) or is_curated(ev):
            kept.append(ev)
            continue
        twin = None
        for act in actions or []:
            if isinstance(act, dict) and event_is_its_own_todo(
                    ev, act, kid_names, org_names):
                twin = act
                break
        if twin is None:
            kept.append(ev)
        else:
            folded.append((ev, twin))
    return kept, folded


# A bought-ticket line and the same tickets called "general admission", with
# the name on the guest list, are one confirmation. These words are how the
# second email says it, not a second purchase. "general" and "admission"
# stay on the kept row; they are removed only so the two wordings can match.
_CONFIRM_ELABORATION = frozenset({
    'purchas', 'purchase', 'bought', 'buy', 'admission', 'general',
    'confirm', 'receipt', 'order',
})
# Safe to drop when the other wording already says the fact. "general" and
# "admission" are not in here: those are the detail the kept row must keep.
_LOW_VALUE_WORDS = frozenset({
    'purchas', 'purchase', 'bought', 'buy', 'confirm', 'receipt', 'order',
})
_COUNT_WORD = {
    'one': '1', 'two': '2', 'three': '3', 'four': '4', 'five': '5',
    'six': '6', 'seven': '7', 'eight': '8', 'nine': '9', 'ten': '10',
}
_COUNT_RE = re.compile(
    r'\b(one|two|three|four|five|six|seven|eight|nine|ten|\d+)\s+'
    r'(children|child|adults|adult|kids|kid|tickets|ticket|guests|guest)\b',
    re.I)
_CHILD_AUDIENCE = frozenset({'child', 'children', 'kid', 'kids'})
_ADULT_AUDIENCE = frozenset({'adult', 'adults'})
_NEGATION_RE = re.compile(
    r"\b(?:not|no|never|cannot|cant)\b|\b[a-z]+n['’]t\b", re.I)
# The last "at" / "@" only. "in" would treat "guest list" as a place.
_PLACE_TAIL_RE = re.compile(r'(?:@|\bat\b)\s+([^.;\n]+)', re.I)
_SCHOOL_PHRASE_RE = re.compile(
    r"\b([A-Za-z][\w'’.\-]*(?:\s+[A-Za-z][\w'’.\-]*){0,5}\s+schools?)\b",
    re.I)
_LEVEL_WORDS = frozenset({
    'elementary', 'middle', 'high', 'preschool', 'primary', 'upper', 'lower',
})
_SCHOOL_GENERIC = frozenset({
    'school', 'schools', 'elementary', 'middle', 'high', 'preschool',
    'primary', 'public', 'district', 'academy', 'upper', 'lower', 'day',
})


# The #652 twin only. "Purchased" and "general admission" are the two
# ways the same receipt is worded. "Order" and "confirm" are not in here:
# those are two different things to do.
_TWIN_WORDING = frozenset({
    'purchased', 'purchase', 'purchases', 'bought', 'buy', 'buying',
    'general', 'admission', 'admissions',
})


def _ordered_words(text) -> tuple:
    """Words and numbers in the order they are written, including inside
    () and []. Nothing is dropped and nothing is sorted."""
    found = []
    for word in _WORD_RE.findall((text or '').casefold()):
        word = word.split("'")[0].split('’')[0]
        if word:
            found.append(word)
    return tuple(found)


def _ticket_spine(words) -> bool:
    if words & {'ticket', 'tickets'}:
        return True
    return bool(words & {'guest', 'guests'}) and bool(words & {'list', 'lists'})


def _strip_place_tail(text):
    """The text with its last "at …" venue removed, and that venue's
    normalized spelling. Words after the venue stay."""
    raw = text or ''
    places = list(_PLACE_TAIL_RE.finditer(raw))
    if not places:
        return raw, ''
    tail = places[-1]
    body = (raw[:tail.start()] + ' ' + raw[tail.end():]).strip()
    return body, _harmless_key(tail.group(1))


def _confirmation_view(text, _kid_names=(), _org_names=()):
    """The #652 ticket purchase, or None when ``text`` is not one.

    The words stay in order. Only "purchased" / "general admission" are
    set aside, and a venue is set aside so the richer wording can name
    the building. Two venues match only when their spelling matches.
    "Order tickets" and "confirm tickets" are not this purchase."""
    raw = text or ''
    if not _ticket_spine(set(_ordered_words(raw))):
        return None
    pairs, uncertain = _parse_purchases(raw)
    body, place = _strip_place_tail(raw)
    words = tuple(word for word in _ordered_words(body)
                  if word not in _TWIN_WORDING)
    if len(words) < 3:
        return None
    # "can't" is split down to "can" when the words are read, so the
    # negation has to be kept on its own. A yes and a no are not one fact.
    return words, pairs, place, uncertain, _is_negated(raw)


def _is_negated(text) -> bool:
    """True when the line says not, no, never, or a contraction like
    can't, won't, don't, or isn't."""
    return bool(_NEGATION_RE.search(text or ''))


def _views_match(left, right) -> bool:
    if not left or not right:
        return False
    words_a, pairs_a, place_a, uncertain_a, neg_a = left
    words_b, pairs_b, place_b, uncertain_b, neg_b = right
    if uncertain_a or uncertain_b:
        return False
    if neg_a != neg_b:
        return False
    # Order matters. Lunch-then-drinks is not drinks-then-lunch.
    if words_a != words_b:
        return False
    # The count stays tied to who it is for. A line that states "two" and
    # a line that states no number are not the same purchase, just as two
    # child plus one adult is not one child plus two adult.
    if pairs_a != pairs_b:
        return False
    if place_a and place_b and place_a != place_b:
        return False
    return True


def _harmless_key(text) -> str:
    """Case, whitespace, and the spaces beside punctuation. Every word,
    number, and bracket stays, so this is the only general sentence rule."""
    folded = (text or '').casefold().replace('’', "'").replace('‘', "'")
    folded = ' '.join(folded.split())
    return re.sub(r'\s*([^\w\s])\s*', r'\1', folded)


def _same_written_sentence(left, right) -> bool:
    key_a, key_b = _harmless_key(left), _harmless_key(right)
    return bool(key_a) and key_a == key_b


def _spine_spans(text):
    """Every sentence, and every pair of neighbours. Confirmation matching
    decides which of these actually say the same fact."""
    try:
        from description_hygiene import split_sentences
        sentences = split_sentences(text or '')
    except Exception:  # noqa: BLE001
        sentences = []
    if not sentences:
        blob = ' '.join(str(text or '').split())
        sentences = [blob] if blob else []
    spans = [(i, i) for i in range(len(sentences))]
    spans += [(i, i + 1) for i in range(len(sentences) - 1)]
    return sentences, spans


def _span_text(sentences, span) -> str:
    return ' '.join(sentences[span[0]:span[1] + 1])


def _best_confirmation(text, kid_names=(), org_names=()):
    sentences, spans = _spine_spans(text)
    best = None
    for span in spans:
        chunk = _span_text(sentences, span)
        view = _confirmation_view(chunk, kid_names, org_names)
        if not view:
            continue
        score = (len(significant_tokens(chunk, kid_names, org_names)), len(chunk))
        if best is None or score > best[0]:
            best = (score, view)
    return best[1] if best else None


def _confirmation_same(text_a, text_b, kid_names=(), org_names=()) -> bool:
    return _views_match(
        _confirmation_view(text_a, kid_names, org_names),
        _confirmation_view(text_b, kid_names, org_names))


_NOT_A_SCHOOL = frozenset({
    'published', 'publish', 'calendar', 'official', 'source',
})


def _phrases_in_text(text, org_names) -> List[str]:
    """School names written in one field. A district ("public schools"),
    the bare words "no school", and the calendar boilerplate are not a
    school. Fields are read apart so a title's "no school" cannot swallow
    the next field."""
    blob = text or ''
    found = []
    seen = set()

    def add(phrase):
        phrase = ' '.join(str(phrase or '').split())
        key = phrase.casefold()
        if not phrase or key in seen:
            return
        if re.search(r'\b(?:public\s+schools?|school\s+district)\b', phrase, re.I):
            return
        distinctive = (significant_tokens(phrase) - _SCHOOL_GENERIC
                       - _CLOSURE_WORDS - _NOT_A_SCHOOL)
        if not distinctive:
            return
        seen.add(key)
        found.append(phrase)

    for org in org_names or ():
        name = ' '.join(str(org or '').split())
        if len(name) < 4:
            continue
        if re.search(r'(?<![A-Za-z0-9])' + re.escape(name) + r'(?![A-Za-z0-9])',
                     blob, re.I):
            add(name)
    for match in _SCHOOL_PHRASE_RE.finditer(blob):
        add(match.group(1))
    return found


def _specific_school_phrases(row, org_names) -> List[str]:
    if isinstance(row, str):
        return _phrases_in_text(row, org_names)
    found, seen = [], set()
    for key in ('title', 'task', 'description', 'location'):
        for phrase in _phrases_in_text(str((row or {}).get(key) or ''), org_names):
            key_fold = phrase.casefold()
            if key_fold in seen:
                continue
            seen.add(key_fold)
            found.append(phrase)
    return found


def _school_identity(phrases) -> frozenset:
    """Distinctive school words, including the level (elementary / high).
    The level is what keeps Lincoln Elementary from folding into Lincoln
    High. "school" itself is not a name."""
    drop = _CLOSURE_WORDS | frozenset({
        'school', 'schools', 'public', 'district', 'academy'})
    out = set()
    for phrase in phrases or ():
        out |= set(significant_tokens(phrase) - drop)
    return frozenset(out)


def _schools_same(left, right) -> bool:
    """The same school. A level on one side only is a different school:
    "North School" is not "North High School"."""
    a, b = _school_identity(left), _school_identity(right)
    if not a or not b or not (a <= b or b <= a):
        return False
    if (_LEVEL_WORDS & a) != (_LEVEL_WORDS & b):
        return False
    return True


def _school_level_split(title_a, title_b) -> bool:
    """True when the only new word is a school level. "North School" and
    "North High School" are two schools."""
    words_a = set(_ordered_words(title_a))
    words_b = set(_ordered_words(title_b))
    extra = words_a ^ words_b
    if not extra or not extra <= _LEVEL_WORDS:
        return False
    return bool({'school', 'schools'} & (words_a | words_b))


def _closure_reason(title, phrases, kid_names, org_names) -> frozenset:
    drop = set(_CLOSURE_WORDS) | set(_SCHOOL_GENERIC)
    for phrase in phrases or ():
        drop |= set(significant_tokens(phrase, kid_names, org_names))
    return significant_tokens(title or '', kid_names, org_names) - drop


def _closure_same_fact(ra, rb, kind, kid_names, org_names) -> bool:
    """The same school's day off, said twice. The school may be named only
    in the detail. A different school, a different reason, or a half day
    beside a full day stays two rows."""
    day_a, day_b = row_date(ra, kind), row_date(rb, kind)
    if not day_a or day_a != day_b:
        return False
    # A one-day note beside a multi-day break is not the same row: the note
    # often carries that day's hours, and the break already has its own row.
    if (_span_end(ra) or day_a) != (_span_end(rb) or day_b):
        return False
    try:
        from schedule_change_lead import is_closure
    except Exception:  # noqa: BLE001
        return False
    if not is_closure(ra) or not is_closure(rb):
        return False
    title_a, title_b = row_title(ra, kind), row_title(rb, kind)
    if bool(_HALF_DAY_RE.search(title_a)) != bool(_HALF_DAY_RE.search(title_b)):
        return False
    schools_a = _specific_school_phrases(ra, org_names)
    schools_b = _specific_school_phrases(rb, org_names)
    if not _schools_same(schools_a, schools_b):
        return False
    reason_a = _closure_reason(title_a, schools_a, kid_names, org_names)
    reason_b = _closure_reason(title_b, schools_b, kid_names, org_names)
    if not reason_a and not reason_b:
        return True
    if reason_a and reason_b and (reason_a <= reason_b or reason_b <= reason_a):
        return True
    return False


# A purchase clause ends at punctuation or at "and" / "or", so "two child
# tickets and one adult ticket" stays two pairs. Words between the count
# and "ticket" ("general admission", "VIP", "reserved", "lawn") are just
# modifiers. "guest list" is not a ticket noun.
_PURCHASE_SPLIT_RE = re.compile(r'\b(?:and|or)\b|[.;!?]+', re.I)
_PURCHASE_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['’]s)?")
_YEAR_WORD_RE = re.compile(r'(?:19|20)\d\d')


def _norm_count(raw):
    raw = (raw or '').lower()
    if not raw:
        return None
    if raw.isdigit():
        return raw.lstrip('0') or '0'
    return _COUNT_WORD.get(raw, raw)


def _norm_audience(raw):
    word = re.sub(r"['’]s$", '', (raw or '').lower())
    if word in _CHILD_AUDIENCE:
        return 'child'
    if word in _ADULT_AUDIENCE:
        return 'adult'
    return None


def _word_base(word):
    return re.sub(r"['’]s$", '', (word or '').lower())


def _is_count_word(word):
    base = _word_base(word)
    if not base or _YEAR_WORD_RE.fullmatch(base):
        return False
    return base in _COUNT_WORD or base.isdigit()


def _is_audience_word(word):
    base = _word_base(word)
    return base in _CHILD_AUDIENCE or base in _ADULT_AUDIENCE


def _is_ticket_word(word):
    return _word_base(word) in ('ticket', 'tickets')


def _is_admission_word(word):
    return _word_base(word) in ('admission', 'admissions')


def _is_guest_noun(words, index):
    if _word_base(words[index]) not in ('guest', 'guests'):
        return False
    if index + 1 < len(words) and _word_base(words[index + 1]) in (
            'list', 'lists'):
        return False
    return True


def _purchase_noun_indexes(words):
    """Where the tickets are named. "ticket" wins over "admission", and
    "guest list" is not a purchase."""
    tickets = [i for i, word in enumerate(words) if _is_ticket_word(word)]
    if tickets:
        return tickets
    admissions = [i for i, word in enumerate(words)
                  if _is_admission_word(word)]
    if admissions:
        return admissions
    return [i for i, _word in enumerate(words) if _is_guest_noun(words, i)]


def _count_value(word):
    """A number, or the same number written "x2" / "2x"."""
    base = _word_base(word)
    match = (re.fullmatch(r'[x×](\d+)', base)
             or re.fullmatch(r'(\d+)[x×]', base))
    if match:
        return _norm_count(match.group(1))
    if _is_count_word(word):
        return _norm_count(base)
    return None


def _collect_purchase_facts(words):
    """Counts and child/adult words in one side of a ticket word.
    "for", "x", and other words in between are not part of the pair."""
    counts, audiences = [], []
    for word in words:
        if _word_base(word) in ('for', 'x', '×'):
            continue
        count = _count_value(word)
        if count:
            counts.append(count)
        elif _is_audience_word(word):
            audiences.append(_norm_audience(word))
    return counts, audiences


def _parse_purchases(text):
    """(pairs, uncertain). Each pair is (count or None, audience or None).

    The count and the child/adult word may sit on either side of the
    ticket word: "two VIP tickets", "tickets for two children",
    "tickets: 2 adults", "adult tickets x2". Anything else in between is
    a modifier. Two different counts, or both child and adult, on one
    ticket word is uncertain: the rows stay two rather than guessing."""
    pairs = []
    uncertain = False
    any_noun = False
    dangling = False
    for segment in _PURCHASE_SPLIT_RE.split(text or ''):
        words = _PURCHASE_WORD_RE.findall(segment)
        if not words:
            continue
        nouns = _purchase_noun_indexes(words)
        if not nouns:
            if any((_is_count_word(word) and _word_base(word) in _COUNT_WORD)
                   or _is_audience_word(word) for word in words):
                dangling = True
            continue
        any_noun = True
        previous = -1
        for nth, index in enumerate(nouns):
            window = words[previous + 1:index]
            previous = index
            later = (words[index + 1:nouns[nth + 1]]
                     if nth + 1 < len(nouns) else words[index + 1:])
            before_counts, before_audiences = _collect_purchase_facts(window)
            after_counts, after_audiences = _collect_purchase_facts(later)
            counts = before_counts + after_counts
            audiences = before_audiences + after_audiences
            if len(set(counts)) > 1 or len(set(audiences)) > 1:
                uncertain = True
                continue
            count = counts[0] if counts else None
            audience = audiences[0] if audiences else None
            if count or audience:
                pairs.append((count, audience))
    if dangling and any_noun:
        uncertain = True
    return frozenset(pairs), uncertain


def _purchase_pairs(text):
    """(count, audience) pairs actually written. Either side may be missing:
    "two tickets" is ('2', None), "two general admission tickets" is the
    same shape, "child tickets" is (None, 'child')."""
    pairs, _uncertain = _parse_purchases(text)
    return pairs


def _count_and_audience(text):
    """Purchase pairs read off a whole row, not one line.

    "Two child tickets and one adult ticket" is not "one child ticket and
    two adult tickets": the numbers stay tied to who they are for. Child
    versus adult still disagrees when neither line gives a number. Words
    in front of "ticket" do not hide the number. A shared guest-list
    sentence does not erase that."""
    return _purchase_pairs(text)


def _row_plain_text(row, kind) -> str:
    parts = [row_title(row, kind)]
    for key in ('title', 'task', 'description', 'location'):
        parts.append(str((row or {}).get(key) or ''))
    return ' '.join(parts)


def _row_places(row, kid_names, org_names):
    """Places named on the row: the location field, and the last "at" tail
    in the title or detail. Empty when the row names none. Spelling is
    compared exactly, so "North School" is not "North High School"."""
    del kid_names, org_names
    places = []

    def add(text):
        key = _harmless_key(text)
        if key and key not in places:
            places.append(key)

    location = ' '.join(str((row or {}).get('location') or '').split())
    if location:
        add(location)
    for key in ('title', 'task', 'description'):
        text = str((row or {}).get(key) or '')
        tails = list(_PLACE_TAIL_RE.finditer(text))
        if tails:
            add(tails[-1].group(1))
    return places


def _places_conflict(left, right) -> bool:
    """True when both rows name a place and none of those places are the
    same spelling. One side with no place is not a conflict."""
    if not left or not right:
        return False
    return not any(a == b for a in left for b in right)


def _confirmation_facts_conflict(ra, rb, kind, kid_names, org_names) -> bool:
    """The whole rows disagree, so no single shared sentence may fold them.

    A count or a child/adult word one row has and the other lacks, or a
    different number, keeps both rows. So does a purchase we cannot read
    cleanly."""
    text_a = _row_plain_text(ra, kind)
    text_b = _row_plain_text(rb, kind)
    pairs_a, uncertain_a = _parse_purchases(text_a)
    pairs_b, uncertain_b = _parse_purchases(text_b)
    if uncertain_a or uncertain_b:
        return True
    if pairs_a != pairs_b:
        return True
    return _places_conflict(
        _row_places(ra, kid_names, org_names),
        _row_places(rb, kid_names, org_names))


def _event_name_drop():
    words = (set(_CONFIRM_ELABORATION) | set(_COUNT_WORD)
             | set(_CHILD_AUDIENCE) | set(_ADULT_AUDIENCE)
             | {'ticket', 'tickets', 'guest', 'guests', 'list', 'lists',
                'name', 'will', 'admission', 'admissions', 'general'})
    out = set()
    for word in words:
        out.add(word)
        out.add(_stem(word))
    return frozenset(out)


_EVENT_NAME_DROP = _event_name_drop()


def _event_name_tokens(text, kid_names, org_names):
    """Words that name the event, with the confirmation and the place
    set aside. Empty when the line is only the purchase."""
    raw = text or ''
    tails = list(_PLACE_TAIL_RE.finditer(raw))
    if tails:
        raw = raw[:tails[-1].start()]
    return significant_tokens(raw, kid_names, org_names) - _EVENT_NAME_DROP


def _events_are_linked(ra, rb, kind, kid_names, org_names) -> bool:
    """The rows name one event. The same title, or one row actually
    mentioning the other's event. A shared guest-list line and the same
    building are not that link. When neither title names an event, the
    lines are two wordings of the purchase itself."""
    name_a = _event_name_tokens(row_title(ra, kind), kid_names, org_names)
    name_b = _event_name_tokens(row_title(rb, kind), kid_names, org_names)
    if not name_a and not name_b:
        return True
    text_a = significant_tokens(
        _row_plain_text(ra, kind), kid_names, org_names)
    text_b = significant_tokens(
        _row_plain_text(rb, kind), kid_names, org_names)
    if name_a and name_b and (name_a <= name_b or name_b <= name_a):
        return True
    if name_a and name_a <= text_b:
        return True
    if name_b and name_b <= text_a:
        return True
    return False


def _rows_share_confirmation(ra, rb, kind, kid_names, org_names) -> bool:
    """A title and its detail are read apart, so a short title does not
    dilute the confirmation written under it. Counts stay tied to who
    they are for, and a shared guest-list line is not proof the events
    are the same one. Same title, or one row naming the other's event,
    is that proof. When in doubt the rows stay two."""
    if _confirmation_facts_conflict(ra, rb, kind, kid_names, org_names):
        return False
    if not _events_are_linked(ra, rb, kind, kid_names, org_names):
        return False

    def views(row):
        found = []
        seen = set()
        chunks = [row_title(row, kind)]
        for key in ('title', 'task', 'description', 'location'):
            chunks.append(str((row or {}).get(key) or ''))
        for value in chunks:
            value = ' '.join(value.split())
            if not value or value in seen:
                continue
            seen.add(value)
            view = _best_confirmation(value, kid_names, org_names)
            if view:
                found.append(view)
        return found

    return any(_views_match(left, right)
               for left in views(ra) for right in views(rb))


def detail_same_fact(ra, rb, kind: str = 'event', kid_names=(),
                     org_names=()) -> bool:
    """True when the detail lines state one fact the titles did not.

    Two paths, both fail-open to False. A confirmation (tickets, or a name
    on a guest list) may be undated. A school day off must be the same day
    and the same school. A different count, audience, place, kid, clock, or
    day is two facts. Nothing here is remembered or shared across families."""
    try:
        if not (isinstance(ra, dict) and isinstance(rb, dict)):
            return False
        if not _kids_compatible(effective_kid(ra, kind, kid_names),
                                effective_kid(rb, kind, kid_names)):
            return False
        day_a, day_b = row_date(ra, kind), row_date(rb, kind)
        if day_a and day_b and day_a != day_b:
            return False
        clock_a, clock_b = row_clock(ra), row_clock(rb)
        if (clock_a and clock_b and clock_a != clock_b
                and not clocks_are_minutes_apart(clock_a, clock_b)):
            return False
        if status_conflict(row_title(ra, kind), row_title(rb, kind)):
            return False
        if _rows_share_confirmation(ra, rb, kind, kid_names, org_names):
            return True
        return _closure_same_fact(ra, rb, kind, kid_names, org_names)
    except Exception:  # noqa: BLE001
        return False


def collapse_repeated_facts(text):
    """One fact written twice inside a single detail becomes once.

    Two sentences fold only when they are the same after harmless
    normalization (case, whitespace, spaces beside punctuation). The
    ticket purchase is the one exception, and it has its own rule. The
    richer wording stays (more meaningful words, then the longer one; a
    tie keeps the earlier). Returns the input unchanged when nothing is
    dropped."""
    if not isinstance(text, str) or not text:
        return text
    try:
        parts = text.split(' · ')
        collapsed = [_collapse_sentence_spans(part) for part in parts]
        if collapsed == parts:
            return text
        return ' · '.join(collapsed)
    except Exception:  # noqa: BLE001
        return text


def _collapse_sentence_spans(part):
    sentences, spans = _spine_spans(part)
    if len(sentences) < 2:
        return part
    drop = set()

    def richness(span):
        chunk = _span_text(sentences, span)
        return (len(significant_tokens(chunk)), len(chunk))

    changed = True
    while changed:
        changed = False
        choice = None
        for i, left in enumerate(spans):
            if any(k in drop for k in range(left[0], left[1] + 1)):
                continue
            for right in spans[i + 1:]:
                if any(k in drop for k in range(right[0], right[1] + 1)):
                    continue
                if not (left[1] < right[0] or right[1] < left[0]):
                    continue
                left_text = _span_text(sentences, left)
                right_text = _span_text(sentences, right)
                # A "not" on one side is a different fact, even when the
                # rest of the sentence matches.
                if _is_negated(left_text) != _is_negated(right_text):
                    continue
                # Same sentence, or the one ticket-purchase wording.
                # Nothing else is allowed to swallow a different sentence.
                if not (_same_written_sentence(left_text, right_text)
                        or _confirmation_same(left_text, right_text)):
                    continue
                rank_left, rank_right = richness(left), richness(right)
                if rank_left == rank_right:
                    loser = left if left[0] > right[0] else right
                else:
                    loser = left if rank_left < rank_right else right
                gap = abs(rank_left[0] - rank_right[0])
                if choice is None or gap > choice[0]:
                    choice = (gap, loser)
        if choice:
            for k in range(choice[1][0], choice[1][1] + 1):
                drop.add(k)
            changed = True
    if not drop:
        return part
    return ' '.join(sentence for i, sentence in enumerate(sentences)
                    if i not in drop)


def _echoed_by_title(span_text, title) -> bool:
    """The span restates the title, and the title already has its words.
    A richer span (general admission, the venue) is not an echo."""
    if not _confirmation_same(span_text, title):
        return False
    span_tokens = significant_tokens(span_text) - _LOW_VALUE_WORDS
    title_tokens = significant_tokens(title)
    if not span_tokens <= title_tokens:
        return False
    places = list(_PLACE_TAIL_RE.finditer(span_text or ''))
    place = (significant_tokens(places[-1].group(1)) if places else frozenset())
    return not place or place <= title_tokens


def _drop_title_restatement(text, title):
    if not text or not title:
        return text
    sentences, spans = _spine_spans(text)
    if len(sentences) < 1:
        return text
    drop = set()
    for span in spans:
        if any(i in drop for i in range(span[0], span[1] + 1)):
            continue
        if _echoed_by_title(_span_text(sentences, span), title):
            drop.update(range(span[0], span[1] + 1))
    if not drop:
        return text
    return ' '.join(sentence for i, sentence in enumerate(sentences)
                    if i not in drop)


def _title_carries_fact(title) -> bool:
    """Only a confirmation title is copied onto the kept row. A closure
    title restates the day off and would print under the row a second time."""
    return bool(_best_confirmation(title))


def keep_folded_wording(survivor, twin, kind: str = 'event') -> None:
    """The kept row keeps what only the folded row's title said.

    A short title can win because it came from the email. "General
    admission" and the venue still have to be on the row the parent reads.
    Writes the description only when a sentence was added or dropped, so an
    ordinary fold keeps the exact text it already had."""
    try:
        if not (isinstance(survivor, dict) and isinstance(twin, dict)):
            return
        old = str(survivor.get('description') or '')
        stripped = old.strip()
        twin_title = row_title(twin, kind).strip()
        have = significant_tokens(' '.join(
            str(survivor.get(key) or '')
            for key in ('title', 'task', 'description', 'location')))
        incoming = significant_tokens(twin_title) if twin_title else frozenset()
        text = stripped
        if incoming and not incoming <= have and _title_carries_fact(twin_title):
            text = (stripped + ' ' + twin_title).strip() if stripped else twin_title
        collapsed = collapse_repeated_facts(text) if text else text
        trimmed = _drop_title_restatement(
            collapsed, row_title(survivor, kind))
        if trimmed == stripped:
            return
        survivor['description'] = trimmed
    except Exception:  # noqa: BLE001
        return


def _specificity(row, kind: str, kid_names, org_names) -> Tuple[int, int]:
    title = row_title(row, kind)
    return (len(significant_tokens(title, kid_names, org_names)), len(title))


def _group_conflict(a, b, kind, org_names=()) -> bool:
    """A row may join a fold group only if it disagrees with no member:
    two organisations, two clocks, or two days. Otherwise a bare
    "Practice" would chain "Soccer: practice" at 4 and "Hockey: practice"
    at 6 into one row."""
    if orgs_conflict_for_rows(a, b, row_title(a, kind), row_title(b, kind),
                              org_names):
        return True
    ca, cb = row_clock(a), row_clock(b)
    if ca and cb and ca != cb and not clocks_are_minutes_apart(ca, cb):
        return True
    da, db_ = row_date(a, kind), row_date(b, kind)
    return bool(da and db_ and da != db_)


def fold_duplicates(rows: List[dict], kind: str,
                    kid_names: Iterable[str] = (),
                    org_names: Iterable[str] = ()):
    """Return (kept, folded) where folded is a list of (twin, survivor).

    Survivor = the more specific title (more significant tokens, then the
    longer string). A curated row is never the twin. The last copy is
    never dropped by construction: every fold leaves its survivor in
    ``kept``.
    """
    kept: List[dict] = []
    folded: List[Tuple[dict, dict]] = []
    # Every row already folded into kept[i], so a third wording that
    # matches the twin but not the survivor still finds the group
    # (Marisa's OT call: "with Julia Schiavone" / "OT-Kids: meeting" /
    # "OT-Kids: call" — the middle one matches only the third).
    members: List[List[dict]] = []
    kid_names = list(kid_names or ())
    org_names = _keep_orgs(org_names)
    for row in rows or []:
        if not isinstance(row, dict):
            kept.append(row)
            members.append([])
            continue
        matched = None
        for i, k in enumerate(kept):
            if not isinstance(k, dict):
                continue
            group = [k] + members[i]
            if any(are_duplicates(m, row, kind, kid_names, org_names)
                   or detail_same_fact(m, row, kind, kid_names, org_names)
                   for m in group) and not any(
                       _group_conflict(m, row, kind, org_names) for m in group):
                matched = i
                break
        if matched is None:
            kept.append(row)
            members.append([])
            continue
        other = kept[matched]
        # Choose the survivor. Curated beats everything; then specificity.
        if is_curated(row) and not is_curated(other):
            survivor, twin = row, other
        elif is_curated(other) and not is_curated(row):
            survivor, twin = other, row
        else:
            if _specificity(row, kind, kid_names, org_names) > \
                    _specificity(other, kind, kid_names, org_names):
                survivor, twin = row, other
            else:
                survivor, twin = other, row
        kept[matched] = survivor
        members[matched].append(twin)
        folded.append((twin, survivor))
    return kept, folded


# ---------------------------------------------------------------------------
# FIX 4 — possessive strip must not leave a dangling pronoun
# ---------------------------------------------------------------------------

def possessive_strip_dangles(title: str, name: str) -> bool:
    """True when removing ``Name's`` from ``title`` would leave a pronoun
    (his / her / their ...) with nothing to refer to. The caller keeps the
    name in that case."""
    t = title or ''
    n = (name or '').strip()
    if not t or not n:
        return False
    pat = re.compile(r'\b' + re.escape(n) + r"['’]s\s+", re.IGNORECASE)
    m = pat.search(t)
    if not m:
        return False
    remainder = pat.sub('', t, count=1)
    words = [w.strip("\"'“”‘’(),.;:!?").lower()
             for w in remainder.split()]
    return any(w in DANGLING_PRONOUNS for w in words)


# ---------------------------------------------------------------------------
# FIX 5 — school name twice + AM/PM case
# ---------------------------------------------------------------------------

def _norm(s: str) -> str:
    return re.sub(r'[^a-z0-9]+', ' ', (s or '').lower()).strip()


_DOUBLE_PREFIX_RE = re.compile(
    r'^\s*(?P<a>[^:\n]{2,80}?)\s*:\s*(?P<b>[^:\n]{2,80}?)\s*:\s*(?P<rest>\S.*)$',
    re.S)


def collapse_double_org_prefix(title: str) -> str:
    """``Org: Org: rest`` -> ``Org: rest``; ``Org: ORG-initialism: rest``
    (or the reverse) -> ``Org: rest``. Anything else is returned as is.
    The longer of the two names survives."""
    t = title or ''
    m = _DOUBLE_PREFIX_RE.match(t)
    if not m:
        return t
    a, b, rest = m.group('a').strip(), m.group('b').strip(), m.group('rest')
    if not a or not b:
        return t
    na, nb = _norm(a), _norm(b)
    same = (na == nb)
    b_is_acr = nb.replace(' ', '') in initialisms(a)
    a_is_acr = na.replace(' ', '') in initialisms(b)
    if not (same or b_is_acr or a_is_acr):
        return t
    keep = a if len(a) >= len(b) else b
    return f"{keep}: {rest.strip()}"


def expand_leading_initialism(title: str, org_names: Iterable[str]) -> str:
    """``ECFS: rest`` -> ``Ethical Culture Fieldston School: rest`` when
    ECFS is the initialism of one of ``org_names``. Lets the org prefixer's
    own no-double-prefix guard see the full name and decline. Only when
    exactly one org matches."""
    t = title or ''
    m = re.match(r'^\s*(?P<acr>[A-Za-z]{2,8})\s*:\s*(?P<rest>\S.*)$', t, re.S)
    if not m:
        return t
    acr = m.group('acr').lower()
    hits = []
    for org in org_names or ():
        org = (org or '').strip()
        if org and acr in initialisms(org) and _norm(org) != acr:
            if org not in hits:
                hits.append(org)
    if len(hits) != 1:
        return t
    return f"{hits[0]}: {m.group('rest').strip()}"


_MERIDIEM_RE = re.compile(r'(?<=\d)(\s?)([AaPp])[Mm]\b')


def fix_meridiem_case(text: str) -> str:
    """``8:30 Am–11:30 Am`` -> ``8:30 am–11:30 am``. Only after a digit, so
    the word "am" in prose ("I am") is untouched."""
    if not text:
        return text
    # House style is lowercase ("· 11:30 am"), so a title-cased "Am"/"Pm"
    # (the shouting-run mangling) goes to lowercase; "AM"/"PM" and "am"/"pm"
    # are left exactly as written.
    def _fix(m):
        tok = m.group(0)[len(m.group(1)):]
        if tok in ('Am', 'Pm'):
            return f"{m.group(1)}{tok.lower()}"
        return m.group(0)
    return _MERIDIEM_RE.sub(_fix, text)


def clean_title(title: str) -> str:
    """FIX 5 in one call: collapse a doubled org prefix, restore AM/PM."""
    return fix_meridiem_case(collapse_double_org_prefix(title or ''))


# ---------------------------------------------------------------------------
# The pass
# ---------------------------------------------------------------------------

# FIX 6 (Becky, parked letter 2026-09-02, read before it sent): two camp
# tipping to-dos, one per kid, each a paragraph of bunk names and dollar
# amounts. The title is the row; a title that runs past a line stops
# being one. Cut at the first clean boundary and let the detail line
# carry the rest. Never mid-word, never an ellipsis, never below
# TITLE_MIN_KEEP, and a title with no clean boundary is left alone.
TITLE_SOFT_LIMIT = 110
TITLE_MIN_KEEP = 28


def shorten_runaway_title(title: str) -> str:
    """A title longer than TITLE_SOFT_LIMIT, cut at its first clean
    boundary: an opening parenthesis, then a sentence end, then a
    semicolon or colon. Returns the title unchanged when no boundary
    leaves a sensible head."""
    text = ' '.join(str(title or '').split())
    if len(text) <= TITLE_SOFT_LIMIT:
        return text
    cuts = []
    paren = text.find(' (')
    if paren > 0:
        cuts.append(paren)
    for m in re.finditer(r'[.;:]\s', text):
        cuts.append(m.start())
    for cut in sorted(c for c in cuts if c >= TITLE_MIN_KEEP):
        head = text[:cut].rstrip(' ,;:.-')
        if TITLE_MIN_KEEP <= len(head) <= TITLE_SOFT_LIMIT:
            return head
    return text


def _possessive_stripped(title: str, kid: str) -> str:
    """The title as the RENDERER will show it once the kid pill carries
    the name: "Tip Millie's camp staff" -> "Tip camp staff"."""
    name = (kid or '').strip()
    if not name or name.lower() in GENERIC_KID_LABELS:
        return _norm(title)
    out = str(title or '')
    for candidate in (name, name.split()[0]):
        pattern = r'\b' + re.escape(candidate) + r"['’]s\s+"
        stripped = re.sub(pattern, '', out, count=1, flags=re.IGNORECASE)
        if stripped != out:
            out = stripped
            break
    return _norm(out)


def titles_needing_kid(rows_by_kind) -> frozenset:
    """Titles the renderer must leave the kid's name in.

    `rows_by_kind` is an iterable of (rows, kind). A row keeps its name
    when another row for a DIFFERENT kid, on the same day, would read
    identically once both names were stripped. Becky 2026-09-02: two
    camp tipping to-dos, Millie's and Oliver's, correctly kept as two
    rows and then rendered as the same sentence twice."""
    groups = {}
    for rows, kind in rows_by_kind:
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            title = row_title(row, kind)
            kid = row_kid(row)
            if not title or not kid or kid.strip().lower() in GENERIC_KID_LABELS:
                continue
            key = (_possessive_stripped(title, kid), row_date(row, kind))
            groups.setdefault(key, []).append((kid.strip().lower(), title))
    out = set()
    for entries in groups.values():
        if len({kid for kid, _t in entries}) > 1:
            for _kid, title in entries:
                out.add(_norm(title))
    return frozenset(out)


class HygieneResult:
    """What one pass decided. ``hidden``: list of (kind, row, reason).
    ``folded``: list of (kind, twin, survivor). ``fixed``: count of title
    repairs made in place. ``actions`` / ``events``: the surviving lists."""

    def __init__(self):
        self.actions: List[dict] = []
        self.events: List[dict] = []
        self.hidden: List[Tuple[str, dict, str]] = []
        self.folded: List[Tuple[str, dict, dict]] = []
        self.fixed: int = 0
        # Normalized titles the RENDERER must not strip the kid's name
        # out of, because two siblings' rows would then read the same.
        self.keep_kid_titles: frozenset = frozenset()

    @property
    def hidden_count(self) -> int:
        return len(self.hidden) + len(self.folded)

    def log_line(self) -> str:
        return (f"[row-hygiene] hidden={len(self.hidden)} "
                f"folded={len(self.folded)} fixed={self.fixed}")


def apply(actions: List[dict], events: List[dict], today_iso: str,
          kid_names: Iterable[str] = (), school_names: Iterable[str] = (),
          org_names: Iterable[str] = (),
          sender_org_of=None) -> HygieneResult:
    """Run fixes 1, 2, 3 and 5 over two row lists. Pure: returns new lists
    and never mutates the input lists (rows are copied before a title
    repair). ``sender_org_of(row) -> str`` names the row's sender org for
    the initialism expansion and token dropping; optional."""
    res = HygieneResult()
    kid_names = [k for k in (kid_names or ()) if k]
    school_names = [s for s in (school_names or ()) if s]
    roster_orgs = org_names if isinstance(org_names, OrgNames) else None
    org_names = [o for o in (org_names or ()) if o]

    def _row_orgs(row) -> List[str]:
        orgs = list(org_names)
        if sender_org_of is not None:
            try:
                o = sender_org_of(row) or ''
            except Exception:
                o = ''
            if o and o not in orgs:
                orgs.append(o)
        return orgs

    def _fix_title(row, kind):
        key = 'task' if kind == 'action' and 'task' in row else 'title'
        old = str(row.get(key) or '')
        if not old:
            return row
        new = shorten_runaway_title(
            expand_leading_initialism(clean_title(old), _row_orgs(row)))
        if new != old and new.strip():
            row = dict(row)
            row[key] = new
            res.fixed += 1
        return row

    def _screen(rows, kind):
        kept = []
        for row in rows or []:
            if not isinstance(row, dict):
                kept.append(row)
                continue
            title = row_title(row, kind)
            if kind == 'action' and is_stale_todo(row, today_iso):
                res.hidden.append((kind, row, REASON_STALE))
                continue
            if title and not is_curated(row) and is_fragment_title(
                    title, kid_names, school_names):
                res.hidden.append((kind, row, REASON_FRAGMENT))
                continue
            kept.append(_fix_title(row, kind))
        # Duplicate fold runs last so a twin that was also stale/fragment
        # is already out and the fold is judged on the rows that render.
        all_orgs = list(org_names)
        if sender_org_of is not None:
            for r in kept:
                if isinstance(r, dict):
                    for o in _row_orgs(r):
                        if o not in all_orgs:
                            all_orgs.append(o)
        kept, folded = fold_duplicates(kept, kind, kid_names, all_orgs)
        for twin, survivor in folded:
            res.folded.append((kind, twin, survivor))
            absorb_twin(survivor, twin, kind, org_names=roster_orgs)
        return kept

    res.actions = _screen(actions, 'action')
    res.events = _screen(events, 'event')
    # An event that is its own to-do (same day, same words, a be-there
    # verb) renders once, as the to-do. The to-do keeps the event's clock
    # time and place when it had none.
    try:
        all_orgs = list(org_names)
        if sender_org_of is not None:
            for r in list(res.events) + list(res.actions):
                if isinstance(r, dict):
                    for o in _row_orgs(r):
                        if o not in all_orgs:
                            all_orgs.append(o)
        ev_kept, cross = fold_events_into_todos(
            res.events, res.actions, kid_names, all_orgs)
        if cross:
            res.events = ev_kept
            for ev, act in cross:
                for key in ('time', 'location'):
                    if not act.get(key) and ev.get(key):
                        act[key] = ev.get(key)
                res.folded.append(('event', ev, act))
    except Exception:  # noqa: BLE001 — never let a fold break a render
        pass
    # Computed on the SURVIVING, already-shortened rows: that is the text
    # the renderer will strip the kid's name out of.
    res.keep_kid_titles = titles_needing_kid(
        ((res.actions, 'action'), (res.events, 'event')))
    return res


# ---------------------------------------------------------------------------
# The same row on more than one date (founder 2026-10-09: "a letter must
# never say the same thing twice"). Exact titles only: no word overlap, no
# guessing. Kill switch WEEKLY_REPEAT_FOLD (unset = ON, 0 = off).
# ---------------------------------------------------------------------------

def weekly_repeat_fold_enabled() -> bool:
    """WEEKLY_REPEAT_FOLD, unset = ON, read at call time. 0 = the old letter
    (every weekly occurrence and every same-title to-do printed on its own
    date). SUNSET: retire the switch after two clean fleet weeks graded off
    delivered Resend HTML; keep the rule."""
    raw = (os.environ.get('WEEKLY_REPEAT_FOLD') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


_WEEKDAY_NAMES = ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday',
                  'Saturday', 'Sunday')
_MONTH_ABBR = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug',
               'Sep', 'Oct', 'Nov', 'Dec')


def _short_day(day) -> str:
    return f'{_MONTH_ABBR[day.month - 1]} {day.day}'


def _join_days(days) -> str:
    labels = [_short_day(d) for d in days]
    if len(labels) == 1:
        return labels[0]
    return ', '.join(labels[:-1]) + ' and ' + labels[-1]


def _plain_text(value) -> str:
    return ' '.join(re.findall(r'[a-z0-9]+', str(value or '').casefold()))


def _says_status(row, kind: str) -> bool:
    words = set(_WORD_RE.findall(
        (row_title(row, kind) + ' ' + str(row.get('description') or '')).lower()))
    return bool(words & STATUS_WORDS)


def _series_key(row, kid_names):
    """What must be identical for two dated events to be one weekly row:
    the title (a/an/the and punctuation aside), the clock, the place, the
    kids and the detail line. Anything else differing keeps both rows."""
    return (same_fact_title(row_title(row, 'event')), row_clock(row),
            _plain_text(row.get('location')),
            effective_kid(row, 'event', kid_names),
            _plain_text(row.get('description')))


def collapse_weekly_series(events: List[dict], kid_names: Iterable[str] = (),
                           org_names: Iterable[str] = ()):
    """Return ``(kept, dropped_pairs)``. One class printed once per week
    (Jen Himmel, Resend HTML 2026-10-09: "Soccer Superstars: Sunday soccer
    · 10:30 AM" five times, Oct 11 to Nov 8; Lauren Freeman: "Kesher ·
    9:15 AM" three Sundays) prints ONCE, on its soonest date, as a COPY
    whose detail says the other dates: "Every Sunday through Nov 8." when
    no week is missing, else "Also Oct 18 and Nov 1.".

    Only rows that are word for word the same apart from the date: same
    title, clock, place, kids and detail, dates a whole number of weeks
    apart, single-day, no status word (a canceled week says something the
    others do not and stays its own row), never curated, never a published
    school calendar row, and never a later week the writer marked
    must-know when the first is not. The rows left out are listed for
    carry-forward by the renderer, so each comes back as its day nears."""
    if not weekly_repeat_fold_enabled():
        return list(events or []), []
    rows = [r for r in (events or []) if isinstance(r, dict)]
    eligible = []
    for r in rows:
        day = _parse_iso(row_date(r, 'event'))
        if (not day or _span_end(r) or is_curated(r)
                or is_published_calendar_row(r) or _says_status(r, 'event')
                or not same_fact_title(row_title(r, 'event'))):
            continue
        eligible.append((day, r))
    eligible.sort(key=lambda pair: pair[0])
    groups = {}
    for day, r in eligible:
        groups.setdefault(_series_key(r, kid_names), []).append((day, r))
    dropped_ids, dropped, replace = set(), [], {}
    for members in groups.values():
        if len(members) < 2:
            continue
        first_day, first = members[0]
        chain, seen = [], {first_day}
        for day, r in members[1:]:
            if day in seen or (day - first_day).days % 7:
                continue
            if (r.get('_editorial_layer') == 'must_know'
                    and first.get('_editorial_layer') != 'must_know'):
                continue
            seen.add(day)
            chain.append((day, r))
        if not chain:
            continue
        later = [d for d, _ in chain]
        weeks = [(d - first_day).days // 7 for d in later]
        through_note = len(later) >= 2 and weeks == list(range(1, len(later) + 1))
        weekday_name = _WEEKDAY_NAMES[first_day.weekday()]
        if through_note:
            last = later[-1]
            stamped = _parse_iso(str(first.get('_series_last') or '')[:10])
            if (stamped and stamped > last and stamped.weekday() == first_day.weekday()
                    and (stamped - first_day).days % 7 == 0):
                last = stamped
            note = f'Every {weekday_name} through {_short_day(last)}.'
        else:
            note = f'Also {_join_days(later)}.'
        merged = dict(first)
        detail = clean_detail(first.get('description'))
        if through_note and detail:
            detail = re.sub(
                r'(?i)\bEvery\s+%s\s+(?:through|thru)\s+[A-Za-z]{3,9}\.?\s+\d{1,2}'
                r'(?:st|nd|rd|th)?\b\.?' % weekday_name, '', detail)
            detail = re.sub(r'\s{2,}', ' ', detail).strip()
        merged['description'] = (detail + ' ' + note).strip() if detail else note
        merged['_weekly_series'] = [d.isoformat() for d in later]
        replace[id(first)] = merged
        for _day, r in chain:
            dropped_ids.add(id(r))
            dropped.append((r, merged))
    out = []
    for r in events or []:
        if id(r) in dropped_ids:
            continue
        out.append(replace.get(id(r), r))
    return out, dropped


def fold_same_todo_dates(actions: List[dict], kid_names: Iterable[str] = (),
                         org_names: Iterable[str] = ()):
    """Return ``(kept, dropped_pairs)``. The same to-do written on two dates
    (Danielle Aaron, Resend HTML 2026-10-09: "RSVP to Madeleine's 2nd
    Birthday Party" due Oct 9 and again Oct 24, from the invitation and its
    reminder) prints once, on its soonest date, as a COPY whose detail adds
    "Also due Oct 24." so no date is lost.

    Exact titles only (a/an/the, case and punctuation aside), the same kids
    by the same test the weekly pass uses, at least one side dated. Never
    a curated row, never a to-do the reminder pass marked as asked again or
    as looking done (those lines say something the twin does not), and
    never a to-do with a status word."""
    if not weekly_repeat_fold_enabled():
        return list(actions or []), []
    rows = [r for r in (actions or []) if isinstance(r, dict)]
    groups = {}
    for r in rows:
        key = same_fact_title(row_title(r, 'action'))
        if (not key or is_curated(r) or _says_status(r, 'action')
                or r.get('_asked_again') or r.get('_looks_done')):
            continue
        groups.setdefault((key, effective_kid(r, 'action', kid_names)), []).append(r)
    dropped_ids, dropped, replace = set(), [], {}
    for members in groups.values():
        if len(members) < 2:
            continue
        dated = sorted((m for m in members if _parse_iso(row_date(m, 'action'))),
                       key=lambda m: row_date(m, 'action'))
        if not dated:
            continue
        first = dated[0]
        first_day = row_date(first, 'action')
        later_days, twins = [], []
        for m in members:
            if m is first:
                continue
            day = row_date(m, 'action')
            if day and day != first_day:
                parsed = _parse_iso(day)
                if parsed and parsed not in later_days:
                    later_days.append(parsed)
            twins.append(m)
        merged = dict(first)
        if later_days:
            later_days.sort()
            note = f'Also due {_join_days(later_days)}.'
            detail = clean_detail(first.get('description'))
            merged['description'] = (detail + ' ' + note).strip() if detail else note
        if (any(t.get('_editorial_layer') == 'must_know' for t in twins)
                and first.get('_editorial_layer') != 'must_know'):
            merged['_editorial_layer'] = 'must_know'
        replace[id(first)] = merged
        for t in twins:
            dropped_ids.add(id(t))
            dropped.append((t, merged))
    out = []
    for r in actions or []:
        if id(r) in dropped_ids:
            continue
        out.append(replace.get(id(r), r))
    return out, dropped
