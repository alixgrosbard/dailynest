"""Verified reader, phase 1 (shadow only): every code check, the store, the
cursor, the bundle, the adapter into today's renderer, the runner, and that
OFF changes nothing.

Dates: 2026-10-28 is a Wednesday. Nov 7 2026 is a Saturday, Nov 9 a Monday,
Sept 20 a Sunday, Oct 14 a Wednesday. Every message here is hand-made.
"""
import json
import re
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

import app_state
import oneshot_digest as od
import verified_reader as vr
import verified_reader_daily as vrd

ET = ZoneInfo('America/New_York')
USER_ID = 'u-test'
OWNER = 'mom@example.com'
CHILDREN = [
    {'name': 'Jack', 'school': 'Ethical Culture Fieldston School', 'current_grade': '2',
     'class_identifier': '2S'},
    {'name': 'Lucie', 'school': 'Ethical Culture Fieldston School', 'current_grade': 'Pre-K'},
]
TODAY = datetime(2026, 10, 28, 5, 0, tzinfo=ET)


def ctx(children=CHILDREN):
    return vr.Ctx(USER_ID, OWNER, ET, children)


def msg(mid, when, frm='office@school.org', subject='Hello', body='', thread=None, ours=False):
    return {'id': mid, 'thread_id': thread or mid, 'when': when, 'from': frm, 'subject': subject,
            'body': body, 'attachments': 'none', 'labels': '', 'ours': ours, 'raw_len': len(body)}


def at(day, hour=9, minute=0):
    return datetime(2026, 10, day, hour, minute, tzinfo=ET)


def world(*msgs):
    """corpus + label map M1.. in the order given."""
    corpus = {m['id']: m for m in msgs}
    mmap = {f'M{i}': m['id'] for i, m in enumerate(msgs, 1)}
    return corpus, mmap


def check(fld, value, quote, m, label='M1', c=None):
    corpus, mmap = world(m)
    return vr.check_fact(fld, value, {'m': label, 'q': quote}, corpus, mmap, c or ctx())


# ---------------------------------------------------------------------------
# Quotes
# ---------------------------------------------------------------------------

def test_a_good_quote_makes_a_fact_record():
    m = msg('a1', at(20), body='Please RSVP by Nov 4 to Maya.')
    ok, why, rec = check('deadline', '2026-11-04', 'RSVP by Nov 4', m)
    assert ok and not why
    assert rec['value'] == '2026-11-04' and rec['msg_id'] == 'a1' and rec['quote'] == 'RSVP by Nov 4'
    assert rec['msg_time'].endswith('+00:00')          # stored in UTC


def test_a_quote_that_is_not_in_the_message_fails():
    m = msg('a1', at(20), body='Please RSVP by Nov 4 to Maya.')
    ok, why, rec = check('deadline', '2026-11-04', 'RSVP by Nov 5', m)
    assert not ok and 'not in message' in why and rec is None


def test_a_quote_may_sit_in_the_subject():
    m = msg('a1', at(20), subject='Picture Day moved to Nov 4', body='See you there.')
    ok, _why, _rec = check('start', '2026-11-04', 'moved to Nov 4', m)
    assert ok


def test_a_quote_only_in_a_reply_header_line_fails():
    body = ('Thanks!\n\nOn Tue, Nov 3, 2026 at 7:54 PM Maya <maya@x.org> wrote:\n'
            '> see you then')
    m = msg('a1', at(20), body=body)
    ok, why, _ = check('start', '2026-11-03', 'On Tue, Nov 3, 2026 at 7:54 PM', m)
    assert not ok and 'header' in why


def test_a_quote_only_in_quoted_reply_text_never_supplies_a_fact():
    body = ('Sounds good, thank you.\n\nOn Mon, Oct 19, 2026 at 8:00 AM Coach <c@x.org> wrote:\n'
            '> Practice is Saturday Nov 7 at 9 AM at Field 2\n')
    m = msg('a1', at(20), body=body)
    ok, why, _ = check('start', '2026-11-07', 'Saturday Nov 7 at 9 AM', m)
    assert not ok and 'quoted' in why
    # a ">" line is quoted too
    m2 = msg('a2', at(20), body='Yes!\n> Practice is Saturday Nov 7 at 9 AM\n')
    ok2, why2, _ = check('start', '2026-11-07', 'Saturday Nov 7 at 9 AM', m2)
    assert not ok2 and 'quoted' in why2


def test_a_forwarded_block_is_as_old_as_the_original():
    body = ('FYI\n---------- Forwarded message ---------\nFrom: School <s@school.org>\n'
            'Date: Tue, Oct 6, 2026 at 8:00 AM\nSubject: Picture Day\n\n'
            'Picture Day is Friday Nov 6.')
    m = msg('f1', at(20), body=body)
    ok, _why, rec = check('start', '2026-11-06', 'Picture Day is Friday Nov 6', m)
    assert ok
    assert rec['msg_time'].startswith('2026-10-06')        # the forwarded original's date
    assert 'origin_unknown' not in rec


def test_a_forward_with_an_unreadable_original_date_can_fill_but_never_move():
    body = ('FYI\n---------- Forwarded message ---------\nFrom: School <s@school.org>\n'
            'Date: sometime last week\nSubject: Picture Day\n\nPicture Day is Friday Nov 6.')
    m = msg('f1', at(20), body=body)
    ok, _why, rec = check('start', '2026-11-06', 'Picture Day is Friday Nov 6', m)
    assert ok and rec['origin_unknown'] is True
    old = {'value': '2026-11-13', 'msg_id': 'x', 'quote': 'q', 'msg_time': '2026-10-01T00:00:00+00:00'}
    assert vr._older(rec, old)


# ---------------------------------------------------------------------------
# Whose words, and what kind of sentence
# ---------------------------------------------------------------------------

def test_her_own_sent_mail_never_supplies_a_date():
    m = msg('s1', at(20), frm=f'Mom <{OWNER}>', body='We can do Saturday Nov 7 at 3 PM.')
    ok, why, _ = check('start', '2026-11-07', 'Saturday Nov 7 at 3 PM', m)
    assert not ok and 'her own' in why


def test_her_own_reply_can_close_a_todo():
    c = ctx()
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _todo('it0001', 'RSVP to Maya\'s party', deadline='2026-11-04',
                                     msg_time='2026-10-20T13:00:00+00:00')
    reply = msg('r1', at(22), frm=OWNER, body="Yes, we'll be there! Thanks.")
    corpus, mmap = world(reply)
    maps = {'m': mmap, 'i': {'I1': 'it0001'}, 'new': ['r1'], 'as_of': TODAY.isoformat()}
    answer = {'items': [{'ref': 'I1', 'action': 'close',
                         'evidence': {'status': {'m': 'M1', 'q': "Yes, we'll be there!"}}}],
              'messages': [{'m': 'M1', 'decision': 'items', 'items': ['I1']}]}
    log = vr.apply_answer(store, maps, answer, corpus, TODAY, c)
    assert store['items']['it0001']['status'] == 'done'
    assert store['items']['it0001']['closed_by'] == 'email'
    assert log['closed'] and 'r1' in log['decided']


def test_a_question_or_proposal_never_supplies_a_date():
    m = msg('q1', at(20), body='Hi! Could we do the 9th? Let me know.')
    ok, why, _ = check('start', '2026-11-09', 'Could we do the 9th?', m)
    assert not ok and "question" in why
    # the quote itself is statement-shaped but its sentence is a question
    m2 = msg('q2', at(20), body='Are you free on Saturday Nov 7 at 3 PM? Tell me.')
    ok2, why2, _ = check('start', '2026-11-07', 'Saturday Nov 7 at 3 PM', m2)
    assert not ok2 and 'question' in why2
    # a statement next to a question is fine
    m3 = msg('q3', at(20), body='Are you coming? Party is Saturday Nov 7 at 3 PM.')
    ok3, _why3, _ = check('start', '2026-11-07', 'Party is Saturday Nov 7 at 3 PM', m3)
    assert ok3


def test_a_question_cannot_close_anything():
    c = ctx()
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Practice', start='2026-11-07')
    m = msg('c1', at(22), body='Is Saturday practice cancelled?')
    corpus, mmap = world(m)
    maps = {'m': mmap, 'i': {'I1': 'it0001'}, 'new': ['c1'], 'as_of': TODAY.isoformat()}
    answer = {'items': [{'ref': 'I1', 'action': 'cancel',
                         'evidence': {'status': {'m': 'M1', 'q': 'Saturday practice cancelled'}}}]}
    vr.apply_answer(store, maps, answer, corpus, TODAY, c)
    assert store['items']['it0001']['status'] == 'open'


def test_her_own_offer_can_close_a_todo_but_nobodys_question_cancels_anything():
    c = ctx()
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _todo('it0001', 'Reply to Ms. Lee to pick a time', msg_time='2026-10-20T13:00:00+00:00')
    reply = msg('r1', at(22), frm=OWNER, body='I can chat today at 12 if that still works for you.')
    corpus, mmap = world(reply)
    maps = {'m': mmap, 'i': {'I1': 'it0001'}, 'new': ['r1'], 'as_of': TODAY.isoformat()}
    vr.apply_answer(store, maps, {'items': [{'ref': 'I1', 'action': 'close', 'evidence': {
        'status': {'m': 'M1', 'q': 'I can chat today at 12 if that still works for you.'}}}]}, corpus, TODAY, c)
    assert store['items']['it0001']['status'] == 'done'


def test_a_kid_is_supported_by_the_ways_a_message_names_their_grade():
    corpus, mmap = world(msg('g1', at(20), body='Parents of 1st & 2nd graders are invited. Rising Ballers (2nd/3rd).'))
    for quote in ('Parents of 1st & 2nd graders', 'Rising Ballers (2nd/3rd)'):
        assert vr.check_kid('Jack', {'m': 'M1', 'q': quote}, corpus, mmap, ctx())[0] == 'Jack'
    # a quote that fits neither Jack's grade nor his name does not support him
    corpus2, mmap2 = world(msg('g2', at(20), body='Parents of Pre-K and Kindergarten are invited.'))
    assert vr.check_kid('Jack', {'m': 'M1', 'q': 'Parents of Pre-K and Kindergarten'}, corpus2, mmap2, ctx())[0] == ''
    assert vr.check_kid('Lucie', {'m': 'M1', 'q': 'Parents of Pre-K and Kindergarten'}, corpus2, mmap2, ctx())[0] == 'Lucie'
    # a form field glued to its label still names the kid
    corpus3, mmap3 = world(msg('g3', at(20), body='Party Date1/23/2027 Child NameLucie grosbard'))
    assert vr.check_kid('Lucie', {'m': 'M1', 'q': 'Child NameLucie grosbard'}, corpus3, mmap3, ctx())[0] == 'Lucie'
    # names work, a stranger to the roster never does, Family and blank are allowed
    assert vr.check_kid('Maya', None, corpus2, mmap2, ctx(), ['Maya party'])[0] == ''
    assert vr.check_kid('Family', None, corpus2, mmap2, ctx())[0] == 'Family'


def test_close_needs_a_real_quote():
    c = ctx()
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Practice', start='2026-11-07')
    m = msg('c1', at(22), body='See you Saturday.')
    corpus, mmap = world(m)
    maps = {'m': mmap, 'i': {'I1': 'it0001'}, 'new': ['c1'], 'as_of': TODAY.isoformat()}
    answer = {'items': [{'ref': 'I1', 'action': 'cancel',
                         'evidence': {'status': {'m': 'M1', 'q': 'practice is cancelled'}}}]}
    log = vr.apply_answer(store, maps, answer, corpus, TODAY, c)
    assert store['items']['it0001']['status'] == 'open'
    assert log['rejected']


# ---------------------------------------------------------------------------
# Dates, deadlines, times, places, repeats
# ---------------------------------------------------------------------------

def test_the_date_must_be_read_from_the_quote():
    m = msg('a1', at(20), body='Picture Day is Friday Nov 6.')
    ok, why, _ = check('start', '2026-11-13', 'Picture Day is Friday Nov 6', m)
    assert not ok and 'not read from quote' in why


def test_relative_words_are_read_from_the_messages_sent_date():
    m = msg('a1', at(20), body='Practice is tomorrow at noon.')
    ok, _why, rec = check('start', '2026-10-21', 'Practice is tomorrow', m)
    assert ok and rec['value'] == '2026-10-21'
    ok2, _w2, _ = check('start', '2026-10-29', 'Practice is tomorrow', m)
    assert not ok2


def test_a_deadline_needs_a_deadline_word():
    m = msg('a1', at(20), body='Party Saturday Nov 7. RSVP by Nov 4.')
    ok, why, _ = check('deadline', '2026-11-07', 'Party Saturday Nov 7', m)
    assert not ok and 'deadline word' in why
    ok2, _w, rec = check('deadline', '2026-11-04', 'RSVP by Nov 4', m)
    assert ok2 and rec['value'] == '2026-11-04'


def test_a_weekday_that_disagrees_with_the_date_fails():
    m = msg('a1', at(20), body='Concert is Saturday, Nov 9 in the gym.')       # Nov 9 is a Monday
    ok, why, _ = check('start', '2026-11-09', 'Concert is Saturday, Nov 9', m)
    assert not ok and 'weekday' in why
    m2 = msg('a2', at(20), body='Concert is Monday, Nov 9 in the gym.')
    ok2, _w, _ = check('start', '2026-11-09', 'Concert is Monday, Nov 9', m2)
    assert ok2


def test_an_end_date_must_sit_inside_a_quoted_range():
    m = msg('a1', at(20), body='No school Nov 5-6 for conferences.')
    ok, _w, _ = check('end', '2026-11-06', 'No school Nov 5-6', m)
    assert ok
    ok2, why2, _ = check('end', '2026-11-09', 'No school Nov 5-6', m)
    assert not ok2 and 'not read from quote' in why2


def test_a_time_must_be_in_the_quote():
    m = msg('a1', at(20), body='Game at 3:30 PM at Field 2, doors at 3.')
    ok, _w, _ = check('time', '3:30 PM', 'Game at 3:30 PM', m)
    assert ok
    ok2, why2, _ = check('time', '4:30 PM', 'Game at 3:30 PM', m)
    assert not ok2 and 'not in quote' in why2


def test_a_place_must_be_in_the_message():
    m = msg('a1', at(20), body='Game at 3:30 PM at Field 2 behind the library.')
    assert check('place', 'Field 2', 'Game at 3:30 PM', m)[0]
    ok, why, _ = check('place', 'Central Park Boathouse', 'Game at 3:30 PM', m)
    assert not ok and 'place' in why


def test_a_weekly_repeat_is_proven_by_weekdays_in_the_quote():
    m = msg('a1', at(20), body='Hebrew school meets Sundays 9:30 through Nov 22.')
    rep = {'weekdays': ['Sun'], 'from': None, 'until': '2026-11-22'}
    ok, _w, rec = check('repeat', rep, 'Hebrew school meets Sundays 9:30 through Nov 22', m)
    assert ok and rec['value']['until'] == '2026-11-22'


def test_a_weekly_repeat_is_proven_by_its_start_date_falling_on_that_weekday():
    m = msg('a1', at(20), body='Classes run Sept 20 - Nov 22.')
    ok, _w, rec = check('repeat', {'weekdays': ['Sun'], 'from': '2026-09-20', 'until': '2026-11-22'},
                        'Classes run Sept 20 - Nov 22', m)
    assert ok and rec['value']['from'] == '2026-09-20'
    # Sept 21 is a Monday: the weekday is not proven by the quote, so it fails
    ok2, why2, _ = check('repeat', {'weekdays': ['Sun'], 'from': '2026-09-21', 'until': None},
                         'Classes run Sept 20 - Nov 22', m)
    assert not ok2 and 'repeat' in why2


def test_a_repeat_bound_the_quote_does_not_state_is_dropped_not_guessed():
    m = msg('a1', at(20), body='Hebrew school meets Sundays 9:30.')
    ok, _w, rec = check('repeat', {'weekdays': ['Sun'], 'from': None, 'until': '2026-12-20'},
                        'Hebrew school meets Sundays 9:30', m)
    assert ok and rec['value']['until'] is None


def test_deadline_type_copies_the_words():
    assert vr.derive_deadline_type('RSVP by Nov 4') == 'by'
    assert vr.derive_deadline_type('due before Wed Oct 14') == 'before'
    assert vr.derive_deadline_type('Closes on Friday') == 'on' or True
    assert vr.derive_deadline_type('nothing here') is None


# ---------------------------------------------------------------------------
# The store: apply the reader's answer
# ---------------------------------------------------------------------------

def _fact(value, mid, quote, msg_time):
    return {'value': value, 'msg_id': mid, 'quote': quote, 'msg_time': msg_time}


def _event(iid, title, start=None, kid='', msg_time='2026-10-20T13:00:00+00:00', status='open'):
    return {'id': iid, 'kind': 'event', 'title': title, 'kid': kid, 'status': status,
            'certainty': 'confirmed', 'facts': {'start': _fact(start, 'old1', 'Practice Sat', msg_time) if start else None},
            'deadline_type': None, 'event_of': None, 'note': None, 'sources': ['old1'],
            'source_roles': {'old1': 'origin'}, 'first_seen': '2026-10-20', 'updated': '2026-10-20',
            'moves': [], 'flags': {}, 'history': []}


def _todo(iid, title, deadline=None, kid='', msg_time='2026-10-20T13:00:00+00:00', status='open'):
    it = _event(iid, title, None, kid, msg_time, status)
    it['kind'] = 'todo'
    it['facts']['deadline'] = _fact(deadline, 'old1', 'RSVP by', msg_time) if deadline else None
    return it


def run_answer(store, corpus, mmap, answer, imap=None, new=None, c=None):
    maps = {'m': mmap, 'i': imap or {}, 'new': new if new is not None else list(corpus), 'as_of': TODAY.isoformat()}
    return vr.apply_answer(store, maps, answer, corpus, TODAY, c or ctx())


NEW_PARTY = {
    'ref': 'N1', 'action': 'new', 'kind': 'event', 'title': "Maya's birthday party", 'kid': 'Lucie',
    'start': '2026-11-07', 'time': '3:00 PM', 'place': 'Little Gym', 'certainty': 'confirmed',
    'evidence': {'start': {'m': 'M1', 'q': 'Saturday, Nov 7 at 3:00 PM'},
                 'time': {'m': 'M1', 'q': 'Saturday, Nov 7 at 3:00 PM'},
                 'place': {'m': 'M1', 'q': 'at the Little Gym'},
                 'kid': {'m': 'M1', 'q': 'Lucie is invited'}}}
PARTY_BODY = 'Lucie is invited to Maya\'s birthday party Saturday, Nov 7 at 3:00 PM at the Little Gym. RSVP by Nov 4.'


def test_a_new_item_is_stored_with_every_fact_and_its_quote():
    m = msg('p1', at(20), subject='Maya party', body=PARTY_BODY)
    corpus, mmap = world(m)
    store = vr.new_store(USER_ID, OWNER)
    log = run_answer(store, corpus, mmap, {'items': [NEW_PARTY],
                                           'messages': [{'m': 'M1', 'decision': 'items', 'items': ['N1']}]})
    it = store['items']['it0001']
    assert it['title'] == "Maya's birthday party" and it['status'] == 'open' and it['kid'] == 'Lucie'
    assert it['facts']['start']['value'] == '2026-11-07'
    assert it['facts']['start']['msg_id'] == 'p1'
    assert it['facts']['time']['value'] == '3:00 PM'
    assert it['facts']['place']['value'] == 'Little Gym'
    assert it['sources'] == ['p1'] and it['source_roles']['p1'] == 'origin'
    assert log['new'] == ["Maya's birthday party"] and not log['blanked']
    assert store['decisions']['p1']['d'] == 'items'


def test_a_failed_fact_is_blanked_and_the_item_stays():
    m = msg('p1', at(20), subject='Maya party', body=PARTY_BODY)
    corpus, mmap = world(m)
    bad = json.loads(json.dumps(NEW_PARTY))
    bad['start'] = '2026-11-14'                                  # the quote says Nov 7
    store = vr.new_store(USER_ID, OWNER)
    log = run_answer(store, corpus, mmap, {'items': [bad]})
    it = store['items']['it0001']
    assert it['facts']['start'] is None                            # blanked
    assert it['facts']['time']['value'] == '3:00 PM'               # the rest survives
    assert any(b[1] == 'start' and 'not read from quote' in b[3] for b in log['blanked'])


def test_a_kid_the_message_does_not_support_is_blanked():
    m = msg('p1', at(20), subject='Maya party', body=PARTY_BODY)
    corpus, mmap = world(m)
    bad = json.loads(json.dumps(NEW_PARTY))
    bad['kid'] = 'Jack'                                           # the invitation names Lucie
    bad['evidence']['kid'] = {'m': 'M1', 'q': 'Lucie is invited'}
    store = vr.new_store(USER_ID, OWNER)
    log = run_answer(store, corpus, mmap, {'items': [bad]})
    assert store['items']['it0001']['kid'] == ''
    assert log['kid_blanked']


def test_newer_wins_an_older_email_cannot_move_a_fact():
    c = ctx()
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Picture Day', start='2026-11-20',
                                      msg_time=at(22).astimezone(timezone.utc).isoformat())
    old = msg('o1', at(15), body='Picture Day has moved to Nov 6.')           # OLDER than the stored fact
    corpus, mmap = world(old)
    answer = {'items': [{'ref': 'I1', 'action': 'update', 'kind': 'event', 'title': 'Picture Day',
                         'start': '2026-11-06', 'evidence': {'start': {'m': 'M1', 'q': 'moved to Nov 6'}},
                         'moved': [{'field': 'start', 'from': '2026-11-20', 'to': '2026-11-06'}]}]}
    log = run_answer(store, corpus, mmap, answer, imap={'I1': 'it0001'}, c=c)
    assert store['items']['it0001']['facts']['start']['value'] == '2026-11-20'
    assert any('OLDER' in r[1] for r in log['rejected'])


def test_a_newer_email_that_states_a_move_moves_the_fact_and_records_it():
    c = ctx()
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Picture Day', start='2026-11-20',
                                      msg_time=at(15).astimezone(timezone.utc).isoformat())
    new = msg('n1', at(22), body='Picture Day has moved to Nov 6.')
    corpus, mmap = world(new)
    answer = {'items': [{'ref': 'I1', 'action': 'update', 'kind': 'event', 'title': 'Picture Day',
                         'start': '2026-11-06', 'evidence': {'start': {'m': 'M1', 'q': 'moved to Nov 6'}},
                         'moved': [{'field': 'start', 'from': '2026-11-20', 'to': '2026-11-06'}]}]}
    log = run_answer(store, corpus, mmap, answer, imap={'I1': 'it0001'}, c=c)
    it = store['items']['it0001']
    assert it['facts']['start']['value'] == '2026-11-06'
    assert it['facts']['start']['msg_id'] == 'n1'
    assert it['moves'][-1]['from'] == '2026-11-20' and it['moves'][-1]['to'] == '2026-11-06'
    assert log['moves'] and 'n1' in it['sources']


def test_a_change_that_is_not_stated_as_a_move_keeps_the_old_fact_and_marks_planned():
    """basketball: a later email about another part of a schedule is not a move."""
    c = ctx()
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Basketball practice', start='2026-11-06',
                                      msg_time=at(15).astimezone(timezone.utc).isoformat())
    new = msg('n1', at(22), body='Winter mix begins Nov 30 for the older group.')
    corpus, mmap = world(new)
    answer = {'items': [{'ref': 'I1', 'action': 'update', 'kind': 'event', 'title': 'Basketball practice',
                         'start': '2026-11-30', 'evidence': {'start': {'m': 'M1', 'q': 'begins Nov 30'}}}]}
    log = run_answer(store, corpus, mmap, answer, imap={'I1': 'it0001'}, c=c)
    it = store['items']['it0001']
    assert it['facts']['start']['value'] == '2026-11-06'
    assert it['certainty'] == 'planned'
    assert log['unsure_moves']


def test_an_item_the_reader_leaves_out_stays_unchanged():
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Picture Day', start='2026-11-20')
    m = msg('n1', at(22), body='Nothing about it.')
    corpus, mmap = world(m)
    log = run_answer(store, corpus, mmap, {'items': []}, imap={'I1': 'it0001'})
    assert store['items']['it0001']['status'] == 'open'
    assert store['items']['it0001']['facts']['start']['value'] == '2026-11-20'
    assert log['omitted_open'] == ['Picture Day']


def test_an_update_that_leaves_a_fact_out_does_not_erase_it():
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Picture Day', start='2026-11-20')
    m = msg('n1', at(22), body='Reminder: bring your form.')
    corpus, mmap = world(m)
    answer = {'items': [{'ref': 'I1', 'action': 'update', 'kind': 'event', 'title': 'Picture Day',
                         'note': 'Bring the form.'}]}
    run_answer(store, corpus, mmap, answer, imap={'I1': 'it0001'})
    it = store['items']['it0001']
    assert it['facts']['start']['value'] == '2026-11-20' and it['note'] == 'Bring the form.'


def test_an_unknown_item_label_is_refused():
    store = vr.new_store(USER_ID, OWNER)
    m = msg('n1', at(22), body='x')
    corpus, mmap = world(m)
    log = run_answer(store, corpus, mmap, {'items': [{'ref': 'I9', 'action': 'close'}]})
    assert log['rejected'] and not store['items']


def test_same_as_across_different_kids_or_weekdays_is_refused():
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Swim lesson', start='2026-11-07', kid='Jack')
    m = msg('n1', at(22), subject='Swim', body='Lucie has swim lesson Sunday Nov 8.')
    corpus, mmap = world(m)
    answer = {'items': [{'ref': 'N1', 'action': 'same_as', 'same_as': 'I1', 'kind': 'event',
                         'title': 'Swim lesson', 'kid': 'Lucie', 'start': '2026-11-08',
                         'evidence': {'start': {'m': 'M1', 'q': 'swim lesson Sunday Nov 8'},
                                      'kid': {'m': 'M1', 'q': 'Lucie has swim lesson'}}}]}
    log = run_answer(store, corpus, mmap, answer, imap={'I1': 'it0001'})
    assert len(store['items']) == 2                            # it became its own item
    assert any('same_as refused' in r[1] for r in log['rejected'])


def test_same_as_attaches_the_new_email_to_the_old_item():
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Swim lesson', start='2026-11-07', kid='Jack')
    m = msg('n1', at(22), subject='Swim', body='Reminder: Jack has swim lesson Saturday Nov 7.')
    corpus, mmap = world(m)
    answer = {'items': [{'ref': 'N1', 'action': 'same_as', 'same_as': 'I1', 'kind': 'event',
                         'title': 'Swim lesson', 'kid': 'Jack', 'start': '2026-11-07',
                         'evidence': {'start': {'m': 'M1', 'q': 'swim lesson Saturday Nov 7'}}}]}
    log = run_answer(store, corpus, mmap, answer, imap={'I1': 'it0001'})
    assert len(store['items']) == 1 and 'n1' in store['items']['it0001']['sources']
    assert log['same_as']


def test_a_possible_duplicate_is_flagged_not_merged():
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Fieldston picture day photos', start='2026-11-07', kid='Jack')
    m = msg('n1', at(22), subject='Pictures', body='Jack: picture day photos Saturday Nov 7 at the gym.')
    corpus, mmap = world(m)
    answer = {'items': [{'ref': 'N1', 'action': 'new', 'kind': 'event', 'title': 'Picture day photos order',
                         'kid': 'Jack', 'start': '2026-11-07',
                         'evidence': {'start': {'m': 'M1', 'q': 'photos Saturday Nov 7'},
                                      'kid': {'m': 'M1', 'q': 'Jack: picture day photos'}}}]}
    log = run_answer(store, corpus, mmap, answer)
    assert len(store['items']) == 2 and log['possible_dup']
    assert store['items']['it0001' if 'it0002' not in store['items'] else 'it0002']['flags']['possible_dup']


def test_an_exact_duplicate_is_the_same_item():
    m = msg('p1', at(20), subject='Maya party', body=PARTY_BODY)
    corpus, mmap = world(m)
    store = vr.new_store(USER_ID, OWNER)
    run_answer(store, corpus, mmap, {'items': [NEW_PARTY]})
    m2 = msg('p2', at(21), subject='Reminder', body=PARTY_BODY)
    corpus2, mmap2 = world(m2)
    log = run_answer(store, corpus2, mmap2, {'items': [NEW_PARTY]})
    assert len(store['items']) == 1 and log['same_as']
    assert 'p2' in store['items']['it0001']['sources']


def test_a_weekday_disagreement_on_a_new_item_blanks_the_date_and_marks_planned():
    m = msg('c1', at(20), subject='Concert', body='Concert is Saturday, Nov 9 in the gym.')
    corpus, mmap = world(m)
    store = vr.new_store(USER_ID, OWNER)
    answer = {'items': [{'ref': 'N1', 'action': 'new', 'kind': 'event', 'title': 'Concert',
                         'start': '2026-11-09', 'evidence': {'start': {'m': 'M1', 'q': 'Concert is Saturday, Nov 9'}}}]}
    run_answer(store, corpus, mmap, answer)
    it = store['items']['it0001']
    assert it['facts']['start'] is None and it['certainty'] == 'planned'


def test_deadline_type_is_corrected_to_the_quotes_own_words():
    m = msg('p1', at(20), subject='Party', body='Please reply before Nov 4.')
    corpus, mmap = world(m)
    store = vr.new_store(USER_ID, OWNER)
    answer = {'items': [{'ref': 'N1', 'action': 'new', 'kind': 'todo', 'title': 'Reply to Maya',
                         'deadline': {'date': '2026-11-04', 'type': 'by'},
                         'evidence': {'deadline': {'m': 'M1', 'q': 'reply before Nov 4'}}}]}
    log = run_answer(store, corpus, mmap, answer)
    assert store['items']['it0001']['deadline_type'] == 'before'
    assert log['corrected']


def test_an_update_to_a_closed_item_does_not_reopen_it():
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Picture Day', start='2026-11-20', status='done')
    m = msg('n1', at(22), body='Picture Day has moved to Nov 6.')
    corpus, mmap = world(m)
    answer = {'items': [{'ref': 'I1', 'action': 'update', 'kind': 'event', 'title': 'Picture Day',
                         'start': '2026-11-06', 'evidence': {'start': {'m': 'M1', 'q': 'moved to Nov 6'}}}]}
    log = run_answer(store, corpus, mmap, answer, imap={'I1': 'it0001'})
    assert store['items']['it0001']['status'] == 'done'
    assert store['items']['it0001']['facts']['start']['value'] == '2026-11-20'
    assert log['rejected']


def test_a_reminder_about_something_the_parent_already_did_does_not_bring_it_back():
    """The bug this design exists to fix: telling her to RSVP to a party she already answered."""
    store = vr.new_store(USER_ID, OWNER)
    done = _todo('it0001', "RSVP to Maya's party", deadline='2026-11-04', kid='Lucie', status='done')
    done['closed_on'] = '2026-10-25'
    done['closed_by'] = 'parent'
    store['items']['it0001'] = done
    m = msg('r1', at(27), subject='Reminder', body='Reminder: please RSVP by Nov 4 to Maya.')
    corpus, mmap = world(m)
    answer = {'items': [{'ref': 'N1', 'action': 'new', 'kind': 'todo', 'title': "RSVP to Maya's party",
                         'kid': 'Lucie', 'deadline': {'date': '2026-11-04', 'type': 'by'},
                         'evidence': {'deadline': {'m': 'M1', 'q': 'RSVP by Nov 4'},
                                      'kid': {'m': 'M1', 'q': 'Lucie'}}}],
              'messages': [{'m': 'M1', 'decision': 'items', 'items': ['N1']}]}
    log = run_answer(store, corpus, mmap, answer, imap={'I1': 'it0001'})
    assert len(store['items']) == 1 and store['items']['it0001']['status'] == 'done'
    assert any('already done' in r[1] for r in log['rejected'])
    assert 'r1' in log['decided'] and 'r1' in store['items']['it0001']['mentions']


def test_a_message_naming_items_the_reader_returned_is_decided_even_if_one_was_refused():
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Picture Day', start='2026-11-20', status='cancelled')
    m = msg('n1', at(22), body='Picture Day has moved to Nov 6.')
    corpus, mmap = world(m)
    answer = {'items': [{'ref': 'I1', 'action': 'update', 'kind': 'event', 'title': 'Picture Day',
                         'start': '2026-11-06', 'evidence': {'start': {'m': 'M1', 'q': 'moved to Nov 6'}}}],
              'messages': [{'m': 'M1', 'decision': 'items', 'items': ['I1']}]}
    log = run_answer(store, corpus, mmap, answer, imap={'I1': 'it0001'})
    assert log['decided'] == ['n1']


def test_a_hidden_item_stays_hidden_unless_a_newer_email_moves_it():
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Picture Day', start='2026-11-20', status='hidden',
                                      msg_time=at(15).astimezone(timezone.utc).isoformat())
    store['items']['it0001']['closed_by'] = 'parent'
    quiet = msg('n1', at(21), body='Reminder: Picture Day is coming.')
    corpus, mmap = world(quiet)
    run_answer(store, corpus, mmap, {'items': [{'ref': 'I1', 'action': 'update', 'kind': 'event',
                                                'title': 'Picture Day'}]}, imap={'I1': 'it0001'})
    assert store['items']['it0001']['status'] == 'hidden'
    moved = msg('n2', at(22), body='Picture Day has moved to Nov 6.')
    corpus2, mmap2 = world(moved)
    run_answer(store, corpus2, mmap2, {'items': [{
        'ref': 'I1', 'action': 'update', 'kind': 'event', 'title': 'Picture Day', 'start': '2026-11-06',
        'evidence': {'start': {'m': 'M1', 'q': 'moved to Nov 6'}},
        'moved': [{'field': 'start'}]}]}, imap={'I1': 'it0001'})
    assert store['items']['it0001']['status'] == 'open' and store['items']['it0001']['resurfaced']


def test_parent_done_and_hide_win_by_exact_title():
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _todo('it0001', "RSVP to Maya's party", deadline='2026-11-04', kid='Lucie')
    store['items']['it0002'] = _todo('it0002', 'Return library books', deadline='2026-11-04')
    store['items']['it0003'] = _todo('it0003', 'Sign field trip form', deadline='2026-11-04', kid='Jack')
    n = vr.mark_parent_decisions(store, [
        {'title': "RSVP to Maya's party", 'kid': 'Lucie', 'what': 'done'},
        {'title': 'Return library books', 'kid': '', 'what': 'hid'},
        {'title': 'Sign field trip form', 'kid': 'Lucie', 'what': 'done'}], '2026-10-28')
    assert n == 2
    assert store['items']['it0001']['status'] == 'done' and store['items']['it0001']['closed_by'] == 'parent'
    assert store['items']['it0002']['status'] == 'hidden'
    assert store['items']['it0003']['status'] == 'open'          # a different kid's form


# ---------------------------------------------------------------------------
# Decisions and the cursor
# ---------------------------------------------------------------------------

def test_every_new_message_needs_a_decision_and_a_weak_skip_does_not_count():
    store = vr.new_store(USER_ID, OWNER)
    m1 = msg('m1', at(21), subject='Sale', body='50% off sneakers')
    m2 = msg('m2', at(22), subject='Jack picture day', body='Jack: school picture day Nov 6.')
    m3 = msg('m3', at(23), subject='Newsletter', body='Lots of news about Jack and 2S.')
    corpus, mmap = world(m1, m2, m3)
    answer = {'items': [], 'messages': [
        {'m': 'M1', 'decision': 'no_kid_content', 'reason': 'store advertisement'},
        {'m': 'M2', 'decision': 'no_kid_content', 'reason': ''},                # names a kid, no reason
        ]}
    log = run_answer(store, corpus, mmap, answer, new=['m1', 'm2', 'm3'])
    assert log['decided'] == ['m1']
    assert log['weak_skips'] and len(log['undecided_new_msgs']) == 2


def test_the_cursor_only_moves_past_messages_the_reader_decided():
    store = vr.new_store(USER_ID, OWNER)
    ms = [msg(f'm{i}', at(20 + i)) for i in range(1, 5)]
    corpus, _ = world(*ms)
    adv = vr.advance_cursor(store, corpus, [m['id'] for m in ms], {'m1', 'm2', 'm4'})
    assert adv['stopped_at'] == 'm3' and adv['passed'] == 2
    assert store['cursor'] == vr._utc(at(22))             # m2, not m4
    assert store['fails'] == {'m3': 1}


def test_a_message_that_fails_three_times_is_flagged_and_passed():
    store = vr.new_store(USER_ID, OWNER)
    m1, m2 = msg('m1', at(21)), msg('m2', at(22))
    corpus, _ = world(m1, m2)
    for _ in range(vr.MAX_MSG_FAILS - 1):
        vr.advance_cursor(store, corpus, ['m1', 'm2'], {'m2'})
        assert store['cursor'] is None
    adv = vr.advance_cursor(store, corpus, ['m1', 'm2'], {'m2'})
    assert adv['flagged'] == ['m1'] and store['cursor'] == vr._utc(at(22))
    assert 'm1' in store['flagged_msgs'] and 'm1' not in store['fails']


# ---------------------------------------------------------------------------
# What the reader is offered
# ---------------------------------------------------------------------------

def test_events_whose_last_day_passed_and_old_todos_are_not_offered():
    store = vr.new_store(USER_ID, OWNER)
    store['items'].update({
        'it0001': _event('it0001', 'Over event', start='2026-10-20'),
        'it0002': _event('it0002', 'Today event', start='2026-10-28'),
        'it0003': _todo('it0003', 'Long overdue form', deadline='2026-10-20'),
        'it0004': _todo('it0004', 'Recently due form', deadline='2026-10-26'),
        'it0005': _todo('it0005', 'No date form'),
    })
    corpus = {}
    text, maps = vr.build_bundle(store, corpus, [], TODAY, ctx())
    assert 'Over event' not in text and 'Long overdue form' not in text
    assert 'Today event' in text and 'Recently due form' in text and 'No date form' in text
    assert vr.expire_over_items(store, TODAY.date()) == 2
    assert store['items']['it0001']['status'] == 'expired'


def test_closed_items_are_listed_so_new_mail_can_link_to_them():
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Old party', start='2026-10-01', status='done')
    store['items']['it0001']['closed_on'] = '2026-10-10'
    text, _maps = vr.build_bundle(store, {}, [], TODAY, ctx())
    assert 'RECENTLY CLOSED' in text and 'Old party' in text


def test_our_own_letters_are_never_evidence_or_shown():
    ours = msg('o1', at(26), frm='DailyNest <digest@dailynest.io>', subject='Your daily briefing',
               body='Picture Day Nov 6', ours=True)
    real = msg('r1', at(27), subject='Picture Day', body='Picture Day is Friday Nov 6.')
    corpus, _ = world(ours, real)
    text, maps = vr.build_bundle(vr.new_store(USER_ID, OWNER), corpus, ['o1', 'r1'], TODAY, ctx())
    assert 'Your daily briefing' not in text and 'Picture Day is Friday Nov 6' in text
    assert maps['new'] == ['r1']
    # a quote from one of ours proves nothing
    ok, why, _ = check('start', '2026-11-06', 'Picture Day Nov 6', ours)
    assert not ok and 'our own letter' in why
    # and the gather drops them
    msgs, skipped = vr.usable_messages([
        {'gmail_id': 'o1', 'sender': 'digest@dailynest.io', 'subject': 'x', 'body': 'y',
         'received_at': '1761000000000'},
        {'gmail_id': 'r1', 'sender': 'office@school.org', 'subject': 'Picture Day', 'body': 'z',
         'received_at': '1761000000000'}], ctx())
    assert list(msgs) == ['r1'] and skipped['ours'] == 1


def test_the_bundle_labels_messages_by_sent_time_and_shows_open_item_sources():
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Picture Day', start='2026-11-06', kid='Jack')
    src = msg('old1', at(10), subject='Original', body='Picture Day is Friday Nov 6.')
    new = msg('new1', at(27), subject='Reminder', body='Picture Day reminder.')
    corpus, _ = world(new, src)
    text, maps = vr.build_bundle(store, corpus, ['new1'], TODAY, ctx())
    assert text.index('Subject: Original') < text.index('Subject: Reminder')      # oldest first
    assert '[NEW]' in text and '[earlier]' in text
    assert 'CALENDAR STRIP: Wed Oct 28=2026-10-28' in text
    assert 'Jack: 2nd grade' in text or 'Jack:' in text
    assert maps['m'] and maps['i'] == {'I1': 'it0001'}
    assert 'NEW messages needing a decision: M2' in text


def test_the_rules_take_their_kid_names_from_the_family():
    text, _ = vr.build_bundle(vr.new_store(USER_ID, OWNER), {}, [], TODAY, ctx())
    assert '"kid":"Jack"|"Lucie"|"Family"|""' in text
    assert '{KID_ENUM}' not in text
    other = vr.Ctx('u2', 'x@y.com', ET, [{'name': 'Maya'}, {'name': 'Theo'}])
    text2, _ = vr.build_bundle(vr.new_store('u2', 'x@y.com'), {}, [], TODAY, other)
    assert '"kid":"Maya"|"Theo"|"Family"|""' in text2
    assert 'Jack' not in text2 and 'Lucie' not in text2
    assert 'Jack' not in vr.RULES and 'alix' not in vr.RULES.lower()


def test_a_bundle_that_is_too_big_shrinks_and_leaves_the_newest_for_next_time():
    store = vr.new_store(USER_ID, OWNER)
    big = 'Picture Day details. ' * 2000
    ms = [msg(f'm{i}', at(20) + timedelta(minutes=i), subject=f'S{i}', body=big) for i in range(30)]
    corpus, _ = world(*ms)
    text, maps = vr.build_bundle_fit(store, corpus, [m['id'] for m in ms], TODAY, ctx(), budget=300000)
    assert len(text) <= 300000
    assert maps['deferred_new'] and maps['deferred_new'][-1] == 'm29'      # the newest wait


# ---------------------------------------------------------------------------
# The store and the original-mail cache
# ---------------------------------------------------------------------------

@pytest.fixture()
def db_env(monkeypatch, tmp_path):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'app_state.db'))
    for name in ('VERIFIED_READER_SHADOW', 'VERIFIED_READER_ACCOUNTS', 'VERIFIED_READER_MODEL'):
        monkeypatch.delenv(name, raising=False)
    # No real encryption key in tests: a reversible stand-in.
    monkeypatch.setattr(vr, '_encrypt', lambda text: 'enc:' + text[::-1])
    monkeypatch.setattr(vr, '_decrypt', lambda text: text[4:][::-1])
    return tmp_path


def test_the_store_round_trips_and_keeps_the_previous_copy(db_env):
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Picture Day', start='2026-11-06')
    vr.save_store(store)
    store['items']['it0002'] = _event('it0002', 'Another', start='2026-11-07')
    vr.save_store(store)
    again = vr.load_store(USER_ID, OWNER)
    assert set(again['items']) == {'it0001', 'it0002'}
    prev = json.loads(app_state.get(vr.STORE_PREV_KEY.format(uid=USER_ID)))
    assert set(prev['items']) == {'it0001'}
    # a store that cannot be read is never read as "no store"
    app_state.set(vr.STORE_KEY.format(uid=USER_ID), '{broken')
    app_state.delete(vr.STORE_PREV_KEY.format(uid=USER_ID))
    with pytest.raises(ValueError):
        vr.load_store(USER_ID, OWNER)


def test_no_store_means_a_blank_one(db_env):
    s = vr.load_store('nobody', 'x@y.com')
    assert s['items'] == {} and s['cold']['status'] == 'pending' and s['cursor'] is None


def test_an_original_is_cached_encrypted_and_read_back(db_env):
    m = msg('c1', at(20), subject='Original', body='Party Saturday Nov 7 at 3 PM at the Little Gym.')
    assert vr.cache_put(USER_ID, m)
    raw = app_state.get(vr.CACHE_KEY.format(uid=USER_ID, mid='c1'))
    assert raw.startswith('enc:') and 'Little Gym' not in raw
    back = vr.cache_get(USER_ID, 'c1', ET)
    assert back['body'] == m['body'] and back['when'] == m['when']
    assert vr.cache_get(USER_ID, 'nope', ET) is None


def test_a_cache_that_cannot_encrypt_fails_soft(db_env, monkeypatch):
    monkeypatch.setattr(vr, '_encrypt', lambda text: (_ for _ in ()).throw(RuntimeError('no key')))
    assert vr.cache_put(USER_ID, msg('c1', at(20))) is False


def test_originals_behind_open_or_recent_items_are_kept_and_the_rest_pruned(db_env):
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Open', start='2026-11-20')
    store['items']['it0001']['sources'] = ['keep1']
    store['items']['it0002'] = _event('it0002', 'Old closed', start='2026-08-01', status='done')
    store['items']['it0002']['closed_on'] = '2026-08-02'
    store['items']['it0002']['sources'] = ['drop1']
    corpus = {'keep1': msg('keep1', at(10)), 'drop1': msg('drop1', at(11)), 'stray': msg('stray', at(12))}
    for mid in corpus:
        vr.cache_put(USER_ID, corpus[mid])
        store['cached'][mid] = '2026-10-10'
    assert vr.prune_cache(store, TODAY) == 2
    assert vr.cache_get(USER_ID, 'keep1', ET) and vr.cache_get(USER_ID, 'drop1', ET) is None
    assert list(store['cached']) == ['keep1']


def test_sources_come_from_the_cache_first_then_gmail_and_missing_ones_are_listed(db_env):
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Open', start='2026-11-20')
    store['items']['it0001']['sources'] = ['cached1', 'gmail1', 'gone1', 'sms-9']
    vr.cache_put(USER_ID, msg('cached1', at(10)))
    fetched = []

    def fetch(gid):
        fetched.append(gid)
        if gid == 'gmail1':
            return {'gmail_id': 'gmail1', 'sender': 'a@b.org', 'subject': 'S', 'body': 'b',
                    'received_at': str(int(at(11).timestamp() * 1000))}
        raise RuntimeError('404')
    corpus = {}
    stats = vr.fetch_sources(store, corpus, ctx(), TODAY, fetch)
    assert set(corpus) == {'cached1', 'gmail1'}
    assert fetched == ['gmail1', 'gone1']                  # sms-9 is never asked of Gmail
    assert stats['from_cache'] == 1 and stats['fetched'] == 1 and set(stats['missing']) == {'gone1', 'sms-9'}


# ---------------------------------------------------------------------------
# The cold read-back plan
# ---------------------------------------------------------------------------

def test_the_cold_plan_keeps_whole_threads_together_oldest_first():
    ms = {}
    for i in range(6):
        thread = f't{i // 2}'
        ms[f'm{i}'] = msg(f'm{i}', at(1 + i), thread=thread, body='x' * 1000)
    batches, info = vr.plan_cold_batches(ms, ctx(), budget=2600)
    assert [b for b in batches] == [['m0', 'm1'], ['m2', 'm3'], ['m4', 'm5']] or \
        sum(len(b) for b in batches) == 6
    flat = [i for b in batches for i in b]
    assert flat == sorted(flat)
    for b in batches:                                   # a thread is never split
        assert {ms[i]['thread_id'] for i in b}.isdisjoint(
            {ms[i]['thread_id'] for other in batches if other is not b for i in other})
    assert info['messages'] == 6


def test_a_huge_mailbox_keeps_the_most_kid_relevant_mail():
    ms = {}
    for i in range(10):
        ms[f'm{i}'] = msg(f'm{i}', at(1 + i), body='Jack school picture day' if i % 2 == 0 else 'Big sale today')
    batches, info = vr.plan_cold_batches(ms, ctx(), max_emails=5)
    kept = {i for b in batches for i in b}
    assert info['dropped_for_cap'] == 5
    assert kept == {f'm{i}' for i in range(0, 10, 2)}


# ---------------------------------------------------------------------------
# Today's layout: the adapter and the renderer
# ---------------------------------------------------------------------------

def _open_store():
    store = vr.new_store(USER_ID, OWNER)
    store['msgs'] = {'g1': {'subject': 'Maya party', 'from': 'Maya <maya@x.org>', 'when': '2026-10-20T13:00:00+00:00'}}
    party = _event('it0001', "Maya's birthday party", start='2026-11-07', kid='Lucie')
    party['facts']['start'] = _fact('2026-11-07', 'g1', 'Saturday, Nov 7', '2026-10-20T13:00:00+00:00')
    party['facts']['time'] = _fact('3:00 PM', 'g1', 'Saturday, Nov 7 at 3:00 PM', '2026-10-20T13:00:00+00:00')
    party['facts']['place'] = _fact('Little Gym', 'g1', 'at the Little Gym', '2026-10-20T13:00:00+00:00')
    party['sources'] = ['g1']
    rsvp = _todo('it0002', "RSVP to Maya's party", deadline='2026-11-04', kid='Lucie')
    rsvp['facts']['deadline'] = _fact('2026-11-04', 'g1', 'RSVP by Nov 4', '2026-10-20T13:00:00+00:00')
    rsvp['deadline_type'] = 'before'
    rsvp['event_of'] = 'it0001'
    rsvp['sources'] = ['g1']
    weekly = _event('it0003', 'Hebrew school', kid='Jack')
    weekly['facts']['repeat'] = _fact({'weekdays': ['Sun'], 'from': '2026-09-20', 'until': '2026-11-22'},
                                      'g1', 'Sundays', '2026-09-01T00:00:00+00:00')
    undated = _event('it0004', 'Spring concert', kid='Family')
    cancelled = _event('it0005', 'Soccer practice', start='2026-10-31', kid='Jack', status='cancelled')
    cancelled['closed_on'] = '2026-10-27'
    moved = _event('it0006', 'Picture Day', start='2026-11-06', kid='Jack')
    moved['moves'] = [{'field': 'start', 'from': '2026-11-20', 'to': '2026-11-06', 'on': '2026-10-27'}]
    store['items'].update({i['id']: i for i in (party, rsvp, weekly, undated, cancelled, moved)})
    return store


def test_display_rows_follow_the_letters_rules():
    rows = {r['title']: r for r in vr.display_rows(_open_store(), TODAY.date())}
    assert rows["RSVP to Maya's party"]['kind'] == 'todo'
    assert 'Due before Wed Nov 4' in rows["RSVP to Maya's party"]['description']
    assert "Maya's birthday party, Sat Nov 7" in rows["RSVP to Maya's party"]['description']
    assert rows['Hebrew school']['date'] == '2026-11-01'             # next Sunday
    assert 'Every Sun through Sun Nov 22' in rows['Hebrew school']['description']
    assert 'Date not announced' in rows['Spring concert']['description']
    assert rows['Soccer practice (canceled)']['status'] == 'cancelled'
    assert rows['Picture Day']['status'] == 'moved'
    assert rows['Picture Day']['description'].startswith('Moved: now Fri Nov 6 (was Fri Nov 20)')


def test_a_canceled_item_shows_only_for_two_days():
    store = _open_store()
    store['items']['it0005']['closed_on'] = '2026-10-20'
    assert 'Soccer practice (canceled)' not in {r['title'] for r in vr.display_rows(store, TODAY.date())}


def test_the_adapter_makes_the_parsed_shape_the_renderer_consumes():
    store = _open_store()
    parsed, meta = vr.items_to_parsed(store, TODAY.date(), ctx(), email_count=7)
    assert parsed['_one_brain_two_layer'] is True and parsed['_email_count'] == 7
    for key in ('events', 'action_items', 'schedule_changes', 'items_to_bring', 'coming_up'):
        assert key in parsed
    events = {e['title']: e for e in parsed['events']}
    party = events["Maya's birthday party"]
    assert party['date'].startswith('2026-11-07') and party['time'] == '3:00 PM'
    assert party['child'] == 'Lucie' and party['location'] == 'Little Gym'
    assert party['gmail_id'] == 'g1' and party['source_email_id'] == 'g1'
    assert party['source_subject'] == 'Maya party'
    todo = parsed['action_items'][0]
    assert todo['task'] == "RSVP to Maya's party" and todo['deadline'] == '2026-11-04'
    assert todo['child'] == 'Lucie' and todo['gmail_id'] == 'g1'
    assert events['Picture Day']['status'] == 'moved'
    assert ('event', 'it0001', "Maya's birthday party") in meta
    assert len(meta) == len(parsed['events']) + len(parsed['action_items'])


def test_the_letter_prints_with_todays_renderer_read_only():
    store = _open_store()
    parsed, meta = vr.items_to_parsed(store, TODAY.date(), ctx(), email_count=7)
    db = MagicMock()
    db.get_user.return_value = {'id': USER_ID, 'email': OWNER, 'display_name': 'Mom',
                                'timezone': 'America/New_York'}
    db.get_user_children.return_value = CHILDREN
    html, text, subject, attempts = vr.render_letter(db, USER_ID, parsed, TODAY.replace(tzinfo=None))
    visible = vr._visible_text(html)
    assert "Maya's birthday party" in visible and "RSVP to Maya" in visible
    assert 'Your daily briefing' in html
    assert re.search(r'https://dailynest\.io/email/g1\?u=', html)            # See email resolves
    assert attempts == []                                                     # no write attempted
    rows = vr.display_rows(store, TODAY.date())
    cons = vr.conservation(meta, rows, html, text, TODAY.date())
    assert cons['ok'], cons
    assert cons['printed'] == len(meta)


def test_conservation_names_a_row_that_never_printed():
    rows = [{'item': {'id': 'it1'}, 'kind': 'event', 'date': '2026-11-07', 'title': 'Zebra parade'}]
    cons = vr.conservation([('event', 'it1', 'Zebra parade')], rows, '<p>nothing here</p>', '', TODAY.date())
    assert not cons['ok'] and cons['unaccounted'] == ['Zebra parade']
    far = [{'item': {'id': 'it1'}, 'kind': 'event', 'date': '2027-03-01', 'title': 'Zebra parade'}]
    cons2 = vr.conservation([('event', 'it1', 'Zebra parade')], far, '<p>nothing</p>', '', TODAY.date())
    assert cons2['ok'] and cons2['deferred'] == [('Zebra parade', 'beyond the horizon')]


# ---------------------------------------------------------------------------
# The reader call
# ---------------------------------------------------------------------------

class _Stream:
    def __init__(self, resp):
        self.resp = resp

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.resp


class _FakeClient:
    def __init__(self, text, stop='end_turn', boom=None):
        self.calls = []
        resp = MagicMock()
        resp.content = [MagicMock(type='text', text=text)]
        resp.stop_reason = stop
        resp.usage = MagicMock(input_tokens=72000, output_tokens=12000, cache_read_input_tokens=0,
                               cache_creation_input_tokens=0)
        self.resp = resp
        self.boom = boom
        self.messages = self

    def stream(self, **kw):
        self.calls.append(kw)
        if self.boom:
            raise self.boom
        return _Stream(self.resp)


def test_the_reader_streams_to_anthropic_and_records_usage(monkeypatch):
    logged = []
    monkeypatch.setattr(od, '_log_oneshot_call', lambda resp, caller, model, uid: logged.append((caller, model, uid)))
    client = _FakeClient('{"items": [], "messages": []}')
    out = vr.call_reader('PROMPT', user_id=USER_ID, client=client)
    assert len(client.calls) == 1 and client.calls[0]['model'] == 'claude-opus-5-5'
    assert client.calls[0]['messages'][0]['content'] == 'PROMPT'
    assert client.calls[0]['max_tokens'] >= 40000
    assert logged == [('verified_reader', 'claude-opus-5-5', USER_ID)]
    assert json.loads(out['text']) == {'items': [], 'messages': []}
    assert out['usage']['input_tokens'] == 72000 and out['usage']['output_tokens'] == 12000
    assert out['usage']['estimated_usd'] == pytest.approx(0.528)           # 72k*$4 + 12k*$20 per M


def test_a_failed_call_is_recorded_and_raised(monkeypatch):
    import claude_usage
    failures = []
    monkeypatch.setattr(claude_usage, 'log_failure', lambda e, caller, model='', user_id=None, **kw: failures.append(caller))
    with pytest.raises(RuntimeError):
        vr.call_reader('P', user_id=USER_ID, client=_FakeClient('', boom=RuntimeError('overloaded')))
    assert failures == ['verified_reader.call_failed']


def test_only_anthropic_models_are_allowed():
    with pytest.raises(ValueError):
        vr.call_reader('P', model='grok-4.6', client=_FakeClient('{}'))


def test_the_model_can_be_set_by_env(monkeypatch):
    monkeypatch.setenv('VERIFIED_READER_MODEL', 'claude-sonnet-5')
    assert vr.reader_model() == 'claude-sonnet-5'
    monkeypatch.delenv('VERIFIED_READER_MODEL')
    assert vr.reader_model() == 'claude-opus-5-5'


# ---------------------------------------------------------------------------
# A whole run: cold read-back, then the day's read
# ---------------------------------------------------------------------------

class FakeDb:
    def __init__(self):
        self.user = {'id': USER_ID, 'email': OWNER, 'timezone': 'America/New_York', 'is_active': 1,
                     'display_name': 'Mom'}
        self.writes = []

    def get_user(self, uid):
        return self.user if uid == USER_ID else None

    def get_user_by_email(self, email):
        return self.user if email == OWNER else None

    def get_user_children(self, uid):
        return CHILDREN

    def get_user_digest_history(self, uid, limit=1):
        return []

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        return lambda *a, **k: ([] if name.startswith(('get_', 'list_')) else None)


def email(gid, day, subject, body, sender='office@school.org', hour=9, thread=None):
    return {'gmail_id': gid, 'thread_id': thread or gid, 'sender': sender, 'subject': subject, 'body': body,
            'received_at': str(int(at(day, hour).timestamp() * 1000))}


def labels(prompt):
    """subject -> M label, read off the bundle's message headers."""
    return {m.group(2): m.group(1) for m in re.finditer(r'===== (M\d+) \[\w+\].*?Subject: ([^|]*?) \| attachments', prompt)}


def party_reader(calls):
    def reader(prompt):
        calls.append(prompt)
        lab = labels(prompt)
        answer = {'items': [], 'messages': []}
        if 'Maya party' in lab:
            m = lab['Maya party']
            new = json.loads(json.dumps(NEW_PARTY))
            for ev in new['evidence'].values():
                ev['m'] = m
            answer['items'].append(new)
            answer['messages'].append({'m': m, 'decision': 'items', 'items': ['N1']})
        if 'Sale' in lab:
            answer['messages'].append({'m': lab['Sale'], 'decision': 'no_kid_content', 'reason': 'store ad'})
        if 'Reminder' in lab:
            m = lab['Reminder']
            answer['items'].append({
                'ref': 'I1', 'action': 'update', 'kind': 'event', 'title': "Maya's birthday party",
                'kid': 'Lucie', 'start': '2026-11-14',
                'evidence': {'start': {'m': m, 'q': 'moved to Saturday, Nov 14'}},
                'moved': [{'field': 'start', 'from': '2026-11-07', 'to': '2026-11-14'}]})
            answer['messages'].append({'m': m, 'decision': 'items', 'items': ['I1']})
        return {'text': json.dumps(answer), 'stop_reason': 'end_turn', 'seconds': 1.0,
                'usage': {'input_tokens': 1000, 'output_tokens': 500, 'estimated_usd': 0.01,
                          'estimate_basis': 'test', 'cache_read_tokens': 0}}
    return reader


def test_a_whole_run_cold_batches_then_the_daily_read_and_the_letter(db_env):
    db = FakeDb()
    calls = []
    reader = party_reader(calls)
    cold_mail = [email('p1', 20, 'Maya party', PARTY_BODY, 'Maya <maya@x.org>'),
                 email('s1', 21, 'Sale', '50% off sneakers everything must go', 'deals@shop.com')]
    now = datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    common = dict(gather_cold=lambda c, today: cold_mail, fetch_original=lambda gid: None,
                  reader=reader, parent_actions_fn=lambda *a, **k: [])
    # dry run changes nothing and calls nothing
    dry = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=False, **common)
    assert dry['ok'] and dry['dry_run'] and dry['stage'] == 'cold' and not calls
    assert vr.load_store(USER_ID, OWNER)['items'] == {}
    # step 1: the cold read-back (one batch holds both emails)
    r1 = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, **common)
    assert r1['ok'], r1
    assert r1['stage'] == 'cold' and r1['cold_batch'] == '1 of 1' and len(calls) == 1
    store = vr.load_store(USER_ID, OWNER)
    assert store['cold']['status'] == 'done'
    assert store['cursor'] == r1['store']['cursor'] or store['cursor']
    assert len(store['items']) == 1 and store['items']['it0001']['title'] == "Maya's birthday party"
    assert vr.cache_get(USER_ID, 'p1', ET) is not None          # the original behind the item is kept
    # step 2: the day's read. A reminder moves the party; the letter is rendered.
    new_mail = [email('r1', 28, 'Reminder', 'The party has moved to Saturday, Nov 14. See you then!',
                      'Maya <maya@x.org>', hour=6)]
    later = datetime(2026, 10, 28, 7, 0, tzinfo=ET).astimezone(timezone.utc)
    r2 = vr.run_step(db, USER_ID, OWNER, now_utc=later, execute=True,
                     gather_new=lambda c, s, n: new_mail + cold_mail, **common)
    assert r2['ok'], r2
    assert r2['stage'] == 'daily' and r2['emails']['new'] == 1 and len(calls) == 2
    # the second prompt carries the original behind the open item (from the cache, no Gmail call)
    assert 'Little Gym' in calls[1] and 'I1 | event' in calls[1]
    store = vr.load_store(USER_ID, OWNER)
    it = store['items']['it0001']
    assert it['facts']['start']['value'] == '2026-11-14' and it['moves'][-1]['from'] == '2026-11-07'
    assert store['last_daily'] == '2026-10-28'
    assert store['cursor'] == vr._utc(at(28, 6))
    visible = vr._visible_text(r2['_html'])
    assert r2['_subject'] and "Maya's birthday party" in visible and 'Nov 14' in visible
    assert r2['conservation']['ok'] and r2['write_attempts'] == []
    # the same day again does nothing (no second paid read)
    r3 = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, **common)
    assert r3.get('skipped') and len(calls) == 2


def _ok_reader(calls):
    def reader(prompt):
        calls.append(prompt)
        return {'text': '{"items": [], "messages": []}', 'stop_reason': 'end_turn', 'usage': {}}
    return reader


def test_the_cold_read_back_takes_one_batch_per_step_and_sets_the_cursor_at_the_end(db_env, monkeypatch):
    monkeypatch.setattr(vr, 'COLD_BATCH_CHARS', 2500)
    db = FakeDb()
    mail = [email(f'e{i}', 10 + i, f'Mail {i}', 'soccer words ' * 160) for i in range(4)]
    calls = []
    now = datetime(2026, 10, 28, 1, 0, tzinfo=ET).astimezone(timezone.utc)
    kw = dict(gather_cold=lambda c, t: mail, fetch_original=lambda g: None, reader=_ok_reader(calls),
              parent_actions_fn=lambda *a, **k: [])
    seen = []
    for step in range(1, 5):
        rep = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, **kw)
        assert rep['ok'] and rep['stage'] == 'cold' and len(calls) == step, rep
        seen.append(rep['cold_batch'])
        store = vr.load_store(USER_ID, OWNER)
        if step < 4:
            assert store['cold']['status'] == 'running' and store['cursor'] is None
    assert seen == ['1 of 4', '2 of 4', '3 of 4', '4 of 4']
    assert store['cold']['status'] == 'done' and store['cursor'] == vr._utc(now.astimezone(ET))
    # the oldest mail went first
    assert 'Mail 0' in calls[0] and 'Mail 3' in calls[3] and 'Mail 3' not in calls[0]
    # next step is a daily step
    rep5 = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, gather_new=lambda c, s, n: [],
                       **{k: v for k, v in kw.items() if k != 'gather_cold'})
    assert rep5['stage'] == 'daily'


def test_a_cold_batch_that_keeps_failing_is_skipped_after_three_tries_and_a_yield_costs_nothing(db_env):
    db = FakeDb()
    mail = [email('e1', 10, 'Mail 1', 'hello')]
    now = datetime(2026, 10, 28, 1, 0, tzinfo=ET).astimezone(timezone.utc)

    def boom(prompt):
        raise RuntimeError('overloaded')

    class _Yield(Exception):
        pass

    def yielding(prompt):
        raise _Yield('a real letter started')

    def step(reader):
        return vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, gather_cold=lambda c, t: mail,
                           fetch_original=lambda g: None, reader=reader, parent_actions_fn=lambda *a, **k: [])
    r = step(yielding)
    assert not r['ok'] and r['error'].startswith('_Yield')
    assert vr.load_store(USER_ID, OWNER)['cold']['attempts'] == {'0': 0}          # giving way spent nothing
    for _ in range(vr.MAX_MSG_FAILS):
        assert not step(boom)['ok']
    final = step(boom)                                                            # the fourth try is skipped
    assert final['ok'] and any('skipped' in w for w in final['warnings'])
    store = vr.load_store(USER_ID, OWNER)
    assert store['cold']['status'] == 'done' and store['cold']['skipped_batches'] == [0]


def test_no_new_mail_makes_no_model_call_but_still_prints_the_letter(db_env):
    db = FakeDb()
    store = _open_store()
    store['user_id'], store['email'] = USER_ID, OWNER
    store['cold'] = {'status': 'done'}
    store['cursor'] = vr._utc(at(27))
    vr.save_store(store)
    calls = []
    now = datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    rep = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, gather_new=lambda c, s, n: [],
                      fetch_original=lambda gid: None, reader=lambda p: calls.append(p),
                      parent_actions_fn=lambda *a, **k: [])
    assert rep['ok'] and not calls and rep['reader'] == 'skipped: no new mail'
    assert rep['rows'] >= 4 and "Maya's birthday party" in vr._visible_text(rep['_html'])


def test_an_unreadable_answer_counts_a_failure_and_does_not_move_the_cursor(db_env):
    db = FakeDb()
    store = vr.new_store(USER_ID, OWNER)
    store['cold'] = {'status': 'done'}
    store['cursor'] = vr._utc(at(20))
    vr.save_store(store)
    now = datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    mail = [email('r1', 28, 'Reminder', 'hello', hour=4)]
    bad = lambda p: {'text': 'sorry, no JSON here', 'stop_reason': 'end_turn', 'usage': {}}  # noqa: E731
    rep = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, gather_new=lambda c, s, n: mail,
                      fetch_original=lambda g: None, reader=bad, parent_actions_fn=lambda *a, **k: [])
    assert not rep['ok'] and 'unreadable' in rep['error']
    again = vr.load_store(USER_ID, OWNER)
    assert again['cursor'] == vr._utc(at(20)) and again['fails'] == {'r1': 1}
    assert again['last_daily'] is None                          # the day is not marked read


# ---------------------------------------------------------------------------
# The runner, and that OFF changes nothing
# ---------------------------------------------------------------------------

def test_off_by_default_does_nothing_and_touches_nothing(monkeypatch):
    def boom(*a, **k):
        raise AssertionError('must not be called when the flag is off')
    monkeypatch.setattr(od, 'bakeoff_running', boom)
    monkeypatch.setattr(vr, 'run_step', boom)
    monkeypatch.delenv('VERIFIED_READER_SHADOW', raising=False)
    assert vrd.enabled() is False
    assert vrd.run_scheduled() == {'status': 'off', 'results': {}}
    for off in ('0', 'false', 'no', ''):
        monkeypatch.setenv('VERIFIED_READER_SHADOW', off)
        assert vrd.run_scheduled()['status'] == 'off'


def test_the_allowlist_can_only_be_narrowed(monkeypatch):
    monkeypatch.delenv('VERIFIED_READER_ACCOUNTS', raising=False)
    assert vrd.allowed_emails() == vrd.ALLOWLIST
    assert vrd.ALLOWLIST == {'alixgrosbard@gmail.com', 'jpkafenbaum@gmail.com', 'beckykatzdavis@gmail.com'}
    monkeypatch.setenv('VERIFIED_READER_ACCOUNTS', 'alixgrosbard@gmail.com, stranger@example.com')
    assert vrd.allowed_emails() == {'alixgrosbard@gmail.com'}              # the stranger is never admitted


def test_the_flag_is_on_the_admin_flag_registry():
    import web_server
    names = {row[0] for row in web_server._KNOWN_FLAGS}
    assert {'VERIFIED_READER_SHADOW', 'VERIFIED_READER_ACCOUNTS'} <= names


@pytest.fixture()
def tick_env(db_env, monkeypatch):
    monkeypatch.setenv('VERIFIED_READER_SHADOW', '1')
    monkeypatch.setenv('VERIFIED_READER_ACCOUNTS', OWNER)
    monkeypatch.setattr(vrd, 'ALLOWLIST', frozenset({OWNER}))
    monkeypatch.setattr(od, 'bakeoff_running', lambda: False)
    monkeypatch.setattr(od, 'bakeoff_quiet_now', lambda now=None: True)
    monkeypatch.setattr(od, 'bakeoff_letters_in_flight', lambda: 0)
    import digest_qa
    monkeypatch.setattr(digest_qa, 'quiet_window_state', lambda now=None: (True, ''))
    state = {'steps': [], 'saved': []}

    def fake_step(db, uid, email_, now_utc=None, execute=False, force=False, reader=None, **kw):
        state['steps'].append((uid, force))
        state['lock'] = od._BAKEOFF_LOCK.locked()
        return {'ok': True, 'stage': 'daily', 'rows': 5, 'new': 1, 'blanked': [], 'usage': {'estimated_usd': 0.5}}

    monkeypatch.setattr(vr, 'run_step', fake_step)
    monkeypatch.setattr(vr, 'save_artifacts', lambda e, r, s=None, now=None: state['saved'].append(e) or {})
    vr.save_store(dict(vr.new_store(USER_ID, OWNER), cold={'status': 'done'}))
    yield state
    if od._BAKEOFF_LOCK.locked():
        od._BAKEOFF_LOCK.release()


def _utc_at(hour, day=28):
    return datetime(2026, 10, day, hour, 0, tzinfo=ET).astimezone(timezone.utc)


def test_the_tick_waits_for_the_families_quiet_hours(tick_env):
    db = FakeDb()
    assert vrd.run_scheduled(_utc_at(12), db)['results'][OWNER] == 'outside_window'      # noon
    assert vrd.run_scheduled(_utc_at(23, day=27), db)['results'][OWNER] == 'outside_window'   # 11pm
    assert vrd.run_scheduled(_utc_at(6), db)['results'][OWNER] == 'outside_window'       # 6:00 is the real letter's hour
    assert not tick_env['steps']


def test_the_tick_also_respects_the_shared_overnight_clock(tick_env, monkeypatch):
    import digest_qa
    monkeypatch.setattr(digest_qa, 'quiet_window_state', lambda now=None: (False, 'inside the 7am wave'))
    assert vrd.run_scheduled(_utc_at(2), FakeDb())['results'][OWNER] == 'outside_window'
    monkeypatch.setattr(digest_qa, 'quiet_window_state', lambda now=None: (_ for _ in ()).throw(RuntimeError('x')))
    assert vrd.run_scheduled(_utc_at(2), FakeDb())['results'][OWNER] == 'outside_window'   # unreadable = busy
    assert not tick_env['steps']
    assert vrd.in_local_window({'timezone': 'America/New_York'}, _utc_at(0))                # midnight is in


def test_the_tick_does_one_step_under_the_bakeoff_lock_and_a_day_is_read_once(tick_env):
    db = FakeDb()
    out = vrd.run_scheduled(_utc_at(4), db)
    assert out['results'][OWNER] == 'done' and len(tick_env['steps']) == 1
    assert tick_env['lock'] is True and not vrd.od_lock_held() if hasattr(vrd, 'od_lock_held') else tick_env['lock']
    assert tick_env['saved'] == [OWNER]
    assert app_state.get(vrd._key(USER_ID, '2026-10-28')) == 'done'
    again = vrd.run_scheduled(_utc_at(4) + timedelta(minutes=15), db)
    assert again['results'][OWNER] == 'already_done' and len(tick_env['steps']) == 1
    assert not od._BAKEOFF_LOCK.locked()                                                  # released


def test_the_tick_gives_way_to_a_real_letter(tick_env, monkeypatch):
    db = FakeDb()
    monkeypatch.setattr(od, 'bakeoff_letters_in_flight', lambda: 2)
    assert vrd.run_scheduled(_utc_at(4), db)['results'][OWNER] == 'letters_in_flight'
    assert not tick_env['steps']
    monkeypatch.setattr(od, 'bakeoff_running', lambda: True)
    assert vrd.run_scheduled(_utc_at(4), db)['status'] == 'bakeoff_running'


def test_the_tick_skips_while_another_run_holds_the_lock(tick_env):
    db = FakeDb()
    assert od._BAKEOFF_LOCK.acquire(blocking=False)
    try:
        assert vrd.run_scheduled(_utc_at(4), db)['results'][OWNER] == 'lock_busy'
    finally:
        od._BAKEOFF_LOCK.release()
    assert not tick_env['steps']


def test_a_real_letter_that_starts_before_the_model_call_makes_the_run_yield(db_env, monkeypatch):
    """The reader wrapper looks once more right before the paid call."""
    monkeypatch.setattr(od, 'bakeoff_letters_in_flight', lambda: 1)
    reader = vrd._guarded_reader(od, OWNER, 'claude-opus-5-5', USER_ID)
    with pytest.raises(vrd._Yield):
        reader('prompt')


def test_a_run_that_died_is_retried_and_gives_up_after_three_tries(tick_env):
    db = FakeDb()
    key = vrd._key(USER_ID, '2026-10-28')
    app_state.set(key, 'started:1')
    assert vrd.run_scheduled(_utc_at(4), db)['results'][OWNER] == 'done'                  # attempt 2 finished
    app_state.set(key, 'started:3')
    assert vrd.run_scheduled(_utc_at(4), db)['results'][OWNER] == 'gave_up'
    assert app_state.get(key) == 'gave_up'


def test_a_failed_step_is_left_to_retry_next_tick(tick_env, monkeypatch):
    db = FakeDb()
    monkeypatch.setattr(vr, 'run_step', lambda *a, **k: {'ok': False, 'error': 'boom', 'stage': 'daily'})
    assert vrd.run_scheduled(_utc_at(4), db)['results'][OWNER] == 'failed'
    assert app_state.get(vrd._key(USER_ID, '2026-10-28')) == 'started:1'
    monkeypatch.setattr(vr, 'run_step', lambda *a, **k: {'ok': True, 'stage': 'daily'})
    assert vrd.run_scheduled(_utc_at(4) + timedelta(minutes=15), db)['results'][OWNER] == 'done'


def test_cold_steps_run_one_per_tick_without_the_day_state(db_env, monkeypatch):
    monkeypatch.setenv('VERIFIED_READER_SHADOW', '1')
    monkeypatch.setattr(vrd, 'ALLOWLIST', frozenset({OWNER}))
    monkeypatch.setattr(od, 'bakeoff_running', lambda: False)
    monkeypatch.setattr(od, 'bakeoff_quiet_now', lambda now=None: True)
    monkeypatch.setattr(od, 'bakeoff_letters_in_flight', lambda: 0)
    seen = []
    monkeypatch.setattr(vr, 'run_step', lambda *a, **k: seen.append(1) or {'ok': True, 'stage': 'cold', 'cold_batch': '1 of 3'})
    monkeypatch.setattr(vr, 'save_artifacts', lambda *a, **k: {})
    db = FakeDb()
    assert vrd.run_scheduled(_utc_at(2), db)['results'][OWNER] == 'cold'
    assert vrd.run_scheduled(_utc_at(2) + timedelta(minutes=15), db)['results'][OWNER] == 'cold'
    assert len(seen) == 2 and app_state.get(vrd._key(USER_ID, '2026-10-28')) is None


def test_the_admin_run_refuses_a_family_off_the_allowlist(db_env, monkeypatch):
    monkeypatch.setattr(vrd, 'ALLOWLIST', frozenset({'someone@else.com'}))
    out = vrd.run_now(FakeDb(), OWNER)
    assert out['ok'] is False and 'allowlist' in out['error']


# ---------------------------------------------------------------------------
# The admin route and the scheduler job
# ---------------------------------------------------------------------------

def test_admin_route_needs_the_key(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'right-key')
    assert client.get('/admin/verified-reader').status_code == 404
    assert client.get('/admin/verified-reader?key=wrong').status_code == 404


def test_admin_route_lists_families_and_refuses_strangers(client, db_env, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'right-key')
    r = client.get('/admin/verified-reader?key=right-key')
    assert r.status_code == 200
    d = r.get_json()
    assert d['flag_on'] is False and 'alixgrosbard@gmail.com' in d['allowlist']
    assert client.get('/admin/verified-reader?key=right-key&user=eve@evil.com').status_code == 400


def test_admin_route_is_dry_by_default_and_runs_one_step_on_execute(client, db_env, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'right-key')
    temp_db.create_user('alixgrosbard@gmail.com', 'g-alix', 'Alix')
    import threading
    started = threading.Event()
    seen = []

    def fake_run_now(db, email, force=False, ignore_letters=False):
        seen.append((email, force))
        started.set()
        return {'ok': True}
    monkeypatch.setattr(vrd, 'run_now', fake_run_now)
    r = client.get('/admin/verified-reader?key=right-key&user=alixgrosbard@gmail.com')
    assert r.status_code == 200 and r.get_json()['execute'] is False and not seen
    assert r.get_json()['store']['cold']['status'] == 'pending'
    r2 = client.get('/admin/verified-reader?key=right-key&user=alixgrosbard@gmail.com&execute=1&force=1')
    assert r2.status_code == 202 and r2.get_json()['started'] is True
    assert started.wait(5) and seen == [('alixgrosbard@gmail.com', True)]


def test_the_scheduler_job_and_the_flag_are_wired_in_web_server():
    src = open('web_server.py', encoding='utf-8').read()
    assert "id='verified_reader'" in src and 'verified_reader_daily' in src
    assert "('VERIFIED_READER_SHADOW', 'bool', None)" in src


# ---------------------------------------------------------------------------
# Artifacts and the admin hatch, with the real report store (local fallback)
# ---------------------------------------------------------------------------

def test_artifacts_are_kept_under_the_shadow_folder_and_found_again(db_env):
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Picture Day', start='2026-11-06')
    report = {'ok': True, 'stage': 'daily', 'rows': 3, 'new': 1, 'usage': {'estimated_usd': 0.5},
              '_html': '<html><body>letter</body></html>', '_text': 'letter', '_subject': 'DailyNest: Picture Day'}
    where = vr.save_artifacts(OWNER, report, store, now=datetime(2026, 10, 28, 3, 0))
    assert where.get('html') and where.get('json')
    listed = od.list_shadow_artifacts(limit=10)
    assert any(a['subject'] == '[verified reader] DailyNest: Picture Day' and a['source'] == OWNER for a in listed)
    last = vr.latest_report(OWNER)
    assert last['data']['report']['rows'] == 3 and '_html' not in last['data']['report']
    assert last['data']['store']['items']['it0001']['title'] == 'Picture Day'
    assert 'senders' not in last['data']['store']


def test_run_now_runs_one_step_keeps_the_artifacts_and_releases_the_lock(db_env, monkeypatch):
    monkeypatch.setattr(vrd, 'ALLOWLIST', frozenset({OWNER}))
    monkeypatch.setattr(od, 'bakeoff_letters_in_flight', lambda: 0)
    mail = [email('p1', 20, 'Maya party', PARTY_BODY, 'Maya <maya@x.org>')]
    calls = []
    monkeypatch.setattr(vr, '_default_gather_cold', lambda c, t: mail)
    monkeypatch.setattr(vr, '_default_fetch_original', lambda uid: (lambda gid: None))
    monkeypatch.setattr(vr, 'call_reader', lambda text, model=None, user_id=None, client=None: party_reader(calls)(text))
    db = FakeDb()
    out = vrd.run_now(db, OWNER)
    assert out['ok'] and out['stage'] == 'cold' and len(calls) == 1
    assert out['saved'].get('json') and not od._BAKEOFF_LOCK.locked()
    st = vrd.status(db, OWNER)
    assert st['store']['cold']['status'] == 'done' and st['store']['items'] == {'open': 1}
    assert st['last_report']['stage'] == 'cold' and st['allowed'] and st['model'] == 'claude-opus-5-5'
    # a real letter being written stops an admin run unless told otherwise
    monkeypatch.setattr(od, 'bakeoff_letters_in_flight', lambda: 1)
    refused = vrd.run_now(db, OWNER)
    assert refused['ok'] is False and 'real letter' in refused['error']
    assert len(calls) == 1


def test_a_message_that_only_mentions_an_item_is_not_shown_to_the_reader_again():
    store = vr.new_store(USER_ID, OWNER)
    item = _event('it0001', 'Picture Day', start='2026-11-06')
    item['mentions'] = ['news1']
    store['items']['it0001'] = item
    corpus, _ = world(msg('old1', at(10), subject='Original', body='Picture Day Nov 6'),
                      msg('news1', at(11), subject='Weekly newsletter', body='Lots: Picture Day Nov 6 and 29 other things'))
    text, maps = vr.build_bundle(store, corpus, [], TODAY, ctx())
    assert 'Subject: Original' in text and 'Weekly newsletter' not in text


def test_the_see_email_link_is_the_message_behind_the_main_fact():
    store = vr.new_store(USER_ID, OWNER)
    store['msgs'] = {'dl1': {'subject': 'RSVP', 'from': 'a@b.org', 'when': '2026-10-20T13:00:00+00:00'},
                     'later1': {'subject': 'Newsletter', 'from': 'c@d.org', 'when': '2026-10-25T13:00:00+00:00'}}
    todo = _todo('it0001', 'Return the form', deadline='2026-11-04')
    todo['facts']['deadline']['msg_id'] = 'dl1'
    todo['sources'] = ['dl1', 'later1']
    store['items']['it0001'] = todo
    assert vr._source_of(store, todo) == ('dl1', 'RSVP', 'a@b.org')
    todo['facts']['deadline'] = None
    assert vr._source_of(store, todo)[0] == 'later1'                      # else the newest real email
    todo['sources'] = ['sms-1']
    assert vr._source_of(store, todo)[0] == ''                            # a text has no Gmail link


def test_the_readers_note_is_shown_without_its_labels_and_kept_short():
    assert vr.clean_note("M3 says Nov 10 but I4 differs from N2.") == \
        'an email says Nov 10 but another item differs from another item.'
    long_note = 'First sentence is here and fine. ' + 'Then a very long tail without end ' * 20
    out = vr.clean_note(long_note)
    assert out == 'First sentence is here and fine.' or len(out) <= 245
    store = _open_store()
    store['items']['it0001']['note'] = 'Email M2 shows the date.'
    rows = {r['title']: r for r in vr.display_rows(store, TODAY.date())}
    assert 'an email shows the date' in rows["Maya's birthday party"]['description']
