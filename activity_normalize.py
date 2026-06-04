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
_CAMP_WORD = re.compile(r'\bcamps?\b', re.IGNORECASE)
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
