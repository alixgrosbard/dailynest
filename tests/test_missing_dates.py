"""Near-term rows keep the date their source mail actually states.

Mark Anfang, delivered 2026-08-27 (Resend HTML e17f0615): Game 1 vs
Yonkers Force and East River imaging rendered Ongoing, while Week 2
(Saturday September 19) and Game 6 (Saturday October 17) on the same
team were dated. The opener already named Saturday and Thursday. This
module fills only when the cited mail states exactly one date next to
this row's own words — never invents, never reads a round-up.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from datetime import date as _date

import missing_dates as md
import oneshot_digest


TODAY = '2026-08-27'

SCHEDULE_EMAIL = {
    'gmail_id': '15fc9e212260',
    'sender': 'coach@scarsdaleraiders.org',
    'subject': '2026 Raider Football schedule',
    'date': '2026-08-10',
    'body': (
        'Scarsdale Raider Football 2026\n'
        'Game 1 vs. Yonkers Force (Home) — Saturday, September 5\n'
        'Week 2 Game vs. John Jay East Fishkill (Away) — Saturday, September 19\n'
        'Game 6 at Yonkers Brave (Away) — Saturday, October 17\n'
        'JV Football Week 7: Scarsdale HS vs. North Rockland HS (Home) — '
        'Saturday, October 24 9:30 AM\n'
    ),
}

IMAGING_EMAIL = {
    'gmail_id': 'er-imaging-01',
    'sender': 'noreply@eastriverimaging.com',
    'subject': 'Appointment confirmation — East River Medical Imaging',
    'date': '2026-08-20',
    'body': (
        'This confirms Jay Anfang\'s appointment at East River Medical '
        'Imaging on Thursday, September 3, 2026 at 10:45 AM.\n'
        'Please pre-register online before you arrive.\n'
    ),
}

NO_DATE_EMAIL = {
    'gmail_id': 'snack-01',
    'sender': 'team@scarsdaleraiders.org',
    'subject': 'Snack sign-up coming soon',
    'date': '2026-08-26',
    'body': (
        'We will send the snack schedule for the season once the roster '
        'is final. No date yet — hang tight.\n'
    ),
}


def _parsed():
    return {
        'events': [
            {'title': 'Scarsdale Raider Football: Game 1 vs. Yonkers Force (Home)',
             'date': None, 'child': 'Jay', 'gmail_id': '15fc9e212260'},
            {'title': 'East River Medical Imaging Appointment',
             'date': None, 'time': '10:45 AM', 'child': 'Jay',
             'gmail_id': 'er-imaging-01'},
            {'title': 'Scarsdale Raider Football: Week 2 Game vs. John Jay East Fishkill (Away)',
             'date': '2026-09-19', 'child': 'Jay', 'gmail_id': '15fc9e212260'},
            {'title': 'Scarsdale Raider Football: Game 6 at Yonkers Brave (Away)',
             'date': '2026-10-17', 'child': 'Jay', 'gmail_id': '15fc9e212260'},
            {'title': 'Team snack sign-up',
             'date': None, 'child': 'Jay', 'gmail_id': 'snack-01'},
        ],
        'action_items': [],
    }


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv('MISSING_DATES_W0', '1')


@pytest.fixture
def flag_off(monkeypatch):
    monkeypatch.delenv('MISSING_DATES_W0', raising=False)


def _recover(parsed, emails=None, today=TODAY):
    return md.recover_missing_dates(
        parsed, emails or (SCHEDULE_EMAIL, IMAGING_EMAIL, NO_DATE_EMAIL),
        today_iso=today, is_store_floor=oneshot_digest._is_store_floor)


def test_flag_off_is_byte_identical(flag_off):
    parsed = _parsed()
    before = [dict(r) for r in parsed['events']]
    _recover(parsed)
    assert [r.get('date') for r in parsed['events']] == [
        r.get('date') for r in before]
    assert not any(r.get('_missing_date_filled') for r in parsed['events'])


def test_game_1_gains_the_date_in_the_schedule(flag_on):
    parsed = _parsed()
    _recover(parsed)
    row = parsed['events'][0]
    assert str(row.get('date') or '').startswith('2026-09-05')
    assert row['_missing_date_filled'] == '2026-09-05'


def test_week_2_and_game_6_keep_the_dates_they_already_had(flag_on):
    parsed = _parsed()
    _recover(parsed)
    assert str(parsed['events'][2]['date']).startswith('2026-09-19')
    assert str(parsed['events'][3]['date']).startswith('2026-10-17')
    assert not parsed['events'][2].get('_missing_date_filled')
    assert not parsed['events'][3].get('_missing_date_filled')


def test_week_2_fills_if_it_also_arrived_undated(flag_on):
    parsed = _parsed()
    parsed['events'][2]['date'] = None
    _recover(parsed)
    assert str(parsed['events'][2].get('date') or '').startswith('2026-09-19')


def test_imaging_gains_thursday_and_keeps_the_clock(flag_on):
    parsed = _parsed()
    _recover(parsed)
    row = parsed['events'][1]
    assert str(row.get('date') or '').startswith('2026-09-03')
    assert '10:45' in (row.get('date') or '') + ' ' + (row.get('time') or '')


def test_a_row_with_no_date_in_its_mail_stays_undated(flag_on):
    parsed = _parsed()
    _recover(parsed)
    assert not parsed['events'][4].get('date')
    assert not parsed['events'][4].get('_missing_date_filled')


def test_a_roundup_cannot_fill_a_date(flag_on):
    from test_roundup_source import ROUNDUP_EMAIL
    parsed = {'events': [{
        'title': 'Ramapo Country Day Camp: Theme Day',
        'date': None, 'child': 'Lucie',
        'gmail_id': ROUNDUP_EMAIL['gmail_id'],
    }], 'action_items': []}
    body = ROUNDUP_EMAIL['body'] + (
        '\n    * **Ramapo:** Lucie has Theme Day today\n')
    em = dict(ROUNDUP_EMAIL, body=body)
    _recover(parsed, emails=(em,), today='2026-08-27')
    assert not parsed['events'][0].get('date')


def test_store_floor_rows_are_left_alone(flag_on):
    parsed = _parsed()
    parsed['events'][0]['_from_store'] = True
    _recover(parsed)
    assert not parsed['events'][0].get('date')


def test_sibling_games_do_not_steal_each_others_dates(flag_on):
    """Force vs Brave share Yonkers; each line must keep its own Saturday."""
    parsed = {
        'events': [
            {'title': 'Scarsdale Raider Football: Game 1 vs. Yonkers Force (Home)',
             'date': None, 'gmail_id': '15fc9e212260'},
            {'title': 'Scarsdale Raider Football: Game 6 at Yonkers Brave (Away)',
             'date': None, 'gmail_id': '15fc9e212260'},
        ],
        'action_items': [],
    }
    _recover(parsed, emails=(SCHEDULE_EMAIL,))
    assert str(parsed['events'][0].get('date') or '').startswith('2026-09-05')
    assert str(parsed['events'][1].get('date') or '').startswith('2026-10-17')


def test_relative_from_stale_mail_is_not_resolved(flag_on):
    """'this Saturday' in a July email is how a wrong Saturday is born."""
    em = {
        'gmail_id': 'old-sat',
        'sender': 'coach@x.org',
        'subject': 'scrimmage',
        'date': '2026-07-12',
        'body': 'Preseason scrimmage is this Saturday at the rec field.',
    }
    parsed = {'events': [{
        'title': 'Scarsdale Rec: Tackle Football Preseason Scrimmage',
        'date': None, 'gmail_id': 'old-sat',
    }], 'action_items': []}
    _recover(parsed, emails=(em,), today='2026-08-27')
    assert not parsed['events'][0].get('date')


def test_relative_from_recent_mail_fills(flag_on):
    em = {
        'gmail_id': 'recent-sat',
        'sender': 'coach@x.org',
        'subject': 'scrimmage this Saturday',
        'date': '2026-08-26',
        'body': 'Jay\'s tackle football preseason scrimmage is this Saturday '
                'at the rec field.',
    }
    parsed = {'events': [{
        'title': 'Scarsdale Rec: Tackle Football Preseason Scrimmage',
        'date': None, 'gmail_id': 'recent-sat',
    }], 'action_items': []}
    _recover(parsed, emails=(em,), today='2026-08-27')
    # Wed Aug 26 -> this Saturday = Aug 29
    assert str(parsed['events'][0].get('date') or '').startswith('2026-08-29')


def test_a_newsletters_other_item_does_not_date_this_row(flag_on):
    """The cross-wire this module must not become.

    "Picture Day order forms went home" names the row; "early dismissal
    is Friday, September 11" is a different item's date. Taking it is
    name-from-one-item, date-from-another — what roundup_source exists
    to stop. Undated is the right answer here.
    """
    news = {
        'gmail_id': 'news-1',
        'sender': 'news@ecfs.org',
        'subject': 'Fieldston Weekly',
        'date': '2026-08-27',
        'body': ('Welcome back!\n'
                 'Picture Day order forms went home in backpacks.\n'
                 'Reminder: early dismissal is Friday, September 11.\n'),
    }
    parsed = {'events': [{'title': 'Picture Day', 'date': None,
                          'child': 'Lucie', 'gmail_id': 'news-1'}],
              'action_items': []}
    _recover(parsed, emails=(news,))
    assert not parsed['events'][0].get('date')


def test_a_tuition_deadline_does_not_become_the_class_date(flag_on):
    em = {
        'gmail_id': 'x-1',
        'sender': 'office@school.org',
        'subject': 'Chess club',
        'date': '2026-08-27',
        'body': ('Chess club info attached.\n'
                 'Tuition is due by Friday, September 18.'),
    }
    parsed = {'events': [{'title': 'Chess Club', 'date': None,
                          'gmail_id': ''}], 'action_items': []}
    _recover(parsed, emails=(em,))
    assert not parsed['events'][0].get('date')


def test_back_to_school_night_is_not_the_form_deadline(flag_on):
    em = {
        'gmail_id': 'y-1',
        'sender': 'nurse@school.org',
        'subject': 'Health forms',
        'date': '2026-08-27',
        'body': 'Physical forms are in the portal. Back to school night '
                'is Thursday, September 10.',
    }
    parsed = {'events': [], 'action_items': [
        {'task': 'Submit physical forms', 'deadline': None,
         'gmail_id': 'y-1'}]}
    _recover(parsed, emails=(em,))
    assert not parsed['action_items'][0].get('deadline')


def test_game_1_in_late_october_does_not_steal_the_jv_saturday(flag_on):
    """Claude's blocker: after Sep 5 has passed, Game 1 must stay
    undated — not take the only remaining Saturday in the mail (JV
    Oct 24 9:30)."""
    parsed = {
        'events': [{
            'title': 'Scarsdale Raider Football: Game 1 vs. Yonkers Force (Home)',
            'date': None, 'gmail_id': '15fc9e212260',
        }],
        'action_items': [],
    }
    _recover(parsed, emails=(SCHEDULE_EMAIL,), today='2026-10-20')
    assert not parsed['events'][0].get('date')
    assert not parsed['events'][0].get('_missing_date_filled')


def test_picture_day_fills_when_the_date_is_on_its_own_line(flag_on):
    """A one-word title still fills if THAT line states the day."""
    em = {
        'gmail_id': 'pd-1',
        'sender': 'news@ecfs.org',
        'subject': 'Fieldston Weekly',
        'date': '2026-08-27',
        'body': ('Picture Day is Friday, September 11 in the gym.\n'
                 'Early dismissal is Thursday, September 10.\n'),
    }
    parsed = {'events': [{'title': 'Picture Day', 'date': None,
                          'gmail_id': 'pd-1'}],
              'action_items': []}
    _recover(parsed, emails=(em,))
    assert str(parsed['events'][0].get('date') or '').startswith('2026-09-11')


def test_this_saturday_reads_a_real_gmail_date_header(flag_on):
    """Prod Gmail `date` is RFC 2822, not ISO. 'this Saturday' from
    Wednesday Aug 26 is Aug 29."""
    em = {
        'gmail_id': 'rfc-sat',
        'sender': 'coach@x.org',
        'subject': 'scrimmage this Saturday',
        'date': 'Wed, 26 Aug 2026 06:12:03 -0400',
        'body': 'Jay\'s tackle football preseason scrimmage is this Saturday '
                'at the rec field.',
    }
    parsed = {'events': [{
        'title': 'Scarsdale Rec: Tackle Football Preseason Scrimmage',
        'date': None, 'gmail_id': 'rfc-sat',
    }], 'action_items': []}
    _recover(parsed, emails=(em,), today='2026-08-27')
    assert str(parsed['events'][0].get('date') or '').startswith('2026-08-29')


def test_imaging_stays_undated_if_the_day_is_on_another_line(flag_on):
    """Name on one line, date on another: undated is the plan's trade."""
    em = dict(IMAGING_EMAIL, body=(
        'This confirms Jay Anfang\'s appointment at East River Medical '
        'Imaging.\n'
        'Thursday, September 3, 2026 at 10:45 AM.\n'
    ))
    parsed = {'events': [{
        'title': 'East River Medical Imaging Appointment',
        'date': None, 'time': '10:45 AM', 'gmail_id': 'er-imaging-01',
    }], 'action_items': []}
    _recover(parsed, emails=(em,))
    assert not parsed['events'][0].get('date')


def test_a_token_inside_another_word_does_not_count(flag_on):
    """'force' in 'workforce' is not Yonkers Force."""
    em = {
        'gmail_id': 'wf-1',
        'sender': 'hr@office.com',
        'subject': 'staff',
        'date': '2026-08-27',
        'body': 'Yonkers workforce picnic is Saturday, September 12.\n',
    }
    parsed = {'events': [{
        'title': 'Scarsdale Raider Football: Game 1 vs. Yonkers Force (Home)',
        'date': None, 'gmail_id': 'wf-1',
    }], 'action_items': []}
    _recover(parsed, emails=(em,))
    assert not parsed['events'][0].get('date')


def test_two_matching_emails_do_not_guess_a_date(flag_on):
    """No cited gmail_id, two mails both mention the row: stay undated.
    Guessing the wrong Saturday is worse than Ongoing."""
    a = {
        'gmail_id': 'mail-a',
        'sender': 'coach@team.org',
        'subject': 'Game 1 vs Yonkers Force',
        'date': '2026-08-10',
        'body': 'Game 1 vs. Yonkers Force (Home) — Saturday, September 5\n',
    }
    b = {
        'gmail_id': 'mail-b',
        'sender': 'coach@team.org',
        'subject': 'Updated Game 1 vs Yonkers Force',
        'date': '2026-08-20',
        'body': 'Game 1 vs. Yonkers Force (Home) — Saturday, October 4\n',
    }
    parsed = {'events': [{
        'title': 'Game 1 vs. Yonkers Force (Home)',
        'date': None, 'child': 'Jay',
    }], 'action_items': []}
    _recover(parsed, emails=(a, b))
    assert not parsed['events'][0].get('date')
    assert not parsed['events'][0].get('_missing_date_filled')


def test_first_letter_does_not_show_the_same_event_twice(flag_on):
    """Fill after union. Two undated twins collapse, then one date."""
    a = {'title': 'East River Medical Imaging Appointment',
         'date': None, 'gmail_id': 'er-imaging-01'}
    b = {'title': 'East River Medical Imaging Appointment',
         'date': None, 'gmail_id': 'er-imaging-01'}
    parsed = oneshot_digest._union_parsed([
        {'events': [a], 'action_items': []},
        {'events': [b], 'action_items': []},
    ])
    assert len(parsed['events']) == 1
    _recover(parsed, emails=(IMAGING_EMAIL,))
    assert len(parsed['events']) == 1
    assert str(parsed['events'][0].get('date') or '').startswith('2026-09-03')


def test_flag_is_registered():
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), 'web_server.py'), encoding='utf-8').read()
    assert "('MISSING_DATES_W0', 'bool', None)" in src


# --------------------------------------------------------------------------
# Real Gmail Date headers (Claude review of PR #207, 2026-08-28)
# --------------------------------------------------------------------------

def test_parse_day_reads_a_real_gmail_date_header():
    """gmail_client._get_email_details stores the `Date:` header VERBATIM,
    so production rows carry RFC 2822. ISO-only parsing returned None for
    every real email, which made _email_anchor always None: the
    relative-date path ("this Saturday") could not run in production and
    abs_anchor silently degraded to today. Only the ISO fixtures in this
    file exercised it, so the suite passed on a path that was dead."""
    assert md._parse_day(
        'Wed, 27 Aug 2026 06:12:03 -0400') == _date(2026, 8, 27)
    assert md._parse_day(
        'Thu, 1 Jan 2026 00:00:00 +0000') == _date(2026, 1, 1)


def test_parse_day_still_reads_iso():
    assert md._parse_day('2026-08-27') == _date(2026, 8, 27)
    assert md._parse_day('2026-08-27T06:12:03Z') == _date(2026, 8, 27)


def test_parse_day_is_none_on_junk_never_raises():
    for bad in ('', None, 'not a date', 'Wednesday', '2026-13-45', 0, []):
        assert md._parse_day(bad) is None


def test_a_relative_date_resolves_on_a_real_header():
    """The whole point of the fix: 'this Saturday' has to work on mail
    shaped the way Gmail actually hands it to us."""
    email = {
        'gmail_id': 'rel-1',
        'sender': 'coach@scarsdaleraiders.org',
        'subject': 'Game 1 vs. Yonkers Force',
        'date': 'Wed, 2 Sep 2026 09:00:00 -0400',
        'body': 'Game 1 vs. Yonkers Force (Home) is this Saturday.\n',
    }
    got = md._fill_from_email(
        'Game 1 vs. Yonkers Force (Home)', email, _date(2026, 9, 2))
    assert got is not None, 'relative date should resolve on a real header'
    assert got['date'] == '2026-09-05'


def test_the_same_mail_with_an_iso_date_agrees():
    """Pins that the two header formats give the same answer, so an ISO
    fixture can never again certify behaviour real mail does not get."""
    body = 'Game 1 vs. Yonkers Force (Home) is this Saturday.\n'
    base = {'gmail_id': 'rel-2', 'sender': 'coach@scarsdaleraiders.org',
            'subject': 'Game 1 vs. Yonkers Force', 'body': body}
    iso = dict(base, date='2026-09-02')
    rfc = dict(base, date='Wed, 2 Sep 2026 09:00:00 -0400')
    title = 'Game 1 vs. Yonkers Force (Home)'
    assert (md._fill_from_email(title, iso, _date(2026, 9, 2))
            == md._fill_from_email(title, rfc, _date(2026, 9, 2)))
