"""ADMIN_KEY must never reach Render's log stream.

Discovered 2026-08-28: every cron triggers a web endpoint with
`params={'key': admin_key}`, and `requests` puts that key in the final
URL. `requests.HTTPError` and any traceback crossing `requests` carry
the URL verbatim, so `print(f"...{e}")` and `traceback.print_exc()`
wrote the real admin key into Render's logs in the clear.

`cron_lup_aggregator` grew a private fix for this in May. Nothing else
adopted it, so TEN other crons kept leaking -- including
`cron_production_log_audit`, which shipped with the defect the same day
this was found.

The last test here is the one that matters: it scans the SOURCE of every
cron, so the next cron written cannot quietly reintroduce the bug.
"""

import glob
import io
import os
import re
import sys
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cron_secrets

SECRET = 'kY7_superSecretAdminKey_do_not_log'
URL = f'https://dailynest.io/admin/qa/spot-check?key={SECRET}&days=3'
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestRedactor(unittest.TestCase):
    def test_strips_the_key_but_keeps_host_and_path(self):
        out = cron_secrets.redact_secrets(URL)
        self.assertNotIn(SECRET, out)
        self.assertIn('dailynest.io/admin/qa/spot-check', out)
        self.assertIn('days=3', out)

    def test_covers_the_other_secret_param_names(self):
        for param in ('key', 'admin_key', 'token'):
            out = cron_secrets.redact_secrets(f'https://x.io/a?{param}={SECRET}')
            self.assertNotIn(SECRET, out, param)

    def test_survives_none_and_non_strings(self):
        self.assertEqual(cron_secrets.redact_secrets(None), '')
        self.assertNotIn(SECRET, cron_secrets.redact_secrets(Exception(URL)))

    def test_a_line_with_no_secret_is_unchanged(self):
        plain = '[cron_digest_qa] Done in 1.2s (exit 0)'
        self.assertEqual(cron_secrets.redact_secrets(plain), plain)

    def test_traceback_helper_does_not_leak(self):
        buf = io.StringIO()
        try:
            raise RuntimeError(f'404 Client Error for url: {URL}')
        except RuntimeError:
            with redirect_stdout(buf):
                cron_secrets.print_exc_redacted()
        printed = buf.getvalue()
        self.assertNotIn(SECRET, printed)
        self.assertIn('RuntimeError', printed)


class TestRealCronDoesNotLeak(unittest.TestCase):
    """End-to-end through a real cron's own failure path."""

    def test_digest_qa_request_failure_prints_no_key(self):
        import cron_digest_qa

        class _FakeRequests:
            @staticmethod
            def get(url, **kw):
                # What requests raises when the endpoint is down: the
                # message carries the fully-built URL, key and all.
                raise RuntimeError(f'HTTPSConnectionPool: failed for url: {URL}')

        real = sys.modules.get('requests')
        sys.modules['requests'] = _FakeRequests
        buf = io.StringIO()
        try:
            with redirect_stdout(buf):
                rc = cron_digest_qa._run_via_http(
                    'https://dailynest.io/admin/qa/spot-check', SECRET)
        finally:
            if real is not None:
                sys.modules['requests'] = real
            else:
                sys.modules.pop('requests', None)

        self.assertEqual(rc, 1)
        self.assertNotIn(SECRET, buf.getvalue())
        self.assertIn('FAILED', buf.getvalue())


class TestNoCronReintroducesTheLeak(unittest.TestCase):
    """The class guard. A new cron that prints a raw exception or a bare
    traceback is a new leak, and this fails before it ships."""

    BARE_TRACEBACK = re.compile(r'^\s*traceback\.print_exc\(\)', re.M)
    BARE_EXC = re.compile(r'print\([^)]*\{e\}', re.S)

    def _crons(self):
        for path in sorted(glob.glob(os.path.join(REPO, 'cron_*.py'))):
            if os.path.basename(path) == 'cron_secrets.py':
                continue
            yield path, open(path).read()

    def test_there_are_crons_to_check(self):
        # Guards against the glob silently matching nothing, which would
        # make the two tests below vacuously green.
        self.assertGreaterEqual(len(list(self._crons())), 10)

    def test_no_cron_calls_bare_print_exc(self):
        bad = [os.path.basename(p) for p, s in self._crons()
               if self.BARE_TRACEBACK.search(s)]
        self.assertEqual(bad, [], f'use print_exc_redacted() instead: {bad}')

    def test_no_cron_prints_a_raw_exception(self):
        bad = [os.path.basename(p) for p, s in self._crons()
               if self.BARE_EXC.search(s)]
        self.assertEqual(bad, [], f'wrap in redact_secrets(e): {bad}')

    def test_every_cron_that_sends_a_key_imports_the_redactor(self):
        carries_key = re.compile(r"params=\{'key'|[?&]key=")
        bad = [os.path.basename(p) for p, s in self._crons()
               if carries_key.search(s) and 'cron_secrets' not in s]
        self.assertEqual(bad, [], f'must import cron_secrets: {bad}')


if __name__ == '__main__':
    unittest.main()
