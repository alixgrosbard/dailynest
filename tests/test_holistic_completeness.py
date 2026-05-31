"""Tests for the holistic-briefing completeness fix.

Covers the three root causes of the new system silently dropping near-term kid
events/tasks (store truncation, action_items never fed, no completeness floor):

  * the deterministic noise / party / logistics classifiers
  * the conservation tripwire (_hb_conservation_append) — the safety floor that
    re-adds any genuinely-dropped near-term kid event or open task, while never
    re-injecting noise/wrong-grade/dismissed items
  * db.get_open_action_items — the durable open-task fetch that finally gives
    tasks (e.g. a recital costume) a path into the briefing
"""
import uuid
from datetime import date, timedelta

import main

NOW = date(2026, 5, 31)


# --------------------------- noise classifier ---------------------------

def test_hb_is_noise_flags_wrong_grade_and_adult_calendar():
    for t in [
        "PA: 7th Grade PIA Talk - 2/26",
        "5th Grade Mathy Morning: Espinola & Jenkins Houses",
        "3rd to 4th Grade Transition Night",
        "4th Grade Music Performance",
        "11th Grade Parent Interschool College Night",
        "Glenn Branca's Symphony No. 13 (Hallucination City) for 100 Guitars",
        "The Beethoven Effect - Jonathon Heyward Conducts Beethoven's Fifth",
        "Democratic primary",
        "House primaries pushed back date",
        "5th Grade Celebration",
        "5th Grade Graduation",
    ]:
        assert main._hb_is_noise(t) is True, t


def test_hb_is_noise_keeps_real_kid_items():
    for t in [
        "Gabe's Birthday Celebration",
        "Friday Play Club",
        "The Community Show with House 34",
        "Charlie's 4th Birthday",
        "Celina's 4th Birthday Party",
        "Mia's 7th Birthday Party",
        "Oak Room pajama party - send children in pajamas",
        "Last day of school - Closing Assembly at 10:30am, dismissal at 12:00pm",
        "Summer Loan Program",
        "Family Friday - Publishing Party and Inclusive Playground Share",
        "Second costume (clearly marked with name) for dancers taking two classes",
    ]:
        assert main._hb_is_noise(t) is False, t


# ----------------------- family must-show classifier --------------------

def test_hb_is_family_must_show_keeps_parties_and_logistics():
    for t in [
        "Mia's 7th Birthday Party",
        "Last day of school - Closing Assembly at 10:30am, dismissal at 12:00pm",
        "Oak Room pajama party - send children in pajamas",
        "Last Day of School for Students, regular dismissal time",
    ]:
        assert main._hb_is_family_must_show(t) is True, t


def test_hb_is_family_must_show_rejects_logistics_lookalikes_and_noise():
    # Adversary fix B: the unanchored 'bus' token was removed (it false-matched
    # "Selby bus routes contract deadline").
    for t in [
        "Selby bus routes contract deadline",
        "Transportation Deadline (2026-27)",
        "4th grade field trip",
        "Glenn Branca's Symphony No. 13 for 100 Guitars",
        "Democratic primary",
    ]:
        assert main._hb_is_family_must_show(t) is False, t


# ----------------------------- date helper ------------------------------

def test_hb_days_until():
    assert main._hb_days_until("2026-06-07", NOW) == 7
    assert main._hb_days_until("2026-05-31 16:00", NOW) == 0
    assert main._hb_days_until("2026-05-29", NOW) == -2
    assert main._hb_days_until("", NOW) is None
    assert main._hb_days_until("garbage", NOW) is None


# -------------------------- conservation tripwire -----------------------

def test_tripwire_appends_dropped_kid_items_and_tasks():
    """Gabe (Jun 7, Jack), Friday Play Club (Jun 5, Jack), and the costume task
    were dropped by the model -> the floor re-adds exactly those, and never the
    symphony / wrong-grade rows."""
    roster = [
        {'n': 0, 't': "Gabe's Birthday Celebration", 'w': "2026-06-07", 'c': "Jack", 'kid': True},
        {'n': 1, 't': "Friday Play Club", 'w': "2026-06-05", 'c': "Jack", 'kid': True},
        {'n': 2, 't': "Glenn Branca's Symphony No. 13 for 100 Guitars", 'w': "2026-06-12", 'c': "Family", 'kid': False},
        {'n': 3, 't': "11th Grade Parent Interschool College Night", 'w': "2026-05-31", 'c': "Family", 'kid': False},
    ]
    tasks = [
        {'at': 'a0', 't': "Second costume (clearly marked with name) for dancers taking two classes",
         'w': "2026-05-31", 'c': "Lucie", 'kid': True},
    ]
    emitted = "<h1>Briefing</h1><p>Today.</p><ul><li>Mia's party at 4pm</li></ul>"
    out = main._hb_conservation_append(emitted, roster, tasks, [], NOW)
    assert "ALSO THIS WEEK" in out
    assert "Gabe" in out
    assert "Friday Play Club" in out
    assert "costume" in out.lower()
    assert "Symphony" not in out          # noise never force-added
    assert "11th Grade" not in out        # wrong-grade never force-added


def test_tripwire_no_double_list_when_already_present():
    roster = [{'n': 0, 't': "Gabe's Birthday Celebration", 'w': "2026-06-07", 'c': "Jack", 'kid': True}]
    emitted = "<ul><li><strong>Gabe's Birthday Celebration</strong> Sat Jun 7, 2pm</li></ul>"
    out = main._hb_conservation_append(emitted, roster, [], [], NOW)
    assert "ALSO THIS WEEK" not in out     # already present at >=60% token overlap


def test_tripwire_never_resurfaces_dismissed():
    # matches_dismissed_topic is exact-core; use a title whose core equals the
    # dismissed entry's core.
    roster = [{'n': 0, 't': "Pajama Party", 'w': "2026-06-02", 'c': "Lucie", 'kid': True}]
    out = main._hb_conservation_append("<p>nothing here</p>", roster, [], ["Pajama Party"], NOW)
    assert "ALSO THIS WEEK" not in out     # dismiss means dismiss


def test_tripwire_excludes_far_future_kid_activities():
    # Adversary fix D: >14d kid activities (camp start, fall baseball) are NOT
    # force-appended to a within-week briefing.
    roster = [
        {'n': 0, 't': "Lucie -- Ramapo Camp starts", 'w': "2026-06-29", 'c': "Lucie", 'kid': True},
        {'n': 1, 't': "Jack -- Fall Saturday Club League Baseball starts", 'w': "2026-09-12", 'c': "Jack", 'kid': True},
    ]
    out = main._hb_conservation_append("<p>x</p>", roster, [], [], NOW)
    assert "ALSO THIS WEEK" not in out


def test_tripwire_appends_nothing_when_all_present():
    roster = [{'n': 0, 't': "Friday Play Club", 'w': "2026-06-05", 'c': "Jack", 'kid': True}]
    emitted = "<ul><li>Friday Play Club at 3:30pm</li></ul>"
    assert main._hb_conservation_append(emitted, roster, [], [], NOW) == emitted


# ----------------------- durable open-action fetch ----------------------

def test_get_open_action_items_horizon_and_filters(temp_db):
    uid = temp_db.create_user('hb-actions@x.com', 'g-hb-actions', 'HB')
    temp_db.add_child(uid, 'Jack')
    temp_db.add_child(uid, 'Lucie')
    today = date.today()
    d = lambda n: (today + timedelta(days=n)).isoformat()

    costume = temp_db.add_action_item(item_id=str(uuid.uuid4()),
        task='Second costume for dancers taking two classes', user_id=uid,
        deadline=d(0), child_name='Lucie', source_email_id='e-costume', item_type='action')
    form = temp_db.add_action_item(item_id=str(uuid.uuid4()),
        task='Sign the summer loan agreement', user_id=uid,
        deadline=d(7), child_name='Jack', source_email_id='e-form', item_type='action')
    done = temp_db.add_action_item(item_id=str(uuid.uuid4()),
        task='Return library books', user_id=uid,
        deadline=d(1), child_name='Jack', source_email_id='e-done', item_type='action')
    dismissed = temp_db.add_action_item(item_id=str(uuid.uuid4()),
        task='Vote in the survey', user_id=uid,
        deadline=d(2), child_name='Family', source_email_id='e-dismiss', item_type='action')
    undated = temp_db.add_action_item(item_id=str(uuid.uuid4()),
        task='RSVP to the class breakfast', user_id=uid,
        deadline=None, child_name='Family', source_email_id='e-undated', item_type='action')
    far = temp_db.add_action_item(item_id=str(uuid.uuid4()),
        task='Pay fall tuition', user_id=uid,
        deadline=d(120), child_name='Jack', source_email_id='e-far', item_type='action')
    other_kid = temp_db.add_action_item(item_id=str(uuid.uuid4()),
        task='Mortimer permission slip', user_id=uid,
        deadline=d(3), child_name='Mortimer', source_email_id='e-mort', item_type='action')

    temp_db.mark_action_done(done)
    temp_db.dismiss_action_item(uid, dismissed)

    tasks = {t['task'] for t in temp_db.get_open_action_items(uid)}
    assert 'Second costume for dancers taking two classes' in tasks   # dated today
    assert 'Sign the summer loan agreement' in tasks                  # +7d, in horizon
    assert 'RSVP to the class breakfast' in tasks                     # undated, recent
    assert 'Return library books' not in tasks                        # done
    assert 'Vote in the survey' not in tasks                          # dismissed
    assert 'Pay fall tuition' not in tasks                            # +120d, beyond horizon
    assert 'Mortimer permission slip' not in tasks                    # unknown child


def test_get_open_action_items_failsafe_unknown_user(temp_db):
    assert temp_db.get_open_action_items('no-such-user') == []
