"""Live-digest checker — measures the ACTUAL shipped digests against per-class
assertions, repeatably.

This is the OPS half of the eval (distinct from the offline golden harness): the
golden cases (eval/golden/*.json) are synthetic specs that gate CI; THIS reads real
customers' rendered digests via /admin/last-digest and asserts whether a known
failure class is currently broken or fixed. Reading the rendered digest is the most
faithful possible measurement -- it's literally what the customer saw (per the
digest_verification_faithfulness lesson: stored counters/per-id links are NOT
faithful; the rendered digest is).

Privacy: the assertions reference real customers, so they live in a gitignored
``eval/live_cases.local.json`` (never committed). This file is the generic runner.

Usage:
    DAILYNEST_ADMIN_KEY=... python -m eval.live_check
    python -m eval.live_check --key <ADMIN_KEY> --cases eval/live_cases.local.json

Each case in the cases file:
    {
      "account": "someone@example.com",
      "label": "Rachel: Cocoon contract should be ONE row, not two",
      "class": "cross_kid_dup",
      "must_contain": ["..."],          # substrings that MUST be present (lowercased)
      "must_not_contain": ["..."],      # substrings that must be ABSENT
      "max_count": {"cocoon": 1}        # a substring may appear at most N times
    }
A case PASSES only if every assertion holds. Exit code is non-zero if any FAIL.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request

BASE = os.environ.get("DAILYNEST_BASE_URL", "https://dailynest.io")
DEFAULT_CASES = os.path.join(os.path.dirname(__file__), "live_cases.local.json")


def fetch_digest_text(account: str, key: str, timeout: int = 90) -> str:
    url = f"{BASE}/admin/last-digest/{account}?key={key}&text=1"
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace").lower()


def check_case(case: dict, text: str) -> dict:
    fails = []
    for s in case.get("must_contain", []):
        if s.lower() not in text:
            fails.append(f"missing: {s!r}")
    for s in case.get("must_not_contain", []):
        if s.lower() in text:
            fails.append(f"should be absent: {s!r}")
    for s, n in (case.get("max_count") or {}).items():
        c = text.count(s.lower())
        if c > n:
            fails.append(f"{s!r} appears {c}x (max {n})")
    return {"label": case.get("label", case.get("account")),
            "klass": case.get("class", ""), "passed": not fails, "fails": fails}


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    key = os.environ.get("DAILYNEST_ADMIN_KEY", "")
    cases_path = DEFAULT_CASES
    if "--key" in argv:
        key = argv[argv.index("--key") + 1]
    if "--cases" in argv:
        cases_path = argv[argv.index("--cases") + 1]
    if not key:
        print("no admin key (set DAILYNEST_ADMIN_KEY or pass --key)"); return 2
    if not os.path.exists(cases_path):
        print(f"no cases file at {cases_path} (create a gitignored live_cases.local.json)"); return 2

    cases = json.load(open(cases_path, encoding="utf-8"))
    by_account = {}
    for c in cases:
        by_account.setdefault(c["account"], []).append(c)

    results = []
    for account, acc_cases in by_account.items():
        try:
            text = fetch_digest_text(account, key)
        except Exception as e:
            for c in acc_cases:
                results.append({"label": c.get("label"), "klass": c.get("class", ""),
                                "passed": False, "fails": [f"fetch error: {e}"]})
            continue
        for c in acc_cases:
            results.append(check_case(c, text))

    passed = sum(1 for r in results if r["passed"])
    print(f"\nLive digest checks — {passed}/{len(results)} passing\n")
    for r in results:
        mark = "PASS" if r["passed"] else "FAIL"
        print(f"  [{mark}] ({r['klass']}) {r['label']}")
        for f in r["fails"]:
            print(f"           - {f}")
    print()
    return 0 if passed == len(results) else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
