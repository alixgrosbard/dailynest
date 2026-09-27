"""The first-letters watchdog patience is a setting, not a constant.

2026-09-03, Kristin Pinnell: her first-letter build was killed by four
restarts in an hour and nothing would retry it for three hours. The
operator needs to shorten that wait without a code change.

Default 180, clamped 30-240. Junk falls back to 180 rather than taking
the watchdog down. Both backends import the same number by name.
"""
import database


class TestDefault:
    def test_unset_is_three_hours(self, monkeypatch):
        monkeypatch.delenv('FIRST_LETTERS_JOB_MINUTES', raising=False)
        assert database._first_letters_job_minutes() == 180

    def test_blank_is_three_hours(self, monkeypatch):
        monkeypatch.setenv('FIRST_LETTERS_JOB_MINUTES', '   ')
        assert database._first_letters_job_minutes() == 180

    def test_junk_falls_back_rather_than_raising(self, monkeypatch):
        for junk in ('three hours', '180min', '', '1.5'):
            monkeypatch.setenv('FIRST_LETTERS_JOB_MINUTES', junk)
            assert database._first_letters_job_minutes() == 180


class TestOverride:
    def test_reads_the_env(self, monkeypatch):
        monkeypatch.setenv('FIRST_LETTERS_JOB_MINUTES', '90')
        assert database._first_letters_job_minutes() == 90


class TestClamp:
    def test_floor_keeps_a_first_letter_from_being_called_orphan_too_soon(
            self, monkeypatch):
        monkeypatch.setenv('FIRST_LETTERS_JOB_MINUTES', '1')
        assert database._first_letters_job_minutes() == 30

    def test_ceiling_keeps_a_dead_job_from_waiting_all_day(self, monkeypatch):
        monkeypatch.setenv('FIRST_LETTERS_JOB_MINUTES', '9999')
        assert database._first_letters_job_minutes() == 240

    def test_negative_is_floored(self, monkeypatch):
        monkeypatch.setenv('FIRST_LETTERS_JOB_MINUTES', '-5')
        assert database._first_letters_job_minutes() == 30


class TestBothBackendsShareTheNumber:
    def test_postgres_imports_the_sqlite_number_by_name(self):
        """A local copy would silently freeze the knob on one backend."""
        import os
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        src = open(os.path.join(root, 'database_pg.py'), encoding='utf-8').read()
        assert 'FIRST_LETTERS_JOB_MINUTES,' in src
        assert 'def _first_letters_job_minutes' not in src
