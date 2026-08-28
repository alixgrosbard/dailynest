"""Near-term rows keep the date their source mail already stated.

Anchor is Mark Anfang's 2026-08-27 letter (Resend e17f0615, the HTML
Gmail showed). Game 1 vs Yonkers Force and the East River imaging
appointment rendered Ongoing; the same team's Week 2 (Sep 19) and
Game 6 (Oct 17) had days.
"""
import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import date_reader
import oneshot_digest
import roundup_corroboration
import roundup_source
import source_date_fill as sdf


TODAY = '2026-08-27'

GAME1 = 'Scarsdale Raider Football: Game 1 vs. Yonkers Force (Home)'
WEEK2 = 'Scarsdale Raider Football: Week 2 Game vs. John Jay East Fishkill (Away)'
GAME6 = 'Scarsdale Raider Football: Game 6 at Yonkers Brave (Away)'
IMAGING = 'East River Medical Imaging Appointment'

# The season schedule that dated Week 2 and Game 6. Game 1 is on the
# same sheet; the writer still returned it with date=null.
SCHEDULE_BODY = """
Scarsdale Rec Tackle Football 2026

Game 1 vs. Yonkers Force (Home) — Saturday, September 12
Week 2 Game vs. John Jay East Fishkill (Away) — Saturday, September 19
Game 6 at Yonkers Brave (Away) — Saturday, October 17
"""

# This week's newsletter restates Game 1 with no day. Rule 6 prefers it.
NEWSLETTER_BODY = """
Don't forget Game 1 vs. Yonkers Force this season, home opener.
Jay's Rec tackle football physical form is still open.
"""

IMAGING_BODY = """
Your appointment at East River Medical Imaging is Thursday,
September 3, 2026 at 10:45 AM. Please pre-register online.
"""

# A booster-club note that names no date anywhere.
BOOSTER_BODY = """
Join the Scarsdale football booster club if you would like to help
with snacks this season. Reply to this email to volunteer.
"""


def _emails():
    return [
        {'gmail_id': 'news1', 'sender': 'pta@scarsdale.org',
         'subject': 'This week at Scarsdale Rec',
         'date': '2026-08-26', 'body': NEWSLETTER_BODY},
        {'gmail_id': 'sched1', 'sender': 'rec@scarsdale.org',
         'subject': '2026 Tackle Football Schedule',
         'date': '2026-08-10', 'body': SCHEDULE_BODY},
        {'gmail_id': 'img1', 'sender': 'noreply@eastriverimaging.com',
         'subject': 'Appointment reminder',
         'date': '2026-08-20', 'body': IMAGING_BODY},
        {'gmail_id': 'boost1', 'sender': 'boosters@scarsdale.org',
         'subject': 'Booster club',
         'date': '2026-08-25', 'body': BOOSTER_BODY},
    ]


def _parsed():
    return {
        'summary': (
            "Saturday is Jay's preseason scrimmage, both schools start "
            "Tuesday, and Thursday is the East River imaging appointment "
            "after Wednesday's dinner with Jay."
        ),
        'events': [
            {'title': GAME1, 'date': None, 'time': '',
             'child': 'Jay', 'source_subject': 'This week at Scarsdale Rec',
             'source_email_num': 1},
            {'title': WEEK2, 'date': '2026-09-19', 'time': '',
             'child': 'Jay',
             'source_subject': '2026 Tackle Football Schedule',
             'source_email_num': 2},
            {'title': GAME6, 'date': '2026-10-17', 'time': '',
             'child': 'Jay',
             'source_subject': '2026 Tackle Football Schedule',
             'source_email_num': 2},
            {'title': IMAGING, 'date': None, 'time': '10:45 AM',
             'child': 'Jay', 'source_subject': 'Appointment reminder',
             'source_email_num': 3},
            {'title': 'Football booster club', 'date': None, 'time': '',
             'child': 'Jay', 'source_subject': 'Booster club',
             'source_email_num': 4},
        ],
        'action_items': [],
    }


def _on(monkeypatch):
    monkeypatch.setenv('ONESHOT_SOURCE_DATE_FILL', '1')


def _off(monkeypatch):
    monkeypatch.delenv('ONESHOT_SOURCE_DATE_FILL', raising=False)


def test_import_identity():
    """Measurement-parity: one distinctive-word helper, one round-up predicate."""
    assert sdf.distinctive_words is roundup_corroboration.distinctive_words
    assert sdf.is_roundup is roundup_source.is_roundup


def test_off_is_byte_identical(monkeypatch):
    _off(monkeypatch)
    parsed = _parsed()
    before = copy.deepcopy(parsed)
    out = sdf.fill_missing_dates(parsed, _emails(), TODAY)
    assert out == before


def test_game1_gets_september_12_from_the_schedule(monkeypatch):
    _on(monkeypatch)
    out = sdf.fill_missing_dates(_parsed(), _emails(), TODAY)
    by_title = {e['title']: e for e in out['events']}
    assert by_title[GAME1]['date'].startswith('2026-09-12')


def test_imaging_gets_september_3_and_keeps_its_clock(monkeypatch):
    _on(monkeypatch)
    out = sdf.fill_missing_dates(_parsed(), _emails(), TODAY)
    row = next(e for e in out['events'] if e['title'] == IMAGING)
    assert row['date'].startswith('2026-09-03')
    assert '10:45' in row['date'] or row['time'] == '10:45 AM'


def test_week2_and_game6_keep_the_dates_they_already_had(monkeypatch):
    _on(monkeypatch)
    out = sdf.fill_missing_dates(_parsed(), _emails(), TODAY)
    by_title = {e['title']: e for e in out['events']}
    assert by_title[WEEK2]['date'] == '2026-09-19'
    assert by_title[GAME6]['date'] == '2026-10-17'


def test_row_with_no_date_in_any_email_stays_undated(monkeypatch):
    _on(monkeypatch)
    out = sdf.fill_missing_dates(_parsed(), _emails(), TODAY)
    row = next(e for e in out['events'] if 'booster' in e['title'].lower())
    assert not row.get('date')


def test_shared_word_does_not_borrow_a_neighbours_day(monkeypatch):
    """'Football booster club' shares 'football' with the schedule.
    That is not a date for the booster note."""
    _on(monkeypatch)
    iso = sdf.date_for_title(
        'Football booster club', _emails(), sdf._parse_day(TODAY))
    assert iso is None


def test_game1_does_not_steal_game6_or_week2(monkeypatch):
    _on(monkeypatch)
    iso = sdf.date_for_title(
        GAME1, _emails(), sdf._parse_day(TODAY))
    assert iso == '2026-09-12'


def test_two_tied_dates_stay_undated(monkeypatch):
    _on(monkeypatch)
    emails = [{
        'gmail_id': 'ambig',
        'sender': 'coach@scarsdale.org',
        'subject': 'Force games',
        'date': '2026-08-20',
        'body': (
            'Yonkers Force at home September 12. '
            'Yonkers Force at home also October 3 if it rains.'
        ),
    }]
    parsed = {
        'events': [{'title': GAME1, 'date': None, 'time': '',
                    'child': 'Jay'}],
        'action_items': [],
    }
    out = sdf.fill_missing_dates(parsed, emails, TODAY)
    assert not out['events'][0].get('date')


def _planted_roundup():
    """The real CC round-up shape, with Game 1 planted on a fake Sep 4.

    If a round-up were allowed as a source, fill would stamp that
    invented Friday. The Ramapo letter is why it must not.
    """
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from test_roundup_source import ROUNDUP_EMAIL, SELF
    planted = dict(ROUNDUP_EMAIL)
    planted['body'] = (
        ROUNDUP_EMAIL['body']
        + '\n* **Football:** Game 1 vs. Yonkers Force on September 4\n'
    )
    return planted, SELF


def test_roundup_is_not_a_date_source(monkeypatch):
    _on(monkeypatch)
    roundup, self_email = _planted_roundup()
    assert roundup_source.is_roundup(roundup, self_email) is True
    parsed = {
        'events': [{'title': GAME1, 'date': None, 'time': '',
                    'child': 'Jay'}],
        'action_items': [],
    }
    out = sdf.fill_missing_dates(
        parsed, [roundup], TODAY, self_email=self_email)
    assert not out['events'][0].get('date')


def test_roundup_does_not_steal_the_schedule_date(monkeypatch):
    """Schedule says Sep 12. Round-up says Sep 4. The original wins."""
    _on(monkeypatch)
    roundup, self_email = _planted_roundup()
    out = sdf.fill_missing_dates(
        _parsed(), _emails() + [roundup], TODAY, self_email=self_email)
    by_title = {e['title']: e for e in out['events']}
    assert by_title[GAME1]['date'].startswith('2026-09-12')


def test_bare_weekday_is_not_a_date(monkeypatch):
    _on(monkeypatch)
    assert sdf.parse_stated_date('Thursday', TODAY) is None
    assert sdf.parse_stated_date('this Saturday', TODAY) is None
    assert sdf.parse_stated_date('Saturday, September 12, 2026', TODAY) == (
        '2026-09-12')


def test_normalize_rescues_weekday_prefixed_absolute_date(monkeypatch):
    """The writer followed the calendar strip and wrote the day as
    'Saturday, September 12, 2026' instead of ISO. Unflagged, that
    string becomes None and the row goes Ongoing."""
    _off(monkeypatch)
    data = {
        'events': [{'title': GAME1,
                    'date': 'Saturday, September 12, 2026',
                    'time': '', 'child': 'Jay'}],
        'action_items': [],
    }
    off = oneshot_digest._normalize_parsed(data, [{'name': 'Jay'}])
    assert off['events'][0]['date'] is None or not str(
        off['events'][0]['date']).startswith('2026-09-12')

    _on(monkeypatch)
    on = oneshot_digest._normalize_parsed(data, [{'name': 'Jay'}])
    assert str(on['events'][0]['date']).startswith('2026-09-12')


def test_normalize_rescues_action_deadline_the_same_way(monkeypatch):
    data = {
        'events': [],
        'action_items': [{
            'task': 'RSVP for Game 1 vs. Yonkers Force',
            'deadline': 'Friday, September 5, 2026',
            'child': 'Jay',
        }],
    }
    _off(monkeypatch)
    off = oneshot_digest._normalize_parsed(data, [{'name': 'Jay'}])
    assert not off['action_items'][0].get('deadline')

    _on(monkeypatch)
    on = oneshot_digest._normalize_parsed(data, [{'name': 'Jay'}])
    assert on['action_items'][0]['deadline'] == '2026-09-05'


def test_action_deadline_fills_from_source_mail(monkeypatch):
    _on(monkeypatch)
    emails = [{
        'gmail_id': 'rsvp1',
        'sender': 'coach@scarsdale.org',
        'subject': 'RSVP for Game 1',
        'date': '2026-08-20',
        'body': (
            'Please RSVP for Game 1 vs. Yonkers Force by Friday, '
            'September 5, 2026.'
        ),
    }]
    parsed = {
        'events': [],
        'action_items': [{
            'task': 'RSVP for Game 1 vs. Yonkers Force',
            'deadline': None,
            'child': 'Jay',
        }],
    }
    out = sdf.fill_missing_dates(parsed, emails, TODAY)
    assert out['action_items'][0]['deadline'] == '2026-09-05'


def test_find_dates_reads_the_fixture_schedule():
    """The fill pass is only as good as date_reader on this sheet."""
    hits = date_reader.find_dates(SCHEDULE_BODY, anchor=sdf._parse_day(TODAY))
    days = {h['date'] for h in hits}
    assert '2026-09-12' in days
    assert '2026-09-19' in days
    assert '2026-10-17' in days


def test_grade_band_in_title_is_not_a_date(monkeypatch):
    """A 9th/10th-grade row must not become September 10."""
    _on(monkeypatch)
    parsed = {
        'events': [{'title': '9/10 Grade Orientation', 'date': None,
                    'time': '', 'child': 'Jay',
                    'description': 'Bring a pencil'}],
        'action_items': [],
    }
    out = sdf.fill_missing_dates(parsed, [], TODAY)
    assert not out['events'][0].get('date')
    assert sdf.parse_stated_date('9/10', TODAY) is None
    assert sdf.parse_stated_date('9/10/2026', TODAY) == '2026-09-10'


def test_yearless_july_does_not_roll_into_next_year(monkeypatch):
    """Aug 27 + 'July 15' would become July 15 next year off the
    wall-clock roll. That is a wrong field. Leave it undated."""
    _on(monkeypatch)
    data = {
        'events': [{'title': GAME1, 'date': 'July 15', 'time': '',
                    'child': 'Jay'}],
        'action_items': [],
    }
    on = oneshot_digest._normalize_parsed(
        data, [{'name': 'Jay'}], TODAY)
    assert not on['events'][0].get('date')
    assert sdf.parse_stated_date('July 15', TODAY) is None
    assert sdf.parse_stated_date('July 15') is None


def test_yearless_september_still_rescues_when_letter_day_is_known(
        monkeypatch):
    _on(monkeypatch)
    data = {
        'events': [{'title': GAME1, 'date': 'September 12', 'time': '',
                    'child': 'Jay'}],
        'action_items': [],
    }
    on = oneshot_digest._normalize_parsed(
        data, [{'name': 'Jay'}], TODAY)
    assert str(on['events'][0]['date']).startswith('2026-09-12')
    # No letter day → refuse rather than guess the year.
    none = oneshot_digest._normalize_parsed(
        data, [{'name': 'Jay'}])
    assert not none['events'][0].get('date')
