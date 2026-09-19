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
    'a', 'an', 'and', 'at', 'for', 'game', 'in', 'of', 'the', 'vs', 'team',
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
    # Paragraph/list boundaries are semantic sentence boundaries once HTML is
    # flattened.  Retaining them prevents one block's identity from proving
    # an amendment stated only in the next block.
    text = re.sub(r'</?(?:p|li|div|tr|h[1-6])\b[^>]*>', '\n', text,
                  flags=re.I)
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
    sentence_start = body.find(sentence)
    prefix = sentence[:max(0, matches[0].start() - sentence_start)]
    # These words qualify the amendment verb itself.  They deliberately do
    # not inspect the old-clock half of the pair, where "not 7pm" is the
    # affirmative correction syntax we require.
    if (re.search(r"\b(?:not|never)(?:\s+\w+){0,2}\s*$", prefix, re.I) or
            re.search(r"\b\w+n['’]t\s*$", prefix, re.I) or
            re.search(r"\b(?:if|unless|whether)\b", prefix, re.I)):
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


def _identity_tokens(title):
    return [token for token in re.findall(r'[a-z0-9]+', str(title or '').casefold())
            if token not in _NOISE]


def _amendment_proposition(body):
    """Return the one local clause that states the old-to-new amendment."""
    text = strip_quoted_tail(body)
    matches = list(_AMENDMENT.finditer(text))
    if len(matches) != 1:
        return ''
    match = matches[0]
    sentence = _amendment_sentence(text, match)
    sentence_start = text.find(sentence)
    if sentence_start < 0:
        return ''
    left = sentence[:max(0, match.start() - sentence_start)]
    right = sentence[max(0, match.end() - sentence_start):]
    # A competing event may share a sentence.  Only retain the clause that
    # actually contains the explicit amendment, never a sibling before a
    # semicolon, comma-conjunction, or coordinating conjunction.
    separator = re.compile(
        r';|,|'
        r'\b(?:but|while|whereas|however|and)\b', re.I)
    left_matches = list(separator.finditer(left))
    if left_matches:
        left = left[left_matches[-1].end():]
    right_match = separator.search(right)
    if right_match:
        right = right[:right_match.start()]
    return ' '.join((left + sentence[max(0, match.start() - sentence_start):
                                        max(0, match.end() - sentence_start)] +
                     right).split())


_SUBJECT_AMENDMENT_VERB = re.compile(r'\b(?:amended|changed|moved)\b', re.I)
_SUBJECT_AMBIGUITY = re.compile(
    r'\b(?:unlike|compared\s+(?:with|to)|rather\s+than)\b|[\[\]()\/]', re.I)
_SUBJECT_BETWEEN = _NOISE | {'varsity'}
_SUBJECT_CARRIER = {'game', 'team', 'has', 'an', 'a', 'the'}
_SUBJECT_REASON_PREAMBLE = re.compile(
    r'^\s*[a-z][a-z\s]*\b(?:families|parents)\s*[-:]\s*'
    r'(?:due\s+to|because\s+of)\s+.*?\b'
    r'(?:the|today[\'’]?s|tomorrow[\'’]?s)\s+', re.I)
_SUBJECT_OPTIONAL_INTRO = re.compile(
    r'^\s*(?:the|today[\'’]?s|tomorrow[\'’]?s)\s+', re.I)


def _amendment_subject(proposition):
    """Return only the local subject immediately before the amendment verb."""
    match = _SUBJECT_AMENDMENT_VERB.search(str(proposition or ''))
    if not match:
        return ''
    return str(proposition)[:match.start()].strip()


def _subject_tail_is_allowed(tail):
    """Allow only a carrier or an explicit opponent phrase before the verb."""
    if not tail or all(token in _SUBJECT_CARRIER for token in tail):
        return True
    if tail[0] not in {'vs', 'versus'}:
        return False
    carrier_index = next(
        (index for index, token in enumerate(tail[1:], 1)
         if token in _SUBJECT_CARRIER), len(tail))
    opponent = tail[1:carrier_index]
    return bool(opponent) and all(
        token in _SUBJECT_CARRIER for token in tail[carrier_index:])


def _anchored_subject_tokens(subject):
    """Read title words only from a bounded grammatical subject position."""
    text = str(subject or '')
    if not text or _SUBJECT_AMBIGUITY.search(text):
        return []
    preamble = _SUBJECT_REASON_PREAMBLE.match(text)
    if preamble:
        text = text[preamble.end():]
    else:
        text = _SUBJECT_OPTIONAL_INTRO.sub('', text, count=1)
    return re.findall(r'[a-z0-9]+', text.casefold())


def _ordered_amendment_subject_matches(title, proposition, *, omit_token=''):
    """Prove a title is the amendment subject with no unknown trailing prose."""
    subject = _amendment_subject(proposition)
    title_tokens = _identity_tokens(title)
    if omit_token:
        title_tokens = [token for token in title_tokens
                        if token != omit_token]
    if len(title_tokens) < 3:
        return False
    subject_tokens = _anchored_subject_tokens(subject)
    if not subject_tokens or subject_tokens[0] != title_tokens[0]:
        return False
    position = 1
    for expected in title_tokens[1:]:
        while position < len(subject_tokens) and \
                subject_tokens[position] in _SUBJECT_BETWEEN and \
                subject_tokens[position] != expected:
            position += 1
        if position >= len(subject_tokens) or subject_tokens[position] != expected:
            return False
        position += 1
    return _subject_tail_is_allowed(subject_tokens[position:])


def _ordered_title_prefix_in_bridge(title, clause, acronym_token):
    """Require the bridge's first two non-acronym title tokens after its acronym."""
    title_tokens = [token for token in _identity_tokens(title)
                    if token != acronym_token]
    opponent_tokens = _opponent_tokens(title)
    core = [token for token in title_tokens if token not in opponent_tokens]
    if len(core) < 2:
        return False
    clause_tokens = re.findall(r'[a-z0-9]+', str(clause or '').casefold())
    acronym_indexes = [index for index, token in enumerate(clause_tokens)
                       if token == acronym_token]
    if len(acronym_indexes) != 1:
        return False
    position = acronym_indexes[0] + 1
    matched_count = 0
    while matched_count < len(core):
        expected = core[matched_count]
        while position < len(clause_tokens) and \
                clause_tokens[position] == 'varsity' and \
                clause_tokens[position] != expected:
            position += 1
        if position >= len(clause_tokens):
            break
        if clause_tokens[position] != expected:
            # Missing core words can only be a trailing suffix.  An unrelated
            # word before the first two core tokens is another event.
            tail = clause_tokens[position:]
            return bool(
                matched_count >= 2 and
                tail and tail[0] in {'team', 'game', 'vs', 'versus',
                                     'plays', 'at'} and
                not any(token in core[matched_count:] for token in tail))
        position += 1
        matched_count += 1
    return matched_count >= 2


def _bridge_clause_is_certain(clause):
    """A bridge cannot supply identity when it is speculative or negated."""
    text = str(clause or '')
    return not (('?' in text) or _UNCERTAIN_AMENDMENT.search(text) or
                re.search(r"\b(?:if|unless|whether|not|never)\b|\b\w+n['’]t\b",
                          text, re.I))


def _opponent_tokens(text):
    """Extract one ordered opponent name from a plainly stated vs clause."""
    match = re.search(
        r'\b(?:vs\.?|versus)\s+(.+?)(?=\b(?:game|has|amended|changed|'
        r'moved|plays?|at|kick\s*-?\s*off|kickoff)\b|[.,;!]|$)',
        str(text or ''), re.I)
    if not match:
        return ()
    opponent = match.group(1).strip()
    # A bounded conference-description preamble is not part of the school
    # name.  Do not trim arbitrary leading or trailing words as a guessed
    # mascot/organization split.
    opponent = re.sub(
        r'^[A-Z]{2,}\s+(?:powerhouse|champions?)\s+', '', opponent)
    return tuple(_identity_tokens(opponent))


def _is_ordered_opponent_prefix(short_name, full_name):
    """A short name may omit only a trailing suffix, preserving every word."""
    short_name, full_name = tuple(short_name), tuple(full_name)
    return bool(short_name and len(short_name) < len(full_name) and
                full_name[:len(short_name)] == short_name)


def _following_activity_after_amendment(body, day, new_clock):
    """Keep one labelled activity immediately after the amendment sentence."""
    text = strip_quoted_tail(body)
    matches = list(_AMENDMENT.finditer(text))
    if len(matches) != 1:
        return ''
    sentence = _amendment_sentence(text, matches[0])
    sentence_start = text.find(sentence)
    if sentence_start < 0:
        return ''
    tail = text[sentence_start + len(sentence):].lstrip()
    following = re.split(r'(?<=[.!?])\s+|\n+', tail)
    if following and _simple_activity_sentence(following[0]):
        return following[0]
    # A single neutral venue reminder can sit between the amendment and a
    # labelled activity.  It must repeat this occurrence's day and new clock
    # and cannot name a team, players, game, or sport of its own.
    if len(following) >= 2:
        neutral = following[0]
        clocks = {clock(value) for value in re.findall(
            r'\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)', neutral, re.I)}
        named_event = re.search(
            r'\b(?:game|team|players?|soccer|football|baseball|basketball|'
            r'varsity|junior varsity)\b', neutral, re.I)
        venue_cue = re.search(
            r'\b(?:see|join|arrive|venue|stadium|field|support)\b', neutral,
            re.I)
        if (clocks == {new_clock} and names_day(neutral, day) and venue_cue and
                not named_event and re.search(
                    r'^\s*(?:events?|activities?)\s+start\s+at\s+'
                    r'\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)\.?\s*$',
                    following[1], re.I)):
            return following[1]
    return ''


def _simple_activity_sentence(text):
    """Only a standalone labelled activity can become event context."""
    return bool(re.match(
        r'^\s*(?:events?|activities?)\s+start\s+at\s+'
        r'\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)\.?\s*$',
        str(text or ''), re.I))


def _amendment_following_statements(body):
    """Return the immediate statements after the one amendment sentence."""
    text = strip_quoted_tail(body)
    matches = list(_AMENDMENT.finditer(text))
    if len(matches) != 1:
        return []
    sentence = _amendment_sentence(text, matches[0])
    sentence_start = text.find(sentence)
    if sentence_start < 0:
        return []
    return [part.strip() for part in re.split(
        r'(?<=[.!?])\s+|\n+', text[sentence_start + len(sentence):])
        if part.strip()]


def _direct_day_is_associated(body, proposition, day, new_clock):
    """Keep day evidence beside its amendment, never in another event's line."""
    if names_day(proposition, day):
        return True
    following = _amendment_following_statements(body)
    if not following or not names_day(following[0], day):
        return False
    context = following[0]
    try:
        target_day = datetime.strptime(str(day)[:10], '%Y-%m-%d')
    except ValueError:
        return False
    month_forms = (target_day.strftime('%B') + r'\s+' + str(target_day.day) +
                   r'(?:st|nd|rd|th)?|' + target_day.strftime('%b') +
                   r'\.?\s+' + str(target_day.day) + r'(?:st|nd|rd|th)?|' +
                   str(target_day.month) + r'/' + str(target_day.day) +
                   r'(?:/' + str(target_day.year) + r')?|' +
                   target_day.strftime('%Y-%m-%d'))
    weekday = (r'(?:' + target_day.strftime('%A') + r',?\s+)?')
    date_only = weekday + r'(?:' + month_forms + r')'
    # Only a standalone date or a plainly generic continuation can establish
    # the occurrence day.  Treat every other named prose line as another
    # possible event, even if it happens to name the same day.
    if re.match(r'^\s*' + date_only + r'\.?\s*$', context, re.I):
        return True
    if re.match(r'^\s*(?:the|this)\s+(?:game|event)\s+(?:is\s+)?'
                r'(?:on\s+)?' + date_only + r'\.?\s*$', context, re.I):
        return True
    clocks = {clock(value) for value in re.findall(
        r'\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)', context, re.I)}
    named_event = re.search(
        r'\b(?:game|team|players?|soccer|football|baseball|basketball|'
        r'varsity|junior varsity)\b', context, re.I)
    # A reminder may establish the day only when it begins with a generic
    # audience cue followed immediately by this event's corrected clock.
    # That prevents "See everyone at Springfield football game at 5pm" from
    # lending another event's day to this amendment.
    neutral_reminder = re.match(
        r'^\s*(?:see\s+(?:everyone|you|us)|join\s+us|arrive|support|'
        r'come\s+along)\s+at\s+(?P<reminder_clock>\d{1,2}(?::\d{2})?\s*'
        r'(?:a\.?m\.?|p\.?m\.?)\b)', context, re.I)
    return bool(
        clocks == {new_clock} and not named_event and neutral_reminder and
        clock(neutral_reminder.group('reminder_clock')) == new_clock)


def _bounded_clauses(statement):
    """Split one source sentence so a sibling clause cannot lend its clock."""
    return [part.strip() for part in re.split(
        r';|,|\b(?:but|while|whereas|however|and)\b', str(statement or ''),
        flags=re.I) if part.strip()]


def _current_acronym_bridge(title, body, proposition, day, new_clock,
                            bound_context=None):
    """Return detail from a current acronym line after source proof exists."""
    if not isinstance(bound_context, dict):
        return ''
    acronym = str(bound_context.get('acronym') or '').strip()
    raw_acronyms = [word for word in re.findall(r'\b[A-Z]{2,}\b', str(title or ''))]
    if len(raw_acronyms) != 1 or raw_acronyms[0] != acronym:
        return ''
    tokens = _identity_tokens(title)
    acronym_token = acronym.casefold()
    subject = _amendment_subject(proposition)
    if (re.search(r'(?<!\w)' + re.escape(acronym) + r'(?!\w)', subject, re.I) or
            any(found != acronym for found in re.findall(r'\b[A-Z]{2,}\b', subject))):
        # A bridge only covers the one narrow spelled-out-versus-acronym gap.
        # If the stored acronym is already in the amendment subject, direct
        # matching must carry it.  A different explicit acronym is an unsafe
        # competing organization, not an alias we can infer.
        return ''
    amendment_opponent = _opponent_tokens(proposition)
    original_opponent = tuple(bound_context.get('opponent_tokens') or [])
    if not amendment_opponent or not original_opponent:
        return ''
    statements = re.split(r'(?<=[.!?])\s+|\n+', strip_quoted_tail(body))
    candidates = []
    for index, statement in enumerate(statements):
        for clause_index, clause in enumerate(_bounded_clauses(statement)):
            if not re.search(r'(?<!\w)' + re.escape(acronym) + r'(?!\w)', clause):
                continue
            if not _ordered_title_prefix_in_bridge(title, clause, acronym_token):
                continue
            statement_clocks = {clock(value) for value in re.findall(
                r'\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)', clause, re.I)}
            if (statement_clocks != {new_clock} or not names_day(clause, day) or
                    not _bridge_clause_is_certain(clause)):
                continue
            bridge_opponent = _opponent_tokens(clause)
            if bridge_opponent == original_opponent:
                candidates.append((index, clause_index, clause))
    if len(candidates) != 1:
        return ''
    bridge_index, bridge_clause_index, bridge = candidates[0]
    core_tokens = set(tokens) - {acronym_token}
    for index, statement in enumerate(statements):
        for clause_index, clause in enumerate(_bounded_clauses(statement)):
            if (index, clause_index) == (bridge_index, bridge_clause_index):
                continue
            statement_tokens = set(re.findall(r'[a-z0-9]+', clause.casefold()))
            statement_clocks = {clock(value) for value in re.findall(
                r'\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?)', clause, re.I)}
            competing_opponent = _opponent_tokens(clause)
            if (statement_clocks == {new_clock} and names_day(clause, day) and
                    (competing_opponent == original_opponent or
                     _is_ordered_opponent_prefix(
                         amendment_opponent, competing_opponent)) and
                    len(core_tokens & statement_tokens) >= 2):
                # A second same-day/time/opponent context can be another team's
                # occurrence.  Without a real acronym expansion, that ambiguity
                # is unsafe to resolve automatically.
                return ''
    # A labelled activity in the immediately following statement is part of
    # this source-backed occurrence.  Do not pull activity wording from other
    # paragraphs or event statements.
    follow = statements[bridge_index + 1] if bridge_index + 1 < len(statements) else ''
    if _simple_activity_sentence(follow):
        return bridge + '\n' + follow
    return bridge


def _expand_title_for_bound_context(title, bound_context):
    """Expand only this title's proved leading acronym, preserving its facts."""
    if not isinstance(bound_context, dict):
        return ''
    acronym = str(bound_context.get('acronym') or '').strip()
    organization = str(bound_context.get('organization_name') or '').strip()
    raw = str(title or '').strip()
    if not acronym or not organization:
        return ''
    match = re.match(r'^(?P<acronym>[A-Z]{2,})(?P<tail>\b.*)$', raw)
    if not match or match.group('acronym') != acronym:
        return ''
    return organization + match.group('tail')


def amendment_identity_context(title, body, day, new_clock, bound_context=None):
    """Return only source prose that safely belongs to this amendment target."""
    amended = explicit_old_to_new(body)
    if not amended or amended[1] != new_clock:
        return ''
    proposition = _amendment_proposition(body)
    if not proposition:
        return ''
    if _ordered_amendment_subject_matches(title, proposition):
        if not _direct_day_is_associated(body, proposition, day, new_clock):
            return ''
        following_activity = _following_activity_after_amendment(
            body, day, new_clock)
        return (proposition + '\n' + following_activity
                if following_activity else proposition)
    # A stored acronym can only differ from a spelled-out organization when a
    # separately re-derived original-source context proves that relationship.
    # The current amendment still has to name that expanded organization as
    # its anchored grammatical subject.  The optional acronym line is then
    # detail only, never the identity proof.
    expanded_title = _expand_title_for_bound_context(title, bound_context)
    if (not expanded_title or
            not _ordered_amendment_subject_matches(expanded_title, proposition)):
        return ''
    amendment_opponent = _opponent_tokens(proposition)
    original_opponent = tuple(bound_context.get('opponent_tokens') or []) \
        if isinstance(bound_context, dict) else ()
    if (not amendment_opponent or not original_opponent or
            (amendment_opponent != original_opponent and
             not _is_ordered_opponent_prefix(
                 amendment_opponent, original_opponent))):
        return ''
    bridge = _current_acronym_bridge(
        title, body, proposition, day, new_clock, bound_context)
    if (amendment_opponent != original_opponent and not bridge):
        # A shortened current name is an alias only when this same current
        # target independently repeats the exact full original opponent.
        return ''
    if not _direct_day_is_associated(body, proposition, day, new_clock) and not bridge:
        return ''
    return (proposition + '\n' + bridge) if bridge else proposition


def amendment_identity_matches(title, body, day, new_clock, bound_context=None):
    """Prove that this title, not another event in the email, was amended."""
    return bool(amendment_identity_context(
        title, body, day, new_clock, bound_context))
