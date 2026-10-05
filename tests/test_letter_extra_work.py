"""The letter must not feel like extra work.

Every case is a row from Ashley Deitch's delivered letters, 2026-09-26 to
2026-09-28 (Resend HTML). She cancelled on 2026-09-28 with no reason
given; the letter had 18 open to-dos, several of them standing rules, and
five classroom to-dos filed under an Oct 8 curriculum night because both
said "Room 301".
"""

from datetime import date, timedelta

import pytest

import event_context as ec
import oneshot_digest as od
import standing_guidance as sg


STANDING = [
    ('Send Cody to school in sneakers', 'Wear sneakers to Room 301.'),
    ('Leave bikes and dogs off WSSL fields',
     'Standing WSSL field rule: no bikes or dogs.'),
    ('Send athletes with footwear, sunscreen, and a water bottle',
     'Required gear for WSSL sessions.'),
    ('Have Rodeph Sholom School ID ready for entry and pickup',
     'Bring school ID for campus entry and pickup.'),
    ('Tell WSSL coaches if Oliver will miss a week',
     'Notify coaches in advance of any missed week.'),
    ('Practice Room 301 self-help skills at home',
     'Keep practicing classroom self-help skills at home.'),
    ('Email Room 301 teachers and Marco about schedule changes',
     'Tell teachers and Marco when the schedule changes.'),
    ('Send Cody to school in sneakers on Tuesdays', ''),
]

REAL = [
    ("Confirm Oliver's Fastbreak birthday slot and pay the $750 deposit", ''),
    ("Reply to Kristin Jamgotchian with Cody's evaluation intake packet", ''),
    ('Send Tania intake info and confirm the February 11 appointment', ''),
    ("Download TeamSnap ONE and join Oliver's B6-D team", ''),
    ('Check InLeague for the WSSL B6 schedule change',
     'Review the minor B6 schedule change in InLeague.'),
    ('Subscribe to the Rodeph Sholom portal',
     'Subscribe so Room 301 notices come through the portal.'),
    ('Schedule flu vaccines through the Uptown Pediatrics portal', ''),
    ('Send Room 301 a change of clothing',
     'Send a spare change of clothing to class.'),
    ('Send Room 301 a family photo', 'Send a family photo to class.'),
    ('Bring a small stuffy for Room 301 rest time',
     'Bring a small stuffy for rest time.'),
    ('Stay for the first Rising Runners session',
     'Stay for the first Thursday session.'),
    ('Send Eddie in athletic shoes for Green Chimneys', ''),
    # A named day is one occurrence, not a standing rule.
    ('Tell Ms. Lee if Jack will be absent Friday', ''),
    # Alix 2026-10-05: a "don't forget" is a task wearing a negative; a
    # real ask phrased as a negative keeps its ask word.
    ("Don't forget to return the library books", ''),
    ('Do not miss the field trip form deadline', ''),
    ("Don't forget to pay the WSSL fee", ''),
    # PM review of PR 587, 2026-10-05: a prohibition in the DETAIL line
    # explains a rule; the title is still a real task for this family.
    ('Pack a nut-free snack for the class party',
     'Kids should not bring anything with peanuts'),
    ("Put together Jack's costume for the parade",
     'Costumes should not include masks'),
    ('Send Jack with a labeled water bottle', 'Glass bottles should not be sent'),
    ('Return library books', "Books should not be kept past Friday's library day"),
    ('Turn in the reading log', 'Logs should not be turned in late'),
    ('Fill a shoebox for the drive', 'Please leave toys at home'),
    ("Label Jack's jacket", 'Unlabeled jackets should not go to lost and found'),
    ("Check Jack's head for lice", 'Students should not come to school with live lice'),
    ('Practice spelling words', 'Students should not skip the weekly list'),
    # A fidget that is asked for, returned or avoided is a real errand.
    ('Bring a fidget toy for testing day', ''),
    ('Return the fidget kit', ''),
    ('Pack the fidget-free pencil case', ''),
    # "Stop by" is an errand; "Don't miss" and "Don't wait" are nudges to do.
    ("Stop by the office to pick up Jack's report card", ''),
    ("Don't miss picture day", ''),
    ("Don't wait to grab Halloween costume for the parade", ''),
    # PM re-review 2026-10-05: a negative opener with the real ask after it.
    ('Stop the summer slide: complete reading log', ''),
    ('Never miss a game: download the TeamSnap app and accept the invite', ''),
    ('No need to bring lunch; just pack a water bottle for the field trip', ''),
    ("Don't throw away the costume \u2014 bring it back for the play", ''),
    ('Never been to camp? Attend the new-family info night', ''),
    ('Avoid late fees: add funds to the lunch account', ''),
    ("Don't let the deadline pass \u2014 turn in the yearbook photo", ''),
    ("Shouldn't miss: send in box tops by the end of the month", ''),
    ("Leave Lucie's scooter at home and walk to the bus stop for the walkathon", ''),
    # Third PM review 2026-10-05: any order after the hook keeps the to-do,
    # not only verbs on a list.
    ("Do not leave without picking up Jack's report card", ''),
    ("Don't be late: drop Lucie off by 7:45 for the bus to the aquarium", ''),
    ('No toys, but do send a stuffed animal for sleepover night', ''),
    ('No phones on the trip \u2014 leave a contact number with the chaperone', ''),
    ('Stop the spread: keep Jack home and tell the nurse', ''),
    ("Don't lose spirit points \u2014 get your spirit wear", ''),
    ('Avoid the crowd: use the side entrance for the concert', ''),
    ('Never been to the library? Get a library card', ''),
    ("Don't send cash \u2014 give the envelope to the teacher", ''),
    ('Avoid delays: drop Jack off at the side door', ''),
    ("Do not leave valuables at school; take home Jack's iPad", ''),
    ('Avoid the line and pick the costume up early', ''),
]

# Alix 2026-10-05: "The fidgety items never become to dos = that rule is
# not just about fidget toys. It's the nature of that to do. A soft 'not
# to bring something' is not a to do."
PROHIBITIONS = [
    ('Stop sending fidgets to school with Jack', ''),
    # A second clause that only explains, or is another rule, is still a rule.
    ('No toys at school \u2014 they get lost', ''),
    ('No gum; it sticks to the carpets', ''),
    ('No dogs on the field \u2014 please leave pets at home', ''),
    ('Do not send toys to school', ''),
    ("Please don't pack glass bottles in lunches", ''),
    ('No phones in the classroom', ''),
    ('No nuts in snacks', 'The class has a nut allergy.'),
    ('Leave scooters at home on field trip day', ''),
    ('Kids should not bring trading cards to camp', ''),
    ('Remind Lucie not to bring slime to school', ''),
    ('Avoid sending Oliver in open-toed shoes', ''),
    ('Fidget spinners are not allowed in class', ''),
]


@pytest.mark.parametrize('task,desc', PROHIBITIONS)
def test_a_dont_is_never_a_todo(task, desc):
    assert sg.is_standing_guidance(task, desc)


@pytest.mark.parametrize('task,desc', STANDING)
def test_standing_rule_is_not_a_todo(task, desc):
    assert sg.is_standing_guidance(task, desc)


@pytest.mark.parametrize('task,desc', REAL)
def test_real_todo_stays(task, desc):
    assert not sg.is_standing_guidance(task, desc)


def test_a_dated_row_is_never_a_standing_rule():
    assert not sg.is_standing_guidance(
        'Send Cody to school in sneakers', '', deadline='2026-10-02')


def _parsed():
    return {
        'events': [{'title': 'CPSE appointment', 'date': '2026-09-29'}],
        'action_items': [
            {'task': t, 'description': d, 'deadline': None}
            for t, d in STANDING + REAL],
    }


def test_floor_hides_only_standing_rules_and_stores_them(monkeypatch):
    monkeypatch.delenv('STANDING_GUIDANCE_FLOOR', raising=False)
    parsed = od._one_brain_apply_standing_rule_floor(_parsed())
    hidden = {a['task'] for a in parsed['action_items']
              if a.get('_check_hidden')}
    assert hidden == {t for t, _ in STANDING}
    assert all(a.get('_check_cls') == 'standing_rule'
               for a in parsed['action_items'] if a.get('_check_hidden'))
    assert 'standing_rule' in od._ONE_BRAIN_FLOOR_CLASSES
    assert len(parsed['_one_brain_hidden']) == len(STANDING)


def test_floor_off_changes_nothing(monkeypatch):
    monkeypatch.setenv('STANDING_GUIDANCE_FLOOR', '0')
    parsed = od._one_brain_apply_standing_rule_floor(_parsed())
    assert not any(a.get('_check_hidden') for a in parsed['action_items'])
    assert not parsed.get('_one_brain_hidden')


def test_floor_never_empties_a_letter(monkeypatch):
    monkeypatch.delenv('STANDING_GUIDANCE_FLOOR', raising=False)
    parsed = {'events': [], 'action_items': [
        {'task': 'Send Cody to school in sneakers', 'deadline': None}]}
    parsed = od._one_brain_apply_standing_rule_floor(parsed)
    assert not parsed['action_items'][0].get('_check_hidden')


# --- a room number is who a to-do is for, not what it is about -----------

CURRICULUM_NIGHT = {'title': 'Rodeph Sholom Room 301: Curriculum Night',
                    'date': '2026-10-08', 'child': 'Cody'}
KIDS = ['Cody', 'Oliver', 'Teddy']


@pytest.mark.parametrize('task', [
    'Send Room 301 a change of clothing',
    'Send Room 301 a family photo',
    'Bring a small stuffy for Room 301 rest time',
    'Practice Room 301 self-help skills at home',
    'Email Room 301 teachers and Marco about schedule changes',
])
def test_room_number_alone_does_not_nest(task):
    assert ec._named_event_target(
        {'task': task, 'child': 'Cody'}, [dict(CURRICULUM_NIGHT)],
        KIDS, ['Rodeph Sholom']) is None


def test_a_todo_about_the_event_still_nests():
    target = ec._named_event_target(
        {'task': 'RSVP for Room 301 Curriculum Night', 'child': 'Cody'},
        [dict(CURRICULUM_NIGHT)], KIDS, ['Rodeph Sholom'])
    assert target is not None


# --- an undated to-do stops riding after two weeks ------------------------

def _row(task, created, deadline=None):
    return {'task': task, 'deadline': deadline,
            'created_at': created.isoformat() + ' 12:00:00'}


def test_old_undated_todo_is_not_carried(monkeypatch):
    monkeypatch.delenv('UNDATED_TODO_FRESH_DAYS', raising=False)
    today = date(2026, 9, 28)
    rows = [
        _row('Review Oliver art book proof', today - timedelta(days=23)),
        _row('Confirm call time with Isabelle', today - timedelta(days=3)),
        _row('Pay deposit', today - timedelta(days=40),
             deadline='2026-10-01'),
        {'task': 'No clock on this row', 'deadline': None},
    ]
    kept = {r['task'] for r in od.remember_fresh_actions(rows, '2026-09-28')}
    assert kept == {'Confirm call time with Isabelle', 'Pay deposit',
                    'No clock on this row'}


def test_fresh_window_kill_switch(monkeypatch):
    monkeypatch.setenv('UNDATED_TODO_FRESH_DAYS', '0')
    today = date(2026, 9, 28)
    rows = [_row('Old', today - timedelta(days=25))]
    assert od.remember_fresh_actions(rows, '2026-09-28') == rows


# --- the bottom To do list shows the five most urgent, period -------------
# Founder 2026-09-28: "Show only the five most urgent, period. No
# dashboard. Just to dos, and they stay at the bottom of the email."

from datetime import datetime

import todo_cap
from digest_sender import DigestSender

ASHLEY_TODO_LIST = [
    {'task': "Confirm a time with Isabelle Curtis to discuss Teddy's "
             "evaluation results", 'urgency': 'high'},
    {'task': "Download healow and read Teddy's pediatric portal message",
     'urgency': 'medium'},
    {'task': 'Confirm Tuesday Castelli multi-sport pickup time',
     'urgency': 'medium'},
    {'task': "Reply to Kristin Jamgotchian with Cody's evaluation intake "
             "packet", 'urgency': 'high'},
    {'task': "Confirm Oliver's Fastbreak birthday slot and pay the $750 "
             "deposit", 'urgency': 'high'},
    {'task': 'Send Tania intake info and confirm the February 11 '
             'appointment', 'urgency': 'medium'},
    {'task': "Download TeamSnap ONE and join Oliver's B6-D team",
     'urgency': 'low'},
    {'task': 'Check InLeague for the WSSL B6 schedule change',
     'urgency': 'low'},
    {'task': "Review Oliver's Artkive kindergarten book", 'urgency': 'low'},
    {'task': "Review Cody's Artkive age-2 book", 'urgency': 'low'},
    {'task': 'Subscribe to the Rodeph Sholom portal', 'urgency': 'low'},
    {'task': 'Schedule flu vaccines through the Uptown Pediatrics portal',
     'urgency': 'medium'},
]


def _sender():
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 9, 28, 7, 0)
    sender._evening_letter_active_cache = False
    return sender


def _sections(actions):
    return _sender()._one_brain_chronological_sections({
        '_one_brain_two_layer': True,
        'events': [{'title': 'CPSE appointment', 'date': '2026-09-29',
                    'time': '11:00 AM'}],
        'action_items': [dict(a) for a in actions],
    })


def test_bottom_todo_list_shows_five_most_urgent(monkeypatch):
    monkeypatch.delenv('TODO_CAP', raising=False)
    monkeypatch.delenv('TODO_CAP_COUNT', raising=False)
    sections = _sections(ASHLEY_TODO_LIST)
    assert sections[-1][0] == 'To do'
    shown = [item['task'] for _kind, item in sections[-1][1]]
    assert len(shown) == 5
    # The three high-urgency asks lead; low-urgency leftovers never make it.
    assert shown[:3] == [
        "Confirm a time with Isabelle Curtis to discuss Teddy's "
        "evaluation results",
        "Reply to Kristin Jamgotchian with Cody's evaluation intake packet",
        "Confirm Oliver's Fastbreak birthday slot and pay the $750 deposit",
    ]
    assert not any('Artkive' in t or 'TeamSnap' in t for t in shown)


def test_old_layout_keeps_dated_todos_on_their_day(monkeypatch):
    monkeypatch.delenv('TODO_CAP', raising=False)
    monkeypatch.setenv('TODO_LAYOUT_V2', '0')
    actions = ASHLEY_TODO_LIST + [
        {'task': "Bring Cody's health exam, original ID, and a snack",
         'deadline': '2026-09-29', 'urgency': 'high'}]
    sections = dict(_sections(actions))
    assert "Bring Cody's health exam, original ID, and a snack" in [
        item.get('task') for _k, item in sections['Tomorrow']]
    assert len(sections['To do']) == 5


def test_short_list_is_untouched(monkeypatch):
    monkeypatch.delenv('TODO_CAP', raising=False)
    few = ASHLEY_TODO_LIST[6:9]
    shown = [item['task'] for _k, item in _sections(few)[-1][1]]
    assert sorted(shown) == sorted(a['task'] for a in few)


def test_cap_off_shows_the_full_list(monkeypatch):
    monkeypatch.setenv('TODO_CAP', '0')
    assert len(_sections(ASHLEY_TODO_LIST)[-1][1]) == len(ASHLEY_TODO_LIST)


def test_heading_says_no_count_when_capped(monkeypatch):
    monkeypatch.delenv('TODO_CAP', raising=False)
    text = _sender()._generate_text_one_brain({
        '_one_brain_two_layer': True, 'events': [],
        'action_items': [dict(a) for a in ASHLEY_TODO_LIST]})
    assert 'TO DO' in text and 'OPEN' not in text


def test_count_knob(monkeypatch):
    monkeypatch.delenv('TODO_CAP', raising=False)
    monkeypatch.setenv('TODO_CAP_COUNT', '3')
    assert len(_sections(ASHLEY_TODO_LIST)[-1][1]) == 3
    assert todo_cap.cap_count() == 3



# --- the bottom-list layout (founder 2026-09-29, picked off the preview) ---
# "the to dos are at the very bottom after all of the events. but there is
# still clear context in grey under each event."

CPSE = {'title': 'CPSE appointment', 'date': '2026-09-29', 'time': '11:00 AM',
        'child': 'Cody', 'description': 'Reserve about two hours.'}
BOO = {'title': 'Boo at the Zoo', 'date': '2026-10-24', 'time': '10:00 AM'}
HEALTH_EXAM = {'task': "Bring Cody's health exam, original ID, and a snack",
               'deadline': '2026-09-29', 'child': 'Cody',
               'related_event_title': 'CPSE appointment',
               'related_event_date': '2026-09-29'}
RSVP_BOO = {'task': 'RSVP to Boo at the Zoo', 'deadline': '2026-10-24',
            'related_event_title': 'Boo at the Zoo',
            'related_event_date': '2026-10-24'}


def _v2_letter(actions, monkeypatch, events=(CPSE, BOO)):
    monkeypatch.delenv('TODO_LAYOUT_V2', raising=False)
    monkeypatch.delenv('TODO_CAP', raising=False)
    parsed = {'_one_brain_two_layer': True,
              'events': [dict(e) for e in events],
              'action_items': [dict(a) for a in actions]}
    sender = _sender()
    return sender, parsed


def test_prep_becomes_a_gray_line_under_its_event(monkeypatch):
    sender, parsed = _v2_letter([HEALTH_EXAM], monkeypatch)
    sections = dict(sender._one_brain_chronological_sections(parsed))
    cpse = [item for _k, item in sections['Tomorrow']
            if item.get('title') == 'CPSE appointment'][0]
    assert cpse['_context_line'] == \
        "Bring Cody's health exam, original ID, and a snack"
    assert 'To do' not in sections
    html = sender._generate_html_v2(parsed, 2)
    assert 'data-dn-context-action="1"' not in html
    assert "Bring Cody&#x27;s health exam" in html or \
        "Bring Cody's health exam" in html


def test_real_ask_goes_to_the_bottom_list_after_every_event(monkeypatch):
    sender, parsed = _v2_letter([RSVP_BOO], monkeypatch)
    sections = sender._one_brain_chronological_sections(parsed)
    assert sections[-1][0] == 'To do'
    assert [i['task'] for _k, i in sections[-1][1]] == ['RSVP to Boo at the Zoo']
    boo = [i for h, rows in sections[:-1] for _k, i in rows
           if i.get('title') == 'Boo at the Zoo'][0]
    assert not boo.get('_context_actions')
    html = sender._generate_html_v2(parsed, 2)
    assert html.index('Boo at the Zoo') < html.index('RSVP to Boo at the Zoo')


def test_bottom_list_is_soonest_first_and_capped_at_five(monkeypatch):
    asks = [{'task': f'Pay fee {n}', 'deadline': f'2026-10-{10 + n:02d}'}
            for n in range(6)] + [{'task': 'Reply to coach'}]
    sender, parsed = _v2_letter(asks, monkeypatch, events=())
    rows = sender._one_brain_chronological_sections(parsed)[-1][1]
    assert [i['task'] for _k, i in rows] == [f'Pay fee {n}' for n in range(5)]


def test_anything_due_today_or_tomorrow_always_shows(monkeypatch):
    asks = [{'task': f'Sign form {n}', 'deadline': '2026-09-29'}
            for n in range(7)]
    sender, parsed = _v2_letter(asks, monkeypatch, events=())
    rows = sender._one_brain_chronological_sections(parsed)[-1][1]
    assert len(rows) == 7


def test_text_twin_carries_the_gray_line(monkeypatch):
    sender, parsed = _v2_letter([HEALTH_EXAM, RSVP_BOO], monkeypatch)
    text = sender._generate_text_one_brain(parsed)
    assert "  Bring Cody's health exam, original ID, and a snack" in text
    assert 'To do: Bring' not in text
    assert text.index('Boo at the Zoo') < text.index('RSVP to Boo at the Zoo')


def test_layout_kill_switch_restores_nested_rows(monkeypatch):
    sender, parsed = _v2_letter([HEALTH_EXAM], monkeypatch)
    monkeypatch.setenv('TODO_LAYOUT_V2', '0')
    html = sender._generate_html_v2(parsed, 2)
    assert 'data-dn-context-action="1"' in html


def test_nightly_orphan_check_stands_down_for_this_layout(monkeypatch):
    import digest_qa_checks
    monkeypatch.delenv('TODO_LAYOUT_V2', raising=False)
    assert digest_qa_checks.check_orphaned_context_rows(
        '<html></html>', user='u') == []
