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


# ---------------------------------------------------------------------------
# Meg Vlasto, delivered Sunday 2026-09-20 (Resend HTML), after the 2026-09-12
# "one school holiday is one row" ship: three pairs still rendered twice.
# ---------------------------------------------------------------------------
_MEG_KIDS = [{'name': 'Eddie', 'school': 'Fieldston Middle School'},
             {'name': 'Louie', 'school': 'Ethical Culture Fieldston School'},
             {'name': 'Charlie', 'school': 'Ethical Culture Fieldston School'}]


def _published_closure(title, date, audience):
    return _ev(title, date, '', location='Ethical Culture Fieldston School',
               _school_calendar=True, _school_calendar_kind='no_school',
               school_calendar_key='ethical-culture-fieldston-school',
               _school_calendar_key='ethical-culture-fieldston-school',
               _school_calendar_children=list(audience),
               source='school_calendar')


def test_kid_on_the_row_is_school_evidence_for_a_published_closure():
    """The school's own mail never names the school: "Yom Kippur - school
    closed" pilled Eddie, no location, beside the published ECFS row."""
    published = _published_closure(
        'ECFS: Yom Kippur (school closed)', '2026-09-21',
        ['Eddie', 'Louie', 'Charlie'])
    writer = _ev('Yom Kippur - school closed', '2026-09-21', 'Eddie',
                 sender='Fieldston Middle <news@ecfs.org>', sid='g3')
    parsed = {'events': [published, writer], 'action_items': []}
    od._one_brain_fold_paraphrase_twins(parsed, _MEG_KIDS)
    assert len(parsed['events']) == 1
    assert 'Yom Kippur' in parsed['events'][0]['title']


def test_kids_registered_school_is_evidence_when_audience_is_missing():
    published = _published_closure(
        "ECFS: Indigenous Peoples' Day (school closed)", '2026-10-12', [])
    writer = _ev("Indigenous Peoples' Day - school closed", '2026-10-12',
                 'Louie', sid='g4')
    parsed = {'events': [published, writer], 'action_items': []}
    od._one_brain_fold_paraphrase_twins(parsed, _MEG_KIDS)
    assert len(parsed['events']) == 1


def test_a_kid_at_another_school_does_not_move_a_closure_into_this_calendar():
    published = _published_closure(
        'ECFS: Yom Kippur (school closed)', '2026-09-21', ['Louie'])
    other = _ev('Yom Kippur - school closed', '2026-09-21', 'Nora',
                location='Riverside Day School', sid='g5')
    kids = _MEG_KIDS + [{'name': 'Nora', 'school': 'Riverside Day School'}]
    parsed = {'events': [published, other], 'action_items': []}
    od._one_brain_fold_paraphrase_twins(parsed, kids)
    assert len(parsed['events']) == 2


def test_school_plus_one_word_title_folds_with_its_dated_twin():
    """"ECFS Homecoming" next to "ECFS Homecoming 2026", same day, same
    11:30 clock: one word is proof when the day and the clock agree."""
    a = _ev('ECFS Homecoming 2026', '2026-09-26', '', time='11:30 AM', sid='g1')
    b = _ev('ECFS Homecoming', '2026-09-26', '', time='11:30 AM',
            end_time='4:30 PM', sid='g2')
    orgs = ['Fieldston Middle School', 'Ethical Culture Fieldston School']
    assert rh.are_duplicates(a, b, 'event', ['Eddie'], orgs)
    parsed = {'events': [a, b], 'action_items': []}
    od._one_brain_fold_paraphrase_twins(parsed, _MEG_KIDS)
    assert len(parsed['events']) == 1


def test_one_word_title_needs_the_clock_to_agree():
    orgs = ['Ethical Culture Fieldston School']
    a = _ev('ECFS Homecoming 2026', '2026-09-26', '', time='11:30 AM')
    assert not rh.are_duplicates(
        a, _ev('ECFS Homecoming', '2026-09-26', '', time='3:00 PM'), 'event', [], orgs)
    assert not rh.are_duplicates(
        a, _ev('ECFS Homecoming', '2026-09-26', ''), 'event', [], orgs)
    assert not rh.are_duplicates(
        a, _ev('ECFS Homecoming', '2026-09-27', '', time='11:30 AM'), 'event', [], orgs)
    # The short title must sit inside the long one: a different one-word
    # thing at the same clock is a different thing.
    assert not rh.are_duplicates(
        _ev('ECFS Picnic', '2026-09-26', '', time='11:30 AM'),
        _ev('ECFS Homecoming 2026', '2026-09-26', '', time='11:30 AM'),
        'event', [], orgs)


def test_school_wide_closure_folded_with_a_kid_row_loses_the_kid_pill():
    """Founder 2026-09-21: "why would school closed just be Eddie? We set
    it so it is blank when unsure. She has 3 kids at the same school."
    The writer's row was the fold survivor, so its Eddie pill rode out
    on top of the calendar's three-kid audience."""
    published = _published_closure(
        'ECFS: Yom Kippur (school closed)', '2026-09-21',
        ['Eddie', 'Louie', 'Charlie'])
    published['child'] = 'Family'
    writer = _ev('Yom Kippur - school closed', '2026-09-21', 'Eddie',
                 sender='Fieldston Middle <news@ecfs.org>', sid='g3')
    parsed = {'events': [published, writer], 'action_items': []}
    od.finalize_one_brain_letter(parsed, _MEG_KIDS, '2026-09-20')
    assert len(parsed['events']) == 1
    assert rh.kid_set(parsed['events'][0]['child']) == frozenset()


def test_closure_pilled_one_sibling_at_a_shared_school_names_both():
    """A whole-school day is never one kid's day when a sibling is there
    too. Cal is the only registered kid at Riverside, so his own closure
    keeps his name."""
    kids = [{'name': 'Ana', 'school': 'PS 41'}, {'name': 'Ben', 'school': 'PS 41'},
            {'name': 'Cal', 'school': 'Riverside Day School'}]
    parsed = {'events': [
        _ev('No school - Rosh Hashanah', '2026-09-23', 'Ana', sid='g9'),
        _ev('No school - Rosh Hashanah', '2026-09-23', 'Cal', sid='g10',
            location='Riverside Day School'),
    ], 'action_items': []}
    od.finalize_one_brain_letter(parsed, kids, '2026-09-20')
    by_kid = [r['child'] for r in parsed['events']]
    assert by_kid == ['Ana,Ben', 'Cal']


def test_a_closure_that_names_the_kid_or_a_grade_keeps_its_pill():
    """The must-keep cases: the row's own words name the kid, or a grade
    that fits exactly one registered kid. An unevidenced picnic does not."""
    kids = [{'name': 'Ana', 'school': 'PS 41', 'current_grade': 'K'},
            {'name': 'Ben', 'school': 'PS 41', 'current_grade': '4'}]
    parsed = {'events': [
        _ev('Kindergarten closed Friday for screening', '2026-09-25', 'Ana', sid='g11'),
        _ev("No school for Ana's class (teacher conference)", '2026-09-28', 'Ana', sid='g12'),
        _ev('Fall Picnic', '2026-09-26', 'Ana', sid='g13'),
    ], 'action_items': []}
    od.finalize_one_brain_letter(parsed, kids, '2026-09-20')
    assert [r['child'] for r in parsed['events']] == ['Ana', 'Ana', 'Unknown']


# ---- Emily Arsenault, delivered 2026-09-22: the school calendar's two-day
# MEA break (Oct 15-16) and the school's own email for Oct 15 shipped as two
# rows on Thursday. The one-day email row sits wholly inside the published
# span, so it folds INTO the span and the span survives, Friday included.

_EMILY_KIDS = [{'name': 'August', 'school': 'Keewaydin Elementary'}]


def _keewaydin_break():
    return _ev('Keewaydin: MEA break - no school', '2026-10-15', '',
               end_date='2026-10-16', location='Keewaydin Elementary',
               _school_calendar=True, _school_calendar_kind='no_school',
               school_calendar_key='keewaydin-elementary',
               _school_calendar_key='keewaydin-elementary',
               _school_calendar_children=['August'], source='school_calendar')


def test_one_day_email_closure_inside_a_published_span_folds_into_the_span():
    writer = _ev('MEA break (no school)', '2026-10-15', 'August',
                 sender='Keewaydin <office@mpls.k12.mn.us>', sid='g9')
    parsed = {'events': [_keewaydin_break(), writer], 'action_items': []}
    od._one_brain_fold_paraphrase_twins(parsed, _EMILY_KIDS)
    assert len(parsed['events']) == 1
    kept = parsed['events'][0]
    assert kept['date'] == '2026-10-15' and kept['end_date'] == '2026-10-16'
    assert kept.get('_school_calendar')


def test_a_different_occasion_inside_the_span_stays_its_own_row():
    writer = _ev('Conference make-up day', '2026-10-15', 'August', sid='g10')
    parsed = {'events': [_keewaydin_break(), writer], 'action_items': []}
    od._one_brain_fold_paraphrase_twins(parsed, _EMILY_KIDS)
    assert len(parsed['events']) == 2


def test_an_email_closure_outside_the_span_stays_its_own_row():
    writer = _ev('MEA break (no school)', '2026-10-19', 'August', sid='g11')
    parsed = {'events': [_keewaydin_break(), writer], 'action_items': []}
    od._one_brain_fold_paraphrase_twins(parsed, _EMILY_KIDS)
    assert len(parsed['events']) == 2


def test_a_kid_the_calendar_is_not_for_never_folds_into_its_span():
    writer = _ev('MEA break (no school)', '2026-10-15', 'Nora', sid='g12')
    kids = _EMILY_KIDS + [{'name': 'Nora', 'school': 'Keewaydin Elementary'}]
    parsed = {'events': [_keewaydin_break(), writer], 'action_items': []}
    od._one_brain_fold_paraphrase_twins(parsed, kids)
    assert len(parsed['events']) == 2
