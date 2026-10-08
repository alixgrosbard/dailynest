"""One blog task at a time, outside the single synchronous HTTP worker.

Jobs are process-local: a restart loses their status. Callers must treat a
missing job as a failure, never automatically replay a possibly sent email.
"""
from __future__ import annotations

import copy
import os
import threading
import time
import uuid

from cron_blog_http import result_failed
from cron_secrets import redact_secrets


class BlogJobs:
    def __init__(self, max_completed=32, retention_seconds=3600):
        self._lock = threading.Lock()
        self._jobs = {}
        self._active = None
        self._max_completed = max_completed
        self._retention_seconds = retention_seconds

    def _prune(self):
        now = time.monotonic()
        finished = sorted((job['finished_at'], job_id)
                          for job_id, job in self._jobs.items()
                          if job.get('finished_at') is not None)
        for index, (finished_at, job_id) in enumerate(finished):
            if (now - finished_at >= self._retention_seconds
                    or index < len(finished) - self._max_completed):
                del self._jobs[job_id]

    @staticmethod
    def _snapshot(job):
        return copy.deepcopy({key: value for key, value in job.items()
                              if key != 'finished_at'})

    def get(self, job_id):
        with self._lock:
            self._prune()
            job = self._jobs.get(job_id)
            return self._snapshot(job) if job else None

    def _finish(self, job_id, **fields):
        with self._lock:
            self._jobs[job_id].update(fields, finished_at=time.monotonic())
            if self._active == job_id:
                self._active = None
            self._prune()

    def submit(self, app, kind, task):
        with self._lock:
            self._prune()
            if self._active:
                active = self._jobs[self._active]
                if active['kind'] == kind:
                    return dict(self._snapshot(active), reused=True), 202
                return {'error': 'another blog job is running',
                        'job_id': active['job_id'],
                        'status_path': active['status_path']}, 409
            job_id = uuid.uuid4().hex
            job = {'job_id': job_id, 'kind': kind, 'state': 'running',
                   'status_path': f'/admin/blog/jobs/{job_id}'}
            self._jobs[job_id] = job
            self._active = job_id

        def run():
            try:
                with app.app_context():
                    result = task()
                if not isinstance(result, dict):
                    raise ValueError('blog task returned no result object')
                state = 'failed' if result_failed(result) else 'completed'
                self._finish(job_id, state=state, result=result)
            except Exception as exc:
                error = redact_secrets(exc)
                admin_key = os.environ.get('ADMIN_KEY', '')
                if admin_key:
                    error = error.replace(admin_key, 'REDACTED')
                print(f'[blog_background_jobs] Job {job_id} failed: {error}')
                self._finish(job_id, state='failed', error=error)

        try:
            threading.Thread(target=run, daemon=True, name=f'blog-{kind}').start()
        except Exception:
            self._finish(job_id, state='failed', error='background thread could not start')
            return self.get(job_id), 500
        return self.get(job_id), 202


jobs = BlogJobs()
