"""Radar resolver — Stage 3 (Resolve) of the Radar rebuild (Task R1, fast route).

Cross-RUN entity resolution against the persistent ``radar_items`` store. The
existing pipeline (event_consolidation + Tier B semantic reconciliation) has
already grouped items WITHIN a run by the time this module sees ``parsed_data``;
the resolver's only job is identity ACROSS runs: today's re-extraction of a
known thing attaches to its existing radar item instead of creating a new row.

Design (spec: docs/superpowers/specs/2026-06-10-radar-architecture-design.md):
  * Every final parsed item becomes an immutable ``observation`` (provenance).
  * Deterministic attach first (kid + date + title overlap, or honoree-key match
    with reschedule semantics); LLM fallback (injected, Tier B call shape, ID
    handles only) ONLY for ambiguous leftovers; every attach gated by
    ``reconcile_guard.distinctive_conflict``.
  * Reschedule signal moves an item's date; otherwise first-seen date wins
    (kills the re-scan drift class). A date is never set to None by an attach.
  * Tier B-nested to-dos/brings (``_attached_actions`` / ``_attached_brings``)
    become FACETS on the parent item, never standalone items.
  * Never destroy: no deletes anywhere; history lives in observations.
  * Status sync mirrors the user's dismiss/hide/done verbs on the legacy
    tables onto radar items — conservative, any doubt -> stay active.

Pure of Flask and the Anthropic SDK: the caller injects ``llm_call`` (same
pattern as semantic_reconciliation) so tests stay hermetic.
"""

from __future__ import annotations

import json
import re
import uuid

# Reuse the proven helpers — don't fork the matching math silently.
from event_consolidation import (          # noqa: F401 (re-exported semantics)
    _RESCHEDULE_RE,
    _is_placeholder_title,
    _title_overlap,
)
from logistics_grouping import event_key
from reconcile_guard import distinctive_conflict
from semantic_reconciliation import _days_apart, _kid_compatible

PARSE_VERSION = 1
TITLE_OVERLAP_MIN = 0.6        # same threshold as event_consolidation
LLM_WINDOW_DAYS = 5            # +/- window for "plausible" LLM candidates
LLM_CONFIDENCE_MIN = 0.85      # same floor as semantic_reconciliation

_ISO_DAY_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_TIME_RE = re.compile(r'\b(\d{1,2}:\d{2})')

# Per-source-key field recipes — mirrors radar_export._RECIPES (parser items
# and DB rows drift on field names; read both, defensively).
#   (entity, title keys, date keys)
_SOURCES = (
    ('events', 'event', ('title',), ('date', 'start_time')),
    ('schedule_changes', 'event', ('change', 'title'), ('date', 'start_time')),
    ('action_items', 'todo', ('task', 'title'), ('deadline', 'date')),
    ('items_to_bring', 'bring', ('item', 'title'), ('date_needed', 'date')),
)


# --- field readers -----------------------------------------------------------

def _day(value):
    """'YYYY-MM-DD' day from a date-ish string, or None."""
    if not value:
        return None
    s = str(value).strip()[:10]
    return s if _ISO_DAY_RE.match(s) else None


def _time_of(entry, raw_date):
    t = entry.get('time') or entry.get('new_time')
    if t:
        return str(t)
    if isinstance(raw_date, str) and len(raw_date) > 10:
        m = _TIME_RE.search(raw_date[10:])
        if m:
            return m.group(1)
    return None


def _kid_of(entry):
    kid = entry.get('child') or entry.get('child_name')
    return (str(kid).strip() if kid is not None else '') or None


def _source_id_of(entry):
    sid = entry.get('source_email_id') or entry.get('gmail_id')
    return str(sid) if sid else None


def _subject_of(entry):
    return entry.get('source_subject') or entry.get('subject') or ''


def _norm(s):
    return ' '.join((s or '').lower().split())


def _view(entry, source_key, entity, title_keys, date_keys):
    """Normalized read of one parsed_data entry. Raises ValueError on garbage
    (caller counts it as an error — a bad item never kills the run)."""
    if not isinstance(entry, dict):
        raise ValueError('not_a_dict')
    title = None
    for k in title_keys:
        v = entry.get(k)
        if v and str(v).strip():
            title = str(v).strip()
            break
    if not title:
        raise ValueError('no_title')
    raw_date = None
    for k in date_keys:
        if entry.get(k):
            raw_date = entry.get(k)
            break
    day = _day(raw_date)
    if entity == 'todo':
        kind = 'deadline' if day else 'dateless'
    else:
        kind = 'dated' if day else 'dateless'
    if source_key == 'schedule_changes':
        category = 'schedule_change'
    else:
        category = entry.get('activity_type') or None
    return {
        'entity': entity,
        'title': title,
        'day': day,
        'time': _time_of(entry, raw_date),
        'kid': _kid_of(entry),
        'category': category,
        'kind': kind,
        'source_id': _source_id_of(entry),
        'subject': _subject_of(entry),
        'spans': entry.get('source_span') if 'source_span' in entry else None,
    }


# --- item-side helpers -------------------------------------------------------

def _item_kid(item):
    kids = item.get('kids') or []
    return kids[0] if kids else None


def _kind_compatible(entity, item):
    """Cross-run identity only matches like-with-like: event observations
    against event-shaped items, to-dos against to-do-shaped items. ('dateless'
    is shared — kind alone can't distinguish a dateless event from a dateless
    to-do, and the guard + overlap gates protect the overlap.)"""
    kind = item.get('kind')
    if entity == 'todo':
        return kind in ('deadline', 'dateless')
    return kind in ('dated', 'dateless')   # 'event' and 'bring'


def _richer_title(new, old):
    """True when `new` should replace `old`: non-placeholder beats placeholder,
    then longer wins. Never swaps in a placeholder."""
    new_ph, old_ph = _is_placeholder_title(new), _is_placeholder_title(old)
    if new_ph and not old_ph:
        return False
    if old_ph and not new_ph:
        return True
    return len(new or '') > len(old or '')


# --- decision recording ------------------------------------------------------

def _link(db, obs_id, item_id, decision, confidence, decided_by, guard_verdict):
    db.add_obs_link(link_id=str(uuid.uuid4()), obs_id=obs_id, item_id=item_id,
                    decision=decision, confidence=confidence,
                    decided_by=decided_by, guard_verdict=guard_verdict)


def _write_observation(db, user_id, entry, view, summary):
    obs_id = str(uuid.uuid4())
    extracted = entry if isinstance(entry, dict) else {'item': str(entry)}
    db.add_observation(obs_id=obs_id, user_id=user_id,
                       source_email_id=view['source_id'], doc_ref='body',
                       extracted=extracted, spans=view['spans'],
                       parse_version=PARSE_VERSION)
    summary['observations'] += 1
    return obs_id


def _new_item(db, user_id, obs_id, view, active, summary,
              decided_by='deterministic', guard_blocked=False, kind=None):
    item_id = str(uuid.uuid4())
    kid = view['kid']
    kids = [kid] if kid and kid.lower() != 'family' else None
    item_kind = kind or view['kind']
    db.add_radar_item(item_id=item_id, user_id=user_id, kind=item_kind,
                      title=view['title'], date=view['day'], time=view['time'],
                      kids=kids, category=view['category'])
    _link(db, obs_id, item_id, 'new_item', 1.0, decided_by,
          'blocked' if guard_blocked else None)
    item = {'item_id': item_id, 'kind': item_kind, 'title': view['title'],
            'date': view['day'], 'time': view['time'], 'end_date': None,
            'kids': kids or [], 'facets': [], 'status': 'active',
            'category': view['category']}
    active.append(item)
    summary['items_created'] += 1
    return item


def _attach(db, item, obs_id, view, summary, decided_by, confidence):
    """Attach an observation to an existing item, enriching it. Never loses a
    date; moves the date ONLY on a reschedule signal in the new item's source
    subject (re-scan drift otherwise keeps the first-seen date)."""
    updates = {}
    if _richer_title(view['title'], item.get('title')):
        updates['title'] = view['title']
    new_day, old_day = view['day'], _day(item.get('date'))
    if new_day and old_day and new_day != old_day \
            and _RESCHEDULE_RE.search(view['subject'] or ''):
        updates['date'] = new_day        # genuine reschedule: the new date wins
    if not item.get('time') and view['time']:
        updates['time'] = view['time']
    kid = view['kid']
    if kid and kid.lower() != 'family':
        kids = list(item.get('kids') or [])
        if kid.lower() not in {k.lower() for k in kids}:
            updates['kids'] = kids + [kid]
    if updates:
        db.update_radar_item_fields(item['item_id'], **updates)
        item.update(updates)
    _link(db, obs_id, item['item_id'], 'attach', confidence, decided_by, 'passed')
    summary['items_attached'] += 1


def _add_facet(db, item, obs_id, text, summary):
    """Append a facet (nested sub-line) to an item; dedup on normalized text."""
    facets = list(item.get('facets') or [])
    if any(_norm(f.get('text')) == _norm(text)
           for f in facets if isinstance(f, dict)):
        _link(db, obs_id, item['item_id'], 'nest', 1.0, 'deterministic', None)
        return
    facets.append({'text': text, 'obs_id': obs_id})
    db.update_radar_item_fields(item['item_id'], facets=facets)
    item['facets'] = facets
    _link(db, obs_id, item['item_id'], 'nest', 1.0, 'deterministic', None)
    summary['facets_added'] += 1


# --- deterministic matching --------------------------------------------------

def _deterministic_candidates(view, active):
    """(survivors, blocked_any): candidates matching the deterministic rules,
    guard-filtered. Order: title-overlap matches (best first), then honoree-key
    matches. `blocked_any` is True when at least one rule-matching candidate
    was vetoed by the distinctive-conflict guard."""
    hk = event_key(view['title'])
    overlap_matches, honoree_matches = [], []
    for item in active:
        if item.get('status') != 'active':
            continue
        if not _kind_compatible(view['entity'], item):
            continue
        if not _kid_compatible(view['kid'] or 'Family',
                               _item_kid(item) or 'Family'):
            continue
        score = _title_overlap(view['title'], item.get('title'))
        if _day(item.get('date')) == view['day'] and score >= TITLE_OVERLAP_MIN:
            overlap_matches.append((score, item))
            continue
        if hk and event_key(item.get('title')) == hk:
            honoree_matches.append((score, item))
    overlap_matches.sort(key=lambda p: -p[0])
    honoree_matches.sort(key=lambda p: -p[0])
    ordered, seen = [], set()
    for score, item in overlap_matches + honoree_matches:
        if id(item) not in seen:
            seen.add(id(item))
            ordered.append((score, item))
    survivors, blocked_any = [], False
    for score, item in ordered:
        if distinctive_conflict(item.get('title'), view['title']):
            blocked_any = True
            continue
        survivors.append((score, item))
    return survivors, blocked_any


# --- LLM fallback (injected) -------------------------------------------------

def _plausible_llm_candidates(view, active):
    out = []
    for item in active:
        if item.get('status') != 'active':
            continue
        if not _kind_compatible(view['entity'], item):
            continue
        if not _kid_compatible(view['kid'] or 'Family',
                               _item_kid(item) or 'Family'):
            continue
        item_day = _day(item.get('date'))
        if view['day'] and item_day:
            apart = _days_apart(view['day'], item_day)
            if apart is None or apart > LLM_WINDOW_DAYS:
                continue
        elif view['day'] or item_day:
            continue                       # one dated, one dateless: not plausible
        out.append(item)
    return out


def _parse_llm_raw(raw):
    """Tolerant of a dict (stub/SDK pre-parsed) or a JSON string (possibly
    fenced) — same contract as semantic_reconciliation._parse_raw."""
    if isinstance(raw, dict):
        return raw
    text = (raw or '').strip()
    if text.startswith('```'):
        text = text.strip('`')
        text = re.sub(r'^json\s*', '', text, flags=re.I)
    return json.loads(text)


def _llm_propose(llm_call, view, candidates, summary):
    """Ask the injected LLM attach-or-new for ONE ambiguous observation.
    Compact ID handles only (Tier B call shape) — the model never sees DB ids.
    Returns (candidate_item, confidence, answered): `answered` is True when the
    call succeeded (so a "new" verdict is attributed to the LLM, but a crashed
    call falls back to a deterministic new item)."""
    handles, payload = {}, []
    for i, item in enumerate(candidates):
        hid = f'c_{i}'
        handles[hid] = item
        payload.append({'id': hid, 'title': item.get('title') or '',
                        'date': _day(item.get('date')),
                        'kid': _item_kid(item) or 'Family'})
    compact = {
        'observation': {'id': 'obs_0', 'kind': view['kind'],
                        'title': view['title'], 'date': view['day'],
                        'kid': view['kid'] or 'Family'},
        'candidates': payload,
    }
    try:
        raw = llm_call(compact)
        summary['llm_used'] += 1
        data = _parse_llm_raw(raw)
        if (data.get('decision') or '').strip().lower() != 'attach':
            return None, None, True
        cand = handles.get(data.get('candidate'))
        conf = float(data.get('confidence') or 0)
        if cand is None or conf < LLM_CONFIDENCE_MIN:
            return None, None, True
        return cand, conf, True
    except Exception as e:                  # noqa: BLE001 — fail-open to new item
        print(f"[radar-resolver] llm fallback failed: {e}")
        return None, None, False


# --- bring folding -----------------------------------------------------------

def _bring_target(view, active):
    """The event-item a bring folds into: same date+kid, or honoree-key match."""
    hk = event_key(view['title'])
    for item in active:
        if item.get('status') != 'active':
            continue
        if item.get('kind') not in ('dated', 'dateless'):
            continue
        item_day = _day(item.get('date'))
        if view['day'] and item_day and view['day'] == item_day \
                and _kid_compatible(view['kid'] or 'Family',
                                    _item_kid(item) or 'Family'):
            return item
        if hk and event_key(item.get('title')) == hk:
            return item
    return None


# --- per-entry processing ----------------------------------------------------

def _resolve_observation(db, user_id, obs_id, view, active, summary, llm_call):
    """Find a home for one observation: deterministic attach -> guard -> LLM
    fallback -> new item. Returns the radar item the observation landed on."""
    survivors, blocked_any = _deterministic_candidates(view, active)
    if survivors:
        score, item = survivors[0]
        _attach(db, item, obs_id, view, summary, 'deterministic',
                round(score, 3) if score else 0.9)
        return item
    if blocked_any:
        summary['guard_blocks'] += 1
        return _new_item(db, user_id, obs_id, view, active, summary,
                         decided_by='deterministic', guard_blocked=True)
    if llm_call is not None:
        candidates = _plausible_llm_candidates(view, active)
        if candidates:
            cand, conf, answered = _llm_propose(llm_call, view, candidates,
                                                summary)
            if cand is not None:
                if distinctive_conflict(cand.get('title'), view['title']):
                    summary['guard_blocks'] += 1
                    return _new_item(db, user_id, obs_id, view, active, summary,
                                     decided_by='llm', guard_blocked=True)
                _attach(db, cand, obs_id, view, summary, 'llm', conf)
                return cand
            if answered:                   # the LLM answered "new"
                return _new_item(db, user_id, obs_id, view, active, summary,
                                 decided_by='llm')
    return _new_item(db, user_id, obs_id, view, active, summary)


def _process_nested(db, user_id, entry, parent_item, summary):
    """Tier B nested to-dos/brings on an event dict become FACETS on the
    event's radar item — never standalone items."""
    parent_source = _source_id_of(entry)
    for att in (entry.get('_attached_actions') or []):
        if not isinstance(att, dict):
            continue
        text = (att.get('task') or att.get('title') or '').strip()
        if not text:
            continue
        obs_id = str(uuid.uuid4())
        db.add_observation(obs_id=obs_id, user_id=user_id,
                           source_email_id=_source_id_of(att) or parent_source,
                           doc_ref='body', extracted=att,
                           spans=att.get('source_span'),
                           parse_version=PARSE_VERSION)
        summary['observations'] += 1
        _add_facet(db, parent_item, obs_id, text, summary)
    for br in (entry.get('_attached_brings') or []):
        if isinstance(br, dict):
            text = (br.get('item') or br.get('title') or '').strip()
            extracted = br
        else:
            text = str(br).strip()
            extracted = {'item': text}
        if not text:
            continue
        obs_id = str(uuid.uuid4())
        db.add_observation(obs_id=obs_id, user_id=user_id,
                           source_email_id=parent_source, doc_ref='body',
                           extracted=extracted, spans=None,
                           parse_version=PARSE_VERSION)
        summary['observations'] += 1
        _add_facet(db, parent_item, obs_id, f'Bring: {text}', summary)


def _process_entry(db, user_id, source_key, entity, title_keys, date_keys,
                   entry, active, summary, llm_call):
    view = _view(entry, source_key, entity, title_keys, date_keys)
    obs_id = _write_observation(db, user_id, entry, view, summary)

    if entity == 'bring':
        target = _bring_target(view, active)
        if target is not None:
            _add_facet(db, target, obs_id, f"Bring: {view['title']}", summary)
            return
        # No home: a loose bring is a dateless to-do on the permanent shelf.
        _new_item(db, user_id, obs_id, view, active, summary, kind='dateless')
        return

    item = _resolve_observation(db, user_id, obs_id, view, active, summary,
                                llm_call)
    if source_key == 'events' and item is not None:
        _process_nested(db, user_id, entry, item, summary)


# --- status sync -------------------------------------------------------------

def _legacy_retired(db, user_id, obs, cache):
    """True/False when the observation maps to legacy rows and they are all/not
    all retired (dismissed/hidden/done); None when it cannot be mapped (no
    source id, no rows, no title match) — i.e. doubt."""
    if not isinstance(obs, dict):
        return None
    sid = obs.get('source_email_id')
    if not sid:
        return None
    if sid not in cache:
        try:
            cache[sid] = db.get_legacy_rows_for_source_email(user_id, sid)
        except Exception as e:              # noqa: BLE001
            print(f"[radar-resolver] legacy lookup failed for {sid}: {e}")
            cache[sid] = []
    rows = cache[sid]
    extracted = obs.get('extracted') or {}
    title = None
    if isinstance(extracted, dict):
        for k in ('title', 'task', 'change', 'item'):
            v = extracted.get(k)
            if v and str(v).strip():
                title = _norm(str(v))
                break
    if not title:
        return None
    matches = [r for r in rows if _norm(r.get('title')) == title]
    if not matches:
        return None
    return all(bool(r.get('retired')) for r in matches)


def sync_status_from_legacy(db, user_id):
    """Mirror the user's verbs on the OLD digest onto radar items: an active
    radar item whose linked observations ALL map to legacy rows that are now
    dismissed/hidden/done gets status='dismissed' (reason 'legacy_sync').
    Conservative by design: an unmappable observation (no source id, no legacy
    row, no title match) keeps the item active — never hide on a guess.
    Returns the number of items dismissed."""
    synced = 0
    try:
        obs_by_id = {o.get('obs_id'): o
                     for o in db.get_observations_for_user(user_id)}
        items = db.get_radar_items_for_user(user_id, status='active')
    except Exception as e:                  # noqa: BLE001
        print(f"[radar-resolver] status sync read failed: {e}")
        return 0
    cache = {}
    for item in items:
        try:
            links = db.get_obs_links_for_item(item['item_id'])
            if not links:
                continue
            verdicts = [
                _legacy_retired(db, user_id, obs_by_id.get(l.get('obs_id')),
                                cache)
                for l in links
            ]
            if verdicts and all(v is True for v in verdicts):
                db.update_radar_item_status(item['item_id'], 'dismissed',
                                            reason='legacy_sync')
                synced += 1
        except Exception as e:              # noqa: BLE001
            print(f"[radar-resolver] status sync failed for "
                  f"{item.get('item_id')}: {e}")
            continue
    return synced


# --- public entry ------------------------------------------------------------

def resolve_run(db, user_id, user_email, parsed_data, today, llm_call=None):
    """Resolve one finished digest run's parsed_data into the radar store.

    Runs AFTER the existing pipeline (post event_consolidation + Tier B), so
    within-run grouping is done; this pass handles CROSS-RUN identity only.
    ``llm_call(compact) -> dict|json-str`` is optional and injected (no
    anthropic import here); when None, ambiguous leftovers become new items.

    Defensive throughout: a bad item increments ``errors`` and never kills the
    run. Returns a summary dict.
    """
    summary = {'observations': 0, 'items_created': 0, 'items_attached': 0,
               'facets_added': 0, 'llm_used': 0, 'guard_blocks': 0,
               'status_synced': 0, 'errors': 0, 'status': 'ok',
               'user_email': user_email or '', 'today': str(today or '')}
    try:
        active = db.get_radar_items_for_user(user_id, status='active')
        for item in active:
            if item.get('kids') is None:
                item['kids'] = []
            if item.get('facets') is None:
                item['facets'] = []
        pd = parsed_data if isinstance(parsed_data, dict) else {}
        for source_key, entity, title_keys, date_keys in _SOURCES:
            entries = pd.get(source_key)
            if not isinstance(entries, (list, tuple)):
                continue
            for entry in entries:
                try:
                    _process_entry(db, user_id, source_key, entity, title_keys,
                                   date_keys, entry, active, summary, llm_call)
                except Exception as e:      # noqa: BLE001
                    summary['errors'] += 1
                    print(f"[radar-resolver] entry failed in {source_key}: {e}")
        try:
            summary['status_synced'] = sync_status_from_legacy(db, user_id)
        except Exception as e:              # noqa: BLE001
            summary['errors'] += 1
            print(f"[radar-resolver] status sync pass failed: {e}")
    except Exception as e:                  # noqa: BLE001
        summary['status'] = 'error'
        summary['error'] = str(e)
        print(f"[radar-resolver] resolve_run failed: {e}")
    return summary
