"""
Pure attribution-signal extraction from email bodies. Reads an email
+ the household's registered kids, returns a list of signals that
hint at which kid the email is about.

Called from smart_scanner during the existing body-read pass — no
extra Gmail fetch, no extra Claude calls. Signals are persisted to
sender_kid_signals (database.py) and later aggregated by the
sender-binding builder into sender_kid_bindings.

Pure function design (no I/O) so it's trivially testable.

Why this exists: parser's attribution falls back to "kid with more
keyword matches" when an email is ambiguous about which kid it's
for. New customers like Heather Soffer who haven't manually corrected
attributions get systematic mis-routing of school emails (diagnosed
2026-05-27). This module bootstraps the binding system from the
clues already present in the user's email history — class
identifiers, grade keywords, salutation patterns — instead of waiting
for the user to flip every misattribution manually.
"""

import re
from typing import Dict, List, Optional


SIGNAL_KIND_KID_NAME = 'kid_name'        # body explicitly contains kid's first name
SIGNAL_KIND_CLASS_ID = 'class_id'        # body contains class identifier (e.g. "1S", "PK4")
SIGNAL_KIND_GRADE = 'grade'              # body contains grade keyword (e.g. "Pre-K", "1st")
SIGNAL_KIND_SALUTATION = 'salutation'    # body opens with "Dear [grade] Parents" pattern

# Common grade keywords + the canonical form they normalize to.
# Used both for direct grade matching and salutation pattern detection.
# Order matters: longer phrases first so we don't double-match
# (e.g. "pre-k" must match before "pre" alone).
GRADE_KEYWORDS = [
    ('pre-kindergarten', 'Pre-K'),
    ('pre-k',            'Pre-K'),
    ('prekindergarten',  'Pre-K'),
    ('prek',             'Pre-K'),
    ('kindergarten',     'Kindergarten'),
    ('1st grade',        '1st'),
    ('first grade',      '1st'),
    ('2nd grade',        '2nd'),
    ('second grade',     '2nd'),
    ('3rd grade',        '3rd'),
    ('third grade',      '3rd'),
    ('4th grade',        '4th'),
    ('fourth grade',     '4th'),
    ('5th grade',        '5th'),
    ('fifth grade',      '5th'),
    ('lower school',     'Lower School'),
    ('upper school',     'Upper School'),
    ('middle school',    'Middle School'),
]


def _word_pat(s: str) -> re.Pattern:
    """Compile a word-boundary regex that matches the literal `s`
    case-insensitively. Word boundaries prevent 'Luca' matching
    'Lucas', '1S' matching '1ST' (in non-letter contexts), etc."""
    return re.compile(r'\b' + re.escape(s) + r'\b', re.IGNORECASE)


def _safe_strip(val) -> str:
    """Coerce any value (str, int, None, etc.) into a stripped string.
    SQLite is type-loose: a children row's grade or class_identifier
    may be stored as an int (e.g. 5 vs "5th") even though the column
    is TEXT. Without this helper, '.strip()' on the raw value raises
    AttributeError and the per-email signal extraction silently drops
    that email (Rachel Senio's 2026-05-28 backfill: 3 of 50 emails)."""
    if val is None:
        return ''
    if isinstance(val, str):
        return val.strip()
    return str(val).strip()


def _kid_for_grade_value(known_children: List[Dict], canonical_grade: str) -> Optional[str]:
    """Look up which registered kid (if any) maps to a canonical
    grade value. Returns kid's name when exactly one kid matches;
    None if zero or multiple (multiple = ambiguous, don't bind)."""
    canonical_lower = canonical_grade.lower()
    matches = []
    for kid in known_children:
        kid_grade = _safe_strip(kid.get('grade')).lower()
        kid_class = _safe_strip(kid.get('class_identifier')).lower()
        if (
            canonical_lower in (kid_grade, kid_class)
            # Also accept e.g. grade='1st' when canonical is '1st grade'
            or kid_grade and canonical_lower.startswith(kid_grade)
            or kid_class and canonical_lower.startswith(kid_class)
        ):
            name = _safe_strip(kid.get('name'))
            if name and name not in matches:
                matches.append(name)
    if len(matches) == 1:
        return matches[0]
    return None  # zero or multiple


def extract_kid_signals(
    email: Dict,
    known_children: List[Dict],
    max_signals_per_email: int = 30,
) -> List[Dict]:
    """Extract attribution signals from one email.

    Args:
        email: dict with at least 'subject' and 'body' keys (other
            keys ignored). Empty/missing strings are tolerated.
        known_children: list of children dicts with at least 'name';
            optionally 'class_identifier' and 'grade'. Empty list
            returns no signals.
        max_signals_per_email: defensive cap to keep one chatty email
            from dominating the signals table.

    Returns:
        list of {kind, value, kid_match} dicts. kid_match is the
        kid's name when the signal can be resolved to exactly one
        registered kid, or None when ambiguous or unresolvable.
        Multiple matches for the same (kind, value) collapse to ONE
        dict — we record presence, not count.
    """
    if not email or not known_children:
        return []

    haystack = ((email.get('subject') or '') + ' \n ' + (email.get('body') or ''))
    if not haystack.strip():
        return []
    haystack_lower = haystack.lower()

    seen = set()  # (kind, value_lower) — dedupe within a single email
    out: List[Dict] = []

    def _add(kind: str, value: str, kid_match: Optional[str]):
        key = (kind, value.lower())
        if key in seen:
            return
        if len(out) >= max_signals_per_email:
            return
        seen.add(key)
        out.append({'kind': kind, 'value': value, 'kid_match': kid_match})

    # 1. Kid first-name mentions (word-bounded, case-insensitive).
    for kid in known_children:
        name = _safe_strip(kid.get('name'))
        if not name:
            continue
        first = name.split()[0]
        if not first:
            continue
        if _word_pat(first).search(haystack_lower):
            _add(SIGNAL_KIND_KID_NAME, first, name)

    # 2. Class-identifier mentions (matches user's manually entered
    #    class_identifier field — e.g. "1S", "PK4", "K-Blue").
    for kid in known_children:
        class_id = _safe_strip(kid.get('class_identifier'))
        if not class_id or len(class_id) < 2:  # skip too-generic 1-char values
            continue
        if _word_pat(class_id).search(haystack_lower):
            _add(SIGNAL_KIND_CLASS_ID, class_id, _safe_strip(kid.get('name')) or None)

    # 3. Grade keyword mentions (mapped to canonical form; matched
    #    against any registered kid's grade or class_identifier).
    for kw, canonical in GRADE_KEYWORDS:
        if _word_pat(kw).search(haystack_lower):
            _add(SIGNAL_KIND_GRADE, canonical, _kid_for_grade_value(known_children, canonical))

    # 4. Salutation patterns — strong signal that the email targets
    #    a specific grade/class cohort. "Dear Pre-K Families",
    #    "Hi 1st Grade Parents", "To: Lower School Community".
    salutation_openers = ('dear', 'hi', 'hello', 'to', 'attention', 'attn')
    opener_pat = r'\b(' + '|'.join(salutation_openers) + r')\s+'
    for kw, canonical in GRADE_KEYWORDS:
        full_pat = re.compile(opener_pat + re.escape(kw) + r'\b', re.IGNORECASE)
        if full_pat.search(haystack_lower):
            _add(SIGNAL_KIND_SALUTATION, canonical, _kid_for_grade_value(known_children, canonical))

    return out


def extract_sender_address(sender_field: str) -> str:
    """Full lowercase address from a "Display Name <user@host.tld>" or
    bare "user@host.tld" sender field. Empty if no '@'.

    Teacher memory keys on THIS, not the domain. Every teacher at
    ecfs.org shares extract_sender_domain(); mixing them is the
    sibling-guess the door exists to stop."""
    if not sender_field:
        return ''
    angle_match = re.search(r'<([^>]+)>', str(sender_field))
    addr = angle_match.group(1).strip() if angle_match else str(sender_field).strip()
    if '@' not in addr:
        return ''
    return addr.lower()


def extract_sender_domain(sender_field: str) -> str:
    """Pull the domain out of a "Display Name <user@host.tld>" or bare
    "user@host.tld" sender field. Returns lowercase host or empty
    string if no '@' present."""
    addr = extract_sender_address(sender_field)
    if not addr or '@' not in addr:
        return ''
    return addr.split('@', 1)[1].strip()


def sender_memory_cutoff(today=None):
    """Quotes older than August 1 of last calendar year die.

    A June welcome still counts in August of the same year (the Teacher X
    field-trip case). A June welcome from the year before does not.
    Roster-grade drift is a separate check in the door."""
    from datetime import date, datetime
    t = today
    if t is None:
        t = date.today()
    elif isinstance(t, datetime):
        t = t.date()
    return date(t.year - 1, 8, 1)
