"""Find families whose briefings are missing school items from mail.

Not the school-calendar coverage ledger. An uncovered school on that
ledger just means we have not stored a published year calendar. Families
can still have first-day / phase-in / no-school items from the inbox
scan. This finder looks at those mail-derived rows (and the latest
digest HTML) so we know who to act on.

Read-only. No writes. No customer email. Not a scanner tier.

See docs/SCHOOL_ITEMS_GAP_PLAN_2026-08-16.md.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, timedelta

# High-precision on purpose. "school" / "holiday" / "break" alone are
# too loose (spring-break camp, holiday party). Calendar-spine classify()
# is looser because it scores a published academic calendar, not mail.
SCHOOLISH_RE = re.compile(
    r'\bfirst day of (?:school|classes|pre-?k|kindergarten)\b'
    r'|\bfirst day\b.{0,24}\b(?:school|classes|kindergarten|pre-?k)\b'
    r'|\bphase[\s-]*ins?\b'
    r'|\bstaggered start\b'
    r'|\bno school\b'
    r'|\bschools? closed\b'
    r'|\bno classes(?:\s+for students)?\b'
    r'|\bearly (?:dismissal|release)\b'
    r'|\bhalf[\s-]day\b'
    r'|\bnoon dismissal\b'
    r'|\b(?:12:30|1:00|1pm|1:00pm) dismissal\b'
    r'|\bparent[\s-]teacher\b'
    r'|\bconference days?\b'
    r'|\bprofessional development\b'
    r'|\blast day of (?:school|classes)\b'
    r'|\bmeet the teacher\b'
    r'|\bcurriculum night\b'
    r'|\bback[\s-]to[\s-]school night\b'
    r'|\bpicture day\b'
    r'|\bdelayed opening\b'
    r'|\bsnow day\b'
    r'|\bschool year (?:starts?|begins?)\b'
    r'|\bminimum day\b'
    r'|\bfaculty/?staff\b',
    re.I,
)

_SCHOOL_STOP = frozenset({
    'the', 'and', 'of', 'for', 'school', 'schools', 'academy',
    'elementary', 'middle', 'high', 'prep', 'preparatory',
    'day', 'lower', 'upper', 'campus', 'inc',
})

# Whole-name junk after trim/lowercase. Real schools like "PS 87" and
# "The Dalton School" never match this set.
JUNK_WHOLE = frozenset({
    'elementary', 'school', 'the school', 'middle school', 'high school',
    'academy', 'preschool', 'pre-k', 'prek', 'kindergarten', 'camp',
    'gmail', 'yahoo', 'hotmail', 'outlook', 'aol', 'icloud', 'mail',
    'noreply', 'info', 'admin', 'donald',
})

_HTML_TAG_RE = re.compile(r'<[^>]+>')
_WS_RE = re.compile(r'\s+')

BUCKETS = (
    'skip_junk_school',
    'skip_new',
    'skip_no_mail',
    'act_hid',
    'ok',
    'watch',
    'act',
)


def school_year_start(as_of):
    """Aug 1 of the school year that contains as_of (Aug–July)."""
    if as_of.month >= 8:
        return date(as_of.year, 8, 1)
    return date(as_of.year - 1, 8, 1)


def window_bounds(as_of):
    """School-year start through as_of + 90 days."""
    start = school_year_start(as_of)
    end = as_of + timedelta(days=90)
    return start.isoformat(), end.isoformat()


def _norm_school(raw):
    s = (raw or '').strip()
    s = s.strip(' ,;|/').strip()
    return s


def is_junk_school(raw, child_first_names=None):
    """Garbage children.school values. Conservative: a real name passes."""
    s = _norm_school(raw)
    if not s:
        return True
    low = re.sub(r'\s+', ' ', s.lower())
    if len(low) < 3:
        return True
    if low in JUNK_WHOLE:
        return True
    names = {(n or '').strip().lower() for n in (child_first_names or []) if n}
    if low in names:
        return True
    # Personal-inbox leftovers ("Gmail", "Jane's iPhone").
    if re.fullmatch(r"[a-z0-9.'-]+'s iphone", low):
        return True
    return False


def school_tokens(raw):
    """Significant tokens of a school name for title matching."""
    s = _norm_school(raw)
    if not s or is_junk_school(s):
        return frozenset()
    parts = re.split(r'[^a-z0-9]+', s.lower())
    out = set()
    for p in parts:
        if not p or p in _SCHOOL_STOP:
            continue
        if p.isdigit():
            continue
        if len(p) >= 4 or (len(p) >= 2 and p.isalpha()):
            out.add(p)
    return frozenset(out)


def is_schoolish(text, school_name_tokens=None):
    t = (text or '').strip()
    if not t:
        return False
    if SCHOOLISH_RE.search(t):
        return True
    low = t.lower()
    for tok in (school_name_tokens or ()):
        if len(tok) >= 4 and re.search(r'\b' + re.escape(tok) + r'\b', low):
            return True
        # Short tokens (ps, ms, ecfs) only count as a whole word.
        if 2 <= len(tok) < 4 and re.search(r'\b' + re.escape(tok) + r'\b', low):
            return True
    return False


def _strip_html(html):
    if not html:
        return ''
    text = _HTML_TAG_RE.sub(' ', html)
    return _WS_RE.sub(' ', text).strip()


def _as_date(as_of):
    if as_of is None:
        return date.today()
    if isinstance(as_of, datetime):
        return as_of.date()
    if isinstance(as_of, date):
        return as_of
    return datetime.strptime(str(as_of)[:10], '%Y-%m-%d').date()


def _row_date(value):
    if not value:
        return ''
    return str(value).strip()[:10]


def _in_window(value, start, end):
    d = _row_date(value)
    if not d or len(d) < 10:
        return False
    return start <= d <= end


def find_gaps(db, as_of=None, email=None):
    """Classify every in-scope family. Read-only.

    Returns {as_of, window_start, window_end, counts, families}.
    """
    as_of_d = _as_date(as_of)
    window_start, window_end = window_bounds(as_of_d)
    undated_after = (as_of_d - timedelta(days=30)).isoformat()
    email_f = (email or '').strip().lower() or None

    users = _load_population(db, email_f)
    uids = [u['user_id'] for u in users]
    children_by = _load_children(db, uids)
    events_by = _load_events(db, uids)
    actions_by = _load_actions(db, uids)
    digest_by = _load_latest_digests(db, uids)
    mail_by = _load_mail_counts(db, uids)
    covered_keys = _load_covered_school_keys(db)

    families = []
    for u in users:
        uid = u['user_id']
        kids = children_by.get(uid, [])
        first_names = [k.get('name') or '' for k in kids]
        schools = []
        tokens = set()
        junk_only = True
        any_school = False
        for k in kids:
            raw = _norm_school(k.get('school'))
            if not raw:
                continue
            any_school = True
            junk = is_junk_school(raw, first_names)
            schools.append({'name': raw, 'junk': junk,
                            'child': (k.get('name') or '').strip()})
            if not junk:
                junk_only = False
                tokens |= set(school_tokens(raw))
        if not any_school:
            continue

        ev_rows = events_by.get(uid, [])
        ac_rows = actions_by.get(uid, [])
        vis_schoolish, hid_schoolish, vis_any = _classify_rows(
            ev_rows, ac_rows, tokens, window_start, window_end, undated_after)

        latest = digest_by.get(uid) or {}
        html_text = _strip_html(latest.get('digest_content') or '')
        digest_html_schoolish = is_schoolish(html_text, tokens)

        n_mail = int(mail_by.get(uid, 0) or 0)
        n_digests = int(latest.get('n_digests') or 0)
        calendar_covered = any(
            (not s['junk']) and _school_key(s['name']) in covered_keys
            for s in schools
        )

        bucket, reason = _bucket(
            junk_only=junk_only,
            n_digests=n_digests,
            n_mail=n_mail,
            vis_schoolish=vis_schoolish,
            hid_schoolish=hid_schoolish,
            vis_any=vis_any,
            digest_html_schoolish=digest_html_schoolish,
        )
        ok_reason = None
        if bucket == 'ok':
            if vis_schoolish and digest_html_schoolish:
                ok_reason = 'visible_mail_and_digest_html'
            elif vis_schoolish:
                ok_reason = 'visible_mail'
            else:
                ok_reason = 'digest_html'

        families.append({
            'user_id': uid,
            'email': u.get('email') or '',
            'display_name': u.get('display_name') or '',
            'bucket': bucket,
            'reason': reason,
            'ok_reason': ok_reason,
            'schools': [s['name'] for s in schools],
            'junk_schools': [s['name'] for s in schools if s['junk']],
            'n_mail': n_mail,
            'n_digests': n_digests,
            'n_visible_schoolish': len(vis_schoolish),
            'n_hidden_schoolish': len(hid_schoolish),
            'n_visible_any': vis_any,
            'digest_html_schoolish': digest_html_schoolish,
            'calendar_covered': calendar_covered,
            'visible_samples': vis_schoolish[:5],
            'hidden_samples': hid_schoolish[:5],
            'latest_sent_at': latest.get('sent_at'),
        })

    families.sort(key=lambda r: (BUCKETS.index(r['bucket'])
                                 if r['bucket'] in BUCKETS else 99,
                                 r['email']))
    counts = {b: 0 for b in BUCKETS}
    for r in families:
        counts[r['bucket']] = counts.get(r['bucket'], 0) + 1
    return {
        'as_of': as_of_d.isoformat(),
        'window_start': window_start,
        'window_end': window_end,
        'n': len(families),
        'counts': counts,
        'act_on': [r['email'] for r in families if r['bucket'] == 'act'],
        'act_hid': [r['email'] for r in families if r['bucket'] == 'act_hid'],
        'families': families,
        'note': (
            'calendar_covered is informational. It does not pick the '
            'bucket. Act on act + act_hid, not the coverage ledger.'
        ),
    }


def _bucket(junk_only, n_digests, n_mail, vis_schoolish, hid_schoolish,
            vis_any, digest_html_schoolish):
    if junk_only:
        return 'skip_junk_school', 'every school name on file looks like junk'
    if n_digests <= 0:
        return 'skip_new', 'no digest has sent yet'
    if n_mail <= 0:
        return 'skip_no_mail', 'no scanned mail stored'
    if vis_schoolish:
        return 'ok', 'visible schoolish row from mail'
    if digest_html_schoolish:
        return 'ok', 'latest digest HTML already names a school item'
    if hid_schoolish:
        return 'act_hid', 'schoolish rows exist but all are hidden'
    if vis_any:
        return 'watch', 'fall rows exist but none look schoolish'
    return 'act', 'school on file, mail scanned, briefing has no school items'


def _classify_rows(ev_rows, ac_rows, tokens, window_start, window_end,
                   undated_after):
    vis_schoolish = []
    hid_schoolish = []
    vis_any = 0

    def consider(kind, text, when, created, hidden, dismissed, done, eid):
        nonlocal vis_any
        dismissed = bool(dismissed)
        hidden = bool(hidden)
        done = bool(done)
        dated = _in_window(when, window_start, window_end)
        undated = (not _row_date(when)) and _in_window(
            created or '', undated_after, '9999-12-31')
        if not dated and not undated:
            return
        visible = (not dismissed) and (not hidden) and (not done)
        if visible:
            vis_any += 1
        if not is_schoolish(text, tokens):
            return
        sample = {'kind': kind, 'text': (text or '')[:160],
                  'date': _row_date(when) or None, 'id': eid}
        if visible:
            vis_schoolish.append(sample)
        elif hidden and not dismissed and not done:
            hid_schoolish.append(sample)

    for r in ev_rows:
        consider('event', r.get('title'), r.get('start_time'),
                 r.get('created_at'), r.get('hidden_at'),
                 r.get('dismissed_at'), False, r.get('event_id'))
    for r in ac_rows:
        consider('action', r.get('task'), r.get('deadline'),
                 r.get('created_at'), r.get('hidden_at'),
                 r.get('dismissed_at'), r.get('done'), r.get('item_id'))
    return vis_schoolish, hid_schoolish, vis_any


def _school_key(name):
    try:
        import school_calendar as sc
        return sc.school_key(name)
    except Exception:
        return re.sub(r'[^a-z0-9]+', '-', (name or '').lower()).strip('-')


def _placeholders(n):
    return ','.join('?' * n) if n else ''


def _load_population(db, email_f):
    sql = """
        SELECT u.id AS user_id, u.email, u.display_name
          FROM users u
         WHERE u.is_active = 1
           AND EXISTS (
               SELECT 1 FROM children c
                WHERE c.user_id = u.id
                  AND TRIM(COALESCE(c.school, '')) != ''
           )
    """
    args = []
    if email_f:
        sql += ' AND LOWER(u.email) = ?'
        args.append(email_f)
    sql += ' ORDER BY u.email'
    with db._connection() as conn:
        conn.row_factory = __import__('sqlite3').Row
        rows = conn.execute(sql, args).fetchall()
    return [dict(r) for r in rows]


def _load_children(db, uids):
    if not uids:
        return {}
    sql = (
        'SELECT user_id, name, school FROM children '
        'WHERE user_id IN (%s)' % _placeholders(len(uids))
    )
    with db._connection() as conn:
        conn.row_factory = __import__('sqlite3').Row
        rows = conn.execute(sql, uids).fetchall()
    out = defaultdict(list)
    for r in rows:
        out[r['user_id']].append(dict(r))
    return out


def _load_events(db, uids):
    if not uids:
        return {}
    sql = (
        'SELECT event_id, user_id, title, start_time, created_at, '
        'hidden_at, dismissed_at FROM pending_events '
        'WHERE user_id IN (%s)' % _placeholders(len(uids))
    )
    with db._connection() as conn:
        conn.row_factory = __import__('sqlite3').Row
        rows = conn.execute(sql, uids).fetchall()
    out = defaultdict(list)
    for r in rows:
        out[r['user_id']].append(dict(r))
    return out


def _load_actions(db, uids):
    if not uids:
        return {}
    sql = (
        'SELECT item_id, user_id, task, deadline, created_at, '
        'hidden_at, dismissed_at, done FROM action_items '
        'WHERE user_id IN (%s)' % _placeholders(len(uids))
    )
    with db._connection() as conn:
        conn.row_factory = __import__('sqlite3').Row
        rows = conn.execute(sql, uids).fetchall()
    out = defaultdict(list)
    for r in rows:
        out[r['user_id']].append(dict(r))
    return out


def _load_latest_digests(db, uids):
    if not uids:
        return {}
    sql = (
        'SELECT user_id, sent_at, digest_content FROM digest_history '
        'WHERE user_id IN (%s) ORDER BY sent_at DESC' % _placeholders(len(uids))
    )
    with db._connection() as conn:
        conn.row_factory = __import__('sqlite3').Row
        rows = conn.execute(sql, uids).fetchall()
    out = {}
    counts = defaultdict(int)
    for r in rows:
        uid = r['user_id']
        counts[uid] += 1
        if uid not in out:
            out[uid] = {
                'sent_at': r['sent_at'],
                'digest_content': r['digest_content'],
            }
    for uid, n in counts.items():
        out[uid]['n_digests'] = n
    return out


def _load_mail_counts(db, uids):
    if not uids:
        return {}
    sql = (
        'SELECT user_id, COUNT(*) AS n FROM processed_emails '
        'WHERE user_id IN (%s) GROUP BY user_id' % _placeholders(len(uids))
    )
    with db._connection() as conn:
        conn.row_factory = __import__('sqlite3').Row
        rows = conn.execute(sql, uids).fetchall()
    return {r['user_id']: int(r['n'] or 0) for r in rows}


def _load_covered_school_keys(db):
    """Informational only. Never picks a bucket."""
    try:
        rows = db.school_calendar_coverage()
    except Exception:
        return frozenset()
    return frozenset(
        r['school_key'] for r in (rows or []) if r.get('covered')
    )
