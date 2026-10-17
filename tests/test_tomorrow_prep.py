"""One sentence with what tomorrow needs (tomorrow_prep.py, 2026-10-08,
founder-only). Every word is a printing to-do's own words, backed by one
of her emails; nothing is combined or invented; OFF is byte-identical.
"""
import os
import sys
from datetime import date, datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tomorrow_prep as tp
from database import Database
from digest_sender import DigestSender

FOUNDER = 'alixgrosbard@gmail.com'
STRANGER = 'someone.else@example.com'
TODAY = date(2026, 10, 9)
TOMORROW = date(2026, 10, 10)


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.delenv(tp.FLAG, raising=False)
    monkeypatch.delenv(tp.ACCOUNTS_ENV, raising=False)


def _todo(task, due='2026-10-10', child='Lucie', src='g1', **extra):
    row = {'action_id': f'a-{task[:8]}', 'task': task, 'deadline': due,
           'child': child, 'source_email_id': src, 'gmail_id': src,
           'source_subject': task, 'source_sender': 'office@school.org'}
    row.update(extra)
    return row


def _event(title, day='2026-10-10', **extra):
    row = {'event_id': f'e-{title[:8]}', 'title': title, 'date': day,
           'source_email_id': 'g9', 'gmail_id': 'g9'}
    row.update(extra)
    return row


# ---- gating ------------------------------------------------------------

def test_founder_only_and_the_switch_wins(monkeypatch):
    assert tp.enabled_for(FOUNDER) and not tp.enabled_for(STRANGER)
    monkeypatch.setenv(tp.FLAG, '0')
    assert not tp.enabled_for(FOUNDER)
    monkeypatch.delenv(tp.FLAG)
    monkeypatch.setenv(tp.ACCOUNTS_ENV, STRANGER)
    assert not tp.enabled_for(FOUNDER) and not tp.enabled_for(STRANGER)


# ---- what counts ---------------------------------------------------------

def test_prep_due_tomorrow_and_a_real_ask_due_tomorrow_both_count():
    rows = [
        ('action', _todo('Wear a white shirt for the concert')),
        ('action', _todo('Sign the permission slip', child='Jack', src='g2')),
    ]
    text = tp.build(rows, TOMORROW)
    assert text == ('Tomorrow needs a little prep: Lucie: wear a white shirt '
                    'for the concert; Jack: sign the permission slip (due tomorrow).')


def test_the_gray_prep_line_under_tomorrows_event_counts_with_its_source():
    event = _event('Fall concert', _prep_actions=[
        _todo('Bring the black shoes', due='', src='g3')])
    rows = [('event', event)]
    assert tp.build(rows, TOMORROW) == (
        'Tomorrow needs a little prep: Lucie: bring the black shoes.')
    # The same event on another day says nothing about tomorrow.
    assert tp.build([('event', _event('Fall concert', day='2026-10-12',
                                      _prep_actions=event['_prep_actions']))],
                    TOMORROW) == ''


def test_a_prep_todo_the_writer_tied_to_tomorrows_event_counts():
    rows = [('action', _todo('Pack a lunch', due='',
                             related_event_date='2026-10-10'))]
    assert tp.build(rows, TOMORROW) == 'Tomorrow needs a little prep: Lucie: pack a lunch.'
    # A real ask only tied to the event (not due tomorrow) is not prep.
    rows = [('action', _todo('Pay the $20 fee', due='',
                             related_event_date='2026-10-10'))]
    assert tp.build(rows, TOMORROW) == ''


def test_only_her_emails_back_a_line():
    rows = [
        ('action', _todo('Wear red', src='sms-123')),
        ('action', _todo('Bring a snack', src='upload-abc')),
        ('action', _todo('Bring sneakers', src='')),
        ('action', _todo('Wear the team shirt', src='fwd-77')),
    ]
    assert tp.build(rows, TOMORROW) == (
        'Tomorrow needs a little prep: Lucie: wear the team shirt.')


def test_other_days_canceled_rows_and_events_themselves_do_not_count():
    rows = [
        ('action', _todo('Wear red', due='2026-10-09')),
        ('action', _todo('Bring cleats', due='2026-10-11')),
        ('action', _todo('Bring a hat', _state_status='canceled')),
        ('event', _event('Bring shoes for gym')),
    ]
    assert tp.build(rows, TOMORROW) == ''


def test_three_at_most_then_a_count_and_no_repeats():
    rows = [('action', _todo(f'Bring item {n}', src=f'g{n}')) for n in range(5)]
    rows.append(('action', _todo('Bring item 0', src='g9')))
    text = tp.build(rows, TOMORROW)
    assert text == ('Tomorrow needs a little prep: Lucie: bring item 0; '
                    'Lucie: bring item 1; Lucie: bring item 2; and 2 more.')


def test_words_are_the_rows_own_words():
    assert tp.phrase(_todo('RSVP for the party'), False) == \
        'Lucie: RSVP for the party (due tomorrow)'
    assert tp.phrase(_todo('Bring Jack\'s cleats.', child=''), True) == "bring Jack's cleats"
    assert tp.phrase(_todo('Wear red', child='Jack,Lucie'), True) == 'Jack & Lucie: wear red'
    assert tp.phrase(_todo('Wear red', child='Family'), True) == 'wear red'


def test_the_html_and_text_carry_the_same_sentence():
    text = 'Tomorrow needs a little prep: Lucie: wear red.'
    html = tp.render_html(text)
    assert tp.MARKER in html and 'Tomorrow needs a little prep</strong>: Lucie: wear red.' in html
    assert tp.render_text(text) == [text, '']
    assert tp.render_html('') == '' and tp.render_text('') == []


# ---- the letter ----------------------------------------------------------

_SEQ = [0]


def _family(tmp_path, email=FOUNDER):
    _SEQ[0] += 1
    db = Database(db_path=str(tmp_path / f'prep{_SEQ[0]}.db'))
    user_id = db.create_user(email, f'google-prep-{_SEQ[0]}', 'A')
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=user_id)
    sender._v2_local_now_cache = datetime.fromisoformat(
        '2026-10-09T07:00:00-04:00')
    sender._cached_user_email = email
    return sender


def _parsed():
    return {'_one_brain_two_layer': True,
            'events': [
                {'event_id': 'e1', 'title': 'Soccer practice', 'date': '2026-10-09',
                 'time': '3:30 PM', 'child': 'Jack', 'source_email_id': 'g1',
                 'gmail_id': 'g1'},
                {'event_id': 'e2', 'title': 'Fall concert', 'date': '2026-10-10',
                 'time': '6:00 PM', 'child': 'Lucie', 'source_email_id': 'g2',
                 'gmail_id': 'g2'},
            ],
            'action_items': [
                {'action_id': 'a1', 'task': 'Sign the permission slip',
                 'deadline': '2026-10-10', 'child': 'Jack',
                 'source_email_id': 'g3', 'gmail_id': 'g3',
                 'source_subject': 'Permission slip'},
            ]}


def test_the_founders_morning_letter_carries_the_sentence(tmp_path):
    sender = _family(tmp_path)
    html = sender._generate_html_v2_one_brain(_parsed(), 3)
    text = sender._generate_text_one_brain(_parsed())
    assert tp.MARKER in html
    assert 'Jack: sign the permission slip (due tomorrow).' in html
    assert 'Tomorrow needs a little prep: Jack: sign the permission slip (due tomorrow).' in text
    # In the opening, before the first section heading.
    assert html.index(tp.MARKER) < html.index('<!--dn-eyebrow-->')


def test_an_evening_letter_says_nothing(tmp_path):
    sender = _family(tmp_path)
    sender._evening_letter_active_cache = True
    html = sender._generate_html_v2_one_brain(_parsed(), 3)
    assert tp.MARKER not in html


def test_everyone_else_renders_the_same_bytes(tmp_path, monkeypatch):
    sender = _family(tmp_path, email=STRANGER)
    html_off = sender._generate_html_v2_one_brain(_parsed(), 3)
    text_off = sender._generate_text_one_brain(_parsed())
    assert tp.MARKER not in html_off and 'little prep' not in text_off
    monkeypatch.setattr(DigestSender, '_one_brain_tomorrow_prep_html',
                        lambda self, rows: '')
    monkeypatch.setattr(DigestSender, '_one_brain_tomorrow_prep_text',
                        lambda self, rows: [])
    assert sender._generate_html_v2_one_brain(_parsed(), 3) == html_off
    assert sender._generate_text_one_brain(_parsed()) == text_off


def test_the_switch_off_renders_the_founder_the_old_bytes(tmp_path, monkeypatch):
    sender = _family(tmp_path)
    monkeypatch.setenv(tp.FLAG, '0')
    assert tp.MARKER not in sender._generate_html_v2_one_brain(_parsed(), 3)
