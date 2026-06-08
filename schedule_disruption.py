"""Recognize a SCHEDULE DISRUPTION — anything that changes when/where a kid is on
a given day: early dismissal, early release, half day, delayed opening, no school,
closure. These are the single most actionable items in the digest (a parent has to
pick their kid up early / not show up), so the renderer must NEVER bury them in a
compact "background" block, and the parser should treat them as schedule changes.

This replaces the brittle keyword-in-title approach (which matched "dismissal" but
missed "dismissed", and only looked at the title). It is:
  - SEMANTIC, not phrasing-specific — a comprehensive vocabulary of the ways
    schools actually phrase a disruption.
  - content-wide — callers pass title AND description, so a bland "Closing Assembly"
    title with "students dismissed at 11:30" in the body is still caught.
Single source of truth, reused by the render layer and (forward-looking) the parser.
"""
import re

_SCHEDULE_DISRUPTION_RE = re.compile(
    r'\b('
    # dismissal in every form (dismiss / dismissal / dismissed / dismisses)
    r'dismiss\w*'
    # early X — release / closing / pickup / out
    r'|early\s+(?:release|closing|pick[\s-]?up|out)'
    r'|released?\s+early|let\s+out\s+early|out\s+early|leav(?:e|ing)\s+early'
    r'|home\s+early|sent\s+home\s+early'
    # half day
    r'|half[\s-]?day'
    # delayed / late start (the inverse disruption — also critical)
    r'|delay(?:ed)?\s+(?:opening|start|dismissal)|late\s+(?:start|opening)'
    r'|\d\s*-?\s*hour\s+delay|two[\s-]?hour\s+delay'
    # no school / closure / cancellation
    r'|no\s+school|school\s+(?:closed|closure|cancell?ed)|snow\s*day'
    # explicit schedule change
    r'|modified\s+schedule|schedule\s+change|early\s+dismiss\w*'
    # school ends early / ends at <time>
    r'|school\s+ends?\s+(?:early|at)'
    r')\b',
    re.IGNORECASE)


def is_schedule_disruption(*texts):
    """True if ANY of the passed strings (e.g. title, description) names a schedule
    disruption — a dismissal/early-release/half-day/delayed-opening/closure. Safe on
    None/empty."""
    blob = ' '.join(t for t in texts if t)
    if not blob:
        return False
    return bool(_SCHEDULE_DISRUPTION_RE.search(blob))
