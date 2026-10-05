"""Repeats the grader and the fold both missed in the Sunday letters of
2026-10-04 (read off delivered Resend HTML), each beside its nearest
must-stay-two case.

Alix: "Ethical Culture Fieldston School: Photo Day" and "EC Photo Day" on
Oct 27; "ECFS 2S: Brooklyn Grange field trip · 9:00 AM" and "2S: Brooklyn
Grange field trip" on Oct 7. Jen Himmel: "Rodeph Sholom School: Central
Park Fun Run · 9:00 AM" and "Kids Fun Run" on Oct 24. The grader found 0
of the 3 (checklist, Oct 5: "the nightly grader caught only 3 of the 11").
The grader and the render fold share one comparator, so every case here is
checked on both.
"""

import letter_standard as ls
import row_hygiene as rh
from tests.test_letter_standard import _letter, _row, _section

ECFS = ['Ethical Culture Fieldston School']
RSS = ['Rodeph Sholom School', 'Horace Mann School']


def _ev(title, date, time='', kids=None):
    return {'kind': 'event', 'title': title, 'date': date, 'time': time,
            'kids': list(kids or []), 'child': ','.join(kids or []),
            'description': '', 'end_date': '', 'nested': False, 'parent': None}


def _same(a, b, kids, orgs):
    return (rh.are_duplicates(a, b, 'event', kids, orgs)
            and ls._html_twins(a, b, kids, orgs))


def test_the_schools_initials_with_no_colon_are_the_school():
    assert rh.expand_leading_school_token('EC Photo Day', ECFS) == \
        'Ethical Culture Fieldston School: Photo Day'
    assert rh.expand_leading_school_token('ECFS Homecoming', ECFS) == \
        'Ethical Culture Fieldston School: Homecoming'
    # A division or a thing in its own right is never a school.
    assert rh.expand_leading_school_token('MS Band concert', ECFS) == 'MS Band concert'
    assert rh.expand_leading_school_token('PE uniform day', ECFS) == 'PE uniform day'
    # A colon prefix belongs to expand_leading_initialism, not here.
    assert rh.expand_leading_school_token('CRS Youth Group: Trail', ECFS) == 'CRS Youth Group: Trail'
    # Two registered schools that share initials: no guess.
    assert rh.expand_leading_school_token(
        'HM parade', ['Horace Mann School', 'Hunter Montessori']) == 'HM parade'


def test_the_scope_alone_is_the_school_plus_scope_said_short():
    a, b = rh.share_school_prefix('ECFS 2S: Brooklyn Grange field trip',
                                  '2S: Brooklyn Grange field trip', ECFS)
    assert b == 'ECFS 2S: Brooklyn Grange field trip'
    # A different scope is a different class; nothing is rewritten.
    a, b = rh.share_school_prefix('ECFS 2S: field trip', '4S: field trip', ECFS)
    assert b == '4S: field trip'


def test_photo_day_said_twice_folds():
    assert _same(_ev('Ethical Culture Fieldston School: Photo Day', '2026-10-27'),
                 _ev('EC Photo Day', '2026-10-27'), ['Jack', 'Lucie'], ECFS)


def test_the_class_trip_said_twice_folds():
    assert _same(_ev('ECFS 2S: Brooklyn Grange field trip', '2026-10-07', '9:00 AM', ['Jack']),
                 _ev('2S: Brooklyn Grange field trip', '2026-10-07'), ['Jack', 'Lucie'], ECFS)


def test_the_kids_race_is_the_fun_run():
    assert _same(_ev('Rodeph Sholom School: Central Park Fun Run', '2026-10-24', '9:00 AM'),
                 _ev('Kids Fun Run', '2026-10-24'), ['Ari', 'Isabel'], RSS)


def test_two_schools_two_classes_two_days_two_things_stay_two():
    kids = ['Jack', 'Lucie']
    assert not _same(_ev('ECFS: Picture Day', '2026-10-27'),
                     _ev('Avenues: Picture Day', '2026-10-27'), kids, ECFS)
    assert not _same(_ev('ECFS 2S: Brooklyn Grange field trip', '2026-10-07', '9:00 AM'),
                     _ev('ECFS 4S: Brooklyn Grange field trip', '2026-10-07', '9:00 AM'), kids, ECFS)
    assert not _same(_ev('EC Photo Day', '2026-10-27'), _ev('EC Photo Day', '2026-10-22'), kids, ECFS)
    assert not _same(_ev('EC Photo Day', '2026-10-27'), _ev('EC Field Day', '2026-10-27'), kids, ECFS)
    # The parents' race beside the kids' race is two races.
    assert not _same(_ev('Rodeph Sholom School: Parents Fun Run', '2026-10-24', '9:00 AM'),
                     _ev('Kids Fun Run', '2026-10-24'), ['Ari'], RSS)


def test_the_grader_now_sees_all_three_in_a_delivered_letter():
    roster = [{'name': 'Jack', 'school': 'Ethical Culture Fieldston School'},
              {'name': 'Lucie', 'school': 'Ethical Culture Fieldston School'}]
    html = _letter(
        _section('Later'),
        _row('ECFS 2S: Brooklyn Grange field trip', 'Wed, Oct 7', '9:00 AM', kid='Jack', rid='a'),
        _row('2S: Brooklyn Grange field trip', 'Wed, Oct 7', rid='b'),
        _row('Ethical Culture Fieldston School: Photo Day', 'Tue, Oct 27', rid='c'),
        _row('EC Photo Day', 'Tue, Oct 27', rid='d'),
        _row('ECFS: Homecoming 2026', 'Sat, Oct 24', rid='e'),
        _row('Family photo session', 'Sat, Oct 17', '1:30 PM', rid='f'))
    res = ls.grade(html, '', roster, local_hour=7)
    pairs = [f['detail'] for f in res['findings'] if f['rule'] == 'one_fact_one_row']
    assert len(pairs) == 2
    assert any('Brooklyn Grange' in p for p in pairs)
    assert any('Photo Day' in p for p in pairs)


def test_an_internal_label_never_leads_a_title():
    assert rh.clean_title("Now 30 days out: St. Paul's Day School: Halloween Parade - Noon Dismissal") == \
        "St. Paul's Day School: Halloween Parade - Noon Dismissal"
    assert rh.clean_title('New: Picture Day') == 'Picture Day'
    assert rh.clean_title('Heads-up: early dismissal') == 'early dismissal'
    # Real words that merely start the same way stay.
    assert rh.clean_title('Newport Beach trip') == 'Newport Beach trip'
    assert rh.clean_title('Now is the time to register') == 'Now is the time to register'
    assert rh.strip_internal_label('New:') == 'New:'
