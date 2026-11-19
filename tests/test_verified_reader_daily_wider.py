"""Verified reader, wider shadow (2026-11-01): who runs, that it is on by
default, the founder-only copy for grading, and several steps per tick.

Everything is fake: no Gmail, no model, no email. The runner's own guards
(quiet clock, family window, letters in flight, bake-off lock) are the real
ones.
"""
import threading
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

import app_state
import oneshot_digest as od
import verified_reader as vr
import verified_reader_daily as vrd

ET = ZoneInfo('America/New_York')
BASE = sorted(vrd.ALLOWLIST)
FOUNDER_COPY_TO = 'founder-copy@example.com'


def _utc_at(hour, day=28):
    return datetime(2026, 10, day, hour, 0, tzinfo=ET).astimezone(timezone.utc)


class Db:
    """Just enough database: users by email, and delivered-letter counts."""

    def __init__(self, counts=None, inactive=()):
        self.users = {}
        self.counts = dict(counts or {})
        self.count_calls = 0
        for email in BASE:
            self._add(email, 0)
        for email, n in (counts or {}).items():
            self._add(email, n)
        for email in inactive:
            self.users[email]['is_active'] = 0

    def _add(self, email, n):
        self.users[email] = {'id': f'u-{email.split("@")[0]}', 'email': email,
                             'timezone': 'America/New_York', 'is_active': 1}

    def set_letters(self, email, n):
        if email not in self.users:
            self._add(email, n)
        self.counts[email] = n

    def deactivate(self, email):
        self.users[email]['is_active'] = 0

    # --- what verified_reader_daily asks ---
    def get_user_by_email(self, email):
        return self.users.get(email)

    def get_active_users(self):
        return [u for u in self.users.values() if u['is_active'] == 1]

    def count_digest_history_since(self, days):
        self.count_calls += 1
        assert days == 7
        return {self.users[e]['id']: n for e, n in self.counts.items() if n}


@pytest.fixture()
def env(monkeypatch, tmp_path):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'app_state.db'))
    monkeypatch.delenv('VERIFIED_READER_SHADOW', raising=False)      # unset = the real default
    monkeypatch.delenv('VERIFIED_READER_ACCOUNTS', raising=False)
    return tmp_path


def _busy(n_extra=7):
    """Seven other families, busiest first: fam0 has 7 letters ... fam6 has 1."""
    return {f'fam{i}@example.com': 7 - i for i in range(n_extra)}


# ===========================================================================
# 1. Who: the three plus the five busiest others, picked once
# ===========================================================================

def test_the_five_busiest_other_families_are_picked_and_the_three_are_left_out(env):
    counts = _busy()
    counts[BASE[0]] = 99                       # the busiest of all is already one of the three
    db = Db(counts)
    assert vrd.chosen_emails(db) == [f'fam{i}@example.com' for i in range(5)]
    assert set(BASE).isdisjoint(vrd.chosen_emails(db))
    assert vrd.allowed_emails(db) == frozenset(BASE) | {f'fam{i}@example.com' for i in range(5)}


def test_inactive_accounts_and_families_with_no_letters_are_never_picked(env):
    counts = _busy()
    db = Db(counts, inactive=['fam0@example.com', 'fam1@example.com'])
    db.set_letters('quiet@example.com', 0)                       # no letters in 7 days
    picked = vrd.chosen_emails(db)
    assert 'fam0@example.com' not in picked and 'fam1@example.com' not in picked
    assert 'quiet@example.com' not in picked
    assert picked == [f'fam{i}@example.com' for i in range(2, 7)]


def test_the_pick_is_stored_once_and_does_not_reshuffle_when_counts_change(env):
    db = Db(_busy())
    first = vrd.chosen_emails(db)
    assert app_state.get_json(vrd.CHOSEN_KEY)['emails'] == first
    calls = db.count_calls
    # The two lowest chosen families go quiet and two others become very busy.
    db.set_letters('fam4@example.com', 0)
    db.set_letters('fam3@example.com', 0)
    db.set_letters('fam5@example.com', 50)
    db.set_letters('newcomer@example.com', 60)
    for _ in range(3):                                            # three more ticks
        assert vrd.chosen_emails(db) == first
    assert db.count_calls == calls                                # the ranking is not even asked again


def test_a_chosen_family_that_goes_inactive_is_replaced_and_the_others_stay(env):
    db = Db(_busy())
    first = vrd.chosen_emails(db)
    assert first == [f'fam{i}@example.com' for i in range(5)]
    db.deactivate('fam2@example.com')
    second = vrd.chosen_emails(db)
    assert 'fam2@example.com' not in second
    assert second[:2] == first[:2] and second[2:4] == first[3:5]   # the rest keep their place
    assert second[4] == 'fam5@example.com'                         # next busiest fills the slot
    assert app_state.get_json(vrd.CHOSEN_KEY)['emails'] == second
    assert vrd.chosen_emails(db) == second                         # and that is stable too


def test_fewer_than_five_qualifying_families_are_topped_up_later_without_moving_anyone(env):
    db = Db({'a@example.com': 3, 'b@example.com': 2})
    assert vrd.chosen_emails(db) == ['a@example.com', 'b@example.com']
    db.set_letters('c@example.com', 9)
    assert vrd.chosen_emails(db) == ['a@example.com', 'b@example.com', 'c@example.com']


def test_a_database_that_cannot_answer_picks_nobody_and_stores_nothing(env):
    class Broken(Db):
        def count_digest_history_since(self, days):
            raise RuntimeError('db down')
    db = Broken(_busy())
    assert vrd.chosen_emails(db) == []
    assert app_state.get_json(vrd.CHOSEN_KEY) is None
    assert vrd.allowed_emails(db) == frozenset(BASE)


def test_an_unreadable_user_lookup_keeps_a_chosen_family(env):
    db = Db(_busy())
    first = vrd.chosen_emails(db)

    class Blip(Db):
        def get_user_by_email(self, email):
            raise RuntimeError('blip')
    blip = Blip(_busy())
    assert vrd.chosen_emails(blip) == first


def test_the_env_list_can_only_narrow_the_eight(env, monkeypatch):
    db = Db(_busy())
    chosen = vrd.chosen_emails(db)
    monkeypatch.setenv('VERIFIED_READER_ACCOUNTS', f'{chosen[0]}, {BASE[0]}, stranger@example.com, fam6@example.com')
    assert vrd.allowed_emails(db) == {chosen[0], BASE[0]}          # not the stranger, not a family that was not picked


def test_count_digest_history_since_counts_recent_letters_per_user(env):
    from database import Database
    db = Database()
    now = datetime.now(timezone.utc)
    with db._connection() as conn:
        for uid in ('a', 'b'):
            conn.execute("INSERT INTO users (id, email, google_id) VALUES (?, ?, ?)", (uid, f"{uid}@example.com", f"g-{uid}"))
        for uid, days_ago in (('a', 1), ('a', 3), ('a', 6), ('a', 9), ('b', 20), ('b', 2)):
            sent = (now - timedelta(days=days_ago)).strftime('%Y-%m-%d %H:%M:%S')
            conn.execute("INSERT INTO digest_history (user_id, sent_at, email_count, items_extracted, digest_content) "
                         "VALUES (?, ?, 1, 1, 'x')", (uid, sent))
    assert db.count_digest_history_since(7) == {'a': 3, 'b': 1}


def test_both_database_backends_offer_the_count():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    for name in ('database.py', 'database_pg.py'):                # psycopg2 may not be installed: read the source
        assert 'def count_digest_history_since(self, days' in (root / name).read_text(encoding='utf-8')


# ===========================================================================
# 2. On by default
# ===========================================================================

def test_unset_is_off_and_only_the_on_words_turn_it_on(env, monkeypatch):
    # Alix 2026-11-19: stop every test letter. Unset sends nothing.
    monkeypatch.delenv('VERIFIED_READER_SHADOW', raising=False)
    assert vrd.enabled() is False
    for off in ('0', 'false', 'no', 'off', ' OFF ', '', 'maybe'):
        monkeypatch.setenv('VERIFIED_READER_SHADOW', off)
        assert vrd.enabled() is False
    for on in ('1', 'true', 'yes', 'on', ' ON '):
        monkeypatch.setenv('VERIFIED_READER_SHADOW', on)
        assert vrd.enabled() is True


def test_a_tick_with_it_unset_does_nothing_and_mails_nobody(monkeypatch):
    monkeypatch.delenv('VERIFIED_READER_SHADOW', raising=False)

    def boom(*a, **k):
        raise AssertionError('must not run while unset')
    monkeypatch.setattr(vrd, '_tick_one', boom)
    monkeypatch.setattr(vrd, '_send_to_founder', boom)
    assert vrd.run_scheduled(_utc_at(2), Db())['status'] == 'off'


def test_the_suite_has_it_off_by_default():
    import os
    assert os.environ.get('VERIFIED_READER_SHADOW') == '0'
    assert vrd.enabled() is False


def test_it_is_an_off_by_default_switch_on_the_admin_flag_registry():
    import web_server
    rows = {r[0]: r for r in web_server._KNOWN_FLAGS}
    assert rows['VERIFIED_READER_SHADOW'][1] == 'bool'
    assert rows['VERIFIED_READER_ACCOUNTS'][1:] == ('csv', 'VERIFIED_READER_SHADOW')


def test_off_for_everyone_touches_nothing_and_imports_nothing(monkeypatch):
    import sys
    monkeypatch.delitem(sys.modules, 'verified_reader', raising=False)   # restored after the test
    monkeypatch.setenv('VERIFIED_READER_SHADOW', '0')

    def boom(*a, **k):
        raise AssertionError('must not be called when the switch is off')
    monkeypatch.setattr(od, 'bakeoff_running', boom)
    monkeypatch.setattr(vrd, 'allowed_emails', boom)
    monkeypatch.setattr(vrd, '_tick_one', boom)
    monkeypatch.setattr(vrd, '_send_to_founder', boom)
    assert vrd.run_scheduled(_utc_at(2), Db()) == {'status': 'off', 'results': {}}
    assert 'verified_reader' not in sys.modules


def test_a_tick_switched_on_runs_the_three_plus_the_chosen(env, monkeypatch):
    monkeypatch.setenv('VERIFIED_READER_SHADOW', '1')
    monkeypatch.setattr(od, 'bakeoff_running', lambda: False)
    seen = []
    monkeypatch.setattr(vrd, '_tick_one', lambda od_, db, email_, now: seen.append(email_) or 'done')
    db = Db(_busy())
    out = vrd.run_scheduled(_utc_at(2), db)
    assert out['status'] == 'done'
    assert seen == sorted(set(BASE) | {f'fam{i}@example.com' for i in range(5)})
    assert len(seen) == 8


# ===========================================================================
# 3. The founder's copy
# ===========================================================================

@pytest.fixture()
def mail(env, monkeypatch):
    """Daily-read plumbing with a fake step that prints a letter, and a
    recorder in place of the one place that mails."""
    monkeypatch.setenv('VERIFIED_READER_SHADOW', '1')
    monkeypatch.setattr(od, 'bakeoff_running', lambda: False)
    monkeypatch.setattr(od, 'bakeoff_quiet_now', lambda now=None: True)
    monkeypatch.setattr(od, 'bakeoff_letters_in_flight', lambda: 0)
    monkeypatch.setattr(od, 'shadow_recipient', lambda: FOUNDER_COPY_TO)
    import digest_qa
    monkeypatch.setattr(digest_qa, 'quiet_window_state', lambda now=None: (True, ''))
    monkeypatch.setattr(vr, '_encrypt', lambda text: 'enc:' + text[::-1])
    monkeypatch.setattr(vr, '_decrypt', lambda text: text[4:][::-1])
    state = {'sent': [], 'steps': [], 'fail_send': False}

    def fake_step(db, uid, email_, now_utc=None, execute=False, force=False, reader=None, **kw):
        state['steps'].append(email_)
        return {'ok': True, 'stage': 'daily', 'rows': 4, 'new': 1, 'blanked': [],
                'usage': {'estimated_usd': 0.4}, 'local_date': '2026-10-28',
                '_html': '<html><body><p>the letter</p></body></html>', '_text': 'the letter',
                '_subject': 'DailyNest: Picture Day'}

    def fake_email(to, subject, html, text_body=None, idempotency_key=None, **kw):
        if state['fail_send']:
            raise RuntimeError('resend is down')
        state['sent'].append({'to': to, 'subject': subject, 'html': html, 'text': text_body,
                              'key': idempotency_key})

    import email_service
    monkeypatch.setattr(email_service, 'send_email', fake_email)
    monkeypatch.setattr(vr, 'run_step', fake_step)
    monkeypatch.setattr(vr, 'save_artifacts', lambda e, r, s=None, now=None: {'ok': True})
    monkeypatch.setattr(vr, 'mark_rendered', lambda *a, **k: True)
    monkeypatch.setattr(vr, 'load_store', lambda uid, email_=None: {'cold': {'status': 'done'}, 'items': {}})
    yield state
    if od._BAKEOFF_LOCK.locked():
        od._BAKEOFF_LOCK.release()


def test_the_rendered_letter_is_copied_to_the_founder_alone_with_a_banner(mail):
    fam = 'fam0@example.com'
    db = Db({fam: 3})
    assert vrd.run_for(db, db.users[fam]['id'], fam, '2026-10-28') == 'done'
    assert len(mail['sent']) == 1
    sent = mail['sent'][0]
    assert sent['to'] == FOUNDER_COPY_TO and fam not in sent['to']
    assert sent['subject'] == '[Test: new reader, not sent] fam0 2026-10-28'
    assert 'the letter' in sent['html'] and 'Nobody else received it' in sent['html']
    assert sent['html'].index('Nobody else') < sent['html'].index('the letter')   # banner on top
    assert 'Nobody else received it' in sent['text'] and 'the letter' in sent['text']
    assert sent['key'] == f'verified-reader-copy-{db.users[fam]["id"]}-2026-10-28'


def test_a_retried_run_sends_the_copy_once_per_family_day(mail):
    fam = 'fam0@example.com'
    db = Db({fam: 3})
    uid = db.users[fam]['id']
    # The first run saved the letter and mailed the copy but died before the day was marked done.
    assert vrd._founder_copy(fam, uid, '2026-10-28', {'_html': '<html><body>x</body></html>', '_text': 'x'}) == 'sent'
    assert vrd.run_for(db, uid, fam, '2026-10-28') == 'done'
    assert len(mail['sent']) == 1                                  # the retry did not mail again
    assert vrd.run_for(db, uid, fam, '2026-10-28') == 'already_done'
    assert len(mail['sent']) == 1
    # a new day gets its own copy under its own key
    assert vrd.run_for(db, uid, fam, '2026-10-29') == 'done'
    assert [m['key'].rsplit('-', 3)[-3:] for m in mail['sent']][-1] == ['2026', '10', '29']


def test_a_failed_send_never_fails_the_run(mail):
    mail['fail_send'] = True
    fam = 'fam0@example.com'
    db = Db({fam: 3})
    assert vrd.run_for(db, db.users[fam]['id'], fam, '2026-10-28') == 'done'
    assert mail['sent'] == []
    assert app_state.get(vrd._key(db.users[fam]['id'], '2026-10-28')) == 'done'


def test_the_family_is_never_a_recipient_even_if_the_helper_is_called_directly(mail, monkeypatch):
    seen = []
    import email_service
    monkeypatch.setattr(email_service, 'send_email', lambda to, *a, **k: seen.append(to))
    for fam in ('fam0@example.com', 'fam1@example.com', BASE[1]):
        vrd._founder_copy(fam, f'u-{fam}', '2026-10-28', {'_html': '<body>x</body>', '_text': 't'})
    assert seen == [FOUNDER_COPY_TO] * 3


def test_cold_read_back_batches_are_never_emailed(env, mail, monkeypatch):
    fam = 'fam0@example.com'
    db = Db({fam: 3})
    monkeypatch.setattr(vr, 'load_store', lambda uid, email_=None: {'cold': {'status': 'running'}, 'items': {}})
    monkeypatch.setattr(vr, 'run_step', lambda *a, **k: {
        'ok': True, 'stage': 'cold', 'cold_batch': '1 of 3', '_html': '<body>should not matter</body>'})
    assert vrd.run_for(db, db.users[fam]['id'], fam, '2026-10-28') == 'cold'
    assert mail['sent'] == []


def test_a_step_with_no_letter_sends_no_copy(mail, monkeypatch):
    fam = 'fam0@example.com'
    db = Db({fam: 3})
    monkeypatch.setattr(vr, 'run_step', lambda *a, **k: {'ok': True, 'stage': 'daily', 'rows': 0})
    assert vrd.run_for(db, db.users[fam]['id'], fam, '2026-10-28') == 'done'
    assert mail['sent'] == []


# ===========================================================================
# 4. Several steps per tick
# ===========================================================================

class ColdWorld:
    """Eight families whose cold read-back needs `batches` steps each, then one
    daily step. Steps are fake; the guards are the real ones."""

    def __init__(self, monkeypatch, emails, batches=3):
        self.left = {e: batches for e in emails}
        self.cold_done = {e: False for e in emails}
        self.order = []
        self.clock = 0.0
        self.step_seconds = 60.0
        self.hooks = []
        monkeypatch.setattr(vrd, '_mono', lambda: self.clock)

        def fake_step(db, uid, email_, now_utc=None, execute=False, force=False, reader=None, **kw):
            assert od._BAKEOFF_LOCK.locked(), 'a step must run under the lock'
            self.order.append(email_)
            self.clock += self.step_seconds
            for hook in list(self.hooks):
                hook(email_)
            if not self.cold_done[email_]:
                self.left[email_] -= 1
                if self.left[email_] <= 0:
                    self.cold_done[email_] = True
                return {'ok': True, 'stage': 'cold', 'cold_batch': f'{3 - self.left[email_]} of 3'}
            return {'ok': True, 'stage': 'daily', 'rows': 3, 'local_date': '2026-10-28'}

        monkeypatch.setattr(vr, 'run_step', fake_step)
        monkeypatch.setattr(vr, 'save_artifacts', lambda *a, **k: {'ok': True})
        monkeypatch.setattr(vr, 'mark_rendered', lambda *a, **k: True)
        monkeypatch.setattr(vr, 'load_store', lambda uid, email_=None: {
            'cold': {'status': 'done' if self.cold_done.get(email_) else 'running'}, 'items': {}})


@pytest.fixture()
def eight(env, mail, monkeypatch):
    db = Db(_busy())
    chosen = vrd.chosen_emails(db)
    emails = sorted(set(BASE) | set(chosen))
    assert len(emails) == 8
    return db, emails


def test_a_tick_gives_each_family_several_steps_round_robin_until_the_read_back_is_done(eight, monkeypatch):
    db, emails = eight
    world = ColdWorld(monkeypatch, emails, batches=3)
    world.step_seconds = 1.0
    out = vrd.run_scheduled(_utc_at(2), db)
    # plan + batches are 3 steps each, then the day's read: every family finished in this one tick
    assert all(out['results'][e] == 'done' for e in emails)
    assert all(world.cold_done[e] for e in emails)
    assert len(world.order) == 8 * 4
    # round-robin: nobody takes a second step before everyone has had a first
    assert world.order[:8] == emails and world.order[8:16] == emails


def test_the_tick_budget_stops_extra_steps_and_the_next_tick_carries_on(eight, monkeypatch):
    db, emails = eight
    world = ColdWorld(monkeypatch, emails, batches=5)
    world.step_seconds = 100.0                           # 600s budget = six steps
    out = vrd.run_scheduled(_utc_at(2), db)
    assert len(world.order) == 6
    assert world.order == emails[:6]                     # one round, the budget ran out part way
    assert out['results'][emails[6]] == 'out_of_time' and out['results'][emails[7]] == 'out_of_time'
    assert vrd.TICK_BUDGET_SECONDS == 600                # the budget was not raised
    world.clock = 0.0                                    # next tick starts where this one stopped
    vrd.run_scheduled(_utc_at(2) + timedelta(minutes=15), db)
    assert world.order[6:12] == emails[6:] + emails[:4]   # the two left out go first


def test_a_real_letter_starting_mid_tick_stops_the_next_step_and_spends_nothing(eight, monkeypatch):
    db, emails = eight
    world = ColdWorld(monkeypatch, emails, batches=3)
    flight = {'n': 0}
    monkeypatch.setattr(od, 'bakeoff_letters_in_flight', lambda: flight['n'])
    world.hooks.append(lambda email_: flight.update(n=1) if len(world.order) == 3 else None)
    out = vrd.run_scheduled(_utc_at(2), db)
    assert len(world.order) == 3                          # nothing more once the letter started
    assert out['results'][emails[2]] == 'cold'
    assert out['results'][emails[3]] == 'letters_in_flight'
    assert all(out['results'][e] == 'letters_in_flight' for e in emails[3:])
    assert not od._BAKEOFF_LOCK.locked()
    # no day state was spent
    assert app_state.get(vrd._key(db.users[emails[0]]['id'], '2026-10-28')) is None


def test_the_quiet_hours_are_re_read_before_each_extra_step(eight, monkeypatch):
    db, emails = eight
    world = ColdWorld(monkeypatch, emails, batches=3)
    world.step_seconds = 30 * 60.0                         # not realistic, but moves the clock past the window
    import digest_qa
    seen = []

    def quiet(now=None):
        seen.append(now)
        return (now.hour < 8, '')                          # the quiet window ends at 08:00 UTC
    monkeypatch.setattr(digest_qa, 'quiet_window_state', quiet)
    monkeypatch.setattr(vrd, 'TICK_BUDGET_SECONDS', 10 ** 9)
    start = datetime(2026, 11, 2, 7, 0, tzinfo=timezone.utc)
    out = vrd.run_scheduled(start, db)
    # the very first steps run; once 30 min per step has pushed past 08:00 UTC the guard refuses
    assert world.order and out['results'][emails[-1]] == 'outside_window'
    assert len(seen) > len(world.order)                    # the clock was asked before every step
    assert max(s for s in seen).hour >= 8


def test_a_bake_off_starting_mid_tick_stops_extra_steps(eight, monkeypatch):
    db, emails = eight
    world = ColdWorld(monkeypatch, emails, batches=3)
    running = {'on': False}
    monkeypatch.setattr(od, 'bakeoff_running', lambda: running['on'])
    world.hooks.append(lambda email_: running.update(on=True) if len(world.order) == 8 else None)
    vrd.run_scheduled(_utc_at(2), db)
    assert len(world.order) == 8                          # the first round only


def test_the_lock_is_given_back_between_families_and_never_two_steps_at_once(eight, monkeypatch):
    db, emails = eight
    world = ColdWorld(monkeypatch, emails, batches=2)
    world.step_seconds = 1.0
    depth = {'now': 0, 'max': 0}
    real_lock = od._BAKEOFF_LOCK
    real_acquire = real_lock.acquire

    class Spy:
        def acquire(self, blocking=True):
            got = real_acquire(blocking=blocking)
            if got:
                depth['now'] += 1
                depth['max'] = max(depth['max'], depth['now'])
            return got

        def release(self):
            depth['now'] -= 1
            real_lock.release()

        def locked(self):
            return real_lock.locked()
    spy = Spy()
    monkeypatch.setattr(od, '_BAKEOFF_LOCK', spy)
    vrd.run_scheduled(_utc_at(2), db)
    assert depth['max'] == 1 and depth['now'] == 0


def test_a_lock_held_by_someone_else_skips_the_family_without_waiting(eight, monkeypatch):
    db, emails = eight
    world = ColdWorld(monkeypatch, emails, batches=2)
    holder = threading.Event()

    def hold():
        od._BAKEOFF_LOCK.acquire()
        holder.set()
    t = threading.Thread(target=hold)
    t.start()
    holder.wait(2)
    try:
        out = vrd.run_scheduled(_utc_at(2), db)
    finally:
        od._BAKEOFF_LOCK.release()
        t.join()
    assert world.order == [] and set(out['results'].values()) == {'lock_busy'}


def test_a_failed_step_ends_that_family_for_this_tick(eight, monkeypatch):
    db, emails = eight
    world = ColdWorld(monkeypatch, emails, batches=3)
    world.step_seconds = 1.0
    real = vr.run_step

    def flaky(db_, uid, email_, **kw):
        if email_ == emails[0]:
            world.order.append(email_)
            return {'ok': False, 'error': 'boom', 'stage': 'cold'}
        return real(db_, uid, email_, **kw)
    monkeypatch.setattr(vr, 'run_step', flaky)
    out = vrd.run_scheduled(_utc_at(2), db)
    assert out['results'][emails[0]] == 'failed'
    assert world.order.count(emails[0]) == 1
    assert out['results'][emails[1]] == 'done'


def test_a_family_that_is_already_in_daily_mode_takes_one_step_and_is_not_asked_again(eight, monkeypatch):
    db, emails = eight
    world = ColdWorld(monkeypatch, emails, batches=1)
    for e in emails:
        world.cold_done[e] = True
    out = vrd.run_scheduled(_utc_at(2), db)
    assert len(world.order) == 8 and all(v == 'done' for v in out['results'].values())
    out2 = vrd.run_scheduled(_utc_at(2) + timedelta(minutes=15), db)
    assert all(v == 'already_done' for v in out2['results'].values())
    assert len(world.order) == 8
