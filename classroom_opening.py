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
    r'\b(wonderful|great job|excited|settling in|classmates|'
    r'introduce(?:d)? (?:themselves|himself|herself)|'
    r'start[- ]of[- ]year reminders?|start(?:ed|ing)? the year together|'
    r'sent an? (?:friday )?update)\b',
    re.IGNORECASE)

# Thin welcome / gallery pointer: not class life and not an ask.
# "Send two photos" is a request and is not matched here.
_THIN_CONTEXT_RE = re.compile(
    r'\b(welcomed families|welcome(?:d)? (?:the )?(?:families|parents)|'
    r'posted (?:photos?|pictures?) (?:to|in|on) (?:the )?(?:class(?:room)? )?(?:gallery|album)|'
    r'shared (?:a )?(?:class )?photo gallery|'
    r'photos? (?:are|were) posted|'
    r'gallery[- ]posted)\b',
    re.IGNORECASE)

_KID_NAME_WORD_RE = re.compile(r"\b[A-Z][a-z]+(?:['’]s)?\b")

# "Read the newsletter" is a pointer. "Read Pete the Cat" / "read a story"
# is a recap. The pointer gate below already refuses newsletter/email/app
# targets when nothing else useful is present.
_READ_LEARNING_RE = re.compile(
    r'\bread\s+(?!the\s+(?:newsletter|email|update|app|message)\b)\S+',
    re.IGNORECASE)

# Housekeeping that can contain a learning verb ("practicing routines",
# "talking about support") without being class life. Strip before scoring.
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

_LEARNING_VERB_RE = re.compile(
    r'\b(made|make|making|explored|explore|exploring|practiced|practice|'
    r'practicing|planted|plant|planting|painted|paint|painting|drew|drawn|'
    r'draws?|wrote|written|writes?|writing|sang|sing|sings|singing|'
    r'counted|count|counting|measured|measure|measuring|discussed|discuss|'
    r'discussing|studied|study|studies|studying|built|build|builds|'
    r'building|created|create|creates|creating|finished|finish|finishes|'
    r'finishing|presented|present|presents|presenting|found|talked|talk|'
    r'talking|played|play|plays|playing)\b',
    re.IGNORECASE)

_LEARNING_PHRASE_RE = re.compile(
    r"wash(?:ed|ing)?\s+(?:their |his |her |)?hands|art table|"
    r'placemats?|paint sticks?|sun prints?|circle time|story time|'
    r'morning circle|outdoor play',
    re.IGNORECASE)

# Named class-life work: an investigation, a focus question, a dated
# commemoration. These keep a recap even when the sentence uses no
# learning verb and also mentions classmates.
_CLASS_LIFE_NOUN_RE = re.compile(
    r'\binvestigation\b|'
    r'\b(?:focus|essential) question\b|'
    r'\bcurriculum\b|\bunit\b|'
    r'\b9/?11\b|\bseptember 11\b|\banniversary\b|'
    r'\b(?:class|community) talks\b',
    re.IGNORECASE)

_LOGISTICS_PHRASE_RE = re.compile(
    r'picture day|no school|early dismissal|dismissal|field trip|'
    r'\blibrary\b|permission (?:slip|form)|\bform\b|\bsnack\b|'
    r'water bottle|\bshoes\b|\bsweater\b|\blocker\b|\bintake\b|'
    r'\bconfirm\b|\bwear\b|\bbring\b|\bpack\b|\breturn(?:ed|ing)?\b|'
    r'\bdue\b|\bcancell?ed\b|\bdelayed\b|\bschedule\b|'
    r'send (?:two )?photos|upload (?:two )?photos|two photos|'
    r'\bcontact\b|email the (?:teacher|class|room|parents?)|'
    r'classroom (?:email|phone)|reply to the (?:teacher|class)',
    re.IGNORECASE)

_TIME_PATTERN_RE = re.compile(
    r'\b\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?\b|\b\d+-minute\b', re.IGNORECASE)


def _has_learning(text):
    scored = _HOUSEKEEPING_RE.sub(' ', text)
    return bool(_READ_LEARNING_RE.search(scored) or _LEARNING_VERB_RE.search(scored)
                or _LEARNING_PHRASE_RE.search(scored)
                or _CLASS_LIFE_NOUN_RE.search(scored))


def _has_useful_logistics(text):
    return bool(_LOGISTICS_PHRASE_RE.search(text) or _TIME_PATTERN_RE.search(text))


def paragraph_is_useful(paragraph, quote='', source_body=''):
    """True when the opening is a real recap or useful logistics, not empty meta.

    Conservative on purpose: when in doubt this keeps the row rather than
    dropping a real fact. `quote`/`source_body` are accepted for future use
    but the decision never requires token overlap with the quote — a
    paraphrase of a proven quote is still a fact.
    """
    text = str(paragraph or '').strip()
    if not text:
        return False
    if _NO_RECAP_RE.search(text):
        return False
    if (_POINTER_VERB_RE.search(text) and _POINTER_TARGET_RE.search(text)
            and not (_has_learning(text) or _has_useful_logistics(text))):
        return False
    stripped = _KID_NAME_WORD_RE.sub('', text)
    if (_FLUFF_ONLY_RE.search(stripped)
            and not (_has_learning(text) or _has_useful_logistics(text))):
        return False
    remainder = _THIN_CONTEXT_RE.sub(' ', text)
    if (_THIN_CONTEXT_RE.search(text)
            and not (_has_learning(remainder) or _has_useful_logistics(remainder))):
        return False
    return _has_learning(text) or _has_useful_logistics(text)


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
        heading = (f'From {child}’s classroom' if child != 'Unknown'
                   else 'From the classroom')
        entries, text_entries = [], []
        for index, (row, key) in enumerate(group):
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
            paragraph_html = (
                f'<div style="font-family:Fraunces,Georgia,serif;font-size:20px;'
                f'line-height:1.35;">{html.escape(paragraph)}</div>'
                + (f'<div style="margin-top:10px;font-size:12px;">{link_html}</div>'
                   if link_html else ''))
            if len(group) == 1:
                entries.append(paragraph_html)
            else:
                spacing = ('border-top:1px solid #E4DCD0;padding-top:14px;'
                           'margin-top:14px;' if index else '')
                entries.append(receipt_marker(key)
                               + f'<div style="{spacing}">{paragraph_html}</div>')
            text_links = ' | '.join(f'{label}: {url}' for label, url in links)
            text_entries.append(paragraph + (f'\n{text_links}' if text_links else ''))
        prefix = receipt_marker(group[0][1]) if len(group) == 1 else ''
        blocks.append(
            prefix + '<div data-dn-classroom-opening="1" style="margin:24px 0 26px;'
              'padding:18px 20px;background:#FDF8F3;border-left:3px solid #E8726A;'
              'font-family:Nunito,Arial,sans-serif;color:#2A2A33;">'
            + f'<div style="font-size:12px;font-weight:800;color:#E8726A;'
              f'letter-spacing:1.5px;text-transform:uppercase;margin-bottom:7px;">'
              f'{html.escape(heading)}</div>'
            + ''.join(entries) + '</div>')
        texts.append(heading + '\n' + '\n\n'.join(text_entries))
    return {'html': ''.join(blocks), 'text': '\n\n'.join(texts)}


def render_html(parsed, db, user_id, base_url, frozen=None):
    return (frozen or freeze_for_send(parsed, db, user_id, base_url))['html']


def render_text(parsed, db, user_id, base_url, frozen=None):
    return (frozen or freeze_for_send(parsed, db, user_id, base_url))['text']
