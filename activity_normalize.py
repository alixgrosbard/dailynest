"""activity_normalize.py

Deterministic activity_type UPGRADE for items the extraction model left
ambiguous (Area 1, 2026-06-04).

Problem this solves: activity_type is assigned solely by the extraction LLM.
For terse camp-milestone subjects ("Camp Opens", "Southampton camps start",
"First session begins") the model often tags them 'other'/'admin'/'commerce'.
Those ambiguous tags fall through family_filters.deterministic_verdict to the
residue LLM, whose prompt explicitly DROPS "vague, uninformative fragments"
(e.g. "First week", "Term 2 starts") — silently hiding a real camp milestone.

This module ONLY upgrades a missing/ambiguous activity_type to a recognized
kid category (so it hits the _KID_KEEP_ACTIVITY_TYPES fence and is never sent
to the vague-fragment LLM). It NEVER overrides a category the model already
chose confidently (school/sports/arts/academic/kid_party/camp/religious).

Precision over recall: we anchor on camp SESSION/MILESTONE vocabulary, not a
bare \\bcamp\\b (which would rescue "Boot camp fitness", "Camp store sale",
"Camp registration save $50"). A promo negative-guard excludes commerce/sale
language even when a session word is present.
"""

from __future__ import annotations

import re
from typing import Optional

# activity_type values we treat as "not a confident kid category" and therefore
# eligible to upgrade. Anything else is left untouched.
_AMBIGUOUS = {'', 'other', 'admin', 'commerce', 'other_social', 'fundraising',
              'unknown', 'general', 'misc'}

# A camp upgrade requires BOTH a 'camp' token AND an operational-milestone word
# in the title. Requiring co-occurrence (not a single bare-noun or context-free
# 'session' alternative) is what keeps adult/promo rows out: "Pilates session 2",
# "Final session of our masterclass", "Visiting Day spa package", "Summer camp
# guide 2026", "Summer camp enrollment now open" all FAIL (no camp+milestone).
# Matches camp/camps AND camper/campers ("New Camper Orientation" was silently
# dropped because \bcamps?\b stops at "camp"). Safe because is_camp_title still
# requires a _CAMP_MILESTONE (or week-num) alongside it and excludes _CAMP_PROMO_NEG
# first, so "Camper gear sale" / "Camper sign-ups now open" stay out.
_CAMP_WORD = re.compile(r'\bcamp(?:er)?s?\b', re.IGNORECASE)
# Operational milestones ONLY. Deliberately EXCLUDES bare 'open'/'enrollment'/
# 'register'/'reserve'/'guide' (marketing CTA language) so a camp marketing blast
# is not rescued; "Camp Opens" still matches via 'opens'.
_CAMP_MILESTONE = re.compile(
    r'\b(?:opens|opening|starts|starting|start|begins|beginning|begin|'
    r'first\s+day|last\s+day|drop[\s-]?off|drops?\s+off|pick[\s-]?up|pickups?|'
    r'session|sessions|orientation|visiting\s+day|closes|ends|resumes|'
    r'packing\s+list|move[\s-]?in)\b', re.IGNORECASE)

# Commerce / promo language that disqualifies a camp upgrade even if a session
# word is present. "Camp store sale", "Camp registration save $50", "20% off",
# "Boot camp fitness", "Camp merch shop". (Soft enrollment language like
# "enrollment now open" is intentionally NOT here — a parent may want it.)
_CAMP_PROMO_NEG = re.compile(
    r'\bboot\s*camp\b'
    r'|\bcamp\s+store\b|\bgift\s+shop\b|\bmerch\b|\bstore\s+(?:is\s+)?open\b'
    r'|\bsale\b|\bsave\s*\$|\$\d+\s*off\b|\b\d+%\s*off\b|\bdiscount\b|\bcoupon\b'
    r'|\bpromo\b|\bbogo\b|\bfitness\b|\bworkout\b|\bgym\b|\bwebinar\b',
    re.IGNORECASE,
)

# Religious-school start/season vocabulary (parity with camp for faith programs).
_RELIGIOUS_RE = re.compile(
    r'\bhebrew\s+school\b|\bsunday\s+school\b|\breligious\s+school\b'
    r'|\byouth\s+group\b|\bccd\b|\bsunday\s+sessions?\b',
    re.IGNORECASE,
)


def normalize_activity_type(title: Optional[str], current: Optional[str]) -> Optional[str]:
    """Return an upgraded activity_type, or `current` unchanged.

    - If `current` is already a confident kid category, return it untouched.
    - Else, if the title looks like a camp milestone (and is NOT promo/commerce),
      return 'camp'.
    - Else, if the title looks like a religious-school item, return 'religious'.
    - Else return `current` unchanged (so genuine junk still reaches the LLM).
    """
    cur = (current or '').strip().lower()
    if cur not in _AMBIGUOUS:
        return current  # never override a confident category
    t = title or ''
    if not t.strip():
        return current
    if (_CAMP_WORD.search(t) and _CAMP_MILESTONE.search(t)
            and not _CAMP_PROMO_NEG.search(t)):
        return 'camp'
    if _RELIGIOUS_RE.search(t):
        return 'religious'
    return current


# High-precision NON-camp markers: titles that are unambiguously a school /
# synagogue / fundraiser event, never a camp activity. Deliberately tiny and
# specific (false-negative biased) so a genuine camp row is NEVER demoted — the
# founder's stated risk. Seeded from the live over-tags ('Community Conversation
# about AI', 'All School Shabbat Dinner') plus a few unmistakable non-camp event
# types. Grow only with confirmed over-tags.
_NONCAMP_OVERTAG_RE = re.compile(
    r'\bshabbat\b|\bcommunity conversation\b|\ball[\s-]?school\b'
    r'|\bpta\b|\bpto\b|\bgala\b|\bfundraiser\b|\bauction\b'
    r'|\bboard meeting\b|\btown hall\b|\bcurriculum night\b'
    r'|\bback[\s-]?to[\s-]?school night\b',
    re.IGNORECASE,
)


# Activity + camp program names ("Summer Camp", "Chess Camp", "Day Camp"), the
# form real camps relayed through generic platforms (Fastbreak/dashplatform,
# Veracross school camps, NORY, Asphalt Green) use — their SENDER domain doesn't
# say 'camp', so the sender signal misses them, but the TITLE is unambiguous.
_CAMP_TITLE_STRONG = re.compile(
    r'\b(?:summer|day|sleepaway|overnight|vacation|sports|multi-?sport|chess|art|'
    r'tennis|soccer|basketball|football|baseball|softball|cheer|fashion|robotics|'
    r'stem|coding|gymnastics|swim|sailing|circus|cooking|nature|adventure|music|'
    r'theat(?:er|re)|dance|science)\s+camps?\b', re.IGNORECASE)
_CAMP_WEEK_NUM = re.compile(r'\bweek\s*\d', re.IGNORECASE)


def is_camp_title(title: Optional[str]) -> bool:
    """High-precision: does the TITLE itself identify a camp? Catches camps relayed
    through non-camp senders, WITHOUT trusting the corrupted activity_type column
    and WITHOUT the broad logistics false-keeps (a bare 'pick-up'/'drop-off' is NOT
    enough — the word 'camp' must be present). Excludes promo/commerce ('Camp store
    sale', 'Boot camp fitness'). Used by the render-stage camp carve-outs alongside
    the camp-SENDER signal."""
    t = title or ''
    if not t.strip():
        return False
    if _CAMP_PROMO_NEG.search(t):
        return False
    # 1. activity/season + 'camp' program name ("Flag Football Summer Camp")
    if _CAMP_TITLE_STRONG.search(t):
        return True
    # 2. 'camp' + an operational milestone ("Camp Opens", "East Hampton Camp End")
    if _CAMP_WORD.search(t) and _CAMP_MILESTONE.search(t):
        return True
    # 3. 'camp' + a week number ("Camp Week 1 Ends", "CGPS Camp34 Week 3")
    if _CAMP_WORD.search(t) and _CAMP_WEEK_NUM.search(t):
        return True
    return False


# Generic words that don't distinguish one camp from another — skipped when
# checking whether a title already names the camp.
_CAMP_LABEL_GENERIC = {'camp', 'camps', 'day', 'country', 'the', 'of', 'at',
                       'and', 'summer', 'club', 'academy', 'kids', 'school'}
_TRAILING_CAMP_RE = re.compile(r'\s*\bcamps?\b\s*$', re.IGNORECASE)


def camp_label_from_sender(sender: Optional[str]) -> Optional[str]:
    """A short, human camp name from the sender's DISPLAY name, or None.

    'Hampton Country Day Camp <fun@...>' -> 'Hampton Country Day'
    'Camp Vega <mayu@...>'               -> 'Camp Vega'  (leading 'Camp' kept)
    'Mohawk Day Camp via CampSite <...>' -> 'Mohawk Day'
    'PS 9 Parents <news@ps9school.org>'  -> None          (no 'camp' in the name)

    Only returns a label when the display name actually NAMES a camp (contains
    'camp'), so we never prefix a non-camp sender. Strips only a TRAILING 'Camp'
    word and any 'via <relay>' suffix."""
    disp = re.split(r'<', sender or '', 1)[0].strip().strip('"').strip()
    if not disp or 'camp' not in disp.lower():
        return None
    try:
        from camp_detection import display_name_is_person_role
        if display_name_is_person_role(disp):
            return None
    except Exception:
        pass
    disp = re.split(r'\s+via\s+', disp, 1)[0].strip()
    label = _TRAILING_CAMP_RE.sub('', disp).strip()
    return label or disp


def enrich_camp_title(title: Optional[str], sender: Optional[str]) -> Optional[str]:
    """Prefix a bare camp theme-day title with the camp's name so a parent with
    kids at multiple camps knows which is which: 'World Cup Jersey Day' ->
    'Hampton Country Day World Cup Jersey Day'. Returns the title unchanged when
    the sender isn't a named camp, or when the title already names the camp
    (avoids 'Ramapo ... Ramapo Spirit Day'). Render-time only, idempotent."""
    t = title or ''
    if not t.strip():
        return title
    label = camp_label_from_sender(sender)
    if not label:
        return title
    # Camp-identity / season row: the title IS the camp's own name (the parser
    # extracts the camp itself, dated to its start). Label it so the date reads as
    # the first day (2026-06-05 founder: "First day of camp").
    _disp = re.split(r'<', sender or '', 1)[0].strip().strip('"').strip()
    _disp = re.split(r'\s+via\s+', _disp, 1)[0].strip()
    _norm = lambda s: re.sub(r'[^a-z0-9]', '', (s or '').lower())
    if _disp and _norm(t) == _norm(_disp):
        return f'First day of {t.strip()}'
    distinctive = next((w for w in re.findall(r'[A-Za-z]+', label)
                        if w.lower() not in _CAMP_LABEL_GENERIC), '')
    if distinctive and re.search(r'\b' + re.escape(distinctive) + r'\b', t, re.IGNORECASE):
        return title  # title already names the camp
    return f"{label} {t}"


def demote_overtagged_camp(title: Optional[str], current: Optional[str],
                           sender: Optional[str] = '') -> Optional[str]:
    """Demote an OBVIOUS over-tag: a row stored activity_type='camp' that is
    plainly a school/synagogue/fundraiser event ('Community Conversation about
    AI', 'All School Shabbat Dinner'). Returns None (ambiguous) so it no longer
    gets camp protection; otherwise returns `current` unchanged.

    Two guards keep this high-precision so a real camp row is never demoted
    (the founder's explicit concern):
      1. Only touches rows already tagged 'camp'.
      2. NEVER demotes a row from a verified camp/activity-platform SENDER — a
         camp's own email is trusted no matter how its title reads.
      3. Demotes only on a tiny, unambiguous NON-camp title marker.
    Store-time only (called from add_pending_event, an INSERT-OR-IGNORE path), so
    existing rows are never retro-mutated."""
    if (current or '').strip().lower() != 'camp':
        return current
    try:
        from link_fetcher import _looks_like_camp
        if _looks_like_camp(sender or '', '', ''):
            return current  # trust the camp sender — never demote its rows
    except Exception:
        pass
    if title and _NONCAMP_OVERTAG_RE.search(title):
        return None
    return current
