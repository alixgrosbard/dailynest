"""expire_stale_digest_jobs' slow-trigger list must be ONE tuple shared by
both database backends (measurement-parity rule).

On 2026-09-01 database.py listed six slow triggers and database_pg.py
listed three — 'connect_attach', 'onboarding_no_card' and 'freeze_build'
were missing on the Postgres side. A parked first letter (freeze_build)
would have been declared an orphan at the fast threshold there and
retried into a second letter. database_pg now imports the tuple by name.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_slow_triggers_are_the_same_object_in_both_backends():
    import database
    import database_pg
    assert database_pg.SLOW_DIGEST_JOB_TRIGGERS is database.SLOW_DIGEST_JOB_TRIGGERS
    for t in ('initial_scan', 'billing_success', 'onboarding',
              'connect_attach', 'onboarding_no_card', 'freeze_build'):
        assert t in database.SLOW_DIGEST_JOB_TRIGGERS


def test_neither_backend_keeps_a_private_literal_tuple():
    for path in ('database.py', 'database_pg.py'):
        src = open(os.path.join(_ROOT, path), errors='ignore').read()
        assert 'SLOW_TRIGGERS = SLOW_DIGEST_JOB_TRIGGERS' in src, path
        assert "SLOW_TRIGGERS = ('initial_scan'" not in src, path
