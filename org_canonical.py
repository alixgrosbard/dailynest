"""FIX 3 — org-name canonicalization against a user's detected-camp names.

When the program-prefix renderer derives an org label from a sender ("Ramapo
Camp", "World Famous Ramapo Carnival") that is a fuzzy VARIANT of the user's
canonical detected-camp name ("Ramapo Country Day Camp"), normalize the label to
the canonical name so every row from one program reads identically.

The match is a TOKEN-SUBSET test on DISTINCTIVE tokens (generic camp-type words
like "camp"/"day"/"summer" are ignored): the org's distinctive tokens must be a
subset of exactly ONE detected camp's distinctive tokens. Conservative — a
two-camp ambiguity (org tokens subset of 2+ detected camps) is left untouched,
and a non-camp org that shares no distinctive token is left untouched.

Pure/deterministic. No env, no I/O — the caller supplies the detected-camp
names and owns the feature flag.
"""

import re

__all__ = ['canonicalize_org']


# Generic org-type / qualifier tokens that don't distinguish one camp from
# another. Mirrors the _generic set in digest_sender._v2_org_in_title so the two
# stay consistent. A token must be DISTINCTIVE ("ramapo", "wildwood") to drive a
# match — "camp"/"day"/"country" appear in countless program names.
_GENERIC_TOKENS = frozenset({
    'the', 'and', 'for', 'inc', 'llc', 'co', 'of', 'at', 'a', 'an',
    'team', 'club', 'studio', 'center', 'centre', 'school', 'camp', 'camps',
    'country', 'day', 'summer', 'winter', 'spring', 'fall', 'new', 'old',
    'greater', 'world', 'famous', 'carnival', 'academy', 'program', 'programs',
})


def _distinctive_tokens(name):
    """Lowercase distinctive (>= 3 char, non-generic) tokens of a name, as a
    set. Empty when the name is all-generic ('Summer Camp') — such a name can
    never drive a canonicalization."""
    if not name:
        return set()
    toks = re.split(r'[^A-Za-z0-9]+', str(name).lower())
    return {t for t in toks if len(t) >= 3 and t not in _GENERIC_TOKENS}


def canonicalize_org(org, detected_camp_names):
    """Return the canonical detected-camp name when `org` is a fuzzy variant of
    EXACTLY ONE detected camp (org's distinctive tokens are a non-empty subset of
    that camp's distinctive tokens); otherwise return `org` unchanged.

    Rules:
      * org already equal to a detected name -> unchanged (no-op).
      * org's distinctive token set empty -> unchanged (nothing to match on).
      * org tokens subset of exactly ONE detected camp -> that camp's name.
      * org tokens subset of 2+ detected camps -> unchanged (ambiguous).
      * no detected camp is a superset -> unchanged (non-camp org).
    """
    try:
        if not org or not detected_camp_names:
            return org
        org_toks = _distinctive_tokens(org)
        if not org_toks:
            return org
        matches = []
        for name in detected_camp_names:
            if not name:
                continue
            cam_toks = _distinctive_tokens(name)
            if not cam_toks:
                continue
            # org is a variant of this camp when its distinctive tokens are a
            # subset of the camp's distinctive tokens ("ramapo" ⊂
            # {"ramapo"} for "Ramapo Country Day Camp").
            if org_toks <= cam_toks:
                if name not in matches:
                    matches.append(name)
        if len(matches) == 1 and matches[0] != org:
            return matches[0]
        return org
    except Exception:
        return org
