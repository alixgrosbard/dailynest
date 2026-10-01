"""Stored timestamps are text on SQLite and datetimes on Postgres.

`time_utils.as_naive_datetime` is the one reader for both. The invite expiry
check used to `datetime.strptime(invite['expires_at'], ...)`, which raises a
TypeError on a Postgres datetime; the except around it then treated the invite
as never expiring, so an expired pair link would have kept working after the
cutover. These run on whichever engine the suite is on.
"""
from datetime import datetime, timedelta, timezone

import pytest

from tests.neutral_db import session as neutral_session
from time_utils import as_naive_datetime


@pytest.mark.parametrize('value, expected', [
    ('2026-09-18 12:30:45', datetime(2026, 9, 18, 12, 30, 45)),
    ('2026-09-18 12:30:45.123456', datetime(2026, 9, 18, 12, 30, 45, 123456)),
    ('2026-09-18T12:30:45', datetime(2026, 9, 18, 12, 30, 45)),
    ('2026-09-18T12:30:45Z', datetime(2026, 9, 18, 12, 30, 45)),
    (datetime(2026, 9, 18, 12, 30, 45), datetime(2026, 9, 18, 12, 30, 45)),
    (datetime(2026, 9, 18, 8, 30, 45,
              tzinfo=timezone(timedelta(hours=-4))),
     datetime(2026, 9, 18, 12, 30, 45)),
    (None, None), ('', None), ('not a timestamp', None),
])
def test_as_naive_datetime_reads_both_shapes(value, expected):
    assert as_naive_datetime(value) == expected


def _invite(db, days_from_now):
    uid = db.create_user('inviter@example.com', 'g-inviter', 'Inviter')
    household_id = db.get_user(uid)['household_id']
    invite = db.create_household_invite(household_id, uid, 'p@example.com', 'P')
    stamp = (datetime.utcnow() + timedelta(days=days_from_now)).strftime(
        '%Y-%m-%d %H:%M:%S')
    with neutral_session(db) as conn:
        conn.execute('UPDATE household_invites SET expires_at = ? WHERE id = ?',
                     (stamp, invite['id']))
    return invite


def test_an_expired_invite_is_expired(client, app):
    from database import Database
    invite = _invite(Database(), -1)
    body = client.get('/pair/%s' % invite['token']).get_data(as_text=True)
    assert 'expired' in body.lower()
    resp = client.post('/pair/%s/accept' % invite['token'])
    assert resp.status_code == 302
    assert '/pair/%s' % invite['token'] in resp.headers['Location']


def test_a_live_invite_still_goes_to_sign_in(client, app):
    from database import Database
    invite = _invite(Database(), 7)
    resp = client.post('/pair/%s/accept' % invite['token'])
    assert resp.status_code == 302
    assert '/pair/%s' % invite['token'] not in resp.headers['Location']
