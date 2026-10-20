"""A school with no calendar on file: does the family's own email carry
its days off? (Alix, 2026-10-20: "if a user's school doesn't have a public
calendar, confirm we have enough from every user's email to get important
school dates.") The nightly school calendar email now answers that for
every such family, not only the schools searched that night."""

import os

import pytest

import school_calendar_search as scs
from database import Database

TODAY = '2026-10-20'


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    for k in ('SCHOOL_CALENDAR_SPINE', 'SCHOOL_CALENDAR_FLEET',
              'SCHOOL_CALENDAR_ACCOUNTS'):
        monkeypatch.delenv(k, raising=False)


def _db(tmp_path):
    return Database(db_path=os.path.join(str(tmp_path), 'cov.db'))


def _family(db, school, email):
    uid = db.create_user(email, 'g-' + email, 'Parent')
    db.add_child(uid, 'Kid', school=school)
    return uid


def _event(db, uid, eid, title, day, **cols):
    names = ['event_id', 'user_id', 'title', 'start_time'] + list(cols)
    vals = [eid, uid, title, day + 'T00:00:00'] + list(cols.values())
    with db._connection() as conn:
        conn.execute('INSERT INTO pending_events (%s) VALUES (%s)' % (
            ', '.join(names), ', '.join('?' * len(names))), vals)
        conn.commit()


def test_days_off_from_the_familys_own_mail_count(tmp_path):
    db = _db(tmp_path)
    uid = _family(db, 'Forestwood Middle School', 'fw@example.com')
    _event(db, uid, 'e1', 'No School - Student Holiday', '2026-11-03')
    _event(db, uid, 'e2', 'Thanksgiving Break', '2026-11-23')
    _event(db, uid, 'e3', 'Band concert', '2026-11-10')          # not a day off
    _event(db, uid, 'e4', 'Holiday Marketplace', '2026-12-05')   # held that day
    _event(db, uid, 'e5', 'Spring Break', '2027-03-15')          # past 90 days
    _event(db, uid, 'e6', 'Winter Break', '2026-12-21',
           dismissed_at='2026-10-19 10:00:00')                   # she dismissed it
    _event(db, uid, 'e7', 'Teacher workday - no school', '2026-10-01')  # past
    days = scs.email_school_days(db, uid, TODAY)
    assert [(d['date'], d['title']) for d in days] == [
        ('2026-11-03', 'No School - Student Holiday'),
        ('2026-11-23', 'Thanksgiving Break')]


def test_a_published_calendar_row_is_not_email(tmp_path):
    db = _db(tmp_path)
    uid = _family(db, 'Donald Elementary', 'dn@example.com')
    _event(db, uid, 'e1', 'Thanksgiving break, no school', '2026-11-23',
           school_calendar_key='donald')
    assert scs.email_school_days(db, uid, TODAY) == []


def test_every_family_without_a_calendar_is_listed_with_its_email_answer(tmp_path):
    db = _db(tmp_path)
    has = _family(db, 'Forestwood Middle School', 'fw@example.com')
    _family(db, 'Donald Elementary', 'dn@example.com')
    _event(db, has, 'e1', 'No School - Student Holiday', '2026-11-03')
    rows = scs.email_coverage(db, TODAY)
    by_email = {r['email']: r for r in rows}
    assert len(by_email['fw@example.com']['days']) == 1
    assert by_email['dn@example.com']['days'] == []

    subject, body = scs.report_email({'schools': [], 'dry_run': False,
                                      'email_coverage': rows})
    assert 'What their own email gives us' in body
    assert 'fw@example.com: 1 school day from email (Nov 3 No School' in body
    assert 'dn@example.com: nothing in their email yet' in body
    assert '1 family with no school dates' in subject


def test_nothing_to_say_still_sends_nothing():
    assert scs.report_email({'schools': [], 'email_coverage': []}) is None
