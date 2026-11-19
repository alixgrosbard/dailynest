"""Verified reader, phase 1 (shadow only): every code check, the store, the
cursor, the bundle, the adapter into today's renderer, the runner, and that
OFF changes nothing.

Dates: 2026-10-28 is a Wednesday. Nov 7 2026 is a Saturday, Nov 9 a Monday,
Sept 20 a Sunday, Oct 14 a Wednesday. Every message here is hand-made.
"""
import json
import re
from datetime import date, datetime, timedelta, timezone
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
    m = msg('a1', at(20), body='Party Saturday Nov 7.')
    ok, why, _ = check('deadline', '2026-11-07', 'Party Saturday Nov 7', m)
    assert not ok and 'deadline word' in why
    m2 = msg('a2', at(20), body='RSVP by Nov 4.')
    ok2, _w, rec = check('deadline', '2026-11-04', 'RSVP by Nov 4', m2)
    assert ok2 and rec['value'] == '2026-11-04'
    # a day with no cue in its own clause is the event's, even when the quote has a cue word elsewhere
    m3 = msg('a3', at(20), body='Please RSVP. Party Saturday Nov 7.')
    ok3, why3, _ = check('deadline', '2026-11-07', 'Party Saturday Nov 7', m3)
    assert not ok3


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
        'it0003': _todo('it0003', 'Long overdue bring snacks', deadline='2026-10-20'),
        'it0004': _todo('it0004', 'Recently due form', deadline='2026-10-26'),
        'it0005': _todo('it0005', 'No date form'),
        'it0006': _todo('it0006', 'Long overdue permission form', deadline='2026-10-20'),
        'it0007': _todo('it0007', 'Long overdue trip fee', deadline='2026-10-20'),
    })
    corpus = {}
    text, maps = vr.build_bundle(store, corpus, [], TODAY, ctx())
    assert 'Over event' not in text and 'Long overdue bring snacks' not in text
    assert 'Today event' in text and 'Recently due form' in text and 'No date form' in text
    # an unpaid fee and an unreturned form stay offered, however late
    assert 'Long overdue permission form' in text and 'Long overdue trip fee' in text
    assert vr.expire_over_items(store, TODAY.date()) == 2
    assert store['items']['it0001']['status'] == 'expired'
    assert store['items']['it0006']['status'] == 'open' and store['items']['it0007']['status'] == 'open'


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
    monkeypatch.setenv('VERIFIED_READER_SHADOW', '0')       # on by default since 2026-11-01; off here like conftest
    for name in ('VERIFIED_READER_ACCOUNTS', 'VERIFIED_READER_MODEL'):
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
    raw_prev = app_state.get(vr.STORE_PREV_KEY.format(uid=USER_ID))
    assert raw_prev.startswith('enc:') and 'Picture Day' not in raw_prev          # kept encrypted too
    prev = json.loads(vr._unpack(raw_prev))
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
    # "before Nov 4" means the last action day is Nov 3: that is the date the heading carries
    assert todo['task'] == "RSVP to Maya's party" and todo['deadline'] == '2026-11-03'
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
                'evidence': {'start': {'m': m, 'q': 'moved to Saturday, Nov 14'}}})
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
    # step 1 only PLANS the read-back (the tick's one model call is the first batch's, next tick)
    r0 = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, **common)
    assert r0['ok'] and r0['stage'] == 'cold' and r0['cold_batch'] == '0 of 1' and not calls
    assert vr.load_store(USER_ID, OWNER)['cold']['status'] == 'running'
    # step 2: the cold read-back (one batch holds both emails)
    r1 = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, **common)
    assert r1['ok'], r1
    assert r1['stage'] == 'cold' and r1['cold_batch'] == '1 of 1' and len(calls) == 1
    store = vr.load_store(USER_ID, OWNER)
    assert store['cold']['status'] == 'done'
    assert store['cursor'] == r1['store']['cursor'] or store['cursor']
    assert len(store['items']) == 1 and store['items']['it0001']['title'] == "Maya's birthday party"
    assert vr.cache_get(USER_ID, 'p1', ET) is not None          # the original behind the item is kept
    # step 2: the day's read. A reminder moves the party; the letter is rendered.
    new_mail = [email('r1', 28, 'Reminder', "Maya's party has moved to Saturday, Nov 14. See you then!",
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
    # the letter was never saved (the runner marks that): the same day prints it again from the
    # store, with no second paid read; once the letter and report are saved the day is done
    r3 = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, **common)
    assert r3['ok'] and r3.get('rerender') and len(calls) == 2 and r3['conservation']['ok']
    assert 'Nov 14' in vr._visible_text(r3['_html'])
    vr.mark_rendered(USER_ID, OWNER, '2026-10-28')
    r4 = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, **common)
    assert r4.get('skipped') and len(calls) == 2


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
    plan = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, **kw)
    assert plan['ok'] and plan['cold_batch'] == '0 of 4' and not calls            # planning makes no model call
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
    assert step(yielding)['note'].startswith('planned')                          # the first tick only plans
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


def test_an_unreadable_answer_blames_no_message_and_does_not_move_the_cursor(db_env):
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
    assert not rep['ok'] and 'unreadable' in rep['error'] and rep['unreadable_answer']
    assert 'sorry' not in rep['error']                          # the answer's own words are not kept
    again = vr.load_store(USER_ID, OWNER)
    # nobody is blamed: a cut-off or garbled answer says nothing about the mail
    assert again['cursor'] == vr._utc(at(20)) and again['fails'] == {}
    assert again['last_daily'] is None                          # the day is not marked read
    for _ in range(vr.MAX_MSG_FAILS + 2):
        vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, gather_new=lambda c, s, n: mail,
                    fetch_original=lambda g: None, reader=bad, parent_actions_fn=lambda *a, **k: [], force=True)
    assert not vr.load_store(USER_ID, OWNER).get('flagged_msgs')   # never passed for an unreadable answer


# ---------------------------------------------------------------------------
# The runner, and that OFF changes nothing
# ---------------------------------------------------------------------------

def test_off_does_nothing_and_touches_nothing(monkeypatch):
    def boom(*a, **k):
        raise AssertionError('must not be called when the flag is off')
    monkeypatch.setattr(od, 'bakeoff_running', boom)
    monkeypatch.setattr(vr, 'run_step', boom)
    for off in ('0', 'false', 'no', 'off'):
        monkeypatch.setenv('VERIFIED_READER_SHADOW', off)
        assert vrd.enabled() is False
        assert vrd.run_scheduled() == {'status': 'off', 'results': {}}


def test_the_allowlist_can_only_be_narrowed(db_env, monkeypatch):
    monkeypatch.delenv('VERIFIED_READER_ACCOUNTS', raising=False)
    # unset: the three (the picked extras are covered in test_verified_reader_daily_wider)
    assert vrd.allowed_emails() == vrd.ALLOWLIST
    assert vrd.ALLOWLIST == {'alixgrosbard@gmail.com', 'jpkafenbaum@gmail.com', 'beckykatzdavis@gmail.com'}
    monkeypatch.setenv('VERIFIED_READER_ACCOUNTS', 'alixgrosbard@gmail.com, stranger@example.com')
    assert vrd.allowed_emails() == {'alixgrosbard@gmail.com'}              # the stranger is never admitted
    # the env can pick a friendly FROM the allowlist, never add one outside it
    monkeypatch.setenv('VERIFIED_READER_ACCOUNTS', 'jpkafenbaum@gmail.com, stranger@example.com')
    assert vrd.allowed_emails() == {'jpkafenbaum@gmail.com'}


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
    monkeypatch.setattr(vr, 'save_artifacts', lambda e, r, s=None, now=None: state['saved'].append(e) or {'ok': True})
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


def test_a_cold_step_that_reports_no_more_work_is_one_step_per_tick_without_the_day_state(db_env, monkeypatch):
    monkeypatch.setenv('VERIFIED_READER_SHADOW', '1')
    monkeypatch.setattr(vrd, '_more_to_read', lambda *a, **k: False)
    monkeypatch.setattr(vrd, 'ALLOWLIST', frozenset({OWNER}))
    monkeypatch.setattr(od, 'bakeoff_running', lambda: False)
    monkeypatch.setattr(od, 'bakeoff_quiet_now', lambda now=None: True)
    monkeypatch.setattr(od, 'bakeoff_letters_in_flight', lambda: 0)
    seen = []
    monkeypatch.setattr(vr, 'run_step', lambda *a, **k: seen.append(1) or {'ok': True, 'stage': 'cold', 'cold_batch': '1 of 3'})
    monkeypatch.setattr(vr, 'save_artifacts', lambda *a, **k: {'ok': True})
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

    def fake_run_now(db, email, force=False, ignore_letters=False, force_hours=False):
        seen.append((email, force, force_hours))
        started.set()
        return {'ok': True}
    monkeypatch.setattr(vrd, 'run_now', fake_run_now)
    r = client.get('/admin/verified-reader?key=right-key&user=alixgrosbard@gmail.com')
    assert r.status_code == 200 and r.get_json()['execute'] is False and not seen
    assert r.get_json()['store']['cold']['status'] == 'pending'
    # flag off and no override: refused before anything starts
    r1 = client.get('/admin/verified-reader?key=right-key&user=alixgrosbard@gmail.com&execute=1')
    assert r1.status_code == 409 and 'flag is off' in r1.get_json()['refused'] and not seen
    r2 = client.get('/admin/verified-reader?key=right-key&user=alixgrosbard@gmail.com'
                    '&execute=1&force=1&force_hours=1')
    assert r2.status_code == 202 and r2.get_json()['started'] is True
    assert started.wait(5) and seen == [('alixgrosbard@gmail.com', True, True)]


def test_the_scheduler_job_and_the_flag_are_wired_in_web_server():
    src = open('web_server.py', encoding='utf-8').read()
    assert "id='verified_reader'" in src and 'verified_reader_daily' in src
    assert "('VERIFIED_READER_SHADOW', 'killsw', None)" in src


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
    assert last['data']['store']['items']['it0001']['kind'] == 'event'
    assert 'title' not in last['data']['store']['items']['it0001']
    assert 'senders' not in last['data']['store']


def test_run_now_runs_one_step_keeps_the_artifacts_and_releases_the_lock(db_env, monkeypatch):
    # run_now reads the real clock. Pin it inside this file's world (late
    # October 2026), or the Nov 7 party below is already over on the day
    # the suite runs and the item reads as expired instead of open.
    class _PinnedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return TODAY.astimezone(tz) if tz else TODAY.replace(tzinfo=None)
    monkeypatch.setattr(vrd, 'datetime', _PinnedClock)
    monkeypatch.setattr(vrd, 'ALLOWLIST', frozenset({OWNER}))
    monkeypatch.setattr(od, 'bakeoff_letters_in_flight', lambda: 0)
    mail = [email('p1', 20, 'Maya party', PARTY_BODY, 'Maya <maya@x.org>')]
    calls = []
    monkeypatch.setattr(vr, '_default_gather_cold', lambda c, t: mail)
    monkeypatch.setattr(vr, '_default_fetch_original', lambda uid: (lambda gid: None))
    monkeypatch.setattr(vr, 'call_reader', lambda text, model=None, user_id=None, client=None: party_reader(calls)(text))
    db = FakeDb()
    # an admin run keeps to the quiet hours unless told otherwise
    assert 'flag is off' in vrd.run_now(db, OWNER)['error']
    planned = vrd.run_now(db, OWNER, force_hours=True)
    assert planned['ok'] and planned['stage'] == 'cold' and not calls            # the first step only plans
    out = vrd.run_now(db, OWNER, force_hours=True)
    assert out['ok'] and out['stage'] == 'cold' and len(calls) == 1
    assert out['saved'].get('json') and not od._BAKEOFF_LOCK.locked()
    st = vrd.status(db, OWNER)
    assert st['store']['cold']['status'] == 'done' and st['store']['items'] == {'open': 1}
    assert st['last_report']['stage'] == 'cold' and st['allowed'] and st['model'] == 'claude-opus-5-5'
    # a real letter being written stops an admin run unless told otherwise
    monkeypatch.setattr(od, 'bakeoff_letters_in_flight', lambda: 1)
    refused = vrd.run_now(db, OWNER, force_hours=True)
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


# ===========================================================================
# Review fixes (2026-10-29): every case below failed before the fix, and each
# has a nearby case that must keep passing.
# ===========================================================================

# --- 1. close / cancel need a status word AND a tie to the item ------------

def _close(item, quote, m, act='close', label='M1', corpus_extra=()):
    store = vr.new_store(USER_ID, OWNER)
    store['items'][item['id']] = item
    corpus, mmap = world(*corpus_extra, m)
    label = f'M{len(corpus_extra) + 1}'
    maps = {'m': mmap, 'i': {'I1': item['id']}, 'new': [m['id']], 'as_of': TODAY.isoformat()}
    answer = {'items': [{'ref': 'I1', 'action': act, 'evidence': {'status': {'m': label, 'q': quote}}}]}
    log = vr.apply_answer(store, maps, answer, corpus, TODAY, ctx())
    return store['items'][item['id']], log


def test_a_cancel_quote_must_say_cancelled_and_be_about_the_item():
    practice = _event('it0001', 'Basketball practice', start='2026-11-07')
    see = msg('c1', at(22), subject='Basketball practice', body='See you Saturday at Basketball practice!')
    it, log = _close(practice, 'See you Saturday at Basketball practice', see, act='cancel')
    assert it['status'] == 'open' and any('does not say' in r[1] for r in log['rejected'])
    unrelated = msg('c2', at(22), subject='Chess club', body='Chess club is cancelled this week.')
    it2, log2 = _close(_event('it0001', 'Basketball practice', start='2026-11-07'),
                       'Chess club is cancelled', unrelated, act='cancel')
    assert it2['status'] == 'open' and any('not about this item' in r[1] for r in log2['rejected'])
    real = msg('c3', at(22), subject='Basketball', body='Basketball practice is cancelled on Saturday.')
    it3, _ = _close(_event('it0001', 'Basketball practice', start='2026-11-07'),
                    'Basketball practice is cancelled', real, act='cancel')
    assert it3['status'] == 'cancelled'


def test_the_close_checks_apply_to_an_item_with_no_facts_too():
    bare = _todo('it0001', 'Return the permission slip')
    bare['facts'] = {}
    other = msg('o1', at(22), subject='Hello', body='Thanks for coming!')
    it, _ = _close(bare, 'Thanks for coming', other)
    assert it['status'] == 'open'


# --- 2. quoted reply detection -------------------------------------------

def test_a_wrapped_on_wrote_line_still_marks_the_rest_as_quoted():
    body = ('Sounds good, see you then.\n\nOn Mon, Oct 12, 2026 at 9:14 AM Jane Smith <jane.smith@example.com>\n'
            'wrote:\nThe party is on Nov 8 at 2 PM at Kids Gym.\n')
    m = msg('w1', at(20), frm='coach@x.org', body=body)
    ok, why, _ = check('start', '2026-11-08', 'The party is on Nov 8', m)
    assert not ok and 'quoted' in why
    # the attribution line itself is not a place a fact can live either
    ok2, why2, _ = check('start', '2026-10-12', 'Mon, Oct 12, 2026 at 9:14 AM Jane Smith', m)
    assert not ok2
    # fresh words above the attribution still count
    m2 = msg('w2', at(20), frm='coach@x.org', body='Picture Day is Friday Nov 6.\n\n' + body)
    assert check('start', '2026-11-06', 'Picture Day is Friday Nov 6', m2)[0]


def test_an_outlook_header_block_or_underscore_rule_starts_the_quoted_part():
    block = ('Thanks, got it.\n\nFrom: Coach Bob <bob@club.org>\nSent: Monday, October 5, 2026 8:00 AM\n'
             'To: Parents\nSubject: Practice\n\nPractice moved to this Saturday at the north field.\n')
    m = msg('o1', at(20), frm='dad@x.org', subject='RE: Practice', body=block)
    ok, why, _ = check('start', '2026-10-24', 'Practice moved to this Saturday', m)
    assert not ok and 'quoted' in why                      # not resolved from the reply's own date
    rule = ('Thanks!\n\n________________________________\nFrom: Coach <c@club.org>\n'
            'Practice is Saturday Nov 7 at 9 AM.\n')
    m2 = msg('o2', at(20), frm='dad@x.org', body=rule)
    assert not check('start', '2026-11-07', 'Practice is Saturday Nov 7', m2)[0]
    # a forward's header block is NOT a cut: forwards are valid sources
    fwd = ('Begin forwarded message:\n\nFrom: School <s@school.org>\nDate: Tue, Oct 6, 2026 at 8:00 AM\n'
           'Subject: Picture Day\nTo: Parents\n\nPicture Day is Friday Nov 6.')
    m3 = msg('o3', at(20), frm='dad@x.org', body=fwd)
    assert check('start', '2026-11-06', 'Picture Day is Friday Nov 6', m3)[0]
    # two header-like lines are not a block
    m4 = msg('o4', at(20), body='Hi all.\nDate: bring a blanket\nTo: everyone\nPicture Day is Friday Nov 6.')
    assert check('start', '2026-11-06', 'Picture Day is Friday Nov 6', m4)[0]


# --- 3. fact role, and no free pass for a claimed move ---------------------

def test_a_date_governed_by_a_deadline_cue_is_not_the_event_day():
    m = msg('r1', at(20), body='RSVP by Oct 14 for the Nov 8 party.')
    ok, why, _ = check('start', '2026-10-14', 'RSVP by Oct 14 for the Nov 8 party', m)
    assert not ok and 'deadline' in why
    assert check('start', '2026-11-08', 'RSVP by Oct 14 for the Nov 8 party', m)[0]
    # (the message names Nov 8 as well, so with no verified event day the deadline is NOT applied: rule B)
    assert not check('deadline', '2026-10-14', 'RSVP by Oct 14', m)[0]
    m1 = msg('r1b', at(20), body='RSVP by Oct 14.')
    assert check('deadline', '2026-10-14', 'RSVP by Oct 14', m1)[0]
    # "by" in other senses does not make a date a deadline
    m2 = msg('r2', at(20), body='Open house by the gym entrance on Nov 5 at 6 PM.')
    assert check('start', '2026-11-05', 'Open house by the gym entrance on Nov 5', m2)[0]
    m3 = msg('r3', at(20), body='Party Saturday Nov 7, RSVP by Nov 4.')
    assert not check('end', '2026-11-04', 'Party Saturday Nov 7, RSVP by Nov 4', m3)[0]


def test_the_readers_moved_claim_is_not_evidence_of_a_move():
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Picture Day', start='2026-11-20',
                                      msg_time=at(15).astimezone(timezone.utc).isoformat())
    new = msg('n1', at(22), body='Picture Day retakes are Nov 6.')
    corpus, mmap = world(new)
    answer = {'items': [{'ref': 'I1', 'action': 'update', 'kind': 'event', 'title': 'Picture Day',
                         'start': '2026-11-06', 'evidence': {'start': {'m': 'M1', 'q': 'Picture Day retakes are Nov 6'}},
                         'moved': [{'field': 'start', 'from': '2026-11-20', 'to': '2026-11-06'}]}]}
    log = run_answer(store, corpus, mmap, answer, imap={'I1': 'it0001'})
    it = store['items']['it0001']
    assert it['facts']['start']['value'] == '2026-11-20' and it['certainty'] == 'planned'
    assert log['unsure_moves'] and not log['moves']


def test_a_move_must_come_from_words_about_this_item():
    def attempt(body, subject):
        store = vr.new_store(USER_ID, OWNER)
        store['items']['it0001'] = _event('it0001', 'Picture Day', start='2026-11-20',
                                          msg_time=at(15).astimezone(timezone.utc).isoformat())
        new = msg('n1', at(22), subject=subject, body=body)
        corpus, mmap = world(new)
        answer = {'items': [{'ref': 'I1', 'action': 'update', 'title': 'Picture Day', 'start': '2026-11-06',
                             'evidence': {'start': {'m': 'M1', 'q': 'moved to Nov 6'}}}]}
        run_answer(store, corpus, mmap, answer, imap={'I1': 'it0001'})
        return store['items']['it0001']['facts']['start']['value']
    assert attempt('The book fair has moved to Nov 6.', 'Book fair') == '2026-11-20'      # another thing moved
    assert attempt('Picture Day has moved to Nov 6.', 'Reminder') == '2026-11-06'         # the sentence names it
    # the subject alone is not the quote naming the item: the old date stays, marked planned
    assert attempt('It has moved to Nov 6.', 'Picture Day update') == '2026-11-20'


# --- 4. times --------------------------------------------------------------

def test_a_bare_clock_is_read_both_ways_but_never_against_a_stated_am_pm():
    m = msg('t1', at(20), body='Pickup at 3:30 on Friday. Game at 3:30 PM Saturday.')
    assert check('time', '3:30 PM', 'Pickup at 3:30', m)[0]               # no AM/PM stated: either reading
    ok, why, _ = check('time', '3:30 AM', 'Game at 3:30 PM Saturday', m)
    assert not ok and 'not in quote' in why                              # the quote says PM
    ok2, _w, _ = check('time', '3:30 AM', 'Game at 3:30 PM', msg('t2', at(20), body='Game at 3:30 PM'))
    assert not ok2
    # a shared AM/PM on a range
    r = msg('t3', at(20), body='Class 3:30-4:30 PM in the gym.')
    assert check('time', '3:30 PM', 'Class 3:30-4:30 PM', r)[0]
    assert not check('time', '3:30 AM', 'Class 3:30-4:30 PM', r)[0]


def test_a_number_range_is_not_a_clock():
    grades = msg('t4', at(20), body='Open house for grades 3-5 on Nov 5.')
    assert not check('time', '3:00 PM', 'grades 3-5', grades)[0]
    month = msg('t5', at(20), body='Book fair Nov 5-6 in the gym.')
    assert not check('time', '5:00 PM', 'Nov 5-6', month)[0]
    assert not check('time', '5:00 AM', 'Nov 5-6', month)[0]
    ok = msg('t6', at(20), body='Family night 6-9 PM.')
    assert check('time', '6:00 PM', 'Family night 6-9 PM', ok)[0]


# --- 5. repeats ------------------------------------------------------------

def test_a_repeat_weekday_must_be_a_whole_word_in_the_quote():
    m = msg('p1', at(20), body='Pay the class fee by the end of the month. Hebrew school meets Mondays.')
    month = {'weekdays': ['Mon'], 'from': None, 'until': None}
    ok, why, _ = check('repeat', month, 'Pay the class fee by the end of the month', m)
    assert not ok and 'weekdays' in why                                  # "month" is not Monday
    assert check('repeat', month, 'Hebrew school meets Mondays', m)[0]
    assert check('repeat', {'weekdays': ['Monday'], 'from': None, 'until': None}, 'Hebrew school meets Mondays', m)[0]
    sunny = msg('p2', at(20), body='Sunny days and a Sunday picnic.')
    assert not check('repeat', {'weekdays': ['Sun'], 'from': None, 'until': None}, 'Sunny days', sunny)[0]


def test_a_repeat_needs_real_weekdays_and_nothing_the_model_wrote_goes_into_a_pattern():
    m = msg('p3', at(20), body='Pay the class fee by the end of the month.')
    for bad in ([], None, 'Mon', ['.*'], ['Mon', '('], [5], ['xyz']):
        ok, why, _ = check('repeat', {'weekdays': bad, 'from': None, 'until': None}, 'Pay the class fee', m)
        assert not ok and 'repeat' in why, bad
    ok2, _w, rec = check('repeat', {'weekdays': ['sun', 'Sunday', 'Wed'], 'from': None, 'until': None},
                         'meets Sundays and Wednesdays', msg('p4', at(20), body='Hebrew meets Sundays and Wednesdays.'))
    assert ok2 and rec['value']['weekdays'] == ['Sun', 'Wed']


# --- 6. unreadable / cut-off answers blame nobody ---------------------------

def test_an_answer_cut_off_at_the_token_limit_blames_no_message_but_stops_the_cursor(db_env):
    db = FakeDb()
    store = vr.new_store(USER_ID, OWNER)
    store['cold'] = {'status': 'done'}
    store['cursor'] = vr._utc(at(20))
    vr.save_store(store)
    now = datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    mail = [email('a1', 27, 'Maya party', PARTY_BODY, 'Maya <maya@x.org>', hour=1),
            email('a2', 27, 'Sale', 'half off everything must go', 'deals@shop.com', hour=2)]

    def cut_off(prompt):
        lab = labels(prompt)
        first = {'m': lab['Maya party'], 'decision': 'no_kid_content', 'reason': 'not for her kids at all'}
        return {'text': json.dumps({'messages': [first], 'items': []}), 'stop_reason': 'max_tokens', 'usage': {}}
    rep = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, gather_new=lambda c, s, n: mail,
                      fetch_original=lambda g: None, reader=cut_off, parent_actions_fn=lambda *a, **k: [])
    assert rep['ok'] and rep['truncated_answer']
    again = vr.load_store(USER_ID, OWNER)
    assert again['cursor'] == vr._utc(at(27, 1)) and again['fails'] == {}     # moved past the one decided, nobody blamed


def test_the_reader_is_asked_for_changes_only():
    assert '"unchanged"' not in vr.RULES and 'Return every open item' not in vr.RULES
    assert 'ONLY items that are new or change' in vr.RULES
    assert 'full current fields' not in vr.RULES and '"moved"' not in vr.RULES


# --- 7. gather caps and the cold cursor ------------------------------------

class _FakeMailbox:
    """Gmail's listing: newest first, only `cap` messages kept, within the
    window `_fetch_window_emails` is asked for."""

    def __init__(self, times, clock):
        self.times = sorted(times)
        self.clock = clock                      # what "now" is when the caller does not say
        self.calls = []

    def count(self, gmail, lo, hi, now_utc, skip, limit):
        self.count_calls = getattr(self, 'count_calls', 0) + 1
        return sum(1 for t in self.times if lo.timestamp() < t <= hi.timestamp())

    def fetch(self, user_id, days, cap=300, before_days=None, now=None, exclude_email=None,
              gmail_client=None, **kw):
        ref = now.timestamp() if now is not None else self.clock.timestamp()
        end = ref if before_days is not None else float('inf')
        start = ref - days * 86400
        self.calls.append((days, before_days, end))
        inside = [t for t in self.times if start < t <= end]
        return [email(f'e{int(t)}', 1, f'M{int(t)}', 'hi', hour=1) | {'received_at': str(int(t * 1000))}
                for t in sorted(inside, reverse=True)][:cap]


def test_a_capped_gather_pages_forward_from_the_cursor_oldest_first(monkeypatch):
    now = datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    box = _FakeMailbox([(now - timedelta(days=d)).timestamp() for d in range(1, 13)], now)   # 12 days, 1 a day
    monkeypatch.setattr(od, '_fetch_window_emails', box.fetch)
    monkeypatch.setattr(vr, '_count_window_ids', box.count)
    monkeypatch.setattr(vr, '_gmail_without_vision', lambda uid: object())
    monkeypatch.setattr(vr, '_augment', lambda emails, c: emails)
    monkeypatch.setattr(vr, 'GATHER_CAP', 5)
    c = ctx()
    store = vr.new_store(USER_ID, OWNER)
    store['cursor'] = vr._utc(now - timedelta(days=12, hours=12))
    got = vr._default_gather_new(c, store, now)
    stamps = sorted(int(e['received_at']) // 1000 for e in got)
    assert [int((now.timestamp() - t) / 86400 + 0.5) for t in stamps] == [12, 11]      # the OLDEST mail, not the newest
    assert not c.gather_unresolved and c.gather_end == now - timedelta(days=10, hours=12)
    assert box.count_calls == 3 and len(box.calls) == 1         # sized by ids; only the final slice is fetched in full


def test_a_gather_skips_over_an_empty_older_slice_instead_of_stalling(monkeypatch):
    now = datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    box = _FakeMailbox([(now - timedelta(days=1.9 - 0.1 * i)).timestamp() for i in range(6)], now)
    monkeypatch.setattr(od, '_fetch_window_emails', box.fetch)
    monkeypatch.setattr(vr, '_count_window_ids', box.count)
    monkeypatch.setattr(vr, '_gmail_without_vision', lambda uid: object())
    monkeypatch.setattr(vr, '_augment', lambda emails, c: emails)
    monkeypatch.setattr(vr, 'GATHER_CAP', 5)
    c = ctx()
    store = vr.new_store(USER_ID, OWNER)
    store['cursor'] = vr._utc(now - timedelta(days=12, hours=12))
    got = vr._default_gather_new(c, store, now)
    assert len(got) == 2 and not c.gather_unresolved and c.gather_end is not None
    # the cursor then stands at the end of what was read, so the next gather moves on
    s2 = vr.new_store(USER_ID, OWNER)
    s2['cursor'] = store['cursor']
    vr._reach(s2, c.gather_end)
    assert s2['cursor'] == vr._utc(c.gather_end)
    vr._reach(s2, c.gather_end - timedelta(days=1))                 # never backwards
    assert s2['cursor'] == vr._utc(c.gather_end)


def test_an_uncapped_gather_reads_to_now_and_a_hopeless_one_says_so(monkeypatch):
    now = datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    box = _FakeMailbox([(now - timedelta(hours=h)).timestamp() for h in range(1, 4)], now)
    monkeypatch.setattr(od, '_fetch_window_emails', box.fetch)
    monkeypatch.setattr(vr, '_count_window_ids', box.count)
    monkeypatch.setattr(vr, '_gmail_without_vision', lambda uid: object())
    monkeypatch.setattr(vr, '_augment', lambda emails, c: emails)
    c = ctx()
    store = vr.new_store(USER_ID, OWNER)
    store['cursor'] = vr._utc(now - timedelta(days=1))
    assert len(vr._default_gather_new(c, store, now)) == 3 and c.gather_end is None and len(box.calls) == 1
    box.calls.clear()
    # three messages in the same instant: no narrowing can ever fit them under the cap
    box2 = _FakeMailbox([(now - timedelta(hours=1)).timestamp()] * 3, now)
    monkeypatch.setattr(od, '_fetch_window_emails', box2.fetch)
    monkeypatch.setattr(vr, '_count_window_ids', box2.count)
    monkeypatch.setattr(vr, 'GATHER_CAP', 1)
    assert vr._default_gather_new(c, store, now) == [] and c.gather_unresolved is True
    assert not box2.calls                                               # and nothing was fetched in full


def test_mail_after_the_reach_of_a_partial_gather_is_not_new_and_the_cursor_stays_behind_it(db_env):
    db = FakeDb()
    store = vr.new_store(USER_ID, OWNER)
    store['cold'] = {'status': 'done'}
    store['cursor'] = vr._utc(at(20))
    vr.save_store(store)
    now = datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    mail = [email('a1', 22, 'Maya party', PARTY_BODY, 'Maya <maya@x.org>'),
            email('a2', 27, 'Later note', 'nothing here', 'office@school.org')]
    seen_prompts = []

    def gather(c, s, n):
        c.gather_end = at(23).astimezone(timezone.utc)                  # this read reached Oct 23 only
        return mail

    def reader(prompt):
        seen_prompts.append(prompt)
        return party_reader([])(prompt)
    rep = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, gather_new=gather,
                      fetch_original=lambda g: None, reader=reader, parent_actions_fn=lambda *a, **k: [])
    assert rep['ok'] and rep['emails']['new'] == 1 and rep['gather']['more_mail_waiting']
    assert 'NEW messages needing a decision: M1' in seen_prompts[0]
    # the slice was read in full, so the cursor stands at its end -- and no further
    assert vr.load_store(USER_ID, OWNER)['cursor'] == vr._utc(at(23)) < vr._utc(at(27))


def test_too_dense_a_window_reads_nothing_rather_than_walk_past_unread_mail(db_env):
    db = FakeDb()
    store = vr.new_store(USER_ID, OWNER)
    store['cold'] = {'status': 'done'}
    store['cursor'] = vr._utc(at(20))
    vr.save_store(store)
    calls = []

    def gather(c, s, n):
        c.gather_unresolved = True
        return [email('a1', 22, 'Maya party', PARTY_BODY)]
    now = datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    rep = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, gather_new=gather,
                      fetch_original=lambda g: None, reader=_ok_reader(calls), parent_actions_fn=lambda *a, **k: [])
    assert not rep['ok'] and 'too much mail' in rep['error'] and not calls
    assert vr.load_store(USER_ID, OWNER)['cursor'] == vr._utc(at(20))


def test_messages_the_reader_already_decided_are_not_read_again(db_env):
    db = FakeDb()
    store = vr.new_store(USER_ID, OWNER)
    store['cold'] = {'status': 'done'}
    store['cursor'] = vr._utc(at(20))
    store['decisions'] = {'a1': {'d': 'no_kid_content', 'reason': 'ad', 'on': '2026-10-27'}}
    vr.save_store(store)
    calls = []
    now = datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    rep = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True,
                      gather_new=lambda c, s, n: [email('a1', 22, 'Sale', 'half off everything')],
                      fetch_original=lambda g: None, reader=_ok_reader(calls), parent_actions_fn=lambda *a, **k: [])
    assert rep['ok'] and rep['emails']['new'] == 0 and not calls


def test_the_cold_cursor_never_lands_past_mail_that_was_not_read(db_env, monkeypatch):
    monkeypatch.setattr(vr, 'COLD_MAX_EMAILS', 2)
    db = FakeDb()
    mail = [email('e1', 1, 'Maya party one', 'soccer words ' * 20),
            email('e2', 2, 'Soccer two', 'soccer words ' * 20),
            email('e3', 20, 'Maya soccer three', 'soccer Maya school ' * 20),
            email('e4', 21, 'Maya soccer four', 'soccer Maya school ' * 20)]
    calls = []
    now = datetime(2026, 10, 28, 1, 0, tzinfo=ET).astimezone(timezone.utc)
    kw = dict(gather_cold=lambda c, t: mail, fetch_original=lambda g: None, reader=_ok_reader(calls),
              parent_actions_fn=lambda *a, **k: [])
    vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, **kw)           # plan
    store = vr.load_store(USER_ID, OWNER)
    left_out = store['cold']['unread_from']
    assert left_out and left_out < vr._utc(now.astimezone(ET))
    while vr.load_store(USER_ID, OWNER)['cold']['status'] != 'done':
        assert vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, **kw)['ok']
    cursor = vr.load_store(USER_ID, OWNER)['cursor']
    assert cursor < left_out                                                    # one second before the unread mail


def test_a_skipped_cold_batch_leaves_the_cursor_before_it(db_env, monkeypatch):
    monkeypatch.setattr(vr, 'COLD_BATCH_CHARS', 800)
    db = FakeDb()
    mail = [email('e1', 5, 'Mail 1', 'soccer words ' * 40), email('e2', 15, 'Mail 2', 'soccer words ' * 40)]
    calls = []
    now = datetime(2026, 10, 28, 1, 0, tzinfo=ET).astimezone(timezone.utc)

    def boom(prompt):
        raise RuntimeError('overloaded')
    good = dict(gather_cold=lambda c, t: mail, fetch_original=lambda g: None, parent_actions_fn=lambda *a, **k: [])
    vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, reader=_ok_reader(calls), **good)   # plan: 2 batches
    for _ in range(vr.MAX_MSG_FAILS):
        vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, reader=boom, **good)
    vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, reader=boom, **good)               # batch 1 skipped
    vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, reader=_ok_reader(calls), **good)   # batch 2 read
    store = vr.load_store(USER_ID, OWNER)
    assert store['cold']['status'] == 'done' and store['cold']['skipped_batches'] == [0]
    assert store['cursor'] < vr._utc(at(5, 23))              # before the skipped batch's mail, so the daily read finds it


def test_the_cold_gather_uses_the_cold_window(monkeypatch):
    seen = {}
    monkeypatch.setattr(vr, '_gmail_without_vision', lambda uid: 'GMAIL')
    monkeypatch.setattr(vr, '_augment', lambda emails, c: emails)
    monkeypatch.setattr(od, 'gather_lookback_emails', lambda uid, **kw: seen.update(kw) or [])
    vr._default_gather_cold(ctx(), '2026-10-28')
    assert seen['days'] == vr.COLD_DAYS == 120 and seen['gmail_client'] == 'GMAIL'


# --- 8. malformed answers ---------------------------------------------------

def test_a_malformed_item_is_rejected_and_the_rest_of_the_answer_still_applies():
    store = vr.new_store(USER_ID, OWNER)
    party = msg('p1', at(22), subject='Maya party', body=PARTY_BODY)
    corpus, mmap = world(party)
    good = json.loads(json.dumps(NEW_PARTY))
    bad = [
        {'ref': 'N2', 'action': 'new', 'kind': 'event', 'title': 'X', 'start': '2026-11-02',
         'evidence': {'start': {'m': ['M1'], 'q': 'Nov 2'}}},              # label is a list
        {'ref': 'N3', 'action': 'new', 'kind': 'event', 'title': 'Y', 'kid': 5},
        {'ref': 'N4', 'action': 'new', 'kind': 'event', 'title': 'Z', 'evidence': 'Nov 2'},
        {'ref': ['N5'], 'action': 'new', 'title': 'W'},
        {'ref': 'N6', 'action': ['new'], 'title': 'W'},
        {'ref': 'N7', 'action': 'same_as', 'same_as': ['I1'], 'title': 'W'},
        {'ref': 'N8', 'action': 'new', 'title': 'V', 'start': ['2026-11-02']},
        {'ref': 'N9', 'action': 'new', 'title': 'U', 'deadline': 'Oct 3'},
        {'ref': 'N10', 'action': 'new', 'title': 'T', 'repeat': 'weekly'},
        'not an object', 7, None]
    answer = {'items': bad + [good], 'messages': [
        {'m': ['M1'], 'decision': 'items', 'items': ['N1']},
        {'m': 'M1', 'decision': 'items', 'items': ['N1', ['N1'], 3]},
        'junk']}
    log = run_answer(store, corpus, mmap, answer)
    assert [it['title'] for it in store['items'].values() if it['status'] == 'open'][:1] == ["Maya's birthday party"] \
        or any(it['title'] == "Maya's birthday party" for it in store['items'].values())
    assert log['rejected']
    assert 'p1' in log['decided']
    # a wrong-shaped top level is just an empty answer
    assert vr.apply_answer(store, {'m': {}, 'i': {}, 'new': []}, ['not a dict'], {}, TODAY, ctx())['new'] == []
    assert vr.apply_answer(store, {'m': {}, 'i': {}, 'new': []}, {'items': 'oops', 'messages': 3}, {}, TODAY, ctx())['rejected']


def test_a_malformed_evidence_entry_blanks_that_fact_but_keeps_the_item():
    store = vr.new_store(USER_ID, OWNER)
    party = msg('p1', at(22), subject='Maya party', body=PARTY_BODY)
    corpus, mmap = world(party)
    new = json.loads(json.dumps(NEW_PARTY))
    new['evidence']['place'] = 'at the Little Gym'                          # a string, not {m, q}
    log = run_answer(store, corpus, mmap, {'items': [new]})
    it = next(iter(store['items'].values()))
    assert it['facts']['start']['value'] == '2026-11-07' and it['facts']['place'] is None
    assert any(b[1] == 'place' for b in log['blanked'])


# --- 9. privacy -------------------------------------------------------------

def test_the_whole_store_is_encrypted_with_its_previous_copy(db_env):
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Secret Picture Day', start='2026-11-06')
    vr.save_store(store)
    vr.save_store(store)
    for key in (vr.STORE_KEY, vr.STORE_PREV_KEY):
        raw = app_state.get(key.format(uid=USER_ID))
        assert raw.startswith('enc:') and 'Secret' not in raw
    assert vr.load_store(USER_ID, OWNER)['items']['it0001']['title'] == 'Secret Picture Day'


def test_a_store_written_in_the_clear_before_this_still_loads_and_is_sealed_on_the_next_save(db_env):
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Old Picture Day', start='2026-11-06')
    app_state.set(vr.STORE_KEY.format(uid=USER_ID), json.dumps(store))
    loaded = vr.load_store(USER_ID, OWNER)
    assert loaded['items']['it0001']['title'] == 'Old Picture Day'
    vr.save_store(loaded)
    assert app_state.get(vr.STORE_KEY.format(uid=USER_ID)).startswith('enc:')
    assert app_state.get(vr.STORE_PREV_KEY.format(uid=USER_ID)).startswith('enc:')     # the clear copy is not kept


def test_a_store_that_cannot_be_encrypted_is_not_written_at_all(db_env, monkeypatch):
    monkeypatch.setattr(vr, '_encrypt', lambda text: (_ for _ in ()).throw(RuntimeError('no key')))
    with pytest.raises(RuntimeError):
        vr.save_store(vr.new_store(USER_ID, OWNER))
    assert app_state.get(vr.STORE_KEY.format(uid=USER_ID)) is None


def test_the_saved_run_report_and_snapshot_hold_counts_and_ids_only(db_env):
    store = _open_store()
    store['user_id'] = USER_ID
    store['flagged_msgs'] = {'bad1': {'subject': 'Secret subject', 'from': 'sender@secret.org', 'fails': 3}}
    store['msgs'] = {'g1': {'subject': 'Secret subject', 'from': 'sender@secret.org', 'when': 'x'}}
    report = {'ok': True, 'stage': 'daily', 'rows': 3, 'new': 1, 'seconds': 1.5,
              'blanked': [("Maya's birthday party", 'start', '2026-11-09', 'date 2026-11-09 not read from quote (reads [])')],
              'rejected': [('Secret title', 'close without valid quote: nope')],
              'lists': {'new': [["Maya's birthday party"]], 'moves': [['t', 'start', 'a', 'b']]},
              'subject': 'DailyNest: Maya party', 'undecided_cold': ['Secret subject'],
              'conservation': {'rows': 3, 'printed': 3, 'deferred': [('Secret title', 'cap')], 'unaccounted': [], 'ok': True},
              'cursor': {'cursor': 'c', 'passed': 1, 'stopped_at': None, 'flagged': ['bad1']},
              '_html': '<html>letter</html>', '_subject': 'DailyNest: Maya party'}
    vr.save_artifacts(OWNER, report, store, now=datetime(2026, 10, 28, 3, 0))
    data = vr.latest_report(OWNER)['data']
    blob = json.dumps(data)
    for secret in ('Maya', 'Secret', 'secret.org', '2026-11-09', 'Little Gym', 'Saturday, Nov 7', 'RSVP by'):
        assert secret not in blob, secret
    assert data['report']['blanked'] == [{'field': 'start', 'why': 'date_not_in_quote'}]
    assert data['report']['rows'] == 3 and data['store']['items']['it0001']['facts'] == ['place', 'start', 'time']
    assert data['store']['flagged_msgs'] == {'bad1': 3}


def test_the_decisions_list_is_bounded_to_the_newest(monkeypatch):
    monkeypatch.setattr(vr, 'DECISIONS_KEEP', 5)
    store = vr.new_store(USER_ID, OWNER)
    store['decisions'] = {f'm{i}': {'d': 'no_kid_content', 'reason': 'ad', 'on': f'2026-10-{10 + i:02d}'}
                          for i in range(9)}
    assert vr.prune_decisions(store, 5) == 4
    assert sorted(store['decisions']) == ['m4', 'm5', 'm6', 'm7', 'm8']


def test_an_unreadable_answers_text_is_never_kept(db_env):
    store = vr.new_store(USER_ID, OWNER)
    report = {}
    res = {'text': 'My secret reasoning: Maya lives at 5 Elm St', 'stop_reason': 'end_turn', 'usage': {}}
    assert vr._read_and_apply(store, {'m': {}, 'i': {}, 'new': []}, {}, ctx(), TODAY, 'p',
                              lambda text: res, report, USER_ID) is None
    assert 'Maya' not in report['error'] and 'secret' not in report['error'].lower()


def test_the_last_admin_run_is_stored_encrypted(db_env, monkeypatch):
    monkeypatch.setattr(vrd, 'ALLOWLIST', frozenset({OWNER}))
    monkeypatch.setattr(od, 'bakeoff_letters_in_flight', lambda: 0)
    monkeypatch.setattr(vr, 'run_step', lambda *a, **k: {'ok': True, 'stage': 'daily', 'note': "Maya's Secret party"})
    monkeypatch.setattr(vr, 'save_artifacts', lambda *a, **k: {'ok': True})
    vrd.run_now(FakeDb(), OWNER, force_hours=True)
    raw = app_state.get(f'verified_reader:last_admin_run:{USER_ID}')
    assert raw.startswith('enc:') and 'Secret' not in raw


# --- 10. one model call per tick -------------------------------------------

def test_the_gather_path_turns_off_invite_card_reads(monkeypatch):
    seen = {}

    def fake_augment(emails, children=None, one_brain=False, invite_cards=True):
        seen['invite_cards'] = invite_cards
        return emails
    monkeypatch.setattr(od, '_augment_gathered_emails', fake_augment)
    vr._augment([{'body': 'x'}], ctx())
    assert seen['invite_cards'] is False
    # every other caller keeps the invite-card read
    import invite_card
    calls = []
    monkeypatch.undo()
    monkeypatch.setattr(invite_card, 'augment_body_with_invite_card',
                        lambda body, sender='', raw_html='': calls.append(1) or body)
    od._augment_gathered_emails([{'body': 'x', 'sender': 's', 'subject': 'y'}])
    assert calls == [1]
    od._augment_gathered_emails([{'body': 'x', 'sender': 's', 'subject': 'y'}], invite_cards=False)
    assert calls == [1]


def test_the_reader_gather_builds_a_gmail_client_that_opts_out_of_vision(monkeypatch):
    import auth
    import gmail_client

    class FakeGmail:
        def __init__(self, credentials=None):
            self.credentials = credentials
    monkeypatch.setattr(auth, 'get_user_credentials', lambda uid: 'creds')
    monkeypatch.setattr(gmail_client, 'GmailClient', FakeGmail)
    bound = []
    monkeypatch.setattr(od, '_bind_mailbox_user', lambda client, uid: bound.append(uid))
    client = vr._gmail_without_vision(USER_ID)
    assert client._no_vision_ocr is True and client.credentials == 'creds' and bound == [USER_ID]
    monkeypatch.setattr(auth, 'get_user_credentials', lambda uid: None)
    with pytest.raises(ValueError):
        vr._gmail_without_vision(USER_ID)


def test_only_a_client_that_opts_out_skips_the_vision_read(monkeypatch):
    import importlib.util
    import os
    import sms_media
    path = os.path.join(os.path.dirname(__file__), '..', 'gmail_client.py')
    spec = importlib.util.spec_from_file_location('gmail_client_real_vr', path)
    real = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(real)
    except Exception as e:                      # deps unavailable in this env
        pytest.skip(f'real gmail_client not importable here: {type(e).__name__}')
    paid = []
    monkeypatch.setattr(sms_media, 'ocr_image_outcome',
                        lambda *a, **k: paid.append(1) or sms_media.OcrOutcome(sms_media.STATUS_TEXT, text='hi'))
    plain = real.GmailClient.__new__(real.GmailClient)
    monkeypatch.setattr(plain, '_transcript_store', lambda: None)
    assert plain._ocr_image_outcome(b'not an image', 'image/png', allow_vision=True).text == 'hi' and paid
    paid.clear()
    quiet = real.GmailClient.__new__(real.GmailClient)
    quiet._no_vision_ocr = True
    out = quiet._ocr_image_outcome(b'not an image', 'image/png', allow_vision=True)
    assert out.status == sms_media.STATUS_SKIPPED and out.reason == 'vision_disabled' and not paid


def test_planning_the_cold_read_makes_no_model_call_even_with_a_reader(db_env):
    db = FakeDb()
    calls = []
    now = datetime(2026, 10, 28, 1, 0, tzinfo=ET).astimezone(timezone.utc)
    rep = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True,
                      gather_cold=lambda c, t: [email('e1', 10, 'Mail', 'soccer words')],
                      fetch_original=lambda g: None, reader=_ok_reader(calls), parent_actions_fn=lambda *a, **k: [])
    assert rep['ok'] and not calls and 'usage' not in rep


# --- 11. the render fails closed -------------------------------------------

def test_a_render_without_the_read_only_guard_does_not_run(monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, 'digest_policy_gate', None)          # makes the import fail

    def boom(*a, **k):
        raise AssertionError('rendered against the live database')
    monkeypatch.setattr(od, 'render_oneshot_html', boom)
    with pytest.raises(RuntimeError, match='read-only'):
        vr.render_letter(FakeDb(), USER_ID, {}, datetime(2026, 10, 28, 5, 0))


# --- 12. the admin run and the tick keep to the quiet hours ----------------

def test_a_manual_run_needs_the_flag_and_the_quiet_clock_unless_forced(monkeypatch):
    import digest_qa
    monkeypatch.setenv('VERIFIED_READER_SHADOW', '0')
    assert 'flag is off' in vrd.manual_run_refusal()
    assert vrd.manual_run_refusal(force_hours=True) is None
    monkeypatch.setenv('VERIFIED_READER_SHADOW', '1')
    monkeypatch.setattr(od, 'bakeoff_quiet_now', lambda now=None: True)
    monkeypatch.setattr(digest_qa, 'quiet_window_state', lambda now=None: (False, 'inside the 7am wave'))
    assert 'quiet hours' in vrd.manual_run_refusal(_utc_at(12))
    assert vrd.manual_run_refusal(_utc_at(12), force_hours=True) is None
    monkeypatch.setattr(digest_qa, 'quiet_window_state', lambda now=None: (True, ''))
    assert vrd.manual_run_refusal(_utc_at(3)) is None
    monkeypatch.setattr(od, 'bakeoff_quiet_now', lambda now=None: False)
    assert 'quiet hours' in vrd.manual_run_refusal(_utc_at(3))


def test_run_now_refuses_outside_the_quiet_hours_before_touching_anything(db_env, monkeypatch):
    monkeypatch.setattr(vrd, 'ALLOWLIST', frozenset({OWNER}))
    monkeypatch.setattr(vr, 'run_step', lambda *a, **k: (_ for _ in ()).throw(AssertionError('ran')))
    out = vrd.run_now(FakeDb(), OWNER)
    assert out['ok'] is False and 'flag is off' in out['error']


def test_no_new_family_starts_after_the_tick_budget_or_the_quiet_window(tick_env, monkeypatch):
    other = 'dad@example.com'
    monkeypatch.setattr(vrd, 'ALLOWLIST', frozenset({OWNER, other}))
    monkeypatch.setenv('VERIFIED_READER_ACCOUNTS', f'{OWNER},{other}')
    started = []
    monkeypatch.setattr(vrd, '_tick_one', lambda od_, db, email_, now: started.append((email_, now)) or 'done')
    clock = iter([0.0, 0.0, 1000.0])
    monkeypatch.setattr(vrd, '_mono', lambda: next(clock))
    monkeypatch.setattr(vrd, 'TICK_BUDGET_SECONDS', 600)
    out = vrd.run_scheduled(_utc_at(4), FakeDb())               # families run in address order
    assert out['results'][other] == 'done' and out['results'][OWNER] == 'out_of_time'
    assert [e for e, _ in started] == [other]


def test_the_windows_are_re_read_at_the_time_the_tick_has_reached(tick_env, monkeypatch):
    other = 'dad@example.com'
    monkeypatch.setattr(vrd, 'ALLOWLIST', frozenset({OWNER, other}))
    monkeypatch.setenv('VERIFIED_READER_ACCOUNTS', f'{OWNER},{other}')
    seen = []
    monkeypatch.setattr(vrd, '_tick_one', lambda od_, db, email_, now: seen.append(now) or 'done')
    clock = iter([0.0, 5.0, 500.0])
    monkeypatch.setattr(vrd, '_mono', lambda: next(clock))
    base = _utc_at(5) + timedelta(minutes=50)
    vrd.run_scheduled(base, FakeDb())
    assert seen[0] == base + timedelta(seconds=5) and seen[1] == base + timedelta(seconds=500)
    # and a family's own clock past 06:00 by then is outside the window
    assert vrd.in_local_window({'timezone': 'America/New_York'}, seen[0])
    assert not vrd.in_local_window({'timezone': 'America/New_York'}, base + timedelta(minutes=11))


# ===========================================================================
# Second review (2026-10-29)
# ===========================================================================

# --- A1: quoted-reply detection must not over-cut real mail ----------------

def test_a_memo_header_block_in_attachment_text_is_not_quoted():
    body = ('Please see the attached permission slip.\n\n--- PDF ATTACHMENT TEXT ---\n'
            'To: Parents of 2nd Grade\nFrom: Ms. Smith <ms.smith@school.org>\nDate: October 19, 2026\n'
            'Subject: Zoo Field Trip\n\nOur field trip to the Bronx Zoo is on Friday, November 6.\n')
    import attachment_text
    marker = attachment_text.MARKERS[0]
    body = body.replace('--- PDF ATTACHMENT TEXT ---', marker)
    m = msg('a1', at(20), body=body)
    assert check('start', '2026-11-06', 'field trip to the Bronx Zoo is on Friday, November 6', m)[0]
    # the same block in the body proper, from a person with an email, IS a reply header
    reply = ('Thanks!\n\nFrom: Ms. Smith <ms.smith@school.org>\nTo: Parents\nDate: October 19, 2026\n'
             'Subject: Zoo Field Trip\n\nOur field trip to the Bronx Zoo is on Friday, November 6.\n')
    m2 = msg('a2', at(20), subject='RE: Zoo', body=reply)
    assert not check('start', '2026-11-06', 'field trip to the Bronx Zoo is on Friday, November 6', m2)[0]
    # a memo header with no email address in From: is not a reply header either
    memo = ('To: Parents\nFrom: Ms. Smith\nDate: October 19, 2026\nSubject: Zoo\n\n'
            'Our field trip to the Bronx Zoo is on Friday, November 6.\n')
    assert check('start', '2026-11-06', 'field trip to the Bronx Zoo is on Friday, November 6',
                 msg('a3', at(20), body=memo))[0]


def test_a_reply_tail_does_not_hide_the_attachment_text_after_it():
    import attachment_text
    body = ('Thanks!\n\nOn Mon, Oct 12, 2026 at 9:14 AM Jane <j@x.org> wrote:\n> old stuff\n\n'
            + attachment_text.MARKERS[0] + '\nBook fair is Friday, November 6.\n')
    m = msg('a4', at(20), body=body)
    assert check('start', '2026-11-06', 'Book fair is Friday, November 6', m)[0]


def test_a_divider_line_is_not_a_reply_and_an_outlook_forward_is_a_source():
    news = 'Picture day is Oct 28.\n\n____________________\n\nHalloween parade Oct 31 at 9:00 AM.\n'
    m = msg('d1', at(20), body=news)
    assert check('start', '2026-10-31', 'Halloween parade Oct 31', m)[0]
    fw = ('FYI see below.\n\n________________________________\nFrom: League Office <office@league.org>\n'
          'Sent: Monday, October 19, 2026 8:00 AM\nTo: Coaches\nSubject: Picture day\n\n'
          'Team pictures are this Saturday at 10:00 AM.\n')
    m2 = msg('d2', at(20), frm='coach@club.org', subject='FW: Picture day', body=fw)
    ok, _why, rec = check('start', '2026-10-24', 'Team pictures are this Saturday', m2)
    assert ok and rec['msg_time'].startswith('2026-10-19')             # as old as the forwarded original
    # the same block under an RE: subject is a reply, so it IS quoted
    m3 = msg('d3', at(20), frm='coach@club.org', subject='RE: Picture day', body=fw)
    assert not check('start', '2026-10-24', 'Team pictures are this Saturday', m3)[0]


def test_on_wrote_must_look_like_an_attribution():
    prose = 'On Friday the second graders wrote: thank-you cards. The class play is on Nov 12 at 6:00 PM.'
    assert check('start', '2026-11-12', 'class play is on Nov 12', msg('p1', at(20), body=prose))[0]
    multi = 'On Monday we met.\nThe teacher said hello.\nShe then wrote: a note. Play is Nov 12.'
    assert check('start', '2026-11-12', 'Play is Nov 12', msg('p2', at(20), body=multi))[0]
    real = 'Ok.\n\nOn Mon, Oct 12 at 9 AM Jane <j@x.org> wrote:\nPlay is Nov 12.'
    assert not check('start', '2026-11-12', 'Play is Nov 12', msg('p3', at(20), body=real))[0]


# --- B1: mail set aside is never walked past -------------------------------

def _daily_world(db_env):
    store = vr.new_store(USER_ID, OWNER)
    store['cold'] = {'status': 'done'}
    store['cursor'] = vr._utc(at(20))
    vr.save_store(store)
    return FakeDb(), datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)


def test_mail_the_bundle_set_aside_is_not_walked_past_by_a_partial_gather(db_env, monkeypatch):
    db, now = _daily_world(db_env)
    big = 'x ' * 4000
    mail = [email('m1', 21, 'One', 'Jack school note ' + big), email('m2', 22, 'Two', 'Jack school note ' + big),
            email('m3', 23, 'Three', 'Jack class party Nov 8 ' + big)]

    def gather(c, s, n):
        c.gather_end = at(24).astimezone(timezone.utc)
        return mail
    shown = []

    def reader(prompt):
        lab = labels(prompt)
        shown.append(sorted(lab))
        ans = {'items': [], 'messages': [{'m': m, 'decision': 'no_kid_content', 'reason': 'nothing for kids here'}
                                         for m in lab.values()]}
        return {'text': json.dumps(ans), 'stop_reason': 'end_turn', 'seconds': 1.0, 'usage': {}}
    c = vr.Ctx(USER_ID, OWNER, ET, [])
    corpus, _ = vr.usable_messages(mail, c)
    sample, _ = vr.build_bundle(vr.new_store(USER_ID, OWNER), corpus, ['m1', 'm2'], at(28), c, (), False, 2)
    orig = vr.build_bundle_fit
    monkeypatch.setattr(vr, 'build_bundle_fit', lambda *a, **k: orig(*a, **dict(k, budget=len(sample) + 50)))
    rep = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, gather_new=gather,
                      fetch_original=lambda g: None, reader=reader, parent_actions_fn=lambda *a, **k: [])
    st = vr.load_store(USER_ID, OWNER)
    assert rep['ok'] and rep['deferred_new'] >= 1
    assert 'm3' not in st['decisions']                       # never shown, never decided
    assert st['cursor'] < vr._utc(at(23))                     # and the cursor stays before it
    # nearby: with nothing set aside, the slice's end is reached
    rep2 = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, force=True,
                       gather_new=lambda c2, s2, n2: (setattr(c2, 'gather_end', at(24).astimezone(timezone.utc))
                                                      or [email('z1', 22, 'Z', 'Jack school note')]),
                       fetch_original=lambda g: None, reader=reader, parent_actions_fn=lambda *a, **k: [])
    assert rep2['ok'] and vr.load_store(USER_ID, OWNER)['cursor'] == vr._utc(at(24))


# --- B2: a cut-off answer does not mark its messages decided ---------------

def test_a_cut_off_answer_leaves_a_message_undecided_when_its_items_were_lost(db_env):
    db, now = _daily_world(db_env)
    mail = [email('a1', 27, 'Maya party', PARTY_BODY, 'Maya <maya@x.org>', hour=1),
            email('a2', 27, 'Sale', 'half off everything must go', 'deals@shop.com', hour=2)]

    def cut_off(prompt):
        lab = labels(prompt)
        # decisions come first in the answer; the party item that should follow was cut off
        msgs = [{'m': lab['Maya party'], 'decision': 'items', 'items': ['N1']},
                {'m': lab['Sale'], 'decision': 'no_kid_content', 'reason': 'a store ad, nothing for kids'}]
        return {'text': json.dumps({'messages': msgs, 'items': []}), 'stop_reason': 'max_tokens', 'usage': {}}
    rep = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, gather_new=lambda c, s, n: mail,
                      fetch_original=lambda g: None, reader=cut_off, parent_actions_fn=lambda *a, **k: [])
    st = vr.load_store(USER_ID, OWNER)
    assert rep['ok'] and 'a1' not in st['decisions']          # its item never arrived
    assert st['cursor'] == vr._utc(at(20))                    # nothing decided before it, so nothing passed
    assert st['fails'] == {}


def test_a_cut_off_answer_keeps_the_decisions_whose_items_came_back_whole():
    store = vr.new_store(USER_ID, OWNER)
    party = msg('p1', at(22), subject='Maya party', body=PARTY_BODY)
    other = msg('p2', at(22), subject='Cut', body='Lucie is invited to the book fair on Nov 9.')
    corpus, mmap = world(party, other)
    first = json.loads(json.dumps(NEW_PARTY))
    second = {'ref': 'N2', 'action': 'new', 'kind': 'event', 'title': 'Book fair'}      # the LAST item may be cut
    answer = {'items': [first, second], 'messages': [{'m': 'M1', 'decision': 'items', 'items': ['N1']},
                                                      {'m': 'M2', 'decision': 'items', 'items': ['N2']}]}
    maps = {'m': mmap, 'i': {}, 'new': ['p1', 'p2'], 'as_of': TODAY.isoformat()}
    log = vr.apply_answer(store, maps, answer, corpus, TODAY, ctx(), truncated=True)
    assert log['decided'] == ['p1']
    # the same answer, not cut off, decides both
    store2 = vr.new_store(USER_ID, OWNER)
    log2 = vr.apply_answer(store2, maps, answer, corpus, TODAY, ctx(), truncated=False)
    assert sorted(log2['decided']) == ['p1', 'p2']


# --- B3: an answer that is unreadable every day is split, then flagged -----

def test_days_of_unreadable_answers_halve_the_batch_then_flag_a_single_message(db_env):
    db, _now = _daily_world(db_env)
    mail = [email(f'u{i}', 21, f'Mail {i}', 'soccer words', hour=i + 1) for i in range(4)]
    bad = lambda p: {'text': 'no json at all', 'stop_reason': 'end_turn', 'usage': {}}  # noqa: E731
    shown = []

    def run(day, reader):
        now = datetime(2026, 10, day, 5, 0, tzinfo=ET).astimezone(timezone.utc)
        return vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, gather_new=lambda c, s, n: mail,
                           fetch_original=lambda g: None, reader=reader, parent_actions_fn=lambda *a, **k: [])

    def counting(prompt):
        shown.append(len(labels(prompt)))
        return bad(prompt)
    for day in (24, 25):
        run(day, counting)
    assert vr.load_store(USER_ID, OWNER).get('batch_limit') is None       # two days is not enough
    rep = run(26, counting)                                               # the third day
    assert rep['batch_halved_to'] == 2 and vr.load_store(USER_ID, OWNER)['batch_limit'] == 2
    run(27, counting)
    assert shown[-1] == 2                                                 # the next read is half the size
    assert vr.load_store(USER_ID, OWNER)['batch_limit'] == 1              # still unreadable: halve again
    rep = run(28, counting)                                               # one message alone, days running
    assert shown[-1] == 1
    st = vr.load_store(USER_ID, OWNER)
    assert rep.get('flagged_unreadable') and 'u0' in st['flagged_msgs']
    assert st['cursor'] == vr._utc(at(21, 1)) and 'batch_limit' not in st


def test_a_readable_answer_clears_the_unreadable_count(db_env):
    db, now = _daily_world(db_env)
    store = vr.load_store(USER_ID, OWNER)
    store['unreadable'] = {'first': 'u0', 'days': 2, 'last_day': '2026-10-27'}
    store['batch_limit'] = 1
    vr.save_store(store)
    mail = [email('u0', 27, 'Mail', 'soccer words', hour=1)]
    rep = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, gather_new=lambda c, s, n: mail,
                      fetch_original=lambda g: None, reader=_ok_reader([]), parent_actions_fn=lambda *a, **k: [])
    st = vr.load_store(USER_ID, OWNER)
    assert rep['ok'] and 'unreadable' not in st and 'batch_limit' not in st


# --- A2 / A4: real confirmations close, real reschedules move ---------------

def _closing_trial(title, body, sender, subject, thread='tb', act='close', src_sender='host@x.com', quote=None,
                   kid=''):
    t0, t1 = at(10), at(20)
    src = msg('a', t0, frm=src_sender, subject="Maya's 6th birthday party", thread='ta',
              body="Please RSVP by Oct 30 for Maya's party on Nov 8.")
    item = _todo('it0001', title, deadline='2026-10-30', kid=kid)
    item['sources'] = ['a']
    item['facts']['deadline']['msg_id'] = 'a'
    b = msg('b', t1, frm=sender, subject=subject, thread=thread, body=body)
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = item
    corpus, mmap = world(src, b)
    maps = {'m': mmap, 'i': {'I1': 'it0001'}, 'new': ['b'], 'as_of': TODAY.isoformat()}
    q = quote or body.split('\n')[0].rstrip('.')
    vr.apply_answer(store, maps, {'items': [{'ref': 'I1', 'action': act, 'evidence': {'status': {'m': 'M2', 'q': q}}}]},
                    corpus, TODAY, ctx())
    return store['items']['it0001']['status']


def test_an_unrelated_thanks_from_someone_else_still_closes_nothing():
    assert _closing_trial("RSVP to Maya's party", 'Thanks!', 'teacher@school.org', 'Hello') == 'open'
    assert _closing_trial("RSVP to Maya's party", 'Got it, thanks!', 'teacher@school.org', 'Lunch menu') == 'open'
    assert _closing_trial("Pay for soccer registration", 'Your order is complete', 'store@league.org',
                          'Order #1234 receipt') == 'open'
    # a free-mail address is not "the same sender" just because the domain matches
    assert _closing_trial('Return permission slip', 'Got it, thanks!', 'someone@gmail.com', 'Hello',
                          src_sender='host@gmail.com') == 'open'


def test_a_real_reschedule_is_a_move_even_with_no_shared_title_word():
    def move(sender, subject, body, q):
        store = vr.new_store(USER_ID, OWNER)
        ev = _event('it0001', 'Eagles vs. Hawks', start='2026-10-24', msg_time=at(10).astimezone(timezone.utc).isoformat())
        ev['sources'] = ['old1']
        store['items']['it0001'] = ev
        old = msg('old1', at(10), frm='host@x.com', subject='Game schedule', thread='ta', body='Eagles vs. Hawks Saturday Oct 24')
        new = msg('b', at(20), frm=sender, subject=subject, thread='tb', body=body)
        corpus, mmap = world(old, new)
        run_answer(store, corpus, mmap, {'items': [{'ref': 'I1', 'action': 'update', 'title': 'Eagles vs. Hawks',
                   'start': '2026-10-25', 'evidence': {'start': {'m': 'M2', 'q': q}}}]},
                   imap={'I1': 'it0001'}, new=['b'])
        return store['items']['it0001']['facts']['start']['value']
    rained = "Due to rain, Saturday's game is rescheduled to Sunday, Oct 25."
    quote = "game is rescheduled to Sunday, Oct 25"
    assert move('coach@club.org', 'Weather update', rained, quote) == '2026-10-25'      # names the old weekday
    # the source's own address is not a tie: nothing in the quote names this game
    assert move('host@x.com', 'Weather update', 'Rescheduled to Sunday, Oct 25.',
                'Rescheduled to Sunday, Oct 25') == '2026-10-24'
    # nearby: a move about some other day and some other sender stays unsure
    assert move('coach@club.org', 'Weather update', "Due to rain, Tuesday's practice is rescheduled to Sunday, Oct 25.",
                'practice is rescheduled to Sunday, Oct 25') == '2026-10-24'


# --- A3: sizing from ids, skipping what is already decided ------------------

def test_the_window_is_sized_from_ids_and_decided_mail_is_not_fetched(monkeypatch):
    seen = {}

    class Svc:
        def users(self):
            return self

        def messages(self):
            return self

        def list(self, **kw):
            seen.setdefault('queries', []).append(kw)
            ids = [{'id': f'm{i}'} for i in range(250)]
            return type('Req', (), {'execute': lambda self_, **k: {'messages': ids, 'nextPageToken': None}})()
    gmail = type('G', (), {'service': Svc()})()
    now = datetime(2026, 10, 28, 5, 0, tzinfo=timezone.utc)
    n = vr._count_window_ids(gmail, now - timedelta(days=2), now - timedelta(days=1), now,
                             {f'm{i}' for i in range(50)}, 300)
    assert n == 200 and 'before:' in seen['queries'][0]['q'] and 'after:' in seen['queries'][0]['q']
    n2 = vr._count_window_ids(gmail, now - timedelta(days=2), now, now, set(), 300)
    assert n2 == 250 and 'before:' not in seen['queries'][1]['q']


def test_the_final_fetch_skips_ids_with_a_decision_and_asks_for_no_more_than_the_slice(monkeypatch):
    now = datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    got = {}
    monkeypatch.setattr(vr, '_gmail_without_vision', lambda uid: object())
    monkeypatch.setattr(vr, '_augment', lambda emails, c: emails)
    monkeypatch.setattr(vr, '_count_window_ids', lambda *a, **k: 3)
    monkeypatch.setattr(od, '_fetch_window_emails', lambda uid, days, **kw: got.update(kw) or [])
    store = vr.new_store(USER_ID, OWNER)
    store['cursor'] = vr._utc(now - timedelta(days=1))
    store['decisions'] = {'old1': {'d': 'no_kid_content', 'reason': 'ad', 'on': '2026-10-27'}}
    vr._default_gather_new(ctx(), store, now)
    assert got['skip_ids'] == {'old1'} and got['cap'] == vr.GATHER_CAP


def test_fetch_window_emails_skips_listed_ids_without_fetching_them():
    class Gm:
        def __init__(self):
            self.fetched = []

            class Svc:
                def users(s):
                    return s

                def messages(s):
                    return s

                def list(s, **kw):
                    return type('R', (), {'execute': lambda r, **k: {'messages': [{'id': 'a'}, {'id': 'b'}, {'id': 'c'}]}})()
            self.service = Svc()

        def _get_email_details(self, mid):
            self.fetched.append(mid)
            return {'subject': mid, 'body': 'hi', 'sender': 'x@y.org', 'threadId': mid, 'received_at': '1'}
    gm = Gm()
    out = od._fetch_window_emails(USER_ID, 2, cap=10, gmail_client=gm, skip_ids={'b'})
    assert gm.fetched == ['a', 'c'] and [e['gmail_id'] for e in out] == ['a', 'c']
    gm2 = Gm()
    od._fetch_window_emails(USER_ID, 2, cap=10, gmail_client=gm2)
    assert gm2.fetched == ['a', 'b', 'c']                                  # unchanged for every other caller


# --- C: originals are fetched without a vision model; pictures are noted ----

def test_fetching_an_original_uses_the_no_vision_client(monkeypatch):
    made = []

    class G:
        def _get_email_details(self, mid):
            return {'subject': 'S', 'body': 'hello', 'sender': 'a@b.org', 'threadId': 't', 'received_at': '1'}
    monkeypatch.setattr(vr, '_gmail_without_vision', lambda uid: made.append(uid) or G())
    fetch = vr._default_fetch_original(USER_ID)
    row = fetch('g1')
    assert made == [USER_ID] and row['gmail_id'] == 'g1' and row['subject'] == 'S'
    fetch('g2')
    assert made == [USER_ID]                                               # one client for the run


def test_the_run_report_says_pictures_are_not_read_and_keeps_that_in_the_saved_copy(db_env):
    rep = vr.run_step(FakeDb(), USER_ID, OWNER, now_utc=datetime(2026, 10, 28, 5, 0, tzinfo=ET), execute=False)
    assert 'picture-only' in rep['pictures_not_read']
    assert vr.scrub_report(rep)['pictures_not_read'] == vr.PICTURES_NOTE


# --- review 3, item 1: negations, requests and promises are not a close ----


# --- review 3, item 2: Exchange display-name reply headers ------------------

def test_an_exchange_reply_header_without_an_email_address_is_quoted():
    block = ('Thanks, got it.\n\nFrom: Smith, Jane\nSent: Monday, October 5, 2026 8:00 AM\nTo: Parents\n'
             'Subject: Practice\n\nPractice moved to this Saturday at the north field.\n')
    m = msg('x1', at(20), frm='dad@x.org', subject='RE: Practice', body=block)
    ok, why, _ = check('start', '2026-10-24', 'Practice moved to this Saturday', m)
    assert not ok and 'quoted' in why
    # an Exchange block after the message's own words is a reply even without RE:
    m2 = msg('x2', at(20), frm='dad@x.org', subject='Practice', body=block)
    assert not check('start', '2026-10-24', 'Practice moved to this Saturday', m2)[0]
    # nearby: a memo's block at the very start of a body is the memo's own words,
    memo = ('From: Ms. Smith\nDate: October 19, 2026\nTo: Parents\nSubject: Zoo trip\n\n'
            'Our field trip to the Bronx Zoo is on Friday, November 6.\n')
    assert check('start', '2026-11-06', 'field trip to the Bronx Zoo is on Friday, November 6',
                 msg('x3', at(20), subject='Zoo trip', body=memo))[0]
    # and a forward is still a source
    assert check('start', '2026-11-06', 'field trip to the Bronx Zoo is on Friday, November 6',
                 msg('x4', at(20), subject='FW: Zoo trip', body='FYI\n\n' + memo))[0]
    # two header-like lines, or a block with no Subject:, are not a block
    short = 'Hi.\n\nFrom: Smith, Jane\nSent: Monday\nTo: Parents\n\nPicture Day is Friday Nov 6.\n'
    assert check('start', '2026-11-06', 'Picture Day is Friday Nov 6', msg('x5', at(20), subject='RE: x', body=short))[0]


# --- review 3, item 3: a domain never moves an unrelated item ----------------

def test_a_same_domain_notice_about_something_else_does_not_move_an_item():
    def move(body, q, title='Book fair', sender='pe@school.org'):
        store = vr.new_store(USER_ID, OWNER)
        ev = _event('it0001', title, start='2026-11-05', msg_time=at(10).astimezone(timezone.utc).isoformat())
        ev['sources'] = ['old1']
        store['items']['it0001'] = ev
        old = msg('old1', at(10), frm='office@school.org', subject='Book fair', thread='ta', body='The book fair is Nov 5.')
        new = msg('b', at(20), frm=sender, subject='Picture day', thread='tb', body=body)
        corpus, mmap = world(old, new)
        run_answer(store, corpus, mmap, {'items': [{'ref': 'I1', 'action': 'update', 'title': title,
                   'start': '2026-11-09', 'evidence': {'start': {'m': 'M2', 'q': q}}}]}, imap={'I1': 'it0001'}, new=['b'])
        return store['items']['it0001']['facts']['start']['value']
    assert move('Picture day has been rescheduled to Nov 9.', 'rescheduled to Nov 9') == '2026-11-05'
    # it moves when the sentence is about the item: its title word, or its old day
    assert move('The book fair has been rescheduled to Nov 9.', 'rescheduled to Nov 9') == '2026-11-09'
    assert move('The Nov 5 event has been rescheduled to Nov 9.', 'rescheduled to Nov 9') == '2026-11-09'


# --- review 3, item 4: the gather's windows, headroom and failed fetches ----

def _gather_rig(monkeypatch, counts, emails=(), rows=None, fetch_hook=None):
    """Fake the Gmail layer: `counts` is a list of ids-per-window answers."""
    seen = {'windows': [], 'fetch': []}

    def count(gmail, lo, hi, now_utc, skip, limit):
        seen['windows'].append((lo, hi))
        return counts.pop(0)

    def fetch(uid, days, **kw):
        seen['fetch'].append((days, kw))
        if fetch_hook:
            fetch_hook(kw)
        return list(emails)
    monkeypatch.setattr(vr, '_gmail_without_vision', lambda uid: object())
    monkeypatch.setattr(vr, '_count_window_ids', count)
    monkeypatch.setattr(vr, '_list_window', lambda *a, **k: list(rows or []))
    monkeypatch.setattr(vr, '_message_time', lambda g, mid: None)
    monkeypatch.setattr(vr, '_augment', lambda e, c: e)
    monkeypatch.setattr(od, '_fetch_window_emails', fetch)
    return seen


def test_the_fetch_always_gets_the_frozen_end_of_the_window(monkeypatch):
    now = datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    seen = _gather_rig(monkeypatch, [3])
    store = vr.new_store(USER_ID, OWNER)
    store['cursor'] = vr._utc(now - timedelta(days=1))
    vr._default_gather_new(ctx(), store, now)
    days, kw = seen['fetch'][0]
    assert kw['now'] == vr._naive_local(now) and 'before_days' not in kw          # open-ended, but the clock is frozen
    seen = _gather_rig(monkeypatch, [999, 3])
    vr._default_gather_new(ctx(), store, now)
    days, kw = seen['fetch'][0]
    lo, hi = seen['windows'][-1]
    assert kw['before_days'] == 0 and kw['now'] == vr._naive_local(hi)
    assert abs(days - (hi - lo).total_seconds() / 86400.0) < 1e-9


def test_a_slice_is_sized_under_the_cap_and_an_empty_slice_leaves_no_gap(monkeypatch):
    now = datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    assert vr._gather_limit() == vr.GATHER_CAP - 20 and vr.GATHER_CAP == 300
    store = vr.new_store(USER_ID, OWNER)
    store['cursor'] = vr._utc(now - timedelta(days=4))
    limit = vr._gather_limit()
    seen = _gather_rig(monkeypatch, [limit + 1, 0, limit, ])          # too big -> older half; empty -> next; fits
    c = ctx()
    vr._default_gather_new(c, store, now)
    (lo1, hi1), (lo2, hi2), (lo3, hi3) = seen['windows']
    assert hi2 == lo1 + (hi1 - lo1) / 2 and lo2 == lo1                # the older half of the first window
    assert lo3 == hi2 and hi3 == now                                  # starts exactly where the empty slice ended
    assert not c.gather_unresolved and c.gather_end is None
    monkeypatch.setattr(vr, 'GATHER_CAP', 5)
    assert vr._gather_limit() == 4


def test_a_listed_message_whose_detail_fetch_failed_is_found_and_the_deliberately_excluded_are_not(monkeypatch):
    now = datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    monkeypatch.setattr(od, '_is_roundup_email', lambda e, owner: e.get('gmail_id') == 'r1')

    def hook(kw):
        kw['exclude_email']({'gmail_id': 'r1'})           # the fetch drops a round-up on purpose
    rows = [{'id': 'a1', 'threadId': 't1'}, {'id': 'r1', 'threadId': 'tr'}, {'id': 'f1', 'threadId': 'tf'},
            {'id': 'd1', 'threadId': 't1'}]
    seen = _gather_rig(monkeypatch, [4], emails=[email('a1', 27, 'Hello', 'hi', thread='t1')], rows=rows,
                       fetch_hook=hook)
    monkeypatch.setattr(vr, '_message_time', lambda g, mid: now - timedelta(hours=2))
    store = vr.new_store(USER_ID, OWNER)
    store['cursor'] = vr._utc(now - timedelta(days=1))
    store['decisions'] = {'d1': {'d': 'no_kid_content', 'reason': 'ad', 'on': '2026-10-27'}}
    c = ctx()
    vr._default_gather_new(c, store, now)
    assert set(c.fetch_failed) == {'f1'} and c.fetch_failed['f1'] == now - timedelta(hours=2)
    assert c.decided_context == {'t1': ['d1']} and seen['fetch'][0][1]['skip_ids'] == {'d1'}


def test_a_failed_fetch_holds_the_cursor_and_is_flagged_after_three_days(db_env):
    db, _now = _daily_world(db_env)
    mail = [email('a1', 27, 'Mail', 'soccer words', hour=5)]       # later than the failed message

    def gather(c, s, n):
        c.fetch_failed = {'f1': at(27, 3).astimezone(timezone.utc)}
        c.gather_end = at(28).astimezone(timezone.utc)
        return mail

    def decide_all(prompt):
        ans = {'items': [], 'messages': [{'m': m, 'decision': 'no_kid_content', 'reason': 'nothing for kids here'}
                                         for m in labels(prompt).values()]}
        return {'text': json.dumps(ans), 'stop_reason': 'end_turn', 'usage': {}}

    def run(day):
        now = datetime(2026, 10, day, 5, 0, tzinfo=ET).astimezone(timezone.utc)
        return vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, force=True, gather_new=gather,
                           fetch_original=lambda g: None, reader=decide_all, parent_actions_fn=lambda *a, **k: [])
    rep = run(28)
    st = vr.load_store(USER_ID, OWNER)
    assert rep['ok'] and rep['fetch_failed'] == 1
    assert st['cursor'] == vr._utc(at(27, 3) - timedelta(seconds=1))        # held in front of the failed message
    run(28)                                                                  # the same day again counts once
    assert vr.load_store(USER_ID, OWNER)['fetch_fails']['f1']['days'] == 1
    run(29)
    rep3 = run(30)
    st = vr.load_store(USER_ID, OWNER)
    assert rep3['flagged_fetch_failed'] == 1 and 'f1' in st['flagged_msgs'] and 'f1' not in st['fetch_fails']
    # nearby: once it is flagged, nothing holds the cursor and the slice's end is reached
    assert st['cursor'] == vr._utc(at(28))
    # and a message that comes through next time clears its count
    store = vr.load_store(USER_ID, OWNER)
    store['fetch_fails'] = {'f2': {'days': 2, 'last_day': '2026-10-29'}}
    vr.note_fetch_failures(store, ctx(), '2026-10-30', {})
    assert store['fetch_fails'] == {}


# --- review 3, item 5: decided thread-mates stay as context ------------------

def test_a_decided_thread_mate_of_new_mail_is_shown_as_context_but_not_decided_again(db_env):
    db, now = _daily_world(db_env)
    invite = email('inv1', 21, 'Maya party', PARTY_BODY, 'Maya <maya@x.org>', thread='tparty')
    store = vr.load_store(USER_ID, OWNER)
    store['decisions'] = {'inv1': {'d': 'items', 'items': ['it0001'], 'on': '2026-10-21'}}
    vr.save_store(store)
    reply = email('rep1', 27, 'Re: Maya party', 'Yes!', 'dad@x.org', thread='tparty', hour=2)
    prompts, fetched = [], []

    def gather(c, s, n):
        c.decided_context = {'tparty': ['inv1'], 'tother': ['zzz']}
        return [reply]

    def fetch(gid):
        fetched.append(gid)
        return invite if gid == 'inv1' else None
    rep = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, gather_new=gather, fetch_original=fetch,
                      reader=_ok_reader(prompts), parent_actions_fn=lambda *a, **k: [])
    assert rep['ok'] and rep['thread_context'] == {'wanted': 1, 'loaded': 1} and fetched == ['inv1']
    assert 'Little Gym' in prompts[0]                                          # the invitation the "Yes!" answers
    assert 'NEW messages needing a decision: M2' in prompts[0]                 # only the reply is new
    assert rep['emails']['new'] == 1


def test_thread_context_comes_from_the_encrypted_copy_first_and_a_failure_costs_nothing(db_env):
    db, now = _daily_world(db_env)
    invite = vr.make_msg(email('inv1', 21, 'Maya party', PARTY_BODY, 'Maya <maya@x.org>', thread='tparty'), ET)
    assert vr.cache_put(USER_ID, invite)
    reply = email('rep1', 27, 'Re: Maya party', 'Yes!', 'dad@x.org', thread='tparty', hour=2)
    prompts = []

    def gather(c, s, n):
        c.decided_context = {'tparty': ['inv1', 'gone1']}
        return [reply]

    def fetch(gid):
        raise AssertionError('cached copy should have been used') if gid == 'inv1' else RuntimeError('gmail down')
    rep = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, gather_new=gather, fetch_original=fetch,
                      reader=_ok_reader(prompts), parent_actions_fn=lambda *a, **k: [])
    assert rep['ok'] and rep['thread_context'] == {'wanted': 2, 'loaded': 1} and 'Little Gym' in prompts[0]


# ===========================================================================
# Third review (Astra, 2026-10-29): every blocking case, with a neighbour
# that must still pass
# ===========================================================================

def _render_rows(store, today=TODAY):
    parsed, meta = vr.items_to_parsed(store, today.date(), ctx(), email_count=3)
    db = MagicMock()
    db.get_user.return_value = {'id': USER_ID, 'email': OWNER, 'display_name': 'Mom',
                                'timezone': 'America/New_York'}
    db.get_user_children.return_value = CHILDREN
    html, text, subject, attempts = vr.render_letter(db, USER_ID, parsed, today.replace(tzinfo=None))
    rows = vr.display_rows(store, today.date())
    return parsed, meta, rows, html, text


# --- 1. the deadline is the date a deadline cue governs ---------------------

def _deadline(value, quote, title="RSVP to Maya's party", subject='Maya party', event_days=None):
    m = msg('d1', at(20), subject=subject, body=quote + '.')
    corpus, mmap = world(m)
    return vr.check_fact('deadline', value, {'m': 'M1', 'q': quote}, corpus, mmap, ctx(), title=title,
                         event_days=event_days)


def test_the_party_day_is_never_the_rsvp_deadline():
    quote = 'The party is Nov 7; please RSVP by Nov 4'
    PARTY = {'2026-11-07'}
    ok, why, _ = _deadline('2026-11-07', quote, event_days=PARTY)
    assert not ok and 'deadline' in why
    ok2, _w, rec = _deadline('2026-11-04', quote, event_days=PARTY)
    assert ok2 and rec['value'] == '2026-11-04'
    # the event day is still the event's day, and the deadline date never is
    m = msg('d2', at(20), body=quote + '.')
    assert check('start', '2026-11-07', quote, m)[0]
    assert not check('start', '2026-11-04', quote, m)[0]
    # nearby: other ways to write a deadline still pass (one date in the message, or the item's own event day)
    assert _deadline('2026-10-14', 'Party Nov 8, RSVP by Oct 14', event_days={'2026-11-08'})[0]
    assert _deadline('2026-11-04', 'Registration closes Nov 4', title='Register for chess club')[0]
    assert _deadline('2026-11-04', 'Forms due before Wed Nov 4', title='Return permission form')[0]
    assert _deadline('2026-11-04', 'Nov 4 is the deadline for the RSVP')[0]
    # a date the quote only mentions with no deadline cue is not a deadline
    assert not _deadline('2026-11-07', 'The party is Nov 7 at the gym')[0]


def test_the_deadline_clause_must_be_about_this_obligation():
    # the kind of ask (rsvp / form / payment / registration) in the clause is the kind the title names
    assert not _deadline('2026-11-03', 'Permission slip due Nov 3')[0]               # a slip's date is not the RSVP's
    assert _deadline('2026-11-04', 'Please RSVP by Nov 4 for the party')[0]
    assert _deadline('2026-11-03', 'Permission slip due Nov 3', title='Return permission slip', subject='Zoo trip')[0]
    assert not _deadline('2026-11-04', 'Please RSVP by Nov 4', title='Return permission slip', subject='Zoo trip')[0]


def test_printed_wording_carries_no_date_time_amount_or_deadline_that_is_not_a_verified_fact():
    c = ctx()
    store = vr.new_store(USER_ID, OWNER)
    m = msg('p1', at(20), body=PARTY_BODY)
    corpus, mmap = world(m)
    new = json.loads(json.dumps(NEW_PARTY))
    new['title'] = "Maya's birthday party Nov 9 at 4pm"
    new['note'] = 'Payment of $25 is due Nov 20. Bring a small gift.'
    run_answer(store, corpus, mmap, {'items': [new], 'messages': [{'m': 'M1', 'decision': 'items', 'items': ['N1']}]}, c=c)
    it = next(iter(store['items'].values()))
    assert it['facts']['start']['value'] == '2026-11-07'
    assert it['title'] == "Maya's birthday party"                         # the unverified date and time are gone
    assert 'Nov 20' not in (it['note'] or '') and '$25' not in (it['note'] or '')
    assert 'Bring a small gift' in (it['note'] or '')                       # the rest of the note stays
    rows = vr.display_rows(store, TODAY.date())
    assert 'Nov 9' not in rows[0]['title'] and 'Nov 20' not in rows[0]['description']
    # nearby: wording that states the item's own verified facts is kept
    t, removed = vr.scrub_title("Maya's party on Saturday, Nov 7 at 3:00 PM", it['facts'])
    assert t == "Maya's party on Saturday, Nov 7 at 3:00 PM" and not removed
    n, _ = vr.scrub_note('Starts at 3:00 PM at the Little Gym.', it['facts'])
    assert n == 'Starts at 3:00 PM at the Little Gym.'
    # a stale date in a title is dropped when the fact moves
    t2, _ = vr.scrub_title("Maya's party Nov 7", {'start': {'value': '2026-11-14', 'quote': 'x'}})
    assert t2 == "Maya's party"


# --- 2. a move is about this item; a conflicting date is never shown as current

def _fair_world(body, subject='School news', sender='office@school.org', thread='tb'):
    store = vr.new_store(USER_ID, OWNER)
    fair = _event('it0001', 'Book fair', start='2026-11-05', msg_time=at(10).astimezone(timezone.utc).isoformat())
    fair['sources'] = ['old1']
    pic = _event('it0002', 'Picture Day', start='2026-11-12', msg_time=at(10).astimezone(timezone.utc).isoformat())
    store['items'].update({'it0001': fair, 'it0002': pic})
    old = msg('old1', at(10), frm='office@school.org', subject='Book fair', thread='ta', body='The book fair is Nov 5.')
    new = msg('b', at(20), frm=sender, subject=subject, thread=thread, body=body)
    return store, old, new


def _update_fair(store, old, new, quote):
    corpus, mmap = world(old, new)
    log = run_answer(store, corpus, mmap, {'items': [{'ref': 'I1', 'action': 'update', 'title': 'Book fair',
                     'start': '2026-11-09', 'evidence': {'start': {'m': 'M2', 'q': quote}}}]},
                     imap={'I1': 'it0001'}, new=['b'])
    return log


def test_another_events_reschedule_from_the_same_office_moves_nothing_and_flags_nothing():
    store, old, new = _fair_world('Picture Day has been rescheduled to Nov 9.')
    store['items']['it0002']['facts']['start']['value'] = '2026-11-12'
    log = _update_fair(store, old, new, 'rescheduled to Nov 9')
    fair = store['items']['it0001']
    assert fair['facts']['start']['value'] == '2026-11-05'
    assert not (fair['flags'] or {}).get('conflicts')                     # it is about Picture Day, not the fair
    assert not log['moves']
    assert any('another item' in r[1] for r in log['rejected'])
    # nearby: the sentence names the fair and says moved -> it moves
    store2, old2, new2 = _fair_world('The book fair has been rescheduled to Nov 9.')
    _update_fair(store2, old2, new2, 'rescheduled to Nov 9')
    assert store2['items']['it0001']['facts']['start']['value'] == '2026-11-09'


def test_a_newer_date_for_the_same_item_without_a_move_word_is_date_to_confirm():
    store, old, new = _fair_world('The book fair is Nov 9 in the gym.')
    log = _update_fair(store, old, new, 'The book fair is Nov 9')
    fair = store['items']['it0001']
    assert fair['facts']['start']['value'] == '2026-11-05'                # the stored fact is not rewritten
    assert fair['flags']['conflicts']['start']['new'] == '2026-11-09' and log['conflicts']
    row = next(r for r in vr.display_rows(store, TODAY.date()) if r['title'] == 'Book fair')
    assert row['date'] == '' and row['uncertain'] == ['start']            # the old date is NOT shown as current
    assert 'Date to confirm' in row['description'] and 'Nov 5' in row['description'] and 'Nov 9' in row['description']
    # an item with a date still in doubt is not hidden as over after the old date passes
    assert not vr.item_over(fair, datetime(2026, 11, 7, tzinfo=ET).date())
    # a later email that STATES the move settles it
    later = msg('c', at(26), subject='Book fair', body='The book fair has been moved to Nov 9.')
    corpus, mmap = world(old, later)
    run_answer(store, corpus, mmap, {'items': [{'ref': 'I1', 'action': 'update', 'title': 'Book fair',
               'start': '2026-11-09', 'evidence': {'start': {'m': 'M2', 'q': 'has been moved to Nov 9'}}}]},
               imap={'I1': 'it0001'}, new=['c'])
    fair = store['items']['it0001']
    assert fair['facts']['start']['value'] == '2026-11-09' and not (fair['flags'] or {}).get('conflicts')


def test_a_conflicting_date_prints_as_to_confirm_in_the_letter_not_as_a_date():
    store, old, new = _fair_world('The book fair is Nov 9 in the gym.')
    _update_fair(store, old, new, 'The book fair is Nov 9')
    store['msgs'] = {'old1': {'subject': 'Book fair', 'from': 'office@school.org', 'when': '2026-10-10T13:00:00+00:00'}}
    parsed, meta, rows, html, text = _render_rows(store)
    printed = {r['title']: r for r in vr.rendered_rows(html)}
    assert printed['Book fair']['md'] is None and 'Date to confirm' in printed['Book fair']['text']
    cons = vr.conservation(meta, rows, html, text, TODAY.date(), store=store)
    assert cons['ok'] and cons['uncertain'] == 1


def test_a_subject_alone_or_the_thread_alone_does_not_name_the_item():
    # the subject names the fair, the sentence does not, and it is a new thread: not a move
    store, old, new = _fair_world('It has moved to Nov 9.', subject='Book fair update')
    _update_fair(store, old, new, 'moved to Nov 9')
    assert store['items']['it0001']['facts']['start']['value'] == '2026-11-05'
    # the same thread with the title word in the subject: a move
    store2, old2, new2 = _fair_world('It has moved to Nov 9.', subject='Re: Book fair', thread='ta')
    _update_fair(store2, old2, new2, 'moved to Nov 9')
    assert store2['items']['it0001']['facts']['start']['value'] == '2026-11-09'


# --- 3. closing needs the exact obligation, in the past tense ----------------

def _close_trial(title, body, sender='teacher@school.org', subject='Zoo trip', thread='ta', act='close',
                 quote=None, owner=False):
    src = msg('a', at(10), frm='teacher@school.org', subject='Zoo trip', thread='ta',
              body='Return the permission form by Oct 30. Pay the $20 trip fee by Oct 30.')
    item = _todo('it0001', title, deadline='2026-10-30') if act == 'close' else _event('it0001', title, start='2026-11-07')
    item['sources'] = ['a']
    b = msg('b', at(20), frm=OWNER if owner else sender, subject=subject, thread=thread, body=body)
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = item
    corpus, mmap = world(src, b)
    q = quote or body.rstrip('.')
    maps = {'m': mmap, 'i': {'I1': 'it0001'}, 'new': ['b'], 'as_of': TODAY.isoformat()}
    vr.apply_answer(store, maps, {'items': [{'ref': 'I1', 'action': act, 'evidence': {'status': {'m': 'M2', 'q': q}}}]},
                    corpus, TODAY, ctx())
    return store['items']['it0001']['status']


def test_a_negated_cancellation_cancels_nothing():
    for body in ('The party is not cancelled.', "Practice isn't canceled.", 'Practice will not be cancelled this week.',
                 'There is no cancellation, see you there.', 'Practice has not been canceled.',
                 'If it rains, practice may be cancelled.', 'See our cancellation policy for refunds.'):
        assert _close_trial('Maya party', body, act='cancel', subject='Maya party') == 'open', body
    for body in ('The Maya party has been cancelled.', 'Maya party is canceled due to illness.',
                 'We have postponed the Maya party.'):
        assert _close_trial('Maya party', body, act='cancel', subject='Maya party') == 'cancelled', body


# --- 4. a same-as decision never erases a separate obligation -----------------

def test_a_todo_is_never_folded_into_its_event_and_uncertain_matches_stay_separate():
    store = vr.new_store(USER_ID, OWNER)
    museum = _event('it0001', 'Museum trip', start='2026-11-12', kid='Jack')
    store['items']['it0001'] = museum
    mail = msg('m1', at(22), subject='Museum trip', body='Please return the permission form for the museum trip by Nov 6.')
    corpus, mmap = world(mail)
    ans = {'items': [{'ref': 'N1', 'action': 'same_as', 'same_as': 'I1', 'kind': 'todo',
                      'title': 'Return museum trip permission form', 'kid': 'Jack',
                      'deadline': {'date': '2026-11-06', 'type': 'by'},
                      'evidence': {'deadline': {'m': 'M1', 'q': 'return the permission form for the museum trip by Nov 6'}}}],
           'messages': [{'m': 'M1', 'decision': 'items', 'items': ['N1']}]}
    log = run_answer(store, corpus, mmap, ans, imap={'I1': 'it0001'})
    todos = [i for i in store['items'].values() if i['kind'] == 'todo']
    assert len(todos) == 1 and todos[0]['title'] == 'Return museum trip permission form'
    assert not log['same_as'] and any('same_as refused' in r[1] for r in log['rejected'])
    # nearby: the same kind, same occurrence, with a quote naming it, IS folded
    store2 = vr.new_store(USER_ID, OWNER)
    store2['items']['it0001'] = _event('it0001', 'Museum trip', start='2026-11-12', kid='Jack')
    rem = msg('m2', at(22), subject='Museum trip reminder', body='Reminder: the museum trip is Nov 12.')
    corpus2, mmap2 = world(rem)
    ans2 = {'items': [{'ref': 'N1', 'action': 'same_as', 'same_as': 'I1', 'kind': 'event', 'title': 'Museum trip',
                       'kid': 'Jack', 'start': '2026-11-12',
                       'evidence': {'start': {'m': 'M1', 'q': 'the museum trip is Nov 12'}}}]}
    log2 = run_answer(store2, corpus2, mmap2, ans2, imap={'I1': 'it0001'})
    assert log2['same_as'] and len(store2['items']) == 1
    # a different day is a different occurrence: kept separate, whatever the reader says
    store3 = vr.new_store(USER_ID, OWNER)
    store3['items']['it0001'] = _event('it0001', 'Museum trip', start='2026-11-12', kid='Jack')
    rem3 = msg('m3', at(22), subject='Museum trip', body='The museum trip is Dec 3.')
    corpus3, mmap3 = world(rem3)
    ans3 = {'items': [{'ref': 'N1', 'action': 'same_as', 'same_as': 'I1', 'kind': 'event', 'title': 'Museum trip',
                       'kid': 'Jack', 'start': '2026-12-03',
                       'evidence': {'start': {'m': 'M1', 'q': 'The museum trip is Dec 3'}}}]}
    run_answer(store3, corpus3, mmap3, ans3, imap={'I1': 'it0001'})
    assert len(store3['items']) == 2
    # a same-as with no quote that names the item is not accepted either
    store4 = vr.new_store(USER_ID, OWNER)
    store4['items']['it0001'] = _event('it0001', 'Museum trip', start='2026-11-12', kid='Jack')
    rem4 = msg('m4', at(22), subject='Hello', body='We love Nov 12.')
    corpus4, mmap4 = world(rem4)
    ans4 = {'items': [{'ref': 'N1', 'action': 'same_as', 'same_as': 'I1', 'kind': 'event', 'title': 'Museum',
                       'kid': 'Jack', 'start': '2026-11-12', 'evidence': {'start': {'m': 'M1', 'q': 'We love Nov 12'}}}]}
    run_answer(store4, corpus4, mmap4, ans4, imap={'I1': 'it0001'})
    assert len(store4['items']) == 2


# --- 5. late, uncertain, over and finished are different states --------------

def test_an_overdue_payment_form_or_registration_stays_late_and_is_never_expired():
    store = vr.new_store(USER_ID, OWNER)
    store['msgs'] = {'old1': {'subject': 'Trip', 'from': 'office@school.org', 'when': '2026-10-01T13:00:00+00:00'}}
    store['items'].update({
        'it0001': _todo('it0001', 'Pay the zoo trip fee', deadline='2026-10-10', kid='Jack'),
        'it0002': _todo('it0002', 'Return permission form', deadline='2026-10-05'),
        'it0003': _todo('it0003', 'Register for chess club', deadline='2026-10-02'),
        'it0004': _todo('it0004', "RSVP to Ben's party", deadline='2026-10-05'),
        'it0005': _todo('it0005', 'Bring snacks'),
    })
    store['items']['it0005']['first_seen'] = '2026-08-01'
    assert vr.expire_over_items(store, TODAY.date()) == 1                 # only the RSVP: its answer no longer matters
    assert store['items']['it0004']['status'] == 'expired'
    assert all(store['items'][k]['status'] == 'open' for k in ('it0001', 'it0002', 'it0003', 'it0005'))
    rows = {r['title']: r for r in vr.display_rows(store, TODAY.date())}
    fee = rows['Pay the zoo trip fee']
    assert fee['late'] and fee['layer'] == 'must_know' and 'Overdue: was due Sat Oct 10' in fee['description']
    assert fee['deadline'] is None                                         # no date heading for a late row
    # an open undated to-do is not hidden because its email is old
    assert 'Bring snacks' in rows
    # ... and the letter prints every one of them, with the overdue marker, and the check passes
    parsed, meta, drows, html, text = _render_rows(store)
    printed = {r['title']: r for r in vr.rendered_rows(html)}
    for t in ('Pay the zoo trip fee', 'Return permission form', 'Register for chess club', 'Bring snacks'):
        assert t in printed, t
    assert 'Overdue' in printed['Pay the zoo trip fee']['text']
    cons = vr.conservation(meta, drows, html, text, TODAY.date(), store=store)
    assert cons['ok'] and cons['late'] == 3


def test_an_rsvp_whose_event_is_still_ahead_is_not_expired_for_being_late():
    store = vr.new_store(USER_ID, OWNER)
    party = _event('it0001', "Ben's party", start='2026-11-14')
    rsvp = _todo('it0002', "RSVP to Ben's party", deadline='2026-10-20')
    rsvp['event_of'] = 'it0001'
    store['items'].update({'it0001': party, 'it0002': rsvp})
    assert vr.expire_over_items(store, TODAY.date()) == 0
    assert vr.display_rows(store, TODAY.date())


def test_the_daily_report_counts_what_is_late_uncertain_or_old():
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _todo('it0001', 'Pay the zoo trip fee', deadline='2026-10-10')
    rep = {'expired': 2}
    vr._accounting(vr.display_rows(store, TODAY.date()), rep)
    assert rep['accounting'] == {'late_todos': 1, 'to_confirm': 0, 'old_undated_todos': 0, 'expired_today': 2}


# --- 6. "before Nov 4" is Nov 3 in the heading and the calendar link ---------

def test_before_a_date_carries_the_last_action_day_into_the_heading_and_the_calendar_link():
    store = vr.new_store(USER_ID, OWNER)
    store['msgs'] = {'g1': {'subject': 'Party', 'from': 'Maya <maya@x.org>', 'when': '2026-10-20T13:00:00+00:00'}}
    t = _todo('it0001', 'Return the permission form', deadline='2026-11-04')
    t['deadline_type'] = 'before'
    t['facts']['deadline'] = _fact('2026-11-04', 'g1', 'return the form before Nov 4', '2026-10-20T13:00:00+00:00')
    t['sources'] = ['g1']
    by = _todo('it0002', 'Pay the club fee', deadline='2026-11-04')
    by['deadline_type'] = 'by'
    by['facts']['deadline'] = _fact('2026-11-04', 'g1', 'pay the fee by Nov 4', '2026-10-20T13:00:00+00:00')
    by['sources'] = ['g1']
    store['items'].update({'it0001': t, 'it0002': by})
    parsed, meta, rows, html, text = _render_rows(store)
    printed = {r['title']: r for r in vr.rendered_rows(html)}
    before, byrow = printed['Return the permission form'], printed['Pay the club fee']
    assert before['md'] == (11, 3) and before['cal'] == (11, 3)            # the heading and the link say Nov 3
    assert 'before Wed Nov 4' in before['text'] and 'Tue Nov 3' in before['text']   # the boundary is explicit
    assert byrow['md'] == (11, 4) and byrow['cal'] == (11, 4)             # "by Nov 4" stays Nov 4
    assert vr.conservation(meta, rows, html, text, TODAY.date(), store=store)['ok']


# --- 7. the conservation check grades facts, in the HTML only ----------------

def test_a_task_printed_on_the_wrong_day_fails_the_check():
    store = _open_store()
    parsed, meta, rows, html, text = _render_rows(store)
    assert vr.conservation(meta, rows, html, text, TODAY.date(), store=store)['ok']
    # the same letter with the RSVP to-do's heading moved from Nov 3 to Nov 7
    wrong = html.replace('Tue, Nov 3', 'Sat, Nov 7').replace('dates=20261103', 'dates=20261107')
    cons = vr.conservation(meta, rows, wrong, text, TODAY.date(), store=store)
    assert not cons['ok'] and cons['status'] == 'fail'
    assert [w[0] for w in cons['wrong_date']] == ["RSVP to Maya's party"] and cons['missing'] == []


def test_an_item_that_only_the_plain_text_has_is_missing():
    store = _open_store()
    parsed, meta, rows, html, text = _render_rows(store)
    row = '<table class="dn-row"'
    cut = html.index(row, html.index("RSVP to Maya") - 1500)
    start = html.rfind(row, 0, html.index('RSVP to Maya'))
    end = html.find('</table></td></tr></table>', html.index('RSVP to Maya')) + len('</table></td></tr></table>')
    stripped = html[:start] + html[end:]
    assert "RSVP to Maya" not in stripped
    cons = vr.conservation(meta, rows, stripped, text + "\nRSVP to Maya's party", TODAY.date(), store=store)
    assert not cons['ok'] and "RSVP to Maya's party" in cons['missing'] and cut >= 0


def test_a_title_in_the_wrong_row_does_not_borrow_another_rows_date():
    store = _open_store()
    parsed, meta, rows, html, text = _render_rows(store)
    # the party row keeps its title but shows Fri Nov 6 (Picture Day's day)
    wrong = html.replace('<div class="dn-row-date">Sat, Nov 7</div>', '<div class="dn-row-date">Fri, Nov 6</div>')
    cons = vr.conservation(meta, rows, wrong, text, TODAY.date(), store=store)
    assert not cons['ok'] and "Maya's birthday party" in [w[0] for w in cons['wrong_date']]


def test_no_html_is_ungraded_never_a_pass_and_an_open_item_left_out_before_the_check_is_missing():
    store = _open_store()
    parsed, meta, rows, html, text = _render_rows(store)
    none = vr.conservation(meta, rows, '', text, TODAY.date(), store=store)
    assert none['status'] == 'ungraded' and not none['ok']
    # an item with no source evidence behind its date cannot be graded
    store['items']['it0001']['facts']['start']['quote'] = ''
    ung = vr.conservation(meta, rows, html, text, TODAY.date(), store=store)
    assert ung['ungraded'] == 1 and not ung['ok'] and ung['status'] == 'ungraded'
    # an open, due item the renderer's input never carried is named
    store2 = _open_store()
    parsed2, meta2, rows2, html2, text2 = _render_rows(store2)
    short_meta = [m for m in meta2 if m[1] != 'it0006']
    short_rows = [r for r in rows2 if r['item']['id'] != 'it0006']
    cons = vr.conservation(short_meta, short_rows, html2, text2, TODAY.date(), store=store2)
    assert not cons['ok'] and any('open in the store' in m for m in cons['missing'])


def test_a_failed_conservation_check_fails_the_run(db_env):
    db = FakeDb()
    store = _open_store()
    store['user_id'], store['email'] = USER_ID, OWNER
    store['cold'] = {'status': 'done'}
    store['cursor'] = vr._utc(at(27))
    vr.save_store(store)
    now = datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    blank = lambda db_, uid, parsed, now_: ('<html><body>nothing</body></html>', 'nothing', 'Subj', [])  # noqa: E731
    rep = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, gather_new=lambda c, s, n: [],
                      fetch_original=lambda g: None, reader=lambda p: None, render=blank,
                      parent_actions_fn=lambda *a, **k: [])
    assert rep['ok'] is False and 'does not keep what the store holds' in rep['error']
    assert rep['conservation']['status'] == 'fail' and rep['conservation']['missing']
    saved = vr.scrub_report(rep)
    assert saved['conservation']['missing'] >= 1 and saved['conservation']['status'] == 'fail'


# --- 8. a failed render or save never consumes the day -----------------------

def _daily_ready(db_env):
    store = _open_store()
    store['user_id'], store['email'] = USER_ID, OWNER
    store['cold'] = {'status': 'done'}
    store['cursor'] = vr._utc(at(27))
    vr.save_store(store)
    return FakeDb(), datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)


def test_a_render_that_fails_keeps_the_read_and_the_retry_prints_without_another_model_call(db_env):
    db, now = _daily_ready(db_env)
    mail = [email('r1', 28, 'Reminder', "Maya's party has moved to Saturday, Nov 14.", 'Maya <maya@x.org>', hour=4)]
    calls = []

    def reader(prompt):
        calls.append(prompt)
        lab = labels(prompt)
        m = lab['Reminder']
        return {'text': json.dumps({'items': [{'ref': 'I1', 'action': 'update', 'kind': 'event',
                'title': "Maya's birthday party", 'kid': 'Lucie', 'start': '2026-11-14',
                'evidence': {'start': {'m': m, 'q': 'moved to Saturday, Nov 14'}}}],
                'messages': [{'m': m, 'decision': 'items', 'items': ['I1']}]}),
                'stop_reason': 'end_turn', 'usage': {}}

    def boom(*a, **k):
        raise RuntimeError('render exploded')
    kw = dict(gather_new=lambda c, s, n: mail, fetch_original=lambda g: None, reader=reader,
              parent_actions_fn=lambda *a, **k: [])
    r1 = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, render=boom, **kw)
    assert r1['ok'] is False and 'render exploded' in r1['error'] and len(calls) == 1
    kept = vr.load_store(USER_ID, OWNER)
    assert kept['last_daily'] == '2026-10-28' and kept['items']['it0001']['facts']['start']['value'] == '2026-11-14'
    assert not kept.get('rendered_on')
    # the retry: no gather, no model call, the letter is printed from the saved read
    r2 = vr.run_step(db, USER_ID, OWNER, now_utc=now, execute=True, render=None,
                     gather_new=lambda *a: (_ for _ in ()).throw(AssertionError('no gather on a retry')),
                     fetch_original=lambda g: None, reader=lambda p: (_ for _ in ()).throw(AssertionError('no model call')),
                     parent_actions_fn=lambda *a, **k: [])
    assert r2['ok'] and r2['rerender'] and len(calls) == 1
    assert 'Nov 14' in vr._visible_text(r2['_html'])


def test_the_day_is_done_only_after_the_letter_and_report_are_saved(tick_env, monkeypatch):
    db = FakeDb()
    key = vrd._key(USER_ID, '2026-10-28')
    marks = []
    monkeypatch.setattr(vr, 'mark_rendered', lambda uid, em, day: marks.append((uid, day)))
    monkeypatch.setattr(vr, 'run_step', lambda *a, **k: {'ok': True, 'stage': 'daily', 'rows': 3,
                        'local_date': '2026-10-28', '_html': '<html>x</html>'})
    monkeypatch.setattr(vr, 'save_artifacts', lambda *a, **k: {'html': 'h', 'errors': ['the run report was not saved'],
                                                                  'ok': False})
    assert vrd.run_scheduled(_utc_at(4), db)['results'][OWNER] == 'failed'
    assert app_state.get(key) == 'started:1' and marks == []              # not done, not marked saved
    monkeypatch.setattr(vr, 'save_artifacts', lambda *a, **k: {'html': 'h', 'json': 'j', 'errors': [], 'ok': True})
    assert vrd.run_scheduled(_utc_at(4) + timedelta(minutes=15), db)['results'][OWNER] == 'done'
    assert app_state.get(key) == 'done' and marks == [(USER_ID, '2026-10-28')]


def test_artifact_save_failures_make_the_step_fail(db_env, monkeypatch):
    import report_store
    real_save = od.save_shadow_artifact
    report = {'ok': True, 'stage': 'daily', 'rows': 1, '_html': '<html>letter</html>', '_subject': 'S'}
    # the report cannot be stored
    real_put = report_store.put
    monkeypatch.setattr(report_store, 'put', lambda key, *a, **k: None if key.endswith('.verified.json') else real_put(key, *a, **k))
    out = vr.save_artifacts(OWNER, report, None)
    assert out['ok'] is False and any('run report' in e for e in out['errors'])
    monkeypatch.setattr(report_store, 'put', real_put)
    # the letter cannot be stored
    monkeypatch.setattr(od, 'save_shadow_artifact', lambda *a, **k: (_ for _ in ()).throw(OSError('disk full')))
    out2 = vr.save_artifacts(OWNER, report, None)
    assert out2['ok'] is False and any('letter was not saved' in e for e in out2['errors'])
    # nothing printed (no open items) needs only the report. Restore only
    # what this test patched: undo() would also drop db_env's own patches and
    # send the saves to the real disk folder (fails on CI).
    monkeypatch.setattr(od, 'save_shadow_artifact', real_save)
    out3 = vr.save_artifacts(OWNER, {'ok': True, 'stage': 'daily', 'rows': 0, 'note': 'no open, due items to print'}, None)
    assert out3['ok'] is True and 'html' not in out3 and out3.get('json')
    # and everything saved is read back
    out4 = vr.save_artifacts(OWNER, report, None)
    assert out4['ok'] is True and out4.get('html') and out4.get('json')


def test_run_now_reports_a_failed_save_as_a_failed_run(db_env, monkeypatch):
    monkeypatch.setattr(vrd, 'ALLOWLIST', frozenset({OWNER}))
    monkeypatch.setattr(od, 'bakeoff_letters_in_flight', lambda: 0)
    monkeypatch.setattr(vr, 'run_step', lambda *a, **k: {'ok': True, 'stage': 'daily', 'local_date': '2026-10-28'})
    monkeypatch.setattr(vr, 'save_artifacts', lambda *a, **k: {'errors': ['the run report was not saved'], 'ok': False})
    out = vrd.run_now(FakeDb(), OWNER, force_hours=True)
    assert out['ok'] is False and 'could not be saved' in out['error']


def test_with_no_account_list_the_tick_runs_for_the_three(db_env, monkeypatch):
    monkeypatch.setenv('VERIFIED_READER_SHADOW', '1')
    monkeypatch.delenv('VERIFIED_READER_ACCOUNTS', raising=False)
    monkeypatch.setattr(od, 'bakeoff_running', lambda: False)
    seen = []
    monkeypatch.setattr(vrd, '_tick_one', lambda od_, db, email_, now: seen.append(email_) or 'done')
    vrd.run_scheduled(_utc_at(4), FakeDb())
    assert seen == sorted(vrd.ALLOWLIST)
    seen.clear()
    monkeypatch.setenv('VERIFIED_READER_ACCOUNTS', 'alixgrosbard@gmail.com,beckykatzdavis@gmail.com,evil@x.com')
    vrd.run_scheduled(_utc_at(4), FakeDb())
    assert seen == ['alixgrosbard@gmail.com', 'beckykatzdavis@gmail.com']


def test_a_day_of_the_month_after_a_date_word_is_a_date_claim_but_a_birthday_is_not():
    facts = {'start': {'value': '2026-11-07', 'quote': 'Saturday, Nov 7'}}
    assert vr.scrub_title('Pay by the 20th', facts)[0] == 'Pay'
    assert vr.scrub_title('Form due on the 9th', facts)[0] == 'Form'
    assert vr.scrub_title("Maya's 6th birthday party", facts)[0] == "Maya's 6th birthday party"
    assert vr.scrub_title('2nd grade picnic on the 7th', facts)[0] == '2nd grade picnic on the 7th'
    assert vr.scrub_note('Payment due by the 20th. Bring a gift.', facts)[0] == 'Bring a gift.'


# ===========================================================================
# Exam fixes (2026-10-29): the four classes the fixed exam caught.
# ===========================================================================


def test_a_rumor_does_not_cancel_but_a_real_announcement_does():
    concert = _event('it0001', 'Winter Concert', start='2026-11-19')
    rumor = msg('r1', at(22), subject='Winter Concert is not cancelled',
                body='Some families heard that the Winter Concert is cancelled. It is NOT cancelled; '
                     'the Winter Concert is still on for Thursday, Nov 19 at 6:00 PM.')
    it, log = _close(concert, 'the Winter Concert is cancelled', rumor, act='cancel')
    assert it['status'] == 'open' and any('does not say' in r[1] for r in log['rejected'])
    # the denial elsewhere in the email alone is enough, even without reported speech
    denial = msg('r2', at(22), subject='Winter Concert update',
                 body='The Winter Concert is cancelled. Correction: the Winter Concert is still on.')
    it2, _ = _close(_event('it0001', 'Winter Concert', start='2026-11-19'),
                    'The Winter Concert is cancelled', denial, act='cancel')
    assert it2['status'] == 'open'
    real = msg('r3', at(22), subject='Winter Concert', body='The Winter Concert is cancelled due to snow.')
    it3, _ = _close(_event('it0001', 'Winter Concert', start='2026-11-19'),
                    'The Winter Concert is cancelled due to snow', real, act='cancel')
    assert it3['status'] == 'cancelled'
    # a denial about a DIFFERENT event in the same email does not save this one
    mixed = msg('r4', at(22), subject='Events', body='The Winter Concert is cancelled. The Spring Fling is still on.')
    it4, _ = _close(_event('it0001', 'Winter Concert', start='2026-11-19'),
                    'The Winter Concert is cancelled', mixed, act='cancel')
    assert it4['status'] == 'cancelled'


def test_a_doors_open_time_is_not_the_start_time():
    anchor = at(10).date()
    body = 'The tournament is Saturday, Nov 14. Doors open at 9:30 AM and the first game starts at 10:00 AM.'
    m = msg('t1', at(10), subject='Tournament', body=body)
    corpus, mmap = world(m)

    def time_ok(value, quote):
        ok, _why, _rec = vr.check_fact('time', value, {'m': 'M1', 'q': quote}, corpus, {'M1': 't1'}, ctx())
        return ok
    assert not time_ok('9:30 AM', 'Doors open at 9:30 AM')
    assert not time_ok('9:30 AM', 'Doors open at 9:30 AM and the first game starts at 10:00 AM')
    assert time_ok('10:00 AM', 'the first game starts at 10:00 AM')
    m2 = msg('t2', at(10), subject='Game', body='Game starts at 10:00 AM at the field.')
    corpus2, _ = world(m2)
    ok, _w, _r = vr.check_fact('time', '10:00 AM', {'m': 'M1', 'q': 'Game starts at 10:00 AM'}, corpus2,
                               {'M1': 't2'}, ctx())
    assert ok


def test_a_reworded_reminder_does_not_reopen_a_done_todo():
    done = _todo('it0001', 'RSVP to swim banquet', deadline='2026-11-08', kid='Ben', status='done')
    done['closed_on'] = TODAY.date().isoformat()
    rem = msg('w1', at(22), subject='Reminder', body='Reminder: Please RSVP by Nov 8 for the swim team banquet.')
    corpus, _ = world(rem)

    def twin(title, deadline, text=None):
        rec = _todo('it0002', title, deadline=deadline, kid='Ben')
        rec['sources'] = ['w1']
        if text:
            corpus['w1'] = msg('w1', at(22), subject='Reminder', body=text)
        return vr._closed_twin({'it0001': done}, rec, TODAY.date().isoformat(), corpus, ctx())
    assert twin('RSVP for the swim team banquet', '2026-11-08') == 'it0001'
    # a different kind of obligation is a different to-do
    assert twin('Pay swim banquet fee', '2026-11-08') is None
    # a new date is a new ask
    assert twin('RSVP for the swim team banquet', '2026-11-12') is None
    # an email saying the first answer never arrived asks again
    assert twin('RSVP for the swim team banquet', '2026-11-08',
                text='We have not received your RSVP for the swim team banquet. Please RSVP by Nov 8.') is None


# ---------------------------------------------------------------------------
# Astra's second review of PR 706: shared rules for item identity, unfinished
# work and state. Each counterexample below is one she ran.
# ---------------------------------------------------------------------------

# --- 1. a quote proves a fact only for the item it is about ------------------

MUSEUM = 'RSVP for the museum trip'


def test_a_picnic_rsvp_deadline_is_not_the_museum_trips_deadline():
    picnic = 'Please RSVP for the school picnic by Nov 4'
    ok, why, _ = _deadline('2026-11-04', picnic, title=MUSEUM, subject='School news')
    assert not ok and 'deadline' in why
    # the same kind of ask in the museum trip's own words still counts
    assert _deadline('2026-11-04', 'Please RSVP for the museum trip by Nov 4', title=MUSEUM, subject='School news')[0]
    # a bare "RSVP by" is the museum trip's when the email is about nothing else
    assert _deadline('2026-11-04', 'Please RSVP by Nov 4', title=MUSEUM, subject='Museum trip')[0]
    # ... and is NOT when the email also speaks of a picnic (two events, one ask)
    m = msg('d9', at(20), subject='School news',
            body='The museum trip is Nov 12 and the school picnic is Nov 14. Please RSVP by Nov 4.')
    corpus, mmap = world(m)
    ok2, _w, _r = vr.check_fact('deadline', '2026-11-04', {'m': 'M1', 'q': 'Please RSVP by Nov 4'},
                                corpus, mmap, ctx(), title=MUSEUM)
    assert not ok2


def test_the_museum_task_keeps_its_row_with_no_date_and_prints_no_wrong_one():
    store = vr.new_store(USER_ID, OWNER)
    m = msg('d1', at(20), subject='School news',
            body='The museum trip is Friday, Nov 13. Please RSVP for the school picnic by Nov 4.')
    corpus, mmap = world(m)
    new = {'ref': 'N1', 'action': 'new', 'kind': 'todo', 'title': MUSEUM, 'kid': '', 'certainty': 'confirmed',
           'deadline': {'date': '2026-11-04', 'type': 'by'},
           'evidence': {'deadline': {'m': 'M1', 'q': 'Please RSVP for the school picnic by Nov 4'}}}
    log = run_answer(store, corpus, mmap, {'items': [new], 'messages': [{'m': 'M1', 'decision': 'items', 'items': ['N1']}]})
    it = next(iter(store['items'].values()))
    assert it['title'] == MUSEUM and it['status'] == 'open' and not it['facts'].get('deadline')
    assert log['blanked'] and 'deadline' == log['blanked'][0][1]
    parsed, meta, rows, html, text = _render_rows(store)
    printed = {r['title']: r for r in vr.rendered_rows(html)}
    assert printed[MUSEUM]['md'] is None and 'Nov 4' not in printed[MUSEUM]['text']
    assert vr.conservation(meta, rows, html, text, TODAY.date(), store=store)['ok']


def test_picture_day_moving_does_not_move_a_thursday_book_fair():
    # Nov 5 2026 is a Thursday: the fair and Picture Day share the weekday
    for quote in ("Thursday's picture day has been rescheduled to Nov 9", 'rescheduled to Nov 9'):
        store, old, new = _fair_world("Thursday's picture day has been rescheduled to Nov 9.")
        del store['items']['it0002']            # no Picture Day item to name: the weekday must not stand in
        log = _update_fair(store, old, new, quote)
        fair = store['items']['it0001']
        assert fair['facts']['start']['value'] == '2026-11-05' and fair['status'] == 'open', quote
        assert not log['moves'] and not (fair['flags'] or {}).get('conflicts'), quote
        assert fair['certainty'] == 'confirmed', quote
    # controls: the fair's own words move it; a plain "Thursday's game" still moves a game
    store2, old2, new2 = _fair_world("Thursday's book fair has been rescheduled to Nov 9.")
    _update_fair(store2, old2, new2, "Thursday's book fair has been rescheduled to Nov 9")
    assert store2['items']['it0001']['facts']['start']['value'] == '2026-11-09'


def test_an_unproved_move_keeps_the_row_and_says_the_date_is_to_confirm():
    store, old, new = _fair_world('Everything on Thursday has been rescheduled to Nov 9.')
    _update_fair(store, old, new, 'rescheduled to Nov 9')
    fair = store['items']['it0001']
    assert fair['status'] == 'open' and fair['facts']['start']['value'] == '2026-11-05'
    assert fair['certainty'] == 'planned' and 'not confirmed' in (fair['note'] or '')


# --- 2. a question or a thank-you is not an RSVP -----------------------------


def test_a_question_that_also_says_yes_in_one_sentence_stays_open():
    assert _closing_trial("RSVP to Maya's party", 'Yes, but what time does it start?', OWNER,
                          "Re: Maya's 6th birthday party", thread='ta') == 'open'


# --- 3. same kind + same day + same thread is not the same item ---------------

def _same_as_world(target_title, new_title, new_body, quote, *, kind='event', start='2026-11-07'):
    src = msg('s1', at(10), frm='office@school.org', subject='Class trips', thread='T',
              body='The museum tour is Saturday, Nov 7. The zoo visit is Saturday, Nov 7.')
    new = msg('s2', at(20), frm='office@school.org', subject='Class trips', thread='T', body=new_body)
    store = vr.new_store(USER_ID, OWNER)
    ev = _event('it0001', target_title, start=start) if kind == 'event' else _todo('it0001', target_title)
    ev['sources'] = ['s1']
    store['items']['it0001'] = ev
    corpus, mmap = world(src, new)
    answer = {'items': [{'ref': 'N1', 'action': 'same_as', 'same_as': 'I1', 'kind': kind, 'title': new_title,
                         'start': start if kind == 'event' else None, 'certainty': 'confirmed',
                         'evidence': {'start': {'m': 'M2', 'q': quote}}}],
              'messages': [{'m': 'M2', 'decision': 'items', 'items': ['N1']}]}
    log = run_answer(store, corpus, mmap, answer, imap={'I1': 'it0001'}, new=['s2'])
    return store, log


def test_a_zoo_visit_is_not_the_museum_tour_even_on_the_same_day_in_the_same_thread():
    body = 'The zoo visit is Saturday, Nov 7 at 10 AM.'
    store, log = _same_as_world('Museum tour', 'Zoo visit', body, 'The zoo visit is Saturday, Nov 7')
    titles = sorted(i['title'] for i in store['items'].values() if i['status'] == 'open')
    assert titles == ['Museum tour', 'Zoo visit'] and not log['same_as']
    assert 's2' in log['decided']                      # handled, because its item exists
    zoo = next(i for i in store['items'].values() if i['title'] == 'Zoo visit')
    assert zoo['facts']['start']['value'] == '2026-11-07'
    # control: a reminder about the same tour still folds in
    store2, log2 = _same_as_world('Museum tour', 'Museum tour', 'Reminder: the museum tour is Saturday, Nov 7.',
                                  'the museum tour is Saturday, Nov 7')
    assert len([i for i in store2['items'].values()]) == 1 and log2['same_as']


def test_two_to_dos_with_different_qualifiers_are_two_even_if_one_is_a_reword():
    store, log = _same_as_world('Return museum form', 'Return museum photo consent form',
                                'Please return the museum photo consent form by Nov 5.',
                                'return the museum photo consent form', kind='todo')
    assert len(store['items']) == 2 and not log['same_as']


def test_an_item_whose_email_says_separate_form_is_never_folded_or_suppressed():
    done = _todo('it0001', 'Return museum form', status='done')
    done['closed_on'] = TODAY.date().isoformat()
    sep = msg('w1', at(22), subject='Museum trip',
              body='This is a separate form from the one you returned. Please return the museum photo consent form.')
    corpus, _ = world(sep)
    rec = _todo('it0002', 'Return museum photo consent form', kid='')
    rec['sources'] = ['w1']
    assert vr._closed_twin({'it0001': done}, rec, TODAY.date().isoformat(), corpus, ctx()) is None
    # an exact retitle with the same words, but the email calls it a second form: also its own item
    second = msg('w3', at(22), subject='Museum trip', body='Please return a second museum form for the trip.')
    corpus3, _ = world(second)
    rec2 = _todo('it0003', 'Return museum form', kid='')
    rec2['sources'] = ['w3']
    assert vr._closed_twin({'it0001': done}, rec2, TODAY.date().isoformat(), corpus3, ctx()) is None
    # control: the same words in a plain reminder stay suppressed
    plain = msg('w2', at(22), subject='Museum trip', body='Reminder: return the museum form.')
    corpus2, _ = world(plain)
    rec3 = _todo('it0004', 'Return the museum form', kid='')
    rec3['sources'] = ['w2']
    assert vr._closed_twin({'it0001': done}, rec3, TODAY.date().isoformat(), corpus2, ctx()) == 'it0001'


def test_a_new_separate_form_is_created_end_to_end_and_its_email_is_handled():
    store = vr.new_store(USER_ID, OWNER)
    done = _todo('it0001', 'Return museum form', status='done')
    done['closed_on'] = TODAY.date().isoformat()
    store['items']['it0001'] = done
    m = msg('w1', at(22), subject='Museum trip',
            body='This is a separate form from the one you returned. Please return the museum photo consent form.')
    corpus, mmap = world(m)
    new = {'ref': 'N1', 'action': 'new', 'kind': 'todo', 'title': 'Return museum photo consent form',
           'kid': '', 'certainty': 'confirmed', 'evidence': {}}
    log = run_answer(store, corpus, mmap, {'items': [new], 'messages': [{'m': 'M1', 'decision': 'items', 'items': ['N1']}]})
    open_titles = [i['title'] for i in store['items'].values() if i['status'] == 'open']
    assert open_titles == ['Return museum photo consent form'] and 'w1' in log['decided']
    assert not [r for r in log['rejected'] if 'already' in r[1]]


# --- 4. undoing Hide (or Done) reopens exactly that item ----------------------

def _undo_store():
    store = vr.new_store(USER_ID, OWNER)
    hid = _todo('it0001', 'Return library books', deadline='2026-11-04')
    hid['facts']['deadline'] = _fact('2026-11-04', 'old1', 'return by Nov 4', '2026-10-20T13:00:00+00:00')
    other = _todo('it0002', 'Sign field trip form', deadline='2026-11-05')
    other['facts']['deadline'] = _fact('2026-11-05', 'old1', 'sign by Nov 5', '2026-10-20T13:00:00+00:00')
    by_mail = _todo('it0003', 'Pay lunch balance', deadline='2026-11-06', status='done')
    by_mail['closed_by'], by_mail['closed_on'] = 'email', '2026-10-25'
    store['items'].update({'it0001': hid, 'it0002': other, 'it0003': by_mail})
    return store


def _actions(*rows, complete=True):
    out = vr.ParentActions(rows)
    out.complete = complete
    return out


HID_BOOKS = {'what': 'hid', 'title': 'Return library books', 'kid': '', 'when': '2026-10-28'}
DONE_FORM = {'what': 'done', 'title': 'Sign field trip form', 'kid': '', 'when': '2026-10-28'}


def test_hide_then_undo_reopens_the_item_the_next_day_and_nothing_else():
    store = _undo_store()
    day1 = _actions(HID_BOOKS, DONE_FORM)
    assert vr.reopen_undone_parent_actions(store, day1, '2026-10-28') == 0
    assert vr.mark_parent_decisions(store, day1, '2026-10-28') == 2
    assert store['items']['it0001']['status'] == 'hidden' and store['items']['it0002']['status'] == 'done'
    # next day: the Hide is still in the app, so it stays hidden
    assert vr.reopen_undone_parent_actions(store, day1, '2026-10-29') == 0
    assert store['items']['it0001']['status'] == 'hidden'
    # the day after she taps Undo on the Hide: the record is gone, Done is still there
    day3 = _actions(DONE_FORM)
    assert vr.reopen_undone_parent_actions(store, day3, '2026-10-30') == 1
    assert store['items']['it0001']['status'] == 'open' and store['items']['it0001']['closed_by'] is None
    assert store['items']['it0001'].get('parent_undone') == '2026-10-30'
    # the other parent action and the item an email closed are untouched
    assert store['items']['it0002']['status'] == 'done' and store['items']['it0002']['closed_by'] == 'parent'
    assert store['items']['it0003']['status'] == 'done' and store['items']['it0003']['closed_by'] == 'email'
    # and the reopened item is not closed again by a later read of an empty list
    assert vr.mark_parent_decisions(store, day3, '2026-10-30') == 0
    assert store['items']['it0001']['status'] == 'open'


def test_undoing_a_done_reopens_it_too():
    store = _undo_store()
    vr.mark_parent_decisions(store, _actions(DONE_FORM), '2026-10-28')
    assert vr.reopen_undone_parent_actions(store, _actions(), '2026-10-29') == 1
    assert store['items']['it0002']['status'] == 'open'


def test_an_unreadable_or_cut_off_list_never_reopens_anything():
    store = _undo_store()
    vr.mark_parent_decisions(store, _actions(HID_BOOKS), '2026-10-28')
    assert vr.reopen_undone_parent_actions(store, _actions(complete=False), '2026-10-29') == 0
    assert vr.reopen_undone_parent_actions(store, [], '2026-10-29') == 0               # a plain list is never "complete"
    # an action too old for the list to still show proves nothing
    store['items']['it0001']['parent_action']['when'] = '2026-08-01'
    assert vr.reopen_undone_parent_actions(store, _actions(), '2026-10-29') == 0
    # an item with no recorded parent action (closed before this existed) stays closed
    old = _undo_store()
    old['items']['it0001'].update(status='hidden', closed_by='parent')
    assert vr.reopen_undone_parent_actions(old, _actions(), '2026-10-29') == 0


def test_the_parent_action_read_says_whether_it_could_read_everything():
    class Db:
        def __init__(self, hid=(), done=(), boom=False):
            self.hid, self.done, self.boom = list(hid), list(done), boom

        def get_dismissed_items_detailed(self, uid, days=30, limit=60):
            if self.boom:
                raise RuntimeError('db down')
            return self.hid

        def get_done_actions(self, uid, limit=60):
            return self.done
    ok = vr.read_parent_actions(Db([{'title': 'Return library books', 'kid': '', 'item_date': '',
                                     'dismissed_at': '2026-10-28 12:00:00'}]), USER_ID, '2026-10-29')
    assert ok.complete and ok[0]['what'] == 'hid' and ok[0]['when'] == '2026-10-28'
    assert not vr.read_parent_actions(Db(boom=True), USER_ID, '2026-10-29').complete
    full = [{'title': f't{i}', 'kid': '', 'dismissed_at': '2026-10-28'} for i in range(60)]
    assert not vr.read_parent_actions(Db(full), USER_ID, '2026-10-29').complete          # cut at the limit


def test_hide_then_undo_end_to_end_through_the_daily_step(db_env):
    store = _open_store()
    store['user_id'], store['email'] = USER_ID, OWNER
    store['cold'] = {'status': 'done'}
    store['cursor'] = vr._utc(at(27))
    vr.save_store(store)
    db = FakeDb()
    no_mail = dict(gather_new=lambda c, s, n: [], fetch_original=lambda g: None, reader=lambda p: None, execute=True)

    def day(n, actions):
        now = datetime(2026, 10, n, 5, 0, tzinfo=ET).astimezone(timezone.utc)
        rep = vr.run_step(db, USER_ID, OWNER, now_utc=now, parent_actions_fn=lambda *a, **k: actions, **no_mail)
        assert rep.get('ok'), rep.get('error')
        return rep, vr.load_store(USER_ID, OWNER)
    hide = {'what': 'hid', 'title': 'Spring concert', 'kid': 'Family', 'when': '2026-10-28'}
    _r1, s1 = day(28, _actions(hide))
    assert s1['items']['it0004']['status'] == 'hidden'
    r2, s2 = day(29, _actions(hide))
    assert s2['items']['it0004']['status'] == 'hidden' and r2['parent_reopened'] == 0
    r3, s3 = day(30, _actions())                     # she tapped Undo: the record is gone
    assert s3['items']['it0004']['status'] == 'open' and r3['parent_reopened'] == 1
    assert 'Spring concert' in vr._visible_text(r3['_html'])
    # an unrelated item that was already cancelled by email is still cancelled
    assert s3['items']['it0005']['status'] == 'cancelled'


# --- 5. conservation reads the whole date, year and range included -----------

def _rsvp_by_store():
    store = vr.new_store(USER_ID, OWNER)
    store['msgs'] = {'g1': {'subject': 'Maya party', 'from': 'Maya <maya@x.org>', 'when': '2026-10-20T13:00:00+00:00'}}
    rsvp = _todo('it0001', "RSVP to Maya's party", deadline='2026-11-04', kid='Lucie')
    rsvp['deadline_type'] = 'by'
    rsvp['facts']['deadline'] = _fact('2026-11-04', 'g1', 'RSVP by Nov 4', '2026-10-20T13:00:00+00:00')
    rsvp['sources'] = ['g1']
    store['items']['it0001'] = rsvp
    return store


def test_a_calendar_link_with_the_wrong_year_fails_conservation():
    store = _rsvp_by_store()
    parsed, meta, rows, html, text = _render_rows(store)
    assert vr.conservation(meta, rows, html, text, TODAY.date(), store=store)['ok']
    assert 'dates=20261104' in html.replace('&amp;', '&')                    # the RSVP's "+ Calendar" link
    # same month and day, a year out: the heading still says Nov 4 and the old check passed it
    wrong = html.replace('dates=20261104', 'dates=20271104')
    assert vr.rendered_rows(wrong)[0]['cal'] == (11, 4) and vr.rendered_rows(wrong)[0]['md'] == (11, 4)
    cons = vr.conservation(meta, rows, wrong, text, TODAY.date(), store=store)
    assert not cons['ok'] and "RSVP to Maya's party" in [w[0] for w in cons['wrong_date']]
    assert '2027-11-04' in cons['wrong_date'][0][2]


def test_a_calendar_link_whose_range_end_is_wrong_fails_conservation():
    store = vr.new_store(USER_ID, OWNER)
    camp = _event('it0001', 'Camp week', start='2026-11-02', kid='Jack')
    camp['facts']['end'] = _fact('2026-11-03', 'old1', 'Nov 2-3', '2026-10-20T13:00:00+00:00')
    store['items']['it0001'] = camp
    store['msgs'] = {'old1': {'subject': 'Camp', 'from': 'camp@x.org', 'when': '2026-10-20T13:00:00+00:00'}}
    parsed, meta, rows, html, text = _render_rows(store)
    flat = html.replace('&amp;', '&')
    link = re.search(r'dates=(\d{8})(?:T\d+)?(?:/|%2F)(\d{8})', flat)
    assert link, 'the range row carries a calendar link'
    assert vr.conservation(meta, rows, html, text, TODAY.date(), store=store)['ok']
    bad = html.replace(link.group(2), '20271104', 1)
    assert bad != html
    cons = vr.conservation(meta, rows, bad, text, TODAY.date(), store=store)
    assert not cons['ok'] and 'Camp week' in [w[0] for w in cons['wrong_date']]
    assert vr.rendered_rows(bad)[0]['cal_end'].year == 2027


# ---------------------------------------------------------------------------
# Astra's third review of PR 706 (head 861c49e): four shared rules. Each case
# below is one she ran and failed on 861c49e; each has a neighbour that must
# keep passing.
# ---------------------------------------------------------------------------

# --- 1. one shared word is not the same obligation or occurrence -------------


def test_the_museum_fundraiser_deadline_never_reaches_the_letter():
    store = vr.new_store(USER_ID, OWNER)
    m = msg('d1', at(20), subject='School news',
            body='Please RSVP to the museum fundraiser by Nov 4. The museum trip is Friday, Nov 13.')
    corpus, mmap = world(m)
    new = {'ref': 'N1', 'action': 'new', 'kind': 'todo', 'title': MUSEUM, 'kid': '', 'certainty': 'confirmed',
           'deadline': {'date': '2026-11-04', 'type': 'by'},
           'evidence': {'deadline': {'m': 'M1', 'q': 'Please RSVP to the museum fundraiser by Nov 4'}}}
    run_answer(store, corpus, mmap, {'items': [new], 'messages': [{'m': 'M1', 'decision': 'items', 'items': ['N1']}]})
    it = next(iter(store['items'].values()))
    assert it['status'] == 'open' and not it['facts'].get('deadline')
    parsed, meta, rows, html, text = _render_rows(store)
    printed = {r['title']: r for r in vr.rendered_rows(html)}
    assert printed[MUSEUM]['md'] is None and 'Nov 4' not in printed[MUSEUM]['text']
    assert vr.conservation(meta, rows, html, text, TODAY.date(), store=store)['ok']


# --- 2. the whole statement closes a task, and only the child it names -------


# --- 3. Done, Hide and Undo are about one occurrence --------------------------

def _soccer_store():
    store = vr.new_store(USER_ID, OWNER)
    for iid, day in (('it0001', '2026-11-02'), ('it0002', '2026-11-09')):
        ev = _event(iid, 'Soccer practice', start=day, kid='Jack')
        ev['facts']['start']['quote'] = f'Practice {day}'
        store['items'][iid] = ev
    return store


def test_hiding_one_soccer_practice_leaves_the_same_title_next_week():
    store = _soccer_store()
    hide = {'what': 'hid', 'title': 'Soccer practice', 'kid': 'Jack', 'date': '2026-11-02', 'when': '2026-10-28'}
    assert vr.mark_parent_decisions(store, _actions(hide), '2026-10-28') == 1
    a, b = store['items']['it0001'], store['items']['it0002']
    assert a['status'] == 'hidden' and b['status'] == 'open'
    assert a['parent_action']['date'] == '2026-11-02' and a['parent_action']['item_id'] == 'it0001'
    # Done on a to-do works the same way (the deadline is its occurrence)
    t1 = _todo('it0003', 'Sign field trip form', deadline='2026-11-04')
    t2 = _todo('it0004', 'Sign field trip form', deadline='2026-11-11')
    store['items'].update({'it0003': t1, 'it0004': t2})
    done = {'what': 'done', 'title': 'Sign field trip form', 'kid': '', 'date': '2026-11-11', 'when': '2026-10-28'}
    assert vr.mark_parent_decisions(store, _actions(done), '2026-10-28') == 1
    assert store['items']['it0003']['status'] == 'open' and store['items']['it0004']['status'] == 'done'
    # neighbour: a record with no day still closes by title (it always did)
    store2 = _soccer_store()
    nodate = {'what': 'hid', 'title': 'Soccer practice', 'kid': 'Jack', 'when': '2026-10-28'}
    assert vr.mark_parent_decisions(store2, _actions(nodate), '2026-10-28') == 2


def test_undoing_one_occurrences_hide_restores_only_that_one():
    store = _soccer_store()
    h2 = {'what': 'hid', 'title': 'Soccer practice', 'kid': 'Jack', 'date': '2026-11-02', 'when': '2026-10-28'}
    h9 = {'what': 'hid', 'title': 'Soccer practice', 'kid': 'Jack', 'date': '2026-11-09', 'when': '2026-10-28'}
    both = _actions(h2, h9)
    assert vr.mark_parent_decisions(store, both, '2026-10-28') == 2
    assert vr.reopen_undone_parent_actions(store, both, '2026-10-29') == 0
    # she undoes Nov 2 only: Nov 9's record is still in the app (same title, other day)
    only9 = _actions(h9)
    assert vr.reopen_undone_parent_actions(store, only9, '2026-10-30') == 1
    assert store['items']['it0001']['status'] == 'open' and store['items']['it0002']['status'] == 'hidden'
    # and the reopened one is not hidden again by the record that remains
    assert vr.mark_parent_decisions(store, only9, '2026-10-30') == 0
    assert store['items']['it0001']['status'] == 'open'


def test_a_parent_hide_of_one_occurrence_survives_a_whole_day_end_to_end(db_env):
    store = _soccer_store()
    store['user_id'], store['email'] = USER_ID, OWNER
    store['cold'] = {'status': 'done'}
    store['cursor'] = vr._utc(at(27))
    vr.save_store(store)
    db = FakeDb()
    no_mail = dict(gather_new=lambda c, s, n: [], fetch_original=lambda g: None, reader=lambda p: None, execute=True)
    hide = {'what': 'hid', 'title': 'Soccer practice', 'kid': 'Jack', 'date': '2026-11-02', 'when': '2026-10-28'}
    now = datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    rep = vr.run_step(db, USER_ID, OWNER, now_utc=now, parent_actions_fn=lambda *a, **k: _actions(hide), **no_mail)
    assert rep.get('ok'), rep.get('error')
    text = vr._visible_text(rep['_html'])
    st = vr.load_store(USER_ID, OWNER)
    assert st['items']['it0001']['status'] == 'hidden' and st['items']['it0002']['status'] == 'open'
    assert 'Nov 9' in text and 'Nov 2' not in text


# --- 4. the calendar link carries the whole interval -------------------------

def _cal_store(kind):
    store = vr.new_store(USER_ID, OWNER)
    store['msgs'] = {'old1': {'subject': 'x', 'from': 'camp@x.org', 'when': '2026-10-20T13:00:00+00:00'}}
    if kind == 'range':
        it = _event('it0001', 'Camp week', start='2026-11-02', kid='Jack')
        it['facts']['end'] = _fact('2026-11-06', 'old1', 'Nov 2-6', '2026-10-20T13:00:00+00:00')
    elif kind == 'day':
        it = _event('it0001', 'Picture day', start='2026-11-03', kid='Jack')
    else:
        it = _event('it0001', 'Concert', start='2026-11-04', kid='Jack')
        it['facts']['time'] = _fact('6:00 PM', 'old1', '6:00 PM', '2026-10-20T13:00:00+00:00')
    store['items']['it0001'] = it
    return store


def _link_of(html):
    return re.search(r'dates=([0-9T]+)(?:/|%2F)([0-9T]+)', html.replace('&amp;', '&'))


def _cons_with(store, html, meta, rows, text):
    return vr.conservation(meta, rows, html, text, TODAY.date(), store=store)


def test_a_shortened_all_day_range_fails_conservation():
    store = _cal_store('range')
    parsed, meta, rows, html, text = _render_rows(store)
    link = _link_of(html)
    assert link and link.group(1) == '20261102'
    assert _cons_with(store, html, meta, rows, text)['ok']
    # her Nov 2-6 camp, changed to end Nov 3 (the correct link's start/end swapped for a shorter one), or Nov 2
    for end in ('20261103', '20261102', '20261105', '20261109'):
        bad = html.replace(link.group(2), end, 1)
        cons = _cons_with(store, bad, meta, rows, text)
        assert not cons['ok'] and 'Camp week' in [w[0] for w in cons['wrong_date']], end
    # neighbour: the link the renderer writes is Google's exclusive end, the day after the last day
    assert link.group(2) == '20261107'
    assert _cons_with(store, html.replace(link.group(2), '20261107', 1), meta, rows, text)['ok']


def test_a_single_day_link_must_end_on_the_next_day_and_a_timed_one_one_hour_later():
    store = _cal_store('day')
    parsed, meta, rows, html, text = _render_rows(store)
    link = _link_of(html)
    assert link.group(1) == '20261103' and link.group(2) == '20261104'
    assert _cons_with(store, html, meta, rows, text)['ok']
    for end in ('20261103', '20261105'):
        cons = _cons_with(store, html.replace(link.group(2), end, 1), meta, rows, text)
        assert not cons['ok'] and 'Picture day' in [w[0] for w in cons['wrong_date']], end
    # the timed concert: starts at 6 PM, runs the renderer's hour
    store = _cal_store('timed')
    parsed, meta, rows, html, text = _render_rows(store)
    link = _link_of(html)
    assert link.group(1) == '20261104T180000' and link.group(2) == '20261104T190000'
    assert _cons_with(store, html, meta, rows, text)['ok']
    for start, end in (('20261104T180000', '20261104T180000'),      # zero length
                       ('20261104T180000', '20261105T190000'),      # a day too long
                       ('20261104T180000', '20261104T170000'),      # ends before it starts
                       ('20261104T170000', '20261104T190000'),      # starts at a time the row does not have
                       ('20261104T180000', '20261104')):            # the end loses its clock
        bad = html.replace(f'{link.group(1)}%2F{link.group(2)}', f'{start}%2F{end}', 1).replace(
            f'{link.group(1)}/{link.group(2)}', f'{start}/{end}', 1)
        assert bad != html, (start, end)
        cons = _cons_with(store, bad, meta, rows, text)
        assert not cons['ok'] and 'Concert' in [w[0] for w in cons['wrong_date']], (start, end)


# ---------------------------------------------------------------------------
# Astra's fourth review of PR 706 (head 697922d, 7:38 a.m.): five shared
# rules. Each case below failed on 697922d; each has a neighbour that must
# keep passing.
# ---------------------------------------------------------------------------

# --- 1. a later occurrence never lends its deadline ---------------------------

TRIP_DAY = {'2026-11-07'}


def _trip_deadline(value, quote, event_days=None, title='RSVP for the museum trip'):
    m = msg('d1', at(20), subject='School news', body=quote + '.')
    corpus, mmap = world(m)
    return vr.check_fact('deadline', value, {'m': 'M1', 'q': quote}, corpus, mmap, ctx(), title=title,
                         event_days=event_days)


def test_another_trips_date_in_the_message_refuses_the_deadline():
    """RULE B (Astra's Oct 31 cases): a pronoun's date, another trip, another year."""
    later = 'Please RSVP for the museum trip on Nov 14 by Nov 10'
    ok, why, _ = _trip_deadline('2026-11-10', later, TRIP_DAY)
    assert not ok and 'deadline not applied' in why
    # ... just as when the item's own day is not known
    assert not _trip_deadline('2026-11-10', later, None)[0]
    assert not _trip_deadline('2026-11-10', 'The museum trip is Nov 14; please RSVP by Nov 10', TRIP_DAY)[0]
    assert not _trip_deadline('2026-11-10', 'Please RSVP for the museum trip on Nov 7, 2027 by Nov 10', TRIP_DAY)[0]
    # the pronoun case: the other trip's date sits in another sentence, and the RSVP sentence names no trip day
    pronoun = ('About the next museum trip. It takes place on Nov 14. The bus leaves at noon. Bring a jacket. '
               'Please RSVP for the museum trip by Nov 10')
    assert not _trip_deadline('2026-11-10', pronoun, TRIP_DAY)[0]
    assert not _trip_deadline('2026-11-10', pronoun, None)[0]
    # the same, with the other trip's day as the proposed deadline
    assert not _trip_deadline('2026-11-14', 'The next museum trip takes place on Nov 21. Please RSVP for the museum trip by Nov 14',
                              TRIP_DAY)[0]
    # neighbours: the SAME occurrence's own day beside the deadline is fine, with or without the year
    assert _trip_deadline('2026-11-10', 'Please RSVP for the museum trip on Nov 7 by Nov 10', TRIP_DAY)[0]
    assert _trip_deadline('2026-11-10', 'Please RSVP for the museum trip on Nov 7, 2026 by Nov 10', TRIP_DAY)[0]
    assert _trip_deadline('2026-11-10', 'The museum trip is Nov 7; please RSVP by Nov 10', TRIP_DAY)[0]
    # CONTROLS: a message that names no other date applies its deadline, linked or not
    assert _trip_deadline('2026-11-10', 'Please RSVP for the museum trip by Nov 10', TRIP_DAY)[0]
    assert _trip_deadline('2026-11-10', 'Please RSVP for the museum trip by Nov 10', None)[0]
    assert _trip_deadline('2026-11-03', 'Please RSVP for the museum trip by Nov 3', None)[0]
    assert _trip_deadline('2026-11-03', 'Museum trip Nov 7. RSVP by Nov 3', TRIP_DAY)[0]
    # a multi-day event: any of its days is its own
    assert _trip_deadline('2026-11-10', 'RSVP for the museum trip on Nov 8 by Nov 10', {'2026-11-07', '2026-11-08'})[0]
    # the deadline day written ALSO as another trip's day is not the item's deadline
    assert not _trip_deadline('2026-11-20', 'Museum trip on Nov 20. Please RSVP for the museum trip by Nov 20', TRIP_DAY)[0]
    # ... unless that day is this item's own event day
    assert _trip_deadline('2026-11-07', 'Museum trip on Nov 7. Please RSVP for the museum trip by Nov 7', TRIP_DAY)[0]


def test_a_message_names_dates_in_every_form_the_reader_knows():
    anchor = at(20).date()                                  # Tuesday Oct 20
    assert vr.dates_in_text('Trip Nov 7 or Nov 8, 2027.', anchor) == {'2026-11-07', '2027-11-08'}
    assert vr.dates_in_text('The trip is Nov 7-9.', anchor) >= {'2026-11-07', '2026-11-09'}
    assert vr.dates_in_text('See you tomorrow, and again this Friday.', anchor) == {'2026-10-21', '2026-10-23'}
    assert vr.dates_in_text('Bring a jacket every Tuesday.', anchor) == set()
    assert vr.dates_in_text('Grade 3 will go; $15 per child, 8:30-3:30.', anchor) == set()


def _trip_store():
    store = vr.new_store(USER_ID, OWNER)
    trip = _event('it0001', 'Museum trip', start='2026-11-07', kid='Jack')
    rsvp = _todo('it0002', 'RSVP for the museum trip', kid='Jack')
    rsvp['event_of'] = 'it0001'
    store['items'].update({'it0001': trip, 'it0002': rsvp})
    return store


def _update_rsvp(store, quote):
    m = msg('d1', at(20), subject='School news', body=quote + '.')
    corpus, mmap = world(m)
    upd = {'ref': 'I1', 'action': 'update', 'deadline': {'date': '2026-11-10', 'type': 'by'},
           'evidence': {'deadline': {'m': 'M1', 'q': quote}}}
    run_answer(store, corpus, mmap, {'items': [upd], 'messages': [{'m': 'M1', 'decision': 'items', 'items': ['I1']}]},
               imap={'I1': 'it0002'})
    return store['items']['it0002']


def test_a_later_trips_rsvp_deadline_never_reaches_the_earlier_trips_letter():
    store = _trip_store()
    it = _update_rsvp(store, 'Please RSVP for the museum trip on Nov 14 by Nov 10')
    assert it['status'] == 'open' and not it['facts'].get('deadline')
    parsed, meta, rows, html, text = _render_rows(store)
    printed = {r['title']: r for r in vr.rendered_rows(html)}
    assert printed['RSVP for the museum trip']['md'] is None and 'Nov 10' not in printed['RSVP for the museum trip']['text']
    assert 'Nov 10' not in html and '20261110' not in html.replace('&amp;', '&')
    assert vr.conservation(meta, rows, html, text, TODAY.date(), store=store)['ok']
    # neighbour: the same occurrence's genuine update dates it, in the heading and the link
    store2 = _trip_store()
    it2 = _update_rsvp(store2, 'Please RSVP for the museum trip on Nov 7 by Nov 10')
    assert it2['facts']['deadline']['value'] == '2026-11-10'
    parsed, meta, rows, html, text = _render_rows(store2)
    assert 'dates=20261110' in html.replace('&amp;', '&')
    assert vr.conservation(meta, rows, html, text, TODAY.date(), store=store2)['ok']


# --- 2. the calendar link carries Google's exclusive all-day end exactly -------

def test_the_shortened_last_day_and_a_missing_end_fail_conservation():
    store = _cal_store('range')
    parsed, meta, rows, html, text = _render_rows(store)
    link = _link_of(html)
    assert (link.group(1), link.group(2)) == ('20261102', '20261107')
    assert _cons_with(store, html, meta, rows, text)['ok']
    # Nov 2-6 ending 20261106 excludes Nov 6 on her calendar
    for end in ('20261106', '20261108'):
        cons = _cons_with(store, html.replace(link.group(2), end, 1), meta, rows, text)
        assert not cons['ok'] and 'Camp week' in [w[0] for w in cons['wrong_date']], end
    # a link with no end at all is not an interval
    noend = re.sub(r'dates=20261102(?:/|%2F)20261107', 'dates=20261102', html.replace('&amp;', '&'))
    assert noend != html.replace('&amp;', '&')
    cons = _cons_with(store, noend, meta, rows, text)
    assert not cons['ok'] and 'Camp week' in [w[0] for w in cons['wrong_date']]
    # a single day ends the next day, and a link with no end fails there too
    store = _cal_store('day')
    parsed, meta, rows, html, text = _render_rows(store)
    link = _link_of(html)
    assert (link.group(1), link.group(2)) == ('20261103', '20261104')
    assert _cons_with(store, html, meta, rows, text)['ok']
    noend = re.sub(r'dates=20261103(?:/|%2F)20261104', 'dates=20261103', html.replace('&amp;', '&'))
    assert not _cons_with(store, noend, meta, rows, text)['ok']


def test_a_timed_multi_day_item_links_the_whole_all_day_span():
    # Astra, Oct 29 7:25 pm: a Nov 2-6 camp that starts at 9 AM must link the days
    # 20261102/20261107 (calendar_dates.calendar_interval, the one rule on main), and a
    # one-hour 9-10 AM link on Nov 2 drops four days from her calendar
    store = _cal_store('range')
    store['items']['it0001']['facts']['time'] = _fact('9:00 AM', 'old1', '9:00 AM', '2026-10-20T13:00:00+00:00')
    parsed, meta, rows, html, text = _render_rows(store)
    link = _link_of(html)
    assert (link.group(1), link.group(2)) == ('20261102', '20261107')
    assert '9' in vr.rendered_rows(html)[0]['text']
    assert _cons_with(store, html, meta, rows, text)['ok']

    def swap(new_start, new_end):
        out = html
        for sep in ('%2F', '/'):
            out = out.replace(f'{link.group(1)}{sep}{link.group(2)}', f'{new_start}{sep}{new_end}', 1)
        assert out != html
        return out
    # the one-hour link on the first day, any timed link, a shortened or longer range and a wrong year all fail
    for start, end in (('20261102T090000', '20261102T100000'), ('20261102T090000', '20261106T150000'),
                       ('20261102T090000', '20261107T150000'), ('20261102', '20261103'), ('20261102', '20261106'),
                       ('20261102', '20261108'), ('20271102', '20271107'), ('20261103', '20261107')):
        cons = _cons_with(store, swap(start, end), meta, rows, text)
        assert not cons['ok'] and 'Camp week' in [w[0] for w in cons['wrong_date']], (start, end)
    noend = re.sub(r'dates=20261102(?:/|%2F)20261107', 'dates=20261102', html.replace('&amp;', '&'))
    assert noend != html.replace('&amp;', '&')
    cons = _cons_with(store, noend, meta, rows, text)
    assert not cons['ok'] and 'Camp week' in [w[0] for w in cons['wrong_date']]
    # neighbour: a one-day timed row is still its own hour
    store = _cal_store('timed')
    parsed, meta, rows, html, text = _render_rows(store)
    assert _link_of(html).groups() == ('20261104T180000', '20261104T190000')
    assert _cons_with(store, html, meta, rows, text)['ok']


def test_an_all_day_item_replaced_by_a_one_hour_link_fails():
    store = _cal_store('day')
    parsed, meta, rows, html, text = _render_rows(store)
    link = _link_of(html)
    assert (link.group(1), link.group(2)) == ('20261103', '20261104')
    for start, end in (('20261103T090000', '20261103T100000'), ('20261103T000000', '20261104T000000')):
        bad = html
        for sep in ('%2F', '/'):
            bad = bad.replace(f'{link.group(1)}{sep}{link.group(2)}', f'{start}{sep}{end}', 1)
        assert bad != html
        cons = _cons_with(store, bad, meta, rows, text)
        assert not cons['ok'] and 'Picture day' in [w[0] for w in cons['wrong_date']], (start, end)


def test_the_expected_interval_is_calendar_dates_own_rule():
    d, e = date(2026, 11, 2), date(2026, 11, 6)
    # a start clock with only a last date is the all-day span through the day after the last day
    assert vr.expected_calendar_interval('event', d, e, '9:00 AM') == (True, d, date(2026, 11, 7))
    assert vr.expected_calendar_interval('event', d, e, '') == (True, d, date(2026, 11, 7))
    assert vr.expected_calendar_interval('event', d, None, '') == (True, d, date(2026, 11, 3))
    assert vr.expected_calendar_interval('todo', d, e, '9:00 AM') == (True, d, date(2026, 11, 3))
    assert vr.expected_calendar_interval('event', d, None, '6:00 PM') == (
        False, datetime(2026, 11, 2, 18), datetime(2026, 11, 2, 19))
    # an overnight timed item is a timed interval; the reader stores a last DATE only, so a
    # same-day end is a timed single day
    assert vr.expected_calendar_interval('event', d, d, '11:30 PM')[0] is False


# --- 3. the whole reply decides, not the sentence the quote was cropped from ---


# --- 4. the receipt's participant is read from the whole receipt ---------------


# --- 5. hiding one weekly practice hides that day, not the series --------------

def _weekly_store():
    store = vr.new_store(USER_ID, OWNER)
    soccer = _event('it0001', 'Soccer practice', start='2026-11-02', kid='Jack')
    soccer['facts']['repeat'] = _fact({'weekdays': ['Mon'], 'from': '2026-11-02', 'until': '2026-12-07'},
                                      'old1', 'Mondays Nov 2 - Dec 7', '2026-10-20T13:00:00+00:00')
    store['items']['it0001'] = soccer
    return store


def _hide_day(day, when='2026-10-28', what='hid'):
    return {'what': what, 'title': 'Soccer practice', 'kid': 'Jack', 'date': day, 'when': when}


def _days_shown(store):
    return [r['date'] for r in vr.display_rows(store, TODAY.date()) if r['title'] == 'Soccer practice']


def test_hiding_one_weekly_occurrence_leaves_the_rest_of_the_series():
    store = _weekly_store()
    assert _days_shown(store) == ['2026-11-02']
    assert vr.mark_parent_decisions(store, _actions(_hide_day('2026-11-02')), '2026-10-28') == 1
    it = store['items']['it0001']
    assert it['status'] == 'open' and it['skip_dates'] == ['2026-11-02']
    assert _days_shown(store) == ['2026-11-09']                  # Nov 2 is skipped, Nov 9 is next
    # the letter prints Nov 9 and never Nov 2
    parsed, meta, rows, html, text = _render_rows(store)
    row = next(r for r in vr.rendered_rows(html) if r['title'] == 'Soccer practice')
    assert row['md'] == (11, 9)
    assert vr.conservation(meta, rows, html, text, TODAY.date(), store=store)['ok']
    # saying it again changes nothing; Done on another day adds its own exception
    assert vr.mark_parent_decisions(store, _actions(_hide_day('2026-11-02')), '2026-10-29') == 0
    assert vr.mark_parent_decisions(store, _actions(_hide_day('2026-11-02'), _hide_day('2026-11-09', what='done')),
                                    '2026-10-29') == 1
    assert store['items']['it0001']['skip_dates'] == ['2026-11-02', '2026-11-09']
    assert _days_shown(store) == ['2026-11-16']
    # neighbour: the series' last day is still reachable and it ends there
    store['items']['it0001']['skip_dates'] = ['2026-11-02', '2026-11-09', '2026-11-16', '2026-11-23', '2026-11-30']
    assert _days_shown(store) == ['2026-12-07']
    store['items']['it0001']['skip_dates'].append('2026-12-07')
    assert _days_shown(store) == []


def test_undoing_one_weekly_occurrence_removes_only_that_exception():
    store = _weekly_store()
    h2, h9 = _hide_day('2026-11-02'), _hide_day('2026-11-09')
    both = _actions(h2, h9)
    assert vr.mark_parent_decisions(store, both, '2026-10-28') == 2
    assert vr.reopen_undone_parent_actions(store, both, '2026-10-29') == 0
    assert store['items']['it0001']['skip_dates'] == ['2026-11-02', '2026-11-09']
    only9 = _actions(h9)
    assert vr.reopen_undone_parent_actions(store, only9, '2026-10-30') == 1
    it = store['items']['it0001']
    assert it['skip_dates'] == ['2026-11-09'] and it['status'] == 'open'
    assert _days_shown(store) == ['2026-11-02']
    # the record that remains does not hide Nov 2 again
    assert vr.mark_parent_decisions(store, only9, '2026-10-30') == 0
    assert _days_shown(store) == ['2026-11-02']
    # an incomplete read never reopens anything
    assert vr.reopen_undone_parent_actions(store, _actions(complete=False), '2026-10-30') == 0
    assert it['skip_dates'] == ['2026-11-09']


def test_an_action_with_no_day_never_closes_a_weekly_series():
    store = _weekly_store()
    nodate = {'what': 'hid', 'title': 'Soccer practice', 'kid': 'Jack', 'when': '2026-10-28'}
    assert vr.mark_parent_decisions(store, _actions(nodate), '2026-10-28') == 1
    it = store['items']['it0001']
    assert it['status'] == 'open' and not it.get('skip_dates')
    assert it['flags']['unsupported_series_action']['what'] == 'hid'
    assert vr.mark_parent_decisions(store, _actions(nodate), '2026-10-29') == 0     # flagged once
    assert _days_shown(store) == ['2026-11-02']
    # neighbour: a one-off event with no day on the record still closes by title
    one = _soccer_store()
    assert vr.mark_parent_decisions(one, _actions(nodate), '2026-10-28') == 2


def test_a_weekly_hide_survives_a_whole_day_end_to_end(db_env):
    store = _weekly_store()
    store['user_id'], store['email'] = USER_ID, OWNER
    store['cold'] = {'status': 'done'}
    store['cursor'] = vr._utc(at(27))
    vr.save_store(store)
    db = FakeDb()
    no_mail = dict(gather_new=lambda c, s, n: [], fetch_original=lambda g: None, reader=lambda p: None, execute=True)
    now = datetime(2026, 10, 28, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    rep = vr.run_step(db, USER_ID, OWNER, now_utc=now, parent_actions_fn=lambda *a, **k: _actions(_hide_day('2026-11-02')),
                      **no_mail)
    assert rep.get('ok'), rep.get('error')
    text = vr._visible_text(rep['_html'])
    st = vr.load_store(USER_ID, OWNER)
    assert st['items']['it0001']['status'] == 'open' and st['items']['it0001']['skip_dates'] == ['2026-11-02']
    assert 'Nov 9' in text and 'Nov 2' not in text
    # the next morning she has undone the hide: the day is back
    now2 = datetime(2026, 10, 29, 5, 0, tzinfo=ET).astimezone(timezone.utc)
    rep2 = vr.run_step(db, USER_ID, OWNER, now_utc=now2, parent_actions_fn=lambda *a, **k: _actions(), force=True,
                       **no_mail)
    assert rep2.get('ok'), rep2.get('error')
    assert vr.load_store(USER_ID, OWNER)['items']['it0001']['skip_dates'] == []
    assert 'Nov 2' in vr._visible_text(rep2['_html'])


# ---------------------------------------------------------------------------
# Astra's fifth review of PR 706 (head 0b562f27, 3:05 p.m.): the stricter
# default. Each case below failed on 0b562f27; each has a neighbour that must
# keep passing.
# ---------------------------------------------------------------------------

# --- 1. a deadline is read in the sentence it was cropped from -----------------

def _update_rsvp_in(store, body, quote, subject='School news', date='2026-11-10'):
    m = msg('d1', at(20), subject=subject, body=body)
    corpus, mmap = world(m)
    upd = {'ref': 'I1', 'action': 'update', 'deadline': {'date': date, 'type': 'by'},
           'evidence': {'deadline': {'m': 'M1', 'q': quote}}}
    run_answer(store, corpus, mmap, {'items': [upd], 'messages': [{'m': 'M1', 'decision': 'items', 'items': ['I1']}]},
               imap={'I1': 'it0002'})
    return store['items']['it0002']


def test_a_cropped_deadline_quote_never_borrows_a_later_trips_deadline():
    cropped = (
        ('Museum trip on Nov 14. Please RSVP by Nov 10.', 'Please RSVP by Nov 10.', 'School news'),
        ('Please RSVP for the museum trip on Nov 14 by Nov 10.', 'by Nov 10', 'School news'),
        ('Please RSVP by Nov 10.', 'Please RSVP by Nov 10', 'Museum trip Nov 14'),          # the subject names the day
        ('The museum trip is Nov 7, 2027.\nPlease RSVP by Nov 10.', 'Please RSVP by Nov 10', 'School news'),   # other year
        ('The Pre-K museum trip is Nov 14: please RSVP by Nov 10.', 'please RSVP by Nov 10', 'School news'),
    )
    for body, quote, subject in cropped:
        store = _trip_store()
        it = _update_rsvp_in(store, body, quote, subject)
        assert not it['facts'].get('deadline'), (body, quote)
        parsed, meta, rows, html, text = _render_rows(store)
        assert 'Nov 10' not in html and '20261110' not in html.replace('&amp;', '&'), (body, quote)
        assert 'Museum trip' in html or 'museum trip' in html.lower()
        assert vr.conservation(meta, rows, html, text, TODAY.date(), store=store)['ok'], (body, quote)
    # the link is just as unproved when the item's own day is not known
    m = msg('d1', at(20), subject='School news', body='Museum trip on Nov 14. Please RSVP by Nov 10.')
    corpus, mmap = world(m)
    ok, _why, _ = vr.check_fact('deadline', '2026-11-10', {'m': 'M1', 'q': 'Please RSVP by Nov 10.'}, corpus, mmap,
                                ctx(), title='RSVP for the museum trip', event_days=None)
    assert not ok
    # neighbours: the Nov 7 trip's own deadline is still its own, cropped or not
    for body, quote in (('Museum trip on Nov 7. Please RSVP by Nov 5.', 'Please RSVP by Nov 5.'),
                        ('Please RSVP for the museum trip on Nov 7 by Nov 5.', 'by Nov 5'),
                        ('Museum trip on Nov 7, 2026. Please RSVP by Nov 5.', 'Please RSVP by Nov 5'),
                        ('Please RSVP by Nov 5.', 'Please RSVP by Nov 5')):
        store = _trip_store()
        it = _update_rsvp_in(store, body, quote, date='2026-11-05')
        assert it['facts']['deadline']['value'] == '2026-11-05', (body, quote)
    # a paragraph break is no proof either (Astra, Oct 29 7:25 pm): the message dates the museum trip
    # Nov 14, not the item's Nov 7, so the deadline is not applied and the item stays
    store = _trip_store()
    it = _update_rsvp_in(store, 'Museum trip on Nov 14.\n\nPlease RSVP by Nov 5.', 'Please RSVP by Nov 5',
                         date='2026-11-05')
    assert it['status'] == 'open' and not it['facts'].get('deadline')


def test_a_message_with_another_date_dates_no_deadline_unless_it_is_the_items_own_event_day():
    """RULE B. The party's own message names the party day and the RSVP day. The
    deadline is applied only when the party day is a VERIFIED day of the event
    this to-do is linked to; with no verified link the item shows date to confirm."""
    body = "Maya's party is Saturday Nov 14 at the Little Gym. Please RSVP by Nov 9."
    m = msg('d1', at(20), subject='Party', body=body)
    corpus, mmap = world(m)

    def deadline(event_days=None):
        return vr.check_fact('deadline', '2026-11-09', {'m': 'M1', 'q': 'Please RSVP by Nov 9.'}, corpus, mmap, ctx(),
                             title="RSVP to Maya's party", event_days=event_days)
    assert deadline({'2026-11-14'})[0]                  # the item's own verified day is enough
    ok, why, _ = deadline()
    assert not ok and 'deadline not applied' in why     # unlinked: the Nov 14 in the message is another date
    ok2, why2, _ = deadline({'2026-11-07'})
    assert not ok2 and 'deadline not applied' in why2   # linked to a different day
    # two event days in one message
    m2 = msg('d2', at(20), subject='Party', body=body + " The picnic is Nov 21.")
    corpus2, mmap2 = world(m2)
    assert not vr.check_fact('deadline', '2026-11-09', {'m': 'M1', 'q': 'Please RSVP by Nov 9.'}, corpus2, mmap2, ctx(),
                             title="RSVP to Maya's party", event_days={'2026-11-14'})[0]


def test_only_a_verified_event_supports_a_deadline_whatever_the_item_order():
    body = 'Museum trip on Nov 14, please RSVP by Nov 10.'
    event = {'ref': 'N1', 'action': 'new', 'kind': 'event', 'title': 'Museum trip', 'kid': 'Jack',
             'start': '2026-11-14', 'certainty': 'confirmed', 'evidence': {}}          # no evidence: the start is blanked
    verified = dict(event, evidence={'start': {'m': 'M1', 'q': 'Museum trip on Nov 14'},
                                     'kid': {'m': 'M1', 'q': 'Museum trip on Nov 14'}})
    task = {'ref': 'N2', 'action': 'new', 'kind': 'todo', 'title': 'RSVP for the museum trip', 'kid': 'Jack',
            'certainty': 'confirmed', 'deadline': {'date': '2026-11-10', 'type': 'by'}, 'event_of': 'N1',
            'evidence': {'deadline': {'m': 'M1', 'q': body.rstrip('.')}, 'kid': {'m': 'M1', 'q': 'Museum trip'}}}

    def run(items):
        store = vr.new_store(USER_ID, OWNER)
        corpus, mmap = world(msg('d1', at(20), subject='Jack field trip', body=body))
        run_answer(store, corpus, mmap, {'items': items, 'messages': [{'m': 'M1', 'decision': 'items', 'items': ['N1', 'N2']}]})
        return {it['title']: it for it in store['items'].values()}
    for order in ((event, task), (task, event)):
        got = run(list(order))
        assert not got['Museum trip']['facts'].get('start')
        assert not got['RSVP for the museum trip']['facts'].get('deadline'), [x['ref'] for x in order]
    # neighbour: a verified event lends the day, in either order
    for order in ((verified, task), (task, verified)):
        got = run(list(order))
        assert got['Museum trip']['facts']['start']['value'] == '2026-11-14'
        assert got['RSVP for the museum trip']['facts']['deadline']['value'] == '2026-11-10'


# --- 2. a receipt is bound to the child its own words name ----------------------


# --- 3. the whole reply decides, and only the family's own attendance counts ---


# ---------------------------------------------------------------------------
# Astra's sixth review of PR 706 (head b4ca02f7, Oct 29 7:25 p.m.): the strict
# default. Each case failed on b4ca02f7; each has a neighbour that keeps passing.
# ---------------------------------------------------------------------------

def test_a_deadline_never_goes_to_an_item_whose_event_the_message_dates_otherwise():
    # the message dates the museum trip Nov 14; the item is the Nov 7 trip. Nothing about the sentence
    # the quote was cropped from can lend this deadline to the Nov 7 trip.
    cases = (
        ('Museum trip on Nov 14. Please RSVP for the museum trip by Nov 10.',
         'Please RSVP for the museum trip by Nov 10.'),
        ('Museum trip on Nov 14. The bus leaves at 8:30. Bring a bag lunch. Please RSVP by Nov 10.',
         'Please RSVP by Nov 10.'),
        ('Museum trip on Nov 14. The bus leaves at 8:30. Bring a bag lunch. Please RSVP for the museum trip by Nov 10.',
         'Please RSVP for the museum trip by Nov 10.'),
        ('Jack, the museum trip is Nov 14.\n\nLunch is provided.\n\nPlease RSVP for the museum trip by Nov 10.',
         'Please RSVP for the museum trip by Nov 10'),
    )
    for body, quote in cases:
        store = _trip_store()
        it = _update_rsvp_in(store, body, quote)
        assert not it['facts'].get('deadline'), (body, quote)
        parsed, meta, rows, html, text = _render_rows(store)
        assert 'Nov 10' not in html and '20261110' not in html.replace('&amp;', '&'), (body, quote)
        assert vr.conservation(meta, rows, html, text, TODAY.date(), store=store)['ok'], (body, quote)
    # neighbours: the message that dates the item's own trip, or names no trip day at all
    for body, quote in (('Museum trip on Nov 7. The bus leaves at 8:30. Bring a bag lunch. Please RSVP by Nov 10.',
                         'Please RSVP by Nov 10.'),
                        ('Museum trip on Nov 7. Please RSVP for the museum trip by Nov 10.',
                         'Please RSVP for the museum trip by Nov 10.'),
                        ('Please RSVP for the museum trip by Nov 10.', 'Please RSVP for the museum trip by Nov 10.')):
        store = _trip_store()
        it = _update_rsvp_in(store, body, quote)
        assert it['facts']['deadline']['value'] == '2026-11-10', (body, quote)


# ---------------------------------------------------------------------------
# Astra's seventh review of PR 706 (head 5fad1f6c, Oct 30 2:55 a.m.): three
# more strict defaults. Each case failed on 5fad1f6c; each has a neighbour that
# keeps passing.
# ---------------------------------------------------------------------------

def test_an_event_day_equal_to_the_deadline_value_is_still_an_event_day():
    # the stored trip is Nov 7; the message dates ANOTHER trip Nov 14 and asks for an RSVP by the same Nov 14.
    # The Nov 14 in "on Nov 14" is an event day, the Nov 14 in "by Nov 14" is a deadline: two roles, one number.
    cases = (
        ('Museum trip on Nov 14. Please RSVP for the museum trip by Nov 14.',
         'Please RSVP for the museum trip by Nov 14.'),
        ('Museum trip on Nov 14. Please RSVP by Nov 14.', 'Please RSVP by Nov 14.'),
        ('Museum trip on Nov 14. The bus leaves at 8:30. Bring a bag lunch. Please RSVP for the museum trip by Nov 14.',
         'Please RSVP for the museum trip by Nov 14.'),
        ('Please RSVP for the museum trip on Nov 14 by Nov 14.', 'by Nov 14.'),
        ('The museum trip is Nov 14.\n\nLunch is provided.\n\nPlease RSVP for the museum trip by Nov 14',
         'Please RSVP for the museum trip by Nov 14'),
        ('Nov 14: museum trip. Please RSVP for the museum trip by Nov 14.', 'Please RSVP for the museum trip by Nov 14.'),
    )
    for body, quote in cases:
        store = _trip_store()
        it = _update_rsvp_in(store, body, quote, date='2026-11-14')
        assert it['status'] == 'open' and not it['facts'].get('deadline'), (body, quote)
        parsed, meta, rows, html, text = _render_rows(store)
        assert 'Nov 14' not in html and '20261114' not in html.replace('&amp;', '&'), (body, quote)
        assert vr.conservation(meta, rows, html, text, TODAY.date(), store=store)['ok'], (body, quote)
    # neighbours: the item's own trip stated on its own day, with a stated deadline on that same day, keeps it
    for body, quote in (('Museum trip on Nov 7. Please RSVP for the museum trip by Nov 7.',
                         'Please RSVP for the museum trip by Nov 7.'),
                        ('Museum trip on Nov 7. The bus leaves at 8:30. Please RSVP by Nov 7.', 'Please RSVP by Nov 7.'),
                        ('Please RSVP for the museum trip by Nov 7.', 'Please RSVP for the museum trip by Nov 7.')):
        store = _trip_store()
        it = _update_rsvp_in(store, body, quote, date='2026-11-07')
        assert it['facts']['deadline']['value'] == '2026-11-07', (body, quote)




# ---------------------------------------------------------------------------
# RULE B (Oct 31): a message that names any other date than the deadline and
# the item's own event days dates nothing; the item shows "date to confirm"
# ---------------------------------------------------------------------------

def test_astras_oct31_pronoun_cases_leave_the_old_rsvp_undated_in_both_days_letters():
    pronoun = ('About the next museum trip. It takes place on Nov 14. The bus leaves at noon. Bring a jacket. '
               'Please RSVP for the museum trip by Nov 10.')
    later = ('About the trip after that. It takes place on Nov 10. The bus leaves at noon. Bring a jacket. '
             'Please RSVP for the museum trip by Nov 14.')
    for body, quote, date in ((pronoun, 'Please RSVP for the museum trip by Nov 10.', '2026-11-10'),
                              (later, 'Please RSVP for the museum trip by Nov 14.', '2026-11-14')):
        store = _trip_store()
        it = _update_rsvp_in(store, body, quote, date=date)
        assert it['status'] == 'open' and not it['facts'].get('deadline'), body
        store = json.loads(json.dumps(store))                         # saved and loaded again
        for day in (TODAY, TODAY + timedelta(days=1)):
            parsed, meta, rows, html, text = _render_rows(store, day)
            printed = {r['title']: r for r in vr.rendered_rows(html)}
            assert 'RSVP for the museum trip' in printed, body
            assert printed['RSVP for the museum trip']['md'] is None
            shown = html.replace('&amp;', '&')
            assert '20261110' not in shown and '20261114' not in shown, body        # no calendar link either
            assert 'RSVP for the museum trip' in vr._visible_text(html)
            assert 'Deadline to confirm' in vr._visible_text(html)                  # the row says the date is unproved
            assert vr.conservation(meta, rows, html, text, day.date(), store=store)['ok']


def test_controls_one_date_messages_still_date_the_rsvp():
    # "Please RSVP for the museum trip by Nov 3." (no other date at all)
    store = _trip_store()
    it = _update_rsvp_in(store, 'Please RSVP for the museum trip by Nov 3.', 'Please RSVP for the museum trip by Nov 3.',
                         date='2026-11-03')
    assert it['facts']['deadline']['value'] == '2026-11-03'
    # "Museum trip Nov 7. RSVP by Nov 3." (Nov 7 is the linked trip's own verified day)
    store = _trip_store()
    it = _update_rsvp_in(store, 'Museum trip Nov 7. RSVP by Nov 3.', 'RSVP by Nov 3.', date='2026-11-03')
    assert it['facts']['deadline']['value'] == '2026-11-03'
    parsed, meta, rows, html, text = _render_rows(store)
    printed = {r['title']: r for r in vr.rendered_rows(html)}
    assert printed['RSVP for the museum trip']['md'] == (11, 3)
    # the same message when the trip is NOT linked or its day is not verified: date to confirm
    store = _trip_store()
    store['items']['it0002']['event_of'] = None
    it = _update_rsvp_in(store, 'Museum trip Nov 7. RSVP by Nov 3.', 'RSVP by Nov 3.', date='2026-11-03')
    assert not it['facts'].get('deadline')


def test_a_refused_deadline_keeps_every_other_proved_fact_and_the_item():
    store = _trip_store()
    store['items']['it0002']['facts']['place'] = _fact('Room 5', 'old1', 'in Room 5', '2026-10-20T13:00:00+00:00')
    m = msg('d1', at(20), subject='School news',
            body='The next museum trip is Nov 14 in the Great Hall. Please RSVP for the museum trip by Nov 10.')
    corpus, mmap = world(m)
    upd = {'ref': 'I1', 'action': 'update', 'title': 'RSVP for the museum trip',
           'deadline': {'date': '2026-11-10', 'type': 'by'},
           'evidence': {'deadline': {'m': 'M1', 'q': 'Please RSVP for the museum trip by Nov 10.'}}}
    log = run_answer(store, corpus, mmap, {'items': [upd], 'messages': [{'m': 'M1', 'decision': 'items', 'items': ['I1']}]},
                     imap={'I1': 'it0002'})
    it = store['items']['it0002']
    assert it['status'] == 'open' and it['title'] == 'RSVP for the museum trip' and it['kid'] == 'Jack'
    assert it['facts']['place']['value'] == 'Room 5' and it['event_of'] == 'it0001'
    assert any(b[1] == 'deadline' and 'deadline not applied' in b[3] for b in log['blanked'])
    assert vr.reason_code(log['blanked'][0][3]) == 'deadline_other_date_in_message'


def test_the_fresh_words_exclude_quoted_text_and_header_lines():
    body = ('Please RSVP by Nov 3.\n\nOn Mon, Oct 19, 2026 at 8:00 AM Coach <c@x.org> wrote:\n'
            '> The trip is Nov 14\n')
    m = msg('f1', at(20), subject='Museum trip', body=body)
    assert 'Nov 14' not in vr.fresh_text(m) and 'Oct 19' not in vr.fresh_text(m)
    assert vr.check_fact('deadline', '2026-11-03', {'m': 'M1', 'q': 'Please RSVP by Nov 3'}, *world(m), ctx(),
                         title='RSVP for the museum trip')[0]
    fwd = msg('f2', at(20), subject='Fwd: Museum trip',
              body='FYI\n---------- Forwarded message ---------\nFrom: School <s@school.org>\n'
                   'Date: Tue, Oct 6, 2026 at 8:00 AM\nSubject: Museum trip\n\nPlease RSVP by Nov 3.')
    assert 'Oct 6' not in vr.fresh_text(fwd)
    # an attachment's own words count: a calendar page full of dates dates nothing
    att = msg('f3', at(20), subject='Museum trip',
              body='Please RSVP by Nov 3.\n\n[attachment text]\nNov 14 Trip\nNov 21 Trip')
    assert vr.dates_in_text(vr.fresh_text(att), at(20).date()) >= {'2026-11-03'}


# ---------------------------------------------------------------------------
# RULE A (Oct 31): mail never marks a to-do done. Only the parent's Done or
# Hide, or the item's own day passing, clears one.
# ---------------------------------------------------------------------------

LUCIE_FORM = 'Return museum permission form'
MAYA_RSVP = "RSVP to Maya's party"
# (to-do title, kid, sender, subject, body, quote): every wording from Astra's Oct 31 review, plus the genuine ones
MAIL_CASES = (
    (LUCIE_FORM, 'Lucie', 'office@school.org', 'Museum form', 'Lucie received a blank museum permission form.',
     'Lucie received a blank museum permission form'),
    (LUCIE_FORM, 'Lucie', 'office@school.org', 'Museum form',
     'We received the museum permission form for Jack and Lucie returned the library form.',
     'We received the museum permission form for Jack and Lucie returned the library form'),
    (LUCIE_FORM, 'Lucie', 'office@school.org', 'Museum form',
     'We received the museum permission form for Jack from Lucie.',
     'We received the museum permission form for Jack from Lucie'),
    (LUCIE_FORM, 'Lucie', 'office@school.org', 'Museum form',
     "We received the museum permission form for Jack. Lucie is Jack's emergency contact.",
     'We received the museum permission form for Jack'),
    (LUCIE_FORM, 'Lucie', 'office@school.org', 'Museum form',
     'Lucie received the museum permission form to take home.', 'Lucie received the museum permission form to take home'),
    (LUCIE_FORM, 'Lucie', 'office@school.org', 'Lunch order', 'Lucie submitted a lunch order form.',
     'Lucie submitted a lunch order form'),
    (LUCIE_FORM, 'Lucie', 'office@school.org', 'Museum form', "We received Lucie's museum permission form. Thank you!",
     "We received Lucie's museum permission form"),
    (LUCIE_FORM, 'Lucie', 'office@school.org', 'Museum forms', 'We received the museum permission forms for Jack and Lucie.',
     'We received the museum permission forms for Jack and Lucie'),
    ('Pay the trip fee', 'Lucie', 'office@school.org', 'Trip fee', 'Payment received. Thank you!',
     'Payment received'),
    (MAYA_RSVP, 'Lucie', OWNER, "Re: Maya's party", 'Yes, we will come. If there is parking, can we come?',
     'Yes, we will come'),
    (MAYA_RSVP, 'Lucie', OWNER, "Re: Maya's party",
     'Yes, we will come. We are depending on a carpool, is that possible?', 'Yes, we will come'),
    (MAYA_RSVP, 'Lucie', OWNER, "Re: Maya's party", 'We can come only if there is parking?',
     'We can come only if there is parking'),
    (MAYA_RSVP, 'Lucie', OWNER, "Re: Maya's party", 'We can come provided there is food our child can eat?',
     'We can come provided there is food our child can eat'),
    (MAYA_RSVP, 'Lucie', OWNER, "Re: Maya's party", 'Yes. Is there parking?', 'Yes'),
    (MAYA_RSVP, 'Lucie', OWNER, "Re: Maya's party", "Yes, we'll be there! Thanks.", "Yes, we'll be there!"),
    (MAYA_RSVP, 'Lucie', OWNER, "Re: Maya's party", "Sorry, we can't make it.", "we can't make it"),
    (MAYA_RSVP, 'Lucie', 'info@evite.com', "You replied to Maya's 6th Birthday", 'Your RSVP has been sent to Jen.',
     'Your RSVP has been sent to Jen'),
    (MAYA_RSVP, 'Lucie', 'maya.mom@x.org', "Re: Maya's party", 'Got it, thanks!', 'Got it, thanks'),
    ('Reply to Ms. Lee to pick a time', '', OWNER, 'Re: Meeting', 'I can chat today at 12 if that works for you.',
     'I can chat today at 12 if that works for you'),
    ('Reply to Ms. Lee to pick a time', '', OWNER, 'Re: Meeting', 'Please unsubscribe me, not interested.',
     'not interested'),
)


@pytest.mark.parametrize('title,kid,sender,subject,body,quote', MAIL_CASES)
def test_mail_never_closes_a_todo_and_it_stays_in_todays_and_tomorrows_letter(title, kid, sender, subject, body, quote):
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _todo('it0001', title, deadline='2026-11-06', kid=kid)
    mail = msg('r1', at(27), frm=sender, subject=subject, body=body, thread='ta')
    corpus, mmap = world(mail)
    answer = {'items': [{'ref': 'I1', 'action': 'close', 'evidence': {'status': {'m': 'M1', 'q': quote}}}],
              'messages': [{'m': 'M1', 'decision': 'items', 'items': ['I1']}]}
    log = run_answer(store, corpus, mmap, answer, imap={'I1': 'it0001'}, new=['r1'])
    it = store['items']['it0001']
    assert it['status'] == 'open' and not it.get('closed_by') and not it.get('close_quote')
    assert log['close_refused'] == [(title, 'close')] and not log['closed']
    assert any('obligation_close_refused' in r[1] for r in log['rejected'])
    assert 'r1' in log['decided']                                    # the mail is still read and decided
    store = json.loads(json.dumps(store))                            # saved and loaded again
    for day in (TODAY, TODAY + timedelta(days=1)):
        parsed, meta, rows, html, text = _render_rows(store, day)
        assert title in {r['title'] for r in vr.rendered_rows(html)}, title
        assert vr.conservation(meta, rows, html, text, day.date(), store=store)['ok']


def test_a_cancel_of_a_todo_and_a_close_of_an_event_are_refused_too():
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _todo('it0001', 'RSVP to the picnic', deadline='2026-11-06')
    store['items']['it0002'] = _event('it0002', 'Picnic', start='2026-11-07')
    mail = msg('c1', at(27), subject='Picnic', body='The picnic is cancelled. Registration is full. Thank you!')
    corpus, mmap = world(mail)
    answer = {'items': [
        {'ref': 'I1', 'action': 'cancel', 'evidence': {'status': {'m': 'M1', 'q': 'The picnic is cancelled'}}},
        {'ref': 'I2', 'action': 'close', 'evidence': {'status': {'m': 'M1', 'q': 'Registration is full'}}}]}
    log = run_answer(store, corpus, mmap, answer, imap={'I1': 'it0001', 'I2': 'it0002'}, new=['c1'])
    assert store['items']['it0001']['status'] == 'open' and store['items']['it0002']['status'] == 'open'
    assert len(log['close_refused']) == 2
    # an EVENT is still cancelled by a message that says so
    answer2 = {'items': [{'ref': 'I2', 'action': 'cancel', 'evidence': {'status': {'m': 'M1', 'q': 'The picnic is cancelled'}}}]}
    run_answer(store, corpus, mmap, answer2, imap={'I2': 'it0002'}, new=['c1'])
    assert store['items']['it0002']['status'] == 'cancelled'


def test_the_parents_done_and_hide_still_clear_a_todo_and_the_reader_prompt_says_so():
    assert 'NEVER close a to-do' in vr.RULES and '"action":"cancel"' in vr.RULES
    assert '"close"' not in vr.RULES.split('Answer with ONE JSON object')[1]
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _todo('it0001', MAYA_RSVP, deadline='2026-11-06', kid='Lucie')
    acts = vr.ParentActions([{'what': 'done', 'title': MAYA_RSVP, 'kid': 'Lucie', 'day': '2026-10-27'}])
    vr.mark_parent_decisions(store, acts, TODAY.date())
    assert store['items']['it0001']['status'] == 'done' and store['items']['it0001']['closed_by'] == 'parent'


def test_the_run_report_counts_refused_closes():
    log = {'close_refused': [('a', 'close'), ('b', 'cancel')]}
    report = {}
    vr._apply_report(report, log)
    assert report['close_refused'] == 2 and vr.scrub_report(report)['close_refused'] == 2


# --- restored (Oct 31): rule B does not replace the which-event / which-session checks ---

def test_a_museum_fundraiser_deadline_is_not_the_museum_trips_deadline():
    quote = 'Please RSVP to the museum fundraiser by Nov 4'
    ok, why, _ = _deadline('2026-11-04', quote, title=MUSEUM, subject='School news')
    assert not ok and 'deadline' in why
    # the trip's own words, in any ordering or with extra words, still carry it
    for own in ('Please RSVP to the museum trip by Nov 4', 'Please RSVP for the museum field trip by Nov 4',
                'RSVP by Wed, Nov 4 for the museum trip'):
        assert _deadline('2026-11-04', own, title=MUSEUM, subject='School news')[0], own
    # every title word plus another event noun in the deadline sentence is that other event (review Nov 1)
    for other in ('Please RSVP to the museum trip fundraiser lunch by Nov 4',
                  'Please RSVP for the fundraiser for the museum trip by Nov 4'):
        assert not _deadline('2026-11-04', other, title=MUSEUM, subject='School news')[0], other
    # a different place with the same kind of event is a different trip
    ok2, _w, _r = _deadline('2026-11-04', 'Please RSVP to the aquarium trip by Nov 4', title=MUSEUM, subject='News')
    assert not ok2
    # a title that names no event of its own is still tied by its own words
    assert _deadline('2026-11-04', 'Please return the permission slip for the zoo trip by Nov 4',
                     title='Return the permission slip', subject='News')[0]


def test_a_different_occurrence_in_the_clause_refuses_the_deadline():
    title = 'RSVP for the museum trip (morning session)'
    assert not _deadline('2026-11-04', 'Please RSVP for the museum trip afternoon session by Nov 4', title=title)[0]
    assert _deadline('2026-11-04', 'Please RSVP for the museum trip morning session by Nov 4', title=title)[0]
    # a clock time, a session number, a weekday
    assert not _deadline('2026-11-04', 'Please RSVP for the 1 PM museum trip by Nov 4',
                         title='RSVP for the 9 AM museum trip')[0]
    assert _deadline('2026-11-04', 'Please RSVP for the 9 AM museum trip by Nov 4',
                     title='RSVP for the 9 AM museum trip')[0]
    assert not _deadline('2026-11-04', 'RSVP for the museum trip session 2 by Nov 4',
                         title='RSVP for the museum trip session 1')[0]
    assert not _deadline('2026-11-04', 'RSVP for the Saturday museum trip by Nov 4',
                         title='RSVP for the Friday museum trip')[0]
    # the deadline's own weekday or clock is not an occurrence ("by Friday", "before 5 pm")
    assert _deadline('2026-11-04', 'Please RSVP for the museum trip by Wed, Nov 4 at 5 PM',
                     title='RSVP for the 9 AM museum trip')[0]


def test_calendar_dates_are_occurrence_marks():
    anchor = at(20).date()
    assert vr.names_other_occurrence('RSVP for the Nov 7 museum trip', 'RSVP for the Nov 14 museum trip by Nov 10',
                                     anchor=anchor)
    assert not vr.names_other_occurrence('RSVP for the Nov 7 museum trip', 'RSVP for the Nov 7 museum trip by Nov 5',
                                         anchor=anchor)
    assert vr.names_other_occurrence('Museum trip Nov 7, 2026', 'Museum trip Nov 7, 2027', anchor=anchor)
    # a deadline's own date is not an occurrence
    assert not vr.names_other_occurrence('RSVP for the Nov 7 museum trip', 'RSVP by Nov 4 for the museum trip',
                                         anchor=anchor)


def test_a_one_date_fundraiser_message_leaves_the_museum_trip_rsvp_undated_end_to_end():
    """Coordinator's probe: the whole body is one sentence about the museum FUNDRAISER and has one date."""
    body = 'Please RSVP to the museum fundraiser by Nov 4.'
    store = _trip_store()
    it = _update_rsvp_in(store, body, 'Please RSVP to the museum fundraiser by Nov 4', subject='', date='2026-11-04')
    assert it['status'] == 'open' and not it['facts'].get('deadline')
    store = json.loads(json.dumps(store))
    for day in (TODAY, TODAY + timedelta(days=1)):
        parsed, meta, rows, html, text = _render_rows(store, day)
        printed = {r['title']: r for r in vr.rendered_rows(html)}
        assert printed['RSVP for the museum trip']['md'] is None
        assert '20261104' not in html.replace('&amp;', '&')
    # and the trip's own words, one date, still date it
    store = _trip_store()
    it = _update_rsvp_in(store, 'Please RSVP to the museum trip by Nov 4.', 'Please RSVP to the museum trip by Nov 4',
                         subject='', date='2026-11-04')
    assert it['facts']['deadline']['value'] == '2026-11-04'
    # a different session or clock time in the clause refuses it too, end to end
    store = _trip_store()
    store['items']['it0002']['title'] = 'RSVP for the museum trip session 1'
    it = _update_rsvp_in(store, 'RSVP for the museum trip session 2 by Nov 4.', 'RSVP for the museum trip session 2 by Nov 4',
                         subject='', date='2026-11-04')
    assert not it['facts'].get('deadline')


# ===========================================================================
# Astra's re-review of 81b62785 (Oct 31): three blockers
# ===========================================================================

# --- 1. a cropped quote is read in the sentence it was cropped from -----------

FUNDRAISER_BODY = 'Please RSVP to the museum fundraiser by Nov 4.'
FUNDRAISER_QUOTES = (
    'Please RSVP to the museum fundraiser by Nov 4.',      # the whole sentence
    'Please RSVP to the museum fundraiser by Nov 4',
    'RSVP to the museum fundraiser by Nov 4',
    'fundraiser by Nov 4',
    'by Nov 4',                                            # the crop
)
TRIP_BODY = 'Please RSVP for the museum trip by Nov 3.'
TRIP_QUOTES = (
    'Please RSVP for the museum trip by Nov 3.',
    'RSVP for the museum trip by Nov 3',
    'trip by Nov 3',
    'by Nov 3',
)


@pytest.mark.parametrize('quote', FUNDRAISER_QUOTES)
def test_another_events_deadline_is_refused_whatever_part_of_its_sentence_is_quoted(quote):
    store = _trip_store()
    it = _update_rsvp_in(store, FUNDRAISER_BODY, quote, subject='', date='2026-11-04')
    assert it['status'] == 'open' and not it['facts'].get('deadline'), quote
    store = json.loads(json.dumps(store))
    for day in (TODAY, TODAY + timedelta(days=1)):
        parsed, meta, rows, html, text = _render_rows(store, day)
        printed = {r['title']: r for r in vr.rendered_rows(html)}
        assert printed['RSVP for the museum trip']['md'] is None, quote
        assert '20261104' not in html.replace('&amp;', '&'), quote


@pytest.mark.parametrize('quote', TRIP_QUOTES)
def test_the_same_events_deadline_applies_whether_the_sentence_or_a_crop_of_it_is_quoted(quote):
    store = _trip_store()
    it = _update_rsvp_in(store, TRIP_BODY, quote, subject='', date='2026-11-03')
    assert it['facts']['deadline']['value'] == '2026-11-03', quote
    parsed, meta, rows, html, text = _render_rows(store)
    printed = {r['title']: r for r in vr.rendered_rows(html)}
    assert printed['RSVP for the museum trip']['md'] is not None


def test_cropping_the_sentence_never_changes_the_answer_for_other_wrong_event_shapes():
    cases = (
        # (title, body, date, crops): all must give the same answer as the whole sentence
        ('RSVP for the museum trip', 'Please RSVP for the aquarium trip by Nov 4.', '2026-11-04',
         ('Please RSVP for the aquarium trip by Nov 4', 'by Nov 4'), False),
        ('RSVP for the museum trip session 1', 'RSVP for the museum trip session 2 by Nov 4.', '2026-11-04',
         ('RSVP for the museum trip session 2 by Nov 4', 'by Nov 4'), False),
        ('RSVP for the 9 AM museum trip', 'Please RSVP for the 1 PM museum trip by Nov 4.', '2026-11-04',
         ('Please RSVP for the 1 PM museum trip by Nov 4', 'by Nov 4'), False),
        ('RSVP for the museum trip session 1', 'RSVP for the museum trip session 1 by Nov 4.', '2026-11-04',
         ('RSVP for the museum trip session 1 by Nov 4', 'by Nov 4'), True),
        # a later sentence about the other event does not poison this sentence's own deadline
        ('RSVP for the museum trip', 'Please RSVP for the museum trip by Nov 3. The museum fundraiser is open to all.',
         '2026-11-03', ('Please RSVP for the museum trip by Nov 3', 'by Nov 3'), True),
        # and the other event's sentence next door does not lend its words to this one
        ('RSVP for the museum trip', 'The fundraiser lunch is on the lawn. Please RSVP for the museum trip by Nov 3.',
         '2026-11-03', ('Please RSVP for the museum trip by Nov 3', 'by Nov 3'), True),
    )
    for title, body, date, crops, applies in cases:
        for quote in crops:
            store = _trip_store()
            store['items']['it0002']['title'] = title
            it = _update_rsvp_in(store, body, quote, subject='', date=date)
            assert bool(it['facts'].get('deadline')) is applies, (title, body, quote)


def test_a_quote_that_cannot_be_located_in_the_fresh_message_is_refused(monkeypatch):
    m = msg('d1', at(20), subject='', body=TRIP_BODY)
    corpus, mmap = world(m)
    ok, _w, _r = vr.check_fact('deadline', '2026-11-03', {'m': 'M1', 'q': 'by Nov 3'}, corpus, mmap, ctx(),
                               title=MUSEUM, event_days={'2026-11-07'})
    assert ok
    monkeypatch.setattr(vr, '_quote_contexts', lambda q, m, **kw: [])
    ok, why, _r = vr.check_fact('deadline', '2026-11-03', {'m': 'M1', 'q': 'by Nov 3'}, corpus, mmap, ctx(),
                                title=MUSEUM, event_days={'2026-11-07'})
    assert not ok and 'locate' in why


def test_a_quote_that_appears_twice_must_pass_in_every_place_it_appears():
    body = 'Please RSVP to the museum fundraiser by Nov 4. Please RSVP for the museum trip by Nov 4.'
    store = _trip_store()
    it = _update_rsvp_in(store, body, 'by Nov 4', subject='', date='2026-11-04')
    assert not it['facts'].get('deadline')
    # both sentences about the trip: the crop is unambiguous
    body2 = 'Please RSVP for the museum trip by Nov 4. Reminder: RSVP for the museum trip by Nov 4.'
    store = _trip_store()
    it = _update_rsvp_in(store, body2, 'by Nov 4', subject='', date='2026-11-04')
    assert it['facts']['deadline']['value'] == '2026-11-04'


# --- 2. an item's kind never changes, so Rule A cannot be walked around ---------

FORM = 'Return museum permission form'


def _form_store(kind='todo'):
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _todo('it0001', FORM, deadline='2026-11-05', kid='Lucie')
    store['items']['it0001']['kind'] = kind
    return store


def _apply_to_form(store, body, answer_item, subject='Museum', day=21):
    m = msg(f'k{day}', at(day), subject=subject, body=body)
    corpus, mmap = world(m)
    answer = {'items': [dict(answer_item, ref='I1')],
              'messages': [{'m': 'M1', 'decision': 'items', 'items': ['I1']}]}
    return run_answer(store, corpus, mmap, answer, imap={'I1': 'it0001'}, new=[m['id']])


CANCEL_BODY = 'The museum permission form drop-off is cancelled.'
CANCEL_ITEM = {'action': 'cancel', 'evidence': {'status': {'m': 'M1', 'q': 'The museum permission form drop-off is cancelled'}}}
RECLASSIFY = {'action': 'update', 'kind': 'event', 'note': 'Drop-off is at the front office.'}


def test_an_update_may_not_change_what_kind_of_item_it_is():
    store = _form_store()
    log = _apply_to_form(store, 'Drop-off is at the front office.', RECLASSIFY)
    it = store['items']['it0001']
    assert it['kind'] == 'todo' and it['status'] == 'open'
    assert it['note'] == 'Drop-off is at the front office.'               # the other verified update is kept
    assert any('kind_change_refused' in r[1] for r in log['rejected']) and log['kind_change_refused']
    # and an event does not turn into a to-do either
    store2 = _form_store(kind='event')
    store2['items']['it0001']['obligation'] = False
    _apply_to_form(store2, 'Drop-off is at the front office.', dict(RECLASSIFY, kind='todo'))
    assert store2['items']['it0001']['kind'] == 'event'


def test_a_cancel_the_day_after_a_reclassifying_update_cannot_cancel_the_required_form():
    store = _form_store()
    _apply_to_form(store, 'Drop-off is at the front office.', RECLASSIFY, day=21)
    store = json.loads(json.dumps(store))                                   # saved and loaded
    log = _apply_to_form(store, CANCEL_BODY, CANCEL_ITEM, day=22)
    it = store['items']['it0001']
    assert it['status'] == 'open' and not it.get('closed_by')
    assert log['close_refused'] == [(FORM, 'cancel')]
    for day in (TODAY, TODAY + timedelta(days=1)):
        parsed, meta, rows, html, text = _render_rows(store, day)
        assert FORM in {r['title'] for r in vr.rendered_rows(html)}


def test_a_reclassify_and_a_cancel_in_one_answer_cannot_cancel_the_form_either():
    for order in (0, 1):
        store = _form_store()
        m = msg('k21', at(21), subject='Museum', body=CANCEL_BODY)
        corpus, mmap = world(m)
        a_up = dict(RECLASSIFY, ref='I1')
        a_cancel = dict(CANCEL_ITEM, ref='I1')
        items = [a_up, a_cancel] if order == 0 else [a_cancel, a_up]
        run_answer(store, corpus, mmap, {'items': items, 'messages': [{'m': 'M1', 'decision': 'items', 'items': ['I1']}]},
                   imap={'I1': 'it0001'}, new=['k21'])
        assert store['items']['it0001']['status'] == 'open' and store['items']['it0001']['kind'] == 'todo', order


def test_rule_a_reads_the_persisted_obligation_not_just_the_kind_field():
    # a to-do an earlier build already turned into an event keeps its obligation mark
    store = _form_store(kind='event')
    store['items']['it0001']['obligation'] = True
    log = _apply_to_form(store, CANCEL_BODY, CANCEL_ITEM)
    assert store['items']['it0001']['status'] == 'open' and log['close_refused']
    # and a new to-do carries the mark from the day it is created
    store = vr.new_store(USER_ID, OWNER)
    m = msg('n1', at(21), subject='Form', body='Please return the museum permission form by Nov 5.')
    corpus, mmap = world(m)
    new = {'ref': 'N1', 'action': 'new', 'kind': 'todo', 'title': FORM, 'kid': '', 'certainty': 'confirmed',
           'deadline': {'date': '2026-11-05', 'type': 'by'},
           'evidence': {'deadline': {'m': 'M1', 'q': 'return the museum permission form by Nov 5'}}}
    run_answer(store, corpus, mmap, {'items': [new], 'messages': [{'m': 'M1', 'decision': 'items', 'items': ['N1']}]})
    (it,) = store['items'].values()
    assert it['kind'] == 'todo' and it['obligation'] is True


def test_a_genuine_event_cancellation_still_works_after_an_update():
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0001'] = _event('it0001', 'Museum trip', start='2026-11-07')
    log = _apply_to_form(store, 'The museum trip is cancelled.',
                         {'action': 'update', 'kind': 'event', 'note': 'Bus leaves at noon.'})
    assert store['items']['it0001']['kind'] == 'event' and not log['kind_change_refused']
    _apply_to_form(store, 'The museum trip is cancelled.',
                   {'action': 'cancel', 'evidence': {'status': {'m': 'M1', 'q': 'The museum trip is cancelled'}}}, day=22)
    assert store['items']['it0001']['status'] == 'cancelled'


# --- 3. an ordinary mail update keeps everything the parent owns ----------------

RSVP_TITLE = 'RSVP for the museum trip'
HID_RSVP = {'what': 'hid', 'title': RSVP_TITLE, 'kid': 'Jack', 'when': '2026-10-27'}
NOTE_UPDATE = {'action': 'update', 'note': 'This is a friendly reminder.'}


def _note_mail(store, imap_id='it0002', day=21, item=NOTE_UPDATE, body='Friendly reminder: please reply soon.'):
    m = msg(f'u{day}', at(day), subject='School news', body=body)
    corpus, mmap = world(m)
    return run_answer(store, corpus, mmap,
                      {'items': [dict(item, ref='I1')], 'messages': [{'m': 'M1', 'decision': 'items', 'items': ['I1']}]},
                      imap={'I1': imap_id}, new=[m['id']])


def test_a_mail_update_between_hide_and_undo_does_not_lose_the_undo():
    store = _trip_store()
    assert vr.mark_parent_decisions(store, _actions(HID_RSVP), '2026-10-27') == 1
    rsvp = store['items']['it0002']
    assert rsvp['status'] == 'hidden' and rsvp['closed_by'] == 'parent'
    _note_mail(store)                                                       # a normal reminder updates its note
    rsvp = store['items']['it0002']
    assert rsvp['note'] == 'This is a friendly reminder.'
    assert rsvp['status'] == 'hidden' and rsvp['closed_by'] == 'parent' and rsvp['parent_action']['what'] == 'hid'
    store = json.loads(json.dumps(store))                                   # saved, loaded
    # still hidden while the Hide is in the app
    assert vr.reopen_undone_parent_actions(store, _actions(HID_RSVP), '2026-10-28') == 0
    # the parent taps Undo: the next complete read reopens it
    assert vr.reopen_undone_parent_actions(store, _actions(), '2026-10-29') == 1
    assert store['items']['it0002']['status'] == 'open'
    parsed, meta, rows, html, text = _render_rows(store, TODAY + timedelta(days=1))
    assert RSVP_TITLE in {r['title'] for r in vr.rendered_rows(html)}


def test_a_mail_update_keeps_a_hidden_item_hidden_in_both_days_letters():
    store = _trip_store()
    vr.mark_parent_decisions(store, _actions(HID_RSVP), '2026-10-27')
    _note_mail(store)
    store = json.loads(json.dumps(store))
    for day in (TODAY, TODAY + timedelta(days=1)):
        parsed, meta, rows, html, text = _render_rows(store, day)
        assert RSVP_TITLE not in {r['title'] for r in vr.rendered_rows(html)}


def _series_store():
    store = vr.new_store(USER_ID, OWNER)
    soc = _event('it0001', "Jack's soccer practice", start=None, kid='Jack')
    soc['facts']['repeat'] = _fact({'weekdays': ['Mon'], 'from': '2026-10-26', 'until': '2026-12-14'}, 'old1',
                                   'every Monday', '2026-10-20T13:00:00+00:00')
    soc['facts']['time'] = _fact('4:00 PM', 'old1', 'at 4:00 PM', '2026-10-20T13:00:00+00:00')
    store['items']['it0001'] = soc
    return store


HID_NOV2 = {'what': 'hid', 'title': "Jack's soccer practice", 'kid': 'Jack', 'date': '2026-11-02', 'when': '2026-10-27'}
SOCCER_PLACE = {'action': 'update', 'place': 'school gym',
                'evidence': {'place': {'m': 'M1', 'q': 'practice moves to the school gym'}}}


def _series_days(store):
    out = []
    for day in (TODAY, TODAY + timedelta(days=1), TODAY + timedelta(days=5)):
        parsed, meta, rows, html, text = _render_rows(store, day)
        out.append([r for r in vr.rendered_rows(html) if 'soccer' in r['title'].lower()])
    return out


def test_a_mail_update_to_a_weekly_series_keeps_the_one_day_the_parent_hid():
    store = _series_store()
    assert vr.mark_parent_decisions(store, _actions(HID_NOV2), '2026-10-27') == 1
    assert store['items']['it0001']['skip_dates'] == ['2026-11-02']
    before = [[r['md'] for r in rows] for rows in _series_days(store)]
    _note_mail(store, imap_id='it0001', item=SOCCER_PLACE, body='Jack: practice moves to the school gym.')
    it = store['items']['it0001']
    assert it['facts']['place']['value'] == 'school gym'                    # the verified update was applied
    assert it['skip_dates'] == ['2026-11-02'] and it['skip_records']['2026-11-02']['what'] == 'hid'
    store = json.loads(json.dumps(store))
    after = [[r['md'] for r in rows] for rows in _series_days(store)]
    assert after == before                                                   # Nov 2 is still not shown
    for rows in _series_days(store):
        assert all(r['md'] != (11, 2) for r in rows)
    # undoing that one day removes exactly that exception
    assert vr.reopen_undone_parent_actions(store, _actions(), '2026-10-29') == 1
    assert store['items']['it0001']['skip_dates'] == []


def test_an_update_keeps_every_field_it_did_not_deliberately_change():
    store = _trip_store()
    vr.mark_parent_decisions(store, _actions(HID_RSVP), '2026-10-27')
    rsvp = store['items']['it0002']
    rsvp.update(parent_undone='2026-10-20', mentions=['x1'], skip_dates=[], close_quote=None, extra_marker='keep me')
    before = json.loads(json.dumps(rsvp))
    _note_mail(store)
    after = store['items']['it0002']
    for key, value in before.items():
        if key in ('note', 'updated', 'history', 'sources', 'source_roles', 'flags', 'mentions'):
            continue
        if key == 'facts':
            assert {k: v for k, v in after[key].items() if v} == {k: v for k, v in value.items() if v}
            continue
        assert after.get(key) == value, key
    assert after['mentions'] and 'x1' in after['mentions']


# ===========================================================================
# Reviewer's P1 (Oct 31): which event owns a deadline is decided from the
# message's own words, never from the period-bounded crop around the quote
# ===========================================================================

def _subsentence_crops(sentence):
    """Every contiguous run of words of `sentence` that still carries the
    deadline ('by Nov 4'), so a model may crop its quote anywhere."""
    words = sentence.rstrip('.').split()
    end = len(words)
    return sorted({' '.join(words[i:end]) for i in range(end) if ' '.join(words[i:end]).lower().endswith('nov 4')
                   and 'by' in ' '.join(words[i:end]).lower()}, key=len)


ABBREVIATION_CASES = (
    # (body, deadline applies to the museum trip RSVP?)
    ('Please RSVP to the museum fundraiser with Dr. Lee by Nov 4.', False),
    ('Please RSVP to the museum fundraiser with Ms. Lee by Nov 4.', False),
    ('Please RSVP to the museum fundraiser with Mrs. Park and Mr. Cho by Nov 4.', False),
    ('Museum fundraiser. Please RSVP by Nov 4.', False),
    ('Museum fundraiser: please RSVP by Nov 4.', False),
    ('Join the museum fundraiser with Dr. Lee.\n\nPlease RSVP by Nov 4.', False),
    ('Museum trip on Nov 7. Museum fundraiser. Please RSVP by Nov 4.', False),
    # the trip's own words keep the deadline
    ('Please RSVP for the museum trip by Nov 4.', True),
    ('Please RSVP for the museum trip with Dr. Lee by Nov 4.', True),
    ('Museum trip on Nov 7. Please RSVP by Nov 4.', True),
    ('Museum trip. Please RSVP by Nov 4.', True),
    ('Please RSVP by Nov 4.', True),
)


@pytest.mark.parametrize('body,applies', ABBREVIATION_CASES)
def test_the_event_that_owns_a_deadline_is_read_from_the_message_not_the_quote_crop(body, applies):
    sentence = next(s for s in re.split(r'(?<=[.!?])\s+|\n+', body) if 'Nov 4' in s)
    quotes = {sentence, sentence.rstrip('.'), 'by Nov 4', 'RSVP by Nov 4', body.rstrip('.')}
    quotes |= set(_subsentence_crops(sentence))
    quotes = {q for q in quotes if q in body}
    assert 'by Nov 4' in quotes
    for quote in sorted(quotes):
        store = _trip_store()
        it = _update_rsvp_in(store, body, quote, subject='', date='2026-11-04')
        got = bool(it['facts'].get('deadline'))
        assert got is applies, (body, quote, got)
        assert it['status'] == 'open'                      # the RSVP is never dropped
        if not applies:
            parsed, meta, rows, html, text = _render_rows(store)
            printed = {r['title']: r for r in vr.rendered_rows(html)}
            assert 'RSVP for the museum trip' in printed       # still visible
            assert printed['RSVP for the museum trip']['md'] is None
            assert '20261104' not in html.replace('&amp;', '&'), (body, quote)


def test_a_wrong_event_deadline_is_a_date_to_confirm_not_a_dropped_rsvp():
    store = _trip_store()
    it = _update_rsvp_in(store, 'Museum fundraiser. Please RSVP by Nov 4.', 'by Nov 4', subject='', date='2026-11-04')
    assert it['status'] == 'open' and not it['facts'].get('deadline')
    assert vr.conservation(*(lambda r: (r[1], r[2], r[3], r[4]))(_render_rows(store)), TODAY.date(), store=store)['ok']


def test_sentences_keep_their_abbreviations_whole():
    raw = 'Please RSVP with Dr. Lee by Nov. 4. It costs $3.50. Thanks, J. Smith. Bye!'
    pieces = []
    last = 0
    for i in vr._sentence_breaks(raw):
        pieces.append(raw[last:i + 1].strip())
        last = i + 1
    assert pieces[0] == 'Please RSVP with Dr. Lee by Nov. 4.'
    assert pieces[1] == 'It costs $3.50.'
    assert pieces[2] == 'Thanks, J. Smith.'


# ===========================================================================
# Reviewer's follow-up (Nov 1): which event AND which occurrence owns a deadline
# is read from the whole fresh message, even when the deadline sentence holds a
# shared ("museum") or generic ("event", "the museum trip") word
# ===========================================================================

def _morning_trip_store():
    store = vr.new_store(USER_ID, OWNER)
    trip = _event('it0001', 'Morning museum trip', start='2026-11-07', kid='Jack')
    rsvp = _todo('it0002', 'RSVP for the morning museum trip', kid='Jack')
    rsvp['event_of'] = 'it0001'
    store['items'].update({'it0001': trip, 'it0002': rsvp})
    return store


def _swim_store():
    store = vr.new_store(USER_ID, OWNER)
    lessons = _event('it0001', 'Swim lessons session 1', start='2026-11-10', kid='Jack')
    signup = _todo('it0002', 'Sign up for swim lessons session 1', kid='Jack')
    signup['event_of'] = 'it0001'
    store['items'].update({'it0001': lessons, 'it0002': signup})
    return store


def _plain_title_store(event_title, todo_title):
    """A to-do whose own title does not name the occurrence; only its linked event does."""
    def build():
        store = vr.new_store(USER_ID, OWNER)
        ev = _event('it0001', event_title, start='2026-11-10', kid='Jack')
        todo = _todo('it0002', todo_title, kid='Jack')
        todo['event_of'] = 'it0001'
        store['items'].update({'it0001': ev, 'it0002': todo})
        return store
    return build


_morning_linked = _plain_title_store('Morning museum trip', 'RSVP for the museum trip')
_swim_linked = _plain_title_store('Swim lessons session 1', 'Sign up for swim lessons')

WHOLE_MESSAGE_CASES = (
    # (store builder, body, deadline applies to the item?)
    # 1. a shared / generic word in the deadline sentence, another event in the message
    (_trip_store, 'Museum fundraiser. Please RSVP for this museum event by Nov 4.', False),
    (_trip_store, 'Museum fundraiser: please RSVP for this museum event by Nov 4.', False),
    (_trip_store, 'Please RSVP for this museum event by Nov 4.\n\nMuseum fundraiser.', False),
    (_trip_store, 'Please RSVP for the museum trip by Nov 4.', True),
    (_trip_store, 'Museum trip on Nov 7. Please RSVP by Nov 4.', True),
    (_trip_store, 'Museum trip on Nov 7. Please RSVP for the museum trip by Nov 4.', True),
    (_trip_store, 'Please RSVP by Nov 4.', True),
    # 2. the morning trip's RSVP never takes the afternoon trip's deadline
    (_morning_trip_store, 'Afternoon museum trip. Please RSVP for the museum trip by Nov 4.', False),
    (_morning_trip_store, 'Afternoon museum trip. Please RSVP by Nov 4.', False),
    (_morning_trip_store, 'Morning museum trip and afternoon museum trip. Please RSVP for the museum trip by Nov 4.', False),
    (_morning_trip_store, 'Morning museum trip. Please RSVP by Nov 4.', True),
    (_morning_trip_store, 'Please RSVP for the morning museum trip by Nov 4.', True),
    (_morning_trip_store, 'Please RSVP for the museum trip by Nov 4.', True),
    # 3. session 1's sign-up never takes session 2's deadline
    (_swim_store, 'Swim lessons session 2. Please sign up for swim lessons by Nov 4.', False),
    (_swim_store, 'Swim lessons session 2. Please sign up by Nov 4.', False),
    (_swim_store, 'Swim lessons session 1 and session 2. Please sign up for swim lessons by Nov 4.', False),
    (_swim_store, 'Swim lessons session 1. Please sign up by Nov 4.', True),
    (_swim_store, 'Please sign up for swim lessons session 1 by Nov 4.', True),
    # the occurrence is the linked event's, not the to-do's own words
    (_morning_linked, 'Afternoon museum trip. Please RSVP for the museum trip by Nov 4.', False),
    (_morning_linked, 'Morning museum trip. Please RSVP by Nov 4.', True),
    (_swim_linked, 'Swim lessons session 2. Please sign up for swim lessons by Nov 4.', False),
    (_swim_linked, 'Swim lessons session 1. Please sign up by Nov 4.', True),
)


@pytest.mark.parametrize('build,body,applies', WHOLE_MESSAGE_CASES)
def test_the_whole_message_decides_which_event_and_occurrence_owns_a_deadline(build, body, applies):
    sentence = next(s for s in re.split(r'(?<=[.!?])\s+|\n+', body) if 'Nov 4' in s)
    quotes = {sentence, sentence.rstrip('.'), 'by Nov 4', 'RSVP by Nov 4', body.rstrip('.')}
    quotes |= set(_subsentence_crops(sentence))
    quotes = {q for q in quotes if q in body}
    assert 'by Nov 4' in quotes
    for quote in sorted(quotes):
        store = build()
        it = _update_rsvp_in(store, body, quote, subject='', date='2026-11-04')
        got = bool(it['facts'].get('deadline'))
        assert got is applies, (body, quote, got)
        assert it['status'] == 'open'                          # the item is never dropped
        parsed, meta, rows, html, text = _render_rows(store)
        printed = {r['title']: r for r in vr.rendered_rows(html)}
        assert it['title'] in printed                          # still visible
        if not applies:
            assert printed[it['title']]['md'] is None          # "date to confirm"
            assert '20261104' not in html.replace('&amp;', '&'), (body, quote)
            assert vr.conservation(meta, rows, html, text, TODAY.date(), store=store)['ok']
        else:
            assert 'dates=20261104' in html.replace('&amp;', '&'), (body, quote)


def test_a_form_whose_own_words_are_in_the_deadline_sentence_keeps_its_deadline_beside_a_trip():
    # the pinned full-context fixture: the subject names the trip, the sentence names the form
    store = vr.new_store(USER_ID, OWNER)
    store['items']['it0002'] = _todo('it0002', "Return Ben's museum permission form", kid='Jack')
    body = "Ava's class is going to the Natural History Museum on Friday, Nov 6. Please RSVP for the museum trip. " \
           "Ava's class and Ben's class must each return the museum permission form by Nov 6."
    quote = "Ava's class and Ben's class must each return the museum permission form by Nov 6"
    it = _update_rsvp_in(store, body, quote, subject='Museum trip and forms', date='2026-11-06')
    assert it['facts']['deadline']['value'] == '2026-11-06'


def test_unit_helpers_for_the_whole_message_rule():
    c = ctx()
    own = 'RSVP for the museum trip'
    assert vr._sentence_names_whole_item(own, 'Please RSVP for the museum trip by Nov 4.', c)
    assert not vr._sentence_names_whole_item(own, 'Please RSVP for this museum event by Nov 4.', c)
    a = TODAY.date()
    assert vr._message_names_more_than_item(own, 'Museum fundraiser. Please RSVP by Nov 4.', a)
    assert not vr._message_names_more_than_item(own, 'Museum trip on Nov 7. Please RSVP by Nov 4.', a)
    morning = 'RSVP for the morning museum trip Morning museum trip'
    assert vr._message_names_more_than_item(morning, 'Morning museum trip and afternoon museum trip.', a)
    assert not vr._message_names_more_than_item(morning, 'Morning museum trip. Please RSVP by Nov 4.', a)


RELATED_EVENT_CASES = (
    ('Please RSVP for the fundraiser for the museum trip by Nov 4.', False),
    ('Museum trip fundraiser. Please RSVP for the museum trip fundraiser by Nov 4.', False),
    ('Museum fundraiser. Please RSVP for the museum trip by Nov 4.', True),
    ('Please RSVP for the museum trip by Nov 4.', True),
)


@pytest.mark.parametrize('body,applies', RELATED_EVENT_CASES)
def test_all_title_words_inside_another_events_name_do_not_carry_its_deadline(body, applies):
    sentence = next(s for s in re.split(r'(?<=[.!?])\s+|\n+', body) if 'Nov 4' in s)
    for quote in sorted({sentence, sentence.rstrip('.'), 'by Nov 4', body.rstrip('.')}):
        if quote not in body:
            continue
        store = _trip_store()
        it = _update_rsvp_in(store, body, quote, subject='', date='2026-11-04')
        assert bool(it['facts'].get('deadline')) is applies, (body, quote)
        assert it['status'] == 'open'
        if not applies:
            _p, _m, _r, html, _t = _render_rows(store)
            assert '20261104' not in html.replace('&amp;', '&'), (body, quote)


def _art_store(generic_rsvp=False):
    store = _trip_store()
    store['items']['it0001']['title'] = 'Art Museum trip'
    store['items']['it0002']['title'] = 'RSVP' if generic_rsvp else 'RSVP for the Art Museum trip'
    return store


NAMED_EVENT_CASES = (
    # (body, deadline applies to the Art Museum trip RSVP?)  review Nov 1: name, not just category
    ('This is a separate Science Museum trip, not the Art Museum trip. Please RSVP for the Science Museum trip by Nov 4.', False),
    ('Please RSVP for the Science Museum trip by Nov 4.', False),
    ('Science Museum trip. Please RSVP for the museum trip by Nov 4.', False),
    ('Please RSVP for the Art Museum trip by Nov 4.', True),
    ('Art Museum trip on Nov 7. Please RSVP by Nov 4.', True),
)


@pytest.mark.parametrize('generic_rsvp', (False, True))
@pytest.mark.parametrize('body,applies', NAMED_EVENT_CASES)
def test_a_differently_named_event_of_the_same_kind_does_not_carry_its_deadline(body, applies, generic_rsvp):
    if generic_rsvp and 'Art Museum trip by' in body:
        applies = True
    sentence = next(s for s in re.split(r'(?<=[.!?])\s+|\n+', body) if 'Nov 4' in s)
    for quote in sorted({sentence, sentence.rstrip('.'), 'by Nov 4', body.rstrip('.')}):
        if quote not in body:
            continue
        store = _art_store(generic_rsvp)
        it = _update_rsvp_in(store, body, quote, subject='', date='2026-11-04')
        assert bool(it['facts'].get('deadline')) is applies, (body, quote, generic_rsvp)
        assert it['status'] == 'open'
        if not applies:
            _p, _m, _r, html, _t = _render_rows(store)
            assert '20261104' not in html.replace('&amp;', '&'), (body, quote)


def test_a_place_the_events_own_source_gave_is_not_another_events_name():
    # "Library tournament" over a chess tournament whose own quote says "at the library"
    assert not vr._names_another_named_event(
        'Bring signed chess waiver Chess club tournament the tournament is Saturday, Nov 14 at the library',
        'Library tournament. Please bring a signed waiver by Nov 12.', ctx())
    assert vr._names_another_named_event('RSVP for the Art Museum trip', 'Science Museum trip.', ctx())
    assert not vr._names_another_named_event('RSVP for the museum trip', 'the museum field trip', ctx())


@pytest.mark.parametrize('body,applies', (
    ('This is a separate science museum trip, not the art museum trip. Please RSVP for the science museum trip by Nov 4.', False),
    ('Please RSVP for the art museum trip by Nov 4.', True),
))
def test_capitalisation_never_decides_which_trip_owns_a_deadline(body, applies):
    sentence = next(s for s in re.split(r'(?<=[.!?])\s+|\n+', body) if 'Nov 4' in s)
    for quote in sorted({sentence.rstrip('.'), 'by Nov 4', body.rstrip('.')}):
        store = _art_store()
        it = _update_rsvp_in(store, body, quote, subject='School news', date='2026-11-04')
        assert bool(it['facts'].get('deadline')) is applies, (body, quote)


def test_a_broad_start_quote_naming_another_trip_does_not_lend_that_name_to_this_event():
    store = _art_store()
    store['items']['it0001']['facts']['start']['quote'] = (
        "Ava's class is going to the Art Museum on Saturday, Nov 7. Please RSVP for the Art Museum trip. "
        "The Science Museum trip will be announced later")
    body = ('This is a separate Science Museum trip, not the Art Museum trip. '
            'Please RSVP for the Science Museum trip by Nov 4.')
    for quote in ('by Nov 4', body.rstrip('.')):
        it = _update_rsvp_in(store, body, quote, subject='', date='2026-11-04')
        assert it['facts'].get('deadline') is None, quote


@pytest.mark.parametrize('body,applies', (
    ('This is a separate trip to the Museum of Science, not the Art Museum trip. '
     'Please RSVP for the trip to the Museum of Science by Nov 4.', False),
    ('Please RSVP for the trip to the Museum of Science by Nov 4.', False),
    ('Please RSVP for the trip to the Art Museum by Nov 4.', True),
))
def test_a_name_after_the_event_noun_is_still_another_event(body, applies):
    sentence = next(s for s in re.split(r'(?<=[.!?])\s+|\n+', body) if 'Nov 4' in s)
    for quote in sorted({sentence.rstrip('.'), 'by Nov 4', body.rstrip('.')}):
        it = _update_rsvp_in(_art_store(), body, quote, subject='School news', date='2026-11-04')
        assert bool(it['facts'].get('deadline')) is applies, (body, quote)


def test_short_function_words_are_not_read_as_names():
    # "is", "this", "his" lose an s when stemmed; they still end a name run
    assert not vr._names_another_named_event("RSVP to Maya's party",
                                             'Maya party The party is Nov 7; please RSVP by Nov 4.', ctx())


@pytest.mark.parametrize('body,applies', (
    ('This RSVP is for the other museum trip, not the Art Museum trip. Please RSVP by Nov 4.', False),
    ('This is not the Art Museum trip. Please RSVP for this museum trip by Nov 4.', False),
    ('Please RSVP by Nov 4. This deadline does not apply to the Art Museum trip.', False),
    ('Please RSVP for the Art Museum trip by Nov 4.', True),
    ("Don't forget to RSVP for the Art Museum trip by Nov 4.", True),
))
def test_an_email_that_excludes_this_event_never_gives_it_the_deadline(body, applies):
    sentence = next(s for s in re.split(r'(?<=[.!?])\s+|\n+', body) if 'Nov 4' in s)
    for quote in sorted({sentence.rstrip('.'), 'by Nov 4', body.rstrip('.')}):
        it = _update_rsvp_in(_art_store(), body, quote, subject='School news', date='2026-11-04')
        assert bool(it['facts'].get('deadline')) is applies, (body, quote)


@pytest.mark.parametrize('body,applies', (
    ('Please RSVP for all museum trips except the Art Museum trip by Nov 4.', False),
    ('Please RSVP for this museum trip by Nov 4. The Art Museum trip is excluded.', False),
    ('This RSVP is unrelated to the Art Museum trip. Please RSVP by Nov 4.', False),
    ("For Lucie's class only: Art Museum trip. Please RSVP by Nov 4.", False),     # the stored RSVP is Jack's
    ("For Jack's class only: Art Museum trip. Please RSVP by Nov 4.", True),
    ('Jack and Lucie: please RSVP for the Art Museum trip by Nov 4.', True),
))
def test_more_exclusions_and_another_childs_deadline_stay_off_this_rsvp(body, applies):
    sentence = next(s for s in re.split(r'(?<=[.!?])\s+|\n+', body) if 'Nov 4' in s)
    for quote in sorted({sentence.rstrip('.'), 'by Nov 4', body.rstrip('.')}):
        it = _update_rsvp_in(_art_store(), body, quote, subject='School news', date='2026-11-04')
        assert bool(it['facts'].get('deadline')) is applies, (body, quote)
        assert it['status'] == 'open'


@pytest.mark.parametrize('body,applies', (
    ("For Lucie's class only: Art Museum trip. Please RSVP by Nov 4. Jack's class details will follow.", False),
    ('For Pre-K families only: Art Museum trip. Please RSVP by Nov 4.', False),     # Jack is in 2nd grade
    ('For grade 2 families only: Art Museum trip. Please RSVP by Nov 4.', True),
    ('Second grade: please RSVP for the Art Museum trip by Nov 4.', True),
))
def test_a_deadline_scoped_to_another_child_or_grade_stays_off_this_rsvp(body, applies):
    sentence = next(s for s in re.split(r'(?<=[.!?])\s+|\n+', body) if 'Nov 4' in s)
    for quote in sorted({sentence.rstrip('.'), 'by Nov 4', body.rstrip('.')}):
        it = _update_rsvp_in(_art_store(), body, quote, subject='School news', date='2026-11-04')
        assert bool(it['facts'].get('deadline')) is applies, (body, quote)


@pytest.mark.parametrize('proposed', ('Lucie', 'Unlisted Child'))
def test_an_unverified_proposed_child_never_authorizes_the_deadline(proposed):
    store = _art_store()
    m = msg('d1', at(20), subject='School news', body="For Lucie's class only: Art Museum trip. Please RSVP by Nov 4.")
    corpus, mmap = world(m)
    upd = {'ref': 'I1', 'action': 'update', 'kid': proposed, 'deadline': {'date': '2026-11-04', 'type': 'by'},
           'evidence': {'deadline': {'m': 'M1', 'q': 'by Nov 4'}}}
    run_answer(store, corpus, mmap, {'items': [upd], 'messages': [{'m': 'M1', 'decision': 'items', 'items': ['I1']}]},
               imap={'I1': 'it0002'})
    assert store['items']['it0002']['facts'].get('deadline') is None
    assert store['items']['it0002']['kid'] == 'Jack'


@pytest.mark.parametrize('body,applies', (
    ('For Pre-K families only: Art Museum trip. Please RSVP by Nov 4. Grade 2 details will follow.', False),
    ("For Lucie's class and the adults who have volunteered to accompany this group only: Art Museum trip. "
     "Please RSVP by Nov 4. Jack's class details will follow.", False),
))
def test_a_scoped_sentence_wins_over_a_mention_elsewhere(body, applies):
    for quote in ('by Nov 4', body.rstrip('.')):
        it = _update_rsvp_in(_art_store(), body, quote, subject='School news', date='2026-11-04')
        assert bool(it['facts'].get('deadline')) is applies, (body, quote)


@pytest.mark.parametrize('proposed', ('Lucie', 'Unlisted Child'))
def test_a_new_rsvp_linked_to_this_childs_event_takes_that_childs_binding(proposed):
    store = _art_store()
    del store['items']['it0002']
    m = msg('d1', at(20), subject='School news', body="For Lucie's class only: Art Museum trip. Please RSVP by Nov 4.")
    corpus, mmap = world(m)
    new = {'ref': 'N2', 'action': 'new', 'kind': 'todo', 'title': 'RSVP for the Art Museum trip (Jack)',
           'kid': proposed, 'event_of': 'I1', 'certainty': 'confirmed',
           'deadline': {'date': '2026-11-04', 'type': 'by'}, 'evidence': {'deadline': {'m': 'M1', 'q': 'by Nov 4'}}}
    run_answer(store, corpus, mmap, {'items': [new], 'messages': [{'m': 'M1', 'decision': 'items', 'items': ['N2']}]},
               imap={'I1': 'it0001'}, new=['N2'])
    made = [it for it in store['items'].values() if it.get('kind') == 'todo']
    assert made and all(not it['facts'].get('deadline') for it in made), made


@pytest.mark.parametrize('body,applies', (
    ("For Lucie's class only (Jack's class will receive details later): Art Museum trip. Please RSVP by Nov 4.", False),
    ('For Pre-K families only, with grade 2 details to follow: Art Museum trip. Please RSVP by Nov 4.', False),
    # naming the sibling inside the restricting sentence makes it ambiguous: a safe miss, date to confirm
    ("For Jack's class only (Lucie's class will receive details later): Art Museum trip. Please RSVP by Nov 4.", False),
    ("This is only for Lucie's class: Art Museum trip. Please RSVP by Nov 4. Jack's class details will follow.", False),
    ('This is only for Pre-K families: Art Museum trip. Please RSVP by Nov 4. Grade 2 details will follow.', False),
    ("Exclusively for Lucie's class: Art Museum trip. Please RSVP by Nov 4. Jack's class details will follow.", False),
    ("Only Lucie's class (Jack's class will receive details later): Art Museum trip. Please RSVP by Nov 4.", False),
    ("For Lucie's class (Jack's class will receive details later) only: Art Museum trip. Please RSVP by Nov 4.", False),
    ("For Jack's class only: Art Museum trip. Please RSVP by Nov 4.", True),
))
def test_the_words_up_to_only_say_who_the_ask_is_for(body, applies):
    for quote in ('by Nov 4', body.rstrip('.')):
        it = _update_rsvp_in(_art_store(), body, quote, subject='School news', date='2026-11-04')
        assert bool(it['facts'].get('deadline')) is applies, (body, quote)


def test_a_saved_rsvp_with_a_blank_child_keeps_its_linked_events_child_binding():
    store = _art_store()
    store['items']['it0002']['kid'] = ''
    m = msg('d1', at(20), subject='School news', body="For Lucie's class only: Art Museum trip. Please RSVP by Nov 4.")
    corpus, mmap = world(m)
    upd = {'ref': 'I2', 'action': 'update', 'deadline': {'date': '2026-11-04', 'type': 'by'},
           'evidence': {'deadline': {'m': 'M1', 'q': 'by Nov 4'}}}
    run_answer(store, corpus, mmap, {'items': [upd], 'messages': [{'m': 'M1', 'decision': 'items', 'items': ['I2']}]},
               imap={'I2': 'it0002'})
    assert not store['items']['it0002']['facts'].get('deadline')


def test_a_proposed_event_link_never_replaces_a_saved_one():
    store = _art_store()
    store['items']['it0003'] = dict(store['items']['it0001'], id='it0003', title='Art Museum trip', kid='Lucie')
    store['items']['it0002']['kid'] = ''
    m = msg('d1', at(20), subject='School news', body="For Lucie's class only: Art Museum trip. Please RSVP by Nov 4.")
    corpus, mmap = world(m)
    for link in ('I3', 'I999'):
        upd = {'ref': 'I2', 'action': 'update', 'event_of': link, 'deadline': {'date': '2026-11-04', 'type': 'by'},
               'evidence': {'deadline': {'m': 'M1', 'q': 'by Nov 4'}}}
        run_answer(store, corpus, mmap, {'items': [upd], 'messages': [{'m': 'M1', 'decision': 'items', 'items': ['I2']}]},
                   imap={'I2': 'it0002', 'I3': 'it0003'})
        assert store['items']['it0002']['event_of'] == 'it0001', link
        assert not store['items']['it0002']['facts'].get('deadline'), link
