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
    r"(?:birthday|bday|party|celebration|bar\s*mitzvah|bat\s*mitzvah)\b",
    re.I,
)


def event_key(title: str):
    """The honoree name a logistics line is about, or None. Lowercased."""
    m = _EVENT_PHRASE.search(title or "")
    return m.group(1).lower() if m else None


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
