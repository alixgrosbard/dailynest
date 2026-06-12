"""Same-boot NEW-email send dedup (2026-06-12 arming for tonight's send).

The boot runs TWO daemon lanes that both end in radar_preview.run_preview
(send=True) for the same account: the code-test-send digest run (via
main._radar_preview_hook) and the preview probe
(account_diagnostics.PREVIEW_PROBE_QUEUE). The radar STORE is already
daily-idempotent (deterministic attach — pinned by
test_extract_powered_preview.test_daily_rerun_is_idempotent), but until now
each run_preview(send=True) sent its own copy of the NEW email.

These tests pin the send-level dedup: a durable per-(email, user-local-day)
claim (preview-send:{email}:{day} on the code_test_sends claim table) makes
the FIRST send win in either lane order; the second run still resolves and
builds (clean attach, no store dup) but returns sent=False,
send_deduped=True. Net per boot: exactly one OLD + one NEW + one probe
report.
"""

import os
import sys
import uuid
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import account_diagnostics as ad
import code_test_sends as cts
import radar_preview
from radar_preview import run_preview

from tests.fixtures_extract_rebuild import make_stub_llm, run_emails

FOUNDER = 'alixgrosbard@gmail.com'


def _today_for(user):
    from time_utils import today_iso
    return date.fromisoformat(
        today_iso(user.get('timezone') or 'America/New_York'))


@pytest.fixture
def founder_user(temp_db):
    temp_db.create_user(FOUNDER, 'g-same-boot', 'Alix Grosbard')
    user = temp_db.get_user_by_email(FOUNDER)
    temp_db.add_child(user['id'], 'Jack')
    temp_db.add_child(user['id'], 'Lucie')
    return user


@pytest.fixture
def no_resolver_llm(monkeypatch):
    monkeypatch.setattr(radar_preview, 'build_resolver_llm_call',
                        lambda *a, **k: None)


@pytest.fixture
def capture_send(monkeypatch):
    sent = []

    def fake_send(to, subject, html_body, text_body=None, **kwargs):
        sent.append({'to': to, 'subject': subject, 'html': html_body,
                     'text': text_body})
        return {'id': 'fake-resend-id'}

    import email_service
    monkeypatch.setattr(email_service, 'send_email', fake_send)
    return sent


def _preview(temp_db, founder_user, today, **kw):
    return run_preview(temp_db, founder_user, parsed_data={}, send=True,
                       emails=run_emails(today), gmail_client=None,
                       extract_llm_call=make_stub_llm(today), **kw)


# ===========================================================================
# run_preview send-level dedup
# ===========================================================================

class TestRunPreviewSendDedup:
    def test_second_preview_same_day_builds_but_does_not_resend(
            self, temp_db, founder_user, no_resolver_llm, capture_send):
        today = _today_for(founder_user)
        r1 = _preview(temp_db, founder_user, today)
        assert 'error' not in r1
        assert r1['sent'] is True
        assert not r1.get('send_deduped')

        r2 = _preview(temp_db, founder_user, today)
        assert 'error' not in r2
        assert r2['sent'] is False
        assert r2.get('send_deduped') is True
        # The brief was still built (the probe report needs subject/bytes).
        assert r2['brief']['subject']
        assert r2['brief']['bytes'] > 0

        previews = [s for s in capture_send if s['to'] == FOUNDER]
        assert len(previews) == 1, 'exactly ONE NEW email per day'

    def test_second_run_is_clean_attach_no_store_dup(
            self, temp_db, founder_user, no_resolver_llm, capture_send):
        today = _today_for(founder_user)
        _preview(temp_db, founder_user, today)
        first = {i['item_id'] for i in
                 temp_db.get_radar_items_for_user(founder_user['id'],
                                                  status='active')}
        _preview(temp_db, founder_user, today)
        second = {i['item_id'] for i in
                  temp_db.get_radar_items_for_user(founder_user['id'],
                                                   status='active')}
        assert second == first, 'second run must attach, never duplicate'

    def test_next_day_sends_again(self, temp_db, founder_user,
                                  no_resolver_llm, capture_send,
                                  monkeypatch):
        import time_utils
        today = _today_for(founder_user)
        r1 = _preview(temp_db, founder_user, today)
        assert r1['sent'] is True

        # Tomorrow: a different user-local day claims a different key.
        from datetime import timedelta
        tomorrow = today + timedelta(days=1)
        monkeypatch.setattr(time_utils, 'today_iso',
                            lambda tz=None: tomorrow.isoformat())
        r2 = _preview(temp_db, founder_user, tomorrow)
        assert r2['sent'] is True
        assert not r2.get('send_deduped')
        assert len([s for s in capture_send if s['to'] == FOUNDER]) == 2

    def test_send_dedup_false_bypasses_for_explicit_admin_trigger(
            self, temp_db, founder_user, no_resolver_llm, capture_send):
        today = _today_for(founder_user)
        r1 = _preview(temp_db, founder_user, today)
        assert r1['sent'] is True
        # The founder's explicit mid-day QA trigger always sends.
        r2 = _preview(temp_db, founder_user, today, send_dedup=False)
        assert r2['sent'] is True
        assert len([s for s in capture_send if s['to'] == FOUNDER]) == 2

    def test_send_failure_releases_claim_so_retry_sends(
            self, temp_db, founder_user, no_resolver_llm, monkeypatch):
        import email_service
        today = _today_for(founder_user)
        calls = {'n': 0}
        sent = []

        def flaky_send(to, subject, html_body, text_body=None, **kwargs):
            calls['n'] += 1
            if calls['n'] == 1:
                raise RuntimeError('resend 503')
            sent.append(to)
            return {'id': 'ok'}

        monkeypatch.setattr(email_service, 'send_email', flaky_send)
        r1 = _preview(temp_db, founder_user, today)
        assert r1.get('error'), 'send failure surfaces as an error result'
        # The day's claim was released — the retry must actually send.
        r2 = _preview(temp_db, founder_user, today)
        assert 'error' not in r2
        assert r2['sent'] is True
        assert sent == [FOUNDER]

    def test_claim_machinery_failure_fails_open_to_send(
            self, temp_db, founder_user, no_resolver_llm, capture_send,
            monkeypatch):
        today = _today_for(founder_user)

        def boom(*a, **k):
            raise RuntimeError('claim table unavailable')

        monkeypatch.setattr(temp_db, 'claim_code_test_send', boom)
        r = _preview(temp_db, founder_user, today)
        assert 'error' not in r
        assert r['sent'] is True, 'a broken claim must never block the NEW email'

    def test_send_false_takes_no_claim(self, temp_db, founder_user,
                                       no_resolver_llm, capture_send):
        """A build-only run must not burn the day's send claim."""
        today = _today_for(founder_user)
        r1 = run_preview(temp_db, founder_user, parsed_data={}, send=False,
                         emails=run_emails(today), gmail_client=None,
                         extract_llm_call=make_stub_llm(today))
        assert r1['sent'] is False
        r2 = _preview(temp_db, founder_user, today)
        assert r2['sent'] is True


# ===========================================================================
# The same-boot interaction: test-send lane + preview-probe lane
# ===========================================================================

def _fake_digest_runner(temp_db, founder_user, today, old_sends):
    """Mimics main.run_digest_for_user's shape for the test-send lane: send
    the OLD digest to the listed address, then fire the REAL preview hook
    (main._radar_preview_hook -> run_preview(send=True))."""
    def runner(user_id, recipient_emails=None, job_id=None):
        old_sends.append({'to': (recipient_emails or [None])[0],
                          'subject': 'OLD digest'})
        from main import _radar_preview_hook
        _radar_preview_hook(temp_db, founder_user, {},
                            emails=run_emails(today), gmail_client=None)
    return runner


@pytest.fixture
def stub_extract_llm(monkeypatch, founder_user):
    """The hook + probe default paths build their own extract LLM; stub it."""
    today = _today_for(founder_user)
    import radar_extract
    monkeypatch.setattr(radar_extract, 'build_llm_call',
                        lambda *a, **k: make_stub_llm(today))
    return today


class TestSameBootInteraction:
    def _arm_queues(self, monkeypatch):
        monkeypatch.setattr(cts, 'TEST_SEND_QUEUE',
                            (('founder-test-boot-a', FOUNDER),))
        monkeypatch.setattr(ad, 'PREVIEW_PROBE_QUEUE',
                            (('preview-probe-test-boot-a', FOUNDER),))

    def _run_probe_lane(self, temp_db, reports):
        return ad.process_queued_preview_probes(
            db=temp_db, send=lambda subj, body: reports.append((subj, body)),
            gmail_client_factory=lambda uid: (None, 'not needed in test'))

    def test_test_send_first_then_probe_one_old_one_new_one_report(
            self, temp_db, founder_user, no_resolver_llm, capture_send,
            stub_extract_llm, monkeypatch):
        self._arm_queues(monkeypatch)
        today = stub_extract_llm
        old_sends = []
        runner = _fake_digest_runner(temp_db, founder_user, today, old_sends)

        s1 = cts.process_queued_test_sends(db=temp_db, runner=runner)
        assert s1['sent'] == 1 and s1['errors'] == 0

        reports = []
        s2 = self._run_probe_lane(temp_db, reports)
        assert s2['sent'] == 1 and s2['errors'] == 0

        news = [s for s in capture_send if s['to'] == FOUNDER]
        assert len(old_sends) == 1, 'exactly one OLD digest'
        assert len(news) == 1, 'exactly one NEW email'
        assert len(reports) == 1, 'exactly one probe report'
        subj, body = reports[0]
        assert 'SUCCESS' in body
        assert 'no duplicate' in body or 'already sent' in body, (
            'the probe report must say the send was deferred, not resent')

    def test_probe_first_then_test_send_one_old_one_new_one_report(
            self, temp_db, founder_user, no_resolver_llm, capture_send,
            stub_extract_llm, monkeypatch):
        self._arm_queues(monkeypatch)
        today = stub_extract_llm
        reports = []
        s1 = self._run_probe_lane(temp_db, reports)
        assert s1['sent'] == 1 and s1['errors'] == 0

        old_sends = []
        runner = _fake_digest_runner(temp_db, founder_user, today, old_sends)
        s2 = cts.process_queued_test_sends(db=temp_db, runner=runner)
        assert s2['sent'] == 1 and s2['errors'] == 0

        news = [s for s in capture_send if s['to'] == FOUNDER]
        assert len(old_sends) == 1, 'exactly one OLD digest'
        assert len(news) == 1, 'exactly one NEW email'
        assert len(reports) == 1, 'exactly one probe report'
        subj, body = reports[0]
        assert 'SUCCESS' in body
        assert 'that email IS the preview send' in body


# ===========================================================================
# Tonight's queue entries are armed
# ===========================================================================

class TestTonightQueued:
    def test_test_send_entry_queued(self):
        assert ('founder-2026-06-13-a', FOUNDER) in cts.TEST_SEND_QUEUE

    def test_preview_probe_entry_queued(self):
        assert ('preview-probe-2026-06-13-a', FOUNDER) in ad.PREVIEW_PROBE_QUEUE
