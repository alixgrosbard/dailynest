"""A letter keeps the clock the email stated.

The Friday Oct 16 letters said "time to confirm" for a walkathon at
10:00 a.m., a parade at 11:00 AM, a party from 3:30–5:00 PM, and a dance
from 5:30 p.m. to 7:30 p.m. Another row showed "1:00 PM Pacific" as 1:00
PM in an Eastern family's letter. These are the same shapes, with no
real inboxes. Nothing is remembered between calls.
"""
import copy
import inspect
import time
from datetime import datetime, timezone

import pytest

import oneshot_digest as od
import stated_time as st


def _row(title, time='time to confirm', date='2026-10-17', **extra):
    row = {
        'title': title,
        'date': date,
        'time': time,
        'source_subject': extra.pop('source_subject', title),
        'gmail_id': extra.pop('gmail_id', 'msg-1'),
        'source_mailbox_user_id': extra.pop('source_mailbox_user_id', 'family-a'),
    }
    row.update(extra)
    return row


def _email(body, subject, when, gmail_id='msg-1', mailbox='family-a'):
    return {
        'id': gmail_id,
        'gmail_id': gmail_id,
        'subject': subject,
        'body': body,
        'date': when,
        'source_mailbox_user_id': mailbox,
    }


def _repair(row, emails, tz='America/New_York'):
    parsed = st.repair_stated_times(
        {'events': [row]}, emails, family_timezone=tz)
    return parsed['events'][0]


def test_one_email_with_a_clock_is_copied_verbatim():
    row = _row('Walkathon', source_subject='Walkathon this Saturday')
    email = _email(
        'Join us for the Walkathon Saturday, October 17, 2026, 10:00 a.m. '
        'The walk kicks off at 10:00 sharp.',
        'Walkathon this Saturday',
        'Thu, 01 Oct 2026 09:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == '10:00 a.m.'
    assert 'time to confirm' not in got['time']


def test_a_later_reminder_with_no_time_does_not_erase_the_clock():
    row = _row('Walkathon', gmail_id='msg-2',
               source_subject='Reminder: Walkathon')
    first = _email(
        'Walkathon on Saturday, October 17, 2026, 10:00 a.m.',
        'Walkathon this Saturday',
        'Thu, 01 Oct 2026 09:00:00 -0400', gmail_id='msg-1')
    reminder = _email(
        "Don't forget the walkathon. Wear sneakers.",
        'Reminder: Walkathon',
        'Thu, 15 Oct 2026 09:00:00 -0400', gmail_id='msg-2')
    got = _repair(row, [first, reminder])
    assert got['time'] == '10:00 a.m.'


def test_a_newer_email_with_a_different_clock_wins():
    row = _row('Walkathon', source_subject='Walkathon moved')
    first = _email(
        'Walkathon on Saturday, October 17, 2026, 10:00 a.m.',
        'Walkathon this Saturday',
        'Thu, 01 Oct 2026 09:00:00 -0400', gmail_id='msg-1')
    moved = _email(
        'The Walkathon is now 11:00 a.m. on Saturday, October 17.',
        'Walkathon moved',
        'Thu, 15 Oct 2026 09:00:00 -0400', gmail_id='msg-2')
    got = _repair(row, [first, moved], )
    assert got['time'] == '11:00 a.m.'


def test_a_newer_email_about_another_day_keeps_this_days_time():
    """Tuesday soccer stays at Tuesday's time when a newer email states Thursday."""
    tuesday = _row('Soccer', date='2026-10-13', gmail_id='msg-tue',
                   source_subject='Soccer on Tuesday')
    thursday = _row('Soccer', date='2026-10-15', gmail_id='msg-thu',
                    source_subject='Soccer on Thursday')
    tue_mail = _email(
        'Soccer on Tuesday, October 13 at 4:00 PM on the field.',
        'Soccer on Tuesday',
        'Mon, 12 Oct 2026 09:00:00 -0400', gmail_id='msg-tue')
    thu_mail = _email(
        'Soccer on Thursday, October 15 at 5:30 PM on the field.',
        'Soccer on Thursday',
        'Wed, 14 Oct 2026 09:00:00 -0400', gmail_id='msg-thu')
    other = _email(
        'Soccer on Tuesday, October 13 at 6:00 PM.',
        'Soccer on Tuesday',
        'Tue, 13 Oct 2026 08:00:00 -0400',
        gmail_id='msg-other', mailbox='family-b')
    emails = [tue_mail, thu_mail, other]
    got_tue = _repair(tuesday, emails)
    got_thu = _repair(thursday, emails)
    assert got_tue['time'] == '4:00 PM'
    assert '5:30' not in got_tue['time']
    assert '6:00' not in got_tue['time']
    assert got_thu['time'] == '5:30 PM'
    assert '4:00' not in got_thu['time']


def test_one_note_with_two_days_gives_each_day_its_own_time():
    email = _email(
        'Soccer is Tuesday, October 13 at 4:00 PM and '
        'Thursday, October 15 at 5:30 PM.',
        'Soccer this week',
        'Mon, 12 Oct 2026 09:00:00 -0400')
    tuesday = _repair(_row('Soccer', date='2026-10-13',
                           source_subject='Soccer this week'), [email])
    thursday = _repair(_row('Soccer', date='2026-10-15',
                            source_subject='Soccer this week'), [email])
    assert tuesday['time'] == '4:00 PM'
    assert thursday['time'] == '5:30 PM'


def test_a_weekday_with_no_calendar_date_stays_on_that_weekday():
    tuesday = _row('Soccer', date='2026-10-13', gmail_id='msg-tue',
                   source_subject='Soccer Tuesday')
    thursday = _row('Soccer', date='2026-10-15', gmail_id='msg-thu',
                    source_subject='Soccer Thursday')
    tue_mail = _email(
        'Soccer on Tuesday at 4:00 PM on the field.',
        'Soccer Tuesday',
        'Mon, 12 Oct 2026 09:00:00 -0400', gmail_id='msg-tue')
    thu_mail = _email(
        'Soccer on Thursday at 5:30 PM on the field.',
        'Soccer Thursday',
        'Wed, 14 Oct 2026 09:00:00 -0400', gmail_id='msg-thu')
    emails = [tue_mail, thu_mail]
    assert _repair(tuesday, emails)['time'] == '4:00 PM'
    assert _repair(thursday, emails)['time'] == '5:30 PM'


def test_a_bare_weekday_is_the_next_one_on_or_after_the_email():
    """Wed Oct 14 saying "Tuesday" means Oct 20, so Oct 13 keeps 4:00 PM."""
    earlier = _row('Soccer', date='2026-10-13', gmail_id='msg-tue',
                   source_subject='Soccer')
    later = _row('Soccer', date='2026-10-20', gmail_id='msg-next',
                 source_subject='Soccer')
    dated = _email(
        'Soccer on Tuesday, October 13 at 4:00 PM.',
        'Soccer',
        'Mon, 12 Oct 2026 09:00:00 -0400', gmail_id='msg-tue')
    bare = _email(
        'Soccer Tuesday at 6:00 PM.',
        'Soccer',
        'Wed, 14 Oct 2026 09:00:00 -0400', gmail_id='msg-next')
    emails = [dated, bare]
    assert _repair(earlier, emails)['time'] == '4:00 PM'
    assert _repair(later, emails)['time'] == '6:00 PM'


def test_plural_weekdays_keep_each_day():
    email = _email(
        'Practice is Tuesdays at 4:00 PM and Thursdays at 5:30 PM.',
        'Practice',
        'Mon, 12 Oct 2026 09:00:00 -0400')
    tuesday = _repair(_row('Practice', date='2026-10-13'), [email])
    thursday = _repair(_row('Practice', date='2026-10-15'), [email])
    later = _repair(_row('Practice', date='2026-10-20'), [email])
    assert tuesday['time'] == '4:00 PM'
    assert thursday['time'] == '5:30 PM'
    assert later['time'] == 'time to confirm'


def test_sat_and_sun_as_ordinary_words_are_not_days():
    """'sat' and 'sun' in a sentence are not Saturday and Sunday."""
    saturday = _row('Soccer', date='2026-10-17', gmail_id='msg-sat',
                    source_subject='Soccer')
    following = _row('Soccer', date='2026-10-24', gmail_id='msg-next',
                     source_subject='Soccer')
    sunday = _row('Soccer', date='2026-10-18', gmail_id='msg-sun',
                  source_subject='Soccer')
    short = _email(
        'Soccer on Sat. at 5:00 PM.',
        'Soccer',
        'Fri, 16 Oct 2026 09:00:00 -0400', gmail_id='msg-sat')
    ordinary = _email(
        'Soccer parents sat in the sun at 4:00 PM.',
        'Soccer',
        'Fri, 16 Oct 2026 18:00:00 -0400', gmail_id='msg-words')
    assert _repair(saturday, [short, ordinary])['time'] == '5:00 PM'
    assert _repair(following, [short, ordinary])['time'] == 'time to confirm'
    assert _repair(sunday, [ordinary])['time'] == 'time to confirm'
    alone = _row('Soccer', date='2026-10-17', source_subject='Soccer')
    assert _repair(alone, [ordinary])['time'] == 'time to confirm'
    after = _email(
        'Soccer at 5:00 PM and parents sat in the gym.',
        'Soccer',
        'Fri, 16 Oct 2026 09:00:00 -0400')
    kept = _row('Soccer', date='2026-10-17', source_subject='Soccer')
    assert _repair(kept, [after])['time'] == '5:00 PM'


def test_a_later_timed_day_does_not_steal_the_day_after_a_clock():
    email = _email(
        'Soccer Tuesday at 4:00 PM and at 5:30 PM on Thursday '
        'and Friday at 6:00 PM.',
        'Soccer',
        'Mon, 12 Oct 2026 09:00:00 -0400')
    tuesday = _repair(_row('Soccer', date='2026-10-13'), [email])
    thursday = _repair(_row('Soccer', date='2026-10-15'), [email])
    friday = _repair(_row('Soccer', date='2026-10-16'), [email])
    assert tuesday['time'] == '4:00 PM'
    assert thursday['time'] == '5:30 PM'
    assert friday['time'] == '6:00 PM'


def test_a_later_clock_can_introduce_the_next_day():
    email = _email(
        'Soccer Tuesday at 4:00 PM and at 5:30 PM on Thursday.',
        'Soccer',
        'Mon, 12 Oct 2026 09:00:00 -0400')
    tuesday = _repair(_row('Soccer', date='2026-10-13'), [email])
    thursday = _repair(_row('Soccer', date='2026-10-15'), [email])
    assert tuesday['time'] == '4:00 PM'
    assert thursday['time'] == '5:30 PM'


def test_two_clocks_on_the_named_day_stay_uncertain():
    email = _email(
        'Soccer Tuesday at 4:00 PM or 5:00 PM.',
        'Soccer',
        'Mon, 12 Oct 2026 09:00:00 -0400')
    got = _repair(_row('Soccer', date='2026-10-13'), [email])
    assert got['time'] == 'time to confirm'


def test_a_second_clock_stays_on_its_day():
    """Tuesday's other time does not knock out Thursday's."""
    email = _email(
        'Soccer Tuesday at 4:00 PM or 5:00 PM. Soccer Thursday at 6:00 PM.',
        'Soccer',
        'Mon, 12 Oct 2026 09:00:00 -0400')
    tuesday = _repair(_row('Soccer', date='2026-10-13'), [email])
    thursday = _repair(_row('Soccer', date='2026-10-15'), [email])
    assert tuesday['time'] == 'time to confirm'
    assert thursday['time'] == '6:00 PM'


def test_a_clock_written_before_its_day_stays_with_that_day():
    email = _email(
        'Soccer at 4:00 PM on Tuesday or at 5:30 PM on Thursday.',
        'Soccer',
        'Mon, 12 Oct 2026 09:00:00 -0400')
    tuesday = _repair(_row('Soccer', date='2026-10-13'), [email])
    thursday = _repair(_row('Soccer', date='2026-10-15'), [email])
    assert tuesday['time'] == '4:00 PM'
    assert thursday['time'] == '5:30 PM'


def test_the_same_clock_on_two_days_stays_on_both():
    email = _email(
        'Soccer Tuesday at 4:00 PM and Thursday at 4:00 PM.',
        'Soccer',
        'Mon, 12 Oct 2026 09:00:00 -0400')
    tuesday = _repair(_row('Soccer', date='2026-10-13'), [email])
    thursday = _repair(_row('Soccer', date='2026-10-15'), [email])
    assert tuesday['time'] == '4:00 PM'
    assert thursday['time'] == '4:00 PM'


def test_a_weekday_uses_the_familys_evening_not_utc():
    """Tuesday 9pm in New York is already Wednesday in UTC."""
    morning = _email(
        'Soccer on Tuesday at 4:00 PM.',
        'Soccer',
        'Tue, 13 Oct 2026 10:00:00 -0400', gmail_id='msg-am')
    morning['received_at'] = str(int(
        datetime(2026, 10, 13, 14, tzinfo=timezone.utc).timestamp() * 1000))
    evening = _email(
        'Soccer Tuesday at 6:00 PM.',
        'Soccer',
        'Wed, 14 Oct 2026 01:00:00 +0000', gmail_id='msg-pm')
    evening['received_at'] = str(int(
        datetime(2026, 10, 14, 1, tzinfo=timezone.utc).timestamp() * 1000))
    emails = [morning, evening]
    tuesday = _repair(_row('Soccer', date='2026-10-13'), emails)
    following = _repair(_row('Soccer', date='2026-10-20'), emails)
    assert tuesday['time'] == '6:00 PM'
    assert following['time'] == 'time to confirm'


def test_next_week_does_not_fill_this_week():
    this_week = _row('Soccer', date='2026-10-15', gmail_id='msg-this',
                     source_subject='Soccer this Thursday')
    next_week = _row('Soccer', date='2026-10-22', gmail_id='msg-next',
                     source_subject='Soccer next Thursday')
    emails = [
        _email('Soccer this Thursday at 4:00 PM.',
               'Soccer this Thursday',
               'Wed, 14 Oct 2026 09:00:00 -0400', gmail_id='msg-this'),
        _email('Soccer next Thursday at 5:30 PM.',
               'Soccer next Thursday',
               'Wed, 14 Oct 2026 15:00:00 -0400', gmail_id='msg-next'),
    ]
    assert _repair(this_week, emails)['time'] == '4:00 PM'
    assert _repair(next_week, emails)['time'] == '5:30 PM'


def test_two_clocks_and_no_newer_email_stays_to_confirm():
    row = _row('Walkathon')
    email = _email(
        'The Walkathon starts at 10:00 a.m. or 11:00 a.m.',
        'Walkathon',
        'Thu, 01 Oct 2026 09:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == 'time to confirm'


def test_a_shared_sentence_does_not_give_this_event_the_other_clock():
    row = _row('Class party', source_subject='Class party')
    email = _email(
        'Class party is Saturday and the dance starts at 6 PM.',
        'Class party',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == 'time to confirm'
    assert '6' not in got['time']


def test_a_comma_does_not_give_this_event_the_other_clock():
    row = _row('Class party', source_subject='Class party')
    email = _email(
        'Class party Saturday, dance at 6 PM.',
        'Class party',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == 'time to confirm'
    assert '6' not in got['time']


def test_a_semicolon_does_not_give_this_event_the_other_clock():
    row = _row('Class party', source_subject='Class party')
    email = _email(
        'Class party Saturday; dance at 6 PM.',
        'Class party',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == 'time to confirm'
    assert '6' not in got['time']


def test_a_comma_keeps_this_events_own_clock():
    row = _row('Class party', date='2026-10-03', source_subject='Class party')
    email = _email(
        'The class party is Saturday from 3:30–5:00 PM, dance at 6 PM.',
        'Class party',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == '3:30–5:00 PM'


def test_a_date_with_commas_keeps_its_clock():
    row = _row('Walkathon', source_subject='Walkathon this Saturday')
    email = _email(
        'Join us for the Walkathon Saturday, October 17, 2026, 10:00 a.m.',
        'Walkathon this Saturday',
        'Thu, 01 Oct 2026 09:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == '10:00 a.m.'


def test_a_day_name_does_not_give_this_event_the_other_clock():
    row = _row('Class party', source_subject='Class party')
    email = _email(
        "Class party is Saturday, Sunday's dance starts at 6 PM.",
        'Class party',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == 'time to confirm'
    assert '6' not in got['time']


def test_a_day_name_joined_by_and_does_not_give_this_event_the_other_clock():
    row = _row('Class party', source_subject='Class party')
    email = _email(
        "Class party is Saturday and Sunday's dance starts at 6 PM.",
        'Class party',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == 'time to confirm'
    assert '6' not in got['time']


def test_a_day_name_after_a_semicolon_does_not_give_this_event_the_other_clock():
    row = _row('Class party', source_subject='Class party')
    email = _email(
        "Class party is Saturday; Sunday's dance starts at 6 PM.",
        'Class party',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == 'time to confirm'
    assert '6' not in got['time']


def test_a_weekday_without_a_possessive_does_not_lend_its_clock():
    row = _row('Class party', source_subject='Class party')
    email = _email(
        'Class party is Saturday, Sunday dance at 6 PM.',
        'Class party',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == 'time to confirm'
    assert '6' not in got['time']


def test_another_event_between_the_name_and_the_clock_is_not_ours():
    row = _row('Class party', source_subject='Class party')
    email = _email(
        "Class party is Saturday Sunday's dance starts at 6 PM.",
        'Class party',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == 'time to confirm'
    assert '6' not in got['time']


def test_this_events_own_clock_stays_beside_a_later_event():
    row = _row('Class party', date='2026-10-03', source_subject='Class party')
    email = _email(
        "The class party is Saturday at 2:00 PM, Sunday's dance starts at 6 PM.",
        'Class party',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == '2:00 PM'


def test_days_listed_together_share_the_clock_that_follows():
    """Saturday, Sunday at 10 is 10 for both days."""
    email = _email(
        'The Walkathon is Saturday, Sunday at 10:00 a.m.',
        'Walkathon',
        'Thu, 01 Oct 2026 09:00:00 -0400')
    saturday = _repair(_row('Walkathon', date='2026-10-03'), [email])
    sunday = _repair(_row('Walkathon', date='2026-10-04'), [email])
    assert saturday['time'] == '10:00 a.m.'
    assert sunday['time'] == '10:00 a.m.'


def test_a_shared_clock_covers_every_day_in_the_list():
    email = _email(
        'Soccer Tuesday and Thursday at 4:00 PM.',
        'Soccer',
        'Mon, 12 Oct 2026 09:00:00 -0400')
    tuesday = _repair(_row('Soccer', date='2026-10-13'), [email])
    thursday = _repair(_row('Soccer', date='2026-10-15'), [email])
    assert tuesday['time'] == '4:00 PM'
    assert thursday['time'] == '4:00 PM'


def test_a_day_written_after_the_clock_does_not_need_on():
    email = _email(
        'Soccer at 4:00 PM Tuesday and at 5:30 PM Thursday.',
        'Soccer',
        'Mon, 12 Oct 2026 09:00:00 -0400')
    tuesday = _repair(_row('Soccer', date='2026-10-13'), [email])
    thursday = _repair(_row('Soccer', date='2026-10-15'), [email])
    assert tuesday['time'] == '4:00 PM'
    assert thursday['time'] == '5:30 PM'


def test_a_zone_label_stays_with_the_day_it_was_written_for():
    """Pacific sits on the clock, not between the clock and its day."""
    email = _email(
        'Soccer Tuesday at 4:00 PM Pacific and at 5:30 PM Pacific '
        'on Thursday and Friday at 6:00 PM Pacific.',
        'Soccer',
        'Mon, 12 Oct 2026 09:00:00 -0400')
    tuesday = _repair(_row('Soccer', date='2026-10-13'), [email])
    thursday = _repair(_row('Soccer', date='2026-10-15'), [email])
    friday = _repair(_row('Soccer', date='2026-10-16'), [email])
    assert tuesday['time'] == '4:00 PM Pacific (7:00 PM ET)'
    assert thursday['time'] == '5:30 PM Pacific (8:30 PM ET)'
    assert friday['time'] == '6:00 PM Pacific (9:00 PM ET)'
    unsure = _email(
        'Soccer Tuesday at 4:00 PM Pacific or 5:00 PM Pacific.',
        'Soccer',
        'Mon, 12 Oct 2026 09:00:00 -0400')
    got = _repair(_row('Soccer', date='2026-10-13'), [unsure])
    assert got['time'] == 'time to confirm'


_MON = 'Mon, 12 Oct 2026 09:00:00 -0400'


@pytest.mark.parametrize('body,expect,title,when', [
    (
        'Soccer Tuesday at 4:00 PM and Thursday at 4:00 PM.',
        {'2026-10-13': '4:00 PM', '2026-10-15': '4:00 PM'},
        'Soccer', _MON,
    ),
    (
        'Soccer Tuesday at 4:00 PM or 5:00 PM. Soccer Thursday at 6:00 PM.',
        {'2026-10-13': 'time to confirm', '2026-10-15': '6:00 PM'},
        'Soccer', _MON,
    ),
    (
        'Soccer Tuesday at 4:00 PM and at 5:30 PM on Thursday.',
        {'2026-10-13': '4:00 PM', '2026-10-15': '5:30 PM'},
        'Soccer', _MON,
    ),
    (
        'Soccer Tuesday at 4:00 PM or 5:00 PM.',
        {'2026-10-13': 'time to confirm'},
        'Soccer', _MON,
    ),
    (
        'Soccer Tuesday at 4:00 PM and at 5:30 PM on Thursday '
        'and Friday at 6:00 PM.',
        {
            '2026-10-13': '4:00 PM',
            '2026-10-15': '5:30 PM',
            '2026-10-16': '6:00 PM',
        },
        'Soccer', _MON,
    ),
    (
        'Soccer at 4:00 PM on Tuesday or at 5:30 PM on Thursday.',
        {'2026-10-13': '4:00 PM', '2026-10-15': '5:30 PM'},
        'Soccer', _MON,
    ),
    (
        'Soccer Tuesday and Thursday at 4:00 PM.',
        {'2026-10-13': '4:00 PM', '2026-10-15': '4:00 PM'},
        'Soccer', _MON,
    ),
    (
        'Soccer at 4:00 PM on Tuesday and Thursday.',
        {'2026-10-13': '4:00 PM', '2026-10-15': '4:00 PM'},
        'Soccer', _MON,
    ),
    (
        'Soccer at 4:00 PM on Tuesday and Thursday from 5:30 PM to '
        '6:30 PM, Friday at 6:00 PM.',
        {
            '2026-10-13': '4:00 PM',
            '2026-10-15': '5:30 PM to 6:30 PM',
            '2026-10-16': '6:00 PM',
        },
        'Soccer', _MON,
    ),
    (
        'Soccer at 4:00 PM on Tuesday and Thursday at 5:30 PM, '
        'Friday at 6:00 PM.',
        {
            '2026-10-13': '4:00 PM',
            '2026-10-15': '5:30 PM',
            '2026-10-16': '6:00 PM',
        },
        'Soccer', _MON,
    ),
    (
        'Soccer at 4:00 PM on Tuesday and Thursday and at 5:30 PM on Friday.',
        {
            '2026-10-13': '4:00 PM',
            '2026-10-15': '4:00 PM',
            '2026-10-16': '5:30 PM',
        },
        'Soccer', _MON,
    ),
    (
        'Soccer at 4:00 PM on Tuesday and Thursday and Friday '
        'and at 5:30 PM on Saturday.',
        {
            '2026-10-13': '4:00 PM',
            '2026-10-15': '4:00 PM',
            '2026-10-16': '4:00 PM',
            '2026-10-17': '5:30 PM',
        },
        'Soccer', _MON,
    ),
    (
        'Soccer at 4:00 PM on Tuesday and Thursday and at 5:30 PM '
        'on Friday and Saturday.',
        {
            '2026-10-13': '4:00 PM',
            '2026-10-15': '4:00 PM',
            '2026-10-16': '5:30 PM',
            '2026-10-17': '5:30 PM',
        },
        'Soccer', _MON,
    ),
    (
        'Soccer at 4:00 PM Tuesday and Thursday.',
        {'2026-10-13': '4:00 PM', '2026-10-15': '4:00 PM'},
        'Soccer', _MON,
    ),
    (
        'Soccer at 4:00 PM Tuesday and at 5:30 PM Thursday.',
        {'2026-10-13': '4:00 PM', '2026-10-15': '5:30 PM'},
        'Soccer', _MON,
    ),
    (
        'Soccer Tuesday at 4:00 PM Pacific and at 5:30 PM Pacific '
        'on Thursday and Friday at 6:00 PM Pacific.',
        {
            '2026-10-13': '4:00 PM Pacific (7:00 PM ET)',
            '2026-10-15': '5:30 PM Pacific (8:30 PM ET)',
            '2026-10-16': '6:00 PM Pacific (9:00 PM ET)',
        },
        'Soccer', _MON,
    ),
    (
        'Soccer at 4:00 PM Pacific Tuesday and at 5:30 PM Pacific Thursday.',
        {
            '2026-10-13': '4:00 PM Pacific (7:00 PM ET)',
            '2026-10-15': '5:30 PM Pacific (8:30 PM ET)',
        },
        'Soccer', _MON,
    ),
    (
        'Soccer Tuesday at 4:00 PM Pacific or 5:00 PM Pacific.',
        {'2026-10-13': 'time to confirm'},
        'Soccer', _MON,
    ),
    (
        'The Walkathon is Saturday, Sunday at 10:00 a.m.',
        {'2026-10-03': '10:00 a.m.', '2026-10-04': '10:00 a.m.'},
        'Walkathon', 'Thu, 01 Oct 2026 09:00:00 -0400',
    ),
    (
        'Soccer at 4:00 PM on Tuesday and Friday at 6:00 PM.',
        {'2026-10-13': '4:00 PM', '2026-10-16': '6:00 PM'},
        'Soccer', _MON,
    ),
    (
        'Soccer is Monday at 3:00 PM, Wednesday at 4:00 PM, and Friday at 5:00 PM.',
        {
            '2026-10-12': '3:00 PM',
            '2026-10-14': '4:00 PM',
            '2026-10-16': '5:00 PM',
        },
        'Soccer', _MON,
    ),
    (
        'Soccer on Tuesday at 4:00 PM and on Thursday at 5:30 PM.',
        {'2026-10-13': '4:00 PM', '2026-10-15': '5:30 PM'},
        'Soccer', _MON,
    ),
    (
        'Soccer at 4:00 PM or 5:00 PM on Tuesday.',
        {'2026-10-13': 'time to confirm'},
        'Soccer', _MON,
    ),
    (
        'Soccer Friday at 6:00 PM, Thursday at 5:30 PM, and Tuesday at 4:00 PM.',
        {
            '2026-10-16': '6:00 PM',
            '2026-10-15': '5:30 PM',
            '2026-10-13': '4:00 PM',
        },
        'Soccer', _MON,
    ),
])
def test_each_clock_follows_the_day_nearest_to_it(body, expect, title, when):
    email = _email(body, title, when)
    for day, time in expect.items():
        got = _repair(_row(title, date=day), [email])
        assert got['time'] == time


# Every realistic way a clock is written right after Thursday.
# Tuesday keeps 4:00, Thursday keeps 5:30, Friday keeps 6:00.
_THURSDAY_INTROS = [
    ': 5:30 PM',
    ' @ 5:30 PM',
    ' - 5:30 PM',
    ' starting at 5:30 PM',
    ' starting 5:30 PM',
    ' starts at 5:30 PM',
    ' begins at 5:30 PM',
    ' is at 5:30 PM',
    ' will be at 5:30 PM',
    ', starting at 5:30 PM',
    ' beginning at 5:30 PM',
    ' beginning 5:30 PM',
    ' around 5:30 PM',
    ' at about 5:30 PM',
    ' at approximately 5:30 PM',
]


@pytest.mark.parametrize('intro', _THURSDAY_INTROS)
def test_a_clock_written_after_a_day_stays_with_that_day(intro):
    body = (
        'Soccer at 4:00 PM on Tuesday and Thursday'
        + intro
        + ', Friday at 6:00 PM.')
    email = _email(body, 'Soccer', _MON)
    expect = {
        '2026-10-13': '4:00 PM',
        '2026-10-15': '5:30 PM',
        '2026-10-16': '6:00 PM',
    }
    for day, time in expect.items():
        got = _repair(_row('Soccer', date=day), [email])
        assert got['time'] == time


def test_a_range_written_after_a_day_stays_with_that_day():
    email = _email(
        'Soccer at 4:00 PM on Tuesday and Thursday: 5:30-6:30 PM, '
        'Friday at 6:00 PM.',
        'Soccer', _MON)
    expect = {
        '2026-10-13': '4:00 PM',
        '2026-10-15': '5:30-6:30 PM',
        '2026-10-16': '6:00 PM',
    }
    for day, time in expect.items():
        got = _repair(_row('Soccer', date=day), [email])
        assert got['time'] == time


def test_a_bare_hour_does_not_borrow_the_next_days_clock():
    email = _email(
        'Soccer Tuesday at 4, 5:30 on Thursday, Friday at 6.',
        'Soccer', _MON)
    expect = {
        '2026-10-13': 'time to confirm',
        '2026-10-15': '5:30',
        '2026-10-16': 'time to confirm',
    }
    for day, time in expect.items():
        got = _repair(_row('Soccer', date=day), [email])
        assert got['time'] == time


def test_bare_hours_with_no_am_pm_stay_unconfirmed():
    email = _email(
        'Soccer is Monday at 3, Wednesday at 4, and Friday at 5.',
        'Soccer', _MON)
    for day in ('2026-10-12', '2026-10-14', '2026-10-16'):
        got = _repair(_row('Soccer', date=day), [email])
        assert got['time'] == 'time to confirm'


def test_a_bare_hour_does_not_take_a_later_days_stated_time():
    email = _email(
        'Soccer is Monday at 3, Wednesday at 4, and Friday at 5:30 PM.',
        'Soccer', _MON)
    expect = {
        '2026-10-12': 'time to confirm',
        '2026-10-14': 'time to confirm',
        '2026-10-16': '5:30 PM',
    }
    for day, time in expect.items():
        got = _repair(_row('Soccer', date=day), [email])
        assert got['time'] == time


def test_the_named_event_keeps_the_clock_written_beside_it():
    row = _row('Dance', source_subject='Class party')
    email = _email(
        "Class party is Saturday, Sunday's dance starts at 6 PM.",
        'Class party',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == '6 PM'


def test_a_room_between_the_name_and_the_clock_is_not_another_event():
    row = _row('Class party', source_subject='Class party')
    email = _email(
        'Please join the class party in the gym at 3:30 PM.',
        'Class party',
        'Mon, 05 Oct 2026 08:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == '3:30 PM'


def test_a_shared_sentence_keeps_this_events_own_clock():
    row = _row('Class party', date='2026-10-03', source_subject='Class party')
    email = _email(
        'The class party is Saturday from 3:30–5:00 PM and the dance starts at 6 PM.',
        'Class party',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == '3:30–5:00 PM'


def test_a_different_event_in_the_same_email_does_not_lend_its_time():
    row = _row('Walkathon', source_subject='October dates')
    email = _email(
        'Walkathon Saturday.\nDance at 6 PM.',
        'October dates',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == 'time to confirm'
    assert '6' not in got['time']


def test_parade_keeps_its_own_clock_inside_a_newsletter():
    row = _row('Halloween Parade', date='2026-10-30',
               source_subject='October dates')
    email = _email(
        'Bake sale Friday, October 30 at 4:00 PM.\n'
        'The Halloween Parade is Friday, October 30 at 11:00 AM.',
        'October dates',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == '11:00 AM'


def test_a_party_range_is_one_time():
    row = _row('Class party', source_subject='Class party')
    email = _email(
        'Please join the class party from 3:30–5:00 PM in the gym.',
        'Class party',
        'Mon, 05 Oct 2026 08:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == '3:30–5:00 PM'


def test_a_dance_range_is_copied_with_both_clocks():
    row = _row('Fall Dance', source_subject='Fall Dance')
    email = _email(
        'The Fall Dance runs 5:30 p.m. to 7:30 p.m. in the cafeteria.',
        'Fall Dance',
        'Tue, 06 Oct 2026 08:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == '5:30 p.m. to 7:30 p.m.'


def test_pacific_time_keeps_its_zone_for_an_eastern_family():
    row = _row('Recital', time='1:00 PM', date='2026-10-16',
               source_subject='Recital invite')
    email = _email(
        'You are invited to the recital at 1:00 PM Pacific.',
        'Recital invite',
        'Wed, 14 Oct 2026 10:00:00 -0700')
    got = _repair(row, [email], tz='America/New_York')
    assert got['time'] == '1:00 PM Pacific (4:00 PM ET)'


def test_a_matching_zone_is_not_rewritten_as_a_different_clock():
    row = _row('Recital', date='2026-10-16', source_subject='Recital invite')
    email = _email(
        'You are invited to the recital at 1:00 PM Pacific.',
        'Recital invite',
        'Wed, 14 Oct 2026 10:00:00 -0700')
    got = _repair(row, [email], tz='America/Los_Angeles')
    assert got['time'] == '1:00 PM Pacific'
    assert got['date'] == '2026-10-16 13:00'


def test_pacific_on_the_phrase_also_keeps_the_zone():
    row = _row('Recital', date='2026-10-16', source_subject='Recital invite')
    email = _email(
        'You are invited to the recital at 1:00 PM Pacific.',
        'Recital invite',
        'Wed, 14 Oct 2026 10:00:00 -0700')
    got = _repair(row, [email])
    assert got['time'] == '1:00 PM Pacific (4:00 PM ET)'


@pytest.mark.parametrize('day,body,expect,clock', [
    ('2026-10-16', 'The recital is at 1:00 PM Pacific.',
     '1:00 PM Pacific (4:00 PM ET)', '16:00'),
    ('2026-12-01', 'The recital is at 1:00 PM Pacific.',
     '1:00 PM Pacific (4:00 PM ET)', '16:00'),
    ('2026-10-16', 'The recital is at 1:00 PM PST.',
     '1:00 PM PST (5:00 PM ET)', '17:00'),
    ('2026-07-16', 'The recital is at 1:00 PM Hawaii.',
     '1:00 PM Hawaii (7:00 PM ET)', '19:00'),
    ('2026-12-01', 'The recital is at 1:00 PM Hawaii.',
     '1:00 PM Hawaii (6:00 PM ET)', '18:00'),
])
def test_zone_conversion_across_the_clock_change(day, body, expect, clock):
    row = _row('Recital', time='1:00 PM', date=day,
               source_subject='Recital invite')
    email = _email(body, 'Recital invite', 'Wed, 01 Jul 2026 10:00:00 -0700')
    got = _repair(row, [email], tz='America/New_York')
    assert got['time'] == expect
    # The calendar keeps the family's clock, not the unlabeled foreign one.
    assert got['date'] == f'{day} {clock}'


def test_a_late_pacific_night_is_the_next_eastern_morning():
    row = _row('Recital', time='11:00 PM', date='2026-10-17',
               source_subject='Recital invite')
    email = _email(
        'The recital is at 11:00 PM Pacific on October 17.',
        'Recital invite',
        'Wed, 14 Oct 2026 10:00:00 -0700')
    got = _repair(row, [email], tz='America/New_York')
    assert got['time'] == '11:00 PM Pacific (2:00 AM ET)'
    assert got['date'] == '2026-10-18 02:00'


def test_an_empty_time_is_not_filled():
    row = _row('School closed', time='', date='2026-10-17',
               source_subject='School closed')
    email = _email(
        'School closed Friday. Office hours 9:00 a.m. to 3:00 p.m.',
        'School closed',
        'Thu, 01 Oct 2026 09:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == ''


def test_a_different_stated_clock_is_not_replaced():
    row = _row('Walkathon', time='9:00 AM',
               source_subject='Walkathon this Saturday')
    email = _email(
        'Walkathon on Saturday, October 17, 2026, 10:00 a.m.',
        'Walkathon this Saturday',
        'Thu, 01 Oct 2026 09:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == '9:00 AM'


def test_another_accounts_email_cannot_supply_the_time():
    row = _row('Walkathon', source_subject='Walkathon', gmail_id='msg-a')
    own = _email('See you at the walkathon.', 'Walkathon',
                 'Thu, 15 Oct 2026 09:00:00 -0400', gmail_id='msg-a')
    other = _email(
        'Walkathon on Saturday, October 17, 2026, 10:00 a.m.',
        'Walkathon',
        'Thu, 01 Oct 2026 09:00:00 -0400',
        gmail_id='msg-b', mailbox='family-b')
    got = _repair(row, [own, other])
    assert got['time'] == 'time to confirm'


def test_a_previous_family_does_not_leak_into_the_next_call():
    first = _row('Walkathon', source_subject='Walkathon this Saturday')
    _repair(first, [_email(
        'Walkathon on Saturday, October 17, 2026, 10:00 a.m.',
        'Walkathon this Saturday',
        'Thu, 01 Oct 2026 09:00:00 -0400')])
    second = _row('Walkathon', gmail_id='msg-b',
                  source_mailbox_user_id='family-b',
                  source_subject='Walkathon')
    got = _repair(second, [_email(
        'See you at the walkathon.', 'Walkathon',
        'Thu, 15 Oct 2026 09:00:00 -0400',
        gmail_id='msg-b', mailbox='family-b')])
    assert got['time'] == 'time to confirm'
    assert '10:00' not in got['time']


def test_no_cache_between_calls():
    assert 'lru_cache' not in inspect.getsource(st)
    assert not hasattr(st.repair_stated_times, 'cache_info')


def test_an_unrelated_clock_in_the_same_inbox_is_not_used():
    row = _row('Walkathon', source_subject='Walkathon this Saturday')
    walk = _email(
        'Walkathon on Saturday, October 17, 2026, 10:00 a.m.',
        'Walkathon this Saturday',
        'Thu, 01 Oct 2026 09:00:00 -0400', gmail_id='msg-1')
    soccer = _email(
        'Soccer practice at 2:00 PM on the field.',
        'Soccer practice',
        'Fri, 16 Oct 2026 09:00:00 -0400', gmail_id='msg-9')
    got = _repair(row, [soccer, walk])
    assert got['time'] == '10:00 a.m.'


class _DB:
    def get_user(self, user_id):
        assert user_id == 7
        return {'timezone': 'America/New_York', 'email': 'a@example.com'}


def test_the_letter_check_sees_only_this_call(monkeypatch):
    seen = {}

    def fake(parsed, emails, family_timezone=None):
        seen['ids'] = [e.get('id') for e in emails]
        seen['tz'] = family_timezone
        parsed['events'][0]['time'] = '10:00 a.m.'
        return parsed

    monkeypatch.setattr(st, 'repair_stated_times', fake)
    parsed = {'events': [_row('Walkathon')]}
    emails = [_email(
        'Walkathon on Saturday, October 17, 2026, 10:00 a.m.',
        'Walkathon', 'Thu, 01 Oct 2026 09:00:00 -0400')]
    od._prove_one_brain_dates(
        _DB(), 7, parsed, emails, live_fetch=False, second_read=False)
    assert seen['ids'] == ['msg-1']
    assert seen['tz'] == 'America/New_York'
    assert parsed['events'][0]['time'] == '10:00 a.m.'


def test_running_twice_does_not_change_the_time():
    row = _row('Walkathon', source_subject='Walkathon this Saturday')
    email = _email(
        'Walkathon on Saturday, October 17, 2026, 10:00 a.m.',
        'Walkathon this Saturday',
        'Thu, 01 Oct 2026 09:00:00 -0400')
    once = _repair(row, [email])
    twice = _repair(once, [email])
    assert twice['time'] == once['time'] == '10:00 a.m.'


def test_received_order_uses_the_inbox_clock_not_the_sender_date():
    """A sender can stamp an old Date. The inbox clock is the newer one."""
    row = _row('Walkathon', gmail_id='msg-2', source_subject='Walkathon update')
    older = _email(
        'Walkathon on Saturday, October 17, 2026, 10:00 a.m.',
        'Walkathon this Saturday',
        'Thu, 15 Oct 2026 09:00:00 -0400', gmail_id='msg-1')
    older['received_at'] = str(int(datetime(2026, 10, 1, 13, tzinfo=None).timestamp() * 1000))
    newer = _email(
        'The Walkathon is now 11:00 a.m.',
        'Walkathon update',
        'Thu, 01 Oct 2026 09:00:00 -0400', gmail_id='msg-2')
    newer['received_at'] = str(int(datetime(2026, 10, 15, 13).timestamp() * 1000))
    got = _repair(row, [older, newer])
    assert got['time'] == '11:00 a.m.'


# ---------------------------------------------------------------- budget
# Oct 17: this pass ran for hours on long emails, pinned the web worker's
# CPU from 2:12pm ET and held every evening letter. It must stop on time
# and leave the letter as written.

def test_an_unsplit_long_email_stops_on_time_and_leaves_the_row():
    """One clause and thousands of clocks, with no comma to split on.

    That note used to run past the stopwatch and still change the row.
    The deadline was only checked between emails and between clauses,
    and one unsplit email is a single clause.
    """
    import time as _time

    body = 'Soccer practice at 9 AM ' * 3000
    email = _email(body, 'Soccer practice', 'Thu, 15 Oct 2026 09:00:00 -0400')
    row = _row('Soccer practice', date='2026-10-17')
    parsed = {'events': [row]}
    t0 = _time.monotonic()
    st.repair_stated_times(
        parsed, [email], 'America/New_York', budget_seconds=0.05)
    assert _time.monotonic() - t0 < 5
    assert row['time'] == 'time to confirm'


def test_an_unsplit_long_email_keeps_the_time_when_there_is_time():
    import time as _time

    body = 'Soccer practice at 9 AM ' * 3000
    email = _email(body, 'Soccer practice', 'Thu, 15 Oct 2026 09:00:00 -0400')
    row = _row('Soccer practice', date='2026-10-17')
    t0 = _time.monotonic()
    got = _repair(row, [email])
    assert _time.monotonic() - t0 < 5
    assert got['time'] == '9 AM'


def test_pass_stops_when_the_time_budget_is_spent():
    import time as _time

    import stated_time as st
    sentence = ('Soccer practice is on Saturday, October 17 at 9:00 a.m. '
                'at the field, and the parade, the picnic and the dance '
                'follow. ')
    emails = [{'id': f'm{i}', 'gmail_id': f'm{i}',
               'subject': 'Soccer practice news', 'sender': 'school@x.org',
               'body': sentence * 400,
               'received_at': '2026-10-15T12:00:00Z'} for i in range(30)]
    rows = [{'title': 'Soccer practice', 'date': '2026-10-17',
             'time': 'time to confirm', 'source_email_id': f'm{i}',
             'gmail_id': f'm{i}', 'source_subject': 'Soccer practice news'}
            for i in range(10)]
    parsed = {'events': rows}
    t0 = _time.monotonic()
    out = st.repair_stated_times(parsed, emails, 'America/New_York',
                                 budget_seconds=0.5)
    assert _time.monotonic() - t0 < 5
    assert out is parsed


def test_email_words_are_read_once_per_email():
    import date_second_read as dsr
    dsr._email_words.cache_clear()
    text = 'Soccer practice at the field on Saturday. ' * 50
    row = {'title': 'Soccer practice', 'date': '2026-10-17'}
    for _ in range(20):
        dsr._binds_row('Soccer practice at 9 AM', row, 'event', text)
    info = dsr._email_words.cache_info()
    assert info.misses == 1 and info.hits == 19


# ------------------------------------------------- a newer email moves it

FIRST_WORDS = 'The Walkathon is Saturday, October 17 at 10:00 AM. Bring water.'
MOVED_WORDS = 'The Walkathon on Saturday will now start at 11:00 AM.'
FIRST_SENT = 'Mon, 12 Oct 2026 08:00:00 -0400'
MOVE_SENT = 'Tue, 13 Oct 2026 09:00:00 -0400'


def _repair_moves(row, emails, fixed=None, on_move=None):
    parsed = st.repair_stated_times(
        {'events': [row]}, emails, family_timezone='America/New_York',
        parent_fixed_ids=set() if fixed is None else fixed, on_move=on_move)
    return parsed['events'][0]


def _walkathon(**extra):
    return _row('Walkathon', time='10:00 AM', source_subject='Walkathon',
                description='Starts at 10:00 AM. Bring water.', **extra)


SCHOOL = 'School Office <office@school.example>'


def _from_school(email, sender=SCHOOL):
    email['sender'] = sender
    return email


def _first(body=FIRST_WORDS, gmail_id='msg-1', when=FIRST_SENT):
    return _from_school(_email(body, 'Walkathon', when, gmail_id=gmail_id))


def _move(body=MOVED_WORDS, gmail_id='msg-2', sender=SCHOOL):
    return _from_school(
        _email(body, 'Walkathon time change', MOVE_SENT, gmail_id=gmail_id),
        sender)


def test_a_real_clock_is_replaced_when_a_newer_email_says_it_moved():
    got = _repair_moves(_walkathon(), [_first(), _move()])
    assert got['time'] == '11:00 AM'
    assert got['description'] == 'Bring water.'
    assert got['_time_moved_from'] == '10:00 AM'
    assert got['_time_moved_by'] == 'msg-2'
    assert got['source_quote'] == 'The Walkathon on Saturday will now start at 11:00 AM.'


def test_the_move_is_off_for_callers_that_do_not_say_who_the_parent_fixed():
    got = _repair(_walkathon(), [_first(), _move()])
    assert got['time'] == '10:00 AM'
    assert 'Starts at 10:00 AM' in got['description']
    assert '_time_moved_from' not in got


def test_a_newer_different_time_with_no_move_words_leaves_the_row_alone():
    other = _move('The Walkathon on Saturday is at 11:00 AM.')
    assert _repair_moves(_walkathon(), [_first(), other])['time'] == '10:00 AM'


def test_a_second_session_added_later_is_not_a_move():
    added = _move('We added a second session of the Walkathon on Saturday at '
                  '11:00 AM.')
    assert _repair_moves(_walkathon(), [_first(), added])['time'] == '10:00 AM'


def test_a_rain_plan_is_not_a_move():
    rain = _move('If it rains, the Walkathon on Saturday will now start at '
                 '11:00 AM.')
    assert _repair_moves(_walkathon(), [_first(), rain])['time'] == '10:00 AM'


def test_two_older_times_mean_two_sessions_and_nothing_moves():
    both = _first('The Walkathon is Saturday, October 17 at 10:00 AM and the '
                  'Walkathon is Saturday, October 17 at 1:00 PM.')
    got = _repair_moves(_walkathon(), [both, _move()])
    assert got['time'] == '10:00 AM'
    other = _repair_moves(_row('Walkathon', time='1:00 PM',
                               source_subject='Walkathon'), [both, _move()])
    assert other['time'] == '1:00 PM'


def test_a_row_the_parent_fixed_is_left_alone():
    row = _walkathon()
    got = _repair_moves(row, [_first(), _move()], fixed={id(row)})
    assert got['time'] == '10:00 AM'


def test_a_time_range_or_an_end_time_is_left_alone():
    ranged = _row('Walkathon', time='10:00 AM-1:00 PM', source_subject='Walkathon')
    assert _repair_moves(ranged, [_first(), _move()])['time'] == '10:00 AM-1:00 PM'
    ended = _walkathon(end_time='12:00')
    assert _repair_moves(ended, [_first(), _move()])['time'] == '10:00 AM'


def _forward_of_the_first(gmail_id='fwd-1', sent='Wed, 14 Oct 2026 18:00:00 -0400'):
    body = ('FYI, in case you missed it.\n\n'
            '---------- Forwarded message ---------\n'
            'From: School <office@school.example>\n'
            'Date: Mon, Oct 12, 2026 at 8:00 AM\n'
            'Subject: Walkathon\n'
            'To: Families <families@school.example>\n\n' + FIRST_WORDS)
    return _email(body, 'Fwd: Walkathon', sent, gmail_id=gmail_id)


def test_a_stale_forward_that_arrives_after_the_move_does_not_undo_it():
    got = _repair_moves(_walkathon(), [_first(), _move(), _forward_of_the_first()])
    assert got['time'] == '11:00 AM'


def test_a_stale_forward_does_not_beat_the_move_for_a_time_to_confirm_row():
    row = _row('Walkathon', source_subject='Walkathon')
    got = _repair_moves(row, [_move(), _forward_of_the_first()])
    assert got['time'] == '11:00 AM'


def test_a_forward_whose_block_date_cannot_be_read_leaves_a_conflict_alone():
    forward = _forward_of_the_first()
    forward['body'] = forward['body'].replace(
        'Date: Mon, Oct 12, 2026 at 8:00 AM', 'Date: some day last week')
    got = _repair_moves(_walkathon(), [_first(), _move(), forward])
    assert got['time'] == '10:00 AM'


def test_the_move_pass_still_stops_when_the_time_budget_is_spent():
    sentence = ('The Walkathon on Saturday will now start at 11:00 AM at the field, '
                'and the parade, the picnic and the dance follow. ')
    emails = [_email(sentence * 400, 'Walkathon', MOVE_SENT, gmail_id=f'm{i}')
              for i in range(30)]
    emails.append(_first())
    row = _walkathon()
    t0 = time.monotonic()
    st.repair_stated_times({'events': [row]}, emails, 'America/New_York',
                           budget_seconds=0.2, parent_fixed_ids=set())
    assert time.monotonic() - t0 < 5
    assert row['time'] == '10:00 AM'


def test_citing_the_correction_leaves_the_same_source_fields_as_proof_does():
    quote = 'The Maple Grove Walkathon on Saturday will now start at 11:00 AM'
    email = _email(quote + ' at the school field.', 'Maple Grove Walkathon time change',
                   MOVE_SENT, gmail_id='msg-2')
    email.update(sender='School <office@school.example>', received_at='1760000000000')
    proven = {'events': [_row('Maple Grove Walkathon', time='11:00 AM',
                              source_subject='Old subject', gmail_id='',
                              source_quote=quote)]}
    od.attach_source_from_emails(proven, [email], require_subject_proof=True)
    cited = _row('Maple Grove Walkathon', time='11:00 AM', source_subject='Old subject',
                 gmail_id='msg-1')
    od._cite_time_correction(cited, email)
    keys = ('source_sender', 'gmail_id', 'source_email_id', '_source_received_at',
            'source_subject', 'source_mailbox_user_id', '_source_mailbox_proof')
    want = proven['events'][0]
    assert want['gmail_id'] == 'msg-2'
    for key in keys:
        assert cited[key] == want[key], key
    assert cited['_earlier_source_id'] == 'msg-1'


# ------------------------------------------- "has moved to" and same-fact twins

BULLETIN = 'The Fall Festival is Saturday, October 24 at 10:00 AM on the back field.'
BULLETIN_SENT = 'Mon, 12 Oct 2026 08:00:00 -0400'
CORRECTION_SENT = 'Tue, 13 Oct 2026 09:00:00 -0400'
PTO = 'Hillcrest PTO <pto@hillcrest-elem.example>'


def _festival(title='Fall Festival', time='10:00 AM', date='2026-10-24',
              **extra):
    return _row(title, time=time, date=date,
                source_subject='Hillcrest Weekly Bulletin', gmail_id='msg-1',
                **extra)


def _bulletin(sender=PTO):
    return _from_school(
        _email(BULLETIN, 'Hillcrest Weekly Bulletin', BULLETIN_SENT,
               gmail_id='msg-1'), sender)


def _correction(words, when=CORRECTION_SENT, sender=PTO, gmail_id='msg-2'):
    return _from_school(
        _email(words, 'Fall Festival update', when, gmail_id=gmail_id), sender)


def _twins(first, second, emails, **kw):
    parsed = st.repair_stated_times(
        {'events': [first, second]}, emails,
        family_timezone='America/New_York', parent_fixed_ids=set(), **kw)
    return parsed['events']


# (sentence, where a 10:00 AM row ends, what a "time to confirm" row gets
# from a caller that passes no new arguments. The last column is what the
# code gave before the move rule existed, measured, and must not change.)
MOVE_TABLE = [
    pytest.param(
        'The Fall Festival on Saturday, October 24 has moved to 11:00 AM.',
        '11:00 AM', '10:00 AM', id='dated move'),
    pytest.param(
        'The Fall Festival has moved to 11:00 AM.',
        '11:00 AM', '11:00 AM', id='undated move'),
    pytest.param(
        'Fall Festival has moved to 11:00 AM.',
        '11:00 AM', '11:00 AM', id='no article'),
    pytest.param(
        'Reminder: Fall Festival has been rescheduled to 11:00 AM.',
        '11:00 AM', '11:00 AM', id='after a colon, rescheduled'),
    pytest.param(
        'The Fall Festival on Saturday, October 24 has moved from 10:00 AM '
        'to 11:00 AM.', '11:00 AM', '10:00 AM', id='from the row clock'),
    pytest.param(
        'The Fall Festival is now at 11:00 AM.',
        '11:00 AM', '11:00 AM', id='is now at'),
    pytest.param(
        'The Fall Festival has moved from 9:00 AM to 11:00 AM.',
        '10:00 AM', '9:00 AM to 11:00 AM', id='from a clock the row lacks'),
    pytest.param(
        'The Fall Festival planning meeting has moved to 7:00 PM.',
        '10:00 AM', '7:00 PM', id='planning meeting'),
    pytest.param(
        'The Fall Festival planning meeting on Tuesday, October 20 has '
        'moved to 7:00 PM.', '10:00 AM', '10:00 AM',
        id='planning meeting, another day'),
    pytest.param(
        'Fall Festival setup on Saturday, October 24 has moved to 8:00 AM.',
        '10:00 AM', '10:00 AM', id='setup'),
    pytest.param(
        'Fall Festival volunteers: your arrival time has moved to 9:00 AM.',
        '10:00 AM', '10:00 AM', id='volunteer arrival'),
    pytest.param(
        'We have moved the Fall Festival to 11:00 AM.',
        '10:00 AM', '11:00 AM', id='we moved it (not read)'),
    pytest.param(
        'At the Fall Festival, the raffle drawing has moved to 12:30 PM.',
        '10:00 AM', '10:00 AM', id='raffle drawing'),
    pytest.param(
        'Fall Festival gates will now open at 9:30 AM.',
        '10:00 AM', '9:30 AM', id='gates open'),
    pytest.param(
        'The Fall Festival rain date has moved to 1:00 PM on Sunday, '
        'October 25.', '10:00 AM', '10:00 AM', id='rain date'),
    pytest.param(
        "Lincoln Elementary's Fall Festival has moved to 2:00 PM.",
        '10:00 AM', '2:00 PM', id='another school'),
    pytest.param(
        'The Fall Festival has moved to 11:00 AM on Sunday, October 25.',
        '10:00 AM', '10:00 AM', id='another day'),
    pytest.param(
        'The Fall Festival has moved to Sunday, October 25 at 11:00 AM.',
        '10:00 AM', '10:00 AM', id='moved to a day'),
    pytest.param(
        'If it rains, the Fall Festival will be moved to 11:00 AM.',
        '10:00 AM', '11:00 AM', id='rain plan'),
    pytest.param(
        'Update: Fall Festival has moved to 11:00 AM.',
        '11:00 AM', '11:00 AM', id='update lead-in'),
    pytest.param(
        'Please note a change: the Fall Festival on Saturday, October 24 '
        'has moved to 11:00 AM.', '11:00 AM', '10:00 AM',
        id='please note a change'),
    pytest.param(
        'Please note that the Fall Festival has moved to 11:00 AM.',
        '11:00 AM', '11:00 AM', id='please note that'),
    pytest.param(
        'Lincoln Elementary: Fall Festival has moved to 2:00 PM.',
        '10:00 AM', '2:00 PM', id='another school before a colon'),
    pytest.param(
        'At Lincoln, the Fall Festival has moved to 2:00 PM.',
        '10:00 AM', '2:00 PM', id='scoped to another place'),
    pytest.param(
        'For fifth graders, the Fall Festival has moved to 2:00 PM.',
        '10:00 AM', '2:00 PM', id='scoped to a grade'),
    pytest.param(
        'Good news: the Fall Festival has moved to 11:00 AM.',
        '10:00 AM', '11:00 AM', id='lead-in not on the closed list'),
]


@pytest.mark.parametrize('words, ends_at, _main', MOVE_TABLE)
def test_only_a_sentence_about_this_event_moving_to_a_clock_moves_the_row(
        words, ends_at, _main):
    row = _repair_moves(_festival(), [_bulletin(), _correction(words)])
    assert row['time'] == ends_at
    assert ('_time_moved_from' in row) == (ends_at != '10:00 AM')


@pytest.mark.parametrize('words, _ends_at, main_gave', MOVE_TABLE)
def test_callers_that_pass_no_new_arguments_get_what_they_got_before(
        words, _ends_at, main_gave):
    row = _repair(_festival(time='time to confirm'),
                  [_bulletin(), _correction(words)])
    assert row['time'] == main_gave
    assert '_time_moved_from' not in row


def test_the_same_move_from_another_sender_domain_leaves_the_row_alone():
    words = 'The Fall Festival has moved to 11:00 AM.'
    stranger = 'Someone <someone@elsewhere.example>'
    row = _repair_moves(_festival(),
                        [_bulletin(), _correction(words, sender=stranger)])
    assert row['time'] == '10:00 AM'


def test_another_address_on_the_same_domain_does_not_vouch_for_the_old_time():
    office = 'School Office <office@hillcrest-elem.example>'
    emails = [_bulletin(), _correction(MOVE_WORDS, sender=office)]
    assert _repair_moves(_festival(), emails)['time'] == '10:00 AM'
    emails = [_bulletin(office), _correction(MOVE_WORDS, sender=office)]
    assert _repair_moves(_festival(), emails)['time'] == '11:00 AM'


def test_the_same_address_in_another_case_is_the_same_address():
    shouting = 'PTO <PTO@Hillcrest-Elem.example>'
    emails = [_bulletin(), _correction(MOVE_WORDS, sender=shouting)]
    assert _repair_moves(_festival(), emails)['time'] == '11:00 AM'


def test_a_move_with_no_readable_sender_leaves_the_row_alone():
    words = 'The Fall Festival has moved to 11:00 AM.'
    unsigned = _email(words, 'Fall Festival update', CORRECTION_SENT,
                      gmail_id='msg-2')
    assert _repair_moves(_festival(), [_bulletin(), unsigned])['time'] == '10:00 AM'


def test_a_hockey_practice_move_does_not_move_a_row_called_practice():
    row = _row('Practice', time='4:00 PM', date='2026-10-24',
               source_subject='Soccer schedule', gmail_id='soc-1')
    soccer = _from_school(
        _email('Practice is Saturday, October 24 at 4:00 PM.',
               'Soccer schedule', BULLETIN_SENT, gmail_id='soc-1'),
        'Coach Dana <dana@soccer.example>')
    hockey = _from_school(
        _email('Hockey practice has moved to 6:00 PM.', 'Hockey news',
               CORRECTION_SENT, gmail_id='hky-1'),
        'Coach Lee <lee@hockey.example>')
    assert _repair_moves(row, [soccer, hockey])['time'] == '4:00 PM'


def test_a_labelled_row_is_moved_by_a_sentence_that_names_its_event():
    row = _row('Riverbend Music: Fall recital', time='4:00 PM',
               date='2026-10-24', source_subject='Riverbend Music news',
               gmail_id='rb-1')
    sender = 'Riverbend Music <office@riverbend.example>'
    first = _from_school(
        _email('The fall recital is Saturday, October 24 at 4:00 PM.',
               'Riverbend Music news', BULLETIN_SENT, gmail_id='rb-1'), sender)
    move = _from_school(
        _email('Please note the fall recital on Saturday, October 24 has '
               'moved to 2:00 p.m.', 'Recital time change', CORRECTION_SENT,
               gmail_id='rb-2'), sender)
    got = _repair_moves(row, [first, move])
    assert got['time'] == '2:00 p.m.'
    assert got['_time_moved_from'] == '4:00 PM'


def test_a_time_to_confirm_row_is_restored_and_then_moved_only_when_asked():
    emails = [_bulletin(), _correction(
        'The Fall Festival on Saturday, October 24 has moved to 11:00 AM.')]
    pending = lambda: _festival(time='time to confirm')  # noqa: E731
    assert _repair(pending(), emails)['time'] == '10:00 AM'
    got = _repair_moves(pending(), emails)
    assert got['time'] == '11:00 AM'
    assert got['_time_moved_from'] == '10:00 AM'


def test_a_newer_plain_restatement_of_the_old_time_blocks_the_move():
    again = _correction('The Fall Festival is Saturday, October 24 at 10:00 AM.',
                        when='Wed, 14 Oct 2026 09:00:00 -0400', gmail_id='msg-3')
    emails = [_bulletin(), _correction(
        'The Fall Festival has moved to 11:00 AM.'), again]
    assert _repair_moves(_festival(), emails)['time'] == '10:00 AM'


def test_a_later_reminder_that_states_the_new_time_does_not_block_the_move():
    reminder = _correction(
        'The Fall Festival is Saturday, October 24 at 11:00 AM.',
        when='Wed, 14 Oct 2026 09:00:00 -0400', gmail_id='msg-3')
    emails = [_bulletin(), _correction(MOVE_WORDS), reminder]
    got = _repair_moves(_festival(), emails)
    assert got['time'] == '11:00 AM'
    assert got['_time_moved_from'] == '10:00 AM'


def test_a_later_email_that_restates_another_time_still_blocks_the_move():
    other = _correction(
        'The Fall Festival is Saturday, October 24 at 12:00 PM.',
        when='Wed, 14 Oct 2026 09:00:00 -0400', gmail_id='msg-3')
    emails = [_bulletin(), _correction(MOVE_WORDS), other]
    assert _repair_moves(_festival(), emails)['time'] == '10:00 AM'


def test_a_reminder_does_not_stand_in_for_the_older_reading_from_the_sender():
    reminder = _correction(
        'The Fall Festival is Saturday, October 24 at 11:00 AM.',
        when='Wed, 14 Oct 2026 09:00:00 -0400', gmail_id='msg-3')
    emails = [_correction(MOVE_WORDS), reminder]
    assert _repair_moves(_festival(), emails)['time'] == '10:00 AM'


def test_an_email_that_never_names_the_row_is_not_read_for_moves(monkeypatch):
    seen = []
    named = _correction(MOVE_WORDS)
    elsewhere = _from_school(
        _email('Picture day is Friday. The dance has moved to 6:00 PM.',
               'School news', CORRECTION_SENT, gmail_id='msg-9'))
    original = st.dsr._clauses

    def spy(text):
        seen.append(text)
        return original(text)

    monkeypatch.setattr(st.dsr, '_clauses', spy)
    row = _festival()
    cache = {}
    st._move_statements(row, [named, elsewhere], 'America/New_York', None,
                        datetime(2026, 10, 24).date(), cache)
    st._move_statements(row, [named, elsewhere], 'America/New_York', None,
                        datetime(2026, 10, 24).date(), cache)
    assert len(seen) == 1
    assert MOVE_WORDS in seen[0]


def test_two_moves_in_a_row_are_a_known_miss_and_leave_the_row_alone():
    first = _correction('The Fall Festival is now at 11:00 AM.')
    second = _correction('The Fall Festival has moved to 12:00 PM.',
                         when='Wed, 14 Oct 2026 09:00:00 -0400', gmail_id='msg-3')
    assert _repair_moves(_festival(), [_bulletin(), first, second])['time'] == '10:00 AM'


def test_a_move_with_no_older_email_to_check_it_against_is_left_alone():
    move = _correction('The Fall Festival has moved to 11:00 AM.')
    assert _repair_moves(_festival(), [move])['time'] == '10:00 AM'


def test_a_move_to_a_time_range_is_left_alone():
    words = 'The Fall Festival has moved to 11:00 AM to 1:00 PM.'
    assert _repair_moves(_festival(), [_bulletin(), _correction(words)])['time'] == '10:00 AM'


def _forwarded_move(block_date):
    return _from_school(
        _email('FYI.\n\n---------- Forwarded message ---------\n'
               'From: PTO <pto@hillcrest-elem.example>\n'
               f'Date: {block_date}\n'
               'Subject: Fall Festival\n\n'
               'The Fall Festival has moved to 11:00 AM.',
               'Fwd: Fall Festival', 'Fri, 16 Oct 2026 18:00:00 -0400',
               gmail_id='fwd-1'), PTO)


def test_a_forwarded_move_is_as_old_as_the_original_and_still_counts():
    forward = _forwarded_move('Tue, Oct 13, 2026 at 9:00 AM')
    assert _repair_moves(_festival(), [_bulletin(), forward])['time'] == '11:00 AM'


def test_a_forwarded_move_whose_date_cannot_be_read_is_not_used():
    forward = _forwarded_move('some day last week')
    assert _repair_moves(_festival(), [_bulletin(), forward])['time'] == '10:00 AM'


def test_the_move_reader_stops_when_the_time_budget_is_spent():
    filler = ' '.join(f'The Fall Festival crew number {n} has checked in.'
                      for n in range(200))
    emails = [_bulletin()] + [
        _correction(filler, gmail_id=f'm{i}') for i in range(40)]
    row = _festival()
    with pytest.raises(st._OutOfTime):
        st._move_statements(row, emails, 'America/New_York',
                            time.monotonic() - 1, datetime(2026, 10, 24).date())
    started = time.monotonic()
    st.repair_stated_times({'events': [row]}, emails, 'America/New_York',
                           budget_seconds=0.0, parent_fixed_ids=set())
    assert time.monotonic() - started < 5
    assert row['time'] == '10:00 AM'


def test_another_event_in_the_same_sentence_does_not_lend_its_clock():
    words = 'The Fall Festival is Saturday, and the dance has moved to 6:00 PM.'
    emails = [_bulletin(), _correction(words)]
    assert _repair_moves(_festival(), emails)['time'] == '10:00 AM'
    pending = _repair(_festival(time='time to confirm'), emails)
    assert pending['time'] == '10:00 AM'


MOVE_FESTIVAL = 'The Fall Festival on Saturday, October 24 has moved to 11:00 AM.'
SIGNED = '\n\nThe PTO'


def test_a_same_fact_twin_moves_with_its_row_in_either_order():
    emails = [_bulletin(), _correction(MOVE_FESTIVAL + SIGNED)]
    for order in (('Fall Festival', 'PTO Fall Festival'),
                  ('PTO Fall Festival', 'Fall Festival')):
        rows = _twins(_festival(order[0]), _festival(order[1]), emails,
                      same_fact=lambda a, b: True)
        assert [r['time'] for r in rows] == ['11:00 AM', '11:00 AM']
        assert all(r['_time_moved_from'] == '10:00 AM' for r in rows)


def test_without_a_same_fact_test_only_the_named_row_moves():
    emails = [_bulletin(), _correction(MOVE_FESTIVAL + SIGNED)]
    rows = _twins(_festival('Fall Festival'), _festival('PTO Fall Festival'),
                  emails)
    assert [r['time'] for r in rows] == ['11:00 AM', '10:00 AM']


def test_a_row_that_is_not_the_same_fact_stays():
    emails = [_bulletin(), _correction(MOVE_FESTIVAL + SIGNED)]
    rows = _twins(_festival('Fall Festival'), _festival('PTO Fall Festival'),
                  emails, same_fact=lambda a, b: False)
    assert [r['time'] for r in rows] == ['11:00 AM', '10:00 AM']


def test_a_same_fact_test_that_errors_leaves_the_twin_alone():
    def broken(a, b):
        raise RuntimeError('no')

    emails = [_bulletin(), _correction(MOVE_FESTIVAL + SIGNED)]
    rows = _twins(_festival('Fall Festival'), _festival('PTO Fall Festival'),
                  emails, same_fact=broken)
    assert [r['time'] for r in rows] == ['11:00 AM', '10:00 AM']


def test_a_twin_the_parent_fixed_stays():
    emails = [_bulletin(), _correction(MOVE_FESTIVAL + SIGNED)]
    twin = _festival('PTO Fall Festival')
    parsed = st.repair_stated_times(
        {'events': [_festival('Fall Festival'), twin]}, emails,
        family_timezone='America/New_York', parent_fixed_ids={id(twin)},
        same_fact=lambda a, b: True)
    assert [r['time'] for r in parsed['events']] == ['11:00 AM', '10:00 AM']


def test_a_twin_on_another_day_or_at_another_time_or_with_an_end_stays():
    emails = [_bulletin(), _correction(MOVE_FESTIVAL + SIGNED)]
    other_day = _festival('PTO Fall Festival', date='2026-10-31')
    other_time = _festival('PTO Fall Festival', time='1:00 PM')
    ended = _festival('PTO Fall Festival', end_time='12:00')
    for twin, expect in ((other_day, '10:00 AM'), (ended, '10:00 AM')):
        rows = _twins(_festival('Fall Festival'), twin, emails,
                      same_fact=lambda a, b: True)
        assert [r['time'] for r in rows] == ['11:00 AM', expect]


def test_a_same_named_row_at_another_time_that_day_is_a_second_session():
    emails = [_bulletin(), _correction(MOVE_FESTIVAL + SIGNED)]
    other_time = _festival('PTO Fall Festival', time='1:00 PM')
    rows = _twins(_festival('Fall Festival'), other_time, emails,
                  same_fact=lambda a, b: True)
    assert [r['time'] for r in rows] == ['10:00 AM', '1:00 PM']


def test_a_twin_from_another_mailbox_stays():
    emails = [_bulletin(), _correction(MOVE_FESTIVAL + SIGNED)]
    twin = _festival('PTO Fall Festival', source_mailbox_user_id='family-b')
    rows = _twins(_festival('Fall Festival'), twin, emails,
                  same_fact=lambda a, b: True)
    assert [r['time'] for r in rows] == ['11:00 AM', '10:00 AM']


def test_a_move_does_not_reflow_a_detail_that_never_said_the_old_clock():
    row = _walkathon()
    row['description'] = 'Bring water.\nWear sneakers.'
    got = _repair_moves(row, [_first(), _move()])
    assert got['time'] == '11:00 AM'
    assert got['description'] == 'Bring water.\nWear sneakers.'


# ----------------------- a forwarded block was written by its own From line

ROOM_PARENT = 'Dana Room Parent <dana@parents.example>'
MOVE_WORDS = 'The Fall Festival has moved to 11:00 AM.'


def _forward_block(from_line, sentence, block_date='Mon, Oct 12, 2026 at 8:00 AM',
                   sent='Mon, 12 Oct 2026 10:00:00 -0400', gmail_id='fwd-1'):
    header = f'{from_line}\n' if from_line else ''
    return _from_school(
        _email('Sharing this.\n\n---------- Forwarded message ---------\n'
               f'{header}Date: {block_date}\n'
               'Subject: Hillcrest Weekly Bulletin\n\n' + sentence,
               'Fwd: Hillcrest Weekly Bulletin', sent, gmail_id=gmail_id),
        ROOM_PARENT)


@pytest.mark.parametrize('from_line,ends', [
    pytest.param('From: Hillcrest PTO <pto@hillcrest-elem.example>',
                 '11:00 AM', id='block-from-is-the-same-sender'),
    pytest.param('', '10:00 AM', id='block-has-no-from-line'),
    pytest.param('From: Hillcrest PTO', '10:00 AM', id='from-line-has-no-address'),
    pytest.param('From: Someone <someone@elsewhere.example>', '10:00 AM',
                 id='block-from-is-another-domain'),
    pytest.param('From: Office <office@hillcrest-elem.example>', '10:00 AM',
                 id='block-from-is-another-address-on-the-same-domain'),
])
def test_an_old_time_known_only_from_a_forward_counts_for_the_blocks_own_sender(
        from_line, ends):
    forward = _forward_block(from_line, BULLETIN)
    got = _repair_moves(
        _festival(), [forward, _correction(MOVE_WORDS)])
    assert got['time'] == ends


def test_the_forwarders_own_words_keep_the_forwarder_as_their_sender():
    own = _from_school(
        _email(BULLETIN, 'Fall Festival', 'Mon, 12 Oct 2026 10:00:00 -0400',
               gmail_id='fwd-1'), ROOM_PARENT)
    own['subject'] = 'Fwd: Fall Festival'
    own['body'] = ('Heads up, ' + BULLETIN + '\n\n'
                   '---------- Forwarded message ---------\n'
                   'From: Hillcrest PTO <pto@hillcrest-elem.example>\n'
                   'Date: Mon, Oct 12, 2026 at 8:00 AM\n'
                   'Subject: Bulletin\n\nSee you there.')
    got = _repair_moves(_festival(), [own, _correction(MOVE_WORDS)])
    assert got['time'] == '10:00 AM'
    parent_move = _correction(MOVE_WORDS, sender=ROOM_PARENT)
    got = _repair_moves(_festival(), [own, parent_move])
    assert got['time'] == '11:00 AM'


@pytest.mark.parametrize('from_line,ends', [
    pytest.param('From: Hillcrest PTO <pto@hillcrest-elem.example>',
                 '11:00 AM', id='forwarded-correction-from-the-same-sender'),
    pytest.param('From: Someone <someone@elsewhere.example>', '10:00 AM',
                 id='forwarded-correction-from-another-domain'),
    pytest.param('', '10:00 AM', id='forwarded-correction-with-no-from-line'),
])
def test_a_forwarded_copy_of_the_correction_is_the_blocks_senders_words(
        from_line, ends):
    forward = _forward_block(
        from_line, MOVE_WORDS, block_date='Tue, Oct 13, 2026 at 9:00 AM',
        sent='Fri, 16 Oct 2026 18:00:00 -0400')
    got = _repair_moves(_festival(), [_bulletin(), forward])
    assert got['time'] == ends


# ------------------------------------------------ a move names one occurrence

LATER_BULLETIN = 'The Fall Festival is Saturday, October 31 at 10:00 AM on the back field.'


def _later_bulletin():
    return _from_school(
        _email(LATER_BULLETIN, 'Hillcrest Weekly Bulletin',
               BULLETIN_SENT, gmail_id='msg-0'), PTO)


def _two_festival_days(order=(0, 1)):
    rows = [_festival(date='2026-10-24'), _festival(date='2026-10-31')]
    return [rows[i] for i in order]


def _repair_all(rows, emails, **kw):
    parsed = st.repair_stated_times(
        {'events': rows}, emails, family_timezone='America/New_York',
        parent_fixed_ids=set(), **kw)
    return [r['time'] for r in parsed['events']]


@pytest.mark.parametrize('order', [(0, 1), (1, 0)])
def test_an_undated_move_for_an_event_held_on_two_days_moves_neither(order):
    emails = [_bulletin(), _later_bulletin(), _correction(MOVE_WORDS)]
    assert _repair_all(_two_festival_days(order), emails) == ['10:00 AM'] * 2
    assert _repair_all([_festival()], [_bulletin(), _correction(MOVE_WORDS)]) == [
        '11:00 AM']


@pytest.mark.parametrize('order', [(0, 1), (1, 0)])
def test_a_dated_move_moves_only_the_day_it_names(order):
    emails = [_bulletin(), _later_bulletin(), _correction(MOVE_FESTIVAL)]
    rows = _two_festival_days(order)
    got = dict(zip([r['date'] for r in rows], _repair_all(rows, emails)))
    assert got == {'2026-10-24': '11:00 AM', '2026-10-31': '10:00 AM'}


def test_an_undated_move_stops_when_an_email_puts_the_name_on_another_day():
    elsewhere = _from_school(
        _email('Volunteers are needed for the Fall Festival on Saturday, '
               'October 31.', 'Volunteer call', BULLETIN_SENT, gmail_id='msg-5'),
        PTO)
    emails = [_bulletin(), elsewhere, _correction(MOVE_WORDS)]
    assert _repair_moves(_festival(), emails)['time'] == '10:00 AM'
    dated = [_bulletin(), elsewhere, _correction(MOVE_FESTIVAL)]
    assert _repair_moves(_festival(), dated)['time'] == '11:00 AM'


def test_a_second_session_the_same_day_blocks_even_a_dated_move():
    emails = [_bulletin(), _correction(MOVE_FESTIVAL)]
    second = _festival(time='1:00 PM')
    assert _repair_all([_festival(), second], emails) == ['10:00 AM', '1:00 PM']
    assert _repair_all([_festival()], emails) == ['11:00 AM']


def test_a_same_named_row_on_another_day_blocks_an_undated_move():
    emails = [_bulletin(), _correction(MOVE_WORDS)]
    other = _festival('PTO Fall Festival', date='2026-10-31')
    assert _repair_all([_festival(), other], emails) == ['10:00 AM', '10:00 AM']
    dated = [_bulletin(), _correction(MOVE_FESTIVAL)]
    assert _repair_all([_festival(), other], dated) == ['11:00 AM', '10:00 AM']


def test_a_row_with_the_same_name_twice_on_one_day_and_one_clock_still_moves():
    emails = [_bulletin(), _correction(MOVE_WORDS)]
    assert _repair_all([_festival(), _festival()], emails) == ['11:00 AM'] * 2


# ------------------------------- the writer's own row for the correction

REMINDER_SENT = 'Wed, 14 Oct 2026 09:00:00 -0400'
OLDER_SENT = 'Sun, 11 Oct 2026 09:00:00 -0400'


def _row_from(gmail_id, time='11:00 AM'):
    row = _festival(time=time)
    if gmail_id is None:
        row.pop('gmail_id')
        row['source_subject'] = 'Something unrelated'
    else:
        row['gmail_id'] = gmail_id
    return row


def _moved_with_other_row(other, extra_emails=(), order=(0, 1)):
    rows = [_festival(), other]
    rows = [rows[i] for i in order]
    emails = [_bulletin(), _correction(MOVE_WORDS), *extra_emails]
    got = _repair_all(rows, emails)
    return got[order.index(0)]


@pytest.mark.parametrize('order', [(0, 1), (1, 0)])
def test_the_writers_own_row_for_the_correction_is_not_another_session(order):
    other = _row_from('msg-2')
    assert _moved_with_other_row(other, order=order) == '11:00 AM'


def test_a_session_already_at_the_new_time_before_the_move_still_blocks():
    older = _from_school(
        _email('The Fall Festival is Saturday, October 24 at 11:00 AM.',
               'Fall Festival crafts', OLDER_SENT, gmail_id='msg-0'), PTO)
    other = _row_from('msg-0')
    assert _moved_with_other_row(other, [older]) == '10:00 AM'


def test_a_row_citing_a_reminder_received_after_the_move_is_not_a_session():
    reminder = _from_school(
        _email('Reminder: the Fall Festival is Saturday, October 24 at 11:00 AM.',
               'Fall Festival reminder', REMINDER_SENT, gmail_id='msg-3'), PTO)
    other = _row_from('msg-3')
    assert _moved_with_other_row(other, [reminder]) == '11:00 AM'


def test_a_row_citing_nothing_at_the_new_time_still_blocks():
    assert _moved_with_other_row(_row_from(None)) == '10:00 AM'


def test_a_row_citing_an_email_outside_the_pool_still_blocks():
    assert _moved_with_other_row(_row_from('msg-elsewhere')) == '10:00 AM'


def test_another_clock_citing_the_move_email_is_still_another_session():
    assert _moved_with_other_row(_row_from('msg-2', time='1:00 PM')) == '10:00 AM'


# ---------------------------------------- what the sentence says after the clock

@pytest.mark.parametrize('words, location, ends', [
    pytest.param('The Fall Festival has moved to 11:00 AM for fifth graders only.',
                 'Track', '10:00 AM', id='a grade the row does not say'),
    pytest.param('The Fall Festival has moved to 11:00 AM at the North Campus.',
                 'Track', '10:00 AM', id='a campus the row is not at'),
    pytest.param('The Fall Festival has moved to 11:00 AM at the North Campus.',
                 'North Campus', '11:00 AM', id='a campus the row is at'),
    pytest.param('The Fall Festival has moved to 11:00 AM only.',
                 'Track', '10:00 AM', id='only, with nothing it limits'),
    pytest.param('The Fall Festival has moved to 11:00 AM in the gym.',
                 'Track', '10:00 AM', id='a place after the clock'),
    pytest.param('The Fall Festival has moved to 11:00 AM instead of noon.',
                 'Track', '10:00 AM', id='instead of something'),
    pytest.param('The Fall Festival has moved to 11:00 AM on Saturday, October 24.',
                 'Track', '11:00 AM', id='the row own day after the clock'),
    pytest.param('"The Fall Festival has moved to 11:00 AM!"',
                 'Track', '11:00 AM', id='quotes and an exclamation mark'),
])
def test_anything_after_the_clock_must_be_something_the_row_itself_says(
        words, location, ends):
    row = _festival(location=location)
    got = _repair_moves(row, [_bulletin(), _correction(words)])
    assert got['time'] == ends


# ----------------------------------------------------------------- twins

def test_a_twin_without_the_scope_word_stays_while_the_first_row_moves():
    words = ('The Fall Festival on Saturday, October 24 has moved to 11:00 AM '
             'at the North Campus.')
    emails = [_bulletin(), _correction(words)]
    first = _festival('Fall Festival', location='North Campus')
    rows = _twins(first, _festival('PTO Fall Festival'), emails,
                  same_fact=lambda a, b: True)
    assert [r['time'] for r in rows] == ['11:00 AM', '10:00 AM']
    both = _twins(_festival('Fall Festival', location='North Campus'),
                  _festival('PTO Fall Festival', location='North Campus'),
                  emails, same_fact=lambda a, b: True)
    assert [r['time'] for r in both] == ['11:00 AM', '11:00 AM']


def test_a_twin_with_no_older_reading_of_its_own_stays():
    emails = [_bulletin(), _correction(MOVE_FESTIVAL + SIGNED)]
    rows = _twins(_festival('Fall Festival'), _festival('Autumn Fair'), emails,
                  same_fact=lambda a, b: True)
    assert [r['time'] for r in rows] == ['11:00 AM', '10:00 AM']


def test_an_undated_move_leaves_a_twin_that_has_another_same_named_day():
    both_names = _from_school(
        _email('The Fall Festival is Saturday, October 24 at 10:00 AM. '
               'The Harvest Fair is Saturday, October 24 at 10:00 AM.',
               'Hillcrest Weekly Bulletin', BULLETIN_SENT, gmail_id='msg-1'),
        PTO)
    emails = [both_names, _correction(MOVE_WORDS)]
    rows = [_festival('Fall Festival'), _festival('Harvest Fair'),
            _festival('Harvest Fair', date='2026-10-31')]
    parsed = st.repair_stated_times(
        {'events': rows}, emails, family_timezone='America/New_York',
        parent_fixed_ids=set(),
        same_fact=lambda a, b: a['title'] != b['title'] or a['date'] == b['date'])
    assert [r['time'] for r in parsed['events']] == [
        '11:00 AM', '10:00 AM', '10:00 AM']
    control = [_festival('Fall Festival'), _festival('Harvest Fair')]
    parsed = st.repair_stated_times(
        {'events': control}, emails, family_timezone='America/New_York',
        parent_fixed_ids=set(), same_fact=lambda a, b: True)
    assert [r['time'] for r in parsed['events']] == ['11:00 AM', '11:00 AM']


# ---------------------------------------------------- drop_time_clause

@pytest.mark.parametrize('text, hhmm, want', [
    ('Starts at 10:00 AM at Gate B; bring the signed permission slip.', '10:00',
     'At Gate B; bring the signed permission slip.'),
    ('Starts at 10:00 AM. Games, a bake table and a pumpkin walk.', '10:00',
     'Games, a bake table and a pumpkin walk.'),
    ('Bring a blanket. Doors open at 10:00 AM.', '10:00', 'Bring a blanket.'),
    ('10:00 AM-1:00 PM on the back field.', '10:00', 'On the back field.'),
    ('Line one.\nLine two.', '10:00', 'Line one.\nLine two.'),
    ('Starts at 11:00 AM. Bring water.', '10:00', 'Starts at 11:00 AM. Bring water.'),
    ('Practice starts at 14:00 in the gym.', '14:00', 'Practice in the gym.'),
    ('Doors open at 10:00 a.m. to 1:00 p.m. Bring snacks.', '10:00', 'Bring snacks.'),
    ('Join us from 10:00 AM until 1:00 PM, bring water.\n\nSee you.', '10:00',
     'Join us, bring water.\n\nSee you.'),
    ('Games at the gym and starts at 10:00 a.m.', '10:00', 'Games at the gym.'),
    ('The walk 9:00 AM-10:00 AM is fun.', '10:00', 'The walk 9:00 AM-10:00 AM is fun.'),
    ('Bring water. Starts at 10:00 AM.\nThanks!\n', '10:00',
     'Bring water. Thanks!\n'),
    ('Starts at 10:00 AM Pacific. Bring water.', '10:00', 'Bring water.'),
])
def test_only_the_old_time_clause_leaves_the_detail(text, hhmm, want):
    assert st.drop_time_clause(text, hhmm) == want


def test_a_detail_that_never_states_the_clock_comes_back_byte_for_byte():
    text = '  Bring water.  \n\n Wear sneakers.   Starts at 11:00 AM.\n'
    assert st.drop_time_clause(text, '10:00') is text
    assert st.drop_time_clause('', '10:00') == ''
    assert st.drop_time_clause(text, '') is text


def test_untouched_sentences_keep_their_own_spacing():
    text = 'Bring  water.\n\nStarts at 10:00 AM at the gate.   Wear   sneakers.'
    assert st.drop_time_clause(text, '10:00') == (
        'Bring  water.\n\nAt the gate.   Wear   sneakers.')


# --------------------------------------------------- off is exactly main

def test_a_stale_forward_that_arrives_last_wins_a_time_to_confirm_row_as_on_main():
    # 10:00 AM is what origin/main's stated_time gives for these emails.
    row = _row('Walkathon', source_subject='Walkathon')
    got = _repair(row, [_first(), _move(), _forward_of_the_first()])
    assert got['time'] == '10:00 AM'
    row = _row('Walkathon', source_subject='Walkathon')
    got = _repair_moves(row, [_first(), _move(), _forward_of_the_first()])
    assert got['time'] == '11:00 AM'


def test_the_readings_with_the_rule_off_are_one_group_per_email():
    row = _row('Walkathon', source_subject='Walkathon')
    readings = st._readings(
        row, [_first(), _forward_of_the_first()], 'America/New_York')
    assert [r[1] for r in readings] == [
        st._received(_first()), st._received(_forward_of_the_first())]


# ------------------------- a parent's new time drops the old time clause too

class _ParentDB:
    def __init__(self, values):
        self.values = values

    def get_parent_decisions_for_facts(self, user_id, facts):
        return [{'fact_index': 0, 'decision_id': 'd-1', 'values': self.values}]


def _decided(monkeypatch, on, values, description='Starts at 10:00 AM. Bring water.'):
    if on:
        monkeypatch.setenv('SAME_EVENT_REPAIR_ENABLED', '1')
    else:
        monkeypatch.delenv('SAME_EVENT_REPAIR_ENABLED', raising=False)
    row = {'title': 'Fall Festival', 'date': '2026-10-24', 'time': '10:00 AM',
           'gmail_id': 'msg-1', 'description': description}
    od.apply_saved_parent_decisions(
        _ParentDB(values), 1, {'events': [row], 'action_items': []})
    return row


def test_a_saved_new_time_drops_the_old_time_clause_when_the_switch_is_on(monkeypatch):
    row = _decided(monkeypatch, True, {'date': '2026-10-24 11:00'})
    assert row['description'] == 'Bring water.'
    assert row['date'] == '2026-10-24 11:00' and row['time'] == ''
    assert row['_parent_decision_id'] == 'd-1'


def test_a_saved_new_time_leaves_the_detail_alone_when_the_switch_is_off(monkeypatch):
    row = _decided(monkeypatch, False, {'date': '2026-10-24 11:00'})
    assert row['description'] == 'Starts at 10:00 AM. Bring water.'
    assert row['date'] == '2026-10-24 11:00' and row['time'] == ''


@pytest.mark.parametrize('values', [
    {'date': '2026-10-31'},
    {'date': '2026-10-24 10:00'},
    {'child_name': 'Jack'},
])
def test_a_saved_decision_that_sets_no_different_clock_leaves_the_detail(
        monkeypatch, values):
    row = _decided(monkeypatch, True, values)
    assert row['description'] == 'Starts at 10:00 AM. Bring water.'


# ---------------------------------- a number in a restriction counts

WALK_FIRST = 'The Walkathon is Saturday, October 24 at 10:00 AM.'


def _walk_row(title='Walkathon', location='Track', **extra):
    return _row(title, time='10:00 AM', date='2026-10-24',
                source_subject='Hillcrest Weekly Bulletin', gmail_id='msg-1',
                location=location, **extra)


def _walk_emails(sentence):
    original = _from_school(
        _email(WALK_FIRST, 'Hillcrest Weekly Bulletin', BULLETIN_SENT,
               gmail_id='msg-1'), PTO)
    correction = _from_school(
        _email(sentence, 'Walkathon time change', CORRECTION_SENT,
               gmail_id='msg-2'), PTO)
    return [original, correction]


def _walk_move(title, location, tail):
    sentence = f'The Walkathon has moved to 11:00 AM {tail}.'
    return _repair_moves(_walk_row(title, location), _walk_emails(sentence))


@pytest.mark.parametrize('title, location, tail, ends', [
    pytest.param('Walkathon', 'Room 101', 'in Room 202', '10:00 AM', id='room_other'),
    pytest.param('Walkathon', 'Room 202', 'in Room 202', '11:00 AM', id='room_same'),
    pytest.param('Walkathon', 'Campus 1', 'at Campus 2', '10:00 AM', id='campus_other'),
    pytest.param('Walkathon', 'Campus 2', 'at Campus 2', '11:00 AM', id='campus_same'),
    pytest.param('Walkathon', 'Room 5A', 'in Room 5B', '10:00 AM', id='class_other'),
    pytest.param('Walkathon', 'Room 5B', 'in Room 5B', '11:00 AM', id='class_same'),
    pytest.param('Grade 4: Walkathon', 'Track', 'for Grade 5', '10:00 AM',
                 id='grade_other'),
    pytest.param('Grade 4: Walkathon', 'Track', 'for 5th grade', '10:00 AM',
                 id='grade_other_ordinal'),
    pytest.param('Grade 4: Walkathon', 'Track', 'for fifth graders only', '10:00 AM',
                 id='grade_other_words'),
    pytest.param('Grade 5: Walkathon', 'Track', 'for Grade 5', '11:00 AM',
                 id='grade_same'),
    pytest.param('Grade 5: Walkathon', 'Track', 'for 5th grade', '11:00 AM',
                 id='grade_same_ordinal'),
    pytest.param('Grade 5: Walkathon', 'Track', 'for fifth graders only', '11:00 AM',
                 id='grade_same_words'),
    pytest.param('Walkathon', 'Room 202', 'in Rooms 201-202', '10:00 AM',
                 id='a_range_of_rooms_is_not_this_room'),
    pytest.param('Grade 4: Walkathon', 'Track', 'for grades 3-5', '10:00 AM',
                 id='a_range_of_grades_is_not_this_grade'),
    pytest.param('Walkathon', 'Track', 'for Grade 5', '10:00 AM',
                 id='the_row_names_no_grade'),
    pytest.param('Walkathon', 'Rm 202', 'in Room 202', '10:00 AM',
                 id='another_word_for_room'),
    pytest.param('5B: Walkathon', 'Track', 'for 5B', '11:00 AM', id='class_label_same'),
    pytest.param('5A: Walkathon', 'Track', 'for 5B', '10:00 AM', id='class_label_other'),
])
def test_a_numbered_restriction_must_be_the_rows_own(title, location, tail, ends):
    row = _walk_move(title, location, tail)
    assert row['time'] == ends
    assert ('_time_moved_from' in row) == (ends == '11:00 AM')


@pytest.mark.parametrize('order', [(0, 1), (1, 0)])
@pytest.mark.parametrize('first, twin, tail, twin_ends', [
    pytest.param(('Walkathon', 'Room 202'), ('PTO Walkathon', 'Room 101'),
                 'in Room 202', '10:00 AM', id='room_other_number'),
    pytest.param(('Walkathon', 'Room 202'), ('PTO Walkathon', 'Room 202'),
                 'in Room 202', '11:00 AM', id='room_same_number'),
    pytest.param(('Grade 5: Walkathon', 'Track'), ('Grade 4: PTO Walkathon', 'Track'),
                 'for Grade 5', '10:00 AM', id='grade_other_number'),
    pytest.param(('Grade 5: Walkathon', 'Track'), ('Grade 5: PTO Walkathon', 'Track'),
                 'for Grade 5', '11:00 AM', id='grade_same_number'),
])
def test_a_twin_moves_only_with_the_same_number(order, first, twin, tail, twin_ends):
    rows = [_walk_row(*first), _walk_row(*twin)]
    ends = ['11:00 AM', twin_ends]
    ordered = [rows[i] for i in order]
    emails = _walk_emails(f'The Walkathon has moved to 11:00 AM {tail}.')
    got = _twins(*ordered, emails, same_fact=lambda a, b: True)
    assert [r['time'] for r in got] == [ends[i] for i in order]


# ------------------------------ a move needs proof of whose mail it is

def _proven():
    return _festival(), _bulletin(), _correction(MOVE_WORDS)


def _drop_ids(email):
    email.pop('id')
    email.pop('gmail_id')


UNPROVEN = {
    'row_has_no_owner': lambda row, orig, corr: row.pop('source_mailbox_user_id'),
    'original_has_no_owner': lambda row, orig, corr: orig.pop('source_mailbox_user_id'),
    'correction_has_no_owner': lambda row, orig, corr: corr.pop('source_mailbox_user_id'),
    'row_names_another_mailbox': lambda row, orig, corr: row.update(
        source_mailbox_user_id='family-b'),
    'correction_conflicting_mailbox_user_id': lambda row, orig, corr: corr.update(
        mailbox_user_id='family-b'),
    'original_conflicting_user_id': lambda row, orig, corr: orig.update(
        user_id='family-b'),
    'correction_has_no_message_id': lambda row, orig, corr: _drop_ids(corr),
    'original_has_no_message_id': lambda row, orig, corr: _drop_ids(orig),
    'original_and_correction_share_an_id': lambda row, orig, corr: corr.update(
        id='msg-1', gmail_id='msg-1'),
}


def test_a_fully_proven_move_still_moves():
    row, original, correction = _proven()
    got = _repair_moves(row, [original, correction])
    assert got['time'] == '11:00 AM'
    assert got['_time_moved_from'] == '10:00 AM'


@pytest.mark.parametrize('kind', list(UNPROVEN))
def test_a_move_without_proof_of_whose_mail_it_is_changes_nothing(kind):
    row, original, correction = _proven()
    UNPROVEN[kind](row, original, correction)
    before = copy.deepcopy(row)
    got = _repair_moves(row, [original, correction])
    assert got == before


@pytest.mark.parametrize('order', [(0, 1), (1, 0)])
@pytest.mark.parametrize('twin_owner', ['none', 'another'])
def test_a_twin_without_the_same_owner_stays_while_the_first_row_moves(
        order, twin_owner):
    twin = _festival('PTO Fall Festival')
    if twin_owner == 'none':
        twin.pop('source_mailbox_user_id')
    else:
        twin['source_mailbox_user_id'] = 'family-b'
    rows = [_festival('Fall Festival'), twin]
    ends = ['11:00 AM', '10:00 AM']
    ordered = [rows[i] for i in order]
    emails = [_bulletin(), _correction(MOVE_FESTIVAL + SIGNED)]
    got = _twins(*ordered, emails, same_fact=lambda a, b: True)
    assert [r['time'] for r in got] == [ends[i] for i in order]


def test_a_move_the_callback_refuses_leaves_the_row_and_the_count_alone(capsys):
    row, original, correction = _proven()
    before = copy.deepcopy(row)
    asked = []

    def refuse(moved_row, email):
        asked.append(email)
        return False

    got = _repair_moves(row, [original, correction], on_move=refuse)
    assert asked, 'the callback was never asked'
    assert got == before
    assert 'moved=1' not in capsys.readouterr().out


def test_a_move_the_callback_accepts_is_counted(capsys):
    row, original, correction = _proven()
    got = _repair_moves(row, [original, correction], on_move=lambda r, e: True)
    assert got['time'] == '11:00 AM'
    assert 'moved=1' in capsys.readouterr().out


# ------------------------------------------- citing the correction

def _citing_pair():
    email = _email('The Maple Grove Walkathon on Saturday will now start at 11:00 AM '
                   'at the school field.', 'Maple Grove Walkathon time change',
                   MOVE_SENT, gmail_id='msg-2')
    email.update(sender='School <office@school.example>', received_at='1760000000000')
    row = _row('Maple Grove Walkathon', time='11:00 AM', source_subject='Old subject',
               gmail_id='msg-1')
    return row, email


def test_citing_a_proven_correction_says_it_did():
    row, email = _citing_pair()
    assert od._cite_time_correction(row, email) is True
    assert row['gmail_id'] == 'msg-2'


@pytest.mark.parametrize('kind', [
    'email_has_no_message_id', 'email_has_no_owner', 'row_names_another_mailbox',
    'email_has_a_conflicting_mailbox_user_id'])
def test_citing_a_correction_that_cannot_be_proven_says_so_and_changes_nothing(kind):
    row, email = _citing_pair()
    if kind == 'email_has_no_message_id':
        _drop_ids(email)
    elif kind == 'email_has_no_owner':
        email.pop('source_mailbox_user_id')
    elif kind == 'row_names_another_mailbox':
        row['source_mailbox_user_id'] = 'family-b'
    else:
        email['mailbox_user_id'] = 'family-b'
    before = copy.deepcopy(row)
    assert od._cite_time_correction(row, email) is False
    assert row == before
