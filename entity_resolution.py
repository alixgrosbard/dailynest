"""Entity resolution — the first redesign brick (hybrid: deterministic + LLM).

A real-world thing (an event, an obligation) should be ONE entity even when several
emails mention it. The Rung-1 spike showed a deterministic key resolves ~83% of real
cases SAFELY (it never false-merges distinct events) but cannot merge "same event,
different words across emails" — that's a semantic judgment. So this module is a
two-phase hybrid:

  Phase 1 (deterministic, cheap, safe): union mentions that are obviously the same —
    A) same source email + similar task  (handles cross-kid: one email naming 2 kids)
    B) same date + same time + kid-overlap + distinctive-token guard (appointment threads)
  Phase 2 (semantic, bounded): the residual *ambiguous* clusters — same kid-overlap +
    same date that the deterministic key did NOT merge — are handed to a pluggable
    ``semantic_merge`` callback (in prod: one batched semantic_reconciliation LLM call;
    the LLM decides "Coach class == Multi-Sport class" vs "Mia's party != Leo's party").

The LLM is the ONLY part that needs the network; everything else is pure and tested
offline. If ``semantic_merge`` is None, ambiguous clusters are LEFT UNMERGED and
flagged ``needs_semantic`` — never silently merged, never silently split.

NOT yet wired into the live pipeline. Integration (replacing the scattered dedup
passes + wiring semantic_reconciliation as the callback) is the deploy-gated step.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_GENERIC = {"the", "a", "an", "for", "to", "of", "and", "on", "in", "with", "class",
            "session", "party", "sports", "sport", "day", "last", "final", "event",
            "update", "reminder", "sign", "contract", "rental", "agreement"}
_WORD = re.compile(r"[a-z0-9]+")
SIM_THRESHOLD = 0.2


def _toks(title: str) -> set:
    return {t for t in _WORD.findall((title or "").lower()) if len(t) > 2 and t not in _GENERIC}


def _sim(a: str, b: str) -> float:
    ta, tb = _toks(a), _toks(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _kid_overlap(k1: str, k2: str) -> bool:
    k1, k2 = (k1 or "").lower(), (k2 or "").lower()
    if k1 == k2:
        return True
    if "family" in (k1, k2):
        return True
    p1 = [p.strip() for p in re.split(r"[&,]", k1) if p.strip()]
    p2 = [p.strip() for p in re.split(r"[&,]", k2) if p.strip()]
    return any(a in p2 for a in p1) or any(b in p1 for b in p2)


_NUM = re.compile(r"\d+")
_START_WORDS = ("begin", "start", "first day", "opens", "kickoff")
_END_WORDS = ("ends", "last day", "concludes", "closes", "final day")
DET_SIM = 0.5   # strong-similarity bar for the same-task merge


def _distinctive_conflict(a: str, b: str) -> bool:
    """True when two titles carry markers implying DIFFERENT instances — different
    week/session numbers, or one is a 'begins' and the other an 'ends'. This is the
    guard that stops distinct camp theme days / weekly rows from one email merging
    ("Week 1 Red White Blue" vs "Week 8 Green Out"; "Camp begins" vs "Camp ends")."""
    a, b = (a or "").lower(), (b or "").lower()
    na, nb = set(_NUM.findall(a)), set(_NUM.findall(b))
    if na and nb and na != nb:
        return True
    a_start = any(w in a for w in _START_WORDS); a_end = any(w in a for w in _END_WORDS)
    b_start = any(w in b for w in _START_WORDS); b_end = any(w in b for w in _END_WORDS)
    if (a_start and b_end and not b_start) or (a_end and b_start and not a_start):
        return True
    return False


def _deterministic_same(x: dict, y: dict) -> bool:
    """CONSERVATIVE — only rock-solid same-thing pairs. Same source email is NOT
    enough on its own (one email holds many distinct events — that over-merge was
    caught in the Rachel shadow). Two ways to merge, both kid-overlap + no
    distinctive conflict:
      1) exact same slot — same date AND same time (a kid can't be two places at one
         minute: the orthodontist-thread case);
      2) same task — strong title similarity, date-compatible (the reworded-to-do case).
    Everything else (cross-kid, divergent titles, same-email-different-events) is left
    to the semantic (LLM) pass."""
    if not _kid_overlap(x.get("kid"), y.get("kid")):
        return False
    if _distinctive_conflict(x.get("title", ""), y.get("title", "")):
        return False
    dx, dy = x.get("date"), y.get("date")
    tx, ty = x.get("time"), y.get("time")
    if dx and dy and dx != dy:            # conflicting dates -> never the same
        return False
    # Rule 1 — exact same slot
    if dx and dy and tx and ty and tx == ty:
        return True
    # Rule 2 — same task, strong title similarity, date-compatible
    if _sim(x.get("title", ""), y.get("title", "")) >= DET_SIM:
        return True
    return False


def _union_find(n, pairs):
    parent = list(range(n))
    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]; i = parent[i]
        return i
    for i, j in pairs:
        parent[find(i)] = find(j)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


@dataclass
class Entity:
    members: list                      # indices into the input mentions
    kids: list = field(default_factory=list)
    date: str = None
    confidence: str = "deterministic"  # or "needs_semantic"

    def size(self):
        return len(self.members)


def _entity_from(group, mentions, confidence="deterministic"):
    kids = sorted({(mentions[i].get("kid") or "").strip() for i in group if mentions[i].get("kid")})
    dates = {mentions[i].get("date") for i in group if mentions[i].get("date")}
    return Entity(members=sorted(group), kids=kids,
                  date=next(iter(dates)) if len(dates) == 1 else None,
                  confidence=confidence)


def resolve(mentions: list, semantic_merge=None) -> list:
    """Resolve mentions into entities. ``semantic_merge`` (optional) takes a list of
    deterministic groups (each a list of mention indices) that are same-kid+same-date
    but not auto-merged, and returns a list of merged groups (the LLM's decision).
    If None, such clusters are returned as separate entities flagged needs_semantic."""
    n = len(mentions)
    if n == 0:
        return []

    # Phase 1 — deterministic union
    pairs = [(i, j) for i in range(n) for j in range(i + 1, n)
             if _deterministic_same(mentions[i], mentions[j])]
    det_groups = _union_find(n, pairs)

    # Phase 2 — find ambiguous clusters: deterministic groups that share a date and
    # a kid-overlap but were NOT merged (divergent titles / missing time). These are
    # the only ones the LLM is asked about.
    def grp_kids(g):
        return [mentions[i].get("kid") for i in g]
    def grp_dates(g):
        return {mentions[i].get("date") for i in g if mentions[i].get("date")}
    def grp_srcs(g):
        return {mentions[i].get("source_email_id") for i in g if mentions[i].get("source_email_id")}

    gi_pairs = []
    for a in range(len(det_groups)):
        for b in range(a + 1, len(det_groups)):
            ka, kb = grp_kids(det_groups[a]), grp_kids(det_groups[b])
            kids_ov = any(_kid_overlap(x, y) for x in ka for y in kb)
            da, db = grp_dates(det_groups[a]), grp_dates(det_groups[b])
            date_compat = (not da and not db) or bool(da & db)
            same_email = bool(grp_srcs(det_groups[a]) & grp_srcs(det_groups[b]))
            same_slot = bool(da and db and (da & db)) and kids_ov
            # Hand to the LLM when: items come from one email and don't conflict on
            # date (catches cross-kid: "sign for Myla" + "sign for Emmie"), OR they
            # share a date and a kid (two same-day events the LLM should judge).
            if (same_email and date_compat) or same_slot:
                gi_pairs.append((a, b))
    clusters = _union_find(len(det_groups), gi_pairs)

    entities = []
    for cluster in clusters:
        member_groups = [det_groups[gi] for gi in cluster]
        if len(member_groups) == 1:
            entities.append(_entity_from(member_groups[0], mentions, "deterministic"))
        elif semantic_merge is not None:
            for merged in semantic_merge(member_groups):
                entities.append(_entity_from(merged, mentions, "deterministic"))
        else:
            # ambiguous, no LLM available: keep each group separate but flag it
            for g in member_groups:
                entities.append(_entity_from(g, mentions, "needs_semantic"))
    return entities
