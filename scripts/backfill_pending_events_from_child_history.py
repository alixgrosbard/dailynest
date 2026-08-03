#!/usr/bin/env python3
"""backfill_pending_events_from_child_history.py

Backfill pending_events rows from child_history events that have no
matching pending_events sibling. Closes the gap caused by the
loop-level silent persistence failure documented in commit 012b328
(May 14, 2026).

Background: prior to 012b328, an outer try/except in main.py's events
persist loop ate any prep-time exception (.strip() on non-string,
malformed date, etc.) and silently skipped every remaining event in
the same digest run. Those events still landed in child_history via
save_history_items, leaving pending_events orphans whose
Edit / Dismiss / Who's got it? affordances silently dropped at render
time. Many "On Deck event persistence skipped" hits in 48h of Render
logs.

This script finds child_history rows of item_type='event' for which
no pending_events row exists for the same (user, date, fuzzy-title),
and creates the missing pending_events row by calling
db.add_pending_event() — which goes through the same dedup-aware
INSERT OR IGNORE + recovery SELECT path the live digest pipeline uses,
so a re-run is idempotent.

Match key: (user_id, item_date[:10], normalized_title via
_normalize_event_title + _events_are_similar). Same fuzzy matcher the
live code already uses, so the script can't double-insert.

Scope: by default --since=2026-05-01 (the wide net covering the
silent-persistence-failure window). Override with --since YYYY-MM-DD
to narrow or widen. Past events that have already shipped in a digest
still get their affordances backfilled — useful for the kid timeline
and any "look back" surfaces that resolve through pending_events.

Usage:
  # Default is dry-run. Always run dry-run first.
  python scripts/backfill_pending_events_from_child_history.py --dry-run
  python scripts/backfill_pending_events_from_child_history.py --dry-run --user alixgrosbard@gmail.com

  # Apply for a single user (recommended first apply).
  python scripts/backfill_pending_events_from_child_history.py --apply --user alixgrosbard@gmail.com

  # Apply across all users.
  python scripts/backfill_pending_events_from_child_history.py --apply

  # Custom date window (default: today).
  python scripts/backfill_pending_events_from_child_history.py --dry-run --since 2026-05-01

On Render shell:
  cd /opt/render/project/src && python scripts/backfill_pending_events_from_child_history.py --dry-run --user alixgrosbard@gmail.com

Side effects:
  --dry-run mode: zero writes. Prints what would be inserted.
  --apply mode: one INSERT (or no-op via dedup) per orphan in
  pending_events. No deletes, no updates to other tables. No emails
  sent. add_pending_event's fuzzy dedup means re-running --apply is
  a safe no-op on already-backfilled rows.
"""

import argparse
import os
import sqlite3
import sys
import uuid
from datetime import date as _date

# Make sibling imports work regardless of cwd
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database, _normalize_event_title, _events_are_similar


def _truthy_env(name: str) -> bool:
    return (os.environ.get(name) or '').strip().lower() in ('1', 'true', 'yes', 'on')


def provenance_carry_enabled() -> bool:
    """BACKFILL_PROVENANCE_CARRY — default OFF, read at call time.

    ON: the minted pending_events row inherits child_history's own
    source_sender / source_subject (the writer stopped throwing them
    away). Empty history provenance is still passed as None, which
    leaves add_pending_event's processed_emails stitcher free to try
    its fallback exactly as today — the stitcher is a fallback, not a
    competitor. OFF: the historical hardcoded None/None call,
    byte-identical.
    """
    return _truthy_env('BACKFILL_PROVENANCE_CARRY')


def title_parity_enabled() -> bool:
    """BACKFILL_TITLE_PARITY — default OFF, read at call time.

    ON: the candidate (child_history) title is passed through
    title_utils.clean_event_title before the duplicate comparison, so
    both sides of the test are normalized the same way pending_events
    titles were at write time (database.py add_pending_event applies
    the cleaner before storing), and the RAW titles are handed to
    _events_are_similar so its possessor-mismatch guard can fire.
    OFF: raw-title comparison with no raw args, byte-identical to today.

    NOT one-directional: parity can match FEWER rows too (stripping
    decoration can remove the token that was carrying the match), and a
    new match is a row that never gets add_pending_event's second
    opinion. PRE-FLIP GATE, all three: an off/on dry-run diff over the
    same window; every vanished orphan has a sender-bearing sibling;
    and no vanished orphan is a possessor mismatch against it.
    """
    return _truthy_env('BACKFILL_TITLE_PARITY')


def orphan_event_kwargs(o: dict) -> dict:
    """Map one find_orphans row to add_pending_event kwargs (everything
    except event_id, which each caller mints fresh for its own
    insert-vs-dedup accounting). Returns None when the orphan has no
    usable item_date.

    SINGLE SOURCE OF TRUTH for both callers — the nightly cron
    (web_server.py _backfill_pending_events_tick) and this script's
    backfill(). The two call sites drifted once before: child_history
    gained a source_sender column, and both callers kept hardcoding
    source_sender=None, throwing recoverable provenance away. A shared
    mapper makes that class of drift structural rather than
    disciplinary.

    Provenance carry is gated by BACKFILL_PROVENANCE_CARRY (default
    OFF), read HERE at call time so an env flip applies on the next
    run with no redeploy.

    child_name is ALWAYS inherited exactly as child_history stored it:
    real kid names as-is, and Family/Unknown sentinels as-is. This
    writer never re-attributes — fixing Family-labeled history rows is
    the upstream attribution work's domain, and guessing here would
    violate no-evidence-no-name.
    """
    mtype = (o.get('memory_type') or 'durable').strip().lower()
    if mtype not in ('durable', 'milestone', 'transactional', 'schedule_change'):
        mtype = 'durable'
    item_date = (o.get('item_date') or '').strip()
    if not item_date:
        return None
    carry = provenance_carry_enabled()
    return dict(
        title=(o.get('title') or '').strip() or 'Event',
        start_time=item_date,
        end_time=None,
        description=(o.get('detail') or '').strip(),
        all_day=True,
        child_name=o.get('child_name'),
        source_email_id=(o.get('source_email_id') or ''),
        source_subject=(((o.get('source_subject') or '').strip() or None)
                        if carry else None),
        source_sender=(((o.get('source_sender') or '').strip() or None)
                       if carry else None),
        user_id=o['user_id'],
        memory_type=mtype,
    )


def find_orphans(db: Database, since_date: str, only_user_id: str = None) -> list:
    """Return child_history 'event' rows whose (user, date, fuzzy-title)
    don't appear in pending_events.

    Two-step query:
      1. Fetch candidate child_history rows (item_type='event',
         item_date >= since_date, optionally filtered to one user).
      2. For each candidate, fetch sibling pending_events rows for the
         same (user, date[:10]) and apply the same fuzzy match the
         live add_pending_event path uses (_normalize_event_title +
         _events_are_similar). If any sibling matches, skip — that
         pending_events row already exists. Otherwise, it's an orphan.

    The fuzzy match step runs in Python because _events_are_similar
    isn't expressible in SQLite. For a single-user run this is fast
    (typically <100 candidates); for an all-users run we batch sibling
    fetches per user+date to avoid per-row connection churn.
    """
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        sql = """
          SELECT ch.id, ch.user_id, ch.child_name, ch.title,
                 ch.item_date, ch.source_email_id, ch.memory_type,
                 ch.detail, ch.source_sender, ch.source_subject
          FROM child_history ch
          WHERE ch.item_type = 'event'
            AND ch.item_date IS NOT NULL
            AND ch.item_date != ''
            AND substr(ch.item_date, 1, 10) >= ?
        """
        params = [since_date]
        if only_user_id:
            sql += " AND ch.user_id = ?"
            params.append(only_user_id)
        sql += " ORDER BY ch.user_id, ch.item_date"
        cur.execute(sql, params)
        candidates = [dict(r) for r in cur.fetchall()]

    if not candidates:
        return []

    # Group candidates by (user_id, date[:10]) so we fetch each sibling
    # set once even when multiple child_history rows share the same day.
    siblings_cache: dict = {}
    orphans = []

    # Title parity (BACKFILL_TITLE_PARITY, default OFF, read at call
    # time): compare like with like. pending_events.title has already
    # been through title_utils.clean_event_title at write time
    # (database.py add_pending_event); child_history.title has NOT
    # (save_history_items stores the raw parser title). Cleaning the
    # candidate side closes that asymmetry.
    #
    # WHAT THIS ACTUALLY CHANGES (measured, not assumed). Any PURE
    # prefix/suffix difference is ALREADY matched with the flag OFF:
    # _normalize_event_title strips a single-token "word -- " prefix
    # itself, and _events_are_similar has a substring-containment
    # branch, so "Jack Grosbard -- Soccer" vs "Soccer" and
    # "Family - Picnic" vs "Picnic" are dupes in BOTH arms. The class
    # parity actually moves is decoration + core where the EXISTING
    # title carries extra tokens the core lacks, so containment fails:
    #   "Jack Grosbard -- Soccer"  vs  "Soccer practice session"
    #   "Soccer this Friday"       vs  "Soccer Game"
    # Whoever runs the pre-flip dry-run diff should hunt THAT shape;
    # a clean result on pure-prefix pairs proves nothing.
    #
    # NOT "strictly duplicate-finding". It can also recognize FEWER
    # (existing "Family Picnic" vs candidate "Family - Picnic Rain
    # Date" stops matching — safe direction, mints a row), and "more
    # matches" is not "more TRUE matches". find_orphans SHORT-CIRCUITS
    # before add_pending_event, so every newly-matched row skips ALL of
    # add_pending_event's compensating behavior: the possessor guard
    # (mirrored below), _maybe_resurrect_hidden_row (a wrongly
    # machine-hidden row loses its resurrection trigger), and the
    # dedup-hit title/description/provenance enrichment. Treat a new
    # match as a row that never gets a second opinion.
    #
    # Failure of the cleaner fails OPEN to the raw comparison (today's
    # behavior — mint-and-show, never a new skip).
    _clean_event_title = None
    if title_parity_enabled():
        try:
            from title_utils import clean_event_title as _clean_event_title
        except Exception:
            _clean_event_title = None  # fail-open: raw comparison
    roster_cache: dict = {}

    def _roster_for(user_id: str) -> list:
        # Registered kid full names + first tokens, fetched ONCE per
        # user and cached (same roster shape add_pending_event builds
        # for the write-time cleaner, same caching idea as
        # siblings_cache — an all-users run must not re-query per row).
        if user_id not in roster_cache:
            names: list = []
            seen: set = set()
            try:
                for ch_row in (db.get_user_children(user_id) or []):
                    n = (ch_row.get('name') or '').strip()
                    if not n:
                        continue
                    if n.lower() not in seen:
                        seen.add(n.lower())
                        names.append(n)
                    first = n.split()[0]
                    if first and first.lower() not in seen:
                        seen.add(first.lower())
                        names.append(first)
            except Exception:
                names = []  # fail-open: cleaner just strips less
            roster_cache[user_id] = names
        return roster_cache[user_id]

    for c in candidates:
        date_key = (c.get('item_date') or '')[:10]
        if not date_key:
            continue
        cache_key = (c['user_id'], date_key)
        if cache_key not in siblings_cache:
            with db._connection() as conn:
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                cur.execute(
                    "SELECT title FROM pending_events "
                    "WHERE user_id = ? AND substr(start_time, 1, 10) = ?",
                    cache_key
                )
                siblings_cache[cache_key] = [r['title'] for r in cur.fetchall()]
        siblings = siblings_cache[cache_key]

        raw_title = c.get('title') or ''
        cmp_title = raw_title
        if _clean_event_title is not None:
            try:
                cleaned, _mn, _mg = _clean_event_title(
                    raw_title, _roster_for(c['user_id'])
                )
                cmp_title = cleaned or raw_title
            except Exception:
                cmp_title = raw_title  # fail-open: today's comparison
        norm_c = _normalize_event_title(cmp_title)
        is_dup = False
        for s in siblings:
            if _clean_event_title is not None:
                # Parity ON: also hand _events_are_similar the RAW titles
                # so its possessor-mismatch guard can fire. Without them
                # the guard is dead here, and broadening the matcher
                # DELETES a real event: two kids' birthday parties on one
                # day ("Aurora's Birthday Party Brunch" already present,
                # "Anaya's Birthday Party" in history) collapse to one and
                # the sibling's party is never minted — the exact class the
                # guard was built for (Allison Rothbart, 2026-05-28).
                # add_pending_event passes these (database.py) but never
                # gets a turn: find_orphans short-circuits first.
                # raw_b MUST be the CLEANED title: _leading_possessor is
                # anchored at start, so "Jack Grosbard -- Anaya's Party"
                # yields no possessor and the guard stays dead.
                match = _events_are_similar(
                    _normalize_event_title(s or ''), norm_c,
                    raw_a=s or '', raw_b=cmp_title,
                )
            else:
                match = _events_are_similar(
                    _normalize_event_title(s or ''), norm_c)
            if match:
                is_dup = True
                break
        if is_dup:
            continue
        orphans.append(c)

    return orphans


def backfill(db: Database, orphans: list, apply: bool = False) -> int:
    """Insert one pending_events row per orphan via db.add_pending_event.

    Routes through add_pending_event (not raw INSERT) so the call goes
    through the existing fuzzy-dedup + INSERT OR IGNORE + recovery
    SELECT path. If a sibling row was created between find_orphans and
    backfill (e.g., by a live digest run), add_pending_event returns
    the existing event_id and skips the insert — no duplicates.

    Returns the count of attempted inserts (which equals the orphan
    count; "would insert" in dry-run, "did insert (or no-op via dedup)"
    in apply mode).
    """
    n = 0
    for o in orphans:
        # Shared mapper — keeps this script and the nightly cron in
        # web_server.py in lockstep on every kwarg (provenance carry,
        # kid inheritance, memory_type fallback). Do NOT inline these
        # kwargs here again; that inlining is how the two callers
        # drifted into hardcoding source_sender=None.
        kwargs = orphan_event_kwargs(o)
        if kwargs is None:
            continue

        if apply:
            try:
                db.add_pending_event(
                    event_id=str(uuid.uuid4()),
                    **kwargs,
                )
            except Exception as e:
                print(
                    f"  [ERROR] add_pending_event raised for "
                    f"uid={o['user_id'][:8]} date={kwargs['start_time']} "
                    f"title={kwargs['title']!r}: "
                    f"exc_type={type(e).__name__} exc={e!r}"
                )
                continue

        n += 1
        print(
            f"  {'[APPLY]' if apply else '[DRY] '} uid={o['user_id'][:8]} "
            f"date={kwargs['start_time']} kid={(o.get('child_name') or '')!r} "
            f"sender={(o.get('source_sender') or '')!r} "
            f"title={kwargs['title']!r}"
        )
    return n


def main():
    p = argparse.ArgumentParser(
        description="Backfill pending_events rows from orphaned child_history events."
    )
    p.add_argument(
        '--apply', action='store_true',
        help='Actually insert. Default is dry-run.'
    )
    p.add_argument(
        '--dry-run', action='store_true',
        help='Explicit dry-run flag (same as omitting --apply). Mutually exclusive with --apply.'
    )
    p.add_argument(
        '--user', help='Restrict to a single user by email address.'
    )
    p.add_argument(
        '--since', default='2026-05-01',
        help='Earliest item_date to consider (YYYY-MM-DD). Default: 2026-05-01 '
             '(wide net for the silent-persistence-failure window).'
    )
    args = p.parse_args()

    if args.apply and args.dry_run:
        print("Error: --apply and --dry-run are mutually exclusive.", file=sys.stderr)
        sys.exit(2)
    apply = bool(args.apply)

    db = Database()
    only_user_id = None
    user_label = 'ALL USERS'
    if args.user:
        u = db.get_user_by_email(args.user.strip())
        if not u:
            print(f"Error: no user found for email {args.user!r}", file=sys.stderr)
            sys.exit(1)
        only_user_id = u['id']
        user_label = f"{args.user} (uid={only_user_id[:8]})"

    mode = 'APPLY' if apply else 'DRY-RUN'
    print(f"== backfill_pending_events_from_child_history ==")
    print(f"   mode:  {mode}")
    print(f"   user:  {user_label}")
    print(f"   since: {args.since}")
    print()

    orphans = find_orphans(db, args.since, only_user_id=only_user_id)
    print(f"Found {len(orphans)} orphan child_history event(s).")
    if not orphans:
        return

    print()
    n = backfill(db, orphans, apply=apply)
    print()
    verb = 'Inserted' if apply else 'Would insert'
    print(f"{verb} {n} pending_events row(s).")
    if not apply:
        print("Run again with --apply to actually insert.")


if __name__ == '__main__':
    main()
