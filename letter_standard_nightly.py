"""Every night: grade yesterday's DELIVERED letters against the standard.

Founder, 2026-09-27: "Run the same check nightly on delivered Resend HTML
so I get one number per day for the fleet and a list of the worst
letters, not a pile of alerts."

What it does, once per Eastern day, inside the 02:00-08:00 UTC quiet
window:

1. Every `digest_history` row sent during yesterday (Eastern), one per
   send, not one per co-parent copy.
2. The HTML Gmail actually received, from Resend by the stored receipt
   id. Only when Resend cannot answer does it fall back to the send-time
   copy (snapshot comment stripped), and the result says so.
3. `letter_standard.grade` with the family's real roster and the send's
   own local hour (an evening letter is judged as one).
4. One `digest_quality_events` row per letter (kind `letter_standard`),
   so the number is durable and the business report reads it without
   re-fetching anything.

The number is `passing / graded`, beside the average score, the rules
broken most often, and the five worst letters. It goes into the existing
morning business report as one line; there is no new email.

Read-only for customers: it never sends mail, never changes a row, never
builds a letter. Kill switch `LETTER_STANDARD_NIGHTLY` (unset = ON).
SUNSET: permanent. This IS the product's quality number.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import letter_standard

ET = ZoneInfo('America/New_York')
EVENT_KIND = 'letter_standard'
WORST_N = 5


def enabled() -> bool:
    v = (os.environ.get('LETTER_STANDARD_NIGHTLY') or '').strip().lower()
    return v not in ('0', 'false', 'no', 'off')


def day_bounds_utc(report_day):
    """[start, end) in UTC for one Eastern calendar day."""
    start = datetime.combine(report_day, time.min, tzinfo=ET)
    end = start + timedelta(days=1)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def _parse_ts(value):
    if isinstance(value, datetime):
        dt = value
    else:
        text = str(value or '').strip().replace('Z', '+00:00')
        if not text:
            return None
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            try:
                dt = datetime.strptime(text[:19], '%Y-%m-%d %H:%M:%S')
            except ValueError:
                return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def local_hour(sent_at, tz_name):
    dt = _parse_ts(sent_at)
    if dt is None:
        return None
    try:
        local = dt.astimezone(ZoneInfo(tz_name or 'America/New_York'))
    except Exception:  # noqa: BLE001
        local = dt.astimezone(ET)
    return local.hour + local.minute / 60.0


def sent_rows(db, start_utc, end_utc):
    """Every letter sent in the window, with the family's email and clock."""
    fmt = '%Y-%m-%d %H:%M:%S'
    with db._connection() as conn:
        rows = conn.execute(
            "SELECT h.id, h.user_id, h.sent_at, h.resend_message_id, "
            "h.digest_content, h.subject, u.email, u.timezone, u.digest_time "
            "FROM digest_history h LEFT JOIN users u ON u.id = h.user_id "
            "WHERE h.sent_at >= ? AND h.sent_at < ? ORDER BY h.sent_at",
            (start_utc.strftime(fmt), end_utc.strftime(fmt)),
        ).fetchall()
    keys = ('id', 'user_id', 'sent_at', 'resend_message_id',
            'digest_content', 'subject', 'email', 'timezone', 'digest_time')
    return [dict(zip(keys, tuple(r))) for r in rows]


def _default_fetch(message_id):
    """(html, subject) from Resend, or (None, None)."""
    import requests
    api_key = os.environ.get('RESEND_API_KEY')
    if not api_key or not message_id:
        return None, None
    for _ in range(2):
        try:
            resp = requests.get(
                'https://api.resend.com/emails/%s' % message_id,
                headers={'Authorization': 'Bearer %s' % api_key}, timeout=15)
            if resp.status_code == 200:
                body = resp.json() or {}
                return body.get('html') or None, body.get('subject') or None
        except Exception:  # noqa: BLE001
            continue
    return None, None


def grade_row(db, row, fetch=None, sources=None):
    """Grade one delivered letter. Never raises."""
    fetch = fetch or _default_fetch
    html, subject = fetch(row.get('resend_message_id'))
    source = 'resend'
    if not html:
        stored = row.get('digest_content') or ''
        try:
            import letter_fit
            stored = letter_fit.mailed_html(stored)
        except Exception:  # noqa: BLE001
            pass
        html, source = stored, ('stored_fallback' if stored else 'missing')
    subject = subject or row.get('subject') or ''
    roster = []
    try:
        roster = db.get_user_children(row.get('user_id')) or []
    except Exception:  # noqa: BLE001
        roster = []
    result = letter_standard.grade(
        html or '', subject, roster, sent_at=_parse_ts(row.get('sent_at')),
        local_hour=local_hour(row.get('sent_at'), row.get('timezone')),
        slots=letter_standard.parse_slots(row.get('digest_time')))
    return {
        'digest_history_id': row.get('id'),
        'user_id': row.get('user_id'),
        'email': row.get('email') or '',
        'sent_at': str(row.get('sent_at') or ''),
        'subject': subject,
        'html_source': source,
        'score': result['score'],
        'passes': result['passes'],
        'hard': result['hard'],
        'soft': result['soft'],
        'rows': result['rows'],
        'findings': [{'rule': f['rule'], 'hard': f['hard'],
                      'detail': f['detail']} for f in result['findings']],
        'standard_version': result['standard_version'],
        # Four newer rules, REPORT-ONLY: never in the score or `passes`.
        'report_only': _report_only(html or '', roster, row,
                                    db=db, sources=sources),
    }


def _capture_for(row):
    """The grader capture of the build that shipped this letter: the
    newest capture built before the send and no more than 30 hours
    earlier. None when the family is not captured or none matches."""
    sent = _parse_ts(row.get('sent_at'))
    uid = row.get('user_id')
    if sent is None or not uid:
        return None
    try:
        import grader_capture
        for entry in grader_capture.list_captures(uid, limit=60):
            built = _parse_ts(entry.get('built_at'))
            if built is None or built > sent:
                continue
            if (sent - built) > timedelta(hours=30):
                return None
            text = grader_capture.read_capture(uid, entry.get('file'))
            return json.loads(text) if text else None
    except Exception:  # noqa: BLE001
        return None
    return None


def _handled_titles(db, user_id):
    """Titles of to-dos and events this family tapped Done or Hide on in
    the last 60 days, so a missed-asks check does not count them."""
    out = []
    since = (datetime.now(timezone.utc) - timedelta(days=60)).strftime(
        '%Y-%m-%d %H:%M:%S')
    queries = (
        "SELECT task FROM action_items WHERE user_id = ? AND "
        "(done = 1 OR dismissed_at IS NOT NULL) AND created_at >= ?",
        "SELECT title FROM pending_events WHERE user_id = ? AND "
        "dismissed_at IS NOT NULL AND created_at >= ?",
    )
    for q in queries:
        try:
            with db._connection() as conn:
                out += [r[0] for r in conn.execute(q, (user_id, since)).fetchall()
                        if r and r[0]]
        except Exception:  # noqa: BLE001
            continue
    return out


def _report_only(html, roster, row, db=None, sources=None):
    """The four report-only rules for one letter. Never raises."""
    try:
        import letter_standard_report as lsr
        if sources is None:
            sources = _capture_for(row)
            if sources is not None and db is not None:
                sources['handled'] = _handled_titles(db, row.get('user_id'))
        return lsr.grade(html, roster=roster,
                         sent_at=_parse_ts(row.get('sent_at')),
                         sources=sources)
    except Exception as e:  # noqa: BLE001
        return {'error': 'report-only rules did not run: %s' % e}


def already_graded(db, report_day):
    """digest_history ids graded for this day under this standard."""
    done = set()
    try:
        with db._connection() as conn:
            rows = conn.execute(
                "SELECT detail FROM digest_quality_events WHERE kind = ? "
                "AND detail LIKE ?",
                (EVENT_KIND, '%%"report_day": "%s"%%' % report_day.isoformat()),
            ).fetchall()
        for (detail,) in rows:
            try:
                rec = json.loads(detail)
            except Exception:  # noqa: BLE001
                continue
            if rec.get('standard_version') == letter_standard.STANDARD_VERSION:
                done.add(rec.get('digest_history_id'))
    except Exception:  # noqa: BLE001
        pass
    return done


def run(db, report_day=None, fetch=None, now=None, persist=True):
    """Grade one Eastern day. Returns the summary."""
    now = now or datetime.now(timezone.utc)
    if report_day is None:
        report_day = now.astimezone(ET).date() - timedelta(days=1)
    start, end = day_bounds_utc(report_day)
    rows = sent_rows(db, start, end)
    done = already_graded(db, report_day) if persist else set()
    for row in rows:
        if row.get('id') in done:
            continue
        rec = grade_row(db, row, fetch=fetch)
        rec['report_day'] = report_day.isoformat()
        if persist:
            db.log_quality_event(
                user_id=rec['user_id'], kind=EVENT_KIND,
                detail=json.dumps(rec, default=str),
                severity=('pass' if rec['passes'] else 'fail'),
                user_email=rec['email'])
    return summary_for_day(db, report_day)


def records_for_day(db, report_day):
    out = {}
    try:
        with db._connection() as conn:
            rows = conn.execute(
                "SELECT detail FROM digest_quality_events WHERE kind = ? "
                "AND detail LIKE ? ORDER BY id",
                (EVENT_KIND, '%%"report_day": "%s"%%' % report_day.isoformat()),
            ).fetchall()
    except Exception:  # noqa: BLE001
        return []
    for (detail,) in rows:
        try:
            rec = json.loads(detail)
        except Exception:  # noqa: BLE001
            continue
        if rec.get('standard_version') != letter_standard.STANDARD_VERSION:
            continue
        out[rec.get('digest_history_id')] = rec   # latest wins
    return list(out.values())


def summarize(records):
    """The one number, and what is behind it."""
    graded = [r for r in records if r.get('html_source') != 'missing']
    n = len(graded)
    passing = sum(1 for r in graded if r.get('passes'))
    rule_counts = {}
    for r in graded:
        for rule in {f['rule'] for f in r.get('findings') or [] if f.get('hard')}:
            rule_counts[rule] = rule_counts.get(rule, 0) + 1
    worst = sorted(graded, key=lambda r: (r.get('score', 0), -r.get('hard', 0)))
    return {
        'graded': n,
        'passing': passing,
        'pass_rate': (passing / n) if n else None,
        'average_score': (sum(r.get('score', 0) for r in graded) / n) if n else None,
        'from_stored_copy': sum(1 for r in graded
                                if r.get('html_source') == 'stored_fallback'),
        'missing': len(records) - n,
        'top_rules': sorted(rule_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:5],
        'worst': [{
            'email': r.get('email'), 'score': r.get('score'),
            'subject': r.get('subject'),
            'first': next((f['detail'] for f in r.get('findings') or []
                           if f.get('hard')), ''),
        } for r in worst[:WORST_N] if not r.get('passes')],
        'report_only': _report_only_summary(graded),
    }


def _report_only_summary(graded):
    try:
        import letter_standard_report as lsr
        return lsr.summarize([r.get('report_only') for r in graded])
    except Exception:  # noqa: BLE001
        return None


def summary_for_day(db, report_day):
    s = summarize(records_for_day(db, report_day))
    s['report_day'] = report_day.isoformat()
    return s


def report_lines(summary):
    """Plain-English lines for the morning business report."""
    if not summary or not summary.get('graded'):
        return ["Letter standard: no delivered letters were graded."]
    pct = round(100 * summary['pass_rate'])
    lines = ["Letter standard: %d of %d letters met every hard rule (%d%%). "
             "Average score %d of 100."
             % (summary['passing'], summary['graded'], pct,
                round(summary['average_score']))]
    if summary.get('top_rules'):
        lines.append("Broken most: " + "; ".join(
            "%s (%d)" % (letter_standard.RULES.get(rule, (0, rule))[1].rstrip('.'),
                         n) for rule, n in summary['top_rules'][:3]) + ".")
    for w in summary.get('worst') or []:
        lines.append("Worst: %s, %s. %s" % (w['email'], w['score'], w['first']))
    if summary.get('from_stored_copy'):
        lines.append("%d graded from our own copy because Resend could not "
                     "be read." % summary['from_stored_copy'])
    try:
        import letter_standard_report as lsr
        lines += lsr.report_lines(summary.get('report_only'))
    except Exception:  # noqa: BLE001
        lines.append("The four report-only rules could not be read.")
    return lines
