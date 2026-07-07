"""Date-authority tiers for pending events.

Extracted from the retired ``entity_store`` module (2026-07-06 — the rest of
that module was dead Radar code). This is the ONE live seam of the old entity
store: ``main.py`` stamps a row's ``date_authority`` tier at persist time
(``pending_events.date_authority`` / ``action_items.date_authority``), and
``database.py``'s dedup upgrades it monotonically on a higher-authority
re-mention. The tier drives which date wins when one event's sources disagree
(a guide-grounded camp date beats a drifted original).
"""

from event_consolidation import looks_like_reschedule

# Date authority tiers (highest wins). parent_guide is the only tier strong
# enough to reconcile a drift on its own — a reschedule/confirmation is handled
# upstream by the moved-to re-link on an explicit moved-to signal.
_DATE_AUTH_GUIDE = 3        # parent/school guide corroborated date
_DATE_AUTH_CONFIRM = 2      # confirmation / reschedule follow-up
_DATE_AUTH_ORIGINAL = 1     # a first-mention extraction (the default)


def _row_reschedule_signal(row: dict) -> bool:
    """True iff the incoming row carries a HIGH-PRECISION moved-to signal on its
    subject or title (reuses ``event_consolidation.looks_like_reschedule`` —
    matches 'rescheduled', 'new date', 'moved to', 'postponed', ... but NOT a
    bare 'Re:' or 'Reminder')."""
    return (looks_like_reschedule(row.get('source_subject'))
            or looks_like_reschedule(row.get('subject'))
            or looks_like_reschedule(row.get('title')))


def date_authority(row: dict) -> int:
    """The authority tier of a row's DATE. parent_guide (3) when the date is
    guide-corroborated (``_recovered_from == 'camp_guide'`` or a theme-day date
    correction); confirmation (2) on an explicit reschedule/confirmation signal;
    original (1) otherwise. Drives which date wins when one event's sources
    disagree.

    Reads a PERSISTED ``date_authority`` column first when present (a DB row
    carries the column, but not the transient ``_recovered_from`` breadcrumb
    that only exists at parse time). A NULL/absent column falls through to the
    breadcrumb derivation, which yields original(1) for a row with no signal —
    never mis-tagging an un-grounded date as guide."""
    persisted = row.get('date_authority')
    if persisted not in (None, ''):
        try:
            v = int(persisted)
            if v in (_DATE_AUTH_ORIGINAL, _DATE_AUTH_CONFIRM, _DATE_AUTH_GUIDE):
                return v
        except (TypeError, ValueError):
            pass
    if (row.get('_recovered_from') == 'camp_guide'
            or row.get('_theme_day_date_recovered')):
        return _DATE_AUTH_GUIDE
    if _row_reschedule_signal(row):
        return _DATE_AUTH_CONFIRM
    return _DATE_AUTH_ORIGINAL
