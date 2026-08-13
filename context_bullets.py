"""Turn a row's own words into scannable context bullets.

Gold: the Ethical Culture Welcome Picnic. The email says
"Dear Pre-K and Kindergarten Families, Tuesday September 8 5-6:30pm
Sheep Meadow" and never "Lucie." A calendar a parent trusts shows
those facts as bullets, plus "Possibly for: Lucie" when the grade
band uniquely names one roster kid and the pill is blank.

We already render context (the why / description line). This module
does not add a new surface. It splits that line into the facts that
were already in it.

Does not invent. When / where / who are substrings of this item.
"Possibly for" is the same unique-grade-band helper the clue door
already uses. Shared school is not a clue.

Flag CONTEXT_BULLETS_ENABLED, default OFF, read at call time.
OFF = the renderer never calls extract (byte-identical).
Sunset: retire once ON two clean weeks with picnic-class rows
showing when/where/who and no rise in a wrong "Possibly for",
then this is the default path and CAMP_LOGISTICS_BULLETS stays
the camp-wall fallback.
"""
from __future__ import annotations

import re

from user_config import env_flag

_GENERIC_PILLS = frozenset({'', 'family', 'unknown', 'both', 'none'})

_WHEN_RE = re.compile(
    r'\b(?:Mon(?:day)?|Tue(?:sday)?|Wed(?:nesday)?|Thu(?:rsday)?|'
    r'Fri(?:day)?|Sat(?:urday)?|Sun(?:day)?)'
    r'(?:\s+(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|'
    r'Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|'
    r'Nov(?:ember)?|Dec(?:ember)?))'
    r'(?:\s+\d{1,2}(?:st|nd|rd|th)?)?'
    r'(?:,?\s+\d{1,2}(?::\d{2})?(?:\s*[-–]\s*\d{1,2}(?::\d{2})?)?'
    r'\s*(?:a\.?m\.?|p\.?m\.?))?',
    re.IGNORECASE,
)

_PLACE_RE = re.compile(
    r'\b((?:[A-Z][A-Za-z]+(?:\s+|[\'’])){0,3}'
    r'(?:Meadow|Park|Gym|Field|Hall|Playground|Library|Auditorium|'
    r'Lawn|Garden|Yard|Pool|Stadium|Theater|Theatre|Classroom|'
    r'Cafeteria|Gymnasium|Pavilion|Plaza))\b'
)

_AUDIENCE_RE = re.compile(
    r'\bdear\s+((?:(?!dear\b)[^.,\n])+?\s+families)\b',
    re.IGNORECASE,
)


def enabled() -> bool:
    return env_flag('CONTEXT_BULLETS_ENABLED', default_on=False)


def _blob(item: dict, why: str = '') -> str:
    parts = [
        why,
        str((item or {}).get('_why') or ''),
        str((item or {}).get('description') or ''),
        str((item or {}).get('title') or (item or {}).get('task') or ''),
        str((item or {}).get('source_subject') or ''),
    ]
    return ' '.join(p for p in parts if isinstance(p, str) and p.strip())


def _current_pill(item: dict) -> str:
    raw = ((item or {}).get('child')
           or (item or {}).get('child_name') or '')
    return str(raw).strip().lower()


def _tidy_when(raw: str) -> str:
    s = re.sub(r'\s+', ' ', (raw or '').strip())
    s = re.sub(r'\s+[-–]\s+', '-', s)
    return s


def _tidy_audience(raw: str) -> str:
    s = re.sub(r'\s+', ' ', (raw or '').strip())
    s = s.rstrip(' .')
    if s.lower() in ('families', 'family'):
        return ''
    if s and s[0].isalpha():
        s = s[0].upper() + s[1:]
    return s


def extract_context_bullets(item: dict, why: str = '',
                            children=None) -> list[str]:
    """Return 0+ grounded bullets. Caller decides whether >= 2 is enough
    to replace the paragraph. Fail-open to []."""
    if not isinstance(item, dict):
        return []
    try:
        text = _blob(item, why)
        if not text.strip():
            return []
        out: list[str] = []
        seen: set[str] = set()

        def _add(line: str) -> None:
            t = (line or '').strip()
            if not t:
                return
            key = t.lower()
            if key in seen:
                return
            seen.add(key)
            out.append(t)

        when = _WHEN_RE.search(text)
        if when:
            _add(_tidy_when(when.group(0)))

        place = _PLACE_RE.search(text)
        if place:
            _add(place.group(1).strip())

        aud = _AUDIENCE_RE.search(text)
        if aud:
            _add(_tidy_audience(aud.group(1)))

        pill = _current_pill(item)
        if pill in _GENERIC_PILLS and children:
            from clue_attribution import unique_kid_from_grade_band
            kid = unique_kid_from_grade_band(text, children)
            if kid:
                first = kid.split(',')[0].split()[0]
                title = str(item.get('title') or item.get('task') or '')
                if first.lower() not in title.lower():
                    _add(f'Possibly for: {first}')
        return out
    except Exception:
        return []
