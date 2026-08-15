"""Conflict heads-up for Digest 2.0 (2026-08-15).

Display-only. The model reports genuine time overlaps in a top-level
`conflicts` array; this module (a) gates the feature founder-only,
(b) normalizes that array for render, and (c) logs when code can see
an overlap the model missed. Code never injects a line into the digest.

Flag: CONFLICT_HEADSUP_ENABLED, default OFF, read at call time.
Sunset: once ON 2 clean weeks with no false positive the founder
objects to, fold the prompt rule into the unconditional prompt and
keep the renderer; the flag deletes.
"""
import os
import re

FOUNDER_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
})


def _truthy(val):
    return (str(val or '').strip().lower() in ('1', 'true', 'yes', 'on'))


def conflict_headsup_enabled():
    return _truthy(os.environ.get('CONFLICT_HEADSUP_ENABLED'))


def _narrow_allowlist(allowed, env_name):
    raw = (os.environ.get(env_name) or '').strip()
    if not raw:
        return allowed
    wanted = {e.strip().lower() for e in raw.split(',') if e.strip()}
    return frozenset(e for e in wanted if e in allowed)


def enabled_for(email):
    """True only when the flag is on AND this address is on the
    founder-only list (env CONFLICT_HEADSUP_ACCOUNTS may only narrow)."""
    if not conflict_headsup_enabled():
        return False
    addr = (email or '').strip().lower()
    return addr in _narrow_allowlist(FOUNDER_ALLOWLIST, 'CONFLICT_HEADSUP_ACCOUNTS')


_STOP = frozenset({
    'the', 'a', 'an', 'at', 'to', 'for', 'of', 'and', 'or', 'on', 'in',
    'with', 'from', 'by', 'jack', 'lucie',  # titles still match without kid names
})


def _titles_match(a, b):
    """Same real-world event from two emails is NOT a conflict."""
    ta = re.findall(r'[a-z0-9]+', (a or '').lower())
    tb = re.findall(r'[a-z0-9]+', (b or '').lower())
    sa = {w for w in ta if w not in _STOP and len(w) > 2}
    sb = {w for w in tb if w not in _STOP and len(w) > 2}
    if not sa or not sb:
        return (a or '').strip().lower() == (b or '').strip().lower()
    overlap = sa & sb
    shorter = min(len(sa), len(sb))
    return len(overlap) >= max(2, int(0.5 * shorter + 0.999))


def _parse_clock(raw):
    """Return (start_minutes, end_minutes) from a time string, or None.

    Accepts '3:30', '3:30 PM', '3:30-4:30', '3:30–4:30 PM'. A lone start
    is treated as a 60-minute window so '3:30' vs '3:30-4:30' can overlap.
    Unknown / empty → None (spec: either time unknown is NOT a conflict).
    """
    s = (raw or '').strip()
    if not s:
        return None
    s = s.replace('–', '-').replace('—', '-').replace(' to ', '-')
    ampm_all = None
    m_ampm = re.search(r'\b(am|pm)\b', s, re.I)
    if m_ampm:
        ampm_all = m_ampm.group(1).lower()
        s = re.sub(r'\b(am|pm)\b', '', s, flags=re.I)
    parts = [p.strip() for p in s.split('-') if p.strip()]
    if not parts or len(parts) > 2:
        return None

    def _one(piece, ampm_hint):
        piece = piece.strip()
        m = re.match(r'^(\d{1,2})(?::(\d{2}))?$', piece)
        if not m:
            return None
        hour = int(m.group(1))
        minute = int(m.group(2) or 0)
        if hour > 24 or minute > 59:
            return None
        if ampm_hint == 'pm' and hour < 12:
            hour += 12
        elif ampm_hint == 'am' and hour == 12:
            hour = 0
        elif ampm_hint is None and hour <= 7:
            # Bare 3:30 in a school digest is afternoon.
            hour += 12
        return hour * 60 + minute

    start = _one(parts[0], ampm_all)
    if start is None:
        return None
    if len(parts) == 2:
        end = _one(parts[1], ampm_all)
        if end is None:
            return None
        if end <= start:
            end += 12 * 60
        return (start, end)
    return (start, start + 60)


def _intervals_overlap(a, b):
    """Strict overlap. Back-to-back (end == start) is NOT a conflict."""
    return a[0] < b[1] and b[0] < a[1]


def _item_date(item):
    return ((item.get('date') or item.get('deadline') or '')[:10] or '')


def _item_title(item):
    return (item.get('title') or item.get('task') or '').strip()


def find_time_overlaps(events):
    """Pure function: same-date + parsed-time overlap + not _titles_match.

    Used in tests and as telemetry after a run. Never injects into the digest.
    """
    rows = []
    for e in events or []:
        if not isinstance(e, dict):
            continue
        date = _item_date(e)
        clock = _parse_clock(e.get('time') or '')
        title = _item_title(e)
        if not date or clock is None or not title:
            continue
        rows.append((date, clock, title, e))

    hits = []
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            d1, c1, t1, e1 = rows[i]
            d2, c2, t2, e2 = rows[j]
            if d1 != d2:
                continue
            if not _intervals_overlap(c1, c2):
                continue
            if _titles_match(t1, t2):
                continue
            hits.append((e1, e2))
    return hits


def normalize_conflicts(raw_list):
    """Shape the model's conflicts array for render. Display-only."""
    out = []
    for c in raw_list or []:
        if not isinstance(c, dict):
            continue
        summary = (str(c.get('summary') or '')).strip()
        if not summary:
            continue
        kids = c.get('children') or []
        if isinstance(kids, str):
            kids = [kids]
        kids = [str(k).strip() for k in kids if str(k).strip()]
        date = (str(c.get('date') or '')).strip()[:10]
        if date and not re.match(r'^\d{4}-\d{2}-\d{2}$', date):
            date = ''
        out.append({
            'date': date,
            'time_window': (str(c.get('time_window') or '')).strip(),
            'summary': summary,
            'children': kids,
        })
    return out


def log_model_miss(user_id, user_email, missed):
    """Telemetry only. One quality event if code saw an overlap the model
    did not report. Fail-soft."""
    if not missed:
        return
    labels = []
    for a, b in missed[:8]:
        labels.append('%s vs %s' % (_item_title(a)[:40], _item_title(b)[:40]))
    detail = 'model_missed=' + '; '.join(labels)
    print('[conflict-shadow] %s uid=%s' % (detail, user_id))
    try:
        from database import Database
        Database().log_quality_event(
            user_id=user_id, user_email=user_email,
            kind='conflict_shadow', detail=detail[:500], severity='info')
    except Exception as e:
        print('[conflict-shadow] quality event skipped (non-fatal): %s' % e)
