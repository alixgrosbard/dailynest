"""One lasting record per family item (slice 3, shadow). Invented data only.

Every distinction in the plan's item-state row and every explicit-update
rule has its own test here.
"""

from item_state import (
    CANCELLED, DEADLINE, DONE, EVENT_DAY, NO_ACTION, OPEN, PLACE, START_TIME,
    Mention, ParentAction, build, identity_words)

U = 'family-1'
KIDS = ('Mira', 'Theo')


def ev(title, date, **kw):
    return Mention(kind='event', title=title, date=date, **kw)


def task(title, date='', **kw):
    return Mention(kind='task', title=title, date=date, **kw)


def only(state, kind=None):
    recs = [r for r in state.records.values() if kind is None or r.kind == kind]
    assert len(recs) == 1, [r.title for r in recs]
    return recs[0]


# --- item 1: the distinctions -------------------------------------------------

def test_event_and_its_signup_deadline_are_two_linked_records():
    s = build(U, [
        ev('Harvest Fair', '2026-11-07', message_id='m1', sent_at='2026-10-01T09:00'),
        task('Register for the Harvest Fair', '2026-10-30', message_id='m1',
             sent_at='2026-10-01T09:00'),
    ], kids=KIDS)
    event, signup = only(s, 'event'), only(s, 'task')
    assert event.item_id != signup.item_id
    assert signup.for_item_id == event.item_id
    assert signup.fact(DEADLINE) == '2026-10-30'
    assert event.fact(EVENT_DAY) == '2026-11-07'


def test_signup_and_payment_for_one_event_are_separate_tasks():
    s = build(U, [
        task('Register for the Harvest Fair', '2026-10-30', message_id='m1',
             sent_at='2026-10-01T09:00'),
        task('Pay the Harvest Fair fee', '2026-10-30', message_id='m1',
             sent_at='2026-10-01T09:00'),
    ], kids=KIDS)
    assert len(s.records) == 2
    assert {r.ask_type for r in s.records.values()} == {'signup', 'payment'}


def test_each_week_of_a_class_is_its_own_record():
    s = build(U, [
        ev('Mira: pottery class', '2026-10-06', kid='Mira', message_id='m1',
           sent_at='2026-10-01T09:00'),
        ev('Mira: pottery class', '2026-10-13', kid='Mira', message_id='m1',
           sent_at='2026-10-01T09:00'),
        ev('Mira: pottery class', '2026-10-20', kid='Mira', message_id='m2',
           sent_at='2026-10-08T09:00'),
    ], kids=KIDS)
    assert sorted(r.day() for r in s.records.values()) == [
        '2026-10-06', '2026-10-13', '2026-10-20']


def test_a_newer_email_with_another_day_and_no_change_words_is_another_occurrence():
    s = build(U, [
        ev('Robotics club', '2026-10-06', message_id='m1', sent_at='2026-10-01'),
        ev('Robotics club', '2026-10-13', message_id='m2', sent_at='2026-10-08'),
    ], kids=KIDS)
    assert len(s.records) == 2
    assert all(r.status == OPEN for r in s.records.values())


def test_pickup_and_dropoff_are_different_items():
    s = build(U, [
        ev('Carpool pickup at Oak School', '2026-10-09', time='15:00',
           message_id='m1', sent_at='2026-10-01'),
        ev('Carpool drop-off at Oak School', '2026-10-09', time='15:00',
           message_id='m2', sent_at='2026-10-02'),
    ], kids=KIDS)
    assert len(s.records) == 2
    assert {tuple(r.role_words) for r in s.records.values()} == {
        ('pickup',), ('dropoff',)}


def test_two_purchases_with_different_order_numbers_stay_two():
    s = build(U, [
        task('Order the class photo', text='Order #A1001', message_id='m1',
             sent_at='2026-10-01'),
        task('Order the class photo', text='Order #B2002', message_id='m2',
             sent_at='2026-10-02'),
    ], kids=KIDS)
    assert len(s.records) == 2


def test_two_purchases_with_different_amounts_stay_two():
    s = build(U, [
        task('Buy Harvest Fair tickets', text='$12 each', message_id='m1',
             sent_at='2026-10-01'),
        task('Buy Harvest Fair tickets', text='$40 family pack', message_id='m2',
             sent_at='2026-10-02'),
    ], kids=KIDS)
    assert len(s.records) == 2


def test_child_tickets_and_adult_ticket_stay_two():
    s = build(U, [
        task('Buy two child tickets for the puppet show', message_id='m1',
             sent_at='2026-10-01'),
        task('Buy one adult ticket for the puppet show', message_id='m2',
             sent_at='2026-10-02'),
    ], kids=KIDS)
    assert len(s.records) == 2


def test_a_repeat_announcement_supports_the_record_and_keeps_both_sources():
    s = build(U, [
        ev('Harvest Fair', '2026-11-07', message_id='m1', sent_at='2026-10-01'),
        ev('Reminder: Harvest Fair Nov 7', '2026-11-07', message_id='m2',
           sent_at='2026-10-20'),
    ], kids=KIDS)
    rec = only(s)
    assert rec.message_ids == ['m1', 'm2']
    assert rec.history[-1]['change'] == 'supported'


def test_different_activities_on_one_day_stay_two():
    s = build(U, [
        ev('Soccer practice', '2026-10-12', time='10:00', message_id='m1',
           sent_at='2026-10-01'),
        ev('Piano practice', '2026-10-12', message_id='m2',
           sent_at='2026-10-02'),
    ], kids=KIDS)
    assert len(s.records) == 2


def test_generic_noun_alone_is_never_an_identity():
    assert identity_words('Practice', KIDS) == frozenset()
    s = build(U, [
        ev('Practice', '2026-10-12', time='10:00', message_id='m1', sent_at='a'),
        ev('Practice', '2026-10-12', message_id='m2', sent_at='b'),
    ], kids=KIDS)
    assert len(s.records) == 2


def test_two_kids_with_the_same_task_are_two_records():
    s = build(U, [
        task('Return the field trip form', '2026-10-15', kid='Mira',
             message_id='m1', sent_at='2026-10-01'),
        task('Return the field trip form', '2026-10-15', kid='Theo',
             message_id='m1', sent_at='2026-10-01'),
    ], kids=KIDS)
    assert len(s.records) == 2


def test_boys_and_girls_teams_stay_two():
    s = build(U, [
        ev('Boys basketball game', '2026-10-12', message_id='m1', sent_at='a'),
        ev('Girls basketball game', '2026-10-12', message_id='m2', sent_at='b'),
    ], kids=KIDS)
    assert len(s.records) == 2


def test_stable_ics_uid_keeps_each_occurrence_and_matches_itself():
    s = build(U, [
        ev('Swim lesson', '2026-10-06', ics_uid='uid-9', message_id='m1',
           sent_at='2026-10-01'),
        ev('Swim lesson', '2026-10-13', ics_uid='uid-9', message_id='m1',
           sent_at='2026-10-01'),
        ev('Swim lesson (updated)', '2026-10-13', ics_uid='uid-9',
           message_id='m2', sent_at='2026-10-05'),
    ], kids=KIDS)
    assert len(s.records) == 2


def test_record_ids_are_stable_across_rebuilds():
    ms = [ev('Harvest Fair', '2026-11-07', message_id='m1', sent_at='a'),
          task('Register for the Harvest Fair', '2026-10-30', message_id='m1',
               sent_at='a')]
    a = sorted(build(U, ms, kids=KIDS).records)
    b = sorted(build(U, list(reversed(ms)), kids=KIDS).records)
    assert a == b


# --- item 2: explicit updates only ---------------------------------------------

def test_a_stated_move_changes_the_day_and_keeps_history():
    s = build(U, [
        ev('Book fair', '2026-10-14', message_id='m1', sent_at='2026-10-01'),
        ev('Book fair moved to Oct 21', '2026-10-21', message_id='m2',
           sent_at='2026-10-08'),
    ], kids=KIDS)
    rec = only(s)
    assert rec.fact(EVENT_DAY) == '2026-10-21'
    assert rec.facts[EVENT_DAY].message_id == 'm2'
    assert any(h['change'] == 'changed:event_day' and h['old'] == '2026-10-14'
               for h in rec.history)


def test_a_stated_time_change_updates_the_clock():
    s = build(U, [
        ev('Book fair', '2026-10-14', time='09:00', message_id='m1',
           sent_at='2026-10-01'),
        ev('Book fair', '2026-10-14', time='10:30',
           text='New time: the fair now starts at 10:30', message_id='m2',
           sent_at='2026-10-08'),
    ], kids=KIDS)
    assert only(s).fact(START_TIME) == '10:30'


def test_a_different_time_without_change_words_is_not_a_change():
    s = build(U, [
        ev('Book fair', '2026-10-14', time='09:00', message_id='m1',
           sent_at='2026-10-01'),
        ev('Book fair', '2026-10-14', time='13:00', message_id='m2',
           sent_at='2026-10-08'),
    ], kids=KIDS)
    # A different clock blocks the merge: two items, neither rewritten.
    assert sorted(r.fact(START_TIME) for r in s.records.values()) == [
        '09:00', '13:00']


def test_silence_and_a_missing_detail_never_clear_a_fact():
    s = build(U, [
        ev('Book fair', '2026-10-14', time='09:00', place='Oak School gym',
           message_id='m1', sent_at='2026-10-01'),
        ev('Book fair', '2026-10-14', message_id='m2', sent_at='2026-10-08'),
    ], kids=KIDS)
    rec = only(s)
    assert rec.fact(START_TIME) == '09:00'
    assert rec.fact(PLACE) == 'Oak School gym'


def test_a_newer_detail_fills_an_empty_fact():
    s = build(U, [
        ev('Book fair', '2026-10-14', message_id='m1', sent_at='2026-10-01'),
        ev('Book fair', '2026-10-14', time='09:00', message_id='m2',
           sent_at='2026-10-08'),
    ], kids=KIDS)
    assert only(s).fact(START_TIME) == '09:00'


def test_an_older_message_never_overrides_a_newer_fact():
    s = build(U, [
        ev('Book fair moved to Oct 21', '2026-10-21', message_id='m2',
           sent_at='2026-10-08'),
        ev('Book fair rescheduled', '2026-10-14', message_id='m1',
           sent_at='2026-10-01'),
    ], kids=KIDS)
    # m1 is older: processed first, then m2's stated move wins.
    rec = only(s)
    assert rec.fact(EVENT_DAY) == '2026-10-21'


def test_a_change_with_no_sent_time_is_refused():
    s = ItemStateHelper.two([
        ev('Book fair', '2026-10-14', time='09:00', message_id='m1',
           sent_at='2026-10-01'),
        ev('Book fair', '2026-10-14', time='10:30', text='new time 10:30',
           message_id='m2', sent_at=''),
    ])
    rec = only(s)
    assert rec.fact(START_TIME) == '09:00'
    assert any(h['change'] == 'refused:start_time' for h in rec.history)


class ItemStateHelper:
    @staticmethod
    def two(ms):
        from item_state import ItemState
        st = ItemState(U, kids=KIDS)
        for m in ms:          # keep the given order (no sort by sent time)
            st.add(m)
        return st


def test_a_cancellation_closes_only_that_occurrence():
    s = build(U, [
        ev('Mira: pottery class', '2026-10-06', kid='Mira', message_id='m1',
           sent_at='2026-10-01'),
        ev('Mira: pottery class', '2026-10-13', kid='Mira', message_id='m1',
           sent_at='2026-10-01'),
        ev('Pottery class cancelled', '2026-10-13', kid='Mira',
           message_id='m2', sent_at='2026-10-10'),
    ], kids=KIDS)
    by_day = {r.day(): r.status for r in s.records.values()}
    assert by_day == {'2026-10-06': OPEN, '2026-10-13': CANCELLED}


def test_a_cancellation_naming_no_day_with_two_weeks_open_changes_nothing():
    s = build(U, [
        ev('Pottery class', '2026-10-06', message_id='m1', sent_at='2026-10-01'),
        ev('Pottery class', '2026-10-13', message_id='m1', sent_at='2026-10-01'),
        ev('Pottery class cancelled', '', message_id='m2', sent_at='2026-10-03'),
    ], kids=KIDS)
    assert all(r.status == OPEN for r in s.records.values())
    assert s.unresolved and s.unresolved[0]['why'] == 'ambiguous_match'


def test_a_confirmation_closes_the_matching_task_only():
    s = build(U, [
        task('Register for the Harvest Fair', '2026-10-30', message_id='m1',
             sent_at='2026-10-01'),
        task('Pay the Harvest Fair fee', '2026-10-30', message_id='m1',
             sent_at='2026-10-01'),
        task('Harvest Fair', text='You are registered for the Oct 30 fair.',
             message_id='m2', sent_at='2026-10-05'),
    ], kids=KIDS)
    status = {r.ask_type: r.status for r in s.records.values()}
    assert status == {'signup': DONE, 'payment': OPEN}


def test_a_payment_receipt_closes_the_payment_not_the_signup():
    s = build(U, [
        task('Register for the Harvest Fair', '2026-10-30', message_id='m1',
             sent_at='2026-10-01'),
        task('Pay the Harvest Fair fee', '2026-10-30', text='$25',
             message_id='m1', sent_at='2026-10-01'),
        task('Harvest Fair fee',
             text='Payment received: $25 for Oct 30. Thank you.',
             message_id='m2', sent_at='2026-10-05'),
    ], kids=KIDS)
    status = {r.ask_type: r.status for r in s.records.values()}
    assert status == {'signup': OPEN, 'payment': DONE}


def test_a_confirmation_for_one_kid_never_closes_the_siblings_task():
    s = build(U, [
        task('Register for winter swim', kid='Mira', message_id='m1',
             sent_at='2026-10-01'),
        task('Register for winter swim', kid='Theo', message_id='m1',
             sent_at='2026-10-01'),
        task('Winter swim', kid='Theo', text="Theo's spot is confirmed. You're registered.",
             message_id='m2', sent_at='2026-10-05'),
    ], kids=KIDS)
    status = {r.kid: r.status for r in s.records.values()}
    assert status == {'Mira': OPEN, 'Theo': DONE}


def test_a_confirmation_naming_no_kid_with_two_siblings_closes_nothing():
    s = build(U, [
        task('Register for winter swim', kid='Mira', message_id='m1',
             sent_at='2026-10-01'),
        task('Register for winter swim', kid='Theo', message_id='m1',
             sent_at='2026-10-01'),
        task('Winter swim', text='Your registration is complete.',
             message_id='m2', sent_at='2026-10-05'),
    ], kids=KIDS)
    assert all(r.status == OPEN for r in s.records.values())
    assert any(u['why'] == 'receipt_matches_nothing' for u in s.unresolved)


def test_a_confirmation_for_another_booking_closes_nothing():
    s = build(U, [
        task('Book a parent-teacher conference', text='Booking #C333',
             message_id='m1', sent_at='2026-10-01'),
        task('Parent-teacher conference',
             text='Your booking is confirmed. Booking #D444.', message_id='m2',
             sent_at='2026-10-05'),
    ], kids=KIDS)
    book = [r for r in s.records.values() if r.title.startswith('Book')][0]
    assert book.status == OPEN


def test_a_waitlist_or_pending_note_is_not_a_confirmation():
    s = build(U, [
        task('Register for winter swim', message_id='m1', sent_at='2026-10-01'),
        task('Winter swim', text='Your registration is pending; you are '
             'on the waitlist. Confirmed spots go out Friday.',
             message_id='m2', sent_at='2026-10-05'),
    ], kids=KIDS)
    assert only(s, 'task').status == OPEN


def test_a_confirmation_older_than_the_ask_closes_nothing():
    st = ItemStateHelper.two([
        task('Register for winter swim', message_id='m2', sent_at='2026-10-05'),
        task('Winter swim', text='You are registered. Confirmed.',
             message_id='m1', sent_at='2026-10-01'),
    ])
    assert only(st, 'task').status == OPEN


def test_no_action_needed_closes_the_task_as_no_action():
    s = build(U, [
        task('Send in a snack for the class party', message_id='m1',
             sent_at='2026-10-01'),
        task('Class party snack', text='No action needed for the class '
             'party snack.', message_id='m2', sent_at='2026-10-05'),
    ], kids=KIDS)
    assert only(s, 'task').status == NO_ACTION


def test_a_reminder_after_a_confirmation_never_reopens_the_task():
    s = build(U, [
        task('Register for winter swim', message_id='m1', sent_at='2026-10-01'),
        task('Winter swim', text='You are registered. Confirmed.',
             message_id='m2', sent_at='2026-10-05'),
        task('Register for winter swim', message_id='m3', sent_at='2026-10-09'),
    ], kids=KIDS)
    assert only(s, 'task').status == DONE


# --- parent actions win --------------------------------------------------------

def test_parent_done_wins_and_is_never_reopened_by_mail():
    ms = [task('Return the library book', message_id='m1', sent_at='2026-10-01',
               legacy_id='action:a1'),
          task('Return the library book', message_id='m2', sent_at='2026-10-09')]
    s = build(U, ms, [ParentAction('done', at='2026-10-03', legacy_id='action:a1')],
              kids=KIDS)
    rec = only(s)
    assert s.why_closed(rec, '2026-10-10') == 'parent_done'


def test_parent_hide_wins_over_a_later_status_and_undo_reopens():
    ms = [ev('Fun run', '2026-10-25', message_id='m1', sent_at='2026-10-01',
             legacy_id='event:e1')]
    s = build(U, ms, [ParentAction('hide', at='2026-10-02', legacy_id='event:e1')],
              kids=KIDS)
    rec = only(s)
    assert s.why_closed(rec, '2026-10-10') == 'parent_hid'
    s.parent(ParentAction('undo', at='2026-10-04', legacy_id='event:e1'))
    assert s.why_closed(rec, '2026-10-10') == ''


def test_a_parent_corrected_date_beats_a_newer_stated_move():
    ms = [ev('Book fair', '2026-10-14', message_id='m1', sent_at='2026-10-01',
             legacy_id='event:e1'),
          ev('Book fair moved to Oct 21', '2026-10-21', message_id='m2',
             sent_at='2026-10-08')]
    from item_state import ItemState
    st = ItemState(U, kids=KIDS)
    st.add(ms[0])
    st.parent(ParentAction('correct', at='2026-10-02', legacy_id='event:e1',
                           role=EVENT_DAY, value='2026-10-15'))
    st.add(ms[1])
    rec = only(st)
    assert rec.fact(EVENT_DAY) == '2026-10-15'
    assert any(h['change'] == 'conflict_with_parent' for h in rec.history)


def test_a_parent_kid_correction_is_kept():
    st = build(U, [task('Return the field trip form', message_id='m1',
                        sent_at='a', legacy_id='action:a1', kid='Theo')],
               [ParentAction('correct', at='b', legacy_id='action:a1',
                             role='kid', value='Mira')], kids=KIDS)
    assert only(st).kid == 'Mira'


def test_a_cancellation_after_parent_done_keeps_done():
    ms = [ev('Fun run', '2026-10-25', message_id='m1', sent_at='2026-10-01',
             legacy_id='event:e1')]
    from item_state import ItemState
    st = ItemState(U, kids=KIDS)
    st.add(ms[0])
    st.parent(ParentAction('done', at='2026-10-02', legacy_id='event:e1'))
    st.add(ev('Fun run cancelled', '2026-10-25', message_id='m2',
              sent_at='2026-10-05'))
    rec = only(st)
    assert rec.status == OPEN and rec.parent_done_at
    assert any(h['change'] == 'status_refused' for h in rec.history)


# --- reading -------------------------------------------------------------------

def test_expired_items_leave_the_active_set_with_their_history():
    s = build(U, [
        ev('Harvest Fair', '2026-11-07', message_id='m1', sent_at='2026-10-01'),
        task('Register for the Harvest Fair', '2026-10-30', message_id='m1',
             sent_at='2026-10-01'),
        task('Pay the Harvest Fair fee', '2026-10-30', message_id='m1',
             sent_at='2026-10-01'),
    ], kids=KIDS)
    assert len(s.active('2026-11-01')) == 3
    # After the fair: the fair and its sign-up are over; the unpaid fee is
    # overdue, not gone (a due date alone never ends an obligation).
    left = s.active('2026-11-08')
    assert [r.ask_type for r in left] == ['payment']
    assert all(r.history for r in s.records.values())


def test_an_unpaid_invoice_is_not_expired_after_its_deadline():
    s = build(U, [task('Pay the robotics invoice', '2026-10-10',
                       message_id='m1', sent_at='2026-10-01')], kids=KIDS)
    assert s.why_closed(only(s), '2026-11-30') == ''


def test_snapshot_is_plain_data():
    import json
    s = build(U, [ev('Harvest Fair', '2026-11-07', message_id='m1', sent_at='a')])
    json.dumps(s.snapshot())
