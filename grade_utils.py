"""grade_utils.py

Grade detection + grade-mismatch guard.

`title_explicit_grade(title)` returns a canonical grade token when
the title explicitly mentions a grade (e.g. "5th Grade Celebration"
-> '5th grade'). Returns None when no grade is mentioned or when
the match is ambiguous (e.g. "5th Avenue", "5th birthday party").

`apply_grade_mismatch_guard(items, registered_grades, item_kind)`
walks a list of parser-emitted dicts and, when the title (or task)
names a grade that doesn't match ANY registered kid's grade, reroutes
the item to 'Family' and flags it with
  low_confidence=True
  _routing_source='grade_mismatch'
The item stays in the digest — it might still be relevant to the
family (e.g. an early-dismissal day for another grade affects pickup).
It just shows up in 'Flagged for you to confirm' so the parent sees
the system second-guessed the routing.

Anchor case: Alix's 2026-05-29 digest. Jack (1st grade) was tagged
on '5th Grade Celebration', '5th Grade Graduation', and 'Sign up for
Before School Music (rising 4th and 5th graders)'. The shared-school
override at ECFS routes everything to Jack when no specific kid is
named — these titles all explicitly say grade != Jack's.
"""
from __future__ import annotations

import os
import re
from typing import List, Dict, Optional, Iterable


# Map of spelled ordinals -> digit ordinals, used so "fifth grade"
# canonicalizes to "5th grade" same as "5th grade".
_SPELLED_ORDINAL = {
    'first': '1st', 'second': '2nd', 'third': '3rd', 'fourth': '4th',
    'fifth': '5th', 'sixth': '6th', 'seventh': '7th', 'eighth': '8th',
    'ninth': '9th', 'tenth': '10th', 'eleventh': '11th', 'twelfth': '12th',
}

# Patterns ordered from MOST SPECIFIC to LEAST, so a "rising 4th and 5th
# graders" match doesn't get clobbered by the bare "5th grade" pattern.
# Each compiled pattern returns the canonical grade token via the
# accompanying extractor function.

_RE_PRE_KINDERGARTEN = re.compile(
    r'\bpre[\s\-]?kindergarten\b', re.IGNORECASE
)
_RE_PRE_K = re.compile(
    r'\bpre[\s\-]?k\b(?!\w)', re.IGNORECASE
)
_RE_KINDERGARTEN = re.compile(
    r'\bkindergarten\b', re.IGNORECASE
)
_RE_NURSERY = re.compile(
    r'\bnursery\b', re.IGNORECASE
)

# Digit ordinal grades: "5th grade", "1st-grade", "rising 4th"
# IMPORTANT: require the word "grade", "graders", or "grader" to follow
# (with possible "and Nth" in between) so "5th Avenue" / "5th birthday"
# don't match. The "rising 4th and 5th graders" form is caught by the
# `(?:\s+and\s+\d+(?:st|nd|rd|th))*\s+grad` allowance.
_RE_DIGIT_ORDINAL_GRADE = re.compile(
    r'\b(\d{1,2})(?:st|nd|rd|th)'
    r'(?:[\s\-]+and[\s\-]+\d{1,2}(?:st|nd|rd|th))*'
    r'[\s\-]+grad(?:e|er|ers)\b',
    re.IGNORECASE,
)

# Spelled ordinal grades: "fifth grade", "first-grade", etc.
_RE_SPELLED_ORDINAL_GRADE = re.compile(
    r'\b(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth)'
    r'[\s\-]+grad(?:e|er|ers)\b',
    re.IGNORECASE,
)

# "Grade 5", "Grade 1" — less common but appears in some schools
_RE_GRADE_N = re.compile(
    r'\bgrade[\s\-]+(\d{1,2})\b',
    re.IGNORECASE,
)


def _digit_to_ordinal(n: int) -> str:
    """1 -> '1st', 2 -> '2nd', 3 -> '3rd', 4 -> '4th', etc."""
    suf = 'th'
    if n % 100 not in (11, 12, 13):
        suf = {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')
    return f'{n}{suf}'


def title_explicit_grade(title: Optional[str]) -> Optional[str]:
    """Return the canonical grade token when the title explicitly names
    a grade, else None.

    Canonical tokens:
      'pre-k', 'kindergarten', 'nursery',
      '1st grade', '2nd grade', ..., '12th grade'

    When the title lists multiple grades ("rising 4th and 5th graders"),
    returns the FIRST listed grade — that's the lowest grade typically
    and the cleaner choice for a single-token comparison.
    """
    if not title or not isinstance(title, str):
        return None
    t = title

    # Pre-K and friends first (most specific must win against "K alone"
    # in the title if any)
    if _RE_PRE_KINDERGARTEN.search(t):
        return 'pre-k'
    if _RE_PRE_K.search(t):
        return 'pre-k'
    if _RE_KINDERGARTEN.search(t):
        return 'kindergarten'
    if _RE_NURSERY.search(t):
        return 'nursery'

    m = _RE_DIGIT_ORDINAL_GRADE.search(t)
    if m:
        n = int(m.group(1))
        return f'{_digit_to_ordinal(n)} grade'

    m = _RE_SPELLED_ORDINAL_GRADE.search(t)
    if m:
        spelled = m.group(1).lower()
        digit_ord = _SPELLED_ORDINAL.get(spelled)
        if digit_ord:
            return f'{digit_ord} grade'

    m = _RE_GRADE_N.search(t)
    if m:
        n = int(m.group(1))
        return f'{_digit_to_ordinal(n)} grade'

    return None


def _normalize_grade_token(raw: Optional[str]) -> Optional[str]:
    """Normalize a free-form grade label from the kid registry into the
    same canonical token form as title_explicit_grade returns.

    Accepts variants seen in user-submitted profiles:
      'first grade', '1st grade', 'Grade 1', 'first', '1st' -> '1st grade'
      'pre-k', 'Pre K', 'pre-kindergarten' -> 'pre-k'
      'kindergarten', 'K' -> 'kindergarten'
      'nursery', 'N3', 'N4' -> 'nursery'
    """
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip().lower()
    if not s:
        return None
    if 'pre-kindergarten' in s or re.search(r'\bpre[\s\-]?k\b', s):
        return 'pre-k'
    if 'kindergarten' in s or s == 'k':
        return 'kindergarten'
    if 'nursery' in s or re.match(r'^n[34]?$', s):
        return 'nursery'
    # Bare integer tokens come from the legacy children.grade INTEGER column
    # (web_server._parse_grade_field writes -3..12). The plain-int path below
    # mis-maps '0' to '0th grade', so a real kindergarten title never matched —
    # silently hiding kindergartners' events. Map 0 -> kindergarten here.
    # Negative ints (pre-k/-1, nursery/-2, not-yet-enrolled/-3) intentionally
    # stay None: returning a token for them would ACTIVATE the grade guard for
    # pre-school-only families (a brand-new silent-hide surface). The named-kid
    # fail-open in apply_grade_mismatch_guard covers their named items instead.
    if re.fullmatch(r'-?\d{1,2}', s):
        n = int(s)
        if n == 0:
            return 'kindergarten'
        if 1 <= n <= 12:
            return f'{_digit_to_ordinal(n)} grade'
        return None
    m = re.match(
        r'^(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth)\b',
        s,
    )
    if m:
        return f'{_SPELLED_ORDINAL[m.group(1)]} grade'
    m = re.match(r'^(\d{1,2})(?:st|nd|rd|th)?\s*(?:grade)?\b', s)
    if m:
        n = int(m.group(1))
        return f'{_digit_to_ordinal(n)} grade'
    m = re.match(r'^grade[\s\-]+(\d{1,2})\b', s)
    if m:
        n = int(m.group(1))
        return f'{_digit_to_ordinal(n)} grade'
    return None


# Entry-program grade tokens: enrollment-class events for the family's
# youngest. Safe to sibling-rescue WITHOUT same-school proof — while digit
# grades collide across schools (the Samantha R. anchor: a Dalton "1st Grade"
# notice must NOT hop to the ECFS 1st-grader), a family receiving pre-K/K
# onboarding mail almost always has exactly the rising kid it names, and
# hiding it buries a phase-in schedule (the Lucie incident).
_ENTRY_LEVEL_TOKENS = frozenset({'pre-k', 'kindergarten', 'nursery'})


def _normalize_school_text(s):
    """Lowercase, collapse all non-alphanumeric runs to single spaces, strip.
    Punctuation-insensitive so "Durham Intermediate School" matches inside
    "...at Durham Intermediate School (5th Grade..." the same as if it were
    followed by a period or comma."""
    return re.sub(r'[^a-z0-9]+', ' ', (s or '').lower()).strip()


def _school_named_in_text(school, text):
    """True when the FULL registered school name appears, literally and in
    order, as a substring of `text` (both normalized).

    Two token-based heuristics were tried and each had a real coincidental-
    match class: set-containment let two ordinary words satisfy "all tokens
    present" from anywhere in unrelated prose ("Lake Forest School" ->
    {'lake', 'forest'} matching a nature-hike description); near-adjacency
    (tolerating a 1-word gap between tokens) was STILL satisfiable by two
    common words landing next to each other by chance in ordinary text
    (school/outdoor content routinely puts "lake" and "forest" adjacent
    without either being about a school). Requiring the ENTIRE registered
    name, in its own word order, is a materially higher bar — a title
    coincidentally reproducing a whole multi-word name in sequence is not
    a realistic accident. A miss (the item spells the school slightly
    differently -- "St." for "Saint", drops the "School" suffix) fails in
    the SAFE direction: the item just doesn't rescue, exactly like before
    this flag existed, not a wrong reassignment.

    A floor of 6 normalized characters excludes a bare short/generic name
    ("PS 6") from ever qualifying on its own."""
    norm_school = _normalize_school_text(school)
    if len(norm_school) < 6:
        return False
    return norm_school in _normalize_school_text(text)


def _sibling_rescue_enabled() -> bool:
    """Kill switch for the sibling-grade rescue (2026-07-18, Lucie pre-K
    incident). House kill-switch idiom: unset = ON, GRADE_SIBLING_RESCUE_ENABLED
    set to 0/false/no/off turns it off. Read at call time."""
    v = (os.environ.get('GRADE_SIBLING_RESCUE_ENABLED') or '').strip().lower()
    return v not in ('0', 'false', 'no', 'off')


def _sibling_rescue_school_text_enabled() -> bool:
    """Default-OFF flag (GRADE_SIBLING_RESCUE_SCHOOL_TEXT), 2026-08-11.

    THE DEFECT (Morgan Sartin, live incident): the digit-grade rescue's
    same-school proof compares the SIBLING's registered school to the
    WRONGLY-ATTRIBUTED kid's registered school -- sib_school ==
    attributed_school. That assumes the attributed kid's own school is
    reliable evidence of which school the item is actually about, which
    holds for a 2-kid, 1-school family (the Samantha R. anchor this
    protection was built for) but breaks for a family spread across several
    schools by grade. "Meet the Teacher at Durham Intermediate School (5th
    Grade / 6th Grade)" was attributed to Harrison (8th, Carroll Middle
    School); his 6th-grade sibling Brady is registered at Durham
    Intermediate School -- the school named IN THE TITLE -- but the rescue
    never fires because Harrison's own school doesn't match Brady's. The
    item hid instead of routing to the kid it obviously names.

    ON adds ONE additional path into _rescuable's digit-grade branch: if the
    item's own title/description TEXT literally names the candidate
    sibling's FULL registered school (_school_named_in_text -- the entire
    name, in order, as a substring of the text), that is direct textual
    evidence and does not need the attributed kid's school to agree at all.
    This is a literal whole-name match, not a token/keyword heuristic --
    two rounds of token-based approaches (bag-of-words containment, then
    near-adjacency with a tolerance gap) each had a real false-positive
    class where ordinary words coincidentally satisfied the check without
    the text actually naming the school; requiring the complete name in
    sequence closes that (see _school_named_in_text for the history). The
    existing sib_school == attributed_school path is UNCHANGED and still
    fires on its own -- this is additive, not a replacement, so the
    Samantha R. anchor (a generic "1st Grade" notice that names no school in
    its own text) still keeps its protection: no textual evidence, no new
    rescue path, falls through exactly as before.

    OFF = byte-identical: no text match attempted, _rescuable behaves
    exactly as it did before this flag existed.

    Read at call time. Chained to GRADE_SIBLING_RESCUE_ENABLED in the
    /admin/flags registry (web_server.py) -- this only adds a path inside a
    branch that killsw already gates, so reporting 'effective: false' when
    the killsw is off is correct, not a chain that could hide a live path.

    SUNSET: retire once ON two clean weeks with no rise in wrong-kid
    sibling-rescue reattribution on /admin/digest-audit, then fold the
    text-match path into the unconditional branch and delete the flag."""
    v = (os.environ.get('GRADE_SIBLING_RESCUE_SCHOOL_TEXT') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _normalize_grade_token_rescue(raw) -> Optional[str]:
    """Like _normalize_grade_token, but ALSO parses the legacy negative
    INTEGER grades (-1 pre-k, -2 nursery) that the main normalizer
    deliberately leaves None.

    The main normalizer's None keeps the hide-guard from ACTIVATING for
    pre-school-only families — that stays. But the same None made pre-K
    kids invisible to matching: ECFS's "Pre-K Transition" schedule was
    attributed to 1st-grader Jack, mismatched HIS grade, and got hidden
    while pre-K Lucie sat registered in the same family. This variant is
    used ONLY to match a title's grade to a registered sibling for
    rescue — never to activate the guard."""
    tok = _normalize_grade_token(str(raw) if raw is not None else None)
    if tok:
        return tok
    s = str(raw).strip().lower() if raw is not None else ''
    if s == '-1':
        return 'pre-k'
    if s == '-2':
        return 'nursery'
    return None


def _endpoint_rank(tok: str) -> Optional[int]:
    """Rank of a grade-range endpoint: K=0, pre-k=-1, digit N=N. None otherwise."""
    t = (tok or '').strip().lower()
    if t in ('k', 'kindergarten'):
        return 0
    if t in ('pre-k', 'prek', 'pre k'):
        return -1
    return int(t) if re.match(r'\d{1,2}$', t) else None


def _rank_to_token(rank: int) -> Optional[str]:
    """Inverse of _grade_token_rank for 1..12 + K + pre-k (normalized form)."""
    if rank == 0:
        return 'kindergarten'
    if rank == -1:
        return 'pre-k'
    if 1 <= rank <= 12:
        return f'{_digit_to_ordinal(rank)} grade'
    return None


def _age_band_veto_enabled() -> bool:
    """Age-band veto (camp readiness, 2026-06-27). DEFAULT OFF — flip on with
    GRADE_AGE_VETO_ENABLED=1/true/yes/on. Read at call time so a Render env flip
    takes effect on the next digest with no redeploy. When on, a numeric range
    that is really an AGE band ("Ages 3-7", "3-7 yrs") is NOT expanded into
    grades, so real camp items stop being grade-filtered off in-range kids."""
    return os.environ.get('GRADE_AGE_VETO_ENABLED', '').strip().lower() in (
        '1', 'true', 'yes', 'on')


def _is_age_band_match(title: str, start: int, end: int) -> bool:
    """True when a numeric-range match looks like an AGE band, not a grade range.
    Signal: the ~8 chars before contain 'age'/'ages', OR the ~6 chars after
    contain 'yr'/'yrs'/'year'/'yo'. ("Ages 3-7", "3-7 yrs", "3-7yo")."""
    try:
        before = title[max(0, start - 8):start].lower()
        after = title[end:end + 6].lower()
        if 'age' in before:
            return True
        if any(tok in after for tok in ('yr', 'year', 'yo')):
            return True
    except Exception:
        return False
    return False


# ---- FIX 1: an explicit AGE qualifier disqualifies a numeric range from
# being read as a GRADE range (2026-08-03 measurement: 50 of 107 rows hidden
# as grade_mismatch over 30 days across 16 users were age bands read as grade
# bands — "Ages 6-10" expanded to grades 6,7,8,9,10 and excluded the 1st
# grader the program is exactly for).
#
# THE RULE, stated once: a numeric range carrying an explicit AGE qualifier is
# an age band, never a grade range. "Explicit age qualifier" is one of exactly
# two attachments, and both must be ADJACENT to the range (separators and
# brackets only in between), so a title can carry both kinds and each range is
# judged on its own attachment ("Grades K-5 (ages 5-11)"):
#   - an age WORD immediately before it   -> age / ages / aged, optionally
#     followed by range|group|band ("Age range: 6-10")
#   - an age UNIT immediately after it    -> year(s) / yr(s) / y.o. / yo /
#     month(s) / mo(s) / week(s) / wk(s)
# GRADE markers are decisive the other way and are checked FIRST, so
# "Grades 3-8" and "3rd-5th Grade" keep expanding exactly as they do today:
#   - the word grade(s) immediately before the range, or
#   - an ordinal suffix / a K endpoint ON the range itself.
# This replaces, but is NOT a superset of, the older `_is_age_band_match` above
# (an 8-char lookback for the SUBSTRING 'age' plus a 6-char lookahead for
# yr/year/yo). Neither contains the other: the old one misses months, "y/o" and
# any age word a token further out, while its substring lookback also fires on
# "Coverage 6-10" / "Stage 3-7", which this one does not. Both effects are
# KEEPS, so the two vetoes are OR'd in `_all_grades_in_title` and running both
# is strictly safer than running either. See _age_qualifier_veto_enabled.
_GRADE_WORD_BEFORE_RE = re.compile(
    r'\bgrades?\b[\s:=\-–—/()\[\]]*$', re.IGNORECASE)

_GRADE_MARKER_IN_RANGE_RE = re.compile(
    r'\d\s*(?:st|nd|rd|th)\b|\bpre[\s\-]?k\b|\bk\b', re.IGNORECASE)

_AGE_WORD_BEFORE_RE = re.compile(
    r'\b(?:ages?|aged)\b'
    r'(?:\s+(?:range|ranges|group|groups|band|bands))?'
    r'[\s:=\-–—/()\[\]]*$',
    re.IGNORECASE)

# Longest-first alternation so "months" isn't eaten by "mo". The trailing
# negative lookahead does the job of \b without tripping over a trailing dot
# ("y.o."), and stops "yo" matching inside "yoga" / "mo" inside "Monday".
_AGE_UNIT_AFTER_RE = re.compile(
    r'^[\s\-–—]*'
    r'(?:years?|yrs?|months?|mos?|weeks?|wks?|y[/.]?o\.?)'
    r'(?![a-z])',
    re.IGNORECASE)


def _age_qualifier_veto_enabled() -> bool:
    """General age-qualifier veto (2026-08-03). DEFAULT OFF — flip on with
    GRADE_AGE_QUALIFIER_VETO=1/true/yes/on. Read at call time so a Render env
    flip takes effect on the next digest with no redeploy. OFF is
    byte-identical. Independent of the older, narrower GRADE_AGE_VETO_ENABLED
    so that flipping this one can never change behavior for a deployment where
    the old flag is already set."""
    return os.environ.get('GRADE_AGE_QUALIFIER_VETO', '').strip().lower() in (
        '1', 'true', 'yes', 'on')


def _range_is_age_qualified(title: str, m) -> bool:
    """True when the numeric range matched at `m` carries an explicit AGE
    qualifier and must NOT be expanded into grades. Grade markers win.
    Fail-open: any error returns False (the range expands, i.e. today's
    behavior), so this can never become a new source of hiding."""
    try:
        span = title[m.start():m.end()]
        # Grade markers are decisive: "3rd-5th", "K-5", "pre-k to 2".
        if _GRADE_MARKER_IN_RANGE_RE.search(span):
            return False
        before = title[:m.start()]
        if _GRADE_WORD_BEFORE_RE.search(before):
            return False
        if _AGE_WORD_BEFORE_RE.search(before):
            return True
        if _AGE_UNIT_AFTER_RE.match(title[m.end():]):
            return True
    except Exception:
        return False
    return False


def _all_grades_in_title(title: Optional[str]) -> List[str]:
    """Return EVERY grade a title names or spans, so the guard can check whether
    ANY matches the family.

    Handles three forms:
      - a single grade ('5th Grade Concert'),
      - a list ('field day for 1st and 2nd graders'), and
      - a RANGE ('K-12', 'Grades K-5', '1st-3rd', '6 to 8') — expanded to every
        grade it covers, so a kid WHOSE GRADE FALLS WITHIN the range matches
        (Hazel's "No classes (... K-12 ...)" lists every grade).
    """
    if not title or not isinstance(title, str):
        return []
    grades = set()
    age_veto = _age_band_veto_enabled()
    age_qual_veto = _age_qualifier_veto_enabled()
    # (A) Grade RANGES — expand to every grade spanned, independent of a single
    # primary grade. The END endpoint must be a DIGIT so "3-K" (a single pre-K
    # token) is never mis-read as a 3->K range; "K-12"/"K-5"/"1st-3rd"/"6 to 8"
    # all qualify.
    for rm in re.finditer(
        r'\b(pre-?k|k|\d{1,2})(?:st|nd|rd|th)?\s*(?:[-–—]|to|through|thru)\s*'
        r'(\d{1,2})(?:st|nd|rd|th)?\b',
        title, re.IGNORECASE,
    ):
        # Age-band veto: "Ages 3-7" / "3-7 yrs" is an AGE range, not a grade
        # range. Expanding it would hide real camp items off in-range kids.
        if age_veto and _is_age_band_match(title, rm.start(), rm.end()):
            continue
        # General age-qualifier veto (the one rule; supersedes the narrow
        # match above once GRADE_AGE_QUALIFIER_VETO is on).
        if age_qual_veto and _range_is_age_qualified(title, rm):
            continue
        lo_r, hi_r = _endpoint_rank(rm.group(1)), _endpoint_rank(rm.group(2))
        if lo_r is None or hi_r is None:
            continue
        lo, hi = sorted((lo_r, hi_r))
        if 0 <= hi - lo <= 14:
            for r in range(lo, hi + 1):
                tok = _rank_to_token(r)
                if tok:
                    grades.add(tok)
    # (B) Single primary grade + any additional digit ordinals listed.
    primary = title_explicit_grade(title)
    if primary is not None:
        grades.add(primary)
        if not ('pre-k' in primary or primary in ('kindergarten', 'nursery')):
            # Additional digit ordinals adjacent to "grad" (the "Nth and Mth
            # graders" list form). 30-char "grad" proximity filters "5th Avenue".
            for m in re.finditer(r'\b(\d{1,2})(?:st|nd|rd|th)\b', title, re.IGNORECASE):
                n = int(m.group(1))
                ctx = title[m.start():min(m.end() + 30, len(title))]
                if re.search(r'grad', ctx, re.IGNORECASE):
                    grades.add(f'{_digit_to_ordinal(n)} grade')
    return list(grades)


# School-LEVEL (division) detection for titles that signal a band but name no
# explicit grade. High-school-only events (Prom, Commencement, Senior X,
# Varsity, college process) routinely carry no "Nth grade" token, so the
# explicit-grade guard above misses them — yet they clearly don't apply to a
# lower- or middle-school family (Samantha R. / Dalton: "Prom 2026" and
# "Class of 2026 Commencement" landed on her 2nd grader). Deliberately narrow
# to the UNAMBIGUOUS high-school vocabulary (no school calls a 2nd grader a
# "senior"). Bare "Middle School" is intentionally NOT matched — the 5th-grade
# boundary varies by school, and explicit "7th Grade ..." titles are already
# caught above.
_HIGH_SCHOOL_RE = re.compile(
    r'\bhigh\s+school\b'
    r'|\bupper\s+school\b'
    r'|\bcommencement\b'
    r'|\bprom\b'
    r'|\bseniors?\b'
    r'|\bfreshman\b|\bsophomore\b'
    r'|\bvarsity\b'
    r'|\bgraduation\s+rehearsal\b'
    r'|\bcollege\s+(?:process|application|admissions?|counsel(?:ing|or)?|essay|fair|night|search)\b',
    re.IGNORECASE,
)

_MIDDLE_SCHOOL_RE = re.compile(r'\bmiddle\s+school\b', re.IGNORECASE)

# Division ABBREVIATIONS — matched CASE-SENSITIVELY on purpose. Dalton-style
# titles say "HS Arch Day" / "MS Students Arrive"; a case-insensitive match
# would also fire on the "Ms."/"Mr." honorific and on "ms"/"hs" buried in
# ordinary words ("items", "Hsieh"), so we require the uppercase token. 'HS'
# -> high, 'MS' -> middle. ('US' for Upper School is intentionally excluded —
# it collides with "US"/United States.)
_DIV_ABBREV_RE = re.compile(r'\b(HS|MS)\b')

# Destination / administrative phrases where a division word names a PLACE you
# go (an office, desk, reception), not a division EVENT. "Middle School Office"
# is a building, not a middle-school happening — it must NOT be level-filtered
# off a lower-school family. Deliberately EXCLUDES gym/library/auditorium/
# cafeteria: those host real division events ("Middle School Band Concert in the
# Auditorium" is a true middle-school event and must still filter).
_SCHOOL_DEST_RE = re.compile(
    r'\b(?:lower|middle|high|upper)\s+school\s+'
    r"(?:office|front\s+desk|main\s+office|reception|nurse(?:'s)?(?:\s+office)?|lobby|entrance|desk)\b",
    re.IGNORECASE,
)


def title_school_level(title: Optional[str]) -> Optional[str]:
    """Return 'high' or 'middle' when the title carries an unambiguous
    division signal, else None.

      high   -> high/upper school, commencement, prom, senior, freshman,
                sophomore, varsity, college process, graduation rehearsal,
                or the 'HS' abbreviation.
      middle -> 'middle school' or the 'MS' abbreviation.

    Used to filter division-specific events off a family whose kids are all
    in a DIFFERENT division (a 1st grader has no business seeing "MS Arch
    Day" or "Prom"). The level is compared against the kid's grade level
    (lower=pre-k..4th, middle=5th-8th, high=9th-12th), so a middle-school
    event is kept for a 5th-8th kid and filtered for a lower/high one.
    Abbreviations are case-sensitive to avoid the 'Ms.' false positive."""
    if not title or not isinstance(title, str):
        return None
    m = _DIV_ABBREV_RE.search(title)
    if m:
        return 'high' if m.group(1) == 'HS' else 'middle'
    # A division word used as a DESTINATION ("Middle School Office") names a
    # place, not a division event. Suppress the level — but only when stripping
    # that phrase leaves NO independent division-event signal, so "High School
    # Office Prom Tickets" still reads 'high' (via 'prom') and "Middle School
    # Band Concert in the Auditorium" still reads 'middle'.
    if _SCHOOL_DEST_RE.search(title):
        stripped = _SCHOOL_DEST_RE.sub(' ', title)
        if not (_HIGH_SCHOOL_RE.search(stripped) or _MIDDLE_SCHOOL_RE.search(stripped)
                or _DIV_ABBREV_RE.search(stripped)):
            return None
    if _HIGH_SCHOOL_RE.search(title):
        return 'high'
    if _MIDDLE_SCHOOL_RE.search(title):
        return 'middle'
    return None


def _grade_token_level(token: Optional[str]) -> Optional[str]:
    """Map a canonical grade token to a coarse school level.
      pre-k / nursery / kindergarten / 1st-4th -> 'lower'
      5th-8th                                   -> 'middle'
      9th-12th                                  -> 'high'
    """
    if not token:
        return None
    if token in ('pre-k', 'nursery', 'kindergarten'):
        return 'lower'
    m = re.match(r'(\d{1,2})(?:st|nd|rd|th)\s+grade$', token)
    if m:
        n = int(m.group(1))
        if n <= 4:
            return 'lower'
        if n <= 8:
            return 'middle'
        return 'high'
    return None


# ---- Rising / incoming next-grade relevance (end-of-year) ----
# At year's end a family is invited to events for the grade their child is
# RISING INTO (e.g. a "Pre-K" welcome for a child currently in nursery/preschool
# who starts pre-k next fall). Strict grade matching wrongly drops those. The
# exception below converts a would-be grade-mismatch DROP into a KEEP — only
# when ALL of: explicit rising/incoming language is present, the named grade is
# the IMMEDIATE NEXT grade of the child's current grade (not the same/lower — so
# a held-back child never pulls in next-grade events), and we're in the
# May-August end-of-year window. Purely additive; it never drops anything.
_RISING_RE = re.compile(
    r'\b(?:rising|incoming)\b'
    r'|\bnext\s+(?:school\s+)?year\b'
    r'|\b(?:families|students|kids|children)\s+(?:entering|joining|starting)\b'
    r'|\bentering\b'
    r'|\bnew\s+(?:families|students|parents|kids|children)\b'
    r'|\b(?:welcome|orientation)\b'
    r'|\bclass\s+of\s+20\d{2}\b'
    # Academic-YEAR range ("2026-2027", "2026-27", "2026/2027", en/em dash) —
    # the "for next school year" signal in placement/registration items. Only
    # corroborating: the exception still requires the named grade to be EXACTLY
    # cur+1 and today in the May-Aug window, so a year range alone never fires.
    # (Meg Vlasto: "Eddie's 7th grade placements for 2026-2027".)
    r'|\b20\d{2}\s*[-–—/]\s*(?:20)?\d{2}\b',
    re.IGNORECASE,
)

# School-wide closures / no-classes / all-division logistics apply to EVERY kid
# regardless of grade, so the grade-mismatch guard must NEVER hide them. (Hazel,
# 2026-06-02: "No classes — Clerical Day (3-K, Pre-K, ... K-12, District 75)" was
# hidden because "Pre-K" didn't match her grade.) High-precision: calendar
# closures + explicit all-division markers. Grade-specific items (a "5th Grade
# Band Concert") match none of these and stay grade-gated.
_ALL_SCHOOL_KEEP = re.compile(
    r'\bno\s+(?:classes|school)\b'
    r'|\bschools?\s+closed\b'
    r'|\bclosed\s+for\b'
    r'|\bclerical\s+day\b'
    r'|\b(?:winter|spring|summer|thanksgiving|fall|holiday)\s+(?:break|recess)\b'
    r'|\bsnow\s+day\b'
    r'|\bdelayed\s+opening\b'
    r'|\ball[\s-]school\b'
    r'|\ball\s+divisions?\b'
    r'|\bdistrict[\s-]?wide\b'
    r'|\bk\s*[-–—]\s*12\b',
    re.IGNORECASE,
)


def _grade_token_rank(token: Optional[str]) -> Optional[int]:
    """Fine ordinal rank for the grade-progression check.
      nursery=-2, pre-k=-1, kindergarten=0, '1st grade'=1 ... '12th grade'=12."""
    if not token:
        return None
    if token == 'nursery':
        return -2
    if token == 'pre-k':
        return -1
    if token == 'kindergarten':
        return 0
    m = re.match(r'(\d{1,2})(?:st|nd|rd|th)\s+grade$', token)
    return int(m.group(1)) if m else None


# ---- Program-LEVEL detection (NYC early-childhood + K-12), for the
# attribution grade-level veto (2026-07-08). This is SEPARATE from
# title_explicit_grade above: that one is tuned for the grade-mismatch FILTER
# and deliberately does NOT recognize NYC "3K"/"4K"/"UPK" program names (they'd
# be a false-positive minefield in filter titles). The veto needs those program
# names because the anchor case is a "3K registration" item mis-tagged to a
# non-3K-age sibling. We keep the two concerns in separate functions so the
# filter's behavior is byte-identical.
#
# Rank convention MATCHES DailyNest's children.grade integers exactly, so a token
# can be compared straight against a kid's stored grade int:
#   3K  -> -2   (DailyNest "Daycare or preschool")
#   Pre-K / 4K / UPK -> -1
#   K / Kindergarten -> 0
#   Nth grade -> N
# "3K" is the NYC three-year-old program; DailyNest has no dedicated -3 label
# other than "Not in school yet", so 3K families register their child at -2.

# 3K: "3K", "3-K", "3 K", "three-year-old program" is out of scope (too loose).
_RE_3K = re.compile(r'\b3[\s\-]?k\b(?!\w)', re.IGNORECASE)
# 4K / UPK (universal pre-K) — the four-year-old program. Pre-K also lands here.
_RE_4K = re.compile(r'\b4[\s\-]?k\b(?!\w)|\bupk\b', re.IGNORECASE)


def program_level_rank(text: Optional[str]) -> Optional[int]:
    """Return the DailyNest grade-int rank of the program LEVEL a piece of text
    names, or None when it names no unambiguous level.

    Most specific first so "3K" never collapses into a bare "K" match:
      3K / 3-K                       -> -2
      4K / UPK                       -> -1
      pre-k / pre-kindergarten       -> -1
      kindergarten (or bare 'K' via title_explicit_grade path) -> 0
      nursery                        -> -2
      'Nth grade' / 'fifth grade'    -> N

    Deterministic, reads no env. Used only by the attribution grade-level veto."""
    if not text or not isinstance(text, str):
        return None
    if _RE_3K.search(text):
        return -2
    if _RE_4K.search(text):
        return -1
    # Fall back to the filter's grade detector for pre-k / kindergarten /
    # nursery / 'Nth grade'. It already canonicalizes those; convert to a rank.
    tok = title_explicit_grade(text)
    if tok is not None:
        return _grade_token_rank(tok)
    return None


# Sentinel returned by kid_grade_rank for a kid who is explicitly NOT ENROLLED
# ("Not in school yet", DailyNest grade -3). Distinct from None: None means "we
# couldn't rank this grade, stay conservative" (don't claim a contradiction),
# whereas NOT_ENROLLED is a KNOWN state that CONTRADICTS any real program level.
# The anchor case needs this: Spencer (-3) tagged on a 3K item is a genuine
# contradiction — he isn't in school — so the veto must be free to move it off
# him, while a kid whose grade we simply can't parse is left alone.
NOT_ENROLLED = 'not_enrolled'


_STORED_INT_RE = re.compile(r'-?\d+')


def coerce_stored_grade(raw):
    """Normalise a raw children.grade value to what the app has always seen.

    The column holds a mix: an integer (-3..12) or free text ('1st', 'Pre-K').
    SQLite's INTEGER affinity returned an int for the first and a str for the
    second. On Postgres the column is TEXT (migration 0059), so a stored 3
    comes back as '3' and '-1' as '-1' -- and several readers branch on
    isinstance(x, int) (and one regex once read str(-1) as grade 1). This
    maps digit-shaped values back to int and leaves every other value alone
    (None stays None, '' stays '', '1st' stays '1st'), so both backends hand
    readers identical values.
    """
    if raw is None or isinstance(raw, bool) or isinstance(raw, int):
        return raw
    if isinstance(raw, float):
        return int(raw) if raw == int(raw) else raw
    if isinstance(raw, str):
        s = raw.strip()
        if _STORED_INT_RE.fullmatch(s):
            return int(s)
    return raw


def kid_grade_rank(raw):
    """Rank of a registered kid's stored grade, matching program_level_rank's
    integer scale (so the two are directly comparable in the veto).

    Accepts the raw children.grade value in either form:
      - the legacy INTEGER column (-3..12);
      - a free-form label string ('Pre-K', 'kindergarten', '5th grade',
        'nursery', 'Daycare or preschool', 'Not in school yet').
    The DailyNest -2 slot is "Daycare or preschool", where NYC 3K families
    register, so it ranks -2 (== a "3K" program level).

    Returns:
      an int rank (-2..12) for a rankable grade level,
      NOT_ENROLLED for grade -3 / "not in school yet" (a KNOWN non-level),
      None when the value is empty or unparseable (unknown — stay conservative).
    """
    if raw is None:
        return None
    # Bare int (or int-in-string): the legacy grade column path.
    try:
        n = int(str(raw).strip())
        if n == -3:
            return NOT_ENROLLED
        if -2 <= n <= 12:
            return n
        return None  # out-of-range -> unknown
    except (TypeError, ValueError):
        pass
    s = str(raw).strip().lower()
    if not s:
        return None
    if 'not in school' in s or 'not-in-school' in s:
        return NOT_ENROLLED
    if 'daycare' in s or 'preschool' in s or 'nursery' in s:
        return -2
    tok = _normalize_grade_token(s)
    return _grade_token_rank(tok) if tok else None


def _rising_grade_exception(title: str, description: Optional[str],
                            eff_grades: Iterable[str],
                            grades_named: Iterable[str],
                            now_month: Optional[int] = None,
                            now_day: Optional[int] = None) -> bool:
    """True when a named grade is exactly ONE step above a current grade and we
    should KEEP an otherwise grade-mismatched event because the child is rising
    into it. Bounded to the May-Aug end-of-year window. Two tiers:
      - Explicit rising/incoming/welcome/orientation/new-families/"class of 20XX"
        LANGUAGE present -> keep anywhere in the window.
      - NO such language, but SCHOOL IS OUT (on/after ~June 10) -> keep anyway:
        once school ends, a next-grade notice ("Pre-K ...") can no longer be
        about the current cohort, so it's the rising child's next year.
    now_month/now_day injectable for deterministic tests. Additive: only ever
    turns a would-be DROP into a keep."""
    try:
        from datetime import datetime as _dt
        _now = _dt.now()
        month = now_month if now_month is not None else _now.month
        day = now_day if now_day is not None else _now.day
        if month not in (5, 6, 7, 8):
            return False
        cur = {r for g in eff_grades for r in [_grade_token_rank(g)] if r is not None}
        nxt = {r for g in grades_named for r in [_grade_token_rank(g)] if r is not None}
        if not any((c + 1) in nxt for c in cur):   # strictly the NEXT grade
            return False
        text = f"{title or ''} {description or ''}"
        if _RISING_RE.search(text):
            return True
        # No explicit rising language: keep only once school is OUT (~Jun 10+),
        # when a next-grade event can no longer be about the current cohort.
        return month in (7, 8) or (month == 6 and day >= 10)
    except Exception:
        return False


def resolve_grade_to_single_kid(grade_token, kid_grades):
    """Map a canonical grade token to the ONE registered kid in that grade.
    Used by the Area 4 grade-proximity re-route.

      name -> exactly one registered kid is in that grade
      ''   -> a real grade that matches ZERO registered kids
      None -> 2+ kids match (ambiguous) OR inputs unusable

    The caller decides what to do: re-route only to a real `name`; never treat
    '' as a Family-demote signal here (that belongs to the hide guards)."""
    tok = _normalize_grade_token(grade_token) if grade_token else None
    if not tok or not kid_grades:
        return None
    matches = []
    for name, raw in kid_grades.items():
        if _normalize_grade_token(raw) == tok:
            nm = (name or '').strip()
            if nm:
                matches.append(nm)
    if len(matches) == 1:
        return matches[0]
    if not matches:
        return ''
    return None  # ambiguous


# ---- FIX 2: abstain on a STALE, UNCONFIRMED grade (2026-08-03) ----
# Measured three-way replay of the same 107 hidden rows through the real guard
# with real child records: stale-as-stored -> 94 stay hidden; stale + 1 bump ->
# 80 stay hidden (rescues 14 but NEWLY hides 7, concentrated on the Pre-K/K
# cohort where a repeated year is most common); ABSTAIN -> 0 stay hidden.
# Abstain strictly dominates because it is KEEP-ONLY: it can never introduce a
# hide, whatever the staleness predicate turns out to catch.
#
# Do NOT reintroduce "bump the grade by one and re-judge". The hypothesis that
# a higher grade is more exclusionary on range-shaped items was REFUTED:
# _all_grades_in_title("Grades 3-8") expands to the whole set and matching is a
# set intersection, so an item spanning both the stale and the bumped grade
# matches either way.
#
# The school year rolls at Aug 20, the same boundary the dashboard's
# grade-advance prompt uses (web_server._grade_advance_prompts). A kid's grade
# is FRESH when the newest provenance stamp we hold for it lands on or after
# that boundary, and CONFIRMED when the parent's own grade_confirmed_at does.
_SCHOOL_YEAR_START = (8, 20)

# Provenance for "when was this kid's grade last known good", newest wins:
#   grade_confirmed_at — the parent said so (Settings edit, or answering the
#                        September prompt either way). This is CONFIRMATION.
#   grade_advanced_at  — the September batch bumped it for the new year. Makes
#                        the value current-year by construction, but it is our
#                        guess, not hers, so it is freshness without confirmation.
#   created_at         — the row was written, i.e. the grade was typed then.
_GRADE_FRESHNESS_STAMPS = ('grade_confirmed_at', 'grade_advanced_at', 'created_at')


def _parse_stamp(raw):
    """Parse a SQLite/ISO timestamp to a datetime, or None. Accepts
    'YYYY-MM-DD HH:MM:SS', ISO 'YYYY-MM-DDTHH:MM:SS...', and bare dates."""
    from datetime import datetime as _dt
    s = str(raw or '').strip()
    if not s:
        return None
    s = s.replace('T', ' ')
    for fmt, width in (('%Y-%m-%d %H:%M:%S', 19), ('%Y-%m-%d', 10)):
        try:
            return _dt.strptime(s[:width], fmt)
        except (ValueError, TypeError):
            continue
    return None


def school_year_start(now=None):
    """Start of the school year `now` falls in (Aug 20 boundary)."""
    from datetime import datetime as _dt
    now = now or _dt.now()
    m, d = _SCHOOL_YEAR_START
    year = now.year if (now.month, now.day) >= (m, d) else now.year - 1
    return _dt(year, m, d)


def stale_unconfirmed_kid_names(children, now=None) -> set:
    """Lowercased names of the kids whose stored grade is STALE (no provenance
    stamp inside the current school year) AND UNCONFIRMED (the parent has not
    stamped grade_confirmed_at inside it either).

    A child dict with no parseable stamp at all — a plain-string children list,
    a synthetic record, a row written before the columns existed — counts as
    stale. That is the fail-open direction: the only consequence of being in
    this set is that the grade-mismatch guard KEEPS the item.

    Pure + deterministic; `now` is injectable for tests. Reads no env: the flag
    is read once, inside apply_grade_mismatch_guard."""
    out = set()
    try:
        start = school_year_start(now)
        for c in (children or []):
            if isinstance(c, str):
                nm, stamps = c, {}
            elif isinstance(c, dict):
                nm, stamps = (c.get('name') or ''), c
            else:
                continue
            nm = (nm or '').strip().lower()
            if not nm:
                continue
            confirmed = _parse_stamp(stamps.get('grade_confirmed_at'))
            if confirmed is not None and confirmed >= start:
                continue  # parent confirmed this season — full strength
            newest = None
            for key in _GRADE_FRESHNESS_STAMPS:
                dt = _parse_stamp(stamps.get(key))
                if dt is not None and (newest is None or dt > newest):
                    newest = dt
            if newest is not None and newest >= start:
                continue  # grade value dates from this school year — not stale
            out.add(nm)
    except Exception as e:
        print(f"[grade-staleness] scan failed, no abstain (non-fatal): {e}")
        return set()
    return out


def _staleness_abstain_enabled() -> bool:
    """Stale-grade abstain (2026-08-03). DEFAULT OFF — flip on with
    GRADE_STALENESS_ABSTAIN=1/true/yes/on. Read at call time. OFF is
    byte-identical: the guard drops the stale set on the floor."""
    return os.environ.get('GRADE_STALENESS_ABSTAIN', '').strip().lower() in (
        '1', 'true', 'yes', 'on')


def _named_failopen_enabled() -> bool:
    """Named-kid grade fail-open (Area 1, 2026-06-04). ON by default; flip off
    without a redeploy with GRADE_GUARD_NAMED_FAILOPEN=0/false/no/off. Read at
    call time so a Render env flip takes effect on the next digest. Gates all
    three guard call sites uniformly (parser 6b pre-attribution, parser 6d
    per-kid, main.py canonical)."""
    v = os.environ.get('GRADE_GUARD_NAMED_FAILOPEN', '')
    return v.strip().lower() not in ('0', 'false', 'no', 'off')


def include_gradeless_kid_names(kid_grades: Dict[str, str], children) -> Dict[str, str]:
    """Add every registered child's name to kid_grades, mapped to '' when that
    child has no grade on file. The call sites build kid_grades with an `if g:`
    filter, so a grade-less kid was ABSENT from the map entirely — invisible to
    the named-kid fail-open, and her own rows fell through to the household
    grade union (a SIBLING's grade) and were hidden.

    Keep-only by construction: '' does not normalize (_normalize_grade_token and
    _normalize_grade_token_rescue both return None), so the name lands in
    known_kid_names but never in norm_kid_grades or rescue_kid_tokens. Mutates
    and returns kid_grades. No-op when the named-kid fail-open itself is off
    (GRADE_GUARD_NAMED_FAILOPEN) — the namelist only feeds that fail-open, so
    with the parent off this can never change an outcome."""
    if not _named_failopen_enabled():
        return kid_grades
    try:
        for c in (children or []):
            nm = ((c.get('name') or '') if isinstance(c, dict) else '').strip()
            if nm and nm not in kid_grades:
                kid_grades[nm] = ''
    except Exception as e:                              # noqa: BLE001
        print(f"[grade-namelist] skipped (non-fatal): {e}")
    return kid_grades


def apply_grade_mismatch_guard(
    items: List[Dict],
    registered_grades: Iterable[str],
    item_kind: str = 'event',
    kid_grades: Optional[Dict[str, str]] = None,
    kid_schools: Optional[Dict[str, str]] = None,
    stale_grade_kids: Optional[Iterable[str]] = None,
):
    """When an item's title (events) or task (actions) names a grade
    that doesn't match ANY registered grade, FILTER THE ITEM OUT of
    the normal digest body — but RETURN it as a 'filtered' item so the
    caller can persist it with hidden_at + hidden_reason and render it
    in the digest's "We hid the following items..." footer.

    Returns: (kept, filtered) tuple of lists.
      kept     -> items that should appear in the normal digest body
      filtered -> items that got dropped. Each carries _filter_reason
                  so the persistence layer can store it as hidden_reason
                  on the DB row.

    When registered_grades is empty we can't judge mismatches, so the
    guard is a no-op: returns (items, []).

    kid_grades makes the check SCHOOL-AWARE. It maps a kid's name (any case)
    to that kid's grade. When provided and an item is attributed to a SPECIFIC
    registered kid (via item['child_name'] or item['child']), the item is
    judged against THAT kid's grade ALONE — not the union of all kids' grades.
    This stops a sibling at a DIFFERENT school from rescuing an out-of-grade
    event onto the wrong kid (Samantha R.: a Dalton "1st Grade" notice tagged
    to 2nd-grader Benny was kept only because Addie, at ECFS, is in 1st).
    Items tagged 'Family' / unattributed, or to a kid with no grade on record,
    keep the union behavior. kid_grades=None reproduces the old behavior
    exactly (backward-compatible).

    stale_grade_kids is the set of kid names (any case) whose stored grade is
    stale + unconfirmed — build it with stale_unconfirmed_kid_names(children).
    Honored ONLY when GRADE_STALENESS_ABSTAIN is on; otherwise it is ignored
    and behavior is byte-identical. When honored, the guard hides an item only
    if that item is attributed to exactly ONE registered kid whose grade the
    parent has confirmed this school year. Everything else — an item tagged to
    a stale kid, tagged 'Family', unattributed, tagged to multiple kids, or
    tagged to a name we don't recognize — ABSTAINS (keeps), because those are
    all judged against a grade (or a union of grades) we have no current
    evidence for. Keep-only: this branch can never hide anything.

    item_kind controls which field carries the title text:
      'event'         -> item['title']
      'action' / *    -> item['task']

    Side effect: stdout log line per filtered item so the audit trail
    is visible in Render logs even if the footer rendering is off.
    """
    if not items:
        return list(items), []
    normalized_registered = {
        norm
        for raw in (registered_grades or [])
        for norm in [_normalize_grade_token(raw)]
        if norm
    }
    if not normalized_registered:
        return list(items), []

    registered_levels = {
        lvl
        for tok in normalized_registered
        for lvl in [_grade_token_level(tok)]
        if lvl
    }

    # Normalize the per-kid grade map (name -> canonical token). Only kids
    # with a parseable grade are usable; others fall back to the union.
    # known_kid_names holds EVERY registered name (even those whose grade we
    # couldn't parse) so the named-kid fail-open can recognize them.
    norm_kid_grades: Dict[str, str] = {}
    known_kid_names: set = set()
    if kid_grades:
        for raw_name, raw_grade in kid_grades.items():
            name = (raw_name or '').strip().lower()
            if name:
                known_kid_names.add(name)
            tok = _normalize_grade_token(raw_grade)
            if name and tok:
                norm_kid_grades[name] = tok
    named_failopen = _named_failopen_enabled()

    # Stale-grade abstain (2026-08-03). One flag read, at call time; OFF drops
    # the caller's set on the floor so the guard is byte-identical.
    stale_kids: set = set()
    if stale_grade_kids and _staleness_abstain_enabled():
        stale_kids = {(n or '').strip().lower() for n in stale_grade_kids if n}
        stale_kids.discard('')

    # Sibling-rescue map: every registered kid's DISPLAY name -> rescue token.
    # Uses the rescue normalizer (parses legacy -1/-2 ints too) so pre-K and
    # nursery kids are matchable. Used only to reattribute — never to hide.
    rescue_kid_tokens = []
    if kid_grades:
        for raw_name, raw_grade in kid_grades.items():
            disp = (raw_name or '').strip()
            tok = _normalize_grade_token_rescue(raw_grade)
            if disp and tok:
                rescue_kid_tokens.append((disp, tok))
    norm_kid_schools = {
        (n or '').strip().lower(): (s or '').strip().lower()
        for n, s in (kid_schools or {}).items()}

    # 2026-07-17 coverage audit: schedule changes carry their text in
    # 'change' — before this, a "5th Grade Early Dismissal" schedule change
    # reached a 1st-grade-only family untouched while the same text as an
    # event or action was filtered.
    if item_kind == 'schedule_change':
        title_field = 'change'
    else:
        title_field = 'title' if item_kind == 'event' else 'task'
    kept: List[Dict] = []
    filtered: List[Dict] = []

    for it in items:
        title = (it.get(title_field) or '').strip()
        if not title:
            kept.append(it)
            continue

        # School-wide closure / no-classes / all-division logistics apply to
        # EVERY kid regardless of grade — never hide them on a grade mismatch.
        if _ALL_SCHOOL_KEEP.search(title):
            kept.append(it)
            continue

        # Resolve the grades/levels this item is judged against. Default to the
        # household union; narrow to the attributed kid alone when we know that
        # kid's grade (so a sibling at another school can't rescue it).
        eff_grades = normalized_registered
        eff_levels = registered_levels
        if known_kid_names:
            attributed = (it.get('child_name') or it.get('child') or '').strip().lower()
            is_named = bool(attributed) and attributed not in ('family', 'both', 'unknown')
            if is_named and attributed in norm_kid_grades:
                tok = norm_kid_grades[attributed]
                eff_grades = {tok}
                _lvl = _grade_token_level(tok)
                eff_levels = {_lvl} if _lvl else set()
            elif is_named and named_failopen and attributed in known_kid_names:
                # Named, REGISTERED kid whose own grade we can't parse. Judging
                # this row against a SIBLING's grade is a guess — and a wrong
                # guess silently hides a row that NAMES this child. Fail open.
                kept.append(it)
                continue
            elif is_named and named_failopen and ',' in attributed:
                # CM-4 (2026-07-06): multi-kid attribution ('benjamin,jonah').
                # The exact-match branches above never fire on a comma value, so
                # it used to fall through and get judged against the household
                # grade union — which can hide a row that NAMES a kid whose OWN
                # grade we can't parse. If ANY named part is a registered kid
                # with an unparseable grade, fail open (same rationale as the
                # single named-kid case). All-parseable comma values fall
                # through to the union, unchanged.
                _parts = [p.strip() for p in attributed.split(',') if p.strip()]
                if any(p in known_kid_names and p not in norm_kid_grades
                       for p in _parts):
                    kept.append(it)
                    continue

        # Stale-grade abstain. Hiding requires CURRENT evidence about exactly
        # the kid the item is about: one registered kid, whose grade the parent
        # confirmed this school year. Anything else is judged against a grade
        # (or a union) we can't stand behind, so we keep. Placed after the
        # effective-grade resolution so it covers BOTH the explicit-grade path
        # and the school-level (division) path below.
        if stale_kids:
            _attr = (it.get('child_name') or it.get('child') or '').strip().lower()
            _parts = [p.strip() for p in _attr.split(',') if p.strip()]
            _one_confirmed_kid = (
                len(_parts) == 1
                and _parts[0] in norm_kid_grades
                and _parts[0] not in stale_kids
            )
            if not _one_confirmed_kid:
                kept.append(it)
                continue

        grades_named = _all_grades_in_title(title)
        if not grades_named:
            # No explicit grade named. Catch clearly-out-of-band events
            # (high-school-only: Prom, Commencement, Senior X, Varsity,
            # college process) that the kid's level could not include.
            level = title_school_level(title)
            if level and eff_levels and level not in eff_levels:
                it['_filter_reason'] = 'grade_mismatch'
                filtered.append(it)
                print(
                    f"[grade-mismatch filter] dropping {item_kind} "
                    f"(school_level={level}) title={title!r} "
                    f"levels={sorted(eff_levels)}"
                )
                continue
            kept.append(it)
            continue
        # When the title lists multiple grades and AT LEAST ONE matches
        # the effective grade(s), keep — Jack belongs in the
        # "1st and 2nd graders" field day.
        if any(g in eff_grades for g in grades_named):
            kept.append(it)
            continue
        # Rising/incoming exception (end-of-year): keep an event for the grade
        # the child is ABOUT TO ENTER (immediate next grade) when the text says
        # so. Converts this would-be drop into a keep; never the reverse.
        if _rising_grade_exception(title, it.get('description'), eff_grades, grades_named):
            print(
                f"[grade rising-exception] keeping {item_kind} "
                f"title={title!r} (rising into {sorted(grades_named)} "
                f"from {sorted(eff_grades)})"
            )
            kept.append(it)
            continue
        # Sibling-grade rescue (2026-07-18, Lucie pre-K incident): the named
        # grade misses the ATTRIBUTED kid but IS a registered sibling's grade.
        # That means the attribution was wrong, not the event — reattribute to
        # the matching kid(s) and KEEP. Hiding here buried Lucie's entire
        # pre-K phase-in schedule under Jack's pill.
        if rescue_kid_tokens and _sibling_rescue_enabled():
            attributed_disp = (it.get('child_name') or it.get('child') or '').strip()
            attributed_school = norm_kid_schools.get(attributed_disp.lower(), '')

            def _rescuable(disp, tok):
                if tok not in grades_named:
                    return False
                # Entry-program grades rescue unconditionally; digit grades
                # only with same-school proof (Samantha R. anchor: no
                # cross-school hop for a "1st Grade" notice).
                if tok in _ENTRY_LEVEL_TOKENS:
                    return True
                sib_school = norm_kid_schools.get(disp.strip().lower(), '')
                if sib_school and attributed_school and sib_school == attributed_school:
                    return True
                # GRADE_SIBLING_RESCUE_SCHOOL_TEXT (default OFF): a
                # multi-school family's own attributed-kid school is not
                # reliable proof when the item's TEXT directly names the
                # sibling's school instead (Morgan Sartin: "Durham
                # Intermediate School" in the title, Brady registered
                # there, Harrison wrongly attributed and at a different
                # school entirely). Additive to the check above, not a
                # replacement -- a generic notice naming no school in its
                # own text still falls through unrescued.
                if sib_school and _sibling_rescue_school_text_enabled():
                    blob = f"{title} {it.get('description') or ''}"
                    if _school_named_in_text(sib_school, blob):
                        return True
                return False

            matches = sorted({disp for disp, tok in rescue_kid_tokens
                              if _rescuable(disp, tok)})
            if matches and matches != [attributed_disp]:
                new_attr = ','.join(matches)
                it['child_name'] = new_attr
                if 'child' in it:
                    it['child'] = new_attr
                it['_routing_source'] = 'grade_sibling_rescue'
                kept.append(it)
                print(
                    f"[grade sibling-rescue] reattributing {item_kind} "
                    f"title={title!r} {attributed_disp!r} -> {new_attr!r} "
                    f"(grade match {sorted(grades_named)})"
                )
                continue

        # All named grades miss the effective grade(s). Filter out.
        it['_filter_reason'] = 'grade_mismatch'
        filtered.append(it)
        print(
            f"[grade-mismatch filter] dropping {item_kind} "
            f"title={title!r} grades_named={grades_named} "
            f"against={sorted(eff_grades)}"
        )

    return kept, filtered
