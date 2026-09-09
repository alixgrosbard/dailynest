"""Tool 2: /admin/backfill-parent-actionable — tag stored UNDATED action_items
whose parent_actionable IS NULL so the fleet-live 'Ongoing' section (which shows
parent_actionable==1 only) can render them.

Covers: key-gate, NULL-only selection, done/dismissed/hidden exclusion, dry
persists nothing, execute writes 1/0 only, user=all, cost report, and that the
shared classify batch prompt carries the parent_actionable definition.
"""
import importlib
import json
import os
import tempfile
import uuid

import pytest


@pytest.fixture
def admin_key(monkeypatch):
    key = 'test-admin-key-only'
    monkeypatch.setenv('ADMIN_KEY', key)
    return key


@pytest.fixture
def db_path(monkeypatch):
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    monkeypatch.setenv('DATABASE_PATH', path)
    yield path
    try:
        os.unlink(path)
    except OSError:
        pass


def _mk_action(db, uid, task, **kw):
    aid = str(uuid.uuid4())
    db.add_action_item(item_id=aid, task=task, user_id=uid,
                       deadline=kw.pop('deadline', None), item_type='action',
                       source_email_id=kw.pop('source_email_id', aid), **kw)
    return aid


@pytest.fixture
def seeded_db(db_path):
    """Seed a user with a mix of undated/dated/done/dismissed/hidden/tagged
    action rows so selection assertions are unambiguous."""
    from database import Database
    db = Database(db_path)
    uid = 'uid-pa-1'
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, timezone, is_active) "
            "VALUES (?, ?, ?, ?, 1)",
            (uid, 'alixgrosbard@gmail.com', 'g-pa-1', 'America/New_York'),
        )
        conn.commit()

    # 1. Plain undated, NULL tag -> ELIGIBLE
    elig = _mk_action(db, uid, 'Register for chess club')
    # 2. Dated undated? no — has a deadline -> EXCLUDED (dated)
    _mk_action(db, uid, 'Return the folder', deadline='2026-08-01')
    # 3. Undated but already tagged (=0) -> EXCLUDED (not NULL)
    tagged = _mk_action(db, uid, 'Read the newsletter')
    with db._connection() as c:
        c.execute("UPDATE action_items SET parent_actionable=0 WHERE item_id=?", (tagged,))
        c.commit()
    # 4. Undated NULL but DONE -> EXCLUDED
    done = _mk_action(db, uid, 'Already handled RSVP')
    with db._connection() as c:
        c.execute("UPDATE action_items SET done=1 WHERE item_id=?", (done,))
        c.commit()
    # 5. Undated NULL but DISMISSED -> EXCLUDED
    dis = _mk_action(db, uid, 'Not relevant to me')
    db.dismiss_action_item(uid, dis)
    # 6. Undated NULL but HIDDEN -> EXCLUDED
    hid = _mk_action(db, uid, 'Marketing junk')
    db.mark_action_hidden(uid, hid, reason='marketing_sender')

    return db_path, uid, elig


@pytest.fixture
def client(seeded_db, admin_key, monkeypatch):
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    # Deterministic classifier: 1 if the task mentions register/pay/rsvp, else 0.
    def _fake_classify(rows):
        out = []
        for r in rows:
            t = (r.get('title') or '').lower()
            out.append('1' if any(w in t for w in ('register', 'pay', 'rsvp')) else '0')
        return out
    monkeypatch.setattr(web_server, '_todo_actionable_classify_batch', _fake_classify)
    return web_server.app.test_client()


# ----- key-gate -----

def test_404_without_key(client):
    assert client.get('/admin/backfill-parent-actionable').status_code == 404


def test_404_wrong_key(client):
    assert client.get('/admin/backfill-parent-actionable?key=nope').status_code == 404


# ----- NULL-only + exclusion selection -----

def test_remaining_counts_only_eligible(client, admin_key):
    r = client.get(f'/admin/backfill-parent-actionable?key={admin_key}')
    body = json.loads(r.data)
    # Only the one plain undated NULL row is eligible. The dated, tagged,
    # done, dismissed, and hidden rows are all excluded.
    assert body['remaining_undated_null'] == 1


def test_dry_run_persists_nothing(client, admin_key, seeded_db):
    db_path, uid, elig = seeded_db
    r = client.get(f'/admin/backfill-parent-actionable?key={admin_key}')
    assert r.status_code == 200
    assert json.loads(r.data)['mode'] == 'dry_run'
    from database import Database
    db = Database(db_path)
    with db._connection() as c:
        row = c.execute("SELECT parent_actionable FROM action_items WHERE item_id=?",
                        (elig,)).fetchone()
    assert row[0] is None  # untouched


def test_dry_run_reports_cost(client, admin_key):
    body = json.loads(client.get(
        f'/admin/backfill-parent-actionable?key={admin_key}').data)
    assert 'est_cost_per_100_rows_usd' in body
    assert body['est_cost_per_100_rows_usd'] > 0


# ----- execute writes 1/0 only -----

def test_execute_writes_one_for_actionable(client, admin_key, seeded_db):
    db_path, uid, elig = seeded_db
    r = client.get(f'/admin/backfill-parent-actionable?key={admin_key}&execute=1&limit=40')
    body = json.loads(r.data)
    assert body['mode'] == 'execute'
    assert body['processed'] == 1
    assert body['remaining'] == 0
    from database import Database
    db = Database(db_path)
    with db._connection() as c:
        val = c.execute("SELECT parent_actionable FROM action_items WHERE item_id=?",
                        (elig,)).fetchone()[0]
    # "Register for chess club" -> actionable -> 1
    assert val == 1


def test_execute_does_not_touch_excluded_rows(client, admin_key, seeded_db):
    db_path, uid, _ = seeded_db
    client.get(f'/admin/backfill-parent-actionable?key={admin_key}&execute=1&limit=40')
    from database import Database
    db = Database(db_path)
    with db._connection() as c:
        # The done/dismissed/hidden rows stay NULL (never classified).
        nulls = c.execute(
            "SELECT COUNT(*) FROM action_items WHERE user_id=? AND "
            "parent_actionable IS NULL AND (done=1 OR dismissed_at IS NOT NULL "
            "OR hidden_at IS NOT NULL)", (uid,)).fetchone()[0]
    assert nulls == 3


def test_execute_only_writes_1_or_0(client, admin_key, seeded_db):
    db_path, uid, _ = seeded_db
    client.get(f'/admin/backfill-parent-actionable?key={admin_key}&execute=1&limit=40')
    from database import Database
    db = Database(db_path)
    with db._connection() as c:
        vals = [r[0] for r in c.execute(
            "SELECT parent_actionable FROM action_items WHERE user_id=? "
            "AND parent_actionable IS NOT NULL", (uid,)).fetchall()]
    assert all(v in (0, 1) for v in vals)


def test_execute_reports_cost(client, admin_key):
    body = json.loads(client.get(
        f'/admin/backfill-parent-actionable?key={admin_key}&execute=1&limit=40').data)
    assert 'est_cost_this_call_usd' in body
    assert 'est_cost_per_100_rows_usd' in body


# ----- user=all -----

def test_user_all_scope(client, admin_key):
    body = json.loads(client.get(
        f'/admin/backfill-parent-actionable?key={admin_key}&user=all').data)
    assert body['scope'] == 'all_active'
    assert body['matched_users'] >= 1


# ----- shared rubric in the batch prompt -----

def test_classify_prompt_contains_actionable_definition():
    """The batch classifier must use the SAME parent_actionable rubric the
    parser prompt uses, so parse-time and backfill can't drift."""
    import web_server
    from todo_promotion import PARENT_ACTIONABLE_RUBRIC
    captured = {}

    class _FakeBlock:
        type = 'text'
        text = '[1]'

    class _FakeResp:
        content = [_FakeBlock()]

    class _FakeMessages:
        def create(self, **kw):
            captured['prompt'] = kw['messages'][0]['content']
            return _FakeResp()

    class _FakeClient:
        def __init__(self, *a, **k):
            self.messages = _FakeMessages()

    # Stub the SEAM the code actually builds through. This used to patch
    # anthropic.Anthropic directly; after the 2026-08-30 vendor failover
    # every call site goes through llm_client.make_client, and a test
    # pinned to the old constructor was asserting about a client the
    # product no longer builds.
    import llm_client
    orig = llm_client.make_client
    llm_client.make_client = lambda *a, **k: _FakeClient()
    os.environ['ANTHROPIC_API_KEY'] = 'test-key'
    try:
        web_server._todo_actionable_classify_batch(
            [{'title': 'Register', 'source_subject': 'x'}])
    finally:
        llm_client.make_client = orig
    assert PARENT_ACTIONABLE_RUBRIC in captured['prompt']
