"""The overnight rehearsal writes tomorrow's letters early, grades them,
and never touches a customer."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dress_rehearsal  # noqa: E402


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
           + _row('Skating permission form deadline, Keza', 'Keza')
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
           + _row('Skating permission form deadline')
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
