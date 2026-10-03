"""Read the date off a Paperless Post card picture.

Paperless often puts When/Where only on the flyer image (Vivi, 2026-08-22:
JSON-LD startDate was blank; html2text had no Saturday). Digest 2.0 gather
fetches that one hosted jpeg and OCRs it into the body so the briefing sees
the same date a parent sees on the card.

2.0 only. Fail-soft. One image per email. Skip when the email text already
has a date. SUNSET: this stays as long as Paperless keeps dates on the card
and empty in the email words.
"""
from __future__ import annotations

import re

# Hosted card jpegs in the email HTML. Prefer the large still (xLarge/large).
_CARD_URL_RE = re.compile(
    r'https://assets\.ppassets\.com/[^\s"\'<>]+/media_asset/'
    r'jpeg_(?:xLarge|large|original)',
    re.I,
)

_INVITE_SENDER = ('paperlesspost.com',)

# "may" is a real English word, so it only counts with a day next to it.
_MONTH_DAY = re.compile(
    r'(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|'
    r'may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|'
    r'oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
    r'\.?\s+\d{1,2}'
    r'|'
    r'\d{1,2}\s+'
    r'(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|'
    r'may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|'
    r'oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)'
    r'|'
    r'\d{4}-\d{2}-\d{2}',
    re.I,
)

MAX_CARD_BYTES = 2 * 1024 * 1024
FETCH_TIMEOUT = 10


def is_invite_sender(sender):
    s = (sender or '').lower()
    return any(h in s for h in _INVITE_SENDER)


def body_already_has_date(body):
    return bool(_MONTH_DAY.search(body or ''))


def card_image_urls(raw_html):
    """Unique Paperless card jpeg URLs, largest first."""
    found = []
    seen = set()
    for m in _CARD_URL_RE.finditer(raw_html or ''):
        url = m.group(0).rstrip('.,);')
        if url in seen:
            continue
        seen.add(url)
        found.append(url)
    def _rank(u):
        low = u.lower()
        if 'jpeg_xlarge' in low:
            return 0
        if 'jpeg_large' in low:
            return 1
        return 2
    found.sort(key=_rank)
    return found


def _fetch_bytes(url, http_get=None):
    if http_get is not None:
        return http_get(url)
    import urllib.request
    req = urllib.request.Request(
        url,
        headers={
            'User-Agent': (
                'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
                'AppleWebKit/537.36 (KHTML, like Gecko) '
                'Chrome/126.0 Safari/537.36'),
            'Accept': 'image/jpeg,image/*,*/*;q=0.8',
        })
    with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
        return resp.read(MAX_CARD_BYTES + 1)


def _ocr(image_bytes, ocr=None):
    if ocr is not None:
        return ocr(image_bytes)
    import sms_media
    # No client of our own: sms_media builds the one image-read client that
    # owns its retries (SDK retries off). Handing it a stock client here
    # would stack the SDK's two retries under the reader's own policy.
    return sms_media.ocr_image(
        image_bytes, 'image/jpeg', caller='invite_card_ocr')


def augment_body_with_invite_card(body, sender='', raw_html='',
                                  http_get=None, ocr=None):
    """Append OCR'd card text when the email words have no date.

    Returns the body unchanged on any miss or error.
    """
    if not is_invite_sender(sender):
        return body
    if body_already_has_date(body):
        return body
    urls = card_image_urls(raw_html)
    if not urls:
        return body
    try:
        raw = _fetch_bytes(urls[0], http_get=http_get)
    except Exception as e:
        print(f'[invite-card] fetch skipped: {type(e).__name__}')
        return body
    if not raw or len(raw) > MAX_CARD_BYTES:
        return body
    try:
        text = (_ocr(raw, ocr=ocr) or '').strip()
    except Exception as e:
        print(f'[invite-card] OCR skipped: {type(e).__name__}')
        return body
    if not text or text.upper() == 'NONE':
        return body
    # Prepend so trim_body's 12,000-char prose cap (the attachment block has
    # its own budget) can never drop the date.
    extra = '--- INVITE CARD ---\n' + text + '\n\n'
    return extra + (body or '')
