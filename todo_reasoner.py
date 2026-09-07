"""todo_reasoner.py — experimental AI pass over a parent's OPEN to-do list.

Scoped wedge for bringing model reasoning into the digest safely. Takes the raw
open action_items and returns a per-item assignment: a semantic GROUP (so the
four phrasings of "thank-you notes for Melanie & Sebastian" collapse to one), a
relevance label (kid vs the parent's own life), and which phrasing is primary.

DEMOTE-NOT-DELETE: nothing is ever dropped. The caller uses these assignments to
collapse duplicates into "+N more" and push noise into a "set aside" section, so
every item stays visible and recoverable. FAIL-OPEN: any error returns None and
the caller shows the raw list unchanged. Every input index is always accounted
for (a skipped index defaults to its own primary kid item — never lost).
"""
import os
import json
import re
from typing import List, Dict, Optional
import llm_client

# Reasoning task → the stronger Sonnet. Read at call time; cheap (~one call per
# preview, a few dozen short lines).
from models import DEFAULT_MODEL
_MODEL = DEFAULT_MODEL


def reason_about_todos(actions: List[Dict], model: str = _MODEL) -> Optional[List[Dict]]:
    """One AI pass. Returns a list of {index, group, relevance, is_primary} —
    exactly one entry per input action — or None on any failure (caller then
    shows the raw list, losing nothing)."""
    if not actions:
        return []
    # VENDOR FAILOVER (2026-08-30) — see llm_client.active_vendor_key_present.
    import llm_client
    if not llm_client.active_vendor_key_present():
        return None
    try:
        client = llm_client.make_client()
        lines = []
        for i, a in enumerate(actions):
            task = str(a.get('task') or '')[:130]
            dl = (str(a.get('deadline') or '')[:10]) or '-'
            lines.append(f"{i}. (due {dl}) {task}")
        prompt = (
            "You are tidying a parent's OPEN to-do list for a kids' school digest. "
            "For EACH numbered item assign three fields:\n"
            "- group: a short slug. Items that are THE SAME underlying task share ONE "
            "slug (e.g. four phrasings of 'thank-you notes for Melanie & Sebastian' all "
            "get 'teacher-thankyou-melanie-sebastian'). Genuinely different tasks get "
            "different slugs.\n"
            "- relevance: 'kid' if it concerns the parent's CHILD (school, camp, kids' "
            "activities/sports, kid health, classmate birthday RSVPs, kid forms/payments). "
            "'noise' ONLY when it is clearly the PARENT's own life (their Amazon package "
            "pickups, their work meetings, generic 'leave a Google review'). When unsure, "
            "choose 'kid' — bias to keep.\n"
            "- is_primary: true for the ONE best / most-complete phrasing in each group; "
            "false for the others.\n\n"
            + "\n".join(lines)
            + "\n\nReturn ONLY JSON: {\"items\":[{\"index\":<n>,\"group\":\"<slug>\","
            "\"relevance\":\"kid\"|\"noise\",\"is_primary\":true|false}, ...]} with exactly "
            "one entry per item index above. No prose."
        )
        resp = client.messages.create(
            model=model, max_tokens=3000, temperature=0,
            messages=[{"role": "user", "content": prompt}],
        )
        text = llm_client.response_text(resp)
        m = re.search(r'\{.*\}', text, re.DOTALL)
        if not m:
            return None
        items = json.loads(m.group(0)).get('items')
        if not isinstance(items, list):
            return None
        out, seen = [], set()
        for it in items:
            try:
                idx = int(it.get('index'))
            except Exception:
                continue
            if idx < 0 or idx >= len(actions) or idx in seen:
                continue
            seen.add(idx)
            rel = str(it.get('relevance') or 'kid').lower()
            if rel not in ('kid', 'noise'):
                rel = 'kid'
            out.append({
                'index': idx,
                'group': str(it.get('group') or f'g{idx}')[:48],
                'relevance': rel,
                'is_primary': bool(it.get('is_primary', True)),
            })
        # Completeness: any index the model skipped survives as its own primary
        # kid item — the model can never make an item vanish.
        for i in range(len(actions)):
            if i not in seen:
                out.append({'index': i, 'group': f'g{i}', 'relevance': 'kid', 'is_primary': True})
        return out
    except Exception as e:
        print(f"[todo-reasoner] failed (fall back to raw): {e}")
        return None


def build_cleaned_view(actions: List[Dict], assignments: Optional[List[Dict]]) -> Dict:
    """Turn per-item assignments into a deduped, triaged, deadline-sorted view.
    DEMOTE-NOT-DELETE: every action appears either as a kept primary (with its
    duplicates collapsed under it) or in set_aside — nothing is dropped."""
    by_index = {a['index']: a for a in (assignments or [])}

    def asn(i):
        return by_index.get(i, {'group': f'g{i}', 'relevance': 'kid', 'is_primary': True})

    groups: Dict[str, list] = {}
    for i, act in enumerate(actions):
        a = asn(i)
        groups.setdefault(a['group'], []).append((i, act, a))

    kept, set_aside = [], []
    for _grp, members in groups.items():
        prim = next((m for m in members if m[2].get('is_primary')), None) \
            or max(members, key=lambda m: len(m[1].get('task') or ''))
        # 'noise' only if EVERY phrasing in the group is noise (bias to keep).
        is_noise = all(m[2].get('relevance') == 'noise' for m in members)
        entry = {
            'task': (prim[1].get('task') or '')[:90],
            'deadline': (prim[1].get('deadline') or '')[:10],
            'dupes': len(members) - 1,
            'dupe_tasks': [(m[1].get('task') or '')[:70] for m in members if m[0] != prim[0]],
        }
        (set_aside if is_noise else kept).append(entry)

    kept.sort(key=lambda e: (0, e['deadline']) if e['deadline'] else (1, ''))
    return {
        'kept': kept,
        'set_aside': set_aside,
        'kept_count': len(kept),
        'set_aside_count': len(set_aside),
        'collapsed_duplicates': sum(e['dupes'] for e in kept + set_aside),
    }
