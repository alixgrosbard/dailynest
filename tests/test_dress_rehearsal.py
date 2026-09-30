"""The overnight rehearsal writes tomorrow's letters early, grades them,
and never touches a customer."""

import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dress_rehearsal  # noqa: E402


@pytest.fixture(autouse=True)
def _markers(tmp_path, monkeypatch):
    """Claims + run-now tokens live in app_state (inside DATABASE_PATH) in
    production; the old dot-files are read once to carry values across.
    Point both at a fresh temp folder so one test never decides another
    one's outcome, or the next run of this file."""
    monkeypatch.setattr(dress_rehearsal, '_marker_dir', lambda: str(tmp_path))
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'app_state.db'))


class FakeDB:
    def __init__(self, users=None, kids=None):
        self._users = users or {}
        self._kids = kids or {}

    def get_user_by_email(self, email):
        return self._users.get(email)

    def get_user_children(self, user_id):
        return self._kids.get(user_id, [])


def _row(title, pill=None):
    pill_html = ''
    if pill:
        pill_html = (
            '<table><tr><td></td><td><span style="display:inline-block;'
            'background:#DCE7FB;border-radius:100px;padding:3px 11px;">'
            f'{pill}</span></td></tr></table>'
        )
    return (
        pill_html +
        '<div style="font-family:\'Fraunces\',Georgia,serif;font-size:18px;'
        f'line-height:1.3;color:#1a1a1f;">{title}</div>'
    )


def _letter(rows, preheader='Good morning'):
    return (f'<html><body><div style="display:none;overflow:hidden;">'
            f'{preheader}</div>{rows}</body></html>')


# --- the flag -----------------------------------------------------------

def test_flag_defaults_off(monkeypatch):
    monkeypatch.delenv('DRESS_REHEARSAL_ENABLED', raising=False)
    assert dress_rehearsal.dress_rehearsal_enabled() is False


def test_flag_on(monkeypatch):
    monkeypatch.setenv('DRESS_REHEARSAL_ENABLED', '1')
    assert dress_rehearsal.dress_rehearsal_enabled() is True


# --- roster: founder first, env may only narrow -------------------------

def test_roster_puts_founder_first_and_caps(monkeypatch):
    monkeypatch.delenv('DRESS_REHEARSAL_ACCOUNTS', raising=False)
    monkeypatch.setenv('DRESS_REHEARSAL_MAX', '3')
    pool = ['zoe@example.com', 'alixgrosbard@gmail.com', 'amy@example.com',
            'bob@example.com']
    monkeypatch.setattr(dress_rehearsal, 'rehearsal_roster',
                        dress_rehearsal.rehearsal_roster)
    import oneshot_qa
    monkeypatch.setattr(oneshot_qa, 'live_roster_emails', lambda db: pool)
    got = dress_rehearsal.rehearsal_roster(None)
    assert got[0] == 'alixgrosbard@gmail.com'
    assert len(got) == 3


def test_env_can_only_narrow(monkeypatch):
    import oneshot_qa
    monkeypatch.setattr(oneshot_qa, 'live_roster_emails',
                        lambda db: ['a@x.com', 'b@x.com'])
    monkeypatch.setenv('DRESS_REHEARSAL_ACCOUNTS', 'b@x.com,stranger@x.com')
    got = dress_rehearsal.rehearsal_roster(None)
    assert got == ['b@x.com']


# --- rehearsing one family ---------------------------------------------

def test_rehearse_one_never_persists_and_grades(monkeypatch):
    db = FakeDB(users={'a@x.com': {'id': 'u1'}},
                kids={'u1': [{'name': 'Charlie Katz'},
                             {'name': 'Millie Katz'}]})
    calls = {}

    import oneshot_digest

    def fake_run(db_, user_id, days=2, persist=True, caller_prefix=''):
        calls['persist'] = persist
        calls['days'] = days
        return {'events': []}

    def fake_render(db_, user_id, parsed):
        # A row naming Charlie but pilled Millie: the wrong-kid class.
        return (_letter(_row('Register Charlie for the clinic', 'Millie')),
                'text', 'Tomorrow: Register Charlie for the clinic')

    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest', fake_run)
    monkeypatch.setattr(oneshot_digest, 'render_oneshot_html', fake_render)
    monkeypatch.setattr(oneshot_digest, 'save_shadow_artifact',
                        lambda *a, **k: '/tmp/x.html')

    card = dress_rehearsal.rehearse_one(db, 'a@x.com')
    assert calls['persist'] is False, 'a rehearsal must never persist'
    assert card['ok'] and card['fails'] >= 1
    assert any(f['check'] == 'wrong_kid_pill' for f in card['findings'])


def test_rehearse_one_reports_a_failed_letter(monkeypatch):
    db = FakeDB(users={'a@x.com': {'id': 'u1'}})
    import oneshot_digest
    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest',
                        lambda *a, **k: {'error': 'model timeout'})
    card = dress_rehearsal.rehearse_one(db, 'a@x.com')
    assert card['ok'] is False and 'timeout' in card['error']


def test_unknown_account_is_not_a_crash():
    card = dress_rehearsal.rehearse_one(FakeDB(), 'nobody@x.com')
    assert card['ok'] is False and card['error'] == 'no account'


# --- the report card reads like a person wrote it ----------------------

def test_report_names_the_problem_in_plain_words():
    cards = [
        {'email': 'meg.murphy07@gmail.com', 'ok': True, 'rows': 20,
         'fails': 1, 'warns': 0, 'error': '', 'subject': '',
         'findings': [{'check': 'subject_matches_body', 'severity': 'fail',
                       'detail': "subject names 'Eddie's evaluation today'"}]},
        {'email': 'becky@gmail.com', 'ok': True, 'rows': 28, 'fails': 0,
         'warns': 0, 'error': '', 'subject': '', 'findings': []},
    ]
    subject, text = dress_rehearsal.build_report(cards, 'Wednesday')
    assert 'need a look' in subject
    assert "the subject promised something the letter doesn't show" in text
    assert 'NEEDS A LOOK' in text and 'LOOKED FINE' in text
    assert 'Nobody was sent anything.' in text
    # No check names or file paths in what she reads.
    assert 'subject_matches_body' not in text


def test_all_clean_says_so():
    cards = [{'email': 'a@x.com', 'ok': True, 'rows': 12, 'fails': 0,
              'warns': 0, 'error': '', 'subject': '', 'findings': []}]
    subject, text = dress_rehearsal.build_report(cards)
    assert 'all 1 clean' in subject
    assert 'NEEDS A LOOK' not in text


def test_broken_letter_leads_the_report():
    cards = [{'email': 'a@x.com', 'ok': False, 'rows': 0, 'fails': 0,
              'warns': 0, 'error': 'model timeout', 'subject': '',
              'findings': []}]
    subject, text = dress_rehearsal.build_report(cards)
    assert 'would not write' in subject
    assert (text.index('COULD NOT WRITE A LETTER')
            < text.index('practice run, not the real send'))


# --- an hour before each family's own send time -------------------------

def test_minutes_until_send_reads_their_own_clock():
    from datetime import datetime, timezone
    # 10:00 UTC = 6am New York. A 7am ET sender is 60 minutes out.
    now = datetime(2026, 8, 26, 10, 0, tzinfo=timezone.utc)
    user = {'digest_time': '07:00', 'timezone': 'America/New_York'}
    assert dress_rehearsal.minutes_until_send(user, now=now) == 60


def test_unknown_send_time_is_never_due():
    from datetime import datetime, timezone
    now = datetime(2026, 8, 26, 10, 0, tzinfo=timezone.utc)
    assert dress_rehearsal.minutes_until_send(
        {'digest_time': '', 'timezone': 'America/New_York'}, now=now) is None
    assert dress_rehearsal.minutes_until_send(
        {'digest_time': 'lunchtime',
         'timezone': 'America/New_York'}, now=now) is None


def test_due_now_picks_the_family_an_hour_out():
    from datetime import datetime, timezone
    now = datetime(2026, 8, 26, 10, 0, tzinfo=timezone.utc)
    db = FakeDB(users={
        'morning@x.com': {'id': 'u1', 'digest_time': '07:00',
                          'timezone': 'America/New_York'},
        'evening@x.com': {'id': 'u2', 'digest_time': '19:00',
                          'timezone': 'America/New_York'},
        'nodate@x.com': {'id': 'u3', 'digest_time': '',
                         'timezone': 'America/New_York'},
    })
    due = dress_rehearsal.due_now(
        db, emails=['morning@x.com', 'evening@x.com', 'nodate@x.com'],
        now=now)
    assert due == ['morning@x.com']


# --- against a REAL account row, not a dict we made up ------------------
#
# 2026-08-26: the morning wave was never rehearsed. Every test above
# hands `due_now` a dict typed out by hand, so nothing here could tell
# whether the real path finds a real family. These build accounts through
# the same Database calls signup uses, and read them back the same way
# the scheduler tick does.

def _live_db(tmp_path, monkeypatch, emails, digest_time='07:00',
             tz='America/New_York', frequency='daily', days='everyday'):
    """A real SQLite Database with real accounts on the 2.0 roster."""
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dn.db'))
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    monkeypatch.setenv('ONESHOT_FLEET_ENABLED', '1')
    monkeypatch.delenv('DRESS_REHEARSAL_ACCOUNTS', raising=False)
    from database import Database
    db = Database()
    for email in emails:
        uid = db.create_user(email=email, google_id=uuid.uuid4().hex,
                             display_name=email)
        db.update_user(uid, digest_time=digest_time, timezone=tz,
                       digest_frequency=frequency, digest_days=days,
                       is_active=1)
        db.sync_household_schedule_from_primary(uid)
    return db


def test_a_real_account_row_is_found_due(tmp_path, monkeypatch):
    """No hand-typed user dict: whatever get_user_by_email really returns
    must still be readable as a send time an hour out."""
    from datetime import datetime, timezone
    db = _live_db(tmp_path, monkeypatch, ['parent@example.com'])
    now = datetime(2026, 8, 26, 10, 0, tzinfo=timezone.utc)  # 6am ET
    user = db.get_user_by_email('parent@example.com')
    assert dress_rehearsal.minutes_until_send(user, now=now, db=db) == 60
    assert dress_rehearsal.due_now(db, now=now) == ['parent@example.com']


def test_the_whole_roster_is_scanned_before_the_batch_is_capped(
        tmp_path, monkeypatch):
    """The bug: the cap was applied to the roster BEFORE the clock check,
    so only the alphabetically-first few families were ever candidates
    and everybody after them was never rehearsed at any hour."""
    from datetime import datetime, timezone
    emails = [f'{c}parent@example.com' for c in 'abcdefghijkl']
    db = _live_db(tmp_path, monkeypatch, emails)
    monkeypatch.setenv('DRESS_REHEARSAL_MAX', '3')
    now = datetime(2026, 8, 26, 10, 0, tzinfo=timezone.utc)

    assert len(dress_rehearsal.rehearsal_pool(db)) >= len(emails)

    seen = []
    for _ in range(len(emails)):
        batch = dress_rehearsal.due_now(db, now=now)
        assert len(batch) <= 3, 'a batch is still capped'
        if not batch:
            break
        seen.extend(batch)

    # Everyone due gets there, including the far end of the alphabet.
    assert set(emails) <= set(seen)
    assert 'lparent@example.com' in seen


def test_the_same_send_is_never_rehearsed_twice(tmp_path, monkeypatch):
    """A 40-minute band and a 15-minute tick puts the same family in the
    band three ticks running. Each rehearsal is a real model call and its
    own report card, so the second and third are pure waste."""
    from datetime import datetime, timezone
    db = _live_db(tmp_path, monkeypatch, ['parent@example.com'])
    ticks = [datetime(2026, 8, 26, h, m, tzinfo=timezone.utc)
             for h, m in ((9, 45), (10, 0), (10, 15))]
    got = [dress_rehearsal.due_now(db, now=t) for t in ticks]
    assert got[0] == ['parent@example.com']
    assert got[1] == [] and got[2] == []


def test_it_reads_the_clock_the_send_reads(tmp_path, monkeypatch):
    """The digest cron is built off the household row. When the two rows
    disagree, an hour before the household's time is the only hour that
    means anything."""
    from datetime import datetime, timezone
    db = _live_db(tmp_path, monkeypatch, ['parent@example.com'])
    user = db.get_user_by_email('parent@example.com')
    # The household sends at 7am. The user row still says 7pm.
    db.update_user(user['id'], digest_time='19:00')
    user = db.get_user_by_email('parent@example.com')
    assert user['digest_time'] == '19:00'
    assert db.fetch_household(user['household_id'])['digest_time'] == '07:00'

    now = datetime(2026, 8, 26, 10, 0, tzinfo=timezone.utc)
    assert dress_rehearsal.minutes_until_send(user, now=now, db=db) == 60
    assert dress_rehearsal.due_now(db, now=now) == ['parent@example.com']


def test_a_running_batch_is_not_started_again(tmp_path, monkeypatch):
    """Ticks are 15 minutes apart, a batch runs longer than that, and
    each tick gets its own thread — so a batch already in flight has to
    turn the next tick away."""
    from datetime import datetime, timezone
    db = _live_db(tmp_path, monkeypatch, ['parent@example.com'])
    now = datetime(2026, 8, 26, 10, 0, tzinfo=timezone.utc)
    dress_rehearsal._in_flight.set()
    try:
        assert dress_rehearsal.due_now(db, now=now) == []
    finally:
        dress_rehearsal._in_flight.clear()
    # Nothing was claimed while we were busy, so it still runs after.
    assert dress_rehearsal.due_now(db, now=now) == ['parent@example.com']


def test_no_letter_that_morning_means_nothing_to_rehearse(
        tmp_path, monkeypatch):
    """A weekdays-only household gets no Saturday letter, so there is no
    Saturday letter to practise."""
    from datetime import datetime, timezone
    db = _live_db(tmp_path, monkeypatch, ['parent@example.com'],
                  days='weekdays')
    saturday = datetime(2026, 8, 29, 10, 0, tzinfo=timezone.utc)
    friday = datetime(2026, 8, 28, 10, 0, tzinfo=timezone.utc)
    assert dress_rehearsal.due_now(db, now=saturday) == []
    assert dress_rehearsal.due_now(db, now=friday) == ['parent@example.com']


# --- the fix happens, and the card says so ------------------------------

def test_rehearsal_repairs_the_store_and_reports_it(monkeypatch):
    db = FakeDB(users={'a@x.com': {'id': 'u1'}},
                kids={'u1': [{'name': 'Charlie K'}, {'name': 'Millie K'}]})
    hidden = []
    db.mark_action_hidden = lambda uid, iid, reason: (
        hidden.append((uid, iid, reason)) or True)

    import oneshot_digest
    dup = (_row('Submit the skating permission form for Keza', 'Keza')
           + '<a href="/done/11111111-1111-1111-1111-111111111111">x</a>'
           + _row('Submit the skating permission form', 'Keza')
           + '<a href="/done/22222222-2222-2222-2222-222222222222">x</a>')
    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest',
                        lambda *a, **k: {'events': []})
    monkeypatch.setattr(oneshot_digest, 'render_oneshot_html',
                        lambda *a, **k: (_letter(dup), 't', 'Subject'))
    monkeypatch.setattr(oneshot_digest, 'save_shadow_artifact',
                        lambda *a, **k: '/tmp/x.html')

    card = dress_rehearsal.rehearse_one(db, 'a@x.com', repair=True)
    assert card['fix_planned'] == 1, 'one copy folded, one survivor kept'
    assert card['fix_done'] == 1 and len(hidden) == 1
    subject, text = dress_rehearsal.build_report([card])
    assert 'FIXED: moved the extra copy to Left out' in text
    assert 'one tap away in "Left out"' in text


def test_repairs_off_says_would_fix_and_touches_nothing(monkeypatch):
    db = FakeDB(users={'a@x.com': {'id': 'u1'}})
    touched = []
    db.mark_action_hidden = lambda *a: touched.append(a) or True

    import oneshot_digest
    dup = (_row('Submit the skating permission form')
           + '<a href="/done/11111111-1111-1111-1111-111111111111">x</a>'
           + _row('Submit the skating permission form')
           + '<a href="/done/22222222-2222-2222-2222-222222222222">x</a>')
    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest',
                        lambda *a, **k: {'events': []})
    monkeypatch.setattr(oneshot_digest, 'render_oneshot_html',
                        lambda *a, **k: (_letter(dup), 't', 'Subject'))
    monkeypatch.setattr(oneshot_digest, 'save_shadow_artifact',
                        lambda *a, **k: '/tmp/x.html')

    card = dress_rehearsal.rehearse_one(db, 'a@x.com', repair=False)
    assert card['fix_planned'] == 1 and card['fix_done'] == 0
    assert touched == [], 'nothing may move while fixing is off'
    _s, text = dress_rehearsal.build_report([card])
    assert 'WOULD FIX' in text and 'fixing is still switched off' in text


# --- run-now trigger ----------------------------------------------------

def test_run_now_fires_once_per_new_token(monkeypatch, tmp_path):
    marker = tmp_path / 'marker'
    monkeypatch.setattr(dress_rehearsal, '_token_marker_path',
                        lambda: str(marker))
    monkeypatch.setenv('DRESS_REHEARSAL_RUN_NOW', 'tonight-1')
    assert dress_rehearsal.run_now_requested() is True
    # A restart must not spend a second run on the same token.
    assert dress_rehearsal.run_now_requested() is False
    monkeypatch.setenv('DRESS_REHEARSAL_RUN_NOW', 'tonight-2')
    assert dress_rehearsal.run_now_requested() is True


def test_no_token_means_no_run_now(monkeypatch, tmp_path):
    monkeypatch.setattr(dress_rehearsal, '_token_marker_path',
                        lambda: str(tmp_path / 'm'))
    monkeypatch.delenv('DRESS_REHEARSAL_RUN_NOW', raising=False)
    assert dress_rehearsal.run_now_requested() is False


# --- a dead second reader must be loud, not a log line ------------------

def test_check_outage_leads_the_report(monkeypatch):
    """2026-08-26: the Anthropic org was disabled, so run_check failed
    open and every letter shipped unread. A failed check and a clean
    check are both an empty flag list, so the outage has to be reported
    explicitly or it is invisible."""
    db = FakeDB(users={'a@x.com': {'id': 'u1'}})
    import oneshot_digest

    def fake_run(*a, **k):
        oneshot_digest.record_check_outage(
            'Error code: 400 - This organization has been disabled.')
        return {'events': []}

    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest', fake_run)
    monkeypatch.setattr(oneshot_digest, 'render_oneshot_html',
                        lambda *a, **k: (_letter(_row('A real thing')),
                                         't', 'Subject'))
    monkeypatch.setattr(oneshot_digest, 'save_shadow_artifact',
                        lambda *a, **k: '/tmp/x.html')

    card = dress_rehearsal.rehearse_one(db, 'a@x.com', repair=False)
    assert 'disabled' in card['check_outage']
    subject, text = dress_rehearsal.build_report([card])
    assert 'nobody double-checked' in subject.lower()
    assert 'NOBODY DOUBLE-CHECKED THESE LETTERS' in text
    assert 'need no AI at all' in text


def test_a_stale_outage_is_not_pinned_on_a_healthy_letter(monkeypatch):
    """The marker is cleared before each letter, so yesterday's outage
    never gets blamed on today's."""
    import oneshot_digest
    oneshot_digest.record_check_outage('an old failure')
    db = FakeDB(users={'a@x.com': {'id': 'u1'}})
    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest',
                        lambda *a, **k: {'events': []})
    monkeypatch.setattr(oneshot_digest, 'render_oneshot_html',
                        lambda *a, **k: (_letter(_row('A real thing')),
                                         't', 'Subject'))
    monkeypatch.setattr(oneshot_digest, 'save_shadow_artifact',
                        lambda *a, **k: '/tmp/x.html')
    card = dress_rehearsal.rehearse_one(db, 'a@x.com', repair=False)
    assert not card.get('check_outage')


# --- the fixer is never allowed to be silent ---------------------------
#
# 2026-08-26. The fixer shipped, LETTER_REPAIR_ENABLED was on, and no
# report card ever printed a FIXED, WOULD FIX or COULD NOT FIX line —
# not one, across four runs in a night. The reason: a rehearsal writes
# its practice letter with persist=False, that render strips every
# Done/Dismiss/Edit id so a practice letter can never touch a real
# account, and a repair with no id to point at was skipped in silence.
# Proved against the letters Resend actually sent: 19 of 19 rows carry
# an id as sent, 0 of 19 as rehearsed.
#
# The class matters more than the case. This is the third silent
# fail-open in one night (the crashed checker, the model outage, this),
# so these tests pin the shape: doing nothing must never read the same
# as having nothing to do.

def _idless_letter():
    """What the rehearsal actually grades: real rows, no row links."""
    return _letter(
        _row('Submit the skating permission form for Keza', 'Keza')
        + '<a href="#">Hide</a>'
        + _row('Skating permission form for Keza', 'Keza')
        + '<a href="#">Hide</a>')


def test_a_practice_letter_with_no_row_links_says_so_out_loud(monkeypatch):
    db = FakeDB(users={'a@x.com': {'id': 'u1'}})
    import oneshot_digest
    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest',
                        lambda *a, **k: {'events': []})
    monkeypatch.setattr(oneshot_digest, 'render_oneshot_html',
                        lambda *a, **k: (_idless_letter(), 't', 'Subject'))
    monkeypatch.setattr(oneshot_digest, 'save_shadow_artifact',
                        lambda *a, **k: '/tmp/x.html')

    card = dress_rehearsal.rehearse_one(db, 'a@x.com', repair=True)
    assert card['fix_planned'] == 0
    assert card['fix_skipped'], 'a refusal must be recorded, not dropped'
    _s, text = dress_rehearsal.build_report([card])
    assert 'COULD NOT FIX' in text
    assert 'which saved row' in text
    assert 'Nothing was fixed this run' in text


def test_a_fixer_that_crashes_is_visible_even_on_a_clean_letter():
    card = {'email': 'meg@x.com', 'ok': True, 'rows': 12, 'fails': 0,
            'warns': 0, 'findings': [], 'error': '', 'fixed': [],
            'fix_planned': 0, 'fix_done': 0, 'repaired': False,
            'fix_skipped': [], 'fix_error': 'ImportError: letter_repair'}
    _s, text = dress_rehearsal.build_report([card])
    assert 'THE FIXER' in text
    assert 'COULD NOT FIX ANYTHING: ImportError' in text
    assert 'That is a bug, not a quiet night.' in text


def test_a_refusal_on_an_otherwise_clean_letter_still_prints():
    card = {'email': 'meg@x.com', 'ok': True, 'rows': 12, 'fails': 0,
            'warns': 0, 'findings': [], 'error': '', 'fixed': [],
            'fix_planned': 0, 'fix_done': 0, 'repaired': False,
            'fix_skipped': [{'check': 'duplicate_rows', 'title': 'Skating',
                             'why': 'we could not work out which saved row '
                                    'this is'}]}
    _s, text = dress_rehearsal.build_report([card])
    assert 'THE FIXER' in text and 'Skating' in text


def test_a_bad_letter_the_fixer_cannot_touch_says_so():
    """Allison, 2026-08-26: two real fails, both report-only. With no
    fixer line the card read as if the fixer had never been asked."""
    card = {'email': 'allison.hamilton33@gmail.com', 'ok': True, 'rows': 10,
            'fails': 1, 'warns': 0, 'error': '', 'fixed': [],
            'fix_planned': 0, 'fix_done': 0, 'repaired': False,
            'fix_skipped': [],
            'findings': [{'check': 'broken_title', 'severity': 'fail',
                          'detail': "style text in a title: 'border-radius:'"}]}
    _s, text = dress_rehearsal.build_report([card])
    assert 'NOTHING THE FIXER CAN MOVE' in text


def test_the_fixer_finds_the_row_by_its_words_when_the_letter_cannot(
        monkeypatch):
    """The practice letter has no ids, but the store does. Matching the
    row's own words is what lets a repair happen at all."""
    db = FakeDB(users={'a@x.com': {'id': 'u1'}})
    hidden = []
    db.get_week_ahead_events = lambda uid: [
        {'id': '22222222-2222-2222-2222-222222222222',
         'title': 'Skating permission form for Keza'}]
    db.get_open_action_items = lambda uid: [
        {'id': '11111111-1111-1111-1111-111111111111',
         'task': 'Submit the skating permission form for Keza'}]
    db.mark_event_hidden = lambda uid, iid, reason: (
        hidden.append((iid, reason)) or True)

    import oneshot_digest
    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest',
                        lambda *a, **k: {'events': []})
    monkeypatch.setattr(oneshot_digest, 'render_oneshot_html',
                        lambda *a, **k: (_idless_letter(), 't', 'Subject'))
    monkeypatch.setattr(oneshot_digest, 'save_shadow_artifact',
                        lambda *a, **k: '/tmp/x.html')

    card = dress_rehearsal.rehearse_one(db, 'a@x.com', repair=True)
    assert card['fix_planned'] == 1 and card['fix_done'] == 1
    assert len(hidden) == 1, 'one copy moves, the survivor stays'
    _s, text = dress_rehearsal.build_report([card])
    assert 'FIXED: moved the extra copy to Left out' in text


def test_send_stays_quiet_when_every_letter_is_clean(monkeypatch):
    sent = []
    monkeypatch.setattr(dress_rehearsal, 'run_dress_rehearsal', lambda *a, **k: {
        'subject': "Tomorrow's letters: all 1 clean",
        'text': 'LOOKED FINE\n  a: 12 things',
        'cards': [{'email': 'a@x.com', 'ok': True, 'fails': 0}],
    })

    def fake_send(*_a, **_k):
        sent.append(True)
        raise AssertionError('clean rehearsal must not email')

    monkeypatch.setattr('email_service.send_email', fake_send, raising=False)
    out = dress_rehearsal.send_dress_rehearsal(FakeDB(), sender=fake_send)
    assert out.get('quiet') is True
    assert 'sent_to' not in out
    assert sent == []


def test_send_emails_when_fixer_crashed_on_a_clean_letter(monkeypatch):
    sent = []
    monkeypatch.setattr(dress_rehearsal, 'run_dress_rehearsal', lambda *a, **k: {
        'subject': "Tomorrow's letters: all 1 clean",
        'text': 'LOOKED FINE\n  a: 12 things\nThat is a bug, not a quiet night.',
        'cards': [{'email': 'a@x.com', 'ok': True, 'fails': 0,
                   'fix_error': 'ImportError: letter_repair'}],
    })

    def fake_send(to, subject, html_body, text_body=None, **kwargs):
        sent.append({'to': to, 'subject': subject, 'text': text_body})
        return True

    monkeypatch.setattr('email_service.send_email', fake_send)
    monkeypatch.setattr(
        'founder_ops.send_founder_alert',
        lambda subject, body, **kwargs: (
            kwargs['sender'](to=kwargs['recipient'], subject=subject,
                             html_body=kwargs.get('html_body'),
                             text_body=body)
            if kwargs.get('sender') else None,
            {'status': 'submitted', 'durable': True}
        )[1])
    out = dress_rehearsal.send_dress_rehearsal(FakeDB(), sender=fake_send)
    assert len(sent) == 1
    assert sent[0]['text'].startswith('Why this emailed you:')
    assert 'crashed' in sent[0]['text']
    assert out.get('sent_to') == 'alixgrosbard@gmail.com'


def test_send_emails_when_a_letter_needs_a_look(monkeypatch):
    sent = []
    monkeypatch.setattr(dress_rehearsal, 'run_dress_rehearsal', lambda *a, **k: {
        'subject': "Tomorrow's letters: 1 need a look, 0 clean",
        'text': 'NEEDS A LOOK\n  Meg: a real problem',
        'cards': [{'email': 'meg@x.com', 'ok': True, 'fails': 1}],
    })

    def fake_send(to, subject, html_body, text_body=None, **kwargs):
        sent.append({'to': to, 'subject': subject, 'text': text_body})
        return True

    monkeypatch.setattr('email_service.send_email', fake_send)
    monkeypatch.setattr(
        'founder_ops.send_founder_alert',
        lambda subject, body, **kwargs: (
            kwargs['sender'](to=kwargs['recipient'], subject=subject,
                             html_body=kwargs.get('html_body'),
                             text_body=body)
            if kwargs.get('sender') else None,
            {'status': 'submitted', 'durable': True}
        )[1])
    out = dress_rehearsal.send_dress_rehearsal(FakeDB(), sender=fake_send)
    assert len(sent) == 1
    assert 'need a look' in sent[0]['subject']
    assert sent[0]['text'].startswith('Why this emailed you:')
    assert out.get('sent_to') == 'alixgrosbard@gmail.com'
