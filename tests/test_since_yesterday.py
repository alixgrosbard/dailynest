"""The letter opens with what is new or changed since the last one
(since_yesterday.py, 2026-10-08, founder-only).

What these tests hold:

  1. OFF, and for every family not on the list, the letter is byte-identical
     and no note is written into the stored copy.
  2. Only two kinds of line ever print: a date/time/place a NEWER email
     moved, and a row from a school or program the last letter did not
     know. Our own edits, a parent's own forward, a store-carried row and a
     published-calendar day are never "news" (Alix, Oct 7-8: "why would we
     flag it that way?", "that was my mistake and points at the real rule").
  3. The note the next letter compares against lives in the stored copy
     and never rides to the inbox.
"""
import os
import sys
from datetime import date, datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import letter_fit
import since_yesterday as sy
from database import Database
from digest_sender import DigestSender

FOUNDER = 'alixgrosbard@gmail.com'
STRANGER = 'someone.else@example.com'
TODAY = date(2026, 10, 9)
# The previous letter went out Oct 8, 7:01am ET (11:01 UTC). An email Gmail
# received after that is fresh; one before it is not news, whatever its id.
SINCE = '2026-10-08 11:01:00'
FRESH_MS = str(int(datetime(2026, 10, 8, 15, 0, tzinfo=timezone.utc).timestamp() * 1000))
STALE_MS = str(int(datetime(2026, 10, 7, 15, 0, tzinfo=timezone.utc).timestamp() * 1000))


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv(sy.FLAG, raising=False)
    monkeypatch.delenv(sy.ACCOUNTS_ENV, raising=False)


# ---- gating ------------------------------------------------------------

def test_founder_is_on_by_default_and_a_stranger_is_not():
    assert sy.enabled_for(FOUNDER)
    assert sy.enabled_for(FOUNDER.upper())
    assert not sy.enabled_for(STRANGER)
    assert not sy.enabled_for('')


def test_the_switch_turns_it_off_for_everyone(monkeypatch):
    monkeypatch.setenv(sy.FLAG, '0')
    assert not sy.enabled_for(FOUNDER)


def test_the_account_list_can_only_narrow(monkeypatch):
    monkeypatch.setenv(sy.ACCOUNTS_ENV, STRANGER)
    assert not sy.enabled_for(FOUNDER)   # narrowed away
    assert not sy.enabled_for(STRANGER)  # never widened
    monkeypatch.setenv(sy.ACCOUNTS_ENV, FOUNDER)
    assert sy.enabled_for(FOUNDER)


# ---- the note ----------------------------------------------------------

def _event(eid, title, day, src, **extra):
    row = {'event_id': eid, 'title': title, 'date': day,
           'source_email_id': src, 'gmail_id': src,
           '_source_received_at': FRESH_MS,
           'source_subject': title, 'source_sender': 'office@school.org'}
    row.update(extra)
    return row


def _todo(aid, task, due, src, **extra):
    row = {'action_id': aid, 'task': task, 'deadline': due,
           'source_email_id': src, 'gmail_id': src,
           '_source_received_at': FRESH_MS,
           'source_subject': task, 'source_sender': 'office@school.org'}
    row.update(extra)
    return row


def _note(rows, at='2026-10-08T07:01:00-04:00'):
    return {'v': 1, 'at': at, 'rows': rows}


def test_note_round_trips_through_the_stored_html_and_never_mails():
    rows = sy.snapshot_rows([
        ('event', _event('e1', 'Picture Day', '2026-10-27', 'g1',
                         time='9:00 AM', location='Gym', child='Jack')),
        ('action', _todo('a1', 'RSVP for Homecoming', '2026-10-20', 'g2')),
    ])
    assert rows[0] == {'k': 'event', 'id': 'e1', 'src': 'g1', 'd': '2026-10-27',
                       't': '9:00 AM', 'loc': 'Gym', 'title': 'Picture Day',
                       'child': 'Jack'}
    assert rows[1]['k'] == 'action' and rows[1]['d'] == '2026-10-20'
    stored = sy.embed('<html><body>letter</body></html>', rows, '2026-10-08T07:01')
    assert '<!--dn-since:' in stored
    note = sy.extract(stored)
    assert note['rows'] == rows and note['at'] == '2026-10-08T07:01'
    assert '<!--dn-since:' not in letter_fit.mailed_html(stored)
    assert sy.extract(letter_fit.mailed_html(stored)) is None
    # Embedding twice keeps one note.
    again = sy.embed(stored, rows[:1], '2026-10-09')
    assert again.count('<!--dn-since:') == 1
    assert sy.extract(again)['at'] == '2026-10-09'


def test_a_stored_letter_without_a_note_gives_no_baseline():
    assert sy.extract('<html><body>old letter</body></html>') is None
    assert sy.extract('<!--dn-since:not*valid-->') is None


# ---- the two kinds of line ----------------------------------------------

def test_a_new_row_from_a_new_email_is_news():
    note = _note([{'k': 'event', 'id': 'e1', 'src': 'g1', 'd': '2026-10-24',
                   't': '', 'loc': '', 'title': 'Homecoming', 'child': ''}])
    current = [
        ('event', _event('e1', 'Homecoming', '2026-10-24', 'g1')),
        ('action', _todo('a9', 'RSVP for ECFS Homecoming', '2026-10-20', 'g7')),
    ]
    lines = sy.compare(note, current, TODAY, since=SINCE)
    assert [(l['kind'], l['row_kind']) for l in lines] == [('new', 'action')]
    assert sy.render_text(lines, note, TODAY)[2] == (
        'RSVP for ECFS Homecoming: New to-do, due Tue, Oct 20.')


def test_a_new_row_minted_from_an_email_the_last_letter_knew_is_not_news():
    note = _note([{'k': 'event', 'id': 'e1', 'src': 'g1', 'd': '2026-10-24',
                   't': '', 'loc': '', 'title': 'Homecoming', 'child': ''}])
    # The writer re-emitted the same email as a second row with a new id.
    current = [('event', _event('e2', 'Homecoming carnival', '2026-10-24', 'g1'))]
    assert sy.compare(note, current, TODAY, since=SINCE) == []


def test_rows_we_carried_or_curated_or_from_the_calendar_are_not_news():
    note = _note([])
    current = [
        ('event', _event('e1', 'Soccer', '2026-10-12', 'g1', _from_store=True)),
        ('event', _event('e2', 'Soccer again', '2026-10-12', 'g2', _carried=True)),
        ('event', _event('e3', 'No school', '2026-10-13', 'cal-1',
                         source_kind='school_calendar')),
        ('event', _event('e4', 'Hand added', '2026-10-13', 'g4',
                         source_sender='admin manual add')),
        ('event', _event('e5', 'Filled', '2026-10-13', 'g5', _empty_fill=True)),
    ]
    assert sy.compare(note, current, TODAY, since=SINCE) == []


def test_a_parents_own_forward_or_text_is_not_news():
    note = _note([])
    current = [
        ('event', _event('e1', 'Flight to Austin', '2026-10-10', 'fwd-abc')),
        ('event', _event('e2', 'Photo from mom', '2026-10-10', 'sms-123')),
        ('event', _event('e3', 'Family trip', '2026-10-10', 'g9',
                         source_sender=f'Alix <{FOUNDER}>')),
    ]
    assert sy.compare(note, current, TODAY, own_emails={FOUNDER}, since=SINCE) == []


def test_an_older_email_the_writer_only_noticed_today_is_not_news():
    # Codex, 2026-10-08: a different email id is not proof of freshness.
    note = _note([])
    current = [
        ('event', _event('e1', 'Old flyer', '2026-10-20', 'g1',
                         _source_received_at=STALE_MS)),
        ('event', _event('e2', 'No clock at all', '2026-10-20', 'g2',
                         _source_received_at='')),
    ]
    assert sy.compare(note, current, TODAY, since=SINCE) == []


def test_without_the_last_letters_send_time_nothing_can_be_proven():
    note = _note([])
    current = [('event', _event('e1', 'Fresh', '2026-10-20', 'g1'))]
    assert sy.compare(note, current, TODAY) == []
    assert sy.compare(note, current, TODAY, since='garbage') == []


def test_the_receipt_clock_reads_gmail_ms_and_iso_stamps():
    assert sy.received_at({'_source_received_at': FRESH_MS}) == \
        datetime(2026, 10, 8, 15, 0, tzinfo=timezone.utc)
    assert sy.received_at({'_source_received_at': '2026-10-08T15:00:00Z'}) == \
        datetime(2026, 10, 8, 15, 0, tzinfo=timezone.utc)
    assert sy.received_at({'_source_received_at': ''}) is None
    assert sy.parse_sent_at(SINCE) == datetime(2026, 10, 8, 11, 1, tzinfo=timezone.utc)


def test_a_change_from_an_older_amendment_is_not_news():
    note = _note([{'k': 'event', 'id': 'e1', 'src': 'g1', 'd': '2026-10-15',
                   't': '', 'loc': '', 'title': 'Picture retake day',
                   'child': ''}])
    current = [('event', _event('e1', 'Picture retake day', '2026-10-22', 'g0',
                                _source_received_at=STALE_MS))]
    assert sy.compare(note, current, TODAY, since=SINCE) == []


def test_a_moved_todo_deadline_from_a_newer_email_is_a_change():
    note = _note([{'k': 'action', 'id': 'a1', 'src': 'g1', 'd': '2026-10-10',
                   't': '', 'loc': '', 'title': 'Pay the field trip fee',
                   'child': 'Jack'}])
    current = [('action', _todo('a1', 'Pay the field trip fee', '2026-10-17', 'g2',
                                child='Jack'))]
    lines = sy.compare(note, current, TODAY, since=SINCE)
    assert len(lines) == 1 and lines[0]['diffs'] == [
        ('deadline', '2026-10-10', '2026-10-17')]
    assert sy.render_text(lines, note, TODAY)[2] == (
        'Pay the field trip fee (Jack): now due Sat, Oct 17, was tomorrow.')


def test_a_date_a_newer_email_moved_is_a_change():
    note = _note([{'k': 'event', 'id': 'e1', 'src': 'g1', 'd': '2026-10-15',
                   't': '', 'loc': '', 'title': 'Picture retake day',
                   'child': 'Jack'}])
    current = [('event', _event('e1', 'Picture retake day', '2026-10-22', 'g2',
                                child='Jack'))]
    lines = sy.compare(note, current, TODAY, since=SINCE)
    assert len(lines) == 1 and lines[0]['kind'] == 'changed'
    assert lines[0]['diffs'] == [('date', '2026-10-15', '2026-10-22')]
    text = sy.render_text(lines, note, TODAY)
    assert text[0] == 'SINCE YESTERDAY.'
    assert text[2] == 'Picture retake day (Jack): now Thu, Oct 22, was Thu, Oct 15.'


def test_a_date_that_moved_with_no_new_email_is_our_edit_not_news():
    # The date check, a fold, a parent retag: same source, so never printed.
    note = _note([{'k': 'event', 'id': 'e1', 'src': 'g1', 'd': '2026-10-15',
                   't': '', 'loc': '', 'title': 'Picture retake day',
                   'child': ''}])
    current = [('event', _event('e1', 'Picture retake day', '2026-10-22', 'g1'))]
    assert sy.compare(note, current, TODAY, since=SINCE) == []


def test_a_time_or_place_a_newer_email_moved_is_a_change():
    note = _note([{'k': 'event', 'id': 'e1', 'src': 'g1', 'd': '2026-10-14',
                   't': '8:15 AM', 'loc': 'Auditorium', 'title': 'Town Hall',
                   'child': ''}])
    current = [('event', _event('e1', 'Town Hall', '2026-10-14', 'g2',
                                time='8:45 AM', location='Library'))]
    lines = sy.compare(note, current, TODAY, since=SINCE)
    assert lines[0]['diffs'] == [('time', '8:15 AM', '8:45 AM'),
                                 ('place', 'Auditorium', 'Library')]
    assert sy.render_text(lines, note, TODAY)[2] == (
        'Town Hall: now 8:45 AM, was 8:15 AM; now at Library, was Auditorium.')


def test_a_cancellation_is_left_to_the_schedule_change_lead():
    note = _note([{'k': 'event', 'id': 'e1', 'src': 'g1', 'd': '2026-10-14',
                   't': '', 'loc': '', 'title': 'Practice', 'child': ''}])
    current = [('event', _event('e1', 'Practice canceled', '2026-10-14', 'g2',
                                _state_status='canceled')),
               ('event', _event('e2', 'Game canceled', '2026-10-15', 'g3',
                                cancelled=True))]
    assert sy.compare(note, current, TODAY, since=SINCE) == []


def test_past_rows_far_rows_and_prep_todos_do_not_print():
    note = _note([])
    current = [
        ('event', _event('e1', 'Yesterday', '2026-10-08', 'g1')),
        ('event', _event('e2', 'Next spring', '2027-03-01', 'g2')),
        ('event', _event('e3', 'Undated', '', 'g3')),
        ('action', _todo('a1', 'Pack the white jersey', '2026-10-10', 'g4')),
        ('action', _todo('a2', 'Sign the permission slip', '', 'g5')),
    ]
    lines = sy.compare(note, current, TODAY, since=SINCE)
    assert [(l['row_kind'], sy._title(l)) for l in lines] == [
        ('action', 'Sign the permission slip')]
    assert sy.render_text(lines, note, TODAY)[2] == (
        'Sign the permission slip: New to-do.')


def test_at_most_three_lines_changes_first_then_soonest():
    note = _note([{'k': 'event', 'id': 'e1', 'src': 'g1', 'd': '2026-10-20',
                   't': '', 'loc': '', 'title': 'Moved', 'child': ''}])
    current = [
        ('event', _event('e9', 'Far', '2026-11-20', 'n1')),
        ('event', _event('e8', 'Soon', '2026-10-10', 'n2')),
        ('event', _event('e7', 'Middle', '2026-10-15', 'n3')),
        ('event', _event('e1', 'Moved', '2026-10-21', 'g2')),
    ]
    lines = sy.compare(note, current, TODAY, since=SINCE)
    assert [sy._title(l) for l in lines] == ['Moved', 'Soon', 'Middle']


def test_the_heading_says_yesterday_only_when_the_last_letter_was_yesterday():
    assert sy.heading(_note([], at='2026-10-08T07:01:00-04:00'), TODAY) == \
        'Since yesterday'
    assert sy.heading(_note([], at='2026-10-06T07:01:00-04:00'), TODAY) == \
        'Since your last briefing'
    assert sy.heading(None, TODAY) == 'Since your last briefing'


def test_the_html_block_carries_the_same_lines_and_a_see_email_link():
    note = _note([])
    current = [('event', _event('e8', 'Fall Harvest Festival', '2026-10-17',
                                'n2', time='11:00 AM', child='Jack,Lucie'))]
    lines = sy.compare(note, current, TODAY, since=SINCE)
    html = sy.render_html(lines, note, TODAY,
                          source_url_for=lambda item: 'https://x/see',
                          kid_pill=lambda child: f'<pill>{child}</pill>')
    assert 'Since yesterday' in html
    assert '<strong style="font-weight:800;">Fall Harvest Festival</strong>' in html
    assert '<pill>Jack,Lucie</pill>' in html
    assert 'New: Sat, Oct 17, 11:00 AM.' in html
    assert 'href="https://x/see"' in html and 'See email' in html
    assert sy.strip_block(html) == ''


# ---- the letter ----------------------------------------------------------

_SEQ = [0]


def _family(tmp_path, email=FOUNDER):
    _SEQ[0] += 1
    db = Database(db_path=str(tmp_path / f'since{_SEQ[0]}.db'))
    user_id = db.create_user(email, f'google-since-{_SEQ[0]}', 'A')
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=user_id)
    sender._v2_local_now_cache = datetime.fromisoformat(
        '2026-10-09T07:00:00-04:00')
    sender._cached_user_email = email
    return db, user_id, sender


def _yesterday_letter(db, user_id, rows):
    html = sy.embed('<html><body>yesterday</body></html>', rows,
                    '2026-10-08T07:01:00-04:00')
    hid = db.log_digest(10, len(rows), html, user_id=user_id)
    assert db.set_digest_history_sent_at(hid, '2026-10-08 11:01:00')


def _parsed():
    return {'_one_brain_two_layer': True,
            'events': [
                _event('e1', 'Soccer practice', '2026-10-09', 'g1',
                       time='3:30 PM', child='Jack'),
                _event('e2', 'Fall Harvest Festival', '2026-10-17', 'g2',
                       time='11:00 AM'),
            ],
            'action_items': []}


def test_the_founders_letter_opens_with_what_is_new(tmp_path):
    db, user_id, sender = _family(tmp_path)
    _yesterday_letter(db, user_id, sy.snapshot_rows([
        ('event', _event('e1', 'Soccer practice', '2026-10-09', 'g1',
                         time='3:30 PM', child='Jack'))]))
    html = sender._generate_html_v2_one_brain(_parsed(), 2)
    text = sender._generate_text_one_brain(_parsed())
    assert 'data-dn-since-yesterday="1"' in html
    assert 'Since yesterday' in html
    assert 'Fall Harvest Festival</strong> New: Sat, Oct 17, 11:00 AM.' in html
    assert 'Soccer practice</strong>' not in html  # already in yesterday's
    assert 'SINCE YESTERDAY.' in text
    assert 'Fall Harvest Festival: New: Sat, Oct 17, 11:00 AM.' in text
    # The block sits under the weather/hero and before the first section.
    assert html.index('data-dn-since-yesterday') < html.index('<!--dn-eyebrow-->')
    # Tomorrow's baseline is in the stored copy and not in the mailed bytes.
    note = sy.extract(html)
    assert note and {r['id'] for r in note['rows']} == {'e1', 'e2'}
    assert sy.extract(letter_fit.mailed_html(html)) is None


def test_the_first_letter_after_the_switch_shows_no_block(tmp_path):
    db, user_id, sender = _family(tmp_path)
    hid = db.log_digest(10, 1, '<html><body>no note</body></html>', user_id=user_id)
    db.set_digest_history_sent_at(hid, '2026-10-08 11:01:00')
    html = sender._generate_html_v2_one_brain(_parsed(), 2)
    assert 'data-dn-since-yesterday' not in html
    assert sy.extract(html) is not None  # but it writes the note for tomorrow


def test_a_morning_with_nothing_new_shows_no_block(tmp_path):
    db, user_id, sender = _family(tmp_path)
    _yesterday_letter(db, user_id, sy.snapshot_rows([
        ('event', item) for item in _parsed()['events']]))
    html = sender._generate_html_v2_one_brain(_parsed(), 2)
    assert 'data-dn-since-yesterday' not in html
    assert 'SINCE YESTERDAY' not in sender._generate_text_one_brain(_parsed())


def test_everyone_else_renders_the_same_bytes_as_before(tmp_path, monkeypatch):
    db, user_id, sender = _family(tmp_path, email=STRANGER)
    _yesterday_letter(db, user_id, sy.snapshot_rows([
        ('event', _event('e1', 'Soccer practice', '2026-10-09', 'g1'))]))
    html_off = sender._generate_html_v2_one_brain(_parsed(), 2)
    text_off = sender._generate_text_one_brain(_parsed())
    assert 'dn-since' not in html_off and 'SINCE YESTERDAY' not in text_off
    # Prove the ONLY contribution is these three hooks: stub them out and
    # the same sender renders the same bytes.
    monkeypatch.setattr(DigestSender, '_one_brain_since_yesterday_html',
                        lambda self, rows: '')
    monkeypatch.setattr(DigestSender, '_one_brain_since_yesterday_text',
                        lambda self, rows: [])
    monkeypatch.setattr(DigestSender, '_one_brain_since_yesterday_embed',
                        lambda self, html, rows: html)
    assert sender._generate_html_v2_one_brain(_parsed(), 2) == html_off
    assert sender._generate_text_one_brain(_parsed()) == text_off


def test_the_switch_off_renders_the_founder_the_old_bytes(tmp_path, monkeypatch):
    db, user_id, sender = _family(tmp_path)
    _yesterday_letter(db, user_id, sy.snapshot_rows([
        ('event', _event('e1', 'Soccer practice', '2026-10-09', 'g1'))]))
    monkeypatch.setenv(sy.FLAG, '0')
    html = sender._generate_html_v2_one_brain(_parsed(), 2)
    assert 'dn-since' not in html
