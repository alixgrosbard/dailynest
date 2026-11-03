"""One fact, one row: the repeats in the letters delivered 2026-10-03/04.

Alix, 2026-10-04: "we need to fix this". Every pair below printed twice in a
real delivered letter (Resend HTML). The first half pins the deterministic
fixes, each proven by a hard fact the family itself supplied (the same
source email, the registered school and its aliases, the kid's own school).
The second half pins the AI same-fact judge, which settles the near misses
the words cannot, with a fake client: only a "same" backed by a quote the
code finds ever folds.
"""
import json
from types import SimpleNamespace

import pytest

import letter_standard as ls
import oneshot_digest as od
import row_hygiene as rh
import same_fact_judge as sfj


def ev(title, date, time='', kid='', desc='', **kw):
    row = {'title': title, 'date': date, 'time': time, 'child': kid,
           'description': desc}
    row.update(kw)
    return row


def ac(task, deadline, kid='', desc='', **kw):
    row = {'task': task, 'deadline': deadline, 'child': kid,
           'description': desc}
    row.update(kw)
    return row


# --- the families --------------------------------------------------------

BECKY = [{'name': 'Oliver'}]
JORDAN = [{'name': 'Julian'},
          {'name': 'Mason', 'school': 'East Side Elementary School (PS 267)'}]
BECKY_KIDS, BECKY_ORGS = ['Oliver'], rh.org_names_from_children(BECKY)
JORDAN_KIDS, JORDAN_ORGS = ['Julian', 'Mason'], rh.org_names_from_children(JORDAN)
# The same family once every kid's school is on file. While a sibling's
# school is unknown, a school-wide day might be theirs too, so it is not
# folded onto one kid (PM review 2026-10-05).
JORDAN_KNOWN_ORGS = rh.org_names_from_children(
    [{'name': 'Julian', 'school': 'Brooklyn Free Preschool'}, JORDAN[1]])


def _render_fold(rows, kids, orgs, kind='event'):
    """The render-time passes, on exactly the rows about to print."""
    events, actions = (rows, []) if kind == 'event' else ([], rows)
    events, actions, dropped = ls.one_fact_one_row(events, actions, kids, orgs)
    return (events if kind == 'event' else actions), dropped


# --- Becky: one appointment, two titles, one email -----------------------

def _dental():
    a = ev('Greenwich Pediatric Dental: Oliver', '2026-10-16', '9:30 AM',
           'Oliver', 'Please call with questions; 24 hours notice to reschedule.',
           gmail_id='g-dental', _state_item_id='id-a')
    b = ev("Greenwich Pediatric Dental: Oliver's appointment", '2026-10-16',
           '9:30 AM', 'Oliver',
           "Call the office with questions; 24 hours' notice to reschedule.",
           gmail_id='g-dental', _state_item_id='id-b',
           location='4 Dearfield Drive, Suite G3, Greenwich, CT 06831')
    return a, b


class TestBeckyDental:
    def test_comparator_folds_same_email_same_day_same_clock(self):
        a, b = _dental()
        assert rh.are_duplicates(a, b, 'event', BECKY_KIDS, BECKY_ORGS)

    def test_the_renderer_keeps_the_row_with_the_address(self):
        a, b = _dental()
        kept, dropped = _render_fold([a, b], BECKY_KIDS, BECKY_ORGS)
        assert kept == [b] and dropped == [(a, b)]

    def test_one_title_wholly_inside_the_other_folds_even_across_emails(self):
        # The stripper fallback (Oct 4 widening): the strip leaves nothing,
        # so the titles as written are compared on the same day and clock.
        a, b = _dental()
        b['gmail_id'] = 'another-email'
        assert rh.are_duplicates(a, b, 'event', BECKY_KIDS, BECKY_ORGS)

    def test_a_different_clock_stays_two_rows(self):
        a, b = _dental()
        b['time'] = '2:00 PM'
        assert not rh.are_duplicates(a, b, 'event', BECKY_KIDS, BECKY_ORGS)

    def test_a_different_day_stays_two_rows(self):
        a, b = _dental()
        b['date'] = '2026-10-23'
        assert not rh.are_duplicates(a, b, 'event', BECKY_KIDS, BECKY_ORGS)

    def test_another_organisation_stays_two_rows(self):
        a, b = _dental()
        b['title'] = "Greenwich Orthodontics: Oliver's appointment"
        assert not rh.are_duplicates(a, b, 'event', BECKY_KIDS, BECKY_ORGS)


# --- Jordan: the registered school answers to every way it was typed -----

class TestSchoolAliasesFromTheRoster:
    def test_registered_school_is_one_org_four_ways(self):
        full = 'East Side Elementary School (PS 267)'
        seen = {rh._school_prefix(p, JORDAN_ORGS)[0] for p in (
            full, 'East Side Elementary School', 'East Side Elementary',
            'PS 267')}
        assert len(seen) == 1 and '' not in seen

    def test_numbered_alias_keeps_its_scope_words(self):
        school, scope = rh._school_prefix('PS 267 Band', JORDAN_ORGS)
        assert school and scope == 'Band'

    def test_other_family_without_the_roster_gets_nothing(self):
        assert rh._school_prefix('PS 267', BECKY_ORGS) == ('', '')
        assert rh._school_prefix('PS 267', []) == ('', '')

    def test_a_plain_word_in_brackets_is_not_a_name(self):
        orgs = rh.org_names_from_children(
            [{'name': 'Ava', 'school': 'Lincoln (Elementary)'}])
        assert rh._school_prefix('Elementary', orgs) == ('', '')

    def test_ps_267_is_not_ps_26(self):
        assert rh._school_prefix('PS 26', JORDAN_ORGS) == ('', '')

    def test_prefixes_do_not_conflict_across_aliases(self):
        assert not rh.org_prefixes_conflict(
            'East Side Elementary: Parade', 'PS 267: Parade', JORDAN_ORGS)

    def test_a_different_numbered_school_still_conflicts(self):
        assert rh.org_prefixes_conflict(
            'PS 267: Parade', 'PS 321: Parade', JORDAN_ORGS)


class TestJordanBookParade:
    def _rows(self):
        e = ev('East Side Elementary: Book Themed Character Day Parade',
               '2026-10-30', '', 'Mason', gmail_id='g-e')
        f = ev('PS 267: Book-Themed Character Day Parade', '2026-10-30', '',
               '', 'In lieu of FALP.', gmail_id='g-f')
        return e, f

    def test_comparator_folds_the_two_names_of_one_school(self):
        e, f = self._rows()
        assert rh.are_duplicates(e, f, 'event', JORDAN_KIDS, JORDAN_ORGS)

    def test_the_renderer_prints_it_once(self):
        e, f = self._rows()
        kept, dropped = _render_fold([e, f], JORDAN_KIDS, JORDAN_ORGS)
        assert len(kept) == 1 and len(dropped) == 1


class TestJordanPictureDay:
    def _rows(self):
        g = ev('Mason: picture day', '2026-10-05', '', 'Mason',
               'Dolma will make sure he knows what to wear.', gmail_id='g-g')
        h = ev('PS 267: Picture Day', '2026-10-05', '', '',
               'Light blue background; dress children however they are most '
               'comfortable.', gmail_id='g-h')
        return g, h

    def test_kid_registered_at_the_school_is_proof(self):
        g, h = self._rows()
        assert rh.are_duplicates(g, h, 'event', JORDAN_KIDS, JORDAN_KNOWN_ORGS)

    def test_a_nickname_is_not_an_unknown_sibling(self):
        g, h = self._rows()
        assert rh.are_duplicates(g, h, 'event', JORDAN_KIDS + ['Mase'],
                                 JORDAN_KNOWN_ORGS)

    def test_a_sibling_with_no_school_on_file_keeps_both_rows(self):
        g, h = self._rows()
        assert not rh.are_duplicates(g, h, 'event', JORDAN_KIDS, JORDAN_ORGS)

    def test_the_survivor_keeps_the_kid(self):
        g, h = self._rows()
        kept, dropped = _render_fold([g, h], JORDAN_KIDS, JORDAN_KNOWN_ORGS)
        assert len(kept) == 1 and rh.row_kid(kept[0]) == 'Mason'

    def test_without_the_kids_school_one_word_is_not_enough(self):
        g, h = self._rows()
        assert not rh.are_duplicates(g, h, 'event', JORDAN_KIDS, list(JORDAN_ORGS))

    def test_a_kid_at_another_school_is_not_that_schools_picture_day(self):
        g, h = self._rows()
        g['child'] = 'Julian'
        g['title'] = 'Julian: picture day'
        assert not rh.are_duplicates(g, h, 'event', JORDAN_KIDS, JORDAN_ORGS)

    def test_a_different_day_is_not_the_same_picture_day(self):
        g, h = self._rows()
        h['date'] = '2026-10-19'
        assert not rh.are_duplicates(g, h, 'event', JORDAN_KIDS, JORDAN_ORGS)


class TestJordanDribbl:
    def test_dated_class_and_its_undated_twin_with_the_same_kid_and_clock(self):
        i = ev('Dribbl makeup at Dalton', '2026-10-10', '10:30 AM', 'Julian')
        j = ev('Dribbl makeup — Julian', '', '10:30 AM', 'Julian',
               location='Dalton (Dribbl)')
        assert rh.are_duplicates(i, j, 'event', JORDAN_KIDS, JORDAN_ORGS)
        kept, dropped = _render_fold([i, j], JORDAN_KIDS, JORDAN_ORGS)
        assert kept == [i]

    def test_a_different_clock_stays_two_rows(self):
        i = ev('Dribbl makeup at Dalton', '2026-10-10', '10:30 AM', 'Julian')
        j = ev('Dribbl makeup — Julian', '', '11:30 AM', 'Julian')
        assert not rh.are_duplicates(i, j, 'event', JORDAN_KIDS, JORDAN_ORGS)

    def test_a_different_kid_stays_two_rows(self):
        i = ev('Dribbl makeup at Dalton', '2026-10-10', '10:30 AM', 'Julian')
        j = ev('Dribbl makeup — Mason', '', '10:30 AM', 'Mason')
        assert not rh.are_duplicates(i, j, 'event', JORDAN_KIDS, JORDAN_ORGS)

    def test_no_clock_on_the_undated_row_is_not_proof(self):
        i = ev('Dribbl makeup at Dalton', '2026-10-10', '10:30 AM', 'Julian')
        j = ev('Dribbl makeup — Julian', '', '', 'Julian')
        assert not rh.are_duplicates(i, j, 'event', JORDAN_KIDS, JORDAN_ORGS)

    def test_out_of_town_at_two_clocks_is_two_rows(self):
        a = ev('Dribbl: out of town', '2026-10-10', '10:30 AM', 'Julian',
               gmail_id='g-d')
        b = ev('Dribbl: out of town', '2026-10-10', '11:30 AM', '',
               gmail_id='g-d')
        assert not rh.are_duplicates(a, b, 'event', JORDAN_KIDS, JORDAN_ORGS)
        kept, dropped = _render_fold([a, b], JORDAN_KIDS, JORDAN_ORGS)
        assert len(kept) == 2 and not dropped


class TestJordanKidStrong:
    def test_the_social_with_and_without_the_school_in_its_name(self):
        k = ev('KidStrong: 1st and 2nd Grade LCLJ social', '2026-10-25',
               '2:30 PM', 'Mason', gmail_id='g-k')
        l_ = ev('LCLJ KidStrong: 1st and 2nd Grade Social Program', '2026-10-25',
                '2:30 PM', 'Mason', gmail_id='g-l')
        assert rh.are_duplicates(k, l_, 'event', JORDAN_KIDS, JORDAN_ORGS)
        kept, dropped = _render_fold([k, l_], JORDAN_KIDS, JORDAN_ORGS)
        assert len(kept) == 1

    def test_a_different_clock_is_a_second_session(self):
        k = ev('KidStrong: Social', '2026-10-25', '2:30 PM', 'Mason')
        l_ = ev('LCLJ KidStrong: Social', '2026-10-25', '4:30 PM', 'Mason')
        assert not rh.are_duplicates(k, l_, 'event', JORDAN_KIDS, JORDAN_ORGS)

    def test_two_different_first_words_still_conflict(self):
        assert rh.org_prefixes_conflict('Soccer: practice', 'Hockey: practice')
        assert rh.org_prefixes_conflict('LMMS Band: x', 'Harrison HS Band: x')


# --- Jordan: the school's closure, from the calendar and from an email ---

def _closure_rows():
    c = ev("PS 267: Italian Heritage/Indigenous Peoples' Day — schools closed",
           '2026-10-12', '', 'Mason', 'No school; plan childcare.',
           _school_calendar=True, source='school_calendar',
           school_calendar_key='ps267', event_id='cal-1',
           location='East Side Elementary School (PS 267)')
    d = ev("PS 267: No school (Italian Heritage / Indigenous Peoples' Day)",
           '2026-10-12', '', '', 'No school and no after school.',
           gmail_id='g-d')
    return c, d


class TestJordanClosure:
    def test_calendar_copy_leaves_and_the_email_row_takes_the_kid(self):
        c, d = _closure_rows()
        kept, dropped = _render_fold([c, d], JORDAN_KIDS, JORDAN_ORGS)
        assert kept == [d] and dropped == [(c, d)]
        assert d['child'] == 'Mason'
        assert d['description'] == 'No school and no after school.'

    def test_other_order_gives_the_same_answer(self):
        c, d = _closure_rows()
        kept, _ = _render_fold([d, c], JORDAN_KIDS, JORDAN_ORGS)
        assert kept == [d]

    def test_a_closure_never_folds_with_a_non_closure(self):
        c, d = _closure_rows()
        d['title'] = 'PS 267: Picture Day'
        assert not rh.closure_copy_twin(c, d, JORDAN_KIDS, JORDAN_ORGS)
        kept, dropped = _render_fold([c, d], JORDAN_KIDS, JORDAN_ORGS)
        assert len(kept) == 2

    def test_a_half_day_is_not_a_full_day_off(self):
        c, d = _closure_rows()
        d['title'] = 'PS 267: Half day, early dismissal'
        assert not rh.closure_copy_twin(c, d, JORDAN_KIDS, JORDAN_ORGS)

    def test_another_school_keeps_both(self):
        c, d = _closure_rows()
        d['title'] = 'PS 321: No school (Indigenous Peoples\' Day)'
        assert not rh.closure_copy_twin(c, d, JORDAN_KIDS, JORDAN_ORGS)

    def test_a_different_day_keeps_both(self):
        c, d = _closure_rows()
        d['date'] = '2026-10-13'
        assert not rh.closure_copy_twin(c, d, JORDAN_KIDS, JORDAN_ORGS)

    def test_a_longer_calendar_break_is_not_dropped_for_one_day(self):
        c, d = _closure_rows()
        c['end_date'] = '2026-10-16'
        assert not rh.closure_copy_twin(c, d, JORDAN_KIDS, JORDAN_ORGS)

    def test_another_kids_closure_is_not_this_kids(self):
        c, d = _closure_rows()
        d['child'] = 'Julian'
        assert not rh.closure_copy_twin(c, d, JORDAN_KIDS, JORDAN_ORGS)

    def test_a_curated_row_is_never_the_survivor_of_a_calendar_copy(self):
        c, d = _closure_rows()
        d['_curated'] = True
        assert not rh.closure_copy_twin(c, d, JORDAN_KIDS, JORDAN_ORGS)

    def test_an_unregistered_school_proves_nothing(self):
        c, d = _closure_rows()
        assert not rh.closure_copy_twin(c, d, JORDAN_KIDS, [])


# --- standing negatives from the existing tests ---------------------------

class TestStandingNegatives:
    def test_two_sessions_at_two_clocks(self):
        a = ev('Soccer: practice', '2026-10-06', '4:00 PM', 'Julian', gmail_id='x')
        b = ev('Soccer: practice', '2026-10-06', '6:00 PM', 'Julian', gmail_id='x')
        assert not rh.are_duplicates(a, b, 'event', JORDAN_KIDS, JORDAN_ORGS)

    def test_medical_form_and_permission_form(self):
        a = ac('Return medical form', '2026-10-08', 'Mason', gmail_id='x')
        b = ac('Return permission form', '2026-10-08', 'Mason', gmail_id='x')
        assert not rh.are_duplicates(a, b, 'action', JORDAN_KIDS, JORDAN_ORGS)

    def test_two_different_named_kids(self):
        a = ev('Picture day', '2026-10-05', '', 'Mason', gmail_id='x')
        b = ev('Picture day', '2026-10-05', '', 'Julian', gmail_id='x')
        assert not rh.are_duplicates(a, b, 'event', JORDAN_KIDS, JORDAN_ORGS)

    def test_different_clocks_on_the_dental_pair_stay_two_rows(self):
        a = ev('Greenwich Pediatric Dental: Oliver', '2026-10-16', '9:30 AM',
               'Oliver', gmail_id='g')
        b = ev("Greenwich Pediatric Dental: Oliver's appointment", '2026-10-16',
               '2:00 PM', 'Oliver', gmail_id='g')
        assert not rh.are_duplicates(a, b, 'event', BECKY_KIDS, BECKY_ORGS)


# --- the AI same-fact judge ----------------------------------------------

class _Reply:
    def __init__(self, text):
        self.content = [SimpleNamespace(type='text', text=text)]
        self.usage = None


class FakeJudge:
    def __init__(self, answer):
        self.answer = answer
        self.prompts = []
        self.messages = self

    def create(self, **kwargs):
        prompt = ''.join(
            m.get('content') if isinstance(m.get('content'), str)
            else ''.join(b.get('text', '') for b in m.get('content') or [])
            for m in kwargs.get('messages') or [])
        self.prompts.append(prompt)
        if isinstance(self.answer, Exception):
            raise self.answer
        answer = self.answer(prompt) if callable(self.answer) else self.answer
        if not isinstance(answer, str):
            answer = json.dumps(answer)
        return _Reply(answer)


def _verdicts(*items):
    return {'pairs': [dict(n=i + 1, verdict=v, quote=q)
                      for i, (v, q) in enumerate(items)]}


def _near_miss_pair():
    """Two titles the words cannot join: one email, one day, one clock."""
    a = ev('Dr. Patel: Oliver', '2026-10-20', '4:15 PM', 'Oliver',
           'Bring the insurance card.', gmail_id='g-p', event_id='e-a')
    b = ev('Oliver orthodontist visit', '2026-10-20', '4:15 PM', 'Oliver',
           'Orthodontist visit with Dr. Patel.', gmail_id='g-p', event_id='e-b')
    return a, b


def _parsed(events=(), actions=()):
    return {'events': list(events), 'action_items': list(actions),
            'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}


class TestJudgeCandidates:
    def test_the_near_miss_is_offered(self):
        a, b = _near_miss_pair()
        assert not rh.are_duplicates(a, b, 'event', ['Oliver'], [])
        pairs = sfj.candidates([('event', a), ('event', b)], BECKY)
        assert pairs == [('event', a, b)]

    def test_already_settled_pairs_are_not_offered(self):
        a, b = _dental()
        assert sfj.candidates([('event', a), ('event', b)], BECKY) == []

    @pytest.mark.parametrize('change', [
        {'date': '2026-10-21'},            # two days
        {'time': '7:15 PM'},               # two clocks, three hours apart
        {'child': 'Mason'},                # two named kids
    ])
    def test_hard_facts_keep_a_pair_out(self, change):
        a, b = _near_miss_pair()
        b.update(change)
        assert sfj.candidates([('event', a), ('event', b)], JORDAN) == []

    def test_two_named_kids_are_never_offered(self):
        a = ev('Picture day', '2026-10-05', '', 'Mason', gmail_id='g')
        b = ev('Picture day retake', '2026-10-05', '', 'Julian', gmail_id='g')
        assert sfj.candidates([('event', a), ('event', b)], JORDAN) == []

    def test_different_numbers_are_two_things(self):
        a = ev('Soccer: Game 1', '2026-10-05', '', 'Mason', gmail_id='g')
        b = ev('Soccer game 6 schedule', '2026-10-05', '', 'Mason', gmail_id='g')
        assert sfj.candidates([('event', a), ('event', b)], JORDAN) == []

    def test_a_canceled_event_is_not_the_live_one(self):
        a, b = _near_miss_pair()
        b['title'] = 'Oliver orthodontist visit canceled'
        assert sfj.candidates([('event', a), ('event', b)], BECKY) == []

    def test_two_undated_rows_need_one_email(self):
        a = ev('Dr. Patel: Oliver', '', '', 'Oliver', gmail_id='g1')
        b = ev('Oliver orthodontist visit', '', '', 'Oliver', gmail_id='g2')
        assert sfj.candidates([('event', a), ('event', b)], BECKY) == []
        b['gmail_id'] = 'g1'
        assert len(sfj.candidates([('event', a), ('event', b)], BECKY)) == 1

    def test_a_hidden_row_is_never_offered(self):
        a, b = _near_miss_pair()
        b['_check_hidden'] = 'parent_life'
        assert sfj.candidates([('event', a), ('event', b)], BECKY) == []

    def test_the_cap_is_respected_and_best_pairs_come_first(self):
        rows = [('event', ev(f'Orthodontist {n}', '2026-10-20', '', 'Oliver',
                             gmail_id='g'))
                for n in ('consult', 'x-rays prep', 'parking info', 'retainer',
                          'billing office', 'waiting room', 'front desk',
                          'insurance desk', 'lab', 'pharmacy', 'cafe', 'lobby')]
        # twelve rows of the same email and day: 66 pairs
        assert len(sfj.candidates(rows, BECKY, cap=100)) > 40
        assert len(sfj.candidates(rows, BECKY)) == 40


class TestJudgeApply:
    def _run(self, answer, parsed=None, emails=None, **kw):
        a, b = _near_miss_pair()
        parsed = parsed or _parsed([a, b])
        client = FakeJudge(answer)
        n = sfj.apply(parsed, BECKY, emails=emails, client=client,
                      model='judge-test', **kw)
        return parsed, client, n

    def setup_method(self):
        sfj._CACHE.clear()

    def test_same_with_a_found_quote_folds_and_hides_the_twin(self):
        a, b = _near_miss_pair()
        parsed = _parsed([a, b])
        client = FakeJudge(_verdicts(('same', 'Orthodontist visit with Dr. Patel')))
        assert sfj.apply(parsed, BECKY, client=client, model='m') == 1
        twin = a if a.get('_check_hidden') else b
        survivor = b if twin is a else a
        assert twin['_check_cls'] == 'duplicate_fold'
        assert not survivor.get('_check_hidden')
        assert parsed['_one_brain_hidden'][0]['title'] == twin['title']

    def test_the_survivor_keeps_its_id_and_never_takes_the_twins(self):
        a, b = _near_miss_pair()
        a['location'] = ''
        b['location'] = '12 Elm Street'
        parsed = _parsed([a, b])
        client = FakeJudge(_verdicts(('same', 'Orthodontist visit with Dr. Patel')))
        sfj.apply(parsed, BECKY, client=client, model='m')
        survivor = a if not a.get('_check_hidden') else b
        twin = b if survivor is a else a
        assert survivor['event_id'] != twin['event_id']
        assert {survivor['event_id'], twin['event_id']} == {'e-a', 'e-b'}
        assert survivor['location'] == '12 Elm Street'

    def test_unsure_and_different_leave_both_rows(self):
        for verdict in ('unsure', 'different'):
            a, b = _near_miss_pair()
            parsed = _parsed([a, b])
            sfj._CACHE.clear()
            assert sfj.apply(parsed, BECKY, client=FakeJudge(
                _verdicts((verdict, ''))), model='m') == 0
            assert not a.get('_check_hidden') and not b.get('_check_hidden')

    def test_a_made_up_quote_downgrades_same_to_unsure(self):
        a, b = _near_miss_pair()
        parsed = _parsed([a, b])
        n = sfj.apply(parsed, BECKY, client=FakeJudge(
            _verdicts(('same', 'a sentence nobody wrote anywhere'))), model='m')
        assert n == 0 and not b.get('_check_hidden')

    def test_a_quote_from_the_source_email_counts(self):
        a, b = _near_miss_pair()
        a['source_subject'] = 'Appointment confirmed'
        b['source_subject'] = 'Appointment confirmed'
        emails = [{'gmail_id': 'g-p', 'subject': 'Appointment confirmed',
                   'body': 'Your orthodontist appointment with Dr. Patel is '
                           'confirmed for Tuesday at 4:15.'}]
        parsed = _parsed([a, b])
        client = FakeJudge(_verdicts(('same', 'confirmed for Tuesday at 4:15')))
        assert sfj.apply(parsed, BECKY, emails=emails, client=client,
                         model='m') == 1
        assert 'confirmed for Tuesday' in client.prompts[0]

    def test_a_failed_call_folds_nothing(self):
        a, b = _near_miss_pair()
        parsed = _parsed([a, b])
        assert sfj.apply(parsed, BECKY, client=FakeJudge(RuntimeError('down')),
                         model='m') == 0
        assert not a.get('_check_hidden') and not b.get('_check_hidden')

    @pytest.mark.parametrize('answer', ['not json', '{"pairs": "x"}', '{}'])
    def test_an_unreadable_answer_folds_nothing(self, answer):
        a, b = _near_miss_pair()
        parsed = _parsed([a, b])
        assert sfj.apply(parsed, BECKY, client=FakeJudge(answer), model='m') == 0

    def test_no_pairs_means_no_model_call(self):
        a = ev('Soccer', '2026-10-06', '', 'Oliver', gmail_id='x')
        b = ev('Piano', '2026-10-07', '', 'Oliver', gmail_id='y')
        client = FakeJudge(_verdicts())
        assert sfj.apply(_parsed([a, b]), BECKY, client=client, model='m') == 0
        assert client.prompts == []

    def test_one_call_for_all_the_pairs(self):
        rows = [ev(f'Orthodontist {w}', '2026-10-20', '', 'Oliver',
                   gmail_id='g') for w in ('consult', 'x-rays prep', 'parking info')]
        client = FakeJudge(lambda p: _verdicts(
            *[('different', '')] * p.count('PAIR ')))
        sfj.apply(_parsed(rows), BECKY, client=client, model='m')
        assert len(client.prompts) == 1 and client.prompts[0].count('PAIR ') == 3

    def test_an_answer_is_remembered_so_a_second_pass_does_not_ask_again(self):
        a, b = _near_miss_pair()
        client = FakeJudge(_verdicts(('different', '')))
        sfj.apply(_parsed([a, b]), BECKY, client=client, model='m')
        sfj.apply(_parsed([a, b]), BECKY, client=client, model='m')
        assert len(client.prompts) == 1

    def test_a_row_folded_once_is_not_folded_again(self):
        a = ev('Dr. Patel: Oliver', '2026-10-20', '', 'Oliver', gmail_id='g',
               event_id='1')
        b = ev('Oliver orthodontist visit', '2026-10-20', '', 'Oliver',
               gmail_id='g', event_id='2', description='x' * 40)
        c = ev('Orthodontist appointment Oliver', '2026-10-20', '', 'Oliver',
               gmail_id='g', event_id='3', description='y' * 10)
        parsed = _parsed([a, b, c])
        client = FakeJudge(lambda p: _verdicts(
            *[('same', 'Dr. Patel')] * p.count('PAIR ')))
        sfj.apply(parsed, BECKY, client=client, model='m')
        visible = [r for r in (a, b, c) if not r.get('_check_hidden')]
        assert len(visible) >= 1


class TestJudgeInTheFinalizer:
    @pytest.fixture(autouse=True)
    def _judge_on(self, monkeypatch):
        monkeypatch.setenv('SAME_FACT_JUDGE_ENABLED', '1')
        sfj._CACHE.clear()

    def test_finalize_folds_with_a_context_and_never_without(self):
        a, b = _near_miss_pair()
        plain = _parsed([dict(a), dict(b)])
        od.finalize_one_brain_letter(plain, BECKY, today_iso='2026-10-04')
        assert not any(r.get('_check_hidden') for r in plain['events'])

        parsed = _parsed([dict(a), dict(b)])
        client = FakeJudge(_verdicts(('same', 'Orthodontist visit with Dr. Patel')))
        od.finalize_one_brain_letter(
            parsed, BECKY, today_iso='2026-10-04',
            judge_ctx={'client': client, 'model': 'm', 'emails': []})
        hidden = [r for r in parsed['events'] if r.get('_check_hidden')]
        assert len(hidden) == 1 and hidden[0]['_check_cls'] == 'duplicate_fold'
        assert len([r for r in parsed['events'] if not r.get('_check_hidden')]) == 1

    def test_a_dead_judge_leaves_the_letter_alone(self):
        a, b = _near_miss_pair()
        parsed = _parsed([dict(a), dict(b)])
        od.finalize_one_brain_letter(
            parsed, BECKY, today_iso='2026-10-04',
            judge_ctx={'client': FakeJudge(RuntimeError('x')), 'model': 'm'})
        assert not any(r.get('_check_hidden') for r in parsed['events'])

    def test_refold_asks_about_rows_that_arrived_late(self):
        a, b = _near_miss_pair()
        parsed = _parsed([dict(a), dict(b)])
        client = FakeJudge(_verdicts(('same', 'Orthodontist visit with Dr. Patel')))
        od.refold_letter_rows(parsed, BECKY, judge_ctx={
            'client': client, 'model': 'm'})
        assert sum(1 for r in parsed['events'] if r.get('_check_hidden')) == 1

    def test_the_fold_class_is_stored_hidden_so_carry_forward_stops(self):
        assert 'duplicate_fold' in od._ONE_BRAIN_FLOOR_CLASSES

    def test_a_twin_sharing_a_survivors_stored_id_is_never_stored_hidden(self):
        class Db:
            def __init__(self):
                self.hidden = []

            def mark_event_hidden(self, user_id, row_id, reason):
                self.hidden.append((row_id, reason))

            def mark_action_hidden(self, user_id, row_id, reason):
                self.hidden.append((row_id, reason))

        a, b = _near_miss_pair()
        a['event_id'] = b['event_id'] = 'same-stored-id'
        b['_check_hidden'] = 'same as: x'
        b['_check_cls'] = 'duplicate_fold'
        parsed = _parsed([a, b])
        parsed['_one_brain_hidden'] = [
            {'kind': 'event', 'title': b['title'], 'reason': 'r', 'id': ''}]
        db = Db()
        od._persist_one_brain_hidden(db, 'u1', parsed)
        assert db.hidden == []

    def test_a_twin_with_its_own_stored_id_is_stored_hidden(self):
        class Db:
            def __init__(self):
                self.hidden = []

            def mark_event_hidden(self, user_id, row_id, reason):
                self.hidden.append((row_id, reason))

        a, b = _near_miss_pair()
        b['_check_hidden'] = 'same as: x'
        b['_check_cls'] = 'duplicate_fold'
        parsed = _parsed([a, b])
        parsed['_one_brain_hidden'] = [
            {'kind': 'event', 'title': b['title'], 'reason': 'r', 'id': ''}]
        db = Db()
        od._persist_one_brain_hidden(db, 'u1', parsed)
        assert db.hidden == [('e-b', 'duplicate_fold')]


class TestJudgeModelChoice:
    def test_the_cheap_model_in_the_checkers_house(self, monkeypatch):
        monkeypatch.setenv('CHECK_VENDOR', 'openai')
        assert sfj.judge_model() == 'gpt-5.6-luna'

    def test_the_checker_model_when_it_is_not_openai(self, monkeypatch):
        monkeypatch.setenv('CHECK_VENDOR', 'anthropic')
        assert sfj.judge_model() == od.deep_review_model()


class TestJudgeSwitchOff:
    """SAME_FACT_JUDGE_ENABLED=0: the live path never builds a judge client
    and never calls a model, and the word-proved folds still run. (Unset
    means every family since 2026-10-10; see TestJudgePilot.)"""

    @pytest.fixture(autouse=True)
    def _judge_off(self, monkeypatch):
        monkeypatch.setenv('SAME_FACT_JUDGE_ENABLED', '0')
        sfj._CACHE.clear()

        def _no_client(*a, **k):
            raise AssertionError('judge client built while the switch is off')
        import llm_client
        monkeypatch.setattr(llm_client, 'make_check_client', _no_client)

    def test_explicit_zero_is_off(self):
        assert sfj.enabled() is False

    @pytest.mark.parametrize('val', ['0', 'false', 'off', 'OFF'])
    def test_off_values(self, monkeypatch, val):
        monkeypatch.setenv('SAME_FACT_JUDGE_ENABLED', val)
        assert sfj.enabled() is False

    def test_live_context_never_calls_the_judge(self):
        a, b = _near_miss_pair()
        client = FakeJudge(_verdicts(('same', 'Orthodontist visit with Dr. Patel')))
        parsed = _parsed([dict(a), dict(b)])
        od.finalize_one_brain_letter(
            parsed, BECKY, today_iso='2026-10-04',
            judge_ctx={'client': client, 'model': 'm', 'emails': []})
        od.refold_letter_rows(parsed, BECKY, judge_ctx={
            'client': client, 'model': 'm'})
        assert client.prompts == []
        assert not any(r.get('_check_hidden') for r in parsed['events'])

    def test_production_context_builds_no_client(self):
        # The live path passes no client; apply() would build one. OFF must
        # stop before that (make_check_client raises in this fixture).
        a, b = _near_miss_pair()
        parsed = _parsed([dict(a), dict(b)])
        od.finalize_one_brain_letter(
            parsed, BECKY, today_iso='2026-10-04',
            judge_ctx={'emails': [], 'user_id': 1})
        assert sfj.apply(_parsed([dict(a), dict(b)]), BECKY) == 0
        assert not any(r.get('_check_hidden') for r in parsed['events'])

    def test_word_proved_folds_still_run_with_the_judge_off(self):
        # Same title, same day, same kid: the hard fold, no model needed.
        a = ev('Picture Day', '2026-10-08', '', 'Oliver', gmail_id='g1')
        b = ev('Picture Day', '2026-10-08', '', 'Oliver', gmail_id='g2')
        parsed = _parsed([a, b])
        od.finalize_one_brain_letter(
            parsed, BECKY, today_iso='2026-10-04',
            judge_ctx={'emails': [], 'user_id': 1})
        visible = [r for r in parsed['events'] if not r.get('_check_hidden')]
        assert len(visible) == 1


class TestJudgePilot:
    """Founder-only trial Oct 9-10, then every family (2026-10-10). Unset
    env = everybody; 'pilot' = the pilot accounts only (fails closed);
    explicit 0 = nobody."""

    @pytest.fixture(autouse=True)
    def _clean(self, monkeypatch):
        monkeypatch.delenv('SAME_FACT_JUDGE_ENABLED', raising=False)
        sfj._CACHE.clear()

    def _users(self, monkeypatch, table):
        import database

        def _get_user(self, uid):
            if table == 'boom':
                raise RuntimeError('db down')
            return table.get(uid)
        monkeypatch.setattr(database.Database, '__init__',
                            lambda self, *a, **k: None)
        monkeypatch.setattr(database.Database, 'get_user', _get_user)

    def test_every_family_on_when_unset(self, monkeypatch):
        self._users(monkeypatch, {'u2': {'email': 'someone@example.com'}})
        assert sfj.scope() == 'fleet'
        assert sfj.enabled('u2') is True
        assert sfj.enabled() is True

    def test_pilot_value_is_the_founder_only(self, monkeypatch):
        self._users(monkeypatch, {'u1': {'email': 'AlixGrosbard@gmail.com'},
                                  'u2': {'email': 'someone@example.com'}})
        monkeypatch.setenv('SAME_FACT_JUDGE_ENABLED', 'pilot')
        assert sfj.enabled('u1') is True
        assert sfj.enabled('u2') is False
        assert sfj.enabled() is False

    def test_explicit_zero_turns_off_the_pilot_too(self, monkeypatch):
        self._users(monkeypatch, {'u1': {'email': 'alixgrosbard@gmail.com'}})
        monkeypatch.setenv('SAME_FACT_JUDGE_ENABLED', '0')
        assert sfj.enabled('u1') is False

    def test_one_turns_on_everyone(self, monkeypatch):
        self._users(monkeypatch, {'u2': {'email': 'someone@example.com'}})
        monkeypatch.setenv('SAME_FACT_JUDGE_ENABLED', '1')
        assert sfj.enabled('u2') is True

    def test_unreadable_user_fails_closed_on_the_pilot(self, monkeypatch):
        self._users(monkeypatch, 'boom')
        monkeypatch.setenv('SAME_FACT_JUDGE_ENABLED', 'pilot')
        assert sfj.enabled('u1') is False

    def test_pilot_letter_reaches_the_judge(self, monkeypatch):
        self._users(monkeypatch, {'u1': {'email': 'alixgrosbard@gmail.com'}})
        a, b = _near_miss_pair()
        client = FakeJudge(_verdicts(('same', 'Orthodontist visit with Dr. Patel')))
        import llm_client
        monkeypatch.setattr(llm_client, 'make_check_client',
                            lambda *a, **k: client)
        parsed = _parsed([dict(a), dict(b)])
        od.finalize_one_brain_letter(
            parsed, BECKY, today_iso='2026-10-04',
            judge_ctx={'emails': [], 'user_id': 'u1'})
        assert client.prompts

    def test_scope_and_the_gate_cannot_drift(self, monkeypatch):
        """scope() is the only parser. Whatever it names, enabled() does
        that for the pilot account and for a stranger."""
        self._users(monkeypatch, {
            'u1': {'email': 'alixgrosbard@gmail.com'},
            'u2': {'email': 'someone@example.com'},
        })
        promise = {
            'off': (False, False),
            'fleet': (True, True),
            'pilot': (True, False),
        }
        vocab = [None, '1', 'true', 'yes', 'on', 'ON', ' 1 ',
                 '0', 'false', 'no', 'off', 'OFF',
                 '', '  ', 'pilot', 'banana', '2']
        for raw in vocab:
            if raw is None:
                monkeypatch.delenv('SAME_FACT_JUDGE_ENABLED', raising=False)
            else:
                monkeypatch.setenv('SAME_FACT_JUDGE_ENABLED', raw)
            mode = sfj.scope()
            assert mode in promise, raw
            assert (sfj.enabled('u1'), sfj.enabled('u2')) == promise[mode], raw


class TestJudgeCost:
    """One call per letter, priced before the pilot ships. No model call.
    Saved letters have no email body, so that replay is a floor. The fat
    prompt is the ceiling (every pair filled to the evidence cap, and the
    model using the whole output budget)."""

    def test_saved_letters_stay_under_two_cents(self):
        import letter_answer_key as lak
        letters = lak.load_letters()
        asked = []
        prices = []
        for letter in letters:
            events, actions = lak.render_rows(letter['rows'])
            rows = ([('event', e) for e in events]
                    + [('action', a) for a in actions])
            kids = [{'name': n} for n in (letter.get('kid_names') or [])]
            pairs = sfj.candidates(rows, kids)
            asked.append(len(pairs))
            if not pairs:
                prices.append(0.0)
                continue
            prompt, _hays = sfj.assemble_prompt(pairs, emails=[], roster=kids)
            prices.append(sfj.estimate_list_price(prompt, len(pairs)))
        assert max(asked) <= sfj.MAX_PAIRS
        assert max(prices) < 0.02, (max(asked), max(prices))
        # A letter with nothing close makes no call and costs nothing.
        assert 0.0 in prices

    def test_full_letter_ceiling_stays_under_five_cents(self):
        rows = []
        emails = []
        for i in range(sfj.MAX_PAIRS):
            a = {
                'title': 'Program visit ' + str(i),
                'date': '2026-10-16',
                'time': '9:30 AM',
                'child': 'Kid',
                'location': 'Room ' * 16,
                'description': 'Bring the form. ' * 12,
                'source_subject': 'Weekly update ' * 8,
                'gmail_id': 'ga%d' % i,
            }
            b = dict(a, title='Program appointment ' + str(i),
                     gmail_id='gb%d' % i)
            rows.append(('cross', a, b))
            emails.append({'gmail_id': a['gmail_id'],
                           'body': ('The visit is Friday at 9:30. ' * 80)})
            emails.append({'gmail_id': b['gmail_id'],
                           'body': ('Please confirm the appointment. ' * 80)})
        prompt, hays = sfj.assemble_prompt(
            rows, emails=emails, roster=[{'name': 'Kid'}])
        likely = sfj.estimate_list_price(prompt, len(rows))
        capped = sfj.estimate_list_price(prompt, len(rows), output_tokens=4096)
        assert likely < 0.02, likely
        assert capped < 0.05, (len(prompt), capped)
        # The quote haystack actually received the email excerpt.
        assert any(h for h in hays)
