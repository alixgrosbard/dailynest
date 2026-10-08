"""A cron's success must mean a finished blog task, not just acceptance."""
import importlib
import time

import pytest
import requests


@pytest.fixture(params=['cron_blog_drafter', 'cron_publish_reminder'])
def cron(request):
    return importlib.import_module(request.param)


class Response:
    def __init__(self, code, body):
        self.status_code, self.body = code, body
        self.text = str(body)
    def json(self):
        return self.body


def fake_http(monkeypatch, responses):
    calls = []
    iterator = iter(responses)
    def get(url, **kwargs):
        calls.append((url, kwargs))
        return next(iterator)
    monkeypatch.setattr(requests, 'get', get)
    monkeypatch.setattr(time, 'sleep', lambda _: None)
    return calls


def test_cron_polls_accepted_job_until_completed(cron, monkeypatch, capsys):
    calls = fake_http(monkeypatch, [
        Response(202, {'job_id': 'abc', 'state': 'running', 'status_path': '/admin/blog/jobs/abc'}),
        Response(200, {'job_id': 'abc', 'state': 'running'}),
        Response(200, {'job_id': 'abc', 'state': 'completed', 'result': {'status': 'done'}}),
    ])
    assert cron._run_via_http('https://dailynest.io/admin/blog/draft-next', 'secret') == 0
    assert len(calls) == 3
    assert all('secret' not in url and 'params' not in kwargs for url, kwargs in calls)
    assert all(kwargs['headers'] == {'X-Admin-Key': 'secret'} for _, kwargs in calls)
    assert all(kwargs['timeout'] <= 30 for _, kwargs in calls)
    log = capsys.readouterr().out
    assert 'ACCEPTED' in log and 'COMPLETED' in log


@pytest.mark.parametrize('terminal', [Response(200, {'job_id': 'abc', 'state': 'failed', 'error': 'LLM failed'}),
                                    Response(404, {'error': 'job lost'})])
def test_cron_fails_when_background_job_fails_or_is_lost(cron, monkeypatch, terminal):
    fake_http(monkeypatch, [Response(202, {'job_id': 'abc', 'status_path': '/admin/blog/jobs/abc'}), terminal])
    assert cron._run_via_http('https://dailynest.io/admin/blog/draft-next', 'secret') == 1


@pytest.mark.parametrize('body', [{'status': 'error', 'error': 'Notion unavailable'},
                                {'status': 'done', 'board': {'errors': [{'error': 'draft failed'}]}},
                                {'status': 'ok', 'applied': 'error', 'email': 'skipped'}])
def test_legacy_200_operational_failure_is_nonzero(cron, monkeypatch, body):
    fake_http(monkeypatch, [Response(200, body)])
    assert cron._run_via_http('https://dailynest.io/admin/blog/draft-next', 'secret') == 1


def test_legacy_200_success_still_supported(cron, monkeypatch):
    fake_http(monkeypatch, [Response(200, {'status': 'nothing_to_draft'})])
    assert cron._run_via_http('https://dailynest.io/admin/blog/draft-next', 'secret') == 0


def test_cron_timeout_does_not_claim_completion(cron, monkeypatch, capsys):
    fake_http(monkeypatch, [Response(202, {'job_id': 'abc', 'status_path': '/admin/blog/jobs/abc'})])
    clock = iter([0, 0, 10000])
    monkeypatch.setattr(time, 'monotonic', lambda: next(clock))
    assert cron._run_via_http('https://dailynest.io/admin/blog/draft-next', 'secret') == 1
    assert 'COMPLETED' not in capsys.readouterr().out


def test_cron_rejects_external_poll_url_before_sending_secret(cron, monkeypatch):
    calls = fake_http(monkeypatch, [Response(202, {'job_id': 'abc', 'status_path': 'https://elsewhere.example/jobs/abc'})])
    assert cron._run_via_http('https://dailynest.io/admin/blog/draft-next', 'secret') == 1
    assert len(calls) == 1


def test_cron_removes_existing_query_secret_and_redacts_result(cron, monkeypatch, capsys):
    calls = fake_http(monkeypatch, [Response(200, {'status': 'error', 'error': 'failed for secret'})])
    assert cron._run_via_http('https://dailynest.io/admin/blog/draft-next?key=secret&legacy=1', 'secret') == 1
    assert calls[0][0] == 'https://dailynest.io/admin/blog/draft-next?legacy=1'
    assert calls[0][1]['allow_redirects'] is False
    assert 'secret' not in capsys.readouterr().out


def test_completed_response_with_reported_error_is_failure(cron, monkeypatch):
    fake_http(monkeypatch, [Response(202, {'job_id': 'abc', 'status_path': '/admin/blog/jobs/abc'}),
                           Response(200, {'job_id': 'abc', 'state': 'completed',
                                          'result': {'status': 'error', 'error': 'draft failed'}})])
    assert cron._run_via_http('https://dailynest.io/admin/blog/draft-next', 'secret') == 1


@pytest.mark.parametrize('code', [302, 303])
def test_cron_refuses_redirect_and_never_follows_with_admin_key(cron, monkeypatch, code):
    calls = fake_http(monkeypatch, [Response(code, {'location': 'https://elsewhere.example/'})])
    assert cron._run_via_http('https://dailynest.io/admin/blog/draft-next', 'secret') == 1
    assert len(calls) == 1
    assert calls[0][1]['allow_redirects'] is False
