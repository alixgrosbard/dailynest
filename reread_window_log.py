"""Measure how much of each morning's mail window the last letter already read.

Every letter build re-reads a window of the family's mail (the last two
days, capped at MAX_EMAILS). Much of it was already read for yesterday's
letter. Before anyone changes the writer to read only mail since the last
letter, this logs one line per build with how many emails are in the window
and how many of them are newer than the previous letter, so the saving can
be measured on real builds first. It also logs the characters of email text
in the window and in the newer mail, because the writer's cost follows text
length, not the number of emails.

It logs counts only. It never changes what the writer reads or what is sent,
it is fail-open (any error prints one short skip line and the build goes on),
and it has no flag and no environment variable.

SUNSET: delete this module, its one call in oneshot_digest.run_oneshot_digest
and tests/test_reread_window_log.py once the shorter-window decision is made.
"""
from __future__ import annotations

from datetime import datetime, timezone

TAG = '[reread-window]'


def previous_letter_time(db, user_id):
    """When the family's newest recorded letter went out, as an aware UTC
    datetime, or None when there is none or it cannot be read.

    The database stores no separate build time for a letter, so the time the
    previous letter was recorded as sent stands in for its build time. For an
    ordinary letter that is minutes after the build. A new family's first two
    letters are written a few hours early and held, so for those the stand-in
    is hours late and the count that follows is slightly low.
    """
    import since_yesterday
    rows = db.get_user_digest_history(user_id, limit=1)
    if not rows:
        return None
    return since_yesterday.parse_sent_at((rows[0] or {}).get('sent_at'))


def email_received_time(email):
    """When the email arrived, as an aware UTC datetime, or None.

    Gmail's own receipt clock (`received_at`: internalDate in milliseconds,
    seconds, or ISO text) first, else the `date` header, else
    `internal_date`, in the same order todo_currency reads them. Never
    raises.
    """
    try:
        raw = (email or {}).get('received_at')
        got = _parse_receipt(raw)
        if got is not None:
            return got
        header = (email or {}).get('date')
        if header:
            try:
                from email.utils import parsedate_to_datetime
                parsed = parsedate_to_datetime(str(header))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return parsed.astimezone(timezone.utc)
            except Exception:
                pass
        return _parse_receipt((email or {}).get('internal_date'))
    except Exception:
        pass
    return None


def _parse_receipt(raw):
    if raw is None or isinstance(raw, bool):
        return None
    try:
        text = str(raw).strip()
        if not text:
            return None
        if text.isdigit():
            value = int(text)
            if value > 10 ** 11:
                value = value / 1000.0
            return datetime.fromtimestamp(value, tz=timezone.utc)
        import since_yesterday
        return since_yesterday.parse_sent_at(text)
    except Exception:
        return None


def email_chars(email):
    """Characters this email adds to the writer's prompt, measured the same
    way the writer measures its window (trimmed body plus subject, sender
    and a fixed per-email overhead). Only the number is used; nothing from
    the email is logged. Never raises: 0 when it cannot be measured."""
    try:
        import oneshot_digest
        return int(oneshot_digest._writer_email_chars(email))
    except Exception:
        try:
            if not isinstance(email, dict):
                return 0
            return (len(str(email.get('body') or ''))
                    + len(str(email.get('subject') or ''))
                    + len(str(email.get('sender') or '')) + 120)
        except Exception:
            return 0


def count_window(emails, since):
    """Pure counts: total, how many arrived strictly after `since` (None when
    there is no `since`), how many have no readable time, the characters of
    email text in the whole window, and the characters in the mail that is
    newer than `since` (None when there is no `since`). An email with no
    readable time is never counted as newer."""
    items = list(emails or [])
    newer = 0
    unknown = 0
    total_chars = 0
    newer_chars = 0
    for email in items:
        chars = email_chars(email)
        total_chars += chars
        got = email_received_time(email)
        if got is None:
            unknown += 1
        elif since is not None and got > since:
            newer += 1
            newer_chars += chars
    return {'total': len(items),
            'newer': None if since is None else newer,
            'unknown_time': unknown,
            'total_chars': total_chars,
            'newer_chars': None if since is None else newer_chars}


def format_line(counts, *, caller, live, window_days, cap, since, now=None):
    """The one log line: fixed words and numbers only."""
    newer = counts.get('newer')
    newer_chars = counts.get('newer_chars')
    if since is None:
        found, hours = 'none', 'na'
    else:
        now = now or datetime.now(timezone.utc)
        found = 'found'
        hours = f'{max(0.0, (now - since).total_seconds() / 3600.0):.1f}'
    return (
        f'{TAG} caller={caller} live={1 if live else 0} '
        f'window_days={window_days} cap={cap} total={counts["total"]} '
        f'newer_than_last_letter={"na" if newer is None else newer} '
        f'unknown_time={counts["unknown_time"]} '
        f'total_chars={counts.get("total_chars", 0)} '
        f'newer_chars={"na" if newer_chars is None else newer_chars} '
        f'last_letter={found} hours_since_last_letter={hours}')


def log_window(db, user_id, emails, *, caller, live, window_days, cap,
               now=None):
    """Count and print the one line. Returns the counts, or None on any
    error. Never raises."""
    try:
        since = previous_letter_time(db, user_id)
        counts = count_window(emails, since)
        print(format_line(counts, caller=caller, live=live,
                          window_days=window_days, cap=cap, since=since,
                          now=now), flush=True)
        return counts
    except Exception as exc:
        try:
            print(f'{TAG} skipped (non-fatal): {type(exc).__name__}',
                  flush=True)
        except Exception:
            pass
        return None
