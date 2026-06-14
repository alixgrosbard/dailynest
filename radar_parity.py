"""Gate 4 — passes-on vs passes-off divergence log (2026-06-14).

OFF BY DEFAULT. Compares the radar output produced WITH the consolidation
passes (consolidate_honoree_items / consolidate_same_source_items) against the
output produced WITHOUT them (the per-entry resolve path alone), on EPHEMERAL
temp databases, so the founder can run ~5 days of real-shadow parity before
deleting the passes (staged deletion, not big-bang).

Safety:
- Never mutates the real store: each path runs on its own throwaway temp DB.
- Never edits reconcile_guard or the guard wiring — it only toggles
  _post_resolution_passes for the comparison copy.
- The real-shadow hook is gated on RADAR_PARITY_LOG_ENABLED (default off); the
  founder enables it tomorrow to start the parity clock. Overnight: built, not
  enabled, not run on real data.

A morning of identical with-vs-without on real shadow data for ~5 days = the
passes are provably redundant in production and safe to delete. Any divergence
= investigate before deleting.
"""
import os
import tempfile

import radar_resolver
from database import Database


def parity_enabled() -> bool:
    """The founder's switch to start the real-shadow parity clock. Default off
    so overnight/CI never runs it on real data. Read at call time."""
    return (os.environ.get('RADAR_PARITY_LOG_ENABLED') or '').strip().lower() \
        in ('1', 'true', 'yes', 'on')


def _item_key(it):
    return (str(it.get('title') or '').strip(),
            (it.get('date') or '')[:10],
            tuple(sorted(str(k).strip() for k in (it.get('kids') or []))))


def _run_path(parsed_seq, user_email, today, llm_call, with_passes, kids):
    """Run a parsed_data sequence through resolve_run on a throwaway DB, with
    the consolidation passes either on or off. Returns the active item keys."""
    db = Database(db_path=os.path.join(tempfile.mkdtemp(), 'parity.db'))
    uid = db.create_user(user_email, 'g-parity', 'Parity')
    for k in (kids or []):
        db.add_child(uid, k)
    saved = radar_resolver._post_resolution_passes
    if not with_passes:
        radar_resolver._post_resolution_passes = lambda *a, **k: None
    try:
        for parsed in parsed_seq:
            full = {'events': parsed.get('events', []),
                    'action_items': parsed.get('action_items', []),
                    'items_to_bring': parsed.get('items_to_bring', []),
                    'schedule_changes': parsed.get('schedule_changes', [])}
            radar_resolver.resolve_run(db, uid, user_email, full, today,
                                       llm_call=llm_call)
    finally:
        radar_resolver._post_resolution_passes = saved   # always restore
    return sorted(_item_key(it)
                  for it in db.get_radar_items_for_user(uid, status='active'))


def parity_divergence(parsed_seq, user_email, today, llm_call=None, kids=None):
    """Compute the with-passes vs without-passes divergence for one user's
    observation sequence. Pure w.r.t. the real store (ephemeral temp DBs only).

    Returns a dict: {with_passes, without_passes (item-key lists), only_with,
    only_without (set differences), diverged (bool)}."""
    with_on = _run_path(parsed_seq, user_email, today, llm_call, True, kids)
    with_off = _run_path(parsed_seq, user_email, today, llm_call, False, kids)
    son, soff = set(with_on), set(with_off)
    only_with = sorted(son - soff)
    only_without = sorted(soff - son)
    return {
        'with_passes': with_on,
        'without_passes': with_off,
        'only_with': only_with,
        'only_without': only_without,
        'diverged': bool(only_with or only_without),
    }


def _parity_log_path(log_path=None):
    """Where the daily parity record is appended. Defaults next to the live DB
    (runtime disk, founder-readable, never committed) — it carries item titles
    (PII) so it must NOT go to git/stdout-only."""
    if log_path:
        return log_path
    import os.path as _p
    base = _p.dirname(os.environ.get('DATABASE_PATH') or '') or '.'
    return _p.join(base, 'radar_parity.jsonl')


def _run_extracted_path(extracted, user_email, today, llm_call, kids, with_passes):
    """resolve_things(extracted) on a throwaway DB with the consolidation passes
    either on or off. Returns the active item keys. Never touches the real store."""
    db = Database(db_path=os.path.join(tempfile.mkdtemp(), 'parity.db'))
    uid = db.create_user(user_email, 'g-parity', 'Parity')
    for k in (kids or []):
        db.add_child(uid, k)
    saved = radar_resolver._post_resolution_passes
    if not with_passes:
        radar_resolver._post_resolution_passes = lambda *a, **k: None
    try:
        radar_resolver.resolve_things(db, uid, user_email, extracted, today,
                                      llm_call=llm_call)
    finally:
        radar_resolver._post_resolution_passes = saved       # always restore
    return sorted(_item_key(it)
                  for it in db.get_radar_items_for_user(uid, status='active'))


def log_parity_from_extracted(extracted, user_email, today, llm_call=None,
                              kids=None, log_path=None):
    """Gate 4 daily soak (extract path): resolve `extracted` passes-on vs
    passes-off on EPHEMERAL DBs, diff, append one JSONL record to the parity
    log. The caller gates on parity_enabled(); this is fail-open. ~5 clean
    (diverged=False) days => the consolidation passes are provably redundant in
    production. Returns the record dict."""
    import json
    on = _run_extracted_path(extracted, user_email, today, llm_call, kids, True)
    off = _run_extracted_path(extracted, user_email, today, llm_call, kids, False)
    son, soff = set(on), set(off)
    rec = {'date': str(today), 'user': user_email,
           'diverged': bool(son ^ soff), 'n_on': len(on), 'n_off': len(off),
           'only_with_passes': sorted(son - soff),
           'only_without_passes': sorted(soff - son)}
    path = _parity_log_path(log_path)
    try:
        with open(path, 'a') as f:
            f.write(json.dumps(rec, default=str) + '\n')
    except Exception as e:                       # noqa: BLE001
        print(f"[radar-parity] log write failed ({path}): {e}")
    return rec
