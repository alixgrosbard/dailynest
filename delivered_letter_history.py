"""Read the exact HTML of previously sent DailyNest letters."""

import os
from datetime import datetime, timedelta


RESEND_API_URL = 'https://api.resend.com/emails'
RESEND_FETCH_ATTEMPTS = 2
RESEND_FETCH_TIMEOUT_S = 15


def shift_days(date_str, days):
    """Return a YYYY-MM-DD date shifted by ``days``."""
    day = datetime.strptime(str(date_str)[:10], '%Y-%m-%d').date()
    return (day + timedelta(days=days)).strftime('%Y-%m-%d')


def digest_rows_in_window(db, user_id, start_date, end_date):
    """Return sent letters for one user in ``[start_date, end_date)``."""
    with db._connection() as conn:
        rows = conn.execute(
            "SELECT id, sent_at, resend_message_id, digest_content, subject "
            "FROM digest_history "
            "WHERE user_id = ? AND sent_at >= ? AND sent_at < ? "
            "ORDER BY sent_at",
            (user_id, start_date, end_date),
        ).fetchall()
    return [
        {
            'id': row[0],
            'sent_at': row[1],
            'resend_message_id': row[2],
            'digest_content': row[3],
            'subject': row[4],
        }
        for row in rows
    ]


def _default_resend_fetch(message_id):
    import requests

    api_key = os.environ.get('RESEND_API_KEY')
    if not api_key:
        return None
    try:
        response = requests.get(
            f'{RESEND_API_URL}/{message_id}',
            headers={'Authorization': f'Bearer {api_key}'},
            timeout=RESEND_FETCH_TIMEOUT_S,
        )
        if response.status_code != 200:
            return None
        return (response.json() or {}).get('html') or None
    except Exception:
        return None


def fetch_delivered_html(resend_message_id, stored_content_fallback,
                         fetch_resend_fn=None):
    """Return ``(html, source)`` using Resend, then the send-time copy."""
    fetch = fetch_resend_fn or _default_resend_fetch
    if resend_message_id:
        for _ in range(RESEND_FETCH_ATTEMPTS):
            try:
                html = fetch(resend_message_id)
            except Exception:
                html = None
            if html and str(html).strip():
                return str(html), 'resend'
    if stored_content_fallback and str(stored_content_fallback).strip():
        return str(stored_content_fallback), 'stored_fallback'
    return '', 'missing'
