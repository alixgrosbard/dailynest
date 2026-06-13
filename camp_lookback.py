"""CAMP-SEASON LOOKBACK — one-time wider-window rescan per user.

The founder's key question (2026-06): "do we need a lookback to make sure we got
the last 2 weeks of initial camp emails? Most camps sent parent-guides with
important dates the last couple weeks." YES.

The daily digest scan is only 24h (config scan_hours). A camp parent-guide that
arrived weeks ago, before the family was a customer or during a daily-scan gap,
was NEVER ingested. That has three downstream costs:
  1. inbox-based camp DETECTION (camp_detection) bootstraps from already-seen
     mail, so a camp whose only mail predates our scanning window is invisible;
  2. the guide's important DATES (first day, theme days, forms due) were never
     extracted into pending_events;
  3. the scanner's force-include of detected-camp domains never kicks in for a
     camp it never learned about.

This module runs, ONE TIME per user (claim-guarded), a WIDER-window rescan
(default 21 days, clamp <= 45) that:
  1. Re-scans the window. processed_emails dedup means only GENUINELY-missed
     mail is newly ingested + classified; already-seen mail is a no-op.
  2. Runs camp_detection.detect_and_persist_for_user on the now-richer history,
     so camps in those guides get detected and future mail force-included.
  3. The normal parse + recover_camp_dates path (which run_initial_scan_for_user
     already wires in via user_id/db) extracts first-day/theme/forms-due dates
     from the newly-ingested camp emails into pending_events.

Reuses the existing machinery rather than reinventing:
  - EXECUTE delegates to main.run_initial_scan_for_user(user_id, hours_back) —
    the same wide-window scan+parse+persist path new users get at signup, which
    already includes the camp date-recovery passes (block 0c/0d) because it
    builds the parser with user_id + db.
  - then camp_detection.detect_and_persist_for_user(db, user_id).

DRY-RUN (default) uses scanner._fetch_email_metadata (NO persistence, NO
classify, NO mark-processed) to enumerate the window and diff against
processed_emails, so it reports per-user: emails in window, how many NEW would
be ingested, and which NEW mail looks like camp — WITHOUT touching anything and
WITHOUT consuming the once-only claim.

Exactly-once per user via db.claim_code_test_send('camp-lookback:<user>:v1').
The claim is consumed only on EXECUTE, so repeated dry-runs are free and a
crashed/partial fleet run is resumable (a claimed user is skipped next time).

scan_runner / detect_runner are injectable so the orchestration is unit-tested
offline without Gmail or Anthropic.
"""
from __future__ import annotations

import re
from typing import Callable, Dict, List, Optional


DEFAULT_LOOKBACK_DAYS = 21
MAX_LOOKBACK_DAYS = 45
CLAIM_PREFIX = 'camp-lookback'
CLAIM_VERSION = 'v1'


def _clamp_days(days: Optional[int]) -> int:
    try:
        d = int(days) if days is not None else DEFAULT_LOOKBACK_DAYS
    except (TypeError, ValueError):
        d = DEFAULT_LOOKBACK_DAYS
    if d <= 0:
        d = DEFAULT_LOOKBACK_DAYS
    return max(1, min(d, MAX_LOOKBACK_DAYS))


def claim_key(user_id: str) -> str:
    return f'{CLAIM_PREFIX}:{user_id}:{CLAIM_VERSION}'


# --------------------------------------------------------------------------
# camp-candidate classifier (pure) — mirrors the scanner/detection signals so
# "what the dry-run flags as a camp" tracks "what would actually be protected".
# --------------------------------------------------------------------------

# Camp-logistics / enrollment wording (reuse camp_detection's vocab; fail-open
# to a local copy so this module never hard-depends on it).
try:                                            # pragma: no cover - import glue
    from camp_detection import (_CAMP_SIGNAL_RE, _STRONG_ENROLLMENT_RE,
                                _PROMO_RE)
except Exception:                               # pragma: no cover
    _CAMP_SIGNAL_RE = re.compile(
        r'\b(camp|camper|counselor|counsellor|bunk|cabin|packing\s+list|'
        r'first\s+day|session|forms?|drop-?off|pick-?up|bus)\b', re.I)
    _STRONG_ENROLLMENT_RE = re.compile(
        r'\b(welcome\s+to|your\s+camper|parent\s+(?:handbook|guide)|'
        r'first\s+day\s+of\s+camp|forms?\s+due|enrolled|registered)\b', re.I)
    _PROMO_RE = re.compile(
        r'(\d+%\s*off|%\s*off|\bbogo\b|sitewide|\bsale\b|\bdeal\b|'
        r'free\s+shipping|clearance|coupon|shop\s+now)', re.I)


def _looks_like_camp(sender: str, subject: str) -> bool:
    """Does this email plausibly carry camp dates/logistics? True when the
    SENDER is a camp identity, OR the subject carries camp wording that is not a
    pure promo blast. Deliberately recall-leaning (the dry-run is advisory)."""
    sender = sender or ''
    subject = subject or ''
    # Camp sender identity (reuse the scanner's exact check; fail-open).
    try:
        from smart_scanner import SmartScanner
        if SmartScanner._is_camp_sender(sender):
            return True
    except Exception:
        pass
    dom = re.search(r'@([\w.\-]+)', sender.lower())
    if dom and re.search(r'camp(?!aign|us)', dom.group(1)):
        return True
    # Subject wording: camp/enrollment language that isn't a pure promo.
    has_strong = bool(_STRONG_ENROLLMENT_RE.search(subject))
    has_signal = bool(_CAMP_SIGNAL_RE.search(subject))
    is_promo = bool(_PROMO_RE.search(subject)) and not has_strong
    return (has_strong or has_signal) and not is_promo


# --------------------------------------------------------------------------
# default runners — wire to the existing scan + detection machinery
# --------------------------------------------------------------------------

def _default_scan_runner(user_id: str, hours_back: int) -> Dict:
    """Delegate to the existing one-time wide-window backfill path, which
    scans + parses (with the camp date-recovery passes) + persists. Returns its
    counts dict."""
    from main import run_initial_scan_for_user
    return run_initial_scan_for_user(user_id, hours_back=hours_back) or {}


def _default_detect_runner(user_id: str) -> int:
    """Refresh detected camps from the now-richer scanner-seen history."""
    from database import Database
    import camp_detection
    return camp_detection.detect_and_persist_for_user(Database(), user_id)


# --------------------------------------------------------------------------
# orchestration
# --------------------------------------------------------------------------

def lookback_for_user(
        db, user_id: str,
        scanner=None,
        days: Optional[int] = DEFAULT_LOOKBACK_DAYS,
        execute: bool = False,
        scan_runner: Optional[Callable[[str, int], Dict]] = None,
        detect_runner: Optional[Callable[[str], int]] = None,
) -> Dict:
    """Run (or dry-run) the camp-season lookback for one user.

    DRY-RUN (execute=False, default): enumerate the wider window via
    scanner._fetch_email_metadata (no persistence, no mark-processed), diff
    against processed_emails, and report emails_in_window / new_would_ingest /
    candidate_camp_emails. Consumes NOTHING — the once-only claim is untouched.

    EXECUTE (execute=True): claim the once-only key (skip if already done), then
    run scan_runner(user_id, hours_back) -> count dict, then
    detect_runner(user_id) -> int camps. Reports executed=True + counts.

    days is clamped to [1, MAX_LOOKBACK_DAYS].
    """
    days = _clamp_days(days)
    hours_back = days * 24

    report: Dict = {
        'user_id': user_id,
        'window_days': days,
        'emails_in_window': 0,
        'new_would_ingest': 0,
        'candidate_camp_emails': [],
        'executed': False,
        'events_persisted': 0,
        'action_items_persisted': 0,
        'camps_detected': 0,
    }

    # --- enumerate the window (read-only; no mark-processed) ---
    window: List[Dict] = []
    if scanner is not None:
        try:
            window = scanner._fetch_email_metadata(hours_back) or []
        except Exception as e:                  # noqa: BLE001 — report, fail-open
            report['enumerate_error'] = f'{type(e).__name__}: {e}'
            window = []

    new_ids: List[str] = []
    camp_candidates: List[Dict] = []
    for m in window:
        gid = m.get('id') or m.get('gmail_id')
        if not gid:
            continue
        try:
            already = db.is_email_processed(gid, user_id)
        except Exception:
            already = False
        sender = m.get('sender') or ''
        subject = m.get('subject') or ''
        if not already:
            new_ids.append(gid)
            if _looks_like_camp(sender, subject):
                camp_candidates.append(
                    {'gmail_id': gid, 'sender': sender, 'subject': subject})
    report['emails_in_window'] = len(window)
    report['new_would_ingest'] = len(new_ids)
    report['candidate_camp_emails'] = camp_candidates

    if not execute:
        report['note'] = (
            'DRY-RUN: nothing ingested, nothing detected, claim not consumed. '
            'new_would_ingest is the count of in-window emails with no '
            'processed_emails row yet (what a real run would newly classify). '
            'candidate_camp_emails is the subset that looks camp-related.')
        return report

    # --- EXECUTE: claim once, then scan -> detect ---
    try:
        claimed = db.claim_code_test_send(claim_key(user_id),
                                          report.get('user_id') or user_id)
    except Exception as e:                      # noqa: BLE001
        report['skipped_reason'] = f'claim_failed: {e}'
        return report
    if not claimed:
        report['skipped_reason'] = 'already_done'
        return report

    scan_runner = scan_runner or _default_scan_runner
    detect_runner = detect_runner or _default_detect_runner

    try:
        counts = scan_runner(user_id, hours_back) or {}
        report['events_persisted'] = int(counts.get('events_persisted', 0) or 0)
        report['action_items_persisted'] = int(
            counts.get('action_items_persisted', 0) or 0)
        report['emails_scanned'] = int(counts.get('emails_scanned', 0) or 0)
    except Exception as e:                      # noqa: BLE001
        report['scan_error'] = f'{type(e).__name__}: {e}'

    try:
        report['camps_detected'] = int(detect_runner(user_id) or 0)
    except Exception as e:                      # noqa: BLE001
        report['detect_error'] = f'{type(e).__name__}: {e}'

    report['executed'] = True
    return report
