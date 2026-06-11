"""Group same-email, same-event logistics to-dos into ONE display cluster.

Short-term fix for the "Benny's birthday party split into 4 rows" duplication
(Alix's digest, 2026-06-08): four to-dos ("arrive 10:30", "wear Knicks gear", "no
siblings", "drop-off optional") all from one invitation email, all naming the same
party, shown as four separate rows. This folds them into one.

SAFE by construction:
  * Groups for DISPLAY only — never drops or merges away an item (the renderer shows
    the headline + every logistics line beneath). No silent loss.
  * Strict trigger: items must share BOTH the same source email AND the same honoree
    (a possessive-name + party phrase). So it CANNOT reproduce the over-merge traps —
    distinct parties live in different emails (different source ids), and camp theme
    days / weekly rows carry no possessive-party phrase, so they're never grouped.
"""

from __future__ import annotations

import re

# "<Name>'s [Nth] birthday/party/celebration/bar|bat mitzvah" -> the honoree name.
_EVENT_PHRASE = re.compile(
    r"\b([A-Za-z][A-Za-z]+)(?:'s|s')\s+(?:\d+\w*\s+)?"
    r"((?:birthday|bday)(?:\s+(?:party|bash|celebration))?"
    r"|party|celebration|bar\s*mitzvah|bat\s*mitzvah)\b",
    re.I,
)

# Generic reference to THE event ("the party", "his birthday", ...) — used to
# absorb a same-email logistics line that never names the honoree (the
# 2026-06-10 "Note: siblings cannot be accommodated at the party..." row).
_GENERIC_EVENT_REF = re.compile(
    r"\b(?:party|birthday|bday|celebration|bar\s*mitzvah|bat\s*mitzvah)\b",
    re.I,
)


def _normalize_quotes(text: str) -> str:
    """ASCII-fy curly/typographic/HTML-entity apostrophes so the possessive
    regex matches parser-extracted email text verbatim. "Benny’s" (U+2019)
    defeated the whole fold in the 2026-06-10 production digest — none of the
    three rows got a key, so nothing grouped. Entity forms ("Benny&#x27;s")
    are the same defeat class: stored rows sometimes carry them (see
    digest_sender._unescape_entities)."""
    s = text or ""
    if "&" in s:
        import html as _html
        s = _html.unescape(_html.unescape(s))
    return s.replace("’", "'").replace("‘", "'").replace("`", "'")


def event_key(title: str):
    """The honoree name a logistics line is about, or None. Lowercased."""
    m = _EVENT_PHRASE.search(_normalize_quotes(title))
    return m.group(1).lower() if m else None


def event_headline(title: str):
    """The full event phrase to use as the folded row's headline, or None.
    e.g. "Arrive at Benny's birthday party promptly..." -> "Benny's birthday party"."""
    m = _EVENT_PHRASE.search(_normalize_quotes(title))
    if not m:
        return None
    phrase = m.group(0).strip()
    return phrase[:1].upper() + phrase[1:]


def clean_subline(task: str, headline: str) -> str:
    """Strip the (redundant) event phrase + a leading preposition from a logistics
    line so the fold reads cleanly: "Arrive at Benny's birthday party promptly at
    10:30am" -> "Arrive promptly at 10:30am". Falls back to the original if the
    strip would empty it."""
    s = _normalize_quotes((task or "").strip())
    if not headline:
        return s
    pat = re.compile(r"\s*\b(?:to|at|for|of)?\s*" + re.escape(headline) + r"\b", re.I)
    stripped = re.sub(r"\s{2,}", " ", pat.sub(" ", s)).strip(" .,;:")
    return stripped or s


def _field(it, name):
    return it.get(name) if isinstance(it, dict) else getattr(it, name, None)


# ---- Camp first-day prep fold (2026-06-10) -------------------------------
# Ramapo's packing email exploded into 6+ near-identical same-day rows
# ("Label ALL of your child's belongings...", "Pack 2 towels...", "Send child
# to camp on first day wearing..."). Fold task-shaped camp-prep items into one
# display group. Strict trigger: >=3 items sharing the SAME date AND kid AND
# source (email id / sender), each matching a prep verb + prep context. The
# distinctive-token lesson applies: different dates (theme days!), kids, or
# senders never fold.

_CAMP_PREP_VERB = re.compile(
    r"^\s*(?:please\s+)?(?:pack|label|send|bring|wear|have|ensure|apply|put)\b",
    re.I,
)
_CAMP_PREP_CONTEXT = re.compile(
    r"\b(?:camp|camper|belongings|backpacks?|bags?|towels?|sunscreen"
    r"|bathing\s*suits?|swimsuits?|pool\s*shoes|water\s*bottles?"
    r"|wear(?:ing)?|label(?:ed|ing)?|change\s+of\s+clothes|lunch(?:es)?"
    r"|socks|sneakers|goggles|sweatshirts?|sweatpants?)\b",
    re.I,
)


def is_camp_prep_task(title: str) -> bool:
    """Task-shaped camp-prep line: leads with a prep verb (pack/label/send/
    wear/bring/ensure/...) AND mentions a camp/packing context token."""
    t = _normalize_quotes(title or "")
    return bool(_CAMP_PREP_VERB.search(t) and _CAMP_PREP_CONTEXT.search(t))


def group_camp_prep(items: list) -> list:
    """Cluster same-day, same-kid, same-source camp-prep tasks. Items are
    shaped {'title', 'date', 'kid', 'source'}. Returns groups (lists of the
    original items, input order); a bucket only folds when it holds >= 3 prep
    items; everything else passes through as singletons. Never drops.
    Undated or source-less items never fold (can't prove same event)."""
    buckets = {}      # (date, kid, source) -> [items]
    order = []
    singles = []
    for it in items:
        date = (_field(it, "date") or "")[:10]
        kid = (_field(it, "kid") or "").strip().lower()
        source = (_field(it, "source") or "").strip()
        if (date and kid and source
                and is_camp_prep_task(_field(it, "title") or "")):
            key = (date, kid, source)
            if key not in buckets:
                buckets[key] = []
                order.append(key)
            buckets[key].append(it)
        else:
            singles.append([it])
    groups = []
    for k in order:
        grp = buckets[k]
        if len(grp) >= 3:
            groups.append(grp)
        else:
            groups.extend([m] for m in grp)
    return groups + singles


def group_logistics(items: list) -> list:
    """Cluster logistics lines about the same party (same honoree), with a date
    guard so two different same-honoree events on different dates don't fold.
    Returns a list of groups (each a list of original items, input order);
    ungroupable items are singletons. Never drops.

    Keyed by HONOREE (not source email) so a party whose logistics span several
    emails still folds into one row. Distinct parties (different honoree) and
    camp/newsletter rows (no possessive-party phrase) are never grouped, so this
    can't reproduce the 11-RSVP / camp-theme-day over-merges.

    Same-email fallback (2026-06-10): a logistics line that references the
    event only GENERICALLY ("Note: siblings cannot be accommodated at the
    party...") gets no honoree key, but when it comes from the SAME source
    email as exactly ONE honoree bucket, it's the same invite — absorb it.
    Strict: requires a generic party/birthday reference in the text AND an
    unambiguous (single-honoree) source email, so an unrelated to-do in the
    same email, or a two-party email, never folds."""
    buckets = {}      # honoree -> [items]
    order = []
    keyless = []
    singles = []
    for it in items:
        key = event_key(_field(it, "title"))
        if key:
            if key not in buckets:
                buckets[key] = []
                order.append(key)
            buckets[key].append(it)
        else:
            keyless.append(it)
    # Same-source-email absorption pass for keyless logistics lines.
    src_to_keys = {}  # source_email_id -> set of honoree keys seen in that email
    for k in order:
        for member in buckets[k]:
            src = _field(member, "source_email_id")
            if src:
                src_to_keys.setdefault(src, set()).add(k)
    for it in keyless:
        src = _field(it, "source_email_id")
        candidate_keys = src_to_keys.get(src) if src else None
        if (candidate_keys and len(candidate_keys) == 1
                and _GENERIC_EVENT_REF.search(_normalize_quotes(_field(it, "title") or ""))):
            buckets[next(iter(candidate_keys))].append(it)
        else:
            singles.append([it])
    groups = []
    for k in order:
        grp = buckets[k]
        dates = {(_field(it, "date") or "")[:10] for it in grp if _field(it, "date")}
        if len(dates) <= 1:
            groups.append(grp)                     # one party (allow undated members)
        else:
            by_date = {}                            # conflicting dates -> split per date
            for it in grp:
                by_date.setdefault((_field(it, "date") or "")[:10] or "_undated", []).append(it)
            groups.extend(by_date.values())
    return groups + singles
