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
                'ed', 's'):
        if len(tok) - len(suf) >= 4 and tok.endswith(suf):
            return tok[:-len(suf)]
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
    out = set()
    for w in _WORD_RE.findall(t.lower()):
        w = w.split("'")[0].split('’')[0]
        if len(w) < 2 or w in drop:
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


def are_duplicates(ra, rb, kind: str, kid_names: Iterable[str] = (),
                   org_names: Iterable[str] = (),
                   threshold: float = DUPLICATE_OVERLAP) -> bool:
    """Same kid (or one blank), same source email OR sender domain, and
    >= threshold of significant tokens shared. Two rows carrying two
    DIFFERENT dates are two occurrences, never a duplicate."""
    if not isinstance(ra, dict) or not isinstance(rb, dict):
        return False
    if not _same_kid_or_blank(row_kid(ra), row_kid(rb)):
        return False
    da, db_ = row_date(ra, kind), row_date(rb, kind)
    if da and db_ and da != db_:
        return False
    # One fact is one row, whatever said it (founder 2026-09-02): the
    # same words on the same DAY are one row even from two senders (an
    # invitation next to its reminder, a school next to the district).
    # Exact, articles and punctuation aside; never fuzzy across sources;
    # and never undated, because "RSVP for the open house" from two
    # different gyms is two open houses.
    if da and db_ and da == db_:
        ka = same_fact_title(row_title(ra, kind))
        if ka and ka == same_fact_title(row_title(rb, kind)):
            return True
    if not _same_source(ra, rb):
        return False
    orgs = list(org_names or ())
    ta = significant_tokens(row_title(ra, kind), kid_names, orgs)
    tb = significant_tokens(row_title(rb, kind), kid_names, orgs)
    if min(len(ta), len(tb)) < 2:
        return False
    return token_overlap(ta, tb) >= threshold


def _specificity(row, kind: str, kid_names, org_names) -> Tuple[int, int]:
    title = row_title(row, kind)
    return (len(significant_tokens(title, kid_names, org_names)), len(title))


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
    kid_names = list(kid_names or ())
    org_names = list(org_names or ())
    for row in rows or []:
        if not isinstance(row, dict):
            kept.append(row)
            continue
        matched = None
        for i, k in enumerate(kept):
            if isinstance(k, dict) and are_duplicates(
                    k, row, kind, kid_names, org_names):
                matched = i
                break
        if matched is None:
            kept.append(row)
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
        return kept

    res.actions = _screen(actions, 'action')
    res.events = _screen(events, 'event')
    # Computed on the SURVIVING, already-shortened rows: that is the text
    # the renderer will strip the kid's name out of.
    res.keep_kid_titles = titles_needing_kid(
        ((res.actions, 'action'), (res.events, 'event')))
    return res
