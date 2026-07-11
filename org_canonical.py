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

SOURCE VERIFICATION (org-label fabrication fix, 2026-07-10). A stored canonical
must never contribute a token the THIS email's sender does not itself carry. The
founder's ECFS incident: a detected_camps row named a PERSON ('Erik Landgren at
ECFS') minted from an earlier email; it then canonicalized every ecfs.org row,
prefixing 'Erik Landgren at ECFS:' onto 'Summer at ECFS <summercamp@ecfs.org>'
mail that names no Erik Landgren anywhere. The no-fabrication rule extends to org
labels: when a `source_sender` is supplied, a candidate canonical wins only if
EVERY one of its distinctive tokens is verifiable against the sender's display
name or domain. So 'Erik Landgren at ECFS' (tokens erik/landgren/ecfs) can never
win on a sender that carries only 'ecfs' — the org falls back to the cleaned
sender display name ('Summer at ECFS'), which the caller already derived.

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


def _sender_verify_tokens(source_sender):
    """The distinctive tokens actually present in THIS email's sender — its
    display name AND its domain labels — squashed to lowercase. A canonical name
    may only be applied if every one of its distinctive tokens appears here.

    'Summer at ECFS <summercamp@ecfs.org>' -> {'ecfs', 'summercamp'} (plus any
    display-name distinctive tokens). 'summer' is generic and dropped; 'ecfs'
    survives from both the display name and the domain. A person token ('erik',
    'landgren') that the sender never carries is absent, so a person-named
    canonical cannot win."""
    s = (source_sender or '').strip()
    if not s:
        return set()
    # Split display name from the address.
    display = s
    domain = ''
    addr = ''
    if '<' in s and '>' in s:
        try:
            display = s.split('<', 1)[0]
            addr = s.split('<', 1)[1].rsplit('>', 1)[0]
        except Exception:
            addr = ''
    elif '@' in s:
        display = ''
        addr = s
    if addr:
        m = re.search(r'@([a-z0-9.\-]+)', addr.lower())
        if m:
            domain = m.group(1).strip('.>')
        else:
            # bare local-part token (rare); keep the local part as evidence.
            domain = addr.lower()
    # Distinctive tokens from the display name, plus each domain label, plus
    # the whole squashed domain body (so 'ramapocamp.com' verifies 'ramapo').
    toks = set(_distinctive_tokens(display))
    for label in re.split(r'[.@]', domain):
        label = re.sub(r'[^a-z0-9]', '', label.lower())
        if len(label) >= 3 and label not in _GENERIC_TOKENS:
            toks.add(label)
    # Also add the address local-part (before @) so 'summercamp@' verifies
    # 'summercamp' style names.
    local = ''
    if '@' in (addr or ''):
        local = re.sub(r'[^a-z0-9]', '', addr.split('@', 1)[0].lower())
    if len(local) >= 3 and local not in _GENERIC_TOKENS:
        toks.add(local)
    return toks


def _tokens_verifiable(cam_toks, sender_toks):
    """True when every distinctive token of a candidate canonical is present in
    the sender's evidence tokens. A token verifies by exact match OR by being a
    substring of a sender token >= its length (so 'ramapo' verifies against the
    squashed 'ramapocamp'), and vice-versa. Empty candidate -> not verifiable."""
    if not cam_toks:
        return False
    for ct in cam_toks:
        ok = False
        for st in sender_toks:
            if ct == st:
                ok = True
                break
            # containment either direction, length-guarded to avoid 3-char
            # substring collisions inside long unrelated tokens.
            if len(ct) >= 4 and ct in st:
                ok = True
                break
            if len(st) >= 4 and st in ct:
                ok = True
                break
        if not ok:
            return False
    return True


def canonicalize_org(org, detected_camp_names, source_sender=None):
    """Return the canonical detected-camp name when `org` is a fuzzy variant of
    EXACTLY ONE detected camp (org's distinctive tokens are a non-empty subset of
    that camp's distinctive tokens); otherwise return `org` unchanged.

    SOURCE VERIFICATION: when `source_sender` is supplied, the winning canonical
    must ALSO be verifiable against this email's sender — every distinctive token
    of the canonical name must appear in the sender's display name or domain.
    This blocks a person-named or stale canonical ('Erik Landgren at ECFS') from
    labeling mail whose sender ('Summer at ECFS <summercamp@ecfs.org>') never
    names that person. When `source_sender` is None the legacy behavior is kept
    (no verification) so existing callers are byte-identical.

    Rules:
      * org already equal to a detected name -> unchanged (no-op).
      * org's distinctive token set empty -> unchanged (nothing to match on).
      * org tokens subset of exactly ONE detected camp -> that camp's name,
        IFF that camp is verifiable against source_sender (when supplied).
      * org tokens subset of 2+ detected camps -> unchanged (ambiguous).
      * no detected camp is a superset -> unchanged (non-camp org).
    """
    try:
        if not org or not detected_camp_names:
            return org
        org_toks = _distinctive_tokens(org)
        if not org_toks:
            return org
        sender_toks = _sender_verify_tokens(source_sender) if source_sender else None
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
                # SOURCE VERIFICATION: the canonical may only win if the sender
                # itself carries every distinctive token of that canonical. A
                # stored canonical naming a person absent from this sender is
                # never applied.
                if sender_toks is not None and not _tokens_verifiable(
                        cam_toks, sender_toks):
                    continue
                if name not in matches:
                    matches.append(name)
        if len(matches) == 1 and matches[0] != org:
            return matches[0]
        return org
    except Exception:
        return org
