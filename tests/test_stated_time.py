"""A letter keeps the clock the email stated.

The Friday Oct 16 letters said "time to confirm" for a walkathon at
10:00 a.m., a parade at 11:00 AM, a party from 3:30–5:00 PM, and a dance
from 5:30 p.m. to 7:30 p.m. Another row showed "1:00 PM Pacific" as 1:00
PM in an Eastern family's letter. These are the same shapes, with no
real inboxes. Nothing is remembered between calls.
"""
import inspect
from datetime import datetime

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
    row = _row('Class party', source_subject='Class party')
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
    row = _row('Class party', source_subject='Class party')
    email = _email(
        "The class party is Saturday at 2:00 PM, Sunday's dance starts at 6 PM.",
        'Class party',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == '2:00 PM'


def test_a_later_weekday_without_another_event_keeps_the_clock():
    row = _row('Walkathon', source_subject='Walkathon')
    email = _email(
        'The Walkathon is Saturday, Sunday at 10:00 a.m.',
        'Walkathon',
        'Thu, 01 Oct 2026 09:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == '10:00 a.m.'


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
    row = _row('Class party', source_subject='Class party')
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

def test_pass_stops_when_the_time_budget_is_spent(capsys):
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
    logged = capsys.readouterr().out
    assert 'skipped=' in logged
    assert 'Soccer practice' in logged


def test_beginning_at_11am_is_the_parade_time():
    """The Sunday letter said the parade time still needed confirming.
    The email had already said when it started."""
    row = _row('Horace Mann Halloween Parade', date='2026-10-30',
               source_subject='Lower Division Friday')
    email = _email(
        'On Friday, October 30th the Horace Mann Halloween Parade will be held. '
        'Beginning at 11am, both ND & LD students will leave their classrooms.',
        'Lower Division Friday',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert 'time to confirm' not in got['time'].lower()
    assert '11' in got['time']
    assert got['date'] == '2026-10-30 11:00'


def test_a_stated_zone_stays_on_the_clock_for_an_eastern_family():
    """1:00pm PST was shown as 1:00 PM, as if it were already Eastern."""
    row = _row("Bode's birthday party", time='1:00 PM', date='2026-10-16',
               source_subject='Party invite')
    email = _email(
        "Bode's birthday party is Sunday, October 16 at 1:00pm PST at the park.",
        'Party invite',
        'Wed, 14 Oct 2026 10:00:00 -0700')
    got = _repair(row, [email])
    assert got['time'] == '1:00pm PST (5:00 PM ET)'
    assert got['date'] == '2026-10-16 17:00'
    assert 'time to confirm' not in got['time'].lower()


def test_an_ordinary_event_word_does_not_lend_its_clock():
    """'Game', 'practice' and 'registration' are real events even though
    they are too generic to decide which row an email is about."""
    row = _row('Science fair', date='2026-10-30', source_subject='Friday notes')
    for body in (
        'The science fair is Friday.\nThe game starts at 6 PM.',
        'The science fair is Friday.\nPractice at 4 PM.',
        'The science fair is Friday.\nClass party at 2 PM.',
        'The science fair is Friday.\nOctober 30.\nMeeting at 7 PM.',
    ):
        got = _repair(row, [_email(body, 'Friday notes',
                                   'Fri, 02 Oct 2026 12:00:00 -0400')])
        assert got['time'] == 'time to confirm', body
    walk = _row('Walkathon', source_subject='Walkathon this Saturday')
    got = _repair(walk, [_email(
        'The Walkathon is Saturday. Registration begins at 9:00 a.m.',
        'Walkathon this Saturday', 'Thu, 01 Oct 2026 09:00:00 -0400')])
    assert got['time'] == 'time to confirm'


def test_a_word_that_names_the_event_does_not_lend_its_clock():
    """A participle is the event when it is the thing named, and a clock
    that introduces a later event stays with that event."""
    row = _row('Class party', source_subject='Class party')
    when = 'Fri, 02 Oct 2026 12:00:00 -0400'
    for body in (
        'Class party Saturday, bowling at 6 PM.',
        'Class party Saturday, the wrestling at 6 PM.',
        'Class party is Saturday and swimming at 6 PM.',
        'Class party is Saturday. Starting at 6 PM, the dance begins.',
        'Class party is Saturday.\nSwimming at 9:00 AM.',
    ):
        got = _repair(row, [_email(body, 'Class party', when)])
        assert got['time'] == 'time to confirm', body
        assert '6' not in got['time']
        assert '9' not in got['time']


def test_the_event_a_sentence_goes_on_to_name_keeps_that_clock():
    row = _row('Dance', source_subject='Saturday notes')
    email = _email(
        'Class party is Saturday. Starting at 6 PM, the dance begins.',
        'Saturday notes',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == '6 PM'


def test_a_second_stated_clock_stays_to_confirm():
    row = _row('Science fair', date='2026-10-30', source_subject='Friday notes')
    email = _email(
        'The science fair is Friday at 10:00 AM.\nAt 11:00 AM.',
        'Friday notes',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == 'time to confirm'


def test_the_next_breath_keeps_the_stated_time_and_a_different_event_does_not():
    """General, not one school's wording: the clock in the next breath
    belongs to the event just named. The next event's clock does not."""
    row = _row('Science fair', date='2026-10-30', source_subject='Friday notes')
    email = _email(
        'The science fair is Friday, October 30.\n'
        'At 11am.\n'
        'The concert starts at 6 PM.',
        'Friday notes',
        'Fri, 02 Oct 2026 12:00:00 -0400')
    got = _repair(row, [email])
    assert got['time'] == '11am'
    assert '6' not in got['time']
    assert 'time to confirm' not in got['time'].lower()


def test_a_large_letter_finishes_inside_the_budget():
    """The check used to give up after 20 seconds and leave the letter
    as written. A long letter still finishes, and the stated time on the
    last row is kept. Another account's mail cannot supply it."""
    import time as _time

    filler = ('Please bring a jacket and a water bottle for the afternoon. '
              'The office is closed for the staff meeting. ')
    emails = []
    for i in range(120):
        emails.append({
            'id': f'm{i}', 'gmail_id': f'm{i}',
            'subject': f'Bulletin {i}', 'sender': 'school@example.org',
            'body': filler * 250,
            'received_at': '2026-10-15T12:00:00Z',
            'source_mailbox_user_id': 'family-a',
        })
    emails[7]['subject'] = 'Science fair'
    emails[7]['body'] += ' The science fair is Friday, October 30.\nAt 11:00 a.m. '
    emails.append({
        'id': 'other', 'gmail_id': 'other', 'subject': 'Science fair',
        'body': 'The science fair is Friday at 4:00 a.m.',
        'received_at': '2026-10-15T12:00:00Z',
        'source_mailbox_user_id': 'family-b',
    })
    rows = [{
        'title': f'Club {i}', 'date': '2026-10-17', 'time': 'time to confirm',
        'gmail_id': f'm{i}', 'source_subject': f'Bulletin {i}',
        'source_mailbox_user_id': 'family-a',
    } for i in range(40)]
    rows.append({
        'title': 'Science fair', 'date': '2026-10-30', 'time': 'time to confirm',
        'gmail_id': 'm7', 'source_subject': 'Science fair',
        'source_mailbox_user_id': 'family-a',
    })
    parsed = {'events': rows}
    t0 = _time.monotonic()
    out = st.repair_stated_times(parsed, emails, 'America/New_York')
    assert _time.monotonic() - t0 < 20
    assert out['events'][-1]['time'] == '11:00 a.m.'
    assert '4:00' not in out['events'][-1]['time']
    assert not any(isinstance(v, st._LetterRead) for v in vars(st).values())


def test_many_rows_can_share_one_long_newsletter():
    """The slow letter is one newsletter that every row is allowed to
    read. Splitting it once has to finish inside the time limit, and a
    clock in it still lands on the row it names."""
    import time as _time

    sentence = ('Soccer practice is on Saturday, October 17 at 9:00 a.m. '
                'at the field, and the parade, the picnic and the dance '
                'follow. ')
    emails = [{
        'id': f'm{i}', 'gmail_id': f'm{i}',
        'subject': 'Soccer practice news', 'sender': 'school@x.org',
        'body': sentence * 400,
        'received_at': '2026-10-15T12:00:00Z',
        'source_mailbox_user_id': 'family-a',
    } for i in range(30)]
    emails[-1]['body'] += (
        ' The Halloween Parade is Friday, October 30 at 11:00 AM.')
    emails.append({
        'id': 'other', 'gmail_id': 'other', 'subject': 'Soccer practice news',
        'body': 'The Halloween Parade is Friday at 4:00 AM.',
        'received_at': '2026-10-16T12:00:00Z',
        'source_mailbox_user_id': 'family-b',
    })
    rows = [{
        'title': 'Soccer practice', 'date': '2026-10-17',
        'time': 'time to confirm', 'gmail_id': f'm{i}',
        'source_subject': 'Soccer practice news',
        'source_mailbox_user_id': 'family-a',
    } for i in range(10)]
    rows.append({
        'title': 'Halloween Parade', 'date': '2026-10-30',
        'time': 'time to confirm', 'gmail_id': 'm29',
        'source_subject': 'Soccer practice news',
        'source_mailbox_user_id': 'family-a',
    })
    parsed = {'events': rows}
    t0 = _time.monotonic()
    st.repair_stated_times(parsed, emails, 'America/New_York')
    assert _time.monotonic() - t0 < 20
    assert rows[0]['time'] == '9:00 a.m.'
    assert rows[-1]['time'] == '11:00 AM'
    assert '4:00' not in rows[-1]['time']


def test_email_words_are_read_once_per_email():
    import date_second_read as dsr
    dsr._email_words.cache_clear()
    text = 'Soccer practice at the field on Saturday. ' * 50
    row = {'title': 'Soccer practice', 'date': '2026-10-17'}
    for _ in range(20):
        dsr._binds_row('Soccer practice at 9 AM', row, 'event', text)
    info = dsr._email_words.cache_info()
    assert info.misses == 1 and info.hits == 19
