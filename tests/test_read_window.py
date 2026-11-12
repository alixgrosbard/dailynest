"""A letter reads back to the last letter that read the inbox, not always
two days, so a gap (cut off, paused, failing) does not lose its mail."""
from datetime import datetime, timedelta, timezone

import pytest

import oneshot_digest as od

NOW = datetime(2026, 11, 10, 11, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv('READ_WINDOW_FROM_LAST_LETTER', '1')


@pytest.fixture
def uid(temp_db):
    return temp_db.create_user(email='rw@example.com', google_id='g-rw')


def _letter(db, uid, hours_ago, count=10):
    stamp = (NOW - timedelta(hours=hours_ago)).strftime('%Y-%m-%d %H:%M:%S')
    with db._connection() as conn:
        conn.execute('INSERT INTO digest_history (user_id, sent_at, email_count) '
                     'VALUES (?,?,?)', (uid, stamp, count))


def _days(db, uid):
    return od.read_window_days(db, uid, now=NOW)


def test_yesterdays_letter_reads_two_days(temp_db, uid):
    _letter(temp_db, uid, 24 + 10 / 60)
    assert _days(temp_db, uid) == 2


def test_two_days_ago_reads_three(temp_db, uid):
    _letter(temp_db, uid, 48)
    assert _days(temp_db, uid) == 3


def test_ten_day_gap_with_zero_count_reconnect_letters_reads_eleven(temp_db, uid):
    _letter(temp_db, uid, 10 * 24)
    for d in range(1, 9):
        _letter(temp_db, uid, d * 24, count=0)
    assert _days(temp_db, uid) == 11


def test_only_zero_count_letters_but_older_history_reads_fourteen(temp_db, uid):
    _letter(temp_db, uid, 40 * 24)
    _letter(temp_db, uid, 24, count=0)
    assert _days(temp_db, uid) == 14


def test_no_history_at_all_reads_two(temp_db, uid):
    assert _days(temp_db, uid) == 2


def test_quiet_inbox_letters_do_not_count_as_reads(temp_db, uid):
    _letter(temp_db, uid, 4 * 24)
    for h in (24, 48, 72):
        _letter(temp_db, uid, h, count=0)
    assert _days(temp_db, uid) == 5


def test_other_families_letters_do_not_count(temp_db, uid):
    other = temp_db.create_user(email='o@example.com', google_id='g-o')
    _letter(temp_db, other, 1)
    assert _days(temp_db, uid) == 2


def test_switch_off_reads_two_whatever_the_history(temp_db, uid, monkeypatch):
    _letter(temp_db, uid, 10 * 24)
    monkeypatch.setenv('READ_WINDOW_FROM_LAST_LETTER', '0')
    assert _days(temp_db, uid) == 2


def test_a_db_that_raises_reads_two(uid):
    class Broken:
        def _connection(self):
            raise RuntimeError('db down')

        def has_digest_history(self, _):
            raise RuntimeError('db down')
    assert od.read_window_days(Broken(), 'u1', now=NOW) == 2


def test_email_cap_grows_with_the_window():
    assert [od.window_email_cap(d) for d in (2, 3, 4, 11, 14)] == [
        120, 240, 240, 360, 360]


def test_wider_window_asks_for_the_larger_cap(monkeypatch, temp_db, uid):
    seen = []

    def fake_fetch(user_id, days, **kwargs):
        seen.append((days, kwargs.get('cap', 'default')))
        return []
    monkeypatch.setattr(od, '_fetch_window_emails', fake_fetch)
    for days in (2, 11):
        try:
            od.run_oneshot_digest(temp_db, uid, days=days, persist=False)
        except Exception:
            pass
    assert (2, 'default') in seen
    assert (11, 360) in seen
