"""SEND_HOLD_FOR_REVIEW doorbell + timeout-without-review alert.

The hold exists so a human can look, then send. On 2026-08-15 the Saturday
7am wave parked 26 digests and emailed nobody — the waiting room had no
doorbell. This module is that doorbell.

When AI_REVIEW_REPLACES_HOLD is on, the AI is the reviewer of record
and the waiting room is cut: digest_sender never creates a
manual_review_hold, and doorbell emails (first-park, roster,
timeout-unreviewed) do not send. Staggered parks were one "Briefing
held for review" email per account (Anne, Josh, Jen Himmel, 2026-08-16).
This module stays for flag-OFF rollback.

Fail-open: an alert error must never block a park or a timeout send.
Sunset: delete with the manual-review runbook when 2.0 is fleet-wide.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta


def is_manual_review_hold(reason) -> bool:
    return str(reason or '').startswith('manual_review_hold')


def timeout_minutes(reason, t_norm: int = 45, t_first: int = 10) -> int:
    kind = str(reason or '').split('|', 1)[0]
    return t_first if kind.endswith(':first') else t_norm


def env_timeouts():
    try:
        t_norm = int(os.environ.get('SEND_HOLD_TIMEOUT_MINUTES') or 45)
    except (TypeError, ValueError):
        t_norm = 45
    try:
        t_first = int(os.environ.get('SEND_HOLD_FIRST_TIMEOUT_MINUTES') or 10)
    except (TypeError, ValueError):
        t_first = 10
    return t_norm, t_first


def doorbell_enabled() -> bool:
    """Founder emails about parked briefings. Off when the AI is the
    reviewer of record (AI_REVIEW_REPLACES_HOLD). Read at call time.
    Flag OFF = the old doorbell (byte-identical)."""
    v = (os.environ.get('AI_REVIEW_REPLACES_HOLD') or '').strip().lower()
    return v not in ('1', 'true', 'yes', 'on')


def hold_age(created_at, now=None):
    """timedelta or None when created_at will not parse."""
    now = now or datetime.utcnow()
    try:
        created = datetime.fromisoformat(str(created_at)[:19])
    except (TypeError, ValueError):
        return None
    return now - created


def is_past_timeout(row, now=None, t_norm=None, t_first=None) -> bool:
    if t_norm is None or t_first is None:
        t_norm, t_first = env_timeouts()
    age = hold_age(row.get('created_at'), now=now)
    if age is None:
        return False
    return age >= timedelta(minutes=timeout_minutes(
        row.get('reasons'), t_norm=t_norm, t_first=t_first))


def unannounced_fresh_holds(rows, now=None, t_norm=None, t_first=None):
    """Manual-review holds that have not had a doorbell and are still
    inside the review window. Expired unannounced rows skip the
    'waiting' email — they go out on the timeout path instead."""
    out = []
    for row in rows or []:
        if not is_manual_review_hold(row.get('reasons')):
            continue
        if row.get('reminder_sent_at'):
            continue
        if is_past_timeout(row, now=now, t_norm=t_norm, t_first=t_first):
            continue
        out.append(row)
    return out


def first_park_subject(user_email: str) -> str:
    return f"[DailyNest] Briefing held for review: {user_email or 'unknown'}"


def first_park_body(user_email: str, subject: str) -> str:
    subj = (subject or '').strip() or '(no subject)'
    return (
        f"The digest for {user_email} is parked until someone reviews it.\n"
        f"Subject: {subj}\n"
        "\n"
        "This is the doorbell. The hold used to sit silently.\n"
        "If more briefings join this wave, you will get a roster email "
        "within a minute with one-tap RELEASE links.\n"
        "\n"
        "Look, then send. Timeout still sends at 45 minutes (10 for a "
        "first digest) and will say so if nobody looked.\n"
    )


def doorbell_subject(n: int) -> str:
    if n == 1:
        return "[DailyNest] 1 briefing waiting for review"
    return f"[DailyNest] {n} briefings waiting for review"


def doorbell_body(holds, release_url_fn) -> str:
    n = len(holds or [])
    lines = [
        f"{n} DailyNest briefing(s) are waiting for review.",
        "Look at each one, then tap RELEASE to send it.",
        "If nobody looks, they still go out when the 45-minute window ends "
        "(10 minutes for a first digest) — that send will say it was "
        "unreviewed.",
        "",
    ]
    for hold in holds or []:
        email = hold.get('user_email') or 'unknown'
        subj = (hold.get('subject') or '').strip() or '(no subject)'
        hid = hold.get('id')
        uid = hold.get('user_id')
        lines.append(f"- {email}: {subj}")
        preview = (hold.get('text_body') or '').strip().replace('\r\n', '\n')
        if preview:
            one_line = ' '.join(preview.split())
            if len(one_line) > 280:
                one_line = one_line[:277] + '...'
            lines.append(f"  {one_line}")
        try:
            url = release_url_fn(hid, uid) if release_url_fn else ''
        except Exception:
            url = ''
        if url:
            lines.append(f"  RELEASE: {url}")
        lines.append('')
    return '\n'.join(lines).rstrip() + '\n'


def timeout_unreviewed_subject(n: int) -> str:
    # "without a human RELEASE", not "without a human look" — the stamp
    # we hold means announced, not read. Someone may well have looked and
    # chosen not to release. Do not assert what we cannot observe.
    if n == 1:
        return "[DailyNest] 1 briefing sent without a human release"
    return f"[DailyNest] {n} briefings sent without a human release"


def timeout_unreviewed_body(holds) -> str:
    n = len(holds or [])
    lines = [
        f"{n} parked briefing(s) hit the review timeout and went out "
        "without a human release. The snapshot that was parked is what "
        "the customer received.",
        "",
    ]
    for hold in holds or []:
        email = hold.get('user_email') or 'unknown'
        subj = (hold.get('subject') or '').strip() or '(no subject)'
        lines.append(f"- {email}: {subj} (hold {hold.get('id')})")
    return '\n'.join(lines) + '\n'


def notify_first_park(db, user_email: str, subject: str) -> bool:
    """Immediate doorbell on the FIRST unannounced park of a wave.

    Does not stamp reminder_sent_at — the roster email a minute later
    still includes this hold. Returns True if an email was sent.
    Silent when AI_REVIEW_REPLACES_HOLD is on.
    """
    if not doorbell_enabled():
        print(f"[send-hold] first-park ping skipped for {user_email} "
              "(AI is the reviewer — no founder hold email)")
        return False
    try:
        rows = db.list_held_digests(status='held', limit=200) or []
        pending = [
            r for r in rows
            if is_manual_review_hold(r.get('reasons'))
            and not r.get('reminder_sent_at')
        ]
        if len(pending) != 1:
            return False
        import notifications
        notifications.send_alert_email(
            first_park_subject(user_email),
            first_park_body(user_email, subject),
        )
        print(f"[send-hold] first-park ping sent for {user_email}")
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[send-hold] first-park ping failed (non-fatal): {e}")
        return False


def notify_roster(db, base_url: str = 'https://dailynest.io') -> int:
    """Email the founder every unannounced hold still inside the window.

    Stamps reminder_sent_at so each hold is announced once. Returns how
    many were announced. Silent when AI_REVIEW_REPLACES_HOLD is on.
    """
    if not doorbell_enabled():
        print("[send-hold] doorbell roster skipped "
              "(AI is the reviewer — no founder hold email)")
        return 0
    try:
        rows = db.list_held_digests(status='held', limit=200) or []
        pending_ids = [r.get('id') for r in unannounced_fresh_holds(rows)]
        if not pending_ids:
            return 0
        holds = []
        for hid in pending_ids:
            hold = db.get_held_digest(hid)
            if hold and hold.get('status') == 'held':
                holds.append(hold)
        if not holds:
            return 0

        def _release(hid, uid):
            import digest_safety_gate
            return digest_safety_gate.signed_release_url(base_url, hid, uid)

        import notifications
        notifications.send_alert_email(
            doorbell_subject(len(holds)),
            doorbell_body(holds, _release),
        )
        for hold in holds:
            try:
                db.mark_hold_reminder_sent(hold['id'])
            except Exception as e:  # noqa: BLE001
                print(f"[send-hold] reminder stamp failed for "
                      f"hold_id={hold.get('id')} (non-fatal): {e}")
        print(f"[send-hold] doorbell roster sent for {len(holds)} hold(s)")
        return len(holds)
    except Exception as e:  # noqa: BLE001
        print(f"[send-hold] doorbell roster failed (non-fatal): {e}")
        return 0


def notify_timeout_unreviewed(holds) -> None:
    """Founder alert after the timeout path sends without a human release.
    Silent when AI_REVIEW_REPLACES_HOLD is on."""
    if not holds:
        return
    if not doorbell_enabled():
        print(f"[send-hold] unreviewed-timeout alert skipped for "
              f"{len(holds)} hold(s) (AI is the reviewer)")
        return
    try:
        import notifications
        notifications.send_alert_email(
            timeout_unreviewed_subject(len(holds)),
            timeout_unreviewed_body(holds),
        )
        print(f"[send-hold] unreviewed-timeout alert sent for "
              f"{len(holds)} hold(s)")
    except Exception as e:  # noqa: BLE001
        print(f"[send-hold] unreviewed-timeout alert failed "
              f"(non-fatal): {e}")
