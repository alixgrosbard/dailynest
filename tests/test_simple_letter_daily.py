"""The simple letter, emailed to the founder each morning as a test
(simple_letter_daily.py, SIMPLE_LETTER_DAILY, 2026-10-26).

Founder: "Let's run it for me for a couple days, then i'll ask 3
volunteers." Every test is offline: no Gmail, no model, no Resend. The
inbox read, the letter builder, the real-letter check and the mailer are
all replaced, and the day claim runs against a throwaway database file.
"""
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import email_service  # noqa: E402
import oneshot_digest as od  # noqa: E402
import simple_letter_daily as sld  # noqa: E402

FOUNDER = 'alixgrosbard@gmail.com'
RECIPIENT = 'founder-inbox@example.com'

# October 2026 is daylight time in New York (UTC-4).
# 09:10 UTC is 05:10 on the founder's clock, inside her window and inside
# the bake-off quiet hours (02:00 to 10:00 UTC).
INSIDE = datetime(2026, 10, 27, 9, 10, tzinfo=timezone.utc)

LETTER_HTML = ('<html><body><h1>Your daily briefing</h1>'
               '<p data-item="0">Soccer practice</p></body></html>')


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


def _user(tz='America/New_York', **extra):
    user = {'id': 'u-founder', 'email': FOUNDER, 'timezone': tz,
            'is_active': 1}
    user.update(extra)
    return user


@pytest.fixture(autouse=True)
def world(monkeypatch, tmp_path):
    for name in ('SIMPLE_LETTER_DAILY', 'SIMPLE_LETTER_DAILY_ACCOUNTS'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('NOTIFY_EMAIL', RECIPIENT)
    # The once-a-day claim lives in app_state, inside DATABASE_PATH.
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'app_state.db'))

    state = {'built': [], 'sent': [], 'fetched': [], 'lock_seen': [],
             'parsed': None}

    def _fetch(user_id, days, **kw):
        state['fetched'].append((user_id, days))
        return [{'id': 'm1', 'subject': 'Practice moved'}]

    def _augment(emails, children=None, one_brain=False):
        state['augmented'] = (list(emails), children, one_brain)
        return list(emails)

    def _build(db, user_id, user_email, emails, children, today_iso):
        state['built'].append((user_id, user_email, today_iso))
        state['lock_seen'].append(od._BAKEOFF_LOCK.locked())
        if state['parsed'] is not None:
            return state['parsed']
        return {'_shadow_html': LETTER_HTML,
                '_shadow_subject': '[simple letter] Soccer, Tuesday',
                '_simple_items': [],
                '_simple_eligibility': {'eligible': True, 'reasons': []}}

    def _send(to, subject, html, text_body=None, **kw):
        state['sent'].append({'to': to, 'subject': subject, 'html': html,
                              'text': text_body})
        return {'id': 'r1'}

    monkeypatch.setattr(od, '_fetch_window_emails', _fetch)
    monkeypatch.setattr(od, '_augment_gathered_emails', _augment)
    monkeypatch.setattr(od, '_simple_letter_shadow', _build)
    monkeypatch.setattr(od, 'bakeoff_letters_in_flight', lambda: 0)
    monkeypatch.setattr(email_service, 'send_email', _send)
    yield state
    # A test that failed mid-run must not leave the shared lock held.
    if od._BAKEOFF_LOCK.locked():
        try:
            od._BAKEOFF_LOCK.release()
        except RuntimeError:
            pass


def tick(now=INSIDE, db=None):
    return sld.run_scheduled(now_utc=now, db=db or FakeDb())


# --------------------------------------------------------------------------
# the switch and the allowlist
# --------------------------------------------------------------------------

class TestSwitch:
    def test_unset_is_on(self):
        assert sld.enabled() is True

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

    def test_other_values_leave_it_on(self, monkeypatch):
        monkeypatch.setenv('SIMPLE_LETTER_DAILY', '1')
        assert sld.enabled() is True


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


# --------------------------------------------------------------------------
# once a day
# --------------------------------------------------------------------------

class TestOncePerLocalDay:
    def test_second_tick_the_same_day_sends_nothing(self, world):
        assert tick()['results'][FOUNDER] == 'sent'
        later = INSIDE + timedelta(minutes=15)
        assert tick(now=later)['results'][FOUNDER] == 'already_claimed'
        assert tick(now=later + timedelta(minutes=15))['results'][
            FOUNDER] == 'already_claimed'
        assert len(world['sent']) == 1
        assert len(world['built']) == 1

    def test_next_local_day_sends_again(self, world):
        assert tick()['results'][FOUNDER] == 'sent'
        assert tick(now=INSIDE + timedelta(days=1))['results'][
            FOUNDER] == 'sent'
        assert len(world['sent']) == 2

    def test_the_claim_is_per_family_per_local_date(self):
        assert sld._claim_key('u1', '2026-10-27') == (
            'simple_letter_daily:u1:2026-10-27')
        assert sld._claim_today('u1', '2026-10-27') is True
        assert sld._claim_today('u1', '2026-10-27') is False
        assert sld._claim_today('u2', '2026-10-27') is True
        assert sld._claim_today('u1', '2026-10-28') is True

    def test_a_failed_build_still_spends_the_day(self, world):
        world['parsed'] = {'error': 'model unreachable'}
        assert tick()['results'][FOUNDER] == 'failure_note'
        world['parsed'] = None
        later = INSIDE + timedelta(minutes=15)
        assert tick(now=later)['results'][FOUNDER] == 'already_claimed'
        assert len(world['sent']) == 1  # the one note, nothing more


# --------------------------------------------------------------------------
# never beside a real letter or a bake-off
# --------------------------------------------------------------------------

class TestNeverBesideAnythingElse:
    def test_letters_in_flight_skip_without_claiming(
            self, monkeypatch, world):
        monkeypatch.setattr(od, 'bakeoff_letters_in_flight', lambda: 2)
        assert tick()['results'][FOUNDER] == 'letters_in_flight'
        assert world['built'] == [] and world['sent'] == []
        assert od._BAKEOFF_LOCK.locked() is False
        # The quiet minute arrives: a later tick still sends.
        monkeypatch.setattr(od, 'bakeoff_letters_in_flight', lambda: 0)
        later = INSIDE + timedelta(minutes=15)
        assert tick(now=later)['results'][FOUNDER] == 'sent'
        assert len(world['sent']) == 1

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
        later = INSIDE + timedelta(minutes=15)
        assert tick(now=later)['results'][FOUNDER] == 'sent'

    def test_a_lock_taken_at_the_last_moment_skips_without_claiming(
            self, monkeypatch, world):
        # The early look says "free", the real take says "held": the
        # non-blocking acquire is the guard that counts.
        real_running = od.bakeoff_running
        monkeypatch.setattr(od, 'bakeoff_running', lambda: False)
        assert od._BAKEOFF_LOCK.acquire(blocking=False)
        try:
            assert tick()['results'][FOUNDER] == 'lock_busy'
            assert world['built'] == []
        finally:
            od._BAKEOFF_LOCK.release()
        monkeypatch.setattr(od, 'bakeoff_running', real_running)
        later = INSIDE + timedelta(minutes=15)
        assert tick(now=later)['results'][FOUNDER] == 'sent'

    def test_the_lock_is_held_while_building_and_released_after(self, world):
        assert tick()['results'][FOUNDER] == 'sent'
        assert world['lock_seen'] == [True]
        assert od._BAKEOFF_LOCK.locked() is False

    def test_the_lock_is_released_when_the_run_raises(
            self, monkeypatch, world):
        def boom(db, user_id, email):
            raise RuntimeError('exploded')
        monkeypatch.setattr(sld, 'run_for', boom)
        out = tick()
        assert out['results'][FOUNDER] == 'error'
        assert od._BAKEOFF_LOCK.locked() is False

    def test_the_lock_is_released_when_the_claim_is_already_spent(
            self, world):
        tick()
        later = INSIDE + timedelta(minutes=15)
        assert tick(now=later)['results'][FOUNDER] == 'already_claimed'
        assert od._BAKEOFF_LOCK.locked() is False

    def test_the_tick_never_raises(self, monkeypatch, world):
        class Broken:
            def get_user_by_email(self, email):
                raise RuntimeError('database gone')
        out = sld.run_scheduled(now_utc=INSIDE, db=Broken())
        assert out['results'][FOUNDER] == 'error'
        assert od._BAKEOFF_LOCK.locked() is False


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

    def test_a_letter_without_a_body_tag_still_gets_the_banner(self, world):
        world['parsed'] = {'_shadow_html': '<p>Plain letter</p>',
                           '_shadow_subject': '[simple letter] Hello',
                           '_simple_items': []}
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
            '_simple_items': [],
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
        assert world['fetched'] == [('u-founder', 2)]
        emails, children, one_brain = world['augmented']
        assert one_brain is True
        assert [c['name'] for c in children] == ['Jack', 'Lucie']
        _user_id, email, today_iso = world['built'][0]
        assert email == FOUNDER
        assert re.fullmatch(r'\d{4}-\d{2}-\d{2}', today_iso)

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

class TestFailureNote:
    def test_a_build_error_sends_one_short_note_and_no_letter(self, world):
        world['parsed'] = {'error': 'model said <no>'}
        assert tick()['results'][FOUNDER] == 'failure_note'
        (mail,) = world['sent']
        assert mail['to'] == RECIPIENT
        assert mail['subject'] == '[Test: simple letter] could not be built today'
        assert 'could not be built this morning' in mail['html']
        assert 'model said &lt;no&gt;' in mail['html']
        assert '<no>' not in mail['html']
        assert 'Test letter, just for you.' not in mail['html']

    def test_an_inbox_read_error_sends_the_note(self, monkeypatch, world):
        def broken(user_id, days, **kw):
            raise RuntimeError('gmail token revoked')
        monkeypatch.setattr(od, '_fetch_window_emails', broken)
        assert tick()['results'][FOUNDER] == 'failure_note'
        (mail,) = world['sent']
        assert mail['subject'].endswith('could not be built today')
        assert 'gmail token revoked' in mail['text']
        assert world['built'] == []

    def test_an_empty_letter_is_a_failure_not_a_blank_email(self, world):
        world['parsed'] = {'_shadow_html': '', '_simple_items': []}
        assert tick()['results'][FOUNDER] == 'failure_note'
        assert len(world['sent']) == 1
        assert 'empty' in world['sent'][0]['text']

    def test_a_missing_result_is_a_failure(self, world):
        world['parsed'] = {}
        assert tick()['results'][FOUNDER] == 'failure_note'

    def test_the_error_text_is_cut_to_300_characters(self, world):
        world['parsed'] = {'error': 'x' * 1000}
        tick()
        text = world['sent'][0]['text']
        lead = 'The simple test letter could not be built this morning: '
        assert text.startswith(lead)
        assert 250 < len(text) - len(lead) <= 300
        assert 'x' * 301 not in text

    def test_if_the_note_cannot_be_sent_nothing_raises(
            self, monkeypatch, world):
        def down(*a, **kw):
            raise RuntimeError('resend down')
        monkeypatch.setattr(email_service, 'send_email', down)
        world['parsed'] = {'error': 'boom'}
        assert tick()['results'][FOUNDER] == 'failed'
        assert od._BAKEOFF_LOCK.locked() is False

    def test_a_failed_letter_send_falls_back_to_the_note(
            self, monkeypatch, world):
        calls = []

        def flaky(to, subject, html, text_body=None, **kw):
            calls.append(subject)
            if len(calls) == 1:
                raise RuntimeError('resend 500')
            world['sent'].append({'subject': subject})
        monkeypatch.setattr(email_service, 'send_email', flaky)
        assert tick()['results'][FOUNDER] == 'failure_note'
        assert calls[0].startswith('[Test: simple letter] Soccer')
        assert calls[1].endswith('could not be built today')


# --------------------------------------------------------------------------
# wired in
# --------------------------------------------------------------------------

def _source(name):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, name), errors='ignore') as fh:
        return fh.read()


class TestWiring:
    def test_the_switch_is_registered_as_a_kill_switch(self):
        assert "('SIMPLE_LETTER_DAILY', 'killsw', None)" in _source(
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
