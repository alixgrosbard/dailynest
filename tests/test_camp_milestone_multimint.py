"""CAMP MILESTONE MULTI-MINT (claude_parser, flag CAMP_MILESTONE_MULTIMINT,
default OFF).

The gap this closes: recover_camp_dates' single-mint path mints AT MOST ONE event
per camp email (it skips the email once any event exists and stops at the FIRST
cue-matching date). A single email that lists first day / visiting day / last day
therefore lost visiting + last. The milestone pass mints ONE event per
(milestone-label, absolute-date) pair found in the source text, additively.

Wrong-date guardrails under test (camp dates have bitten us 3x):
  - ABSOLUTE dates only; a label with no literal date nearby mints nothing.
  - LABEL<->NEAREST-DATE adjacency ('packet mailed June 1 ... first day June 29'
    must pair first-day<->June 29, never June 1).
  - non-session/admin dates rejected.
  - dedup against an event already on that date + within-pass.
  - flag OFF = byte-identical to legacy.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from claude_parser import recover_camp_dates, _recover_camp_milestones


def _email(subject, body, sender='office@ramapocamp.com', gid='g1',
           date='Mon, 1 Jun 2026 09:00:00'):
    return {'id': gid, 'subject': subject, 'body': body, 'sender': sender, 'date': date}


def _children():
    return [{'name': 'Reid', 'camp': 'Ramapo Country Day Camp'}]


def _flag_on():
    os.environ['CAMP_MILESTONE_MULTIMINT'] = '1'


def _flag_off():
    os.environ.pop('CAMP_MILESTONE_MULTIMINT', None)


def _dates(events):
    return sorted((e.get('date') or '')[:10] for e in events)


# ---- multi-milestone email mints first/visiting/last as 3 dated events -----

def test_multi_milestone_mints_three_separate_events():
    _flag_on()
    try:
        res = {'events': [], 'action_items': []}
        em = _email(
            'Summer Camp Updates',
            'Mark your calendars! The first day of camp is June 29, 2026. '
            'Visiting Day is July 12, 2026. '
            'The last day of camp is August 8, 2026.')
        added = recover_camp_dates(res, [em], _children())
        # one from the single-mint path (first day) + two from the milestone pass
        assert _dates(res['events']) == ['2026-06-29', '2026-07-12', '2026-08-08']
        # the two NEW ones carry the milestone tag
        ms = [e for e in res['events'] if e.get('_recovered_from') == 'camp_milestone']
        ms_dates = _dates(ms)
        assert ms_dates == ['2026-07-12', '2026-08-08']
        titles = {e['title'] for e in ms}
        assert any('Visiting Day' in t for t in titles)
        assert any('Last Day' in t for t in titles)
        # no date was duplicated
        assert len(res['events']) == 3
        assert added is not None
    finally:
        _flag_off()


# ---- adjacency trap: pair first-day<->June 29, NOT the mailed-packet June 1 --

def test_adjacency_trap_pairs_nearest_date_only():
    _flag_on()
    try:
        # Isolate the milestone pass (empty events) so we prove ITS pairing.
        res = {'events': [], 'action_items': []}
        em = _email(
            'Camp packet',
            'Your camp packet was mailed June 1, 2026. '
            'The first day of camp is June 29, 2026.')
        added = _recover_camp_milestones(res, [em], _children())
        assert len(added) == 1
        assert added[0]['date'][:10] == '2026-06-29'   # never the mailed June 1
        assert added[0]['_recovered_from'] == 'camp_milestone'
        assert '2026-06-01' not in _dates(res['events'])
    finally:
        _flag_off()


# ---- a label with NO absolute date nearby mints nothing for it -------------

def test_label_without_nearby_date_mints_nothing():
    _flag_on()
    try:
        res = {'events': [], 'action_items': []}
        # 'Visiting Day' has no absolute date; the only date belongs to first day.
        em = _email(
            'Camp news',
            'Visiting Day will be announced soon. '
            'The first day of camp is June 29, 2026.')
        added = _recover_camp_milestones(res, [em], _children())
        assert _dates(added) == ['2026-06-29']
        # the first-day event is NOT mislabeled as visiting day
        assert all('Visiting Day' not in e['title'] for e in added)
    finally:
        _flag_off()


def test_no_relative_or_range_inference():
    _flag_on()
    try:
        res = {'events': [], 'action_items': []}
        # 'second week of July' is relative -> no absolute date -> mint nothing.
        em = _email('Camp news',
                    'Visiting Day will be in the second week of camp this summer.')
        added = _recover_camp_milestones(res, [em], _children())
        assert added == []
    finally:
        _flag_off()


# ---- dedup: AI already emitted the first-day event ------------------------

def test_dedup_existing_first_day_but_still_adds_others():
    _flag_on()
    try:
        # Pretend the AI already emitted the first-day event for this email.
        res = {'events': [
            {'title': 'Camp begins', 'date': '2026-06-29',
             'gmail_id': 'g1', 'source_email_id': 'g1',
             'activity_type': 'camp', '_recovered_from': 'ai'},
        ], 'action_items': []}
        em = _email(
            'Summer Camp Updates',
            'The first day of camp is June 29, 2026. '
            'Visiting Day is July 12, 2026. '
            'The last day of camp is August 8, 2026.')
        added = _recover_camp_milestones(res, [em], _children())
        # first day NOT duplicated; visiting + last ARE added
        assert _dates(added) == ['2026-07-12', '2026-08-08']
        # only ONE event sits on June 29
        june29 = [e for e in res['events'] if (e.get('date') or '')[:10] == '2026-06-29']
        assert len(june29) == 1
    finally:
        _flag_off()


# ---- non-session cue rejection -------------------------------------------

def test_non_session_payment_due_not_minted():
    _flag_on()
    try:
        res = {'events': [], 'action_items': []}
        # 'Payment due July 1' has no milestone label near it -> not minted.
        # The real milestone (first day June 29) IS minted.
        em = _email(
            'Camp Sunshine reminders',
            'Payment due July 1, 2026. The first day of camp is June 29, 2026.',
            sender='office@campsunshine.com')
        added = _recover_camp_milestones(res, [em], [])
        assert _dates(added) == ['2026-06-29']
        assert '2026-07-01' not in _dates(added)
    finally:
        _flag_off()


def test_admin_date_next_to_label_rejected():
    _flag_on()
    try:
        res = {'events': [], 'action_items': []}
        # 'first day packet mailed June 1' — label sits next to an ADMIN date.
        # The admin-cued June 1 is rejected; the real first day June 29 wins.
        em = _email(
            'Camp packet',
            'first day packet was mailed June 1, 2026. '
            'Camp first day is June 29, 2026.')
        added = _recover_camp_milestones(res, [em], _children())
        assert '2026-06-01' not in _dates(added)
        assert '2026-06-29' in _dates(added)
    finally:
        _flag_off()


# ---- flag OFF = byte-identical to legacy single-mint ----------------------

def test_flag_off_is_legacy_single_mint():
    _flag_off()
    res = {'events': [], 'action_items': []}
    em = _email(
        'Summer Camp Updates',
        'The first day of camp is June 29, 2026. '
        'Visiting Day is July 12, 2026. '
        'The last day of camp is August 8, 2026.')
    added = recover_camp_dates(res, [em], _children())
    # legacy: exactly ONE event, no milestone tag anywhere
    assert len(res['events']) == 1
    assert len(added) == 1
    assert all(e.get('_recovered_from') != 'camp_milestone' for e in res['events'])


def test_flag_off_milestone_helper_still_callable_but_unused_by_pipeline():
    # Calling the helper directly always works (it is the flag gate's body); the
    # gate is what makes the PIPELINE a no-op when off. This documents that the
    # pipeline path (recover_camp_dates) added nothing extra when off.
    _flag_off()
    res = {'events': [], 'action_items': []}
    em = _email('Camp news', 'Visiting Day is July 12, 2026. '
                             'Last day is August 8, 2026.')
    recover_camp_dates(res, [em], _children())
    assert all(e.get('_recovered_from') != 'camp_milestone' for e in res['events'])


# ====================================================================
# RED-TEAM ROUND 1 HARDENING
# ====================================================================

# ---- CRITICAL 1: financial/admin date never minted as a milestone ---------

def test_critical1_tuition_by_date_not_minted():
    _flag_on()
    try:
        res = {'events': [], 'action_items': []}
        # 'pay tuition by July 1 before the first day' — July 1 is the tuition
        # date, NOT the first day. Must mint nothing.
        em = _email('Camp reminder',
                    'Pay tuition by July 1 before the first day')
        added = _recover_camp_milestones(res, [em], _children())
        assert added == []
    finally:
        _flag_off()


def test_critical1_registration_fee_date_not_minted():
    _flag_on()
    try:
        res = {'events': [], 'action_items': []}
        # Registration fee date (May 1) must not mint; the real first day does.
        em = _email('Camp Sunshine',
                    'Your registration fee of $500 is due May 1, 2026. '
                    'The first day of camp is June 29, 2026.',
                    sender='office@campsunshine.com')
        added = _recover_camp_milestones(res, [em], [])
        assert _dates(added) == ['2026-06-29']
        assert '2026-05-01' not in _dates(added)
    finally:
        _flag_off()


def test_critical1_paperwork_form_date_not_minted():
    _flag_on()
    try:
        res = {'events': [], 'action_items': []}
        # 'forms ... June 15 before the first day' — June 15 is a paperwork date.
        em = _email('Camp forms',
                    'Submit your camper forms by June 15 before the first day')
        added = _recover_camp_milestones(res, [em], _children())
        assert added == []
    finally:
        _flag_off()


# ---- CRITICAL 2: coordinate/distributive list mints NOTHING ----------------

def test_critical2_coordinate_prose_mints_nothing():
    _flag_on()
    try:
        res = {'events': [], 'action_items': []}
        em = _email('Camp dates',
                    'Visiting Day and Family Day are July 12 and July 19, 2026.')
        added = _recover_camp_milestones(res, [em], _children())
        assert added == []
    finally:
        _flag_off()


def test_critical2_coordinate_numeric_mints_nothing():
    _flag_on()
    try:
        res = {'events': [], 'action_items': []}
        em = _email('Camp dates',
                    'Visiting Day and Family Day are 7/12 and 7/19.')
        added = _recover_camp_milestones(res, [em], _children())
        assert added == []
    finally:
        _flag_off()


def test_critical2_single_label_single_date_still_mints():
    # Guardrail: the coordinate suppressor must NOT over-suppress a clean
    # one-label-one-date sentence sitting next to others.
    _flag_on()
    try:
        res = {'events': [], 'action_items': []}
        em = _email('Camp dates',
                    'Visiting Day is July 12, 2026. Family Day is July 19, 2026.')
        added = _recover_camp_milestones(res, [em], _children())
        assert _dates(added) == ['2026-07-12', '2026-07-19']
    finally:
        _flag_off()


# ---- CRITICAL 3: multi-session blast suppressed entirely -------------------

def test_critical3_multi_session_blast_mints_nothing():
    _flag_on()
    try:
        res = {'events': [], 'action_items': []}
        em = _email('Summer sessions',
                    'Session 1 first day June 29. '
                    'Session 2 first day July 24. '
                    'Session 3 first day August 14.',
                    sender='office@campsunshine.com')
        added = _recover_camp_milestones(res, [em], [])
        assert added == []
    finally:
        _flag_off()


def test_critical3_single_session_week_marker_still_mints():
    # One session/week marker is fine — only >=2 distinct markers suppress.
    _flag_on()
    try:
        res = {'events': [], 'action_items': []}
        em = _email('Week 1',
                    'Week 1 first day is June 29, 2026.',
                    sender='office@campsunshine.com')
        added = _recover_camp_milestones(res, [em], [])
        assert _dates(added) == ['2026-06-29']
    finally:
        _flag_off()


# ---- HIGH 4: abbreviated-date is NOT a false negative ----------------------

def test_high4_weekday_abbrev_period_still_mints():
    _flag_on()
    try:
        res = {'events': [], 'action_items': []}
        em = _email('Camp', 'First day is Sat. June 28, 2026.')
        added = _recover_camp_milestones(res, [em], _children())
        assert _dates(added) == ['2026-06-28']
    finally:
        _flag_off()


def test_high4_weekday_abbrev_last_day_still_mints():
    _flag_on()
    try:
        res = {'events': [], 'action_items': []}
        em = _email('Camp', 'Last day is Mon. July 7, 2026.')
        added = _recover_camp_milestones(res, [em], _children())
        assert _dates(added) == ['2026-07-07']
        assert any('Last Day' in e['title'] for e in added)
    finally:
        _flag_off()
