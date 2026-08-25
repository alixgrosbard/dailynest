"""FIRST_TWO_DIGESTS_HAND_REVIEW — a NEW customer's first two digests wait
for a human read before sending (founder, 2026-08-25: "I definitely want
every customer's first 2 Digests hand read. I thought that was coded in.").

This is the ONE narrow carve-back from the 2026-08-16 directive that cut
holds from the process (AI_REVIEW_REPLACES_HOLD / the 2.0 live-path skip).
Everyday letters for established customers stay hold-free, and the AI
checker still runs on every send exactly as today. When this flag is ON
and a send would be a user's 1st or 2nd EVER (counted per customer from
digest_history, i.e. sent digests only — a held-then-released digest
writes its history row, so it counts), the fully rendered letter parks in
the EXISTING held_digests machinery (reason 'first_digest_hand_review')
and the founder gets an immediate doorbell: who it is, 1-of-2 or 2-of-2,
a signed preview link, and the one-click signed SEND link. If nobody acts
within FIRST_REVIEW_HOLD_MAX_HOURS (default 4), the release sweep sends
the exact parked snapshot AS-IS and says so in the log and in a founder
email — a new family is never silently letterless.

Deliberately NOT silenced by AI_REVIEW_REPLACES_HOLD: that flag cut the
everyone-every-day waiting room; this is the founder asking for exactly
two human reads per customer, so its doorbell and auto-release alert ring
regardless of the AI-reviewer flag.

Fail-open everywhere: any error in this module falls through to the
normal send (an error must never park an established customer's letter,
and a doorbell failure must never block a park or a release).
Read at call time; OFF = byte-identical.
Sunset: permanent founder-choice switch — it retires only if Alix says
she no longer wants first letters hand-read, never on a clean-weeks timer.
"""

from __future__ import annotations

import os

FLAG = 'FIRST_TWO_DIGESTS_HAND_REVIEW'
REASON_PREFIX = 'first_digest_hand_review'
DEFAULT_MAX_HOLD_HOURS = 4.0


def enabled() -> bool:
    """Read at call time so a Render env flip needs no redeploy."""
    v = (os.environ.get(FLAG) or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def max_hold_hours() -> float:
    """FIRST_REVIEW_HOLD_MAX_HOURS (default 4): the auto-release safety
    valve so a new family is never silently letterless."""
    raw = os.environ.get('FIRST_REVIEW_HOLD_MAX_HOURS')
    try:
        hours = float(raw) if raw not in (None, '') else DEFAULT_MAX_HOLD_HOURS
    except (TypeError, ValueError):
        hours = DEFAULT_MAX_HOLD_HOURS
    return hours if hours > 0 else DEFAULT_MAX_HOLD_HOURS


def is_first_review_hold(reason) -> bool:
    return str(reason or '').startswith(REASON_PREFIX)


def hold_reason(ordinal: int, meta_json: str = '') -> str:
    """Reason kind carries the ordinal; meta rides after '|' in the SAME
    shape as manual_review_hold, so _write_history_for_released_hold can
    write the digest_history row a normal send writes (which is also what
    makes a released digest 1 count toward the two)."""
    kind = f'{REASON_PREFIX}:{int(ordinal)}of2'
    return kind + ('|' + meta_json if meta_json else '')


def ordinal_from_reason(reason) -> int:
    kind = str(reason or '').split('|', 1)[0]
    if kind.endswith(':2of2'):
        return 2
    return 1


def sent_digest_ordinal(db, user_id):
    """1 or 2 when this send would be the user's 1st or 2nd EVER sent
    digest; None otherwise. Counted per customer from digest_history
    (written on send, including held-then-released sends). Fail-open to
    None: a DB hiccup must send the letter, never park it — the same
    reason _is_first_ever_digest fails closed."""
    try:
        if not (db and user_id):
            return None
        n = len(db.get_user_digest_history(user_id, limit=2) or [])
    except Exception as e:  # noqa: BLE001
        print(f"[first-review] history count failed (non-fatal): {e}")
        return None
    return n + 1 if n < 2 else None


def is_past_timeout(row, now=None, hours=None) -> bool:
    """True when a first_digest_hand_review hold is past the auto-release
    window. Unparseable created_at answers False (the row stays parked
    rather than double-sending on bad data; the founder's release links
    still work)."""
    import send_hold_review as shr
    age = shr.hold_age((row or {}).get('created_at'), now=now)
    if age is None:
        return False
    h = max_hold_hours() if hours is None else hours
    return age.total_seconds() >= h * 3600


# ---- doorbell copy -----------------------------------------------------------

def park_subject(user_email: str, ordinal: int) -> str:
    return (f"[DailyNest] Hand review: digest {int(ordinal)} of 2 for "
            f"{user_email or 'unknown'} is waiting")


def park_body(user_email: str, ordinal: int, subject: str,
              preview_url: str, release_url: str, hours: float) -> str:
    subj = (subject or '').strip() or '(no subject)'
    lines = [
        f"{user_email or 'unknown'} is a new customer. This is digest "
        f"{int(ordinal)} of 2, parked for your read before it sends.",
        f"Subject: {subj}",
        "",
    ]
    if preview_url:
        lines.append(f"READ IT: {preview_url}")
    if release_url:
        lines.append(f"SEND IT: {release_url}")
    lines += [
        "",
        f"If you do nothing, it sends itself as-is in {hours:g} hours "
        "so the family is never left without their letter — and you'll "
        "get an email saying it went out unreviewed.",
    ]
    return '\n'.join(lines) + '\n'


def auto_release_subject(n: int) -> str:
    if n == 1:
        return ("[DailyNest] 1 first-customer digest auto-released "
                "without a human read")
    return (f"[DailyNest] {n} first-customer digests auto-released "
            "without a human read")


def auto_release_body(holds, hours: float) -> str:
    n = len(holds or [])
    lines = [
        f"{n} parked first-customer digest(s) hit the {hours:g}-hour "
        "hand-review window with nobody acting and were AUTO-RELEASED "
        "as-is. The snapshot that was parked is what the customer "
        "received.",
        "",
    ]
    for hold in holds or []:
        email = hold.get('user_email') or 'unknown'
        subj = (hold.get('subject') or '').strip() or '(no subject)'
        ordinal = ordinal_from_reason(hold.get('reasons'))
        lines.append(f"- {email}: digest {ordinal} of 2 — {subj} "
                     f"(hold {hold.get('id')})")
    return '\n'.join(lines) + '\n'


# ---- doorbell senders --------------------------------------------------------

def notify_park(user_email: str, ordinal: int, subject: str,
                hold_id, user_id, base_url: str) -> bool:
    """Immediate founder doorbell for a first-two park: preview + one-click
    signed send link. One email per park (there is at most a handful of
    brand-new customers a day; roster batching would only slow her down).
    NOT gated on send_hold_review.doorbell_enabled — this carve-back rings
    even while AI_REVIEW_REPLACES_HOLD is on. Fail-open, returns True when
    an email was sent."""
    try:
        import digest_safety_gate
        preview_url = digest_safety_gate.signed_preview_url(
            base_url or 'https://dailynest.io', hold_id, user_id)
        release_url = digest_safety_gate.signed_release_url(
            base_url or 'https://dailynest.io', hold_id, user_id)
        import notifications
        notifications.send_alert_email(
            park_subject(user_email, ordinal),
            park_body(user_email, ordinal, subject,
                      preview_url, release_url, max_hold_hours()),
        )
        print(f"[first-review] doorbell sent for {user_email} "
              f"(digest {ordinal} of 2, hold_id={hold_id})")
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[first-review] doorbell failed (non-fatal): {e}")
        return False


def notify_auto_release(holds) -> None:
    """Founder alert after the sweep auto-released first-two holds nobody
    acted on. NOT gated on doorbell_enabled (see notify_park)."""
    if not holds:
        return
    try:
        import notifications
        notifications.send_alert_email(
            auto_release_subject(len(holds)),
            auto_release_body(holds, max_hold_hours()),
        )
        print(f"[first-review] auto-release alert sent for "
              f"{len(holds)} hold(s)")
    except Exception as e:  # noqa: BLE001
        print(f"[first-review] auto-release alert failed (non-fatal): {e}")
