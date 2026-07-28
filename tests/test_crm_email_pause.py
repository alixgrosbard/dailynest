"""CRM PAUSE — founder directive 2026-07-28: "pause all customer emails
outside of onboarding" while the lifecycle flow is redesigned.

These tests pin the BOUNDARY, which is the part that's easy to get wrong:
the nurture sequence and the seasonal blast must stop, while onboarding
rescue, the reauth/reconnect notice and the digest itself must keep running.

The pause defaults to ON. A test that forgets to set the env var should see
the paused behaviour, so every "resumed" case sets CRM_EMAILS_PAUSED=0
explicitly.
"""

import os
from unittest import mock

import pytest

import drip_scheduler


# --------------------------------------------------------------------------
# The flag itself
# --------------------------------------------------------------------------
class TestCrmPauseFlag:
    def test_defaults_to_paused_when_env_unset(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            assert drip_scheduler.crm_emails_paused() is True

    @pytest.mark.parametrize('val', ['0', 'false', 'no', 'off', 'OFF', 'False'])
    def test_explicit_off_values_resume(self, val):
        with mock.patch.dict(os.environ, {'CRM_EMAILS_PAUSED': val}):
            assert drip_scheduler.crm_emails_paused() is False

    @pytest.mark.parametrize('val', ['1', 'true', 'yes', 'on', '', 'banana'])
    def test_anything_else_stays_paused(self, val):
        """Fail-safe: only a recognised off-value resumes. A typo keeps us
        paused rather than accidentally emailing the whole customer base."""
        with mock.patch.dict(os.environ, {'CRM_EMAILS_PAUSED': val}):
            assert drip_scheduler.crm_emails_paused() is True


# --------------------------------------------------------------------------
# PAUSED: the nurture sequence
# --------------------------------------------------------------------------
class TestNurtureSequencePaused:
    def test_processor_is_a_noop_and_never_touches_the_db(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch.object(drip_scheduler, 'Database') as _db, \
                 mock.patch.object(drip_scheduler, 'get_pending_drips') as _pending, \
                 mock.patch.object(drip_scheduler, 'send_drip') as _send:
                drip_scheduler.process_pending_drips()
        assert _db.call_count == 0, 'paused processor must not open the DB'
        assert _pending.call_count == 0
        assert _send.call_count == 0

    def test_send_drip_refuses_even_when_called_directly(self):
        """The guard lives in send_drip too, so a bulk/admin caller that
        bypasses the processor is still covered."""
        with mock.patch.dict(os.environ, {}, clear=True):
            with mock.patch.object(drip_scheduler, 'Database') as _db:
                assert drip_scheduler.send_drip('u1', 8) is False
        assert _db.call_count == 0

    def test_paused_drip_is_not_marked_sent(self):
        """The row must stay due so the pause is reversible. If this ever
        flips to marking sent, resuming would silently skip those emails
        for every user who was pending during the pause."""
        db = mock.MagicMock()
        with mock.patch.dict(os.environ, {}, clear=True):
            drip_scheduler.send_drip('u1', 4, db=db)
        assert db.mark_drip_sent.call_count == 0

    def test_resumes_when_explicitly_turned_off(self):
        with mock.patch.dict(os.environ, {'CRM_EMAILS_PAUSED': '0'}):
            with mock.patch.object(drip_scheduler, 'get_pending_drips',
                                   return_value=[]) as _pending, \
                 mock.patch.object(drip_scheduler, 'Database'):
                drip_scheduler.process_pending_drips()
        assert _pending.call_count == 1, 'off-value must restore real behaviour'


# --------------------------------------------------------------------------
# PAUSED: the seasonal blast
# --------------------------------------------------------------------------
class TestSeasonalBlastPaused:
    def test_summer_camp_blast_skips_while_paused(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            out = drip_scheduler.process_summer_camp_blast()
        assert out['sent'] == 0
        assert out.get('skipped_crm_paused') is True


# --------------------------------------------------------------------------
# NOT PAUSED: onboarding + service notices must survive
# --------------------------------------------------------------------------
class TestOnboardingAndServiceNoticesUnaffected:
    """The founder paused customer email OUTSIDE onboarding. These three
    processors are the boundary, and silently pausing them would be worse
    than the problem we're fixing: a stalled signup never gets rescued, and
    a customer with a dead Gmail token never learns the product stopped."""

    @pytest.mark.parametrize('fn_name', [
        'process_abandoned_billing_emails',
        'process_incomplete_onboarding_emails',
        'process_reauth_rescue',
    ])
    def test_processor_does_not_consult_the_crm_pause(self, fn_name):
        import inspect
        src = inspect.getsource(getattr(drip_scheduler, fn_name))
        assert 'crm_emails_paused' not in src, (
            f'{fn_name} must NOT be gated by the CRM pause — it is onboarding '
            f'or a service-breakage notice, not lifecycle marketing'
        )

    def test_pause_module_does_not_touch_the_digest(self):
        """The digest is the product, not a CRM email. Nothing in this
        pause may reach it."""
        import inspect
        src = inspect.getsource(drip_scheduler.crm_emails_paused)
        assert 'digest' not in src.lower()
