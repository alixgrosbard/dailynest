"""Surface important dated to-dos as events.

Founder direction (2026-06-07): "we don't currently show to-dos, I want to
prioritize important things as events." The v2 digest renders EVENTS, not action
items, so an important dated to-do ("Return the Take-Home Folder by Monday") is
invisible. This pass adds a matching EVENT on the to-do's deadline date so it
shows in This Week / Coming Up — while leaving optional/undated to-dos alone.

The original action_item is left in place (it's invisible in today's layout); the
event is what surfaces. Deduped against existing events. Carries kid attribution
and source metadata, and the original item's `_extracted_via` so the verifier's
truncated date-check skip still applies (a resolved deadline like Monday->6/8 is
not verbatim in the body and would otherwise be dropped).
"""
import re


def _norm(s):
    return re.sub(r'\s+', ' ', (s or '').strip().lower())


def promote_dated_todos_to_events(parsed_data):
    """For each action_item with a deadline that isn't low-urgency, add an event
    on that date (deduped on title+date against existing events). Returns the
    count promoted. Mutates parsed_data['events']."""
    if not isinstance(parsed_data, dict):
        return 0
    actions = parsed_data.get('action_items') or []
    if not actions:
        return 0
    events = parsed_data.setdefault('events', [])
    seen = {(_norm(e.get('title')), (e.get('date') or '')[:10]) for e in events}

    promoted = 0
    for a in actions:
        if not isinstance(a, dict):
            continue
        deadline = (a.get('deadline') or '').strip()
        if not deadline:
            continue                                   # nowhere to place it
        urgency = (a.get('urgency') or '').strip().lower()
        # "Prioritize IMPORTANT things as events" — require an affirmative
        # importance signal. The completeness/main prompts mark real asks
        # medium/high and optional ones low; treating unspecified as non-
        # important too keeps routine/form-spam to-dos out of the events list.
        if urgency not in ('medium', 'high'):
            continue
        task = (a.get('task') or '').strip()
        if not task:
            continue
        key = (_norm(task), deadline[:10])
        if key in seen:
            continue                                   # already an event
        seen.add(key)
        events.append({
            'title': task,
            'date': deadline,
            'all_day': True,
            # events carry the kid in 'child' (main.py persists child_name=event['child'])
            'child': a.get('child') or a.get('child_name') or 'Family',
            'gmail_id': a.get('gmail_id', ''),
            'source_subject': a.get('source_subject', ''),
            'source_subject_full': a.get('source_subject_full') or a.get('source_subject', ''),
            'source_sender': a.get('source_sender', ''),
            'thread_id': a.get('thread_id', ''),
            'priority': urgency == 'high',
            # carry verifier-skip provenance; default tag for main-pass to-dos
            '_extracted_via': a.get('_extracted_via') or 'todo_promotion',
            '_promoted_from_todo': True,
        })
        promoted += 1
    return promoted
