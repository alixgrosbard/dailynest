"""Tier B — semantic reconciliation pass.

Cross-email event entity-resolution the deterministic passes can't do: the AI
proposes groupings (ids only), deterministic INVARIANT guardrails filter them,
then we apply NEST (link loose to-dos under their parent event) and MERGE
(collapse duplicate events) reusing ``event_consolidation.apply_groups``.

Design + safety rationale: docs/superpowers/specs/2026-06-06-tier-b-semantic-reconciliation-design.md
Principles: never delete (nest = link, merge = keep-richest survivor); the AI only
proposes groupings (never rewrites content or picks survivors); fail-open (any
error leaves parsed_data untouched). The LLM call is injected so this module is
pure and unit-testable without the live model.
"""
import os
import re
import copy

from models import DEFAULT_MODEL
import json
from datetime import datetime

from event_consolidation import apply_groups, _get_child, _get_date
from reconcile_guard import safe_merge_group, dropped_honorees
import llm_client

# Live-application gate. Allowlist = founder only for the MVP; the env flag gates
# LIVE mutation (default OFF → shadow: the pass affects no real digest, only the
# dry-run preview runs it). Dead-but-parked rollback shape mirrors other gates.
SEMANTIC_RECONCILE_ALLOWLIST = frozenset({'alixgrosbard@gmail.com'})

CONFIDENCE_MIN = 0.85
NEST_WINDOW_DAYS = 30      # a dated to-do must fall within N days of its parent event
MERGE_WINDOW_DAYS = 3      # two merged events must be within N days of each other

_TIME_RE = re.compile(r'\b(\d{1,2}):(\d{2})')


# --- small helpers ---------------------------------------------------------

def _norm_task(s):
    return ' '.join((s or '').lower().split())


def _kid(obj):
    return (_get_child(obj) or 'Family').strip()


def _kid_compatible(a_kid, b_kid):
    # 'Unknown'/'Both' are generic sentinels equivalent to 'Family' (a can't-
    # tell or whole-family attribution), so they're compatible with anything —
    # same as the old 'Family' default. The parser now stamps 'Unknown' for the
    # can't-tell case; without folding it in here, those rows would stop merging.
    _generic = ('family', 'unknown', 'both', '')
    a = (a_kid or 'Family').strip().lower()
    b = (b_kid or 'Family').strip().lower()
    return a == b or a in _generic or b in _generic


def _day(s):
    try:
        return datetime.strptime((s or '')[:10], '%Y-%m-%d')
    except Exception:
        return None


def _days_apart(d1, d2):
    a, b = _day(d1), _day(d2)
    if a is None or b is None:
        return None
    return abs((a - b).days)


def _explicit_time(s):
    m = _TIME_RE.search(s or '')
    return f'{m.group(1)}:{m.group(2)}' if m else None


# --- gather / parse --------------------------------------------------------

def _gather(parsed_data, todos):
    """Compact, ids-only view of the open set + a map back to the real objects.
    Events come from BOTH `events` and `coming_up` (a future party lives in
    coming_up). Ids (e_<n>/a_<n>) are opaque handles; the AI never sees DB ids."""
    items, id_map = [], {}
    n = 0
    for key in ('events', 'coming_up'):
        for ev in (parsed_data.get(key) or []):
            if not isinstance(ev, dict):
                continue
            iid = f'e_{n}'
            n += 1
            id_map[iid] = ('event', ev)
            items.append({'id': iid, 'kind': 'event',
                          'title': ev.get('title') or '',
                          'date': _get_date(ev) or None,
                          'kid': _kid(ev)})
    m = 0
    for td in (todos or []):
        if not isinstance(td, dict):
            continue
        iid = f'a_{m}'
        m += 1
        id_map[iid] = ('todo', td)
        items.append({'id': iid, 'kind': 'todo',
                      'title': td.get('task') or '',
                      'date': (td.get('deadline') or None),
                      'kid': _kid(td)})
    return items, id_map


def _parse_raw(raw):
    """Tolerant of a dict (stub/SDK pre-parsed) or a JSON string (possibly fenced)."""
    if isinstance(raw, dict):
        data = raw
    else:
        text = (raw or '').strip()
        if text.startswith('```'):
            text = text.strip('`')
            text = re.sub(r'^json\s*', '', text, flags=re.I)
        data = json.loads(text)
    return (data.get('nest') or []), (data.get('merge') or [])


# --- guardrails (invariants only; NOT title heuristics) --------------------

def _filter_nest(nest, id_map, confidence_min, window):
    """Return [(parent_obj, [child_objs])]. Drops groups failing any invariant:
    confidence, ids-exist+kinds, same-kid-or-Family, date-proximity (dated to-dos
    only), at-most-one-parent (highest confidence wins via pre-sort)."""
    used = set()
    out = []
    for g in sorted(nest, key=lambda x: -_as_float(x.get('confidence'))):
        if _as_float(g.get('confidence')) < confidence_min:
            continue
        pe = id_map.get(g.get('parent'))
        if not pe or pe[0] != 'event':
            continue
        parent = pe[1]
        kept = []
        for cid in (g.get('children') or []):
            ce = id_map.get(cid)
            if not ce or ce[0] != 'todo' or cid in used:
                continue
            child = ce[1]
            if not _kid_compatible(_kid(parent), _kid(child)):
                continue
            dl = child.get('deadline')
            if dl:
                da = _days_apart(dl, _get_date(parent))
                if da is not None and da > window:
                    continue
            kept.append((cid, child))
        if not kept:
            continue
        for cid, _ in kept:
            used.add(cid)
        out.append((parent, [c for _, c in kept]))
    return out


def _filter_merge(merge, id_map, confidence_min, window):
    """Return [[event_objs]]. Drops groups failing any invariant: confidence,
    ids-exist+kinds, ≥2 members, same-kid-or-Family, all within `window` days of
    each other, and NO two distinct explicit clock times (the Tier A discriminator
    that keeps Field Day 9am + PTA 7pm apart). Title heuristics are deliberately
    NOT applied — they'd veto the orthodontist case the AI exists for."""
    out = []
    for g in merge:
        if _as_float(g.get('confidence')) < confidence_min:
            continue
        evs = []
        ok = True
        for eid in (g.get('events') or []):
            ee = id_map.get(eid)
            if not ee or ee[0] != 'event':
                ok = False
                break
            evs.append(ee[1])
        if not ok or len(evs) < 2:
            continue
        kids = [_kid(e) for e in evs]
        base_kid = next((k for k in kids if k.lower() != 'family'), 'Family')
        if any(not _kid_compatible(base_kid, k) for k in kids):
            continue
        dates = [_get_date(e) for e in evs]
        too_far = any(
            (_days_apart(dates[i], dates[j]) or 0) > window
            for i in range(len(dates)) for j in range(i + 1, len(dates)))
        if too_far:
            continue
        times = [t for t in (_explicit_time(_get_date(e)) for e in evs) if t]
        if len(set(times)) >= 2:
            continue
        # Never-drop guard: refuse a group that mixes distinct real-world events
        # (different party honorees, week numbers, begins-vs-ends). This is the
        # gate that stops the 2026-06-07 Gabe/Celina drop at the source.
        if not safe_merge_group(evs):
            continue
        out.append(evs)
    return out


def _as_float(v):
    try:
        return float(v)
    except Exception:
        return 0.0


# --- apply -----------------------------------------------------------------

def _should_remove_standalone(a, key, cid):
    if _norm_task(a.get('task')) != key:
        return False
    aid = a.get('item_id')
    if cid and aid and aid != cid:   # different item_id -> a genuinely different to-do
        return False
    return True


def _apply_nest(parsed_data, nest_groups):
    nested = 0
    for parent, children in nest_groups:
        pid = parent.get('event_id')
        attached = parent.setdefault('_attached_actions', [])
        for child in children:
            c = dict(child)
            # Carry `child` (not just `child_name`) so the render's dedup key
            # (_v2_effective_kid reads `child`) matches the standalone candidate —
            # otherwise the today-safety-net can't recognize the nested twin.
            c['child'] = c.get('child') or c.get('child_name') or 'Family'
            if pid:
                c['related_event_id'] = pid
            attached.append(c)
            nested += 1
            # move-not-duplicate: drop any standalone copy already in action_items
            ai = parsed_data.get('action_items')
            if isinstance(ai, list):
                key = _norm_task(child.get('task'))
                cid = child.get('item_id')
                parsed_data['action_items'] = [
                    a for a in ai if not _should_remove_standalone(a, key, cid)]
    return nested


def _apply_merge(parsed_data, merge_groups):
    if not merge_groups:
        return 0
    # anchor = earliest by appearance across events+coming_up
    order, idx = {}, 0
    for key in ('events', 'coming_up'):
        for ev in (parsed_data.get(key) or []):
            order[id(ev)] = idx
            idx += 1
    groups = [sorted(evs, key=lambda e: order.get(id(e), 1 << 30))
              for evs in merge_groups]
    return apply_groups(parsed_data, groups)


# --- orchestrator ----------------------------------------------------------

def reconcile_semantically(parsed_data, todos, llm_call, *, apply=True,
                           confidence_min=CONFIDENCE_MIN,
                           nest_window_days=NEST_WINDOW_DAYS,
                           merge_window_days=MERGE_WINDOW_DAYS):
    """Mutate parsed_data in place (when apply=True): nest loose to-dos under their
    parent event, then merge duplicate events. ``llm_call(compact)`` returns the
    raw groups (dict or JSON string). When apply=False this computes and reports
    the decisions WITHOUT mutating — the dry-run preview. Fail-open: any error
    returns with `error` set and parsed_data untouched.

    Returns a result dict: {input, raw, applied:{nested, merged}, error,
    nest_decisions, merge_decisions} for the preview to inspect.
    """
    result = {'input': None, 'raw': None,
              'applied': {'nested': 0, 'merged': 0},
              'nest_decisions': [], 'merge_decisions': [], 'error': None,
              'rolled_back': None}
    try:
        items, id_map = _gather(parsed_data, todos)
        compact = {'items': items}
        result['input'] = compact
        raw = llm_call(compact)
        result['raw'] = raw if isinstance(raw, (dict, list)) else str(raw)
        nest_raw, merge_raw = _parse_raw(raw)

        nest_groups = _filter_nest(nest_raw, id_map, confidence_min, nest_window_days)
        merge_groups = _filter_merge(merge_raw, id_map, confidence_min, merge_window_days)

        result['applied']['nested'] = sum(len(ch) for _, ch in nest_groups)
        result['applied']['merged'] = len(merge_groups)
        result['nest_decisions'] = [
            {'parent': (p.get('title') or ''),
             'children': [c.get('task') or '' for c in ch]}
            for p, ch in nest_groups]
        result['merge_decisions'] = [
            [e.get('title') or '' for e in evs] for evs in merge_groups]

        if apply:
            # Snapshot the lists the pass mutates, and the set of named parties
            # present going in, so a vanished event can be detected and undone.
            before_events = [it for it in items if it.get('kind') == 'event']
            snapshot = {k: copy.deepcopy(parsed_data.get(k))
                        for k in ('events', 'coming_up', 'action_items')}
            # NEST first so a nested to-do follows its parent into any later merge
            # (select_survivor unions _attached_actions).
            _apply_nest(parsed_data, nest_groups)
            _apply_merge(parsed_data, merge_groups)
            # Belt-and-suspenders never-drop check: if any named party that was in
            # the input is gone from the output, the pass over-merged. Roll the
            # WHOLE pass back to the pre-pass state (fail-open) rather than ship a
            # digest missing a real event — the 2026-06-07 Gabe/Celina failure mode.
            after_events = []
            for key in ('events', 'coming_up'):
                after_events.extend(e for e in (parsed_data.get(key) or [])
                                    if isinstance(e, dict))
            lost = dropped_honorees(before_events, after_events)
            if lost:
                for k, v in snapshot.items():
                    parsed_data[k] = v
                result['rolled_back'] = sorted(lost)
                result['applied'] = {'nested': 0, 'merged': 0}
        return result
    except Exception as e:
        result['error'] = str(e)
        return result


# --- gating + production LLM call ------------------------------------------

def user_in_allowlist(user_email):
    return (user_email or '').lower().strip() in SEMANTIC_RECONCILE_ALLOWLIST


def live_enabled(user_email):
    """True for allowlisted (founder-only) users — the allowlist is itself the
    safety boundary, so the pass is ON by default for them; SEMANTIC_RECONCILE_ENABLED
    is an optional KILL switch (set 0/false/no/off to force off without a deploy).

    Re-enabled 2026-06-09 once BOTH protections were in place: (1) reconcile_guard
    closes the 2026-06-07 Gabe/Celina event-drop (distinct parties can't merge; a
    vanished named party rolls the whole pass back), and (2) the renderer now shows
    nested to-dos on BOTH event AND action rows (_v2_attached_actions_html), so a
    nested logistic can never be hidden by the parent's row type."""
    v = (os.environ.get('SEMANTIC_RECONCILE_ENABLED') or '').strip().lower()
    if v in ('0', 'false', 'no', 'off'):
        return False
    return user_in_allowlist(user_email)


_PROMPT = """You help tidy a parent's daily digest by grouping items that describe \
the SAME real-world event.

You are given a JSON list of items, each with an opaque id, a kind ("event" or \
"todo"), a title, a date (or null), and a kid. Return STRICT JSON with two arrays:

{
  "nest":  [{"parent": "<event id>", "children": ["<todo id>", ...], "confidence": 0-1, "reason": "..."}],
  "merge": [{"events": ["<event id>", "<event id>", ...], "confidence": 0-1, "reason": "..."}]
}

Rules:
- "nest": attach to-dos to the ONE event they are preparation/logistics for (e.g. \
"order cupcakes", "pay venue balance" belong to a birthday party).
- "merge": list events that are the SAME single real event captured more than once \
(e.g. a vague "Appointment at the office" and the specific "Dr. Goldman 1pm").
- Group ONLY when you are confident. When unsure, leave items out (default = ungrouped).
- NEVER group across different kids.
- Output ids ONLY. Do not restate or change any title, date, or kid.
- Every group needs a "confidence" (0-1) and a one-line "reason".
- If nothing should be grouped, return {"nest": [], "merge": []}.

Items:
"""


def build_llm_call(model=DEFAULT_MODEL, timeout=30.0):
    """Return an llm_call(compact)->text for production. Dedicated short-timeout
    client (don't inherit the house 120s). Usage logged best-effort. The module's
    _parse_raw handles the returned text."""
    import anthropic
    client = llm_client.make_client(timeout=llm_client.client_timeout(timeout))

    def _call(compact):
        prompt = _PROMPT + json.dumps(compact.get('items') or [], ensure_ascii=False)
        resp = client.messages.create(
            model=model, max_tokens=1500, temperature=0,
            messages=[{"role": "user", "content": prompt}],
        )
        try:
            from claude_usage import log as _ulog
            _ulog(resp, caller='semantic_reconciliation', model=model)
        except Exception:
            pass
        return llm_client.response_text(resp)

    return _call
