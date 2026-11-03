"""The simple letter, emailed to the founder each morning as a test
(simple_letter_daily.py, SIMPLE_LETTER_DAILY, 2026-10-26).

Founder: "Let's run it for me for a couple days, then i'll ask 3
volunteers." Every test is offline: no Gmail, no model, no Resend. The
inbox read, the letter builders, the real-letter check and the mailer are
replaced, and the day's run state lives in a throwaway database file. The
memory tests run the REAL simple-letter builder and renderer against a fake
model client.

There are two lanes (the simple letter, then today's letter by Claude). The
classes up to `TestWiring` pin the simple lane exactly as it was before the
second lane existed, so they run with `LANES` cut to the simple lane (the
`simple_only` fixture); the classes that need both lanes ask for the
`both_lanes` fixture.
"""
import html as _html
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import app_state  # noqa: E402
import email_service  # noqa: E402
import oneshot_digest as od  # noqa: E402
import report_store  # noqa: E402
import simple_letter as sl  # noqa: E402
import simple_letter_daily as sld  # noqa: E402
from test_simple_letter import CONCERT, _Client, _item  # noqa: E402

FOUNDER = 'alixgrosbard@gmail.com'
RECIPIENT = 'founder-inbox@example.com'
USER_ID = 'u-founder'
_REAL_SHADOW = od._simple_letter_shadow
_REAL_SEND_SHADOW = od.send_shadow_digest

# October 2026 is daylight time in New York (UTC-4).
# 09:10 UTC is 05:10 on the founder's clock, inside her window and inside
# the bake-off quiet hours (02:00 to 10:00 UTC).
INSIDE = datetime(2026, 10, 27, 9, 10, tzinfo=timezone.utc)
LOCAL_DATE = '2026-10-27'
# 06:30 on her clock: the window is over (and the quiet hours too).
AFTER = datetime(2026, 10, 27, 10, 30, tzinfo=timezone.utc)
KEY = sld._key(USER_ID, LOCAL_DATE)
CURRENT_KEY = sld._key(USER_ID, LOCAL_DATE, sld.CURRENT)
# 04:05 on her clock: room for eight ticks before the window closes.
EARLY = datetime(2026, 10, 27, 8, 5, tzinfo=timezone.utc)

LETTER_HTML = ('<html><body><h1>Your daily briefing</h1>'
               '<p data-item="0">Soccer practice</p></body></html>')
CURRENT_HTML = ('<html><body><h1>Your daily briefing</h1>'
                '<p data-item="1">Piano lesson</p></body></html>')
# What send_shadow_digest hands back: the letter behind its own shadow
# strip, under a "[2.0 shadow ...]" subject.
CURRENT_SUBJECT = ('[2.0 shadow \u2014 alixgrosbard \u00b7 opus-5-5] '
                   'Soccer, Tuesday')
CURRENT_PREFIX = "[Test: today's letter by Claude] "


class FakeDb:
    """Reads only. Any other method the code reaches for is recorded, so a
    write to the family's tables shows up as `unexpected`."""

    def __init__(self, users=None):
        self.users = users if users is not None else {FOUNDER: _user()}
        self.lookups = []
        self.unexpected = []

    def get_user_by_email(self, email):
        self.lookups.append(email)
        return self.users.get(email)

    def get_user(self, user_id):
        for user in self.users.values():
            if user['id'] == user_id:
                return user
        return None

    def get_user_children(self, user_id):
        return [{'name': 'Jack'}, {'name': ''}, {'name': 'Lucie'}]

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)

        def _record(*args, **kwargs):
            self.unexpected.append(name)
        return _record


class MemoryDb(FakeDb):
    """What the REAL builder reads besides the user and the kids."""

    def get_user_digest_history(self, uid, limit=5):
        return []

    def get_dismissed_items_detailed(self, uid, days=0, limit=0):
        return []

    def get_done_actions(self, uid, limit=0):
        return []


def _user(tz='America/New_York', **extra):
    user = {'id': USER_ID, 'email': FOUNDER, 'timezone': tz,
            'is_active': 1}
    user.update(extra)
    return user


@pytest.fixture(autouse=True)
def world(monkeypatch, tmp_path):
    for name in ('SIMPLE_LETTER_DAILY', 'SIMPLE_LETTER_DAILY_ACCOUNTS'):
        monkeypatch.delenv(name, raising=False)
    # Unset is OFF since 2026-11-03; the world switches it on so every test
    # below exercises the lanes. TestSwitch covers the default itself.
    monkeypatch.setenv('SIMPLE_LETTER_DAILY', '1')
    monkeypatch.setenv('NOTIFY_EMAIL', RECIPIENT)
    # The day's run state lives in app_state, inside DATABASE_PATH; the
    # run files fall back to the folder beside it.
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'app_state.db'))

    state = {'built': [], 'models': [], 'sent': [], 'attempts': [],
             'fetched': [], 'lock_seen': [], 'states_seen': [], 'parsed': None,
             'in_flight': 0, 'on_fetch': None, 'fetch_error': None,
             'send_errors': [], 'shadow_calls': [], 'shadow_lock_seen': [],
             'shadow_states_seen': [], 'current_parsed': None}

    def _fetch(user_id, days, **kw):
        state['fetched'].append((user_id, days))
        if state['on_fetch']:
            state['on_fetch']()
        if state['fetch_error']:
            raise state['fetch_error']
        return [{'id': 'm1', 'subject': 'Practice moved'}]

    def _augment(emails, children=None, one_brain=False):
        state['augmented'] = (list(emails), children, one_brain)
        return list(emails)

    def _build(db, user_id, user_email, emails, children, today_iso,
               model=None):
        state['built'].append((user_id, user_email, today_iso))
        state['models'].append(model)
        state['lock_seen'].append(od._BAKEOFF_LOCK.locked())
        state['states_seen'].append(app_state.get(sld._key(user_id, today_iso)))
        if state['parsed'] is not None:
            return state['parsed']
        return {'_shadow_html': LETTER_HTML,
                '_shadow_subject': '[simple letter] Soccer, Tuesday',
                '_simple_items': [], '_run_saved': True,
                '_simple_eligibility': {'eligible': True, 'reasons': []}}

    def _shadow(db, user_id, user_email, client=None, emails=None, days=2,
                base_url='https://dailynest.io', model=None, send=True):
        state['shadow_calls'].append({
            'user_id': user_id, 'user_email': user_email,
            'emails': emails, 'days': days, 'base_url': base_url,
            'model': model, 'send': send})
        state['shadow_lock_seen'].append(od._BAKEOFF_LOCK.locked())
        state['shadow_states_seen'].append(
            app_state.get(sld._key(user_id, LOCAL_DATE, sld.CURRENT)))
        if state['current_parsed'] is not None:
            return state['current_parsed']
        return {'_shadow_html': od._shadow_banner_html(
                    user_email, model=model) + CURRENT_HTML,
                '_shadow_subject': CURRENT_SUBJECT, '_model': model}

    def _send(to, subject, html, text_body=None, idempotency_key=None, **kw):
        rec = {'to': to, 'subject': subject, 'html': html,
               'text': text_body, 'key': idempotency_key,
               'stash': app_state.get_json(str(idempotency_key) + ':letter'),
               'state': app_state.get(str(idempotency_key))}
        state['attempts'].append(rec)
        err = state['send_errors'].pop(0) if state['send_errors'] else None
        if err:
            raise err
        state['sent'].append(rec)
        return {'id': 'r1'}

    monkeypatch.setattr(od, '_fetch_window_emails', _fetch)
    monkeypatch.setattr(od, '_augment_gathered_emails', _augment)
    monkeypatch.setattr(od, '_simple_letter_shadow', _build)
    monkeypatch.setattr(od, 'send_shadow_digest', _shadow)
    monkeypatch.setattr(od, 'bakeoff_letters_in_flight',
                        lambda: state['in_flight'])
    monkeypatch.setattr(email_service, 'send_email', _send)
    yield state
    # A test that failed mid-run must not leave the shared lock held.
    if od._BAKEOFF_LOCK.locked():
        try:
            od._BAKEOFF_LOCK.release()
        except RuntimeError:
            pass


@pytest.fixture
def both_lanes():
    """Ask for this to run with the real LANES (simple, then current)."""


@pytest.fixture(autouse=True)
def simple_only(request, monkeypatch, world):
    """The classes written before the second lane existed pin the simple
    lane alone. Cut LANES to it unless the test asks for both."""
    if 'both_lanes' not in request.fixturenames:
        monkeypatch.setattr(sld, 'LANES', (sld.SIMPLE,))


def tick(now=INSIDE, db=None):
    return sld.run_scheduled(now_utc=now, db=db or FakeDb())


def st():
    return app_state.get(KEY)


def at(minutes):
    return INSIDE + timedelta(minutes=minutes)


# --------------------------------------------------------------------------
# the switch and the allowlist
# --------------------------------------------------------------------------

class TestSwitch:
    def test_unset_is_off(self, monkeypatch, world):
        monkeypatch.delenv('SIMPLE_LETTER_DAILY', raising=False)
        assert sld.enabled() is False
        db = FakeDb()
        out = tick(db=db)
        assert out['status'] == 'off'
        assert world['built'] == [] and world['sent'] == []
        assert db.lookups == []

    @pytest.mark.parametrize('value', ['0', 'false', 'No', 'OFF'])
    def test_off_values_stop_everything(self, monkeypatch, world, value):
        monkeypatch.setenv('SIMPLE_LETTER_DAILY', value)
        assert sld.enabled() is False
        db = FakeDb()
        out = tick(db=db)
        assert out['status'] == 'off'
        assert world['built'] == [] and world['sent'] == []
        assert world['fetched'] == []
        assert db.lookups == []
        assert st() is None

    @pytest.mark.parametrize('value', ['1', 'true', 'Yes', 'ON'])
    def test_on_values_turn_it_on(self, monkeypatch, value):
        monkeypatch.setenv('SIMPLE_LETTER_DAILY', value)
        assert sld.enabled() is True

    def test_garbage_is_off(self, monkeypatch):
        monkeypatch.setenv('SIMPLE_LETTER_DAILY', 'maybe')
        assert sld.enabled() is False


class TestAllowlist:
    def test_founder_only(self):
        assert sld.ALLOWLIST == frozenset({FOUNDER})
        assert sld.allowed_emails() == frozenset({FOUNDER})

    def test_env_can_only_narrow(self, monkeypatch):
        monkeypatch.setenv('SIMPLE_LETTER_DAILY_ACCOUNTS',
                           f'{FOUNDER.upper()}, volunteer@example.com')
        assert sld.allowed_emails() == frozenset({FOUNDER})

    def test_env_that_excludes_the_founder_runs_nobody(
            self, monkeypatch, world):
        monkeypatch.setenv('SIMPLE_LETTER_DAILY_ACCOUNTS',
                           'volunteer@example.com')
        assert sld.allowed_emails() == frozenset()
        db = FakeDb()
        out = tick(db=db)
        assert out['results'] == {}
        assert world['built'] == [] and world['sent'] == []
        assert db.lookups == []

    def test_a_family_off_the_list_is_never_built(self, world):
        other = _user(id='u-other', email='someone@example.com')
        db = FakeDb({FOUNDER: _user(), 'someone@example.com': other})
        out = tick(db=db)
        assert list(out['results']) == [FOUNDER]
        assert db.lookups == [FOUNDER]
        assert [b[1] for b in world['built']] == [FOUNDER]


# --------------------------------------------------------------------------
# the window
# --------------------------------------------------------------------------

class TestWindow:
    def test_inside_the_window_it_builds_and_sends_once(self, world):
        out = tick()
        assert out['status'] == 'done'
        assert out['results'] == {FOUNDER: 'sent'}
        assert len(world['built']) == 1
        assert len(world['sent']) == 1
        assert st() == 'sent'

    @pytest.mark.parametrize('hour,minute,runs', [
        (3, 59, False), (4, 0, True), (5, 59, True), (6, 0, False)])
    def test_local_edges(self, monkeypatch, world, hour, minute, runs):
        # Quiet hours forced open so only the family's own clock is tested.
        monkeypatch.setattr(od, 'bakeoff_quiet_now', lambda now=None: True)
        local = datetime(2026, 10, 27, hour, minute)
        utc = (local + timedelta(hours=4)).replace(tzinfo=timezone.utc)
        out = tick(now=utc)
        assert (out['results'][FOUNDER] == 'sent') is runs
        assert len(world['sent']) == (1 if runs else 0)

    def test_quiet_hours_must_be_open_too(self, world):
        # 05:10 in Los Angeles is 12:10 UTC: her clock says yes, the
        # bake-off quiet hours (02:00-10:00 and 17:00-22:00 UTC) say no.
        db = FakeDb({FOUNDER: _user(tz='America/Los_Angeles')})
        utc = datetime(2026, 10, 27, 12, 10, tzinfo=timezone.utc)
        assert sld.in_local_window(db.users[FOUNDER], utc) is True
        assert od.bakeoff_quiet_now(utc) is False
        out = tick(now=utc, db=db)
        assert out['results'][FOUNDER] == 'outside_window'
        assert world['sent'] == []

    def test_missing_or_bad_timezone_falls_back_to_new_york(self, world):
        for tz in (None, '', 'Not/AZone'):
            db = FakeDb({FOUNDER: _user(tz=tz)})
            assert sld.in_local_window(db.users[FOUNDER], INSIDE) is True
        assert sld.local_now({'timezone': 'Bad/Zone'}, INSIDE).hour == 5

    def test_a_naive_clock_is_read_as_utc(self, world):
        out = tick(now=INSIDE.replace(tzinfo=None))
        assert out['results'][FOUNDER] == 'sent'

    def test_missing_user_and_inactive_user_are_skipped(self, world):
        assert tick(db=FakeDb({}))['results'][FOUNDER] == 'no_user'
        off = FakeDb({FOUNDER: _user(is_active=0)})
        assert tick(db=off)['results'][FOUNDER] == 'inactive'
        assert world['built'] == [] and world['sent'] == []

    def test_a_null_is_active_counts_as_active(self, world):
        db = FakeDb({FOUNDER: _user(is_active=None)})
        assert tick(db=db)['results'][FOUNDER] == 'sent'

    def test_it_never_builds_after_the_window(self, world):
        assert tick(now=AFTER)['results'][FOUNDER] == 'window_over'
        assert world['built'] == [] and world['fetched'] == []
        assert world['sent'] == [] and st() is None


# --------------------------------------------------------------------------
# the day's state, once a day, and no double send
# --------------------------------------------------------------------------

class TestOnceADay:
    def test_the_state_key_and_values_hold_no_timestamps(self):
        assert KEY == f'simple_letter_daily:{USER_ID}:{LOCAL_DATE}'
        assert sld._parse_state('started:2') == ('started', 2)
        assert sld._parse_state('built:3') == ('built', 3)
        assert sld._parse_state('sent') == ('sent', 0)
        assert sld._parse_state(None) == (None, 0)
        assert sld._parse_state('started:x') == ('started', 0)

    def test_two_ticks_the_same_day_send_once(self, world):
        assert tick()['results'][FOUNDER] == 'sent'
        for minutes in (15, 30, 45):
            assert tick(now=at(minutes))['results'][
                FOUNDER] == 'already_done'
        assert tick(now=AFTER)['results'][FOUNDER] == 'window_over'
        assert len(world['sent']) == 1 and len(world['built']) == 1
        assert st() == 'sent'

    def test_the_build_runs_under_started_one(self, world):
        tick()
        assert world['states_seen'] == ['started:1']

    def test_next_local_day_sends_again(self, world):
        assert tick()['results'][FOUNDER] == 'sent'
        assert tick(now=INSIDE + timedelta(days=1))['results'][
            FOUNDER] == 'sent'
        assert len(world['sent']) == 2

    def test_the_letter_goes_out_under_a_stable_idempotency_key(self, world):
        tick()
        (mail,) = world['sent']
        assert mail['key'] == KEY

    def test_the_stash_is_removed_once_sent(self, world):
        tick()
        assert app_state.get(KEY + ':letter') is None

    def test_a_killed_build_is_retried_on_the_next_tick(self, world):
        # A run that died leaves started:1 and the lock free.
        assert app_state.claim(KEY, 'started:1')
        assert tick()['results'][FOUNDER] == 'sent'
        assert world['states_seen'] == ['started:2']
        assert st() == 'sent' and len(world['sent']) == 1

    def test_a_build_is_given_up_on_after_three_tries(self, world):
        world['parsed'] = {'error': 'boom'}
        # The note cannot be sent either, so every try leaves started:N.
        world['send_errors'] = [RuntimeError('resend down')] * 3
        for i in range(3):
            assert tick(now=at(15 * i))['results'][FOUNDER] == 'failed'
            assert st() == f'started:{i + 1}'
        assert len(world['built']) == 3
        out = tick(now=at(45))
        assert out['results'][FOUNDER] == 'gave_up'
        assert len(world['built']) == 3          # no fourth build
        note = world['sent'][-1]
        assert note['subject'] == sld.FAILURE_SUBJECT
        assert note['key'] == KEY + ':gaveup'
        assert 'after 3 tries' in note['text']
        assert st() == 'gave_up'
        assert tick(now=at(46))['results'][FOUNDER] == 'already_done'


# --------------------------------------------------------------------------
# customer letters come first, all the way through
# --------------------------------------------------------------------------

class TestCustomerLettersFirst:
    def test_a_letter_in_flight_skips_the_tick_without_touching_state(
            self, world):
        world['in_flight'] = 2
        assert tick()['results'][FOUNDER] == 'letters_in_flight'
        assert world['built'] == [] and world['sent'] == []
        assert world['fetched'] == []
        assert od._BAKEOFF_LOCK.locked() is False
        assert st() is None
        world['in_flight'] = 0
        assert tick(now=at(15))['results'][FOUNDER] == 'sent'

    def test_a_customer_job_that_starts_during_the_inbox_read_wins(
            self, world):
        world['on_fetch'] = lambda: world.update(in_flight=1)
        out = tick()
        assert out['results'][FOUNDER] == 'yielded'
        assert len(world['fetched']) == 1          # the inbox was read
        assert world['built'] == []                # but no model call
        assert world['sent'] == []                 # and nothing mailed
        assert od._BAKEOFF_LOCK.locked() is False
        # The attempt is not spent: the state says a yield, not a try.
        assert st() == 'yielded:1'
        # The customer job finishes; the next tick starts over, still on
        # attempt one, and sends exactly once.
        world['on_fetch'] = None
        world['in_flight'] = 0
        assert tick(now=at(15))['results'][FOUNDER] == 'sent'
        assert world['states_seen'] == ['started:1']
        assert len(world['built']) == 1 and len(world['sent']) == 1
        assert st() == 'sent'
        assert tick(now=at(30))['results'][FOUNDER] == 'already_done'
        assert len(world['sent']) == 1

    def test_yielding_again_and_again_never_spends_an_attempt(self, world):
        world['on_fetch'] = lambda: world.update(in_flight=1)
        for i in range(5):
            assert tick(now=at(5 * i))['results'][FOUNDER] == 'yielded'
            assert st() == 'yielded:1'
            world['in_flight'] = 0       # the customer job ended; a new
            #                              one starts during the next read
        world['on_fetch'] = None
        assert tick(now=at(30))['results'][FOUNDER] == 'sent'
        assert world['states_seen'] == ['started:1']

    def test_a_running_bakeoff_skips_the_whole_tick(self, world):
        assert od._BAKEOFF_LOCK.acquire(blocking=False)
        try:
            db = FakeDb()
            out = tick(db=db)
            assert out['status'] == 'bakeoff_running'
            assert out['results'] == {}
            assert db.lookups == []
            assert world['built'] == [] and world['sent'] == []
        finally:
            od._BAKEOFF_LOCK.release()
        assert tick(now=at(15))['results'][FOUNDER] == 'sent'

    def test_a_lock_taken_at_the_last_moment_skips_without_state(
            self, monkeypatch, world):
        # The early look says "free", the real take says "held": the
        # non-blocking acquire is the guard that counts.
        real_running = od.bakeoff_running
        monkeypatch.setattr(od, 'bakeoff_running', lambda: False)
        assert od._BAKEOFF_LOCK.acquire(blocking=False)
        try:
            assert tick()['results'][FOUNDER] == 'lock_busy'
            assert world['built'] == [] and st() is None
        finally:
            od._BAKEOFF_LOCK.release()
        monkeypatch.setattr(od, 'bakeoff_running', real_running)
        assert tick(now=at(15))['results'][FOUNDER] == 'sent'

    def test_the_lock_is_held_while_building_and_released_after(self, world):
        assert tick()['results'][FOUNDER] == 'sent'
        assert world['lock_seen'] == [True]
        assert od._BAKEOFF_LOCK.locked() is False

    def test_the_lock_is_released_when_the_run_raises(
            self, monkeypatch, world):
        def boom(*a, **kw):
            raise RuntimeError('exploded')
        monkeypatch.setattr(sld, 'run_for', boom)
        assert tick()['results'][FOUNDER] == 'error'
        assert od._BAKEOFF_LOCK.locked() is False

    def test_the_tick_never_raises(self, world):
        class Broken:
            def get_user_by_email(self, email):
                raise RuntimeError('database gone')
        out = sld.run_scheduled(now_utc=INSIDE, db=Broken())
        assert out['results'][FOUNDER] == 'error'
        assert od._BAKEOFF_LOCK.locked() is False


# --------------------------------------------------------------------------
# a built letter whose send did not confirm
# --------------------------------------------------------------------------

class TestSendUncertain:
    def test_the_stash_and_built_come_before_the_send(self, world):
        tick()
        (mail,) = world['attempts']
        assert mail['state'] == 'built:1'
        assert mail['stash']['subject'] == mail['subject']
        assert mail['stash']['html'] == mail['html']
        assert mail['stash']['text'] == mail['text']

    def test_a_send_that_raises_is_resent_from_the_stash_never_rebuilt(
            self, world):
        world['send_errors'] = [RuntimeError('timeout talking to resend')]
        assert tick()['results'][FOUNDER] == 'send_uncertain'
        assert st() == 'built:1'
        assert world['sent'] == []
        assert len(world['built']) == 1
        # Never a could-not-be-built note after a successful build.
        assert [a['subject'] for a in world['attempts']] == [
            '[Test: simple letter] Soccer, Tuesday']
        assert tick(now=at(15))['results'][FOUNDER] == 'sent'
        assert len(world['built']) == 1                # no rebuild
        first, second = world['attempts']
        assert second['key'] == first['key'] == KEY    # same key
        assert (second['subject'], second['html'], second['text']) == (
            first['subject'], first['html'], first['text'])  # same bytes
        assert len(world['sent']) == 1 and st() == 'sent'
        assert tick(now=at(30))['results'][FOUNDER] == 'already_done'
        assert len(world['sent']) == 1

    def test_each_failed_resend_moves_built_up_and_three_tries_give_up(
            self, world):
        world['send_errors'] = [RuntimeError('down')] * 3
        assert tick()['results'][FOUNDER] == 'send_uncertain'
        assert st() == 'built:1'
        assert tick(now=at(15))['results'][FOUNDER] == 'send_uncertain'
        assert st() == 'built:2'
        assert tick(now=at(30))['results'][FOUNDER] == 'send_uncertain'
        assert st() == 'built:3'
        # Three letter sends were tried, all the same bytes and key.
        assert len(world['attempts']) == 3
        assert {a['key'] for a in world['attempts']} == {KEY}
        assert len({a['html'] for a in world['attempts']}) == 1
        out = tick(now=at(45))
        assert out['results'][FOUNDER] == 'gave_up'
        note = world['sent'][-1]
        assert note['subject'] == sld.UNSURE_SUBJECT
        assert note['key'] == KEY + ':gaveup'
        assert 'may not have arrived' in note['text']
        assert 'could not be built' not in note['text']
        # Not one could-not-be-built note, and the letter was built once.
        assert all(a['subject'] != sld.FAILURE_SUBJECT
                   for a in world['attempts'])
        assert len(world['built']) == 1
        assert st() == 'gave_up' and app_state.get(KEY + ':letter') is None
        assert tick(now=at(46))['results'][FOUNDER] == 'already_done'

    def test_a_lost_stash_cannot_be_resent_and_says_so_honestly(self, world):
        world['send_errors'] = [RuntimeError('down')]
        tick()
        app_state.delete(KEY + ':letter')
        assert tick(now=at(15))['results'][FOUNDER] == 'gave_up'
        note = world['sent'][-1]
        assert note['subject'] == sld.UNSURE_SUBJECT
        assert len(world['built']) == 1

    def test_a_stash_that_cannot_be_written_means_nothing_is_sent(
            self, monkeypatch, world):
        real_set = app_state.set

        def set_(key, value):
            if key.endswith(':letter'):
                raise RuntimeError('disk full')
            return real_set(key, value)
        monkeypatch.setattr(app_state, 'set', set_)
        assert tick()['results'][FOUNDER] == 'failed'
        assert world['attempts'] == []
        assert st() == 'started:1'         # a later tick retries

    def test_the_resend_waits_for_the_bakeoff_lock(self, world):
        world['send_errors'] = [RuntimeError('down')]
        tick()
        assert od._BAKEOFF_LOCK.acquire(blocking=False)
        try:
            assert tick(now=at(15))['status'] == 'bakeoff_running'
        finally:
            od._BAKEOFF_LOCK.release()
        assert st() == 'built:1' and len(world['attempts']) == 1


# --------------------------------------------------------------------------
# what is emailed
# --------------------------------------------------------------------------

class TestTheEmail:
    def test_goes_only_to_the_founder_address_with_a_test_subject(
            self, world):
        tick()
        (mail,) = world['sent']
        assert mail['to'] == od.shadow_recipient() == RECIPIENT
        assert mail['subject'] == '[Test: simple letter] Soccer, Tuesday'
        assert '[simple letter]' not in mail['subject']

    def test_with_no_notify_address_it_is_still_the_founder(
            self, monkeypatch, world):
        monkeypatch.delenv('NOTIFY_EMAIL', raising=False)
        tick()
        assert world['sent'][0]['to'] == od.FOUNDER_SHADOW_TO == FOUNDER

    def test_html_carries_the_banner_then_the_letter(self, world):
        tick()
        html = world['sent'][0]['html']
        assert 'Test letter, just for you.' in html
        assert 'Your real DailyNest letter still comes at its usual time' in html
        assert '<p data-item="0">Soccer practice</p>' in html
        # The banner sits right after <body>, ahead of the letter.
        assert html.index('<body>') < html.index('Test letter, just for you.')
        assert html.index('Test letter, just for you.') < html.index(
            'Your daily briefing')
        assert 'The checker flagged this one' not in html
        assert _html.escape(sld.MEMORY_WARNING) not in html

    def test_the_banner_says_claude_wrote_it(self, world):
        tick()
        mail = world['sent'][0]
        assert 'written by Claude' in mail['html']
        assert 'written by Claude' in mail['text']
        assert 'written by Claude' in sld.BANNER_BODY

    def test_a_letter_without_a_body_tag_still_gets_the_banner(self, world):
        world['parsed'] = {'_shadow_html': '<p>Plain letter</p>',
                           '_shadow_subject': '[simple letter] Hello',
                           '_simple_items': [], '_run_saved': True}
        tick()
        html = world['sent'][0]['html']
        assert html.startswith('<div')
        assert html.endswith('<p>Plain letter</p>')

    def test_text_part_has_the_banner_and_the_plain_letter(self, world):
        tick()
        text = world['sent'][0]['text']
        assert text.startswith('Test letter, just for you.')
        assert 'Compare the two.' in text
        assert 'Your daily briefing' in text  # simple_letter.render_simple_text
        assert '<' not in text

    def test_a_flagged_letter_says_why(self, world):
        world['parsed'] = {
            '_shadow_html': LETTER_HTML,
            '_shadow_subject': '[simple letter] Soccer',
            '_simple_items': [], '_run_saved': True,
            '_simple_eligibility': {
                'eligible': False,
                'reasons': ['display_mismatch', 'a<b']}}
        tick()
        mail = world['sent'][0]
        assert 'The checker flagged this one: display_mismatch, a&lt;b' in (
            mail['html'])
        assert 'a<b' not in mail['html']
        assert 'The checker flagged this one: display_mismatch, a<b' in (
            mail['text'])
        # The letter is still sent, labelled, never withheld.
        assert mail['subject'].startswith('[Test: simple letter] ')

    def test_the_inbox_is_read_the_way_the_bakeoff_reads_it(self, world):
        tick()
        assert world['fetched'] == [(USER_ID, 2)]
        emails, children, one_brain = world['augmented']
        assert one_brain is True
        assert [c['name'] for c in children] == ['Jack', 'Lucie']
        _user_id, email, today_iso = world['built'][0]
        assert email == FOUNDER
        assert today_iso == LOCAL_DATE

    def test_nothing_is_written_to_the_family_tables(self, world):
        db = FakeDb()
        tick(db=db)
        assert len(world['sent']) == 1
        assert db.unexpected == []
        assert len(world['built']) == 1  # the simple letter builder alone

    def test_the_subject_prefix_is_swapped_not_stacked(self):
        assert sld._test_subject('[simple letter] Hi') == (
            '[Test: simple letter] Hi')
        assert sld._test_subject('') == '[Test: simple letter] DailyNest'
        assert sld._test_subject(None) == '[Test: simple letter] DailyNest'
        assert sld._test_subject('Plain') == '[Test: simple letter] Plain'


# --------------------------------------------------------------------------
# a day that cannot be built
# --------------------------------------------------------------------------

class TestCouldNotBuild:
    def test_a_build_error_sends_one_short_note_and_no_letter(self, world):
        world['parsed'] = {'error': 'model said <no>'}
        assert tick()['results'][FOUNDER] == 'noted'
        (mail,) = world['sent']
        assert mail['to'] == RECIPIENT
        assert mail['subject'] == '[Test: simple letter] could not be built today'
        assert mail['key'] == KEY + ':note'
        assert 'could not be built this morning' in mail['html']
        assert 'model said &lt;no&gt;' in mail['html']
        assert '<no>' not in mail['html']
        assert 'Test letter, just for you.' not in mail['html']
        assert st() == 'noted'
        assert tick(now=at(15))['results'][FOUNDER] == 'already_done'
        assert len(world['sent']) == 1

    def test_a_disabled_claude_account_opens_the_note_with_that(self, world):
        world['parsed'] = {
            'error': 'BadRequestError: Error code: 400 - This organization '
                     'has been disabled.'}
        assert tick()['results'][FOUNDER] == 'noted'
        (mail,) = world['sent']
        assert mail['subject'] == '[Test: simple letter] could not be built today'
        assert mail['key'] == KEY + ':note'
        assert mail['text'].startswith(sld.CLAUDE_OFF_SENTENCE)
        assert mail['text'].startswith(
            "Claude couldn't write it this morning: our Claude account "
            'looks switched off, or its key was refused.')
        # The technical reason is kept after it.
        assert 'could not be built this morning' in mail['text']
        assert 'This organization has been disabled' in mail['text']
        assert st() == 'noted'

    @pytest.mark.parametrize('error', [
        'AuthenticationError: invalid x-api-key',
        'PermissionDeniedError: forbidden',
        'BadRequestError: Your credit balance is too low to access the API',
        'RuntimeError: claude-opus-5-5 needs ANTHROPIC_API_KEY'])
    def test_other_signs_of_a_switched_off_account_get_the_sentence(
            self, world, error):
        world['parsed'] = {'error': error}
        assert tick()['results'][FOUNDER] == 'noted'
        assert world['sent'][0]['text'].startswith(sld.CLAUDE_OFF_SENTENCE)

    @pytest.mark.parametrize('error', [
        'ValueError: boom', 'APITimeoutError: Request timed out.',
        'JSONDecodeError: Expecting value',
        # A Gmail token failure says "unauthorized" too; it is not Claude.
        "RefreshError: ('unauthorized_client: Client is unauthorized to "
        "retrieve access tokens', {'error': 'unauthorized_client'})",
        '<HttpError 401 when requesting https://gmail.googleapis.com/gmail/'
        'v1/users/me/messages returned "Unauthorized">'])
    def test_a_plain_error_does_not_blame_the_account(self, world, error):
        world['parsed'] = {'error': error}
        assert tick()['results'][FOUNDER] == 'noted'
        mail = world['sent'][0]
        assert sld.CLAUDE_OFF_SENTENCE not in mail['text']
        assert "Claude couldn't write it" not in mail['html']
        assert mail['text'].startswith(
            'The simple test letter could not be built this morning: ')

    def test_the_account_check_reads_the_whole_reason_not_the_cut_one(
            self, world):
        world['parsed'] = {'error': 'x' * 290 + ' organization has been disabled'}
        tick()
        # The note cuts the reason at 300 characters; the check does not.
        assert world['sent'][0]['text'].startswith(sld.CLAUDE_OFF_SENTENCE)
        assert 'disabled' not in world['sent'][0]['text'].split(
            'this morning: ', 1)[1]

    def test_an_inbox_read_error_sends_the_note(self, world):
        world['fetch_error'] = RuntimeError('gmail token revoked')
        assert tick()['results'][FOUNDER] == 'noted'
        (mail,) = world['sent']
        assert mail['subject'].endswith('could not be built today')
        assert 'gmail token revoked' in mail['text']
        assert world['built'] == []

    def test_an_empty_letter_is_a_failure_not_a_blank_email(self, world):
        world['parsed'] = {'_shadow_html': '', '_simple_items': []}
        assert tick()['results'][FOUNDER] == 'noted'
        assert len(world['sent']) == 1
        assert 'empty' in world['sent'][0]['text']

    def test_a_missing_result_is_a_failure(self, world):
        world['parsed'] = {}
        assert tick()['results'][FOUNDER] == 'noted'

    def test_the_error_text_is_cut_to_300_characters(self, world):
        world['parsed'] = {'error': 'x' * 1000}
        tick()
        text = world['sent'][0]['text']
        lead = 'The simple test letter could not be built this morning: '
        assert text.startswith(lead)
        assert 250 < len(text) - len(lead) <= 300
        assert 'x' * 301 not in text

    def test_if_the_note_cannot_be_sent_a_later_tick_tries_again(
            self, world):
        world['parsed'] = {'error': 'boom'}
        world['send_errors'] = [RuntimeError('resend down')]
        assert tick()['results'][FOUNDER] == 'failed'
        assert st() == 'started:1'
        assert od._BAKEOFF_LOCK.locked() is False
        world['parsed'] = None
        assert tick(now=at(15))['results'][FOUNDER] == 'sent'
        assert world['states_seen'] == ['started:1', 'started:2']

    def test_a_note_failure_never_raises(self, monkeypatch, world):
        def down(*a, **kw):
            raise RuntimeError('resend down')
        monkeypatch.setattr(email_service, 'send_email', down)
        world['parsed'] = {'error': 'boom'}
        assert tick()['results'][FOUNDER] == 'failed'
        assert od._BAKEOFF_LOCK.locked() is False


# --------------------------------------------------------------------------
# a morning that did not finish
# --------------------------------------------------------------------------

class TestMissedNote:
    @pytest.mark.parametrize('state,words', [
        ('started:1', 'never finished'),
        ('built:2', 'may not have arrived'),
        ('yielded:1', 'customer letter')])
    def test_an_unfinished_day_gets_one_short_note_after_the_window(
            self, world, state, words):
        assert app_state.claim(KEY, state)
        out = tick(now=AFTER)
        assert out['results'][FOUNDER] == 'missed'
        (mail,) = world['sent']
        assert mail['subject'] == sld.MISSED_SUBJECT
        assert mail['key'] == KEY + ':missed'
        assert state in mail['text'] and words in mail['text']
        assert world['built'] == [] and world['fetched'] == []
        assert st() == 'missed'
        # Once: later ticks say nothing more.
        assert tick(now=AFTER + timedelta(minutes=15))['results'][
            FOUNDER] == 'window_over'
        assert len(world['sent']) == 1

    @pytest.mark.parametrize('state', ['sent', 'noted', 'gave_up', 'missed'])
    def test_a_finished_day_gets_no_note(self, world, state):
        assert app_state.claim(KEY, state)
        assert tick(now=AFTER)['results'][FOUNDER] == 'window_over'
        assert world['sent'] == []

    def test_a_day_that_never_began_gets_no_note(self, world):
        assert tick(now=AFTER)['results'][FOUNDER] == 'window_over'
        assert world['sent'] == [] and st() is None

    def test_the_note_is_cheap_so_letters_in_flight_do_not_block_it(
            self, world):
        assert app_state.claim(KEY, 'started:1')
        world['in_flight'] = 3
        assert tick(now=AFTER)['results'][FOUNDER] == 'missed'

    def test_a_run_still_in_progress_is_not_called_missed(self, world):
        assert app_state.claim(KEY, 'started:1')
        assert od._BAKEOFF_LOCK.acquire(blocking=False)
        try:
            out = sld._tick_one(od, FakeDb(), FOUNDER, AFTER)
            assert out == 'lock_busy'
        finally:
            od._BAKEOFF_LOCK.release()
        assert world['sent'] == [] and st() == 'started:1'

    def test_before_the_window_nothing_happens(self, world):
        assert app_state.claim(KEY, 'started:1')
        early = datetime(2026, 10, 27, 7, 30, tzinfo=timezone.utc)  # 03:30
        assert tick(now=early)['results'][FOUNDER] == 'outside_window'
        assert world['sent'] == []


# --------------------------------------------------------------------------
# tomorrow's memory is verified
# --------------------------------------------------------------------------

class TestRunFileSaved:
    """With the builder stubbed: what run_for does with `_run_saved`."""

    def test_a_saved_run_file_changes_nothing(self, monkeypatch, world):
        calls = []
        monkeypatch.setattr(sl, 'save_run',
                            lambda *a, **k: calls.append(a) or 'path')
        tick()
        assert calls == []
        assert _html.escape(sld.MEMORY_WARNING) not in world['sent'][0]['html']
        assert app_state.get(sld._artifact_key(USER_ID, LOCAL_DATE)) is None

    def test_an_unsaved_run_file_is_saved_once_more(
            self, monkeypatch, world):
        calls = []
        world['parsed'] = {'_shadow_html': LETTER_HTML,
                           '_shadow_subject': '[simple letter] Hi',
                           '_simple_items': [], '_run_saved': False}
        monkeypatch.setattr(sl, 'save_run',
                            lambda email, art, now=None:
                            calls.append((email, art)) or 'path')
        tick()
        assert len(calls) == 1 and calls[0][0] == FOUNDER
        assert calls[0][1]['subject'] == '[simple letter] Hi'
        assert _html.escape(sld.MEMORY_WARNING) not in world['sent'][0]['html']
        assert app_state.get(sld._artifact_key(USER_ID, LOCAL_DATE)) is None

    def test_a_save_that_fails_twice_warns_and_keeps_a_recovery_copy(
            self, monkeypatch, world):
        world['parsed'] = {'_shadow_html': LETTER_HTML,
                           '_shadow_subject': '[simple letter] Hi',
                           '_simple_items': [], '_run_saved': False,
                           '_today': LOCAL_DATE,
                           '_simple_trace': {'today': LOCAL_DATE,
                                             'user': FOUNDER,
                                             'user_id': USER_ID,
                                             'checked_items': []}}
        monkeypatch.setattr(sl, 'save_run', lambda *a, **k: None)
        assert tick()['results'][FOUNDER] == 'sent'
        mail = world['sent'][0]
        assert _html.escape(sld.MEMORY_WARNING) in mail['html']
        assert sld.MEMORY_WARNING in mail['text']
        copy = json.loads(app_state.get(
            sld._artifact_key(USER_ID, LOCAL_DATE)))
        assert copy['today'] == LOCAL_DATE and copy['checked_items'] == []
        # The warning is in the stashed bytes too, so a re-send keeps it.
        assert sld.MEMORY_WARNING in mail['stash']['text']

    def test_the_shadow_reports_whether_the_run_file_saved(self, monkeypatch):
        for result, expected in (('path', True), (None, False)):
            monkeypatch.setattr(
                sl, 'build_simple_letter',
                lambda *a, **k: {'events': [], '_simple_stats': {}})
            monkeypatch.setattr(sl, 'render_simple_letter',
                                lambda *a, **k: ('<html/>', 't', 'Briefing'))
            monkeypatch.setattr(od, 'save_shadow_artifact', lambda *a: 'p')
            monkeypatch.setattr(sl, 'save_run',
                                lambda email, art, now=None, r=result: r)
            out = _REAL_SHADOW(None, 'u1', 'a@b.com', [], [], LOCAL_DATE)
            assert out['_run_saved'] is expected


class TestMemoryAcrossDays:
    """The REAL builder and renderer, a fake model, the run files in a
    folder under tmp_path (report_store's fallback)."""

    @pytest.fixture(autouse=True)
    def real_builder(self, monkeypatch, world):
        client = _Client({'items': [_item()]})
        world['client'] = client
        monkeypatch.setattr(od, '_simple_letter_shadow', _REAL_SHADOW)
        monkeypatch.setattr(od, '_oneshot_client', lambda model: client)
        monkeypatch.setattr(od, '_fetch_window_emails',
                            lambda user_id, days, **kw: [dict(CONCERT)])
        # The run files are stamped by the simulated clock, as production's
        # real clock would stamp them.
        real_save = sl.save_run
        clock = world['clock'] = {'now': datetime(2026, 10, 27, 5, 10, 0)}
        monkeypatch.setattr(
            sl, 'save_run',
            lambda email, art, now=None: real_save(
                email, art, now=now or clock['now']))
        world['real_save'] = real_save

    def day(self, world, n):
        """Run the tick for simulated day n (0 = Oct 27)."""
        world['clock']['now'] = datetime(2026, 10, 27 + n, 5, 10, 0)
        return tick(now=INSIDE + timedelta(days=n), db=MemoryDb())

    def last_run(self, world, n):
        """The newest run file as of simulated day n+1."""
        return sl.load_previous_run(
            FOUNDER, f'2026-10-{27 + n + 1}', user_id=USER_ID)

    def test_day_two_loads_what_day_one_saved(self, world):
        assert self.day(world, 0)['results'][FOUNDER] == 'sent'
        day1 = self.last_run(world, 0)
        assert day1['today'] == '2026-10-27' and day1['checked_items']
        assert 'g1' in day1['source_ledger']
        assert _html.escape(sld.MEMORY_WARNING) not in world['sent'][0]['html']
        assert self.day(world, 1)['results'][FOUNDER] == 'sent'
        day2 = self.last_run(world, 1)
        assert day2['today'] == '2026-10-28'
        assert day2['memory']['source'] == 'saved_run'
        assert day2['memory']['run'] == day1['stamp']
        assert len(world['sent']) == 2
        assert all(m['subject'].startswith('[Test: simple letter] ')
                   for m in world['sent'])

    def test_a_failed_save_warns_and_the_next_day_restores_it(
            self, monkeypatch, world):
        real_put = report_store.put
        monkeypatch.setattr(report_store, 'put', lambda *a, **k: None)
        assert self.day(world, 0)['results'][FOUNDER] == 'sent'
        mail = world['sent'][0]
        assert _html.escape(sld.MEMORY_WARNING) in mail['html']
        assert sld.MEMORY_WARNING in mail['text']
        copy_key = sld._artifact_key(USER_ID, '2026-10-27')
        copy = json.loads(app_state.get(copy_key))
        assert copy['today'] == '2026-10-27' and copy['checked_items']
        assert sl.load_previous_run(FOUNDER, '2026-10-28',
                                    user_id=USER_ID) is None
        # Storage comes back. Day two restores the copy, then loads it.
        monkeypatch.setattr(report_store, 'put', real_put)
        assert self.day(world, 1)['results'][FOUNDER] == 'sent'
        assert app_state.get(copy_key) is None            # copy used up
        day2 = self.last_run(world, 1)
        assert day2['memory']['source'] == 'saved_run'
        assert day2['memory']['run'] == '2026-10-27T060000'
        assert 'g1' in day2['source_ledger']
        assert _html.escape(sld.MEMORY_WARNING) not in world['sent'][1]['html']

    def test_a_copy_older_than_the_run_on_file_is_not_restored(
            self, world):
        assert self.day(world, 0)['results'][FOUNDER] == 'sent'
        stale = {'today': '2026-10-20', 'user': FOUNDER, 'user_id': USER_ID,
                 'checked_items': [], 'source_ledger': {}}
        app_state.set(sld._artifact_key(USER_ID, '2026-10-20'),
                      json.dumps(stale))
        assert self.day(world, 1)['results'][FOUNDER] == 'sent'
        day2 = self.last_run(world, 1)
        assert day2['memory']['run'] == self.last_run(world, 0)['stamp']

    def test_a_copy_more_than_a_week_old_is_left_alone(self, world):
        old = {'today': '2026-10-19', 'user': FOUNDER, 'user_id': USER_ID,
               'checked_items': [], 'source_ledger': {}}
        key = sld._artifact_key(USER_ID, '2026-10-19')
        app_state.set(key, json.dumps(old))
        assert self.day(world, 0)['results'][FOUNDER] == 'sent'
        assert app_state.get(key) is not None


# --------------------------------------------------------------------------
# Claude writes it
# --------------------------------------------------------------------------

class TestClaudeWrites:
    """Founder 2026-10-26: "yes change it to claude". The model is named by
    the module and must reach the builder, and must never be remapped to
    Grok by the xAI switch."""

    def test_run_for_passes_the_claude_model_to_the_builder(self, world):
        tick()
        assert world['models'] == [sld.WRITER_MODEL]

    def test_every_attempt_names_the_model(self, world):
        world['parsed'] = {'error': 'boom'}
        world['send_errors'] = [RuntimeError('resend down')]
        tick()
        world['parsed'] = None
        tick(now=at(15))
        assert world['models'] == [sld.WRITER_MODEL] * len(world['models'])
        assert len(world['models']) == 2

    def test_the_model_is_a_direct_claude_trial_never_remapped_to_grok(
            self, monkeypatch):
        assert sld.WRITER_MODEL in od.DIRECT_CLAUDE_TRIAL_MODELS
        assert od.is_direct_claude_trial(sld.WRITER_MODEL)
        monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
        assert od._oneshot_model(sld.WRITER_MODEL) == sld.WRITER_MODEL
        # The default writer is the one that gets remapped; this is not it.
        assert not od._oneshot_model(None).startswith('claude')

    def test_a_missing_key_is_an_error_not_a_grok_letter(self, monkeypatch):
        monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
        monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
        with pytest.raises(RuntimeError, match='needs ANTHROPIC_API_KEY'):
            od._oneshot_client(sld.WRITER_MODEL)

    def test_the_shadow_forwards_a_named_model(self, monkeypatch):
        seen = []

        def fake(*a, **kw):
            seen.append(kw)
            return {'error': 'stop'}
        monkeypatch.setattr(sl, 'build_simple_letter', fake)
        monkeypatch.setattr(sl, 'save_run', lambda *a, **k: None)
        monkeypatch.setattr(sl, 'build_artifact', lambda *a, **k: {})
        out = _REAL_SHADOW(None, 'u1', 'a@b.com', [], [], LOCAL_DATE,
                           model='x')
        assert out == {'error': 'stop'}
        assert seen[0]['model'] == 'x'

    def test_the_shadow_with_no_model_forwards_none(self, monkeypatch):
        seen = []

        def fake(*a, **kw):
            seen.append(kw)
            return {'error': 'stop'}
        monkeypatch.setattr(sl, 'build_simple_letter', fake)
        monkeypatch.setattr(sl, 'save_run', lambda *a, **k: None)
        monkeypatch.setattr(sl, 'build_artifact', lambda *a, **k: {})
        _REAL_SHADOW(None, 'u1', 'a@b.com', [], [], LOCAL_DATE)
        assert seen[0]['model'] is None

    def test_the_real_builder_runs_on_the_claude_model(
            self, monkeypatch, world):
        """End to end with the real builder and a fake client, with the Grok
        switch on: the model the client is asked for is Claude's."""
        client = _Client({'items': [_item()]})
        asked = []
        monkeypatch.setattr(od, '_simple_letter_shadow', _REAL_SHADOW)
        monkeypatch.setattr(od, '_oneshot_client',
                            lambda model: asked.append(model) or client)
        monkeypatch.setattr(od, '_fetch_window_emails',
                            lambda user_id, days, **kw: [dict(CONCERT)])
        monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
        assert tick(db=MemoryDb())['results'][FOUNDER] == 'sent'
        assert asked == [sld.WRITER_MODEL]


# --------------------------------------------------------------------------
# two lanes: the simple letter, then today's letter by Claude
# --------------------------------------------------------------------------

def cst():
    return app_state.get(CURRENT_KEY)


def early(minutes):
    return EARLY + timedelta(minutes=minutes)


@pytest.mark.usefixtures('both_lanes')
class TestTwoLanes:
    def test_the_lanes_and_their_keys(self):
        assert sld.LANES == (sld.SIMPLE, sld.CURRENT)
        assert [lane.name for lane in sld.LANES] == ['simple', 'current']
        # The simple lane's key is exactly what it always was.
        assert KEY == f'simple_letter_daily:{USER_ID}:{LOCAL_DATE}'
        assert CURRENT_KEY == (
            f'simple_letter_daily:current:{USER_ID}:{LOCAL_DATE}')
        assert KEY != CURRENT_KEY

    def test_one_tick_builds_one_lane_and_the_next_tick_the_next(
            self, world):
        out = tick()
        assert out['results'] == {FOUNDER: 'sent'}
        assert len(world['built']) == 1 and world['shadow_calls'] == []
        assert st() == 'sent' and cst() is None
        out = tick(now=at(15))
        assert out['results'] == {FOUNDER: 'current:sent'}
        assert len(world['built']) == 1
        assert len(world['shadow_calls']) == 1
        assert st() == 'sent' and cst() == 'sent'
        assert [m['subject'] for m in world['sent']] == [
            '[Test: simple letter] Soccer, Tuesday',
            CURRENT_PREFIX + 'Soccer, Tuesday']
        assert tick(now=at(30))['results'] == {FOUNDER: 'already_done'}
        assert tick(now=AFTER)['results'] == {FOUNDER: 'window_over'}
        assert len(world['sent']) == 2

    def test_a_tick_never_makes_two_model_calls(self, world):
        for i in range(4):
            tick(now=at(10 * i))
        assert len(world['built']) + len(world['shadow_calls']) == 2

    def test_each_letter_has_its_own_banner(self, world):
        tick()
        tick(now=at(15))
        simple, current = world['sent']
        assert 'This is the simple letter, written by Claude' in simple['html']
        assert _html.escape(sld.BANNER_BODY) in simple['html']
        assert sld.CURRENT_BANNER_BODY == (
            "This is today's regular DailyNest letter, written by Claude "
            'instead of Grok, from your inbox this morning. Your real '
            'letter still comes at its usual time, unchanged. Compare '
            'them.')
        html = current['html']
        assert 'Test letter, just for you.' in html
        assert _html.escape(sld.CURRENT_BANNER_BODY) in html
        assert 'This is the simple letter' not in html
        # send_shadow_digest's own strip is swapped for ours, not stacked.
        assert '2.0 shadow of' not in html
        assert 'Their usual digest already went to them' not in html
        assert '<p data-item="1">Piano lesson</p>' in html
        assert html.index('Test letter, just for you.') < html.index(
            'Your daily briefing')

    def test_the_current_letter_goes_out_as_html_alone(self, world):
        tick()
        tick(now=at(15))
        current = world['sent'][1]
        assert current['text'] is None
        assert current['stash']['text'] is None
        assert current['to'] == od.shadow_recipient() == RECIPIENT

    def test_the_current_lane_asks_for_a_claude_letter_that_is_not_sent(
            self, world):
        tick()
        tick(now=at(15))
        (call,) = world['shadow_calls']
        assert call['model'] == sld.WRITER_MODEL
        assert call['send'] is False
        assert call['days'] == 2
        assert call['base_url'] == 'https://dailynest.io'
        assert (call['user_id'], call['user_email']) == (USER_ID, FOUNDER)
        assert world['shadow_lock_seen'] == [True]
        assert od._BAKEOFF_LOCK.locked() is False

    def test_the_current_lane_reads_the_inbox_like_the_simple_lane(
            self, world):
        tick()
        tick(now=at(15))
        assert world['fetched'] == [(USER_ID, 2), (USER_ID, 2)]
        (call,) = world['shadow_calls']
        assert call['emails'] == [{'id': 'm1', 'subject': 'Practice moved'}]
        _emails, children, one_brain = world['augmented']
        assert one_brain is True
        assert [c['name'] for c in children] == ['Jack', 'Lucie']

    def test_each_lane_mails_under_its_own_idempotency_key(self, world):
        tick()
        tick(now=at(15))
        assert [m['key'] for m in world['sent']] == [KEY, CURRENT_KEY]
        assert KEY != CURRENT_KEY

    def test_the_current_lane_waits_while_the_simple_lane_is_unfinished(
            self, world):
        world['send_errors'] = [RuntimeError('down')]
        assert tick()['results'][FOUNDER] == 'send_uncertain'
        assert st() == 'built:1'
        assert tick(now=at(15))['results'][FOUNDER] == 'sent'
        assert world['shadow_calls'] == []
        assert tick(now=at(30))['results'][FOUNDER] == 'current:sent'

    def test_a_simple_yield_keeps_its_place_in_line(self, world):
        world['on_fetch'] = lambda: world.update(in_flight=1)
        assert tick()['results'][FOUNDER] == 'yielded'
        world['on_fetch'] = None
        world['in_flight'] = 0
        assert tick(now=at(15))['results'][FOUNDER] == 'sent'
        assert world['shadow_calls'] == []

    def test_the_checker_banner_belongs_to_the_simple_lane(self, world):
        world['current_parsed'] = {
            '_shadow_html': CURRENT_HTML, '_shadow_subject': CURRENT_SUBJECT,
            '_simple_eligibility': {'eligible': False, 'reasons': ['x']}}
        tick()
        tick(now=at(15))
        assert 'The checker flagged this one' not in world['sent'][1]['html']

    def test_nothing_is_written_to_the_family_tables(self, world):
        db = FakeDb()
        tick(db=db)
        tick(now=at(15), db=db)
        assert len(world['sent']) == 2
        assert db.unexpected == []

    def test_the_subject_is_relabelled_not_stacked(self):
        assert sld._test_subject(CURRENT_SUBJECT, sld.CURRENT) == (
            CURRENT_PREFIX + 'Soccer, Tuesday')
        assert sld._test_subject('[2.0 shadow] Hi', sld.CURRENT) == (
            CURRENT_PREFIX + 'Hi')
        assert sld._test_subject('', sld.CURRENT) == (
            CURRENT_PREFIX + 'DailyNest')
        assert sld._test_subject(None, sld.CURRENT) == (
            CURRENT_PREFIX + 'DailyNest')
        assert sld._test_subject('Plain', sld.CURRENT) == (
            CURRENT_PREFIX + 'Plain')
        assert sld._test_subject('[simple letter] Hi') == (
            '[Test: simple letter] Hi')

    def test_only_the_shadow_strip_is_removed_from_the_front(self):
        real = od._shadow_banner_html(
            FOUNDER, model=sld.WRITER_MODEL) + CURRENT_HTML
        assert '2.0 shadow of' in real
        assert sld._without_shadow_banner(real) == CURRENT_HTML
        assert sld._without_shadow_banner(CURRENT_HTML) == CURRENT_HTML
        assert sld._without_shadow_banner(None) == ''


@pytest.mark.usefixtures('both_lanes')
class TestCurrentLaneFailures:
    def test_a_current_failure_sends_its_own_note_and_leaves_simple_alone(
            self, world):
        assert tick()['results'][FOUNDER] == 'sent'
        world['current_parsed'] = {'error': 'model said <no>'}
        assert tick(now=at(15))['results'][FOUNDER] == 'current:noted'
        note = world['sent'][-1]
        assert note['subject'] == CURRENT_PREFIX + 'could not be built today'
        assert note['key'] == CURRENT_KEY + ':note'
        assert note['text'].startswith(
            "The test copy of today's letter could not be built this "
            'morning: ')
        assert 'model said &lt;no&gt;' in note['html']
        assert 'Test letter, just for you.' not in note['html']
        assert st() == 'sent' and cst() == 'noted'
        assert app_state.get(KEY + ':note') is None
        assert len(world['sent']) == 2        # the simple letter + the note
        assert tick(now=at(30))['results'][FOUNDER] == 'already_done'
        assert len(world['sent']) == 2

    def test_a_disabled_claude_account_is_named_on_this_lane_too(
            self, world):
        tick()
        world['current_parsed'] = {
            'error': 'BadRequestError: This organization has been '
                     'disabled.'}
        assert tick(now=at(15))['results'][FOUNDER] == 'current:noted'
        assert world['sent'][-1]['text'].startswith(sld.CLAUDE_OFF_SENTENCE)

    def test_an_empty_letter_is_a_failure_not_a_blank_email(self, world):
        tick()
        world['current_parsed'] = {'_shadow_html': '',
                                   '_shadow_subject': CURRENT_SUBJECT}
        assert tick(now=at(15))['results'][FOUNDER] == 'current:noted'
        assert 'empty' in world['sent'][-1]['text']
        assert len(world['sent']) == 2

    def test_a_builder_that_raises_is_a_failure_and_frees_the_lock(
            self, monkeypatch, world):
        tick()

        def boom(*a, **kw):
            raise RuntimeError('exploded')
        monkeypatch.setattr(od, 'send_shadow_digest', boom)
        assert tick(now=at(15))['results'][FOUNDER] == 'current:noted'
        assert 'exploded' in world['sent'][-1]['text']
        assert od._BAKEOFF_LOCK.locked() is False

    def test_a_simple_failure_does_not_stop_the_current_lane(self, world):
        world['parsed'] = {'error': 'boom'}
        assert tick()['results'][FOUNDER] == 'noted'
        assert st() == 'noted'
        assert tick(now=at(15))['results'][FOUNDER] == 'current:sent'
        assert cst() == 'sent'
        assert [m['subject'] for m in world['sent']] == [
            '[Test: simple letter] could not be built today',
            CURRENT_PREFIX + 'Soccer, Tuesday']

    def test_a_simple_lane_that_gives_up_hands_over_the_morning(self, world):
        world['parsed'] = {'error': 'boom'}
        # The notes cannot be sent, so every try leaves started:N.
        world['send_errors'] = [RuntimeError('resend down')] * 3
        for i in range(3):
            assert tick(now=early(15 * i))['results'][FOUNDER] == 'failed'
            assert st() == f'started:{i + 1}'
        assert tick(now=early(45))['results'][FOUNDER] == 'gave_up'
        assert tick(now=early(60))['results'][FOUNDER] == 'current:sent'
        assert st() == 'gave_up' and cst() == 'sent'
        assert len(world['built']) == 3
        assert len(world['shadow_calls']) == 1

    def test_a_killed_current_build_is_retried(self, world):
        assert app_state.claim(KEY, 'sent')
        assert app_state.claim(CURRENT_KEY, 'started:1')
        assert tick()['results'][FOUNDER] == 'current:sent'
        assert world['shadow_states_seen'] == ['started:2']
        assert world['built'] == []

    def test_a_current_build_is_given_up_on_after_three_tries(self, world):
        assert app_state.claim(KEY, 'sent')
        assert app_state.claim(CURRENT_KEY, 'started:3')
        assert tick()['results'][FOUNDER] == 'current:gave_up'
        assert world['shadow_calls'] == []
        note = world['sent'][-1]
        assert note['subject'] == CURRENT_PREFIX + 'could not be built today'
        assert note['key'] == CURRENT_KEY + ':gaveup'
        assert 'after 3 tries' in note['text']
        assert cst() == 'gave_up'
        assert tick(now=at(15))['results'][FOUNDER] == 'already_done'


@pytest.mark.usefixtures('both_lanes')
class TestCurrentLaneSendUncertain:
    def test_a_send_that_raises_is_resent_from_its_stash_never_rebuilt(
            self, world):
        world['send_errors'] = [None, RuntimeError('resend timed out')]
        assert tick()['results'][FOUNDER] == 'sent'
        assert tick(now=at(15))['results'][FOUNDER] == (
            'current:send_uncertain')
        assert cst() == 'built:1' and st() == 'sent'
        assert len(world['shadow_calls']) == 1
        # Never a could-not-be-built note after a successful build.
        assert [a['subject'] for a in world['attempts']] == [
            '[Test: simple letter] Soccer, Tuesday',
            CURRENT_PREFIX + 'Soccer, Tuesday']
        assert tick(now=at(30))['results'][FOUNDER] == 'current:sent'
        assert len(world['shadow_calls']) == 1               # no rebuild
        first, second = world['attempts'][1:]
        assert second['key'] == first['key'] == CURRENT_KEY  # same key
        assert (second['subject'], second['html'], second['text']) == (
            first['subject'], first['html'], first['text'])  # same bytes
        assert first['stash']['html'] == first['html']
        assert cst() == 'sent'
        assert app_state.get(CURRENT_KEY + ':letter') is None
        assert tick(now=at(45))['results'][FOUNDER] == 'already_done'

    def test_three_failed_resends_give_up_with_an_honest_note(self, world):
        world['send_errors'] = [None] + [RuntimeError('down')] * 3
        assert tick(now=early(0))['results'][FOUNDER] == 'sent'
        for i, built in enumerate(('built:1', 'built:2', 'built:3'), 1):
            out = tick(now=early(15 * i))
            assert out['results'][FOUNDER] == 'current:send_uncertain'
            assert cst() == built
        assert tick(now=early(60))['results'][FOUNDER] == 'current:gave_up'
        note = world['sent'][-1]
        assert note['subject'] == (
            CURRENT_PREFIX + 'built, but may not have arrived')
        assert note['key'] == CURRENT_KEY + ':gaveup'
        assert "The test copy of today's letter was built this morning" in (
            note['text'])
        assert 'could not be built' not in note['text']
        assert len(world['shadow_calls']) == 1
        assert cst() == 'gave_up' and st() == 'sent'
        assert app_state.get(CURRENT_KEY + ':letter') is None

    def test_a_lost_stash_gives_up_without_a_rebuild(self, world):
        assert app_state.claim(KEY, 'sent')
        world['send_errors'] = [RuntimeError('down')]
        assert tick()['results'][FOUNDER] == 'current:send_uncertain'
        app_state.delete(CURRENT_KEY + ':letter')
        assert tick(now=at(15))['results'][FOUNDER] == 'current:gave_up'
        assert world['sent'][-1]['subject'] == (
            CURRENT_PREFIX + 'built, but may not have arrived')
        assert len(world['shadow_calls']) == 1


@pytest.mark.usefixtures('both_lanes')
class TestCurrentLaneCustomerLettersFirst:
    def test_a_customer_job_during_the_current_inbox_read_wins(self, world):
        assert tick()['results'][FOUNDER] == 'sent'
        world['on_fetch'] = lambda: world.update(in_flight=1)
        assert tick(now=at(15))['results'][FOUNDER] == 'current:yielded'
        assert len(world['fetched']) == 2          # the inbox was read
        assert world['shadow_calls'] == []         # but no model call
        assert len(world['sent']) == 1             # and nothing mailed
        assert od._BAKEOFF_LOCK.locked() is False
        assert cst() == 'yielded:1'                # no attempt spent
        world['on_fetch'] = None
        world['in_flight'] = 0
        assert tick(now=at(30))['results'][FOUNDER] == 'current:sent'
        assert world['shadow_states_seen'] == ['started:1']
        assert len(world['sent']) == 2

    def test_a_letter_in_flight_skips_the_tick_for_either_lane(self, world):
        assert tick()['results'][FOUNDER] == 'sent'
        world['in_flight'] = 1
        assert tick(now=at(15))['results'][FOUNDER] == 'letters_in_flight'
        assert cst() is None and world['shadow_calls'] == []
        assert od._BAKEOFF_LOCK.locked() is False


@pytest.mark.usefixtures('both_lanes')
class TestMissedNotesForBothLanes:
    def test_every_unfinished_lane_gets_a_note_in_one_tick(self, world):
        assert app_state.claim(KEY, 'started:1')
        assert app_state.claim(CURRENT_KEY, 'built:2')
        out = tick(now=AFTER)
        assert out['results'][FOUNDER] == 'missed,current:missed'
        assert [m['subject'] for m in world['sent']] == [
            sld.MISSED_SUBJECT, CURRENT_PREFIX + 'none made it this morning']
        assert [m['key'] for m in world['sent']] == [
            KEY + ':missed', CURRENT_KEY + ':missed']
        simple, current = world['sent']
        assert simple['text'].startswith(
            'No simple test letter made it to you this morning. '
            'Last state: started:1')
        assert current['text'].startswith(
            "No test copy of today's letter made it to you this morning. "
            'Last state: built:2')
        assert 'may not have arrived' in current['text']
        assert st() == 'missed' and cst() == 'missed'
        assert world['built'] == [] and world['shadow_calls'] == []
        assert world['fetched'] == []
        # Once: later ticks say nothing more.
        assert tick(now=AFTER + timedelta(minutes=15))['results'][
            FOUNDER] == 'window_over'
        assert len(world['sent']) == 2

    def test_a_lane_that_never_got_a_turn_is_told_about(self, world):
        assert app_state.claim(KEY, 'sent')
        assert tick(now=AFTER)['results'][FOUNDER] == 'current:missed'
        (mail,) = world['sent']
        assert mail['subject'] == CURRENT_PREFIX + 'none made it this morning'
        assert 'Last state: not started' in mail['text']
        assert 'never got a turn' in mail['text']
        assert cst() == 'missed' and st() == 'sent'
        assert world['shadow_calls'] == []

    def test_the_rule_reads_the_same_in_both_directions(self, world):
        # Not a morning that can happen in order, but the rule is the
        # same: a lane with no state is told when the other one began.
        assert app_state.claim(CURRENT_KEY, 'started:1')
        assert tick(now=AFTER)['results'][FOUNDER] == (
            'missed,current:missed')
        assert len(world['sent']) == 2

    def test_a_day_that_never_began_gets_no_note(self, world):
        assert tick(now=AFTER)['results'][FOUNDER] == 'window_over'
        assert world['sent'] == [] and st() is None and cst() is None

    def test_finished_lanes_get_no_note(self, world):
        tick()
        tick(now=at(15))
        assert tick(now=AFTER)['results'][FOUNDER] == 'window_over'
        assert len(world['sent']) == 2


@pytest.mark.usefixtures('both_lanes')
class TestMemoryIsTheSimpleLanesOnly:
    def test_the_current_lane_has_no_run_file_to_restore_or_check(
            self, monkeypatch, world):
        calls = {'restore': 0, 'saved': 0}
        monkeypatch.setattr(
            sld, '_restore_memory',
            lambda *a, **k: calls.update(restore=calls['restore'] + 1))
        monkeypatch.setattr(
            sld, '_memory_saved',
            lambda *a, **k: calls.update(saved=calls['saved'] + 1) or True)
        tick()
        assert calls == {'restore': 1, 'saved': 1}
        world['current_parsed'] = {
            '_shadow_html': CURRENT_HTML, '_shadow_subject': CURRENT_SUBJECT,
            '_run_saved': False}
        assert tick(now=at(15))['results'][FOUNDER] == 'current:sent'
        assert calls == {'restore': 1, 'saved': 1}
        assert _html.escape(sld.MEMORY_WARNING) not in (
            world['sent'][1]['html'])
        assert app_state.get(sld._artifact_key(USER_ID, LOCAL_DATE)) is None


@pytest.mark.usefixtures('both_lanes')
class TestSendShadowContract:
    """The current lane leans on send_shadow_digest(send=False): it must
    mail nobody and persist nothing. These run the REAL function with its
    engine, renderer and artifact store replaced."""

    @pytest.fixture
    def real_shadow(self, monkeypatch, world):
        import source_delivery_contract
        seen = {'run': [], 'artifacts': [], 'controls': [], 'alerts': [],
                'result': None}

        def run(db, user_id, **kw):
            seen['run'].append(dict(kw, user_id=user_id))
            if seen['result'] is not None:
                return seen['result']
            return {'_model': kw.get('model'), '_email_count': 1}
        monkeypatch.setattr(od, 'run_oneshot_digest', run)
        monkeypatch.setattr(
            od, 'render_oneshot_html',
            lambda db, uid, parsed, base_url='': (
                CURRENT_HTML, 'plain text', 'Soccer, Tuesday'))
        monkeypatch.setattr(
            od, 'save_shadow_artifact',
            lambda email, subject, html: seen['artifacts'].append(
                (subject, html)) or '/shadow/x.html')
        monkeypatch.setattr(
            source_delivery_contract, 'assert_source_controls',
            lambda *a, **k: seen['controls'].append(k))
        monkeypatch.setattr(
            od, 'maybe_alert_failclosed',
            lambda subject, body, **kw: seen['alerts'].append(subject))
        monkeypatch.setattr(od, 'send_shadow_digest', _REAL_SEND_SHADOW)
        return seen

    def test_send_false_mails_nobody_and_persists_nothing(
            self, world, real_shadow):
        emails = [{'id': 'm1', 'subject': 'Practice moved'}]
        parsed = od.send_shadow_digest(
            FakeDb(), USER_ID, FOUNDER, emails=emails, days=2,
            base_url='https://dailynest.io', model=sld.WRITER_MODEL,
            send=False)
        assert world['attempts'] == []             # nothing mailed
        (run,) = real_shadow['run']
        assert run['persist'] is False             # nothing persisted
        assert run['model'] == sld.WRITER_MODEL and run['emails'] == emails
        assert parsed['_shadow_subject'].startswith('[2.0 shadow ')
        assert parsed['_shadow_subject'].endswith('] Soccer, Tuesday')
        assert parsed['_shadow_html'].endswith(CURRENT_HTML)
        assert '2.0 shadow of ' + FOUNDER in parsed['_shadow_html']
        assert '_shadow_to' not in parsed

    def test_send_true_is_the_only_thing_that_would_mail(
            self, world, real_shadow):
        od.send_shadow_digest(
            FakeDb(), USER_ID, FOUNDER, emails=[], days=2, send=True)
        assert len(world['attempts']) == 1

    def test_the_current_lane_through_the_real_builder(
            self, world, real_shadow):
        assert tick()['results'][FOUNDER] == 'sent'
        assert tick(now=at(15))['results'][FOUNDER] == 'current:sent'
        # Two mails: the simple letter and ours. The builder sent none.
        assert [a['subject'] for a in world['attempts']] == [
            '[Test: simple letter] Soccer, Tuesday',
            CURRENT_PREFIX + 'Soccer, Tuesday']
        html = world['sent'][1]['html']
        assert '2.0 shadow of' not in html
        assert 'Test letter, just for you.' in html
        (run,) = real_shadow['run']
        assert run['persist'] is False and run['model'] == sld.WRITER_MODEL
        assert real_shadow['alerts'] == []

    def test_a_failed_build_also_raises_the_shadow_failure_alert(
            self, world, real_shadow):
        """Known and kept: send_shadow_digest emails the founder its own
        '2.0 shadow failed' alert on an engine error, beside this lane's
        short note."""
        assert tick()['results'][FOUNDER] == 'sent'
        real_shadow['result'] = {'error': 'RuntimeError: boom'}
        assert tick(now=at(15))['results'][FOUNDER] == 'current:noted'
        assert real_shadow['alerts'] == [
            f'DailyNest: 2.0 shadow failed for {FOUNDER}']
        assert world['sent'][-1]['subject'] == (
            CURRENT_PREFIX + 'could not be built today')


# --------------------------------------------------------------------------
# wired in
# --------------------------------------------------------------------------

def _source(name):
    root = os.path.dirname(HERE)
    with open(os.path.join(root, name), errors='ignore') as fh:
        return fh.read()


class TestWiring:
    def test_the_switch_is_registered_as_default_off(self):
        # Unset = OFF since 2026-11-03, so /admin/flags reads it as a bool.
        assert "('SIMPLE_LETTER_DAILY', 'bool', None)" in _source(
            'web_server.py')

    def test_the_scheduler_runs_it_every_fifteen_minutes(self):
        src = _source('web_server.py')
        assert "id='simple_letter_daily'" in src
        block = src[src.index('def _simple_letter_daily_tick'):]
        block = block[:block.index("print(\"[Scheduler] simple letter daily")]
        assert 'IntervalTrigger(minutes=15)' in block
        assert '_sld.run_scheduled()' in block
        assert "_threaded(_simple_letter_daily_tick, 'simple_letter_daily')" in block

    def test_the_send_site_is_classified(self):
        src = _source('tests/test_every_customer_email_unsubscribes.py')
        assert "'simple_letter_daily.py': 'FOUNDER" in src

    def test_no_em_dashes_in_the_module(self):
        assert chr(0x2014) not in _source('simple_letter_daily.py')

    def test_every_mail_this_module_sends_carries_an_idempotency_key(self):
        src = _source('simple_letter_daily.py')
        assert len(re.findall(r'send_email\(', src)) == 1
        assert 'idempotency_key=idempotency_key' in src
