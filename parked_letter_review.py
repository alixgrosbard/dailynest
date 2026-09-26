"""Daily "read the drawer" review of parked first letters.

The first-letter freeze parks a new family's opening letters hours before
their slot and mails those exact bytes at send time. The review surface
was the app log — which has just been cut down to counts (it was carrying
medication notes into a third party's log pipeline) — so nobody now reads
the parked letters before they go. This is the check-and-fix gap.

Twice a day, before the 7pm and 7am ET waves, one founder email lists
every letter still in the drawer: family, release time (ET), row count,
and the rows that look wrong —

  (a) a to-do or event dated before today,
  (b) two rows for the same kid sharing >= 60% of their significant words,
  (c) a title that is a fragment: starts with a lowercase non-verb, starts
      with a conjunction/pronoun ('their', 'or', 'and'), is two words or
      fewer, or ends mid-clause (',', ' or', ' and').

Each letter carries a signed one-click DISCARD link (same HMAC idiom as
the release link in digest_safety_gate — the email must carry no
ADMIN_KEY). Discard marks the row superseded so the next freeze tick
rebuilds it; the family is never left with nothing.

Rows are read off the parked HTML itself — the hold stores only the
rendered bytes — using the renderer's own row markers (`<!--dn-row-->`,
the Fraunces title, the kid pill, the date eyebrow). A letter whose
markup this cannot read is still listed, with rows=0 and a note, so a
parser miss never hides a parked letter from the reviewer.

PARKED_LETTER_REVIEW_ENABLED is a kill switch (unset = ON). Set 0 to
stop the scheduled email; /admin/parked-review still renders on demand.
SUNSET: retire when the Ledger's own review replaces it.
"""
import hashlib
import hmac
import html as _html
import os
import re
from datetime import date, datetime, timedelta, timezone

# UTC send times: 19:00 (before the 7pm ET wave at 23:00 UTC) and 05:30
# (before the 7am ET wave at 11:00 UTC, inside the quiet window).
def _review_times():
    """When to read the drawer, UTC. Must sit AFTER the pre-builds for a
    wave have landed and BEFORE that wave releases: the 7am ET wave is
    built 06:00-08:30 UTC and releases at 11:00, the 7pm ET wave is built
    18:00-20:30 UTC and releases at 23:00. 05:30/19:00 (the first cut)
    looked at an empty drawer. Override with PARKED_LETTER_REVIEW_TIMES_UTC
    ("HH:MM,HH:MM"); a bad value falls back to the default."""
    raw = (os.environ.get('PARKED_LETTER_REVIEW_TIMES_UTC') or '').strip()
    out = []
    for part in raw.split(','):
        part = part.strip()
        if not part:
            continue
        try:
            h, m = part.split(':')
            h, m = int(h), int(m)
            if 0 <= h < 24 and 0 <= m < 60:
                out.append((h, m))
        except ValueError:
            return ((9, 30), (21, 30))
    return tuple(out) or ((9, 30), (21, 30))


REVIEW_TIMES_UTC = _review_times()

NEAR_DUP_OVERLAP = 0.6
BASE_URL = 'https://dailynest.io'


def review_enabled() -> bool:
    """Kill switch, unset = ON. Read at call time."""
    raw = (os.environ.get('PARKED_LETTER_REVIEW_ENABLED') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


# ------------------------------------------------------------ signing --

def _secret() -> bytes:
    return os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')


def _discard_sig(hold_id, user_id) -> str:
    payload = f"freeze_discard:{hold_id}:{user_id}".encode('utf-8')
    return hmac.new(_secret(), payload, hashlib.sha256).hexdigest()[:32]


def signed_discard_url(base_url: str, hold_id, user_id: str) -> str:
    """Tamper-proof one-click discard link for the review email. Binds
    (hold_id, user_id) to SECRET_KEY; no credential rides in the inbox."""
    if not hold_id or not user_id:
        return ''
    return f"{(base_url or BASE_URL).rstrip('/')}/freeze/discard/{hold_id}?t={_discard_sig(hold_id, user_id)}"


def verify_discard_token(hold_id, user_id: str, token: str) -> bool:
    if not hold_id or not user_id or not token:
        return False
    return hmac.compare_digest(_discard_sig(hold_id, user_id), token)


# ------------------------------------------------------ row extraction --

_ROW_MARK = '<!--dn-row-->'
_TITLE_RE = re.compile(
    r'<div style="font-family:\'Fraunces\'[^"]*">(.*?)</div>', re.S)
_PILL_RE = re.compile(
    r'<span style="[^"]*border-radius:100px[^"]*">(.*?)</span>', re.S)
_EYEBROW_RE = re.compile(
    r'<div style="[^"]*letter-spacing:1\.6px[^"]*">(.*?)</div>', re.S)
_TAG_RE = re.compile(r'<[^>]+>')


def _text(fragment: str) -> str:
    return _html.unescape(_TAG_RE.sub('', fragment or '')).strip()


def extract_rows(html: str) -> list:
    """Rows the parent will see, read off the rendered bytes.
    Each: {'title', 'kid', 'date_label'}. Empty when the markup has no
    row markers (caller reports that, never hides the letter)."""
    rows = []
    if not html or _ROW_MARK not in html:
        return rows
    for chunk in html.split(_ROW_MARK)[1:]:
        m = _TITLE_RE.search(chunk)
        if not m:
            continue
        title_html = m.group(1)
        kids = [_text(p) for p in _PILL_RE.findall(title_html)]
        # A pill placed beside the title (refresh layout) sits before it
        # in the same chunk; catch that too.
        if not kids:
            head = chunk[:m.start()]
            kids = [_text(p) for p in _PILL_RE.findall(head)]
        title = _text(_PILL_RE.sub('', title_html))
        eyebrow = _EYEBROW_RE.search(chunk[:m.start()]) or _EYEBROW_RE.search(chunk)
        rows.append({
            'title': title,
            'kid': ', '.join(k for k in kids if k and not k.startswith('+')),
            'date_label': _text(eyebrow.group(1)) if eyebrow else '',
        })
    return rows


# --------------------------------------------------------- date labels --

_MONTHS = {m: i for i, m in enumerate(
    ('jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct',
     'nov', 'dec'), start=1)}
_MD_RE = re.compile(r'\b([a-z]{3,9})\.?\s+(\d{1,2})\b')
_NUM_RE = re.compile(r'\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b')


def parse_date_label(label: str, today: date):
    """The calendar date a rendered eyebrow names, or None when it does
    not name one ('Today', a bare weekday). Month-day labels carry no
    year; a date more than half a year behind today is read as next
    year, so 'JAN 5' seen in September is not flagged as past."""
    s = (label or '').strip().lower()
    if not s:
        return None
    if s.startswith('today'):
        return today
    if s.startswith('tomorrow'):
        return today + timedelta(days=1)
    m = _MD_RE.search(s)
    if m and m.group(1)[:3] in _MONTHS:
        month, day = _MONTHS[m.group(1)[:3]], int(m.group(2))
    else:
        n = _NUM_RE.search(s)
        if not n:
            return None
        month, day = int(n.group(1)), int(n.group(2))
        if n.group(3):
            year = int(n.group(3))
            year = year + 2000 if year < 100 else year
            try:
                return date(year, month, day)
            except ValueError:
                return None
    try:
        candidate = date(today.year, month, day)
    except ValueError:
        return None
    if candidate < today - timedelta(days=180):
        try:
            candidate = date(today.year + 1, month, day)
        except ValueError:
            return None
    return candidate


# --------------------------------------------------------------- flags --

_STOP = frozenset("""
a an and the or of to for with at in on by from is are be this that these
those your you our we their his her its it as up out into over under
""".split())
_CONJ_PRON = frozenset("""
their or and but his her its them they which that with to of for the
""".split())
_VERBS = frozenset("""
sign pay bring submit rsvp register return confirm complete send pick drop
fill order buy schedule check review upload turn wear pack label read
attend join book reply respond renew update enroll enrol print call email
text mail deliver collect prepare practice practise arrive volunteer donate
finish start plan watch remember note see save get make take tip
""".split())


def _sig_tokens(title: str) -> set:
    return {t for t in re.findall(r"[a-z0-9']+", (title or '').lower())
            if len(t) >= 3 and t not in _STOP}


def title_is_fragment(title: str) -> bool:
    """A cut sentence, not a short one. "No School", "NYC Return" and
    "Library visit" are whole rows; the old two-word rule called them
    fragments (2026-09-02)."""
    t = (title or '').strip()
    words = t.split()
    if not words:
        return True
    first = words[0]
    low = first.lower().strip(",.:;'\"")
    if low in _CONJ_PRON:
        return True
    if first[0].islower() and low not in _VERBS:
        return True
    if t.endswith(','):
        return True
    if re.search(r'\s(or|and|the|to|for|with|of|at|in|on)$', t, re.I):
        return True
    return False


_GENERIC_KIDS = frozenset({'', 'family', 'unknown', 'both', 'none'})


def same_fact(a: dict, b: dict) -> bool:
    """The letter's own twin rule, not a fuzzy one (founder 2026-09-02,
    after the first review email called four different schools' first
    days and three different tests "near-duplicates"): same title with
    articles and punctuation aside, same date label, same kid (two
    generic labels are one audience; a named kid never folds into
    blank). "Medical form" and "permission form" stay two rows."""
    try:
        from oneshot_digest import _one_brain_twin_title as _twin_title
    except Exception:  # noqa: BLE001
        def _twin_title(value):
            words = re.findall(r'[a-z0-9]+', str(value or '').lower())
            return ' '.join(w for w in words if w not in ('a', 'an', 'the'))
    ta, tb = _twin_title(a.get('title')), _twin_title(b.get('title'))
    if not ta or ta != tb:
        return False
    if (a.get('date_label') or '').strip().lower() != (b.get('date_label') or '').strip().lower():
        return False
    ka = (a.get('kid') or '').strip().lower()
    kb = (b.get('kid') or '').strip().lower()
    ka = '' if ka in _GENERIC_KIDS else ka
    kb = '' if kb in _GENERIC_KIDS else kb
    return ka == kb


def flag_rows(rows: list, today: date) -> list:
    """Every row that looks wrong, with its reasons. Never mutates rows."""
    flagged = {}

    def _add(i, reason):
        entry = flagged.setdefault(i, {'idx': i, 'row': rows[i], 'reasons': []})
        if reason not in entry['reasons']:
            entry['reasons'].append(reason)

    for i, row in enumerate(rows):
        when = parse_date_label(row.get('date_label'), today)
        if when is not None and when < today:
            _add(i, f"dated {when.isoformat()}, before today")
        if title_is_fragment(row.get('title')):
            _add(i, 'title reads as a fragment')
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            if same_fact(rows[i], rows[j]):
                _add(i, f"same row as row {j + 1}")
                _add(j, f"same row as row {i + 1}")
    return [flagged[k] for k in sorted(flagged)]


# -------------------------------------------------------------- report --

def _release_et(reason: str) -> str:
    import first_letter_freeze as flf
    import pytz
    stamp = flf.freeze_meta(reason).get('release_at')
    if not stamp:
        return 'unknown'
    try:
        dt = datetime.fromisoformat(str(stamp))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(pytz.timezone('America/New_York')).strftime(
            '%a %b %-d, %-I:%M %p ET')
    except (TypeError, ValueError):
        return str(stamp)


def parked_holds(db) -> list:
    """Every still-held first-letter freeze row (light listing)."""
    import first_letter_freeze as flf
    out = []
    for row in (db.list_held_digests(status='held', limit=200) or []):
        if flf.is_freeze_hold(row.get('reasons')):
            out.append(row)
    return out


def build_report(db, now=None, base_url: str = BASE_URL) -> dict:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    import pytz
    today = now.astimezone(pytz.timezone('America/New_York')).date()
    letters = []
    for light in parked_holds(db):
        hold = db.get_held_digest(light['id']) or light
        html = hold.get('html') or ''
        rows = extract_rows(html)
        flags = flag_rows(rows, today)
        # Real buttons (parked_letter_edit, 2026-09-02): a signed rows page
        # for the letter, and a hide link on each flagged row when the
        # saved rows can be matched to the rendered row by title.
        rows_url, saved_rows = '', []
        try:
            import parked_letter_edit as _ple
            if _ple.edit_enabled() and _ple.has_saved_rows(hold['id']):
                rows_url = _ple.signed_rows_url(base_url, hold['id'],
                                                hold.get('user_id'))
                saved_rows = _ple.list_rows(_ple.load_rows(hold['id']))
        except Exception as e:  # noqa: BLE001
            print(f"[parked-review] edit links skipped (non-fatal): {e}")
        for f in flags:
            f['hide_url'] = ''
            if not rows_url:
                continue
            wanted = (f['row'].get('title') or '').strip().lower()
            matches = [s for s in saved_rows
                       if (s.get('title') or '').strip().lower() == wanted]
            if len(matches) == 1:
                f['hide_url'] = _ple.signed_rows_url(
                    base_url, hold['id'], hold.get('user_id'),
                    hide_key=matches[0]['key'])
        test_park = False
        try:
            import first_letter_freeze as _flf_t
            test_park = _flf_t.is_founder_test_hold(hold.get('reasons'))
        except Exception:  # noqa: BLE001
            test_park = False
        letters.append({
            'hold_id': hold['id'],
            'user_id': hold.get('user_id'),
            'localpart': ((hold.get('user_email') or '').split('@')[0] or '?')
                         + (' (TEST, never mails)' if test_park else ''),
            'test_park': test_park,
            'release_et': ('retires ' if test_park else '')
                          + _release_et(hold.get('reasons')),
            'rows': rows,
            'row_count': len(rows),
            'unreadable': bool(html) and not rows,
            'flags': flags,
            'discard_url': signed_discard_url(base_url, hold['id'],
                                              hold.get('user_id')),
            'rows_url': rows_url,
            'view_hint': f"hold #{hold['id']}",
        })
    return {'generated_at': now.isoformat(), 'today': today.isoformat(),
            'letters': letters, 'count': len(letters),
            'flagged_count': sum(1 for l in letters if l['flags'])}


def render_text(report: dict) -> str:
    lines = [f"Parked letters: {report['count']} "
             f"({report['flagged_count']} with a note). Today {report['today']}.",
             "Nothing for you to decide. These letters send at their slot. "
             "A note below is a row the cleanup rules could not settle on "
             "their own; it is for fixing in the code. The links work if you "
             "ever want them, and you never have to use them.", '']
    for l in report['letters']:
        lines.append(f"{l['localpart']} — releases {l['release_et']} — "
                     f"{l['row_count']} rows")
        if l['unreadable']:
            lines.append("  (could not read the rows off this letter; open it)")
        for f in l['flags']:
            r = f['row']
            kid = f" [{r['kid']}]" if r.get('kid') else ''
            when = f" ({r['date_label']})" if r.get('date_label') else ''
            lines.append(f"  row {f['idx'] + 1}: {r['title']}{kid}{when}")
            for reason in f['reasons']:
                lines.append(f"      - {reason}")
            if f.get('hide_url'):
                lines.append(f"      hide this row: {f['hide_url']}")
        if not l['flags'] and not l['unreadable']:
            lines.append("  nothing flagged")
        if l.get('rows_url'):
            lines.append(f"  fix rows (hide / rename): {l['rows_url']}")
        lines.append(f"  discard + rebuild: {l['discard_url']}")
        lines.append('')
    return '\n'.join(lines)


def render_html(report: dict) -> str:
    e = _html.escape
    parts = [
        '<div style="font-family:Nunito,-apple-system,Helvetica,Arial,sans-serif;'
        'color:#2A2A33;max-width:640px;margin:0 auto;padding:16px">',
        f'<h2 style="font-family:Fraunces,Georgia,serif;color:#E8726A;margin:0 0 4px">'
        f'{report["count"]} parked letter{"s" if report["count"] != 1 else ""}</h2>',
        '<p style="color:#2A2A33;margin:0 0 10px"><strong>Nothing for you to '
        'decide.</strong> These letters send at their slot. A note below is a row '
        'the cleanup rules could not settle on their own; it is for fixing in the '
        'code. The buttons work if you ever want them, and you never have to use '
        'them.</p>',
        f'<p style="color:#8a8a94;margin:0 0 16px">{report["flagged_count"]} with a note. '
        f'Today {e(report["today"])}.</p>',
    ]
    for l in report['letters']:
        parts.append(
            '<div style="background:#fff;border:1px solid #E4DCD0;border-radius:12px;'
            'padding:14px 16px;margin:0 0 14px">'
            f'<div style="font-family:Fraunces,Georgia,serif;font-size:18px">'
            f'{e(l["localpart"])}</div>'
            f'<div style="color:#8a8a94;font-size:13px">releases {e(l["release_et"])} '
            f'&middot; {l["row_count"]} rows &middot; {e(l["view_hint"])}</div>')
        if l['unreadable']:
            parts.append('<p style="color:#B5443C">Could not read the rows off this '
                         'letter. Open it before it sends.</p>')
        if l['flags']:
            parts.append('<ul style="padding-left:18px;margin:10px 0">')
            for f in l['flags']:
                r = f['row']
                kid = f' <span style="color:#4A7AE5">[{e(r["kid"])}]</span>' if r.get('kid') else ''
                when = f' <span style="color:#8a8a94">({e(r["date_label"])})</span>' if r.get('date_label') else ''
                hide = ''
                if f.get('hide_url'):
                    hide = (f' <a href="{e(f["hide_url"])}" style="color:#4A7AE5;'
                            'font-weight:700;text-decoration:none">Hide this row</a>')
                parts.append(f'<li><b>row {f["idx"] + 1}:</b> {e(r["title"])}{kid}{when}'
                             '<div style="color:#B5443C;font-size:13px">'
                             + '; '.join(e(x) for x in f['reasons']) + hide + '</div></li>')
            parts.append('</ul>')
        elif not l['unreadable']:
            parts.append('<p style="color:#8a8a94;margin:10px 0">Nothing flagged.</p>')
        if l.get('rows_url'):
            parts.append(
                f'<a href="{e(l["rows_url"])}" style="display:inline-block;background:#4A7AE5;'
                'color:#fff;font-weight:700;padding:8px 16px;border-radius:100px;'
                'text-decoration:none;margin-right:8px">Fix rows</a>')
        parts.append(
            f'<a href="{e(l["discard_url"])}" style="display:inline-block;background:#fff;'
            'color:#4A7AE5;border:1px solid #4A7AE5;font-weight:700;padding:7px 16px;'
            'border-radius:100px;text-decoration:none">Discard and rebuild</a></div>')
    if not report['letters']:
        parts.append('<p>The drawer is empty.</p>')
    parts.append('</div>')
    return ''.join(parts)


def _has_material_issue(report: dict) -> bool:
    """Return whether a parked letter needs a founder decision.

    A parser failure and a dated-before-today or duplicate row are real
    problems.  A title that merely reads like a fragment is cosmetic and is
    already covered by the automated cleanup rules, so it must not wake the
    founder on every scheduled tick.
    """
    for letter in report.get('letters') or []:
        if letter.get('unreadable'):
            return True
        for flag in letter.get('flags') or []:
            reasons = set(flag.get('reasons') or [])
            if any(reason != 'title reads as a fragment' for reason in reasons):
                return True
    return False


def send_report(db=None, now=None, base_url: str = BASE_URL, *,
                explicit=False, sender=None) -> dict:
    """Build the drawer and send only an explicit or material report.

    The scheduled review is a read-only safety check.  Empty, clean, or
    cosmetic-only drawers stay in the internal run result and do not create a
    second founder email beside the morning report.  ``explicit=True`` is the
    admin/manual hatch and preserves the full report on demand.
    """
    if not review_enabled():
        return {'sent': False, 'reason': 'PARKED_LETTER_REVIEW_ENABLED=0'}
    if db is None:
        from database import Database
        db = Database()
    report = build_report(db, now=now, base_url=base_url)
    if not report['count']:
        return {'sent': False, 'reason': 'empty drawer', 'count': 0}
    material = _has_material_issue(report)
    if not explicit and not material:
        return {'sent': False, 'reason': 'routine parked review',
                'count': report['count'], 'flagged': report['flagged_count']}
    to = (os.environ.get('NOTIFY_EMAIL') or 'alixgrosbard@gmail.com').strip() \
        or 'alixgrosbard@gmail.com'
    material_parts = []
    for letter in report.get('letters') or []:
        reasons = []
        if letter.get('unreadable'):
            reasons.append('unreadable')
        for flag in letter.get('flags') or []:
            reasons.extend(r for r in flag.get('reasons') or []
                           if r != 'title reads as a fragment')
        if reasons:
            material_parts.append('{}:{}'.format(
                letter.get('hold_id') or letter.get('user_id') or '?',
                ','.join(sorted(set(reasons)))))
    fingerprint = hashlib.sha256(
        '|'.join(sorted(material_parts)).encode('utf-8')).hexdigest()[:16]
    if material:
        subject = (f"[Action needed] Review {report['count']} parked "
                   f"letter{'s' if report['count'] != 1 else ''}")
        incident_key = 'parked-review:material:{}:{}'.format(
            report.get('today') or '', fingerprint)
    else:
        subject = (f"[Parked letters] {report['count']} held for "
                   f"tonight, {report['flagged_count']} with a note")
        # Manual reports are an explicit request. Give each request its own
        # identity while keeping automatic material findings deduplicated.
        incident_key = 'parked-review:manual:{}:{}'.format(
            report.get('today') or '', report.get('generated_at') or '')
    try:
        from founder_ops import send_founder_alert
        result = send_founder_alert(
            subject, render_text(report), recipient=to, db=db,
            html_body=render_html(report), kind='parked_review',
            incident_key=incident_key,
            sender=sender, now=now)
        out = {**(result if isinstance(result, dict) else {}), 'to': to,
               'count': report['count'], 'flagged': report['flagged_count']}
        out['sent'] = out.get('status') == 'submitted'
        return out
    except Exception:
        raise


def run_scheduled():
    """APScheduler entry point. Logs, never raises."""
    try:
        result = send_report()
        print(f"[parked-review] {result}")
    except Exception as e:  # noqa: BLE001
        print(f"[parked-review] failed (non-fatal): {e}")
