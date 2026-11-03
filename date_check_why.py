"""Why does a saved row carry the date it does? Read its original email.

Founder 2026-10-05, about Nora Murphy's South High meeting (the date check
moved it from Oct 6 to Sept 30): only the live site holds a family's Gmail
key, so no coding session can open the email to settle which day is right.
This reads the row's ORIGINAL email by exact id, through the same adapter the
date check uses, and returns every sentence that carries a date, marked when
it names the row, plus what the date check would say about the row today.

Read-only: no write, no model call, no customer email. At most `limit` rows
and one Gmail fetch each. Served by /admin/date-check/why.
"""
import date_proof
from date_proof import _Reading, _day_of, judge

MAX_SENTENCE_CHARS = 300
MAX_SENTENCES = 40


def find_rows(db, user_id, title, limit=5):
    """Stored events and to-dos for this family whose words contain `title`."""
    like = f'%{title}%'
    out = []
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT event_id, title, start_time, source_email_id, source_subject, "
            "hidden_at, dismissed_at FROM pending_events "
            "WHERE user_id = ? AND title LIKE ? ORDER BY created_at DESC LIMIT ?",
            (user_id, like, limit))
        for r in cur.fetchall():
            out.append({'kind': 'event', 'id': r[0], 'title': r[1], 'date': r[2],
                        'source_email_id': r[3], 'source_subject': r[4],
                        'hidden': bool(r[5]), 'dismissed': bool(r[6])})
        cur.execute(
            "SELECT item_id, task, deadline, source_email_id, source_subject, "
            "hidden_at, dismissed_at FROM action_items "
            "WHERE user_id = ? AND task LIKE ? ORDER BY created_at DESC LIMIT ?",
            (user_id, like, limit))
        for r in cur.fetchall():
            out.append({'kind': 'action', 'id': r[0], 'task': r[1], 'deadline': r[2],
                        'source_email_id': r[3], 'source_subject': r[4],
                        'hidden': bool(r[5]), 'dismissed': bool(r[6])})
    return out[:limit]


def _dated_sentences(reading, tokens, source):
    out = []
    for item in reading.per_sentence:
        s, hits, extra, soft = item[:4]
        days = sorted({h[0] for h in hits} | set(extra))
        if not days:
            continue
        words = set(date_proof._words(s))
        out.append({
            'text': s[:MAX_SENTENCE_CHARS],
            'days': [d.isoformat() for d in days],
            'names_this_row': bool(tokens and tokens & words),
            'soft': bool(soft),
            'from': source,
        })
        if len(out) >= MAX_SENTENCES:
            break
    return out


def _html_reading(email):
    """The email's HTML part read as text. Order confirmations often keep
    their real schedule (lesson dates, game times) in an HTML table the
    plain-text part leaves out, so the plain part alone can miss it."""
    raw = str(email.get('raw_html') or '')
    if not raw.strip():
        return None
    try:
        from link_fetcher import _html_to_text
        text = _html_to_text(raw)
    except Exception:  # noqa: BLE001
        return None
    if not text.strip():
        return None
    return _Reading(dict(email, body=text, snippet=''))


def explain_row(row, email):
    """The dated sentences in `email` and the date check's verdict for `row`."""
    kind = row['kind']
    title = date_proof._title(row, kind)
    reading = _Reading(email)
    tokens = set(date_proof.distinctive_tokens(title))
    sentences = _dated_sentences(reading, tokens, 'text')
    html = _html_reading(email)
    if html is not None:
        seen = {x['text'] for x in sentences}
        for x in _dated_sentences(html, tokens, 'html'):
            if x['text'] not in seen and len(sentences) < 2 * MAX_SENTENCES:
                sentences.append(x)
    verdicts = {}
    for label, fetched in (('as_original', True), ('as_in_todays_mail', False)):
        try:
            v, target, reason = judge(dict(row), kind, reading, None,
                                      fetched=fetched)
            verdicts[label] = {'verdict': v,
                               'to': target.isoformat() if target else None,
                               'reason': reason}
        except Exception as exc:  # noqa: BLE001
            verdicts[label] = {'error': str(exc)[:200]}
    stored = _day_of(row.get(date_proof._date_key(kind)))
    return {
        'email_subject': str(email.get('subject') or '')[:200],
        'email_sent_day': reading.anchor.isoformat() if reading.anchor else None,
        'stored_day': stored.isoformat() if stored else None,
        'dated_sentences': sentences,
        'date_check': verdicts,
    }


def explain(db, user_id, title, fetch=None, limit=5):
    """One entry per matching row: the row, and what its email says."""
    if fetch is None:
        from amendment_source_context import fetch_original_source as fetch
    out = []
    for row in find_rows(db, user_id, title, limit=limit):
        entry = {k: v for k, v in row.items()}
        gid = str(row.get('source_email_id') or '').strip()
        if not gid:
            entry['email'] = 'no source email on this row'
        elif gid.startswith(('sms-', 'fwd-', 'upload-')):
            entry['email'] = 'came from a text, forward or upload; not a Gmail message'
        else:
            try:
                email = fetch(user_id, gid)
            except Exception as exc:  # noqa: BLE001
                email = None
                entry['fetch_error'] = str(exc)[:200]
            if not isinstance(email, dict):
                entry['email'] = 'could not open the original email'
            else:
                entry.update(explain_row(row, email))
        out.append(entry)
    return out
