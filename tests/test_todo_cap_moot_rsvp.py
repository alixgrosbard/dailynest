"""A to-do that is over must not take one of the five slots.

Alix's letter, sent 2026-10-10 at 12:27am ET (Resend HTML): the To do list
was "RSVP for the All School Town Hall" (due Oct 9, "Last day to RSVP was
Friday", asked again), three dated RSVPs and the carnival tickets. Lucie's
two sign-ups from Friday's Pre-K newsletter (lunch guest, Mystery Reader)
were not in the letter, and the build log shows the cap also cut other open
asks that night. A past-due event RSVP is moot the day after. Only an
RSVP: Astra's review of PR 631 kept an overdue reply or response owed
("Respond to White Hawks... investigation questions", Emily Schiller's Oct 9
letter), and an RSVP that also asks for a payment or form is still owed
(carry_forward.still_owed_after_day).
"""

from datetime import date, datetime

from digest_sender import DigestSender
import carry_forward
import todo_cap


SAT = date(2026, 10, 10)

TOWN_HALL = {'task': 'RSVP for the All School Town Hall',
             'deadline': '2026-10-09', '_asked_again': True,
             'description': 'Last day to RSVP was Friday.'}
SHABBAT = {'task': 'RSVP for SWFS Family Shabbat Experience (Grades K–2)',
           'deadline': '2026-10-16'}
NORA = {'task': "RSVP for Nora's fifth birthday party",
        'deadline': '2026-10-18'}
HOMECOMING = {'task': 'RSVP for ECFS Homecoming', 'deadline': '2026-10-20'}
CARNIVAL = {'task': 'Purchase Fieldston Lower Carnival tickets',
            'urgency': 'high'}
LUNCH = {'task': 'Sign up to be a lunch guest in Pre-K', 'child': 'Lucie'}
MYSTERY = {'task': 'Sign up for Mystery Reader', 'child': 'Lucie'}


def _rows(*items):
    return [('action', dict(i)) for i in items]


def _tasks(rows):
    return [item['task'] for _k, item in rows]


def test_past_due_rsvp_is_moot_the_day_after():
    assert todo_cap.moot_after_its_day(TOWN_HALL, SAT)
    # Due today, or later, is live.
    assert not todo_cap.moot_after_its_day(
        dict(TOWN_HALL, deadline='2026-10-10'), SAT)
    # Undated is never moot.
    assert not todo_cap.moot_after_its_day(LUNCH, SAT)


def test_overdue_form_or_payment_is_still_owed():
    for task in ('Sign the field trip permission slip',
                 'Pay the $25 carnival fee', 'Return the library form',
                 'Submit the health form'):
        assert not todo_cap.moot_after_its_day(
            {'task': task, 'deadline': '2026-10-09'}, SAT), task


def test_moot_rule_is_the_memory_rule():
    # One rule, shared by name with carry_forward.
    assert carry_forward.still_owed_after_day('Pay the class gift')
    assert not carry_forward.still_owed_after_day('RSVP for the Town Hall')


def test_oct_10_list_frees_the_slot_for_a_live_ask():
    rows = _rows(TOWN_HALL, SHABBAT, NORA, HOMECOMING, CARNIVAL, LUNCH,
                 MYSTERY)
    kept = _tasks(todo_cap.most_urgent_v2(rows, SAT))
    assert len(kept) == 5
    assert 'RSVP for the All School Town Hall' not in kept
    assert kept[:3] == [SHABBAT['task'], NORA['task'], HOMECOMING['task']]
    assert CARNIVAL['task'] in kept
    assert LUNCH['task'] in kept


def test_asked_again_does_not_lift_a_moot_rsvp():
    rows = _rows(TOWN_HALL, CARNIVAL)
    assert _tasks(todo_cap.most_urgent_v2(rows, SAT, count=1)) == [
        CARNIVAL['task']]


def test_moot_rsvp_still_prints_when_there_is_room():
    rows = _rows(TOWN_HALL, LUNCH)
    kept = _tasks(todo_cap.most_urgent_v2(rows, SAT))
    assert kept == [LUNCH['task'], TOWN_HALL['task']]


def test_overdue_form_keeps_its_never_cut_place():
    form = {'task': 'Sign the field trip permission slip',
            'deadline': '2026-10-09'}
    rows = _rows(*([form] + [dict(SHABBAT, task=f'RSVP {n}')
                             for n in range(6)]))
    kept = _tasks(todo_cap.most_urgent_v2(rows, SAT))
    assert kept[0] == form['task']
    assert len(kept) == 5


def test_cap_off_is_unchanged(monkeypatch):
    monkeypatch.setenv('TODO_CAP', '0')
    sender = _sender()
    rows = sender._one_brain_chronological_sections(_parsed())[-1][1]
    assert len(rows) == 7


def _sender():
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 10, 10, 0, 27)
    sender._evening_letter_active_cache = False
    return sender


def _parsed():
    return {'_one_brain_two_layer': True, 'events': [],
            'action_items': [dict(a) for a in (
                TOWN_HALL, SHABBAT, NORA, HOMECOMING, CARNIVAL, LUNCH,
                MYSTERY)]}


def test_letter_logs_what_the_cap_left_out(monkeypatch, capsys):
    monkeypatch.delenv('TODO_CAP', raising=False)
    monkeypatch.delenv('TODO_LAYOUT_V2', raising=False)
    sender = _sender()
    sections = sender._one_brain_chronological_sections(_parsed())
    assert sections[-1][0] == 'To do'
    shown = _tasks(sections[-1][1])
    assert 'RSVP for the All School Town Hall' not in shown
    out = capsys.readouterr().out
    assert '[todo-cap]' in out and 'cut=2' in out
    assert 'RSVP for the All School Town Hall' in out
    # Once per letter, however many times the projection runs.
    sender._one_brain_chronological_sections(_parsed())
    assert '[todo-cap]' not in capsys.readouterr().out


WHITE_HAWKS = {'task': 'Respond to White Hawks 2nd/3rd grade football '
                       'investigation questions',
               'deadline': '2026-10-08'}


def test_overdue_response_is_still_owed_not_moot():
    for task in (WHITE_HAWKS['task'], 'Reply to Coach Ague about the party',
                 'Confirm the pickup plan with Ms. Lee',
                 'RSVP and pay the $20 deposit for the class trip'):
        assert not todo_cap.moot_after_its_day(
            {'task': task, 'deadline': '2026-10-08'}, date(2026, 10, 9)), task


def test_overdue_response_keeps_its_place_ahead_of_the_cap():
    # Emily Schiller's Oct 9 letter, plus enough live asks to fill the cap.
    live = [{'task': f'Pay fee {n}', 'deadline': f'2026-10-{12 + n}'}
            for n in range(6)]
    rows = _rows(*(live + [WHITE_HAWKS]))
    kept = _tasks(todo_cap.most_urgent_v2(rows, date(2026, 10, 9)))
    assert kept[0] == WHITE_HAWKS['task']
    assert len(kept) == 5


# Alix 2026-10-11: "Teacher updates with specific dates are critically
# important... actual items that a parent has to do." An ask from mail that
# arrived since the last letter is never cut by the five-limit.
from datetime import timezone

LAST_LETTER = datetime(2026, 10, 9, 11, 1, tzinfo=timezone.utc)
# Veronica's Pre-K newsletter, Oct 9 3:15pm ET.
PREK_RECEIVED = '2026-10-09T19:15:00+00:00'
NEW_LUNCH = dict(LUNCH, _source_received_at=PREK_RECEIVED)
NEW_MYSTERY = dict(MYSTERY, _source_received_at=PREK_RECEIVED)
OLD_ASKS = [dict(SHABBAT), dict(NORA), dict(HOMECOMING),
            {'task': "RSVP for Tate's party", 'deadline': '2026-10-21'},
            {'task': 'Sign up for Specials Night childcare',
             'deadline': '2026-10-20'}]


def _is_new(item):
    import since_yesterday
    return since_yesterday.is_fresh(item, LAST_LETTER)


def test_new_teacher_asks_are_never_cut(monkeypatch):
    monkeypatch.delenv('NEW_ASKS_ALWAYS_SHOW', raising=False)
    rows = _rows(*(OLD_ASKS + [CARNIVAL, NEW_LUNCH, NEW_MYSTERY]))
    kept = _tasks(todo_cap.most_urgent_v2(rows, SAT, is_new=_is_new))
    assert NEW_LUNCH['task'] in kept and NEW_MYSTERY['task'] in kept
    assert len(kept) == 7  # the five plus the two new asks


def test_without_the_rule_the_new_asks_are_cut(monkeypatch):
    monkeypatch.setenv('NEW_ASKS_ALWAYS_SHOW', '0')
    rows = _rows(*(OLD_ASKS + [CARNIVAL, NEW_LUNCH, NEW_MYSTERY]))
    kept = _tasks(todo_cap.most_urgent_v2(rows, SAT, is_new=_is_new))
    assert NEW_LUNCH['task'] not in kept and NEW_MYSTERY['task'] not in kept


def test_an_old_ask_or_one_with_no_clock_is_not_new(monkeypatch):
    monkeypatch.delenv('NEW_ASKS_ALWAYS_SHOW', raising=False)
    old = dict(LUNCH, _source_received_at='2026-10-08T12:00:00+00:00')
    rows = _rows(*(OLD_ASKS + [old, dict(MYSTERY)]))
    kept = _tasks(todo_cap.most_urgent_v2(rows, SAT, is_new=_is_new))
    assert len(kept) == 5
    assert old['task'] not in kept and MYSTERY['task'] not in kept


def test_a_moot_rsvp_is_never_kept_for_being_new(monkeypatch):
    monkeypatch.delenv('NEW_ASKS_ALWAYS_SHOW', raising=False)
    town_hall = dict(TOWN_HALL, _source_received_at=PREK_RECEIVED)
    rows = _rows(*(OLD_ASKS + [town_hall]))
    kept = _tasks(todo_cap.most_urgent_v2(rows, SAT, is_new=_is_new))
    assert town_hall['task'] not in kept


def test_letter_keeps_new_teacher_asks(monkeypatch):
    monkeypatch.delenv('TODO_CAP', raising=False)
    monkeypatch.delenv('TODO_LAYOUT_V2', raising=False)
    monkeypatch.delenv('NEW_ASKS_ALWAYS_SHOW', raising=False)
    sender = _sender()
    sender._since_yesterday_note = None
    sender._since_yesterday_since = LAST_LETTER
    parsed = {'_one_brain_two_layer': True, 'events': [],
              'action_items': [dict(a) for a in (
                  OLD_ASKS + [CARNIVAL, NEW_LUNCH, NEW_MYSTERY])]}
    shown = _tasks(sender._one_brain_chronological_sections(parsed)[-1][1])
    assert NEW_LUNCH['task'] in shown and NEW_MYSTERY['task'] in shown
    # A carried copy of an ask first seen more than a week ago is not new
    # (2026-10-14: a new ask is protected for a week, tests/
    # test_new_asks_for_a_week.py).
    sender2 = _sender()
    sender2._since_yesterday_note = None
    sender2._since_yesterday_since = LAST_LETTER
    carried = dict(NEW_LUNCH, _carried=True,
                   _source_received_at='2026-10-01T12:00:00+00:00')
    parsed2 = {'_one_brain_two_layer': True, 'events': [],
               'action_items': [dict(a) for a in (
                   OLD_ASKS + [CARNIVAL, carried])]}
    shown2 = _tasks(sender2._one_brain_chronological_sections(parsed2)[-1][1])
    assert carried['task'] not in shown2
