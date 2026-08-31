"""Exact-ID recovery for the 2026-08-26 AI outage.

The old /admin/outage-replay execute path only deleted processed_emails
rows. Those messages were already 2–5 days old, so the next 24h scan
never saw them. This module fetches the committed manifest IDs directly,
parses them, and persists like the initial scan. No customer email.
"""
from __future__ import annotations

import json
import os
import threading
from typing import Callable, Optional

CHUNK_SIZE = 25
EXECUTE_WORD = 'exact-replay'
MANIFEST_REL = os.path.join('incident_data', 'outage_replay_2026_08_26.json')

# Alix: never recover. The other three wait until she says yes — a tired
# operator must not be able to start them from this path.
NEVER_RECOVER = frozenset({'alixanfang@gmail.com'})
HOLD_UNTIL_ALIX = frozenset({
    'jkorver79@gmail.com',
    'felicia.me3@gmail.com',
    'maisiedority.ugc@gmail.com',
})
BLOCKED_ADDRESSES = NEVER_RECOVER | HOLD_UNTIL_ALIX

_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT_JOB = None


def manifest_path():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), MANIFEST_REL)


def load_manifest():
    with open(manifest_path(), encoding='utf-8') as fh:
        return json.load(fh)


def refuse_address(email):
    """Plain-English refusal, or None if this address may be recovered."""
    key = (email or '').strip().lower()
    if key in NEVER_RECOVER:
        return 'permanently skipped — Alix said do not recover this inbox'
    if key in HOLD_UNTIL_ALIX:
        return 'on hold until Alix says yes — may trigger a first real letter'
    return None


def ids_for_email(email, manifest=None):
    man = manifest if manifest is not None else load_manifest()
    entry = (man.get('households') or {}).get((email or '').strip().lower())
    if not entry:
        return None
    return list(entry.get('gmail_ids') or [])


def chunk_ids(ids, chunk, size=CHUNK_SIZE):
    """1-indexed chunk. Empty list if the chunk is past the end."""
    ids = list(ids or [])
    try:
        n = int(chunk)
    except (TypeError, ValueError):
        n = 0
    if n < 1:
        return []
    start = (n - 1) * size
    return ids[start:start + size]


def chunk_count(ids, size=CHUNK_SIZE):
    n = len(ids or [])
    if n <= 0:
        return 0
    return (n + size - 1) // size


def _http_status(exc):
    resp = getattr(exc, 'resp', None)
    try:
        return int(getattr(resp, 'status', 0) or 0)
    except (TypeError, ValueError):
        return 0


def fetch_one_exact(gmail, gmail_id):
    """Fetch one message by ID. Never lists. Never applies SCAN_MAX_FETCH.

    Returns (status, email_or_none) where status is fetched / unavailable / failed.
    unavailable = Gmail 404/410 (deleted). failed = retryable.
    """
    gid = (gmail_id or '').strip()
    if not gid:
        return 'failed', None
    try:
        gmail.service.users().messages().get(
            userId='me', id=gid, format='minimal').execute()
    except Exception as e:
        if _http_status(e) in (404, 410):
            return 'unavailable', None
        return 'failed', None
    try:
        data = gmail._get_email_details(gid)
    except Exception:
        return 'failed', None
    if not data:
        return 'failed', None
    return 'fetched', data


def _enrich_newsletter(emails, user_id, db):
    """Same enrolled-camp newsletter follow as SmartScanner.scan, fail-open."""
    if not user_id or not db:
        return
    try:
        import link_fetcher
        if not link_fetcher._newsletter_link_follow_enabled():
            return
        children = db.get_user_children(user_id) or []
        for em in emails:
            try:
                em['body'] = link_fetcher.augment_body_with_newsletter_link(
                    em.get('body') or '',
                    em.get('sender') or '',
                    em.get('subject') or '',
                    raw_html=em.get('raw_html') or '',
                    children=children,
                    detected_camp_domains=set(),
                )
            except Exception as exc:
                print(f"[outage-exact] newsletter enrich skipped "
                      f"{em.get('id')}: {exc}")
    except Exception as e:
        print(f"[outage-exact] newsletter enrich pass failed (non-fatal): {e}")


def _build_gmail(user_id):
    from auth import get_user_credentials
    from gmail_client import GmailClient
    from googleapiclient.discovery import build
    import google_auth_httplib2
    import httplib2

    creds = get_user_credentials(user_id)
    if not creds:
        raise ValueError(f'Could not load OAuth credentials for user {user_id}')
    gmail = GmailClient.__new__(GmailClient)
    gmail.credentials_dir = None
    gmail.creds = creds
    http = google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http(timeout=60))
    gmail.service = build('gmail', 'v1', http=http)
    return gmail


def _build_parser(user, user_id, db):
    from claude_parser import ClaudeParser
    from main import load_config

    config = load_config()
    user_name = (
        user.get('display_name', '').split()[0] if user.get('display_name') else None)
    prefs = db.get_user_priorities(user_id) or {}
    known_children = [c for c in db.get_user_children(user_id) if c.get('name')]
    return ClaudeParser(
        model=config.get('claude', {}).get('model', 'claude-sonnet-4-6'),
        user_name=user_name,
        priorities=prefs.get('priorities'),
        watch_keywords=prefs.get('watch_keywords'),
        skip_topics=prefs.get('skip_topics'),
        known_children=known_children,
        user_id=user_id, db=db,
        timezone=(user.get('timezone') or 'America/New_York'),
    )


def empty_result(requested_ids, chunk, email):
    requested = list(requested_ids or [])
    return {
        'kind': 'outage_exact_replay',
        'email': email,
        'chunk': chunk,
        'requested_ids': requested,
        'ids_requested': len(requested),
        'ids_fetched': 0,
        'unavailable_ids': [],
        'failed_ids': [],
        'parser_dropped_ids': [],
        'parsed_success_ids': [],
        'unaccounted_ids': list(requested),
        'events_added': 0,
        'actions_added': 0,
        'events_deduped': 0,
        'actions_deduped': 0,
        'persist_errors': [],
        'reconciles': False,
        'sent_customer_email': False,
    }


def _finish_result(result):
    requested = set(result['requested_ids'])
    parsed = set(result['parsed_success_ids'])
    unavailable = set(result['unavailable_ids'])
    failed = set(result['failed_ids'])
    accounted = parsed | unavailable | failed
    extra = accounted - requested
    result['unaccounted_ids'] = sorted((requested - accounted) | extra)
    result['ids_requested'] = len(result['requested_ids'])
    result['ids_fetched'] = len(parsed | set(result['parser_dropped_ids']))
    result['reconciles'] = (
        not result['unaccounted_ids']
        and result['ids_requested'] == len(parsed) + len(unavailable) + len(failed)
        and parsed.isdisjoint(unavailable)
        and parsed.isdisjoint(failed)
    )
    return result


def run_chunk(user_email, chunk=1, db=None, gmail=None, parser=None,
              fetch_one: Optional[Callable] = None,
              persist_fn: Optional[Callable] = None):
    """Fetch + parse one 25-ID chunk. Never sends a customer letter."""
    email = (user_email or '').strip().lower()
    refused = refuse_address(email)
    if refused:
        raise ValueError(refused)
    ids = ids_for_email(email)
    if ids is None:
        raise ValueError(f'{email} is not in the outage manifest')
    requested = chunk_ids(ids, chunk)
    result = empty_result(requested, chunk, email)
    if not requested:
        result['unaccounted_ids'] = []
        result['reconciles'] = True
        return result

    from database import Database
    db = db or Database()
    user = db.get_user_by_email_ci(email)
    if not user:
        raise ValueError(f'no user row for {email}')
    user_id = user['id']
    user_tz = user.get('timezone') or 'America/New_York'

    gmail = gmail or _build_gmail(user_id)
    fetcher = fetch_one or (lambda gid: fetch_one_exact(gmail, gid))

    fetched_emails = []
    for gid in requested:
        status, data = fetcher(gid)
        if status == 'fetched' and data:
            fetched_emails.append(data)
        elif status == 'unavailable':
            result['unavailable_ids'].append(gid)
        else:
            result['failed_ids'].append(gid)

    _enrich_newsletter(fetched_emails, user_id, db)

    if fetched_emails:
        parser = parser or _build_parser(user, user_id, db)
        parsed = parser.parse_emails(fetched_emails) or {}
        dropped = [i for i in (getattr(parser, '_dropped_email_ids', None) or []) if i]
        dropped_set = set(dropped)
        result['parser_dropped_ids'] = [i for i in requested if i in dropped_set]
        fetched_ids = [e.get('id') for e in fetched_emails if e.get('id')]
        for gid in fetched_ids:
            if gid in dropped_set:
                if gid not in result['failed_ids']:
                    result['failed_ids'].append(gid)
            else:
                result['parsed_success_ids'].append(gid)
                try:
                    em = next((e for e in fetched_emails if e.get('id') == gid), None)
                    db.mark_email_processed(
                        email_id=gid,
                        subject=(em or {}).get('subject') or '',
                        sender=(em or {}).get('sender') or '',
                        user_id=user_id,
                    )
                except Exception as e:
                    print(f"[outage-exact] mark_email_processed failed {gid}: {e}")

        from main import persist_parsed_like_initial_scan
        persist = persist_fn or persist_parsed_like_initial_scan
        persisted = persist(db, user_id, parsed, user_tz,
                            log_prefix='[outage-exact]')
        result['events_added'] = persisted.get('events_added', 0)
        result['actions_added'] = persisted.get('actions_added', 0)
        result['events_deduped'] = persisted.get('events_deduped', 0)
        result['actions_deduped'] = persisted.get('actions_deduped', 0)
        result['persist_errors'] = list(persisted.get('persist_errors') or [])

    result['sent_customer_email'] = False
    return _finish_result(result)


def start_job(user_email, chunk=1, db=None, runner=None):
    """Create a scan_jobs row and run the chunk off the request thread.

    Returns (job_id, error). error is a short code the route maps to HTTP.
    """
    global _INFLIGHT_JOB
    email = (user_email or '').strip().lower()
    refused = refuse_address(email)
    if refused:
        return '', 'blocked'
    ids = ids_for_email(email)
    if ids is None:
        return '', 'not_in_manifest'
    requested = chunk_ids(ids, chunk)
    if not requested:
        return '', 'empty_chunk'

    from database import Database
    db = db or Database()
    user = db.get_user_by_email_ci(email)
    if not user:
        return '', 'no_user'

    with _INFLIGHT_LOCK:
        if _INFLIGHT_JOB:
            return '', 'busy'
        job_id = db.create_scan_job(user['id'])
        preview = empty_result(requested, int(chunk), email)
        preview['status'] = 'running'
        preview['chunks_total'] = chunk_count(ids)
        db.update_scan_job(job_id, 'running', results=preview)
        _INFLIGHT_JOB = job_id

    def _work():
        global _INFLIGHT_JOB
        try:
            run = runner or run_chunk
            result = run(email, chunk=chunk, db=db)
            result['chunks_total'] = chunk_count(ids)
            ok = result.get('reconciles') and not result.get('failed_ids')
            db.update_scan_job(
                job_id,
                'complete' if ok else 'failed',
                results=result,
                error=None if ok else 'chunk did not fully succeed; retry the same chunk',
            )
        except Exception as e:
            print(f"[outage-exact] job {job_id} failed: {type(e).__name__}: {e}")
            try:
                db.update_scan_job(job_id, 'failed', error=f'{type(e).__name__}: {e}')
            except Exception:
                pass
        finally:
            with _INFLIGHT_LOCK:
                if _INFLIGHT_JOB == job_id:
                    _INFLIGHT_JOB = None

    threading.Thread(target=_work, daemon=True, name='outage-exact-replay').start()
    return job_id, ''


def job_status(job_id, db=None):
    from database import Database
    db = db or Database()
    row = db.get_scan_job(job_id)
    if not row:
        return None
    results = row.get('results') or {}
    if isinstance(results, str):
        try:
            results = json.loads(results)
        except Exception:
            results = {}
    return {
        'job_id': job_id,
        'status': row.get('status'),
        'error': row.get('error'),
        'status_url': f'/admin/outage-replay/exact?job={job_id}',
        'results': results,
    }


def reset_inflight():
    """TEST SEAM."""
    global _INFLIGHT_JOB
    with _INFLIGHT_LOCK:
        _INFLIGHT_JOB = None
