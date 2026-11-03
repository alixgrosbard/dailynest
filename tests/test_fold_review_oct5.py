"""Four holes the second review of the same-fact folds found (2026-10-05).

1. A school-wide row was pinned to one kid when a sibling attends the same
   school ("PS 267: Picture Day" + "Mason: picture day" printed Mason only,
   so Julian lost picture day).
2. A fold lost the clock time and place only the twin had.
3. School initials folded two rows whose sender domains disagree.
4. A twin sentence about another date was hung on the survivor, and a long
   survivor detail left no room for the twin's first new sentence.
"""
import kid_tag
import letter_standard as ls
import row_hygiene as rh

JORDAN = [{'name': 'Julian', 'school': 'East Side Elementary School (PS 267)'},
          {'name': 'Mason', 'school': 'East Side Elementary School (PS 267)'}]
MEG = [{'name': 'Eddie', 'school': 'Fieldston Middle'},
       {'name': 'Louie', 'school': 'ECFS'},
       {'name': 'Charlie', 'school': 'Ethical Culture Fieldston School'}]


def ev(title, date, time='', kid='', desc='', **kw):
    row = {'title': title, 'date': date, 'time': time, 'child': kid,
           'description': desc}
    row.update(kw)
    return row


def _fold(rows, children):
    names = [c['name'] for c in children]
    events, _a, dropped = ls.one_fact_one_row(
        rows, [], names, rh.org_names_from_children(children))
    return events, dropped


class TestSchoolWideDayIsNotPinnedToOneSibling:
    def test_julian_does_not_lose_picture_day(self):
        school = ev('PS 267: Picture Day', '2026-10-05', gmail_id='g-s')
        mason = ev('Mason: picture day', '2026-10-05', kid='Mason',
                   gmail_id='g-m')
        kept, dropped = _fold([school, mason], JORDAN)
        assert not dropped
        assert len(kept) == 2
        school_row = next(r for r in kept if r['title'].startswith('PS 267'))
        assert rh.row_kid(school_row) in ('', 'Family')

    def test_meg_three_kids_at_ecfs_variants(self):
        school = ev('ECFS: Picture Day', '2026-10-05', gmail_id='g-s')
        louie = ev('Louie: picture day', '2026-10-05', kid='Louie', gmail_id='g-l')
        kept, dropped = _fold([school, louie], MEG)
        assert not dropped and len(kept) == 2
        assert rh.row_kid(next(r for r in kept if r['title'].startswith('ECFS'))) == ''

    def test_one_kid_at_the_school_still_folds(self):
        one = [{'name': 'Mason', 'school': 'East Side Elementary School (PS 267)'}]
        school = ev('PS 267: Picture Day', '2026-10-05', gmail_id='g-s')
        mason = ev('Mason: picture day', '2026-10-05', kid='Mason', gmail_id='g-m')
        kept, dropped = _fold([school, mason], one)
        assert len(kept) == 1 and len(dropped) == 1

    def test_an_absorbed_twin_never_pins_a_kid_on_a_school_wide_survivor(self):
        orgs = rh.org_names_from_children(JORDAN)
        survivor = ev('PS 267: Picture Day', '2026-10-05')
        twin = ev('Mason: picture day', '2026-10-05', kid='Mason')
        rh.absorb_twin(survivor, twin, 'event', org_names=orgs)
        assert rh.row_kid(survivor) == ''
        assert 'Mason' not in str(survivor.get('_kid_evidence', ''))
        # Without the roster's facts the old behaviour is unchanged.
        other = ev('PS 267: Picture Day', '2026-10-05')
        rh.absorb_twin(other, twin, 'event')
        assert rh.row_kid(other) == 'Mason'

    def test_the_hygiene_pass_does_not_pin_either(self):
        orgs = rh.org_names_from_children(JORDAN)
        school = ev('PS 267: Picture Day', '2026-10-05', gmail_id='g-s')
        # A same-source twin that DOES fold (identical day and words).
        mason = ev('PS 267: Picture Day', '2026-10-05', kid='Mason', gmail_id='g-s')
        res = rh.apply([], [school, mason], '2026-10-01', ['Julian', 'Mason'],
                       [], orgs)
        assert len(res.events) == 1
        assert rh.row_kid(res.events[0]) in ('', 'Family')


class TestFoldKeepsTimeAndPlace:
    ONE = [{'name': 'Louie', 'school': 'ECFS'}]

    def _rows(self):
        louie = ev('Louie: Homecoming', '2026-10-24', kid='Louie', gmail_id='g-l',
                   desc='Wear school colors.')
        school = ev('ECFS: Homecoming', '2026-10-24', '11:30 AM', '',
                    gmail_id='g-s', location='Fieldston campus')
        return louie, school

    def test_the_survivor_keeps_11_30_and_the_campus(self):
        louie, school = self._rows()
        kept, dropped = _fold([louie, school], self.ONE)
        assert len(kept) == 1 and len(dropped) == 1
        assert rh.row_clock(kept[0]) == '11:30'
        assert kept[0]['location'] == 'Fieldston campus'

    def test_a_filled_value_is_never_overwritten(self):
        a = ev('Louie: Homecoming', '2026-10-24', '11:30 AM', 'Louie',
               location='Lower field')
        b = ev('ECFS: Homecoming', '2026-10-24', '11:30 AM',
               location='Fieldston campus')
        rh.absorb_twin(a, b, 'event')
        assert a['time'] == '11:30 AM' and a['location'] == 'Lower field'

    def test_two_different_clocks_are_left_alone(self):
        a = ev('Homecoming', '2026-10-24', '9:00 AM')
        b = ev('Homecoming', '2026-10-24', '11:30 AM', location='Gym')
        rh.absorb_twin(a, b, 'event')
        assert a['time'] == '9:00 AM' and not a.get('location')

    def test_end_time_and_last_day_come_along(self):
        a = ev('Louie: Book Fair', '2026-10-20', kid='Louie')
        b = ev('ECFS: Book Fair', '2026-10-20', '9:00 AM', end_time='3:00 PM',
               end_date='2026-10-22')
        rh.absorb_twin(a, b, 'event')
        assert a['time'] == '9:00 AM' and a['end_time'] == '3:00 PM'
        assert a['end_date'] == '2026-10-22'

    def test_the_hygiene_pass_fills_too(self):
        a = ev('Homecoming parade', '2026-10-24', gmail_id='g1')
        b = ev('Homecoming parade', '2026-10-24', '11:30 AM', gmail_id='g1',
               location='Fieldston campus')
        res = rh.apply([], [a, b], '2026-10-01', [], [], [])
        assert len(res.events) == 1
        assert rh.row_clock(res.events[0]) == '11:30'
        assert res.events[0]['location'] == 'Fieldston campus'


class TestInitialsNeedTheSameSender:
    KIDS = ['Perrin']

    def _pair(self, dom_a, dom_b):
        a = ev('WGES: Field Day', '2026-10-09', '9:45 AM', 'Perrin',
               source_email_id='e1',
               source_sender=f'Office <office@{dom_a}>' if dom_a else '')
        b = ev('Walnut Grove Elementary: Field Day', '2026-10-09', '', 'Perrin',
               source_email_id='e2',
               source_sender=f'Office <news@{dom_b}>' if dom_b else '')
        return a, b

    def test_different_sender_domains_stay_two(self):
        a, b = self._pair('westgate.k12.us', 'walnutgrove.org')
        assert not rh.are_duplicates(a, b, 'event', self.KIDS, [])

    def test_same_domain_still_folds(self):
        a, b = self._pair('walnutgrove.org', 'walnutgrove.org')
        assert rh.are_duplicates(a, b, 'event', self.KIDS, [])

    def test_a_missing_domain_keeps_the_old_rule(self):
        a, b = self._pair('', 'walnutgrove.org')
        assert rh.are_duplicates(a, b, 'event', self.KIDS, [])

    def test_a_registered_school_vouches_whatever_the_domains(self):
        orgs = rh.org_names_from_children(
            [{'name': 'Perrin', 'school': 'Walnut Grove Elementary'}])
        a, b = self._pair('westgate.k12.us', 'walnutgrove.org')
        assert rh.are_duplicates(a, b, 'event', self.KIDS, orgs)


class TestMergeDetail:
    def test_a_sentence_about_another_date_is_not_appended(self):
        a = ev('Picture Day', '2026-10-05', desc='Wear blue.')
        b = ev('Picture Day', '2026-10-05',
               desc='Retake day is Oct 19. Bring the order form.')
        text = rh.merge_detail(a, b, 'event')
        assert 'Oct 19' not in text and 'Bring the order form' in text

    def test_a_sentence_with_the_survivors_own_date_is_kept(self):
        a = ev('Picture Day', '2026-10-05', desc='Wear blue.')
        b = ev('Picture Day', '2026-10-05', desc='Forms are due Oct 5 at drop-off.')
        # The echo is stripped only when it says nothing else; this says more.
        assert 'Forms are due' in rh.merge_detail(a, b, 'event')

    def test_a_span_day_inside_the_survivors_dates_is_kept(self):
        a = ev('Book Fair', '2026-10-20', desc='Cash only.', end_date='2026-10-22')
        b = ev('Book Fair', '2026-10-20', desc='Open late on Oct 21.')
        assert 'Oct 21' in rh.merge_detail(a, b, 'event')

    def test_only_other_date_twin_leaves_the_detail_alone(self):
        a = ev('Picture Day', '2026-10-05', desc='Wear blue.')
        b = ev('Picture Day', '2026-10-05', desc='Retake day is 10/19.')
        assert rh.merge_detail(a, b, 'event') == 'Wear blue.'

    def test_the_first_new_sentence_fits_a_long_detail(self):
        old = ('Dress comfortably. ' * 20).strip()           # 379 chars
        assert 360 < len(old) < 400
        a = ev('Picture Day', '2026-10-05', desc=old)
        b = ev('Picture Day', '2026-10-05',
               desc='Light blue background for every class photo today.')
        text = rh.merge_detail(a, b, 'event')
        assert text.endswith('Light blue background for every class photo today.')
        assert len(text) <= rh.DETAIL_FIRST_CAP

    def test_later_sentences_still_stop_at_the_soft_cap(self):
        a = ev('x', '2026-10-05', desc='Short.')
        b = ev('x', '2026-10-05',
               desc=''.join('Extra fact number %d is here. ' % i for i in range(30)))
        text = rh.merge_detail(a, b, 'event')
        assert len(text) <= rh.DETAIL_FIRST_CAP and 'Extra fact number 0' in text
        assert 'Extra fact number 29' not in text


def test_a_fraction_is_not_another_date():
    # "1/2 day" is an amount, not January 2 (final PM review 2026-10-05).
    assert [m.groups() for m in rh._SLASH_RE.finditer(
        'Half day: 1/2 day dismissal at noon. 3/4 hour pickup.')] == []
    assert [m.groups() for m in rh._SLASH_RE.finditer('Moved to 10/21.')] == [('10', '21')]
