"""Load a directory of golden cases, score each, and produce a report.

Usage (from repo root, inside the digest-eval-harness worktree):

    python -m eval.runner                 # scores eval/golden/*.json
    python -m eval.runner eval/golden     # explicit dir
    python -m eval.runner --json          # machine-readable summary

Exit code is 0 when every case passes its hard gates (no silent drops, no
fabrications, no unrecoverable hidden items), else 1 -- so this can later be wired
into CI. Until the golden set reaches the size/balance bar in plan section 9.5,
treat a non-zero exit as ADVISORY, not blocking.
"""

from __future__ import annotations

import glob
import json
import os
import sys

from .schema import GoldenCase
from .scorer import score_case


DEFAULT_GOLDEN_DIR = os.path.join(os.path.dirname(__file__), "golden")

# Plan section 9.5 gating bar. The harness reports against these but does not
# *enforce* blocking until they're met.
MIN_CASES_TO_GATE = 150
MIN_NORMAL_FRACTION = 0.60


def load_cases(path: str) -> list:
    if os.path.isdir(path):
        files = sorted(glob.glob(os.path.join(path, "*.json")))
    else:
        files = [path]
    return [GoldenCase.load(f) for f in files]


def summarize(cases: list) -> dict:
    scores = [score_case(c) for c in cases]
    n = len(scores)
    normal = sum(1 for c in cases if c.kind == "normal")
    passed = sum(1 for s in scores if s.passed())

    def avg(attr):
        vals = [getattr(s, attr) for s in scores]
        return round(sum(vals) / n, 4) if n else 1.0

    gate_ready = (n >= MIN_CASES_TO_GATE) and (n and normal / n >= MIN_NORMAL_FRACTION)

    return {
        "cases": n,
        "normal_cases": normal,
        "failure_seed_cases": n - normal,
        "passed_hard_gates": passed,
        "failed_hard_gates": n - passed,
        "avg_recall": avg("recall"),
        "avg_attribution": avg("attribution_accuracy"),
        "avg_duplication": avg("duplication"),
        "avg_recoverability": avg("recoverability"),
        "avg_ordering_ndcg": avg("ordering_ndcg"),
        "total_silent_drops": sum(len(s.silent_drops) for s in scores),
        "total_fabrications": sum(len(s.fabrications) for s in scores),
        "total_unrecoverable_hidden": sum(len(s.unrecoverable_hidden) for s in scores),
        "gate_ready": gate_ready,
        "gate_ready_note": (
            f"need >= {MIN_CASES_TO_GATE} cases and >= {int(MIN_NORMAL_FRACTION*100)}%"
            " normal-day cases before this eval may BLOCK a merge (plan 9.5);"
            " until then results are advisory."
        ),
        "_scores": scores,
    }


def _print_human(summary: dict) -> None:
    s = summary
    print(f"\nDailyNest digest eval -- {s['cases']} case(s) "
          f"({s['normal_cases']} normal / {s['failure_seed_cases']} failure-seed)\n")
    print(f"  hard gates:        {s['passed_hard_gates']} passed, {s['failed_hard_gates']} failed")
    print(f"  recall (avg):      {s['avg_recall']}")
    print(f"  attribution (avg): {s['avg_attribution']}")
    print(f"  duplication (avg): {s['avg_duplication']}  (1.0 = no dupes)")
    print(f"  recoverability:    {s['avg_recoverability']}  (must be 1.0)")
    print(f"  ordering nDCG:     {s['avg_ordering_ndcg']}")
    print(f"  silent drops:      {s['total_silent_drops']}")
    print(f"  fabrications:      {s['total_fabrications']}")
    print(f"  unrecoverable hidden: {s['total_unrecoverable_hidden']}")
    print(f"\n  gate-ready: {s['gate_ready']} -- {s['gate_ready_note']}\n")
    for sc in s["_scores"]:
        fails = sc.gate_failures()
        mark = "FAIL" if fails else "ok"
        print(f"   [{mark}] {sc.case_id}"
              + (f"  -> {', '.join(fails)}" if fails else ""))
    print()


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    argv = [a for a in argv if a not in ("--json",)]
    path = argv[0] if argv else DEFAULT_GOLDEN_DIR

    cases = load_cases(path)
    summary = summarize(cases)
    if as_json:
        out = {k: v for k, v in summary.items() if k != "_scores"}
        print(json.dumps(out, indent=2))
    else:
        _print_human(summary)

    # Non-zero exit if any hard gate failed (advisory until gate_ready).
    return 0 if summary["failed_hard_gates"] == 0 else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
