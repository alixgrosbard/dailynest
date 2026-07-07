"""radar_critic_sweep — historical-cleanup sweep over ALREADY-STORED items.

The per-item critic (``radar_critic.review_things``) only judges newly
extracted things at resolve time. This sweep cashes that same logic in over
the BACKLOG: it reviews the user's currently-renderable stored rows (both
bins — pending_events + action_items) so old mistakes (ToS boilerplate stored
as a deadline, an adult gala stored as an event, a guessed date) get cleaned
up over a few days.

Founder directive (2026-06-13): "the per-item review needs to run on EXISTING
items for a few days to ensure a historical cleanup."

Shape:
    sweep_user(db, user_id, user_email, limit=40, llm_call=None,
               dry_run=False, today=None) -> summary dict

Pipeline (mirrors radar_critic.review_things exactly, reusing its functions):
  1. Pull a CAPPED batch of un-reviewed renderable rows
     (db.get_renderable_items_for_critic_sweep). The critic_reviewed_at marker
     means each row is reviewed ONCE; the backlog drains across days.
  2. Group rows by their source email and run radar_critic.review_things over
     each group (deterministic floor first — no AI spend on guard-flagged
     rows — then ONE batched AI verdict per group).
  3. Apply verdicts to the STORED rows:
       DROP            -> mark_event_hidden / mark_action_hidden, reason
                          'critic_cleanup:<reason>'. NEVER deleted (surfaces
                          in the Hidden recovery footer/page).
       DEMOTE_DATELESS -> demote_event_dateless / demote_action_dateless
                          (date nulled, row kept; reversible).
       KEEP            -> mark_*_critic_reviewed (stamp only).
  4. dry_run=True reports what it WOULD do (counts + titles + reasons) and
     changes NOTHING.

Conservative + fail-open: only ACTS at confidence >= CONFIDENCE_FLOOR (the
critic's own floor). Any error leaves the store untouched. Greppable
'[critic-sweep]' logs with counts.
"""

from __future__ import annotations

import os

import radar_critic

# Founder + the radar preview test-bed: the first accounts the sweep runs for.
# Mirrors digest_safety_gate._exempt_emails (founder + PREVIEW_ALLOWLIST).
FOUNDER_EMAIL = 'alixgrosbard@gmail.com'

# Default per-run cap. Bounds AI cost: at most this many stored rows are
# reviewed per user per day, so a backlog of N drains in ceil(N / cap) days.
DEFAULT_LIMIT = 40


def sweep_allowlist() -> frozenset:
    emails = {FOUNDER_EMAIL}
    try:
        from preview_allowlist import PREVIEW_ALLOWLIST
        emails |= set(PREVIEW_ALLOWLIST)
    except Exception:                       # noqa: BLE001 — shrink to founder
        pass
    return frozenset(e.lower().strip() for e in emails)


def sweep_enabled(user_email) -> bool:
    """Founder-first gate + global kill switch. CRITIC_SWEEP_ENABLED is read
    at CALL time (a Render env-var flip takes effect on the next run):
    0/false/no/off forces OFF for everyone. Otherwise allowlisted emails
    only (founder + preview cohort)."""
    v = (os.environ.get('CRITIC_SWEEP_ENABLED') or '').strip().lower()
    if v in ('0', 'false', 'no', 'off'):
        return False
    return (user_email or '').lower().strip() in sweep_allowlist()


# --------------------------------------------------------------- thing shape

def _event_to_thing(row):
    """Map a stored pending_events row to the critic's 'thing' shape (the
    same opaque-handle contract review_things judges)."""
    date = (row.get('start_time') or '') or None
    kids = [k.strip() for k in str(row.get('child_name') or '').split(',')
            if k.strip()]
    return {
        'title': row.get('title') or '',
        'kind': 'dated' if date else 'dateless',
        'date': (date[:10] if date else None),
        'time': None,
        'end_date': None,
        'kids': kids,
        'audience': 'kid',
        'details': [row.get('description') or ''] if row.get('description') else [],
        # No verbatim span survives in the durable store — leaving span unset
        # means the critic's receipt cross-check can't disprove the date and
        # so won't double-jeopardy demote a stored row (conservative; the
        # explicit DEMOTE_DATELESS verdict is the only date-removal path here).
        'span': None,
        '_sweep_kind': 'event',
        '_sweep_id': row.get('event_id'),
    }


def _action_to_thing(row):
    date = (row.get('deadline') or '') or None
    kids = [k.strip() for k in str(row.get('child_name') or '').split(',')
            if k.strip()]
    return {
        'title': row.get('task') or '',
        'kind': 'deadline' if date else 'dateless',
        'date': (date[:10] if date else None),
        'time': None,
        'end_date': None,
        'kids': kids,
        'audience': 'kid',
        'details': [],
        'span': None,
        '_sweep_kind': 'action',
        '_sweep_id': row.get('item_id'),
    }


def _source_meta(row):
    """Per-row source meta for the critic prompt. No body is stored durably,
    so the receipt cross-check has nothing to check against — by design (see
    _event_to_thing.span)."""
    return {
        'sender': row.get('source_sender') or '',
        'subject': row.get('source_subject') or '',
        'date': None,
        'body': '',
    }


def _roster(db, user_id):
    try:
        kids = db.get_user_children(user_id) or []
    except Exception:                       # noqa: BLE001 — roster is best-effort
        return []
    return [{'name': c.get('name'), 'school': c.get('school'),
             'camp': c.get('camp'), 'grade': c.get('current_grade') or c.get('grade')}
            for c in kids if c.get('name')]


# --------------------------------------------------------------- the sweep

def sweep_user(db, user_id, user_email, limit=DEFAULT_LIMIT, llm_call=None,
               dry_run=False, today=None):
    """Review a capped batch of the user's stored renderable items. Returns a
    summary dict:

        {'reviewed', 'hidden', 'demoted', 'kept', 'errors',
         'would_hide', 'would_demote', 'hide_items', 'demote_items'}

    The would_* counts + *_items lists are populated on dry_run (and also on a
    real run, so the caller always sees what happened). Never raises."""
    summary = {'reviewed': 0, 'hidden': 0, 'demoted': 0, 'kept': 0,
               'errors': 0, 'would_hide': 0, 'would_demote': 0,
               'hide_items': [], 'demote_items': []}
    try:
        roster = _roster(db, user_id)
        batch = db.get_renderable_items_for_critic_sweep(user_id, limit=limit)
        rows = ([('event', r) for r in (batch.get('events') or [])]
                + [('action', r) for r in (batch.get('actions') or [])])
        if not rows:
            print(f"[critic-sweep] user={user_email or user_id} nothing to review")
            return summary

        # Group by source email so the critic sees the same email's items
        # together (same batched-per-document shape as extraction).
        groups = {}
        for kind, row in rows:
            thing = (_event_to_thing(row) if kind == 'event'
                     else _action_to_thing(row))
            src = (row.get('source_email_id')
                   or row.get('source_subject') or 'no-source')
            groups.setdefault(src, []).append((row, thing))

        for src, pairs in groups.items():
            things = [t for (_row, t) in pairs]
            meta = _source_meta(pairs[0][0])
            result = radar_critic.review_things(
                things, meta, roster, llm_call=llm_call, today=today)
            summary['errors'] += int(result.get('errors') or 0)
            reasons = result.get('reasons') or {}
            rejected = result.get('rejected') or []
            rejected_ids = {id(t) for t in rejected}
            # review_things returns demoted-but-kept copies (NEW dict) for a
            # demote; we drive demotion off our own verdict so we keep the
            # stored-row id. Map kept things back: a kept thing whose reason
            # starts critic_demote is a demote; everything else is a plain KEEP.
            kept = result.get('kept') or []
            demote_ids = {
                id(t) for t in kept
                if str(reasons.get(id(t), '')).startswith('critic_demote')
            }
            # The demoted copies don't carry our _sweep_id (review_things
            # dict-copied them), so we re-derive: a demote drops date but keeps
            # title; match back by title within this group.
            demote_titles = {(_strip(t.get('title'))) for t in kept
                             if id(t) in demote_ids}

            for row, thing in pairs:
                _kind = thing['_sweep_id'] and thing.get('_sweep_kind')
                sid = thing['_sweep_id']
                title = _strip(thing.get('title'))
                summary['reviewed'] += 1
                if id(thing) in rejected_ids:
                    reason = str(reasons.get(id(thing), 'critic_cleanup')).strip()
                    tag = _hide_reason(reason)
                    summary['would_hide'] += 1
                    summary['hide_items'].append(
                        {'kind': _kind, 'id': sid, 'title': thing.get('title'),
                         'reason': tag})
                    if not dry_run:
                        if _hide(db, user_id, _kind, sid, tag):
                            summary['hidden'] += 1
                    continue
                if title in demote_titles:
                    summary['would_demote'] += 1
                    summary['demote_items'].append(
                        {'kind': _kind, 'id': sid, 'title': thing.get('title')})
                    if not dry_run:
                        if _demote(db, user_id, _kind, sid):
                            summary['demoted'] += 1
                        demote_titles.discard(title)
                    continue
                summary['kept'] += 1
                if not dry_run:
                    _mark_reviewed(db, user_id, _kind, sid)

        print(f"[critic-sweep] user={user_email or user_id} "
              f"reviewed={summary['reviewed']} hidden={summary['hidden']} "
              f"demoted={summary['demoted']} kept={summary['kept']} "
              f"errors={summary['errors']} dry_run={dry_run}")
    except Exception as e:                  # noqa: BLE001 — never break a run
        print(f"[critic-sweep] FAILED (store unchanged) "
              f"user={user_email or user_id}: {e}")
        summary['errors'] += 1
    return summary


def _strip(s):
    return ' '.join(str(s or '').split())


def _hide_reason(reason):
    """Floor reasons (legal_boilerplate / festival) and AI critic_drop reasons
    both become a 'critic_cleanup:<reason>' tag so the Hidden footer can show
    why and an audit can tell sweep-hides from other hides."""
    r = (reason or '').strip()
    if r.startswith('critic_drop:'):
        r = r[len('critic_drop:'):].strip()
    elif r == 'critic_drop':
        r = ''
    return ('critic_cleanup:' + r) if r else 'critic_cleanup'


def _hide(db, user_id, kind, sid, reason):
    if not sid:
        return False
    if kind == 'event':
        ok = db.mark_event_hidden(user_id, sid, reason)
        db.mark_event_critic_reviewed(user_id, sid)
        return ok
    ok = db.mark_action_hidden(user_id, sid, reason)
    db.mark_action_critic_reviewed(user_id, sid)
    return ok


def _demote(db, user_id, kind, sid):
    if not sid:
        return False
    if kind == 'event':
        return db.demote_event_dateless(user_id, sid)
    return db.demote_action_dateless(user_id, sid)


def _mark_reviewed(db, user_id, kind, sid):
    if not sid:
        return
    if kind == 'event':
        db.mark_event_critic_reviewed(user_id, sid)
    else:
        db.mark_action_critic_reviewed(user_id, sid)
