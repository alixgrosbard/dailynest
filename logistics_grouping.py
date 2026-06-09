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


def event_key(title: str):
    """The honoree name a logistics line is about, or None. Lowercased."""
    m = _EVENT_PHRASE.search(title or "")
    return m.group(1).lower() if m else None


def event_headline(title: str):
    """The full event phrase to use as the folded row's headline, or None.
    e.g. "Arrive at Benny's birthday party promptly..." -> "Benny's birthday party"."""
    m = _EVENT_PHRASE.search(title or "")
    if not m:
        return None
    phrase = m.group(0).strip()
    return phrase[:1].upper() + phrase[1:]


def clean_subline(task: str, headline: str) -> str:
    """Strip the (redundant) event phrase + a leading preposition from a logistics
    line so the fold reads cleanly: "Arrive at Benny's birthday party promptly at
    10:30am" -> "Arrive promptly at 10:30am". Falls back to the original if the
    strip would empty it."""
    s = (task or "").strip()
    if not headline:
        return s
    pat = re.compile(r"\s*\b(?:to|at|for|of)?\s*" + re.escape(headline) + r"\b", re.I)
    stripped = re.sub(r"\s{2,}", " ", pat.sub(" ", s)).strip(" .,;:")
    return stripped or s


def group_logistics(items: list) -> list:
    """Cluster items that share (source_email_id, honoree). Returns a list of groups
    (each a list of the original items, in input order); ungroupable items are
    singletons. Never drops. Only clusters of size >= 2 are real folds; the renderer
    decides how to display them (headline + sub-lines)."""
    buckets = {}      # (src, honoree) -> [items]
    order = []        # preserve first-seen order, singletons inline
    singles = []
    for it in items:
        key = event_key(it.get("title") if isinstance(it, dict) else getattr(it, "title", ""))
        src = it.get("source_email_id") if isinstance(it, dict) else getattr(it, "source_email_id", None)
        if key and src:
            k = (src, key)
            if k not in buckets:
                buckets[k] = []
                order.append(k)
            buckets[k].append(it)
        else:
            singles.append([it])
    grouped = [buckets[k] for k in order]
    return grouped + singles
