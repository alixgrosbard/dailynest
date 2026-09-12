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
