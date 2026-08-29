"""Compare post-writer Digest policies on one frozen letter.

The live writer and checker are model calls. Policies are not: they receive
deep copies of the same parsed letter and checker findings so any difference
between their rendered outputs comes from policy alone.
"""

from __future__ import annotations

import copy
from datetime import date, datetime
import hashlib
import json
import os
import re
import threading


POLICY_ORDER = (
    'no_second_reader',
    'as_shipped',
    'bulk_and_duplicates',
    'protect_kid_info',
)

BULK_OR_DUPLICATE = frozenset({
    'marketing', 'newsletter_prose', 'duplicate',
})
DROP_ACTIONS = frozenset({'hide', 'fold'})
UNPROTECTED_CLASSES = frozenset({
    'marketing', 'newsletter_prose', 'duplicate', 'adult', 'civic',
    'parent_admin', 'stale', 'dismissed_returning',
})
_CLEAR_NON_KID_RE = re.compile(
    r'\b('
    r'sale|discount|coupon|promo(?:tion)?|shop now|limited time|'
    r'credit card|bank statement|account balance|rewards points|'
    r'airline|flight|hotel|rental car|'
    r'election|campaign fundraiser|political donation|'
    r'trash pickup|water bill|utility bill|road closure|'
    r'adult[- ]only|parents? night out|gala|staffing|job opening'
    r')\b',
    re.I)
_KID_INFO_RE = re.compile(
    r'\b('
    r'school|teacher|class|lesson|tutor(?:ing)?|homework|field[- ]?trip|'
    r'childcare|daycare|after[- ]?school|pickup|drop[- ]?off|babysitter|nanny|'
    r'sport|sports|league|team|practice|game|match|tournament|roster|'
    r'soccer|baseball|basketball|football|lacrosse|tennis|swim|hockey|'
    r'ballet|dance|music|piano|violin|choir|theater|theatre|club|'
    r'camp|doctor|pediatrician|dentist|orthodontist|therap(?:y|ist)|'
    r'medical|appointment|checkup|birthday|party|playdate|sleepover|social|'
    r'deadline|due|form|permission|waiver|rsvp|register|registration|'
    r'enroll|enrollment|tuition|'
    r'rescheduled|schedule change|moved to|location change|venue change|'
    r'cancel(?:led|ed|lation)?|closed|closes early|'
    r'bring|wear|pack|gear|supplies|uniform|equipment|instrument|costume'
    r')\b',
    re.I)
_NIGHT_FILE_RE = re.compile(r'^(\d{4}-\d{2}-\d{2})\.json$')
_MUTATING_DB_PREFIXES = (
    'add_', 'claim_', 'cleanup_', 'complete_', 'create_', 'delete_',
    'expire_', 'insert_', 'log_', 'mark_', 'persist_', 'record_',
    'revoke_', 'save_', 'set_', 'store_', 'update_', 'upsert_', 'write_',
)


class _ReadOnlyDb:
    """Delegate reads while recording and refusing customer-state writes."""

    def __init__(self, db):
        self._db = db
        self.attempts = []

    def __getattr__(self, name):
        value = getattr(self._db, name)
        if callable(value) and name.startswith(_MUTATING_DB_PREFIXES):
            def refused(*args, **kwargs):
                self.attempts.append(name)
                raise RuntimeError(f'strict shadow write attempt: {name}')
            return refused
        return value

    def assert_clean(self):
        if self.attempts:
            raise RuntimeError(
                'strict shadow write attempt: ' + ', '.join(self.attempts))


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


def _kid_signal_refs(parsed, children):
    """Rows whose own words unmistakably concern taking care of a kid."""
    from oneshot_digest import looks_like_kid_week, row_names_registered_kid
    from school_items_gap import is_schoolish, school_tokens

    school_name_tokens = set()
    for child in children or []:
        school_name_tokens.update(school_tokens((child or {}).get('school') or ''))

    out = set()
    for ref, row in _rows(parsed):
        text = ' '.join(str((row or {}).get(key) or '') for key in (
            'title', 'task', 'description', 'location', 'source_subject',
            'notes', 'activity_type', 'category'))
        if (row_names_registered_kid(row, children)
                or looks_like_kid_week(row)
                or is_schoolish(text, school_name_tokens)
                or _KID_INFO_RE.search(text)):
            out.add(ref)
    return out


def _row_equivalence_key(ref, row):
    title = re.sub(r'[^a-z0-9]+', ' ', _title(row).lower()).strip()
    child = re.sub(
        r'[^a-z0-9]+', ' ', str((row or {}).get('child') or '').lower()
    ).strip()
    return ref[0], title, child, _date(row)


def _verified_duplicate_refs(parsed, findings):
    """Duplicate targets with an exact, non-dropped survivor."""
    rows = {ref: row for ref, row in _rows(parsed)}
    normalized = _normalize_findings(findings)
    all_drop_refs = {
        _row_ref(f) for f in normalized
        if f.get('action') in DROP_ACTIONS and _row_ref(f) is not None
    }
    verified = set()
    for finding in normalized:
        ref = _row_ref(finding)
        if (finding.get('cls') != 'duplicate' or ref not in rows
                or finding.get('action') not in DROP_ACTIONS):
            continue
        key = _row_equivalence_key(ref, rows[ref])
        if key[1] and any(
                other_ref != ref
                and other_ref not in all_drop_refs
                and _row_equivalence_key(other_ref, other_row) == key
                for other_ref, other_row in rows.items()):
            verified.add(ref)
    return verified


def _protected_refs(parsed, children, findings):
    """Presume writer rows important unless code can prove non-kid junk."""
    refs = {ref for ref, _row in _rows(parsed)}
    rows = {ref: row for ref, row in _rows(parsed)}
    kid_signals = _kid_signal_refs(parsed, children)
    verified_duplicates = _verified_duplicate_refs(parsed, findings)
    explicit_junk = set()
    for finding in _normalize_findings(findings):
        ref = _row_ref(finding)
        cls = finding.get('cls')
        if (ref is None
                or finding.get('action') not in DROP_ACTIONS
                or cls not in UNPROTECTED_CLASSES):
            continue
        if cls == 'duplicate':
            if ref in verified_duplicates:
                explicit_junk.add(ref)
            continue
        if ref in kid_signals:
            continue
        if cls in ('stale', 'dismissed_returning'):
            explicit_junk.add(ref)
            continue
        text = ' '.join(str((rows.get(ref) or {}).get(key) or '') for key in (
            'title', 'task', 'description', 'location', 'source_subject',
            'notes', 'activity_type', 'category'))
        if _CLEAR_NON_KID_RE.search(text):
            explicit_junk.add(ref)
    return refs - explicit_junk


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


def select_policy_flags(policy, findings, parsed, children,
                        shipped_flags=None):
    """Return the acting findings one named policy may apply."""
    normalized = _normalize_findings(findings)
    if policy == 'no_second_reader':
        return []
    shipped = (_normalize_findings(shipped_flags)
               if shipped_flags is not None else normalized)
    if policy == 'as_shipped':
        return shipped
    if policy == 'bulk_and_duplicates':
        return [f for f in normalized
                if f.get('cls') in BULK_OR_DUPLICATE
                and f.get('action') in DROP_ACTIONS]
    if policy == 'protect_kid_info':
        protected = _protected_refs(parsed, children, findings)
        return [f for f in shipped
                if not (f.get('action') in DROP_ACTIONS
                        and _row_ref(f) in protected)]
    raise ValueError(f'unknown policy: {policy}')


def evaluate_policies(parsed, findings, children, render_policy,
                      shipped_flags=None):
    """Apply and render all policies from one frozen writer/checker result."""
    from oneshot_digest import apply_check_actions

    base = copy.deepcopy(parsed or {})
    protected = _protected_refs(base, children, findings)
    normalized = _normalize_findings(findings)
    junk_refs = {
        _row_ref(f) for f in normalized
        if f.get('action') in DROP_ACTIONS and _row_ref(f) is not None
    }
    policies = {}
    for policy in POLICY_ORDER:
        work = copy.deepcopy(base)
        flags = copy.deepcopy(select_policy_flags(
            policy, findings, base, children,
            shipped_flags=shipped_flags))
        apply_check_actions(work, flags)
        dropped = [
            _snapshot(ref, row)
            for ref, row in _rows(work)
            if (row or {}).get('_check_hidden')
        ]
        hidden_refs = {(row['kind'], row['index']) for row in dropped}
        protected_lost = [row for row in dropped
                          if (row['kind'], row['index']) in protected]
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
            'protected_rows_lost': protected_lost,
            'junk_rows_standing': junk_standing,
            'junk_removed': len(junk_refs & hidden_refs),
            'subject': rendered.get('subject') or '',
            'html': rendered.get('html') or '',
        }
    return {'policies': policies}


def _fetch_emails(user_id, days):
    from oneshot_digest import _fetch_window_emails
    return _fetch_window_emails(user_id, days)


def _write_letter(db, user_id, days, emails, day_value=None):
    from oneshot_digest import run_oneshot_digest
    return run_oneshot_digest(
        db, user_id, days=days, emails=emails, persist=False, check=False,
        caller_prefix='digest_policy_gate', strict_shadow=True,
        as_of=day_value)


def _check_letter(parsed, children, day_value, user_id, emails):
    from llm_client import make_check_client
    from oneshot_digest import check_model_name, run_check
    return run_check(
        parsed, children, day_value, make_check_client(timeout=180.0),
        check_model_name(), user_id=user_id,
        caller='digest_policy_gate.check', force_rubric=True, emails=emails,
        raise_on_error=True)


def _render_letter(db, user_id, parsed, policy):
    from oneshot_digest import render_oneshot_html
    frozen = (parsed or {}).get('_policy_gate_frozen_at')
    now = datetime.fromisoformat(frozen) if frozen else None
    html_value, _text, subject = render_oneshot_html(
        db, user_id, parsed, now=now, strict_shadow=True)
    return {'html': html_value, 'subject': subject}


def _as_shipped_flags(findings, parsed, children, email, day_value=None):
    """Apply the live editor's permissions to the one frozen check result."""
    from oneshot_digest import school_guard_flags, select_live_check_actions
    acting = select_live_check_actions(findings, parsed, children, email)
    return school_guard_flags(
        acting, parsed, children, as_of=day_value,
        label='digest-policy-gate-school-guard')


def run_for_email(db, email, day=None, days=2, *, fetch_emails=None,
                  write_letter=None, check_letter=None, render_letter=None):
    """Build one frozen family letter and compare deterministic policies."""
    day_value = str(day or datetime.utcnow().date())[:10]
    frozen_at = datetime.utcnow().replace(microsecond=0).isoformat()
    try:
        user = db.get_user_by_email_ci(email)
        if not user:
            raise ValueError('family not found')
        user_id = user['id']
        children = db.get_user_children(user_id) or []
        guarded_db = _ReadOnlyDb(db)
        fetch = fetch_emails or _fetch_emails
        writer = write_letter or _write_letter
        checker = check_letter or _check_letter
        renderer = render_letter or _render_letter

        emails = fetch(user_id, days)
        if write_letter is None:
            parsed = writer(
                guarded_db, user_id, days, emails, day_value=day_value)
        else:
            parsed = writer(guarded_db, user_id, days, emails)
        guarded_db.assert_clean()
        if not isinstance(parsed, dict) or parsed.get('error'):
            raise RuntimeError(str((parsed or {}).get('error') or
                                   'writer returned no letter'))
        parsed['_policy_gate_frozen_at'] = frozen_at
        findings = checker(parsed, children, day_value, user_id, emails)
        shipped = _as_shipped_flags(
            findings, parsed, children, user.get('email') or email,
            day_value=day_value)
        out = evaluate_policies(
            parsed, findings, children,
            lambda work, policy: renderer(
                guarded_db, user_id, work, policy),
            shipped_flags=shipped)
        guarded_db.assert_clean()
        return {
            'email': email,
            'day': day_value,
            'frozen_at': frozen_at,
            'conclusive': True,
            **out,
        }
    except Exception as exc:
        return {
            'email': email,
            'day': day_value,
            'frozen_at': frozen_at,
            'conclusive': False,
            'error': f'{type(exc).__name__}: {str(exc)[:240]}',
            'policies': {},
        }


def run_batch(db, emails=None, day=None, days=2, limit=None, root=None):
    """Run families sequentially so the web worker never fans out calls."""
    day_value = str(day or datetime.utcnow().date())[:10]
    if emails is None:
        from oneshot_qa import live_roster_emails
        emails = live_roster_emails(db)
    chosen = []
    seen = set()
    for email in emails or []:
        value = str(email or '').strip().lower()
        if value and value not in seen:
            seen.add(value)
            chosen.append(value)
    if limit is not None:
        chosen = chosen[:max(0, int(limit or 0))]
    results = [run_for_email(db, email, day=day_value, days=days)
               for email in chosen]
    summary = summarize_night(day_value, results)
    fingerprint = experiment_fingerprint(chosen)
    summary['fingerprint'] = fingerprint
    processed = [result.get('email') or '' for result in results]
    if processed != chosen:
        summary['conclusive'] = False
        summary['night_status'] = 'inconclusive'
        summary['night_winner'] = None
    prior_summaries = [
        value for value in decision_inputs(load_nights(root=root))
        if value.get('day') != day_value]
    return {
        'day': day_value,
        'fingerprint': fingerprint,
        'expected_emails': chosen,
        'processed_emails': processed,
        'results': results,
        'summary': summary,
        'decision': decide_winner(prior_summaries + [summary]),
    }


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
        '| Policy | Kept | Dropped | Protected info lost | Junk removed | Junk standing |',
        '|---|---:|---:|---:|---:|---:|',
    ]
    for policy, data in (result.get('policies') or {}).items():
        protected_lost = list((data or {}).get('protected_rows_lost') or [])
        junk_standing = list((data or {}).get('junk_rows_standing') or [])
        lines.append(
            f"| {policy} | {int((data or {}).get('rows_kept') or 0)} | "
            f"{int((data or {}).get('rows_dropped') or 0)} | "
            f"{len(protected_lost)} | "
            f"{int((data or {}).get('junk_removed') or 0)} | "
            f"{len(junk_standing)} |")
        if protected_lost:
            lines.append(f"\n### {policy}: protected information lost")
            lines.extend(f"- {_row_line(row)}" for row in protected_lost)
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
            'protected_rows_lost': [],
            'junk_removed': 0,
        }
        for family in results:
            data = ((family.get('policies') or {}).get(policy) or {})
            total['rows_kept'] += int(data.get('rows_kept') or 0)
            total['rows_dropped'] += int(data.get('rows_dropped') or 0)
            total['junk_removed'] += int(data.get('junk_removed') or 0)
            for row in data.get('protected_rows_lost') or []:
                item = dict(row)
                item['email'] = family.get('email') or ''
                total['protected_rows_lost'].append(item)
        summary['policies'][policy] = total

    if not summary['conclusive']:
        return summary

    safe = [
        policy for policy in POLICY_ORDER
        if not summary['policies'][policy]['protected_rows_lost']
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
    fingerprints = [night.get('fingerprint') for night in chosen]
    if any(fingerprints) and (not all(fingerprints)
                              or len(set(fingerprints)) != 1):
        return {
            'winner': None,
            'status': 'experiment_changed',
            'nights': days,
        }
    leaders = [n['night_winner'] for n in chosen]
    if len(set(leaders)) != 1:
        return {'winner': None, 'status': 'different_leaders',
                'nights': days, 'leaders': leaders}
    return {'winner': leaders[0], 'status': 'winner', 'nights': days}


def decision_inputs(reports):
    """Keep unreadable or malformed files as explicit streak blockers."""
    out = []
    for report in reports or []:
        if not isinstance(report, dict):
            continue
        summary = report.get('summary')
        if isinstance(summary, dict):
            out.append(summary)
        elif report.get('day'):
            out.append({
                'day': str(report.get('day'))[:10],
                'conclusive': False,
                'night_status': report.get('night_status') or 'inconclusive',
                'night_winner': None,
            })
    return out


def experiment_fingerprint(emails):
    """Hash code, Digest flags, and roster so a changed product resets."""
    digest = hashlib.sha256()
    source_root = os.path.dirname(os.path.abspath(__file__))
    names = sorted(
        name for name in os.listdir(source_root)
        if name.endswith('.py') or name == 'config.yaml')
    for name in names:
        path = os.path.join(source_root, name)
        try:
            with open(path, 'rb') as handle:
                digest.update(name.encode('utf-8') + b'\0')
                for chunk in iter(lambda: handle.read(1024 * 1024), b''):
                    digest.update(chunk)
        except OSError:
            digest.update(f'{name}:unreadable'.encode('utf-8'))
    relevant_prefixes = (
        'ONESHOT_', 'CHECK_', 'DIGEST_EDITOR_', 'DATE_', 'ROUNDUP_',
        'MISSING_DATES_', 'FIRST_DAY_', 'SCHOOL_', 'ADAPTIVE_COMING_UP_',
    )
    for key in sorted(
            key for key in os.environ
            if key.startswith(relevant_prefixes)):
        digest.update(
            f'env:{key}={os.environ.get(key) or ""}\0'.encode('utf-8'))
    for email in sorted(str(value or '').strip().lower()
                        for value in emails or []):
        digest.update(f'roster:{email}\0'.encode('utf-8'))
    return digest.hexdigest()[:24]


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
    published = copy.deepcopy(report or {})
    artifact_folder = os.path.join(folder, 'artifacts', day_value)
    for family_index, family in enumerate(published.get('results') or []):
        safe_email = re.sub(
            r'[^a-z0-9.-]+', '_',
            str((family or {}).get('email') or 'unknown').lower()).strip('_')
        for policy, data in ((family or {}).get('policies') or {}).items():
            if not isinstance(data, dict) or 'html' not in data:
                continue
            os.makedirs(artifact_folder, exist_ok=True)
            filename = f'{family_index:02d}_{safe_email}_{policy}.html'
            artifact_path = os.path.join(artifact_folder, filename)
            artifact_tmp = artifact_path + '.tmp'
            with open(artifact_tmp, 'w', encoding='utf-8') as handle:
                handle.write(str(data.pop('html') or ''))
            os.replace(artifact_tmp, artifact_path)
            data['artifact'] = os.path.relpath(artifact_path, folder)
    path = os.path.join(folder, f'{day_value}.json')
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as handle:
        json.dump(published, handle, indent=1, sort_keys=True)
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


def _enabled():
    return (os.environ.get('DIGEST_POLICY_GATE_ENABLED') or '').strip().lower() \
        in ('1', 'true', 'yes', 'on')


def _scope():
    return {
        value.strip().lower()
        for value in (os.environ.get('DIGEST_POLICY_GATE_ACCOUNTS') or '').split(',')
        if value.strip()
    }


def _claim_day(day_value, root=None):
    claims = os.path.join(gate_root(root), 'claims')
    os.makedirs(claims, exist_ok=True)
    path = os.path.join(claims, day_value)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return False
    os.close(fd)
    return True


def daily_tick(db, now_utc=None, *, root=None, roster=None, spawn=None):
    """Start one off-path nightly comparison in the shared quiet window."""
    out = {'started': [], 'skipped': ''}
    if not _enabled():
        out['skipped'] = 'flag off'
        return out
    import digest_qa
    now = now_utc or datetime.utcnow()
    allowed, reason = digest_qa.quiet_window_state(now)
    if not allowed:
        out['skipped'] = reason
        return out
    if roster is None:
        from oneshot_qa import live_roster_emails
        roster = live_roster_emails(db)
    scope = _scope()
    emails = sorted({
        str(email or '').strip().lower() for email in roster or []
        if str(email or '').strip().lower() in scope
    })
    if not emails:
        out['skipped'] = 'empty scoped roster'
        return out
    day_value = now.strftime('%Y-%m-%d')
    try:
        if not _claim_day(day_value, root=root):
            out['skipped'] = 'already claimed'
            return out
    except OSError as exc:
        out['skipped'] = f'claim failed: {type(exc).__name__}: {exc}'
        return out

    def work():
        try:
            save_night(run_batch(
                db, emails=emails, day=day_value, root=root), root=root)
        except Exception as exc:
            print(f'[digest-policy-gate] nightly run failed: {exc}')

    start = spawn or (
        lambda target: threading.Thread(target=target, daemon=True).start())
    start(work)
    out['started'] = emails
    return out
