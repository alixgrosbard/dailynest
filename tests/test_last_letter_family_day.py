"""`last letter before today` is judged on the family's own day, not UTC."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import carry_forward as cf
import oneshot_digest as od


class HistoryOnlyDb:
    """A db that cannot say which timezone the family is in."""

    def __init__(self, history):
        self.history = history

    def get_user_digest_history(self, user_id, limit=10):
        return self.history[:limit]


class Db(HistoryOnlyDb):
    def __init__(self, history, tz=None):
        super().__init__(history)
        self.tz = tz

    def get_user(self, user_id):
        return {'timezone': self.tz}


def _h(*pairs):
    return [{'sent_at': s, 'digest_content': c} for s, c in pairs]


WINTER = _h(('2026-11-09 00:01:30', 'LAST NIGHT'),
            ('2026-11-08 00:01:10', 'TWO NIGHTS AGO'))


def test_eastern_evening_family_gets_last_night():
    db = Db(WINTER, 'America/New_York')
    assert cf.last_letter(db, 1, '2026-11-09') == (
        '2026-11-09 00:01:30', 'LAST NIGHT')
    assert od._yesterday_sent_html(db, 1, '2026-11-09') == 'LAST NIGHT'


def test_unreadable_timezone_keeps_the_old_utc_day():
    for db in (Db(WINTER, ''), Db(WINTER, 'Not/AZone'),
               HistoryOnlyDb(WINTER)):
        assert cf.last_letter(db, 1, '2026-11-09')[1] == 'TWO NIGHTS AGO'
        assert od._yesterday_sent_html(db, 1, '2026-11-09') == 'TWO NIGHTS AGO'


def test_a_letter_sent_earlier_today_is_still_skipped():
    db = Db(_h(('2026-11-09 12:01:00', 'TODAY'),
               ('2026-11-08 12:01:00', 'YESTERDAY')), 'America/New_York')
    assert cf.last_letter(db, 1, '2026-11-09')[1] == 'YESTERDAY'


def test_morning_family_unchanged():
    db = Db(_h(('2026-11-08 12:01:00', 'YESTERDAY')), 'America/New_York')
    assert cf.last_letter(db, 1, '2026-11-09')[1] == 'YESTERDAY'


def test_summer_evening_family():
    db = Db(_h(('2026-07-14 23:01:00', 'LAST NIGHT')), 'America/New_York')
    assert cf.last_letter(db, 1, '2026-07-15')[1] == 'LAST NIGHT'


def test_late_night_letter_seen_next_morning():
    db = Db(_h(('2026-11-10 02:30:00', 'LATE')), 'America/New_York')
    assert cf.last_letter(db, 1, '2026-11-10')[1] == 'LATE'


def test_central_evening_family():
    db = Db(_h(('2026-11-09 01:01:00', 'LAST NIGHT')), 'America/Chicago')
    assert cf.last_letter(db, 1, '2026-11-09')[1] == 'LAST NIGHT'
