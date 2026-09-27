"""Source-proven, delivery-consumed classroom newsletter openings.

SUNSET: retire CLASSROOM_OPENINGS_ENABLED after two clean school weeks with
no replayed opening, wrong-child attribution, or missing normal action row.
"""
import hashlib
import html
import os
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse


_MARKER_RE = re.compile(r'<!--dn-classroom-opening:([a-f0-9]{64})-->')
_URL_RE = re.compile(r'https://[^\s<>"\']+')

# Pointer-only phrasing: a verb telling the parent to go read something,
# aimed at the newsletter/app/inbox itself rather than at a fact.
_POINTER_VERB_RE = re.compile(
    r'\b(read|see|check|open|click|view|look)\b', re.IGNORECASE)
_POINTER_TARGET_RE = re.compile(
    r'\b(newsletter|update|email|message|app|link|here)\b', re.IGNORECASE)

# Explicit meta-commentary about a missing recap. The writer prompt now
# forbids this phrasing outright; this is a backstop for whatever slips
# through anyway.
_NO_RECAP_RE = re.compile(
    r'rather than a learning recap|there was no recap|'
    r'no recap of what the children learned|no learning recap',
    re.IGNORECASE)

# Fluff-only phrasing: a good/wonderful day, meeting-the-teachers small talk,
# with nothing a parent could act on or remember.
_FLUFF_ONLY_RE = re.compile(
    r'\b(wonderful|fantastic|amazing|awesome|terrific|lovely|'
    r'great (?:job|start|day|week)|excited|settling in|classmates|'
    r'introduce(?:d)? (?:themselves|himself|herself)|'
    r'start[- ]of[- ]year reminders?|start(?:ed|ing)? the year together|'
    r'sent an? (?:friday )?update|'
    r'have an? (?:wonderful|great|fantastic|lovely) \w+)\b',
    re.IGNORECASE)

# Thin welcome / gallery pointer: not class life and not an ask.
# "Send two photos" is a request and is not matched here.
_THIN_CONTEXT_RE = re.compile(
    r'\b(welcomed families|welcome(?:d)? (?:the )?(?:families|parents)|'
    r'welcome back|'
    r'(?:cannot|can[\'’]t) wait to see everyone|'
    r'posted (?:photos?|pictures?) (?:to|in|on) (?:the )?(?:class(?:room)? )?(?:gallery|album)|'
    r'shared (?:a )?(?:class )?photo gallery|'
    r'photos? (?:are|were) posted|'
    r'gallery[- ]posted)\b',
    re.IGNORECASE)

# Logistics-only: an ask-list (dismissal-plan confirmation, intake booking)
# with no fact about the child's day. Real logistics ("Picture Day is
# Thursday. Wear a blue shirt.", "Library books are due Monday.") are left
# alone here — those are informational facts, not a bare intake/dismissal
# admin ask, and clear the block below on their own content.
_LOGISTICS_ONLY_RE = re.compile(
    r'\bintake\b|\bdismissal plan\b|\bpermanent dismissal\b',
    re.IGNORECASE)

_KID_NAME_WORD_RE = re.compile(r"\b[A-Z][a-z]+(?:['’]s)?\b")

# Housekeeping that reads as boilerplate small talk even when it contains a
# learning-shaped verb ("practicing routines", "talking about support").
_HOUSEKEEPING_RE = re.compile(
    r'\b(?:off to a )?(?:great|wonderful) start\b|'
    r'\b(?:wonderful|great) job\b|'
    r'\b(?:learning|practicing|practice) (?:the )?(?:classroom )?routines\b|'
    r'\bsummer catch[- ]up\b|'
    r'\bcatch(?:ing)? up (?:from|after) (?:the )?summer\b|'
    r'\btalk(?:ed|ing)? about (?:how to )?(?:encourage|support)\b|'
    r'\bencourage (?:and|&) support\b|'
    r'\bgrow in (?:math|reading|writing)\b|'
    r'\bsettling in\b',
    re.IGNORECASE)


# The five drop shapes. A paragraph that matches none of these is kept
# outright — real class life ("We learned about the life cycle of
# butterflies this week.") does not have to hit an allowlisted verb or
# phrase any more. A paragraph that DOES match one of these only drops when
# there is nothing substantive left over (see `_has_substantive_remainder`).
_DROP_SHAPE_RES = (
    _NO_RECAP_RE, _FLUFF_ONLY_RE, _HOUSEKEEPING_RE, _THIN_CONTEXT_RE,
    _LOGISTICS_ONLY_RE,
)

# Generic connective/boilerplate/fluff words that say nothing on their own
# about a specific child's day — stripped before counting content words.
# Deliberately broad: this only ever runs on a paragraph that already
# matched one of the drop shapes above, so being generous here just means
# a real fact ("southwest side of 63rd Street", "a hamster named Pickles")
# still has to survive on its own remaining words.
_FILLER_WORDS = {
    'a', 'an', 'the', 'to', 'of', 'in', 'on', 'at', 'is', 'are', 'was',
    'were', 'be', 'been', 'being', 'and', 'or', 'but', 'so', 'for', 'with',
    'without', 'as', 'by', 'from', 'that', 'this', 'these', 'those', 'it',
    'its', 'they', 'their', 'them', 'we', 'our', 'us', 'you', 'your', 'he',
    'she', 'his', 'her', 'him', 'not', 'no', 'have', 'has', 'had', 'will',
    'would', 'can', 'could', 'should', 'may', 'might', 'do', 'does', 'did',
    'what', 'who', 'whom', 'which', 'when', 'where', 'why', 'how', 'all',
    'any', 'some', 'more', 'most', 'much', 'many', 'if', 'then', 'than',
    'too', 'very', 'just', 'also', 'still', 'yet', 'each', 'other', 'used',
    'about', 'after', 'before',
    # classroom boilerplate that names no specific fact by itself
    'class', 'classroom', 'classes', 'school', 'teacher', 'teachers',
    'student', 'students', 'room', 'grade', 'kid', 'kids', 'child',
    'children', 'family', 'families', 'parent', 'parents', 'kindergarten',
    'prek', 'gallery', 'photo', 'photos', 'pictures', 'album', 'plan',
    'said', 'wrote', 'shared',
    # time words that carry no fact by themselves
    'week', 'weeks', 'weekend', 'day', 'days', 'year', 'years', 'month',
    'months', 'today', 'tomorrow', 'monday', 'tuesday', 'wednesday',
    'thursday', 'friday', 'saturday', 'sunday', 'minute', 'minutes',
    # thin-welcome / fluff connective tissue
    'welcome', 'welcomed', 'back', 'start', 'started', 'starting',
    'together', 'first', 'second', 'cannot', "can't", 'wait', 'everyone',
    'return', 'returning', 'already', 'thanks', 'thank', 'here', 'great',
    'wonderful', 'fantastic', 'amazing', 'awesome', 'terrific', 'lovely',
    'fun', 'nice', 'good', 'excited', 'job', 'settling', 'absolutely',
    'really', 'totally', 'completely', 'support', 'routines', 'work',
    'two', 'one', 'three', 'few',
    # generic ask verbs that only point at a to-do row, not a fact
    'please', 'send', 'book', 'confirm', 'ask', 'asked', 'anyone',
}

# Two, not four: every known-empty shape leaves zero content words, while a
# short real recap wrapped in one excited word ("We had a great day at the
# pumpkin patch") leaves two or three. Four dropped those.
_MIN_CONTENT_WORDS = 2
_MIN_CONTENT_WORDS_AFTER_NO_RECAP = 4
_CONTENT_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z'-]*")


def _has_substantive_remainder(text):
    """After stripping every drop-shape match, kid/proper names, and filler
    words, is there enough left to call this a real fact?"""
    stripped = text
    for pattern in (_NO_RECAP_RE, _FLUFF_ONLY_RE, _HOUSEKEEPING_RE,
                    _THIN_CONTEXT_RE, _LOGISTICS_ONLY_RE,
                    _POINTER_VERB_RE, _POINTER_TARGET_RE):
        stripped = pattern.sub(' ', stripped)
    stripped = _KID_NAME_WORD_RE.sub(' ', stripped)
    content = 0
    for token in _CONTENT_TOKEN_RE.findall(stripped):
        word = token.strip("'-’").lower()
        if len(word) >= 3 and word not in _FILLER_WORDS:
            content += 1
    # A paragraph that says outright there was no recap is meta by
    # definition; its leftover words ("share", "learned") describe the
    # missing recap, not a fact, so it needs the stricter bar.
    needed = (_MIN_CONTENT_WORDS_AFTER_NO_RECAP if _NO_RECAP_RE.search(text)
              else _MIN_CONTENT_WORDS)
    return content >= needed


def paragraph_is_useful(paragraph, quote='', source_body=''):
    """True unless the opening is one of the five known-empty shapes with
    nothing else in it: empty/meta commentary about a missing recap,
    pointer-only phrasing, fluff/housekeeping-only small talk, a thin
    welcome or gallery-posted notice, or a logistics-only ask list.

    Conservative on purpose: when in doubt this keeps the row rather than
    dropping a real fact. A paragraph is dropped only when it matches one
    of those shapes AND has no other substantive content once the matched
    fluff/pointer/logistics/kid-name/filler words are removed. Anything
    else — including a plain recap sentence that hits none of these shapes
    — is kept outright. `quote`/`source_body` are accepted for future use
    but the decision never requires token overlap with the quote — a
    paraphrase of a proven quote is still a fact.
    """
    text = str(paragraph or '').strip()
    if not text:
        return False
    looks_thin = (
        any(pattern.search(text) for pattern in _DROP_SHAPE_RES)
        or (_POINTER_VERB_RE.search(text) and _POINTER_TARGET_RE.search(text)))
    if not looks_thin:
        return True
    return _has_substantive_remainder(text)


def enabled():
    return os.getenv('CLASSROOM_OPENINGS_ENABLED', '0').strip().lower() in {
        '1', 'true', 'yes', 'on'}


def _norm(value):
    return ' '.join(str(value or '').strip().lower().split())


def _safe_https_urls(values):
    out = []
    for value in values or []:
        value = str(value or '').strip()
        try:
            parsed = urlparse(value)
        except Exception:
            continue
        if parsed.scheme != 'https' or not parsed.netloc or value in out:
            continue
        out.append(value)
    return out[:4]


def resolve_candidates(candidates, emails, child_names):
    """Bind writer output to the exact writer-visible source slice."""
    if not enabled():
        return []
    emails = [row for row in (emails or []) if isinstance(row, dict)]
    roster = {_norm(name): str(name).strip() for name in child_names or []}
    resolved = []
    for raw in candidates or []:
        if not isinstance(raw, dict):
            continue
        paragraph = str(raw.get('paragraph') or '').strip()
        quote = str(raw.get('source_quote') or '').strip()
        subject = str(raw.get('source_subject') or '').strip()
        if not paragraph or len(quote) < 12 or not subject:
            continue
        if not paragraph_is_useful(paragraph, quote=quote):
            continue
        quote_norm = _norm(quote)
        try:
            hinted = int(raw.get('source_email_num'))
        except (TypeError, ValueError):
            hinted = 0
        if isinstance(raw.get('source_email_num'), bool) or hinted <= 0:
            continue
        if hinted > len(emails):
            continue
        source = emails[hinted - 1]
        source_body = str(source.get('body') or source.get('snippet') or '')
        if (quote_norm not in _norm(source_body)
                or _norm(source.get('subject')) != _norm(subject)):
            continue
        gid = str(source.get('gmail_id') or source.get('id') or '').strip()
        if not gid:
            continue
        received = _source_time(source)
        if received is None:
            continue
        child = roster.get(_norm(raw.get('child')), 'Unknown')
        source_urls = {url.rstrip('.,);]') for url in _URL_RE.findall(source_body)}
        safe_photos = [url for url in _safe_https_urls(raw.get('photo_urls'))
                       if url in source_urls]
        resolved.append({
            'paragraph': paragraph,
            'child': child,
            'source_subject': subject,
            'source_email_id': gid,
            'source_mailbox': str(source.get('mailbox') or
                                  source.get('account_email') or '').strip().lower(),
            'source_quote': quote,
            'source_received_at': received.isoformat(),
            'photo_urls': safe_photos,
        })
    return resolved


def source_key(user_id, opening):
    identity = '\0'.join((str(user_id or ''),
                          _norm(opening.get('source_mailbox')),
                          str(opening.get('source_email_id') or '').strip()))
    return hashlib.sha256(identity.encode('utf-8')).hexdigest()


def receipt_marker(key):
    return f'<!--dn-classroom-opening:{key}-->'


def receipt_keys(content):
    return set(_MARKER_RE.findall(content or ''))


def _parse_time(value):
    if isinstance(value, datetime):
        dt = value
    elif value is None or value == '':
        return None
    else:
        raw = str(value).strip()
        try:
            if raw.isdigit() and len(raw) >= 12:
                dt = datetime.fromtimestamp(int(raw) / 1000, tz=timezone.utc)
            else:
                dt = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        except Exception:
            try:
                dt = parsedate_to_datetime(raw)
            except Exception:
                return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _source_time(source):
    for field in ('internalDate', 'internal_date', 'received_at', 'date'):
        parsed = _parse_time(source.get(field))
        if parsed is not None:
            return parsed
    return None


def _choose(parsed, db, user_id, now=None):
    rows = [row for row in (parsed or {}).get('_classroom_openings', [])
            if isinstance(row, dict) and row.get('source_email_id')]
    if not enabled() or not rows:
        return None
    keys = [source_key(user_id, row) for row in rows]
    try:
        seen = db.get_classroom_opening_receipts(user_id, keys) if db else set()
    except Exception:
        return None
    current = _parse_time(now) or datetime.now(timezone.utc)
    cutoff = current - timedelta(days=7)
    fresh, emitted = [], set()
    for row, key in zip(rows, keys):
        received = _parse_time(row.get('source_received_at'))
        if (key in (seen or set()) or key in emitted or received is None
                or received <= cutoff or received > current):
            continue
        emitted.add(key)
        fresh.append((row, key))
    return fresh


def freeze_for_send(parsed, db, user_id, base_url, now=None):
    chosen = _choose(parsed, db, user_id, now=now)
    if not chosen:
        return {'html': '', 'text': ''}
    blocks, texts = [], []
    groups = []
    group_indexes = {}
    for row, key in chosen:
        child = str(row.get('child') or 'Unknown').strip() or 'Unknown'
        group_key = _norm(child)
        if group_key not in group_indexes:
            group_indexes[group_key] = len(groups)
            groups.append((child, []))
        groups[group_indexes[group_key]][1].append((row, key))
    for child, group in groups:
        # One paragraph per kid, at most (founder 2026-09-26). The newest
        # update is the one kept, since the end-of-week recap is usually
        # the last classroom email. The older ones are superseded: their
        # receipt markers still ride along so they never replay tomorrow.
        row, key = max(group, key=lambda pair: _parse_time(
            pair[0].get('source_received_at')))
        markers = ''.join(receipt_marker(k) for k in
                          [key] + [k for _, k in group if k != key])
        heading = (f'From {child}’s classroom' if child != 'Unknown'
                   else 'From the classroom')
        paragraph = str(row.get('paragraph') or '').strip()
        source_id = str(row.get('source_email_id') or '').strip()
        source_url = ''
        if source_id and user_id:
            try:
                from digest_sender import signed_email_url
                source_url = signed_email_url(base_url, user_id, source_id)
            except Exception:
                source_url = ''
        links = []
        if row.get('photo_urls'):
            links.append(('See the classroom photos', row['photo_urls'][0]))
        if source_url:
            links.append(('See the teacher’s email', source_url))
        link_html = ' &middot; '.join(
            f'<a href="{html.escape(url, quote=True)}" style="color:#4A7AE5;'
            f'text-decoration:none;font-weight:700;">{html.escape(label)}</a>'
            for label, url in links)
        blocks.append(
            markers + '<div data-dn-classroom-opening="1" style="margin:24px 0 26px;'
              'padding:18px 20px;background:#FDF8F3;border-left:3px solid #E8726A;'
              'font-family:Nunito,Arial,sans-serif;color:#2A2A33;">'
            + f'<div style="font-size:12px;font-weight:800;color:#E8726A;'
              f'letter-spacing:1.5px;text-transform:uppercase;margin-bottom:7px;">'
              f'{html.escape(heading)}</div>'
            + f'<div style="font-family:Fraunces,Georgia,serif;font-size:20px;'
              f'line-height:1.35;">{html.escape(paragraph)}</div>'
            + (f'<div style="margin-top:10px;font-size:12px;">{link_html}</div>'
               if link_html else '')
            + '</div>')
        text_links = ' | '.join(f'{label}: {url}' for label, url in links)
        texts.append(heading + '\n' + paragraph
                     + (f'\n{text_links}' if text_links else ''))
    return {'html': ''.join(blocks), 'text': '\n\n'.join(texts)}


def render_html(parsed, db, user_id, base_url, frozen=None):
    return (frozen or freeze_for_send(parsed, db, user_id, base_url))['html']


def render_text(parsed, db, user_id, base_url, frozen=None):
    return (frozen or freeze_for_send(parsed, db, user_id, base_url))['text']
