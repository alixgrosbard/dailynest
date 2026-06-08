"""Deterministic camp date/deadline backstop (2026-06-07): camp emails must
parse into DATED events / deadlines no matter the format.

Anchor failures (Heather Soffer): 'Camper Forms Available! MUST BE COMPLETED BY
5/1/2026!' produced an UNDATED to-do (subject deadline ignored); plain-text
'first day is June 30' produced NOTHING (no backstop for body dates). The
general LLM parser is non-deterministic on these; this pass guarantees the dates
land, reusing date_reader (which never invents a date).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from claude_parser import recover_camp_dates


def _email(subject, body, sender='office@ramapocamp.com', gid='g1', date='Mon, 1 Jun 2026 09:00:00'):
    return {'id': gid, 'subject': subject, 'body': body, 'sender': sender, 'date': date}


def _children():
    return [{'name': 'Reid', 'camp': 'Ramapo Country Day Camp'}]


# ---- EVENT synthesis from a body date -------------------------------------

def test_first_day_body_date_becomes_event():
    res = {'events': [], 'action_items': []}
    em = _email('Welcome to camp!',
                'We are so excited! The first day of camp is Monday, June 30, 2026. '
                'Drop-off begins at 8:15am.')
    added = recover_camp_dates(res, [em], _children())
    assert len(added) == 1
    ev = added[0]
    assert ev['date'][:10] == '2026-06-30'
    assert ev.get('_recovered_from') == 'camp_date'


def test_begins_subject_date_becomes_event():
    res = {'events': [], 'action_items': []}
    em = _email('AGDT Summer Camp 2026 begins 6/10!', 'See you there.',
                sender='hi@agdtcamps.com')
    added = recover_camp_dates(res, [em], [])
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-06-10'


def test_session_range_becomes_event_with_end_date():
    res = {'events': [], 'action_items': []}
    em = _email('Spring Lake Day Camp — Session 1',
                'Session 1 runs June 23 - July 4, 2026. We can\'t wait!',
                sender='brooke@sldc.com')
    added = recover_camp_dates(res, [em], [{'name': 'Charles', 'camp': 'Spring Lake Day Camp'}])
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-06-23'
    assert (added[0].get('end_date') or '')[:10] == '2026-07-04'


# ---- DEADLINE assignment to an undated camp action ------------------------

def test_subject_deadline_assigned_to_undated_action():
    res = {'events': [], 'action_items': [
        {'task': 'Complete camper forms on CampInTouch', 'deadline': None,
         'source_email_id': 'g1', 'gmail_id': 'g1', 'child_name': 'Charles'},
    ]}
    em = _email('Camper Forms Available! MUST BE COMPLETED BY 5/1/2026!',
                'Please log in to CampInTouch to complete your forms.',
                sender='brooke@sldc.com')
    recover_camp_dates(res, [em], [{'name': 'Charles', 'camp': 'Spring Lake Day Camp'}])
    assert res['action_items'][0]['deadline'][:10] == '2026-05-01'


def test_body_deadline_assigned_when_present():
    res = {'events': [], 'action_items': [
        {'task': 'Submit camper forms', 'deadline': None,
         'source_email_id': 'g1', 'gmail_id': 'g1'},
    ]}
    em = _email('Overdue Camper Forms',
                'All required forms are due by April 21, 2026 via CampInTouch.',
                sender='brooke@sldc.com')
    recover_camp_dates(res, [em], [])
    assert res['action_items'][0]['deadline'][:10] == '2026-04-21'


def test_deadline_does_not_overwrite_existing():
    res = {'events': [], 'action_items': [
        {'task': 'forms', 'deadline': '2026-03-01', 'source_email_id': 'g1', 'gmail_id': 'g1'},
    ]}
    em = _email('Camper Forms due by May 1, 2026', 'complete by May 1', sender='b@sldc.com')
    recover_camp_dates(res, [em], [])
    assert res['action_items'][0]['deadline'] == '2026-03-01'   # untouched


# ---- precision ------------------------------------------------------------

def test_commerce_date_not_made_into_event():
    res = {'events': [], 'action_items': []}
    em = _email('Camp gear sale ends 6/30 — 50% off!',
                'Shop our summer camp sale, 50% off all gear, ends 6/30.',
                sender='shop@campgear.com')
    added = recover_camp_dates(res, [em], [])
    assert added == []          # sale date has no event/deadline cue (commerce-guarded)


def test_idempotent_skips_email_that_already_produced_event():
    res = {'events': [
        {'title': 'First day', 'date': '2026-06-30', 'gmail_id': 'g1', 'source_email_id': 'g1'},
    ], 'action_items': []}
    em = _email('First day of camp June 30', 'first day of camp is June 30, 2026')
    added = recover_camp_dates(res, [em], [])
    assert added == []          # already had an event for this email


def test_non_camp_email_ignored():
    res = {'events': [], 'action_items': []}
    em = _email('Quarterly report', 'The first day of Q3 is July 1, 2026.',
                sender='boss@work.com')
    added = recover_camp_dates(res, [em], [])
    assert added == []          # not a camp email


def test_never_invents_a_date():
    res = {'events': [], 'action_items': []}
    em = _email('Camp is the best!', 'We love camp. Counselors are great. Sign up!',
                sender='info@fscamps.com')
    added = recover_camp_dates(res, [em], [])
    assert added == []          # no date in the text -> nothing
