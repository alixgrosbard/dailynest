"""Compare post-writer Digest policies on one frozen letter.

The live writer and checker are model calls. Policies are not: they receive
deep copies of the same parsed letter and checker findings so any difference
between their rendered outputs comes from policy alone.
"""

from __future__ import annotations

import copy
from datetime import date
import json
import os
import re


POLICY_ORDER = (
    'no_second_reader',
    'as_shipped',
    'bulk_and_duplicates',
    'protect_school',
)

BULK_OR_DUPLICATE = frozenset({
    'marketing', 'newsletter_prose', 'duplicate',
})
DROP_ACTIONS = frozenset({'hide', 'fold'})
_NIGHT_FILE_RE = re.compile(r'^(\d{4}-\d{2}-\d{2})\.json$')


def _row_ref(flag):
    kind = str((flag or {}).get('kind') or '').strip().lower()
    idx = (flag or {}).get('idx')
    if kind in ('event', 'action') and isinstance(idx, int):
        return kind, idx
    return None


def _rows(parsed):
    for idx, row in enumerate((parsed or {}).get('events') or []):
        yield ('event', idx), row
    for idx, row in enumerate((parsed or {}).get('action_items') or []):
        yield ('action', idx), row


def _title(row):
    return str((row or {}).get('title') or (row or {}).get('task') or '')


def _date(row):
    return str((row or {}).get('date') or (row or {}).get('deadline') or '')[:10]


def _snapshot(ref, row):
    return {
        'kind': ref[0],
        'index': ref[1],
        'title': _title(row),
        'child': str((row or {}).get('child') or ''),
        'date': _date(row),
    }


def _school_refs(parsed, children):
    from school_items_gap import is_schoolish, school_tokens

    school_name_tokens = set()
    for child in children or []:
        school_name_tokens.update(school_tokens((child or {}).get('school') or ''))

    out = set()
    for ref, row in _rows(parsed):
        text = ' '.join(str((row or {}).get(key) or '') for key in (
            'title', 'task', 'description', 'location', 'source_subject'))
        if is_schoolish(text, school_name_tokens):
            out.add(ref)
    return out


def _normalize_findings(findings):
    from oneshot_digest import CHECK_ACTIONS

    out = []
    for finding in findings or []:
        if not isinstance(finding, dict):
            continue
        item = dict(finding)
        cls = str(item.get('cls') or '').strip().lower()
        item['cls'] = cls
        item['action'] = item.get('action') or CHECK_ACTIONS.get(cls, 'report')
        out.append(item)
    return out


def select_policy_flags(policy, findings, parsed, children):
    """Return the acting findings one named policy may apply."""
    normalized = _normalize_findings(findings)
    if policy == 'no_second_reader':
        return []
    if policy == 'as_shipped':
        return normalized
    if policy == 'bulk_and_duplicates':
        return [f for f in normalized
                if f.get('cls') in BULK_OR_DUPLICATE
                and f.get('action') in DROP_ACTIONS]
    if policy == 'protect_school':
        school = _school_refs(parsed, children)
        return [f for f in normalized
                if not (f.get('action') in DROP_ACTIONS
                        and _row_ref(f) in school)]
    raise ValueError(f'unknown policy: {policy}')


def evaluate_policies(parsed, findings, children, render_policy):
    """Apply and render all policies from one frozen writer/checker result."""
    from oneshot_digest import apply_check_actions

    base = copy.deepcopy(parsed or {})
    school = _school_refs(base, children)
    normalized = _normalize_findings(findings)
    junk_refs = {
        _row_ref(f) for f in normalized
        if f.get('action') in DROP_ACTIONS and _row_ref(f) is not None
    }
    policies = {}
    for policy in POLICY_ORDER:
        work = copy.deepcopy(base)
        flags = copy.deepcopy(select_policy_flags(
            policy, findings, base, children))
        apply_check_actions(work, flags)
        dropped = [
            _snapshot(ref, row)
            for ref, row in _rows(work)
            if (row or {}).get('_check_hidden')
        ]
        hidden_refs = {(row['kind'], row['index']) for row in dropped}
        school_lost = [row for row in dropped
                       if (row['kind'], row['index']) in school]
        junk_standing = [
            _snapshot(ref, row)
            for ref, row in _rows(work)
            if ref in junk_refs and ref not in hidden_refs
        ]
        rendered = render_policy(work, policy) or {}
        policies[policy] = {
            'rows_kept': sum(1 for _ref, row in _rows(work)
                             if not (row or {}).get('_check_hidden')),
            'rows_dropped': len(dropped),
            'dropped_rows': dropped,
            'school_rows_lost': school_lost,
            'junk_rows_standing': junk_standing,
            'junk_removed': len(junk_refs & hidden_refs),
            'subject': rendered.get('subject') or '',
            'html': rendered.get('html') or '',
        }
    return {'policies': policies}


def _row_line(row):
    return (f"{row.get('title') or '(untitled)'} | "
            f"{row.get('child') or 'Family'} | "
            f"{row.get('date') or 'undated'}")


def render_family_table(result):
    """One readable policy table plus the rows behind every risk count."""
    result = result or {}
    lines = [
        f"## {result.get('email') or '(unknown family)'} | "
        f"{result.get('day') or '(unknown day)'}",
        '',
        '| Policy | Kept | Dropped | School lost | Junk removed | Junk standing |',
        '|---|---:|---:|---:|---:|---:|',
    ]
    for policy, data in (result.get('policies') or {}).items():
        school_lost = list((data or {}).get('school_rows_lost') or [])
        junk_standing = list((data or {}).get('junk_rows_standing') or [])
        lines.append(
            f"| {policy} | {int((data or {}).get('rows_kept') or 0)} | "
            f"{int((data or {}).get('rows_dropped') or 0)} | "
            f"{len(school_lost)} | "
            f"{int((data or {}).get('junk_removed') or 0)} | "
            f"{len(junk_standing)} |")
        if school_lost:
            lines.append(f"\n### {policy}: school rows lost")
            lines.extend(f"- {_row_line(row)}" for row in school_lost)
        if junk_standing:
            lines.append(f"\n### {policy}: junk still standing")
            lines.extend(f"- {_row_line(row)}" for row in junk_standing)
    return '\n'.join(lines)


def summarize_night(day, results):
    """Aggregate family tables and apply the fixed one-night rule."""
    results = [r for r in (results or []) if isinstance(r, dict)]
    summary = {
        'day': str(day or '')[:10],
        'families': len(results),
        'conclusive': bool(results) and all(
            r.get('conclusive') for r in results),
        'night_winner': None,
        'night_status': 'inconclusive',
        'policies': {},
    }
    for policy in POLICY_ORDER:
        total = {
            'rows_kept': 0,
            'rows_dropped': 0,
            'school_rows_lost': [],
            'junk_removed': 0,
        }
        for family in results:
            data = ((family.get('policies') or {}).get(policy) or {})
            total['rows_kept'] += int(data.get('rows_kept') or 0)
            total['rows_dropped'] += int(data.get('rows_dropped') or 0)
            total['junk_removed'] += int(data.get('junk_removed') or 0)
            for row in data.get('school_rows_lost') or []:
                item = dict(row)
                item['email'] = family.get('email') or ''
                total['school_rows_lost'].append(item)
        summary['policies'][policy] = total

    if not summary['conclusive']:
        return summary

    safe = [
        policy for policy in POLICY_ORDER
        if not summary['policies'][policy]['school_rows_lost']
    ]
    if not safe:
        summary['night_status'] = 'guard_failed'
        return summary
    best = max(summary['policies'][p]['junk_removed'] for p in safe)
    leaders = [p for p in safe
               if summary['policies'][p]['junk_removed'] == best]
    if len(leaders) != 1:
        summary['night_status'] = 'tie'
        summary['tied_policies'] = leaders
        return summary
    summary['night_winner'] = leaders[0]
    summary['night_status'] = 'leader'
    return summary


def decide_winner(nights, required_nights=3):
    """Name a policy only after the same leader wins consecutive nights."""
    ordered = sorted(
        (dict(n) for n in (nights or []) if isinstance(n, dict)),
        key=lambda n: str(n.get('day') or ''))
    required = max(1, int(required_nights or 1))
    if len(ordered) < required:
        return {
            'winner': None,
            'status': 'insufficient_nights',
            'nights': [str(n.get('day') or '') for n in ordered],
        }
    chosen = ordered[-required:]
    days = [str(n.get('day') or '')[:10] for n in chosen]
    try:
        parsed_days = [date.fromisoformat(day) for day in days]
    except ValueError:
        return {'winner': None, 'status': 'night_not_eligible',
                'blocking_night': next((d for d in days if d), '')}
    for prior, current in zip(parsed_days, parsed_days[1:]):
        if (current - prior).days != 1:
            return {'winner': None, 'status': 'nonconsecutive',
                    'nights': days}
    for night, day_value in zip(chosen, days):
        if (not night.get('conclusive')
                or night.get('night_status') != 'leader'
                or not night.get('night_winner')):
            return {'winner': None, 'status': 'night_not_eligible',
                    'blocking_night': day_value}
    leaders = [n['night_winner'] for n in chosen]
    if len(set(leaders)) != 1:
        return {'winner': None, 'status': 'different_leaders',
                'nights': days, 'leaders': leaders}
    return {'winner': leaders[0], 'status': 'winner', 'nights': days}


def gate_root(root=None):
    if root is not None:
        return os.fspath(root)
    db_path = os.environ.get('DATABASE_PATH') or '/var/data/dailynest.db'
    return os.path.join(os.path.dirname(db_path) or '/var/data',
                        'digest_policy_gate')


def save_night(report, root=None):
    """Atomically publish one night's report."""
    day_value = str((report or {}).get('day') or '')[:10]
    date.fromisoformat(day_value)
    folder = gate_root(root)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f'{day_value}.json')
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as handle:
        json.dump(report, handle, indent=1, sort_keys=True)
    os.replace(tmp, path)
    return path


def load_nights(root=None, limit=30):
    """Read saved nights oldest first; unreadable evidence stays visible."""
    folder = gate_root(root)
    try:
        names = sorted(name for name in os.listdir(folder)
                       if _NIGHT_FILE_RE.fullmatch(name))
    except OSError:
        return []
    if limit is not None:
        names = names[-max(0, int(limit)):] if int(limit) else []
    nights = []
    for name in names:
        day_value = _NIGHT_FILE_RE.fullmatch(name).group(1)
        try:
            with open(os.path.join(folder, name), encoding='utf-8') as handle:
                value = json.load(handle)
            if not isinstance(value, dict):
                raise ValueError('not an object')
            nights.append(value)
        except json.JSONDecodeError:
            nights.append({
                'day': day_value,
                'conclusive': False,
                'night_status': 'unreadable',
                'error': 'invalid JSON',
            })
        except (OSError, ValueError) as exc:
            nights.append({
                'day': day_value,
                'conclusive': False,
                'night_status': 'unreadable',
                'error': f'{type(exc).__name__}: {str(exc)[:160]}',
            })
    return nights
