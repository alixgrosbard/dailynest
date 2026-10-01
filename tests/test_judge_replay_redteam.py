"""RED-TEAM regression suite for /admin/judge/replay-hidden-actions.

Authored by the two independent adversarial reviews of 2026-08-03 and folded in
permanently — these are the attacks that FOUND a real defect and the attacks
that proved the write path, so they belong in the suite, not in a scratchpad.

The defect they found: an un-hide is a ONE-WAY DOOR. unhide_judge_replay_actions
stamps user_unhidden_at, and mark_action_hidden (database.py:9546) then refuses
EVERY future machine hide on that row — any reason, for the row's life. So any
path that turns a non-verdict into a keep permanently resurrects junk.

Two doors led there, and the first fix only closed one:
  * the EXCEPTION door (closed in the first cut), and
  * the PARSE door — judgment_layer.parse_judge_response fail-opens to
    relevance='show' WITHOUT raising on an unusable response. That default is
    right on the live path (never silently drop a real item) and inverted here.

Not exotic: judgment_layer.py sets max_tokens=700 and the schema carries a
`reasoning` field, so a verbose verdict TRUNCATES into a perfectly valid API
response that parses to "show". Overload bodies and refusals do the same. On a
partial degradation `drop` stays non-zero, so the aggregate looks normal — the
fingerprint is a row reporting verdict="show" with reasoning="".
"""
import json
import os
import re
import sqlite3
from tests.neutral_db import connect_path as neutral_connect_path
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from tests.test_admin_judge_replay_hidden_actions import (  # noqa: F401
    admin_key, db_path, seeded_db, fake_judge, client, _state, _poll,
    UID, UID2, POPULATION, DROP_IDS)


# ============================ THE PARSE DOOR ============================
# Every payload below is a NON-RAISING bad model response — the case the
# builder's own fake judge never produced, which is why it went unexercised.

BAD_RESPONSES = {
    'truncated':  '{"relevance": "drop", "audience": "parent", "kids": [], "reas',
    'empty':      '',
    'whitespace': '   \n  ',
    'prose':      "I'm sorry, I can't help with that request.",
    'refusal':    '{"error": "overloaded"}',
    'null_rel':   '{"relevance": null, "audience": "parent"}',
    'typo_rel':   '{"relevance": "DROP_ITEM", "audience": "parent"}',
    'json_list':  '[{"relevance": "drop"}]',
    'no_rel_key': '{"audience": "parent", "kids": []}',
}


@pytest.fixture(params=sorted(BAD_RESPONSES))
def bad_judge(request, monkeypatch, db_path):
    """Every JUNK row gets a bad-but-NON-RAISING model response."""
    import judgment_layer
    payload = BAD_RESPONSES[request.param]

    def _fake(client, model, user_message, caller, user_id=None, kids=None):
        m = re.search(r'^  title: (.*)$', user_message, re.MULTILINE)
        title = m.group(1) if m else ''
        if 'JUNK' in title:
            return payload            # <-- no exception raised
        if 'BOOM' in title:
            raise RuntimeError('simulated API failure')
        return ('{"relevance": "show", "audience": "kid", "kids": [], '
                '"self_sufficient": true, "reasoning": "real kid task"}')

    monkeypatch.setattr(judgment_layer, '_judge_model_text', _fake)
    return request.param


@pytest.fixture
def bad_client(seeded_db, admin_key, bad_judge, monkeypatch):
    import importlib
    import web_server
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key-never-used')
    monkeypatch.setenv('JUDGE_RELEVANCE_RAILS_ENABLED', '1')
    monkeypatch.delenv('JUDGE_VERDICT_CACHE_ENABLED', raising=False)
    monkeypatch.delenv('JUDGE_HAIKU_SHADOW_ENABLED', raising=False)
    monkeypatch.delenv('TEST_MID_DISMISS', raising=False)
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def test_bad_nonraising_response_does_not_unhide_junk(
        bad_client, admin_key, seeded_db, bad_judge):
    """THE regression. Before the guard, a truncated 'drop' response reported
    keep=8 drop=0 errors=0 and un-hid both JUNK rows."""
    db_path, uid = seeded_db
    body = _poll(bad_client, admin_key,
                 f'/admin/judge/replay-hidden-actions?key={admin_key}'
                 f'&user=parent@x.com&execute=1')
    for jid in DROP_IDS:
        st = _state(db_path, jid)
        assert st['hidden_at'] is not None, (
            f"JUNK row {jid} was UN-HIDDEN on a {bad_judge} model response")
        assert st['user_unhidden_at'] is None, (
            f"JUNK row {jid} was permanently immunised on a {bad_judge} "
            f"response (one-way door)")
    # ...and it is COUNTED, not silently swallowed.
    by_id = {r['id']: r for r in body['rows']}
    for jid in DROP_IDS:
        assert by_id[jid]['verdict'] == 'error', bad_judge
    assert body['errors'] >= len(DROP_IDS), bad_judge


def test_membership_check_is_what_rejects_valid_json_non_verdicts():
    """A JSON-shape check alone is not enough: these two parse cleanly as
    objects. Only testing relevance against judgment_layer.RELEVANCE stops
    them."""
    import web_server
    for payload in ('{"error": "overloaded"}', '{"relevance": null}'):
        assert json.loads(payload)                      # valid JSON object
        assert web_server._replay_strict_verdict(payload, []) is None, payload


def test_guard_validates_against_the_shared_relevance_tuple():
    """Pins the source of truth: the guard must not carry its own copy of the
    valid verdicts, or the two drift."""
    import judgment_layer
    import web_server
    for rel in judgment_layer.RELEVANCE:
        v = web_server._replay_strict_verdict(
            '{"relevance": "%s", "audience": "kid", "kids": [], '
            '"self_sufficient": true}' % rel, [])
        assert v is not None and v['relevance'] == rel


# ======================= DRY-RUN PURITY (byte-level) =======================

def _snap(db_path):
    """Full state of every row that could possibly be written."""
    conn = neutral_connect_path(db_path)
    conn.row_factory = sqlite3.Row
    a = [dict(r) for r in conn.execute(
        "SELECT item_id,hidden_at,hidden_reason,dismissed_at,done,"
        "user_unhidden_at FROM action_items ORDER BY item_id")]
    e = [dict(r) for r in conn.execute(
        "SELECT event_id,hidden_at,hidden_reason FROM pending_events "
        "ORDER BY event_id")]
    conn.close()
    return json.dumps({'a': a, 'e': e}, default=str, sort_keys=True)


def test_dry_run_writes_absolutely_nothing(client, admin_key, seeded_db):
    db_path, uid = seeded_db
    before = _snap(db_path)
    body = _poll(client, admin_key,
                 f'/admin/judge/replay-hidden-actions?key={admin_key}')
    assert _snap(db_path) == before, 'DRY RUN MUTATED STATE'
    assert 'unhide_result' not in body


# ========================= WRITE-GUARD ATTACKS =========================

def test_cannot_unhide_another_users_row(seeded_db):
    """Another user's in-population row, claimed under UID."""
    db_path, uid = seeded_db
    from database import Database
    res = Database(db_path).unhide_judge_replay_actions(
        [{'id': 'other-u', 'user_id': UID, 'title': 'x'}])
    assert _state(db_path, 'other-u')['hidden_at'] is not None, \
        'CROSS-USER UN-HIDE'
    assert res['unhidden'] == 0


def test_cannot_unhide_dismissed_done_or_wrong_reason(seeded_db):
    db_path, uid = seeded_db
    from database import Database
    res = Database(db_path).unhide_judge_replay_actions([
        {'id': 'x-dismissed', 'user_id': UID}, {'id': 'x-done', 'user_id': UID},
        {'id': 'x-mkt', 'user_id': UID}, {'id': 'x-rematch', 'user_id': UID},
        {'id': 'x-visible', 'user_id': UID},
    ])
    for iid in ('x-dismissed', 'x-done', 'x-mkt', 'x-rematch'):
        assert _state(db_path, iid)['hidden_at'] is not None, f'{iid} UN-HIDDEN'
    assert res['unhidden'] == 0


def test_chunk_boundary_dismissal_still_guarded(seeded_db):
    """250 targets (2 chunks); a row in the SECOND chunk is dismissed after the
    call list is built. It must not be un-hidden."""
    db_path, uid = seeded_db
    from database import Database
    db = Database(db_path)
    ids = []
    with db._connection() as conn:
        for i in range(250):
            iid = f'bulk{i:03d}'
            conn.execute(
                """INSERT INTO action_items (item_id,user_id,task,child_name,
                   deadline,hidden_at,hidden_reason,dismissed_at,done)
                   VALUES (?,?,?,?,?,?,'judge_relevance',NULL,0)""",
                (iid, UID, f'Return form {i}', 'Sawyer', '2099-01-01',
                 '2026-07-01 00:00:00'))
            ids.append(iid)
        # the dismissal lands on a SECOND-chunk row before the write
        conn.execute("UPDATE action_items SET dismissed_at='2026-08-03' "
                     "WHERE item_id='bulk210'")
        conn.commit()
    res = db.unhide_judge_replay_actions(
        [{'id': i, 'user_id': UID} for i in ids], chunk=200)
    assert _state(db_path, 'bulk210')['hidden_at'] is not None, \
        'CHUNK-BOUNDARY DISMISSED ROW UN-HIDDEN'
    assert res['unhidden'] == 249
    assert res['skipped_dismissed'] == 1


def test_null_done_row_is_inside_the_population_and_recoverable(seeded_db):
    """INVERTED from the reviewer's original probe, which asserted the buggy
    behaviour it was documenting. `done` is nullable (schema default 0 does not
    stop an explicit NULL) and both render queries treat NULL as not-done
    (get_open_decisions / get_open_action_items). So a hidden done-IS-NULL row
    WOULD render if un-hidden — and under a bare `done = 0` predicate it was
    invisible to the population SELECT and the COUNT, i.e. hidden forever while
    the remaining-count reported zero of them. Population, count and write
    guard now all use (done IS NULL OR done = 0)."""
    db_path, uid = seeded_db
    from database import Database
    db = Database(db_path)
    pop = [r['id'] for r in db.get_hidden_judge_relevance_actions(user_id=UID)]
    assert 'nulldone' in pop
    assert db.count_hidden_judge_relevance_actions(user_id=UID) == len(pop)
    res = db.unhide_judge_replay_actions([{'id': 'nulldone', 'user_id': UID}])
    assert res['unhidden'] == 1
    assert _state(db_path, 'nulldone')['hidden_at'] is None
    # done = 1 is still refused — that is the guard that matters.
    assert db.unhide_judge_replay_actions(
        [{'id': 'x-done', 'user_id': UID}])['skipped_done'] == 1


# ===================== MID-RUN RAILS FLIP (reporting) =====================

def test_rails_state_is_captured_at_job_start(client, admin_key, monkeypatch):
    """active_judge_prompt() resolves per call inside the thread, so reading
    the flag at the END would label the run with a state that did not hold for
    the rows it judged."""
    body = _poll(client, admin_key,
                 f'/admin/judge/replay-hidden-actions?key={admin_key}'
                 f'&user=parent@x.com')
    assert body['rails_enabled'] is True
    assert body['prompt_version']
    import judgment_layer
    monkeypatch.setenv('JUDGE_RELEVANCE_RAILS_ENABLED', '1')
    assert judgment_layer.relevance_rails_enabled() is True
