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
    assert text.index('COULD NOT WRITE A LETTER') < text.index('rehearsal, not the real send')
