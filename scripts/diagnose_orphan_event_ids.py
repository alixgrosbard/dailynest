#!/usr/bin/env python3
"""diagnose_orphan_event_ids.py

Read-only diagnostic. Measures the orphan rate of event/action ids that
appear in rendered digest HTML over the last 7 days but do NOT resolve
to a live row in pending_events / action_items.

Why this exists: a banner is about to ship telling parents to tap
Dismiss / Edit. Before promising that, we want to know how often those
buttons currently point at non-existent rows (click -> 404).

Method:
  1. Pull every digest_history row from the last 7 days.
  2. Regex-extract every id value from the affordance URLs in the HTML:
       /track?...&kind=event&id=<UUID>&...    (wrapped tracking URL)
       /event/<UUID>/dismiss                  (unwrapped fallback)
       /track?...&kind=action&id=<UUID>&...
       /action/<UUID>/dismiss
       /fix-item/event/<UUID>
       /fix-item/action/<UUID>
  2b. We tag each id with the *kind* (event vs action) it appeared as.
  3. For each unique (kind, id), check whether it exists in the
     corresponding table (pending_events for events, action_items for
     actions).
  4. Print:
        - total cards rendered with affordances (per-kind)
        - orphan count + percentage (per-kind)
        - top users by orphan count
        - 5 sample orphan ids per kind for spot-check

Read-only contract:
  - Opens the SQLite file in URI mode with mode=ro&immutable=1 so any
    accidental write attempt fails.
  - No INSERT, no UPDATE, no DELETE, no schema migrations.

Usage on Render shell:
  cd /opt/render/project/src
  python3 scripts/diagnose_orphan_event_ids.py

Env:
  DATABASE_PATH overrides the DB path. Defaults to /var/data/dailynest.db.
"""

import os
import re
import sqlite3
from collections import Counter, defaultdict

DB_PATH = os.environ.get('DATABASE_PATH', '/var/data/dailynest.db')

if not os.path.exists(DB_PATH):
    raise SystemExit(f"DB not found at {DB_PATH}. Set DATABASE_PATH to override.")

uri = f"file:{DB_PATH}?mode=ro&immutable=1"
conn = sqlite3.connect(uri, uri=True)
conn.row_factory = sqlite3.Row
cur = conn.cursor()

UUID_PATTERN = r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'

# Tracked-URL form: /track?...&kind=event&id=<uuid>&...
RE_TRACK = re.compile(
    r'/track\?[^"\'<>\s]*?\bkind=(event|action)\b[^"\'<>\s]*?\bid=(' + UUID_PATTERN + r')\b',
    re.IGNORECASE,
)
# Same pattern, id-then-kind ordering (urlencode order is not guaranteed
# in older Python releases / future refactors).
RE_TRACK_REV = re.compile(
    r'/track\?[^"\'<>\s]*?\bid=(' + UUID_PATTERN + r')\b[^"\'<>\s]*?\bkind=(event|action)\b',
    re.IGNORECASE,
)
# Unwrapped fallback URLs (when signed_track_url falls through to dest_url).
RE_EVENT_DISMISS = re.compile(r'/event/(' + UUID_PATTERN + r')/(?:un)?dismiss', re.IGNORECASE)
RE_ACTION_DISMISS = re.compile(r'/action/(' + UUID_PATTERN + r')/(?:un)?dismiss', re.IGNORECASE)
RE_FIX_EVENT = re.compile(r'/fix-item/event/(' + UUID_PATTERN + r')\b', re.IGNORECASE)
RE_FIX_ACTION = re.compile(r'/fix-item/action/(' + UUID_PATTERN + r')\b', re.IGNORECASE)


def extract_ids(html: str):
    """Return list of (kind, id) tuples found in the rendered HTML.
    Each occurrence counts (so a single card with Dismiss + Edit + Who's
    got it? produces ~3 hits for the same id — we dedupe per-card later
    by counting unique ids per digest)."""
    if not html:
        return []
    hits = []
    for m in RE_TRACK.finditer(html):
        hits.append((m.group(1).lower(), m.group(2).lower()))
    for m in RE_TRACK_REV.finditer(html):
        hits.append((m.group(2).lower(), m.group(1).lower()))
    for m in RE_EVENT_DISMISS.finditer(html):
        hits.append(('event', m.group(1).lower()))
    for m in RE_ACTION_DISMISS.finditer(html):
        hits.append(('action', m.group(1).lower()))
    for m in RE_FIX_EVENT.finditer(html):
        hits.append(('event', m.group(1).lower()))
    for m in RE_FIX_ACTION.finditer(html):
        hits.append(('action', m.group(1).lower()))
    return hits


print("=" * 72)
print("Orphan event/action id rate in digest_history (last 7 days)")
print(f"DB: {DB_PATH}")
print("=" * 72)

cur.execute(
    """SELECT id, user_id, sent_at, digest_content
       FROM digest_history
       WHERE sent_at >= datetime('now', '-7 days')
         AND digest_content IS NOT NULL
       ORDER BY sent_at DESC"""
)
digest_rows = cur.fetchall()
print(f"Digest rows scanned: {len(digest_rows)}")

# Per-digest unique ids per kind (each unique id in one digest = one
# rendered "card with affordances"). Multiple affordances on the same
# card share an id, so dedupe per (digest_id, kind, id).
unique_per_digest = set()  # (digest_id, kind, id)
ids_by_kind = {'event': set(), 'action': set()}
ids_by_user_kind = defaultdict(lambda: defaultdict(set))  # user_id -> kind -> {ids}

for row in digest_rows:
    hits = extract_ids(row['digest_content'])
    for kind, eid in hits:
        unique_per_digest.add((row['id'], kind, eid))
        ids_by_kind[kind].add(eid)
        ids_by_user_kind[row['user_id']][kind].add(eid)

# Cards rendered = unique (digest, kind, id) triples
total_cards = {'event': 0, 'action': 0}
for (_did, kind, _eid) in unique_per_digest:
    total_cards[kind] = total_cards.get(kind, 0) + 1

print(f"Distinct affordance-bearing event cards (last 7d): {total_cards['event']}")
print(f"Distinct affordance-bearing action cards (last 7d): {total_cards['action']}")
print(f"Distinct event ids referenced: {len(ids_by_kind['event'])}")
print(f"Distinct action ids referenced: {len(ids_by_kind['action'])}")
print()

# Resolve each id against the live tables.
def chunked(it, n):
    buf = []
    for x in it:
        buf.append(x)
        if len(buf) >= n:
            yield buf
            buf = []
    if buf:
        yield buf


def existing_ids(table: str, id_col: str, ids: set):
    found = set()
    for chunk in chunked(list(ids), 500):
        placeholders = ','.join('?' for _ in chunk)
        cur.execute(
            f"SELECT {id_col} FROM {table} WHERE {id_col} IN ({placeholders})",
            chunk,
        )
        for r in cur.fetchall():
            found.add((r[0] or '').lower())
    return found


live_events = existing_ids('pending_events', 'event_id', ids_by_kind['event'])
live_actions = existing_ids('action_items', 'item_id', ids_by_kind['action'])

orphan_event_ids = ids_by_kind['event'] - live_events
orphan_action_ids = ids_by_kind['action'] - live_actions

# Card-level orphan count (a single orphan id may appear across multiple digests)
orphan_event_cards = sum(
    1 for (_d, k, e) in unique_per_digest if k == 'event' and e in orphan_event_ids
)
orphan_action_cards = sum(
    1 for (_d, k, e) in unique_per_digest if k == 'action' and e in orphan_action_ids
)


def pct(num, den):
    if not den:
        return '0.00%'
    return f"{(num / den * 100):.2f}%"


print("=" * 72)
print("ORPHAN RATES")
print("=" * 72)
print(f"Event orphan ids:       {len(orphan_event_ids):>6} / {len(ids_by_kind['event']):>6}  ({pct(len(orphan_event_ids), len(ids_by_kind['event']))})")
print(f"Event orphan cards:     {orphan_event_cards:>6} / {total_cards['event']:>6}  ({pct(orphan_event_cards, total_cards['event'])})")
print(f"Action orphan ids:      {len(orphan_action_ids):>6} / {len(ids_by_kind['action']):>6}  ({pct(len(orphan_action_ids), len(ids_by_kind['action']))})")
print(f"Action orphan cards:    {orphan_action_cards:>6} / {total_cards['action']:>6}  ({pct(orphan_action_cards, total_cards['action'])})")
print()

# Per-user orphan counts (top 10 by event orphan count)
print("=" * 72)
print("Top users by orphan card count (event only)")
print("=" * 72)
user_orphan_event = []
for uid, by_kind in ids_by_user_kind.items():
    o = len(by_kind['event'] - live_events)
    if o:
        user_orphan_event.append((o, uid, len(by_kind['event'])))
user_orphan_event.sort(reverse=True)

if not user_orphan_event:
    print("(none)")
else:
    # Resolve user_id -> email for context
    uids = list({u for _, u, _ in user_orphan_event[:20]})
    cur.execute(
        f"SELECT id, email FROM users WHERE id IN ({','.join('?' for _ in uids)})",
        uids,
    )
    email_by_uid = {r['id']: r['email'] for r in cur.fetchall()}
    print(f"{'orphans':>8}  {'distinct':>8}  email")
    for orphans, uid, distinct in user_orphan_event[:10]:
        em = email_by_uid.get(uid, uid)
        print(f"{orphans:>8}  {distinct:>8}  {em}")
print()

# Sample orphan ids for spot-checking
print("=" * 72)
print("Sample orphan ids (up to 5 each)")
print("=" * 72)
print("Event orphan ids:")
for eid in list(orphan_event_ids)[:5]:
    print(f"  {eid}")
print("Action orphan ids:")
for aid in list(orphan_action_ids)[:5]:
    print(f"  {aid}")

print()
print("=" * 72)
print("Decision rule (per Alix):")
print("  if event-card orphan rate >= 5%  ->  ship Option A")
print("  if event-card orphan rate near 0 ->  no fix needed")
print("=" * 72)
