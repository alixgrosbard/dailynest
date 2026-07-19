"""Per-inbox health disclosure (Amendment C2).

In a paired household, when one member's Gmail credentials are dead or their
scan raises, main.py:_collect_household_raw_emails skips that inbox and the
household digest still ships looking complete. That is a silent coverage hole:
the family reads an all-clear digest while half the mail went unscanned.

This module builds the disclosure line the digest shows near the top ("We
couldn't check Jordan's inbox (last checked Tuesday). Reconnect it from the
dashboard.") and owns the default-OFF kill switch. Dark until
INBOX_HEALTH_DISCLOSURE_ENABLED is set in Render; read at call time so a flip
takes effect on the next digest run with no redeploy. Same idiom as
referral_codes.referral_flow_enabled.
"""

import os
from datetime import datetime, timedelta, timezone


def inbox_health_disclosure_enabled() -> bool:
    """Kill switch for the per-inbox health disclosure. Dark by default —
    flip INBOX_HEALTH_DISCLOSURE_ENABLED=1 in Render to turn it on. When
    unset/false, the household scan/skip path behaves byte-identically to
    before: a skipped member's inbox is undisclosed."""
    v = (os.environ.get('INBOX_HEALTH_DISCLOSURE_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def first_name_for(display_name: str, email: str) -> str:
    """Best-effort first name for the disclosure copy. Uses the first token of
    the display name; falls back to the email local-part. Returns '' only when
    both are empty (caller renders a generic phrase then)."""
    dn = (display_name or '').strip()
    if dn:
        return dn.split()[0]
    local = (email or '').split('@')[0].strip()
    return local


def _humanize_last_checked(last_success_at) -> str:
    """Turn a stored ISO/CURRENT_TIMESTAMP string into a calm relative phrase
    ('Tuesday', 'last week') for the copy. Returns '' when the input is missing
    or unparseable so the caller renders the dateless variant. Never raises."""
    if not last_success_at:
        return ''
    raw = str(last_success_at).strip()
    if not raw:
        return ''
    dt = None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M',
                '%Y-%m-%dT%H:%M', '%Y-%m-%d'):
        try:
            dt = datetime.strptime(raw[:len(fmt) + 2].split('.')[0], fmt)
            break
        except (ValueError, TypeError):
            continue
    if dt is None:
        return ''
    try:
        # SQLite CURRENT_TIMESTAMP is UTC; compare against a naive-UTC now.
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        delta = now - dt
    except Exception:
        return ''
    if delta < timedelta(0):
        return ''
    days = delta.days
    if days <= 0:
        return 'earlier today'
    if days == 1:
        return 'yesterday'
    if days < 7:
        # Within the past week — name the weekday, the way a friend would.
        return dt.strftime('%A')
    if days < 14:
        return 'last week'
    return dt.strftime('%B %-d')


def build_disclosure_line(failure: dict) -> str:
    """Compose one calm sentence for a single unscanned member inbox.

    failure: {'first_name': str, 'last_success_at': str|None}

    Brand voice: calm, no em-dashes, no exclamation points. When we have a
    last-checked date we name it; otherwise we use the dateless variant.
    """
    first = (failure.get('first_name') or '').strip()
    who = f"{first}'s inbox" if first else "one of the inboxes"
    when = _humanize_last_checked(failure.get('last_success_at'))
    if when:
        return (f"We couldn't check {who} (last checked {when}). "
                f"Reconnect it from the dashboard.")
    return (f"We couldn't check {who} this time. "
            f"Reconnect it from the dashboard.")


def build_disclosure_html(failures) -> str:
    """Render the disclosure block (one line per unscanned inbox) as the
    top-of-digest HTML snippet, or '' when there is nothing to disclose or the
    flag is OFF. Fail-open: any error returns '' so the digest still ships.

    Kept self-contained (no DigestSender dependency) so it is unit-testable
    without the render stack and so the digest_sender edit stays one call.
    """
    try:
        if not inbox_health_disclosure_enabled():
            return ''
        rows = [f for f in (failures or []) if isinstance(f, dict)]
        if not rows:
            return ''
        lines = [build_disclosure_line(f) for f in rows]
        lines = [l for l in lines if l]
        if not lines:
            return ''
        body = '<br>'.join(
            l.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
            for l in lines
        )
        return (
            '<div style="background:#FDECEA;border:1px solid #F4C7C2;'
            'border-radius:12px;padding:14px 16px;margin:0 0 18px 0;'
            'font-family:Nunito,sans-serif;font-size:14px;line-height:1.5;'
            'color:#8A3B34;">'
            f'{body}'
            '</div>'
        )
    except Exception:
        return ''
