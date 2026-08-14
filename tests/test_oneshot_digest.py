"""One-shot digest experiment (oneshot_digest.py + /admin/oneshot-preview).

Everything runs offline: the Anthropic client is a mock, emails are injected,
and no Gmail/API call ever happens (the real API is hard-capped as of
2026-08-14 anyway). See docs/ONESHOT_DIGEST_EXPERIMENT.md.
"""

import json
import os
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest


CHILDREN = [
    {'name': 'Jack', 'nicknames': ['Jackie'], 'school': 'PS 87',
     'grade': '1st', 'camp': 'Camp Birchwood', 'activities': ['soccer']},
    {'name': 'Lucie', 'nicknames': [], 'school': 'PS 87', 'grade': 'Pre-K',
     'camp': '', 'activities': []},
]

EMAILS = [
    {'sender': 'PS 87 <news@ps87.org>', 'subject': 'Picture Day',
     'date': 'Mon, 10 Aug 2026 08:00:00 -0400',
     'body': 'Picture day is Friday August 21. Wear uniforms.'},
    {'sender': 'Coach <coach@soccer.org>', 'subject': 'Practice moved',
     'date': 'Tue, 11 Aug 2026 09:00:00 -0400',
     'body': 'Practice moves to 4 PM this week.'},
]


def _mock_client(reply_text):
    """Anthropic client whose messages.create returns a canned reply."""
    client = MagicMock()
    block = MagicMock()
    block.text = reply_text
    resp = MagicMock()
    resp.content = [block]
    resp.usage.input_tokens = 1000
    resp.usage.output_tokens = 200
    client.messages.create.return_value = resp
    return client


def _mock_db(user=None, children=None):
    db = MagicMock()
    db.get_user.return_value = user if user is not None else {
        'id': 'u1', 'email': 'p@example.com', 'display_name': 'Pat Parent'}
    db.get_user_children.return_value = (
        children if children is not None else CHILDREN)
    return db


CANNED_JSON = json.dumps({
    'summary': 'Picture day Friday; soccer practice moved to 4 PM.',
    'events': [
        {'title': 'Picture day — wear uniform', 'date': '2026-08-21',
         'time': '', 'child': 'jack', 'location': 'PS 87',
         'source_subject': 'Picture Day'},
        {'title': 'Soccer practice (moved)', 'date': 'sometime next week',
         'time': '4:00 PM', 'child': 'Jackie', 'location': '',
         'source_subject': 'Practice moved'},
        {'title': 'School potluck', 'date': None, 'time': '',
         'child': 'Spencer', 'location': '', 'source_subject': 'Potluck'},
    ],
    'action_items': [
        {'task': 'Sign permission slip', 'deadline': '2026-08-19',
         'child': 'both', 'urgency': 'HIGH',
         'source_subject': 'Permission slip'},
        {'task': 'Pay camp balance', 'deadline': '08/25/2026',
         'child': 'Lucie', 'urgency': 'not-a-level',
         'source_subject': 'Camp balance'},
    ],
})


# ----------------------------------------------------------- prompt builder

def test_prompt_includes_kids_date_and_rules():
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat Parent'}, CHILDREN, EMAILS, '2026-08-14')
    assert 'Jack' in prompt and 'Lucie' in prompt
    assert 'Jackie' in prompt                      # nickname on the roster
    assert 'Camp Birchwood' in prompt              # camp rides in
    assert '2026-08-14' in prompt
    assert 'Never invent dates' in prompt
    assert "'Family'" in prompt and "'Unknown'" in prompt
    assert 'STRICT JSON' in prompt
    assert 'Picture day is Friday August 21' in prompt


def test_prompt_trims_long_bodies():
    long_email = {'sender': 'a@b.c', 'subject': 'Long one', 'date': '',
                  'body': 'word ' * 3000}          # ~15,000 chars
    prompt = oneshot_digest.build_oneshot_prompt({}, [], [long_email],
                                                 '2026-08-14')
    # The body segment is capped near MAX_BODY_CHARS, not carried whole.
    body_start = prompt.index('Body:\n') + len('Body:\n')
    body_seg = prompt[body_start:]
    assert len(body_seg) < oneshot_digest.MAX_BODY_CHARS + 500
    assert '[truncated]' in prompt


def test_prompt_strips_quoted_reply_tail():
    email = {'sender': 'a@b.c', 'subject': 'Re: trip', 'date': '',
             'body': ('Yes we will be there!\n\n'
                      'On Mon, Aug 10, 2026 at 9:00 AM School wrote:\n'
                      '> The trip is September 3.\n> Bring lunch.\n')}
    prompt = oneshot_digest.build_oneshot_prompt({}, [], [email],
                                                 '2026-08-14')
    assert 'Yes we will be there!' in prompt
    assert 'Bring lunch' not in prompt


def test_prompt_rule_block_stays_short():
    """The brevity IS the experiment: the whole prompt (minus the emails)
    stays a human-sized brief, not a rule swamp."""
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Pat'}, CHILDREN, [], '2026-08-14')
    assert len(prompt.split('\n')) < 80


# --------------------------------------------------------------- run_oneshot

def test_run_oneshot_returns_pipeline_shape():
    db = _mock_db()
    result = oneshot_digest.run_oneshot(
        db, 'u1', days=7, model='test-model',
        client=_mock_client(CANNED_JSON), emails=EMAILS)

    assert 'error' not in result
    for key in ('summary', 'events', 'action_items', 'schedule_changes',
                'items_to_bring', 'coming_up'):
        assert key in result, f'missing parsed_data key {key}'
    assert result['schedule_changes'] == []
    assert result['items_to_bring'] == []
    assert result['coming_up'] == []
    assert result['_email_count'] == 2
    assert result['_model'] == 'test-model'


def test_run_oneshot_normalizes_dates_iso_or_none():
    db = _mock_db()
    result = oneshot_digest.run_oneshot(
        db, 'u1', client=_mock_client(CANNED_JSON), emails=EMAILS)
    dates = [e['date'] for e in result['events']]
    assert dates[0] == '2026-08-21'
    assert dates[1] is None          # 'sometime next week' never invented
    assert dates[2] is None
    deadlines = [a['deadline'] for a in result['action_items']]
    assert deadlines == ['2026-08-19', '2026-08-25']  # US format converted


def test_run_oneshot_normalizes_child_names():
    db = _mock_db()
    result = oneshot_digest.run_oneshot(
        db, 'u1', client=_mock_client(CANNED_JSON), emails=EMAILS)
    kids = [e['child'] for e in result['events']]
    assert kids[0] == 'Jack'        # 'jack' -> registered casing
    assert kids[1] == 'Jack'        # nickname 'Jackie' -> Jack
    assert kids[2] == 'Unknown'     # unregistered 'Spencer' clamped
    action_kids = [a['child'] for a in result['action_items']]
    assert action_kids[0] == 'Family'   # 'both' -> Family
    assert action_kids[1] == 'Lucie'
    # Urgency clamped to the valid set.
    assert [a['urgency'] for a in result['action_items']] == ['high', 'medium']


def test_run_oneshot_tolerates_fenced_json_with_prose():
    reply = ('Here is the briefing you asked for:\n```json\n'
             + CANNED_JSON + '\n```\nLet me know if you need anything else.')
    result = oneshot_digest.run_oneshot(
        _mock_db(), 'u1', client=_mock_client(reply), emails=EMAILS)
    assert 'error' not in result
    assert len(result['events']) == 3


def test_run_oneshot_malformed_output_returns_error_not_exception():
    result = oneshot_digest.run_oneshot(
        _mock_db(), 'u1', client=_mock_client('sorry, I cannot do that'),
        emails=EMAILS)
    assert set(result.keys()) == {'error'} or 'error' in result
    assert result['error']


def test_run_oneshot_api_failure_returns_error():
    client = MagicMock()
    client.messages.create.side_effect = RuntimeError('spend cap reached')
    result = oneshot_digest.run_oneshot(
        _mock_db(), 'u1', client=client, emails=EMAILS)
    assert 'error' in result and 'spend cap reached' in result['error']


def test_run_oneshot_unknown_user_returns_error():
    db = _mock_db()
    db.get_user.return_value = None
    result = oneshot_digest.run_oneshot(db, 'nope', client=_mock_client('{}'),
                                        emails=EMAILS)
    assert 'error' in result


def test_run_oneshot_empty_window_returns_empty_parsed_no_api_call():
    client = _mock_client(CANNED_JSON)
    result = oneshot_digest.run_oneshot(_mock_db(), 'u1', client=client,
                                        emails=[])
    assert 'error' not in result
    assert result['events'] == [] and result['action_items'] == []
    client.messages.create.assert_not_called()


def test_run_oneshot_caps_email_count():
    many = [dict(EMAILS[0]) for _ in range(oneshot_digest.MAX_EMAILS + 40)]
    result = oneshot_digest.run_oneshot(
        _mock_db(), 'u1', client=_mock_client(CANNED_JSON), emails=many)
    assert result['_email_count'] == oneshot_digest.MAX_EMAILS


# ------------------------------------------------------------------ compare

def test_compare_overlap_math():
    oneshot = {
        'events': [
            {'title': 'Picture day — wear uniform'},
            {'title': 'Soccer practice moved to 4 PM'},
            {'title': 'Book fair volunteers needed'},
        ],
        'action_items': [{'task': 'Sign the permission slip'}],
    }
    pipeline = {
        'events': [
            {'title': 'Picture Day (wear uniform)'},       # fuzzy match
            {'title': 'PTA gala silent auction'},           # pipeline-only
        ],
        'action_items': [
            {'task': 'Sign permission slip'},               # fuzzy match
            {'task': 'Pay camp balance'},                   # pipeline-only
        ],
    }
    result = oneshot_digest.compare(oneshot, pipeline)

    assert result['counts']['events'] == {'oneshot': 3, 'pipeline': 2,
                                          'in_both': 1}
    assert result['counts']['action_items'] == {'oneshot': 1, 'pipeline': 2,
                                                'in_both': 1}
    assert result['events']['only_in_pipeline'] == ['PTA gala silent auction']
    assert sorted(result['events']['only_in_oneshot']) == [
        'Book fair volunteers needed', 'Soccer practice moved to 4 PM']
    assert result['action_items']['only_in_pipeline'] == ['Pay camp balance']
    assert result['action_items']['only_in_oneshot'] == []


def test_titles_match_threshold():
    assert oneshot_digest._titles_match('Picture Day', 'picture day photos')
    assert not oneshot_digest._titles_match('Picture Day', 'Soccer practice')
    assert not oneshot_digest._titles_match('', 'anything')


def test_compare_handles_empty_inputs():
    result = oneshot_digest.compare({}, {})
    assert result['counts']['events'] == {'oneshot': 0, 'pipeline': 0,
                                          'in_both': 0}


# ------------------------------------------------ stored-window comparator

def test_stored_window_parsed_reads_undismissed_rows(temp_db):
    uid = temp_db.create_user('stored@example.com', 'g-stored-1', 'Stored')
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO pending_events (event_id, user_id, title, start_time,"
            " child_name) VALUES ('ev1', ?, 'Picture Day', '2026-08-21', 'Jack')",
            (uid,))
        cur.execute(
            "INSERT INTO pending_events (event_id, user_id, title, start_time,"
            " child_name, dismissed_at) VALUES ('ev2', ?, 'Dismissed thing',"
            " '2026-08-22', 'Jack', CURRENT_TIMESTAMP)", (uid,))
        cur.execute(
            "INSERT INTO action_items (item_id, user_id, task, deadline,"
            " child_name) VALUES ('ai1', ?, 'Sign slip', '2026-08-19', 'Lucie')",
            (uid,))
    parsed = oneshot_digest.stored_window_parsed(temp_db, uid, days=7)
    assert [e['title'] for e in parsed['events']] == ['Picture Day']
    assert [a['task'] for a in parsed['action_items']] == ['Sign slip']
    for key in ('summary', 'events', 'action_items', 'schedule_changes',
                'items_to_bring', 'coming_up'):
        assert key in parsed


# ------------------------------------------------------- endpoint gating

def test_endpoint_no_key_404(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'right-key')
    assert client.get('/admin/oneshot-preview').status_code == 404


def test_endpoint_wrong_key_404(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'right-key')
    r = client.get('/admin/oneshot-preview?key=wrong&user=a@b.c')
    assert r.status_code == 404


def test_endpoint_fails_closed_on_empty_admin_key(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', '')
    r = client.get('/admin/oneshot-preview?key=&user=a@b.c')
    assert r.status_code == 404


def test_endpoint_missing_user_param_400(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    r = client.get('/admin/oneshot-preview?key=test-admin-key-only')
    assert r.status_code == 400


def test_endpoint_unknown_user_404(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    r = client.get('/admin/oneshot-preview?key=test-admin-key-only'
                   '&user=nobody@example.com')
    assert r.status_code == 404


def test_endpoint_happy_path_with_mocked_runner(client, temp_db, monkeypatch):
    """run_oneshot is monkeypatched so no Gmail/Anthropic call happens; the
    route's JSON envelope + compare wiring is what's under test.

    Uses unsafe_sync=1 so the payload is returned on this request (the
    live default is async so it cannot pin the gunicorn worker)."""
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    temp_db.create_user('one@example.com', 'g-one-1', 'One Shot')

    canned = {
        'summary': 'One thing.', 'events': [{'title': 'Picture Day',
        'date': '2026-08-21', 'time': '', 'child': 'Jack', 'location': '',
        'description': '', 'source_subject': 'Picture Day'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': [], '_email_count': 5, '_model': 'test-model',
    }
    monkeypatch.setattr(oneshot_digest, 'run_oneshot',
                        lambda *a, **kw: dict(canned))

    r = client.get('/admin/oneshot-preview?key=test-admin-key-only'
                   '&user=one@example.com&days=7&compare=1&unsafe_sync=1')
    assert r.status_code == 200
    d = r.get_json()
    assert d['parsed']['events'][0]['title'] == 'Picture Day'
    assert d['emails_in_window'] == 5
    assert d['compare']['counts']['events']['oneshot'] == 1
    assert 'NOT a fresh' in d['compare']['comparison_source']
    # Internal metadata keys don't leak into the parsed payload.
    assert not any(k.startswith('_') for k in d['parsed'])


def test_endpoint_error_result_returns_502(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    temp_db.create_user('two@example.com', 'g-two-1', 'Two Shot')
    monkeypatch.setattr(oneshot_digest, 'run_oneshot',
                        lambda *a, **kw: {'error': 'API spend cap reached'})
    r = client.get('/admin/oneshot-preview?key=test-admin-key-only'
                   '&user=two@example.com&unsafe_sync=1')
    assert r.status_code == 502
    assert 'spend cap' in r.get_json()['error']


def test_endpoint_default_returns_before_oneshot_finishes(
        client, temp_db, monkeypatch):
    """The live path must free the worker before Gmail/Claude run. A
    blocking Event stands in for the slow call: the HTTP response has to
    come back while that Event is still unset."""
    import threading
    oneshot_digest.reset_oneshot_jobs()
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    temp_db.create_user('async@example.com', 'g-async-1', 'Async Shot')

    started = threading.Event()
    release = threading.Event()
    canned = {
        'summary': 'One thing.', 'events': [], 'action_items': [],
        'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
        '_email_count': 0, '_model': 'test-model',
    }

    def _slow(*a, **kw):
        started.set()
        assert release.wait(timeout=5)
        return dict(canned)

    monkeypatch.setattr(oneshot_digest, 'run_oneshot', _slow)
    r = client.get('/admin/oneshot-preview?key=test-admin-key-only'
                   '&user=async@example.com&days=7')
    assert r.status_code == 202
    d = r.get_json()
    assert d['status'] in ('started', 'already_running')
    run_id = d['run_id']
    assert run_id
    # Worker already returned. Health must still be servable on the
    # same process — that is the outage class this path exists to stop.
    h = client.get('/health')
    # 200 or 503 (degraded env in tests) — either means the worker answered
    # while the oneshot thread was still blocked. A hang is the outage.
    assert h.status_code in (200, 503)
    assert started.wait(timeout=2), 'background thread never started'
    release.set()

    # Poll until done (the thread is unblocked).
    for _ in range(40):
        p = client.get('/admin/oneshot-preview?key=test-admin-key-only'
                       f'&run_id={run_id}')
        if p.status_code != 202:
            break
        threading.Event().wait(0.05)
    else:
        raise AssertionError('oneshot job never finished')
    assert p.status_code == 200
    assert p.get_json()['emails_in_window'] == 0


def test_endpoint_refresh_coalesces_in_flight_job(
        client, temp_db, monkeypatch):
    import threading
    oneshot_digest.reset_oneshot_jobs()
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    temp_db.create_user('coal@example.com', 'g-coal-1', 'Coal Shot')
    release = threading.Event()

    def _slow(*a, **kw):
        release.wait(timeout=5)
        return {'summary': '', 'events': [], 'action_items': [],
                'schedule_changes': [], 'items_to_bring': [],
                'coming_up': [], '_email_count': 0, '_model': 't'}

    monkeypatch.setattr(oneshot_digest, 'run_oneshot', _slow)
    r1 = client.get('/admin/oneshot-preview?key=test-admin-key-only'
                    '&user=coal@example.com')
    r2 = client.get('/admin/oneshot-preview?key=test-admin-key-only'
                    '&user=coal@example.com')
    assert r1.status_code == 202 and r2.status_code == 202
    assert r1.get_json()['run_id'] == r2.get_json()['run_id']
    assert r2.get_json()['status'] == 'already_running'
    release.set()
    threading.Event().wait(0.05)


def test_endpoint_render_start_returns_wait_page(
        client, temp_db, monkeypatch):
    import threading
    oneshot_digest.reset_oneshot_jobs()
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    temp_db.create_user('html@example.com', 'g-html-1', 'Html Shot')
    release = threading.Event()

    def _slow(*a, **kw):
        release.wait(timeout=5)
        return {'summary': '', 'events': [], 'action_items': [],
                'schedule_changes': [], 'items_to_bring': [],
                'coming_up': [], '_email_count': 0, '_model': 't'}

    monkeypatch.setattr(oneshot_digest, 'run_oneshot', _slow)
    r = client.get('/admin/oneshot-preview?key=test-admin-key-only'
                   '&user=html@example.com&render=1')
    assert r.status_code == 202
    body = r.get_data(as_text=True)
    assert 'refresh' in body.lower()
    assert 'one-shot preview' in body.lower()
    # Auto-refresh must target the poll URL (with run_id), not this
    # start URL. Refreshing the start URL would kick off a new Claude
    # call every 2s once the first job finished.
    assert 'run_id=' in body
    assert 'content="2;url=' in body
    release.set()
    threading.Event().wait(0.05)
