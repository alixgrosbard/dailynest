"""A/B GATE INSTRUMENTATION for /admin/judge/dry-run-live (2026-08-03).

The item-1 rails gate is an A/B over this endpoint, and as first written it
structurally could not see the population it exists to authorize:

  * both item queries carry `hidden_at IS NULL`, so the still-hidden
    `judge_relevance` rows the rails were written to RESCUE were invisible;
  * selection is `ORDER BY created_at DESC LIMIT ?` and an env save + a deploy
    sit between the arms, so new mail pushes older rows out and the arm-to-arm
    diff mixes the rails effect with sample drift;
  * `maybe_real_dropped` fires on ANY kid label, and a large minority of labels
    are `inferred` guesses, so it partly measures our own attribution error;
  * the rails also move `audience`, which blanks attribution — the rails flip is
    ALSO the unlabel flip, and a relevance-only diff cannot see it.

Four read-only additions close those: `&include_hidden=1` (SEPARATE cohort),
`&ids=` (pinned replay + join-loss reporting), per-row `attribution_evidence` /
`participant_reason`, and countable audience/name-loss transitions.

WHAT THIS FILE PINS, in order of importance:
  1. DEFAULT (no new params) walks exactly the rows it always walked, feeds the
     judge exactly the input it always fed it, and reports the original
     aggregate values unchanged. The new params are opt-in.
  2. The hidden cohort is NEVER merged into the live totals — the live
     aggregate under `&include_hidden=1` is byte-equal to the default run's.
  3. `&ids=` walks exactly the given ids and reports the ones it could not
     find (that count IS this arm's join loss).
  4. Enrichment is correct per evidence value, and grounded-vs-guessed splits
     the contaminated `maybe_real_dropped` oracle.
  5. Auth fails closed, and the read-only params refuse to combine with the
     write path.

The judge itself is faked (deterministic verdict per title). A prompt cannot be
unit-tested; what is testable is the plumbing around it, which is what the gate
reads.
"""
import copy
import json
import os
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SHOW_KID = {
    'relevance': 'show', 'audience': 'kid', 'attribution_kids': ['Eleanor'],
    'attribution_blank': False, 'privacy_sensitive': False,
    'privacy_shared_label': '', 'self_sufficient': True, '_enriched': True,
    'reasoning': 'kid content'}
SHOW_PARENT_BLANK = {
    'relevance': 'show', 'audience': 'parent', 'attribution_kids': [],
    'attribution_blank': True, 'privacy_sensitive': False,
    'privacy_shared_label': '', 'self_sufficient': True, '_enriched': False,
    'reasoning': 'parent is the audience'}
DROP = {
    'relevance': 'drop', 'audience': 'adult', 'attribution_kids': [],
    'attribution_blank': True, 'privacy_sensitive': False,
    'privacy_shared_label': '', 'self_sufficient': True, '_enriched': False,
    'reasoning': 'adult / marketing'}

# title fragment -> verdict
VERDICTS = [
    ('Mayoral Candidate', DROP),
    ('Junior Camper Cookout', DROP),
    ('rooftop bar membership', DROP),
    ('Rooftop Bar & Grille', DROP),
    ('PTA Budget Meeting', SHOW_PARENT_BLANK),
    ('Swim Practice', SHOW_PARENT_BLANK),
]


@pytest.fixture
def admin_key(monkeypatch):
    key = 'test-admin-key-dryrun-gate'
    monkeypatch.setenv('ADMIN_KEY', key)
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-test-not-used')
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


@pytest.fixture
def seeded_db(db_path):
    from database import Database
    db = Database(db_path)
    uid = 'uid-gate'
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO users (id, email, google_id, timezone, is_active) "
            "VALUES (?,?,?,?,1)", (uid, 'parent@x.com', 'g', 'America/New_York'))
        for kid_id, nm, school, camp in (
                ('k1', 'Eleanor', 'ECFS Fieldston Lower', ''),
                ('k2', 'Sawyer', '', 'Riverside Day Camp')):
            cur.execute(
                "INSERT INTO children (id, user_id, name, school, camp) "
                "VALUES (?,?,?,?,?)", (kid_id, uid, nm, school, camp))
        conn.commit()

    def _ev(eid, title, child, sender, evidence, created, start='2026-12-08',
            hidden_at=None, hidden_reason=None, dismissed=None):
        with db._connection() as conn:
            conn.execute(
                """INSERT INTO pending_events
                   (event_id, user_id, title, description, child_name,
                    source_sender, source_subject, start_time, created_at,
                    attribution_evidence, hidden_at, hidden_reason,
                    dismissed_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (eid, uid, title, title + ' details', child, sender,
                 'subj ' + title, start, created, evidence, hidden_at,
                 hidden_reason, dismissed))
            conn.commit()

    def _ac(iid, task, child, evidence, created, deadline='2026-12-08',
            done=0, hidden_at=None, hidden_reason=None, dismissed=None):
        with db._connection() as conn:
            conn.execute(
                """INSERT INTO action_items
                   (item_id, user_id, task, child_name, deadline,
                    source_subject, created_at, attribution_evidence, done,
                    hidden_at, hidden_reason, dismissed_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (iid, uid, task, child, deadline, 'subj ' + task, created,
                 evidence, done, hidden_at, hidden_reason, dismissed))
            conn.commit()

    # ---- LIVE cohort (newest first by created_at) ----
    _ev('e1', 'Fall After School Classes Begin at ECFS Fieldston Lower',
        'Eleanor', 'afterschool@ecfs.org', 'named_in_source',
        '2026-08-01 10:00:00')
    _ev('e2', 'Meet Susan Skerritt Mayoral Candidate', 'Eleanor',
        'campaign@skerrittformayor.com', 'inferred', '2026-08-01 09:00:00')
    _ev('e3', 'Junior Camper Cookout', 'Sawyer', 'news@riversidedaycamp.org',
        'enrolled_program', '2026-08-01 08:00:00')
    _ev('e4', 'PTA Budget Meeting', 'Family', 'pta@ecfs.org', None,
        '2026-08-01 07:00:00')
    _ev('e5', 'Swim Practice', 'Eleanor', 'coach@swim.org', 'named_in_source',
        '2026-08-01 06:00:00')
    _ac('a1', 'Sign Sawyer up for the camp bus', 'Sawyer', 'user_binding',
        '2026-08-01 10:00:00')
    _ac('a2', 'Renew your rooftop bar membership', 'Family', None,
        '2026-08-01 09:00:00', deadline=None)

    # ---- HIDDEN judge_relevance cohort (the rows the rails exist to rescue) --
    _ev('h1', 'Cheers and Tears - Last Day of Camp (Week 8 End)', 'Sawyer',
        'news@riversidedaycamp.org', 'enrolled_program', '2026-07-20 10:00:00',
        hidden_at='2026-07-20 12:00:00', hidden_reason='judge_relevance')
    _ev('h2', "Raebo's Rooftop Bar & Grille Summerfest", 'Family',
        'events@raebos.com', None, '2026-07-20 09:00:00',
        hidden_at='2026-07-20 12:00:00', hidden_reason='judge_relevance')
    _ac('h3', 'Bring a towel to camp Friday', 'Sawyer', 'enrolled_program',
        '2026-07-20 10:00:00', hidden_at='2026-07-20 12:00:00',
        hidden_reason='judge_relevance')

    # ---- MUST NEVER BE WALKED by either cohort ----
    _ev('x-mkt', 'Camper Cookout Marketing Blast', 'Sawyer',
        'news@riversidedaycamp.org', None, '2026-07-20 08:00:00',
        hidden_at='2026-07-20 12:00:00', hidden_reason='marketing_sender')
    _ev('x-dismissed', 'Dismissed Cookout', 'Sawyer',
        'news@riversidedaycamp.org', None, '2026-07-20 07:00:00',
        hidden_at='2026-07-20 12:00:00', hidden_reason='judge_relevance',
        dismissed='2026-07-21 00:00:00')
    _ac('x-done', 'Completed camp form', 'Sawyer', None,
        '2026-07-20 07:00:00', done=1, hidden_at='2026-07-20 12:00:00',
        hidden_reason='judge_relevance')
    _ev('x-live-dismissed', 'Dismissed live row', 'Sawyer', 's@x.org', None,
        '2026-08-01 05:00:00', dismissed='2026-08-02 00:00:00')
    return db_path, uid


LIVE_KEYS = ['event:e1', 'event:e2', 'event:e3', 'event:e4', 'event:e5',
             'action:a1', 'action:a2']
HIDDEN_KEYS = ['event:h1', 'event:h2', 'action:h3']


@pytest.fixture
def client(seeded_db, admin_key, monkeypatch):
    """Reloaded app + a FAKE judge. Records every entity dict it is handed so
    the tests can prove the judge's input did not widen."""
    import importlib
    import judgment_layer
    import web_server

    calls = []

    def _fake(entity, kids, client_, model, source_fetcher=None, **kw):
        calls.append(copy.deepcopy(entity))
        title = entity.get('title') or ''
        for frag, verdict in VERDICTS:
            if frag.lower() in title.lower():
                return dict(verdict)
        return dict(SHOW_KID)

    monkeypatch.setattr(judgment_layer, 'judge_entity_enriched', _fake)
    monkeypatch.chdir(REPO)
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True
    c = web_server.app.test_client()
    c._judge_calls = calls
    return c


def _run(client, admin_key, extra='', target='&user=parent@x.com'):
    url = f'/admin/judge/dry-run-live?key={admin_key}{target}{extra}'
    r = client.get(url)
    assert r.status_code == 202, r.data
    token = json.loads(r.data)['job']
    for _ in range(300):
        p = client.get(f'/admin/judge/dry-run-live?key={admin_key}&job={token}')
        assert p.status_code == 200
        body = json.loads(p.data)
        if body.get('status') != 'running':
            assert body.get('status') == 'done', body
            return body
        time.sleep(0.02)
    raise AssertionError('job never finished')


def _keys(results):
    return [r['key'] for r in results]


def _states(db_path):
    from database import Database
    db = Database(db_path)
    out = {}
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        for r in conn.execute(
                "SELECT event_id AS i, hidden_at, hidden_reason "
                "FROM pending_events"):
            out['event:' + r['i']] = (r['hidden_at'], r['hidden_reason'])
        for r in conn.execute(
                "SELECT item_id AS i, hidden_at, hidden_reason "
                "FROM action_items"):
            out['action:' + r['i']] = (r['hidden_at'], r['hidden_reason'])
    return out


# ------------------------------------------------------------------ auth

def test_404_without_key(client):
    assert client.get('/admin/judge/dry-run-live').status_code == 404


def test_404_wrong_key(client):
    assert client.get(
        '/admin/judge/dry-run-live?key=wrong&user=parent@x.com'
    ).status_code == 404


def test_404_when_admin_key_unset(client, monkeypatch):
    """Fail CLOSED: an unset ADMIN_KEY must not make an empty key valid."""
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    assert client.get(
        '/admin/judge/dry-run-live?key=&user=parent@x.com').status_code == 404
    assert client.get(
        '/admin/judge/dry-run-live?user=parent@x.com').status_code == 404


def test_new_params_refuse_to_combine_with_execute(client, admin_key):
    for extra in ('&include_hidden=1', '&ids=event:e1'):
        r = client.get('/admin/judge/dry-run-live?key=' + admin_key +
                       '&user=parent@x.com&execute=1' + extra)
        assert r.status_code == 400, extra
        assert 'read-only' in json.loads(r.data)['error']


def test_execute_with_empty_ids_still_400s(client, admin_key, seeded_db):
    """The refusal keys on the param's PRESENCE, not its parse result. An
    operator whose `&ids=$IDS` shell variable expanded EMPTY must get a 400,
    not a silent fall-through to the original unpinned selection running a
    fleet-shaped retroactive hide sweep. Every empty-shaped spelling refuses,
    and the DB is untouched afterward."""
    db_path, _ = seeded_db
    before = _states(db_path)
    for extra in ('&ids=', '&ids=,,,', '&ids=%20', '&ids=+',
                  '&ids=%20,%20', '&include_hidden=0&ids='):
        r = client.get('/admin/judge/dry-run-live?key=' + admin_key +
                       '&user=parent@x.com&execute=1' + extra)
        assert r.status_code == 400, extra
        assert 'read-only' in json.loads(r.data)['error']
    assert _states(db_path) == before


def test_layer2_guard_alone_never_writes_a_hidden_cohort_row():
    """The layer that actually holds the line when the route-level 400 is
    bypassed (or later regressed) is `_judge_sweep_may_write` — pin it alone.
    Only exactly (execute, live, drop) is writable; a hidden-cohort row is
    refused whatever the verdict, and so is any non-drop or non-execute."""
    import web_server
    g = web_server._judge_sweep_may_write
    # The ONE writable combination.
    assert g(True, 'live', 'drop') is True
    # A hidden-cohort row is never writable, whatever the verdict says.
    for rel in ('drop', 'show', 'compress', '', None):
        assert g(True, 'hidden', rel) is False, rel
    # Fail-closed on anything that is not exactly the live cohort.
    for cohort in ('', None, 'LIVE', 'live ', 'pinned', 'unknown'):
        assert g(True, cohort, 'drop') is False, cohort
    # Non-drop verdicts and non-execute runs never write.
    for rel in ('show', 'compress', '', None):
        assert g(True, 'live', rel) is False, rel
    for ex in (False, 0, '', None):
        assert g(ex, 'live', 'drop') is False, ex


def test_execute_run_writes_live_drops_only_and_never_the_hidden_rows(
        client, admin_key, seeded_db):
    """End-to-end pin on the selection layer: a real &execute=1 run (no new
    params — the only combination the route permits) hides the clean live
    drop and leaves every hidden-population row byte-identical: hidden_at and
    hidden_reason unchanged on h1/h2/h3, the marketing_sender hide, and the
    dismissed/done rows."""
    db_path, _ = seeded_db
    before = _states(db_path)
    body = _run(client, admin_key, '&execute=1')
    after = _states(db_path)
    # a2 is the only clean junk drop (no kid label, no date) -> hidden.
    assert after['action:a2'][1] == 'judge_relevance'
    assert after['action:a2'][0] is not None
    assert body['aggregate']['hidden'] == 1
    # kid-labeled drops are spared by the maybe_real guard (unchanged rows).
    for k in ('event:e2', 'event:e3'):
        assert after[k] == before[k], k
    # THE point: every row of the hidden population is untouched.
    for k in ('event:h1', 'event:h2', 'action:h3', 'event:x-mkt',
              'event:x-dismissed', 'action:x-done'):
        assert after[k] == before[k], k


# --------------------------------------------- default = unchanged behavior

def test_default_walks_exactly_the_live_rows_in_the_original_order(
        client, admin_key):
    body = _run(client, admin_key)
    pu = body['per_user'][0]
    # events (newest first) then actions (newest first) — unchanged.
    assert _keys(pu['results']) == LIVE_KEYS


def test_default_omits_every_new_top_level_key(client, admin_key):
    body = _run(client, admin_key)
    for k in ('hidden_aggregate', 'ids_walked_hidden', 'hidden_note', 'pinned'):
        assert k not in body, k
    assert 'hidden_cohort' not in body['per_user'][0]


def test_default_aggregate_values_unchanged(client, admin_key):
    """The original aggregate keys keep their original meanings and values."""
    agg = _run(client, admin_key)['aggregate']
    assert agg['items'] == 7
    assert agg['show'] == 4            # e1, e4, e5, a1
    assert agg['drop'] == 3            # e2, e3, a2
    assert agg['compress'] == 0
    assert agg['blank'] == 5           # e4, e5 + the three drops
    assert agg['sensitive'] == 0
    assert agg['enriched'] == 2        # e1, a1
    # e2 (kid label) + e3 (kid label); a2 has no kid and no date.
    assert agg['maybe_real_dropped'] == 2
    # read-only run: every EXECUTE counter stays zero
    for k in ('hidden', 'skipped_maybe_real', 'hide_errors', 'hide_noop'):
        assert agg[k] == 0


def test_default_judge_input_is_unchanged(client, admin_key):
    """The judge's input must not widen. Actions still carry NO sender (the
    action query deliberately does not select one), and the entity dict still
    has exactly the five original fields — `attribution_evidence` is read for
    REPORTING and never fed to the model, so verdicts cannot move."""
    _run(client, admin_key)
    by_title = {c['title']: c for c in client._judge_calls}
    assert set(by_title['Swim Practice']) == {
        'title', 'sender', 'subject', 'excerpt', 'date'}
    assert by_title['Swim Practice']['sender'] == 'coach@swim.org'
    assert by_title['Sign Sawyer up for the camp bus']['sender'] == ''


def test_read_only_run_writes_nothing(client, admin_key, seeded_db):
    db_path, _ = seeded_db
    before = _states(db_path)
    _run(client, admin_key, '&include_hidden=1')
    assert _states(db_path) == before


# ----------------------------------------------- &include_hidden=1 cohort

def test_include_hidden_reports_hidden_rows_in_a_separate_bucket(
        client, admin_key):
    body = _run(client, admin_key, '&include_hidden=1')
    pu = body['per_user'][0]
    assert _keys(pu['results']) == LIVE_KEYS          # live list untouched
    assert _keys(pu['hidden_cohort']['results']) == HIDDEN_KEYS
    assert body['ids_walked'] == LIVE_KEYS
    assert body['ids_walked_hidden'] == HIDDEN_KEYS
    assert all(r['cohort'] == 'hidden'
               for r in pu['hidden_cohort']['results'])


def test_include_hidden_never_merges_into_the_live_totals(client, admin_key):
    """THE load-bearing property: the headline numbers must mean the same thing
    with the flag on as with it off."""
    base = _run(client, admin_key)
    with_hidden = _run(client, admin_key, '&include_hidden=1')
    assert with_hidden['aggregate'] == base['aggregate']
    assert (with_hidden['per_user'][0]['items_judged']
            == base['per_user'][0]['items_judged'] == 7)
    assert with_hidden['per_user'][0]['drop'] == base['per_user'][0]['drop']


def test_hidden_aggregate_is_the_rescue_number(client, admin_key):
    agg = _run(client, admin_key, '&include_hidden=1')['hidden_aggregate']
    assert agg['items'] == 3
    assert agg['show'] == 2      # h1 + h3 would be rescued
    assert agg['drop'] == 1      # h2 stays a correct drop
    pu = _run(client, admin_key,
              '&include_hidden=1')['per_user'][0]['hidden_cohort']
    assert (pu['items_judged'], pu['show'], pu['drop']) == (3, 2, 1)


def test_include_hidden_respects_every_exclusion(client, admin_key):
    """marketing_sender hides, dismissals and completed rows are NOT the
    judge_relevance population and must not be walked."""
    body = _run(client, admin_key, '&include_hidden=1')
    walked = set(body['ids_walked']) | set(body['ids_walked_hidden'])
    for k in ('event:x-mkt', 'event:x-dismissed', 'action:x-done',
              'event:x-live-dismissed'):
        assert k not in walked, k


def test_all_scope_widens_user_selection_only_under_include_hidden(
        client, admin_key, seeded_db):
    """&all= / &sample= pick users by LIVE item count. A user whose hidden
    judge_relevance rows are the entire reason to look at her would otherwise be
    dropped from the fleet run that is supposed to size them."""
    db_path, _ = seeded_db
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, is_active) "
            "VALUES ('uid-hidden-only','hiddenonly@x.com','g3',1)")
        conn.execute(
            "INSERT INTO pending_events (event_id, user_id, title, start_time,"
            " created_at, hidden_at, hidden_reason) VALUES "
            "('ho1','uid-hidden-only','Camp bus schedule','2026-12-08',"
            "'2026-07-20 10:00:00','2026-07-20 12:00:00','judge_relevance')")
        conn.commit()
    plain = _run(client, admin_key, target='&all=1')
    assert 'hiddenonly@x.com' not in [u['user'] for u in plain['per_user']]
    wide = _run(client, admin_key, '&include_hidden=1', target='&all=1')
    users = [u['user'] for u in wide['per_user']]
    assert 'hiddenonly@x.com' in users and 'parent@x.com' in users
    ho = [u for u in wide['per_user'] if u['user'] == 'hiddenonly@x.com'][0]
    assert ho['items_judged'] == 0                      # no live rows
    assert _keys(ho['hidden_cohort']['results']) == ['event:ho1']


# ------------------------------------------------------- &ids= pinned replay

def test_ids_walks_exactly_the_given_rows(client, admin_key):
    body = _run(client, admin_key, '&ids=event:e5,action:a1,event:e2')
    assert set(body['ids_walked']) == {'event:e5', 'action:a1', 'event:e2'}
    assert body['pinned']['requested'] == 3
    assert body['pinned']['found'] == 3
    assert body['pinned']['not_found'] == []
    assert body['pinned']['not_found_pct'] == 0.0


def test_ids_accepts_bare_ids_and_dedupes(client, admin_key):
    body = _run(client, admin_key, '&ids=e5,e5,a1')
    assert set(body['ids_walked']) == {'event:e5', 'action:a1'}
    assert body['pinned']['requested'] == 2
    assert body['pinned']['found'] == 2


def test_ids_reports_the_ones_it_could_not_find_as_join_loss(
        client, admin_key):
    body = _run(client, admin_key, '&ids=event:e5,event:nope,action:gone,e2')
    assert set(body['ids_walked']) == {'event:e5', 'event:e2'}
    assert set(body['pinned']['not_found']) == {'event:nope', 'action:gone'}
    assert body['pinned']['not_found_count'] == 2
    assert body['pinned']['not_found_pct'] == 50.0


def test_ids_ignores_limit_and_the_newest_first_window(client, admin_key):
    """The whole point: the oldest row in the sample is still walked even with
    a limit that would have excluded it."""
    body = _run(client, admin_key, '&ids=action:a2&limit=1')
    assert body['ids_walked'] == ['action:a2']


def test_ids_does_not_reach_hidden_rows_unless_asked(client, admin_key):
    body = _run(client, admin_key, '&ids=event:h1,event:e5')
    assert body['ids_walked'] == ['event:e5']
    assert body['pinned']['not_found'] == ['event:h1']
    both = _run(client, admin_key, '&ids=event:h1,event:e5&include_hidden=1')
    assert both['ids_walked'] == ['event:e5']
    assert both['ids_walked_hidden'] == ['event:h1']
    assert both['pinned']['not_found'] == []


def test_ids_cannot_reach_another_users_rows(client, admin_key, seeded_db):
    """Pinned ids are scoped to the target user — a foreign id matches nothing
    and is reported as not found, never judged."""
    db_path, _ = seeded_db
    from database import Database
    db = Database(db_path)
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, is_active) "
            "VALUES ('uid-other','other@x.com','g2',1)")
        conn.execute(
            "INSERT INTO pending_events (event_id, user_id, title, start_time,"
            " created_at) VALUES ('o1','uid-other','Other kid party',"
            "'2026-12-08','2026-08-01 10:00:00')")
        conn.commit()
    body = _run(client, admin_key, '&ids=event:o1,event:e5')
    assert body['ids_walked'] == ['event:e5']
    assert body['pinned']['not_found'] == ['event:o1']


# ------------------------------------------------------- per-row enrichment

def test_every_row_carries_the_enrichment_fields(client, admin_key):
    body = _run(client, admin_key, '&include_hidden=1')
    pu = body['per_user'][0]
    for r in pu['results'] + pu['hidden_cohort']['results']:
        for f in ('key', 'cohort', 'attribution_evidence',
                  'attribution_grounded', 'participant_reason', 'name_lost'):
            assert f in r, (r['key'], f)
        assert r['id']                       # the original join field stays


def test_attribution_evidence_passthrough_and_grounding(client, admin_key):
    rows = {r['key']: r for r in _run(client, admin_key)['per_user'][0]['results']}
    # evidenced kid labels -> grounded
    assert rows['event:e1']['attribution_evidence'] == 'named_in_source'
    assert rows['event:e1']['attribution_grounded'] is True
    assert rows['event:e3']['attribution_evidence'] == 'enrolled_program'
    assert rows['event:e3']['attribution_grounded'] is True
    assert rows['action:a1']['attribution_evidence'] == 'user_binding'
    assert rows['action:a1']['attribution_grounded'] is True
    # a GUESS is not grounded
    assert rows['event:e2']['attribution_evidence'] == 'inferred'
    assert rows['event:e2']['attribution_grounded'] is False
    # NULL (legacy row) is not grounded
    assert rows['event:e4']['attribution_evidence'] is None
    assert rows['event:e4']['attribution_grounded'] is False
    # no kid label at all -> not grounded whatever the column says
    assert rows['action:a2']['attribution_grounded'] is False


def test_grounded_split_decontaminates_the_maybe_real_oracle(
        client, admin_key):
    """`maybe_real_dropped` fires on ANY kid label. e2 is an adult fundraiser
    wearing a GUESSED kid name; e3 is a camp cookout with an EVIDENCED one.
    Only the second is an independent signal that a real obligation was
    dropped, and only the second is on the hand-inspection floor."""
    agg = _run(client, admin_key)['aggregate']
    assert agg['maybe_real_dropped'] == 2
    assert agg['maybe_real_dropped_grounded'] == 1     # e3
    assert agg['maybe_real_dropped_guessed'] == 1      # e2
    assert agg['drop_grounded_kid'] == 1               # the inspection floor


def test_participant_reason_reports_the_deterministic_floor_signal(
        client, admin_key):
    rows = {r['key']: r for r in _run(client, admin_key)['per_user'][0]['results']}
    # a registered kid on the row is the strongest signal
    assert rows['event:e1']['participant_reason'] == 'attributed_kid'
    assert rows['action:a1']['participant_reason'] == 'attributed_kid'
    # adult junk carries no participation signal at all
    assert rows['action:a2']['participant_reason'] == ''
    # every value is a string, never None (the gate groups on it)
    assert all(isinstance(r['participant_reason'], str) for r in rows.values())


def test_participant_reason_is_computed_for_hidden_rows_too(
        client, admin_key):
    hid = {r['key']: r for r in _run(
        client, admin_key,
        '&include_hidden=1')['per_user'][0]['hidden_cohort']['results']}
    assert hid['event:h1']['participant_reason'] == 'attributed_kid'
    assert hid['action:h3']['participant_reason'] == 'attributed_kid'
    assert hid['event:h2']['participant_reason'] == ''


# ------------------------------------------- audience / name-loss transitions

def test_name_loss_is_countable_per_row_and_in_the_aggregate(
        client, admin_key):
    """Rail 3 moves `audience`; a parent/adult audience blanks attribution; and
    ADULT_GUESS_UNLABEL is chained to the rails flag. So a row can SHOW in both
    arms and still lose its kid name at flip time. e5 is that row."""
    body = _run(client, admin_key)
    rows = {r['key']: r for r in body['per_user'][0]['results']}
    assert rows['event:e5']['name_lost'] is True    # had Eleanor, shows blank
    assert rows['event:e1']['name_lost'] is False   # shows, keeps the name
    assert rows['event:e4']['name_lost'] is False   # never had a kid label
    assert rows['event:e2']['name_lost'] is False   # dropped, not shown
    assert body['aggregate']['shown_name_lost'] == 1


def test_audience_transitions_are_countable(client, admin_key):
    agg = _run(client, admin_key)['aggregate']
    # e4 + e5 show with a non-kid audience; diffing this between the arms is
    # the "kid -> parent|adult on a row that shows in both" gate line.
    assert agg['shown_audience_nonkid'] == 2
    assert agg['by_audience'] == {'kid': 2, 'parent': 2, 'adult': 3}
