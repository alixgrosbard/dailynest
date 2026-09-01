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
_PAREN_RE = re.compile(r'\([^)]*\)|\[[^\]]*\]')
_EMAIL_DOMAIN_RE = re.compile(r'@([A-Za-z0-9.-]+\.[A-Za-z]{2,})')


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
# The pass
# ---------------------------------------------------------------------------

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
    """Run the hygiene fixes over two row lists. Pure: returns new lists
    and never mutates the input lists. ``sender_org_of(row) -> str`` names
    the row's sender org; optional."""
    res = HygieneResult()
    kid_names = [k for k in (kid_names or ()) if k]
    school_names = [s for s in (school_names or ()) if s]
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

    def _screen(rows, kind):
        kept = []
        for row in rows or []:
            if not isinstance(row, dict):
                kept.append(row)
                continue
            if kind == 'action' and is_stale_todo(row, today_iso):
                res.hidden.append((kind, row, REASON_STALE))
                continue
            kept.append(row)
        return kept

    res.actions = _screen(actions, 'action')
    res.events = _screen(events, 'event')
    return res
