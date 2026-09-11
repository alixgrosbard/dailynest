"""Classroom-newsletter openings for Digest 2.0 (2026-09-11).

Parents get a warm classroom-newsletter opening at the top of the letter
instead of the recap living and dying inside an unread newsletter email.
The existing 2.0 writer stays the sole editorial authority -- it is the
one that reads the newsletter and decides whether it describes real
activities or is just logistics. This module only: (a) gates the feature
founder-only and weekday-only, (b) tells the writer which of THIS run's
emails are still-unused classroom newsletters it may draw from, (c)
verifies the writer's claim against its own cited evidence (never trusts
an unverified quote, child, or photo URL), and (d) renders the approved
opening with no second editorial pass -- HTML-escape only.

Every concrete deadline, form, packing item or payment in the SAME email
still becomes its own action_items row exactly as it always has; nothing
here ever moves or removes a row from those lists.

Scope: flag `CLASSROOM_OPENING_ENABLED` (default OFF) AND the founder
allowlist. `CLASSROOM_OPENING_ACCOUNTS` may only narrow the allowlist,
never widen it. OFF = byte-identical letter. Fail-open: any error means
no opening, and the letter still sends.

"Shown" is tracked with NO new table: a marker
`<!--dn-classroom-opening:{key}-->` rides in the rendered HTML, and that
HTML only becomes durable once `digest_sender` calls `db.log_digest(...)`
after the send actually succeeds (failed sends, `persist=False`, and
dry-run previews never write `digest_history`, so they never consume the
newsletter). A retry of a run that never reached a successful send sees
the same "unused" answer as the first attempt.

SUNSET: retire once ON two clean founder weeks with no wrong-child, wrong
-quote, or duplicate-opening report, then widen off the frozenset; delete
the flag once this is the default 2.0 opening.
"""
import hashlib
import html as _html
import os
import re

FOUNDER_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
})

# Rendered marker: the durable "already shown" ledger lives in
# digest_history.digest_content, not a new table.
MARKER_PREFIX = '<!--dn-classroom-opening:'
MARKER_SUFFIX = '-->'
_MARKER_RE = re.compile(re.escape(MARKER_PREFIX) + r'(.*?)' + re.escape(MARKER_SUFFIX))

# A teacher/classroom recap of what THESE kids did this week -- not a
# school-wide or PTA newsletter, where a warm activity recap in the
# parent's voice would be a guess about which kid was even involved.
_CLASSROOM_SUBJECT_RE = re.compile(
    r'(classroom\s*newsletter|class\s*newsletter|room\s*\d*\s*newsletter|'
    r'weekly\s*(classroom\s*)?(newsletter|recap|update)|'
    r'this\s*week\s*in\s*(room|class)|from\s*the\s*classroom|'
    r'classroom\s*(update|news|recap))', re.I)
_CLASSROOM_SENDER_RE = re.compile(
    r'(teacher|classroom|homeroom|room\s*\d+)', re.I)
_RECAP_SUBJECT_RE = re.compile(
    r'(newsletter|update|recap|this\s*week)', re.I)
_CLASSROOM_PLATFORM_RE = re.compile(
    r'(classdojo|seesaw|bloomz)', re.I)
_BODY_CLASS_RE = re.compile(
    r'(this\s+week\s+we|from\s+our\s+class|'
    r'dear\s+.{0,40}\b(class|classroom|grade|room)\b.{0,20}families)',
    re.I)
_SAFE_KEY_RE = re.compile(r'[^A-Za-z0-9._:-]')

_QUOTE_MIN_CHARS = 5
_QUOTE_MIN_WITH_DIGIT = 3

_EYEBROW_STYLE = (
    'font-family:Nunito,Arial,sans-serif;font-size:12px;font-weight:800;'
    'color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;'
    'margin:0 0 8px 0;')


def _truthy(value):
    return str(value or '').strip().lower() in ('1', 'true', 'yes', 'on')


def _norm_email(email):
    return (email or '').strip().lower()


def classroom_opening_enabled():
    return _truthy(os.environ.get('CLASSROOM_OPENING_ENABLED'))


def _narrow_allowlist(allowed, env_name):
    raw = (os.environ.get(env_name) or '').strip()
    if not raw:
        return allowed
    wanted = {e.strip().lower() for e in raw.split(',') if e.strip()}
    return frozenset(e for e in wanted if e in allowed)


def enabled_for(email):
    """True only when the flag is on AND this address is on the
    founder-only list (env CLASSROOM_OPENING_ACCOUNTS may only narrow)."""
    if not classroom_opening_enabled():
        return False
    addr = _norm_email(email)
    if not addr:
        return False
    return addr in _narrow_allowlist(FOUNDER_ALLOWLIST, 'CLASSROOM_OPENING_ACCOUNTS')


def is_opening_weekday(local_dt):
    """Monday-Friday in the family's own clock; never a weekend."""
    try:
        return local_dt.weekday() < 5
    except Exception:
        return False


def is_classroom_newsletter(email):
    """A teacher/classroom recap, judged by shape. The writer, not this
    gate, decides whether the body describes an activity or is logistics."""
    if not isinstance(email, dict):
        return False
    subject = str(email.get('subject') or '')
    sender = str(email.get('sender') or '')
    body = str(email.get('body') or '')[:4000]
    if _CLASSROOM_SUBJECT_RE.search(subject):
        return True
    if _CLASSROOM_PLATFORM_RE.search(subject) or _CLASSROOM_PLATFORM_RE.search(sender):
        return True
    if _CLASSROOM_SENDER_RE.search(sender) and _RECAP_SUBJECT_RE.search(subject):
        return True
    if _BODY_CLASS_RE.search(body) and (
            _RECAP_SUBJECT_RE.search(subject)
            or _CLASSROOM_SENDER_RE.search(sender)):
        return True
    return False


def opening_key(email):
    """Stable identity for a classroom-newsletter email -- the marker
    recorded in a sent letter's HTML, and the dedupe key read back out of
    digest history on every later run.

    Prefers the real Gmail id. Falls back to a hash of the normalized
    sender + subject + date when a gmail_id is missing (e.g. an injected
    test fixture), so the module never crashes -- accepted tradeoff since
    a collision here can only make the module SKIP a re-ask, never delete
    or invent customer content."""
    if not isinstance(email, dict):
        return ''
    gid = _safe_opening_key(str(email.get('gmail_id') or '').strip())
    if gid:
        return gid
    basis = '|'.join([
        _norm_subject(email.get('subject')),
        _norm_email(email.get('sender')),
        str(email.get('date') or '').strip()[:16],
    ])
    if not basis.strip('|'):
        return ''
    return 'k' + hashlib.sha1(basis.encode('utf-8', 'ignore')).hexdigest()[:16]


def _safe_opening_key(key):
    """Markers live in an HTML comment. Strip anything that could close
    or break that comment so the history read-back stays the same bytes
    we wrote (never HTML-escape a key inside the comment)."""
    return _SAFE_KEY_RE.sub('', str(key or '').strip())[:80]


def shown_keys_from_history(history_rows):
    """Every opening key already mailed, read off the marker embedded in
    each PAST letter's own stored HTML. `digest_history.digest_content`
    is only ever written after a send succeeds, so a failed send or a
    dry-run preview never contributes a key here -- the retry of a never
    -sent letter sees the same newsletter as still unused."""
    keys = set()
    for row in history_rows or []:
        if not isinstance(row, dict):
            continue
        content = row.get('digest_content') or ''
        if not content:
            continue
        for match in _MARKER_RE.findall(content):
            match = _safe_opening_key(match)
            if match:
                keys.add(match)
    return keys


def _unused_candidates(emails, shown_keys):
    shown = set(shown_keys or [])
    out = []
    for idx, email in enumerate(emails or [], 1):
        if not isinstance(email, dict) or not is_classroom_newsletter(email):
            continue
        key = opening_key(email)
        if not key or key in shown:
            continue
        out.append((idx, email))
    return out


def unused_newsletters(emails, shown_keys):
    """Full email dicts eligible to be asked about. Flag/weekday gating
    is NOT here -- that is `should_ask_writer` / `stamp_classroom_opening_
    context` -- this is only "have I shown this one already"."""
    return [email for _idx, email in _unused_candidates(emails, shown_keys)]


def unused_newsletter_nums(emails, shown_keys):
    """1-indexed positions within `emails` eligible for citation -- what
    the writer prompt names as EMAIL N. Recomputed against whatever slice
    of emails a given model call actually sees (a chunked brief numbers
    each chunk from 1), so it never trusts a number computed elsewhere."""
    return [idx for idx, _email in _unused_candidates(emails, shown_keys)]


def should_ask_writer(email_addr, local_dt, unused):
    """True only when the flag+allowlist gate is open, it is a weekday in
    the family's own clock, and there is at least one unused classroom
    newsletter to ask about."""
    if not enabled_for(email_addr):
        return False
    if not is_opening_weekday(local_dt):
        return False
    return bool(unused)


def stamp_classroom_opening_context(user, emails, history_rows, local_dt):
    """Compute this run's eligibility once and stamp it onto a COPY of
    `user`, so `build_oneshot_prompt` (which reads `user_profile`) can
    gate the schema/rule injection on `_classroom_opening_unused`, and so
    every downstream call in this run agrees on which keys already count
    as shown. Fail-open: any error returns `user` (or {}) unchanged."""
    try:
        stamped = dict(user or {})
    except Exception:
        stamped = {}
    try:
        email_addr = stamped.get('email')
        shown = shown_keys_from_history(history_rows)
        stamped['_classroom_opening_shown'] = shown
        unused = unused_newsletters(emails, shown)
        stamped['_classroom_opening_unused'] = (
            unused if should_ask_writer(email_addr, local_dt, unused) else [])
    except Exception as e:
        print(f'[classroom-opening] stamp skipped (non-fatal): {e}')
        stamped.setdefault('_classroom_opening_shown', set())
        stamped.setdefault('_classroom_opening_unused', [])
    return stamped


def prompt_schema_and_rules(unused_nums):
    """Schema + one prompt rule for the classroom-newsletter opening, or
    ('', '') when nothing is unused -- no schema, no new rule, so a run
    with nothing eligible renders byte-identical to the feature being
    off."""
    if not unused_nums:
        return '', ''
    schema_extra = ''',
  "classroom_openings": [
    {"recap": str, "kind": "activity|logistics", "child": str,
      "source_email_num": 1, "source_subject": str, "source_quote": str,
      "photo_urls": [str]}
  ]'''
    nums_str = ', '.join(str(n) for n in unused_nums)
    verb = 'is' if len(unused_nums) == 1 else 'are'
    rule = f'''
17. CLASSROOM OPENING: EMAIL {nums_str} {verb} a classroom or teacher
    newsletter this parent has not yet had opened for her in a letter.
    Pick AT MOST ONE and write one classroom_openings entry. When it
    describes real activities, projects or lessons the kids did, write a
    warm, specific 1-2 sentence recap naming them (kind "activity"). When
    it states no real activities -- only logistics, reminders, or a
    sign-up ask -- write a short, honest note saying so instead of
    inventing one (kind "logistics"). Never invent an activity the email
    does not describe. Every concrete deadline, form, packing item or
    payment in that SAME email still becomes its own action_items row
    exactly as usual; the opening never replaces or absorbs those rows.
    child is a registered kid only when the email itself names them or
    their class/room -- leave it blank rather than guess. source_email_num
    must be exactly one of {nums_str}. source_quote is 5-12 words copied
    EXACTLY from that email's own text. photo_urls lists only image URLs
    that literally appear in that email's own text, or an empty list --
    never invent one or reuse one from a different email. Return no
    classroom_openings entry at all if none of these emails is worth
    opening with.
'''
    return schema_extra, rule


def _norm_subject(text):
    return re.sub(r'\s+', ' ', str(text or '')).strip().lower()


def _norm_quote_text(text):
    t = str(text or '').lower()
    t = re.sub(r"[^a-z0-9$%]+", ' ', t)
    return re.sub(r'\s+', ' ', t).strip()


def _quote_verified(quote, hay_parts):
    q = _norm_quote_text(quote)
    floor = _QUOTE_MIN_WITH_DIGIT if any(c.isdigit() for c in q) else _QUOTE_MIN_CHARS
    if len(q) < floor:
        return False
    for part in hay_parts:
        if part and q in _norm_quote_text(part):
            return True
    return False


def _proven_source_email(raw_row, email_list):
    """Local copy of oneshot_digest._source_email_for's index-HINT plus
    subject-PROOF resolver, kept separate to avoid a circular import
    (oneshot_digest imports this module). Same rule: an index that does
    not match the row's own claimed subject proves nothing."""
    raw_row = raw_row or {}
    if not email_list:
        return None
    want = _norm_subject(raw_row.get('source_subject'))
    if not want:
        return None
    try:
        num = int(raw_row.get('source_email_num'))
    except (TypeError, ValueError):
        num = None
    if num is not None and 1 <= num <= len(email_list):
        cand = email_list[num - 1] or {}
        have = _norm_subject(cand.get('subject'))
        if have == want or (min(len(have), len(want)) >= 12
                            and (want in have or have in want)):
            return cand
    matches = [em for em in email_list
               if isinstance(em, dict)
               and _norm_subject(em.get('subject')) == want]
    if len(matches) == 1:
        return matches[0]
    return None


def _verified_photo_urls(urls, email):
    """Only URLs that literally appear in the cited email's own text
    survive. Everything else is dropped, never invented."""
    if not urls or not isinstance(email, dict):
        return []
    haystacks = [str(email.get('body') or ''), str(email.get('raw_html') or '')]
    out = []
    for url in urls if isinstance(urls, list) else []:
        url = str(url or '').strip()
        if not url or not url.lower().startswith(('http://', 'https://')):
            continue
        if url in out:
            continue
        if any(hay and url in hay for hay in haystacks):
            out.append(url)
    return out


def _writer_child(raw_child, children):
    """Keep the writer's kid label only when it is already a registered
    name (or we have no roster to check). Never fill a blank, never swap
    one sibling for another."""
    child = str(raw_child or '').strip()
    if not child or child.lower() in ('unknown', 'none', '?', 'n/a', 'family', 'both'):
        return ''
    roster = []
    for row in children or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get('name') or '').strip()
        if name:
            roster.append(name)
    if not roster:
        return child
    lowered = child.lower()
    for name in roster:
        if name.lower() == lowered or name.split()[0].lower() == lowered:
            return name
    return ''


def attach_from_writer(parsed, data, emails, shown_keys, children=None):
    """Validate the model's `classroom_openings` claim against its own
    cited evidence and stamp `parsed['classroom_openings']` with AT MOST
    one verified entry. Fail-open: an unverifiable claim is dropped, never
    invented, and the writer's own events/action_items rows are never
    touched here."""
    if not isinstance(parsed, dict):
        return parsed
    try:
        raw_list = (data or {}).get('classroom_openings')
        if not isinstance(raw_list, list) or not raw_list:
            return parsed
        shown = set(shown_keys or [])
        for raw in raw_list:
            if not isinstance(raw, dict):
                continue
            recap = str(raw.get('recap') or '').strip()
            if not recap:
                continue
            kind = str(raw.get('kind') or '').strip().lower()
            if kind not in ('activity', 'logistics'):
                kind = 'logistics'
            source_email = _proven_source_email(raw, emails)
            if not source_email or not is_classroom_newsletter(source_email):
                continue
            key = opening_key(source_email)
            if not key or key in shown:
                continue
            quote = str(raw.get('source_quote') or '').strip()
            if not _quote_verified(quote, [
                    source_email.get('body'), source_email.get('subject'),
                    source_email.get('raw_html')]):
                continue
            photo_urls = _verified_photo_urls(raw.get('photo_urls'), source_email)
            child = _writer_child(raw.get('child'), children)
            entry = {
                'recap': recap[:600],
                'kind': kind,
                'child': child,
                'key': key,
                'gmail_id': _safe_opening_key(
                    str(source_email.get('gmail_id') or '').strip()),
                'source_subject': str(source_email.get('subject') or '').strip(),
                'source_quote': quote,
                'photo_urls': photo_urls,
            }
            parsed['classroom_openings'] = [entry]
            break
    except Exception as e:
        print(f'[classroom-opening] attach skipped (non-fatal): {e}')
    return parsed


def render_html(openings, source_url_fn, kid_pill_colors=None):
    """Email-safe block for the one approved opening. No second editorial
    pass: the recap is the writer's own words, HTML-escaped only. Returns
    '' when there is nothing to show, so a bare letter never opens with a
    blank card."""
    if not openings:
        return ''
    opening = openings[0] if isinstance(openings, list) else None
    if not isinstance(opening, dict):
        return ''
    recap = str(opening.get('recap') or '').strip()
    if not recap:
        return ''
    esc = _html.escape
    key = _safe_opening_key(opening.get('key'))
    marker = f'{MARKER_PREFIX}{key}{MARKER_SUFFIX}' if key else ''
    child = str(opening.get('child') or '').strip()
    pill = ''
    if child:
        colors = {'bg': '#EFEBE4', 'fg': '#4A4A52'}
        if kid_pill_colors:
            try:
                colors = kid_pill_colors(child) or colors
            except Exception:
                pass
        pill = (
            f'<span style="display:inline-block;padding:1px 8px;'
            f'border-radius:999px;font-size:12px;font-weight:700;'
            f'background:{colors["bg"]};color:{colors["fg"]};'
            f'margin-left:8px;vertical-align:middle;">{esc(child)}</span>')
    link_html = ''
    try:
        url = source_url_fn(
            opening.get('gmail_id') or '', opening.get('source_subject') or '')
    except Exception:
        url = ''
    if url:
        link_html = (
            '<div style="margin-top:8px;">'
            f'<a href="{esc(url)}" style="color:#4A7AE5;text-decoration:none;'
            'font-weight:700;font-size:13px;">See email</a></div>')
    photos_html = ''
    photo_urls = [str(u) for u in (opening.get('photo_urls') or []) if u]
    if photo_urls:
        links = ' · '.join(
            f'<a href="{esc(u)}" style="color:#4A7AE5;text-decoration:none;'
            'font-weight:700;font-size:13px;">See photos</a>'
            for u in photo_urls[:3])
        photos_html = f'<div style="margin-top:8px;">{links}</div>'
    return (
        f'{marker}'
        f'<div class="dn-section-heading" style="{_EYEBROW_STYLE}">'
        'From the classroom</div>'
        '<div style="font-family:Nunito,Arial,sans-serif;font-size:16px;'
        'line-height:1.55;color:#1A1A1F;margin:0 0 22px 0;padding:16px 18px;'
        'background:#FBF6EF;border-radius:12px;border:1px solid #E4DCD0;">'
        f'{esc(recap)}{pill}{photos_html}{link_html}</div>')


def render_text(openings, source_url_fn):
    """Plain-text twin. Empty list when there is nothing to show."""
    if not openings:
        return []
    opening = openings[0] if isinstance(openings, list) else None
    if not isinstance(opening, dict):
        return []
    recap = str(opening.get('recap') or '').strip()
    if not recap:
        return []
    child = str(opening.get('child') or '').strip()
    lines = ['FROM THE CLASSROOM', recap + (f' ({child})' if child else '')]
    try:
        url = source_url_fn(
            opening.get('gmail_id') or '', opening.get('source_subject') or '')
    except Exception:
        url = ''
    if url:
        lines.append('See email: ' + url)
    lines.append('')
    return lines
