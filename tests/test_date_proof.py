"""Every date in a letter must be written in the email it came from.

The two positive cases are the Business Report findings for 2026-09-28
(Pace Academy, read off delivered Resend HTML of 2026-09-28/29). The
source emails themselves were not readable from the build sandbox, so the
bodies below are reconstructions in the school's own shape: the facts
(Noble Knights' Day Thu Oct 22; the Fathers & Special Friends Day form due
Sep 30, the day itself Oct 7) are the reviewer's, the sentences are ours.
Every negative case is a real date the check must never touch.
"""
import date_proof
from date_proof import prove_letter_dates, store_corrections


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
    assert parsed['events'][0]['date'] == '2026-10-22'
    assert parsed['action_items'][0]['deadline'] == '2026-10-22'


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
                       '2026-10-07', 'g2', _state_item_id='old-1')
    prove_letter_dates(parsed, [FSF_FORM], act=True)
    row['_action_id'] = 'new-2'
    db = DB()
    store_corrections(db, 'u1', parsed)
    assert sorted(db.calls) == [('u1', 'action', 'new-2', '2026-09-30'),
                                ('u1', 'action', 'old-1', '2026-09-30')]
