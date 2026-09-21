"""Display-only grouping of explicit parent tasks under their event.

The stored event/action lists remain independent.  This helper returns copies
for rendering only, so a task keeps its own deadline, source and controls.
"""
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
                      and _compatible_child(event, action)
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
                  and _compatible_child(event, action)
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

# A row that is the ask for an event, not the event itself. Founder
# 2026-09-21, fleet-wide, graded off delivered Resend HTML: RSVP / form /
# shoes / pay / sign shipped as their own rows next to the party, the
# trip, Homecoming, Open School Night. Verbs only — the words still have
# to name one event in this letter.
CONTEXT_VERBS = frozenset({
    'rsvp', 'complete', 'bring', 'send', 'pay', 'sign', 'fill', 'submit',
    'wear', 'have', 'follow', 'tell', 'watch', 'enroll', 'enrol',
    'confirm', 'email', 'get', 'register',
})

# One shared word is only a link when it is the event's own name
# ("Homecoming", "Sukkot") and appears on exactly one happening. School,
# night, camp, form, book are too common (library book vs Book Fair).
WEAK_MATCH_TOKENS = frozenset({
    'class', 'school', 'night', 'day', 'camp', 'meeting', 'event', 'family',
    'grade', 'first', 'open', 'book', 'library', 'form', 'photo', 'email',
    'letter', 'parent', 'student', 'childcare', 'invitation', 'tryout',
    'try', 'out', 'game', 'practice', 'closed', 'closure',
})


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
    raw = str(title or '')
    bare = _rh.strip_org_prefix(raw, org_names)
    tokens = _rh.significant_tokens(bare, kid_names, org_names)
    # A school before the colon is place, not the happening. A program
    # name is the happening ("Petite Ballet: first class", "Yorkville
    # Nutcracker: audition") — keep those words so a shoes / RSVP /
    # slippers row can find it. Graded off delivered Sunday HTML.
    prefix = _rh.org_prefix(raw)
    if prefix:
        school, _qualifier = _rh._school_prefix(prefix, org_names)
        if not school:
            tokens = tokens | _rh.significant_tokens(prefix, kid_names, org_names)
    return tokens


def context_title(title):
    """True when this row is the ask for an event (RSVP, form, shoes)."""
    try:
        import row_hygiene as _rh
    except Exception:
        return False
    raw = str(title or '').strip()
    if raw.lower().startswith('to do:'):
        raw = raw[6:].strip()
    return _rh.leading_verb(raw) in CONTEXT_VERBS


def _content_tokens(title, kid_names, org_names):
    """The to-do's substance: drop the ask-verb so 'RSVP to Homecoming'
    can match a row that never says RSVP."""
    return _named_tokens(title, kid_names, org_names) - CONTEXT_VERBS


def _event_as_action(event):
    """Display-only: a writer-minted RSVP event is a to-do underneath."""
    action = dict(event)
    title = str(event.get('title') or event.get('task') or '').strip()
    action['task'] = title
    if not str(action.get('deadline') or '').strip():
        action['deadline'] = event.get('date') or ''
    return action


def _same_happening_key(event, kid_names):
    try:
        import row_hygiene as _rh
    except Exception:
        return (str(event.get('title') or ''), str(event.get('child') or ''))
    kid = _rh.effective_kid(event, 'event', kid_names)
    tokens = tuple(sorted(_named_tokens(event.get('title'), kid_names, ())))
    return (tokens or _rh.same_fact_title(event.get('title') or ''), kid)


def _named_event_target(action, events, kid_names=(), org_names=()):
    """The one event a to-do is plainly about, read off its own words.

    "Send Eddie in athletic shoes for Green Chimneys" and "Complete Green
    Chimneys dismissal form" belong under the Green Chimneys trip, even
    when the trip's title also names the school and the grade. "RSVP to
    Aiden's 10th birthday party" belongs under the party. Coverage is of
    the TO-DO's words, not the event's: a long event title must not block
    a short ask. Two copies of the same happening (a two-day trip) count
    as one target — the earliest day — so they do not look ambiguous.
    Two different kids' same-titled trips stay two. Anything less stays
    a standalone row.
    """
    try:
        import row_hygiene as _rh
    except Exception:
        return None
    task = str(action.get('task') or action.get('title') or '').strip()
    if task.lower().startswith('to do:'):
        task = task[6:].strip()
    content = _content_tokens(task, kid_names, org_names)
    if not content:
        return None
    action_day = _day(action.get('deadline') or action.get('date'))
    scored = []
    for event in events:
        event_day = _day(event.get('date'))
        if not event_day or _event_is_terminal(event):
            continue
        if action_day and action_day > event_day:
            continue
        if not _compatible_or_unlabelled(event, action):
            continue
        best_shared = frozenset()
        best_event_tokens = frozenset()
        for title in _event_titles(event):
            # A canceled event must not collect the form. A to-do that
            # only WATCHES for rain / a cancellation still belongs under
            # the live event (Stellar Soccer, delivered Sunday HTML).
            event_words = set(_rh._WORD_RE.findall(title.lower()))
            if (event_words & _rh.STATUS_WORDS
                    and _rh.status_conflict(title, task)):
                continue
            event_tokens = _named_tokens(title, kid_names, org_names)
            if not event_tokens:
                continue
            shared = event_tokens & content
            if len(shared) > len(best_shared):
                best_shared = shared
                best_event_tokens = event_tokens
        if not best_shared:
            continue
        content_cover = len(best_shared) / float(len(content))
        event_cover = (len(best_shared) / float(len(best_event_tokens))
                       if best_event_tokens else 0.0)
        distinctive = best_shared - WEAK_MATCH_TOKENS
        if len(best_shared) >= NAMED_MIN_SHARED and (
                content_cover >= NAMED_MIN_COVERAGE
                or event_cover >= NAMED_MIN_COVERAGE):
            scored.append((event, best_shared))
        elif (len(best_shared) == 1 and distinctive
                and content_cover >= NAMED_MIN_COVERAGE):
            scored.append((event, best_shared))
    if not scored:
        return None
    # "RSVP to Aiden's 10th birthday party" also shares birthday/party
    # with Ian's party. Keep only the uniquely strongest match so a
    # second kid's party does not make the link look ambiguous.
    def _strength(shared):
        return (len(shared - WEAK_MATCH_TOKENS), len(shared))
    best = max(_strength(shared) for _event, shared in scored)
    scored = [(event, shared) for event, shared in scored
              if _strength(shared) == best]
    groups = {}
    for event, shared in scored:
        groups.setdefault(_same_happening_key(event, kid_names), []).append(
            (event, shared))
    if len(groups) != 1:
        return None
    members = next(iter(groups.values()))
    members.sort(key=lambda pair: (_day(pair[0].get('date')) or '9999',
                                   str(pair[0].get('title') or '')))
    return members[0][0]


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
    happening = [event for event in event_copies
                 if not context_title(event.get('title'))]
    context_events = [event for event in event_copies
                      if context_title(event.get('title'))]
    for action_index, action in enumerate(action_copies):
        target = _explicit_target(action, happening)
        if target is None and not _has_explicit_relation(action):
            target = _same_game_target(action, happening)
        if (target is None and not _has_explicit_relation(action)
                and not _is_game_duty(action)):
            target = _named_event_target(action, happening, kid_names, org_names)
        if target is None:
            continue
        target.setdefault('_context_actions', []).append(action)
        attached.add(action_index)

    leftover_events = list(happening)
    for event in context_events:
        as_action = _event_as_action(event)
        if _is_game_duty(as_action):
            leftover_events.append(event)
            continue
        target = _named_event_target(as_action, happening, kid_names, org_names)
        if target is None:
            leftover_events.append(event)
            continue
        target.setdefault('_context_actions', []).append(as_action)

    for event in leftover_events:
        nested = event.get('_context_actions') or []
        event_day = _day(event.get('date'))
        deadlines = [_day(action.get('deadline') or action.get('date'))
                     for action in nested]
        deadlines = [day for day in deadlines if day]
        earliest = min([event_day] + deadlines) if event_day and deadlines else (
            min(deadlines) if deadlines else event_day)
        if earliest and event_day and earliest < event_day:
            event['_context_promoted'] = True
            event['_context_display_date'] = earliest
    return leftover_events, [action for index, action in enumerate(action_copies)
                             if index not in attached]
