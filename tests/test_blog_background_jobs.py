"""Slow blog work must release the only HTTP worker, with honest job status."""
import ast
import os
import sys
import threading
import time
import types
from pathlib import Path

import pytest
from flask import Flask, current_app, request


@pytest.fixture
def client(monkeypatch):
    # Execute the actual routes without web_server's scheduler/boot side effects.
    source = Path('web_server.py').read_text()
    names = {'admin_blog_draft_next', 'admin_blog_publish_reminders',
             'admin_blog_job_status', '_admin_key_matches'}
    nodes = [n for n in ast.parse(source).body
             if isinstance(n, ast.FunctionDef) and n.name in names]
    app = Flask(__name__)
    app.config['TESTING'] = True
    namespace = {'app': app, 'request': request, 'os': os}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), 'web_server.py', 'exec'), namespace)
    app.add_url_rule('/health', view_func=lambda: {'status': 'ok'})
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-secret')
    if 'blog_background_jobs' in sys.modules:
        from blog_background_jobs import BlogJobs
        monkeypatch.setattr(sys.modules['blog_background_jobs'], 'jobs', BlogJobs())
    return app.test_client()


def stub_work(monkeypatch, task):
    module = types.ModuleType('blog_drafter')
    module.run_blog_cron = task
    module.send_publish_reminders = task
    module.draft_next_post = lambda: {'status': 'nothing_to_draft', 'legacy': True}
    monkeypatch.setitem(sys.modules, 'blog_drafter', module)


def terminal(client, path):
    for _ in range(100):
        response = client.get(path, headers={'X-Admin-Key': 'test-admin-secret'})
        if response.json.get('state') in ('completed', 'failed'):
            return response.json
        time.sleep(.01)
    pytest.fail('background job did not finish')


@pytest.mark.parametrize('route', ['/admin/blog/draft-next', '/admin/blog/publish-reminders'])
def test_slow_blog_work_returns_before_task_and_health_remains_available(client, monkeypatch, route):
    entered, release = threading.Event(), threading.Event()
    contexts = []

    def slow():
        contexts.append(current_app.name)
        entered.set()
        release.wait(2)
        return {'status': 'done', 'sent': []}

    stub_work(monkeypatch, slow)
    started = time.monotonic()
    try:
        response = client.get(route + '?key=test-admin-secret')
        assert response.status_code == 202
        assert time.monotonic() - started < .5
        assert entered.wait(1)
        assert client.get('/health').status_code == 200
        assert client.get(response.json['status_path']).status_code == 404
    finally:
        release.set()
    saved = terminal(client, response.json['status_path'])
    assert saved['state'] == 'completed'
    assert saved['result'] == {'status': 'done', 'sent': []}
    assert contexts == [__name__]


def test_same_job_reused_and_other_blog_job_refused(client, monkeypatch):
    release = threading.Event()
    calls = []

    def slow():
        calls.append(1)
        release.wait(2)
        return {'status': 'done'}

    stub_work(monkeypatch, slow)
    headers = {'X-Admin-Key': 'test-admin-secret'}
    try:
        first = client.get('/admin/blog/draft-next', headers=headers)
        second = client.get('/admin/blog/draft-next', headers=headers)
        busy = client.get('/admin/blog/publish-reminders', headers=headers)
        assert first.status_code == second.status_code == 202
        assert first.json['job_id'] == second.json['job_id']
        assert busy.status_code == 409
    finally:
        release.set()
    terminal(client, first.json['status_path'])
    assert calls == [1]


@pytest.mark.parametrize('result', [RuntimeError('LLM unavailable'),
                                   {'status': 'done', 'failed': [{'error': 'email failed'}]}])
def test_background_failure_visible_and_does_not_hold_slot(client, monkeypatch, result):
    def task():
        if isinstance(result, Exception):
            raise result
        return result
    stub_work(monkeypatch, task)
    headers = {'X-Admin-Key': 'test-admin-secret'}
    response = client.get('/admin/blog/draft-next', headers=headers)
    assert response.status_code == 202
    assert terminal(client, response.json['status_path'])['state'] == 'failed'
    next_job = client.get('/admin/blog/publish-reminders', headers=headers)
    assert next_job.status_code == 202
    terminal(client, next_job.json['status_path'])


def test_legacy_draft_uses_background_job_and_query_auth_still_works(client, monkeypatch):
    stub_work(monkeypatch, lambda: pytest.fail('wrong drafting path'))
    assert client.get('/admin/blog/draft-next').status_code == 404
    response = client.get('/admin/blog/draft-next?key=test-admin-secret&legacy=1')
    assert response.status_code == 202
    assert terminal(client, response.json['status_path'])['result']['legacy'] is True
    assert client.get('/admin/blog/jobs/missing',
                      headers={'X-Admin-Key': 'test-admin-secret'}).status_code == 404


def test_thread_start_failure_unlocks_slot(monkeypatch):
    from blog_background_jobs import BlogJobs
    registry = BlogJobs()
    app = Flask(__name__)
    original = threading.Thread.start
    monkeypatch.setattr(threading.Thread, 'start', lambda self: (_ for _ in ()).throw(RuntimeError('no thread')))
    failed, code = registry.submit(app, 'draft', lambda: {'status': 'ok'})
    assert code == 500
    assert failed['state'] == 'failed'
    monkeypatch.setattr(threading.Thread, 'start', original)
    accepted, code = registry.submit(app, 'reminder', lambda: {'status': 'ok'})
    assert code == 202
    for _ in range(100):
        if registry.get(accepted['job_id'])['state'] == 'completed':
            break
        time.sleep(.01)
    assert registry.get(accepted['job_id'])['state'] == 'completed'


def test_completed_job_retention_is_bounded():
    from blog_background_jobs import BlogJobs
    registry = BlogJobs(max_completed=2)
    app = Flask(__name__)
    ids = []
    for _ in range(4):
        job, code = registry.submit(app, 'draft', lambda: {'status': 'ok'})
        assert code == 202
        ids.append(job['job_id'])
        for _ in range(100):
            if registry.get(ids[-1])['state'] == 'completed':
                break
            time.sleep(.01)
    assert registry.get(ids[0]) is None
    assert registry.get(ids[-1])['state'] == 'completed'


def test_concurrent_submissions_start_exactly_one_job():
    from blog_background_jobs import BlogJobs
    registry = BlogJobs()
    app = Flask(__name__)
    release = threading.Event()
    barrier = threading.Barrier(8)
    responses, calls = [], []

    def task():
        calls.append(1)
        release.wait(2)
        return {'status': 'ok'}

    def submit():
        barrier.wait()
        responses.append(registry.submit(app, 'draft', task))

    threads = [threading.Thread(target=submit) for _ in range(8)]
    try:
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(1)
        assert len(responses) == 8
        assert all(code == 202 for _, code in responses)
        assert len({job['job_id'] for job, _ in responses}) == 1
        assert calls == [1]
    finally:
        release.set()
    for _ in range(100):
        if registry.get(responses[0][0]['job_id'])['state'] == 'completed':
            break
        time.sleep(.01)


def test_completed_status_expires_after_retention(monkeypatch):
    from blog_background_jobs import BlogJobs
    registry = BlogJobs(retention_seconds=1)
    app = Flask(__name__)
    now = [10.0]
    monkeypatch.setattr(time, 'monotonic', lambda: now[0])
    job, code = registry.submit(app, 'draft', lambda: {'status': 'ok'})
    assert code == 202
    for _ in range(100):
        if registry.get(job['job_id'])['state'] == 'completed':
            break
        time.sleep(.01)
    now[0] += 2
    assert registry.get(job['job_id']) is None
