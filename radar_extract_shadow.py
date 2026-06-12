"""radar_extract_shadow — shadow harness for the Phase 3 extraction rewrite.

READ + REPORT ONLY. Re-runs a user's last N processed emails through the NEW
extractor (radar_extract.extract_document) — fetching bodies exactly the way
the parser path does (gmail_client._get_email_details: body + inlined PDF /
.ics / .docx / .xlsx / OCR attachments) — and produces a compact diff against
what the OLD parser produced for the same emails (pending_events /
action_items rows keyed by source_email_id).

NO writes to pending_events / action_items / radar_items / processed_emails /
anything. Full per-email results (PII: real bodies' extractions) are written
to an untracked scratch JSON; the returned summary is compact and safe to
show in an admin response.

Consumed by GET /admin/radar/extract-shadow (web_server.py, background-thread
+ poll-token — single gunicorn worker) and, via ``eval_extract_v2``, by the
eval runner's advisory extract_v2 column.
"""

from __future__ import annotations

import datetime
import json
import os

from radar_extract import extract_document


DEFAULT_LIMIT = 20
MAX_LIMIT = 50            # one Sonnet call per email — bound the spend


def _load_roster(db, user_id):
    """Registered kids (name/school/camp/grade) for prompt attribution
    context. Fail-open to an empty roster — extraction still runs."""
    roster = []
    try:
        for c in (db.get_user_children(user_id) or []):
            roster.append({
                'name': c.get('name'),
                'school': c.get('school'),
                'camp': c.get('camp'),
                'grade': c.get('current_grade') or c.get('grade'),
            })
    except Exception as e:                       # noqa: BLE001 — fail-open
        print(f"[extract-shadow] roster load failed: {e}")
    return roster


def fetch_recent_processed(db, user_id, limit):
    """Last N processed_emails rows for the user, newest first. Read-only."""
    rows = []
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """SELECT email_id, subject, sender, processed_at
               FROM processed_emails WHERE user_id = ?
               ORDER BY processed_at DESC LIMIT ?""",
            (user_id, limit))
        for r in cur.fetchall():
            rows.append({'email_id': r[0], 'subject': r[1], 'sender': r[2],
                         'processed_at': str(r[3]) if r[3] else None})
    return rows


def old_parser_rows(db, user_id, email_id):
    """What the OLD parser produced for this gmail id: row counts + titles
    from pending_events and action_items. Read-only."""
    out = {'events': 0, 'actions': 0, 'event_titles': [], 'actions_titles': []}
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT title FROM pending_events "
            "WHERE user_id = ? AND source_email_id = ?",
            (user_id, email_id))
        out['event_titles'] = [r[0] for r in cur.fetchall()]
        cur.execute(
            "SELECT task FROM action_items "
            "WHERE user_id = ? AND source_email_id = ?",
            (user_id, email_id))
        out['actions_titles'] = [r[0] for r in cur.fetchall()]
    out['events'] = len(out['event_titles'])
    out['actions'] = len(out['actions_titles'])
    return out


def _pct(num, den):
    return round(100.0 * num / den, 1) if den else None


def run_extract_shadow(db, user, gmail_client, llm_call,
                       limit=DEFAULT_LIMIT, scratch_dir='scratch',
                       today=None, full_rows_out=None):
    """For one user: re-run the last ``limit`` processed emails through the
    new extractor and diff vs the old parser's stored rows.

    ``user`` is a dict with at least {'id', 'email'}. Returns the compact
    summary (also embedded in the scratch JSON at ``scratch_path``).
    ``full_rows_out``: optional list — when given, the FULL per-email rows
    (old titles + new things; PII) are appended to it so a caller can grade
    them in-process (the extraction trial) instead of re-reading the scratch
    JSON. The summary stays compact either way."""
    user_id = user['id']
    user_email = user.get('email')
    limit = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
    today = today or datetime.date.today().isoformat()

    roster = _load_roster(db, user_id)
    processed = fetch_recent_processed(db, user_id, limit)

    per_email = []          # compact rows for the summary
    full_rows = []          # full things, scratch-only
    totals = {'old_events': 0, 'old_actions': 0, 'things': 0,
              'dated': 0, 'with_receipt': 0, 'org': 0,
              'folded': 0, 'demoted': 0, 'errors': 0, 'fetch_failed': 0}

    for row in processed:
        gid = row['email_id']
        old = old_parser_rows(db, user_id, gid)
        totals['old_events'] += old['events']
        totals['old_actions'] += old['actions']

        try:
            details = gmail_client._get_email_details(gid)
        except Exception as e:                   # noqa: BLE001 — keep going
            print(f"[extract-shadow] fetch failed for {gid}: {e}")
            details = None
        if not details:
            totals['fetch_failed'] += 1
            per_email.append({'email_id': gid, 'subject': row['subject'],
                              'old_events': old['events'],
                              'old_actions': old['actions'],
                              'fetch_failed': True})
            continue

        doc = {'id': gid,
               'sender': details.get('sender') or row['sender'],
               'subject': details.get('subject') or row['subject'],
               'date': details.get('date'),
               'body': details.get('body') or details.get('snippet') or ''}
        res = extract_document(doc, roster, llm_call, today=today)
        things, meta = res['things'], res['meta']

        totals['things'] += len(things)
        totals['dated'] += meta['dated_things']
        totals['with_receipt'] += meta['dated_with_receipt']
        totals['org'] += meta['org_things']
        totals['folded'] += meta['double_emissions_folded']
        totals['demoted'] += meta['demoted_dateless']
        if meta['error']:
            totals['errors'] += 1

        per_email.append({
            'email_id': gid,
            'subject': doc['subject'],
            'sender': doc['sender'],
            'old_events': old['events'],
            'old_actions': old['actions'],
            'things': len(things),
            'dated': meta['dated_things'],
            'with_receipt': meta['dated_with_receipt'],
            'org': meta['org_things'],
            'folded': meta['double_emissions_folded'],
            'demoted_dateless': meta['demoted_dateless'],
            'error': meta['error'],
        })
        full_rows.append({
            'email_id': gid, 'subject': doc['subject'],
            'sender': doc['sender'],
            'old': {'events': old['event_titles'],
                    'actions': old['actions_titles']},
            'new': {'things': things, 'meta': meta},
        })

    summary = {
        'user': user_email,
        'today': today,
        'emails': len(processed),
        'fetch_failed': totals['fetch_failed'],
        'extract_errors': totals['errors'],
        'old_rows_total': totals['old_events'] + totals['old_actions'],
        'old_events_total': totals['old_events'],
        'old_actions_total': totals['old_actions'],
        'new_things_total': totals['things'],
        'double_emissions_folded': totals['folded'],
        'demoted_dateless': totals['demoted'],
        'dated_things': totals['dated'],
        'dated_with_receipt': totals['with_receipt'],
        'receipts_pct': _pct(totals['with_receipt'], totals['dated']),
        'org_things': totals['org'],
        'org_pct': _pct(totals['org'], totals['things']),
        'per_email': per_email,
    }

    if full_rows_out is not None:
        full_rows_out.extend(full_rows)

    # Full results -> untracked scratch JSON (PII; never committed).
    scratch_path = None
    try:
        os.makedirs(scratch_dir, exist_ok=True)
        stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        safe = (user_email or user_id).replace('@', '_at_').replace('/', '_')
        scratch_path = os.path.join(
            scratch_dir, f'radar_extract_shadow_{safe}_{stamp}.json')
        with open(scratch_path, 'w', encoding='utf-8') as fh:
            json.dump({'user': user_email, 'summary': summary,
                       'per_email': full_rows}, fh, indent=2,
                      ensure_ascii=False)
    except Exception as e:                       # noqa: BLE001 — report anyway
        print(f"[extract-shadow] scratch write failed: {e}")
    summary['scratch_path'] = scratch_path
    return summary


# ----------------------------------------------------------------- eval wiring

def eval_extract_v2(cases, llm_call, today=None):
    """Run each golden case's email fixtures through the new extractor and
    return per-case ADVISORY rows for the eval runner's extract_v2 column.
    Cases whose emails carry no bodies are marked skipped. Never gates."""
    rows = []
    for case in (cases or []):
        emails = [e for e in (getattr(case, 'emails', None) or [])
                  if (getattr(e, 'body', '') or '').strip()]
        expected_visible = len(case.expected.visible()) if getattr(
            case, 'expected', None) else 0
        if not emails:
            rows.append({'case_id': case.id, 'skipped': True,
                         'things': 0, 'expected_visible': expected_visible,
                         'receipts_pct': None, 'errors': 0})
            continue
        things_n = dated = receipted = errors = 0
        for e in emails:
            doc = {'id': e.id, 'sender': e.sender, 'subject': e.subject,
                   'date': e.date, 'body': e.body}
            res = extract_document(doc, [], llm_call, today=today)
            meta = res['meta']
            things_n += len(res['things'])
            dated += meta['dated_things']
            receipted += meta['dated_with_receipt']
            if meta['error']:
                errors += 1
        rows.append({
            'case_id': case.id,
            'skipped': False,
            'emails': len(emails),
            'things': things_n,
            'expected_visible': expected_visible,
            'receipts_pct': _pct(receipted, dated),
            'errors': errors,
        })
    return rows
