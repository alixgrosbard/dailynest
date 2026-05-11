"""Dry-run for the same-school-sibling demoter added to
claude_parser._enforce_school_routing (Tier 2 Case A).

Simulates the new branch against historical pending_events to report how
many existing rows would have been demoted from a specific kid to Family
if the demoter had been live. Per-user counts + sample rows so the impact
can be eyeballed before the runtime change ships.

What the demoter does (mirrored here, line for line):
  1. Compute school_tokens() per kid (acronym derivation + numeric tokens,
     same as production at claude_parser.py:2260).
  2. A kid has a "same-school sibling" if their token set intersects with
     any other registered kid's set.
  3. For a pending_events row attributed to a registered kid:
       - Reconstruct the haystack (subject + sender + title + description).
       - Check mentions_their_school: any of the kid's tokens in haystack.
       - If yes AND the kid has a same-school sibling AND the kid's name
         or any alias is NOT in haystack (word-boundary) → WOULD DEMOTE.

Read-only against the SQLite file. Open in immutable URI mode so even
an accidental write would fail.

Usage on Render shell:

    DATABASE_PATH=/var/data/dailynest.db \\
      python3 scripts/dryrun_same_school_demoter.py

If DATABASE_PATH is unset, falls back to data/dailynest.db in the repo.

Optional --days N to widen or narrow the window (default 90).
Optional --user EMAIL to scope the report to one user.
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict


# Inlined from claude_parser._enforce_school_routing.school_tokens so this
# script can run without importing claude_parser (which pulls in anthropic
# and requires ANTHROPIC_API_KEY). If you change school_tokens in
# production, mirror the change here in the same commit.
def school_tokens(school_name: str) -> set:
    tokens: set = set()
    words = [w.strip().lower() for w in (school_name or '').replace('-', ' ').split()]
    for w in words:
        if w in ('school', 'academy', 'elementary', 'middle', 'high'):
            continue
        if len(w) >= 4 or w.isdigit() or (len(w) >= 2 and any(ch.isdigit() for ch in w)):
            tokens.add(w)
    significant = [w for w in words
                   if w and w not in ('school', 'academy', 'elementary',
                                      'middle', 'high', 'the', 'of', 'and')]
    if len(significant) >= 2:
        acronym = ''.join(w[0] for w in significant if w)
        if len(acronym) >= 2:
            tokens.add(acronym)
    if not tokens:
        whole = (school_name or '').lower().strip()
        if whole:
            tokens.add(whole)
    return tokens


def build_aliases(name: str, keywords) -> set:
    """Mirror the precompute block in _enforce_school_routing: registered
    name + first-token (for multi-word names like "Emmie Senio") + any
    onboarding keywords (list or comma-string)."""
    name_lower = (name or '').strip().lower()
    if not name_lower:
        return set()
    aliases = {name_lower}
    # Multi-word registered name: emails usually refer to the kid by
    # first name only ("Emmie -- Friday play club"). Add the first
    # token as an additional alias. No-op for single-word names.
    tokens = name_lower.split()
    if tokens and tokens[0] != name_lower:
        aliases.add(tokens[0])
    if isinstance(keywords, list):
        for k in keywords:
            if isinstance(k, str) and k.strip():
                aliases.add(k.strip().lower())
    elif isinstance(keywords, str) and keywords:
        for k in keywords.split(','):
            alias = k.strip().lower()
            if alias:
                aliases.add(alias)
    return aliases


def compile_pattern(aliases: set):
    if not aliases:
        return None
    return re.compile(r'\b(' + '|'.join(re.escape(a) for a in aliases) + r')\b')


def open_db_readonly(db_path: str) -> sqlite3.Connection:
    """Open SQLite in immutable URI mode so even an accidental write fails."""
    uri = f"file:{db_path}?mode=ro&immutable=1"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=90,
                    help="Window of pending_events to scan (default 90).")
    ap.add_argument("--user", type=str, default=None,
                    help="Optional: scope to one user by email.")
    args = ap.parse_args()

    db_path = os.environ.get("DATABASE_PATH") or "data/dailynest.db"
    if not os.path.exists(db_path):
        print(f"DB not found: {db_path}", file=sys.stderr)
        return 1

    conn = open_db_readonly(db_path)
    cur = conn.cursor()

    # Load children, group by user. Build per-user precompute mirroring
    # the production validator.
    child_rows = cur.execute(
        "SELECT user_id, name, school, keywords FROM children "
        "WHERE name IS NOT NULL AND TRIM(name) != ''"
    ).fetchall()

    # user_id -> {kid_lower: {tokens, aliases, pattern, school_str}}
    per_user_kids: dict = defaultdict(dict)
    for r in child_rows:
        uid = r["user_id"]
        name = (r["name"] or "").strip()
        kid_lower = name.lower()
        if not kid_lower:
            continue
        school = (r["school"] or "").strip()
        toks = school_tokens(school) if school else set()
        aliases = build_aliases(name, r["keywords"])
        per_user_kids[uid][kid_lower] = {
            "name": name,
            "school": school,
            "tokens": toks,
            "aliases": aliases,
            "pattern": compile_pattern(aliases),
        }

    # Same-school sibling map per user
    same_school_by_user: dict = {}
    for uid, kids in per_user_kids.items():
        same_school_siblings = {
            k: any(
                kids[k]["tokens"] and (kids[k]["tokens"] & kids[other]["tokens"])
                for other in kids if other != k
            )
            for k in kids
        }
        same_school_by_user[uid] = same_school_siblings

    # At-risk users: have at least one kid with a same-school sibling
    at_risk_users = {uid for uid, m in same_school_by_user.items()
                     if any(m.values())}

    # Lookup user email (for nicer reporting)
    user_email_by_id: dict = {}
    if at_risk_users:
        placeholders = ",".join(["?"] * len(at_risk_users))
        for row in cur.execute(
            f"SELECT id, email FROM users WHERE id IN ({placeholders})",
            tuple(at_risk_users),
        ).fetchall():
            user_email_by_id[row["id"]] = row["email"] or ""

    # If --user provided, narrow to that one user
    if args.user:
        target_uid = next(
            (uid for uid, email in user_email_by_id.items()
             if email.lower() == args.user.lower()),
            None,
        )
        if not target_uid:
            print(f"No at-risk user with email {args.user}", file=sys.stderr)
            return 1
        at_risk_users = {target_uid}

    print(f"== Same-school demoter dry-run ({args.days}-day window) ==")
    print(f"Total users with same-school siblings: {len(at_risk_users)}")
    print()

    if not at_risk_users:
        print("No at-risk users found. Nothing to simulate.")
        return 0

    # For each at-risk user, load pending_events in the window with a
    # registered-kid attribution, joined to processed_emails for sender/
    # subject (matching the production haystack).
    placeholders = ",".join(["?"] * len(at_risk_users))
    rows = cur.execute(
        f"""
        SELECT pe.event_id, pe.user_id, pe.child_name,
               pe.title, pe.description, pe.created_at,
               proc.subject AS source_subject,
               proc.sender  AS source_sender
          FROM pending_events pe
          LEFT JOIN processed_emails proc
            ON proc.email_id = pe.source_email_id
           AND proc.user_id  = pe.user_id
         WHERE pe.user_id IN ({placeholders})
           AND pe.created_at >= datetime('now', '-{int(args.days)} days')
           AND pe.child_name IS NOT NULL
           AND LOWER(TRIM(pe.child_name)) NOT IN ('family', 'both', 'unknown', '')
        """,
        tuple(at_risk_users),
    ).fetchall()
    conn.close()

    total_candidates = 0
    total_would_demote = 0
    demotes_per_user: Counter = Counter()
    samples_per_user: defaultdict = defaultdict(list)

    for r in rows:
        uid = r["user_id"]
        kids = per_user_kids.get(uid, {})
        if not kids:
            continue
        child_lower = (r["child_name"] or "").strip().lower()
        kid_info = kids.get(child_lower)
        if not kid_info or not kid_info["tokens"]:
            continue
        if not same_school_by_user[uid].get(child_lower, False):
            continue  # no same-school sibling for this kid → not at risk

        # Reconstruct haystack to match production at claude_parser.py:2430-2436
        haystack = " ".join([
            str(r["source_subject"] or ""),
            "",                                # source_subject_full not stored on pending_events
            str(r["source_sender"] or ""),
            str(r["title"] or ""),
            str(r["description"] or ""),
        ]).lower()

        # mentions_their_school
        if not any(t in haystack for t in kid_info["tokens"]):
            continue

        total_candidates += 1

        # Kid name/alias check (word-boundary)
        pat = kid_info["pattern"]
        if pat and pat.search(haystack):
            continue  # would PRESERVE

        # Would demote
        total_would_demote += 1
        demotes_per_user[uid] += 1
        if len(samples_per_user[uid]) < 10:
            samples_per_user[uid].append({
                "event_id": r["event_id"],
                "child_name": r["child_name"],
                "title": (r["title"] or "")[:80],
                "subject": (r["source_subject"] or "")[:80],
                "sender": (r["source_sender"] or "")[:60],
                "kid_tokens": sorted(kid_info["tokens"]),
                "created_at": r["created_at"],
            })

    print(f"Total candidate rows (mentions_their_school + same-school sibling): {total_candidates}")
    print(f"Total WOULD-DEMOTE (no kid name/alias in haystack):                 {total_would_demote}")
    if total_candidates:
        pct = 100.0 * total_would_demote / total_candidates
        print(f"Demote rate among candidates:                                       {pct:.1f}%")
    print()

    print("-- Per-user demote counts --")
    for uid, count in demotes_per_user.most_common():
        label = user_email_by_id.get(uid, uid) or uid
        print(f"  {count:>5}  {label}")
    print()

    print("-- Sample rows per user (up to 10 each) --")
    for uid in demotes_per_user:
        label = user_email_by_id.get(uid, uid) or uid
        print(f"\n  USER: {label}  (would demote {demotes_per_user[uid]})")
        kids = per_user_kids.get(uid, {})
        kid_strs = ", ".join(
            f"{info['name']} ({info['school'] or 'no school'})"
            for info in kids.values()
        )
        print(f"  kids: {kid_strs}")
        for s in samples_per_user[uid]:
            print(f"    [{s['child_name']:>10}] {s['title']!r}")
            print(f"      subject: {s['subject']!r}")
            print(f"      sender:  {s['sender']!r}")
            print(f"      tokens:  {s['kid_tokens']}")
            print(f"      created: {s['created_at']}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
