"""Founder ops mail: quiet noise, keep real alarms, say why."""

from datetime import datetime

import founder_notify
import morning_report


def test_named_noise_is_quiet():
    for kind in (
        'blog_ideas', 'blog_published', 'blog_live',
        'blog_weekly_pick', 'waitlist_signup',
        'oneshot_new_user', 'cutover_progress', 'dress_rehearsal_clean',
        'headline_review',
    ):
        assert founder_notify.should_email(kind) is False, kind


def test_signup_and_sms_recap_still_email():
    assert founder_notify.should_email('new_signup') is True
    assert founder_notify.should_email('sms_tonight') is True


def test_unknown_kinds_still_email():
    assert founder_notify.should_email('watchdog_missed') is True
    assert founder_notify.should_email('payment_failed') is True
    assert founder_notify.should_email('brand_new_alarm') is True
    assert founder_notify.should_email('') is True


def test_with_why_once():
    body = founder_notify.with_why('Families missed a letter.',
                                   'A family got nothing this morning.')
    assert body.startswith('Why this emailed you: A family got nothing')
    again = founder_notify.with_why(body, 'A family got nothing this morning.')
    assert again.count('Why this emailed you:') == 1


def test_cutover_only_emails_halt_or_crash():
    assert founder_notify.cutover_wave_needs_email(
        {'skipped': 'crashed'}) is True
    assert founder_notify.cutover_wave_needs_email(
        {'skipped': 'halted', 'halted': True}) is True
    assert founder_notify.cutover_wave_needs_email(
        {'halted': True, 'promoted': 2}) is True
    assert founder_notify.cutover_wave_needs_email(
        {'skipped': 'caught_up', 'remaining': 0}) is False
    assert founder_notify.cutover_wave_needs_email(
        {'promoted': 3, 'remaining': 20, 'halted': False}) is False
    assert founder_notify.cutover_wave_needs_email(
        {'promoted': 0, 'remaining': 29, 'halted': False}) is False


def test_cutover_emails_when_halt_did_not_save():
    assert founder_notify.cutover_wave_needs_email({
        'halted': False, 'halt_persist_failed': True, 'promoted': 0,
    }) is True
    why = founder_notify.cutover_why({
        'halted': False, 'halt_persist_failed': True,
    })
    assert 'did not save' in why


def test_cutover_emails_sticky_misses_that_need_a_call():
    sticky = [{'email': 'julie@x.com', 'name': 'Julie',
               'missed': ['Camp form']}]
    assert founder_notify.cutover_wave_needs_email({
        'halted': False, 'promoted': 2, 'sticky_misses': sticky,
    }) is True
    assert founder_notify.cutover_wave_needs_email({
        'halted': False, 'promoted': 2, 'sticky_misses': [],
    }) is False
    why = founder_notify.cutover_why({
        'halted': False, 'sticky_misses': sticky,
    })
    assert 'need a call' in why


def test_dress_rehearsal_only_emails_when_dirty():
    assert founder_notify.dress_rehearsal_needs_email(
        {'subject': "Tomorrow's letters: 1 need a look, 1 clean"}) is True
    assert founder_notify.dress_rehearsal_needs_email(
        {'subject': "Tomorrow's letters: 1 would not write"}) is True
    assert founder_notify.dress_rehearsal_needs_email(
        {'subject': "Tomorrow's letters: nobody double-checked them "
                    "(the helper is down)"}) is True
    assert founder_notify.dress_rehearsal_needs_email(
        {'subject': "Tomorrow's letters: all 4 clean"}) is False
    assert founder_notify.dress_rehearsal_needs_email(
        {'subject': "Tomorrow's letters: nothing to rehearse"}) is False


def test_dress_rehearsal_emails_when_fixer_crashed_on_a_clean_letter():
    result = {
        'subject': "Tomorrow's letters: all 1 clean",
        'text': 'That is a bug, not a quiet night.',
        'cards': [{'email': 'a@x.com', 'ok': True, 'fails': 0,
                   'fix_error': 'ImportError: letter_repair'}],
    }
    assert founder_notify.dress_rehearsal_needs_email(result) is True
    assert 'crashed' in founder_notify.dress_rehearsal_why(result)


def test_notify_wave_does_not_email_a_quiet_day(monkeypatch):
    sent = []
    monkeypatch.setattr(
        'notifications.send_alert_email',
        lambda s, b: sent.append((s, b)),
        raising=False,
    )
    import oneshot_cutover
    oneshot_cutover._notify_wave({
        'n': 3, 'promoted': 0, 'passed': 0, 'held': 3, 'failed': 0,
        'remaining': 29, 'days_left': 5, 'halted': False, 'results': [],
    }, today=oneshot_cutover.date(2026, 8, 19))
    assert sent == []


def test_notify_wave_emails_sticky_misses(monkeypatch):
    import notifications
    sent = []
    monkeypatch.setattr(
        notifications, 'send_alert_email',
        lambda s, b, recipient=None: sent.append((s, b)))
    import oneshot_cutover
    oneshot_cutover._notify_wave({
        'n': 1, 'promoted': 0, 'halted': False, 'remaining': 4,
        'days_left': 5, 'results': [],
        'sticky_misses': [{'email': 'julie@x.com', 'name': 'Julie',
                           'missed': ['Camp form']}],
    }, today=oneshot_cutover.date(2026, 8, 19))
    assert len(sent) == 1
    assert sent[0][1].startswith('Why this emailed you:')
    assert 'need a call' in sent[0][1]


def test_notify_wave_emails_when_halt_did_not_save(monkeypatch):
    import notifications
    sent = []
    monkeypatch.setattr(
        notifications, 'send_alert_email',
        lambda s, b, recipient=None: sent.append((s, b)))
    import oneshot_cutover
    oneshot_cutover._notify_wave({
        'n': 4, 'promoted': 0, 'halted': False,
        'halt_persist_failed': True, 'remaining': 20,
        'days_left': 5, 'results': [],
    }, today=oneshot_cutover.date(2026, 8, 19))
    assert len(sent) == 1
    assert 'did not save' in sent[0][1]


def test_notify_wave_emails_a_crash(monkeypatch):
    import notifications
    sent = []

    def fake_send(subject, body, recipient=None):
        sent.append((subject, body))

    monkeypatch.setattr(notifications, 'send_alert_email', fake_send)
    import oneshot_cutover
    oneshot_cutover._notify_wave({
        'skipped': 'crashed',
        'error': 'RuntimeError: grader exploded',
        'remaining': 29, 'halted': False, 'results': [],
    }, today=oneshot_cutover.date(2026, 8, 19))
    assert len(sent) == 1
    assert 'crashed' in sent[0][0].lower()
    assert sent[0][1].startswith('Why this emailed you:')


def test_new_families_fold_into_morning_qa():
    class DB:
        def get_active_users(self):
            return [
                {'id': 'u-new', 'email': 'jkorver79@gmail.com',
                 'display_name': 'J Korver',
                 'created_at': '2026-08-27 15:33:00'},
                {'id': 'u-old', 'email': 'old@example.com',
                 'display_name': 'Old',
                 'created_at': '2026-08-01 10:00:00'},
                {'id': 'u-me', 'email': 'alixgrosbard@gmail.com',
                 'display_name': 'Alix',
                 'created_at': '2026-08-27 16:00:00'},
            ]

        def get_user_children(self, user_id):
            if user_id == 'u-new':
                return [{'name': 'Pace'}]
            return []

        def get_recent_qa_findings(self, hours=30):
            return []

        def quality_events_summary(self, s, e):
            return {'held': 0, 'auto_fixed': 0, 'hidden': 0, 'flagged': 0,
                    'flagged_by_type': {}, 'auto_fixed_by_type': {}}

        def _connection(self):
            raise RuntimeError('no db')

    lines = morning_report.new_families_lines(
        DB(), now=datetime(2026, 8, 28, 12, 0, 0))
    text = '\n'.join(lines)
    assert 'NEW FAMILIES' in text
    assert 'J Korver' in text and 'jkorver79@gmail.com' in text
    assert 'Pace' in text
    assert 'old@example.com' not in text
    assert 'alixgrosbard@gmail.com' not in text


def test_new_families_missing_accessor_is_silent():
    class Empty:
        pass

    assert morning_report.new_families_lines(Empty()) == []


def test_new_signup_still_emails_the_founder(monkeypatch):
    sent = []

    class FakeDB:
        def __init__(self):
            self.rows = {}

        def get_user(self, user_id):
            return {
                'id': user_id,
                'email': 'sam@example.com',
                'display_name': 'Sam',
                'utm_source': '',
                'utm_content': '',
                'utm_campaign': '',
            }

        def get_user_children(self, user_id):
            return [{'name': 'Mia', 'school': 'PS 1'}]

        def get_user_tokens(self, user_id):
            return None

        def get_lifecycle_send(self, user_id, campaign, step, episode_id):
            return self.rows.get((user_id, campaign, step, episode_id))

        def insert_lifecycle_send_if_absent(self, **kwargs):
            key = (kwargs['user_id'], kwargs['campaign'], kwargs['step'],
                   kwargs.get('episode_id') or '')
            if key in self.rows:
                return False
            self.rows[key] = dict(kwargs, send_status=kwargs.get('send_status', 'queued'))
            return True

        def insert_lifecycle_send(self, **kwargs):
            key = (kwargs['user_id'], kwargs['campaign'], kwargs['step'],
                   kwargs.get('episode_id') or '')
            row = self.rows.get(key)
            if row and row.get('send_status') == 'claimed':
                return False
            self.rows[key] = dict(row or {}, **kwargs)
            return True

        def update_lifecycle_send_status(self, user_id, campaign, step,
                                         episode_id, send_status,
                                         provider_message_id=None):
            row = self.rows[(user_id, campaign, step, episode_id)]
            row['send_status'] = send_status

    import email_service
    import web_server

    monkeypatch.setattr(email_service, 'send_email',
                        lambda **kw: sent.append(kw))
    monkeypatch.setattr(web_server, 'Database', lambda: FakeDB())
    web_server._notify_new_signup('u-1')
    assert len(sent) == 1
    assert sent[0]['subject'] == 'New signup: Sam'
    assert 'Mia at PS 1' in sent[0]['html_body']
    assert 'Organic' in sent[0]['html_body']


def test_google_signup_alerts_before_onboarding(client, monkeypatch, temp_db):
    """The Google-first door creates users without touching /start."""
    import web_server

    uid = temp_db.create_user('google-new@example.com', 'g-new', 'Google New')
    monkeypatch.setattr(
        web_server, 'handle_oauth_callback',
        lambda args: {
            'user_id': uid,
            'email': 'google-new@example.com',
            'display_name': 'Google New',
            'is_new_user': True,
            'onboarding_complete': False,
        },
    )
    alerted = []
    monkeypatch.setattr(web_server, '_notify_new_signup', alerted.append)

    response = client.get('/auth/callback?code=x&state=y')

    assert response.status_code == 302
    assert alerted == [uid]
