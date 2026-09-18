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


def build_context_rows(events, actions, visible):
    """Return ``(event_copies, standalone_action_copies)`` for one letter.

    ``visible`` is the caller's canonical parent-state rule.  Hidden/done
    rows remain absent; a task with an invalid, ambiguous, or unavailable
    target stays standalone.  No input object is changed.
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
    for action_index, action in enumerate(action_copies):
        target = _explicit_target(action, event_copies)
        if target is None and not _has_explicit_relation(action):
            target = _same_game_target(action, event_copies)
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
