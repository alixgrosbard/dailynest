"""LLM-judge interface for the two subjective rubric dimensions.

Per the plan (section 1.3 + 9.4), only title/context quality and ordering *nuance*
are subjective; everything else is deterministic in scorer.py. This module defines
a small interface so the harness can run fully offline (default stub, no network,
deterministic) and later swap in a real Claude-backed judge without changing
callers.

The harness MUST run green in CI with no API key. So the default judge is the
offline heuristic stub below. A real judge is opt-in.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class TitleVerdict:
    score: float          # 0..1, higher is clearer
    reasons: list         # human-readable notes


class Judge:
    """Interface. A real implementation calls an LLM; the stub is heuristic."""

    def judge_title(self, kid: str, title: str, action=None) -> TitleVerdict:  # pragma: no cover
        raise NotImplementedError


# Phrases that read as vendor boilerplate / vague, drawn from real failures
# (e.g. "Spring Session Concludes", bare "Permission Slip"). The stub penalizes
# these so the harness can flag low-quality titles without a network call.
_VAGUE_MARKERS = [
    r"\bsession concludes?\b",
    r"\bupdate\b",
    r"\breminder\b",
    r"\bnewsletter\b",
    r"\bweekly\b",
    r"\bview in browser\b",
]
_VAGUE_RE = [re.compile(p, re.I) for p in _VAGUE_MARKERS]
_GARBLE_RE = re.compile(r"[a-z],[a-z]", re.I)  # "Charlie,louie" style garble


class OfflineHeuristicJudge(Judge):
    """Deterministic, network-free approximation of the title-quality dimension.

    This is NOT a substitute for the real judge in production gating; it exists so
    Step 1 runs in CI and so authors get instant feedback. It rewards a concrete,
    human title and penalizes vagueness, garble, and bare to-dos with no action.
    """

    def judge_title(self, kid: str, title: str, action=None) -> TitleVerdict:
        reasons = []
        score = 1.0
        t = (title or "").strip()
        if not t:
            return TitleVerdict(0.0, ["empty title"])
        if _GARBLE_RE.search(t):
            score -= 0.5
            reasons.append("looks garbled (comma-joined names)")
        for rx in _VAGUE_RE:
            if rx.search(t):
                score -= 0.3
                reasons.append(f"vague marker: {rx.pattern}")
                break
        words = [w for w in re.findall(r"[A-Za-z0-9']+", t)]
        if len(words) < 2:
            score -= 0.2
            reasons.append("very short title")
        # A to-do with no stated action reads as a bare label ("Permission Slip").
        if action is not None and not str(action).strip():
            score -= 0.2
            reasons.append("actionable item with no action stated")
        score = max(0.0, min(1.0, score))
        if not reasons:
            reasons.append("clear, concrete title")
        return TitleVerdict(score, reasons)


def default_judge() -> Judge:
    return OfflineHeuristicJudge()
