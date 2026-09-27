"""Derive one school acronym expansion from its bound original email."""

import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime


_IGNORED_TITLE_WORDS = {
    'game', 'team', 'the', 'varsity', 'versus', 'vs',
}
_SCHOOL_NAME = re.compile(
    r'\b(?P<organization>(?:[A-Z][A-Za-z\'’.-]*\s+){1,6}?)'
    r'(?:(?P<gender>Girls|Boys)\s+)?High\s+School\b')
_CLOCK = re.compile(
    r'\b\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)\b', re.I)
_OPPONENT = re.compile(
    r'\b(?P<verb>(?i:host|hosts|hosting|play|plays|playing|vs\.?|versus))\s+'
    r'(?P<opponent>[A-Z][A-Za-z\'’.-]*'
    r'(?:\s+[A-Z][A-Za-z\'’.-]*){0,4})'
    r'\s+at\s+(?P<opponent_clock>\d{1,2}(?::\d{2})?\s*'
    r'(?i:a\.?m\.?|p\.?m\.?))\b')


def _tokens(value):
    return re.findall(r'[a-z0-9]+', str(value or '').casefold())


def _title_parts(title):
    raw = str(title or '').strip()
    match = re.match(r'^(?P<acronym>[A-Z]{2,})\b', raw)
    if not match or ':' not in raw:
        return None
    prefix, event_name = raw.split(':', 1)
    event_name = event_name.strip()
    if not event_name:
        return None
    genders = [word for word in re.findall(r'\b(?:Girls|Boys)\b', prefix,
                                            re.I)]
    if len(genders) != 1:
        return None
    return match.group('acronym'), genders[0].title(), event_name


def _subject_names_title(subject, title):
    wanted = [token for token in _tokens(title)
              if token not in _IGNORED_TITLE_WORDS]
    available = _tokens(subject)
    if not wanted:
        return False
    for start, token in enumerate(available):
        if token != wanted[0]:
            continue
        position = start + 1
        matched = True
        for expected in wanted[1:]:
            while (position < len(available) and
                   available[position] in _IGNORED_TITLE_WORDS):
                position += 1
            if position >= len(available) or available[position] != expected:
                matched = False
                break
            position += 1
        if matched:
            return True
    return False


def _parse_timestamp(value):
    if isinstance(value, datetime):
        parsed = value
    else:
        raw = str(value or '').strip()
        if not raw:
            return None
        parsed = None
        if raw.isdigit():
            try:
                number = int(raw)
                if number > 10_000_000_000:
                    number /= 1000
                parsed = datetime.fromtimestamp(number, tz=timezone.utc)
            except (OverflowError, OSError, ValueError):
                return None
        if parsed is None:
            try:
                parsed = datetime.fromisoformat(raw.replace('Z', '+00:00'))
            except ValueError:
                try:
                    parsed = parsedate_to_datetime(raw)
                except (TypeError, ValueError, OverflowError):
                    return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _source_timestamp(source):
    for field in ('source_timestamp', 'received_at', 'internalDate',
                  'internal_date', 'date'):
        parsed = _parse_timestamp(source.get(field))
        if parsed is not None:
            return parsed
    return None


def _timestamp_is_bound(source_timestamp, amendment_timestamp, target_day,
                        old_clock):
    amendment = _parse_timestamp(amendment_timestamp)
    try:
        day = datetime.strptime(str(target_day or '')[:10], '%Y-%m-%d').date()
        hour, minute = map(int, old_clock.split(':'))
    except (TypeError, ValueError):
        return False
    if amendment is None or source_timestamp >= amendment:
        return False
    if not day - timedelta(days=31) <= source_timestamp.date() <= day:
        return False
    if source_timestamp.date() == day:
        source_local = source_timestamp.timetz().replace(tzinfo=None)
        occurrence_clock = datetime.min.replace(hour=hour, minute=minute).time()
        if source_local > occurrence_clock:
            return False
    return True


def _paragraphs(body, strip_quoted_tail):
    current = strip_quoted_tail(body).replace('\r\n', '\n').replace('\r', '\n')
    return [part.strip() for part in re.split(r'\n\s*\n+', current)
            if part.strip()]


def _school_mentions(paragraphs):
    mentions = []
    for index, paragraph in enumerate(paragraphs):
        for match in _SCHOOL_NAME.finditer(paragraph):
            organization = ' '.join(match.group('organization').split())
            if organization.startswith('The '):
                organization = organization[4:]
            mentions.append((index, organization, match.group('gender')))
    return mentions


def _organization_acronym(organization):
    words = re.findall(r"[A-Za-z0-9]+", str(organization or ''))
    return ''.join(word[0].upper() for word in words) + 'HS' if words else ''


def _paragraph_names_event(paragraph, event_name):
    phrase = r'\b' + r'\W+'.join(map(re.escape, _tokens(event_name))) + r'\b'
    return bool(_tokens(event_name) and re.search(phrase, paragraph, re.I))


def _event_paragraphs(paragraphs, event_name, old_clock, clock):
    candidates = []
    for index, paragraph in enumerate(paragraphs):
        if not _paragraph_names_event(paragraph, event_name):
            continue
        clocks = {clock(value) for value in _CLOCK.findall(paragraph)}
        clocks.discard('')
        if clocks == {old_clock}:
            candidates.append((index, paragraph))
    return candidates


def _opponent_tokens(paragraph, expected_clock, clock):
    matches = list(_OPPONENT.finditer(str(paragraph or '')))
    if not matches:
        return []
    opponents = set()
    for match in matches:
        if clock(match.group('opponent_clock')) != expected_clock:
            return []
        sentence_start = max(
            str(paragraph).rfind(mark, 0, match.start())
            for mark in ('.', '!', '?', '\n')) + 1
        local_prefix = str(paragraph)[sentence_start:match.start('opponent')]
        nearby = _tokens(local_prefix)[-5:]
        if any(word in {
                'could', 'if', 'may', 'maybe', 'might', 'never', 'not',
                'unless', 'whether', 'would',
        } for word in nearby):
            return []
        opponents.add(tuple(_tokens(match.group('opponent'))))
    if len(opponents) != 1:
        return []
    return list(next(iter(opponents)))


def derive_bound_school_context(
        target_title, target_day, old_clock, original_source, *,
        expected_source_id, expected_mailbox, amendment_timestamp):
    """Return an acronym expansion proved by one exact original occurrence."""
    if not isinstance(original_source, dict):
        return None
    if (original_source.get('truncated') or
            original_source.get('body_truncated')):
        return None
    source_id = str(original_source.get('gmail_id') or '').strip()
    mailbox = str(
        original_source.get('source_mailbox_user_id') or '').strip()
    if (not source_id or source_id != str(expected_source_id or '').strip() or
            not mailbox or mailbox != str(expected_mailbox or '').strip()):
        return None

    title_parts = _title_parts(target_title)
    if title_parts is None:
        return None
    acronym, target_gender, event_name = title_parts

    # Imported here so source_backed_amendments can locally import this helper
    # without creating an import-time cycle.
    from source_backed_amendments import clock, names_day, strip_quoted_tail

    normalized_old_clock = clock(old_clock)
    source_timestamp = _source_timestamp(original_source)
    if (not normalized_old_clock or source_timestamp is None or
            not _timestamp_is_bound(source_timestamp, amendment_timestamp,
                                    target_day, normalized_old_clock)):
        return None

    subject = str(original_source.get('subject') or '')
    if not _subject_names_title(subject, target_title):
        return None

    paragraphs = _paragraphs(original_source.get('body'), strip_quoted_tail)
    mentions = _school_mentions(paragraphs)
    if len(mentions) != 1:
        return None
    school_index, organization, school_gender = mentions[0]
    if (school_gender and school_gender.casefold() != target_gender.casefold()) or \
            _organization_acronym(organization) != acronym:
        return None

    event_candidates = _event_paragraphs(
        paragraphs, event_name, normalized_old_clock, clock)
    if len(event_candidates) != 1:
        return None
    event_index, event_paragraph = event_candidates[0]
    if school_index not in {event_index, event_index - 1}:
        return None
    if not names_day(subject + '\n' + event_paragraph, target_day):
        return None

    opponent = _opponent_tokens(event_paragraph, normalized_old_clock, clock)
    if not opponent:
        return None
    canonical_school = f'{organization} High School'
    expanded_title = organization + str(target_title)[len(acronym):]
    return {
        'acronym': acronym,
        'organization_name': organization,
        'canonical_school_name': canonical_school,
        'expanded_title': expanded_title,
        'source_email_id': source_id,
        'source_mailbox_user_id': mailbox,
        'source_timestamp': source_timestamp.isoformat(),
        'old_value': f'{str(target_day)[:10]} {normalized_old_clock}:00',
        'target_title': str(target_title),
        'opponent_tokens': opponent,
    }
