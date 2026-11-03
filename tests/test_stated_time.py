"""A letter keeps the clock the email stated.

The Friday Oct 16 letters said "time to confirm" for a walkathon at
10:00 a.m., a parade at 11:00 AM, a party from 3:30–5:00 PM, and a dance
from 5:30 p.m. to 7:30 p.m. Another row showed "1:00 PM Pacific" as 1:00
PM in an Eastern family's letter. These are the same shapes, with no
real inboxes. Nothing is remembered between calls.
"""
import inspect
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
