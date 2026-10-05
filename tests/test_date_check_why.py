"""The live-site page that reads a saved row's original email (read-only)."""
import os
import tempfile

import date_check_why
from database import Database

UID = 'u-why-1'


def _db():
    return Database(db_path=os.path.join(tempfile.mkdtemp(), 't.db'))


EMAIL = {
    'gmail_id': 'g1',
    'subject': 'South High School Pathway Community Meeting',
    'date': 'Wed, 30 Sep 2026 09:00:00 -0500',
    'body': ('Join us for the School Pathway Community Meeting on '
             'October 6, 2026 at 6:30 PM in the South High auditorium. '
             'Thanks for reading.'),
}


def test_shows_the_dated_sentence_that_names_the_row():
    db = _db()
    db.add_pending_event('e1', 'South High School: School Pathway Community Meeting',
                         '2026-09-30', user_id=UID, source_email_id='g1')
    out = date_check_why.explain(db, UID, 'Pathway',
                                 fetch=lambda uid, gid: dict(EMAIL))
    assert len(out) == 1
    entry = out[0]
    assert entry['stored_day'] == '2026-09-30'
    assert entry['email_sent_day'] == '2026-09-30'
    named = [s for s in entry['dated_sentences'] if s['names_this_row']]
    assert named and '2026-10-06' in named[0]['days']
    assert 'as_original' in entry['date_check']


def test_unreadable_email_and_texts_are_said_plainly():
    db = _db()
    db.add_pending_event('e1', 'Pathway meeting', '2026-10-06', user_id=UID,
                         source_email_id='g-missing')
    db.add_pending_event('e2', 'Pathway night', '2026-10-07', user_id=UID,
                         source_email_id='sms-123')
    out = date_check_why.explain(db, UID, 'Pathway', fetch=lambda u, g: None)
    said = {e['source_email_id']: e.get('email') for e in out}
    assert said['g-missing'] == 'could not open the original email'
    assert 'text' in said['sms-123']


def test_only_this_familys_rows():
    db = _db()
    db.add_pending_event('e1', 'Pathway meeting', '2026-10-06',
                         user_id='someone-else', source_email_id='g1')
    assert date_check_why.explain(db, UID, 'Pathway',
                                  fetch=lambda u, g: dict(EMAIL)) == []
