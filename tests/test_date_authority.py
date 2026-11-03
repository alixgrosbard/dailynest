"""Live coverage for the date-authority seam that survived the entity_store
retirement (2026-07-06). The tier helper moved to ``date_authority.py``; the
``pending_events.date_authority`` column + monotonic dedup upgrade live in
``database.py``. These two behaviors are LIVE (main.py stamps the tier at
persist time, dedup upgrades it) and were the only entity_store tests covering
non-dead code — preserved here after the module + its test file were deleted.
"""
import sqlite3
from tests.neutral_db import connect as neutral_connect

from date_authority import date_authority


def test_date_authority_tiers():
    assert date_authority({'_recovered_from': 'camp_guide'}) == 3
    assert date_authority({'_theme_day_date_recovered': {'to': '2026-07-15'}}) == 3
    assert date_authority({'source_subject': 'Rescheduled: moved to July 2'}) == 2
    assert date_authority({'title': 'Water Day'}) == 1


def test_persisted_column_wins_over_breadcrumb():
    # A DB row carries the persisted column but not the transient breadcrumb;
    # the persisted tier is authoritative, and a NULL falls through to 1.
    assert date_authority({'date_authority': 3, 'title': 'Water Day'}) == 3
    assert date_authority({'date_authority': None, 'title': 'Water Day'}) == 1
    assert date_authority({'date_authority': '2', 'title': 'Water Day'}) == 2


def test_date_authority_column_round_trips(temp_db):
    """The column persists and reads back; a NULL row is never mis-tagged."""
    temp_db.add_pending_event(
        event_id='g1', title='Ramapo Water Day', start_time='2026-07-15',
        child_name='Lucie', source_email_id='m1',
        source_sender='office@ramapocamp.com', user_id='u1',
        activity_type='camp', date_authority=3)          # guide-grounded
    temp_db.add_pending_event(
        event_id='d1', title='Ramapo Water Day (Week 3)', start_time='2026-07-16',
        child_name='Jack', source_email_id='m2',
        source_sender='office@ramapocamp.com', user_id='u1',
        activity_type='camp', date_authority=None)        # original (NULL)

    with neutral_connect(temp_db) as conn:
        rows = {r[0]: r[1] for r in conn.execute(
            "SELECT event_id, date_authority FROM pending_events WHERE user_id='u1'")}
    assert rows['g1'] == 3
    assert rows['d1'] is None                              # NULL, not mis-tagged


def test_dedup_upgrades_date_authority_on_guide_rementions(temp_db):
    """A guide-grounded re-mention of an already-stored event upgrades that row's
    date_authority (monotonic) — so a row first stored before the column existed,
    or as an original, becomes guide-authority when the guide is re-parsed."""
    eid = temp_db.add_pending_event(
        event_id='w1', title='Water Day (Week 3)', start_time='2026-07-15',
        child_name='Lucie', source_email_id='m1',
        source_sender='office@ramapocamp.com', user_id='u1',
        activity_type='camp', date_authority=None)            # original / NULL
    # Guide re-mention: same date, similar title, authority 3.
    temp_db.add_pending_event(
        event_id='w1b', title='Water Day', start_time='2026-07-15',
        child_name='Lucie', source_email_id='m2',
        source_sender='office@ramapocamp.com', user_id='u1',
        activity_type='camp', date_authority=3)               # guide-grounded
    with neutral_connect(temp_db) as conn:
        auth = conn.execute(
            "SELECT date_authority FROM pending_events WHERE event_id=?",
            (eid,)).fetchone()[0]
    assert auth == 3                                          # upgraded in place
    # And never lowered: a later original re-mention does not drop it.
    temp_db.add_pending_event(
        event_id='w1c', title='Water Day reminder', start_time='2026-07-15',
        child_name='Lucie', source_email_id='m3',
        source_sender='office@ramapocamp.com', user_id='u1',
        activity_type='camp', date_authority=1)
    with neutral_connect(temp_db) as conn:
        auth = conn.execute(
            "SELECT date_authority FROM pending_events WHERE event_id=?",
            (eid,)).fetchone()[0]
    assert auth == 3                                          # monotonic
