"""Offline defect counters for the 2026-08-14 Digest 2.0 shadows.

Test-only. Not a production filter. Counts what this morning's
rendered text contained, then what conservation scoping would drop.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

FIXTURE_DIR = Path(__file__).parent / 'fixtures' / 'oneshot_2026_08_14'
AS_OF = '2026-08-14'
CONSERVE_DAYS = 7

BERKELEY_FAQ_NEEDLES = (
    'ensure each add-on',
    'swimming and archery are not',
    'select elective activity',
    'select swimming as an add-on',
    'camps@berkeley.edu',
    'campdoc registration',
    'campers in leadership',
    'adventures teen leadership',
    'counselors-in-training',
    'junior counselors paid',
    'morning swim classes',
)

AGE_MISMATCH_NEEDLES = (
    'grades 3',
    'ages 13',
    'age 15',
    'ages 16',
    'camp ceo',
    'she plays on',
    'novas hoops',
    'get fit for teens',
)

ADULT_NEEDLES = (
    'gabriel iglesias',
    'volunteer background',
    'mandated reporter',
    'support group for parents',
    'library volunteer',
    'patient portal',
)

STALE_NEEDLES = (
    'grant ended june 15',
    'register for summer camp if not yet',
    'aug 4 & aug 6',
)

INSTRUCTION_NEEDLES = BERKELEY_FAQ_NEEDLES + (
    'keep julian home',
    'coxsackie',
    'pediatrician',
    'notify camp immediately',
    'keep child home if unwell',
)

UNPLACEABLE_NEEDLES = (
    'gabriel iglesias',
    'prd fall session',
    'experience camps, day update',
)


def _norm(s: str) -> str:
    return re.sub(r'\s+', ' ', (s or '').lower()).strip()


def parse_shadow_rows(text: str) -> list:
    """One row per EVENT:/[!] / indented todo in the v2 plain-text dump."""
    rows = []
    for raw in (text or '').splitlines():
        line = raw.strip()
        if not line or line.startswith('DAILYNEST') or line.startswith('--'):
            continue
        m = re.search(r'\bfound (\d+) things\b', line, re.I)
        if m:
            rows.append({'kind': 'count', 'title': line, 'n': int(m.group(1))})
            continue
        if 'EVENT:' in line or line.startswith('[!]') or re.match(
                r'^[A-Z][a-z].+\| \[!\]', line):
            title = re.sub(r'^.*?(EVENT:|\[!\])\s*', '', line).strip()
            rows.append({'kind': 'item', 'title': title, 'raw': line})
        elif re.match(r'^[A-Z]', line) and '|' not in line[:20] and len(line) > 20:
            if line.startswith('Friday,') or line.startswith('Big news'):
                continue
            if 'Know a parent' in line or 'Forward-proof' in line:
                continue
            if line.startswith('See something') or line.startswith('DailyNest'):
                continue
            rows.append({'kind': 'item', 'title': line, 'raw': line})
    return rows


def _matches_any(title: str, needles) -> bool:
    t = _norm(title)
    return any(n in t for n in needles)


def score_rows(rows: list) -> dict:
    items = [r for r in rows if r.get('kind') == 'item']
    count_row = next((r for r in rows if r.get('kind') == 'count'), None)
    titles = [r.get('title') or '' for r in items]
    return {
        'row_count': (count_row or {}).get('n') or len(items),
        'age_mismatch': sum(_matches_any(t, AGE_MISMATCH_NEEDLES) for t in titles),
        'adult_content': sum(_matches_any(t, ADULT_NEEDLES) for t in titles),
        'stale': sum(_matches_any(t, STALE_NEEDLES) for t in titles),
        'instruction_row': sum(_matches_any(t, INSTRUCTION_NEEDLES) for t in titles),
        'berkeley_faq': sum(_matches_any(t, BERKELEY_FAQ_NEEDLES) for t in titles),
        'unplaceable_title': sum(_matches_any(t, UNPLACEABLE_NEEDLES) for t in titles),
        'duplicate_fact': _dup_count(titles),
        'kid_pill_no_evidence': 0,  # needs the HTML pills; not in plain text
        'missing_real_item': 0,     # needs a gold Gmail window
        'item_lines': len(items),
    }


def _dup_count(titles: list) -> int:
    seen = {}
    dups = 0
    for t in titles:
        key = _norm(t)
        if len(key) < 12:
            continue
        seen[key] = seen.get(key, 0) + 1
    for n in seen.values():
        if n > 1:
            dups += n - 1
    return dups


def load_store(name: str) -> list:
    return json.loads((FIXTURE_DIR / name).read_text(encoding='utf-8'))


def net_injected_titles(store: list, as_of: str = AS_OF,
                        remember_cap: int = 40) -> list:
    """Stored events the unbounded net would paste after Remember's cap.

    Remember lists the first `remember_cap` dated events in date order.
    Conservation (before P1) pasted the rest. Those are the net-only rows.
    """
    dated = sorted(
        [e for e in store if (e.get('start_time') or '')[:10]],
        key=lambda e: e['start_time'][:10])
    return dated[remember_cap:]


def conserve_scoped(store: list, as_of: str = AS_OF,
                    days: int = CONSERVE_DAYS) -> list:
    start = datetime.strptime(as_of, '%Y-%m-%d').date()
    end = start + timedelta(days=days)
    kept = []
    for e in store:
        d = (e.get('start_time') or '')[:10]
        try:
            day = datetime.strptime(d, '%Y-%m-%d').date()
        except ValueError:
            continue
        if start <= day <= end:
            kept.append(e)
    return kept


def drop_net_past_horizon(shadow_text: str, store: list,
                          as_of: str = AS_OF, days: int = CONSERVE_DAYS) -> str:
    """Remove shadow lines whose title matches a stored event outside the
    7-day conserve horizon. Approximation of P1 with the model output held
    fixed (we do not have the brief JSON)."""
    start = datetime.strptime(as_of, '%Y-%m-%d').date()
    end = start + timedelta(days=days)
    far = []
    for e in store:
        d = (e.get('start_time') or '')[:10]
        try:
            day = datetime.strptime(d, '%Y-%m-%d').date()
        except ValueError:
            continue
        if day > end:
            far.append(_norm(e.get('title') or ''))
    far = [t for t in far if t]
    kept = []
    far_loose = [_loose(t) for t in far]

    for line in shadow_text.splitlines():
        n = _loose(line)
        if n and any(t and (t in n or n in t) for t in far_loose if len(t) > 24):
            continue
        kept.append(line)
    return '\n'.join(kept) + '\n'


def _loose(s: str) -> str:
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9]+', ' ', (s or '').lower())).strip()
