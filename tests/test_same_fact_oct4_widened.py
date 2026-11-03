"""One fact, one row, widened (Alix, 2026-10-04, 14-family audit of the Oct
3-4 letters: 22 same-kind repeats and event-with-to-do restatements in 12 of
14 letters).

Every positive case is a pair that shipped; every negative case is the
nearest thing that must stay two rows. The judge tests use a fake client:
only a "same" or "prep" backed by a quote the code finds ever acts.
"""
import copy
import json

import pytest

import carry_forward as cf
import event_context as ec
import letter_standard as ls
import oneshot_digest as od
import row_hygiene as rh
import same_fact_judge as sfj
from tests import test_carry_forward as tcf
from tests import test_letter_extra_work as tle
from tests.test_same_fact_oct4 import FakeJudge, ac, ev, _parsed, _verdicts


def orgs(children):
    return rh.org_names_from_children(children)


@pytest.fixture(autouse=True)
def _fresh_cache(monkeypatch):
    sfj._CACHE.clear()
    monkeypatch.delenv('TODO_LAYOUT_V2', raising=False)
    monkeypatch.delenv('TODO_CAP', raising=False)


def render_fold(rows, kids, org, kind='event'):
    events, actions = (rows, []) if kind == 'event' else ([], rows)
    events, actions, dropped = ls.one_fact_one_row(events, actions, kids, org)
    return (events if kind == 'event' else actions), dropped


# --- 2. the stripper fallback ---------------------------------------------

VLASTO = [{'name': 'Eddie', 'school': 'Fieldston Middle'},
          {'name': 'Louie', 'school': 'ECFS'},
          {'name': 'Charlie', 'school': 'Ethical Culture Fieldston School'}]
VLASTO_KIDS = ['Eddie', 'Louie', 'Charlie']


class TestStripperFallback:
    def test_vlasto_photo_day_carried_and_rewritten(self):
        a = ev('Ethical Culture Photo Day', '2026-10-27', '', '',
               _carried=True, _carried_id='x1')
        b = ev('ECFS: Ethical Culture Photo Day', '2026-10-27')
        assert rh.are_duplicates(a, b, 'event', VLASTO_KIDS, orgs(VLASTO))

    def test_casey_hyman_fine(self):
        casey = [{'name': 'Casey', 'school': 'Hyman Fine Elementary'}]
        a = ev('Hyman Fine: Picture Day', '2026-10-07', '', 'Casey')
        b = ev('Hyman Fine Elementary: Picture Day', '2026-10-07', '', 'Casey')
        assert rh.are_duplicates(a, b, 'event', ['Casey'], orgs(casey))

    def test_fourth_u_in_one_email(self):
        ari = [{'name': 'Ari', 'school': 'Fourth Universalist'}]
        a = ev('RE@Fourth U: K–5 class', '2026-10-04', gmail_id='s1')
        b = ev('Fourth Universalist: K–5 RE class', '2026-10-04', gmail_id='s1')
        assert rh.are_duplicates(a, b, 'event', ['Ari'], orgs(ari))

    def test_fourth_u_alias_needs_the_same_email(self):
        ari = [{'name': 'Ari', 'school': 'Fourth Universalist'}]
        a = ev('RE@Fourth U: K–5 class', '2026-10-04', gmail_id='s1')
        b = ev('Fourth Universalist: K–5 RE class', '2026-10-04', gmail_id='s2')
        assert not rh.are_duplicates(a, b, 'event', ['Ari'], orgs(ari))

    def test_dr_lane_intake_forms(self):
        a = ac('Complete Dr. Tova Lane intake forms before the appointment',
               '2026-10-18', gmail_id='s2')
        b = ac('Complete Dr. Lane patient intake forms', '2026-10-18',
               gmail_id='s2')
        assert rh.are_duplicates(a, b, 'action', ['Ari'], [])

    def test_two_different_intake_forms_stay_two(self):
        a = ac('Complete Mason medical intake form', '2026-10-08', 'Mason', gmail_id='s')
        b = ac('Complete Mason permission intake form', '2026-10-08', 'Mason', gmail_id='s')
        assert not rh.are_duplicates(a, b, 'action', ['Mason'], [])

    def test_two_organisations_sharing_a_first_word_stay_two(self):
        a = ev('Greenwich Pediatric Dental: Oliver', '2026-10-16', '9:30 AM',
               'Oliver', gmail_id='g')
        b = ev("Greenwich Orthodontics: Oliver's appointment", '2026-10-16',
               '9:30 AM', 'Oliver', gmail_id='g')
        assert not rh.are_duplicates(a, b, 'event', ['Oliver'], [])

    def test_a_different_number_stays_two(self):
        a = ev('Ethical Culture Photo Day 1', '2026-10-27')
        b = ev('ECFS: Ethical Culture Photo Day 2', '2026-10-27')
        assert not rh.are_duplicates(a, b, 'event', VLASTO_KIDS, orgs(VLASTO))

    def test_a_swapped_fact_noun_stays_two(self):
        a = ac('Bring Mason soccer cleats today', '2026-10-27', 'Mason')
        b = ac('Bring Mason soccer shirt today', '2026-10-27', 'Mason')
        assert not rh.are_duplicates(a, b, 'action', ['Mason'], [])


# --- 3. spans --------------------------------------------------------------

ELLIE = [{'name': 'Ellie', 'school': 'Walnut Acres Elementary'}]


def _published(title, day, end='', kid='', place='', **kw):
    return ev(title, day, '', kid, 'Published school calendar',
              end_date=end, location=place, _school_calendar=True,
              source='school_calendar', **kw)


class TestSpans:
    @pytest.mark.parametrize('published', [True, False])
    def test_walnut_acres_fall_break_day_inside_the_span(self, published):
        if published:
            span = _published('Fall Break - No School', '2026-10-05', '2026-10-12',
                              'Ellie', 'Walnut Acres Elementary')
        else:
            span = ev('Fall Break - No School', '2026-10-05', '', 'Ellie',
                      end_date='2026-10-12', gmail_id='e1')
        day = ev('Walnut Acres: Fall Break - No School', '2026-10-05', '',
                 'Ellie', gmail_id='e2')
        kept, dropped = render_fold([span, day], ['Ellie'], orgs(ELLIE))
        assert kept == [span] and dropped == [(day, span)]

    def test_heritage_identical_days_become_one_span_row(self):
        kids = [{'name': 'Ava', 'school': 'Heritage'}]
        a = ev('Heritage: Fall Break (no school)', '2026-10-12', '', '', 'Heritage Prep Fall Break.')
        b = ev('Heritage: Fall Break (no school)', '2026-10-13', '', '', 'Heritage Prep Fall Break.')
        kept, dropped = render_fold([a, b], ['Ava'], orgs(kids))
        assert len(kept) == 1 and dropped == [(b, kept[0])]
        assert kept[0]['date'] == '2026-10-12' and kept[0]['end_date'] == '2026-10-13'
        assert 'end_date' not in a or not a.get('end_date')      # the stored row is untouched

    def test_a_break_written_one_row_per_school_day_bridges_the_weekend(self):
        rows = [ev('Old Orchard: Fall Break (no school)', d, '', 'Ingram')
                for d in ('2026-10-02', '2026-10-05', '2026-10-06')]
        kept, dropped = render_fold(rows, ['Ingram'], [])
        assert len(kept) == 1 and kept[0]['end_date'] == '2026-10-06'

    def test_a_gap_in_the_days_stays_two_rows(self):
        rows = [ev('Heritage: Fall Break (no school)', d) for d in
                ('2026-10-12', '2026-10-14')]
        kept, _ = render_fold(rows, [], [])
        assert len(kept) == 2

    def test_a_later_day_with_its_own_hours_keeps_its_row(self):
        a = ev('Eisenhower: no school — conferences', '2026-10-13', '', '',
               'No school; conferences Tue 11:30am-7:30pm.')
        b = ev('Eisenhower: no school — conferences', '2026-10-14', '', '',
               'No school; conferences Wed 8:00am-4:00pm.')
        kept, _ = render_fold([a, b], [], [])
        assert len(kept) == 2

    def test_eisenhower_conference_day_beside_the_span(self):
        dan = [{'name': 'Dan', 'school': 'Eisenhower Elementary'}]
        span = _published('Conferences, no school E-5', '2026-10-13', '2026-10-14',
                          place='Eisenhower Elementary')
        day = ev('Eisenhower: conferences — no school', '2026-10-14',
                 gmail_id='r')
        kept, dropped = render_fold([span, day], ['Dan'], orgs(dan))
        assert kept == [span]

    @pytest.mark.parametrize('published', [True, False])
    def test_conference_day_with_the_spans_own_clock(self, published):
        extra = ({'_school_calendar': True, 'source': 'school_calendar'}
                 if published else {'gmail_id': 'q'})
        span = ev('Caregiver/Teacher Conferences early dismissal 12:50 for K-5',
                  '2026-11-02', '12:50 PM', 'Ellie', end_date='2026-11-13',
                  location='Walnut Acres Elementary', **extra)
        day = ev('Walnut Acres: Caregiver/Teacher Conferences', '2026-11-02',
                 '12:50 PM', 'Ellie', 'Early dismissal at 12:50.', gmail_id='r')
        kept, dropped = render_fold([span, day], ['Ellie'], orgs(ELLIE))
        assert kept == [span]

    def test_a_day_with_another_clock_stays(self):
        span = _published('Conferences, no school E-5', '2026-10-13', '2026-10-14',
                          place='Walnut Acres Elementary')
        day = ev('Walnut Acres: Conferences', '2026-10-14', '3:30 PM', 'Ellie',
                 gmail_id='r')
        kept, _ = render_fold([span, day], ['Ellie'], orgs(ELLIE))
        assert len(kept) == 2

    def test_two_calendar_rows_for_one_break_are_one_fact(self):
        dan = [{'name': 'Dan', 'school': 'Eisenhower Elementary'}]
        a = _published('Conferences, no school E-5', '2026-10-13', '2026-10-14',
                       place='Eisenhower Elementary', school_calendar_key='a')
        b = _published('Conferences - school closed', '2026-10-13', '2026-10-14',
                       place='Eisenhower Elementary', school_calendar_key='b')
        kept, dropped = render_fold([a, b], ['Dan'], orgs(dan))
        assert kept == [a] and dropped == [(b, a)]

    def test_mea_break_two_calendar_sources(self):
        dan = [{'name': 'Dan', 'school': 'Eisenhower Elementary'}]
        a = _published('MEA, no school', '2026-10-15', '2026-10-16',
                       place='Eisenhower Elementary', school_calendar_key='a')
        b = _published('MEA - school closed', '2026-10-15', '2026-10-16',
                       place='Eisenhower Elementary', school_calendar_key='b')
        kept, _ = render_fold([a, b], ['Dan'], orgs(dan))
        assert kept == [a]

    def test_two_calendars_for_two_schools_stay_two(self):
        a = _published('MEA, no school', '2026-10-15', '2026-10-16',
                       place='Eisenhower Elementary', school_calendar_key='a')
        b = _published('MEA - school closed', '2026-10-15', '2026-10-16',
                       place='Lincoln Middle', school_calendar_key='b')
        kept, _ = render_fold([a, b], [], [])
        assert len(kept) == 2

    def test_a_closure_and_a_half_day_calendar_stay_two(self):
        dan = [{'name': 'Dan', 'school': 'Eisenhower Elementary'}]
        a = _published('Conferences, no school', '2026-10-13', '2026-10-14',
                       place='Eisenhower Elementary')
        b = _published('Conferences - half day', '2026-10-13', '2026-10-14',
                       place='Eisenhower Elementary')
        kept, _ = render_fold([a, b], ['Dan'], orgs(dan))
        assert len(kept) == 2


# --- 4. the carried row and its rewrite ------------------------------------

def _carried(title, day, **kw):
    row = ev(title, day, '', '', gmail_id='src-1', _carried=True,
             _from_store=True, _carried_id='stored-x')
    row.update(kw)
    return row


class TestCarriedRewrite:
    def _letter(self):
        x = _carried('RE@Fourth U: K–5 class', '2026-10-04')
        w = ev('Fourth Universalist: K–5 RE class', '2026-10-04', '', '',
               'Sunday RE for K–5 in the fellowship hall.', gmail_id='src-1',
               location='Fellowship hall')
        return x, w

    def test_the_writers_row_folds_into_the_stored_one(self):
        x, w = self._letter()
        parsed = _parsed([x, w])
        od.finalize_one_brain_letter(parsed, [{'name': 'Ari'}], today_iso='2026-10-03')
        assert parsed['events'] == [x]
        assert x['_carried_id'] == 'stored-x'
        assert x['location'] == 'Fellowship hall'
        assert 'fellowship hall' in x['description'].lower()
        assert x['title'] == 'Fourth Universalist: K–5 RE class'

    def test_the_old_stored_row_is_remembered_for_the_sweep(self):
        x, w = self._letter()
        parsed = _parsed([x, w])
        od.finalize_one_brain_letter(parsed, [{'name': 'Ari'}], today_iso='2026-10-03')
        (note,) = parsed['_folded_store_twins']
        assert (note['kind'], note['id'], note['title']) == (
            'event', 'stored-x', 'RE@Fourth U: K–5 class')
        assert note['require_persisted'] is True

    def test_vlasto_photo_day(self):
        x = _carried('Ethical Culture Photo Day', '2026-10-27')
        w = ev('ECFS: Ethical Culture Photo Day', '2026-10-27', '', '',
               'Class photos in the gym.', gmail_id='src-1')
        parsed = _parsed([x, w])
        od.finalize_one_brain_letter(parsed, VLASTO, today_iso='2026-10-26')
        assert len(parsed['events']) == 1 and parsed['events'][0]['_carried_id'] == 'stored-x'

    def test_another_email_is_not_the_same_row(self):
        x, w = self._letter()
        w['gmail_id'] = 'src-2'
        assert rh.carried_rewrite_pairs([x, w], 'event', ['Ari'], []) == []

    def test_one_email_can_mint_two_different_rows_the_same_day(self):
        x = _carried('Return the permission slip', '2026-10-04', child='Ari')
        x['_carried_id'] = 'a'
        w = ev('Pay the trip fee', '2026-10-04', '', 'Ari', gmail_id='src-1')
        assert rh.carried_rewrite_pairs([x, w], 'event', ['Ari'], []) == []

    def test_ambiguity_pairs_nothing(self):
        x, w = self._letter()
        w2 = dict(w, title='Fourth Universalist: K–5 RE class (second)')
        assert rh.carried_rewrite_pairs([x, w, w2], 'event', ['Ari'], []) == []

    def test_a_different_day_is_not_the_same_row(self):
        x, w = self._letter()
        w['date'] = '2026-10-11'
        assert rh.carried_rewrite_pairs([x, w], 'event', ['Ari'], []) == []


# --- 5. the store stops carrying twins --------------------------------------

@pytest.fixture(autouse=True)
def _store_hide_on(monkeypatch):
    """These tests pin the stored-hide itself, which is behind
    FOLD_HIDES_STORED_TWINS (default OFF; tests/test_fold_reliability.py
    pins the default)."""
    monkeypatch.setenv('FOLD_HIDES_STORED_TWINS', '1')


class _Db:
    def __init__(self):
        self.hidden = []

    def mark_event_hidden(self, user_id, row_id, reason):
        self.hidden.append(('event', row_id, reason))

    def mark_action_hidden(self, user_id, row_id, reason):
        self.hidden.append(('action', row_id, reason))


class TestStoreSweep:
    def _becky(self):
        a = ev('Greenwich Pediatric Dental: Oliver', '2026-10-16', '9:30 AM',
               'Oliver', 'Please call with questions.', gmail_id='g-d',
               _carried=True, _carried_id='dental-a')
        b = ev("Greenwich Pediatric Dental: Oliver's appointment", '2026-10-16',
               '9:30 AM', 'Oliver', 'Call the office with questions.',
               location='4 Dearfield Drive', gmail_id='g-d', _carried=True,
               _carried_id='dental-b')
        return a, b

    def test_the_folded_stored_row_is_hidden(self):
        a, b = self._becky()
        parsed = _parsed([a, b])
        od.finalize_one_brain_letter(parsed, [{'name': 'Oliver'}], today_iso='2026-10-05')
        assert len(parsed['events']) == 1
        survivor = parsed['events'][0]
        survivor['event_id'] = survivor['_carried_id']      # what persist gives it
        db = _Db()
        od._hide_folded_store_twins(db, 'u1', parsed)
        gone = {'dental-a', 'dental-b'} - {survivor['_carried_id']}
        assert db.hidden == [('event', gone.pop(), 'duplicate_fold')]

    def test_an_id_a_printing_row_still_carries_is_never_hidden(self):
        a, b = self._becky()
        parsed = _parsed([a, b])
        od.finalize_one_brain_letter(parsed, [{'name': 'Oliver'}], today_iso='2026-10-05')
        survivor = parsed['events'][0]
        survivor['event_id'] = 'dental-a' if survivor['_carried_id'] == 'dental-b' else 'dental-b'
        # persist mapped the survivor onto the OTHER stored row's id:
        db = _Db()
        od._hide_folded_store_twins(db, 'u1', parsed)
        assert survivor['event_id'] not in [h[1] for h in db.hidden]

    def test_persist_runs_the_sweep(self):
        a, b = self._becky()
        parsed = _parsed([a, b])
        od.finalize_one_brain_letter(parsed, [{'name': 'Oliver'}], today_iso='2026-10-05')
        parsed['events'][0]['event_id'] = parsed['events'][0]['_carried_id']
        db = _Db()
        od._persist_one_brain_hidden(db, 'u1', parsed)
        assert len(db.hidden) == 1 and db.hidden[0][2] == 'duplicate_fold'

    def test_tomorrows_carry_forward_never_offers_the_hidden_twin(self):
        events = [tcf._ev('dental-a', 'Greenwich Pediatric Dental: Oliver',
                          '2026-10-16 09:30', child_name='Oliver'),
                  tcf._ev('dental-b', "Greenwich Pediatric Dental: Oliver's appointment",
                          '2026-10-16 09:30', child_name='Oliver')]
        db = tcf.FakeDb(events=events, history=[
            {'sent_at': '2026-10-05T11:00:00',
             'digest_content': tcf._letter_html(['dental-a', 'dental-b'])}])
        # the sweep hides the folded one, exactly as the database does
        db.events['dental-a']['hidden_at'] = '2026-10-05 11:00:00'
        db.events['dental-a']['hidden_reason'] = 'duplicate_fold'
        out = cf.carry_forward(db, 'u1', {'events': [], 'action_items': []},
                               '2026-10-06', children=[{'name': 'Oliver'}])
        assert [e['_carried_id'] for e in out['events']] == ['dental-b']


# --- 1. the judge, widened --------------------------------------------------

class TestWiderCandidates:
    def _c(self, a, b, roster, kinds=('event', 'event')):
        return sfj.candidates([(kinds[0], a), (kinds[1], b)], roster)

    def test_psat_drift_of_fifteen_minutes_needs_the_judge(self):
        kids = [{'name': 'Taylor'}]
        a = ev('GCDS: PSAT', '2026-10-07', '8:30 AM', 'Taylor', gmail_id='x')
        b = ev('GCDS: PSAT (Grades 10-11)', '2026-10-07', '8:45 AM', 'Taylor', gmail_id='y')
        assert len(self._c(a, b, kids)) == 1

    def _tee(self, moved=True):
        a = ev('Fenway Golf Club: 1:30 PM tee time', '2026-10-10', '1:30 PM', 'Ari',
               'Tee time at the Fenway Golf Club.')
        b = ev('Fenway Golf Club: 2:20 PM tee time', '2026-10-10', '2:20 PM', 'Ari',
               'Tee time at the Fenway Golf Club, moved from 1:30 PM.' if moved
               else 'Tee time at the Fenway Golf Club.')
        return a, b

    def test_fenway_tee_time_rebooked(self):
        a, b = self._tee()
        assert not rh.are_duplicates(a, b, 'event', ['Ari'], [])
        assert len(self._c(a, b, [{'name': 'Ari'}])) == 1
        client = FakeJudge(_verdicts(('same', 'moved from 1:30 PM')))
        parsed = _parsed([a, b])
        assert sfj.apply(parsed, [{'name': 'Ari'}], client=client, model='m') == 1
        assert sum(1 for r in (a, b) if r.get('_check_hidden')) == 1

    def test_two_clocks_without_change_wording_never_fold(self):
        # The judge may say same with a real quote; two clocks are still two
        # sessions unless the evidence says one replaced the other.
        a, b = self._tee(moved=False)
        parsed = _parsed([a, b])
        n = sfj.apply(parsed, [{'name': 'Ari'}], client=FakeJudge(
            _verdicts(('same', 'Tee time at the Fenway Golf Club'))), model='m')
        assert n == 0 and not a.get('_check_hidden') and not b.get('_check_hidden')

    def test_a_backup_plan_is_not_a_change(self):
        a, b = self._tee()
        b['description'] = 'In case of rain, 2:20 PM instead of 1:30 PM.'
        parsed = _parsed([a, b])
        n = sfj.apply(parsed, [{'name': 'Ari'}], client=FakeJudge(
            _verdicts(('same', 'In case of rain'))), model='m')
        assert n == 0

    def test_two_dribbl_sessions_never_fold_on_a_title_only_quote(self):
        kids = [{'name': 'Julian'}]
        a = ev('Dribbl: class', '2026-10-10', '10:30 AM', 'Julian', 'Weekly class.', gmail_id='g')
        b = ev('Dribbl: lesson', '2026-10-10', '11:30 AM', 'Julian', 'Weekly lesson.', gmail_id='g')
        parsed = _parsed([a, b])
        assert sfj.apply(parsed, kids, client=FakeJudge(
            _verdicts(('same', 'Dribbl'))), model='m') == 0
        # even with the one word on a detail line, two clocks stay two
        sfj._CACHE.clear()
        a['description'] = 'Dribbl weekly class.'
        b['description'] = 'Dribbl weekly lesson.'
        assert sfj.apply(_parsed([a, b]), kids, client=FakeJudge(
            _verdicts(('same', 'Dribbl weekly'))), model='m') == 0

    def test_a_title_alone_is_not_a_quote(self):
        a = ev('Lasting Impact Psychology: appointment', '2026-10-05', '6:00 PM',
               'Ari', gmail_id='x')
        b = ev('Appointment with Dr. Eugenia Steingold', '2026-10-05', '6:00 PM',
               'Ari', gmail_id='y')
        n = sfj.apply(_parsed([a, b]), [{'name': 'Ari'}], client=FakeJudge(
            _verdicts(('same', 'Appointment with Dr. Eugenia Steingold'))), model='m')
        assert n == 0

    def test_fenway_unsure_keeps_both(self):
        a, b = self._tee()
        parsed = _parsed([a, b])
        assert sfj.apply(parsed, [{'name': 'Ari'}], client=FakeJudge(
            _verdicts(('unsure', ''))), model='m') == 0
        assert not a.get('_check_hidden') and not b.get('_check_hidden')

    def test_no_shared_word_is_still_a_candidate(self):
        a = ev('Lasting Impact Psychology: appointment', '2026-10-05', '6:00 PM',
               'Ari', 'Counselling visit confirmed.', gmail_id='x')
        b = ev('Appointment with Dr. Eugenia Steingold', '2026-10-05', '6:00 PM',
               'Ari', 'Appointment with Dr. Eugenia Steingold at Lasting Impact.',
               gmail_id='y')
        assert not rh.are_duplicates(a, b, 'event', ['Ari'], [])
        parsed = _parsed([a, b])
        client = FakeJudge(_verdicts(('same', 'Dr. Eugenia Steingold at Lasting Impact')))
        assert sfj.apply(parsed, [{'name': 'Ari'}], client=client, model='m') == 1

    def test_dribbl_out_of_town_two_clocks_the_judge_says_different(self):
        kids = [{'name': 'Julian'}, {'name': 'Mason'}]
        a = ev('Dribbl: out of town', '2026-10-10', '10:30 AM', 'Julian', gmail_id='g')
        b = ev('Dribbl: out of town', '2026-10-10', '11:30 AM', '', gmail_id='g')
        assert len(self._c(a, b, kids)) == 1
        parsed = _parsed([a, b])
        assert sfj.apply(parsed, kids, client=FakeJudge(
            _verdicts(('different', ''))), model='m') == 0
        assert not a.get('_check_hidden') and not b.get('_check_hidden')

    def test_sessions_more_than_ninety_minutes_apart_are_never_candidates(self):
        a = ev('Dribbl: class', '2026-10-10', '10:30 AM', 'Julian', gmail_id='g')
        b = ev('Dribbl: class', '2026-10-10', '1:30 PM', 'Julian', gmail_id='g')
        assert self._c(a, b, [{'name': 'Julian'}]) == []

    def test_ninety_minutes_exactly_is_a_candidate(self):
        a = ev('Dribbl: class', '2026-10-10', '10:30 AM', 'Julian', gmail_id='g')
        b = ev('Dribbl: lesson', '2026-10-10', '12:00 PM', 'Julian', gmail_id='g')
        assert len(self._c(a, b, [{'name': 'Julian'}])) == 1

    def test_medical_form_and_permission_form(self):
        a = ac('Return medical form', '2026-10-08', 'Mason', 'Return the medical form.', gmail_id='x')
        b = ac('Return permission form', '2026-10-08', 'Mason', 'Return the permission form.', gmail_id='x')
        assert not rh.are_duplicates(a, b, 'action', ['Mason'], [])
        kids = [{'name': 'Mason'}]
        assert len(self._c(a, b, kids, ('action', 'action'))) == 1
        for verdict in ('different', 'unsure'):
            sfj._CACHE.clear()
            parsed = _parsed(actions=[dict(a), dict(b)])
            assert sfj.apply(parsed, kids, client=FakeJudge(
                _verdicts((verdict, ''))), model='m') == 0
        # same, with a quote the code finds in the evidence, is the only way
        sfj._CACHE.clear()
        parsed = _parsed(actions=[dict(a), dict(b)])
        assert sfj.apply(parsed, kids, client=FakeJudge(
            _verdicts(('same', 'Return the medical form'))), model='m') == 1
        sfj._CACHE.clear()
        parsed = _parsed(actions=[dict(a), dict(b)])
        assert sfj.apply(parsed, kids, client=FakeJudge(
            _verdicts(('same', 'nothing like this anywhere'))), model='m') == 0

    def test_two_todos_are_a_pair(self):
        a = ac('Call Dr. Lane about forms', '2026-10-18', 'Ari', gmail_id='x')
        b = ac('Phone the pediatrician office', '2026-10-18', 'Ari', gmail_id='x')
        assert len(self._c(a, b, [{'name': 'Ari'}], ('action', 'action'))) == 1

    def test_an_event_with_a_todo_is_a_cross_pair(self):
        e = ev('Photo day', '2026-10-27', '', 'Ari')
        t = ac('Dress for photo day', '2026-10-27', 'Ari')
        (pair,) = sfj.candidates([('event', e), ('action', t)], [{'name': 'Ari'}])
        assert pair == ('cross', e, t)
        (pair,) = sfj.candidates([('action', t), ('event', e)], [{'name': 'Ari'}])
        assert pair == ('cross', e, t)

    def test_an_undated_todo_beside_a_dated_event(self):
        e = ev('Photo day', '2026-10-27', '', 'Ari')
        t = ac('Pack the white jersey', '', 'Ari')
        assert len(sfj.candidates([('event', e), ('action', t)], [{'name': 'Ari'}])) == 1

    def test_a_day_inside_a_span_is_a_candidate_a_day_outside_is_not(self):
        span = ev('Conferences: week', '2026-11-02', '', 'Ari', end_date='2026-11-13')
        inside = ac('Sign up for a conference slot', '2026-11-05', 'Ari')
        outside = ac('Sign up for a conference slot', '2026-11-20', 'Ari')
        assert len(sfj.candidates([('event', span), ('action', inside)], [{'name': 'Ari'}])) == 1
        assert sfj.candidates([('event', span), ('action', outside)], [{'name': 'Ari'}]) == []

    def test_two_named_kids_are_never_a_pair(self):
        e = ev('Photo day', '2026-10-27', '', 'Mason')
        t = ac('Dress for photo day', '2026-10-27', 'Julian')
        assert sfj.candidates([('event', e), ('action', t)],
                              [{'name': 'Mason'}, {'name': 'Julian'}]) == []

    def test_the_closest_days_win_the_cap(self):
        near = [ev(f'Orthodontist {w}', '2026-10-20', '', 'Ari', gmail_id='g')
                for w in ('consult', 'x-rays', 'parking', 'retainer')]
        spans = [ev(f'Camp week {w}', '2026-10-01', '', 'Ari', end_date='2026-10-30',
                    gmail_id='h') for w in range(45)]
        rows = [('event', r) for r in spans + near]
        got = sfj.candidates(rows, [{'name': 'Ari'}], cap=10)
        assert len(got) == 10
        # span-contains pairs are distance 0 too; the six near-day pairs
        # sharing the word "orthodontist" outrank pairs sharing nothing
        titles = {(p[1]['title'], p[2]['title']) for p in got}
        assert any('Orthodontist' in a and 'Orthodontist' in b for a, b in titles)


class TestPrep:
    """`prep` only ever turns a PURE prep (bring, wear, pack, dress) into a
    gray line. A payment, hand-in or RSVP keeps its Done button and date."""

    def _pair(self, task='Dress for photo day', **todo):
        e = ev('Fieldston: Photo Day', '2026-10-27', '', 'Louie',
               'Photo Day for the lower school.', gmail_id='g', event_id='e1')
        t = ac(task, '2026-10-27', 'Louie', 'Wear the school colors.', gmail_id='g')
        t.update(todo)
        return e, t

    def _judge(self, e, t, verdict, quote='Photo Day for the lower school'):
        parsed = _parsed([e], [t])
        client = FakeJudge(_verdicts((verdict, quote)))
        n = sfj.apply(parsed, [{'name': 'Louie'}], client=client, model='m')
        return parsed, client, n

    def test_prep_marks_the_todo_as_the_events_gray_line(self):
        e, t = self._pair()
        parsed, client, n = self._judge(e, t, 'prep')
        assert n == 0 and t['_judged_prep'] is True
        assert t['related_event_title'] == 'Fieldston: Photo Day'
        assert t['related_event_date'] == '2026-10-27'
        assert not t.get('_check_hidden') and not e.get('_check_hidden')
        assert 'prep' in client.prompts[0].lower()
        assert 'BEFORE the event' in client.prompts[0]

    def test_pack_the_white_jersey_due_the_event_day_becomes_gray(self):
        e = ev('Soccer: game', '2026-10-27', '4:00 PM', 'Louie',
               'Home game on the main field.', gmail_id='g')
        t = ac('Pack the white jersey', '2026-10-27', 'Louie',
               'The white jersey is needed.', gmail_id='g')
        parsed = _parsed([e], [t])
        sfj.apply(parsed, [{'name': 'Louie'}], client=FakeJudge(
            _verdicts(('prep', 'Home game on the main field'))), model='m')
        assert t['_judged_prep'] is True

    @pytest.mark.parametrize('task', [
        'Pay the $50 zoo trip fee', 'RSVP for photo day',
        'Sign the permission slip', 'Submit the field trip form',
        'Reply to the teacher', 'Register for the trip'])
    def test_a_real_ask_is_never_a_gray_line(self, task):
        e = ev('Zoo field trip', '2026-10-15', '', 'Louie',
               'Class trip to the zoo.', gmail_id='g')
        t = ac(task, '2026-10-15', 'Louie', 'Due the trip day.', gmail_id='g')
        parsed = _parsed([e], [t])
        sfj.apply(parsed, [{'name': 'Louie'}], client=FakeJudge(
            _verdicts(('prep', 'Class trip to the zoo'))), model='m')
        assert not t.get('_judged_prep')

    @pytest.mark.parametrize('task', [
        'Turn in the trip money', 'Send in the signed envelope',
        'Upload the vaccine record', 'Drop off the costume',
        'Hand in the library book'])
    def test_dated_hand_ins_are_never_a_gray_line(self, task):
        e = ev('Zoo field trip', '2026-10-15', '', 'Louie',
               'Class trip to the zoo.', gmail_id='g')
        t = ac(task, '2026-10-15', 'Louie', 'Due the trip day.', gmail_id='g')
        parsed = _parsed([e], [t])
        sfj.apply(parsed, [{'name': 'Louie'}], client=FakeJudge(
            _verdicts(('prep', 'Class trip to the zoo'))), model='m')
        assert not t.get('_judged_prep')

    def test_an_undated_send_in_can_still_be_prep(self):
        e = ev('Snack day', '2026-10-15', '', 'Louie', 'Class snack day.', gmail_id='g')
        t = ac('Send in a snack', '', 'Louie', 'A snack for the class.', gmail_id='g')
        parsed = _parsed([e], [t])
        sfj.apply(parsed, [{'name': 'Louie'}], client=FakeJudge(
            _verdicts(('prep', 'Class snack day'))), model='m')
        assert t['_judged_prep'] is True

    def test_the_zoo_fee_stays_a_todo_row_with_its_date_at_render(self, monkeypatch):
        e = {'title': 'Zoo field trip', 'date': '2026-09-29', 'time': '9:00 AM'}
        t = {'task': 'Pay the $50 zoo trip fee', 'deadline': '2026-09-29',
             '_judged_prep': True, 'related_event_title': 'Zoo field trip',
             'related_event_date': '2026-09-29'}
        sender, parsed = tle._v2_letter([t], monkeypatch, events=(e,))
        sections = dict(sender._one_brain_chronological_sections(parsed))
        assert [i['task'] for _k, i in sections['To do']] == ['Pay the $50 zoo trip fee']
        assert sections['To do'][0][1]['deadline'] == '2026-09-29'
        zoo = [i for h, rows in sections.items() for _k, i in rows
               if i.get('title') == 'Zoo field trip'][0]
        assert not zoo.get('_context_line')

    def test_prep_nests_even_with_blank_kids_and_stays_off_the_todo_list(self, monkeypatch):
        e = {'title': 'Photo Day', 'date': '2026-09-29', 'time': '9:00 AM'}
        t = {'task': 'Dress for photo day', 'deadline': '2026-09-29',
             '_judged_prep': True, 'related_event_title': 'Photo Day',
             'related_event_date': '2026-09-29'}
        sender, parsed = tle._v2_letter([t], monkeypatch, events=(e,))
        sections = sender._one_brain_chronological_sections(parsed)
        assert 'To do' not in dict(sections)
        photo = [i for _h, rows in sections for _k, i in rows
                 if i.get('title') == 'Photo Day'][0]
        assert photo['_context_line'] == 'Dress for photo day'

    def test_without_the_judges_word_an_rsvp_is_its_own_row(self, monkeypatch):
        e = {'title': 'Photo Day', 'date': '2026-09-29', 'time': '9:00 AM'}
        t = {'task': 'RSVP for photo day', 'deadline': '2026-09-29',
             'related_event_title': 'Photo Day', 'related_event_date': '2026-09-29'}
        sender, parsed = tle._v2_letter([t], monkeypatch, events=(e,))
        sections = dict(sender._one_brain_chronological_sections(parsed))
        assert [i['task'] for _k, i in sections['To do']] == ['RSVP for photo day']

    def test_a_todo_due_before_the_events_day_is_never_prep(self):
        e = ev('Conferences: week', '2026-11-02', '', 'Louie', end_date='2026-11-13')
        t = ac('Sign up for a slot', '2026-11-02', 'Louie')
        t['deadline'] = '2026-11-01'      # before the first day: its own ask
        assert sfj.candidates([('event', e), ('action', t)], [{'name': 'Louie'}]) == []
        # and even if a judge were asked about a pair that slipped through:
        parsed = _parsed([e], [t])
        assert sfj._apply_cross(parsed, e, t, ('prep', 'Sign up'), [], []) == 0
        assert not t.get('_judged_prep')

    def test_asked_again_keeps_its_own_row(self):
        e, t = self._pair(_asked_again=True)
        self._judge(e, t, 'prep')
        assert not t.get('_judged_prep')

    def test_prep_on_two_events_is_unsure(self):
        a, b = (ev('Dr. Patel: Oliver', '2026-10-20', '4:15 PM', 'Oliver',
                   'Visit with Dr. Patel.', gmail_id='g'),
                ev('Oliver orthodontist visit', '2026-10-20', '4:15 PM', 'Oliver',
                   'Visit with Dr. Patel.', gmail_id='g'))
        parsed = _parsed([a, b])
        assert sfj.apply(parsed, [{'name': 'Oliver'}], client=FakeJudge(
            _verdicts(('prep', 'Visit with Dr. Patel'))), model='m') == 0
        assert not a.get('_check_hidden') and not b.get('_check_hidden')

    def test_prep_needs_a_quote_the_code_finds(self):
        e, t = self._pair()
        self._judge(e, t, 'prep', quote='something invented')
        assert not t.get('_judged_prep')

    def test_a_title_alone_is_not_a_prep_quote(self):
        e, t = self._pair()
        self._judge(e, t, 'prep', quote='Fieldston: Photo Day')
        assert not t.get('_judged_prep')

    def test_same_on_one_day_folds_the_event_into_the_todo(self):
        e = ev('Dentist: Oliver', '2026-10-16', '9:30 AM', 'Oliver',
               'Dentist visit for Oliver.', gmail_id='g', location='4 Dearfield Drive')
        t = ac('Go to the dentist', '2026-10-16', 'Oliver', 'Go to the dentist.', gmail_id='g')
        parsed = _parsed([e], [t])
        n = sfj.apply(parsed, [{'name': 'Oliver'}], client=FakeJudge(
            _verdicts(('same', 'Dentist visit for Oliver'))), model='m')
        assert n == 1 and e['_check_hidden'] and not t.get('_check_hidden')
        assert t['time'] == '9:30 AM' and t['location'] == '4 Dearfield Drive'
        assert 'date' not in t

    def test_same_with_an_undated_todo_is_only_a_prep_line(self):
        e = ev('Photo Day', '2026-10-27', '', 'Louie', 'Photo Day at school.', gmail_id='g')
        t = ac('Dress for photo day', '', 'Louie', 'Dress for photo day.', gmail_id='g')
        parsed = _parsed([e], [t])
        n = sfj.apply(parsed, [{'name': 'Louie'}], client=FakeJudge(
            _verdicts(('same', 'Photo Day at school'))), model='m')
        assert n == 0 and not e.get('_check_hidden') and t['_judged_prep']

    def test_same_with_an_undated_real_ask_stays_its_own_row(self):
        e = ev('Photo Day', '2026-10-27', '', 'Louie', 'Photo Day at school.', gmail_id='g')
        t = ac('Pay for photo day', '', 'Louie', 'Pay for photo day.', gmail_id='g')
        parsed = _parsed([e], [t])
        sfj.apply(parsed, [{'name': 'Louie'}], client=FakeJudge(
            _verdicts(('same', 'Photo Day at school'))), model='m')
        assert not t.get('_judged_prep') and not e.get('_check_hidden')


class TestCacheIsPerFamily:
    def test_the_same_rows_under_another_family_are_asked_again(self):
        def rows():
            return (ev('Dr. Patel: Oliver', '2026-10-20', '4:15 PM', 'Oliver',
                       'Orthodontist visit with Dr. Patel.', gmail_id='g'),
                    ev('Oliver orthodontist visit', '2026-10-20', '4:15 PM', 'Oliver',
                       'Orthodontist visit with Dr. Patel.', gmail_id='g'))
        client = FakeJudge(_verdicts(('different', '')))
        a, b = rows()
        sfj.apply(_parsed([a, b]), [{'name': 'Oliver'}], client=client, model='m', user_id='fam-a')
        a, b = rows()
        sfj.apply(_parsed([a, b]), [{'name': 'Oliver'}], client=client, model='m', user_id='fam-b')
        assert len(client.prompts) == 2
        a, b = rows()
        sfj.apply(_parsed([a, b]), [{'name': 'Oliver'}], client=client, model='m', user_id='fam-a')
        assert len(client.prompts) == 2          # same family: remembered

    def test_one_familys_same_is_not_another_familys_fold(self):
        def rows():
            return (ev('Dr. Patel: Oliver', '2026-10-20', '4:15 PM', 'Oliver',
                       'Orthodontist visit with Dr. Patel.', gmail_id='g'),
                    ev('Oliver orthodontist visit', '2026-10-20', '4:15 PM', 'Oliver',
                       'Orthodontist visit with Dr. Patel.', gmail_id='g'))
        a, b = rows()
        assert sfj.apply(_parsed([a, b]), [{'name': 'Oliver'}], model='m',
                         user_id='fam-a', client=FakeJudge(_verdicts(
                             ('same', 'Orthodontist visit with Dr. Patel')))) == 1
        a, b = rows()
        assert sfj.apply(_parsed([a, b]), [{'name': 'Oliver'}], model='m',
                         user_id='fam-b', client=FakeJudge(_verdicts(
                             ('different', '')))) == 0
        assert not a.get('_check_hidden') and not b.get('_check_hidden')


class TestStoreTwinOnlyHiddenWhenSurvivorStored:
    def _becky(self):
        a = ev('Greenwich Pediatric Dental: Oliver', '2026-10-16', '9:30 AM',
               'Oliver', 'Please call with questions.', gmail_id='g-d',
               _carried=True, _carried_id='dental-a')
        b = ev("Greenwich Pediatric Dental: Oliver's appointment", '2026-10-16',
               '9:30 AM', 'Oliver', 'Call the office with questions.',
               location='4 Dearfield Drive', gmail_id='g-d', _carried=True,
               _carried_id='dental-b')
        return a, b

    def test_survivor_with_no_stored_id_leaves_the_twin_open(self, capsys):
        a, b = self._becky()
        parsed = _parsed([a, b])
        od.finalize_one_brain_letter(parsed, [{'name': 'Oliver'}], today_iso='2026-10-05')
        survivor = parsed['events'][0]
        survivor.pop('_carried_id')        # a fresh writer row ...
        assert not survivor.get('event_id')    # ... whose persist failed
        db = _Db()
        od._hide_folded_store_twins(db, 'u1', parsed)
        assert db.hidden == []
        assert 'kept store twin open: survivor not persisted' in capsys.readouterr().out

    def test_survivor_that_is_itself_a_stored_row_counts(self):
        a, b = self._becky()
        parsed = _parsed([a, b])
        od.finalize_one_brain_letter(parsed, [{'name': 'Oliver'}], today_iso='2026-10-05')
        db = _Db()
        od._hide_folded_store_twins(db, 'u1', parsed)
        assert len(db.hidden) == 1

    def test_survivor_persisted_hides_the_twin(self):
        a, b = self._becky()
        parsed = _parsed([a, b])
        od.finalize_one_brain_letter(parsed, [{'name': 'Oliver'}], today_iso='2026-10-05')
        survivor = parsed['events'][0]
        survivor['event_id'] = 'fresh-id'
        db = _Db()
        od._hide_folded_store_twins(db, 'u1', parsed)
        assert len(db.hidden) == 1 and db.hidden[0][2] == 'duplicate_fold'

    def test_carried_rewrite_with_a_new_title_needs_a_fresh_persisted_id(self, capsys):
        x = _carried('RE@Fourth U: K–5 class', '2026-10-04')
        w = ev('Fourth Universalist: K–5 RE class', '2026-10-04', '', '',
               'Sunday RE for K–5 in the fellowship hall.', gmail_id='src-1')
        parsed = _parsed([x, w])
        od.finalize_one_brain_letter(parsed, [{'name': 'Ari'}], today_iso='2026-10-03')
        row = parsed['events'][0]
        db = _Db()
        od._hide_folded_store_twins(db, 'u1', parsed)      # persist never ran
        assert db.hidden == []
        row['event_id'] = 'fresh-id'                      # stored under the new title
        od._hide_folded_store_twins(db, 'u1', parsed)
        assert db.hidden == [('event', 'stored-x', 'duplicate_fold')]

    def test_carried_rewrite_persisted_under_its_own_id_hides_nothing(self):
        x = _carried('RE@Fourth U: K–5 class', '2026-10-04')
        w = ev('Fourth Universalist: K–5 RE class', '2026-10-04', '', '',
               'Sunday RE for K–5 in the fellowship hall.', gmail_id='src-1')
        parsed = _parsed([x, w])
        od.finalize_one_brain_letter(parsed, [{'name': 'Ari'}], today_iso='2026-10-03')
        parsed['events'][0]['event_id'] = 'stored-x'
        db = _Db()
        od._hide_folded_store_twins(db, 'u1', parsed)
        assert db.hidden == []

    def test_a_judge_twin_is_not_stored_hidden_when_the_survivor_failed(self, capsys):
        a = ev('Dr. Patel: Oliver', '2026-10-20', '4:15 PM', 'Oliver',
               'Orthodontist visit with Dr. Patel.', gmail_id='g')
        b = ev('Oliver orthodontist visit', '2026-10-20', '4:15 PM', 'Oliver',
               'Orthodontist visit with Dr. Patel.', gmail_id='g')
        parsed = _parsed([a, b])
        sfj.apply(parsed, [{'name': 'Oliver'}], model='m', client=FakeJudge(
            _verdicts(('same', 'Orthodontist visit with Dr. Patel'))))
        twin = a if a.get('_check_hidden') else b
        survivor = b if twin is a else a
        twin['event_id'] = 'twin-stored'
        survivor.pop('event_id', None)            # the survivor's save failed
        parsed['_one_brain_hidden'] = [
            {'kind': 'event', 'title': twin['title'], 'reason': 'r', 'id': ''}]
        db = _Db()
        od._persist_one_brain_hidden(db, 'u1', parsed)
        assert db.hidden == []
        assert 'kept store twin open' in capsys.readouterr().out
        survivor['event_id'] = 'survivor-stored'
        od._persist_one_brain_hidden(db, 'u1', parsed)
        assert db.hidden == [('event', 'twin-stored', 'duplicate_fold')]


class TestMergedBreakRows:
    def test_a_day_specific_detail_is_not_printed_across_the_break(self):
        a = ev('Heritage: Fall Break (no school)', '2026-10-12', '', '',
               'Heritage Prep Fall Break. First day of the break.', gmail_id='m1')
        b = ev('Heritage: Fall Break (no school)', '2026-10-13', '', '',
               'Heritage Prep Fall Break. Second day of the break.', gmail_id='m1')
        kept, dropped = rh.merge_consecutive_closure_days([a, b], [], [])
        assert len(kept) == 1 and kept[0]['end_date'] == '2026-10-13'
        assert kept[0]['description'] == 'Heritage Prep Fall Break.'
        assert a['description'] == 'Heritage Prep Fall Break. First day of the break.'

    def test_a_day_one_only_detail_with_hours_keeps_both_days(self):
        a = ev('Eisenhower: no school — conferences', '2026-10-13', '', '',
               'Conferences 8:00am-12:00pm.', gmail_id='m1')
        b = ev('Eisenhower: no school — conferences', '2026-10-14', '', '', '',
               gmail_id='m1')
        kept, dropped = rh.merge_consecutive_closure_days([a, b], [], [])
        assert len(kept) == 2 and not dropped

    def test_a_shared_detail_stays(self):
        a = ev('Pace: No school — Fall Break', '2026-10-12', '', '',
               'Lower School closed; plan childcare.', gmail_id='m1')
        b = ev('Pace: No school — Fall Break', '2026-10-13', '', '',
               'Lower School closed; plan childcare.', gmail_id='m1')
        kept, _ = rh.merge_consecutive_closure_days([a, b], [], [])
        assert kept[0]['description'] == 'Lower School closed; plan childcare.'

    def test_other_days_emails_ride_along_and_day_ones_link_stays(self):
        a = ev('Heritage: Fall Break (no school)', '2026-10-12', '', '',
               'Heritage Prep Fall Break.', gmail_id='mail-1')
        b = ev('Heritage: Fall Break (no school)', '2026-10-13', '', '',
               'Heritage Prep Fall Break.', gmail_id='mail-2')
        kept, _ = rh.merge_consecutive_closure_days([a, b], [], [])
        assert kept[0]['gmail_id'] == 'mail-1'
        assert kept[0]['_merged_source_ids'] == ['mail-2']

    def test_one_email_adds_no_extra_ids(self):
        a = ev('Heritage: Fall Break (no school)', '2026-10-12', '', '', 'x.', gmail_id='mail-1')
        b = ev('Heritage: Fall Break (no school)', '2026-10-13', '', '', 'x.', gmail_id='mail-1')
        kept, _ = rh.merge_consecutive_closure_days([a, b], [], [])
        assert '_merged_source_ids' not in kept[0]


class TestMeaResidual:
    def test_the_bare_calendar_span_folds_into_the_row_that_says_more(self):
        dan = [{'name': 'Dahlia', 'school': 'Eisenhower'}]
        cal = ev('MEA, no school', '2026-10-15', '', 'Dahlia', 'Published school calendar',
                 end_date='2026-10-16', location='Eisenhower', _school_calendar=True,
                 source='school_calendar', school_calendar_key='a')
        d1 = ev('MEA — no school, Kid Zone closed', '2026-10-15', '', '',
                'No school E-12 and Kid Zone is closed for staff development.',
                location='Eisenhower / Kid Zone', gmail_id='k1')
        d2 = ev('MEA — no school, Kid Zone closed', '2026-10-16', '', '',
                'No school E-12 and Kid Zone is closed for staff development.',
                location='Eisenhower / Kid Zone', gmail_id='k1')
        kept, dropped = render_fold([cal, d1, d2], ['Dahlia'], orgs(dan))
        assert len(kept) == 1
        assert kept[0]['title'] == 'MEA — no school, Kid Zone closed'
        assert kept[0]['end_date'] == '2026-10-16'
        assert kept[0]['child'] == 'Dahlia'
        assert 'Kid Zone' in kept[0]['description']

    def test_a_different_school_calendar_stays(self):
        cal = ev('MEA, no school', '2026-10-15', '', '', 'Published school calendar',
                 end_date='2026-10-16', location='Lincoln Middle', _school_calendar=True,
                 source='school_calendar', school_calendar_key='a')
        d1 = ev('MEA — no school, Kid Zone closed', '2026-10-15', '', '', 'x.',
                location='Eisenhower / Kid Zone', gmail_id='k1')
        d2 = ev('MEA — no school, Kid Zone closed', '2026-10-16', '', '', 'x.',
                location='Eisenhower / Kid Zone', gmail_id='k1')
        dan = [{'name': 'Dahlia', 'school': 'Eisenhower'}]
        kept, _ = render_fold([cal, d1, d2], ['Dahlia'], orgs(dan))
        assert len(kept) == 2
