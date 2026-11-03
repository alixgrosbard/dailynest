import os
import sqlite3

from briefing_checkpoints import Checkpoints
from database import Database


def _reopen(path):
    Database._initialized_dbs.discard(str(os.path.realpath(path)))
    return Database(db_path=path)


def _path(tmp_path, name):
    return os.path.join(str(tmp_path), name)


def test_judge_rebuild_drops_ownerless_rows_and_keeps_accounts_apart(tmp_path):
    path = _path(tmp_path, 'judge.db')
    Database(db_path=path)
    raw = sqlite3.connect(path)
    raw.execute("DROP TABLE judge_verdict_cache")
    raw.execute(
        "CREATE TABLE judge_verdict_cache (input_hash TEXT PRIMARY KEY, "
        "model TEXT NOT NULL DEFAULT '', prompt_version TEXT NOT NULL DEFAULT '', "
        "raw_response TEXT NOT NULL, verdict_json TEXT, "
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
    raw.execute(
        "INSERT INTO judge_verdict_cache (input_hash, raw_response) "
        "VALUES ('orphan', 'nobody')")
    raw.commit()
    raw.close()

    db = _reopen(path)
    with db._connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM judge_verdict_cache").fetchone()[0] == 0
    assert db.put_judge_cached_verdict('shared', 'm', 'v', 'A text', None, 'A')
    assert db.put_judge_cached_verdict('shared', 'm', 'v', 'B text', None, 'B')
    assert db.get_judge_cached_verdict('shared', 'A')['raw_response'] == 'A text'
    assert db.get_judge_cached_verdict('shared', 'B')['raw_response'] == 'B text'
    assert db.get_judge_cached_verdict('orphan', 'A') is None
    with db._connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM judge_verdict_cache").fetchone()[0] == 2


def test_marketing_quarantine_rows_and_subjects_go_on_reopen(tmp_path):
    path = _path(tmp_path, 'mkt.db')
    db = Database(db_path=path)
    uid = db.create_user('mkt@example.com', 'g-mkt', 'Mkt')
    db.upsert_learned_marketing_sender(
        'mine.example', status='active', reason='blast', user_id=uid)
    with db._connection() as conn:
        conn.execute(
            "UPDATE learned_marketing_senders SET sample_subjects = 'hello' "
            "WHERE domain = 'mine.example'")
        conn.execute(
            "INSERT INTO learned_marketing_senders "
            "(domain, status, reason, sample_subjects, user_id) "
            "VALUES ('shared.example', 'active', 'x', 'secret subject', "
            "'__quarantine__')")
    db2 = _reopen(path)
    with db2._connection() as conn:
        domains = {r[0]: r[1] for r in conn.execute(
            "SELECT domain, sample_subjects FROM learned_marketing_senders")}
    assert 'shared.example' not in domains
    assert domains == {'mine.example': ''}
    assert db2.get_active_marketing_domains(uid) == {'mine.example'}


def _claim(store, owner):
    result = store.claim(owner, '2026-09-11T08:00:00-04:00', 'daily', 1,
                         'worker', input_manifest={'sources': ['same']},
                         pipeline_version='v1')
    assert result.acquired
    return result


def test_checkpoint_loads_only_for_its_own_owner(tmp_path):
    path = _path(tmp_path, 'cp.db')
    Database(db_path=path)
    store = Checkpoints(path, enabled=True)
    a = _claim(store, 'owner-a')
    b = _claim(store, 'owner-b')
    store.save(a.build_id, a.lease_token, 'gather', 'same-digest', 1,
               {'secret': 'ada'})
    assert store.load(a.build_id, 'gather', 'same-digest', 1) == {'secret': 'ada'}
    assert store.load(b.build_id, 'gather', 'same-digest', 1) is None

    db = Database(db_path=path)
    with db._connection() as conn:
        conn.execute(
            "UPDATE briefing_checkpoints SET owner_id = 'owner-b' "
            "WHERE build_id = ?", (a.build_id,))
        conn.execute(
            "INSERT INTO briefing_checkpoints (build_id, stage_key, "
            "input_digest, schema_version, payload, checksum, completed_at, "
            "owner_id) SELECT ?, stage_key, input_digest, schema_version, "
            "payload, checksum, completed_at, 'owner-a' "
            "FROM briefing_checkpoints WHERE build_id = ?",
            (b.build_id, a.build_id))
    assert store.load(b.build_id, 'gather', 'same-digest', 1) is None
    assert store.load(a.build_id, 'gather', 'same-digest', 1) is None
