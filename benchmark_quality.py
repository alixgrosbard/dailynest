"""Shared, fail-closed semantic checks for no-send writer benchmarks.

Benchmarks receive raw model JSON.  Their quality checks must use the same
one-brain normalizer and source-binding rules as the product, then compare
every source-bound row rather than a lossy set of display titles.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

import oneshot_digest


def _normalized_text(value):
    """Use the product's title normalizer without accepting blank text."""
    value = str(value or '').strip()
    if not value:
        return ''
    try:
        from database import _normalize_event_title
        return _normalize_event_title(value)
    except Exception:
        return ' '.join(value.casefold().split())


def _date_and_time(value):
    """Return the renderer's date and clock components, never inventing one."""
    raw = str(value or '').strip()
    date = raw[:10] if len(raw) >= 10 else ''
    try:
        datetime.strptime(date, '%Y-%m-%d')
    except ValueError:
        date = ''
    time = ''
    if len(raw) >= 16 and raw[10] in (' ', 'T'):
        clock = raw[11:16]
        if len(clock) == 5 and clock[2] == ':':
            time = clock
    return date, time


def _raw_row_errors(data):
    """Reject malformed rows before a product normalizer can drop them."""
    invalid = []
    for kind, key, title_key in (
            ('event', 'events', 'title'), ('action', 'action_items', 'task')):
        raw_rows = data.get(key, [])
        if not isinstance(raw_rows, list):
            invalid.append({'kind': kind, 'reason': 'unsupported row list'})
            continue
        for index, raw in enumerate(raw_rows):
            if not isinstance(raw, dict):
                invalid.append({'kind': kind, 'index': index,
                                'reason': 'unsupported row'})
            elif not str(raw.get(title_key) or raw.get('title') or '').strip():
                invalid.append({'kind': kind, 'index': index,
                                'reason': 'missing title'})
            elif not str(raw.get('child') or '').strip():
                invalid.append({'kind': kind, 'index': index,
                                'reason': 'missing child'})
    return invalid


def normalize_one_brain_rows(data, emails, children, scope=''):
    """Return ``(rows, invalid)`` from raw writer JSON.

    A valid row has a product-normalized title/task, child, and an
    authoritative source email id.  ``attach_source_from_emails`` runs in
    proof mode, so an unproved source number cannot pass the benchmark.
    Dates remain part of the identity when present; an undated action is a
    legitimate product row and is represented with an empty date/time.
    """
    if not isinstance(data, dict):
        return [], [{'reason': 'unsupported response schema'}]
    try:
        # Current one-brain replies put inbox rows in source_groups. Follow
        # the production non-correction path exactly: expand the groups,
        # normalize, build this window's registry, then bind with groups
        # required. Legacy-shaped fixtures retain the proof-mode attachment
        # path so this helper can still grade older benchmark artifacts.
        grouped = bool(data.get('source_groups'))
        if grouped:
            from oneshot_source_binding import (
                bind_parsed_rows, build_registry, expand_source_groups)
            expanded = expand_source_groups(data)
            raw_invalid = _raw_row_errors(expanded)
            if raw_invalid:
                return [], raw_invalid
            raw_count = sum(len(expanded.get(key) or [])
                            for key in ('events', 'action_items'))
            parsed = oneshot_digest._normalize_parsed(
                expanded, children or [], one_brain=True)
            normalized_count = sum(len(parsed.get(key) or [])
                                   for key in ('events', 'action_items'))
            if normalized_count != raw_count:
                return [], [{'reason': 'normalizer dropped source rows',
                             'raw_count': raw_count,
                             'normalized_count': normalized_count}]
            registry = build_registry(emails or [], scope or 'benchmark')
            parsed = bind_parsed_rows(parsed, registry, require_groups=True)
        else:
            raw_invalid = _raw_row_errors(data)
            if raw_invalid:
                return [], raw_invalid
            parsed = oneshot_digest._normalize_parsed(
                data, children or [], one_brain=True)
            parsed = oneshot_digest.attach_source_from_emails(
                parsed, emails or [], require_subject_proof=True)
    except Exception as exc:  # A benchmark must surface, never mask, drift.
        return [], [{'reason': 'normalization failed', 'detail': str(exc)}]

    rows = []
    invalid = []
    for kind, key, title_key, date_key in (
            ('event', 'events', 'title', 'date'),
            ('action', 'action_items', 'task', 'deadline')):
        for index, row in enumerate(parsed.get(key) or []):
            if not isinstance(row, dict):
                invalid.append({'kind': kind, 'index': index,
                                'reason': 'unsupported row'})
                continue
            title = _normalized_text(row.get(title_key))
            source_email_id = str(
                row.get('source_email_id') or row.get('gmail_id') or '').strip()
            child = str(row.get('child') or '').strip()
            date, time = _date_and_time(row.get(date_key))
            if kind == 'event' and not time:
                time = oneshot_digest._parse_clock_to_hhmm(row.get('time'))
            if not source_email_id:
                invalid.append({'kind': kind, 'index': index,
                                'reason': 'missing source identity'})
                continue
            if not title:
                invalid.append({'kind': kind, 'index': index,
                                'reason': 'missing title'})
                continue
            if not child:
                invalid.append({'kind': kind, 'index': index,
                                'reason': 'missing child'})
                continue
            if kind == 'event' and not date:
                invalid.append({'kind': kind, 'index': index,
                                'reason': 'missing or malformed event date'})
                continue
            rows.append({
                'kind': kind,
                'source_email_id': source_email_id,
                'title': title,
                'date': date,
                'time': time,
                'child': child,
                'detail': _normalized_text('%s %s' % (
                    row.get('description') or '', row.get('location') or '')),
            })
    return rows, invalid


def _identity(row):
    return tuple(row.get(key, '') for key in (
        'kind', 'source_email_id', 'title', 'date', 'time', 'child'))


def compare_semantic_rows(expected, actual):
    """Compare all rows as multisets, retaining exact missing facts."""
    expected_rows = list(expected or [])
    actual_rows = list(actual or [])
    expected_counts = Counter(_identity(row) for row in expected_rows)
    actual_counts = Counter(_identity(row) for row in actual_rows)

    def _expanded(difference, source_rows):
        lookup = {}
        for row in source_rows:
            lookup.setdefault(_identity(row), row)
        out = []
        for identity, count in sorted(difference.items()):
            out.extend([lookup[identity]] * count)
        return out

    missing = _expanded(expected_counts - actual_counts, expected_rows)
    unexpected = _expanded(actual_counts - expected_counts, actual_rows)
    return {
        'matches': not missing and not unexpected,
        'missing': missing,
        'unexpected': unexpected,
        'expected_count': len(expected_rows),
        'actual_count': len(actual_rows),
    }


def compare_expected_facts(expected_facts, actual_rows):
    """Check every hand-authored source fact without title-string brittleness.

    A fact is matched once only. This means two facts from one email require
    two rows, except facts sharing an explicitly declared ``row_group`` may
    be satisfied by one source-bound row. A harmless title paraphrase passes when the source, kind,
    date/time and child remain correct and the required words appear across
    the title plus the parent-facing detail. Extra source-bound rows stay in
    the report for review; they cannot satisfy a required fact by accident.
    """
    facts = list(expected_facts or [])
    rows = list(actual_rows or [])
    used = set()
    used_groups = {}
    missing = []
    matched = []
    for fact in facts:
        candidates = [fact] + [dict(fact, **alternative)
                               for alternative in (fact.get('alternatives') or [])]
        found = None
        for index, row in enumerate(rows):
            group = fact.get('row_group')
            if index in used and group not in used_groups.get(index, set()):
                continue
            for candidate in candidates:
                wanted_terms = {_normalized_text(term) for term in
                                (candidate.get('terms') or candidate.get('title_terms') or [])}
                wanted_terms.discard('')
                if any(row.get(field, '') != candidate.get(field, '') for field in
                       ('kind', 'source_email_id', 'date', 'time')):
                    continue
                allowed_children = candidate.get('child_any_of') or [candidate.get('child', '')]
                if row.get('child', '') not in allowed_children:
                    continue
                content = '%s %s' % (row.get('title', ''), row.get('detail', ''))
                term_groups = [
                    {_normalized_text(term) for term in group if _normalized_text(term)}
                    for group in (candidate.get('term_groups') or [])]
                if (all(term in content for term in wanted_terms)
                        and all(any(term in content for term in group)
                                for group in term_groups)):
                    found = index
                    break
            if found is not None:
                break
        if found is None:
            if not fact.get('optional'):
                missing.append(fact)
        else:
            used.add(found)
            if fact.get('row_group'):
                used_groups.setdefault(found, set()).add(fact['row_group'])
            matched.append({'fact': fact, 'row': rows[found]})
    unexpected = [row for index, row in enumerate(rows) if index not in used]
    return {
        'matches': not missing,
        'missing': missing,
        'unexpected': unexpected,
        'needs_review': bool(unexpected),
        'matched': matched,
        'expected_count': len(facts),
    }
