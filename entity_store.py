"""Persistent entity store — write-time linkage (foundation slice, SHADOW).

The recurring digest defects all trace to one architectural fact: the live
pipeline resolves, attributes, and judges at RENDER time, in memory, per-email,
and throws it away nightly. The same real-world event mentioned across five
emails is re-derived five times and never accumulates. See
``docs/DIGEST_QUALITY_MACRO_2026-06-07.md`` (Part 2 "classify-then-read",
Part 3 staged plan).

This module is step 2 of the foundation slice: at the moment a run's events and
actions are persisted to ``pending_events`` / ``action_items``, resolve each row
to a PERSISTENT entity (``event_entities``) — link it to an existing entity or
create a new one — so facts accumulate across emails and across nights.

It is wired in SHADOW only:

  * It POPULATES ``event_entities`` + ``entity_links`` alongside the existing
    rows. It writes the previously-dead ``canonical_id`` back-pointer (provisioned
    2026-05-30, read by nothing). It changes NO render output.
  * The whole pass is gated behind ``ENTITY_STORE_SHADOW`` (default OFF), read at
    call time, so deploying it is inert until flipped — and it can be flipped on
    for ONE inbox (the founder's) via ``ENTITY_STORE_SHADOW_ALLOWLIST`` to
    populate without touching anyone else.

Linkage policy (deliberately conservative — a wrong merge drops a real event;
a missed merge just shows two rows, which is the status quo):

  1. BLOCK: an incoming row can only link to an entity that shares its blocking
     key — same calendar day (or both undated) AND same org domain AND a kid
     overlap. This is the cheap, safe candidate-narrowing; it never false-merges
     two things on different days or from different orgs.
  2. GUARD + MATCH: within the block, reuse the proven primitives —
     ``event_consolidation._same_event`` for the positive same-event signal and
     ``reconcile_guard.distinctive_conflict`` as the veto (different honoree /
     week / session / begins-vs-ends / activity). If a candidate passes the
     positive signal AND survives the conflict veto, link to it; else create a
     new entity.

Pure resolution logic (``resolve_link``) is unit-testable offline; the DB I/O
lives in ``link_run_to_entities``.
"""

from __future__ import annotations

import os
import re

from reconcile_guard import distinctive_conflict
from event_consolidation import (
    _same_event, _sender_domain, _get_date, _get_child,
    _distinctive_tokens, _strip_kids_for_conflict,
)


# ----------------------------------------------------------------------------
# Shadow gate
# ----------------------------------------------------------------------------
def shadow_enabled(user_email: str = None) -> bool:
    """Default-OFF. ENTITY_STORE_SHADOW must be an on-value. If
    ENTITY_STORE_SHADOW_ALLOWLIST is set (comma-separated emails), the pass runs
    ONLY for those inboxes — the founder-only populate path. Read at call time so
    a Render env flip takes effect on the next run with no redeploy."""
    if os.environ.get('ENTITY_STORE_SHADOW', '').strip().lower() not in (
            '1', 'true', 'yes', 'on'):
        return False
    allow = os.environ.get('ENTITY_STORE_SHADOW_ALLOWLIST', '').strip()
    if not allow:
        return True
    emails = {e.strip().lower() for e in allow.split(',') if e.strip()}
    return (user_email or '').strip().lower() in emails


# ----------------------------------------------------------------------------
# Blocking key — the cheap, safe candidate narrower
# ----------------------------------------------------------------------------
_ORG_STOP = {'camp', 'school', 'studio', 'academy', 'center', 'centre', 'club',
             'co', 'inc', 'org', 'edu', 'com', 'net', 'office', 'info', 'mail',
             'noreply', 'no', 'reply', 'campminder', 'mg', 'email'}


def _org_name_tokens(org_domain: str, sender: str = None) -> set:
    """Identity-irrelevant tokens drawn from the org/camp name itself
    ('ramapocamp.com' -> {'ramapo'}; 'dancestudio.com' -> {'dance'}). Stripped
    from a title's distinctive tokens so two events from the SAME org don't look
    related just because both repeat the org's name. Splits the domain label on
    camelCase-ish and known suffixes; drops generic org words."""
    dom = org_domain or _sender_domain(sender or '')
    label = (dom or '').split('.')[0].lower()
    if not label:
        return set()
    # Split a run-together label into candidate words by removing the org-stop
    # suffixes, then keep the remaining alpha chunks.
    parts = set()
    for sw in _ORG_STOP:
        if label.endswith(sw) and len(label) > len(sw):
            parts.add(label[:-len(sw)])
    parts.add(label)
    out = set()
    for p in parts:
        for chunk in re.findall(r'[a-z]+', p):
            if len(chunk) > 2 and chunk not in _ORG_STOP:
                out.add(chunk)
    return out


def block_key(row: dict, kind: str) -> str:
    """The deterministic linkage key: date | org-domain. Two rows can only be
    CONSIDERED for the same entity if they share this key — the cheap, safe
    candidate narrower. Kids are deliberately NOT in the block key: per-kid
    mentions of one event (Jack's first day + Lucie's first day, same camp, same
    day) must be able to land on one entity, and kid compatibility is handled in
    resolve_link by the kid-stripping inside the proven _same_event primitive.
    Stored on the entity for audit. Undated rows key on 'undated' so they still
    accumulate before a date is known."""
    day = (_get_date(row) or '')[:10] or 'undated'
    org = _sender_domain(row.get('source_sender') or row.get('sender') or '') or 'noorg'
    return f"{kind}|{day}|{org}"


# ----------------------------------------------------------------------------
# Pure resolution — given an incoming row + the candidate entities sharing its
# block, decide which entity to link to (or None = create new).
# ----------------------------------------------------------------------------
def resolve_link(row: dict, candidates: list, kind: str = 'event'):
    """Return the entity_id to link ``row`` to, or None to create a new entity.

    ``candidates`` are entity dicts (from get_entities_for_user filtered to the
    row's block_key) — they already share the date+org block. We then apply the
    distinctive-conflict veto, the disjoint-distinctive-token veto, and the
    positive same-event signal, so two different events that happen to share a
    day+org do NOT merge (and per-kid mentions of ONE event still do).
    """
    row_kids = _get_child(row)
    for ent in candidates:
        # Reconstruct a row-shaped dict from the entity so we can reuse the
        # proven _same_event / distinctive_conflict primitives unchanged.
        ent_row = {
            'title': ent.get('title') or '',
            'date': ent.get('event_date') or '',
            'start_time': ent.get('event_date') or '',
            'source_sender': '@' + (ent.get('org_domain') or '') if ent.get('org_domain') else '',
            'child': _entity_kid_label(ent),
            'activity_type': ent.get('activity_type') or '',
        }
        # Veto first (cheap, decisive): different honoree/week/session/activity.
        if distinctive_conflict(row.get('title') or '', ent_row['title']):
            continue
        # Identity veto (stricter than the live consolidation's camp branch on
        # purpose): if BOTH titles carry identity-bearing tokens — after stripping
        # the kid names so per-kid first-days still match — and those token sets
        # are DISJOINT, they are different events ("Parent orientation" vs "Pizza
        # lunch fundraiser" from one camp on one day). A persistent store must not
        # inherit the legacy same-camp-same-day over-merge; a wrong merge here is
        # permanent. Mirrors event_consolidation's own distinctive-token guard.
        # The entity store is STRICTER than the live consolidation on purpose:
        # a wrong merge here is permanent. We compute identity-bearing tokens
        # after stripping (a) the kid names — so per-kid first days still match —
        # and (b) the org/camp name tokens — so "Ramapo bus schedule" and
        # "Ramapo lunch menu" do NOT look related just because both say "Ramapo".
        names = [row_kids, ent_row['child']]
        org_tokens = _org_name_tokens(ent.get('org_domain'),
                                      row.get('source_sender') or row.get('sender'))
        da = _distinctive_tokens(_strip_kids_for_conflict(
            row.get('title') or '', names)) - org_tokens
        db_ = _distinctive_tokens(_strip_kids_for_conflict(
            ent_row['title'], names)) - org_tokens
        # If BOTH titles carry distinctive (non-org, non-kid) tokens, they must
        # SHARE at least one to be the same event. Disjoint -> different events
        # ("bus schedule" vs "lunch menu"). When one side has no distinctive
        # token (a placeholder/"first day"/"opening"), we don't force overlap and
        # fall through to _same_event's own same-slot / placeholder logic.
        if da and db_ and not (da & db_):
            continue
        # Positive same-event signal from the consolidation core. Force the
        # over-merge guard ON for THIS check (independent of the fleet env flag)
        # so the camp branch also requires no distinctive conflict.
        prev = os.environ.get('CONSOLIDATION_OVERMERGE_GUARD')
        os.environ['CONSOLIDATION_OVERMERGE_GUARD'] = '1'
        try:
            if _same_event(row, ent_row):
                return ent.get('entity_id')
        except Exception:
            # Fail-safe: a primitive error must never cause a wrong merge.
            continue
        finally:
            if prev is None:
                os.environ.pop('CONSOLIDATION_OVERMERGE_GUARD', None)
            else:
                os.environ['CONSOLIDATION_OVERMERGE_GUARD'] = prev
    return None


def _entity_kid_label(ent: dict) -> str:
    """Render an entity's accumulated kid set back to a label for the primitives.
    [] -> 'Family'; ['Jack'] -> 'Jack'; ['Jack','Lucie'] -> 'Jack & Lucie'."""
    import json
    try:
        kids = json.loads(ent.get('kids') or '[]')
    except Exception:
        kids = []
    kids = [k for k in kids if k]
    if not kids:
        return 'Family'
    return ' & '.join(kids)


# ----------------------------------------------------------------------------
# Write-time entry point — link a finished run's rows to entities (SHADOW)
# ----------------------------------------------------------------------------
def link_run_to_entities(db, user_id: str, rows: list, kind: str = 'event',
                         household_id: str = None) -> dict:
    """For each persisted per-email ``row`` (must carry its DB id under
    'event_id' for events / 'item_id' for actions), block on its key, resolve to
    an existing entity or create one, accumulate its facts, and record the link.

    Returns a small summary dict (rows_seen, entities_created, rows_linked,
    rows_skipped) for the comparison tool + logging. Fail-soft per row: one bad
    row never aborts the rest.
    """
    summary = {'rows_seen': 0, 'entities_created': 0,
               'rows_linked': 0, 'rows_skipped': 0}
    id_field = 'event_id' if kind == 'event' else 'item_id'
    for row in rows or []:
        try:
            item_id = row.get(id_field) or row.get('event_id') or row.get('item_id')
            if not item_id:
                summary['rows_skipped'] += 1
                continue
            summary['rows_seen'] += 1
            bk = block_key(row, kind)
            candidates = db.get_entities_for_user(
                user_id, entity_kind=kind, block_key=bk)
            entity_id = resolve_link(row, candidates, kind)
            kids = [k for k in [_get_child(row)] if k]
            srcs = [s for s in [row.get('source_email_id') or row.get('gmail_id')] if s]
            org = _sender_domain(row.get('source_sender') or row.get('sender') or '')
            if entity_id:
                db.accumulate_entity(
                    entity_id,
                    title=row.get('title') or row.get('task'),
                    event_date=(_get_date(row) or '')[:10] or None,
                    org_domain=org or None,
                    kids=kids,
                    activity_type=row.get('activity_type'),
                    source_email_ids=srcs,
                )
            else:
                entity_id = db.create_entity(
                    user_id=user_id,
                    title=row.get('title') or row.get('task') or '',
                    entity_kind=kind,
                    event_date=(_get_date(row) or '')[:10] or None,
                    org_domain=org or None,
                    kids=kids,
                    activity_type=row.get('activity_type'),
                    block_key=bk,
                    source_email_ids=srcs,
                    household_id=household_id,
                )
                summary['entities_created'] += 1
            db.link_item_to_entity(entity_id, user_id, kind, item_id)
            summary['rows_linked'] += 1
        except Exception as e:
            summary['rows_skipped'] += 1
            print(f"[entity-store SHADOW] link failed kind={kind} "
                  f"item={row.get(id_field)!r}: {type(e).__name__} {e!r}")
    return summary
