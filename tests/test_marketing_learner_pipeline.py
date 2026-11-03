"""End-to-end (minus HTTP): aggregate real DB rows -> candidates -> AI -> write.
Confirms the interlock excludes a school sender and a marketing sender is flagged,
and that the AI verdict drives the active/cleared write."""
import os, tempfile, uuid
import pytest
from tests.neutral_db import session as neutral_session
from tests.neutral_db import ensure_user as neutral_ensure_user


@pytest.fixture()
def db():
    os.environ['DATABASE_PATH'] = tempfile.mktemp(suffix='.db')
    from database import Database
    d = Database()
    uid = str(uuid.uuid4())
    with neutral_session(d) as c:
        neutral_ensure_user(c, uid)   # Postgres enforces the users foreign key
        # (no users row needed — aggregate_sender_stats reads pending_events only)
        # Marketing venue: 4 Family events, all from ONE email (newsletter signature).
        for i in range(4):
            c.execute(
                """INSERT INTO pending_events
                   (event_id, user_id, title, child_name, source_sender,
                    source_email_id, start_time, created_at)
                   VALUES (?,?,?,?,?,?,?, datetime('now'))""",
                (str(uuid.uuid4()), uid, f'Garden Tour {i}', 'Family',
                 '"NYBG" <hi@gardenblast.org>', 'EMAIL1', '2026-07-01'))
        # School sender: has a NAMED-kid event -> interlock must exclude it.
        c.execute(
            """INSERT INTO pending_events
               (event_id, user_id, title, child_name, source_sender,
                source_email_id, start_time, created_at)
               VALUES (?,?,?,?,?,?,?, datetime('now'))""",
            (str(uuid.uuid4()), uid, 'Field Day', 'Emma',
             '"PS 9" <news@ps9school.com>', 'EMAIL2', '2026-07-02'))
        c.execute(
            """INSERT INTO pending_events
               (event_id, user_id, title, child_name, source_sender,
                source_email_id, start_time, created_at)
               VALUES (?,?,?,?,?,?,?, datetime('now'))""",
            (str(uuid.uuid4()), uid, 'Half Day', 'Family',
             '"PS 9" <news@ps9school.com>', 'EMAIL3', '2026-07-03'))
        c.commit()
    return d


def test_pipeline_flags_marketing_excludes_school(db):
    from marketing_learner import (aggregate_sender_stats,
                                   compute_marketing_candidates)
    stats = aggregate_sender_stats(db)
    by = {s['domain']: s for s in stats}
    assert by['gardenblast.org']['family_events'] == 4
    assert by['gardenblast.org']['named_kid_events'] == 0
    assert by['gardenblast.org']['max_events_per_email'] == 4
    assert by['ps9school.com']['named_kid_events'] == 1  # the interlock signal

    cands = compute_marketing_candidates(stats)
    doms = {c['domain'] for c in cands}
    assert 'gardenblast.org' in doms          # marketing -> candidate
    assert 'ps9school.com' not in doms        # interlock (named kid) -> excluded


def test_ai_verdict_drives_write(db):
    from marketing_learner import ai_confirm_marketing

    class _FakeBlock:
        def __init__(self, t): self.text = t

    class _FakeResp:
        def __init__(self, t): self.content = [_FakeBlock(t)]

    class _DropClient:
        class messages:
            @staticmethod
            def create(**kw):
                return _FakeResp('{"verdict":"drop","reason":"garden marketing"}')

    class _KeepClient:
        class messages:
            @staticmethod
            def create(**kw):
                return _FakeResp('{"verdict":"keep","reason":"looks enrolled"}')

    cand = {'domain': 'gardenblast.org', 'family_events': 4, 'user_count': 1,
            'sample_subjects': ['Garden Tour']}
    assert ai_confirm_marketing(cand, client=_DropClient())[0] == 'drop'
    assert ai_confirm_marketing(cand, client=_KeepClient())[0] == 'keep'

    # write paths
    db.upsert_learned_marketing_sender('gardenblast.org', status='active',
                                       reason='garden marketing', user_id='user-1')
    assert 'gardenblast.org' in db.get_active_marketing_domains('user-1')
    assert db.get_active_marketing_domains() == set()
    db.upsert_learned_marketing_sender('enrolled.org', status='cleared',
                                       reason='looks enrolled', user_id='user-1')
    assert 'enrolled.org' in db.get_cleared_marketing_domains('user-1')
