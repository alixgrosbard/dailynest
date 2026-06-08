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


def _deterministic_same(x: dict, y: dict) -> bool:
    # Rule A — same source email + similar task (cross-kid from one email)
    if x.get("source_email_id") and x["source_email_id"] == y.get("source_email_id") \
            and _sim(x.get("title", ""), y.get("title", "")) >= SIM_THRESHOLD:
        return True
    # Rule B — same slot + kid overlap + not distinctively different
    if x.get("date") and x["date"] == y.get("date") and x.get("time") and x.get("time") == y.get("time"):
        if _kid_overlap(x.get("kid"), y.get("kid")):
            both_have_tokens = _toks(x.get("title", "")) and _toks(y.get("title", ""))
            if _sim(x.get("title", ""), y.get("title", "")) >= SIM_THRESHOLD or not both_have_tokens:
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
    def grp_date(g):
        ds = {mentions[i].get("date") for i in g if mentions[i].get("date")}
        return next(iter(ds)) if len(ds) == 1 else None

    gi_pairs = []
    for a in range(len(det_groups)):
        for b in range(a + 1, len(det_groups)):
            da, db = grp_date(det_groups[a]), grp_date(det_groups[b])
            if da and da == db and any(_kid_overlap(ka, kb) for ka in grp_kids(det_groups[a])
                                       for kb in grp_kids(det_groups[b])):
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
