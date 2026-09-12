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


_ROOM_RE = re.compile(r'\b(?:room|rm|class)\s*(\d{1,3})\b')
_CLASS_CODE_RE = re.compile(r'\b(\d{1,2})([a-z])\b')
_K_RE = re.compile(r'\b(pre-?k|kindergarten|k)\s*(?:room|class)\b'
                   r'|\b(?:room|class)\s*(pre-?k|kindergarten|k)\b'
                   r'|\b(pre-?k|kindergarten)\b')
_COLOR_ROOM_RE = re.compile(
    r'\b(red|blue|green|gold|yellow|purple|orange|pink|white|brown)\s*room\b')
_ORDINAL_SUFFIX_RE = re.compile(r'\d(st|nd|rd|th)\b')
_TIME_RE = re.compile(r'\b\d{1,2}:\d{2}\b')


def _classroom_identity(row):
    """Frozenset of conservative identity tokens drawn only from the
    paragraph and source_subject the row already carries -- never
    invented. Ordinals (1st/2nd/63rd) and clock times (3:10) are
    excluded so they never masquerade as a room or class code."""
    text = ' '.join((str(row.get('paragraph') or ''),
                     str(row.get('source_subject') or ''))).lower()
    # Mask ordinals and clock times so the room/class-code regexes can't
    # accidentally match their trailing digit+letter or digit:digit shapes.
    masked = _ORDINAL_SUFFIX_RE.sub('X', text)
    masked = _TIME_RE.sub('X', masked)
    tokens = set()
    for m in _ROOM_RE.finditer(masked):
        tokens.add(f'room:{m.group(1)}')
    for m in _CLASS_CODE_RE.finditer(masked):
        tokens.add(f'code:{m.group(1)}{m.group(2)}')
    for m in _K_RE.finditer(masked):
        grade = next((g for g in m.groups() if g), '')
        grade = grade.replace('-', '')
        tokens.add(f'grade:{grade}')
    for m in _COLOR_ROOM_RE.finditer(masked):
        tokens.add(f'color:{m.group(1)}')
    return frozenset(tokens)


def _identities_conflict(row_a, row_b):
    ident_a, ident_b = _classroom_identity(row_a), _classroom_identity(row_b)
    if ident_a and ident_b and ident_a.isdisjoint(ident_b):
        return True
    from row_hygiene import org_prefixes_conflict
    return org_prefixes_conflict(
        str(row_a.get('source_subject') or ''),
        str(row_b.get('source_subject') or ''))


def _conflicts_with_identified(row, group):
    """Unlabeled openings never block a later split. A new opening only
    starts (or joins) a second box when it conflicts with every member
    of the group that already named a classroom."""
    identified = [existing for existing, _ in group
                  if _classroom_identity(existing)]
    if not identified:
        return False
    return all(_identities_conflict(row, existing) for existing in identified)


def _child_key(row):
    child = str((row or {}).get('child') or '').strip()
    return child if child else 'Unknown'


def _group_for_display(fresh):
    """Group flat (row, key) openings into presentation boxes: one box
    per child by default, a second box only when an opening conflicts
    with every identified opening already in the first box. A third
    conflicting opening folds into the second box rather than opening a
    third. Never merges different children."""
    order = []
    by_child = {}
    for row, key in fresh:
        child = _child_key(row)
        if child not in by_child:
            order.append(child)
            by_child[child] = []
        by_child[child].append((row, key))

    groups = []
    for child in order:
        items = by_child[child]
        child_groups = [[items[0]]]
        for row, key in items[1:]:
            if len(child_groups) == 1:
                if _conflicts_with_identified(row, child_groups[0]):
                    child_groups.append([(row, key)])
                else:
                    child_groups[0].append((row, key))
            else:
                if _conflicts_with_identified(row, child_groups[0]):
                    child_groups[1].append((row, key))
                else:
                    child_groups[0].append((row, key))
        groups.extend(child_groups)
    return groups


def _render_group(group, user_id, base_url):
    child = 'Unknown'
    for row, _ in group:
        candidate = str(row.get('child') or '').strip()
        if candidate and candidate != 'Unknown':
            child = candidate
            break
    heading = (f'From {child}’s classroom' if child != 'Unknown'
               else 'From the classroom')

    seen_paragraphs = set()
    paragraph_htmls, paragraph_texts = [], []
    photo_urls, source_urls = [], []
    marker_html = ''
    for row, key in group:
        marker_html += receipt_marker(key)
        for url in row.get('photo_urls') or []:
            if url not in photo_urls:
                photo_urls.append(url)
        source_id = str(row.get('source_email_id') or '').strip()
        if source_id and user_id:
            try:
                from digest_sender import signed_email_url
                url = signed_email_url(base_url, user_id, source_id)
            except Exception:
                url = ''
            if url and url not in source_urls:
                source_urls.append(url)
        paragraph = str(row.get('paragraph') or '').strip()
        norm = _norm(paragraph)
        if not paragraph or norm in seen_paragraphs:
            continue
        seen_paragraphs.add(norm)
        paragraph_htmls.append(paragraph)
        paragraph_texts.append(paragraph)

    links = []
    for url in photo_urls:
        links.append(('See the classroom photos', url))
    for url in source_urls:
        links.append(('See the teacher’s email', url))
    link_html = ' &middot; '.join(
        f'<a href="{html.escape(url, quote=True)}" style="color:#4A7AE5;'
        f'text-decoration:none;font-weight:700;">{html.escape(label)}</a>'
        for label, url in links)

    paragraph_divs = ''.join(
        (f'<div style="font-family:Fraunces,Georgia,serif;font-size:20px;'
         f'line-height:1.35;{"margin-top:10px;" if idx else ""}">'
         f'{html.escape(paragraph)}</div>')
        for idx, paragraph in enumerate(paragraph_htmls))

    block_html = (
        marker_html
        + '<div data-dn-classroom-opening="1" style="margin:24px 0 26px;'
          'padding:18px 20px;background:#FDF8F3;border-left:3px solid #E8726A;'
          'font-family:Nunito,Arial,sans-serif;color:#2A2A33;">'
        + f'<div style="font-size:12px;font-weight:800;color:#E8726A;'
          f'letter-spacing:1.5px;text-transform:uppercase;margin-bottom:7px;">'
          f'{html.escape(heading)}</div>'
        + paragraph_divs
        + (f'<div style="margin-top:10px;font-size:12px;">{link_html}</div>'
           if link_html else '') + '</div>')

    text_links = ' | '.join(f'{label}: {url}' for label, url in links)
    block_text = (heading + '\n' + '\n\n'.join(paragraph_texts)
                  + (f'\n{text_links}' if text_links else ''))
    return block_html, block_text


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
    groups = _group_for_display(chosen)
    blocks, texts = [], []
    for group in groups:
        block_html, block_text = _render_group(group, user_id, base_url)
        blocks.append(block_html)
        texts.append(block_text)
    return {'html': ''.join(blocks), 'text': '\n\n'.join(texts)}


def render_html(parsed, db, user_id, base_url, frozen=None):
    return (frozen or freeze_for_send(parsed, db, user_id, base_url))['html']


def render_text(parsed, db, user_id, base_url, frozen=None):
    return (frozen or freeze_for_send(parsed, db, user_id, base_url))['text']
