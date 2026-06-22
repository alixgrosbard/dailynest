"""Runner for the JUDGE golden set.

Two modes:

  * default (no judge yet) — load every case in `eval/judge_golden/`, VALIDATE it
    (well-formedness + the authoring invariants in JudgeCase.validate), and print
    the set's balance across the five buckets and the should-be-blank /
    should-show split. This is what runs today, before the judge engine exists, so
    the test net is provably in place and balanced.

  * scoring — when a judge callable is available, `score(judge_fn)` runs it over
    every case and prints the calibration report (blank-abstention, false
    attribution, commit rate, privacy leaks).

Offline, no production imports. CI-style: a non-zero exit means the SET itself is
malformed or unbalanced (an authoring regression), independent of any judge.

    python -m eval.judge_runner            # validate + balance report
    python -m eval.judge_runner --json     # machine-readable
"""

from __future__ import annotations

import glob
import json
import os
import sys

from eval.judge_schema import JudgeCase, BUCKETS

GOLDEN_DIR = os.path.join(os.path.dirname(__file__), "judge_golden")

# The set is small at birth; these are the balance floors that keep it honest as
# it grows. Every bucket must be represented, and the should-be-blank core (the
# abstention test) must not be a token afterthought.
MIN_PER_BUCKET = 2
MIN_BLANK_CASES = 4
MIN_SHOW_CASES = 4


def load_cases(path: str = GOLDEN_DIR) -> list:
    cases = []
    for fp in sorted(glob.glob(os.path.join(path, "*.json"))):
        cases.append(JudgeCase.load(fp))
    return cases


def validate_set(cases: list) -> dict:
    """Return {ok, problems, balance}. `problems` is a flat list of human strings;
    `ok` is False if any case is malformed or the balance floors aren't met."""
    problems = []
    ids = set()
    for c in cases:
        if c.id in ids:
            problems.append(f"duplicate case id {c.id!r}")
        ids.add(c.id)
        for p in c.validate():
            problems.append(f"{c.id}: {p}")

    by_bucket = {b: 0 for b in BUCKETS}
    for c in cases:
        if c.bucket in by_bucket:
            by_bucket[c.bucket] += 1
    n_blank = sum(1 for c in cases if c.should_be_blank())
    n_show = sum(1 for c in cases if c.should_show())

    for b, n in by_bucket.items():
        if n < MIN_PER_BUCKET:
            problems.append(f"bucket {b!r} has {n} case(s); need >= {MIN_PER_BUCKET}")
    if n_blank < MIN_BLANK_CASES:
        problems.append(f"only {n_blank} should-be-blank case(s); "
                        f"need >= {MIN_BLANK_CASES}")
    if n_show < MIN_SHOW_CASES:
        problems.append(f"only {n_show} should-show case(s); need >= {MIN_SHOW_CASES}")

    return {
        "ok": not problems,
        "problems": problems,
        "balance": {"total": len(cases), "by_bucket": by_bucket,
                    "should_be_blank": n_blank, "should_show": n_show},
    }


def score(judge_fn, path: str = GOLDEN_DIR):
    """Run a judge over the set and return the calibration Report."""
    from eval.judge_scorer import score_all
    return score_all(load_cases(path), judge_fn)


def main(argv=None):
    argv = argv or sys.argv[1:]
    as_json = "--json" in argv
    cases = load_cases()
    result = validate_set(cases)

    if as_json:
        print(json.dumps(result, indent=2))
    else:
        bal = result["balance"]
        print(f"JUDGE golden set: {bal['total']} cases")
        print(f"  should-be-blank: {bal['should_be_blank']}   "
              f"should-show: {bal['should_show']}")
        print("  by bucket:")
        for b, n in bal["by_bucket"].items():
            print(f"    {b:20s} {n}")
        if result["problems"]:
            print(f"\n  {len(result['problems'])} PROBLEM(S):")
            for p in result["problems"]:
                print(f"    - {p}")
        else:
            print("\n  OK — set is well-formed and balanced.")

    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
