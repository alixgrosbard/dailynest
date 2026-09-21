"""One fact, one row -- graded off the letters that were DELIVERED.

Every case in this file is a pair of rows that a real family opened in
Gmail on 2026-09-19, 2026-09-20 or 2026-09-21 (Resend HTML, never a log
line). The positives shipped twice and must fold to one row; the
negatives shipped twice and are right that way, so folding either of them
would delete something a parent needs.
"""

import row_hygiene as rh


def _row(kind, title, date='', clock='', child=''):
    key = 'task' if kind == 'action' else 'title'
    day = 'deadline' if kind == 'action' else 'date'
    return {key: title, day: date, 'time': clock, 'child': child}


def _folds(kind, a, b, kids=(), orgs=()):
    first, second = _row(kind, *a), _row(kind, *b)
    forward = rh.are_duplicates(first, second, kind, list(kids), list(orgs))
    backward = rh.are_duplicates(second, first, kind, list(kids), list(orgs))
    assert forward == backward, 'the fold must not depend on row order'
    return forward


# --------------------------------------------------------------- repeats

class TestDeliveredRepeatsFold:
    def test_jen_himmel_the_same_bus_errand_written_two_ways(self):
        # Delivered 2026-09-20: one nested under the Chess ASP event, one
        # standing on its own line, both Thursday Sep 24.
        assert _folds(
            'action',
            ("Meet Ari's Chess ASP bus 5 minutes before drop-off", '2026-09-24'),
            ("Be at Ari's Chess ASP bus stop 5 minutes before drop-off",
             '2026-09-24'),
            kids=['Ari', 'Isabel'], orgs=['Horace Mann'])

    def test_jen_himmel_one_shabbat_ten_minutes_apart(self):
        # Delivered 2026-09-20: the drop-off window at 8:15 and the
        # service it opens at 8:25, from two emails, both Friday Sep 25.
        assert _folds(
            'event',
            ('Rodeph Sholom: All School Shabbat and Friday Classroom Drop-Off',
             '2026-09-25', '08:15'),
            ('Rodeph Sholom School: All School Shabbat', '2026-09-25', '08:25'),
            kids=['Ari', 'Isabel'], orgs=['Rodeph Sholom School'])

    def test_erica_cohn_the_weekday_is_the_date_said_twice(self):
        # Delivered 2026-09-20: both rows Tuesday Sep 22.
        assert _folds(
            'event',
            ('Danceworks: Ballet/Tap class', '2026-09-22'),
            ('Danceworks: Tuesday Ballet/Tap', '2026-09-22'),
            kids=['Meyer', 'Davey'])

    def test_erica_cohn_the_party_without_its_place(self):
        # Delivered 2026-09-20: the dated party, and the same party again
        # in the undated pile with the venue dropped.
        assert _folds(
            'event',
            ("Blake's 5th Birthday at Snapology", '2026-10-04', '15:30'),
            ("Blake's 5th Birthday",),
            kids=['Meyer', 'Davey'])

    def test_karyn_marciniak_one_evaluation_at_one_oclock(self):
        # Delivered 2026-09-20: same org, same day, same 4:00 PM.
        assert _folds(
            'event',
            ('RSM Upper West Side: evaluation', '2026-09-20', '16:00'),
            ('RSM Manhattan: UWS Evaluation', '2026-09-20', '16:00'),
            kids=['Hazel', 'Etta'])

    def test_karyn_marciniak_the_same_name_tag_errand(self):
        # Delivered 2026-09-20: "Create ..." and "Make ..." are one errand;
        # the opening verb is how it was written, not a second thing to do.
        assert _folds(
            'action',
            ('Create a name tag with your cell number before RE', '2026-09-20'),
            ('Make Sunday name tags with a cell number', '2026-09-20'),
            kids=['Hazel', 'Etta'])

    def test_karyn_marciniak_initialism_means_the_words_it_stands_for(self):
        # Delivered 2026-09-20: "RE" and "Religious Education", one dated
        # and one not.
        assert _folds(
            'action',
            ('Register your student for 2026-2027 RE', '2026-09-20'),
            ('Register for 2026-2027 Religious Education',),
            kids=['Hazel', 'Etta'])

    def test_karyn_marciniak_classes_begin_is_the_first_sunday(self):
        assert _folds(
            'event',
            ('Fourth Universalist: RE classes begin', '2026-09-20'),
            ('Fourth Universalist: first Sunday of Religious Education',
             '2026-09-20'),
            kids=['Hazel', 'Etta'])

    def test_karyn_marciniak_an_org_called_by_its_initials(self):
        # "CMA Upper West Side" is Champions Martial Arts with its branch
        # after it, not a second organisation.
        assert not rh.org_prefixes_conflict(
            'Champions Martial Arts: Back-to-School Party',
            'CMA Upper West Side: Back-to-School Party')


class TestDeliveredRowsThatMustStayTwo:
    def test_two_services_over_an_hour_apart_are_two_services(self):
        # Delivered 2026-09-20 to Jen Himmel: the Sholom Sprouts service at
        # 4:30 and the general one at 5:45 are genuinely two.
        assert not _folds(
            'event',
            ('CRS: Sholom Sprouts Family Shabbat Together', '2026-09-25', '16:30'),
            ('CRS: Family Shabbat Together', '2026-09-25', '17:45'),
            kids=['Ari', 'Isabel'])

    def test_two_forms_on_one_day_are_two_forms(self):
        assert not _folds(
            'action',
            ('Submit medical form for Ari', '2026-09-25'),
            ('Submit permission form for Ari', '2026-09-25'), kids=['Ari'])

    def test_two_birthday_parties_on_one_afternoon(self):
        # Delivered 2026-09-20 to Meg Vlasto, both Sunday Sep 27.
        assert not _folds(
            'event',
            ("Aiden's 10th birthday party", '2026-09-27'),
            ("Ian's belated 9th birthday party", '2026-09-27'))

    def test_two_test_subjects_on_two_days(self):
        # Delivered 2026-09-20 to Jenna Wood.
        assert not _folds(
            'event',
            ('Munsey Park: Fall NWEA Math', '2026-09-24'),
            ('Munsey Park: Fall NWEA ELA', '2026-09-28'),
            kids=['Della'], orgs=['Munsey Park'])

    def test_the_same_class_on_two_days(self):
        # Delivered 2026-09-19 to Frances Fontaine: 4T Swim four times in
        # one letter, on four different days.
        assert not _folds('event', ('4T Swim', '2026-09-22'),
                          ('4T Swim', '2026-09-25'), kids=['Florie'])

    def test_a_morning_and_an_afternoon_session(self):
        assert not _folds(
            'event', ('Soccer Stars: mini camp', '2026-09-22', '09:00'),
            ('Soccer Stars: mini camp', '2026-09-22', '17:00'), kids=['Ari'])

    def test_two_games_half_an_hour_apart(self):
        # The near-clock rule needs one title INSIDE the other. Two
        # opponents are a swap, so these stay two games.
        assert not _folds(
            'event', ('MPAL: game vs Huntington', '2026-09-20', '09:00'),
            ('MPAL: game vs Smithtown', '2026-09-20', '09:30'), kids=['Della'])

    def test_two_things_to_bring(self):
        assert not _folds('action', ('Bring soccer cleats', '2026-09-22'),
                          ('Bring soccer shirt', '2026-09-22'), kids=['Ari'])

    def test_an_undated_row_never_eats_a_sibling(self):
        assert not _folds(
            'event', ("Ari's 5th Birthday at Snapology", '2026-10-04'),
            ("Isabel's 5th Birthday",), kids=['Ari', 'Isabel'])

    def test_an_undated_row_with_nothing_distinctive_stays(self):
        # "Bring a snack" inside "Bring a snack to the class party" has no
        # name and no number, so the words are not proof on their own.
        assert not _folds('action', ('Bring a snack to the class party',
                                     '2026-09-24'), ('Bring a snack',))

    def test_two_schools_closed_on_one_day_are_two_rows(self):
        # Delivered 2026-09-19 to Frances Fontaine: three schools, three
        # closures, one Monday.
        assert not _folds(
            'event', ('PS 198: Yom Kippur - schools closed', '2026-09-21'),
            ('Sacred Heart: Mass of the Holy Spirit', '2026-09-21'),
            kids=['Florie', 'Carlin'])


class TestTheWordingRulesThemselves:
    def test_a_plural_is_the_same_word(self):
        assert rh._stem('tags') == rh._stem('tag')

    def test_class_does_not_lose_its_second_s(self):
        assert rh._stem('class') == 'class' == rh._stem('classes')

    def test_a_three_letter_word_keeps_its_s(self):
        assert rh._stem('bus') == 'bus'

    def test_an_initialism_is_only_read_when_it_is_written_in_capitals(self):
        assert rh.acronym_expansions('sign up for re today',
                                     'Religious Education starts') == {}
        assert rh.acronym_expansions('Sign up for RE today',
                                     'Religious Education starts') == {
            're': ('religious', 'education')}

    def test_clocks_minutes_apart(self):
        assert rh.clocks_are_minutes_apart('08:15', '08:25')
        assert not rh.clocks_are_minutes_apart('16:30', '17:45')
        assert not rh.clocks_are_minutes_apart('', '08:25')
