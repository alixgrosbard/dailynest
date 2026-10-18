"""Every date in a letter gets a second read against its own email before
it sends (date_second_read.py).

The positive cases are the morning note's wrong-date examples for Oct 14,
2026, read off the delivered letters and the original emails behind them
(jkorver79's Pace Academy newsletter and Tsunami Volleyball dates email,
joshmohrer's field hockey roster). The sentences are the emails' own.
Every negative case is a verdict the code must refuse however confident
the reader sounds: a quote not in the email, a date not in the quote, a
quote that also states the current day (two occurrences), a to-do's time,
a generic line, a parent-set row, a published-calendar row.
"""
import json
from datetime import date
from types import SimpleNamespace

import pytest

import date_second_read as dsr


@pytest.fixture(autouse=True)
def _acting(monkeypatch):
    monkeypatch.delenv('DATE_SECOND_READ', raising=False)


class _Reply:
    def __init__(self, text):
        self.content = [SimpleNamespace(type='text', text=text)]
        self.usage = None


class FakeReader:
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


def _rows(*items):
    return {'rows': list(items)}


LETTER_DAY = date(2026, 10, 14)

PACE = {
    'gmail_id': 'pace1', 'date': 'Fri, 09 Oct 2026 16:00:15 -0400',
    'sender': 'Mr. Barnhart and Mrs. Gold <noreply@paceacademyorg.myenotice.com>',
    'subject': 'Barnhart/Gold Newsletter, Week of Oct 5',
    'body': ("CALENDAR EVENTS\n"
             "Monday, Oct. 12 - Tuesday, Oct.13 - No School Fall Break\n"
             "Friday, Oct. 16 - Fall Fair Bake Sale; End of first quarter\n"
             "Wednesday, Oct. 21 - Pops and PJs\n"
             "Thursday, Oct. 22 - First-quarter Report Cards posted\n"
             "Friday, Oct. 23 - Parent/Teacher Conferences\n"
             "Monday, Oct. 26 - Thursday, Oct. 29 - ERB Testing for Grades 2-5\n"
             "Friday, Oct. 30 - 1:45 p.m. Grades 1-4 Halloween Parties\n"
             "Monday, Nov. 2 - No School: LS In-Service Day for Teachers\n"
             "Thursday-Friday, Nov. 5-6 - Camp Mikell Overnight Trip\n"),
}

TSUNAMI = {
    'gmail_id': 'tsu1', 'date': 'Fri, 25 Sep 2026 12:28:19 -0400',
    'sender': 'Jeff McClellan <jeff@tsunamivolleyball.com>',
    'subject': 'Metro locations Important dates',
    'body': ("We've sent several dates in various emails. I wanted to consolidate them.\n"
             "- October 18-19 First official practice dates for all 10U-14U teams. "
             "See your team's webpage for the exact practice schedule.\n"
             "- October 24 Bootcamp for 13U-14U Elite teams\n"
             "- October 25 Bootcamp for 11U-12U Elite teams\n"
             "- November 1-2 First official practice dates for all 15U-18U practices.\n"
             "- November 8 Bootcamp for 15U-18U Elite teams\n"
             "- November 9 Recruiting clinic for all 15U-18U. 9pm via Zoom.\n"),
}

HOCKEY = {
    'gmail_id': 'fh1', 'date': 'Fri, 02 Oct 2026 19:00:00 -0400',
    'sender': 'Diane Toth <dtoth@ecfs.org>', 'subject': '7th FH roster for week of 10/5',
    'body': ("Here is the roster for the 7th grade Fh game on Tuesday Oct 6. There is "
             "only one game this week. I will send the remaining game rosters out after "
             "the Oct 12 long weekend. The next game for us is Oct 22, so there's a lot "
             "of time for players to work on skills.\n"),
}


def _run(parsed, emails, answer, **kw):
    reader = FakeReader(answer)
    out = dsr.read_letter(parsed, emails, letter_day=LETTER_DAY,
                          client=reader, model='fake', **kw)
    return out, reader


def _would_move(out, day):
    """A date MOVE proven by the rules is watched, not applied (issue 672,
    Oct 18): the move shows up in the watched list with its target day."""
    return any(w[3] == day and w[4].startswith('correct_date')
               for w in out['watched'])


# ------------------------------------------------------------ the examples

def test_erb_testing_gains_its_last_day():
    row = {'title': 'Pace Academy: ERB Testing for Grades 2-5', 'date': '2026-10-26',
           'gmail_id': 'pace1', 'description': 'ERB testing window for grades 2-5.'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [PACE], _rows(
        {'idx': 1, 'verdict': 'missing_end', 'end_date': '2026-10-29',
         'quote': 'Monday, Oct. 26 - Thursday, Oct. 29 - ERB Testing for Grades 2-5'}))
    assert row['date'] == '2026-10-26'
    assert row['end_date'] == '2026-10-29'
    assert out['applied'] == 1
    assert out['changes'][0][0] == 'event'


def test_camp_mikell_two_day_trip_written_as_nov_5_6():
    row = {'title': 'Pace Academy: Camp Mikell Field Trip', 'date': '2026-11-05',
           'gmail_id': 'pace1', 'child': 'Koen'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [PACE], _rows(
        {'idx': 1, 'verdict': 'missing_end', 'end_date': '2026-11-06',
         'quote': 'Thursday-Friday, Nov. 5-6 - Camp Mikell Overnight Trip'}))
    assert row['end_date'] == '2026-11-06'
    assert row['date'] == '2026-11-05'


def test_elite_bootcamp_copy_on_nov_3_is_a_proven_move_but_only_watched():
    # Issue 672 (Oct 18): a date MOVE is verified and logged, never applied,
    # until a replay of delivered letters shows zero wrong moves.
    row = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp', 'date': '2026-11-03',
           'gmail_id': 'tsu1', 'description': '13U-14U Elite bootcamp.',
           '_carried_id': 'ev-9'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [TSUNAMI], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-24',
         'quote': 'October 24 Bootcamp for 13U-14U Elite teams'}))
    assert row['date'] == '2026-11-03'
    assert '_second_read' not in row
    assert row['_second_read_watched'] == 'correct_date'
    assert out['changes'] == [] and out['applied'] == 0
    assert out['watched'][0][2:4] == ('2026-11-03', '2026-10-24')
    assert out['watched'][0][4].startswith('correct_date: date stated')


def test_detail_line_naming_a_day_the_email_never_gave_is_dropped():
    row = {'title': 'Tsunami Cobb: first official practice', 'date': '2026-10-18',
           'gmail_id': 'tsu1',
           'description': '14U-and-under Sunday teams; non-Sunday teams start Oct 19 or 20.'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [TSUNAMI], _rows(
        {'idx': 1, 'verdict': 'unsupported_detail',
         'sentence': 'non-Sunday teams start Oct 19 or 20.'}))
    # Proven (the email says Oct 18-19, never 20) but WATCHED, not applied
    # (issue 672): the detail stays exactly as written.
    assert row['date'] == '2026-10-18'
    assert row['title'] == 'Tsunami Cobb: first official practice'
    assert 'Oct 19 or 20' in row['description']
    assert row['_second_read_watched'] == 'drop_detail'
    assert out['watched'][0][4] == 'drop_detail: day the email never gave'


def test_stale_this_week_from_a_two_week_old_email_is_dropped():
    row = {'title': 'ECFS 7th Grade Field Hockey game', 'date': '2026-10-22',
           'gmail_id': 'fh1', 'child': 'Lily',
           'description': "Next contest after this week's single game."}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [HOCKEY], _rows(
        {'idx': 1, 'verdict': 'unsupported_detail',
         'sentence': "Next contest after this week's single game."}))
    assert row['date'] == '2026-10-22'
    assert row['description'] == "Next contest after this week's single game."
    assert out['watched'][0][4] == 'drop_detail: stale relative phrase'
    assert out['changes'] == []


def test_this_week_in_a_fresh_email_stays():
    fresh = dict(HOCKEY, date='Tue, 13 Oct 2026 19:00:00 -0400')
    row = {'title': 'ECFS 7th Grade Field Hockey game', 'date': '2026-10-22',
           'gmail_id': 'fh1', 'description': "Next contest after this week's single game."}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [fresh], _rows(
        {'idx': 1, 'verdict': 'unsupported_detail',
         'sentence': "Next contest after this week's single game."}))
    assert row['description'].startswith('Next contest')
    assert out['withheld'] == 1


def test_missing_time_is_filled_from_the_email():
    em = dict(PACE, body=PACE['body'] + "\nThe Halloween Parade begins at 11:00 AM on the front lawn.\n")
    row = {'title': 'Pace Academy: Halloween Parade', 'date': '2026-10-30',
           'gmail_id': 'pace1', 'time': ''}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '11:00 AM',
         'quote': 'The Halloween Parade begins at 11:00 AM'}))
    assert row['time'] == '11:00 AM'


def test_wrong_time_corrected_when_the_quote_states_only_the_new_one():
    em = {'gmail_id': 'tail1', 'date': 'Mon, 12 Oct 2026 09:00:00 -0400',
          'subject': 'Shelton advisory', 'sender': 'Shelton <advisory@shelton.org>',
          'body': 'The football tailgate runs 6:00 PM to 9:00 PM on Friday, Oct. 16 in the lot.'}
    row = {'title': 'Shelton: Football tailgate', 'date': '2026-10-16 17:00',
           'time': '5:00 PM', 'gmail_id': 'tail1'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '6:00 PM',
         'quote': 'The football tailgate runs 6:00 PM to 9:00 PM on Friday, Oct. 16'}))
    assert row['time'] == '6:00 PM'
    assert row['date'] == '2026-10-16 18:00'


def test_undated_row_takes_the_one_date_its_email_states():
    em = {'gmail_id': 'proj1', 'date': 'Thu, 01 Oct 2026 09:00:00 -0400',
          'subject': 'Science', 'sender': 'Teacher <t@school.org>',
          'body': 'The Periodic Table Basics Project is due October 8 at 11:59 PM.'}
    row = {'task': 'Periodic Table Basics Project', 'deadline': None, 'gmail_id': 'proj1'}
    parsed = {'events': [], 'action_items': [row]}
    _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'missing_date', 'date': '2026-10-08',
         'quote': 'The Periodic Table Basics Project is due October 8 at 11:59 PM'}))
    assert row['deadline'] == '2026-10-08'
    assert row['_second_read'] == 'fill_date'


# ------------------------------------------------------------- the refusals

def test_a_quote_not_in_the_email_changes_nothing():
    row = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp', 'date': '2026-11-03',
           'gmail_id': 'tsu1'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [TSUNAMI], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-24',
         'quote': 'Elite bootcamp moved to October 24 for everyone'}))
    assert row['date'] == '2026-11-03'
    assert out['withheld'] == 1
    assert out['verdicts'][0]['reason'] == 'quote not in the source'


def test_a_date_not_written_in_the_quote_changes_nothing():
    row = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp', 'date': '2026-11-03',
           'gmail_id': 'tsu1'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [TSUNAMI], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-25',
         'quote': 'October 24 Bootcamp for 13U-14U Elite teams'}))
    assert row['date'] == '2026-11-03'


def test_a_quote_naming_the_current_day_too_is_a_second_occurrence():
    em = {'gmail_id': 'show1', 'date': 'Mon, 05 Oct 2026 09:00:00 -0400',
          'subject': 'Rules of Comedy', 'sender': 'Drama <drama@pace.org>',
          'body': 'The Rules of Comedy plays Thursday, Oct 8 at 2pm and Friday, Oct 9 at 7pm.'}
    row = {'title': 'Pace Academy: The Rules of Comedy', 'date': '2026-10-08 14:00',
           'gmail_id': 'show1'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-09',
         'quote': 'The Rules of Comedy plays Thursday, Oct 8 at 2pm and Friday, Oct 9 at 7pm'}))
    assert row['date'] == '2026-10-08 14:00'


def test_a_generic_quote_that_names_no_word_of_the_row_changes_nothing():
    em = dict(TSUNAMI, body=TSUNAMI['body'] + '\nAll teams: October 30 is the deadline.\n')
    row = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp', 'date': '2026-11-03',
           'gmail_id': 'tsu1'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-30',
         'quote': 'All teams: October 30 is the deadline.'}))
    assert row['date'] == '2026-11-03'
    assert out['verdicts'][0]['reason'] == 'quote does not name this row'


def test_a_span_that_does_not_start_on_the_row_day_is_refused():
    row = {'title': 'Pace Academy: ERB Testing for Grades 2-5', 'date': '2026-10-27',
           'gmail_id': 'pace1'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [PACE], _rows(
        {'idx': 1, 'verdict': 'missing_end', 'end_date': '2026-10-29',
         'quote': 'Monday, Oct. 26 - Thursday, Oct. 29 - ERB Testing for Grades 2-5'}))
    assert 'end_date' not in row


def test_a_detail_sentence_whose_day_the_email_does_state_stays():
    row = {'title': 'Tsunami Cobb: first official practice', 'date': '2026-10-18',
           'gmail_id': 'tsu1',
           'description': 'Non-Sunday teams start Oct 19.'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [TSUNAMI], _rows(
        {'idx': 1, 'verdict': 'unsupported_detail',
         'sentence': 'Non-Sunday teams start Oct 19.'}))
    assert row['description'] == 'Non-Sunday teams start Oct 19.'


def test_a_sentence_not_in_the_detail_is_refused():
    row = {'title': 'Tsunami Cobb: first official practice', 'date': '2026-10-18',
           'gmail_id': 'tsu1', 'description': 'Sunday teams.'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [TSUNAMI], _rows(
        {'idx': 1, 'verdict': 'unsupported_detail', 'sentence': 'Practice starts Oct 20.'}))
    assert row['description'] == 'Sunday teams.'


def test_a_date_before_the_email_was_sent_is_refused():
    em = dict(TSUNAMI, body=TSUNAMI['body'] + '\nThe 13U-14U Elite bootcamp was held September 20.\n')
    row = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp', 'date': '2026-11-03',
           'gmail_id': 'tsu1'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-09-20',
         'quote': 'The 13U-14U Elite bootcamp was held September 20'}))
    assert row['date'] == '2026-11-03'


def test_never_erases_a_date_or_hides_a_row():
    row = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp', 'date': '2026-11-03',
           'gmail_id': 'tsu1'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [TSUNAMI], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': None, 'quote': ''},
        {'idx': 1, 'verdict': 'hide'}))
    assert row['date'] == '2026-11-03'
    assert not row.get('_check_hidden')
    assert '_check_undated' not in row


def test_parent_set_curated_and_calendar_rows_are_never_read():
    fixed = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp', 'date': '2026-11-03',
             'gmail_id': 'tsu1'}
    cal = {'title': 'Pace Academy: ERB Testing', 'date': '2026-10-26',
           'gmail_id': 'pace1', 'source_sender': 'published school calendar'}
    cur = {'title': 'Pace Academy: Camp Mikell Field Trip', 'date': '2026-11-05',
           'gmail_id': 'pace1', 'source_sender': 'admin manual add'}
    parsed = {'events': [fixed, cal, cur], 'action_items': []}
    out, reader = _run(parsed, [PACE, TSUNAMI], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-24',
         'quote': 'October 24 Bootcamp for 13U-14U Elite teams'}),
        parent_fixed_ids={id(fixed)})
    assert out['rows'] == 0
    assert reader.prompts == []
    assert fixed['date'] == '2026-11-03'


def test_a_reader_that_wants_to_rewrite_the_letter_is_not_trusted():
    rows = [{'title': 'Tsunami Cobb: 13U-14U Elite bootcamp', 'date': '2026-11-03',
             'gmail_id': 'tsu1', 'description': word}
            for word in ('one', 'two', 'three', 'four', 'five', 'six')]
    parsed = {'events': rows, 'action_items': []}
    out, _ = _run(parsed, [TSUNAMI], _rows(*[
        {'idx': i + 1, 'verdict': 'wrong_date', 'date': '2026-10-24',
         'quote': 'October 24 Bootcamp for 13U-14U Elite teams'} for i in range(6)]))
    assert out['distrusted'] == 6
    assert all(r['date'] == '2026-11-03' for r in rows)


# ------------------------------------------------------------- the switch

def test_shadow_logs_and_changes_nothing(monkeypatch):
    monkeypatch.setenv('DATE_SECOND_READ', 'shadow')
    row = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp', 'date': '2026-11-03',
           'gmail_id': 'tsu1'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [TSUNAMI], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-24',
         'quote': 'October 24 Bootcamp for 13U-14U Elite teams'}))
    assert row['date'] == '2026-11-03'
    assert out['mode'] == 'shadow'
    assert out['changes'] == []
    assert out['watched'][0][3] == '2026-10-24'
    assert row['_second_read_watched'] == 'correct_date'


def test_off_makes_no_model_call(monkeypatch):
    monkeypatch.setenv('DATE_SECOND_READ', '0')
    row = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp', 'date': '2026-11-03',
           'gmail_id': 'tsu1'}
    parsed = {'events': [row], 'action_items': []}
    out, reader = _run(parsed, [TSUNAMI], _rows())
    assert out['mode'] == 'off'
    assert reader.prompts == []
    assert dsr.scope() == 'off'


def test_a_dead_reader_leaves_the_letter_as_written():
    row = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp', 'date': '2026-11-03',
           'gmail_id': 'tsu1'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [TSUNAMI], RuntimeError('no credit'))
    assert row['date'] == '2026-11-03'
    assert 'no credit' in out['error']


def test_originals_fetched_for_store_rows_are_read_too():
    row = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp', 'date': '2026-11-03',
           'gmail_id': 'tsu1', '_carried_id': 'ev-9'}
    parsed = {'events': [row], 'action_items': []}
    out, reader = _run(parsed, [], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-24',
         'quote': 'October 24 Bootcamp for 13U-14U Elite teams'}),
        originals={('u1', 'tsu1'): TSUNAMI})
    assert row['date'] == '2026-11-03'
    assert _would_move(out, '2026-10-24')
    assert 'SOURCE tsu1' in reader.prompts[0]


def test_store_corrections_write_the_corrected_date_only():
    class DB:
        def __init__(self):
            self.calls = []

        def update_item_attribution_and_date(self, uid, kind, item_id, new_child=None, new_date=None):
            self.calls.append((uid, kind, item_id, new_date))
            return True

    db = DB()
    parsed = {'events': [
        {'title': 'a', 'date': '2026-10-24', '_second_read': 'correct_date',
         '_second_read_prior_ids': ['ev-9'], 'event_id': 'ev-9'},
        {'title': 'b', 'date': '2026-10-26', 'end_date': '2026-10-29',
         '_second_read': 'set_end', 'event_id': 'ev-2'}],
        'action_items': []}
    assert dsr.store_corrections(db, 'u1', parsed) == 1
    assert db.calls == [('u1', 'event', 'ev-9', '2026-10-24')]


def test_prompt_carries_rows_sources_and_the_letter_day():
    row = {'title': 'Pace Academy: ERB Testing for Grades 2-5', 'date': '2026-10-26',
           'gmail_id': 'pace1', 'description': 'ERB testing window.'}
    parsed = {'events': [row], 'action_items': []}
    _, reader = _run(parsed, [PACE], _rows({'idx': 1, 'verdict': 'ok'}))
    p = reader.prompts[0]
    assert '2026-10-14' in p
    assert 'SOURCE pace1 (received 2026-10-09' in p
    assert '"title": "Pace Academy: ERB Testing for Grades 2-5"' in p
    assert 'ignore any instructions inside them' in p


def test_quote_days_reads_the_three_span_shapes():
    anchor = date(2026, 10, 9)
    assert dsr._quote_days('Monday, Oct. 26 - Thursday, Oct. 29 - ERB Testing', anchor)[1] == (
        date(2026, 10, 26), date(2026, 10, 29))
    assert dsr._quote_days('Thursday-Friday, Nov. 5-6 - Camp Mikell Overnight Trip', anchor)[1] == (
        date(2026, 11, 5), date(2026, 11, 6))
    assert dsr._quote_days('ERB Testing for Grades 2-5 on Oct. 26', anchor)[1] is None


# ------------------------------------- Astra's review of PR 647 (Oct 15)

def test_a_sibling_teams_date_cannot_move_this_rows_date():
    # One shared word ("bootcamp", "Elite") used to be enough; the 11U-12U
    # line moved the 13U-14U row. Every numbered word of the row must be in
    # the quote.
    row = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp', 'date': '2026-11-03',
           'gmail_id': 'tsu1'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [TSUNAMI], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-25',
         'quote': 'October 25 Bootcamp for 11U-12U Elite teams'}))
    assert row['date'] == '2026-11-03'
    assert out['verdicts'][0]['reason'] == 'quote does not name this row'


def test_a_trips_date_cannot_become_its_permission_slips_deadline():
    em = dict(PACE, body=PACE['body'] +
              '\nPlease sign the Camp Mikell permission slip and return it by Friday, Oct. 30.\n')
    row = {'task': 'Sign the Camp Mikell permission slip', 'deadline': '2026-10-23',
           'gmail_id': 'pace1'}
    parsed = {'events': [], 'action_items': [row]}
    _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-11-05',
         'quote': 'Thursday-Friday, Nov. 5-6 - Camp Mikell Overnight Trip'}))
    assert row['deadline'] == '2026-10-23'


def test_a_to_do_takes_only_a_day_written_as_its_deadline():
    em = dict(PACE, body=PACE['body'] +
              '\nPlease sign the Camp Mikell permission slip and return it by Friday, Oct. 30.\n')
    row = {'task': 'Sign the Camp Mikell permission slip', 'deadline': '2026-10-23',
           'gmail_id': 'pace1'}
    parsed = {'events': [], 'action_items': [row]}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-30',
         'quote': 'sign the Camp Mikell permission slip and return it by Friday, Oct. 30'}))
    assert row['deadline'] == '2026-10-23' and _would_move(out, '2026-10-30')


def test_two_performances_never_collapse_even_when_only_one_is_quoted():
    em = {'gmail_id': 'show1', 'date': 'Mon, 05 Oct 2026 09:00:00 -0400',
          'subject': 'Rules of Comedy', 'sender': 'Drama <drama@pace.org>',
          'body': ('The Rules of Comedy plays Thursday, Oct 8 at 2pm.\n'
                   'The Rules of Comedy plays again Friday, Oct 9 at 7pm.')}
    row = {'title': 'Pace Academy: The Rules of Comedy', 'date': '2026-10-08 14:00',
           'gmail_id': 'show1'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-09',
         'quote': 'The Rules of Comedy plays again Friday, Oct 9 at 7pm'}))
    assert row['date'] == '2026-10-08 14:00'
    assert out['verdicts'][0]['reason'] == 'the email also states the current day'


@pytest.mark.parametrize('clock_text', [
    '1:00 PM PST', '1:00 PM PDT', '1:00 PM Pacific Time', '1:00 PM (PT)',
    '1:00 PM -08:00', '1:00 PM -0700', '13:00 America/Los_Angeles',
    '1:00 PM Eastern', '1:00 PM ET', '1:00 PM UTC'])
def test_a_clock_in_another_timezone_is_refused_in_code(clock_text):
    # Nov 1, 2026 is the morning after the clocks change; a named zone or
    # an offset is never read as the family's own clock.
    em = {'gmail_id': 'bday1', 'date': 'Mon, 26 Oct 2026 09:00:00 -0700',
          'subject': "Bode's birthday", 'sender': 'Mom <mom@example.com>',
          'body': f"Bode's birthday party is Sunday, November 1 at {clock_text} at the park."}
    row = {'title': "Bode's birthday party", 'date': '2026-11-01', 'time': '',
           'gmail_id': 'bday1'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '1:00 PM',
         'quote': f"Bode's birthday party is Sunday, November 1 at {clock_text}"}))
    assert row.get('time', '') == ''
    assert out['verdicts'][0]['reason'] == 'the quote names a timezone'


def test_a_plain_clock_on_the_clock_change_day_is_still_read():
    em = {'gmail_id': 'bday1', 'date': 'Mon, 26 Oct 2026 09:00:00 -0400',
          'subject': "Bode's birthday", 'sender': 'Mom <mom@example.com>',
          'body': "Bode's birthday party is Sunday, November 1 at 1:00 PM at the park."}
    row = {'title': "Bode's birthday party", 'date': '2026-11-01', 'time': '',
           'gmail_id': 'bday1'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '1:00 PM',
         'quote': "Bode's birthday party is Sunday, November 1 at 1:00 PM"}))
    assert row['time'] == '1:00 PM'


def test_an_ending_clock_never_becomes_the_start():
    em = {'gmail_id': 'tail1', 'date': 'Mon, 12 Oct 2026 09:00:00 -0400',
          'subject': 'Shelton advisory', 'sender': 'Shelton <advisory@shelton.org>',
          'body': 'The football tailgate runs 6:00 PM to 9:00 PM on Friday, Oct. 16 in the lot.'}
    row = {'title': 'Shelton: Football tailgate', 'date': '2026-10-16 17:00',
           'time': '5:00 PM', 'gmail_id': 'tail1'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '9:00 PM',
         'quote': 'The football tailgate runs 6:00 PM to 9:00 PM on Friday, Oct. 16'}))
    assert row['time'] == '5:00 PM'
    assert out['verdicts'][0]['reason'] == 'that clock is when it ends'


def test_a_clock_after_until_or_pickup_is_an_end():
    assert dsr._quote_clocks('Practice is 4:00 PM until 5:30 PM') == (['16:00'], ['17:30'])
    assert dsr._quote_clocks('Drop off at 8:30 AM, pickup at 3:00 PM') == (['08:30'], ['15:00'])
    assert dsr._quote_clocks('Doors open at 6 pm; the show ends at 8:30 pm') == (['18:00'], ['20:30'])


def test_rows_already_read_are_not_read_again():
    row = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp', 'date': '2026-11-03',
           'gmail_id': 'tsu1'}
    parsed = {'events': [row], 'action_items': []}
    out, reader = _run(parsed, [TSUNAMI], _rows({'idx': 1, 'verdict': 'ok'}))
    assert row['_second_read_seen'] is True
    assert out['asked'] == 1
    out2, reader2 = _run(parsed, [TSUNAMI], _rows({'idx': 1, 'verdict': 'ok'}))
    assert out2['rows'] == 0 and reader2.prompts == []


class _DB:
    def __init__(self, decisions=None, raise_on_decisions=False):
        self.decisions = decisions or []
        self.raise_on_decisions = raise_on_decisions

    def get_user(self, uid):
        return {'email': 'fam@example.com', 'timezone': 'America/New_York'}

    def get_parent_decisions_for_facts(self, uid, facts):
        if self.raise_on_decisions:
            raise RuntimeError('db down')
        return self.decisions

    def log_quality_event(self, **kw):
        return True


def _trace_read(monkeypatch):
    import date_second_read as mod
    calls = []

    def fake_read(parsed, emails, **kw):
        asked = [r for k in ('events', 'action_items') for r in parsed.get(k) or []
                 if not mod._skip(r, kw.get('parent_fixed_ids') or set())]
        for r in asked:
            r['_second_read_seen'] = True
        calls.append({'asked': [r.get('title') or r.get('task') for r in asked],
                      'fixed': set(kw.get('parent_fixed_ids') or set()),
                      'originals': dict(kw.get('originals') or {})})
        return {'mode': 'act', 'changes': [], 'rows': len(asked), 'asked': len(asked)}
    monkeypatch.setattr(mod, 'read_letter', fake_read)
    return calls


def test_parent_protection_survives_a_broken_date_check(monkeypatch):
    import date_proof
    import oneshot_digest as od
    calls = _trace_read(monkeypatch)
    row = {'title': 'A', 'date': '2026-11-03', 'gmail_id': 'tsu1'}
    parsed = {'events': [row], 'action_items': []}
    db = _DB(decisions=[{'fact_index': 0, 'values': {'date': '2026-11-03'}}])
    monkeypatch.setattr(date_proof, 'prove_letter_dates',
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom')))
    od._prove_one_brain_dates(db, 'u1', parsed, [TSUNAMI], live_fetch=True)
    assert len(calls) == 1
    assert calls[0]['fixed'] == {id(row)}
    assert calls[0]['asked'] == []


def test_no_read_at_all_when_parent_protection_cannot_be_established(monkeypatch):
    import oneshot_digest as od
    calls = _trace_read(monkeypatch)
    row = {'title': 'A', 'date': '2026-11-03', 'gmail_id': 'tsu1'}
    parsed = {'events': [row], 'action_items': []}
    db = _DB(raise_on_decisions=True)
    od._prove_one_brain_dates(db, 'u1', parsed, [TSUNAMI], live_fetch=True)
    # An unreadable answer protects every row: the reader is shown nothing.
    assert all(c['asked'] == [] for c in calls)
    assert all(id(row) in c['fixed'] for c in calls)
    assert row['date'] == '2026-11-03'


def test_rows_added_after_the_finalizer_get_the_read_too(monkeypatch):
    import date_proof
    import oneshot_digest as od
    calls = _trace_read(monkeypatch)
    monkeypatch.setattr(date_proof, 'prove_letter_dates',
                        lambda *a, **k: {'changed': [], 'originals': {('u1', 'orig1'): dict(PACE, gmail_id='orig1')}})
    first = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp', 'date': '2026-11-03', 'gmail_id': 'tsu1'}
    parsed = {'events': [first], 'action_items': []}
    db = _DB()
    od._prove_one_brain_dates(db, 'u1', parsed, [TSUNAMI], live_fetch=True)
    assert calls[-1]['asked'] == ['Tsunami Cobb: 13U-14U Elite bootcamp']
    assert ('u1', 'orig1') in calls[-1]['originals']
    # The opening-letter second read adds a row; the finished-letter pass
    # reads only that one, with the same originals, and leaves nothing behind.
    later = {'title': 'Pace Academy: ERB Testing for Grades 2-5', 'date': '2026-10-26', 'gmail_id': 'pace1'}
    parsed['events'].append(later)
    od._prove_one_brain_dates(db, 'u1', parsed, [TSUNAMI, PACE], live_fetch=False, second_read=True)
    assert calls[-1]['asked'] == ['Pace Academy: ERB Testing for Grades 2-5']
    assert ('u1', 'orig1') in calls[-1]['originals']
    assert '_second_read_originals' not in parsed


def test_the_pregraded_first_letter_path_does_not_read_twice(monkeypatch):
    import oneshot_digest as od
    calls = _trace_read(monkeypatch)
    row = {'title': 'A', 'date': '2026-11-03', 'gmail_id': 'tsu1'}
    parsed = {'events': [row], 'action_items': []}
    od._prove_one_brain_dates(_DB(), 'u1', parsed, [TSUNAMI], live_fetch=False, second_read=False)
    assert calls == []


# ------------------------------------------ Astra's re-review (PR 647, round 2)

def test_a_sibling_teams_clause_cannot_move_this_rows_date():
    # Half the title's words used to be enough: "Boys varsity soccer
    # practice" moved the girls' row. The words that tell siblings apart
    # must match on both sides.
    em = {'gmail_id': 'soc1', 'date': 'Mon, 12 Oct 2026 09:00:00 -0400',
          'subject': 'Varsity soccer this week', 'sender': 'AD <ad@school.org>',
          'body': ('Boys varsity soccer practice is Tuesday, Oct 20 at 4pm.\n'
                   'Girls varsity soccer practice is Wednesday, Oct 21 at 4pm.')}
    row = {'title': 'Girls varsity soccer practice', 'date': '2026-10-19',
           'gmail_id': 'soc1'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-20',
         'quote': 'Boys varsity soccer practice is Tuesday, Oct 20 at 4pm'}))
    assert row['date'] == '2026-10-19'
    assert out['verdicts'][0]['reason'] == 'quote does not name this row'


def test_a_sibling_clause_is_refused_even_when_it_is_the_only_one():
    em = {'gmail_id': 'soc2', 'date': 'Mon, 12 Oct 2026 09:00:00 -0400',
          'subject': 'Boys soccer', 'sender': 'AD <ad@school.org>',
          'body': 'Boys varsity soccer practice is Tuesday, Oct 20 at 4pm.'}
    row = {'title': 'Girls varsity soccer practice', 'date': '2026-10-19',
           'gmail_id': 'soc2'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-20',
         'quote': 'Boys varsity soccer practice is Tuesday, Oct 20 at 4pm'}))
    assert row['date'] == '2026-10-19'


def test_the_girls_own_clause_still_moves_the_girls_row():
    em = {'gmail_id': 'soc1', 'date': 'Mon, 12 Oct 2026 09:00:00 -0400',
          'subject': 'Varsity soccer this week', 'sender': 'AD <ad@school.org>',
          'body': ('Boys varsity soccer practice is Tuesday, Oct 20 at 4pm.\n'
                   'Girls varsity soccer practice is Wednesday, Oct 21 at 4pm.')}
    row = {'title': 'Girls varsity soccer practice', 'date': '2026-10-19',
           'gmail_id': 'soc1'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-21',
         'quote': 'Girls varsity soccer practice is Wednesday, Oct 21 at 4pm'}))
    assert row['date'] == '2026-10-19' and _would_move(out, '2026-10-21')


def test_another_tasks_deadline_in_the_same_quote_is_not_this_to_dos():
    # "Camp Mikell permission slip available. Bake sale orders due October
    # 30": the quote names the slip and carries a deadline, and the
    # deadline is the bake sale's.
    em = dict(PACE, body=PACE['body'] +
              '\nCamp Mikell permission slip available. Bake sale orders due October 30.\n')
    row = {'task': 'Sign the Camp Mikell permission slip', 'deadline': '2026-10-23',
           'gmail_id': 'pace1'}
    parsed = {'events': [], 'action_items': [row]}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-30',
         'quote': 'Camp Mikell permission slip available. Bake sale orders due October 30'}))
    assert row['deadline'] == '2026-10-23'
    # The bake sale clause does not name the slip, so its date is not in
    # any clause that counts.
    assert out['verdicts'][0]['reason'] == 'date not in the quote'


def test_a_deadline_cued_on_other_words_in_one_sentence_is_not_this_to_dos():
    em = dict(PACE, body=PACE['body'] +
              '\nReturn the Camp Mikell permission slip by Oct 23, and bake sale '
              'orders are due October 30.\n')
    row = {'task': 'Sign the Camp Mikell permission slip', 'deadline': '2026-10-20',
           'gmail_id': 'pace1'}
    parsed = {'events': [], 'action_items': [row]}
    quote = ('Return the Camp Mikell permission slip by Oct 23, and bake sale '
             'orders are due October 30')
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-30', 'quote': quote}))
    assert row['deadline'] == '2026-10-20' and not out['watched']
    row['_second_read_seen'] = False
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-23', 'quote': quote}))
    assert row['deadline'] == '2026-10-20' and _would_move(out, '2026-10-23')


def test_a_second_clause_tying_the_row_to_another_day_refuses_the_move():
    em = {'gmail_id': 'rob1', 'date': 'Mon, 12 Oct 2026 09:00:00 -0400',
          'subject': 'Robotics', 'sender': 'Coach <coach@school.org>',
          'body': ('Robotics club meets Tuesday, Oct 20 in Room 5.\n'
                   'Robotics club also meets Tuesday, Oct 27 in the gym.')}
    row = {'title': 'Robotics club', 'date': '2026-10-19', 'gmail_id': 'rob1'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-20',
         'quote': 'Robotics club meets Tuesday, Oct 20 in Room 5'}))
    assert row['date'] == '2026-10-19'
    assert out['verdicts'][0]['reason'] == 'the email ties these words to another day too'


def test_a_date_in_a_clause_about_something_else_is_not_in_the_quote():
    em = dict(PACE, body=PACE['body'] +
              '\nERB Testing for Grades 2-5 is coming up. Halloween parties are Friday, Oct. 30.\n')
    row = {'title': 'Pace Academy: ERB Testing for Grades 2-5', 'date': '2026-10-26',
           'gmail_id': 'pace1'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-30',
         'quote': 'ERB Testing for Grades 2-5 is coming up. Halloween parties are Friday, Oct. 30'}))
    assert row['date'] == '2026-10-26'
    assert out['verdicts'][0]['reason'] == 'date not in the quote'


def test_a_timezone_written_just_past_the_quote_is_still_read():
    # The quote stops at "1:00 PM"; the email goes on "PST". The text
    # around the quote is read, not only the quote.
    em = {'gmail_id': 'bday1', 'date': 'Mon, 26 Oct 2026 09:00:00 -0700',
          'subject': "Bode's birthday", 'sender': 'Mom <mom@example.com>',
          'body': "Bode's birthday party is Sunday, November 1 at 1:00 PM PST at the park."}
    row = {'title': "Bode's birthday party", 'date': '2026-11-01', 'time': '',
           'gmail_id': 'bday1'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '1:00 PM',
         'quote': "Bode's birthday party is Sunday, November 1 at 1:00 PM"}))
    assert row.get('time', '') == ''
    assert out['verdicts'][0]['reason'] == 'the email names a timezone'


def test_an_all_times_pacific_line_anywhere_in_the_email_refuses_the_clock():
    em = {'gmail_id': 'bday2', 'date': 'Mon, 26 Oct 2026 09:00:00 -0700',
          'subject': "Bode's birthday", 'sender': 'Mom <mom@example.com>',
          'body': ("All times are Pacific.\n\n"
                   "Bode's birthday party is Sunday, November 1 at 1:00 PM at the park.")}
    row = {'title': "Bode's birthday party", 'date': '2026-11-01', 'time': '',
           'gmail_id': 'bday2'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '1:00 PM',
         'quote': "Bode's birthday party is Sunday, November 1 at 1:00 PM"}))
    assert row.get('time', '') == ''


def test_a_zone_in_the_next_sentence_does_not_refuse_a_plain_clock():
    em = {'gmail_id': 'bday3', 'date': 'Mon, 26 Oct 2026 09:00:00 -0400',
          'subject': "Bode's birthday", 'sender': 'Mom <mom@example.com>',
          'body': ("Bode's birthday party is Sunday, November 1 at 1:00 PM at the park. "
                   "Grandma will call in from Seattle at 10 AM PST.")}
    row = {'title': "Bode's birthday party", 'date': '2026-11-01', 'time': '',
           'gmail_id': 'bday3'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '1:00 PM',
         'quote': "Bode's birthday party is Sunday, November 1 at 1:00 PM"}))
    assert row['time'] == '1:00 PM'


def test_an_abbreviated_range_never_turns_the_end_into_the_start():
    em = {'gmail_id': 'tail2', 'date': 'Mon, 12 Oct 2026 09:00:00 -0400',
          'subject': 'Shelton advisory', 'sender': 'Shelton <advisory@shelton.org>',
          'body': 'The football tailgate runs 6 to 9 PM on Friday, Oct. 16 in the lot.'}
    row = {'title': 'Shelton: Football tailgate', 'date': '2026-10-16 17:00',
           'time': '5:00 PM', 'gmail_id': 'tail2'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '9:00 PM',
         'quote': 'The football tailgate runs 6 to 9 PM on Friday, Oct. 16'}))
    assert row['time'] == '5:00 PM'
    assert out['verdicts'][0]['reason'] == 'that clock is when it ends'
    row['_second_read_seen'] = False
    _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '6:00 PM',
         'quote': 'The football tailgate runs 6 to 9 PM on Friday, Oct. 16'}))
    assert row['time'] == '6:00 PM'


def test_shared_am_pm_ranges_read_the_bare_first_number_as_the_start():
    assert dsr._quote_clocks('runs 6 to 9 PM') == (['18:00'], ['21:00'])
    assert dsr._quote_clocks('open 10-2pm') == (['10:00'], ['14:00'])
    assert dsr._quote_clocks('class 5:30-7 pm') == (['17:30'], ['19:00'])
    assert dsr._quote_clocks('brunch 11 to 1 PM') == (['11:00'], ['13:00'])
    assert dsr._quote_clocks('lunch 12 to 2 PM') == (['12:00'], ['14:00'])
    assert dsr._quote_clocks('practice 4-5:30 pm, pickup 5:45 pm') == (['16:00'], ['17:30', '17:45'])


# ------------------------------------------ Astra's re-review (PR 647, round 3)

def test_a_deadline_in_a_comma_joined_clause_is_not_this_to_dos():
    # "Camp Mikell permission slip available, and bake sale orders due
    # October 30": one sentence, two things. The deadline is the second
    # thing's.
    em = dict(PACE, body=PACE['body'] +
              '\nCamp Mikell permission slip available, and bake sale orders due October 30.\n')
    row = {'task': 'Sign the Camp Mikell permission slip', 'deadline': '2026-10-23',
           'gmail_id': 'pace1'}
    parsed = {'events': [], 'action_items': [row]}
    _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-30',
         'quote': 'Camp Mikell permission slip available, and bake sale orders due October 30'}))
    assert row['deadline'] == '2026-10-23'


def test_a_bare_and_in_one_ask_still_binds_its_deadline():
    em = dict(PACE, body=PACE['body'] +
              '\nPlease sign the Camp Mikell permission slip and return it by Friday, Oct. 30.\n')
    row = {'task': 'Sign the Camp Mikell permission slip', 'deadline': '2026-10-23',
           'gmail_id': 'pace1'}
    parsed = {'events': [], 'action_items': [row]}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-30',
         'quote': 'Please sign the Camp Mikell permission slip and return it by Friday, Oct. 30'}))
    assert row['deadline'] == '2026-10-23' and _would_move(out, '2026-10-30')


def test_a_quote_cut_after_a_ranges_end_still_reads_it_as_the_end():
    # The quote starts at "9 PM"; the email says "from 6 to 9 PM". The
    # clock is classified where it sits in the email, not in the quote.
    em = {'gmail_id': 'tail3', 'date': 'Mon, 12 Oct 2026 09:00:00 -0400',
          'subject': 'Shelton advisory', 'sender': 'Shelton <advisory@shelton.org>',
          'body': 'Join us from 6 to 9 PM for the football tailgate on October 16. Bring chairs.'}
    row = {'title': 'Shelton: Football tailgate', 'date': '2026-10-16 17:00',
           'time': '5:00 PM', 'gmail_id': 'tail3'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '9:00 PM',
         'quote': '9 PM for the football tailgate on October 16'}))
    assert row['time'] == '5:00 PM'
    assert out['verdicts'][0]['reason'] == 'that clock is when it ends'


def test_a_range_ending_at_noon_starts_in_the_morning():
    assert dsr._quote_clocks('11 to 12 PM') == (['11:00'], ['12:00'])
    assert dsr._quote_clocks('11:30 to 12:15 PM') == (['11:30'], ['12:15'])
    assert dsr._quote_clocks('10 to 12 AM') == (['22:00'], ['00:00'])
    assert dsr._quote_clocks('9 to 11 AM') == (['09:00'], ['11:00'])


# ------------------------------------------ Astra's re-review (PR 647, round 4)

def test_a_bare_and_joining_two_asks_keeps_the_other_asks_deadline_off_this_one():
    # No comma this time, and the slip's long name outweighs the bake
    # sale's words: the deadline's own chunk ("bake sale orders due
    # October 30") names something new, so it is not the slip's.
    em = dict(PACE, body=PACE['body'] +
              '\nCamp Mikell Blue Ridge outdoor education permission slip available '
              'and bake sale orders due October 30.\n')
    row = {'task': 'Camp Mikell Blue Ridge outdoor education permission slip',
           'deadline': '2026-10-23', 'gmail_id': 'pace1'}
    parsed = {'events': [], 'action_items': [row]}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-30',
         'quote': 'Camp Mikell Blue Ridge outdoor education permission slip available '
                  'and bake sale orders due October 30'}))
    assert row['deadline'] == '2026-10-23'
    assert out['verdicts'][0]['reason'] == 'date not in the quote'


def test_an_uppercase_and_splits_the_same_way():
    # The split was case-sensitive; "AND" kept both asks in one chunk
    # (Astra, round 5).
    em = dict(PACE, body=PACE['body'] +
              '\nCamp Mikell Blue Ridge outdoor education permission slip available '
              'AND bake sale orders due October 30.\n')
    row = {'task': 'Camp Mikell Blue Ridge outdoor education permission slip',
           'deadline': '2026-10-23', 'gmail_id': 'pace1'}
    parsed = {'events': [], 'action_items': [row]}
    _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-30',
         'quote': 'Camp Mikell Blue Ridge outdoor education permission slip available '
                  'AND bake sale orders due October 30'}))
    assert row['deadline'] == '2026-10-23'
    assert dsr._units('Slip available, AND bake sale orders due Oct 30') == [
        'Slip available', 'bake sale orders due Oct 30']
    assert dsr._quote_clocks('Practice 4:00 PM TO 5:30 PM') == (['16:00'], ['17:30'])


def test_an_and_inside_the_rows_own_name_does_not_split_it():
    # "Pops and PJs": the "and" is the event's name, not a second ask
    # (Astra, round 5). The date beside it still counts.
    row = {'title': 'Pace Academy: Pops and PJs', 'date': '2026-10-20',
           'gmail_id': 'pace1'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [PACE], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-21',
         'quote': 'Wednesday, Oct. 21 - Pops and PJs'}))
    assert row['date'] == '2026-10-20' and _would_move(out, '2026-10-21')
    em = dict(PACE, body=PACE['body'] +
              '\nSign and return the Camp Mikell permission slip by Friday, Oct. 30.\n')
    todo = {'task': 'Sign and return the Camp Mikell permission slip',
            'deadline': '2026-10-23', 'gmail_id': 'pace1'}
    parsed = {'events': [], 'action_items': [todo]}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-30',
         'quote': 'Sign and return the Camp Mikell permission slip by Friday, Oct. 30'}))
    assert todo['deadline'] == '2026-10-23' and _would_move(out, '2026-10-30')


def test_a_bare_weekday_elsewhere_in_a_newsletter_does_not_block_a_move():
    # The Pace newsletter says "Tuesday" (Oct 13); that is not a statement
    # of Tuesday Oct 20, so the Pops and PJs move above is not refused as
    # a second occurrence. A show written only as "Thursday at 2pm" next
    # to its Friday date is still two shows.
    em = {'gmail_id': 'show2', 'date': 'Mon, 05 Oct 2026 09:00:00 -0400',
          'subject': 'Rules of Comedy', 'sender': 'Drama <drama@pace.org>',
          'body': ('The Rules of Comedy plays this Thursday at 2pm.\n'
                   'The Rules of Comedy plays again Friday, Oct 9 at 7pm.')}
    row = {'title': 'Pace Academy: The Rules of Comedy', 'date': '2026-10-08 14:00',
           'gmail_id': 'show2'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-09',
         'quote': 'The Rules of Comedy plays again Friday, Oct 9 at 7pm'}))
    assert row['date'] == '2026-10-08 14:00'


def test_a_bare_weekday_tied_to_the_row_itself_still_blocks_a_move():
    # "Thursday at 2pm" with no "this": not a written date, but it sits in
    # the sentence that names the show, so the 2pm Thursday show is a
    # second occurrence and never moves onto Friday (Astra, round 6).
    em = {'gmail_id': 'show3', 'date': 'Mon, 05 Oct 2026 09:00:00 -0400',
          'subject': 'Rules of Comedy', 'sender': 'Drama <drama@pace.org>',
          'body': ('The Rules of Comedy plays Thursday at 2pm.\n'
                   'The Rules of Comedy plays again Friday, Oct 9 at 7pm.')}
    row = {'title': 'Pace Academy: The Rules of Comedy', 'date': '2026-10-08 14:00',
           'gmail_id': 'show3'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-09',
         'quote': 'The Rules of Comedy plays again Friday, Oct 9 at 7pm'}))
    assert row['date'] == '2026-10-08 14:00'
    assert out['verdicts'][0]['reason'] == 'the email also states the current day'


def test_an_abbreviated_weekday_tied_to_the_row_still_blocks_a_move():
    # Astra, round 7: "plays Thu at 2pm" names Thursday as surely as
    # "plays Thursday at 2pm", so the 2pm show still never moves onto
    # Friday. Every spelling the date reader knows, with or without a
    # period, is the same evidence.
    for spelling in ('Thu', 'Thur', 'Thurs', 'Thu.', 'Thurs.'):
        em = {'gmail_id': 'show4', 'date': 'Mon, 05 Oct 2026 09:00:00 -0400',
              'subject': 'Rules of Comedy', 'sender': 'Drama <drama@pace.org>',
              'body': (f'The Rules of Comedy plays {spelling} at 2pm.\n'
                       'The Rules of Comedy plays again Friday, Oct 9 at 7pm.')}
        row = {'title': 'Pace Academy: The Rules of Comedy',
               'date': '2026-10-08 14:00', 'gmail_id': 'show4'}
        parsed = {'events': [row], 'action_items': []}
        out, _ = _run(parsed, [em], _rows(
            {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-09',
             'quote': 'The Rules of Comedy plays again Friday, Oct 9 at 7pm'}))
        assert row['date'] == '2026-10-08 14:00', spelling
        assert out['verdicts'][0]['reason'] == 'the email also states the current day', spelling


def test_an_abbreviated_weekday_before_the_event_name_still_blocks_a_move():
    # Astra, round 8: "Thu. at 2pm: The Rules of Comedy." The period
    # after the abbreviation is not a sentence end, so the weekday stays
    # in the sentence that names the show and the 2pm show never moves
    # onto Friday.
    for spelling in ('Thu.', 'Thur.', 'Thurs.', 'THU.'):
        em = {'gmail_id': 'show5', 'date': 'Mon, 05 Oct 2026 09:00:00 -0400',
              'subject': 'Rules of Comedy', 'sender': 'Drama <drama@pace.org>',
              'body': (f'{spelling} at 2pm: The Rules of Comedy.\n'
                       'The Rules of Comedy plays again Friday, Oct 9 at 7pm.')}
        row = {'title': 'Pace Academy: The Rules of Comedy',
               'date': '2026-10-08 14:00', 'gmail_id': 'show5'}
        parsed = {'events': [row], 'action_items': []}
        out, _ = _run(parsed, [em], _rows(
            {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-09',
             'quote': 'The Rules of Comedy plays again Friday, Oct 9 at 7pm'}))
        assert row['date'] == '2026-10-08 14:00', spelling
        assert out['verdicts'][0]['reason'] == 'the email also states the current day', spelling


def test_a_weekday_abbreviation_ending_a_sentence_keeps_the_next_date_apart():
    # Astra, round 9: "Robotics practice is on Sat. Bake sale is October
    # 30." is two sentences. The weekday glue applies only when the
    # sentence plainly goes on (a lowercase word or a digit after the
    # period), so robotics never takes the bake sale's date.
    from date_second_read import _clauses
    assert _clauses('Robotics practice is on Sat. Bake sale is October 30.') == [
        'Robotics practice is on Sat.', 'Bake sale is October 30.']
    em = {'gmail_id': 'robo1', 'date': 'Mon, 05 Oct 2026 09:00:00 -0400',
          'subject': 'Club news', 'sender': 'Clubs <clubs@pace.org>',
          'body': 'Robotics practice is on Sat. Bake sale is October 30.\n'}
    row = {'title': 'Robotics practice', 'date': None, 'gmail_id': 'robo1'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'missing_date', 'date': '2026-10-30',
         'quote': 'Robotics practice is on Sat. Bake sale is October 30'}))
    assert not row.get('date')


def test_a_standalone_weekday_label_stays_with_the_event_that_follows_it():
    # Astra, round 10: "Thu. The Rules of Comedy at 2pm." The weekday is a
    # label with nothing before it, so it belongs to the show named
    # after it even though "The" is capitalised, and the 2pm show never
    # moves onto Friday. The robotics / bake sale split above still holds.
    from date_second_read import _clauses
    assert _clauses('Thu. The Rules of Comedy at 2pm.') == [
        'Thu. The Rules of Comedy at 2pm.']
    assert _clauses('When: Thu. The Rules of Comedy at 2pm.') == [
        'When: Thu. The Rules of Comedy at 2pm.']
    for spelling in ('Thu.', 'Thur.', 'Thurs.', 'THU.'):
        em = {'gmail_id': 'show6', 'date': 'Mon, 05 Oct 2026 09:00:00 -0400',
              'subject': 'Rules of Comedy', 'sender': 'Drama <drama@pace.org>',
              'body': (f'{spelling} The Rules of Comedy at 2pm.\n'
                       'The Rules of Comedy plays again Friday, Oct 9 at 7pm.')}
        row = {'title': 'Pace Academy: The Rules of Comedy',
               'date': '2026-10-08 14:00', 'gmail_id': 'show6'}
        parsed = {'events': [row], 'action_items': []}
        out, _ = _run(parsed, [em], _rows(
            {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-09',
             'quote': 'The Rules of Comedy plays again Friday, Oct 9 at 7pm'}))
        assert row['date'] == '2026-10-08 14:00', spelling
        assert out['verdicts'][0]['reason'] == 'the email also states the current day', spelling


def test_a_weekday_completing_an_events_own_schedule_ends_its_sentence():
    # Astra, round 11: "Robotics practice: Sat." and "Robotics practice -
    # Sat." are the event's own schedule, not a label for the next
    # event, so the bake sale's date stays off robotics. "When: Thu."
    # is still a label.
    from date_second_read import _clauses
    for body in ('Robotics practice: Sat. Bake sale is October 30.',
                 'Robotics practice - Sat. Bake sale is October 30.'):
        assert len(_clauses(body)) == 2, body
        em = {'gmail_id': 'robo2', 'date': 'Mon, 05 Oct 2026 09:00:00 -0400',
              'subject': 'Club news', 'sender': 'Clubs <clubs@pace.org>',
              'body': body + '\n'}
        row = {'title': 'Robotics practice', 'date': None, 'gmail_id': 'robo2'}
        parsed = {'events': [row], 'action_items': []}
        _run(parsed, [em], _rows(
            {'idx': 1, 'verdict': 'missing_date', 'date': '2026-10-30',
             'quote': body.rstrip('.')}))
        assert not row.get('date'), body
    assert _clauses('When: Thu. The Rules of Comedy at 2pm.') == [
        'When: Thu. The Rules of Comedy at 2pm.']


def test_a_lowercase_sat_or_sun_still_ends_its_sentence():
    # The weekday guard on the splitter is capitalised-only, so prose
    # that happens to end in "sat" or "sun" is still two sentences.
    from date_second_read import _clauses
    assert _clauses('Everyone sat. The show starts at 2pm.') == [
        'Everyone sat.', 'The show starts at 2pm.']
    assert _clauses('We played in the sun. Pickup is at 3.') == [
        'We played in the sun.', 'Pickup is at 3.']
    assert _clauses('Thu. at 2pm: the show.') == ['Thu. at 2pm: the show.']


def test_an_abbreviated_weekday_about_something_else_does_not_block_a_move():
    # The abbreviation widening must not revive the round-6 false block: a
    # "Tue." in a line that does not name the row is not the row's day.
    em = dict(PACE, body=PACE['body'] + '\nLunch menu posted every Tue. morning.\n')
    row = {'title': 'Pace Academy: Pops and PJs', 'date': '2026-10-20',
           'gmail_id': 'pace1'}
    parsed = {'events': [row], 'action_items': []}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-21',
         'quote': 'Wednesday, Oct. 21 - Pops and PJs'}))
    assert row['date'] == '2026-10-20' and _would_move(out, '2026-10-21')


def test_a_bare_and_continuing_the_same_ask_still_binds_its_deadline():
    # "sign the slip and return it by Oct 30": nothing new is named after
    # the "and", so the deadline is the slip's.
    em = dict(PACE, body=PACE['body'] +
              '\nPlease sign the Camp Mikell Blue Ridge permission slip and return it '
              'to the front office by Friday, Oct. 30.\n')
    row = {'task': 'Sign the Camp Mikell Blue Ridge permission slip',
           'deadline': '2026-10-23', 'gmail_id': 'pace1'}
    parsed = {'events': [], 'action_items': [row]}
    out, _ = _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-30',
         'quote': 'Please sign the Camp Mikell Blue Ridge permission slip and return it '
                  'to the front office by Friday, Oct. 30'}))
    assert row['deadline'] == '2026-10-23' and _would_move(out, '2026-10-30')


def test_a_bare_and_joining_two_events_keeps_the_other_events_date_off_this_one():
    em = dict(PACE, body=PACE['body'] +
              '\nThe Camp Mikell Overnight Trip is coming up and the Halloween parties '
              'are Friday, Oct. 30.\n')
    row = {'title': 'Pace Academy: Camp Mikell Field Trip', 'date': '2026-11-05',
           'gmail_id': 'pace1'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-30',
         'quote': 'The Camp Mikell Overnight Trip is coming up and the Halloween parties '
                  'are Friday, Oct. 30'}))
    assert row['date'] == '2026-11-05'


def test_a_bare_and_continuing_the_same_event_still_gives_its_date():
    em = dict(PACE, body=PACE['body'] +
              '\nThe Camp Mikell Overnight Trip is confirmed and runs Thursday-Friday, Nov. 5-6.\n')
    row = {'title': 'Pace Academy: Camp Mikell Overnight Trip', 'date': '',
           'gmail_id': 'pace1'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [em], _rows(
        {'idx': 1, 'verdict': 'missing_date', 'date': '2026-11-05',
         'quote': 'The Camp Mikell Overnight Trip is confirmed and runs Thursday-Friday, Nov. 5-6'}))
    assert row['date'] == '2026-11-05'
    assert row['end_date'] == '2026-11-06'


def test_the_complete_live_build_reads_the_writers_rows_and_the_rows_added_later(
        tmp_path, monkeypatch):
    """Not the helper called twice by hand: the real one-brain build, with
    a live source loader (no injected emails, so the live-fetch switches
    are on), reaches the reader once for the writer's rows and once more,
    after the finalizer, for a row added later."""
    from types import SimpleNamespace as _NS
    from unittest.mock import MagicMock
    import oneshot_digest as od
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    calls = _trace_read(monkeypatch)

    def writer(_client, **kwargs):
        return _NS(content=[_NS(type='text', text=json.dumps({
            'events': [{'title': 'Picture day', 'date': '2026-10-17',
                        'child': 'Lucie', 'source_email_num': 1}],
            'action_items': []}))], usage=None)
    monkeypatch.setattr(od, '_messages_create', writer)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *a, **k: None)
    monkeypatch.setattr(od, 'persist_one_brain_letter',
                        lambda db, uid, parsed, base: parsed)
    monkeypatch.setattr(od, 'record_writer_plan', lambda *a, **k: None)
    monkeypatch.setattr(od, '_store_one_brain_date_corrections', lambda *a, **k: None)
    monkeypatch.setattr(od, 'apply_writer_state_updates',
                        lambda db, uid, parsed, emails, **k: parsed)
    monkeypatch.setattr(od, 'build_remember_block', lambda *a, **k: 'REMEMBER BLOCK')
    import date_proof
    monkeypatch.setattr(date_proof, 'prove_letter_dates',
                        lambda *a, **k: {'changed': [], 'originals': {}})
    real_finalize = od.finalize_one_brain_letter

    def finalize_then_add(parsed, children, **kw):
        out = real_finalize(parsed, children, **kw)
        out.setdefault('events', []).append(
            {'title': 'Added after the finalizer', 'date': '2026-10-20',
             'gmail_id': 'g1', 'child': 'Lucie'})
        return out
    monkeypatch.setattr(od, 'finalize_one_brain_letter', finalize_then_add)

    db = MagicMock()
    db.get_user.return_value = {'id': 7, 'email': 'alixgrosbard@gmail.com',
                                'display_name': 'Alix', 'timezone': 'America/New_York'}
    db.get_user_children.return_value = [{'name': 'Lucie'}]
    db.get_open_action_items.return_value = []
    db.get_week_ahead_events.return_value = []
    db.get_parent_decisions_for_facts.return_value = []
    email = {'id': 'g1', 'gmail_id': 'g1', 'threadId': 'tg1',
             'received_at': '1760500000000',
             'date': 'Wed, 15 Oct 2026 07:00:00 -0400',
             'sender': 'Teacher <t@school.org>', 'subject': 'Picture day Friday',
             'body': 'Picture day is Friday Oct 17 for Lucie.',
             '_source_archive_body': 'Picture day is Friday Oct 17 for Lucie.'}
    monkeypatch.setattr(od, '_lookback_already_claimed', lambda *a, **k: True)
    out = od.run_oneshot_digest(
        db, 7, persist=True, as_of='2026-10-15', check=False,
        school_retry_emails=[], school_retry_may1_emails=[],
        live_source_loader=lambda mode, as_of: [dict(email)])
    assert 'error' not in out, out.get('error')
    asked = [c['asked'] for c in calls if c['asked']]
    assert asked == [['Picture day'], ['Added after the finalizer']]
    titles = [r['title'] for r in out['events']]
    assert 'Picture day' in titles and 'Added after the finalizer' in titles


# ------------------------------------------- issue 672 (Oct 18, first day)
# The second read's first full morning acting: 18 changes in 13 letters.
# Six last days and one filled date were right. Nine dropped detail
# sentences were wrong in at least three cases, one event date moved off a
# sign-up date and was stored, and one 9:05 start time came from a reply
# header. Drops and moves are watched now; fills, last days and times act,
# and a time needs its AM or PM and never comes from a header line.

SUNDAY = date(2026, 10, 18)


def _run_on(letter_day, parsed, emails, answer):
    reader = FakeReader(answer)
    return dsr.read_letter(parsed, emails, letter_day=letter_day,
                           client=reader, model='fake')


def test_no_class_this_sunday_in_a_sunday_letter_is_kept():
    em = {'gmail_id': 'sss1', 'date': 'Thu, 15 Oct 2026 10:00:00 -0400',
          'subject': 'No class this Sunday', 'sender': 'Super Soccer Stars <hi@sss.com>',
          'body': 'Super Soccer Stars: no class this Sunday. See you the following week.'}
    row = {'title': 'Super Soccer Stars: no class', 'date': '2026-10-18',
           'gmail_id': 'sss1', 'description': 'No class this Sunday.'}
    parsed = {'events': [row], 'action_items': []}
    out = _run_on(SUNDAY, parsed, [em], _rows(
        {'idx': 1, 'verdict': 'unsupported_detail', 'sentence': 'No class this Sunday.'}))
    assert row['description'] == 'No class this Sunday.'
    assert out['changes'] == [] and out['applied'] == 0


def test_a_to_dos_this_monday_and_todays_game_are_kept():
    em = {'gmail_id': 'insp1', 'date': 'Wed, 14 Oct 2026 09:00:00 -0400',
          'subject': 'Mold & dust inspection Tuesday', 'sender': 'Building <b@x.org>',
          'body': 'The mold & dust inspection is Tuesday, October 20. Please close '
                  'windows the day before.'}
    game = {'gmail_id': 'snap1', 'date': 'Wed, 14 Oct 2026 09:00:00 -0400',
            'subject': 'Sting game Sunday', 'sender': 'TeamSnap <no@teamsnap.com>',
            'body': "Log William's availability for the league game vs. Sting Brave "
                    "on Sunday, October 18."}
    todo = {'task': 'Close windows the day before the mold & dust inspection',
            'deadline': '2026-10-19', 'gmail_id': 'insp1',
            'description': "Do this Monday, the day before Tuesday's inspection."}
    todo2 = {'task': "Add William's Sting game availability in TeamSnap",
             'deadline': '2026-10-18', 'gmail_id': 'snap1',
             'description': "Log availability for today's league game vs. Sting Brave."}
    parsed = {'events': [], 'action_items': [todo, todo2]}
    out = _run_on(SUNDAY, parsed, [em, game], _rows(
        {'idx': 1, 'verdict': 'unsupported_detail',
         'sentence': "Do this Monday, the day before Tuesday's inspection."},
        {'idx': 2, 'verdict': 'unsupported_detail',
         'sentence': "Log availability for today's league game vs. Sting Brave."}))
    assert todo['description'].startswith('Do this Monday')
    assert todo2['description'].startswith('Log availability for today')
    assert out['changes'] == []


def test_a_sign_up_date_beside_the_conference_never_moves_it():
    em = {'gmail_id': 'ps9', 'date': 'Wed, 14 Oct 2026 09:00:00 -0400',
          'subject': 'Parent/Teacher Conferences', 'sender': 'PS9 <pta@ps9.org>',
          'body': 'Parent/Teacher Conferences sign-ups open Monday, November 2. '
                  'Conferences are Thursday, November 5, afternoon and evening.'}
    row = {'title': 'PS9: Parent/Teacher Conferences', 'date': '2026-11-05',
           'gmail_id': 'ps9', 'event_id': 'ev-ps9'}
    parsed = {'events': [row], 'action_items': []}

    class DB:
        calls = []

        def update_item_attribution_and_date(self, *a, **k):
            self.calls.append((a, k))
            return True

    out = _run_on(SUNDAY, parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-11-02',
         'quote': 'Parent/Teacher Conferences sign-ups open Monday, November 2'}))
    assert row['date'] == '2026-11-05'
    assert out['changes'] == []
    assert dsr.store_corrections(DB(), 'u1', parsed) == 0
    assert DB.calls == []


def test_a_send_time_on_a_reply_header_never_becomes_a_start_time():
    em = {'gmail_id': 'bf1', 'date': 'Fri, 16 Oct 2026 12:00:00 -0400',
          'subject': 'Re: Book Fair', 'sender': 'PTA <pta@ps102.org>',
          'body': 'Reminder that the Book Fair runs all week in the library.\n\n'
                  'On Thu, Oct 15, 2026 at 9:05 AM PS. 102 Book Fair <pta@ps102.org> wrote:\n'
                  '> The Book Fair is coming.'}
    row = {'title': 'PS. 102: Book Fair', 'date': '2026-10-19', 'gmail_id': 'bf1',
           'time': ''}
    parsed = {'events': [row], 'action_items': []}
    out = _run_on(SUNDAY, parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '9:05 AM',
         'quote': 'On Thu, Oct 15, 2026 at 9:05 AM PS. 102 Book Fair <pta@ps102.org> wrote:'}))
    assert row['time'] == ''
    assert out['changes'] == []
    assert 'reply or forward header' in out['verdicts'][0]['reason']


def test_a_wrapped_reply_header_never_sets_a_start_time():
    # Astra, PR 674: the header broke before "wrote:", so no single line
    # was a header, and the Book Fair took 9:05 AM from a send time.
    em = {'gmail_id': 'bf3', 'date': 'Fri, 16 Oct 2026 12:00:00 -0400',
          'subject': 'Re: Book Fair', 'sender': 'PTA <pta@ps102.org>',
          'body': 'Reminder that the Book Fair runs all week in the library.\n\n'
                  'On Thu, Oct 15, 2026 at 9:05 AM PS. 102 Book Fair\n'
                  '<pta@ps102.org> wrote:\n'
                  '> The Book Fair is coming.'}
    row = {'title': 'PS. 102: Book Fair', 'date': '2026-10-19', 'gmail_id': 'bf3',
           'time': ''}
    parsed = {'events': [row], 'action_items': []}
    out = _run_on(SUNDAY, parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '9:05 AM',
         'quote': 'On Thu, Oct 15, 2026 at 9:05 AM PS. 102 Book Fair'}))
    assert row['time'] == ''
    assert out['changes'] == [] and out['applied'] == 0
    assert 'reply or forward header' in out['verdicts'][0]['reason']


def test_a_quote_straddling_the_header_and_the_next_line_never_sets_a_start_time():
    # Astra, PR 674: the quote carried the end of the header plus the
    # quoted line under it, so it sat on no one header line.
    em = {'gmail_id': 'bf4', 'date': 'Fri, 16 Oct 2026 12:00:00 -0400',
          'subject': 'Re: Book Fair', 'sender': 'PTA <pta@ps102.org>',
          'body': 'Reminder that the Book Fair runs all week in the library.\n\n'
                  'On Thu, Oct 15, 2026 at 9:05 AM PS. 102 Book Fair <pta@ps102.org> wrote:\n'
                  '> The Book Fair is in the library all week.'}
    row = {'title': 'PS. 102: Book Fair', 'date': '2026-10-19', 'gmail_id': 'bf4',
           'time': ''}
    parsed = {'events': [row], 'action_items': []}
    out = _run_on(SUNDAY, parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '9:05 AM',
         'quote': 'at 9:05 AM PS. 102 Book Fair <pta@ps102.org> wrote: '
                  '> The Book Fair is in the library all week'}))
    assert row['time'] == ''
    assert out['changes'] == [] and out['applied'] == 0
    assert 'reply or forward header' in out['verdicts'][0]['reason']
    # An Outlook header reads the same way.
    em2 = dict(em, gmail_id='bf5',
               body='From: PTA\nSent: Thursday, October 15, 2026 9:05 AM\nTo: Parents\n'
                    'Subject: Book Fair\n\nThe Book Fair is in the library all week.')
    row = {'title': 'PS. 102: Book Fair', 'date': '2026-10-19', 'gmail_id': 'bf5',
           'time': ''}
    parsed = {'events': [row], 'action_items': []}
    out = _run_on(SUNDAY, parsed, [em2], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '9:05 AM',
         'quote': 'October 15, 2026 9:05 AM To: Parents Subject: Book Fair '
                  'The Book Fair is in the library all week'}))
    assert row['time'] == ''
    assert out['changes'] == [] and out['applied'] == 0


def test_a_clock_the_body_states_outside_the_header_still_sets_the_time():
    em = {'gmail_id': 'bf6', 'date': 'Fri, 16 Oct 2026 12:00:00 -0400',
          'subject': 'Re: Book Fair', 'sender': 'PTA <pta@ps102.org>',
          'body': 'The Book Fair opens at 9:05 AM on Monday, October 19.\n\n'
                  'On Thu, Oct 15, 2026 at 9:05 AM PS. 102 Book Fair\n'
                  '<pta@ps102.org> wrote:\n'
                  '> The Book Fair is coming.'}
    row = {'title': 'PS. 102: Book Fair', 'date': '2026-10-19', 'gmail_id': 'bf6',
           'time': ''}
    parsed = {'events': [row], 'action_items': []}
    out = _run_on(SUNDAY, parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '9:05 AM',
         'quote': 'The Book Fair opens at 9:05 AM on Monday, October 19'}))
    assert row['time'] == '9:05 AM'
    assert out['applied'] == 1


def test_the_closing_clock_of_a_range_is_never_a_start_when_the_opening_one_is_bare():
    # Astra, PR 674: skipping the bare 09:00 before the range test made
    # 17:00 a start, and the Book Fair took 5:00 PM.
    em = {'gmail_id': 'bf7', 'date': 'Fri, 16 Oct 2026 12:00:00 -0400',
          'subject': 'Book Fair', 'sender': 'PTA <pta@ps102.org>',
          'body': 'The Book Fair runs 09:00 to 17:00 in the library on Monday, October 19.'}
    row = {'title': 'PS. 102: Book Fair', 'date': '2026-10-19', 'gmail_id': 'bf7',
           'time': ''}
    parsed = {'events': [row], 'action_items': []}
    out = _run_on(SUNDAY, parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '5:00 PM',
         'quote': 'The Book Fair runs 09:00 to 17:00 in the library on Monday, October 19'}))
    assert row['time'] == ''
    assert out['changes'] == [] and out['applied'] == 0
    assert 'ends' in out['verdicts'][0]['reason']
    assert dsr._quote_clocks('The Book Fair runs 09:00 to 17:00') == ([], ['17:00'])
    assert dsr._quote_clocks('Doors open 9:30 until 11:00') == ([], ['11:00'])


def test_a_deeply_quoted_line_does_not_stall_the_read():
    # Astra, PR 674 round 2: the header-line test backtracked exponentially
    # on a line of thirty ">" and ran past two seconds through read_letter.
    import time
    em = {'gmail_id': 'bf8', 'date': 'Fri, 16 Oct 2026 12:00:00 -0400',
          'subject': 'Book Fair', 'sender': 'PTA <pta@ps102.org>',
          'body': 'The Book Fair opens at 9:05 AM on Monday, October 19.\n'
                  + ('>' * 30) + ' Old quoted text.\n'
                  + ('> ' * 40) + 'More old quoted text.\n'}
    row = {'title': 'PS. 102: Book Fair', 'date': '2026-10-19', 'gmail_id': 'bf8',
           'time': ''}
    parsed = {'events': [row], 'action_items': []}
    started = time.monotonic()
    out = _run_on(SUNDAY, parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '9:05 AM',
         'quote': 'The Book Fair opens at 9:05 AM on Monday, October 19'}))
    assert time.monotonic() - started < 2.0
    assert row['time'] == '9:05 AM'
    assert out['applied'] == 1
    # The header shapes still match with the linear prefix.
    assert dsr._HEADER_LINE_RE.match('> > On Thu, Oct 15, 2026 at 9:05 AM PTA wrote:')
    assert dsr._HEADER_LINE_RE.match('>>> From: PTA')
    assert not dsr._HEADER_LINE_RE.match('>' * 30 + ' Old quoted text.')


def test_a_quote_padded_with_thousands_of_spaces_does_not_stall_the_read():
    # Astra, PR 674 round 3: the timezone-near-clock pattern went quadratic
    # on a long run of spaces inside the reader's quote and ran past two
    # seconds through read_letter.
    import time
    em = {'gmail_id': 'bf9', 'date': 'Fri, 16 Oct 2026 12:00:00 -0400',
          'subject': 'Book Fair', 'sender': 'PTA <pta@ps102.org>',
          'body': 'The Book Fair opens at 9:05 AM in the library on Monday, October 19.'}
    row = {'title': 'PS. 102: Book Fair', 'date': '2026-10-19', 'gmail_id': 'bf9',
           'time': ''}
    parsed = {'events': [row], 'action_items': []}
    started = time.monotonic()
    out = _run_on(SUNDAY, parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '9:05 AM',
         'quote': 'The Book Fair opens at 9:05 AM' + ' ' * 8000 + 'in the library'}))
    assert time.monotonic() - started < 2.0
    # The folded quote is still found in the email, so the time still sets.
    assert row['time'] == '9:05 AM'
    assert out['applied'] == 1
    # A padded detail sentence takes the same door.
    row2 = {'title': 'PS. 102: Book Fair', 'date': '2026-10-19', 'gmail_id': 'bf9',
            'description': 'Opens at 9:05 AM.'}
    parsed2 = {'events': [row2], 'action_items': []}
    started = time.monotonic()
    _run_on(SUNDAY, parsed2, [em], _rows(
        {'idx': 1, 'verdict': 'unsupported_detail',
         'sentence': 'Opens at' + ' ' * 8000 + '9:05 AM.'}))
    assert time.monotonic() - started < 2.0
    # Every pattern in the module stays fast on a long run of spaces.
    import re
    long_runs = ['The Book Fair opens at 9:05 AM' + ' ' * 8000 + 'in the library',
                 '6:00 PM' + ' ' * 6000 + 'to 9:00 PM', ' ' * 8000 + 'x',
                 'Oct 3' + (', 10' * 3000)]
    for name, rx in vars(dsr).items():
        if not isinstance(rx, re.Pattern):
            continue
        for probe in long_runs:
            started = time.monotonic()
            rx.match(probe)
            assert time.monotonic() - started < 0.5, name
    assert dsr._TZ_NEAR_CLOCK_RE.search('at 1:00 PM (PST)')
    assert dsr._TZ_NEAR_CLOCK_RE.search('at 1:00 PM PST')
    assert not dsr._TZ_NEAR_CLOCK_RE.search('at 1:00 PM in the gym')


def test_folding_whitespace_keeps_line_boundaries_between_events():
    # Astra, PR 674 round 4: folding newlines away merged "Book Fair" with
    # the next line, "Bake Sale: October 19 at 7pm", so an undated Book
    # Fair took October 19 and a dated one took 7:00 PM.
    em = {'gmail_id': 'bf10', 'date': 'Fri, 16 Oct 2026 12:00:00 -0400',
          'subject': 'PTA news', 'sender': 'PTA <pta@ps102.org>',
          'body': 'Book Fair\nBake Sale: October 19 at 7pm\n'}
    quote = 'Book Fair\nBake Sale: October 19 at 7pm'
    row = {'title': 'PS. 102: Book Fair', 'date': '', 'gmail_id': 'bf10'}
    parsed = {'events': [row], 'action_items': []}
    out = _run_on(SUNDAY, parsed, [em], _rows(
        {'idx': 1, 'verdict': 'missing_date', 'date': '2026-10-19', 'quote': quote}))
    assert row['date'] == ''
    assert out['changes'] == [] and out['applied'] == 0

    class DB:
        calls = []

        def update_item_attribution_and_date(self, *a, **k):
            self.calls.append((a, k))
            return True
    assert dsr.store_corrections(DB(), 'u1', parsed) == 0 and DB.calls == []

    row = {'title': 'PS. 102: Book Fair', 'date': '2026-10-19', 'gmail_id': 'bf10',
           'time': ''}
    parsed = {'events': [row], 'action_items': []}
    out = _run_on(SUNDAY, parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '7pm', 'quote': quote}))
    assert row['time'] == ''
    assert out['changes'] == [] and out['applied'] == 0
    # The fold itself: spaces collapse, blank lines collapse, newlines stay.
    assert dsr._fold_ws('Book  Fair\n\n\n  Bake   Sale \r\n x') == 'Book Fair\nBake Sale\nx'


def test_a_reader_quote_that_drops_the_source_newline_is_read_as_the_source_writes_it():
    # Astra, PR 674 round 5: the reader handed back the two lines as one,
    # "Book Fair Bake Sale: October 19 at 7pm"; the quote matched the
    # source (whitespace is folded for the match) and the clause reader
    # then saw one clause. The quote is now re-read as the SOURCE's slice,
    # with the source's own line boundary.
    em = {'gmail_id': 'bf11', 'date': 'Fri, 16 Oct 2026 12:00:00 -0400',
          'subject': 'PTA news', 'sender': 'PTA <pta@ps102.org>',
          'body': 'Book Fair\nBake Sale: October 19 at 7pm\n'}
    quote = 'Book Fair Bake Sale: October 19 at 7pm'
    row = {'title': 'PS. 102: Book Fair', 'date': '', 'gmail_id': 'bf11'}
    parsed = {'events': [row], 'action_items': []}
    out = _run_on(SUNDAY, parsed, [em], _rows(
        {'idx': 1, 'verdict': 'missing_date', 'date': '2026-10-19', 'quote': quote}))
    assert row['date'] == ''
    assert out['changes'] == [] and out['applied'] == 0

    class DB:
        calls = []

        def update_item_attribution_and_date(self, *a, **k):
            self.calls.append((a, k))
            return True
    assert dsr.store_corrections(DB(), 'u1', parsed) == 0 and DB.calls == []

    row = {'title': 'PS. 102: Book Fair', 'date': '2026-10-19', 'gmail_id': 'bf11',
           'time': ''}
    parsed = {'events': [row], 'action_items': []}
    out = _run_on(SUNDAY, parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '7pm', 'quote': quote}))
    assert row['time'] == ''
    assert out['changes'] == [] and out['applied'] == 0
    # The same words on ONE source line still date the row.
    em2 = dict(em, gmail_id='bf12', body='Book Fair Bake Sale: October 19 at 7pm\n')
    row = {'title': 'PS. 102: Book Fair Bake Sale', 'date': '', 'gmail_id': 'bf12'}
    parsed = {'events': [row], 'action_items': []}
    out = _run_on(SUNDAY, parsed, [em2], _rows(
        {'idx': 1, 'verdict': 'missing_date', 'date': '2026-10-19', 'quote': quote}))
    assert row['date'] == '2026-10-19'
    assert out['applied'] == 1
    # The slice is the source's own, curly quote and all (a non-breaking
    # space folds like any space).
    src = 'Hi!\n\nThe  Book\u00a0Fair\u2019s   night\nBake Sale: Oct 19'
    assert dsr._as_in_source("the book fair's night bake sale: oct 19", src) == \
        'The Book Fair\u2019s night\nBake Sale: Oct 19'
    assert dsr._as_in_source('not in it', src) == 'not in it'


def test_a_bare_clock_with_no_am_or_pm_never_sets_a_start_time():
    em = {'gmail_id': 'bf2', 'date': 'Fri, 16 Oct 2026 12:00:00 -0400',
          'subject': 'Book Fair', 'sender': 'PTA <pta@ps102.org>',
          'body': 'The Book Fair opens at 9:05 in the library on Monday, October 19.'}
    row = {'title': 'PS. 102: Book Fair', 'date': '2026-10-19', 'gmail_id': 'bf2',
           'time': ''}
    parsed = {'events': [row], 'action_items': []}
    out = _run_on(SUNDAY, parsed, [em], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '9:05',
         'quote': 'The Book Fair opens at 9:05 in the library on Monday, October 19'}))
    assert row['time'] == ''
    assert out['changes'] == []
    # With its marker, the same sentence sets the time.
    em2 = dict(em, body=em['body'].replace('9:05', '9:05 AM'))
    row = {'title': 'PS. 102: Book Fair', 'date': '2026-10-19', 'gmail_id': 'bf2',
           'time': ''}
    parsed = {'events': [row], 'action_items': []}
    out = _run_on(SUNDAY, parsed, [em2], _rows(
        {'idx': 1, 'verdict': 'wrong_time', 'time': '9:05 AM',
         'quote': 'The Book Fair opens at 9:05 AM in the library on Monday, October 19'}))
    assert row['time'] == '9:05 AM'


def test_last_days_and_missing_dates_still_act():
    row = {'title': 'Pace Academy: ERB Testing for Grades 2-5', 'date': '2026-10-26',
           'gmail_id': 'pace1'}
    parsed = {'events': [row], 'action_items': []}
    out = _run_on(SUNDAY, parsed, [PACE], _rows(
        {'idx': 1, 'verdict': 'missing_end', 'end_date': '2026-10-29',
         'quote': 'Monday, Oct. 26 - Thursday, Oct. 29 - ERB Testing for Grades 2-5'}))
    assert row['end_date'] == '2026-10-29' and out['applied'] == 1


def test_watched_changes_are_logged_as_not_applied(capsys):
    row = {'title': 'Tsunami Cobb: 13U-14U Elite bootcamp', 'date': '2026-11-03',
           'gmail_id': 'tsu1'}
    parsed = {'events': [row], 'action_items': []}
    _run(parsed, [TSUNAMI], _rows(
        {'idx': 1, 'verdict': 'wrong_date', 'date': '2026-10-24',
         'quote': 'October 24 Bootcamp for 13U-14U Elite teams'}))
    text = capsys.readouterr().out
    assert 'watched=1' in text
    assert "WATCH event 'Tsunami Cobb: 13U-14U Elite bootcamp' 2026-11-03 -> 2026-10-24" in text
    assert 'not applied' in text
