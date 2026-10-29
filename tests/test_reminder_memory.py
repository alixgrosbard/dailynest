"""Memory that acts (founder 2026-10-01): "Person gets a reminder email to
sign up for x or a reminder to RSVP... we have the context and memory."
"Both. Tested for me."

Every email here is invented; the shapes are the ones schools, Paperless
Post and sign-up sites really send.
"""
from datetime import datetime

import pytest

import reminder_memory as rm
import todo_cap
from digest_sender import DigestSender


def _esc(value):
    import html
    return html.escape(str(value), quote=True)

KIDS = [{'name': 'Jack'}, {'name': 'Lucie'}]

RSVP_PARTY = {
    'item_id': 'a-party', 'task': "RSVP to Aiden's 10th birthday party",
    'child_name': 'Jack', 'source_email_id': 'srcParty01',
    'created_at': '2026-09-24 11:00:00', 'deadline': '2026-10-04',
}
SIGN_UP_CHESS = {
    'item_id': 'a-chess', 'task': 'Sign up for Chess Club spring session',
    'child_name': 'Jack', 'source_email_id': 'srcChess01',
    'created_at': '2026-09-20 11:00:00', 'deadline': None,
}
BRING_CUPCAKES = {
    'item_id': 'a-cupcakes', 'task': "Bring cupcakes to Aiden's birthday party",
    'child_name': 'Jack', 'source_email_id': 'srcParty01',
    'created_at': '2026-09-24 11:00:00', 'deadline': '2026-10-04',
}


def _email(gid, subject, body, day, sender='school@example.org', **extra):
    out = {'gmail_id': gid, 'subject': subject, 'body': body,
           'sender': sender, 'date': f'{day}T09:00:00+00:00'}
    out.update(extra)
    return out


REMINDER_CHESS = _email(
    'remChess', 'Reminder: Chess Club spring session sign-ups close Friday',
    'Friendly reminder that sign-ups for the Chess Club spring session '
    'close this Friday. Spots are filling up.', '2026-10-01')
CONFIRM_PARTY = _email(
    'confParty', "You replied Yes to Aiden's 10th Birthday Party",
    "Thanks for your RSVP! You're going to Aiden's 10th Birthday Party "
    'on Saturday, October 4.', '2026-09-30',
    sender='Paperless Post <noreply@paperlesspost.com>')


# --- the switch ------------------------------------------------------------

def test_on_by_default_founder_only_and_zero_turns_it_off(monkeypatch):
    monkeypatch.delenv('REMINDER_MEMORY_ENABLED', raising=False)
    monkeypatch.delenv('REMINDER_MEMORY_ACCOUNTS', raising=False)
    assert rm.enabled_for('alixgrosbard@gmail.com')
    assert not rm.enabled_for('someone@example.com')
    monkeypatch.setenv('REMINDER_MEMORY_ENABLED', '0')
    assert not rm.enabled_for('alixgrosbard@gmail.com')
    monkeypatch.setenv('REMINDER_MEMORY_ENABLED', '1')
    assert rm.enabled_for('AlixGrosbard@gmail.com')
    assert not rm.enabled_for('someone@example.com')
    monkeypatch.setenv('REMINDER_MEMORY_ACCOUNTS', 'someone@example.com')
    assert not rm.enabled_for('alixgrosbard@gmail.com')
    assert not rm.enabled_for('someone@example.com')


# --- what can be closed ----------------------------------------------------

@pytest.mark.parametrize('task', [
    "RSVP to Aiden's 10th birthday party",
    'Sign up for Chess Club spring session',
    'Register Lucie for fall soccer',
    'Complete the field trip permission form',
    'Pay the class trip fee',
    'Reply to Ms. Lopez about the conference time',
])
def test_asks_a_confirmation_or_reply_can_settle(task):
    assert rm.is_closable(task)


@pytest.mark.parametrize('task', [
    "Bring cupcakes to Aiden's birthday party",
    'Wear orange for Unity Day',
    'Return library books',
    'Buy a gift for the class swap',
    'Pack a change of clothes',
])
def test_asks_mail_can_never_settle(task):
    assert not rm.is_closable(task)


# --- matching is words -----------------------------------------------------

def test_mentions_needs_the_to_dos_own_words():
    assert rm.mentions(RSVP_PARTY['task'], CONFIRM_PARTY, 'Jack', KIDS)
    other = _email('x', "You replied Yes to Maya's 7th Birthday Party",
                   'Thanks for your RSVP!', '2026-09-30')
    assert not rm.mentions(RSVP_PARTY['task'], other, 'Jack', KIDS)


def test_a_to_do_with_one_real_word_is_never_matched():
    # "RSVP for the party" says nothing about WHICH party.
    assert not rm.mentions('RSVP for the party', CONFIRM_PARTY, '', KIDS)


# --- asked again -----------------------------------------------------------

def test_a_newer_reminder_is_asked_again():
    hits = rm.find_asked_again(SIGN_UP_CHESS, [REMINDER_CHESS], KIDS)
    assert [h['gmail_id'] for h in hits] == ['remChess']


def test_the_original_email_is_not_a_reminder_of_itself():
    own = dict(REMINDER_CHESS, gmail_id='srcChess01')
    assert rm.find_asked_again(SIGN_UP_CHESS, [own], KIDS) == []


def test_an_email_older_than_the_ask_is_not_asked_again():
    old = dict(REMINDER_CHESS, date='2026-09-18T09:00:00+00:00')
    assert rm.find_asked_again(SIGN_UP_CHESS, [old], KIDS) == []


def test_a_mention_without_a_new_ask_is_not_asked_again():
    news = _email('news', 'Chess Club spring session recap',
                  'What a great Chess Club spring session it was.',
                  '2026-10-01')
    assert rm.find_asked_again(SIGN_UP_CHESS, [news], KIDS) == []


def test_a_confirmation_is_not_a_reminder():
    confirm = _email('c', 'Chess Club spring session: registration confirmed',
                     'Please keep this reminder for your records.',
                     '2026-10-01')
    assert rm.find_asked_again(SIGN_UP_CHESS, [confirm], KIDS) == []


def test_asked_again_line_names_both_days():
    assert rm.asked_again_line('2026-09-20', '2026-10-01') == \
        'Asked again Oct 1 (first asked Sep 20)'


# --- already done: a confirmation ------------------------------------------

def test_a_confirmation_naming_it_closes_it():
    proof = rm.find_done_proof(RSVP_PARTY, [CONFIRM_PARTY], [], KIDS)
    assert proof['how'] == 'confirmation'
    assert proof['gmail_id'] == 'confParty'


def test_a_waitlist_is_not_done():
    waitlist = _email('w', 'Chess Club spring session registration received',
                      'You have been placed on the waitlist for the Chess '
                      'Club spring session.', '2026-10-01')
    assert rm.find_done_proof(SIGN_UP_CHESS, [waitlist], [], KIDS) is None


def test_a_confirmation_for_another_thing_does_not_close_it():
    other = _email('o', "You replied Yes to Maya's 7th Birthday Party",
                   'Thanks for your RSVP!', '2026-09-30')
    assert rm.find_done_proof(RSVP_PARTY, [other], [], KIDS) is None


def test_an_rsvp_receipt_never_closes_a_payment_for_the_same_party():
    pay = dict(RSVP_PARTY, item_id='a-pay',
               task="Pay for Aiden's 10th birthday party pizza")
    assert rm.find_done_proof(pay, [CONFIRM_PARTY], [], KIDS) is None


def test_a_payment_receipt_closes_the_payment():
    pay = dict(RSVP_PARTY, item_id='a-pay',
               task="Pay the Chess Club spring session fee")
    receipt = _email('r', 'Payment received: Chess Club spring session',
                     'Thank you for your payment of $120 for Jack in the '
                     'Chess Club spring session.', '2026-09-30')
    assert rm.find_done_proof(pay, [receipt], [], KIDS)['how'] == \
        'confirmation'


def test_bring_is_never_closed_by_a_confirmation():
    assert rm.find_done_proof(BRING_CUPCAKES, [CONFIRM_PARTY], [], KIDS) is None


def test_a_confirmation_older_than_the_ask_does_not_close_it():
    old = dict(CONFIRM_PARTY, date='2026-09-01T09:00:00+00:00')
    assert rm.find_done_proof(RSVP_PARTY, [old], [], KIDS) is None


# --- already done: her reply in the thread ---------------------------------

def _sent(snippet, thread='thParty', day='2026-09-29'):
    return {'gmail_id': 'sent1', 'threadId': thread, 'snippet': snippet,
            'date': f'{day}T20:00:00+00:00', 'subject': "Re: Aiden's party",
            'to': 'Dana <dana@example.com>'}


def test_her_yes_in_the_thread_closes_an_rsvp():
    proof = rm.find_done_proof(
        RSVP_PARTY, [], [_sent("Yes, we'll be there for Aiden's 10th "
                               "birthday! On Wed, Sep 24, Dana wrote: "
                               "Please RSVP")],
        KIDS, thread_id='thParty', asker='dana@example.com')
    assert proof['how'] == 'reply'


def test_her_no_thanks_closes_an_rsvp_too():
    proof = rm.find_done_proof(
        RSVP_PARTY, [], [_sent("So sorry, we can't make it to Aiden's 10th "
                               "birthday party.")],
        KIDS, thread_id='thParty', asker='dana@example.com')
    assert proof['how'] == 'reply'


def test_a_question_back_is_not_an_answer():
    assert rm.find_done_proof(
        RSVP_PARTY, [], [_sent('Yes! What time does it end?')],
        KIDS, thread_id='thParty') is None


def test_a_reply_in_another_thread_does_not_count():
    assert rm.find_done_proof(
        RSVP_PARTY, [], [_sent('Yes, we will be there', thread='thOther')],
        KIDS, thread_id='thParty') is None


def test_the_answer_must_be_hers_not_the_quoted_ask():
    # Only the quoted original says "yes".
    assert rm.find_done_proof(
        RSVP_PARTY, [], [_sent('Thanks Dana! On Wed, Sep 24, Dana wrote: '
                               'Reply yes or no by Friday')],
        KIDS, thread_id='thParty') is None


def test_a_reply_cannot_pay():
    pay = dict(RSVP_PARTY, task="Pay for Aiden's 10th birthday party gift")
    assert rm.find_done_proof(
        pay, [], [_sent("Yes, we'll be there")], KIDS,
        thread_id='thParty') is None


# --- the letter ------------------------------------------------------------

class FakeDB:
    def __init__(self, todos, state=None, items=None):
        self.todos = todos
        self.state = dict(state or {})
        self.items = dict(items or {})
        self.done = []
        self.undone = []

    def get_open_action_items(self, user_id, as_of=None):
        return [dict(t) for t in self.todos]

    def get_action_item(self, item_id):
        return self.items.get(item_id)

    def get_app_state(self, key):
        return self.state.get(key)

    def set_app_state(self, key, value):
        self.state[key] = value

    def mark_action_done(self, item_id):
        self.done.append(item_id)

    def mark_action_undone(self, item_id):
        self.undone.append(item_id)

    def get_user_digest_history(self, user_id, limit=5):
        return []


class FakeReader:
    calls = 0

    def __init__(self, metas=None, sent=None, confirmations=None):
        self.metas = metas or {}
        self.sent = sent or []
        self.confirmations = confirmations or []

    def meta(self, message_id):
        return self.metas.get(message_id) or next(
            (m for m in self.sent if m['gmail_id'] == message_id), None)

    def search(self, query, limit):
        if query.startswith('in:sent'):
            return [m['gmail_id'] for m in self.sent]
        return [e['gmail_id'] for e in self.confirmations]

    def full(self, message_id):
        return next((e for e in self.confirmations
                     if e['gmail_id'] == message_id), None)


def _apply(db, parsed, emails=(), confirmations=(), sent=(), metas=None,
           persist=False):
    reader = FakeReader(metas=metas, sent=list(sent),
                        confirmations=list(confirmations))
    return rm.apply(db, 'u1', parsed, list(emails), '2026-10-01',
                    children=KIDS, persist=persist, reader=reader)


@pytest.fixture
def auto_close(monkeypatch):
    monkeypatch.setenv('REMINDER_MEMORY_AUTO_CLOSE', '1')


def test_by_default_a_done_to_do_stays_with_a_looks_done_line(monkeypatch):
    monkeypatch.delenv('REMINDER_MEMORY_AUTO_CLOSE', raising=False)
    db = FakeDB([RSVP_PARTY])
    parsed = {'action_items': [
        {'task': "RSVP to Aiden's 10th birthday party", 'child': 'Jack'},
        {'task': 'Return library books'}]}
    out = _apply(db, parsed, confirmations=[CONFIRM_PARTY], persist=True)
    rows = out['action_items']
    assert len(rows) == 2
    assert rows[0]['_looks_done'] is True
    assert rows[0]['_memory_line'] == 'Looks done: confirmation email Sep 30'
    assert not out.get('_already_done')
    assert db.done == [] and db.state == {}


def test_a_looks_done_to_do_goes_last():
    rows = [('action', {'task': 'RSVP', '_looks_done': True,
                        'urgency': 'high'}),
            ('action', {'task': 'Return library books', 'urgency': 'low'})]
    assert todo_cap.most_urgent(rows, count=5)[0][1]['task'] == \
        'Return library books'


def test_done_leaves_the_letter_and_nothing_is_written_on_a_build(auto_close):
    db = FakeDB([RSVP_PARTY])
    parsed = {'action_items': [
        {'task': "RSVP to Aiden's 10th birthday party", 'child': 'Jack'},
        {'task': 'Return library books'}]}
    out = _apply(db, parsed, confirmations=[CONFIRM_PARTY], persist=True)
    assert [a['task'] for a in out['action_items']] == ['Return library books']
    assert out['_already_done'][0]['item_id'] == 'a-party'
    # Builds fail, get killed, get parked and thrown away: the close is
    # written only once a delivered letter showed it.
    assert db.done == [] and db.state == {}


def test_a_confirmation_in_the_days_mail_is_not_used(auto_close):
    # Only the confirmation search counts, never the ordinary window.
    db = FakeDB([RSVP_PARTY])
    out = rm.apply(db, 'u1', {'action_items': []}, [CONFIRM_PARTY],
                   '2026-10-01', children=KIDS, live_fetch=False)
    assert not out.get('_already_done')


def test_the_delivered_letter_is_what_closes_it():
    letter = rm.render_done_html(
        [{'item_id': 'a-party', 'task': 'RSVP', 'how': 'reply',
          'day': '2026-09-29'}], 'https://dailynest.io', _esc)
    db = FakeDB([], items={'a-party': {'user_id': 'u1'}})
    assert rm.settle_shipped(db, 'u1', '2026-10-01', letter) == ['a-party']
    assert db.done == ['a-party']
    # Once only.
    assert rm.settle_shipped(db, 'u1', '2026-10-02', letter) == []
    assert db.done == ['a-party']


def test_settling_never_touches_another_familys_to_do():
    letter = '<div data-dn-done-id="a-other">x</div>'
    db = FakeDB([], items={'a-other': {'user_id': 'someone-else'}})
    assert rm.settle_shipped(db, 'u1', '2026-10-01', letter) == []
    assert db.done == []


def test_her_undo_reopens_it_for_good(auto_close):
    db = FakeDB([RSVP_PARTY], items={'a-party': {'user_id': 'u1'}})
    rm.reopen(db, 'a-party')
    assert db.undone == ['a-party']
    letter = '<div data-dn-done-id="a-party">x</div>'
    assert rm.settle_shipped(db, 'u1', '2026-10-01', letter) == []
    out = _apply(db, {'action_items': [dict(
        task="RSVP to Aiden's 10th birthday party", child='Jack')]},
        confirmations=[CONFIRM_PARTY])
    assert not out.get('_already_done')
    assert len(out['action_items']) == 1


def test_her_reply_found_through_gmail_shows_it_done(auto_close):
    metas = {'srcParty01': {'gmail_id': 'srcParty01', 'threadId': 'thParty',
                            'sender': 'Dana <dana@example.com>',
                            'date': '2026-09-24T11:00:00+00:00'}}
    out = _apply(FakeDB([RSVP_PARTY]), {'action_items': []}, metas=metas,
                 sent=[_sent("Yes! Jack would love to come to Aiden's 10th "
                             "birthday.")])
    assert out['_already_done'][0]['how'] == 'reply'


def test_closing_an_rsvp_never_touches_another_to_do_for_the_same_party(auto_close):
    parsed = {'action_items': [
        {'task': "RSVP to Aiden's 10th birthday party", 'child': 'Jack'},
        {'task': "Buy a gift for Aiden's 10th birthday party", 'child': 'Jack'},
        {'task': "Pay for Aiden's 10th birthday party pizza", 'child': 'Jack'}]}
    out = _apply(FakeDB([RSVP_PARTY]), parsed, confirmations=[CONFIRM_PARTY])
    assert [a['task'] for a in out['action_items']] == [
        "Buy a gift for Aiden's 10th birthday party",
        "Pay for Aiden's 10th birthday party pizza"]


def test_closing_one_sign_up_never_takes_a_bigger_one_with_it(auto_close):
    soccer = {'item_id': 'a-soc',
              'task': 'Register Jack for Riverside soccer league',
              'child_name': 'Jack', 'source_email_id': 'srcSoc001',
              'created_at': '2026-09-20 11:00:00'}
    confirm = _email('cs', 'Registration confirmed: Riverside Soccer League',
                     'Jack is now registered.', '2026-09-30')
    parsed = {'action_items': [
        {'task': 'Register Jack for Riverside soccer league', 'child': 'Jack'},
        {'task': 'Register for Riverside soccer league travel team tryouts',
         'child': 'Jack'}]}
    out = _apply(FakeDB([soccer]), parsed, confirmations=[confirm])
    assert out['_already_done'][0]['item_id'] == 'a-soc'
    assert [a['task'] for a in out['action_items']] == [
        'Register for Riverside soccer league travel team tryouts']


def test_closing_a_no_kid_rsvp_never_removes_each_kids_own_row(auto_close):
    picnic = {'item_id': 'a-pic', 'task': 'RSVP for the class pumpkin picnic',
              'child_name': '', 'source_email_id': 'srcPic001',
              'created_at': '2026-09-20 11:00:00'}
    confirm = _email('cp', 'You replied Yes to the class pumpkin picnic',
                     'Thanks for your RSVP!', '2026-09-30')
    parsed = {'action_items': [
        {'task': 'RSVP for the class pumpkin picnic', 'child': 'Jack'},
        {'task': 'RSVP for the class pumpkin picnic', 'child': 'Lucie'}]}
    out = _apply(FakeDB([picnic]), parsed, confirmations=[confirm])
    assert len(out['action_items']) == 2


def test_asked_again_tags_the_letter_row_and_never_doubles_it():
    parsed = {'action_items': [
        {'task': 'Sign up for Chess Club spring session', 'child': 'Jack'}]}
    out = _apply(FakeDB([SIGN_UP_CHESS]), parsed, emails=[REMINDER_CHESS])
    rows = out['action_items']
    assert len(rows) == 1
    assert rows[0]['_asked_again'] is True
    assert rows[0]['_memory_line'] == 'Asked again Oct 1 (first asked Sep 20)'


def test_asked_again_brings_back_a_fresh_to_do_the_writer_left_out():
    fresh = dict(SIGN_UP_CHESS, created_at='2026-09-25 11:00:00')
    out = _apply(FakeDB([fresh]), {'action_items': []},
                 emails=[REMINDER_CHESS])
    rows = out['action_items']
    assert [r['task'] for r in rows] == ['Sign up for Chess Club spring session']
    assert rows[0]['_carried_id'] == 'a-chess'
    assert out['_reminder_memory']['restored'] == 1


def test_a_stale_undated_to_do_is_not_brought_back():
    stale = dict(SIGN_UP_CHESS, created_at='2026-09-01 11:00:00')
    out = _apply(FakeDB([stale]), {'action_items': []},
                 emails=[REMINDER_CHESS])
    assert out['action_items'] == []


def test_a_to_do_made_today_is_left_alone():
    fresh = dict(SIGN_UP_CHESS, created_at='2026-10-01 06:00:00')
    out = _apply(FakeDB([fresh]), {'action_items': []},
                 emails=[REMINDER_CHESS])
    assert out['action_items'] == []


def test_any_error_leaves_the_letter_unchanged():
    class Broken(FakeDB):
        def get_open_action_items(self, user_id, as_of=None):
            raise RuntimeError('db down')
    parsed = {'action_items': [{'task': 'x'}]}
    assert rm.apply(Broken([]), 'u1', parsed, [], '2026-10-01',
                    live_fetch=False)['action_items'] == [{'task': 'x'}]


# --- the reviewer's probes: a reminder is never a receipt ------------------

@pytest.mark.parametrize('task,subject,body', [
    ('Complete the Bronx Zoo permission form',
     'Bronx Zoo trip', 'Permission forms must be submitted by Friday.'),
    ('RSVP for the Harvest Festival',
     'Harvest Festival', 'Please RSVP so we can get a confirmed headcount '
     'for the Harvest Festival.'),
    ('Register for the fall soccer clinic',
     'Soccer clinic', 'Registration must be completed by Oct 5 for the fall '
     'soccer clinic.'),
    ('Pay the Bronx Zoo field trip fee',
     'Bronx Zoo field trip', 'Payment must be received by Friday for the '
     'Bronx Zoo field trip.'),
    ('RSVP for the Harvest Festival',
     'Harvest Festival', "If you are in Ms. Smith's class, the Harvest "
     'Festival RSVP is due Friday.'),
])
def test_a_reminder_never_closes_the_to_do_it_reminds_about(task, subject,
                                                            body):
    todo = {'item_id': 'x', 'task': task, 'child_name': '',
            'source_email_id': 'src000001', 'created_at': '2026-09-20'}
    email = _email('rem', subject, body, '2026-09-30')
    assert rm.find_done_proof(todo, [email], [], KIDS) is None


def test_a_sibling_confirmation_never_closes_the_other_kids_to_do():
    lucie = {'item_id': 'a-l', 'task': "RSVP for Lucie's pumpkin patch picnic",
             'child_name': 'Lucie', 'source_email_id': 'src000002',
             'created_at': '2026-09-20'}
    jack = _email('cj', "You replied Yes to Jack's Pumpkin Patch picnic",
                  'Thanks for your RSVP!', '2026-09-30')
    assert rm.find_done_proof(lucie, [jack], [], KIDS) is None


def test_a_hedge_is_not_an_answer():
    assert rm.find_done_proof(
        RSVP_PARTY, [], [_sent("Yes, I'll check with Mark and get back to "
                               "you")], KIDS, thread_id='thParty') is None
    assert rm.find_done_proof(
        RSVP_PARTY, [], [_sent('Not sure we can swing attending this year')],
        KIDS, thread_id='thParty') is None


def test_a_forward_to_someone_else_is_not_her_answer():
    forward = dict(_sent('Yes please handle this'), to='mark@example.com')
    assert rm.find_done_proof(
        RSVP_PARTY, [], [forward], KIDS, thread_id='thParty',
        asker='dana@example.com') is None
    to_dana = dict(_sent("Yes, we'll be there for Aiden's 10th birthday"),
                   to='Dana <dana@example.com>')
    assert rm.find_done_proof(
        RSVP_PARTY, [], [to_dana], KIDS, thread_id='thParty',
        asker='dana@example.com')['how'] == 'reply'


def test_a_bare_yes_never_closes_anything():
    # Her reply has to name what it answers, every time.
    picnic = dict(RSVP_PARTY, task='RSVP for the pumpkin patch picnic')
    assert rm.find_done_proof(
        picnic, [], [_sent("Yes, we'll be there")], KIDS,
        thread_id='thParty') is None
    assert rm.find_done_proof(
        picnic, [], [_sent("Yes, we'll be at the pumpkin patch picnic")],
        KIDS, thread_id='thParty', asker='dana@example.com')['how'] == 'reply'


def test_a_reminder_about_something_else_is_not_asked_again():
    news = _email('news', 'Weekly news',
                  'Chess Club spring session results are in. Congrats to all '
                  'players.\nReminder: picture day is Tuesday.', '2026-10-01')
    assert rm.find_asked_again(SIGN_UP_CHESS, [news], KIDS) == []


# --- what she sees ---------------------------------------------------------

def _sender():
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 10, 1, 7, 0)
    sender._evening_letter_active_cache = False
    return sender


def test_the_letter_shows_asked_again_and_already_done(monkeypatch):
    monkeypatch.delenv('TODO_LAYOUT_V2', raising=False)
    monkeypatch.delenv('TODO_CAP', raising=False)
    parsed = {
        '_one_brain_two_layer': True, 'events': [],
        'action_items': [{'task': 'Sign up for Chess Club spring session',
                          '_asked_again': True,
                          '_memory_line': 'Asked again Oct 1 (first asked '
                                          'Sep 20)'}],
        '_already_done': [{'item_id': 'a-party',
                           'task': "RSVP to Aiden's 10th birthday party",
                           'how': 'reply', 'day': '2026-09-29'}],
    }
    sender = _sender()
    html = sender._generate_html_v2(dict(parsed), 2)
    assert 'Asked again Oct 1 (first asked Sep 20)' in html
    assert 'Already done' in html
    assert 'https://dailynest.io/reminder-memory/undo/a-party' in html
    assert 'data-dn-done-id="a-party"' in html
    text = sender._generate_text_one_brain(dict(parsed))
    assert 'Asked again Oct 1 (first asked Sep 20)' in text
    assert 'ALREADY DONE' in text
    assert "RSVP to Aiden's 10th birthday party (you replied Sep 29)" in text


def test_a_letter_without_memory_is_unchanged(monkeypatch):
    monkeypatch.delenv('TODO_LAYOUT_V2', raising=False)
    parsed = {'_one_brain_two_layer': True, 'events': [],
              'action_items': [{'task': 'Return library books'}]}
    html = _sender()._generate_html_v2(dict(parsed), 2)
    assert 'Already done' not in html and 'Asked again' not in html


def test_asked_again_leads_even_the_due_date_list():
    rows = [('action', {'task': 'Pay the class trip fee',
                        'deadline': '2026-10-02'}),
            ('action', {'task': 'Sign up for Chess Club',
                        '_asked_again': True})]
    ranked = todo_cap.most_urgent_v2(rows, datetime(2026, 10, 1).date())
    assert ranked[0][1]['task'] == 'Sign up for Chess Club'


def test_an_asked_again_prep_to_do_keeps_its_own_row():
    assert todo_cap.is_real_ask({'task': 'Enrol in the robotics club',
                                 '_asked_again': True})


def test_the_already_done_heading_survives_the_orphan_cleanup():
    import letter_standard
    html = rm.render_done_html([{'item_id': 'a', 'task': 'RSVP',
                                 'how': 'reply', 'day': '2026-09-29'}],
                               'https://dailynest.io', _esc)
    assert 'Already done' in letter_standard._clean_orphan_headings(html)


def test_asked_again_leads_the_to_do_list():
    rows = [('action', {'task': 'Pay the class trip fee', 'urgency': 'high'}),
            ('action', {'task': 'Sign up for Chess Club', 'urgency': 'low',
                        '_asked_again': True})]
    ranked = todo_cap.most_urgent(rows, count=5)
    assert ranked[0][1]['task'] == 'Sign up for Chess Club'


# --- the second review's probes: none of these may close anything --------

CHESS = SIGN_UP_CHESS
SOCCER = {'item_id': 'a-soc2', 'task': 'Register Jack for Riverside travel soccer',
          'child_name': 'Jack', 'source_email_id': 'srcSoc002',
          'created_at': '2026-09-20 11:00:00'}
ZOO = {'item_id': 'a-zoo', 'task': 'Submit the Bronx Zoo permission form',
       'child_name': '', 'source_email_id': 'srcZoo001',
       'created_at': '2026-09-20 11:00:00'}


@pytest.mark.parametrize('todo,subject,body', [
    (RSVP_PARTY, "Have you responded? Aiden's 10th Birthday Party",
     'Dana is waiting to hear from you.'),
    (CHESS, 'Chess Club', 'Have you signed up for the Chess Club spring '
     'session yet?'),
    (CHESS, 'Chess Club', 'Make sure you are registered for the Chess Club '
     'spring session.'),
    (CHESS, 'Chess Club', 'If you registered for the Chess Club spring '
     'session, you are all set.'),
    (ZOO, 'Bronx Zoo', 'Once your permission form is submitted, your child '
     'can attend the Bronx Zoo field trip.'),
    (ZOO, 'Bronx Zoo', 'Unless your permission form is submitted, your child '
     'will stay at school for the Bronx Zoo trip.'),
    (RSVP_PARTY, "Aiden's 10th birthday party",
     "You're going to love Aiden's 10th birthday party."),
    (CHESS, 'Fwd: Chess Club spring session',
     'You have registered for the Chess Club spring session too?'),
    (SOCCER, 'Riverside travel soccer',
     'Your registration has been received. You have been placed on the '
     'waitlist for Riverside travel soccer.'),
    (SOCCER, 'Riverside travel soccer',
     'Your registration has been submitted for Riverside travel soccer. It '
     'will be reviewed and placement is not guaranteed.'),
    (dict(SOCCER, task='Complete the Riverside travel soccer medical form'),
     'Riverside travel soccer registration', 'Your registration is complete.'),
    (dict(SOCCER, task='Pay the Riverside travel soccer tournament fee'),
     'Riverside travel soccer', 'Thank you for your payment for Riverside '
     'travel soccer registration.'),
    (dict(SOCCER, task='Register Jack for robotics club'), 'Robotics club',
     "You've registered for the robotics club information session."),
    (SOCCER, 'Riverside travel soccer',
     "You've registered Jack for Riverside travel soccer tryouts."),
    (SOCCER, 'Riverside travel soccer',
     'Registration is complete and teams have been formed for Riverside '
     'travel soccer.'),
])
def test_wordings_that_are_not_a_receipt(todo, subject, body):
    email = _email('probe', subject, body, '2026-09-30')
    assert rm.find_done_proof(todo, [email], [], KIDS) is None


@pytest.mark.parametrize('reply', [
    'Yes, got it, thanks!',
    'Yes I received the form.',
    'See you there at drop-off.',
    "I can't make it to the 3pm meeting; can we do 4.",
    'Definitely interested. Send details.',
    'No thank you on the snack sign-up.',
])
def test_a_reply_about_something_else_never_closes_it(reply):
    assert rm.find_done_proof(RSVP_PARTY, [], [_sent(reply)], KIDS,
                              thread_id='thParty') is None


def test_a_reply_sent_before_the_ask_does_not_answer_it():
    asked_ms = 1759330800000  # 3pm the same day
    early = dict(_sent("Yes, we'll be there for Aiden's 10th birthday"),
                 internalDate=str(asked_ms - 7 * 3600 * 1000))
    assert rm.find_done_proof(RSVP_PARTY, [], [early], KIDS,
                              thread_id='thParty', asked_ms=asked_ms) is None


def test_only_her_first_reply_after_the_ask_counts():
    first = dict(_sent('Thanks Dana, will look at the calendar'),
                 internalDate='1759400000000')
    later = dict(_sent("Yes, we'll be there for Aiden's 10th birthday"),
                 internalDate='1759500000000')
    assert rm.find_done_proof(RSVP_PARTY, [], [later, first], KIDS,
                              thread_id='thParty',
                              asked_ms=1759300000000) is None


def test_a_receipt_naming_no_kid_never_closes_one_of_two_siblings():
    jack = {'item_id': 'a-pj', 'task': 'RSVP for the Central Park class picnic',
            'child_name': 'Jack', 'source_email_id': 'srcPicJ01',
            'created_at': '2026-09-20 11:00:00'}
    lucie = dict(jack, item_id='a-pl', child_name='Lucie',
                 source_email_id='srcPicL01')
    receipt = _email('rp', 'Central Park class picnic',
                     'Thanks for your RSVP to the Central Park class picnic.',
                     '2026-09-30')
    out = rm.plan([jack, lucie], [], {}, [], [receipt], children=KIDS)
    assert out['done'] == []


@pytest.mark.parametrize('title', [
    "RSVP to Ian's birthday party",
    'RSVP to birthday party',
    'RSVP to Chelsea Piers party',
])
def test_closing_one_party_never_removes_another_party(title):
    party = dict(RSVP_PARTY, task="RSVP to Aiden's 10th birthday party at "
                                  "Chelsea Piers")
    assert not rm._same_row(party, {'task': title, 'child': 'Jack'}, KIDS)


def test_never_empties_a_letter(auto_close):
    out = _apply(FakeDB([RSVP_PARTY]), {'events': [], 'action_items': [
        {'task': "RSVP to Aiden's 10th birthday party", 'child': 'Jack'}]},
        confirmations=[dict(CONFIRM_PARTY, subject=
                            "You replied Yes to Jack's invite: Aiden's 10th "
                            "Birthday Party")])
    assert len(out['action_items']) == 1
    assert not out.get('_already_done')


@pytest.mark.parametrize('subject', [
    'Reminder: Chess Club spring session starts Tuesday',
    'Only 0 spots left; the Chess Club spring session is now closed',
])
def test_news_about_the_thing_is_not_asked_again(subject):
    email = _email('n', subject, '', '2026-10-01')
    assert rm.find_asked_again(SIGN_UP_CHESS, [email], KIDS) == []


# --- the third review's probes ---------------------------------------------

FALL = {'item_id': 'a-fall', 'task': 'Register Jack for Riverside Fall Soccer',
        'child_name': 'Jack', 'source_email_id': 'srcFall01',
        'created_at': '2026-09-20 11:00:00'}
FALL_FEE = dict(FALL, item_id='a-fee', task='Pay the Riverside Fall Soccer fee')


@pytest.mark.parametrize('todo,subject,body', [
    (FALL, 'Riverside Soccer', 'Thank you for registering Jack for Riverside '
     'Soccer Picture Day.'),
    (FALL, 'Registration confirmed: Riverside Fall Soccer parent meeting',
     'See you Tuesday.'),
    (FALL, 'Riverside Soccer', 'Thank you for registering Jack for Riverside '
     'Soccer Winter Clinic.'),
    (FALL, 'SignUpGenius', 'Thank you for signing up Jack to volunteer as '
     'Riverside Fall Soccer snack parent.'),
    (FALL_FEE, 'Payment received: Riverside Fall Soccer team photos for Jack',
     ''),
    (FALL_FEE, 'Payment received: Riverside Fall Soccer tournament fee', 'Jack'),
    (FALL_FEE, 'Riverside Fall Soccer', 'Your payment has been received for '
     "Jack's Riverside Fall Soccer uniform kit."),
    (SIGN_UP_CHESS, 'Chess Club', 'You successfully registered Jack for '
     'Chess Club fall session.'),
    (FALL_FEE, 'Payment received: Riverside Fall Soccer deposit',
     'Thank you for your payment of $75 toward Jack, Riverside Fall Soccer. '
     'Remaining balance: $150, due Oct 15.'),
    (FALL_FEE, 'Riverside Fall Soccer', 'Payment 1 of 3 received for Jack, '
     'Riverside Fall Soccer. Your next installment will be charged Nov 1.'),
    (FALL_FEE, 'Riverside Fall Soccer', 'Payment received on Sep 28 for Jack, '
     'Riverside Fall Soccer, has been refunded.'),
    (RSVP_PARTY, "Aiden's 10th Birthday Party - time confirmed!",
     "Thank you for responding to Aiden's 10th birthday party! For anyone "
     'still to respond, kindly let us know by Friday.'),
    (dict(SIGN_UP_CHESS, task='Sign up to volunteer for the Bake Sale'),
     'Bake Sale volunteer schedule confirmed', 'Thanks for signing up, '
     'everyone!'),
    (FALL, 'Fwd: Thank you for registering Max for Riverside Fall Soccer',
     'Thank you for registering Max for Riverside Fall Soccer.'),
    (dict(FALL, child_name='', task='Register for Riverside Fall Soccer'),
     'Riverside Fall Soccer', 'Thank you for registering Jack for Riverside '
     'Fall Soccer.'),
    (dict(FALL, task='Register and pay for Riverside Fall Soccer'),
     'Riverside Fall Soccer', 'Thank you for registering Jack for Riverside '
     'Fall Soccer. Payment is collected at the first practice.'),
])
def test_third_review_wrong_closes(todo, subject, body):
    email = _email('probe3', subject, body, '2026-09-30')
    assert rm.find_done_proof(todo, [email], [], KIDS) is None


@pytest.mark.parametrize('reply', [
    "Yes to the playdate Tuesday! We're still figuring out Aiden's 10th "
    "birthday party.",
    "Yes, happy to bring snacks. Still deciding on Aiden's 10th birthday "
    "party.",
    "Yes for Aiden's 10th birthday party, depends on soccer though.",
    "Yes if Jack's fever breaks, we'll come to Aiden's 10th birthday party.",
    "We hope to make it to Aiden's 10th birthday party! Tentatively yes.",
    "Yes! Let's touch base this week about Aiden's 10th birthday party.",
    "Definitely want Jack at Aiden's 10th birthday party, need to talk to "
    "Mark first.",
    "Yes! Will RSVP on Paperless Post for Aiden's 10th birthday party "
    "tonight.",
    "Yes we got the invite to Aiden's 10th birthday party, thanks!",
    "Yes, Jack can bring juice boxes to Aiden's 10th birthday party!",
    "Yes I can drive the carpool to Aiden's 10th birthday party!",
])
def test_third_review_replies_that_are_not_an_answer(reply):
    assert rm.find_done_proof(RSVP_PARTY, [], [_sent(reply)], KIDS,
                              thread_id='thParty',
                              asker='dana@example.com') is None


def test_no_known_asker_means_no_reply_proof():
    assert rm.find_done_proof(
        RSVP_PARTY, [], [_sent("We'll be there for Aiden's 10th birthday")],
        KIDS, thread_id='thParty') is None


@pytest.mark.parametrize('todo,subject,body', [
    (FALL, 'Thank you for registering Jack for Riverside Fall Soccer', ''),
    (FALL_FEE, 'Payment received: Riverside Fall Soccer fee', 'Player: Jack'),
    (dict(FALL_FEE, task='Pay the Fall Soccer fee'),
     'Payment received: Fall Soccer fee', 'Player: Jack'),
    (dict(FALL, task='Register Jack for fall soccer'),
     'Thank you for registering Jack for Fall Soccer', ''),
    (RSVP_PARTY, "Thank you for your RSVP to Aiden's 10th Birthday Party",
     "Don't forget to add it to your calendar."),
    (FALL, 'SignUpGenius: Riverside Fall Soccer', "You've signed up Jack for "
     'Riverside Fall Soccer. You will receive a reminder email 2 days '
     'before.'),
])
def test_real_receipts_still_count(todo, subject, body):
    email = _email('real', subject, body, '2026-09-30')
    assert rm.find_done_proof(todo, [email], [], KIDS)['how'] == 'confirmation'


def test_a_row_with_a_trailing_due_day_is_the_same_row():
    assert rm._same_row(RSVP_PARTY, {
        'task': "RSVP to Aiden's 10th birthday party by Friday",
        'child': 'Jack'}, KIDS)


@pytest.mark.parametrize('subject', [
    'Reminder: please sign up for Chess Club fall session by Friday.',
    'Reminder: payment for Chess Club spring session is due by Friday.',
])
def test_a_reminder_about_a_different_thing_is_not_asked_again(subject):
    email = _email('r3', subject, '', '2026-10-01')
    assert rm.find_asked_again(SIGN_UP_CHESS, [email], KIDS) == []


def test_cannot_attend_is_an_answer_and_a_maybe_is_not():
    import reminder_memory as rm
    for text in ("We cannot attend.", "We can not make it.",
                 "We regretfully decline."):
        assert rm._ANSWER_RE.search(text) and not rm._HEDGE_RE.search(text)
    for text in ("We might not be able to attend.",
                 "If we can, we will; otherwise we cannot attend.",
                 "We'll let you know if we cannot attend."):
        assert (not rm._ANSWER_RE.search(text)
                or rm._HEDGE_RE.search(text)), text
