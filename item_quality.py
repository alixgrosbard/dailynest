"""Deterministic item importance / vagueness signals for digest ordering.

Founder direction (2026-06-07, S3): "prioritize important things... lead with
dated + imperative items; deprioritize vague/optional ones." The digest sorts
events chronologically; this adds a WITHIN-DAY tiebreaker so that, among items
on the same day, the important/actionable ones lead and generic placeholder-
titled ones sink. Pure + deterministic — no dropping, no cross-day reordering.
"""
import re

# Titles that are pure placeholders — they tell the parent nothing about WHAT
# the thing is. (The parser's EVENT TITLE QUALITY rules already block most of
# these at extraction; this is the render-time backstop for ordering.)
_GENERIC_TITLE_WORDS = frozenset({
    'update', 'updates', 'reminder', 'reminders', 'notice', 'information',
    'info', 'note', 'notes', 'important', 'announcement', 'announcements',
    'news', 'fyi', 'message', 'memo', 'bulletin', 'misc', 'general',
})


def is_vague_title(title):
    """True when a title is empty or made up ENTIRELY of generic placeholder
    words ('Reminder', 'Important Update', 'FYI') — no concrete content."""
    cleaned = re.sub(r'[^a-z0-9 ]', ' ', (title or '').lower())
    words = [w for w in cleaned.split() if w]
    if not words:
        return True
    return all(w in _GENERIC_TITLE_WORDS for w in words)


def importance_rank(item):
    """Within-day sort rank — LOWER leads. Returns:
      0  important / actionable — priority flag, or a to-do promoted to an event
         (something the parent must DO)
      1  normal
      2  vague — a generic placeholder title, sunk to the bottom of its day
    Never used to drop an item; only to order within a single day."""
    if not isinstance(item, dict):
        return 1
    title = item.get('title') or item.get('task') or item.get('change') or ''
    if is_vague_title(title):
        return 2
    if item.get('priority') or item.get('_promoted_from_todo'):
        return 0
    return 1


def day_importance_sort_key(item):
    """Sort key for an event list: chronological by DAY, then important-first
    within the day, then by time-of-day. Days never reorder."""
    d = (item.get('date') or item.get('start_time') or '')
    return (d[:10], importance_rank(item), d)
