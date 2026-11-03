"""Display-only grouping of explicit parent tasks under their event.

The stored event/action lists remain independent.  This helper returns copies
for rendering only, so a task keeps its own deadline, source and controls.
"""
import re
from datetime import datetime


_GENERIC_AUDIENCE = frozenset({'', 'unknown', 'none', '?'})
_TERMINAL = frozenset({'canceled', 'cancelled', 'completed', 'done',
                       'dismissed', 'hidden'})


def _text(value):
    return ' '.join(str(value or '').casefold().split())


def _day(value):
    raw = str(value or '').strip()[:10]
    try:
        datetime.strptime(raw, '%Y-%m-%d')
        return raw
    except ValueError:
        return ''


def _compatible_child(event, action):
    event_child = _text(event.get('child'))
    action_child = _text(action.get('child'))
    if event_child == 'family':
        return (action_child == 'family'
                or action_child not in _GENERIC_AUDIENCE)
    if event_child in _GENERIC_AUDIENCE or action_child in _GENERIC_AUDIENCE:
        return event_child == action_child and event_child not in _GENERIC_AUDIENCE
    event_names = {part.strip() for part in event_child.split(',') if part.strip()}
    action_names = {part.strip() for part in action_child.split(',') if part.strip()}
    return bool(action_names) and action_names <= event_names


def _kids_ok(event, action):
    """The usual child rule, except that a to-do the same-fact judge read
    as this event's prep (`_judged_prep`) was already shown both rows' kids
    and only paired kids that agree, a blank included."""
    return bool(action.get('_judged_prep')) or _compatible_child(event, action)


def _event_is_terminal(event):
    return _text(event.get('_state_status') or event.get('status')) in _TERMINAL


def _event_titles(event):
    titles = [event.get('title')]
    aliases = event.get('_context_event_titles') or []
    if isinstance(aliases, str):
        aliases = [aliases]
    titles.extend(aliases)
    return {_text(title) for title in titles if _text(title)}


def _explicit_target(action, events):
    """Return the one proven event for an explicit relationship, if any."""
    event_id = str(action.get('related_event_id') or '').strip()
    if event_id:
        candidates = [event for event in events
                      if str(event.get('event_id') or event.get('_event_id') or '').strip() == event_id
                      and _kids_ok(event, action)
                      and not _event_is_terminal(event)]
        return candidates[0] if len(candidates) == 1 else None

    title = _text(action.get('related_event_title'))
    if not title:
        return None
    raw_target_day = str(action.get('related_event_date') or '').strip()
    target_day = _day(raw_target_day)
    if raw_target_day and not target_day:
        return None
    candidates = [event for event in events
                  if title in _event_titles(event)
                  and (not target_day or _day(event.get('date')) == target_day)
                  and _kids_ok(event, action)
                  and not _event_is_terminal(event)]
    return candidates[0] if len(candidates) == 1 else None


def _has_explicit_relation(action):
    return bool(str(action.get('related_event_id') or '').strip()
                or _text(action.get('related_event_title')))


def _same_game_target(action, events):
    """Narrow fallback for a same-day, named-child, game-duty task."""
    try:
        from oneshot_digest import (
            _one_brain_game_occurrence_key, _one_brain_game_row_kind,
            _one_brain_game_schedule_conflicts)
    except Exception:
        return None
    action_day = _day(action.get('deadline'))
    action_as_event = dict(action, title=action.get('task') or '',
                           date=action_day)
    if not action_day or _one_brain_game_row_kind(action_as_event) != 'duty':
        return None
    candidates = []
    for event in events:
        if (_day(event.get('date')) != action_day
                or not _compatible_child(event, action)
                or _event_is_terminal(event)
                or _one_brain_game_occurrence_key(event) is None):
            continue
        if (_one_brain_game_row_kind(event) in ('matchup', 'generic')
                and _one_brain_game_occurrence_key(event)
                == _one_brain_game_occurrence_key(action_as_event)
                and not _one_brain_game_schedule_conflicts(event, action_as_event)):
            candidates.append(event)
    return candidates[0] if len(candidates) == 1 else None


# A to-do nests under an event by its own words only when the event's
# distinctive words are mostly there: at least this many shared words and
# at least this share of the event's words. Founder 2026-09-21 (Meg
# Vlasto's Sunday letter): "make sure context is not a separate event,
# it's under the event."
NAMED_MIN_SHARED = 2
NAMED_MIN_COVERAGE = 0.5
# An event whose name is one distinctive word once the school and the year
# are set aside ("ECFS Homecoming 2026") can never share two words with
# anything. It still owns the to-do that says nothing BUT that word after
# its opening verb ("RSVP for ECFS Homecoming 2026", Neha Ruch 2026-09-22).
# A short word is too common to carry that alone.
NAMED_ONE_WORD_MIN_LEN = 5
# Words that only say WHO a row is for (a grade, a class, the parents),
# never WHAT it is about. Two rows sharing just these are two things for
# the same class: "Send Pre-K weekly update to class by Sunday" is not
# about the "Pre-K Class Parent Meeting" on Oct 19, and nesting it pulled
# that meeting up to the top of Today (Alix, 2026-09-27). A shared word
# outside this list is still needed before a to-do nests by its words.
_AUDIENCE_WORDS = frozenset({
    'pre', 'k', 'prek', 'tk', 'kindergarten', 'kinder', 'nursery',
    'preschool', 'grade', 'grader', 'class', 'classroom', 'homeroom',
    'parent', 'family', 'families', 'student', 'teacher', 'school',
    'lower', 'middle', 'upper', 'division', 'all',
    # A room or section is a class too: "Send Room 301 a family photo" is
    # not about the "Room 301: Curriculum Night" on Oct 8, and nesting it
    # made a supply due now read as due Oct 8 (Ashley Deitch, 2026-09-28).
    'room', 'rm', 'section', 'pod', 'cohort', 'bunk',
    '1st', '2nd', '3rd', '4th', '5th', '6th', '7th', '8th',
    'first', 'second', 'third', 'fourth', 'fifth', 'sixth', 'seventh',
    'eighth',
})


try:
    import row_hygiene as _row_hygiene
    _AUDIENCE_STEMS = _AUDIENCE_WORDS | frozenset(
        _row_hygiene._stem(word) for word in _AUDIENCE_WORDS)
except Exception:
    _AUDIENCE_STEMS = _AUDIENCE_WORDS


def _one_word_event_named_whole(event_tokens, action_tokens, task):
    """The to-do is exactly its opening verb plus the event's one word."""
    if len(event_tokens) != 1:
        return False
    (word,) = tuple(event_tokens)
    if len(word) < NAMED_ONE_WORD_MIN_LEN:
        return False
    try:
        import row_hygiene as _rh
        verb = _rh.leading_verb(task)
        verbs = {verb, _rh._stem(verb)} if verb else set()
    except Exception:
        return False
    return bool(verbs) and set(action_tokens) - verbs == set(event_tokens)


# A school or program written in capitals ("SNP 2nd grade", "PS 87") and
# the place a to-do happens ("Pick up kids' holds at St. Agnes Library")
# say who or where, not what. On 2026-09-30 Karyn's letter tucked the
# library-holds pickup under "PS 87: St. Agnes Library field trip" and
# "Introduce yourself to SNP 2nd grade families" under "SNP 2nd Grade
# Young Scientists" on those words alone.
_INITIALS_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,}\b")
_AT_PLACE_RE = re.compile(
    r"\bat\s+(?:the\s+)?((?:[A-Z][\w.'\u2019-]*\s*)+)")


def _who_or_where_words(task, event, kid_names, org_names):
    """Stems in a to-do or its event that name a group or a place."""
    raw = [str(task or '')]
    raw.append(str(event.get('title') or ''))
    aliases = event.get('_context_event_titles') or []
    raw.extend([aliases] if isinstance(aliases, str) else list(aliases))
    words = set()
    for text in raw:
        for initials in _INITIALS_RE.findall(str(text or '')):
            if not initials.isdigit():
                words |= _named_tokens(initials, kid_names, org_names)
    for place in _AT_PLACE_RE.findall(str(task or '')):
        words |= _named_tokens(place, kid_names, org_names)
    return words


def _compatible_or_unlabelled(event, action):
    """The explicit rule needs the kids to agree exactly. For an inferred
    link a school-wide event (blank / Family) may carry one kid's to-do
    and a kid's event may carry an unlabelled to-do; two DIFFERENT named
    kids never nest."""
    if _compatible_child(event, action):
        return True
    event_child = _text(event.get('child'))
    action_child = _text(action.get('child'))
    generic = _GENERIC_AUDIENCE | {'family'}
    if event_child in generic or action_child in generic:
        return True
    return False


def _named_tokens(title, kid_names, org_names):
    try:
        import row_hygiene as _rh
    except Exception:
        return frozenset()
    bare = _rh.strip_org_prefix(str(title or ''), org_names)
    return _rh.significant_tokens(bare, kid_names, org_names)


def _named_event_target(action, events, kid_names=(), org_names=()):
    """The one event a to-do is plainly about, read off its own words.

    "Send Eddie in athletic shoes for Green Chimneys" and "Complete Green
    Chimneys dismissal form" belong under "Green Chimneys field trip";
    "RSVP to Aiden's 10th birthday party" belongs under the party. The
    writer is asked for ``related_event_title`` and often leaves it out,
    so the words decide, conservatively: the event is dated, the to-do is
    due on or before it (or undated), the kids do not disagree, neither
    side carries a status word the other lacks, the event's distinctive
    words (org prefix, kid names, years and stopwords aside) are at least
    half present in the to-do with at least two shared, and exactly one
    event qualifies. Anything less stays a standalone row.
    """
    try:
        import row_hygiene as _rh
    except Exception:
        return None
    task = str(action.get('task') or '').strip()
    action_tokens = _named_tokens(task, kid_names, org_names)
    if len(action_tokens) < NAMED_MIN_SHARED:
        return None
    action_day = _day(action.get('deadline'))
    matches = []
    for event in events:
        event_day = _day(event.get('date'))
        if not event_day or _event_is_terminal(event):
            continue
        if action_day and action_day > event_day:
            continue
        if not _compatible_or_unlabelled(event, action):
            continue
        best = 0.0
        who_or_where = _who_or_where_words(task, event, kid_names, org_names)
        for title in _event_titles(event):
            if _rh.status_conflict(title, task):
                continue
            event_tokens = _named_tokens(title, kid_names, org_names)
            if _one_word_event_named_whole(event_tokens, action_tokens, task):
                best = 1.0
                continue
            if len(event_tokens) < NAMED_MIN_SHARED:
                continue
            shared = event_tokens & action_tokens
            if len(shared) < NAMED_MIN_SHARED:
                continue
            if all(word in _AUDIENCE_STEMS or word.isdigit()
                   or word in who_or_where for word in shared):
                continue
            best = max(best, len(shared) / float(len(event_tokens)))
        if best >= NAMED_MIN_COVERAGE:
            matches.append((best, event_day == action_day, event))
    if not matches:
        return None
    # Several events can share enough words ("RSVP to Ian's belated 9th
    # birthday party" also half-matches Aiden's party the same afternoon;
    # a Chromebook due on NWEA Math day also matches NWEA ELA the
    # following Monday, Meg Vlasto and Jenna Wood 2026-09-20). The event
    # whose own words are most fully in the to-do wins, and a tie is
    # broken only by the to-do falling on that event's own day. Anything
    # still tied is genuinely ambiguous and the to-do stays standing.
    matches.sort(key=lambda m: (m[0], m[1]), reverse=True)
    if len(matches) > 1 and matches[0][:2] == matches[1][:2]:
        return None
    return matches[0][2]


def _labelled_kids(rows):
    try:
        import row_hygiene as _rh
    except Exception:
        return ()
    names = set()
    for row in rows:
        for name in _rh.kid_set(str(row.get('child') or '')):
            names.add(name)
    return sorted(names)


def _is_game_duty(action):
    """A snack / carpool / gear duty for a team game belongs to the strict
    same-day game rule above, never to the looser word match."""
    try:
        from oneshot_digest import _one_brain_game_row_kind
    except Exception:
        return False
    action_as_event = dict(action, title=action.get('task') or '',
                           date=_day(action.get('deadline')))
    try:
        return _one_brain_game_row_kind(action_as_event) == 'duty'
    except Exception:
        return False


def build_context_rows(events, actions, visible, kid_names=(), org_names=()):
    """Return ``(event_copies, standalone_action_copies)`` for one letter.

    ``visible`` is the caller's canonical parent-state rule.  Hidden/done
    rows remain absent; a task with an invalid, ambiguous, or unavailable
    target stays standalone.  No input object is changed. ``kid_names`` /
    ``org_names`` sharpen the word match for an inferred link; when the
    caller has no roster the kid labels on the rows themselves stand in.
    """
    event_copies = [dict(event) for event in (events or [])
                    if isinstance(event, dict) and visible(event)]
    for event in event_copies:
        event.pop('_context_actions', None)
        event.pop('_context_promoted', None)
        event.pop('_context_display_date', None)
    action_copies = [dict(action) for action in (actions or [])
                     if isinstance(action, dict) and visible(action)]
    attached = set()
    kid_names = list(kid_names or ()) or _labelled_kids(event_copies + action_copies)
    org_names = list(org_names or ())
    for action_index, action in enumerate(action_copies):
        target = _explicit_target(action, event_copies)
        if target is None and not _has_explicit_relation(action):
            target = _same_game_target(action, event_copies)
        # The writer's own label for the event is tried first, but a label
        # that names no event in the letter exactly ("Miles's 6th Birthday
        # Party" for "Miles's 6th birthday party at Kidville") is not proof
        # of anything, so the to-do's words still get their say. Before
        # 2026-09-23 a near-miss label made the to-do skip the word match
        # and stand alone. The delivered-letter check found a to-do beside
        # its own event in 16 of 20 letters on 2026-09-22.
        if target is None and not _is_game_duty(action):
            target = _named_event_target(action, event_copies, kid_names, org_names)
        if target is None:
            continue
        target.setdefault('_context_actions', []).append(action)
        attached.add(action_index)

    for event in event_copies:
        nested = event.get('_context_actions') or []
        event_day = _day(event.get('date'))
        deadlines = [_day(action.get('deadline')) for action in nested]
        deadlines = [day for day in deadlines if day]
        earliest = min([event_day] + deadlines) if event_day and deadlines else (
            min(deadlines) if deadlines else event_day)
        if earliest and event_day and earliest < event_day:
            event['_context_promoted'] = True
            event['_context_display_date'] = earliest
    return event_copies, [action for index, action in enumerate(action_copies)
                          if index not in attached]
