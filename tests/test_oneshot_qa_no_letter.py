"""The morning scoreboard stops saying "we retry" over an empty inbox.

2026-08-26. The founder got no briefing. Two branches of
`oneshot_qa.classify_account` would have described that morning as
"Send failed — we retry. You do not tap." and "No briefing after send
time — we retry. You do not tap.", both with needs_you False, so the
subject line would have read "1 retrying" and the body would have said
"Nothing needs you." Nothing was retrying: the watchdog had already
spent its one retry and given up.

A claim that something is coming now has to be true, and a family who
ended up with nothing owns the subject line.
"""

from datetime import datetime, timedelta, timezone

import pytest

import oneshot_qa


NOW = datetime(2026, 8, 26, 15, 0, tzinfo=timezone.utc)


def _stamp(dt):
    return dt.strftime('%Y-%m-%d %H:%M:%S')


class _DB:
    """Just enough database for classify_account. No network, no file."""

    def __init__(self, job=None, history=None, user=None):
        self._job = job
        self._history = history or []
        self._user = user or {
            'id': 'u1', 'email': 'alix@example.com', 'is_active': 1,
            'digest_time': '07:00', 'timezone': 'America/New_York',
            'display_name': 'Alix',
        }

    def get_user_by_email(self, email):
        return self._user

    def get_user(self, uid):
        return self._user

    def get_hidden_items_for_user_since(self, uid, since):
        return {'events': [], 'actions': []}

    def get_user_digest_history(self, uid, limit=5):
        return self._history

    def get_latest_digest_job(self, uid):
        return self._job

    def _connection(self):
        raise RuntimeError('no recovery attempts table in this stub')


@pytest.fixture(autouse=True)
def _no_flags(monkeypatch):
    for var in ('DIGEST_RECOVERY_ENABLED', 'DIGEST_RECOVERY_ACCOUNTS',
                'DIGESTS_PAUSED'):
        monkeypatch.delenv(var, raising=False)


class TestAFamilyWithNothing:
    def test_a_failed_send_with_no_retry_coming_needs_her(self):
        job = {'status': 'failed', 'error': 'Timed out after retry',
               'created_at': _stamp(NOW - timedelta(hours=4))}
        row = oneshot_qa.classify_account(_DB(job=job), 'alix@example.com',
                                          now=NOW)
        assert row['status'] == 'no_letter'
        assert row['needs_you'] is True
        assert 'GOT NO BRIEFING TODAY' in row['action']
        assert 'we retry' not in row['action']

    def test_no_job_at_all_after_send_time_needs_her(self):
        row = oneshot_qa.classify_account(_DB(), 'alix@example.com', now=NOW)
        assert row['status'] == 'no_letter'
        assert row['needs_you'] is True

    def test_a_running_job_is_honestly_a_retry(self):
        job = {'status': 'running',
               'created_at': _stamp(NOW - timedelta(minutes=5))}
        row = oneshot_qa.classify_account(_DB(job=job), 'alix@example.com',
                                          now=NOW)
        assert row['status'] != 'no_letter'

    def test_recovery_switched_on_for_her_is_honestly_a_retry(self,
                                                              monkeypatch):
        monkeypatch.setenv('DIGEST_RECOVERY_ENABLED', '1')
        monkeypatch.setenv('DIGEST_RECOVERY_ACCOUNTS', 'alix@example.com')
        monkeypatch.setattr('digest_recovery.attempts_today',
                            lambda db, user, now: 0)
        job = {'status': 'failed', 'created_at': _stamp(NOW - timedelta(hours=4))}
        row = oneshot_qa.classify_account(_DB(job=job), 'alix@example.com',
                                          now=NOW)
        assert row['status'] == 'failed'
        assert row['needs_you'] is False

    def test_recovery_out_of_attempts_is_not_a_retry(self, monkeypatch):
        monkeypatch.setenv('DIGEST_RECOVERY_ENABLED', '1')
        monkeypatch.setenv('DIGEST_RECOVERY_ACCOUNTS', 'alix@example.com')
        monkeypatch.setattr(
            'digest_recovery.attempts_today',
            lambda db, user, now: oneshot_qa_max())
        job = {'status': 'failed', 'created_at': _stamp(NOW - timedelta(hours=4))}
        row = oneshot_qa.classify_account(_DB(job=job), 'alix@example.com',
                                          now=NOW)
        assert row['status'] == 'no_letter'
        assert row['needs_you'] is True

    def test_before_their_send_time_is_still_just_waiting(self):
        early = datetime(2026, 8, 26, 9, 0, tzinfo=timezone.utc)  # 5am ET
        row = oneshot_qa.classify_account(_DB(), 'alix@example.com', now=early)
        assert row['status'] == 'waiting'
        assert row['needs_you'] is False

    def test_a_sent_letter_is_never_reported_as_missing(self):
        db = _DB(history=[{'sent_at': _stamp(NOW - timedelta(hours=4)),
                           'subject': 'Your daily briefing',
                           'digest_content': '<p>hi</p>'}])
        row = oneshot_qa.classify_account(db, 'alix@example.com', now=NOW)
        assert row['status'] == 'sent'

    def test_an_unreadable_answer_never_invents_a_needs_you(self):
        class _Broken(_DB):
            def get_latest_digest_job(self, uid):
                raise RuntimeError('db down')

        row = oneshot_qa.classify_account(_Broken(), 'alix@example.com',
                                          now=NOW)
        assert row['needs_you'] is False


def oneshot_qa_max():
    import digest_recovery
    return digest_recovery.MAX_ATTEMPTS_PER_DAY


class TestTheSubjectLine:
    def _rows(self, **over):
        base = {'email': 'alix@example.com', 'name': 'Alix',
                'status': 'no_letter', 'needs_you': True,
                'action': 'GOT NO BRIEFING TODAY.', 'hid': 0, 'hid_hand': 0}
        base.update(over)
        return base

    def test_nothing_at_all_owns_the_subject(self):
        rows = [self._rows(),
                {'email': 'b@x.com', 'name': 'Becky', 'status': 'sent',
                 'needs_you': False, 'hid': 0, 'hid_hand': 0}]
        subject, text, _html, _n = oneshot_qa.assemble_report(
            rows, 'Wednesday Aug 26')
        assert 'got no briefing' in subject
        assert 'Alix got no briefing today' in text
        assert 'Nothing needs you.' not in text

    def test_plural_reads_right(self):
        rows = [self._rows(),
                self._rows(email='b@x.com', name='Becky')]
        subject, _text, _html, _n = oneshot_qa.assemble_report(
            rows, 'Wednesday Aug 26')
        assert '2 families got no briefing' in subject

    def test_a_clean_morning_is_unchanged(self):
        rows = [{'email': 'a@x.com', 'name': 'Alix', 'status': 'sent',
                 'needs_you': False, 'hid': 0, 'hid_hand': 0}]
        subject, text, _html, _n = oneshot_qa.assemble_report(
            rows, 'Wednesday Aug 26')
        assert subject == 'Digest 2.0 — 1 of 1 sent (Wednesday Aug 26)'
        assert 'Nothing needs you.' in text
        assert 'got no briefing' not in text
