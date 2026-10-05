"""Every date in a letter must be written in the email it came from.

The two positive cases are the Business Report findings for 2026-09-28
(Pace Academy, read off delivered Resend HTML of 2026-09-28/29). The
source emails themselves were not readable from the build sandbox, so the
bodies below are reconstructions in the school's own shape: the facts
(Noble Knights' Day Thu Oct 22; the Fathers & Special Friends Day form due
Sep 30, the day itself Oct 7) are the reviewer's, the sentences are ours.
Every negative case is a real date the check must never touch.
"""
from datetime import date

import date_proof
from date_proof import prove_letter_dates, store_corrections
import pytest


@pytest.fixture(autouse=True)
def _acting(monkeypatch):
    # These tests pin what the check does when it acts; unset is shadow.
    monkeypatch.setenv('LETTER_DATE_PROOF', '1')


@pytest.fixture(autouse=True)
def _build_day(monkeypatch):
    # The check refuses to move a date onto a day already past, so the
    # fixtures (emails of late September) need a build day to match: the
    # morning of the Business Report letters. Tests that care pass `today=`.
    monkeypatch.setattr(date_proof, '_today', lambda: date(2026, 9, 28))


def _em(gid, body, date='Fri, 25 Sep 2026 15:00:00 -0400', subject='Weekly Update'):
    return {'gmail_id': gid, 'date': date, 'subject': subject, 'body': body}


PACE_WEEKLY = _em('g1', """Dear Lower School families,
Dress-down day is Wednesday, September 30. Students may wear what they choose.
Save the date: Fathers & Special Friends Day is Wednesday, October 7.
Grandparents breakfast is Saturday, October 3 in the dining hall.
Noble Knights' Day is Thursday, Oct. 22. Please have students wear their Noble Knights T-shirts.""")

FSF_FORM = _em('g2', """Join us for Fathers & Special Friends Day on Wednesday, October 7 from 8:15 to 9:30 AM.
Please complete this Google Form by Wednesday, September 30 so we can personalize the morning for your guests.""",
               date='Mon, 21 Sep 2026 09:00:00 -0400', subject='Fathers & Special Friends Day')


def _one(kind, title, when, gid, **extra):
    row = {('title' if kind == 'event' else 'task'): title,
           ('date' if kind == 'event' else 'deadline'): when, 'gmail_id': gid}
    row.update(extra)
    return {'events': [row] if kind == 'event' else [],
            'action_items': [row] if kind == 'action' else []}, row


# ---------------------------------------------------------------- the two

def test_lindsay_noble_knights_moves_to_the_day_the_school_named():
    parsed = {'events': [
        {'title': "Pace Academy: Noble Knights' Day", 'date': '2026-10-03', 'gmail_id': 'g1'},
        {'title': "Pace Academy: LS Noble Knights' Day", 'date': '2026-10-22',
         'source_sender': 'published school calendar'}],
        'action_items': [
        {'task': "Wear Noble Knights T-shirts for LS Noble Knights' Day",
         'deadline': '2026-10-03', 'gmail_id': 'g1'}]}
    prove_letter_dates(parsed, [PACE_WEEKLY], act=True)
    # Oct 3 is written in the email (for the grandparents' breakfast), so
    # the check cannot tell which thing it belongs to: it never MOVES the
    # date on another row's say-so (first live morning, 2026-09-30, every
    # such move was wrong). It drops the wrong day instead; the school's
    # own Oct 22 row stays.
    assert parsed['events'][0]['date'] is None
    assert parsed['events'][1]['date'] == '2026-10-22'
    assert parsed['action_items'][0]['deadline'] is None


def test_noble_knights_with_no_other_row_is_not_left_on_oct_3():
    parsed, row = _one('event', "Pace Academy: Noble Knights' Day", '2026-10-03', 'g1')
    prove_letter_dates(parsed, [PACE_WEEKLY], act=True)
    # Oct 3 is in the email, but it belongs to the grandparents' breakfast.
    # Without a second source agreeing, the safe move is no date at all.
    assert row['date'] is None
    assert row['_check_undated']


def test_jkorver_form_takes_its_stated_deadline_not_the_event_day():
    parsed, row = _one('action', 'Complete the Fathers & Special Friends Day Google Form',
                       '2026-10-07', 'g2')
    prove_letter_dates(parsed, [FSF_FORM], act=True)
    assert row['deadline'] == '2026-09-30'


def test_the_event_itself_keeps_its_own_day():
    parsed, row = _one('event', 'Pace Academy: Fathers & Special Friends Day',
                       '2026-10-07 08:15', 'g2')
    prove_letter_dates(parsed, [FSF_FORM], act=True)
    assert row['date'] == '2026-10-07 08:15'
    assert row['_date_proof'] == 'proven'


def test_invented_date_with_nothing_in_the_email_is_undated():
    em = _em('g3', 'Picture day is coming. Order forms went home in backpacks.')
    parsed, row = _one('event', 'Picture Day', '2026-10-09', 'g3')
    prove_letter_dates(parsed, [em], act=True)
    assert row['date'] is None


# ---------------------------------------------------- dates it must not touch

def test_relative_day_resolved_from_the_email_date():
    em = _em('g4', 'Reminder: the book fair is this Friday in the library.',
             date='Mon, 28 Sep 2026 08:00:00 -0400')
    parsed, row = _one('event', 'Book fair', '2026-10-02', 'g4')
    prove_letter_dates(parsed, [em], act=True)
    assert row['date'] == '2026-10-02'


def test_weekly_series_next_occurrence_is_kept():
    em = _em('g5', 'Soccer practice starts September 29 and runs every Tuesday at 4pm.')
    parsed, row = _one('event', 'Soccer practice', '2026-10-06', 'g5')
    prove_letter_dates(parsed, [em], act=True)
    assert row['date'] == '2026-10-06'


def test_day_inside_a_stated_range_is_kept():
    em = _em('g6', 'Camp Birchwood fall week runs October 12-16. Drop-off 8:30.')
    parsed, row = _one('event', 'Camp Birchwood fall week', '2026-10-14', 'g6')
    prove_letter_dates(parsed, [em], act=True)
    assert row['date'] == '2026-10-14'


def test_ordinal_day_is_kept():
    em = _em('g7', 'Our class trip to the aquarium is on the 22nd. Pack a lunch.')
    parsed, row = _one('event', 'Class trip to the aquarium', '2026-10-22', 'g7')
    prove_letter_dates(parsed, [em], act=True)
    assert row['date'] == '2026-10-22'


def test_prep_todo_on_the_event_day_is_kept():
    em = _em('g8', 'Game day is Saturday, October 3. Bring cleats and a water bottle.')
    parsed, row = _one('action', 'Bring cleats and a water bottle to the game', '2026-10-03', 'g8')
    prove_letter_dates(parsed, [em], act=True)
    assert row['deadline'] == '2026-10-03'


def test_stop_by_is_not_a_deadline():
    em = _em('g9', 'Stop by the spirit table on October 7 to pick up your Knights T-shirt.')
    parsed, row = _one('action', 'Pick up Knights T-shirt at the spirit table', '2026-10-07', 'g9')
    prove_letter_dates(parsed, [em], act=True)
    assert row['deadline'] == '2026-10-07'


def test_stated_deadline_is_proven():
    em = _em('g10', 'Please RSVP for the Harvest Festival by 10/1. The festival is October 10.')
    parsed, row = _one('action', 'RSVP for the Harvest Festival', '2026-10-01', 'g10')
    prove_letter_dates(parsed, [em], act=True)
    assert row['deadline'] == '2026-10-01'
    assert row['_date_proof'] == 'proven'


def test_attachment_text_in_the_body_counts():
    em = _em('g11', 'Please see the attached calendar.\n[PDF attachment]\nOct 16 End of first quarter')
    parsed, row = _one('event', 'End of first quarter', '2026-10-16', 'g11')
    prove_letter_dates(parsed, [em], act=True)
    assert row['date'] == '2026-10-16'


def test_row_without_a_source_is_left_alone():
    parsed = {'events': [{'title': 'Something', 'date': '2026-10-09'}], 'action_items': []}
    prove_letter_dates(parsed, [PACE_WEEKLY], act=True)
    assert parsed['events'][0]['date'] == '2026-10-09'


def test_published_calendar_and_curated_rows_are_left_alone():
    parsed = {'events': [
        {'title': 'Fall Break', 'date': '2026-10-12', 'gmail_id': 'g1',
         'source_sender': 'published school calendar'}], 'action_items': []}
    prove_letter_dates(parsed, [PACE_WEEKLY], act=True)
    assert parsed['events'][0]['date'] == '2026-10-12'


def test_a_date_a_parent_set_is_never_touched():
    parsed, row = _one('event', "Pace Academy: Noble Knights' Day", '2026-10-03', 'g1')
    prove_letter_dates(parsed, [PACE_WEEKLY], act=True, parent_fixed_ids={id(row)})
    assert row['date'] == '2026-10-03'


def test_kill_switch_is_shadow_only(monkeypatch):
    monkeypatch.setenv('LETTER_DATE_PROOF', '0')
    parsed, row = _one('action', 'Complete the Fathers & Special Friends Day Google Form',
                       '2026-10-07', 'g2')
    out = prove_letter_dates(parsed, [FSF_FORM])
    assert row['deadline'] == '2026-10-07'
    assert out['correct'] == 1


def test_unset_is_shadow_only(monkeypatch):
    monkeypatch.delenv('LETTER_DATE_PROOF', raising=False)
    parsed, row = _one('action', 'Complete the Fathers & Special Friends Day Google Form',
                       '2026-10-07', 'g2')
    prove_letter_dates(parsed, [FSF_FORM])
    assert row['deadline'] == '2026-10-07'


def test_idempotent():
    parsed, row = _one('action', 'Complete the Fathers & Special Friends Day Google Form',
                       '2026-10-07', 'g2')
    prove_letter_dates(parsed, [FSF_FORM], act=True)
    prove_letter_dates(parsed, [FSF_FORM], act=True)
    assert row['deadline'] == '2026-09-30'


# --------------------------------------------- store rows: fetched originals

def test_store_row_is_checked_against_its_fetched_original():
    date_proof._failed.clear()
    calls = []

    def fetch(mailbox, gid):
        calls.append((mailbox, gid))
        return dict(FSF_FORM, source_mailbox_user_id=mailbox)
    parsed, row = _one('action', 'Complete the Fathers & Special Friends Day Google Form',
                       '2026-10-07', 'g2')
    prove_letter_dates(parsed, [], mailbox_user_id='u1', fetch_source=fetch, act=True)
    assert calls == [('u1', 'g2')]
    assert row['deadline'] == '2026-09-30'


def test_fetched_original_missing_the_date_proves_nothing():
    date_proof._failed.clear()

    def fetch(mailbox, gid):
        return {'gmail_id': gid, 'date': 'Fri, 25 Sep 2026 15:00:00 -0400',
                'body': 'See the attached flyer for details.'}
    parsed, row = _one('event', 'Fall Fair', '2026-10-17', 'gx')
    prove_letter_dates(parsed, [], mailbox_user_id='u1', fetch_source=fetch, act=True)
    assert row['date'] == '2026-10-17'


def test_fetch_failure_leaves_the_row():
    date_proof._failed.clear()

    def fetch(mailbox, gid):
        raise RuntimeError('gmail down')
    parsed, row = _one('event', 'Fall Fair', '2026-10-17', 'gy')
    prove_letter_dates(parsed, [], mailbox_user_id='u1', fetch_source=fetch, act=True)
    assert row['date'] == '2026-10-17'


def test_corrected_date_is_written_to_the_stored_row():
    class DB:
        def __init__(self):
            self.calls = []

        def update_item_attribution_and_date(self, user_id, kind, item_id, new_date=None):
            self.calls.append((user_id, kind, item_id, new_date))
            return True
    parsed, row = _one('action', 'Complete the Fathers & Special Friends Day Google Form',
                       '2026-10-07', 'g2', _state_item_id='old-1',
                       _state_id_accepted=True)
    prove_letter_dates(parsed, [FSF_FORM], act=True)
    row['_action_id'] = 'new-2'
    db = DB()
    store_corrections(db, 'u1', parsed)
    assert sorted(db.calls) == [('u1', 'action', 'new-2', '2026-09-30'),
                                ('u1', 'action', 'old-1', '2026-09-30')]


def test_an_unaccepted_writer_id_is_never_written_to():
    class DB:
        calls = []

        def update_item_attribution_and_date(self, user_id, kind, item_id, new_date=None):
            self.calls.append(item_id)
            return True
    parsed, row = _one('action', 'Complete the Fathers & Special Friends Day Google Form',
                       '2026-10-07', 'g2', _state_item_id='SOMEONE-ELSE')
    prove_letter_dates(parsed, [FSF_FORM], act=True)
    db = DB()
    store_corrections(db, 'u1', parsed)
    assert 'SOMEONE-ELSE' not in db.calls


def test_carried_row_writes_back_to_its_own_stored_id():
    class DB:
        calls = []

        def update_item_attribution_and_date(self, user_id, kind, item_id, new_date=None):
            self.calls.append((item_id, new_date))
            return True
    parsed, row = _one('action', 'Complete the Fathers & Special Friends Day Google Form',
                       '2026-10-07', 'g2', _carried_id='stored-7')
    prove_letter_dates(parsed, [FSF_FORM], act=True)
    db = DB()
    store_corrections(db, 'u1', parsed)
    assert ('stored-7', '2026-09-30') in db.calls


# ------------------------------------ the reviewer's cases: never move these

REVIEW = 'Thu, 01 Oct 2026 09:00:00 -0400'


def _check(kind, title, when, body, **row_extra):
    em = _em('r', body, date=REVIEW)
    parsed, row = _one(kind, title, when, 'r', **row_extra)
    prove_letter_dates(parsed, [em], act=True)
    return row


def test_an_order_deadline_is_not_the_day_you_wear_it():
    row = _check('action', 'Wear Noble Knights T-shirt', '2026-10-22',
                 "Noble Knights' Day is Thursday, Oct 22 - order your Noble Knights T-shirt by Oct 5.")
    assert row['deadline'] == '2026-10-22'


def test_a_form_deadline_is_not_the_day_you_bring_a_friend():
    row = _check('action', 'Bring a special friend to Special Friends Day', '2026-10-07',
                 'Fathers & Special Friends Day is Wednesday, Oct 7; please complete the Google Form by Sep 30.')
    assert row['deadline'] == '2026-10-07'


def test_a_signup_deadline_is_not_the_party():
    row = _check('action', 'Send a snack for the class party', '2026-10-30',
                 'The class Halloween party is Oct 30 (sign up to send a party snack by Oct 20).')
    assert row['deadline'] == '2026-10-30'


def test_book_fair_open_until_is_not_moved():
    row = _check('action', 'Shop the Book Fair', '2026-10-06',
                 'Book Fair is open Oct 6 until Oct 9 in the library.')
    assert row['deadline'] == '2026-10-06'


def test_a_list_of_game_days_keeps_every_day():
    row = _check('event', 'Soccer game', '2026-10-10',
                 'Soccer games will be played Oct 3, 10, 17 and 24 at Memorial Field.')
    assert row['date'] == '2026-10-10'


def test_a_list_of_ordinal_game_days_keeps_every_day():
    row = _check('event', 'Soccer game', '2026-10-17',
                 'Soccer games will be played October 3rd, 10th, 17th and 24th at Memorial Field.')
    assert row['date'] == '2026-10-17'


def test_a_holiday_relative_day_is_not_moved():
    row = _check('event', 'Soccer practice resumes', '2026-11-28',
                 'Soccer practice ends Nov 21 and resumes the Saturday after Thanksgiving.')
    assert row['date'] == '2026-11-28'


def test_a_reply_header_is_not_a_date():
    body = ("Looking forward to it!\n\nOn Mon, Sep 21, 2026 at 3:00 PM Coach Smith <coach@example.com> wrote:\n"
            "> Coach Smith's clinic is on the calendar. See you there.")
    row = _check('event', "Coach Smith's clinic", '2026-10-17', body)
    assert row['date'] != '2026-09-21'


def test_a_fetched_original_never_moves_an_event_on_absence():
    date_proof._failed.clear()

    def fetch(mailbox, gid):
        return {'gmail_id': gid, 'date': REVIEW,
                'body': 'Picture Day retakes will be Nov 5.'}
    parsed, row = _one('event', 'Picture Day', '2026-10-08', 'gp')
    prove_letter_dates(parsed, [], mailbox_user_id='u1', fetch_source=fetch, act=True)
    assert row['date'] == '2026-10-08'


def test_this_thursday_keeps_its_date():
    row = _check('event', 'Picture Day', '2026-10-08',
                 'Picture Day is this Thursday; retakes will be Nov 5.')
    assert row['date'] == '2026-10-08'


def test_a_weekly_schedule_keeps_its_date():
    row = _check('event', 'Soccer practice', '2026-10-08',
                 'Soccer practice is Tuesdays and Thursdays starting Sep 8.')
    assert row['date'] == '2026-10-08'


def test_through_friday_is_a_range():
    row = _check('event', 'Spirit Week', '2026-10-07',
                 'Spirit Week runs Monday, Oct 5 through Friday, Oct 9.')
    assert row['date'] == '2026-10-07'


def test_a_corrected_event_keeps_its_clock_and_length():
    em = _em('g1b', "Noble Knights' Day is Thursday, Oct. 22.", date='Fri, 25 Sep 2026 15:00:00 -0400')
    parsed = {'events': [
        {'title': "Noble Knights' Day", 'date': '2026-10-03', 'time': '6:00 PM',
         'end_date': '2026-10-04', 'gmail_id': 'g1b'}], 'action_items': []}
    prove_letter_dates(parsed, [em], act=True)
    row = parsed['events'][0]
    assert row['date'] == '2026-10-22 18:00'
    assert row['end_date'] == '2026-10-23'


def test_never_moves_a_date_to_before_the_email_was_sent():
    row = _check('event', 'Fall concert', '2026-10-20',
                 'Fall concert rehearsal photos from Sep 15 are posted.')
    assert row['date'] != '2026-09-15'


# --------------------------------------- dates from texts, forwards, uploads

def test_texted_and_uploaded_rows_are_never_asked_of_gmail():
    date_proof._failed.clear()
    asked = []

    def fetch(mailbox, gid):
        asked.append(gid)
        return None
    parsed = {'events': [
        {'title': 'Field trip', 'date': '2026-10-09', 'gmail_id': 'sms-SM123'},
        {'title': 'Soccer schedule', 'date': '2026-10-10', 'gmail_id': 'upload-j1'}],
        'action_items': []}
    prove_letter_dates(parsed, [], mailbox_user_id='u1', fetch_source=fetch, act=True)
    assert asked == []
    assert parsed['events'][0]['date'] == '2026-10-09'


def test_a_save_forward_is_read_from_its_stored_text():
    def local(gid):
        assert gid == 'fwd-abc'
        return {'subject': 'Fwd: Fathers & Special Friends Day', 'sender': 'x',
                'body': FSF_FORM['body']}
    parsed, row = _one('action', 'Complete the Fathers & Special Friends Day Google Form',
                       '2026-10-07', 'fwd-abc')
    prove_letter_dates(parsed, [], act=True, local_source=local)
    assert row['deadline'] == '2026-09-30'


def test_stored_published_calendar_rows_are_the_authority():
    parsed = {'events': [
        {'title': "LS Noble Knights' Day", 'date': '2026-10-22',
         'gmail_id': 'g1', 'source_subject': 'published school calendar'}],
        'action_items': []}
    prove_letter_dates(parsed, [PACE_WEEKLY], act=True)
    assert parsed['events'][0]['date'] == '2026-10-22'
    assert '_date_proof' not in parsed['events'][0]



# ------------------- first live morning, 2026-09-30: moves that were wrong

def test_a_second_show_is_never_moved_onto_the_first():
    date_proof._failed.clear()

    def fetch(mailbox, gid):
        return {'gmail_id': gid, 'date': 'Mon, 21 Sep 2026 09:00:00 -0400',
                'body': ("The Rules of Comedy opens Thursday, October 8 at 7:00 PM.\n"
                         "A matinee follows on October 9 at 2 PM.")}
    parsed = {'events': [
        {'title': 'Pace Academy: The Rules of Comedy', 'date': '2026-10-08 19:00', 'gmail_id': 'gc'},
        {'title': 'Pace Academy: The Rules of Comedy', 'date': '2026-10-09 14:00', 'gmail_id': 'gc'}],
        'action_items': []}
    prove_letter_dates(parsed, [], mailbox_user_id='u1', fetch_source=fetch, act=True)
    assert parsed['events'][1]['date'] == '2026-10-09 14:00'


def test_a_registration_deadline_is_never_moved_onto_the_race_day():
    date_proof._failed.clear()

    def fetch(mailbox, gid):
        return {'gmail_id': gid, 'date': 'Mon, 21 Sep 2026 09:00:00 -0400',
                'body': ("The RSS Central Park Fun Run is Saturday, October 24.\n"
                         "Registration closes October 9.")}
    parsed = {'events': [
        {'title': 'RSS Central Park Fun Run', 'date': '2026-10-24', 'gmail_id': 'gr'}],
        'action_items': [
        {'task': 'Register for the RSS Central Park Fun Run', 'deadline': '2026-10-09', 'gmail_id': 'gr'}]}
    prove_letter_dates(parsed, [], mailbox_user_id='u1', fetch_source=fetch, act=True)
    assert parsed['action_items'][0]['deadline'] == '2026-10-09'


def test_a_follow_up_is_never_moved_onto_the_event_it_is_about():
    em = _em('gw', "Dave's Cast of Characters will run the Color War on Saturday, November 21.",
             date='Tue, 29 Sep 2026 09:00:00 -0400')
    parsed = {'events': [
        {'title': "Color War with Dave's Cast of Characters", 'date': '2026-11-21', 'gmail_id': 'gw'}],
        'action_items': [
        {'task': "Follow up with Dave's Cast of Characters about the Color War",
         'deadline': '2026-09-30', 'gmail_id': 'gw'}]}
    prove_letter_dates(parsed, [em], act=True)
    assert parsed['action_items'][0]['deadline'] != '2026-11-21'


# ------------------------------------- 2026-10-05: booking dates, past, far

SKI = 'Windham Mountain Kids: 3yr full-day ski lesson'
SKI_DAY = date(2026, 10, 2)


def _ski_email(body):
    return _em('gski', body, date='Fri, 02 Oct 2026 10:00:00 -0400',
               subject='Your booking')


def test_ski_lesson_booking_date_never_pulls_a_january_lesson_to_october():
    # Move shape: the only plain date on the row's own words is the day the
    # booking was confirmed. It must not become the lesson's day.
    em = _ski_email('Your 3yr full-day ski lesson booking was confirmed on October 2, 2026.')
    parsed, row = _one('event', SKI, '2027-01-17', 'gski')
    prove_letter_dates(parsed, [em], act=True, today=SKI_DAY)
    assert row['date'] == '2027-01-17'
    assert row['_date_proof'] == 'unknown'
    assert not row.get('_check_undated')


def test_ski_lesson_is_not_erased_when_the_booking_mail_never_names_it():
    # Erase shape: Jan 17 is written nowhere and the mail's only date is its
    # own send day. Booked months ahead, so the date stays.
    em = _ski_email('Thanks for your booking! Confirmation sent October 2, 2026. '
                    'See you on the mountain.')
    parsed, row = _one('event', SKI, '2027-01-17', 'gski')
    prove_letter_dates(parsed, [em], act=True, today=SKI_DAY)
    assert row['date'] == '2027-01-17'
    assert row['_date_proof'] == 'unknown'


def test_booking_sentence_with_another_date_still_never_erases():
    # Sister erase shape: the row's own words sit in a booking sentence that
    # states a different date.
    em = _ski_email('Receipt: your 3yr full-day ski lesson was paid on October 2, 2026.')
    parsed, row = _one('event', SKI, '2027-01-17', 'gski')
    prove_letter_dates(parsed, [em], act=True, today=SKI_DAY)
    assert row['date'] == '2027-01-17'


def test_a_booking_sentence_can_still_prove_the_date_it_states():
    em = _ski_email('Your 3yr full-day ski lesson booking is confirmed for January 17, 2027.')
    parsed, row = _one('event', SKI, '2027-01-17', 'gski')
    prove_letter_dates(parsed, [em], act=True, today=SKI_DAY)
    assert row['_date_proof'] == 'proven'
    assert row['date'] == '2027-01-17'


def test_a_booking_sentence_never_gives_a_todo_its_deadline():
    em = _em('gb', 'Your ski lesson order is confirmed. Please complete the ski lesson '
                   'waiver form by October 2, 2026 to keep your booking.',
             date='Fri, 25 Sep 2026 10:00:00 -0400')
    parsed, row = _one('action', 'Complete the ski lesson waiver form', '2026-10-20', 'gb')
    prove_letter_dates(parsed, [em], act=True, today=date(2026, 9, 28))
    assert row['deadline'] == '2026-10-20'


def test_a_move_onto_a_day_already_past_stays_put():
    em = _em('gp', 'The spring concert is on September 25 at 6pm.',
             date='Mon, 14 Sep 2026 09:00:00 -0400')
    parsed, row = _one('event', 'Spring concert', '2026-10-16', 'gp')
    # On the build day before the email's date it is a plain move...
    prove_letter_dates(parsed, [em], act=True, today=date(2026, 9, 20))
    assert row['date'] == '2026-09-25'
    # ...but once Sep 25 is behind us the row is left exactly as written.
    parsed, row = _one('event', 'Spring concert', '2026-10-16', 'gp')
    out = prove_letter_dates(parsed, [em], act=True, today=date(2026, 9, 28))
    assert row['date'] == '2026-10-16'
    assert out['correct'] == 0 and out['unknown'] == 1


def test_a_move_of_more_than_sixty_days_stays_put():
    em = _em('gl', 'The robotics showcase is on November 28.',
             date='Mon, 14 Sep 2026 09:00:00 -0400')
    parsed, row = _one('event', 'Robotics showcase', '2026-09-26', 'gl')
    prove_letter_dates(parsed, [em], act=True, today=date(2026, 9, 20))
    assert row['date'] == '2026-09-26'
    # The same move, 59 days instead of 63, is allowed.
    em2 = _em('gl2', 'The robotics showcase is on November 24.',
              date='Mon, 14 Sep 2026 09:00:00 -0400')
    parsed, row = _one('event', 'Robotics showcase', '2026-09-26', 'gl2')
    prove_letter_dates(parsed, [em2], act=True, today=date(2026, 9, 20))
    assert row['date'] == '2026-11-24'


def test_judge_takes_today_and_defaults_to_the_real_clock(monkeypatch):
    em = _em('gj', 'The robotics showcase is on November 28.',
             date='Mon, 14 Sep 2026 09:00:00 -0400')
    reading = date_proof._Reading(em)
    row = {'title': 'Robotics showcase', 'date': '2026-11-20', 'gmail_id': 'gj'}
    assert date_proof.judge(row, 'event', reading, today=date(2026, 9, 20))[0] == 'correct'
    assert date_proof.judge(row, 'event', reading, today=date(2026, 12, 1)) == \
        ('unknown', None, 'target day already past')
    monkeypatch.setattr(date_proof, '_today', lambda: date(2026, 12, 1))
    assert date_proof.judge(row, 'event', reading)[0] == 'unknown'


def test_ski_booking_sentence_that_names_the_row_never_moves_it():
    # The wording that really does match the row's own words: the only plain
    # date there is the day it was booked.
    em = _ski_email('Your 3yr full-day ski lesson with Windham Mountain Kids '
                    'is booked for October 2, 2026.')
    parsed, row = _one('event', SKI, '2027-01-17', 'gski')
    out = prove_letter_dates(parsed, [em], act=True, today=SKI_DAY)
    assert row['date'] == '2027-01-17'
    assert out['correct'] == 0 and out['undate'] == 0


def test_booking_words_alone_block_a_near_move_the_other_rails_would_allow():
    # 18 days, not past, not far: only "a booking sentence never moves a
    # date" stands between this row and the booking day.
    em = _em('gpot', 'Your pottery class with Maple Studio is booked for October 2, 2026.',
             date='Fri, 02 Oct 2026 10:00:00 -0400')
    parsed, row = _one('event', 'Maple Studio: pottery class', '2026-10-20', 'gpot')
    out = prove_letter_dates(parsed, [em], act=True, today=SKI_DAY)
    assert row['date'] == '2026-10-20'
    assert out['correct'] == 0
    # The same sentence without a booking word is a plain move.
    em2 = _em('gpot2', 'Your pottery class with Maple Studio is on October 2, 2026.',
              date='Fri, 25 Sep 2026 10:00:00 -0400')
    parsed, row = _one('event', 'Maple Studio: pottery class', '2026-10-20', 'gpot2')
    prove_letter_dates(parsed, [em2], act=True, today=date(2026, 9, 28))
    assert row['date'] == '2026-10-02'


def test_a_future_date_is_not_erased_when_the_email_only_names_its_send_day():
    # No booking word at all: the only date the mail writes is the day it
    # was sent, so it says nothing about a date weeks later.
    em = _em('gsend', 'Reminder sent October 2, 2026: see the attached flyer.',
             date='Fri, 02 Oct 2026 10:00:00 -0400')
    parsed, row = _one('event', 'Fall Festival', '2026-10-24', 'gsend')
    out = prove_letter_dates(parsed, [em], act=True, today=SKI_DAY)
    assert row['date'] == '2026-10-24'
    assert out['undate'] == 0
    # A different date in the mail is still evidence against it.
    em2 = _em('gsend2', 'Reminder: the Fall Festival is November 7, 2026.',
              date='Fri, 02 Oct 2026 10:00:00 -0400')
    parsed, row = _one('event', 'Fall Festival', '2026-10-24', 'gsend2')
    prove_letter_dates(parsed, [em2], act=True, today=SKI_DAY)
    assert row['date'] == '2026-11-07'
