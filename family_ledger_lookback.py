"""TWELVE-MONTH LEDGER LOOKBACK — targeted SEARCH, not a parse (spec 4c).

Relationships outlive content. The content scan looks back days; this looks
back a YEAR for the dozens of messages that prove who the family already
belongs to: payments, registration confirmations, signed agreements/waivers,
class assignments. December signup with June registration: the content pass
skips it (event over), the relationship pass catches it (program is theirs).

Modeled directly on camp_lookback.py:
  * ONE TIME per user via db.claim_code_test_send('ledger-lookback:<user>:v1');
    the claim is consumed only on EXECUTE, so dry-runs are free/repeatable and
    a crashed fleet run is resumable.
  * search/hydrate/llm runners are INJECTABLE so the orchestration is
    unit-tested offline without Gmail or Anthropic.
  * DRY-RUN (default) enumerates + reports and touches nothing.

The Gmail subject terms below are a SEARCH HEURISTIC FOR RECALL — which
messages to pull out of twelve months. They are NEVER consulted by the
classifier (family_ledger.EVIDENCE_CLASSIFIER_PROMPT owns the rule); they
live here so nobody mistakes them for it.

Cost discipline: first pass is metadata only; bodies are hydrated ONLY for
messages whose org has no enrollment-grade ledger row yet, capped. Writes are
fail-CLOSED (family_ledger.parse/classify) and idempotent (dedup index).

Onboarding wiring is EXPLICITLY NOT BUILT: a 150-message Gmail loop in the
signup request path on one gunicorn worker is the 2026-08-01 outage shape.
Prove this via /admin/ledger/lookback on marker accounts first; the
LEDGER_LOOKBACK_ON_SIGNUP flag named in the spec stays unregistered until a
signup call site exists to read it.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional

import family_ledger as fl

LOOKBACK_QUERY = (
    'newer_than:365d (subject:receipt OR subject:confirmation '
    'OR subject:registration OR subject:invoice OR subject:enrolled '
    'OR subject:waiver OR subject:"is registered" '
    'OR subject:"payment received" OR subject:"order confirmation")'
)

MAX_MESSAGES = 150          # Gmail search cap (spec)
MAX_CLASSIFY = 60           # hydrate+classify cap per run
CLAIM_PREFIX = 'ledger-lookback'
CLAIM_VERSION = 'v1'


def claim_key(user_id: str) -> str:
    return f'{CLAIM_PREFIX}:{user_id}:{CLAIM_VERSION}'


# ---------------------------------------------------------------------------
# default runners — the real Gmail machinery. Everything is injectable.
# ---------------------------------------------------------------------------

def _default_search_runner(gmail_client, query: str, cap: int) -> List[Dict]:
    """List matching messages and hydrate METADATA ONLY (Subject/From/Date).
    Returns [{'id','sender','subject','date'}]."""
    svc = gmail_client.service
    listing = svc.users().messages().list(
        userId='me', q=query, maxResults=cap).execute()
    out = []
    for m in (listing.get('messages') or [])[:cap]:
        mid = m.get('id')
        if not mid:
            continue
        rec = {'id': mid, 'sender': '', 'subject': '', 'date': ''}
        try:
            meta = svc.users().messages().get(
                userId='me', id=mid, format='metadata',
                metadataHeaders=['Subject', 'From', 'Date']).execute()
            for h in meta.get('payload', {}).get('headers', []):
                n = (h.get('name') or '').lower()
                if n == 'subject':
                    rec['subject'] = h.get('value', '')
                elif n == 'from':
                    rec['sender'] = h.get('value', '')
                elif n == 'date':
                    rec['date'] = h.get('value', '')
            rec['snippet'] = meta.get('snippet', '') or ''
        except Exception:
            pass
        out.append(rec)
    return out


def _default_hydrate_runner(gmail_client, msg_ids: List[str]) -> Dict[str, str]:
    """{gmail_id: body text} for the candidate messages only."""
    out: Dict[str, str] = {}
    for mid in msg_ids:
        try:
            em = gmail_client.get_email_by_id(mid)
            out[mid] = (em or {}).get('body') or ''
        except Exception:
            out[mid] = ''
    return out


# ---------------------------------------------------------------------------
# orchestration
# ---------------------------------------------------------------------------

def lookback_for_user(
        db, user_id: str,
        gmail_client=None,
        execute: bool = False,
        search_runner: Optional[Callable] = None,
        hydrate_runner: Optional[Callable] = None,
        llm_call: Optional[Callable[[str], str]] = None,
        max_messages: int = MAX_MESSAGES,
        max_classify: int = MAX_CLASSIFY,
) -> Dict:
    """Run (or dry-run) the 12-month relationship lookback for ONE user.

    DRY-RUN (default): search + metadata + candidate report. Nothing written,
    claim untouched, no bodies hydrated, no model called.

    EXECUTE: claim the once-only key (skip when already done), hydrate bodies
    for candidate messages (orgs with no enrollment-grade row yet), classify
    via the injected llm_call, persist high-confidence enrollment-grade
    verdicts with the same never-guess kid gate the scanner uses."""
    max_messages = max(1, min(int(max_messages or MAX_MESSAGES), MAX_MESSAGES))
    max_classify = max(1, min(int(max_classify or MAX_CLASSIFY), MAX_CLASSIFY))

    report: Dict = {
        'user_id': user_id,
        'query': LOOKBACK_QUERY,
        'messages_matched': 0,
        'already_covered': 0,
        'candidates': [],
        'executed': False,
        'classified': 0,
        'rows_written': 0,
    }

    # --- search (metadata only) ---
    msgs: List[Dict] = []
    try:
        if search_runner is not None:
            msgs = search_runner(LOOKBACK_QUERY, max_messages) or []
        elif gmail_client is not None:
            msgs = _default_search_runner(
                gmail_client, LOOKBACK_QUERY, max_messages) or []
    except Exception as e:                      # noqa: BLE001 — report, fail-open
        report['search_error'] = f'{type(e).__name__}: {e}'
        msgs = []
    report['messages_matched'] = len(msgs)

    # --- candidate selection: orgs with no enrollment-grade row yet ---
    entries = []
    try:
        entries = db.get_ledger_entries_for_user(user_id) or []
    except Exception as e:                      # noqa: BLE001
        report['ledger_read_error'] = f'{type(e).__name__}: {e}'
    enrolled_keys = {
        e.get('org_key') for e in entries
        if (e.get('evidence_kind') or '') in fl.ENROLLMENT_GRADE_KINDS}

    candidates: List[Dict] = []
    for m in msgs:
        keyinfo = fl.org_key_for(m.get('sender') or '', None)
        if keyinfo and keyinfo[0] in enrolled_keys:
            report['already_covered'] += 1
            continue
        candidates.append(m)
        if len(candidates) >= max_classify:
            break
    report['candidates'] = [
        {'gmail_id': m.get('id'), 'sender': m.get('sender'),
         'subject': m.get('subject'), 'date': m.get('date')}
        for m in candidates]

    if not execute:
        report['note'] = (
            'DRY-RUN: nothing hydrated, nothing classified, nothing written, '
            'claim not consumed. candidates = messages whose org has no '
            'enrollment-grade ledger row yet (what an execute would classify).')
        return report

    # --- EXECUTE: claim once ---
    try:
        claimed = db.claim_code_test_send(claim_key(user_id), user_id)
    except Exception as e:                      # noqa: BLE001
        report['skipped_reason'] = f'claim_failed: {e}'
        return report
    if not claimed:
        report['skipped_reason'] = 'already_done'
        return report
    report['executed'] = True

    if not candidates:
        return report
    if llm_call is None:
        report['classify_error'] = 'no llm_call supplied'
        return report

    # --- hydrate bodies for candidates only ---
    bodies: Dict[str, str] = {}
    try:
        ids = [m.get('id') for m in candidates if m.get('id')]
        if hydrate_runner is not None:
            bodies = hydrate_runner(ids) or {}
        elif gmail_client is not None:
            bodies = _default_hydrate_runner(gmail_client, ids) or {}
    except Exception as e:                      # noqa: BLE001
        report['hydrate_error'] = f'{type(e).__name__}: {e}'
        bodies = {}
    for m in candidates:
        m['body'] = bodies.get(m.get('id'), '') or m.get('snippet') or ''

    # --- classify (fail-closed) + persist with the never-guess kid gate ---
    verdicts = fl.classify_evidence(candidates, llm_call)
    report['classified'] = len(candidates)
    try:
        children = db.get_user_children(user_id) or []
    except Exception:                           # noqa: BLE001
        children = []
    written = 0
    for em, v in zip(candidates, verdicts):
        v = v or {}
        kind = v.get('kind') or 'none'
        if kind not in fl.ENROLLMENT_GRADE_KINDS:
            continue
        if (v.get('confidence') or '') != 'high':
            continue
        keyinfo = fl.org_key_for(em.get('sender') or '',
                                 v.get('org_name') or None)
        if not keyinfo:
            continue                            # no identifiable org -> no row
        org_key, org_domain, org_name = keyinfo
        if org_key in enrolled_keys:
            continue
        text = f"{em.get('subject') or ''}\n{em.get('body') or ''}"
        kids = fl.kid_names_confirmed_in_text(
            v.get('kid_names') or [], children, text)
        for kid in (kids or [None]):
            try:
                if db.add_ledger_evidence(
                        user_id=user_id, org_key=org_key,
                        evidence_kind=kind, org_domain=org_domain,
                        org_name=org_name,
                        evidence_email_id=em.get('id') or None,
                        evidence_subject=(em.get('subject') or '')[:300],
                        evidence_sender=(em.get('sender') or '')[:300],
                        evidence_date=fl.parse_evidence_date(em.get('date')),
                        kid_name=kid, source='lookback'):
                    written += 1
            except Exception as e:              # noqa: BLE001
                print(f"[ledger-lookback] write failed (row skipped): {e}")
        enrolled_keys.add(org_key)
    report['rows_written'] = written
    return report
