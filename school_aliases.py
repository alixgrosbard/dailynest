"""
School name normalization. Maps the variant strings parents type
into one canonical name per institution, so multi-kid same-school
logic (SHARED-SCHOOL OVERRIDE prompt rule, lopsided regression
check, A2 backfill-flagged, A3 sanity check) works for households
who happened to type the school differently for each kid.

Neha Ruch (reported 2026-05-28): had Bodie's school as "Ethical
Culture", Lyla's as "ECFS", and a third variant "ethical culture
fieldston". All three are the same school. Without normalization,
every multi-kid-same-school check treated her household as 2 (or 3)
single-kid families and skipped the routing improvements Lyla needed.

Adding new aliases is O(1) cost — just extend the dict. Order
within an alias group doesn't matter; first-encountered wins ties.
"""

import re
from typing import Optional


# Map of LOWERCASE alias → canonical name. Keys are normalized
# (lowercased, whitespace-collapsed) before lookup. Canonical names
# are the long official form so they read clearly in UI.
#
# When adding new schools: list every plausible variant a parent
# might type, then the canonical form. Common patterns to anticipate:
#   - Acronym (ECFS)
#   - Short form (Ethical Culture)
#   - Mid-length (Ethical Culture Fieldston)
#   - Full official (Ethical Culture Fieldston School)
#   - With "the" prefix (The Brearley School)
#   - Misspellings if customer-reported
_SCHOOL_ALIASES = {
    # ===== Ethical Culture Fieldston School =====
    'ecfs': 'Ethical Culture Fieldston School',
    'ecfs.org': 'Ethical Culture Fieldston School',
    'www.ecfs.org': 'Ethical Culture Fieldston School',
    'ethical culture': 'Ethical Culture Fieldston School',
    'ethical culture school': 'Ethical Culture Fieldston School',
    'ethical culture fieldston': 'Ethical Culture Fieldston School',
    'ethical culture fieldston school': 'Ethical Culture Fieldston School',
    'fieldston': 'Ethical Culture Fieldston School',
    'fieldston school': 'Ethical Culture Fieldston School',
    # Meg Vlasto typed Eddie as Fieldston Middle; Louie as ECFS;
    # Charlie as the full name. Same school, three campus spellings.
    'fieldston middle': 'Ethical Culture Fieldston School',
    'fieldston middle school': 'Ethical Culture Fieldston School',
    'fieldston lower': 'Ethical Culture Fieldston School',
    'fieldston lower school': 'Ethical Culture Fieldston School',
    'fieldston upper': 'Ethical Culture Fieldston School',
    'fieldston upper school': 'Ethical Culture Fieldston School',

    # ===== Brearley =====
    'brearley': 'The Brearley School',
    'brearley school': 'The Brearley School',
    'the brearley': 'The Brearley School',
    'the brearley school': 'The Brearley School',

    # ===== Brownstone =====
    'brownstone': 'The Brownstone School',
    'brownstone school': 'The Brownstone School',
    'the brownstone': 'The Brownstone School',
    'the brownstone school': 'The Brownstone School',

    # ===== Dalton =====
    'dalton': 'The Dalton School',
    'dalton school': 'The Dalton School',
    'the dalton': 'The Dalton School',
    'the dalton school': 'The Dalton School',

    # ===== Trinity =====
    'trinity': 'Trinity School',
    'trinity school': 'Trinity School',

    # ===== Spence =====
    'spence': 'The Spence School',
    'spence school': 'The Spence School',
    'the spence': 'The Spence School',
    'the spence school': 'The Spence School',

    # ===== Chapin =====
    'chapin': 'The Chapin School',
    'chapin school': 'The Chapin School',
    'the chapin': 'The Chapin School',
    'the chapin school': 'The Chapin School',

    # ===== Nightingale-Bamford =====
    'nightingale': 'The Nightingale-Bamford School',
    'nightingale bamford': 'The Nightingale-Bamford School',
    'nightingale-bamford': 'The Nightingale-Bamford School',
    'the nightingale-bamford school': 'The Nightingale-Bamford School',

    # ===== Collegiate =====
    'collegiate': 'Collegiate School',
    'collegiate school': 'Collegiate School',

    # ===== Riverdale Country =====
    'riverdale': 'Riverdale Country School',
    'riverdale country': 'Riverdale Country School',
    'riverdale country school': 'Riverdale Country School',

    # ===== Horace Mann =====
    'horace mann': 'Horace Mann School',
    'horace mann school': 'Horace Mann School',
    'hm': 'Horace Mann School',

    # ===== Saint Ann's =====
    'saint anns': "Saint Ann's School",
    "saint ann's": "Saint Ann's School",
    'st anns': "Saint Ann's School",
    "st. ann's": "Saint Ann's School",
    "saint ann's school": "Saint Ann's School",

    # ===== Walnut Acres Children's Center (Little Acres nickname) =====
    # Kristen + Patricia typed Little Acres on the roster; the real
    # provider is the children's center, not Walnut Acres Elementary.
    # Do NOT map bare "walnut acres" here — that is the elementary.
    'little acres': "Walnut Acres Children's Center",
    "walnut acres children's center": "Walnut Acres Children's Center",
    'walnut acres childrens center': "Walnut Acres Children's Center",
}


def normalize_school_name(raw: Optional[str]) -> str:
    """Return the canonical school name for `raw`, or `raw` (trimmed)
    if no alias maps to it. Empty/None input returns ''.

    Idempotent: calling on an already-canonical value returns the
    same canonical value.
    """
    if not raw:
        return ''
    cleaned = raw.strip()
    if not cleaned:
        return ''
    # Lowercase + collapse internal whitespace for lookup
    key = re.sub(r'\s+', ' ', cleaned.lower())
    return _SCHOOL_ALIASES.get(key, cleaned)


def is_known_alias(raw: Optional[str]) -> bool:
    """True if `raw` (case/whitespace-normalized) maps to a known
    canonical school. Useful for diagnostics — 'is this normalization
    a no-op or a real change?'"""
    if not raw:
        return False
    key = re.sub(r'\s+', ' ', raw.strip().lower())
    return key in _SCHOOL_ALIASES
