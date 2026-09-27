"""The watchdog's patience is a setting, not a constant.

2026-09-01: the first day of school roughly doubled the mail per family
(one account, same scan: 38 emails on Aug 30, 82 on Sep 1). Builds went
from ~7 minutes to 40+. The watchdog's limit had been raised 25 -> 40 the
day before, from a measured max of 24 minutes on HALF today's volume, so
it started killing live jobs and restarting them into the same wall:
blairfrosenberg looped three times before 09:00 ET without ever
finishing, and meg.r.roth lost an entire evening the same way.

A constant means a code change and a restart inside a send window every
time the school calendar moves. This makes it a knob, with the old
constant as the default so an unset env is byte-identical.
"""
import pytest

import database


class TestDefault:
    def test_unset_is_the_old_constant(self, monkeypatch):
        monkeypatch.delenv('STALE_DIGEST_JOB_MINUTES', raising=False)
        assert database.stale_job_minutes() == 40
        assert database.STALE_DIGEST_JOB_MINUTES == 40

    def test_blank_is_the_old_constant(self, monkeypatch):
        monkeypatch.setenv('STALE_DIGEST_JOB_MINUTES', '   ')
        assert database.stale_job_minutes() == 40

    def test_junk_falls_back_rather_than_raising(self, monkeypatch):
        """A typo must not take the watchdog down with it."""
        for junk in ('seventy', '75min', '', '1.5'):
            monkeypatch.setenv('STALE_DIGEST_JOB_MINUTES', junk)
            assert database.stale_job_minutes() == 40


class TestOverride:
    def test_reads_the_env(self, monkeypatch):
        monkeypatch.setenv('STALE_DIGEST_JOB_MINUTES', '75')
        assert database.stale_job_minutes() == 75

    def test_read_at_call_time_not_import_time(self, monkeypatch):
        monkeypatch.setenv('STALE_DIGEST_JOB_MINUTES', '60')
        assert database.stale_job_minutes() == 60
        monkeypatch.setenv('STALE_DIGEST_JOB_MINUTES', '90')
        assert database.stale_job_minutes() == 90


class TestClamp:
    def test_floor_keeps_the_watchdog_from_killing_everything(self,
                                                              monkeypatch):
        monkeypatch.setenv('STALE_DIGEST_JOB_MINUTES', '1')
        assert database.stale_job_minutes() == 10

    def test_ceiling_keeps_a_dead_job_from_waiting_all_day(self,
                                                           monkeypatch):
        monkeypatch.setenv('STALE_DIGEST_JOB_MINUTES', '9999')
        assert database.stale_job_minutes() == 240

    def test_negative_is_floored(self, monkeypatch):
        monkeypatch.setenv('STALE_DIGEST_JOB_MINUTES', '-5')
        assert database.stale_job_minutes() == 10


class TestWiredIntoTheSweep:
    def test_the_sweep_calls_the_knob_not_the_constant(self):
        """Pinned as source text: importing the constant here again would
        silently re-freeze the value and nobody would notice until the
        next term started."""
        text = open('web_server.py', encoding='utf-8').read()
        assert 'max_age_minutes=stale_job_minutes()' in text
        assert 'from database import Database, stale_job_minutes' in text
        assert 'max_age_minutes=STALE_DIGEST_JOB_MINUTES' not in text
