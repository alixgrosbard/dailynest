"""Dry-run for the Layer 3 sender-history routing enforcer.

Reproduces the decision logic in
claude_parser._enforce_sender_history_routing without touching the
parser or any LLM call. For each given user email, prints which kid
each sender's history would currently promote a Family/Unknown item to.

Read-only against the SQLite file. Open in immutable URI mode so even an
accidental write would fail.

Usage on Render shell:

    DATABASE_PATH=/var/data/dailynest.db \\
      python3 scripts/dryrun_sender_history_routing.py \\
        --user-email beckykatzdavis@gmail.com \\
        --user-email jpkafenbaum@gmail.com \\
        --user-email <sarah-bober-email>

If DATABASE_PATH is unset, falls back to data/dailynest.db in the repo.

Optional --sender flags constrain output to senders matching those
strings (substring). Without --sender, every sender that has 1+
historical entities for the user is reported.
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
from typing import Dict, List


# === Helpers mirrored from claude_parser.py ===
# Kept in sync by hand. If the parser helpers drift, update both.

def _sender_match_key(sender_raw: str) -> Dict[str, str]:
    s = (sender_raw or '').strip().lower()
    if not s:
        return {}
    email = ''
    m = re.search(r'<([^>]+)>', s)
    if m:
        email = m.group(1).strip()
    elif '@' in s:
        email = s.split()[-1].strip().strip('<>')
    domain = ''
    if email and '@' in email:
        domain = email.rsplit('@', 1)[-1].strip()
    return {'full': s, 'email': email, 'domain': domain}


def _sender_matches(historic_sender_lower: str, key: Dict[str, str]) -> bool:
    if not historic_sender_lower:
        return False
    full = key.get('full') or ''
    email = key.get('email') or ''
    domain = key.get('domain') or ''
    if full and full == historic_sender_lower:
        return True
    if email and email in historic_sender_lower:
        return True
    if domain and ('@' + domain) in historic_sender_lower:
        return True
    return False


def decide(distribution: Dict[str, int], registered_lower: set) -> Dict:
    """Apply the enforcer's decision rule to one sender's distribution.

    Returns a dict with keys 'verdict' in {'route', 'leave-ambiguous',
    'leave-no-signal', 'leave-insufficient'} and 'kid' (None unless
    verdict == 'route').
    """
    dist = {k: v for k, v in distribution.items()
            if k and k.lower() in registered_lower}
    kids_with_any = [k for k, v in dist.items() if v >= 1]
    if not kids_with_any:
        return {'verdict': 'leave-no-signal', 'kid': None, 'dist': dist}
    if len(kids_with_any) >= 2:
        return {'verdict': 'leave-ambiguous', 'kid': None, 'dist': dist}
    kid = kids_with_any[0]
    if dist[kid] < 2:
        return {'verdict': 'leave-insufficient', 'kid': None, 'dist': dist}
    return {'verdict': 'route', 'kid': kid, 'dist': dist}


def fetch_user(cur, email: str):
    cur.execute(
        "SELECT id, email, display_name FROM users WHERE lower(email) = lower(?)",
        (email,),
    )
    return cur.fetchone()


def fetch_children(cur, user_id: str) -> List[str]:
    cur.execute(
        "SELECT name FROM children WHERE user_id = ? AND name IS NOT NULL AND name != ''",
        (user_id,),
    )
    return [row['name'] for row in cur.fetchall() if row['name']]


def fetch_history_rows(cur, user_id: str, days: int) -> List[Dict]:
    cur.execute(
        f"""SELECT pe.sender       AS sender,
                   ee.child_name   AS child_name,
                   ee.last_seen    AS last_seen
            FROM extracted_entities ee
            JOIN processed_emails pe
              ON pe.email_id = ee.source_email_id
             AND pe.user_id  = ee.user_id
            WHERE ee.user_id = ?
              AND ee.source_email_id IS NOT NULL
              AND ee.source_email_id != ''
              AND ee.last_seen >= datetime('now', '-{int(days)} days')""",
        (user_id,),
    )
    return [dict(r) for r in cur.fetchall()]


def analyze_user(conn, email: str, sender_filters: List[str]) -> None:
    cur = conn.cursor()
    user = fetch_user(cur, email)
    if not user:
        print(f"\n{email}: no user row")
        return
    user_id = user['id']
    kids = fetch_children(cur, user_id)
    registered_lower = {k.lower() for k in kids}
    print("\n" + "=" * 76)
    print(f"User: {email}  ({user['display_name'] or '-'})  user_id={user_id}")
    print(f"Registered kids: {kids or '(none)'}")
    if not registered_lower:
        print("Skipping: no registered children.")
        return

    rows = fetch_history_rows(cur, user_id, days=180)
    if not rows:
        print("No sender-history rows in last 180 days. Layer 3 won't fire.")
        return

    # Bucket by sender. Each sender carries 90-day and 180-day distributions.
    from datetime import datetime, timedelta
    cutoff_90 = (datetime.now() - timedelta(days=90)).strftime('%Y-%m-%d %H:%M:%S')

    by_sender: Dict[str, Dict[str, Dict[str, int]]] = {}
    for r in rows:
        sender = (r.get('sender') or '').strip().lower()
        if not sender:
            continue
        kid = (r.get('child_name') or '').strip()
        if not kid or kid.lower() not in registered_lower:
            continue
        bucket = by_sender.setdefault(sender, {'d90': {}, 'd180': {}})
        bucket['d180'][kid] = bucket['d180'].get(kid, 0) + 1
        if (r.get('last_seen') or '') >= cutoff_90:
            bucket['d90'][kid] = bucket['d90'].get(kid, 0) + 1

    if not by_sender:
        print("No sender history maps to a registered kid.")
        return

    # Optional sender filter (substring, case-insensitive).
    filt = [s.strip().lower() for s in sender_filters if s.strip()]

    def keep(s: str) -> bool:
        if not filt:
            return True
        return any(f in s for f in filt)

    matching = [s for s in by_sender if keep(s)]
    if filt and not matching:
        print(f"No senders match filter {filt}")
        return

    matching.sort(key=lambda s: sum(by_sender[s]['d180'].values()), reverse=True)

    header = f"{'verdict':<22} {'kid':<14} {'window':<6} {'dist':<32}  sender"
    print("\n" + header)
    print("-" * len(header))
    for sender in matching[:40]:
        d90 = by_sender[sender]['d90']
        d180 = by_sender[sender]['d180']
        # The enforcer prefers 90-day data; falls back to 180 only when 90 is empty.
        if d90:
            distribution, window = d90, '90d'
        else:
            distribution, window = d180, '180d'
        decision = decide(distribution, registered_lower)
        verdict = decision['verdict']
        kid = decision['kid'] or '-'
        dist_str = ', '.join(f"{k}={v}" for k, v in sorted(distribution.items()))
        print(f"{verdict:<22} {kid:<14} {window:<6} {dist_str:<32}  {sender[:90]}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--user-email', action='append', default=[],
                        help='User email to analyze (repeatable).')
    parser.add_argument('--sender', action='append', default=[],
                        help='Filter to senders containing this substring '
                             '(repeatable; case-insensitive).')
    parser.add_argument('--db', default=None,
                        help='Override DB path. Defaults to $DATABASE_PATH '
                             'or data/dailynest.db.')
    args = parser.parse_args()

    db_path = args.db or os.environ.get('DATABASE_PATH') \
        or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        'data', 'dailynest.db')
    if not os.path.exists(db_path):
        print(f"DB not found at {db_path}. Set --db or DATABASE_PATH.",
              file=sys.stderr)
        return 1

    uri = f"file:{db_path}?mode=ro&immutable=1"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row

    if not args.user_email:
        print("Pass --user-email at least once.", file=sys.stderr)
        return 1
    for email in args.user_email:
        analyze_user(conn, email, args.sender)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
