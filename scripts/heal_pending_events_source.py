"""heal_pending_events_source.py

One-off heal for pending_events rows that were saved without
source_subject / source_sender even though their source_email_id
points at a row in processed_emails that DOES have subject + sender.

Root cause was the child_history -> pending_events backfill code path
(scripts/backfill_pending_events_from_child_history.py + the nightly
cron in web_server.py) reading from a table that doesn't store those
columns and passing None to add_pending_event. The forward fix landed
in commit 4faa5fa (add_pending_event self-stitches from
processed_emails when source_email_id is present), so future rows
won't repeat the bug. This script heals the historical rows.

Usage on Render shell:

    DATABASE_PATH=/var/data/dailynest.db \\
      python3 scripts/heal_pending_events_source.py --dry-run
    DATABASE_PATH=/var/data/dailynest.db \\
      python3 scripts/heal_pending_events_source.py --dry-run --user rachel.senio@gmail.com
    DATABASE_PATH=/var/data/dailynest.db \\
      python3 scripts/heal_pending_events_source.py --apply

Defaults to DATABASE_PATH=data/dailynest.db for local smoke testing.

Safety:
  - Default mode is dry-run; --apply is required to write.
  - Per-row UPDATE keyed on rowid (no UPDATE...FROM dependency, works
    on any SQLite version Render might ship).
  - Each batch wrapped in BEGIN IMMEDIATE so SQLite's single-writer
    lock is held for the shortest possible span and live digests
    are not blocked for the duration of the whole heal.
  - Idempotent: the WHERE filter only matches rows where subject OR
    sender is empty AND source_email_id is present, so re-running is
    a safe no-op.
  - Co-parent / pruned-email case: rows whose source_email_id has no
    match in processed_emails are surfaced as 'unhealable' counts and
    left untouched — Alix decides what to do with them separately.
"""

from __future__ import annotations

import argparse
import csv
import os
import sqlite3
import sys
from datetime import datetime

# Make the parent dir importable so we can reach Database().
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from database import Database  # noqa: E402


CANDIDATE_SQL = """
    SELECT pe.rowid, pe.event_id, pe.user_id, pe.source_email_id,
           pe.title, pe.start_time, pe.source_subject, pe.source_sender
    FROM pending_events pe
    WHERE COALESCE(pe.source_email_id, '') != ''
      AND (
        COALESCE(pe.source_subject, '') = ''
        OR COALESCE(pe.source_sender,  '') = ''
      )
"""


def find_candidates(db: Database, only_user_id: str = None) -> list:
    """Pull every pending_events row that's missing source_subject or
    source_sender but DOES have a source_email_id we can look up.
    """
    sql = CANDIDATE_SQL
    params: list = []
    if only_user_id:
        sql += " AND pe.user_id = ?"
        params.append(only_user_id)
    sql += " ORDER BY pe.rowid"
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]


def lookup_source(db: Database, source_email_id: str, user_id: str) -> tuple:
    """Return (subject, sender) from processed_emails or (None, None)
    when there's no matching row (co-parent's email, pruned, etc.)."""
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT subject, sender FROM processed_emails "
            "WHERE email_id = ? AND user_id = ? LIMIT 1",
            (source_email_id, user_id),
        )
        row = cur.fetchone()
    if not row:
        return None, None
    return row[0], row[1]


def count_unfilled(db: Database, only_user_id: str = None) -> int:
    """Count of pending_events rows that match the heal predicate.
    Used to snapshot before/after so we can prove the heal moved the
    needle by exactly the count dry-run promised."""
    sql = (
        "SELECT COUNT(*) FROM pending_events "
        "WHERE COALESCE(source_email_id, '') != '' "
        "  AND (COALESCE(source_subject, '') = '' "
        "       OR COALESCE(source_sender, '') = '')"
    )
    params: list = []
    if only_user_id:
        sql += " AND user_id = ?"
        params.append(only_user_id)
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(sql, params)
        return int(cur.fetchone()[0] or 0)


def heal_one(db: Database, rowid: int,
             new_subject: str, new_sender: str) -> None:
    """UPDATE one pending_events row, wrapped in BEGIN IMMEDIATE so the
    write lock is held only for this single row. COALESCE on the SET
    side preserves any value that's already non-empty (race protection
    against a concurrent live-digest writer)."""
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            cur.execute(
                "UPDATE pending_events "
                "SET source_subject = CASE "
                "      WHEN COALESCE(source_subject, '') = '' "
                "      THEN ? ELSE source_subject END, "
                "    source_sender = CASE "
                "      WHEN COALESCE(source_sender, '') = '' "
                "      THEN ? ELSE source_sender END "
                "WHERE rowid = ?",
                (new_subject, new_sender, rowid),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def main() -> int:
    p = argparse.ArgumentParser(
        description="Heal pending_events rows with missing source_subject/source_sender."
    )
    p.add_argument(
        '--apply', action='store_true',
        help='Actually UPDATE rows. Default is dry-run.'
    )
    p.add_argument(
        '--dry-run', action='store_true',
        help='Explicit dry-run flag (same as omitting --apply).'
    )
    p.add_argument(
        '--user',
        help='Restrict to a single user by email address.'
    )
    p.add_argument(
        '--sample', type=int, default=5,
        help='Show this many sample rows per category in dry-run output (default 5).'
    )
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

    # Print SQLite version so any post-run forensics knows what we ran on.
    print(f"== heal_pending_events_source ==")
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

    candidates = find_candidates(db, only_user_id=only_user_id)
    print(f"Candidates (rows missing subject or sender): {len(candidates)}")
    if not candidates:
        return 0

    healable: list = []
    unhealable: list = []
    already_filled: list = []  # race-case: another writer filled it between SELECT and lookup

    for c in candidates:
        subject, sender = lookup_source(db, c['source_email_id'], c['user_id'])
        if subject is None and sender is None:
            unhealable.append(c)
            continue
        need_subject = not (c.get('source_subject') or '').strip()
        need_sender = not (c.get('source_sender') or '').strip()
        if (need_subject and subject) or (need_sender and sender):
            healable.append({
                **c,
                '_new_subject': subject or '',
                '_new_sender': sender or '',
            })
        else:
            already_filled.append(c)

    print(f"  healable:      {len(healable)}")
    print(f"  unhealable:    {len(unhealable)}  (source_email_id has no processed_emails match — co-parent email or pruned)")
    print(f"  already_filled:{len(already_filled)} (raced with another writer; nothing to do)")
    print()

    if healable:
        print(f"--- Sample healable rows (up to {args.sample}) ---")
        for c in healable[:args.sample]:
            date = (c.get('start_time') or '')[:10]
            print(
                f"  uid={c['user_id'][:8]} date={date} "
                f"title={(c.get('title') or '')[:60]!r}"
            )
            print(f"      old_subject={(c.get('source_subject') or '')!r}")
            print(f"      new_subject={c['_new_subject']!r}")
            print(f"      old_sender ={(c.get('source_sender') or '')!r}")
            print(f"      new_sender ={c['_new_sender']!r}")
        print()

    if unhealable:
        print(f"--- Sample unhealable rows (up to {args.sample}) ---")
        for c in unhealable[:args.sample]:
            date = (c.get('start_time') or '')[:10]
            print(
                f"  uid={c['user_id'][:8]} date={date} "
                f"src_email_id={c.get('source_email_id')!r} "
                f"title={(c.get('title') or '')[:60]!r}"
            )
        print()

    if not apply_mode:
        print(f"Would heal {len(healable)} row(s). Re-run with --apply to actually write.")
        return 0

    if not healable:
        print("Nothing to apply.")
        return 0

    # Pre-snapshot for proving the heal landed the predicted count.
    pre_count = count_unfilled(db, only_user_id=only_user_id)

    # CSV audit trail: every UPDATE recorded with before/after values
    # so we have a reversible record. Render shell scrollback is lossy;
    # this file is the durable artifact.
    audit_dir = os.path.dirname(os.path.abspath(__file__))
    audit_path = os.path.join(
        audit_dir,
        f"heal_audit_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
    )
    print(f"Audit log: {audit_path}")
    audit_fh = open(audit_path, 'w', newline='', encoding='utf-8')
    audit_writer = csv.writer(audit_fh)
    audit_writer.writerow([
        'rowid', 'event_id', 'user_id', 'source_email_id',
        'old_subject', 'new_subject', 'old_sender', 'new_sender',
        'status', 'error',
    ])

    print(f"Healing {len(healable)} row(s)...")
    healed = 0
    failed = 0
    started = datetime.now()
    try:
        for c in healable:
            try:
                heal_one(db, c['rowid'], c['_new_subject'], c['_new_sender'])
                healed += 1
                audit_writer.writerow([
                    c['rowid'], c['event_id'], c['user_id'], c['source_email_id'],
                    c.get('source_subject') or '', c['_new_subject'],
                    c.get('source_sender') or '', c['_new_sender'],
                    'healed', '',
                ])
            except Exception as e:
                failed += 1
                err_repr = f"{type(e).__name__}: {e!r}"
                print(
                    f"  [ERROR] rowid={c['rowid']} {err_repr}",
                    file=sys.stderr,
                )
                audit_writer.writerow([
                    c['rowid'], c['event_id'], c['user_id'], c['source_email_id'],
                    c.get('source_subject') or '', c['_new_subject'],
                    c.get('source_sender') or '', c['_new_sender'],
                    'failed', err_repr,
                ])
    finally:
        audit_fh.close()

    elapsed = (datetime.now() - started).total_seconds()
    rate = (healed / elapsed) if elapsed > 0 else 0.0
    post_count = count_unfilled(db, only_user_id=only_user_id)

    print()
    print(f"Healed:    {healed}")
    print(f"Failed:    {failed}")
    print(f"Elapsed:   {elapsed:.2f}s  ({rate:.0f} rows/s)")
    print(f"Pre-heal:  {pre_count} unfilled rows")
    print(f"Post-heal: {post_count} unfilled rows")
    print(f"Delta:     {pre_count - post_count}  (expected ~{healed})")
    print(f"Audit log: {audit_path}")
    return 0 if failed == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
