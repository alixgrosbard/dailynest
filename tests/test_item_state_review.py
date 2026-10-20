"""Adversarial review cases (2026-10-20): each was a real break before the fix. Invented data."""

from item_state import (CANCELLED, DONE, NO_ACTION, OPEN, DEADLINE, EVENT_DAY,
    START_TIME, Mention, ParentAction, build, reference_of)
U='fam'; KIDS=('Mira','Theo')
def ev(t,d,**k): return Mention(kind='event',title=t,date=d,**k)
def task(t,d='',**k): return Mention(kind='task',title=t,date=d,**k)

def test_p1_concert_and_rehearsal_merge():
    s=build(U,[ev('Spring concert','2026-11-05',message_id='a',sent_at='2026-10-01T09:00'),
               ev('Spring concert dress rehearsal','2026-11-05',time='15:00',message_id='b',sent_at='2026-10-02T09:00')],kids=KIDS)
    assert len(s.records)==2

def test_p1b_game_vs_practice_merge():
    s=build(U,[ev('Soccer practice','2026-11-05',message_id='a',sent_at='2026-10-01T09:00'),
               ev('Soccer game','2026-11-05',message_id='b',sent_at='2026-10-02T09:00')],kids=KIDS)
    assert len(s.records)==2

def test_p2_cancellation_policy_cancels():
    s=build(U,[ev('Fall camp','2026-11-05',text='Cancellation policy: full refund until Oct 30',message_id='a',sent_at='2026-10-01T09:00')],kids=KIDS)
    assert list(s.records.values())[0].status==OPEN

def test_p3_no_action_event_dropped():
    s=build(U,[ev('Picture day','2026-11-05',text='No action needed, photos taken in class',message_id='a',sent_at='2026-10-01T09:00')],kids=KIDS)
    assert len(s.records)==1

def test_p4_new_task_with_receipt_word_dropped():
    s=build(U,[task('Bring your receipt to the book fair refund table','2026-11-05',message_id='a',sent_at='2026-10-01T09:00')],kids=KIDS)
    assert len(s.records)==1

def test_p5_paid_program_signup_closes_payment():
    s=build(U,[task('Pay lunch program fee','2026-10-20',message_id='a',sent_at='2026-10-01T09:00'),
               task('Sign up for the paid lunch program','2026-10-25',message_id='b',sent_at='2026-10-02T09:00')],kids=KIDS)
    pay=[r for r in s.records.values() if r.ask_type=='payment'][0]
    assert pay.status==OPEN and len(s.records)==2

def test_p6_confirmation_kid_in_text_closes_sibling():
    s=build(U,[task('Register for fall soccer',kid='Mira',message_id='a',sent_at='2026-10-01T09:00'),
               task('Thanks for registering Theo for fall soccer',message_id='b',sent_at='2026-10-02T09:00')],kids=KIDS)
    r=[r for r in s.records.values()][0]
    assert r.status==OPEN

def test_p7_time_change_other_week_absorbs():
    s=build(U,[ev('Mira: pottery class','2026-10-06',kid='Mira',time='16:00',message_id='a',sent_at='2026-10-01T09:00'),
               ev('Mira: pottery class','2026-10-13',kid='Mira',time='17:00',text='New time this week',message_id='b',sent_at='2026-10-08T09:00')],kids=KIDS)
    assert len(s.records)==2

def test_p8_instead_of_moves_other_week():
    s=build(U,[ev('Mira: gym class','2026-10-06',kid='Mira',message_id='a',sent_at='2026-10-01T09:00'),
               ev('Mira: gym class','2026-10-13',kid='Mira',text='Wear sneakers instead of boots',message_id='b',sent_at='2026-10-08T09:00')],kids=KIDS)
    assert len(s.records)==2

def test_p9_reference_ber():
    assert reference_of('Your order number is 12345') == '12345'
    assert reference_of('Bring your order number for pickup') == ''

def test_p10_subject_change_words_leak(): # subject of newsletter
    s=build(U,[ev('Book fair','2026-10-20',message_id='a',sent_at='2026-10-01T09:00'),
               ev('Book fair','2026-10-27',text='Weekly news: picture day rescheduled',message_id='b',sent_at='2026-10-08T09:00')],kids=KIDS)
    assert len(s.records)==2

def test_p11_is_off_false_positive():
    s=build(U,[ev('Science fair','2026-11-05',text='The season is off to a great start',message_id='a',sent_at='2026-10-01T09:00')],kids=KIDS)
    assert list(s.records.values())[0].status==OPEN

def test_p12_please_complete_after_registration():
    s=build(U,[task('Complete soccer medical form','2026-10-20',message_id='b',sent_at='2026-10-02T09:00',
                    text="You're registered! Next step: complete the medical form")],kids=KIDS)
    assert len(s.records)==1 and list(s.records.values())[0].status==OPEN


def test_change_words_in_the_newsletter_subject_never_move_an_item():
    s=build(U,[ev('Book fair','2026-10-20',message_id='a',sent_at='2026-10-01T09:00'),
               ev('Book fair','2026-10-27',context='Weekly news: picture day rescheduled to Oct 27',message_id='b',sent_at='2026-10-08T09:00')],kids=KIDS)
    assert len(s.records)==2


# --- second review round (2026-10-20) ---
def test_a_signup_confirmed_swallowed():
    s=build(U,[task('Sign up for chess club',sent_at='2026-10-01T09:00',message_id='a'),
               task('Your sign-up is confirmed for chess club',sent_at='2026-10-02T09:00',message_id='b')],kids=KIDS)
    assert [r.status for r in s.records.values()]==[DONE]
def test_a2_rsvp_received():
    s=build(U,[task("RSVP to Lila's birthday party",sent_at='2026-10-01T09:00',message_id='a'),
               task("RSVP received for Lila's birthday party",sent_at='2026-10-02T09:00',message_id='b')],kids=KIDS)
    assert [r.status for r in s.records.values()]==[DONE]
def test_a3_order_confirmed():
    s=build(U,[task("Order the yearbook",sent_at='2026-10-01T09:00',message_id='a'),
               task("Order confirmed: yearbook",sent_at='2026-10-02T09:00',message_id='b')],kids=KIDS)
    assert [r.status for r in s.records.values()]==[DONE]
def test_b_move_long_gap():
    s=build(U,[ev('Mira: soccer game','2026-10-24',kid='Mira',sent_at='2026-10-01T09:00',message_id='a'),
               ev('Mira: soccer game','2026-10-31',kid='Mira',text='Game postponed because of the rain forecast, now Oct 31',sent_at='2026-10-20T09:00',message_id='b')],kids=KIDS)
    assert len(s.records)==1
def test_b2_rain_date():
    s=build(U,[ev('Fall festival','2026-10-24',sent_at='2026-10-01T09:00',message_id='a'),
               ev('Fall festival','2026-10-25',text='Rescheduled: the rain date is Sunday Oct 25',sent_at='2026-10-20T09:00',message_id='b')],kids=KIDS)
    assert len(s.records)==1
def test_d_move_with_cancel_explanation():
    s=build(U,[ev('Mira: soccer game','2026-10-24',kid='Mira',sent_at='2026-10-01T09:00',message_id='a'),
               ev('Mira: soccer game','2026-10-31',kid='Mira',text="Saturday's game was cancelled due to rain and has been rescheduled to Oct 31",sent_at='2026-10-20T09:00',message_id='b')],kids=KIDS)
    r=list(s.records.values()); assert len(r)==1 and r[0].status==OPEN and r[0].day()=='2026-10-31'
def test_d2_makeup_created_cancelled():
    s=build(U,[ev('Make-up soccer game','2026-10-31',text='Make-up for the game cancelled on Oct 3',sent_at='2026-10-20T09:00',message_id='b')],kids=KIDS)
    assert list(s.records.values())[0].status==OPEN
def test_e_plain_repeat_split():
    s=build(U,[ev('Mira: soccer practice','2026-10-24',kid='Mira',time='16:00',sent_at='2026-10-01T09:00',message_id='a'),
               ev('Mira: soccer','2026-10-24',kid='Mira',time='16:00',sent_at='2026-10-02T09:00',message_id='b')],kids=KIDS)
    assert len(s.records)==1
def test_e2_untimed_repeat_with_place_word():
    s=build(U,[ev('Spring concert','2026-11-05',time='19:00',sent_at='2026-10-01T09:00',message_id='a'),
               ev('Spring concert at Lincoln Hall','2026-11-05',sent_at='2026-10-02T09:00',message_id='b')],kids=KIDS)
    assert len(s.records)==1
def test_f_kid_named_will():
    s=build(U,[task('Register for fall soccer',kid='Mira',sent_at='2026-10-01T09:00',message_id='a'),
               task("Thanks for registering Mira for fall soccer",text='You will get a schedule soon',sent_at='2026-10-02T09:00',message_id='b')],kids=('Mira','Will'))
    assert [r.status for r in s.records.values()]==[DONE]


# --- third review round: Astra on PR 687 (2026-10-20) ---

KIDS3 = ('Jack', 'Mira')


def test_two_childrens_birthday_parties_on_one_day_stay_two():
    s = build(U, [ev("Jack's birthday party", '2026-11-07', message_id='a',
                     sent_at='2026-10-01T09:00'),
                  ev("Mia's birthday party", '2026-11-07', message_id='b',
                     sent_at='2026-10-02T09:00')], kids=KIDS3)
    assert len(s.records) == 2


def test_coach_names_split_two_meetings():
    s = build(U, [ev('Coach Diaz pickup at the field', '2026-11-07',
                     message_id='a', sent_at='2026-10-01T09:00'),
                  ev('Coach Lee pickup at the field', '2026-11-07',
                     message_id='b', sent_at='2026-10-02T09:00')], kids=KIDS3)
    assert len(s.records) == 2


def test_the_same_party_mentioned_twice_is_still_one():
    s = build(U, [ev("Mia's birthday party", '2026-11-07', message_id='a',
                     sent_at='2026-10-01T09:00'),
                  ev("Reminder: Mia's birthday party", '2026-11-07',
                     message_id='b', sent_at='2026-10-02T09:00')], kids=KIDS3)
    assert len(s.records) == 1


def test_a_one_word_confirmation_never_closes_a_specific_tryout_signup():
    s = build(U, [task('Register Jack for Tsunami soccer tryouts',
                       '2026-10-20', kid='Jack', message_id='a',
                       sent_at='2026-10-01T09:00'),
                  task('Soccer', text="You're registered for soccer.",
                       message_id='b', sent_at='2026-10-05T09:00')],
              kids=KIDS3)
    (rec,) = [r for r in s.records.values() if r.kind == 'task'
              and r.message_ids[:1] == ['a']]
    assert rec.status == OPEN


def test_a_full_confirmation_still_closes_it():
    s = build(U, [task('Register Jack for Tsunami soccer tryouts',
                       '2026-10-20', kid='Jack', message_id='a',
                       sent_at='2026-10-01T09:00'),
                  task('Tsunami soccer tryouts',
                       text="Jack, you're registered for Tsunami soccer "
                            "tryouts.", message_id='b',
                       sent_at='2026-10-05T09:00')], kids=KIDS3)
    (rec,) = [r for r in s.records.values() if r.kind == 'task'
              and r.message_ids[:1] == ['a']]
    assert rec.status == DONE


def test_a_machine_kid_tag_on_the_confirmation_is_not_evidence():
    s = build(U, [task('Register for winter swim', kid='Jack', message_id='a',
                       sent_at='2026-10-01T09:00'),
                  task('Register for winter swim', kid='Mira',
                       message_id='a', sent_at='2026-10-01T09:00'),
                  task('Winter swim', kid='Mira',
                       text='Registration complete.', message_id='b',
                       sent_at='2026-10-05T09:00')], kids=KIDS3)
    assert all(r.status == OPEN for r in s.records.values())


def test_a_parent_set_kid_on_the_confirmation_counts():
    s = build(U, [task('Register for winter swim', kid='Jack', message_id='a',
                       sent_at='2026-10-01T09:00'),
                  task('Register for winter swim', kid='Mira',
                       message_id='a', sent_at='2026-10-01T09:00'),
                  task('Winter swim', kid='Mira', kid_source='parent',
                       text='Your registration is complete.', message_id='b',
                       sent_at='2026-10-05T09:00')], kids=KIDS3)
    assert {r.kid: r.status for r in s.records.values()} == {
        'Jack': OPEN, 'Mira': DONE}


# --- fourth review round: Astra's request-changes on PR 687 (2026-10-20) ---

from item_state import ItemState  # noqa: E402,I001


def test_negative_evidence_never_closes_a_task():
    s = build(U, [task("Pay Mira's soccer fee", '2026-10-20', kid='Mira',
                       message_id='a', sent_at='2026-10-01T09:00'),
                  task("Mira's soccer fee",
                       text="No payment received for Mira's soccer fee yet.",
                       message_id='b', sent_at='2026-10-05T09:00')],
              kids=KIDS)
    assert all(r.status == OPEN for r in s.records.values() if r.kind == 'task')


def test_a_receipt_for_another_week_never_closes_this_weeks_signup():
    s = build(U, [task('Sign up for the Oct 27 pottery class', '2026-10-25',
                       message_id='a', sent_at='2026-10-01T09:00'),
                  task('Pottery class',
                       text="You're registered for the Oct 20 pottery class.",
                       message_id='b', sent_at='2026-10-05T09:00')],
              kids=KIDS)
    signup = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert signup.status == OPEN


def test_a_twelve_dollar_receipt_never_closes_the_family_pack():
    s = build(U, [task('Buy the Harvest Fair family pack', text='$40',
                       message_id='a', sent_at='2026-10-01T09:00'),
                  task('Harvest Fair family pack',
                       text='Thank you for your order of $12.',
                       message_id='b', sent_at='2026-10-05T09:00')],
              kids=KIDS)
    (rec,) = [r for r in s.records.values() if r.kind == 'task'
              and r.message_ids[:1] == ['a']]
    assert rec.status == OPEN


def test_mias_rsvp_receipt_never_closes_jacks_rsvp():
    # Jack is a registered kid, so his name is not an identity word: only
    # the people check tells the two parties apart.
    s = build(U, [task("RSVP to Jack's birthday party", message_id='a',
                       sent_at='2026-10-01T09:00')],
              kids=KIDS3)
    s.add(task('Birthday party',
               text="Thanks for your RSVP to Mia's birthday party.",
               message_id='b', sent_at='2026-10-05T09:00'))
    (rec,) = [r for r in s.records.values() if r.kind == 'task'
              and r.message_ids[:1] == ['a']]
    assert rec.status == OPEN


def test_wills_and_mias_parties_stay_two():
    s = build(U, [ev("Will's birthday party", '2026-11-07', message_id='a',
                     sent_at='2026-10-01T09:00'),
                  ev("Mia's birthday party", '2026-11-07', message_id='b',
                     sent_at='2026-10-02T09:00')], kids=KIDS)
    assert len(s.records) == 2


def test_a_long_title_never_stands_in_for_a_stable_id():
    # Exactly ten identity words: the old code read an overlap of 10 as
    # the stable-id score and skipped the day check.
    words = ('Annual fall harvest picnic potluck games music crafts '
             'pumpkins hayride')
    s = build(U, [ev(words, '2026-10-06', message_id='a',
                     sent_at='2026-10-01T09:00'),
                  ev(words, '2026-10-13', message_id='b',
                     sent_at='2026-10-08T09:00')], kids=KIDS)
    assert len(s.records) == 2


def test_undo_puts_a_corrected_date_back():
    st = ItemState(U, kids=KIDS)
    st.add(ev('Book fair', '2026-10-14', message_id='a',
              sent_at='2026-10-01T09:00', legacy_id='event:e1'))
    st.parent(ParentAction('correct', at='2026-10-02T09:00',
                           legacy_id='event:e1', role=EVENT_DAY,
                           value='2026-10-15'))
    st.parent(ParentAction('undo', at='2026-10-03T09:00',
                           legacy_id='event:e1'))
    (rec,) = st.records.values()
    assert rec.day() == '2026-10-14'
    assert EVENT_DAY not in rec.parent_corrected


def test_a_newer_school_move_against_a_parent_fix_is_a_visible_conflict():
    s = build(U, [ev('Book fair', '2026-10-14', message_id='a',
                     sent_at='2026-10-01T09:00', legacy_id='event:e1'),
                  ev('Book fair moved to Oct 21', '2026-10-21',
                     message_id='b', sent_at='2026-10-08T09:00')],
              [ParentAction('correct', at='2026-10-02T09:00',
                            legacy_id='event:e1', role=EVENT_DAY,
                            value='2026-10-15')], kids=KIDS)
    (rec,) = s.records.values()
    assert rec.day() == '2026-10-15'
    (c,) = rec.conflicts
    assert (c['parent_value'], c['source_value'], c['source_message_id']) == (
        '2026-10-15', '2026-10-21', 'b')


def test_a_parent_fix_made_after_the_school_move_is_not_a_conflict():
    s = build(U, [ev('Book fair', '2026-10-14', message_id='a',
                     sent_at='2026-10-01T09:00', legacy_id='event:e1'),
                  ev('Book fair moved to Oct 21', '2026-10-21',
                     message_id='b', sent_at='2026-10-08T09:00')],
              [ParentAction('correct', at='2026-10-09T09:00',
                            legacy_id='event:e1', role=EVENT_DAY,
                            value='2026-10-22')], kids=KIDS)
    (rec,) = s.records.values()
    assert rec.day() == '2026-10-22' and rec.conflicts == []


def test_times_compare_as_times_not_strings():
    from item_state import _newer
    assert _newer('2026-10-02T09:00:00Z', '2026-10-02 08:30:00')
    assert not _newer('2026-10-02T09:00:00+02:00', '2026-10-02 08:30:00')
    assert not _newer('', '2026-10-02')


# --- fifth review round: coordinator re-review of 204f2da (2026-10-20) ---

import pytest  # noqa: E402,I001


@pytest.mark.parametrize('text', [
    'Thanks for your order! Your balance is still due.',
    "Thank you for your payment. Mira's soccer fee is still outstanding.",
    'Payment received: $0 of $40.',
    'Your card was declined. Payment received? No.',
    'Payment processed and refunded in full.',
])
def test_a_receipt_that_says_unsettled_never_closes(text):
    s = build(U, [task("Pay Mira's soccer fee", kid='Mira', message_id='a',
                       sent_at='2026-10-01T09:00')], kids=KIDS)
    s.add(task("Mira's soccer fee", text=text, message_id='b',
               sent_at='2026-10-05T09:00'))
    (rec,) = [r for r in s.records.values() if r.kind == 'task'
              and r.message_ids[:1] == ['a']]
    assert rec.status == OPEN


def test_a_receipt_for_another_purchase_never_closes_the_fee():
    s = build(U, [task("Pay Mira's soccer fee", kid='Mira', message_id='a',
                       sent_at='2026-10-01T09:00')], kids=KIDS)
    s.add(task("Mira's soccer uniform",
               text="Payment successful for Mira's soccer uniform.",
               message_id='b', sent_at='2026-10-05T09:00'))
    (rec,) = [r for r in s.records.values() if r.kind == 'task'
              and r.message_ids[:1] == ['a']]
    assert rec.status == OPEN


def test_a_day_stated_in_the_receipt_words_must_be_the_tasks_day():
    s = build(U, [task('Sign up for the pottery class', '2026-10-27',
                       message_id='a', sent_at='2026-10-01T09:00'),
                  task('Pottery class',
                       text="You're registered for the Oct 20 pottery class.",
                       message_id='b', sent_at='2026-10-05T09:00')],
              kids=KIDS)
    (rec,) = [r for r in s.records.values() if r.kind == 'task'
              and r.message_ids[:1] == ['a']]
    assert rec.status == OPEN


def test_no_day_proof_no_close():
    # The sign-up belongs to the Oct 27 class (its linked event); a receipt
    # that names no day is not proof of that occurrence.
    s = build(U, [ev('Pottery class', '2026-10-27', message_id='e',
                     sent_at='2026-10-01T09:00'),
                  task('Sign up for the pottery class', '2026-10-25',
                       message_id='a', sent_at='2026-10-01T09:00'),
                  task('Pottery class',
                       text="You're registered for the pottery class.",
                       message_id='b', sent_at='2026-10-05T09:00')],
              kids=KIDS)
    (rec,) = [r for r in s.records.values() if r.message_ids[:1] == ['a']]
    assert rec.status == OPEN


def test_a_shared_thread_is_day_proof():
    s = build(U, [task('Sign up for the pottery class', '2026-10-27',
                       message_id='a', thread_id='t1',
                       sent_at='2026-10-01T09:00'),
                  task('Pottery class',
                       text="You're registered for the pottery class.",
                       message_id='b', thread_id='t1',
                       sent_at='2026-10-05T09:00')],
              kids=KIDS)
    (rec,) = [r for r in s.records.values() if r.kind == 'task'
              and r.message_ids[:1] == ['a']]
    assert rec.status == DONE


def test_two_calendar_uids_never_merge_by_words():
    s = build(U, [ev('Swim lesson', '2026-10-13', ics_uid='uid-a',
                     message_id='a', sent_at='2026-10-01T09:00'),
                  ev('Swim lesson', '2026-10-13', ics_uid='uid-b',
                     message_id='b', sent_at='2026-10-02T09:00')], kids=KIDS)
    assert len(s.records) == 2


@pytest.mark.parametrize('a, b', [
    ('Party for Will', 'Party for Mia'),
    ("Will's birthday party", 'Birthday party for Mia'),
    ('Birthday party (Will)', 'Birthday party (Mia)'),
    ("will's party", "mia's party"),
])
def test_different_peoples_parties_stay_two(a, b):
    s = build(U, [ev(a, '2026-11-07', message_id='a',
                     sent_at='2026-10-01T09:00'),
                  ev(b, '2026-11-07', message_id='b',
                     sent_at='2026-10-02T09:00')], kids=KIDS)
    assert len(s.records) == 2


def test_undo_after_a_newer_school_move_gives_the_schools_day():
    s = build(U, [ev('Book fair', '2026-10-14', message_id='a',
                     sent_at='2026-10-01T09:00', legacy_id='event:e1'),
                  ev('Book fair moved to Oct 21', '2026-10-21',
                     message_id='b', sent_at='2026-10-08T09:00')],
              [ParentAction('correct', at='2026-10-02T09:00',
                            legacy_id='event:e1', role=EVENT_DAY,
                            value='2026-10-15'),
               ParentAction('undo', at='2026-10-09T09:00',
                            legacy_id='event:e1')], kids=KIDS)
    (rec,) = s.records.values()
    assert rec.day() == '2026-10-21'
    assert rec.facts[EVENT_DAY].message_id == 'b'


def test_rsvp_and_pay_stays_a_payment_until_paid():
    s = build(U, [ev('Class party', '2026-10-30', message_id='a',
                     sent_at='2026-10-01T09:00'),
                  task('RSVP and pay $20 for the class party', '2026-10-25',
                       message_id='a', sent_at='2026-10-01T09:00')],
              kids=KIDS)
    t = [r for r in s.records.values() if r.kind == 'task'][0]
    assert t.ask_type == 'payment'
    assert s.why_closed(t, '2026-11-15') == ''


def test_store_note_names_machine_edits():
    import item_state_shadow
    assert 'MACHINE edits' in item_state_shadow.STORE_NOTE


# --- sixth review round: independent review of 74e585a (2026-10-20) ---

@pytest.mark.parametrize('text', [
    'Forms due Oct 25. No action needed if you already submitted it.',
    'No action needed for 5th grade.',
    'No action needed for most families: the PTA covered it.',
])
def test_conditional_no_action_never_closes(text):
    s = build(U, [task('Submit picture day form', '2026-10-25',
                       message_id='a', sent_at='2026-10-01T09:00')],
              kids=KIDS)
    s.add(task('Picture day form', text=text, message_id='b',
               sent_at='2026-10-05T09:00'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN


def test_already_covered_wording_never_closes_a_fee():
    s = build(U, [task('Pay field trip fee $20', message_id='a',
                       sent_at='2026-10-01T09:00')], kids=KIDS)
    s.add(task('Field trip fee $20',
               text='Already covered by the PTA for most families.',
               message_id='b', sent_at='2026-10-05T09:00'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN


def test_a_different_stated_day_refuses_even_in_the_same_thread():
    s = build(U, [task('Sign up for snack day', '2026-10-20', thread_id='T',
                       message_id='a', sent_at='2026-10-01T09:00'),
                  task('Snack day',
                       text='Thanks for signing up for snack day on Oct 27!',
                       thread_id='T', message_id='b',
                       sent_at='2026-10-05T09:00')], kids=KIDS)
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN


@pytest.mark.parametrize('task_title, receipt_title, text', [
    ('Pay soccer fee', 'Soccer fee',
     'Payment received for spring soccer fee.'),
    ('RSVP to the fall festival', 'Fall festival',
     'Thanks for your RSVP to the fall festival volunteer shift Oct 25.'),
])
def test_extra_item_words_in_the_receipt_refuse(task_title, receipt_title,
                                                text):
    s = build(U, [task(task_title, message_id='a',
                       sent_at='2026-10-01T09:00')], kids=KIDS)
    s.add(task(receipt_title, text=text, message_id='b',
               sent_at='2026-10-05T09:00'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN


@pytest.mark.parametrize('title', [
    'Soccer: registration complete, payment pending',
    'Soccer registration confirmed, medical form due Oct 30',
    'Spot confirmed? Order yearbook by Oct 30',
])
def test_a_real_todo_with_receipt_words_is_kept(title):
    s = build(U, [task(title, '2026-10-30', message_id='a',
                       sent_at='2026-10-01T09:00')], kids=KIDS)
    assert len(s.records) == 1
    assert list(s.records.values())[0].status == OPEN


@pytest.mark.parametrize('a, b, kind', [
    ('Fall festival', 'Fall festival bake sale', 'event'),
    ('Book fair', 'Book fair volunteer shift', 'event'),
    ('Buy tickets', 'Buy raffle tickets', 'task'),
    ('Pay for field trip', 'Pay for field trip lunch', 'task'),
])
def test_a_word_only_one_side_states_keeps_two_items(a, b, kind):
    mk = ev if kind == 'event' else task
    s = build(U, [mk(a, '2026-10-24', message_id='a',
                     sent_at='2026-10-01T09:00'),
                  mk(b, '2026-10-24', message_id='b',
                     sent_at='2026-10-02T09:00')], kids=KIDS)
    assert len(s.records) == 2


def test_a_second_undo_keeps_the_schools_newer_day():
    s = build(U, [ev('Book fair', '2026-10-20', message_id='a',
                     sent_at='2026-10-01T09:00', legacy_id='event:e1'),
                  ev('Book fair moved to Oct 29', '2026-10-29',
                     message_id='b', sent_at='2026-10-08T09:00')],
              [ParentAction('correct', at='2026-10-02T09:00',
                            legacy_id='event:e1', role=EVENT_DAY,
                            value='2026-10-21'),
               ParentAction('correct', at='2026-10-03T09:00',
                            legacy_id='event:e1', role=EVENT_DAY,
                            value='2026-10-22'),
               ParentAction('undo', at='2026-10-09T09:00',
                            legacy_id='event:e1'),
               ParentAction('undo', at='2026-10-10T09:00',
                            legacy_id='event:e1')], kids=KIDS)
    (rec,) = s.records.values()
    assert rec.day() == '2026-10-29'


def test_dont_need_to_sign_for_one_grade_never_closes_an_undated_form():
    s = build(U, [task('Submit picture day form', message_id='a',
                       sent_at='2026-10-01T09:00')], kids=KIDS)
    s.add(task('Picture day form',
               text="You don't need to sign anything for 5th grade.",
               message_id='b', sent_at='2026-10-05T09:00'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN


# --- seventh review round: independent review of 5bae656 (2026-10-20) ---

@pytest.mark.parametrize('first, later, kid', [
    ('PS 9: Picture Day', 'Picture Day', ''),
    ('ECFS Homecoming', 'ECFS Homecoming 2026', ''),
    ("RSVP to Lily's birthday party", "RSVP for Lily's party", ''),
    ("Sign Maya's permission slip",
     'Sign the field trip permission slip for Maya', 'Maya'),
])
def test_a_reworded_row_from_the_same_email_is_one_item(first, later, kid):
    kind = 'task' if first.split()[0] in ('RSVP', 'Sign') else 'event'
    mk = task if kind == 'task' else ev
    # Yesterday's build wrote the first; today's build rewords it.
    s = build(U, [mk(first, '2026-10-24', kid=kid, message_id='m1',
                     sent_at='2026-10-01T09:00', batch='build-1'),
                  mk(later, '2026-10-24', kid=kid, message_id='m1',
                     sent_at='2026-10-02T09:00', batch='build-2')],
              kids=('Maya', 'Theo'))
    assert len(s.records) == 1


def test_the_same_reworded_pair_from_two_emails_stays_two():
    s = build(U, [ev('Fall festival', '2026-10-24', message_id='m1',
                     sent_at='2026-10-01T09:00'),
                  ev('Fall festival bake sale', '2026-10-24',
                     message_id='m2', sent_at='2026-10-02T09:00')],
              kids=KIDS)
    assert len(s.records) == 2


def test_a_same_email_pair_on_different_days_stays_two():
    s = build(U, [ev('Picture Day', '2026-10-24', message_id='m1',
                     sent_at='2026-10-01T09:00'),
                  ev('PS 9: Picture Day', '2026-11-07', message_id='m1',
                     sent_at='2026-10-01T09:00')], kids=KIDS)
    assert len(s.records) == 2


def test_a_sign_up_period_ending_is_not_her_registration():
    s = build(U, [task('Register for fall soccer', message_id='a',
                       sent_at='2026-10-01T09:00')], kids=KIDS)
    s.add(task('Fall soccer',
               text='Fall soccer registration is complete. Teams will be '
                    'posted Friday.', message_id='b',
               sent_at='2026-10-05T09:00'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN


@pytest.mark.parametrize('kid', ['', 'Theo'])
def test_a_clean_receipt_that_matches_nothing_is_not_a_todo(kid):
    s = build(U, [task('Register for fall soccer', kid='Mira',
                       message_id='a', sent_at='2026-10-01T09:00'),
                  task('Snack day', kid=kid,
                       text="You're registered for snack day on Oct 27.",
                       message_id='b', sent_at='2026-10-05T09:00')],
              kids=KIDS)
    assert len(s.records) == 1
    assert s.unresolved[-1]['why'] == 'receipt_matches_nothing'


# --- eighth review round: independent review of 5461e43 (2026-10-20) ---

@pytest.mark.parametrize('a, b, kind', [
    ('Book fair', 'Book fair volunteer shift', 'event'),
    ('Fall festival', 'Fall festival bake sale', 'event'),
    ('Picture day', 'Picture day retakes', 'event'),
    ('Halloween parade', 'Halloween parade costume contest', 'event'),
    ('Pay for field trip', 'Pay for field trip lunch', 'task'),
])
def test_one_newsletters_two_rows_are_never_folded(a, b, kind):
    mk = ev if kind == 'event' else task
    s = build(U, [mk(a, '2026-10-24', message_id='news', thread_id='t',
                     sent_at='2026-10-01T09:00', batch='build-1'),
                  mk(b, '2026-10-24', message_id='news', thread_id='t',
                     sent_at='2026-10-01T09:00', batch='build-1')],
              kids=KIDS)
    assert len(s.records) == 2


def test_two_rewordings_of_one_record_in_a_later_build_stay_separate():
    s = build(U, [ev('Book fair', '2026-10-24', message_id='news',
                     sent_at='2026-10-01T09:00', batch='build-1'),
                  ev('Book fair volunteer shift', '2026-10-24',
                     message_id='news', sent_at='2026-10-02T09:00',
                     batch='build-2'),
                  ev('Book fair book swap', '2026-10-24', message_id='news',
                     sent_at='2026-10-02T09:00', batch='build-2')],
              kids=KIDS)
    assert len(s.records) == 3
    assert any(u['why'] == 'reworded_match_not_one_to_one'
               for u in s.unresolved)


@pytest.mark.parametrize('a, b', [
    ('Grade 3: Picture day', 'Grade 5: Picture day'),
    ('3rd grade: Picture day', '5th grade: Picture day'),
    ('Lower School: Picture day', 'Upper School: Picture day'),
    ('Boys soccer: Picture day', 'Girls soccer: Picture day'),
    ('Room 12: Picture day', 'Room 14: Picture day'),
    ('Kindergarten: Picture day', 'Pre-K: Picture day'),
    ('Room 12: Picture day', 'Picture day'),
])
def test_an_audience_prefix_is_never_presentation(a, b):
    s = build(U, [ev(a, '2026-10-24', message_id='news',
                     sent_at='2026-10-01T09:00', batch='build-1'),
                  ev(b, '2026-10-24', message_id='news',
                     sent_at='2026-10-02T09:00', batch='build-2')],
              kids=KIDS)
    assert len(s.records) == 2


@pytest.mark.parametrize('text, ask', [
    ('Your registration is confirmed. Bring shin guards to the first '
     'practice Oct 25.', 'Bring shin guards to the first practice Oct 25'),
    ('Thanks for registering! Please upload the medical form by Oct 30.',
     'Please upload the medical form by Oct 30'),
])
def test_a_receipt_matching_nothing_keeps_its_separate_ask(text, ask):
    s = build(U, [task('Soccer', text=text, message_id='b',
                       sent_at='2026-10-05T09:00')], kids=KIDS)
    assert [r.title for r in s.records.values()] == [ask]


def test_a_receipt_that_closes_a_task_keeps_its_separate_ask():
    s = build(U, [task('Register for fall soccer', message_id='a',
                       sent_at='2026-10-01T09:00'),
                  task('Fall soccer',
                       text="You're registered for fall soccer. Please upload "
                            "the medical form by Oct 30.", message_id='b',
                       sent_at='2026-10-05T09:00')], kids=KIDS)
    by_title = {r.title: r for r in s.records.values()}
    assert by_title['Register for fall soccer'].status == DONE
    ask = by_title['Please upload the medical form by Oct 30']
    assert ask.status == OPEN and ask.day() == '2026-10-30'


# --- ninth review round: independent check of b120d51 (2026-10-20) ---

def test_a_tap_on_a_receipt_row_never_closes_an_ask_in_its_detail():
    s = build(U, [task('Register for fall soccer', message_id='a',
                       sent_at='2026-10-01T09:00'),
                  task('Fall soccer registration',
                       text="You're registered for fall soccer. Please upload "
                            "the medical form by Oct 30.", message_id='b',
                       sent_at='2026-10-05T09:00', legacy_id='action:9')],
              [ParentAction('done', at='2026-10-06T09:00',
                            legacy_id='action:9')], kids=KIDS)
    by_title = {r.title: r for r in s.records.values()}
    ask = by_title['Please upload the medical form by Oct 30']
    assert ask.parent_done_at == ''
    # The tap lands on what the row stands for: the task it closed.
    assert by_title['Register for fall soccer'].parent_done_at


def test_one_tap_never_closes_two_split_asks():
    s = build(U, [task('Soccer',
                       text="You're registered! Please upload the medical "
                            "form by Oct 30. Bring shin guards Oct 25.",
                       message_id='b', sent_at='2026-10-05T09:00',
                       legacy_id='action:9')],
              [ParentAction('done', at='2026-10-06T09:00',
                            legacy_id='action:9')], kids=KIDS)
    assert len(s.records) == 2
    assert all(not r.parent_done_at for r in s.records.values())
    assert s.unattached_actions[0]['legacy_id'] == 'action:9'


def test_a_receipt_tap_never_reaches_an_asks_own_stored_row():
    s = build(U, [task('Upload the medical form by Oct 30', '2026-10-30',
                       message_id='a', sent_at='2026-10-01T09:00',
                       legacy_id='action:5'),
                  task('Fall soccer',
                       text="Thanks for registering! Upload the medical "
                            "form by Oct 30.", message_id='b',
                       sent_at='2026-10-05T09:00', legacy_id='action:9')],
              [ParentAction('done', at='2026-10-06T09:00',
                            legacy_id='action:9')], kids=KIDS)
    form = [r for r in s.records.values() if 'action:5' in r.legacy_ids][0]
    assert 'action:9' not in form.legacy_ids
    assert form.parent_done_at == ''


def test_a_row_whose_title_is_its_one_ask_carries_the_tap():
    s = build(U, [task('Please upload the medical form by Oct 30',
                       text="You're registered for fall soccer.",
                       message_id='b', sent_at='2026-10-05T09:00',
                       legacy_id='action:9')],
              [ParentAction('done', at='2026-10-06T09:00',
                            legacy_id='action:9')], kids=KIDS)
    (rec,) = s.records.values()
    assert rec.parent_done_at


def test_a_receipt_sent_with_the_ask_keeps_its_own_ask():
    s = build(U, [task('Register for fall soccer', message_id='a',
                       sent_at='2026-10-05T09:00'),
                  task('Fall soccer',
                       text="You're registered for fall soccer. Please upload "
                            "the medical form by Oct 30.", message_id='a',
                       sent_at='2026-10-05T09:00')], kids=KIDS)
    titles = {r.title for r in s.records.values()}
    assert 'Please upload the medical form by Oct 30' in titles
    assert any(u['why'] == 'receipt_not_newer_than_ask' for u in s.unresolved)


def test_an_exact_kid_match_breaks_a_tie_and_keeps_the_tap():
    s = build(U, [ev('Picture day', '2026-10-24', kid='Mira', message_id='a',
                     sent_at='2026-10-01T09:00', legacy_id='event:1',
                     batch='build-1'),
                  ev('Picture day', '2026-10-24', message_id='a',
                     sent_at='2026-10-01T09:00', legacy_id='event:2',
                     batch='build-1'),
                  ev('Picture day', '2026-10-24', message_id='b',
                     sent_at='2026-10-02T09:00', legacy_id='event:3',
                     batch='build-2')],
              [ParentAction('done', at='2026-10-03T09:00',
                            legacy_id='event:3')], kids=KIDS)
    assert len(s.records) == 2
    blank = [r for r in s.records.values() if not r.kid][0]
    mira = [r for r in s.records.values() if r.kid == 'Mira'][0]
    assert 'event:3' in blank.legacy_ids
    assert blank.parent_done_at and not mira.parent_done_at
    assert s.unattached_actions == []


def test_a_still_ambiguous_stored_row_stays_its_own_record():
    s = build(U, [ev('Picture day', '2026-10-24', kid='Mira', message_id='a',
                     sent_at='2026-10-01T09:00', legacy_id='event:1'),
                  ev('Picture day', '2026-10-24', kid='Theo', message_id='a',
                     sent_at='2026-10-01T09:00', legacy_id='event:2'),
                  ev('Picture day', '2026-10-24', message_id='b',
                     sent_at='2026-10-02T09:00', legacy_id='event:3')],
              [ParentAction('done', at='2026-10-03T09:00',
                            legacy_id='event:3')], kids=KIDS)
    assert len(s.records) == 3
    assert s.unattached_actions == []


def test_a_tap_on_a_row_no_record_holds_is_reported():
    s = build(U, [], [ParentAction('done', at='2026-10-03T09:00',
                                   legacy_id='event:404')], kids=KIDS)
    assert s.unattached_actions[0]['legacy_id'] == 'event:404'


# --- tenth review round: independent check of 3250056 (2026-10-20) ---

RECEIPT_ASK = 'Please upload the medical form by Oct 30'


def _receipt_ask_row(legacy, sent, batch):
    return task(RECEIPT_ASK, text="You're registered for fall soccer.",
                message_id='b', sent_at=sent, legacy_id=legacy, batch=batch)


def test_the_same_receipt_ask_row_saved_on_two_days_takes_both_taps():
    s = build(U, [_receipt_ask_row('action:9', '2026-10-05T09:00', 'b1'),
                  _receipt_ask_row('action:12', '2026-10-06T09:00', 'b2')],
              [ParentAction('done', at='2026-10-07T09:00',
                            legacy_id='action:12')], kids=KIDS)
    (rec,) = s.records.values()
    assert rec.parent_done_at and s.unattached_actions == []


def test_two_ids_for_one_receipt_ask_in_one_build_both_land():
    # Whichever id sorts first, the other id's tap must land too.
    s = build(U, [_receipt_ask_row('action:9', '2026-10-05T09:00', 'b1'),
                  _receipt_ask_row('action:12', '2026-10-05T09:00', 'b1')],
              [ParentAction('hide', at='2026-10-07T09:00',
                            legacy_id='action:9'),
               ParentAction('done', at='2026-10-07T09:01',
                            legacy_id='action:12')], kids=KIDS)
    (rec,) = s.records.values()
    assert rec.parent_done_at and s.unattached_actions == []


def test_a_receipt_row_titled_as_the_ask_reaches_the_asks_own_record():
    s = build(U, [task(RECEIPT_ASK, '2026-10-30', message_id='a',
                       sent_at='2026-10-01T09:00', legacy_id='action:5'),
                  _receipt_ask_row('action:9', '2026-10-05T09:00', 'b1')],
              [ParentAction('done', at='2026-10-07T09:00',
                            legacy_id='action:9')], kids=KIDS)
    form = [r for r in s.records.values() if 'action:5' in r.legacy_ids][0]
    assert form.parent_done_at and s.unattached_actions == []


# --- Astra's 1:35am review of acee36c (2026-10-20) ---

def test_a_receipt_for_one_day_never_closes_an_undated_signup():
    s = build(U, [task('Sign up for snack day', message_id='a',
                       sent_at='2026-10-01T09:00')], kids=KIDS)
    s.add(task('Snack day', text='Thanks for signing up for the Oct 27 '
               'snack day!', message_id='b', sent_at='2026-10-05T09:00'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN


def test_a_receipt_for_one_session_never_closes_another():
    s = build(U, [task('Register for pottery session 2', message_id='a',
                       sent_at='2026-10-01T09:00')], kids=KIDS)
    s.add(task('Register for pottery session 2',
               text="You're registered for pottery session 1.",
               message_id='b', sent_at='2026-10-05T09:00'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN


def test_the_right_dated_receipt_still_closes_its_occurrence():
    s = build(U, [task('Sign up for the Oct 20 snack day', message_id='a',
                       sent_at='2026-10-01T09:00'),
                  task('Sign up for the Oct 27 snack day', message_id='c',
                       sent_at='2026-10-01T09:00'),
                  task('Snack day', text='Thanks for signing up for the '
                       'Oct 27 snack day!', message_id='b',
                       sent_at='2026-10-05T09:00')], kids=KIDS)
    status = {r.message_ids[0]: r.status for r in s.records.values()}
    assert status == {'a': OPEN, 'c': DONE}


@pytest.mark.parametrize('text', [
    'Payment received. Amount due $0.',
    'Payment received. Balance $40.00 remaining.',
    'Payment received: $0.00.',
    'Thank you for your payment of $0 to hold your registration.',
    'Payment received.',
    'Payment received: $20.',
])
def test_a_payment_closes_only_on_the_full_positive_amount(text):
    s = build(U, [task('Pay soccer fee', text='$40', message_id='a',
                       sent_at='2026-10-01T09:00'),
                  task('Soccer fee', text=text, message_id='b',
                       sent_at='2026-10-05T09:00')], kids=KIDS)
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN


def test_a_pay_task_with_no_amount_never_closes_on_a_bare_receipt():
    s = build(U, [task('Pay soccer fee', message_id='a',
                       sent_at='2026-10-01T09:00'),
                  task('Soccer fee', text='Payment received.', message_id='b',
                       sent_at='2026-10-05T09:00')], kids=KIDS)
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN


def test_the_full_paid_amount_closes_the_payment():
    s = build(U, [task('Pay soccer fee', text='$40', message_id='a',
                       sent_at='2026-10-01T09:00'),
                  task('Soccer fee', text='Payment received: $40.',
                       message_id='b', sent_at='2026-10-05T09:00')],
              kids=KIDS)
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == DONE


# --- independent check of 72d5b43 (2026-10-20) ---

@pytest.mark.parametrize('text', [
    'payment received, $20 of $40',
    'payment received: $20 for the $40 fee',
    'Payment received: $10. Fee $40.',
    'Payment received. The fee is $40.',
])
def test_a_partial_or_unattached_amount_never_closes_the_fee(text):
    s = build(U, [task('Pay field trip fee', text='$40', message_id='a',
                       sent_at='2026-10-01T09:00')], kids=KIDS)
    s.add(task('Field trip fee', text=text, message_id='b',
               sent_at='2026-10-05T09:00'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN


def test_a_per_child_ask_never_closes_on_one_receipt():
    s = build(U, [task('Pay field trip fee per child', text='$20',
                       message_id='a', sent_at='2026-10-01T09:00')],
              kids=KIDS)
    s.add(task('Field trip fee per child', text='Payment received: $20.',
               message_id='b', sent_at='2026-10-05T09:00'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN


def test_a_paid_verb_next_to_the_full_amount_closes_the_fee():
    s = build(U, [task('Pay field trip fee', text='$40', message_id='a',
                       sent_at='2026-10-01T09:00')], kids=KIDS)
    s.add(task('Field trip fee', text='Payment received: $40.',
               message_id='b', sent_at='2026-10-05T09:00'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == DONE


def test_a_stray_time_outside_the_receipt_sentence_does_not_block():
    s = build(U, [task('Sign up for snack day', message_id='a',
                       sent_at='2026-10-01T09:00')], kids=KIDS)
    s.add(task('Snack day', text="You're registered for snack day. "
               'Doors open at 5 pm.', message_id='b',
               sent_at='2026-10-05T09:00'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == DONE


def test_two_conference_slots_at_two_times_stay_two_tasks():
    s = build(U, [task('Sign up for the 2:00 pm conference', '2026-10-24',
                       message_id='a', sent_at='2026-10-01T09:00'),
                  task('Sign up for the 3:00 pm conference', '2026-10-24',
                       message_id='b', sent_at='2026-10-02T09:00')],
              kids=KIDS)
    assert len(s.records) == 2


@pytest.mark.parametrize('text', [
    'Payment of $40 received.',
    '$40.00 paid.',
    'Thanks! We received your $40 payment.',
])
def test_more_plain_full_payment_receipts_close_the_fee(text):
    s = build(U, [task('Pay field trip fee', text='$40', message_id='a',
                       sent_at='2026-10-01T09:00')], kids=KIDS)
    s.add(task('Field trip fee', text=text, message_id='b',
               sent_at='2026-10-05T09:30'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == DONE


# --- Astra's 2:58am review of 0410560 (2026-10-20) ---

def test_a_class_date_with_its_time_is_not_a_receipt_timestamp():
    s = build(U, [task('Sign up for the Oct 20 pottery class', message_id='a',
                       sent_at='2026-10-01T09:00'),
                  task('Pottery class', text="You're registered for the "
                       'pottery class on Oct 27 at 4 pm.', message_id='b',
                       sent_at='2026-10-05T09:00')], kids=KIDS)
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN


def test_per_child_wording_in_the_description_never_closes_on_one_total():
    s = build(U, [task('Pay field trip fee',
                       text='$40 per child (Mira and Theo)', message_id='a',
                       sent_at='2026-10-01T09:00')], kids=KIDS)
    s.add(task('Field trip fee', text='Payment received: $40.',
               message_id='b',
               sent_at='2026-10-05T09:00'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN


def test_a_deadline_day_is_never_the_occurrence():
    s = build(U, [ev('Pottery class', '2026-10-27', message_id='e',
                     sent_at='2026-10-01T09:00'),
                  task('Register for the pottery class', '2026-10-20',
                       message_id='a', sent_at='2026-10-01T09:00'),
                  task('Pottery class',
                       text="You're registered for the Oct 20 pottery class.",
                       message_id='b', sent_at='2026-10-05T09:00')],
              kids=KIDS)
    (rec,) = [r for r in s.records.values() if r.message_ids[:1] == ['a']]
    assert rec.status == OPEN



# --- independent check of 22972d0 (2026-10-20): fail-safe date rules ---

def _pottery(receipt_text):
    s = build(U, [task('Sign up for the Oct 20 pottery class', message_id='a',
                       sent_at='2026-10-01T09:00')], kids=KIDS)
    s.add(task('Pottery class', text=receipt_text, message_id='b',
               sent_at='2026-10-05T09:00'))
    return [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]


@pytest.mark.parametrize('text', [
    "You're registered for the pottery class. Date: Oct 27 at 4:00 pm",
    "You're registered for the Oct 27 pottery class. Sent on Oct 20 at "
    "9:14 am",
    "You're registered for the Oct 27 pottery class. Received Oct 20 at "
    "9:14 am",
    "You're registered for the Oct 27 pottery class.\nSent: Tuesday, "
    "October 20, 2026 9:14 AM",
])
def test_any_other_date_in_the_receipt_refuses_the_close(text):
    assert _pottery(text).status == OPEN


def test_a_receipt_with_the_matching_date_still_closes():
    assert _pottery("You're registered for the Oct 20 pottery class."
                    ).status == DONE


def test_a_dated_receipt_never_closes_an_undated_payment():
    s = build(U, [task('Pay field trip fee', text='$40', message_id='a',
                       sent_at='2026-10-01T09:00')], kids=KIDS)
    s.add(task('Field trip fee', text='Payment received: $40 on 10/05 at '
               '9:14 am.', message_id='b', sent_at='2026-10-05T09:30'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN                 # fail safe: stays open


def test_a_quoted_reply_is_never_the_receipt():
    assert _pottery("You're registered for the Oct 20 pottery class.\n"
                    "On Mon, Oct 5, Ms. Lee wrote: the Oct 27 class is full"
                    ).status == DONE


def test_a_deadline_is_tagged_and_the_event_day_is_the_occurrence():
    s = build(U, [task('Register for the Oct 27 pottery class by Oct 20',
                       message_id='a', sent_at='2026-10-01T09:00')],
              kids=KIDS)
    s.add(task('Pottery class',
               text="You're registered for the Oct 20 pottery class.",
               message_id='b', sent_at='2026-10-05T09:00'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN


def test_two_untagged_dates_on_a_task_refuse_a_dated_close():
    s = build(U, [task('Pottery class Oct 20 or Oct 27 sign-up',
                       message_id='a', sent_at='2026-10-01T09:00')],
              kids=KIDS)
    s.add(task('Pottery class',
               text="You're registered for the Oct 20 pottery class.",
               message_id='b', sent_at='2026-10-05T09:00'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN


@pytest.mark.parametrize('task_text', [
    '$40/child',
    '$40 for both Mira and Theo',
])
def test_a_shared_or_per_unit_fee_never_closes_on_one_amount(task_text):
    s = build(U, [task('Pay field trip fee', text=task_text, message_id='a',
                       sent_at='2026-10-01T09:00')], kids=KIDS)
    s.add(task('Field trip fee', text='Payment of $40 received.',
               message_id='b', sent_at='2026-10-05T09:00'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN


def test_a_per_child_note_from_a_later_reminder_is_kept():
    s = build(U, [task('Pay field trip fee', text='$40', message_id='a',
                       sent_at='2026-10-01T09:00'),
                  task('Pay field trip fee', text='Reminder: $40 per child.',
                       message_id='c', sent_at='2026-10-02T09:00')],
              kids=KIDS)
    s.add(task('Field trip fee', text='Payment of $40 received.',
               message_id='b', sent_at='2026-10-05T09:00'))
    orig = [r for r in s.records.values() if r.message_ids[:1] == ['a']][0]
    assert orig.status == OPEN
