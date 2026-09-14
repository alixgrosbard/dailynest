"""One fact, one row, however it was worded (founder 2026-09-03).

Every positive case below is a pair of rows that shipped side by side in a
letter DELIVERED the morning of 2026-09-03 (Resend HTML): Kristin Pinnell,
Marisa Rose and the Deitch family. Every negative case is a pair that must
stay two rows: Betty's health forms on three kids, Alix's four Pre-K days,
a canceled concert next to the one that still happens, two schools' first
days, an RSVP next to the thing it RSVPs to.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import row_hygiene as rh
import oneshot_digest as od

KIDS = ['Charlie', 'Anthony', 'Alina']
ORGS = ['Harrison High School', 'Lost Mountain Middle School']


def _ev(title, date=None, kid='', time='', sender='', sid='', **extra):
    row = {'title': title, 'date': date, 'child': kid, 'time': time,
           'source_sender': sender, 'source_email_id': sid}
    row.update(extra)
    return row


def _todo(task, deadline=None, kid='', sender='', sid='', **extra):
    row = {'task': task, 'deadline': deadline, 'child': kid,
           'source_sender': sender, 'source_email_id': sid}
    row.update(extra)
    return row


# --- shipped twins that must now fold ---------------------------------------

def test_kristin_cafeteria_balance_three_ways_is_one_todo():
    a = _todo("Pay Charlie's $2.50 Harrison High cafeteria balance", kid='Charlie',
              sender='a@cobbk12.org', sid='1')
    b = _todo("Pay Charlie's HHS cafeteria balance ($2.50)", kid='Charlie',
              sender='b@myschoolbucks.com', sid='2')
    c = _todo("Pay Charlie's $2.50 cafeteria balance", kid='',
              sender='', sid='')
    assert rh.are_duplicates(a, b, 'action', KIDS, ORGS)
    assert rh.are_duplicates(a, c, 'action', KIDS, ORGS)
    kept, folded = rh.fold_duplicates([a, b, c], 'action', KIDS, ORGS)
    assert len(kept) == 1
    assert len(folded) == 2


def test_marisa_ot_call_three_ways_same_day_same_clock():
    a = _ev('OT follow-up call with Julia Schiavone', '2026-09-09', '', '11:00 AM',
            sender='julia@otkids.com', sid='1')
    b = _ev('OT-Kids: follow-up meeting', '2026-09-09', '', '11:00 AM',
            sender='calendar-notification@google.com', sid='2')
    c = _ev('OT-Kids: follow-up call', '2026-09-09', '', '11:00 AM',
            sender='julia@otkids.com', sid='3')
    kept, folded = rh.fold_duplicates([a, b, c], 'event', ['Jasper', 'Stevie'])
    assert len(kept) == 1
    assert len(folded) == 2


def test_gyfl_season_start_with_and_without_clock():
    a = _ev('GYFL Flag Football: season start', '2026-09-13', 'Jasper Rose', '9:00 AM')
    b = _ev('GYFL Flag Football season starts', '2026-09-13', '')
    assert rh.are_duplicates(a, b, 'event', ['Jasper', 'Stevie'])


def test_lmms_rally_week_two_wordings():
    a = _ev('LMMS: Rally for Childhood Cancer Week', '2026-09-14')
    b = _ev('LMMS Rally Week', '2026-09-14')
    assert rh.are_duplicates(a, b, 'event', KIDS)


def test_marching_band_away_game_named_kid_folds_into_blank_and_keeps_the_kid():
    a = _ev('Marching Band Football Game at North Paulding High School',
            '2026-09-04', 'Charlie', '5:30 PM')
    b = _ev('Harrison Bands: away game at North Paulding', '2026-09-04', '', '5:30 PM')
    assert rh.are_duplicates(a, b, 'event', KIDS, ORGS)
    parsed = {'events': [b, a], 'action_items': []}
    od._one_brain_fold_paraphrase_twins(
        parsed, [{'name': 'Charlie', 'school': 'Harrison High School'}])
    assert len(parsed['events']) == 1
    assert parsed['events'][0]['child'] == 'Charlie'


def test_brightwheel_signup_twice_same_day():
    a = _todo("Sign up for St. Paul's lunch and after-school classes on Brightwheel",
              '2026-09-08')
    b = _todo("Sign up for St. Paul's lunch and after-school classes", '2026-09-08')
    assert rh.are_duplicates(a, b, 'action', ['Jasper', 'Stevie'])


def test_kin_festival_reserve_twice_same_day():
    a = _todo('Reserve a spot for the September 12 KIN Family Festival', '2026-09-12')
    b = _todo('Reserve KIN Family Festival spots', '2026-09-12')
    assert rh.are_duplicates(a, b, 'action', ['Oliver', 'Cody', 'Teddy'])


def test_halloween_parade_school_name_and_its_initials():
    a = _ev("St. Paul's Day School: Halloween Parade and Party", '2026-10-30', '', '12:00 PM')
    b = _ev('SPDS: Halloween Parade and Party', '2026-10-30', '')
    assert not rh.org_prefixes_conflict(a['title'], b['title'])
    assert rh.are_duplicates(a, b, 'event', ['Jasper', 'Stevie'])


def test_simchat_torah_with_and_without_org_prefix():
    a = _ev("Sholom Sprouts: Singin' Swingin' Simchat Torah", '2026-10-03', '', '9:00 AM')
    b = _ev("Singin' Swingin' into Simchat Torah (Ages 0–4)", '2026-10-03', '')
    assert rh.are_duplicates(a, b, 'event', ['Oliver', 'Cody', 'Teddy'])


def test_exact_title_blank_and_named_kid_same_day_same_clock_still_folds():
    a = _ev('Sholom Sprouts: Rosh Hashanah sing-along', '2026-09-12', '', '8:45 AM')
    b = _ev('Sholom Sprouts: Rosh Hashanah sing-along', '2026-09-12', 'Teddy', '8:45 AM')
    assert rh.are_duplicates(a, b, 'event', ['Oliver', 'Cody', 'Teddy'])


def test_add_funds_myschoolbucks_two_notices_undated_same_kid():
    a = _todo("Add funds to Jasper's MySchoolBucks lunch account", None, 'Jasper')
    b = _todo("Add funds to Jasper's MySchoolBucks", None, 'Jasper')
    assert rh.are_duplicates(a, b, 'action', ['Jasper', 'Stevie'])


# --- an event that is its own to-do ------------------------------------------

def test_band_gloves_event_folds_into_its_pick_up_todo():
    ev = _ev('Band glove pick-up at Spirit Shack', '2026-09-03', '', '6:00 PM',
             location='Spirit Shack')
    act = _todo('Pick up band gloves at the Spirit Shack after practice', '2026-09-03')
    assert rh.event_is_its_own_todo(ev, act, KIDS)
    kept, cross = rh.fold_events_into_todos([ev], [act], KIDS)
    assert kept == [] and cross == [(ev, act)]
    parsed = {'events': [ev], 'action_items': [act]}
    od._one_brain_fold_paraphrase_twins(parsed, [{'name': 'Charlie'}])
    assert parsed['events'] == []
    assert parsed['action_items'][0]['time'] == '6:00 PM'
    assert parsed['action_items'][0]['location'] == 'Spirit Shack'


def test_writer_and_published_yom_kippur_are_one_row():
    """Saturday 2026-09-12 luckie HTML: same ECFS closure twice."""
    writer = _ev(
        'Ethical Culture Fieldston School: Yom Kippur — school closed',
        '2026-09-21', 'Jack',
        location='Ethical Culture Fieldston School')
    published = _ev(
        'Yom Kippur - school closed', '2026-09-21', 'Jack',
        location='Ethical Culture Fieldston School',
        _school_calendar=True,
        school_calendar_key='ethical-culture-fieldston-school',
        _school_calendar_key='ethical-culture-fieldston-school',
        _school_calendar_children=['Jack'])
    parsed = {'events': [writer, published], 'action_items': []}
    od._one_brain_fold_paraphrase_twins(
        parsed, [{'name': 'Jack', 'school': 'Ethical Culture Fieldston School'}])
    yom = [e for e in parsed['events']
           if 'Yom Kippur' in (e.get('title') or '')]
    assert len(yom) == 1


def test_dance_workshop_yom_kippur_stays_beside_school_closure():
    """Saturday 2026-09-12 Taryn HTML: studio closed ≠ school closed."""
    dance = _ev('Dance Workshop: closed for Yom Kippur', '2026-09-21',
                'Scarlett', location='Dance Workshop')
    school = _ev('PS 267: no school (Yom Kippur)', '2026-09-21', '',
                 location='PS 267',
                 _school_calendar=True,
                 school_calendar_key='ps-267',
                 _school_calendar_key='ps-267')
    parsed = {'events': [dance, school], 'action_items': []}
    od._one_brain_fold_paraphrase_twins(
        parsed, [{'name': 'Scarlett', 'school': 'PS 267'}])
    assert len(parsed['events']) == 2


def test_signing_up_for_the_asvab_is_not_attending_it():
    ev = _ev('Harrison High School: ASVAB career assessment', '2026-09-14', '', '8:30 AM')
    act = _todo('Sign up for the ASVAB at Harrison High School', '2026-09-14')
    assert not rh.event_is_its_own_todo(ev, act, KIDS)


def test_rsvp_for_the_breakfast_is_not_the_breakfast():
    ev = _ev('TSLC: PreK & Kindergarten parent breakfast', '2026-09-27', '', '9:00 AM')
    act = _todo('RSVP for TSLC PreK & K parent breakfast', '2026-09-27')
    assert not rh.event_is_its_own_todo(ev, act, ['Jasper', 'Stevie'])


def test_confirming_the_practice_works_is_not_the_practice():
    ev = _ev('GYFL Flag Football: first practice', '2026-09-03', 'Jasper Rose', '4:00 PM')
    act = _todo('Confirm Jasper is playing GYFL and Thursday 4 PM practice works',
                '2026-09-03')
    assert not rh.event_is_its_own_todo(ev, act, ['Jasper', 'Stevie'])


# --- pairs that must stay two rows ------------------------------------------

def test_canceled_7th_grade_concert_is_not_the_concert_that_still_happens():
    a = _ev('LMMS Band: 7th grade fall concert canceled', '2026-09-10', '', '6:00 PM')
    b = _ev('Harrison HS Band: Fall concert', '2026-09-10', '')
    c = _ev('Harrison High School Band Concert', '2026-09-10', '', '7:00 PM')
    assert not rh.are_duplicates(a, b, 'event', KIDS, ORGS)
    assert not rh.are_duplicates(a, c, 'event', KIDS, ORGS)
    # ...while the two wordings of the Harrison concert are one row.
    assert rh.are_duplicates(b, c, 'event', KIDS, ORGS)


def test_two_schools_first_day_stay_two_rows():
    a = _ev('CGPS: first day of school', '2026-09-08', 'Owen')
    b = _ev('PS 198: first day of school', '2026-09-08', 'Owen')
    assert rh.org_prefixes_conflict(a['title'], b['title'])
    assert not rh.are_duplicates(a, b, 'event', ['Owen'])


def test_bettys_three_health_forms_on_three_kids_stay_three():
    rows = [_todo('Complete Breck health form', '2026-09-10', k)
            for k in ('Millie', 'Oliver', 'Henry')]
    kept, folded = rh.fold_duplicates(rows, 'action', ['Millie', 'Oliver', 'Henry'])
    assert len(kept) == 3 and not folded


def _opening_event(title, *, child='Family', time='', location='Dance Workshop',
                   description='', source=''):
    return {
        'title': title, 'date': '2026-09-14', 'child': child, 'time': time,
        'location': location, 'description': description,
        'gmail_id': source, 'source_email_id': source,
    }


def test_one_brain_opening_day_different_sources_stay_linkable():
    rows = [
        _opening_event(
            'Dance Workshop: opening day', child='Avery Chen',
            description='Fall classes begin; the studio welcomes families back.',
            source='synthetic-dance-opening'),
        _opening_event(
            'Dance Workshop: first day', location='30 East 60th Street',
            description='Drop-off and pick-up only except Mommy+Me; arrive no more than 10 minutes early.',
            source='synthetic-dance-logistics'),
    ]
    parsed = {'events': rows, 'action_items': []}
    assert not rh.are_duplicates(rows[0], rows[1], 'event')
    od.finalize_one_brain_letter(
        parsed, [{'name': 'Avery Chen'}], today_iso='2026-09-13')
    od.finalize_one_brain_letter(
        parsed, [{'name': 'Avery Chen'}], today_iso='2026-09-13')
    assert len(parsed['events']) == 2
    assert {row['source_email_id'] for row in parsed['events']} == {
        'synthetic-dance-opening', 'synthetic-dance-logistics'}


def test_opening_synonym_different_source_cannot_fall_through_fuzzy_match():
    a = _opening_event(
        'Dance Workshop: opening day welcome families for fall classes',
        source='dance-welcome')
    b = _opening_event(
        'Dance Workshop: first day welcome families for fall classes',
        source='dance-logistics')
    assert not rh.are_duplicates(a, b, 'event')


def test_one_brain_same_source_fold_keeps_combined_description():
    parsed = {'events': [
        _opening_event('Dance Workshop: opening day',
                       source='same-mail',
                       description='Classes welcome families back.'),
        _opening_event('Dance Workshop: first day',
                       source='same-mail',
                       description='Pickup is at the studio.'),
    ], 'action_items': []}
    od.finalize_one_brain_letter(parsed, [], today_iso='2026-09-13')
    assert len(parsed['events']) == 1
    assert 'Classes welcome' in parsed['events'][0]['description']
    assert 'Pickup is at the studio' in parsed['events'][0]['description']


def test_existing_exact_opening_title_still_merges_across_sources():
    a = _opening_event('Dance Workshop: opening day', source='old-source-a')
    b = _opening_event('Dance Workshop: opening day', source='old-source-b')
    assert rh.are_duplicates(a, b, 'event')
    parsed = {'events': [a, b], 'action_items': []}
    od.finalize_one_brain_letter(parsed, [], today_iso='2026-09-13')
    assert len(parsed['events']) == 1


def test_begin_start_enrichment_rows_fold_through_finalizer():
    cases = [
        ('Packer+: Enrichment Courses begin',
         'Packer+: Enrichment Courses start'),
        ('Golf V2: junior classes begin',
         'Golf v.2: junior classes start'),
    ]
    for left, right in cases:
        a = _opening_event(left, location='',
                           description='The program begins this week.',
                           source='synthetic-primary')
        b = _opening_event(right, location='',
                           description='The first session starts Monday.',
                           source='synthetic-followup')
        assert not rh.are_duplicates(a, b, 'event')
        parsed = {'events': [a, b], 'action_items': []}
        od.finalize_one_brain_letter(
            parsed, [], today_iso='2026-09-13')
        assert len(parsed['events']) == 2
        assert {row['source_email_id'] for row in parsed['events']} == {
            'synthetic-primary', 'synthetic-followup'}
        descriptions = {row['description'] for row in parsed['events']}
        assert 'The program begins this week.' in descriptions
        assert 'The first session starts Monday.' in descriptions


def test_begin_start_same_source_folds_and_keeps_both_descriptions():
    for left, right in [
        ('Packer+: Enrichment Courses begin',
         'Packer+: Enrichment Courses start'),
        ('Golf V2: junior classes begin',
         'Golf v.2: junior classes start'),
    ]:
        a = _opening_event(left, location='', source='same-program',
                           description='The program begins this week.')
        b = _opening_event(right, location='', source='same-program',
                           description='The first session starts Monday.')
        assert rh.are_duplicates(a, b, 'event')
        parsed = {'events': [a, b], 'action_items': []}
        od.finalize_one_brain_letter(parsed, [], today_iso='2026-09-13')
        assert len(parsed['events']) == 1
        description = parsed['events'][0]['description']
        assert 'The program begins this week.' in description
        assert 'The first session starts Monday.' in description


@pytest.mark.parametrize('left,right', [
    ('Dance Workshop: opening day', 'Dance Workshop: last day'),
    ('Dance Workshop: opening day', 'Music Workshop: first day'),
])
def test_opening_day_fold_requires_same_event_identity(left, right):
    a = _opening_event(left, child='Family', location='30 East 60th Street',
                       source='same-opening-source')
    b = _opening_event(right, child='Family', location='30 East 60th Street',
                       source='same-opening-source')
    assert not rh.are_duplicates(a, b, 'event')


def test_opening_day_fold_rejects_child_time_location_and_status_conflicts():
    base = _opening_event('Dance Workshop: opening day', child='Avery Chen',
                          time='9:00 AM', location='30 East 60th Street',
                          source='same-opening-source')
    cases = [
        dict(child='Blair Chen'),
        dict(time='10:00 AM'),
        dict(location='5th Avenue Studio'),
        dict(title='Dance Workshop: first day canceled'),
    ]
    for change in cases:
        other = dict(base, title='Dance Workshop: first day')
        other.update(change)
        assert not rh.are_duplicates(base, other, 'event', ['Avery Chen', 'Blair Chen'])


def test_opening_day_finalizer_rejects_conflicting_end_times():
    for first_end, second_end in (
            ('2026-09-14 10:00', '2026-09-14 11:00'),
            ('2026-09-14 10:00', '2026-09-15 10:00')):
        first = _opening_event('Dance Workshop: opening day', time='9:00 AM',
                               source='same-opening-source')
        first['end_time'] = first_end
        second = _opening_event('Dance Workshop: first day', time='9:00 AM',
                                source='same-opening-source')
        second['end_time'] = second_end
        parsed = {'events': [first, second], 'action_items': []}
        assert not rh.are_duplicates(first, second, 'event')
        od.finalize_one_brain_letter(parsed, [], today_iso='2026-09-13')
        assert len(parsed['events']) == 2


def test_opening_day_finalizer_rejects_description_only_status_conflict():
    first = _opening_event(
        'Dance Workshop: opening day',
        description='Opening day is canceled because of construction.',
        source='same-opening-source')
    second = _opening_event(
        'Dance Workshop: first day',
        description='Classes begin at the studio.', source='same-opening-source')
    parsed = {'events': [first, second], 'action_items': []}
    od.finalize_one_brain_letter(parsed, [], today_iso='2026-09-13')
    assert len(parsed['events']) == 2


def test_alixs_four_pre_k_days_on_four_dates_stay_four():
    rows = [_ev('ECFS: Pre-K transition day', d, 'Lucie', '8:30 AM')
            for d in ('2026-09-08', '2026-09-09', '2026-09-10', '2026-09-11')]
    kept, folded = rh.fold_duplicates(rows, 'event', ['Jack', 'Lucie'])
    assert len(kept) == 4 and not folded


def test_two_siblings_tipping_todos_stay_two():
    a = _todo("Tip Millie's camp staff via the Grazzee app", None, 'Millie')
    b = _todo("Tip Oliver's camp staff via the Grazzee app", None, 'Oliver')
    assert not rh.are_duplicates(a, b, 'action', ['Millie', 'Oliver'])


def test_two_clock_times_are_two_rows():
    a = _ev('Harrison Bands: Mini-Camp', '2026-09-12', '', '9:00 AM')
    b = _ev('Harrison Bands: Mini-Camp', '2026-09-12', '', '5:00 PM')
    assert not rh.are_duplicates(a, b, 'event', KIDS)


def test_undated_same_words_from_two_gyms_stay_two_rows():
    a = _todo('RSVP for the open house', None, '', sender='a@gymone.com')
    b = _todo('RSVP for the open house', None, '', sender='b@gymtwo.com')
    assert not rh.are_duplicates(a, b, 'action')


def test_medical_form_and_permission_form_stay_two_rows():
    a = _todo('Submit the medical form', '2026-09-10', 'Owen')
    b = _todo('Submit the permission form', '2026-09-10', 'Owen')
    assert not rh.are_duplicates(a, b, 'action', ['Owen'])
    # A swapped fact noun stays two rows even when the rest matches.
    c = _todo("Submit Owen's medical form to the school office", '2026-09-10', 'Owen')
    d = _todo("Submit Owen's permission form to the school office", '2026-09-10', 'Owen')
    assert not rh.are_duplicates(c, d, 'action', ['Owen'])


def test_ot_call_and_ot_meeting_on_two_days_stay_two_rows():
    a = _ev('OT-Kids: follow-up call', '2026-09-09', '', '11:00 AM')
    b = _ev('OT-Kids: follow-up meeting', '2026-09-16', '', '11:00 AM')
    assert not rh.are_duplicates(a, b, 'event')


def test_reply_about_different_things_stays_two_rows():
    a = _todo('Reply to the teacher about the field trip', '2026-09-04')
    b = _todo('Reply to the teacher about lunch money', '2026-09-04')
    assert not rh.are_duplicates(a, b, 'action')


def test_staggered_orientation_visits_on_two_days_stay_two():
    a = _ev('Rodeph Sholom Room 301 parent orientation', '2026-09-08', 'Cody', '8:30 AM')
    b = _ev('Rodeph Sholom Room 301 parent orientation', '2026-09-09', 'Cody')
    assert not rh.are_duplicates(a, b, 'event', ['Cody'])


def test_curated_row_is_never_the_twin():
    a = _ev('School picnic at Sheep Meadow', '2026-09-08', '', '5:00 PM',
            source_sender='admin manual add')
    b = _ev('Picnic at Sheep Meadow', '2026-09-08', '', '5:00 PM')
    kept, folded = rh.fold_duplicates([b, a], 'event')
    assert len(kept) == 1
    assert kept[0] is a


def test_row_clock_reads_every_common_spelling():
    assert rh.row_clock({'time': '3:45 PM'}) == '15:45'
    assert rh.row_clock({'time': '3:45 p.m.'}) == '15:45'
    assert rh.row_clock({'time': '15:45'}) == '15:45'
    assert rh.row_clock({'time': '3pm'}) == '15:00'
    assert rh.row_clock({'time': '12:00 PM'}) == '12:00'
    assert rh.row_clock({'time': '12:15 AM'}) == '00:15'
    assert rh.row_clock({'time': ''}) == ''
    assert rh.row_clock({'time': 'after practice'}) == ''
