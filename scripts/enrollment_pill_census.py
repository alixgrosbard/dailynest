"""ACCEPTANCE ARTIFACT (R2) for ENROLLMENT_PILL — rendered digest bytes,
flag OFF vs flag ON, reported as a pill census.

Renders the REAL rows from the digests delivered 2026-07-29 07:00 ET to
laurajill.altman, heather.n.soffer and anne.s.bruder (pulled from
digest_history stored HTML via /admin/last-digest-html) through the LIVE row
renderers, twice: once with ENROLLMENT_PILL_ENABLED unset (must be
byte-identical to today) and once with it set to 1.

The census counter is copied verbatim from scripts/pill_census.py (commit
892b5e3, the delivered-bytes fleet baseline: 161 rows / 121 named / 19 Family /
21 blank) so the numbers are directly comparable.

Household enrollment is a fixture PREMISE — no prod DB is reachable from a
worktree. Each premise states the founder's condition ("exactly one kid enrolled
in that program") and is listed in the JSON output so it can be checked against
/admin/kid-profiles + Settings.

    python3 scripts/enrollment_pill_census.py            # print the report
    python3 scripts/enrollment_pill_census.py --json out.json
"""
import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database                      # noqa: E402
from digest_sender import DigestSender             # noqa: E402


# --------------------------- census (verbatim) -----------------------------

def census(html):
    """From scripts/pill_census.py @ 892b5e3 — unchanged, so the counts here
    mean the same thing as the delivered-bytes baseline."""
    rows = re.split(r'<!--dn-row-->', html)[1:]
    out = {'rows': 0, 'family': 0, 'named': 0, 'nopill': 0, 'names': {}}
    for r in rows:
        out['rows'] += 1
        pills = re.findall(r'border-radius:100px;[^>]*>([^<]{1,40})</span>', r)
        pills = [p.strip() for p in pills if p.strip()]
        if not pills:
            out['nopill'] += 1
        elif any(p.lower() == 'family' for p in pills):
            out['family'] += 1
        else:
            out['named'] += 1
            for p in pills:
                out['names'][p] = out['names'].get(p, 0) + 1
    return out


# ------------------------------- fixtures ----------------------------------

PPAC = "Plymouth Performing Arts Center <boxoffice@plymouthpac.org>"
RAMAPO = "Ramapo Camp Office <office@ramapocamp.com>"
SPRINGLAKE = "Spring Lake Day Camp <info@springlakedaycamp.com>"
GYM = "Precision Gymnastics <team@precisiongymnastics.com>"
SL_SCHOOL = "Spring Lake School <nurse@springlakeschool.org>"

HOUSEHOLDS = [
    {
        "user": "laurajill.altman",
        "premise": "Nora does theater at Plymouth Performing Arts Center and "
                   "gymnastics at Precision; Beau does neither.",
        "kids": [
            {"name": "Nora", "school": "Plymouth Elementary",
             "activities": ["Plymouth Performing Arts Center",
                            "Precision Gymnastics"]},
            {"name": "Beau", "school": "Plymouth Elementary",
             "activities": ["Plymouth Youth Soccer"]},
        ],
        "rows": [
            ("event", "Plymouth Performing Arts Center: Honk JR, Camp Performance",
             "", PPAC, "blank"),
            ("event", "Plymouth Performing Arts Center: Xanadu JR, Camp Performance",
             "", PPAC, "blank"),
            ("event", "Jungle Book Kids, Camp Performance", "", PPAC, "blank"),
            ("event", "Wizard of Oz Young Performers Edition Performance",
             "Family", PPAC, "Family"),
            ("action", "Review Precision Gymnastics fall recreational schedule "
                       "and register", "Family", GYM, "Family"),
            # controls that are already CORRECT
            ("event", "Family Funday at Dan & Neha's", "Family",
             "A Parent <parent@example.com>", "Family"),
            ("action", "Watch for tickets to go on sale for Kids' Night on "
                       "Broadway", "Family", "Broadway <news@broadway.com>",
             "Family"),
        ],
    },
    {
        "user": "heather.n.soffer",
        "premise": "Charles + Luca both at Spring Lake Day Camp; Charles in the "
                   "Junior Camp / Preschool division and entering Kindergarten, "
                   "Luca in Senior Camp.",
        "kids": [
            {"name": "Charles", "school": "Spring Lake School",
             "camp": "Spring Lake Day Camp",
             "activities": ["Junior Camp", "Preschool"],
             "current_grade": "kindergarten"},
            {"name": "Luca", "school": "Spring Lake School",
             "camp": "Spring Lake Day Camp",
             "activities": ["Senior Camp"], "current_grade": "3rd"},
        ],
        "rows": [
            ("action", "No stuffed animals or toys to Junior Camp", "Family",
             SPRINGLAKE, "Family"),
            ("action", "Review Kindergarten 2026 transition schedule attachment "
                       "and arrange pickup", "Family", SL_SCHOOL, "Family"),
            ("event", "Spring Lake Day Camp: Summer Camp 2026 End Date "
                      "(Preschool Location)", "", SPRINGLAKE, "blank"),
            # controls that are already CORRECT
            ("event", "Spring Lake Day Camp: Last day of camp", "Charles,Luca",
             SPRINGLAKE, "Charles,Luca"),
            ("action", "Monitor your child for pertussis symptoms", "Unknown",
             SL_SCHOOL, "blank"),
            ("action", "Contact your healthcare provider", "Unknown",
             SL_SCHOOL, "blank"),
        ],
    },
    {
        "user": "anne.s.bruder",
        "premise": "Caroline + Teddy BOTH at Camp Ramapo, so theme days belong "
                   "to both.",
        "kids": [
            {"name": "Caroline", "school": "Ridgewood Day School",
             "camp": "Camp Ramapo"},
            {"name": "Teddy", "school": "Ridgewood Day School",
             "camp": "Camp Ramapo"},
        ],
        "rows": [
            ("event", "Ramapo Camp Office: Superhero Day", "", RAMAPO, "blank"),
            ("event", "Ramapo Camp Office: Camouflage Day", "", RAMAPO, "blank"),
            ("event", "Ramapo Camp Office: Week 7 Theme Day: Tie-Dye Day", "",
             RAMAPO, "blank"),
            ("event", "Week 8 Theme Day: Ramapo Green Out", "Family", RAMAPO,
             "Family"),
        ],
    },
]

# Flags production appears to run (see tests/test_enrollment_pill.py::prod_like).
PROD_FLAGS = {
    "PROGRAM_PREFIX_ENABLED": "1",
    "BLANK_ATTRIBUTION_ENABLED": "1",
    "UNKNOWN_PILLLESS_ENFORCED": "1",
}


def _build(hh):
    d = tempfile.mkdtemp()
    db = Database(db_path=d + "/census.db")
    uid = db.create_user(hh["user"] + "@example.com", "g-" + hh["user"],
                         hh["user"])
    for k in hh["kids"]:
        db.add_child(user_id=uid, name=k["name"], school=k.get("school", ""))
        fields = {f: k[f] for f in ("camp", "activities", "current_grade")
                  if f in k}
        if fields:
            row = [c for c in db.get_user_children(uid)
                   if c["name"] == k["name"]][0]
            db.update_child(row["id"], **fields)
    s = DigestSender(gmail_client=MagicMock(), base_url="http://localhost:5000",
                     database=db, user_id=uid)
    return s, d


def _render(hh, enrollment_on):
    for k, v in PROD_FLAGS.items():
        os.environ[k] = v
    if enrollment_on:
        os.environ["ENROLLMENT_PILL_ENABLED"] = "1"
    else:
        os.environ.pop("ENROLLMENT_PILL_ENABLED", None)
    s, d = _build(hh)
    try:
        chunks, per_row = [], []
        for kind, text, child, sender, observed in hh["rows"]:
            if kind == "event":
                html = s._v2_render_event_row({
                    "title": text, "child": child, "date": "2026-07-30",
                    "source_sender": sender})
            else:
                html = s._v2_render_action_row({
                    "task": text, "child": child, "deadline": "2026-07-30",
                    "source_sender": sender})
            chunks.append(html)
            c = census(html)
            per_row.append({
                "row": text,
                "delivered_2026_07_29": observed,
                "label": (list(c["names"]) and ",".join(c["names"]))
                         or ("Family" if c["family"] else "(blank)"),
            })
        return census("".join(chunks)), per_row
    finally:
        shutil.rmtree(d, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    args = ap.parse_args()

    report = {"baseline_fleet_delivered_2026_07_29": {
        "rows": 161, "named": 121, "family": 19, "nopill": 21,
        "source": "docs/qa/PILL_BASELINE_2026-07-29_prefix.json (892b5e3)"},
        "households": []}
    tot_off = {"rows": 0, "named": 0, "family": 0, "nopill": 0}
    tot_on = dict(tot_off)

    for hh in HOUSEHOLDS:
        off, rows_off = _render(hh, False)
        on, rows_on = _render(hh, True)
        for k in tot_off:
            tot_off[k] += off[k]
            tot_on[k] += on[k]
        report["households"].append({
            "user": hh["user"], "enrollment_premise": hh["premise"],
            "before_flag_off": off, "after_flag_on": on,
            "rows_before": rows_off, "rows_after": rows_on,
        })
    report["totals"] = {"before_flag_off": tot_off, "after_flag_on": tot_on}

    print("PILL CENSUS — rendered row bytes, ENROLLMENT_PILL off vs on")
    print("=" * 72)
    for h in report["households"]:
        b, a = h["before_flag_off"], h["after_flag_on"]
        print(f"\n{h['user']}  ({b['rows']} rows)")
        print(f"  before: named={b['named']:2d}  Family={b['family']:2d}  "
              f"blank={b['nopill']:2d}")
        print(f"  after : named={a['named']:2d}  Family={a['family']:2d}  "
              f"blank={a['nopill']:2d}")
        for r_b, r_a in zip(h["rows_before"], h["rows_after"]):
            flag = "->" if r_b["label"] != r_a["label"] else "  "
            print(f"    {flag} {r_b['label']:>16} => {r_a['label']:<16} "
                  f"{r_b['row'][:52]}")
    t = report["totals"]
    print("\n" + "=" * 72)
    print(f"TOTAL before: rows={t['before_flag_off']['rows']} "
          f"named={t['before_flag_off']['named']} "
          f"Family={t['before_flag_off']['family']} "
          f"blank={t['before_flag_off']['nopill']}")
    print(f"TOTAL after : rows={t['after_flag_on']['rows']} "
          f"named={t['after_flag_on']['named']} "
          f"Family={t['after_flag_on']['family']} "
          f"blank={t['after_flag_on']['nopill']}")
    if args.json:
        with open(args.json, "w") as f:
            json.dump(report, f, indent=1)
        print(f"\nwrote {args.json}")


if __name__ == "__main__":
    main()
