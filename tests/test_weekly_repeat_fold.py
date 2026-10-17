"""The same row on more than one date (founder 2026-10-09: "a letter must
never say the same thing twice").

Every positive case is a pair that shipped in delivered Resend HTML on
2026-10-09; every negative case is a pair that must stay two rows.
Exact titles only: nothing here reads word overlap.
"""

from datetime import date, datetime

import pytest

import carry_forward
import clean_letter
import letter_fit
import letter_standard as ls
import row_hygiene as rh
from digest_sender import DigestSender


@pytest.fixture(autouse=True)
def _defaults(monkeypatch):
    for name in ('WEEKLY_REPEAT_FOLD', 'CLEAN_LETTER', 'TODO_CAP',
                 'TODO_LAYOUT_V2', 'ONE_BRAIN_FIT_LETTER',
                 'LETTER_STANDARD_ENFORCE'):
        monkeypatch.delenv(name, raising=False)


def _ev(title, day, eid=None, **kw):
    row = {'title': title, 'date': day}
    if eid:
        row['event_id'] = eid
    row.update(kw)
    return row


def _todo(task, due=None, aid=None, **kw):
    row = {'task': task}
    if due:
        row['deadline'] = due
    if aid:
        row['_action_id'] = aid
    row.update(kw)
    return row


def _soccer(day, eid):
    # Jen Himmel, 2026-10-09: five rows, Oct 11 to Nov 8.
    return _ev('Soccer Superstars: Sunday soccer', day, eid, time='10:30 AM',
               description='Private group class with Soccer Superstars; $45 per kid.')


# ------------------------------------------------------------ weekly series
class TestWeeklySeries:
    def test_five_sunday_soccer_rows_print_once(self):
        rows = [_soccer(d, f'e{i}') for i, d in enumerate(
            ('2026-10-11', '2026-10-18', '2026-10-25', '2026-11-01', '2026-11-08'))]
        kept, dropped = rh.collapse_weekly_series(rows)
        assert len(kept) == 1
        assert kept[0]['date'] == '2026-10-11'
        assert kept[0]['description'] == (
            'Private group class with Soccer Superstars; $45 per kid. '
            'Every Sunday through Nov 8.')
        assert [g['event_id'] for g, _k in dropped] == ['e1', 'e2', 'e3', 'e4']
        # The kept row is a copy: the stored row is never rewritten.
        assert rows[0]['description'].endswith('$45 per kid.')

    def test_series_last_stamp_extends_the_through_date(self):
        days = ('2026-10-11', '2026-10-18', '2026-10-25', '2026-11-01', '2026-11-08')
        rows = [_soccer(d, f'e{i}') for i, d in enumerate(days)]
        rows[0]['_series_last'] = '2026-12-13'
        kept, _dropped = rh.collapse_weekly_series(rows)
        assert len(kept) == 1
        assert kept[0]['description'].endswith('Every Sunday through Dec 13.')
        assert rows[0]['description'].endswith('$45 per kid.')

    def test_series_last_does_not_double_an_existing_through_note(self):
        days = ('2026-10-11', '2026-10-18', '2026-10-25', '2026-11-01', '2026-11-08')
        rows = [_ev('Soccer Superstars: Sunday soccer', d, f'e{i}', time='10:30 AM',
                    description='Private class. Every Sunday through Nov 8.')
                for i, d in enumerate(days)]
        rows[0]['_series_last'] = '2026-12-13'
        kept, _dropped = rh.collapse_weekly_series(rows)
        assert len(kept) == 1
        assert kept[0]['description'].count('through') == 1
        assert kept[0]['description'].count('Dec 13') == 1
        assert 'Nov 8' not in kept[0]['description']

    def test_a_missing_week_lists_the_dates(self):
        # Answer-key family-06: Oct 4, then Oct 18 and Oct 25 (no class Oct 11).
        rows = [_ev('Religious School: 7th grade Sunday session', d, f'e{i}',
                    time='9:30 AM', child='Arden')
                for i, d in enumerate(('2026-10-04', '2026-10-18', '2026-10-25'))]
        kept, dropped = rh.collapse_weekly_series(rows, ['Arden'])
        assert len(kept) == 1 and len(dropped) == 2
        assert kept[0]['description'] == 'Also Oct 18 and Oct 25.'

    def test_two_fridays(self):
        # Alix, 2026-10-09: the Friday Play Club today and next Friday.
        a = _ev('EC Thrive Committee Friday Play Club', '2026-10-09', 'e1',
                time='3:30 PM', location='Central Park',
                description='No sign-up; nut-free snacks to share are welcome.')
        b = dict(a, date='2026-10-16', event_id='e2')
        kept, dropped = rh.collapse_weekly_series([a, b])
        assert [r['date'] for r in kept] == ['2026-10-09']
        assert kept[0]['description'].endswith('welcome. Also Oct 16.')

    def test_different_time_stays_two(self):
        a = _soccer('2026-10-11', 'e1')
        b = dict(_soccer('2026-10-18', 'e2'), time='11:30 AM')
        kept, _ = rh.collapse_weekly_series([a, b])
        assert len(kept) == 2

    def test_a_week_with_its_own_detail_stays(self):
        a = _soccer('2026-10-11', 'e1')
        b = dict(_soccer('2026-10-18', 'e2'), description='Bring shin guards.')
        kept, _ = rh.collapse_weekly_series([a, b])
        assert len(kept) == 2

    def test_a_canceled_week_stays(self):
        a = _soccer('2026-10-11', 'e1')
        b = dict(_soccer('2026-10-18', 'e2'),
                 title='Soccer Superstars: Sunday soccer canceled')
        kept, _ = rh.collapse_weekly_series([a, b])
        assert len(kept) == 2

    def test_not_a_whole_number_of_weeks(self):
        a = _ev('Book fair', '2026-10-19', 'e1', time='3:00 PM')
        b = _ev('Book fair', '2026-10-21', 'e2', time='3:00 PM')
        kept, _ = rh.collapse_weekly_series([a, b])
        assert len(kept) == 2

    def test_two_kids_stay_two(self):
        a = _ev('Swim lesson', '2026-10-11', 'e1', time='9:00 AM', child='Jack')
        b = _ev('Swim lesson', '2026-10-18', 'e2', time='9:00 AM', child='Lucie')
        kept, _ = rh.collapse_weekly_series([a, b], ['Jack', 'Lucie'])
        assert len(kept) == 2

    def test_different_place_stays_two(self):
        a = _ev('Hoops 101', '2026-10-11', 'e1', time='9:00 AM', location='Greek Church')
        b = _ev('Hoops 101', '2026-10-18', 'e2', time='9:00 AM', location='PS 9 gym')
        kept, _ = rh.collapse_weekly_series([a, b])
        assert len(kept) == 2

    def test_published_calendar_and_curated_rows_are_left_alone(self):
        cal = [_ev('No school', d, None, _school_calendar=True)
               for d in ('2026-10-12', '2026-10-19')]
        kept, _ = rh.collapse_weekly_series(cal)
        assert len(kept) == 2
        cur = [_ev('Tutor', d, f'e{i}', time='4:00 PM',
                   source_sender='admin manual add')
               for i, d in enumerate(('2026-10-12', '2026-10-19'))]
        kept, _ = rh.collapse_weekly_series(cur)
        assert len(kept) == 2

    def test_a_must_know_later_week_keeps_its_row(self):
        a = _soccer('2026-10-11', 'e1')
        b = dict(_soccer('2026-10-18', 'e2'), _editorial_layer='must_know')
        kept, _ = rh.collapse_weekly_series([a, b])
        assert len(kept) == 2

    def test_switch_off_is_the_old_letter(self, monkeypatch):
        monkeypatch.setenv('WEEKLY_REPEAT_FOLD', '0')
        rows = [_soccer('2026-10-11', 'e1'), _soccer('2026-10-18', 'e2')]
        kept, dropped = rh.collapse_weekly_series(rows)
        assert kept == rows and dropped == []


# ------------------------------------------------------------ same to-do, two dates
class TestSameTodoTwoDates:
    def test_madeleine_rsvp_prints_once_with_both_dates(self):
        # Danielle Aaron, 2026-10-09: the invitation and its reminder.
        a = _todo("RSVP to Madeleine's 2nd Birthday Party", '2026-10-09', 'a1',
                  description='Catherine and Dave Zubricki invited Aaron Fish.')
        b = _todo("RSVP to Madeleine's 2nd birthday party", '2026-10-24', 'a2',
                  description='Catherine and Dave Zubricki are waiting for a yes, maybe, or no.')
        kept, dropped = rh.fold_same_todo_dates([a, b])
        assert len(kept) == 1
        assert kept[0]['deadline'] == '2026-10-09'
        assert kept[0]['description'] == (
            'Catherine and Dave Zubricki invited Aaron Fish. Also due Oct 24.')
        assert dropped[0][0] is b

    def test_different_to_dos_on_the_same_party_stay(self):
        a = _todo("RSVP to Madeleine's 2nd Birthday Party", '2026-10-09', 'a1')
        b = _todo("Buy a gift for Madeleine's 2nd Birthday Party", '2026-10-24', 'a2')
        kept, _ = rh.fold_same_todo_dates([a, b])
        assert len(kept) == 2

    def test_two_kids_stay_two(self):
        a = _todo('Return the permission slip', '2026-10-09', 'a1', child='Jack')
        b = _todo('Return the permission slip', '2026-10-13', 'a2', child='Lucie')
        kept, _ = rh.fold_same_todo_dates([a, b], ['Jack', 'Lucie'])
        assert len(kept) == 2

    def test_asked_again_and_looks_done_stay_their_own_row(self):
        a = _todo('RSVP for the open house', '2026-10-09', 'a1')
        b = _todo('RSVP for the open house', '2026-10-13', 'a2', _asked_again=True)
        kept, _ = rh.fold_same_todo_dates([a, b])
        assert len(kept) == 2
        c = _todo('RSVP for the open house', '2026-10-13', 'a3', _looks_done=True)
        kept, _ = rh.fold_same_todo_dates([a, c])
        assert len(kept) == 2

    def test_undated_twin_folds_into_the_dated_one(self):
        a = _todo('Pay the field trip fee', '2026-10-14', 'a1')
        b = _todo('Pay the field trip fee', None, 'a2')
        kept, _ = rh.fold_same_todo_dates([a, b])
        assert [r['_action_id'] for r in kept] == ['a1']
        assert 'Also due' not in (kept[0].get('description') or '')

    def test_must_know_twin_makes_the_kept_row_must_know(self):
        a = _todo('Submit the health form', '2026-10-09', 'a1')
        b = _todo('Submit the health form', '2026-10-13', 'a2',
                  _editorial_layer='must_know')
        kept, _ = rh.fold_same_todo_dates([a, b])
        assert kept[0]['_editorial_layer'] == 'must_know'


# ------------------------------------------------------------ the renderer
def test_one_fact_one_row_runs_both_passes():
    events = [_soccer('2026-10-11', 'e1'), _soccer('2026-10-18', 'e2')]
    actions = [_todo('RSVP to the party', '2026-10-09', 'a1'),
               _todo('RSVP to the party', '2026-10-24', 'a2')]
    ev, ac, dropped = ls.one_fact_one_row(events, actions)
    assert len(ev) == 1 and len(ac) == 1 and len(dropped) == 2


def _sender():
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 10, 9, 7, 0)
    sender._evening_letter_active_cache = False
    sender._cached_user_email = 'parent@example.com'
    return sender


def test_later_weeks_are_held_for_carry_forward_and_never_mailed():
    data = {'_one_brain_two_layer': True,
            'events': [_soccer(d, f'e{i}') for i, d in enumerate(
                ('2026-10-11', '2026-10-18', '2026-10-25'))],
            'action_items': []}
    html = _sender()._generate_html_v2_one_brain(data, 10)
    assert html.count('class="dn-row-title">Soccer Superstars: Sunday soccer') == 1
    assert 'Every Sunday through Oct 25.' in html
    # Stored letter lists the later weeks so carry_forward brings them back.
    assert clean_letter.held_event_ids(html) == ['e1', 'e2']
    # The mailed bytes never carry that list.
    assert 'dn-clean-held' not in letter_fit.mailed_html(html)
