"""The Alix note must not arrive before a real briefing does.

Founder 2026-08-30, after signing up as a new customer:

    "I signed up as a new customer. Got this email before I got my first
    digest. Let's kill it or make sure it's after I get a couple."

Resend has the whole story. She signed up at 12:17 UTC, got the QUIET-START
letter at 12:54 ("Quiet so far. That won't last.", the email that REPLACES an
empty first briefing), and "A note from Alix at DailyNest" at 15:14. The +2h
clock did exactly what it said; what it counted was a placeholder.

Two things are pinned here:

1. A quiet-start takeover is marked on the sender, and main.py skips the
   founder-checkin tick when it is marked. An ordinary digest still ticks.
2. The note waits for seven briefings. (Founder, same day: "merge them and
   send one at the later date." The two notes are now one, on the later
   clock.)
"""
import copy
import datetime as _dt

import pytest
import pytz

import email_service
import lifecycle
from database import Database
from digest_sender import DigestSender

_TZ = pytz.timezone('America/New_York')
NOW = _TZ.localize(_dt.datetime(2026, 7, 31, 20, 0))
QUIET_SUBJECT = "Quiet so far. That won't last."


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'checkin_ticks.db'))


@pytest.fixture
def mail(monkeypatch):
    sent = []

    def _send(to=None, subject=None, **kw):
        sent.append(subject)
        return {'id': 'msg_test'}

    monkeypatch.setattr(email_service, 'send_email', _send)
    return sent


def _user(database):
    uid = database.create_user('parent@example.com', 'g-tick',
                               display_name='Alix Anfang')
    database.update_user(uid, digest_time='07:00', timezone='America/New_York',
                         digest_frequency='daily', digest_days='everyday')
    database.sync_household_schedule_from_primary(uid)
    return uid


def _sender(database, uid):
    s = DigestSender(None, 'https://dailynest.io', database, user_id=uid)
    s._cached_user_email = 'parent@example.com'
    s._use_v2_layout = True
    s._v2_local_now_cache = NOW
    s._v2_now_local = lambda: NOW
    return s


def _empty():
    return {'summary': '', 'events': [], 'action_items': [],
            'schedule_changes': [], 'items_to_bring': []}


def _populated():
    return {
        'summary': 'One thing tomorrow.',
        'events': [{'title': 'Field Day', 'date': '2026-08-05',
                    'child': 'Jack', 'description': ''}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }


def test_quiet_start_marks_the_takeover(db, mail):
    """The placeholder send is flagged, so the tick can be skipped."""
    uid = _user(db)
    s = _sender(db, uid)
    assert s.generate_and_send(['parent@example.com'], _empty(), 0) is True
    assert mail == [], 'since 2026-09-06 the takeover sends nothing'
    assert getattr(s, '_quiet_start_took_over', False) is True


def test_an_ordinary_digest_is_not_marked(db, mail):
    """A real briefing still ticks — this guard must not swallow those."""
    uid = _user(db)
    s = _sender(db, uid)
    assert s.generate_and_send(
        ['parent@example.com'], copy.deepcopy(_populated()), 1) is True
    assert mail and mail[0] != QUIET_SUBJECT
    assert getattr(s, '_quiet_start_took_over', False) is False


def test_main_guards_both_tick_call_sites():
    """Both send paths (1.0 and the 2.0 one-shot) must read the flag. A
    source pin because the two call sites are inside long send functions
    that a unit test cannot reach without a live Gmail client."""
    src = open('main.py').read()
    ticks = src.count('note_founder_checkin_digest(db, user)')
    assert ticks == 2, f'expected 2 tick call sites, found {ticks}'
    guards = src.count(
        "if not getattr(sender, '_quiet_start_took_over', False):")
    assert guards == 2, f'expected 2 quiet-start guards, found {guards}'


def test_the_threshold_is_seven():
    assert lifecycle.FOUNDER_CHECKIN_TICKS == 7


def test_the_old_step_keys_are_still_honoured_as_history():
    """Nothing writes them again, but a customer who already had one must
    not get the merged note on top."""
    assert lifecycle.LEGACY_CHECKIN_STEPS == ('digest_1', 'digest_5')
    assert lifecycle.FOUNDER_CHECKIN_STEP not in lifecycle.LEGACY_CHECKIN_STEPS
