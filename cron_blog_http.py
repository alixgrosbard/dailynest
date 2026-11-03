"""Shared blog cron HTTP contract: acceptance is not completion."""
from __future__ import annotations

import json
import re
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from cron_secrets import redact_secrets


def result_failed(result):
    """Blog tasks can report an operational failure without raising."""
    if not isinstance(result, dict):
        return False
    if (result.get('status') in ('error', 'failed', 'committed_not_live')
            or result.get('applied') in ('error', 'failed')
            or result.get('error') or result.get('errors') or result.get('failed')
            or str(result.get('email', '')).startswith('failed')):
        return True
    return any(result_failed(value) for value in result.values()
               if isinstance(value, dict))


def run_via_http(url, admin_key, label, *, poll_budget=600, poll_interval=5):
    import requests

    def log(message):
        safe = redact_secrets(message)
        if admin_key:
            safe = safe.replace(admin_key, 'REDACTED')
        print(f'[{label}] {safe}')

    # Older configured URLs may already contain query authentication.
    parts = urlsplit(url)
    query = urlencode([(key, value) for key, value in parse_qsl(parts.query)
                       if key.lower() not in ('key', 'admin_key', 'token')])
    url = urlunsplit((parts.scheme, parts.netloc, parts.path, query, ''))
    headers = {'X-Admin-Key': admin_key}
    deadline = time.monotonic() + poll_budget

    def fetch(target):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('blog job polling timed out; completion unverified')
        return requests.get(target, headers=headers, timeout=min(30, remaining),
                            allow_redirects=False)

    try:
        response = fetch(url)
        if response.status_code not in (200, 202):
            log(f'FAILED (status {response.status_code}): {response.text[:1000]}')
            return 1
        body = response.json()
        if not isinstance(body, dict):
            log('FAILED: expected a JSON result object')
            return 1
        if response.status_code == 200:
            if result_failed(body):
                log(f'FAILED (legacy result): {json.dumps(body)}')
                return 1
            log(f'COMPLETED (legacy response): {json.dumps(body)}')
            return 0

        job_id = body.get('job_id')
        path = body.get('status_path')
        if (not isinstance(job_id, str)
                or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', job_id)
                or path != f'/admin/blog/jobs/{job_id}'):
            log('FAILED: accepted job has no valid local status path')
            return 1
        poll_url = urlunsplit((parts.scheme, parts.netloc, path, '', ''))
        log(f'ACCEPTED job {job_id}; waiting for completion')
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                log('FAILED: blog job polling timed out; completion unverified')
                return 1
            time.sleep(min(poll_interval, remaining))
            response = fetch(poll_url)
            if response.status_code != 200:
                log(f'FAILED: job status unavailable (status {response.status_code}); completion unverified')
                return 1
            body = response.json()
            if not isinstance(body, dict) or body.get('job_id') != job_id:
                log('FAILED: invalid job status response')
                return 1
            state = body.get('state')
            if state == 'completed':
                if 'result' not in body or result_failed(body['result']):
                    log(f'FAILED: {json.dumps(body)}')
                    return 1
                log(f'COMPLETED job {job_id}: {json.dumps(body["result"])}')
                return 0
            if state == 'failed':
                log(f'FAILED job {job_id}: {json.dumps(body)}')
                return 1
            if state != 'running':
                log(f'FAILED: unknown job state {state!r}')
                return 1
    except Exception as exc:
        log(f'FAILED: {exc}')
        return 1
