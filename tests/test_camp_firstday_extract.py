"""Two camp first-day extraction fixes, each behind its OWN default-OFF flag.

FIX 1 (CAMP_RANGE_FIRSTDAY_ENABLED): a camp event whose source yields a
date_reader.parse_range is normalized to the FIRST day (rng[0]) + end_date
(rng[1]) — including an AI-emitted end-only event (7/3 -> 6/29). Both dates are
literally present in the body, so nothing is guessed.

FIX 2 (CAMP_CUE_EXTEND_ENABLED): extended camp-event cue vocabulary ('buses
depart', 'leaves for camp', 'visiting day', ...) can mint a dated event when an
ABSOLUTE date sits in cue proximity. No relative-date resolution is added.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from claude_parser import recover_camp_dates


def _email(subject, body, sender='brooke@sldc.com', gid='g1',
           date='Mon, 1 Jun 2026 09:00:00'):
    return {'id': gid, 'subject': subject, 'body': body, 'sender': sender, 'date': date}


_DETECTED = ['sldc.com']
_KIDS = [{'name': 'Charles', 'camp': 'Spring Lake Day Camp'}]


# ============================ FIX 1 ========================================

def test_fix1_range_mints_first_day_with_end(monkeypatch):
    monkeypatch.setenv('CAMP_RANGE_FIRSTDAY_ENABLED', '1')
    res = {'events': [], 'action_items': []}
    em = _email('Spring Lake Day Camp Session 1',
                'Session 1 runs June 29 - July 3, 2026. We cannot wait!')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-06-29'          # first day
    assert (added[0].get('end_date') or '')[:10] == '2026-07-03'


def test_fix1_existing_end_only_event_corrected_to_first_day(monkeypatch):
    monkeypatch.setenv('CAMP_RANGE_FIRSTDAY_ENABLED', '1')
    # AI emitted an end-only event (the bug): dated 7/3, no start.
    res = {'events': [
        {'title': 'Session 1', 'date': '2026-07-03', 'gmail_id': 'g1',
         'source_email_id': 'g1', 'activity_type': 'camp'},
    ], 'action_items': []}
    em = _email('Spring Lake Day Camp Session 1',
                'Session 1 runs June 29 - July 3, 2026.')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    # No new event minted (source already had one); the existing one is corrected.
    assert added == []
    ev = res['events'][0]
    assert ev['date'][:10] == '2026-06-29'                # corrected to start
    assert (ev.get('end_date') or '')[:10] == '2026-07-03'


def test_fix1_numeric_noyear_range_first_day(monkeypatch):
    monkeypatch.setenv('CAMP_RANGE_FIRSTDAY_ENABLED', '1')
    res = {'events': [], 'action_items': []}
    em = _email('Spring Lake Day Camp', 'Session 1 runs 6/29 - 7/3 this summer.')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-06-29'
    assert (added[0].get('end_date') or '')[:10] == '2026-07-03'


def test_fix1_flag_off_existing_end_only_untouched(monkeypatch):
    monkeypatch.delenv('CAMP_RANGE_FIRSTDAY_ENABLED', raising=False)
    res = {'events': [
        {'title': 'Session 1', 'date': '2026-07-03', 'gmail_id': 'g1',
         'source_email_id': 'g1', 'activity_type': 'camp'},
    ], 'action_items': []}
    em = _email('Spring Lake Day Camp Session 1',
                'Session 1 runs June 29 - July 3, 2026.')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    assert added == []
    ev = res['events'][0]
    assert ev['date'][:10] == '2026-07-03'                # UNCHANGED (legacy)
    assert not ev.get('end_date')


def test_fix1_flag_off_minted_legacy_behavior(monkeypatch):
    # Legacy: cue sits near the START, so end_date still attaches (no first-day
    # normalization machinery). Behavior must be identical to pre-fix.
    monkeypatch.delenv('CAMP_RANGE_FIRSTDAY_ENABLED', raising=False)
    res = {'events': [], 'action_items': []}
    em = _email('Spring Lake Day Camp', 'Session 1 runs June 29 - July 3, 2026.')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-06-29'
    assert (added[0].get('end_date') or '')[:10] == '2026-07-03'


# ---- FIX 1: real prod camp formats parse_range alone misses ---------------

# Exact Heather/Spring Lake string from prod: comma-separated, WITH years.
_HEATHER = 'Session 5 / Multi Sports Camp, 6/29/2026, 7/3/2026'


def test_fix1_heather_comma_string_mints_first_day(monkeypatch):
    monkeypatch.setenv('CAMP_RANGE_FIRSTDAY_ENABLED', '1')
    res = {'events': [], 'action_items': []}
    em = _email(_HEATHER, 'Looking forward to seeing your camper!')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-06-29'          # first day (the anchor fix)
    assert (added[0].get('end_date') or '')[:10] == '2026-07-03'


def test_fix1_dash_with_years_mints_first_day(monkeypatch):
    monkeypatch.setenv('CAMP_RANGE_FIRSTDAY_ENABLED', '1')
    res = {'events': [], 'action_items': []}
    em = _email('Spring Lake Day Camp Session 1',
                'Session 1 runs 6/29/2026 - 7/3/2026.')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-06-29'
    assert (added[0].get('end_date') or '')[:10] == '2026-07-03'


def test_fix1_heather_existing_end_only_corrected(monkeypatch):
    monkeypatch.setenv('CAMP_RANGE_FIRSTDAY_ENABLED', '1')
    res = {'events': [
        {'title': 'Multi Sports Camp', 'date': '2026-07-03', 'gmail_id': 'g1',
         'source_email_id': 'g1', 'activity_type': 'camp'},
    ], 'action_items': []}
    em = _email(_HEATHER, 'Looking forward to seeing your camper!')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    assert added == []
    ev = res['events'][0]
    assert ev['date'][:10] == '2026-06-29'                # corrected to first day
    assert (ev.get('end_date') or '')[:10] == '2026-07-03'


def test_fix1_flag_off_comma_and_dash_unchanged(monkeypatch):
    monkeypatch.delenv('CAMP_RANGE_FIRSTDAY_ENABLED', raising=False)
    # Comma form (shared parse_range returns None) -> existing end-only event is
    # NOT corrected and no end_date is fabricated.
    res = {'events': [
        {'title': 'Multi Sports Camp', 'date': '2026-07-03', 'gmail_id': 'g1',
         'source_email_id': 'g1', 'activity_type': 'camp'},
    ], 'action_items': []}
    em = _email(_HEATHER, 'Looking forward to seeing your camper!')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    assert added == []                                    # source already had an event
    assert res['events'][0]['date'][:10] == '2026-07-03'  # UNCHANGED
    assert not res['events'][0].get('end_date')

    # Dash-with-years form, fresh: legacy mints the cue date, no end_date.
    res2 = {'events': [], 'action_items': []}
    em2 = _email('Spring Lake Day Camp Session 1',
                 'Session 1 runs 6/29/2026 - 7/3/2026.')
    added2 = recover_camp_dates(res2, [em2], _KIDS, detected_camp_domains=_DETECTED)
    assert len(added2) == 1
    assert added2[0]['date'][:10] == '2026-06-29'
    assert not added2[0].get('end_date')                 # shared parse_range missed it


# ============================ FIX 2 ========================================

def test_fix2_buses_depart_mints_date(monkeypatch):
    monkeypatch.setenv('CAMP_CUE_EXTEND_ENABLED', '1')
    res = {'events': [], 'action_items': []}
    em = _email('Transportation', 'Buses depart 6/28 for camp. See you there.',
                sender='transport@sldc.com')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-06-28'
    # Confirms the minted event carries the source gmail_id so dateless same-source
    # to-dos can fold under it (SAME_SOURCE_FOLD_MIN).
    assert added[0]['gmail_id'] == 'g1'
    assert added[0]['source_email_id'] == 'g1'


def test_fix2_departs_without_absolute_date_mints_nothing(monkeypatch):
    monkeypatch.setenv('CAMP_CUE_EXTEND_ENABLED', '1')
    res = {'events': [], 'action_items': []}
    em = _email('Bus tour', 'Our bus tour departs soon, sign up today!',
                sender='transport@sldc.com')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    assert added == []          # no ABSOLUTE date -> nothing minted (no relative)


def test_fix2_commerce_veto_still_blocks(monkeypatch):
    monkeypatch.setenv('CAMP_CUE_EXTEND_ENABLED', '1')
    res = {'events': [], 'action_items': []}
    em = _email('Gear', 'Summer sale! Buses depart 6/28, 50% off all gear.',
                sender='transport@sldc.com')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    assert added == []          # commerce context near the date vetoes it


def test_fix2_flag_off_new_cue_mints_nothing(monkeypatch):
    monkeypatch.delenv('CAMP_CUE_EXTEND_ENABLED', raising=False)
    res = {'events': [], 'action_items': []}
    em = _email('Transportation', 'Buses depart 6/28 for camp.',
                sender='transport@sldc.com')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    assert added == []          # 'depart' is not a base cue


# ============================ FIX 3 ========================================
# Wrong-session SUPPRESS guard (CAMP_SESSION_SAFE_DATE): a multi-session blast
# with only a domain (Family) match must NOT stamp the first session's date.

_FS = ['futurestars.com']
_BLAST = ('Session 1 starts 6/29/2026. Session 2 starts 7/13/2026. '
          'Session 3 starts 8/4/2026. Reserve your spot.')


def test_fix3_multisession_family_goes_date_to_confirm(monkeypatch):
    monkeypatch.setenv('CAMP_SESSION_SAFE_DATE', '1')
    res = {'events': [], 'action_items': []}
    # known child 'Charles' is NOT named in the body -> Family-by-domain only.
    em = _email('Future Stars Summer Sessions', _BLAST,
                sender='info@futurestars.com')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_FS)
    assert len(added) == 1                       # surfaced, never dropped
    ev = added[0]
    assert ev.get('_date_stripped') is True      # -> 'Date to confirm' section
    assert ev.get('date') == ''                  # no guessed date
    assert ev.get('child') in ('Family', None)
    # crucially: June 29 (session 1) is NOT stamped
    assert '2026-06-29' not in str(ev)


def test_fix3_single_confirmation_keeps_date(monkeypatch):
    monkeypatch.setenv('CAMP_SESSION_SAFE_DATE', '1')
    res = {'events': [], 'action_items': []}
    em = _email('Future Stars Session 5',
                'Charles is enrolled in Session 5, which starts 8/4/2026. '
                'See you then!', sender='info@futurestars.com')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_FS)
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-08-04'
    assert not added[0].get('_date_stripped')


def test_fix3_multisession_child_confirms_minted_date_keeps(monkeypatch):
    # Multi-session email, but the registered child sits next to EXACTLY the date
    # we mint (the first cue-near date) -> confident, keep it.
    monkeypatch.setenv('CAMP_SESSION_SAFE_DATE', '1')
    res = {'events': [], 'action_items': []}
    body = ('Charles is enrolled in Session 5 which starts 8/4/2026. '
            'We will share packing lists and bus details closer to the date. '
            'For reference, our other 2026 offerings run 6/29/2026 and 7/13/2026.')
    em = _email('Future Stars', body, sender='info@futurestars.com')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_FS)
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-08-04'   # the child's confirmed session
    assert not added[0].get('_date_stripped')


def test_fix3_single_session_range_not_suppressed(monkeypatch):
    # A clean single session expressed as a range must NOT trip the guard.
    monkeypatch.setenv('CAMP_SESSION_SAFE_DATE', '1')
    res = {'events': [], 'action_items': []}
    em = _email('Spring Lake Day Camp', 'Session 1 runs June 29 - July 3, 2026.',
                sender='brooke@sldc.com')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-06-29'
    assert not added[0].get('_date_stripped')


def test_fix3_flag_off_multisession_unchanged(monkeypatch):
    monkeypatch.delenv('CAMP_SESSION_SAFE_DATE', raising=False)
    res = {'events': [], 'action_items': []}
    em = _email('Future Stars Summer Sessions', _BLAST,
                sender='info@futurestars.com')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_FS)
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-06-29'    # legacy: first cue date stamped
    assert not added[0].get('_date_stripped')


def test_fix3_session_ambiguous_unit():
    import datetime
    from claude_parser import _camp_session_ambiguous
    import date_reader
    a = datetime.date(2026, 6, 1)
    multi = _BLAST
    hits = date_reader.find_dates(multi, anchor=a)
    # no child confirms 6/29 -> ambiguous
    assert _camp_session_ambiguous(multi, hits, [{'name': 'Charles'}],
                                   '2026-06-29', a) is True
    # single date -> never ambiguous
    one = 'Session 5 starts 8/4/2026.'
    h1 = date_reader.find_dates(one, anchor=a)
    assert _camp_session_ambiguous(one, h1, [], '2026-08-04', a) is False


# ===================== RED-TEAM REPROS: BUG A =============================
# _camp_parse_range must not pair a comma MILESTONE LIST, nor a reversed pair.

import datetime as _dt
from claude_parser import _camp_parse_range

_A = _dt.date(2026, 6, 1)


def test_bugA_three_date_keydates_is_not_a_range():
    # 'key dates: 6/29, 7/24, 8/14' -> 7/24 is visiting day, NOT a range end.
    assert _camp_parse_range(
        'Camp key dates: 06/29/2026, 07/24/2026, 08/14/2026', anchor=_A) is None


def test_bugA_reversed_comma_pair_is_not_a_range():
    assert _camp_parse_range('Important: 08/14/2026, 06/29/2026', anchor=_A) is None


def test_bugA_two_date_comma_session_still_a_range():
    # Heather session form (exactly two dates, ascending) stays a range.
    assert _camp_parse_range(
        'Session 5 / Multi Sports Camp, 6/29/2026, 7/3/2026', anchor=_A) \
        == ('2026-06-29', '2026-07-03')


def test_bugA_reversed_pair_does_not_move_primary_date(monkeypatch):
    monkeypatch.setenv('CAMP_RANGE_FIRSTDAY_ENABLED', '1')
    # An existing correct first-day event (6/29) for a camp email whose body lists
    # dates END-FIRST must NOT be moved to the later date (8/14).
    res = {'events': [
        {'title': 'First day', 'date': '2026-06-29', 'gmail_id': 'g1',
         'source_email_id': 'g1', 'activity_type': 'camp'},
    ], 'action_items': []}
    em = _email('Spring Lake Day Camp key dates',
                'Key dates: 08/14/2026, 06/29/2026.')
    recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    assert res['events'][0]['date'][:10] == '2026-06-29'   # NOT moved to 8/14


def test_bugA_three_date_list_does_not_attach_wrong_end(monkeypatch):
    monkeypatch.setenv('CAMP_RANGE_FIRSTDAY_ENABLED', '1')
    res = {'events': [
        {'title': 'First day of camp', 'date': '2026-06-29', 'gmail_id': 'g1',
         'source_email_id': 'g1', 'activity_type': 'camp'},
    ], 'action_items': []}
    em = _email('Future Stars key dates',
                'Camp key dates: 06/29/2026, 07/24/2026, 08/14/2026.',
                sender='info@futurestars.com')
    recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_FS)
    ev = res['events'][0]
    assert ev['date'][:10] == '2026-06-29'
    assert (ev.get('end_date') or '')[:10] != '2026-07-24'   # 7/24 is not the end


# ===================== RED-TEAM REPROS: BUG B =============================
# Bare 'arrival'/'departs' must not fire; merch-shipping must be vetoed.

def test_bugB_returning_campers_arrival_mints_nothing(monkeypatch):
    monkeypatch.setenv('CAMP_CUE_EXTEND_ENABLED', '1')
    res = {'events': [], 'action_items': []}
    em = _email('Welcome back', 'Returning campers arrival is 06/22/2026.',
                sender='info@futurestars.com')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_FS)
    assert added == []          # bare 'arrival' is no longer a cue


def test_bugB_uniform_order_warehouse_mints_nothing(monkeypatch):
    monkeypatch.setenv('CAMP_CUE_EXTEND_ENABLED', '1')
    res = {'events': [], 'action_items': []}
    em = _email('Your uniform order',
                'Your uniform order departs our warehouse 07/15/2026.',
                sender='info@futurestars.com')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_FS)
    assert added == []          # no 'bus departs' cue + commerce/warehouse veto


def test_bugB_real_bus_departs_still_mints(monkeypatch):
    monkeypatch.setenv('CAMP_CUE_EXTEND_ENABLED', '1')
    res = {'events': [], 'action_items': []}
    em = _email('Transportation', 'Bus departs 6/28 for camp.',
                sender='transport@sldc.com')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-06-28'


def test_bugB_real_arrival_day_still_mints(monkeypatch):
    monkeypatch.setenv('CAMP_CUE_EXTEND_ENABLED', '1')
    res = {'events': [], 'action_items': []}
    em = _email('Welcome', 'Arrival day is 6/29.', sender='brooke@sldc.com')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-06-29'


# ===================== RED-TEAM REPROS: BUG C =============================
# Labeled single-camp milestones must NOT be judged multi-session.

def test_bugC_labeled_milestones_keep_first_day(monkeypatch):
    monkeypatch.setenv('CAMP_SESSION_SAFE_DATE', '1')
    res = {'events': [], 'action_items': []}
    em = _email('Summer schedule',
                'First day 6/29/2026, Visiting Day 7/24/2026, Last day 8/14/2026.',
                sender='info@futurestars.com')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_FS)
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-06-29'      # real first day kept
    assert not added[0].get('_date_stripped')


def test_bugC_true_multisession_still_degrades(monkeypatch):
    monkeypatch.setenv('CAMP_SESSION_SAFE_DATE', '1')
    res = {'events': [], 'action_items': []}
    em = _email('Summer 2026 sessions',
                'Session A starts 6/7/2026. Session B starts 6/14/2026.',
                sender='info@futurestars.com')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_FS)
    assert len(added) == 1
    assert added[0].get('_date_stripped') is True
    assert added[0].get('date') == ''


# ================= RED-TEAM ROUND 2: RESIDUAL A ===========================
# bare-comma pair must reject when a date is near a NON-session (packet) cue.

_PACKET = 'We mailed your packet 6/15/2026, 6/29/2026 is the first day of camp.'


def test_residualA_packet_date_not_paired_as_range():
    assert _camp_parse_range(_PACKET, anchor=_A) is None


def test_residualA_heather_session_still_a_range():
    assert _camp_parse_range(
        'Session 5 / Multi Sports Camp, 6/29/2026, 7/3/2026', anchor=_A) \
        == ('2026-06-29', '2026-07-03')


def test_residualA_packet_repro_mints_first_day_not_packet(monkeypatch):
    monkeypatch.setenv('CAMP_RANGE_FIRSTDAY_ENABLED', '1')
    res = {'events': [], 'action_items': []}
    em = _email('Welcome to camp', _PACKET)
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_DETECTED)
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-06-29'      # first day, NOT 6/15
    assert (added[0].get('end_date') or '')[:10] != '2026-06-29'
    assert '2026-06-15' not in str(added[0])


# ================= RED-TEAM ROUND 2: RESIDUAL C ===========================
# per-session labeling must not evade the multi-session guard.

def test_residualC_labeled_per_session_blast_degrades(monkeypatch):
    monkeypatch.setenv('CAMP_SESSION_SAFE_DATE', '1')
    res = {'events': [], 'action_items': []}
    em = _email('Summer 2026',
                'Session 1 first day 6/29/2026, Session 2 first day 7/24/2026, '
                'Session 3 first day 8/14/2026.',
                sender='info@futurestars.com')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_FS)
    assert len(added) == 1
    assert added[0].get('_date_stripped') is True     # degraded: which session?
    assert added[0].get('date') == ''


def test_residualC_single_camp_labeled_milestones_still_kept(monkeypatch):
    # The same milestone-label set, but ONE camp (no repeated 'Session N') ->
    # not ambiguous, first day kept.
    monkeypatch.setenv('CAMP_SESSION_SAFE_DATE', '1')
    res = {'events': [], 'action_items': []}
    em = _email('Summer schedule',
                'First day 6/29/2026, Visiting Day 7/24/2026, Last day 8/14/2026.',
                sender='info@futurestars.com')
    added = recover_camp_dates(res, [em], _KIDS, detected_camp_domains=_FS)
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-06-29'
    assert not added[0].get('_date_stripped')
