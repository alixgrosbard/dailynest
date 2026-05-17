"""heal_pending_event_titles.py

One-off heal for pending_events rows whose stored title still carries
a "Name -- " / "Family -- " prefix. The forward fix shipped in commit
fb28d2a (write-time title cleaner + kid resolver inside
add_pending_event); this heals historical rows that pre-date it.

Two effects per healable row:
  1. UPDATE title to the stripped form (clean_event_title against the
     user's kid roster).
  2. When the stripped prefix names a REGISTERED kid that disagrees
     with the stored child_name on first-token basis, UPDATE
     child_name to the registered kid's canonical full name.

Multi-match safety (intentional divergence from the live writer):
  - Live writer (add_pending_event): when >1 registered kids share
    the matched first token, the title is stripped but the override
    is skipped. The caller-supplied child_name was a fresh extraction
    that turn, so cleaning the title without correcting kid is
    acceptable — the row is brand new.
  - This heal: when >1 registered kids share the matched first token,
    the row is LEFT UNTOUCHED entirely (title strip ALSO skipped).
    The stored child_name may have been hand-corrected by the parent,
    referenced in item_assignments/On Deck, or otherwise be the source
    of truth. Stripping the title without the kid override would
    produce a clean title attributed to the wrong kid with no
    breadcrumb of why. Safer to leave alone and surface the row in
    the dry-run sample so a human can resolve it.

Usage on Render shell:

    export DATABASE_PATH=/var/data/dailynest.db
    python3 scripts/heal_pending_event_titles.py --dry-run --user=rachel.senio@gmail.com
    python3 scripts/heal_pending_event_titles.py --apply --user=rachel.senio@gmail.com
    python3 scripts/heal_pending_event_titles.py --dry-run
    python3 scripts/heal_pending_event_titles.py --apply

Safety:
  - Default mode is dry-run; --apply is required to write.
  - Per-row UPDATE keyed on rowid, wrapped in BEGIN IMMEDIATE so the
    write lock is held only for one row at a time (live digests stay
    unblocked).
  - Idempotent: the WHERE filter pulls all rows AND the title is only
    UPDATEd when clean_event_title returns a changed value. Re-running
    is a safe no-op.
  - CSV audit log per run with before/after values (rowid, event_id,
    user_id, old_title, new_title, old_child_name, new_child_name).
  - Pre/post unfilled count snapshot proves the heal moved the
    predicted count.
"""

from __future__ import annotations

import argparse
import csv
import os
import sqlite3
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from database import Database  # noqa: E402
from title_utils import clean_event_title  # noqa: E402


def fetch_users(db: Database, only_user_id: str = None) -> list:
    sql = "SELECT id, email FROM users"
    params: list = []
    if only_user_id:
        sql += " WHERE id = ?"
        params.append(only_user_id)
    sql += " ORDER BY email"
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]


def fetch_events_for_user(db: Database, user_id: str) -> list:
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            "SELECT rowid, event_id, user_id, title, child_name, start_time "
            "FROM pending_events WHERE user_id = ? ORDER BY rowid",
            (user_id,),
        )
        return [dict(r) for r in cur.fetchall()]


def fetch_roster_names(db: Database, user_id: str) -> list:
    """Same shape add_pending_event builds at write-time: full names +
    first tokens, deduped, generic labels excluded (the helper handles
    those separately)."""
    children = db.get_user_children(user_id) or []
    out: list = []
    seen: set = set()
    for c in children:
        n = (c.get('name') or '').strip()
        if not n:
            continue
        if n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)
        first = n.split()[0]
        if first and first.lower() not in seen:
            seen.add(first.lower())
            out.append(first)
    return out


def resolve_canonical_kid(matched_name: str, children: list) -> list:
    """Return list of registered kid full names whose first-token
    matches the matched_name (1 = clean override, >1 = ambiguous,
    skip)."""
    matched_first = matched_name.split()[0].lower()
    canon: list = []
    for c in children:
        cname = (c.get('name') or '').strip()
        if not cname:
            continue
        if (cname.lower() == matched_name.lower()
                or cname.split()[0].lower() == matched_first):
            if cname not in canon:
                canon.append(cname)
    return canon


def heal_one(db: Database, rowid: int,
             new_title: str, new_child_name: str) -> None:
    """UPDATE one row, BEGIN IMMEDIATE per row to minimize lock-hold.
    Only writes the fields that actually changed."""
    sets: list = []
    params: list = []
    if new_title is not None:
        sets.append("title = ?")
        params.append(new_title)
    if new_child_name is not None:
        sets.append("child_name = ?")
        params.append(new_child_name)
    if not sets:
        return
    params.append(rowid)
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            cur.execute(
                f"UPDATE pending_events SET {', '.join(sets)} WHERE rowid = ?",
                params,
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def count_dirty_rows(db: Database, only_user_id: str = None) -> int:
    """Conservative count: any row whose title starts with a word
    followed by a separator. Imprecise — could overcount titles that
    legitimately start with "Spring -- ..." (Spring being a place
    name, not a kid) — but useful as a directional pre/post snapshot."""
    sql = (
        "SELECT COUNT(*) FROM pending_events "
        "WHERE title LIKE '% -- %' OR title LIKE '% – %' "
        "   OR title LIKE '% — %' OR title LIKE '%: %'"
    )
    params: list = []
    if only_user_id:
        sql += " AND user_id = ?"
        params.append(only_user_id)
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(sql, params)
        return int(cur.fetchone()[0] or 0)


def main() -> int:
    p = argparse.ArgumentParser(
        description="Heal pending_events titles with surviving 'Name -- ' prefixes."
    )
    p.add_argument('--apply', action='store_true',
                   help='Actually UPDATE rows. Default is dry-run.')
    p.add_argument('--dry-run', action='store_true',
                   help='Explicit dry-run flag (same as omitting --apply).')
    p.add_argument('--user', help='Restrict to a single user by email.')
    p.add_argument('--sample', type=int, default=10,
                   help='Show this many sample heals per category in dry-run output.')
    args = p.parse_args()

    if args.apply and args.dry_run:
        print("Error: --apply and --dry-run are mutually exclusive.", file=sys.stderr)
        return 2
    apply_mode = bool(args.apply)

    db_path = os.environ.get("DATABASE_PATH") or "data/dailynest.db"
    if not os.path.exists(db_path):
        print(f"DB not found at {db_path}", file=sys.stderr)
        return 2

    db = Database()
    print(f"== heal_pending_event_titles ==")
    print(f"   sqlite: {sqlite3.sqlite_version}")
    print(f"   mode:   {'APPLY' if apply_mode else 'DRY-RUN'}")
    print(f"   db:     {db_path}")

    only_user_id = None
    if args.user:
        u = db.get_user_by_email(args.user.strip())
        if not u:
            print(f"Error: no user found for email {args.user!r}", file=sys.stderr)
            return 1
        only_user_id = u['id']
        print(f"   user:   {args.user} (uid={only_user_id[:8]})")
    else:
        print(f"   user:   ALL USERS")
    print()

    users = fetch_users(db, only_user_id=only_user_id)
    if not users:
        print("No users matched.")
        return 0

    # Categorize every row of every user.
    title_only_heal: list = []           # title changes, kid stays
    title_and_kid_heal: list = []        # title changes AND kid resolver fires
    multi_match_skip_override: list = []  # title strips, but kid override skipped (ambiguous)
    untouched: list = []                 # title passes through (cleanest)

    for user in users:
        children = db.get_user_children(user['id']) or []
        roster = fetch_roster_names(db, user['id'])
        events = fetch_events_for_user(db, user['id'])
        for ev in events:
            old_title = ev.get('title') or ''
            old_kid = ev.get('child_name') or ''
            if not old_title:
                continue
            new_title, matched_name, matched_generic = clean_event_title(
                old_title, roster
            )
            new_kid = None  # only set when override fires
            if new_title == old_title:
                untouched.append(ev)
                continue

            # Title would change. Decide whether kid override also fires.
            if matched_name:
                canon = resolve_canonical_kid(matched_name, children)
                if len(canon) > 1:
                    # Ambiguous — title strips, kid skips.
                    multi_match_skip_override.append({
                        **ev, '_new_title': new_title,
                        '_matched_name': matched_name,
                        '_canonical_candidates': canon,
                    })
                    continue
                if canon:
                    canonical = canon[0]
                    kid_first = (old_kid.strip().split() or [''])[0].lower()
                    if kid_first != canonical.split()[0].lower():
                        new_kid = canonical

            if new_kid is not None:
                title_and_kid_heal.append({
                    **ev, '_new_title': new_title,
                    '_new_child_name': new_kid,
                })
            else:
                title_only_heal.append({
                    **ev, '_new_title': new_title,
                })

    total_heal = len(title_only_heal) + len(title_and_kid_heal)
    print(f"Categorization across {len(users)} user(s):")
    print(f"  title_only_heal:           {len(title_only_heal)}")
    print(f"  title_and_kid_heal:        {len(title_and_kid_heal)}")
    print(f"  multi_match_skip_override: {len(multi_match_skip_override)}  (title would strip but kid override is ambiguous; LEFT UNTOUCHED)")
    print(f"  untouched:                 {len(untouched)}")
    print()

    if title_only_heal:
        print(f"--- Sample title_only_heal (up to {args.sample}) ---")
        for ev in title_only_heal[:args.sample]:
            print(f"  uid={ev['user_id'][:8]} date={(ev.get('start_time') or '')[:10]} "
                  f"kid={ev.get('child_name')!r}")
            print(f"      old={ev.get('title')!r}")
            print(f"      new={ev['_new_title']!r}")
        print()

    if title_and_kid_heal:
        print(f"--- Sample title_and_kid_heal (up to {args.sample}) ---")
        for ev in title_and_kid_heal[:args.sample]:
            print(f"  uid={ev['user_id'][:8]} date={(ev.get('start_time') or '')[:10]}")
            print(f"      old_title={ev.get('title')!r}")
            print(f"      new_title={ev['_new_title']!r}")
            print(f"      old_kid  ={ev.get('child_name')!r}")
            print(f"      new_kid  ={ev['_new_child_name']!r}")
        print()

    if multi_match_skip_override:
        print(f"--- Sample multi_match_skip_override (up to {args.sample}) ---")
        for ev in multi_match_skip_override[:args.sample]:
            print(f"  uid={ev['user_id'][:8]} date={(ev.get('start_time') or '')[:10]} "
                  f"matched={ev['_matched_name']!r} candidates={ev['_canonical_candidates']!r}")
            print(f"      title would change to {ev['_new_title']!r}; LEFT UNTOUCHED")
        print()

    if not apply_mode:
        print(f"Would heal {total_heal} row(s). Re-run with --apply to actually write.")
        return 0

    if total_heal == 0:
        print("Nothing to apply.")
        return 0

    pre_count = count_dirty_rows(db, only_user_id=only_user_id)
    audit_dir = os.path.dirname(os.path.abspath(__file__))
    audit_path = os.path.join(
        audit_dir,
        f"heal_titles_audit_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
    )
    print(f"Audit log: {audit_path}")
    audit_fh = open(audit_path, 'w', newline='', encoding='utf-8')
    audit_writer = csv.writer(audit_fh)
    audit_writer.writerow([
        'rowid', 'event_id', 'user_id',
        'old_title', 'new_title',
        'old_child_name', 'new_child_name',
        'status', 'error',
    ])

    healed = 0
    failed = 0
    started = datetime.now()
    try:
        # Run title_and_kid_heal first (more invasive), then title_only.
        for ev in title_and_kid_heal + title_only_heal:
            new_title = ev['_new_title']
            new_kid = ev.get('_new_child_name')  # None for title_only_heal
            try:
                heal_one(db, ev['rowid'], new_title, new_kid)
                healed += 1
                audit_writer.writerow([
                    ev['rowid'], ev['event_id'], ev['user_id'],
                    ev.get('title') or '', new_title,
                    ev.get('child_name') or '',
                    new_kid if new_kid is not None else (ev.get('child_name') or ''),
                    'healed', '',
                ])
            except Exception as e:
                failed += 1
                err = f"{type(e).__name__}: {e!r}"
                print(f"  [ERROR] rowid={ev['rowid']} {err}", file=sys.stderr)
                audit_writer.writerow([
                    ev['rowid'], ev['event_id'], ev['user_id'],
                    ev.get('title') or '', new_title,
                    ev.get('child_name') or '',
                    new_kid if new_kid is not None else (ev.get('child_name') or ''),
                    'failed', err,
                ])
    finally:
        audit_fh.close()

    elapsed = (datetime.now() - started).total_seconds()
    rate = (healed / elapsed) if elapsed > 0 else 0.0
    post_count = count_dirty_rows(db, only_user_id=only_user_id)

    # Precise post-apply delta: re-run the categorizer on the same
    # scope and assert it returns zero remaining title_only_heal +
    # title_and_kid_heal. The LIKE count above is imprecise (catches
    # legitimate "Boston -- field trip" survivors), so this is the
    # real proof the heal landed.
    post_users = fetch_users(db, only_user_id=only_user_id)
    post_title_only = 0
    post_title_and_kid = 0
    for user in post_users:
        children = db.get_user_children(user['id']) or []
        roster = fetch_roster_names(db, user['id'])
        for ev in fetch_events_for_user(db, user['id']):
            old_title = ev.get('title') or ''
            if not old_title:
                continue
            new_title, matched_name, _ = clean_event_title(old_title, roster)
            if new_title == old_title:
                continue
            if matched_name:
                canon = resolve_canonical_kid(matched_name, children)
                if len(canon) > 1:
                    continue  # multi-match LEFT UNTOUCHED
                if canon:
                    canonical = canon[0]
                    kid_first = ((ev.get('child_name') or '').strip().split() or [''])[0].lower()
                    if kid_first != canonical.split()[0].lower():
                        post_title_and_kid += 1
                        continue
            post_title_only += 1

    print()
    print(f"Healed:    {healed}")
    print(f"Failed:    {failed}")
    print(f"Elapsed:   {elapsed:.2f}s  ({rate:.0f} rows/s)")
    print(f"Pre-heal LIKE-count:  {pre_count} (directional only — includes non-kid prefixes)")
    print(f"Post-heal LIKE-count: {post_count} (directional only)")
    print(f"Precise remaining:    title_only={post_title_only}  title_and_kid={post_title_and_kid}  (both should be 0)")
    print(f"Audit log: {audit_path}")
    # Non-zero remaining = heal didn't fully land. Treat as failure.
    if post_title_only != 0 or post_title_and_kid != 0:
        print("[WARN] Precise post-apply count is non-zero — investigate.", file=sys.stderr)
        return 1
    return 0 if failed == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
