"""Score an actual digest against an expected (A+) digest.

Implements the rubric in DIGEST_REDESIGN_PLAN section 1.3. Per plan section 9.4,
the ALIGNMENT step (eval/align.py) is treated as fuzzy and is run first; the
metrics here are the part we claim "deterministic", computed AFTER alignment is
fixed. Unmatched-on-either-side items are reported separately, never folded
silently into recall/fabrication.

Two subjective dimensions (ordering nuance, title/context quality) are delegated
to eval/judge.py. The deterministic ordering signal (nDCG of render order) is
computed here; the judge only adds qualitative title scoring.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .schema import Digest, DigestItem, FAMILY
from .align import align, Alignment


@dataclass
class CaseScore:
    case_id: str
    # Headline deterministic metrics (0..1 unless noted).
    recall: float = 0.0                  # expected items present anywhere in actual
    silent_drops: list = field(default_factory=list)      # expected, absent AND not recoverable
    fabrications: list = field(default_factory=list)      # actual dated items with no source_span
    attribution_accuracy: float = 1.0    # of matched items, fraction on correct kid
    attribution_errors: list = field(default_factory=list)
    duplication: float = 1.0             # distinct real entities / total actual visible items
    duplicate_groups: list = field(default_factory=list)
    recoverability: float = 1.0          # hidden actual items that are recoverable
    unrecoverable_hidden: list = field(default_factory=list)
    ordering_ndcg: float = 1.0           # render order vs expected priority
    actionable_without_affordance: list = field(default_factory=list)
    # Reported separately, NOT folded into recall/fabrication (plan 9.4).
    unexpected_extras: list = field(default_factory=list)
    # Subjective (filled by judge; None when offline/skipped).
    title_quality: float = None

    def gate_failures(self) -> list:
        """Hard-gate violations per the plan: any silent drop, any fabrication,
        any unrecoverable hidden item. These fail the case regardless of scores."""
        out = []
        if self.silent_drops:
            out.append(f"{len(self.silent_drops)} silent drop(s)")
        if self.fabrications:
            out.append(f"{len(self.fabrications)} fabrication(s)")
        if self.unrecoverable_hidden:
            out.append(f"{len(self.unrecoverable_hidden)} unrecoverable hidden item(s)")
        return out

    def passed(self) -> bool:
        return not self.gate_failures()


def _kid(s) -> str:
    return (s or FAMILY).strip().lower()


def _present_anywhere(item: DigestItem, actual: Digest, alignment: Alignment) -> bool:
    for e, a, _score in alignment.matched:
        if e is item:
            return True
    return False


def _ndcg(expected_visible: list, actual_visible: list, alignment: Alignment) -> float:
    """nDCG of the actual render order against expected priority order.

    Expected relevance = reverse rank in the expected list (earlier = higher).
    DCG accumulates expected-relevance in the ACTUAL order; IDCG is the expected
    order itself. Items in actual that have no expected match contribute 0 gain.
    """
    if not expected_visible:
        return 1.0
    n = len(expected_visible)
    rel_by_exp_id = {id(e): (n - rank) for rank, e in enumerate(expected_visible)}
    exp_for_actual = {id(a): e for e, a, _ in alignment.matched}

    def dcg(rels):
        return sum(r / math.log2(i + 2) for i, r in enumerate(rels))

    actual_rels = []
    for a in actual_visible:
        e = exp_for_actual.get(id(a))
        actual_rels.append(rel_by_exp_id.get(id(e), 0) if e is not None else 0)
    ideal_rels = sorted(rel_by_exp_id.values(), reverse=True)
    idcg = dcg(ideal_rels)
    return (dcg(actual_rels) / idcg) if idcg else 1.0


def _dup_clusters(items: list) -> list:
    """Cluster visible items into real-world entities for the duplication metric.

    This must use the same fuzzy resolution the alignment uses -- an exact
    token-set key wrongly treats "Orthodontist appointment" / "Orthodontist appt"
    / "Orthodontist" (one appointment, three rows) as three entities. But it must
    NOT repeat the product's generic-token over-merge bug either. Rule: same kid
    AND same date AND (equal times when both have one, else similar titles). Two
    distinct same-day events with different times or titles stay separate."""
    from .align import title_similarity, TITLE_SIM_THRESHOLD
    buckets = {}
    for it in items:
        buckets.setdefault((_kid(it.kid), it.date or ""), []).append(it)
    clusters = []
    for _key, group in buckets.items():
        reps = []  # list[list[DigestItem]]
        for it in group:
            placed = False
            for rep in reps:
                head = rep[0]
                if head.time and it.time:
                    same = head.time == it.time
                else:
                    same = title_similarity(head.title, it.title) >= TITLE_SIM_THRESHOLD
                if same:
                    rep.append(it)
                    placed = True
                    break
            if not placed:
                reps.append([it])
        clusters.extend(reps)
    return clusters


def score_case(case) -> CaseScore:
    expected = case.expected
    actual = case.actual
    exp_items = expected.items
    act_items = actual.items
    alignment = align(exp_items, act_items)

    cs = CaseScore(case_id=case.id)

    # --- Recall / silent drops ---------------------------------------------
    present = sum(1 for e in exp_items if _present_anywhere(e, actual, alignment))
    cs.recall = present / len(exp_items) if exp_items else 1.0
    # A drop that is also not recoverable anywhere is a *silent* drop (the cardinal
    # sin). An expected item that landed in actual's set_aside still counts as
    # present (matched), so it is not a drop at all.
    for e in alignment.missed:
        cs.silent_drops.append({"kid": e.kid, "title": e.title, "date": e.date})

    # --- Fabrications: actual dated items with no provenance span -----------
    for a in act_items:
        if a.is_dated() and not (a.source_span and a.source_span.strip()):
            cs.fabrications.append({"kid": a.kid, "title": a.title, "date": a.date})

    # --- Attribution: of matched pairs, fraction on the correct kid --------
    if alignment.matched:
        correct = 0
        for e, a, _ in alignment.matched:
            if _kid(e.kid) == _kid(a.kid):
                correct += 1
            else:
                cs.attribution_errors.append(
                    {"title": e.title, "expected_kid": e.kid, "actual_kid": a.kid}
                )
        cs.attribution_accuracy = correct / len(alignment.matched)

    # --- Duplication: distinct entities / visible items --------------------
    visible = actual.visible()
    if visible:
        clusters = _dup_clusters(visible)
        cs.duplication = len(clusters) / len(visible)
        for members in clusters:
            if len(members) > 1:
                cs.duplicate_groups.append([{"kid": m.kid, "title": m.title} for m in members])

    # --- Recoverability: hidden items must be recoverable ------------------
    hidden = actual.set_aside()
    if hidden:
        recoverable = sum(1 for h in hidden if h.recoverable)
        cs.recoverability = recoverable / len(hidden)
        cs.unrecoverable_hidden = [
            {"kid": h.kid, "title": h.title, "reason": h.hidden_reason}
            for h in hidden if not h.recoverable
        ]

    # --- Ordering / lead ---------------------------------------------------
    cs.ordering_ndcg = _ndcg(expected.visible(), actual.visible(), alignment)

    # --- Affordance presence on actionable items ---------------------------
    for a in act_items:
        if a.is_actionable() and not a.hidden and not a.affordances:
            cs.actionable_without_affordance.append({"kid": a.kid, "title": a.title})

    # --- Unexpected extras (reported separately, plan 9.4) -----------------
    cs.unexpected_extras = [{"kid": a.kid, "title": a.title, "date": a.date} for a in alignment.extra]

    # --- Title/context quality (the one subjective dim; offline judge) -----
    from .judge import default_judge
    j = default_judge()
    quals = [j.judge_title(a.kid, a.title, a.action).score for a in act_items if not a.hidden]
    cs.title_quality = round(sum(quals) / len(quals), 4) if quals else None

    return cs
