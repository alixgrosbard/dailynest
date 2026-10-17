"""Letter fixes for every family (founder 2026-10-06, off Alix's Oct 5 letter).

1. An undated event that is the same fact as a dated row folds into the dated
   row, and an undated school closure folds into (or takes the dates of) the
   published-calendar row: "we should know those dates."
2. The "Date to confirm" heading is gone from the ordinary one-brain letter.
   Whatever is still undated prints at the end of the events in the ordinary
   full row. It is never dropped.
3. A prep to-do linked to a later event whose OWN deadline is today, tomorrow
   or overdue within the three-day grace prints as a dated To do, not only as
   the gray line.

None of this is gated on the clean letter, which is off for everyone.
"""

import re
from datetime import date, datetime

import pytest

import clean_letter
import row_hygiene as rh
import letter_standard as ls
from digest_sender import DigestSender

STRANGER = 'parent@example.com'
SCHOOL = 'Ethical Culture Fieldston School'
KIDS = ['Jack', 'Lucie']


class FakeDb:
    def __init__(self, stored=None, children=None):
        self.stored = stored or []
        self.children = children if children is not None else [
            {'name': 'Jack', 'school': SCHOOL},
            {'name': 'Lucie', 'school': SCHOOL}]
        self.calendar_reads = 0

    def get_user_children(self, _uid):
        return self.children

    def get_user(self, _uid):
        return {'email': STRANGER, 'timezone': 'America/New_York',
                'digest_time': '07:00'}

    def get_school_calendar_events_for_user(self, _uid, start=None, end=None,
                                            kinds=None):
        self.calendar_reads += 1
        return list(self.stored)

    def __getattr__(self, _name):
        return lambda *a, **k: None


@pytest.fixture(autouse=True)
def _defaults(monkeypatch):
    for name in ('CLEAN_LETTER', 'CLEAN_LETTER_ACCOUNTS', 'UNDATED_FOLD',
                 'TODO_CAP', 'TODO_CAP_COUNT', 'TODO_LAYOUT_V2',
                 'SCHEDULE_CHANGE_FIRST', 'ONE_BRAIN_FIT_LETTER',
                 'LETTER_STANDARD_ENFORCE'):
        monkeypatch.delenv(name, raising=False)


def _sender(db=None, hour=7, day=(2026, 10, 5)):
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=db or FakeDb(), user_id='u1')
    sender._v2_local_now_cache = datetime(*day, hour, 0)
    sender._evening_letter_active_cache = hour >= 15
    sender._cached_user_email = STRANGER
    return sender


def _ev(title, day=None, eid=None, **kw):
    row = {'title': title}
    if day:
        row['date'] = day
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


def _data(events=(), actions=()):
    return {'_one_brain_two_layer': True, 'events': list(events),
            'action_items': list(actions)}


def _sections(sender, data):
    return sender._one_brain_chronological_sections(data)


def _titles(sections, heading=None):
    out = []
    for name, rows in sections:
        if heading is None or name == heading:
            out.extend(str(item.get('title') or item.get('task'))
                       for _kind, item in rows)
    return out


def _headings(sections):
    return [name for name, _rows in sections]


def _render(sender, data):
    html = sender._generate_html_v2_one_brain(data, 10)
    text = sender._generate_text_one_brain(data)
    return html, text


# ---------------------------------------------------- the comparator itself
DATED = {'title': 'Ethical Culture Fieldston School: Halloween Costume Swap',
         'date': '2026-10-05', 'time': '8:25 AM'}
# The live row carries who sent it; "EC" is Ethical Culture only when a row
# says so (the school's own sender domain here), never on the name alone.
UNDATED = {'title': 'EC Halloween Costume Swap', 'time': '8:25 AM',
           'source_sender': 'Green Committee <news@ecfs.org>'}
UNDATED_BARE = {'title': 'EC Halloween Costume Swap', 'time': '8:25 AM'}


def _twin(und, dated, kids=KIDS, orgs=(SCHOOL,)):
    return rh.undated_twin_of_dated(und, dated, 'event', kids, list(orgs))


def test_the_costume_swap_pair_is_one_fact():
    assert _twin(UNDATED, DATED)
    assert _twin(UNDATED, dict(DATED, title='Fieldston EC: Halloween Costume Swap'))
    assert _twin(UNDATED, dict(DATED, title='EC Halloween Costume Swap'))
    # the initials alone, with nothing in the row to say which "EC", are
    # unresolved: two rows
    assert not _twin(UNDATED_BARE, DATED)


def test_the_comparator_stays_narrow():
    # a clock that disagrees is another occurrence
    assert not _twin(UNDATED, dict(DATED, time='3:00 PM'))
    # a status word on one side only
    assert not _twin(UNDATED, dict(DATED, title=DATED['title'] + ' canceled'))
    # another organisation
    assert not _twin(UNDATED, dict(DATED, title='Riverdale: Halloween Costume Swap'))
    assert not _twin({'title': 'PTA Halloween Costume Swap'}, DATED)
    # fewer than three words, nothing to prove it
    assert not _twin({'title': 'Costume Swap'}, DATED)
    # what the dated row adds is another fact
    assert not _twin({'title': 'Piano Lesson Tuesday Practice'},
                     {'title': 'Piano Lesson Tuesday Practice Recital',
                      'date': '2026-10-05'})
    # a dated row is never the undated one; two dated rows are not this rule
    assert not _twin(DATED, UNDATED)
    assert not _twin(dict(UNDATED, date='2026-10-06'), DATED)
    # two named kids
    assert not _twin(dict(UNDATED, child='Jack'), dict(DATED, child='Lucie'))


def test_the_comparator_is_events_only():
    assert not rh.undated_twin_of_dated(
        {'task': 'Send the Halloween costume swap form'},
        {'task': 'Send the Halloween costume swap form', 'deadline': '2026-10-05'},
        'action', KIDS, [SCHOOL])


# ---------------------------------------------------------- the letter
def test_undated_copy_of_a_dated_event_prints_once_with_the_longer_detail():
    data = _data([
        _ev('Ethical Culture Fieldston School: Halloween Costume Swap',
            '2026-10-06', 'e1', time='8:25 AM', description='Room 104.'),
        _ev('EC Halloween Costume Swap', None, 'e2', time='8:25 AM',
            source_sender='news@ecfs.org',
            description='Green Committee invites all EC families to shop.'),
    ])
    sections = _sections(_sender(), data)
    assert _titles(sections) == [
        'Ethical Culture Fieldston School: Halloween Costume Swap']
    kept = sections[0][1][0][1]
    assert 'Room 104.' in kept['description']
    assert 'Green Committee invites all EC families to shop.' in kept['description']
    html, text = _render(_sender(), data)
    assert html.count('data-dn-one-brain-row="1"') == 1
    assert 'Date to confirm' not in html
    assert 'DATE TO CONFIRM' not in text


def test_identical_title_undated_beside_dated_folds():
    data = _data([
        _ev('EC Halloween Costume Swap', '2026-10-05', 'e1', time='8:25 AM'),
        _ev('EC Halloween Costume Swap', None, 'e2', time='8:25 AM'),
    ])
    assert _titles(_sections(_sender(), data)) == ['EC Halloween Costume Swap']


def test_an_undated_row_matching_two_different_days_is_left_alone():
    data = _data([
        _ev('Fieldston EC: Halloween Costume Swap', '2026-10-06', 'e1'),
        # Not a whole week apart: a weekly repeat would print once
        # (row_hygiene.collapse_weekly_series), which is not this test.
        _ev('Fieldston EC: Halloween Costume Swap', '2026-10-08', 'e3'),
        _ev('EC Halloween Costume Swap', None, 'e2'),
    ])
    titles = _titles(_sections(_sender(), data))
    assert len(titles) == 3          # nothing dropped, nothing guessed


def test_an_undated_row_with_no_twin_still_prints_in_full_without_a_heading():
    data = _data(
        [_ev('Soccer practice', '2026-10-05', 'e1', time='4:00 PM'),
         _ev('Picture day', '2026-10-08', 'e2'),
         _ev('Mystery thing', None, 'e9', description='Somebody mentioned it.')],
        [_todo('Return library books', '2026-10-09', 'a1')])
    sender = _sender()
    sections = _sections(sender, data)
    assert 'Date to confirm' not in _headings(sections)
    assert 'Mystery thing' in _titles(sections)
    # at the end of the events, before the To do list
    names = _headings(sections)
    assert names[-1] == 'To do'
    assert _titles(sections, names[-2])[-1] == 'Mystery thing'
    html, text = _render(_sender(), data)
    assert 'Mystery thing' in html and 'Mystery thing' in text
    assert 'Date to confirm' not in html
    assert 'DATE TO CONFIRM' not in text
    row = [r for r in re.split(r'(?=<table class="dn-row")', html)
           if 'Mystery thing' in r][0]
    assert 'data-dn-compact' not in row      # today's normal full row


def test_a_letter_of_only_undated_rows_still_prints_them():
    data = _data([_ev('Mystery thing', None, 'e9'),
                  _ev('Another unknown', None, 'e8')])
    sections = _sections(_sender(), data)
    assert sorted(_titles(sections)) == ['Another unknown', 'Mystery thing']
    assert 'Date to confirm' not in _headings(sections)


def test_kill_switch_restores_the_old_heading(monkeypatch):
    monkeypatch.setenv('UNDATED_FOLD', '0')
    data = _data([
        _ev('EC Halloween Costume Swap', '2026-10-05', 'e1', time='8:25 AM'),
        _ev('EC Halloween Costume Swap', None, 'e2', time='8:25 AM'),
    ])
    sections = _sections(_sender(), data)
    assert 'Date to confirm' in _headings(sections)
    assert _titles(sections).count('EC Halloween Costume Swap') == 2


# ------------------------------------------------------------ the closure
def _recess_row():
    return _ev('Fall Recess - school closed', None, 'e5',
               child='Jack,Lucie',
               description='Ethical Culture Fieldston School · School closed '
                           'through 11/29; classes resume Monday 11/30.')


def _calendar_row():
    return _ev('Fall Recess - school closed', '2026-11-25', None,
               end_date='2026-11-29', child='Jack,Lucie',
               location=SCHOOL, source='school_calendar',
               description='Published school calendar',
               _school_calendar=True, _school_calendar_kind='no_school',
               _school_calendar_key='ecfs.org',
               _school_calendar_children=['Jack', 'Lucie'])


def test_undated_closure_folds_into_the_calendar_row_in_the_letter():
    data = _data([
        _ev('Picture day', '2026-10-08', 'e2'), _recess_row(),
        _calendar_row()])
    sender = _sender(day=(2026, 11, 20))
    sections = _sections(sender, data)
    titles = _titles(sections)
    assert titles.count('Fall Recess - school closed') == 1
    row = [i for _h, rows in sections for _k, i in rows
           if i.get('title') == 'Fall Recess - school closed'][0]
    assert row['date'] == '2026-11-25' and row['end_date'] == '2026-11-29'


def test_undated_closure_beyond_the_window_leaves_with_its_calendar_row():
    # the calendar row is 50 days out: outside a 30-day window like any
    # dated closure, so the undated twin is simply outside the letter too
    events = [_ev('Picture day %d' % n, '2026-10-%02d' % (6 + n), 'x%d' % n)
              for n in range(12)]
    data = _data(events + [_recess_row(), _calendar_row()])
    sections = _sections(_sender(), data)
    assert not any('Fall Recess' in t for t in _titles(sections))


def test_undated_closure_takes_the_dates_from_the_stored_calendar():
    stored = [{'date': '2026-11-25', 'end_date': '2026-11-29',
               'title': 'Fall Recess - school closed', 'kind': 'no_school',
               'school_key': 'ecfs.org', 'school_name': SCHOOL}]
    db = FakeDb(stored=stored)
    data = _data([_ev('Picture day', '2026-10-08', 'e2'), _recess_row()])
    sender = _sender(db, day=(2026, 11, 20))
    sections = _sections(sender, data)
    row = [i for _h, rows in sections for _k, i in rows
           if 'Fall Recess' in str(i.get('title'))]
    assert len(row) == 1
    assert row[0]['date'] == '2026-11-25' and row[0]['end_date'] == '2026-11-29'
    assert 'Date to confirm' not in _headings(sections)
    # one store read per sender, however many surfaces ask
    _render(sender, data)
    assert db.calendar_reads == 1


def test_a_date_is_never_guessed_from_the_closures_own_words():
    # "through 11/29" is an end date only; no calendar means it stays undated
    data = _data([_ev('Picture day', '2026-10-08', 'e2'), _recess_row()])
    sections = _sections(_sender(FakeDb()), data)
    row = [i for _h, rows in sections for _k, i in rows
           if 'Fall Recess' in str(i.get('title'))]
    assert len(row) == 1
    assert not row[0].get('date')
    assert 'Date to confirm' not in _headings(sections)


def test_another_schools_calendar_row_does_not_fold_the_closure():
    other = dict(_calendar_row(), _school_calendar_key='riverdale',
                 location='Riverdale Country School')
    db = FakeDb(children=[{'name': 'Jack', 'school': SCHOOL}])
    data = _data([_recess_row(), other])
    titles = _titles(_sections(_sender(db, day=(2026, 11, 20)), data))
    assert titles.count('Fall Recess - school closed') == 2


# ----------------------------------------------------- the urgent prep fix
def _costume_data(event_day, deadline):
    return _data(
        [_ev('Fall Play', event_day, 'e1', time='7:00 PM')],
        [_todo('Bring a costume for the Fall Play', deadline, 'a1',
               related_event_title='Fall Play')])


def _gray(sections):
    return ' '.join(str(i.get('_context_line') or '')
                    for _h, rows in sections for k, i in rows if k == 'event')


def test_urgent_prep_todo_prints_as_a_dated_to_do_in_the_ordinary_letter():
    sections = _sections(_sender(), _costume_data('2026-10-10', '2026-10-05'))
    todo = _titles(sections, 'To do')
    assert 'Bring a costume for the Fall Play' in todo
    # in one place only: not also the gray line under the event
    assert 'costume' not in _gray(sections)


@pytest.mark.parametrize('deadline', ['2026-10-05', '2026-10-06', '2026-10-03'])
def test_due_today_tomorrow_or_just_overdue_prints_as_a_to_do(deadline):
    sections = _sections(_sender(), _costume_data('2026-10-10', deadline))
    assert 'Bring a costume for the Fall Play' in _titles(sections, 'To do')


def test_a_prep_todo_not_yet_urgent_or_not_earlier_stays_the_gray_line():
    for event_day, deadline in (('2026-10-10', '2026-10-08'),   # not urgent yet
                                ('2026-10-06', '2026-10-06')):  # same day
        sections = _sections(_sender(), _costume_data(event_day, deadline))
        assert 'Bring a costume for the Fall Play' not in _titles(sections, 'To do')
        assert 'costume' in _gray(sections)


def test_overdue_beyond_the_grace_is_not_resurrected():
    assert not __import__('todo_cap').prep_needs_own_row(
        {'deadline': '2026-10-01'}, {'date': '2026-10-10'}, date(2026, 10, 5))


def test_the_clean_letter_is_off_for_everyone():
    assert clean_letter.ALLOWLIST == frozenset()
    assert not clean_letter.enabled_for('alixgrosbard@gmail.com')


def test_the_one_fact_pass_the_answer_key_runs_folds_the_pair():
    events = [dict(DATED, event_id='d'), dict(UNDATED, event_id='u')]
    kept, _actions, dropped = ls.one_fact_one_row(events, [], KIDS, [SCHOOL])
    assert [e['event_id'] for e in kept] == ['d']
    assert [(g['event_id'], k['event_id']) for g, k in dropped] == [('u', 'd')]


# ================================================== Astra's review of PR 612
# 2. The undated matcher meets the same guards as every other fold.
def test_different_explicit_sender_domains_are_two_senders():
    dated = dict(DATED, source_sender='office@ecfs.org')
    other = dict(UNDATED, source_sender='news@eastcoastacademy.org')
    assert not _twin(other, dated)
    # the same domain is the same sender
    assert _twin(dict(UNDATED, source_sender='news@ecfs.org'), dated)
    assert _twin(UNDATED, dated)
    # an absent domain is no evidence either way: it neither conflicts nor
    # proves, so the row's own words have to say which school it is
    assert not _twin(UNDATED_BARE, dated)
    assert _twin(dict(UNDATED_BARE, description='All Ethical Culture families.'),
                 dated)
    # a domain that is not the school's, with nothing on the other row to
    # match it, proves nothing
    assert not _twin(dict(UNDATED, source_sender='news@eastcoastacademy.org'),
                     DATED)


def test_the_undated_leading_initials_row_needs_the_same_identity():
    # "EC" naming another school in its own detail is not Ethical Culture.
    other = dict(UNDATED, description='East Coast Academy parents are invited.')
    assert not _twin(other, DATED)
    # a family that never registered the school gets no proof from initials
    assert not _twin(UNDATED, DATED, orgs=())
    # ...unless the same email says both
    assert _twin(dict(UNDATED, gmail_id='g1'), dict(DATED, gmail_id='g1'),
                 orgs=())
    # ...and a shared email never beats another school named in either case
    assert not _twin(dict(other, gmail_id='g1'), dict(DATED, gmail_id='g1'),
                     orgs=())
    lower = dict(UNDATED_BARE, description='east coast academy parents',
                 gmail_id='g1')
    assert not _twin(lower, dict(DATED, gmail_id='g1'))


def test_two_same_day_candidates_mean_no_fold():
    morning = _ev('Ethical Culture Fieldston School: Halloween Costume Swap',
                  '2026-10-06', 'e1', time='8:25 AM')
    afternoon = _ev('Ethical Culture Fieldston School: Halloween Costume Swap',
                    '2026-10-06', 'e3', time='3:30 PM')
    und = _ev('EC Halloween Costume Swap', None, 'e2')
    kept, pairs = ls.fold_undated_into_dated([morning, afternoon, und],
                                             KIDS, [SCHOOL])
    assert len(kept) == 3 and not pairs
    # a clock on the undated row picks ONE occurrence, so it may fold
    timed = _ev('EC Halloween Costume Swap', None, 'e4', time='8:25 AM',
                source_sender='news@ecfs.org')
    kept, pairs = ls.fold_undated_into_dated([morning, afternoon, timed],
                                             KIDS, [SCHOOL])
    assert [e['event_id'] for e in kept] == ['e1', 'e3']
    assert [(g['event_id'], k['event_id']) for g, k in pairs] == [('e4', 'e1')]


def test_two_same_day_candidates_in_the_letter_keep_the_undated_row():
    data = _data([
        _ev('Ethical Culture Fieldston School: Halloween Costume Swap',
            '2026-10-06', 'e1', time='8:25 AM'),
        _ev('Ethical Culture Fieldston School: Halloween Costume Swap',
            '2026-10-06', 'e3', time='3:30 PM'),
        _ev('EC Halloween Costume Swap', None, 'e2'),
    ])
    sections = _sections(_sender(), data)
    assert len(_titles(sections)) == 3
    assert _titles(sections, 'Also mentioned') == ['EC Halloween Costume Swap']


# 3. The calendar resolution respects a last day the row already states.
def _recess_with(description, **kw):
    return _ev('Fall Recess - school closed', None, 'e5',
               child='Jack,Lucie', description=description, **kw)


def test_a_stated_last_day_that_disagrees_with_the_calendar_stays_undated():
    # "through 11/29" against a calendar span that ends 11/27
    cal = dict(_calendar_row(), end_date='2026-11-27')
    row = _recess_with('Ethical Culture Fieldston School · School closed '
                       'through 11/29; classes resume Monday 11/30.')
    data = _data([_ev('Picture day', '2026-10-08', 'e2'), row, cal])
    sections = _sections(_sender(day=(2026, 11, 20)), data)
    titles = _titles(sections)
    assert titles.count('Fall Recess - school closed') == 2
    undated = [i for _h, rows in sections for _k, i in rows
               if i.get('event_id') == 'e5'][0]
    assert not undated.get('date')
    assert 'through 11/29' in undated['description']
    assert undated['description'].endswith('resume Monday 11/30.')
    assert 'Also mentioned' in _headings(sections)


def test_a_stated_end_date_field_must_match_the_calendar_too():
    stored = [{'date': '2026-11-25', 'end_date': '2026-11-27',
               'title': 'Fall Recess - school closed', 'kind': 'no_school',
               'school_key': 'ecfs.org', 'school_name': SCHOOL}]
    row = _recess_with('School closed.', end_date='2026-11-29')
    sections = _sections(_sender(FakeDb(stored=stored), day=(2026, 11, 20)),
                         _data([_ev('Picture day', '2026-10-08', 'e2'), row]))
    got = [i for _h, rows in sections for _k, i in rows
           if i.get('event_id') == 'e5'][0]
    assert not got.get('date')                     # no dates taken
    assert got['end_date'] == '2026-11-29'         # its own end untouched


def test_a_stated_last_day_that_agrees_still_takes_the_calendar_dates():
    stored = [{'date': '2026-11-25', 'end_date': '2026-11-29',
               'title': 'Fall Recess - school closed', 'kind': 'no_school',
               'school_key': 'ecfs.org', 'school_name': SCHOOL}]
    sections = _sections(_sender(FakeDb(stored=stored), day=(2026, 11, 20)),
                         _data([_ev('Picture day', '2026-10-08', 'e2'),
                                _recess_row()]))
    got = [i for _h, rows in sections for _k, i in rows
           if 'Fall Recess' in str(i.get('title'))][0]
    assert got['date'] == '2026-11-25' and got['end_date'] == '2026-11-29'


def test_the_end_is_read_with_the_date_reader_not_a_word_pattern():
    assert ls._stated_last_days(
        {'description': 'closed through 11/29'}, '2026-11-25') == {'2026-11-29'}
    assert ls._stated_last_days(
        {'description': 'Closed Nov 25-29'}, '2026-11-25') == {'2026-11-29'}
    # a resume day is not an end
    assert ls._stated_last_days(
        {'description': 'classes resume Monday 11/30'}, '2026-11-25') == set()
    assert ls._stated_last_days({'description': 'School closed'},
                                '2026-11-25') == set()


def test_extra_detail_survives_when_the_closure_folds_into_the_calendar_row():
    row = _recess_with('Ethical Culture Fieldston School · School closed '
                       'through 11/29. Aftercare remains open until 6 PM.')
    data = _data([_ev('Picture day', '2026-10-08', 'e2'), row,
                  _calendar_row()])
    sections = _sections(_sender(day=(2026, 11, 20)), data)
    rows = [i for _h, rws in sections for _k, i in rws
            if 'Fall Recess' in str(i.get('title'))]
    assert len(rows) == 1
    assert rows[0]['date'] == '2026-11-25'
    assert 'Aftercare remains open until 6 PM' in rows[0]['description']
    html, text = _render(_sender(day=(2026, 11, 20)), data)
    assert 'Aftercare remains open until 6 PM' in html
    assert 'Aftercare remains open until 6 PM' in text


# 4. A row with no day sits in its own neutral group, not under a time.
def _undated_letter():
    return _data(
        [_ev('Soccer practice', '2026-10-05', 'e1', time='4:00 PM'),
         _ev('Picture day', '2026-10-08', 'e2'),
         _ev('Book fair', '2026-11-20', 'e3'),            # a far row
         _ev('Mystery thing', None, 'e9', description='Somebody mentioned it.')],
        [_todo('Return library books', '2026-10-09', 'a1')])


def test_undated_rows_have_their_own_group_before_the_to_do_list():
    sections = _sections(_sender(), _undated_letter())
    names = _headings(sections)
    assert names[-2:] == ['Also mentioned', 'To do']
    assert _titles(sections, 'Also mentioned') == ['Mystery thing']
    for heading in ('Later', 'Further out', 'Today', 'Tomorrow'):
        assert 'Mystery thing' not in _titles(sections, heading)
    assert 'Date to confirm' not in names


def test_the_also_mentioned_group_prints_in_html_and_text_as_full_rows():
    sender = _sender()
    html, text = _render(sender, _undated_letter())
    assert html.count('Also mentioned') == 1
    assert 'Date to confirm' not in html and 'DATE TO CONFIRM' not in text
    assert 'ALSO MENTIONED' in text
    assert text.index('ALSO MENTIONED') < text.index('Mystery thing')
    assert text.index('Mystery thing') < text.index('TO DO')
    row = [r for r in re.split(r'(?=<table class="dn-row")', html)
           if 'Mystery thing' in r][0]
    assert 'data-dn-compact' not in row
    assert 'Somebody mentioned it.' in row
    # the group heading comes after every dated group and before To do
    assert html.index('Also mentioned') < html.index('Return library books')
    assert html.index('Soccer practice') < html.index('Also mentioned')


def test_a_letter_with_no_far_rows_still_groups_undated_rows_neutrally():
    data = _data([_ev('Mystery thing', None, 'e9'),
                  _ev('Soccer practice', '2026-10-05', 'e1', time='4:00 PM')])
    assert _headings(_sections(_sender(), data)) == ['Today', 'Also mentioned']
