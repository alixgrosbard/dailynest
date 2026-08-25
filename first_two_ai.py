"""FIRST_TWO_DIGESTS_AI_REVIEW — a smart checker reads a family's first
two letters and cleans them. Alix is not in the loop.

Founder 2026-08-25: she does not want to hand-read customer mail. She
wants a smart AI. She must not see a parent's calendar or letter body.

When this flag is ON, the EXISTING first-digest look-and-fix
(digest_spotcheck.review_first_digest, model from PRESEND_REVIEW_MODEL)
runs on:

  - a brand-new customer's 1st and 2nd sent letters (digest_history), and
  - the 1st and 2nd Digest 2.0 mornings after a 1.0→2.0 move
    (oneshot_live_at). That is the Erin hole: her first 2.0 was not her
    first letter ever, so the old first-digest checker never ran.

No founder email with the letter. The daily 2.0 scoreboard gets COUNTS
only (cleaned vs waiting on a retry). If the checker is armed and then
fails, the letter does not ship as a junk pile — the send fails and
the next catch-up retries. If it is unarmed (no second-brain key),
the letter ships on today's path, same as the referee self-disarm.
Everyday letters after those two stay on today's path.

Kill switch: unset = ON (founder 2026-08-25: careful check of each
family's first two letters). Set 0 to skip. The look-and-fix client
is the referee (never Grok grading Grok). Read at call time.
Rollback = 0. Sunset: retire once ON two clean weeks with no
first-letter dump cancels, then this is the only first-two path.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

FLAG = 'FIRST_TWO_DIGESTS_AI_REVIEW'
EVENT_KIND = 'first_two_ai'


def enabled() -> bool:
    """Kill switch. Unset = ON. Read at call time so a Render env
    flip needs no redeploy."""
    v = (os.environ.get(FLAG) or '').strip().lower()
    return v not in ('0', 'false', 'no', 'off')


def _ts_key(val):
    """Comparable timestamp string, or None. Fail-open to None."""
    if val is None or val == '':
        return None
    try:
        if hasattr(val, 'strftime'):
            return val.strftime('%Y-%m-%d %H:%M:%S')
        s = str(val).strip().replace('T', ' ')
        if len(s) >= 19:
            return s[:19]
        return s or None
    except Exception:
        return None


def in_scope(db, user_id) -> bool:
    """True when this send is one of the two letters the checker should
    read. Fail-open to False: a DB hiccup must not treat an established
    family as brand-new, and must not block their letter."""
    if not enabled() or not db or not user_id:
        return False
    try:
        history = db.get_user_digest_history(user_id, limit=50) or []
    except Exception as e:  # noqa: BLE001
        print(f"[first-two-ai] history read failed (non-fatal): {e}")
        return False
    if len(history) < 2:
        return True
    try:
        user = db.get_user(user_id) or {}
        live_at = _ts_key(user.get('oneshot_live_at'))
    except Exception as e:  # noqa: BLE001
        print(f"[first-two-ai] user read failed (non-fatal): {e}")
        return False
    if not live_at:
        return False
    n_since = 0
    for row in history:
        sent = _ts_key((row or {}).get('sent_at'))
        if sent and sent >= live_at:
            n_since += 1
    return n_since < 2


def log_event(db, user_id, user_email, detail: str) -> None:
    """Scoreboard breadcrumb. Never includes the letter. Fail-soft."""
    if not db or not detail:
        return
    try:
        db.log_quality_event(
            user_id=user_id, user_email=user_email or '',
            kind=EVENT_KIND, detail=detail)
    except Exception as e:  # noqa: BLE001
        print(f"[first-two-ai] scoreboard log skipped (non-fatal): {e}")


def mark_block_send(sender, db=None, user_id=None, user_email='') -> None:
    """Checker could not run — do not ship the unreviewed pile."""
    try:
        sender._first_two_ai_block_send = True
    except Exception:
        pass
    log_event(db, user_id, user_email, 'call_failed')
    print(f"[first-two-ai] checker could not run for "
          f"{user_email or user_id} — send blocked, will retry")


def scoreboard_lines(db, now=None) -> str:
    """Counts-only lines for the daily 2.0 scoreboard. No parent emails,
    no letter subjects, no HTML. Empty string when nothing happened."""
    if not db:
        return ''
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    today = now.strftime('%Y-%m-%d')
    yesterday = (now - timedelta(days=1)).strftime('%Y-%m-%d')
    try:
        rows = db.get_quality_events_for_days(
            [today, yesterday], [EVENT_KIND]) or []
    except Exception as e:  # noqa: BLE001
        print(f"[first-two-ai] scoreboard read failed (non-fatal): {e}")
        return ''
    cleaned = 0
    waiting = 0
    for row in rows:
        detail = (row or {}).get('detail') or ''
        if detail == 'reviewed':
            cleaned += 1
        elif detail == 'call_failed':
            waiting += 1
    if cleaned == 0 and waiting == 0:
        return ''
    bits = []
    if cleaned:
        bits.append(
            f"{cleaned} letter{'s' if cleaned != 1 else ''} cleaned")
    if waiting:
        bits.append(
            f"{waiting} waiting on a retry (the checker could not run)")
    return 'First-two AI: ' + ', '.join(bits) + '.'
