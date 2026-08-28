"""Letter ledger — row identity.

NOT the memory engine yet. This is step one of it: the ability to look at
yesterday's rendered rows and today's, and say which ones are THE SAME
THING. Everything else in the ledger design depends on getting this right,
because a ledger that cannot recognise "Hoops 101: Week 9 Ends" and "Hoops
101 Summer Camp: Week 9 Ends" as one row will either duplicate it forever
or silently fold two real rows into one.

Naming: this is the LETTER ledger. Unrelated to `family_ledger` (which
records whether a family uses a school/camp). Never abbreviate either to
"ledger" in code.

WHY THIS MODULE IS SEPARATE AND PURE

It imports nothing from the digest pipeline and touches no database. Given
two lists of rows it returns a matching. That means it can be run over
letters we have already delivered -- proving the matcher on real mail
without any risk to a live send. Only once it is right does anything wire
it into a render path.

THE TWO FAILURE MODES ARE NOT EQUAL

A missed match (same row, seen as two) shows the parent a duplicate. A
wrong match (two rows, folded into one) DELETES a real thing from her
letter -- and if it crosses children, it deletes one child's item because
another child had a similarly-named one. That is the cardinal sin
(`north-star-never-filter-plausible-kid-content`), and it already happened
in prose this week: a title-only comparison declared Betty's three
children's Breck health forms "one duplicate" when they are three separate
forms for Anne, John and Mary.

So the rule here is asymmetric on purpose: **when in doubt, do not match.**
A duplicate is recoverable by a human glance; a silent fold is not.

MATCHING IS TIERED, STRONGEST EVIDENCE FIRST

1. Same source email + same kid + compatible date -- the row came from
   the same message about the same child on the same day. Strongest
   evidence available, but NOT a licence to skip the refusals: one school
   mail routinely announces four separate Pre-K days, and one invitation
   mail produces both an event and its RSVP to-do. The refusals below bind
   every tier, this one included.
2. Same normalised title + same kid + compatible date.
3. Same kid + same date + one title contains the other's significant
   words (the "Hoops 101" case: a prefix or suffix grew).

Every tier requires the kid to agree. A row pilled Anne never matches a
row pilled John, whatever the titles say -- that is the Betty guard, and
it is a hard refusal rather than a scoring penalty.

DATE COMPATIBILITY IS DELIBERATELY LOOSE IN ONE DIRECTION

An undated row may match a dated one (that is a row GAINING a date, which
is repair working). A dated row may not match a DIFFERENTLY dated one --
Alix's four Pre-K Whole Group days are Sep 14/16/17/18, identical titles,
same kid, and they are four real school days, not one row repeated.
"""

import re
import unicodedata

# Words that carry no identity. Deliberately short: over-stripping makes
# two different things look alike, which is the dangerous direction.
_STOP = frozenset("""
a an the and or of for to at in on with by from is are this that
""".split())

# A shared institution prefix ("Hyman Fine Elementary: ", "ECFS: ") is
# extremely common and carries no per-row identity, so it is stripped
# before comparison -- but only when BOTH titles carry the same one.
_PREFIX_SPLIT = re.compile(r'^\s*([^:]{3,60}):\s*(.+)$')


def normalize_title(title):
    """Lowercase, strip accents/punctuation, collapse whitespace."""
    t = unicodedata.normalize('NFKD', str(title or ''))
    t = ''.join(c for c in t if not unicodedata.combining(c))
    t = t.lower()
    t = re.sub(r'[^\w\s]', ' ', t)
    return re.sub(r'\s+', ' ', t).strip()


def significant_tokens(title):
    """Identity-bearing words: >2 chars, not a stopword, not a bare year."""
    return frozenset(
        w for w in normalize_title(title).split()
        if len(w) > 2 and w not in _STOP and not re.fullmatch(r'20\d\d', w)
    )


def strip_shared_prefix(a, b):
    """Drop an identical 'Institution: ' lead from both titles.

    Only when BOTH have the same one -- a prefix present on one side is
    exactly the "Hoops 101 Summer Camp:" vs "Hoops 101:" case we WANT to
    match, and stripping one side only would be lossy.
    """
    ma, mb = _PREFIX_SPLIT.match(str(a or '')), _PREFIX_SPLIT.match(str(b or ''))
    if ma and mb and normalize_title(ma.group(1)) == normalize_title(mb.group(1)):
        return ma.group(2), mb.group(2)
    return a, b


def normalize_kid(kid):
    """First name, lowered. Generic labels collapse to '' (unknown)."""
    k = normalize_title(kid)
    if not k or k in ('family', 'unknown', 'both', 'everyone', 'all'):
        return ''
    return k.split()[0]


def kids_compatible(a, b):
    """Two rows may be the same only if their kids do not contradict.

    An unknown/Family pill is compatible with a named one (a row can gain
    or lose attribution). Two DIFFERENT named kids never match -- the
    Betty guard.
    """
    ka, kb = normalize_kid(a), normalize_kid(b)
    if not ka or not kb:
        return True
    return ka == kb


def _day(d):
    return str(d or '')[:10]


def dates_compatible(a, b):
    """Undated may match dated (a row gaining a date). Two different
    dates never match -- Alix's Sep 14/16/17/18 Pre-K days are four
    real days, not one row repeated."""
    da, db = _day(a), _day(b)
    if not da or not db:
        return True
    return da == db


def titles_same_thing(a, b):
    """Same normalised title, or one's significant words contain the
    other's, after any shared institution prefix is removed.

    Containment is directional-agnostic but requires the SMALLER side to
    carry real signal (>=2 significant words), so a one-word title cannot
    swallow an unrelated longer one.
    """
    sa, sb = strip_shared_prefix(a, b)
    na, nb = normalize_title(sa), normalize_title(sb)
    if na and na == nb:
        return True
    ta, tb = significant_tokens(sa), significant_tokens(sb)
    if not ta or not tb:
        return False
    # Differing explicit numbers mean different things (Week 9 vs Week 11,
    # Session 5 vs Session 13, $50 vs $65).
    numbers_a = set(re.findall(r'\d+', normalize_title(sa)))
    numbers_b = set(re.findall(r'\d+', normalize_title(sb)))
    if numbers_a and numbers_b and numbers_a != numbers_b:
        return False
    small, big = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    return len(small) >= 2 and small <= big


# A to-do ABOUT a thing is not the thing. "Pre-register online for the
# East River Medical Imaging appointment" and "East River Medical Imaging
# Appointment" share every significant word, so containment matches them --
# and folding them would delete her reminder to pre-register while leaving
# the appointment, or vice versa. Same shape: "Confirm lunch plan for 9th
# Grade Orientation" vs "9th Grade Orientation". Both were mis-paired on
# the real 2026-08-27 corpus before this guard existed.
#
# The tell is a leading imperative verb on one side only. If one title
# starts with an action the parent must take and the other does not, they
# are a task and its subject, not one row seen twice.
_ACTION_LEAD_RE = re.compile(
    r'^\s*(?:please\s+)?(?:'
    r'confirm|pre-?register|register|submit|complete|return|reply|respond|'
    r'sign|send|pay|order|buy|purchase|book|schedule|arrange|bring|pack|'
    r'pick\s?up|drop\s?off|rsvp|watch\s+for|check|review|read|print|fill|'
    r'add|update|renew|call|email|contact|download|upload|apply|enroll'
    r')\b',
    re.IGNORECASE)


def action_lead(title):
    """The imperative verb a to-do opens with, or ''."""
    m = _ACTION_LEAD_RE.match(str(title or ''))
    return normalize_title(m.group(0)) if m else ''


def task_vs_subject(a, b):
    """True when one title is a to-do ABOUT the other, not the same row."""
    la, lb = action_lead(a), action_lead(b)
    return bool(la) != bool(lb)


def row_key(row):
    """Best available identity for one row, as a dict of comparables."""
    row = row or {}
    return {
        'title': row.get('title') or row.get('task') or '',
        'kid': row.get('child') or row.get('child_name') or '',
        'date': row.get('date') or row.get('deadline') or row.get('start_time'),
        'source': (row.get('gmail_id') or row.get('source_email_id') or ''),
    }


def same_row(a, b):
    """Are these two rendered rows the same underlying thing?

    Returns the tier that matched (1/2/3) or 0 for no match. Tiers are
    strongest-evidence-first; see the module docstring.
    """
    ka, kb = row_key(a), row_key(b)
    # The three REFUSALS come first and bind every tier, including tier 1.
    # A shared source email is evidence of a shared origin, never of a
    # shared row: one school mail announces Alix's four Pre-K Whole Group
    # days (Sep 14/16/17/18), and one picnic mail produces both the picnic
    # and "RSVP for the Welcome Picnic". Letting tier 1 skip these guards
    # folded exactly the rows this module exists to keep apart.
    if not kids_compatible(ka['kid'], kb['kid']):
        return 0
    if not dates_compatible(ka['date'], kb['date']):
        return 0
    if task_vs_subject(ka['title'], kb['title']):
        return 0
    # Tier 1: same source email, same kid, compatible date, same kind.
    if ka['source'] and ka['source'] == kb['source']:
        return 1
    # Tier 2 / 3: title identity under a compatible date.
    if titles_same_thing(ka['title'], kb['title']):
        return 2 if normalize_title(ka['title']) == normalize_title(kb['title']) else 3
    return 0


def match_letters(yesterday, today):
    """Pair yesterday's rows against today's.

    Greedy by tier: every tier-1 pairing is taken before any tier-2, and
    so on, so the strongest evidence wins when a row could plausibly pair
    with more than one. Each row is used at most once.

    Returns dict with:
      matched   [(y_index, t_index, tier), ...]
      carried   indexes in `today` that continue a row from yesterday
      vanished  indexes in `yesterday` with no partner  <- the 27%
      appeared  indexes in `today` with no partner
    """
    yesterday = list(yesterday or [])
    today = list(today or [])
    pairs = []
    for yi, y in enumerate(yesterday):
        for ti, t in enumerate(today):
            tier = same_row(y, t)
            if tier:
                pairs.append((tier, yi, ti))
    pairs.sort(key=lambda p: (p[0], p[1], p[2]))

    used_y, used_t, matched = set(), set(), []
    for tier, yi, ti in pairs:
        if yi in used_y or ti in used_t:
            continue
        used_y.add(yi)
        used_t.add(ti)
        matched.append((yi, ti, tier))

    return {
        'matched': matched,
        'carried': sorted(used_t),
        'vanished': [i for i in range(len(yesterday)) if i not in used_y],
        'appeared': [i for i in range(len(today)) if i not in used_t],
    }
