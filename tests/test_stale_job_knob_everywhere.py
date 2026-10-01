"""The watchdog's patience must be ONE number, read everywhere.

2026-09-01, 17:50 UTC, in production: Becky's letter was killed 45 minutes
into a working build.

    [Watchdog] Job f5eaca79... marked orphan, scheduling retry
               (user=beckykatzdavis@gmail.com, trigger=catch_up)

STALE_DIGEST_JOB_MINUTES was set to 75 in Render precisely so this could
not happen. It did anyway, because the knob was only wired into ONE of the
three places that run the sweep:

    web_server.py:431          stale_job_minutes()   -> 75   correct
    database.get_digest_job          (no argument)   -> 40   killed her
    database.get_latest_digest_job   (no argument)   -> 40

`expire_stale_digest_jobs`'s DEFAULT argument is the module constant, 40.
So every incidental job lookup silently ran the sweep at the old number
while the watchdog itself was correctly patient. The job did not have to
reach the watchdog to die; it just had to be looked up.

Same shape as the freeze bug shipped six hours earlier: a setting widened
at some call sites and not others. One number, read the same way
everywhere, or it is not a setting.

Both backends are pinned because database_pg is a dark twin of this
behaviour and a drift here is invisible until it costs somebody a letter.
"""

import re

import pytest
from tests.neutral_db import session as neutral_session

import database
from database import Database, stale_job_minutes

ENV = 'STALE_DIGEST_JOB_MINUTES'


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'stale.db'))


class TestNoBareSweepCalls:
    """The regression, caught in source rather than by luck."""

    @pytest.mark.parametrize('path', ['database.py', 'database_pg.py'])
    def test_no_call_site_relies_on_the_default(self, path):
        src = open(path).read()
        bare = re.findall(r'expire_stale_digest_jobs\(\s*\)', src)
        assert not bare, (
            f'{path} calls expire_stale_digest_jobs() with no argument, so '
            f'it uses the module default ({database.STALE_DIGEST_JOB_MINUTES}) '
            'and ignores STALE_DIGEST_JOB_MINUTES. That is what killed '
            "Becky's 45-minute letter on 2026-09-01.")

    def test_both_backends_share_one_reader(self):
        """Measurement parity: database_pg imports the function, it does
        not re-implement the env parsing."""
        src = open('database_pg.py').read()
        assert 'stale_job_minutes,' in src, (
            'database_pg must IMPORT stale_job_minutes from database')
        assert "environ.get('STALE_DIGEST_JOB_MINUTES'" not in src, (
            'database_pg must not parse the env var itself')


class TestTheKnobIsHonoured:
    def test_lookup_respects_a_raised_setting(self, db, monkeypatch):
        """A 45-minute-old running job survives a lookup when the setting
        says 75. This is Becky's exact case."""
        monkeypatch.setenv(ENV, '75')
        uid = db.create_user('becky@x.com', 'g1', 'Becky')
        job_id = db.create_digest_job(uid, trigger_source='catch_up')
        with neutral_session(db) as conn:
            conn.execute(
                "UPDATE digest_jobs SET created_at = "
                "datetime('now', '-45 minutes') WHERE id = ?", (job_id,))
        assert (db.get_digest_job(job_id) or {}).get('status') == 'running'

    def test_lookup_still_expires_a_genuinely_dead_job(self, db, monkeypatch):
        monkeypatch.setenv(ENV, '75')
        uid = db.create_user('becky@x.com', 'g2', 'Becky')
        job_id = db.create_digest_job(uid, trigger_source='catch_up')
        with neutral_session(db) as conn:
            conn.execute(
                "UPDATE digest_jobs SET created_at = "
                "datetime('now', '-200 minutes') WHERE id = ?", (job_id,))
        assert (db.get_digest_job(job_id) or {}).get('status') != 'running'

    def test_unset_keeps_the_old_default(self, db, monkeypatch):
        """No env var = 40, exactly as before. This change is a wiring
        fix, not a behaviour change."""
        monkeypatch.delenv(ENV, raising=False)
        assert stale_job_minutes() == database.STALE_DIGEST_JOB_MINUTES
        uid = db.create_user('becky@x.com', 'g3', 'Becky')
        job_id = db.create_digest_job(uid, trigger_source='catch_up')
        with neutral_session(db) as conn:
            # Becky is an established family (two letters weeks ago);
            # a family inside their first two letters gets 180 minutes.
            for days in (30, 15):
                conn.execute(
                    "INSERT INTO digest_history (user_id, email_count, "
                    "items_extracted, digest_content, sent_at) "
                    f"VALUES (?, 1, 1, 'x', datetime('now', '-{days} days'))",
                    (uid,))
            conn.execute(
                "UPDATE digest_jobs SET created_at = "
                "datetime('now', '-45 minutes') WHERE id = ?", (job_id,))
        assert (db.get_digest_job(job_id) or {}).get('status') != 'running'

    def test_latest_job_lookup_uses_it_too(self, db, monkeypatch):
        monkeypatch.setenv(ENV, '75')
        uid = db.create_user('becky@x.com', 'g4', 'Becky')
        job_id = db.create_digest_job(uid, trigger_source='catch_up')
        with neutral_session(db) as conn:
            conn.execute(
                "UPDATE digest_jobs SET created_at = "
                "datetime('now', '-45 minutes') WHERE id = ?", (job_id,))
        assert (db.get_latest_digest_job(uid) or {}).get('status') == 'running'
