"""Narrow admission checks for explicit source-backed schedule amendments."""

import html
import re
from datetime import datetime


class _AmendmentProof(str):
    pass


# JSON-safe like the source-binding markers; identity only survives this run.
SOURCE_BACKED_AMENDMENT_PROOF = _AmendmentProof('source-backed-amendment')

_TIME = r'(?P<%s>\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?))'
_AMENDMENT = re.compile(
    r'\b(?:amended|changed|moved)\s+(?:kick\s*-?\s*off|kickoff|start)'
    r'(?:\s+time)?\s+(?:to|of|is now)\s*' + _TIME % 'new'
    + r'\s*(?:[-–—]|but|instead of)\s*(?:not|instead of|was)\s*'
    + _TIME % 'old' + r'\b', re.I)
_NOISE = {
    'a', 'an', 'and', 'at', 'for', 'game', 'in', 'of', 'the', 'vs',
}
_UNCERTAIN_AMENDMENT = re.compile(
    r'\b(?:might|may|maybe|proposed|tentative|could|would)\b', re.I)


def strip_quoted_tail(body):
    """Keep current-message prose; a quoted earlier message is not a change."""
    text = html.unescape(str(body or ''))
    quote = re.search(r'<blockquote\b', text, re.I)
    if quote:
        text = text[:quote.start()]
    try:
        from oneshot_shared_utils import _quoted_block_decision
        _kept, _quoted, text = _quoted_block_decision(text)
    except Exception:
        pass
    text = re.sub(r'<br\s*/?>', '\n', text, flags=re.I)
    text = re.sub(r'<[^>]+>', ' ', text)
    kept = []
    for line in text.replace('\xa0', ' ').splitlines():
        if line.lstrip().startswith('>'):
            break
        if re.match(r'^\s*On .+ wrote:\s*$', line, re.I):
            break
        kept.append(line)
    return '\n'.join(kept)


def _amendment_sentence(text, match):
    """Return the sentence containing the candidate amendment."""
    start = max(text.rfind(mark, 0, match.start())
                for mark in ('.', '!', '?', '\n')) + 1
    ends = [text.find(mark, match.end())
            for mark in ('.', '!', '?', '\n')]
    end = min(value for value in ends if value >= 0) if any(
        value >= 0 for value in ends) else len(text)
    return text[start:end + 1]


def clock(value):
    raw = re.sub(r'\s+', ' ', str(value or '').strip().lower()).replace('.', '')
    raw = re.sub(r'(?<=\d)(am|pm)$', r' \1', raw)
    for fmt in ('%I:%M %p', '%I %p', '%H:%M', '%H:%M:%S'):
        try:
            sample = raw.upper() if '%p' in fmt else raw
            return datetime.strptime(sample, fmt).strftime('%H:%M')
        except ValueError:
            pass
    return ''


def explicit_old_to_new(body):
    """Return the only explicit amended start-time pair, else None."""
    body = strip_quoted_tail(body)
    matches = list(_AMENDMENT.finditer(body))
    if len(matches) != 1:
        return None
    sentence = _amendment_sentence(body, matches[0])
    if '?' in sentence or _UNCERTAIN_AMENDMENT.search(sentence):
        return None
    new, old = clock(matches[0].group('new')), clock(matches[0].group('old'))
    if not new or not old or new == old:
        return None
    return old, new, body


def names_day(body, day):
    """The source must name the row's exact calendar day."""
    try:
        date = datetime.strptime(str(day or '')[:10], '%Y-%m-%d')
    except ValueError:
        return False
    text = str(body or '').casefold()
    iso = re.findall(r'(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)', text)
    numeric = re.findall(
        r'(?<!\d)(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?(?!\d)', text)
    named = re.findall(
        r'\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|'
        r'jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|'
        r'dec(?:ember)?)\.?\s+(\d{1,2})(?:st|nd|rd|th)?'
        r'(?:\s*,?\s*(\d{4}))?\b', text)
    months = {name: number for number, name in enumerate(
        ('january', 'february', 'march', 'april', 'may', 'june', 'july',
         'august', 'september', 'october', 'november', 'december'), 1)}
    found = set()
    for year, month, number in iso:
        found.add((int(year), int(month), int(number)))
    for month, number, year in numeric:
        if year and len(year) != 4:
            return False
        found.add((int(year) if year else date.year, int(month), int(number)))
    for month, number, year in named:
        full = next((name for name in months if name.startswith(month[:3])), '')
        if full:
            found.add((int(year) if year else date.year,
                       months[full], int(number)))
    return found == {(date.year, date.month, date.day)}


def has_identity_phrase(title, body):
    """Require one exact three-word identifying phrase from title to source."""
    tokens = [token for token in re.findall(r"[a-z0-9]+", str(title or '').casefold())
              if token not in _NOISE]
    hay = ' '.join(re.findall(r"[a-z0-9]+", str(body or '').casefold()))
    for width in range(min(6, len(tokens)), 2, -1):
        for start in range(len(tokens) - width + 1):
            phrase = ' '.join(tokens[start:start + width])
            if re.search(r'(?<!\w)' + re.escape(phrase) + r'(?!\w)', hay):
                return True
    return False


def has_all_identity_tokens(title, body):
    """An amendment must retain every meaningful stored-title token."""
    tokens = [token for token in re.findall(r"[a-z0-9]+", str(title or '').casefold())
              if token not in _NOISE]
    hay = set(re.findall(r"[a-z0-9]+", str(body or '').casefold()))
    return len(tokens) >= 3 and all(token in hay for token in tokens)
