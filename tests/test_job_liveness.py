"""Unit tests for the process-local job liveness registry.

See job_liveness.py's module docstring for the incident (Maisie,
2026-09-13) this exists to fix: age-alone orphan detection retried a
still-running freeze build twice.
"""
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import job_liveness


@pytest.fixture(autouse=True)
def _clean_registry():
    job_liveness._reset_for_tests()
    yield
    job_liveness._reset_for_tests()


class TestMarkRunningAndDone:
    def test_mark_running_then_is_running(self):
        job_liveness.mark_running('job-1', 'uid-1')
        assert job_liveness.is_running('job-1') is True

    def test_unregistered_job_is_not_running(self):
        assert job_liveness.is_running('nope') is False

    def test_mark_done_unregisters(self):
        job_liveness.mark_running('job-1', 'uid-1')
        job_liveness.mark_done('job-1')
        assert job_liveness.is_running('job-1') is False

    def test_mark_done_on_unknown_job_is_a_no_op(self):
        job_liveness.mark_done('never-registered')  # must not raise

    def test_mark_running_is_a_no_op_on_falsy_job_id(self):
        job_liveness.mark_running(None, 'uid-1')
        job_liveness.mark_running('', 'uid-1')
        assert job_liveness.running_jobs() == []

    def test_is_running_false_for_falsy_job_id(self):
        assert job_liveness.is_running(None) is False
        assert job_liveness.is_running('') is False


class TestRunningMinutes:
    def test_none_when_not_registered(self):
        assert job_liveness.running_minutes('ghost') is None

    def test_computed_from_started_at(self):
        job_liveness.mark_running('job-1', 'uid-1')
        now = datetime.now(timezone.utc) + timedelta(minutes=30)
        minutes = job_liveness.running_minutes('job-1', now=now)
        assert 29.9 < minutes < 30.1


class TestLivenessMaxMinutes:
    def test_unset_is_the_constant(self, monkeypatch):
        monkeypatch.delenv('JOB_LIVENESS_MAX_MINUTES', raising=False)
        assert job_liveness.liveness_max_minutes() == 240
        assert job_liveness.JOB_LIVENESS_MAX_MINUTES == 240

    def test_reads_the_env(self, monkeypatch):
        monkeypatch.setenv('JOB_LIVENESS_MAX_MINUTES', '180')
        assert job_liveness.liveness_max_minutes() == 180

    def test_read_at_call_time_not_import_time(self, monkeypatch):
        monkeypatch.setenv('JOB_LIVENESS_MAX_MINUTES', '90')
        assert job_liveness.liveness_max_minutes() == 90
        monkeypatch.setenv('JOB_LIVENESS_MAX_MINUTES', '300')
        assert job_liveness.liveness_max_minutes() == 300

    def test_floor_is_60(self, monkeypatch):
        monkeypatch.setenv('JOB_LIVENESS_MAX_MINUTES', '5')
        assert job_liveness.liveness_max_minutes() == 60

    def test_ceiling_is_720(self, monkeypatch):
        monkeypatch.setenv('JOB_LIVENESS_MAX_MINUTES', '99999')
        assert job_liveness.liveness_max_minutes() == 720

    def test_junk_falls_back_rather_than_raising(self, monkeypatch):
        for junk in ('a lot', '', '2.5', 'None'):
            monkeypatch.setenv('JOB_LIVENESS_MAX_MINUTES', junk)
            assert job_liveness.liveness_max_minutes() == 240


class TestWatchdogLeavesRunning:
    def test_true_when_registered_and_under_ceiling(self):
        job_liveness.mark_running('job-1', 'uid-1')
        now = datetime.now(timezone.utc) + timedelta(minutes=95)
        alive, reason = job_liveness.watchdog_leaves_running('job-1', now=now)
        assert alive is True
        assert '95 min in' in reason
        assert 'ceiling 240' in reason

    def test_false_when_not_registered(self):
        alive, reason = job_liveness.watchdog_leaves_running('ghost')
        assert alive is False
        assert reason == 'not registered on this worker'

    def test_false_when_past_the_ceiling(self, monkeypatch):
        monkeypatch.setenv('JOB_LIVENESS_MAX_MINUTES', '60')
        job_liveness.mark_running('job-1', 'uid-1')
        now = datetime.now(timezone.utc) + timedelta(minutes=95)
        alive, reason = job_liveness.watchdog_leaves_running('job-1', now=now)
        assert alive is False
        assert 'past the 60-minute ceiling' in reason

    def test_never_raises_on_a_broken_check(self, monkeypatch):
        def _boom(job_id, now=None):
            raise RuntimeError('boom')
        monkeypatch.setattr(job_liveness, 'running_minutes', _boom)
        alive, reason = job_liveness.watchdog_leaves_running('job-1')
        assert alive is False
        assert 'liveness check errored' in reason


class TestRunningJobsSnapshot:
    def test_empty_registry(self):
        assert job_liveness.running_jobs() == []

    def test_snapshot_shape(self):
        job_liveness.mark_running('job-1', 'uid-1')
        jobs = job_liveness.running_jobs()
        assert len(jobs) == 1
        assert jobs[0]['job_id'] == 'job-1'
        assert jobs[0]['user_id'] == 'uid-1'
        assert jobs[0]['minutes'] >= 0


class TestResetForTests:
    def test_clears_everything(self):
        job_liveness.mark_running('job-1', 'uid-1')
        job_liveness.mark_running('job-2', 'uid-2')
        job_liveness._reset_for_tests()
        assert job_liveness.running_jobs() == []


class TestMainRegistersAndUnregisters:
    """End-to-end registration is hard to exercise without a real Gmail
    account and model calls, so this is a source-level pin: the build
    thread must register itself on entry and unregister on every exit
    (success or exception) via a `finally:`.
    """

    def test_run_digest_for_user_marks_running_and_done(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        src = open(os.path.join(root, 'main.py')).read()
        body = src.split('def run_digest_for_user', 1)[1]
        body = body.split('\ndef run_digest_for_household', 1)[0]
        assert 'job_liveness.mark_running(job_id' in body
        assert 'finally:' in body
        finally_body = body.rsplit('finally:', 1)[1]
        assert 'job_liveness.mark_done(job_id)' in finally_body

    def test_run_initial_scan_for_user_marks_running_and_done(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        src = open(os.path.join(root, 'main.py')).read()
        body = src.split('def run_initial_scan_for_user', 1)[1]
        body = body.split('\ndef run_week_ahead_for_user', 1)[0]
        assert 'job_liveness.mark_running(job_id' in body
        assert 'finally:' in body
        finally_body = body.rsplit('finally:', 1)[1]
        assert 'job_liveness.mark_done(job_id)' in finally_body
