"""Resend 409 duplicate-blocked reclassification (2026-07-10 postmortem item d).

When Resend returns 409 invalid_idempotent_request, it means the first send
went through and the retry was correctly blocked. Before this fix, that error
propagated as a generic RuntimeError("Resend API error 409: ...") and triggered
a scary "Digest failed" founder alert even though the customer got their email.

The fix: email_service.send_email raises ResendDuplicateBlockedError instead of
RuntimeError for the 409 invalid_idempotent_request case, so callers can handle
it as an FYI. main.py's run_digest_for_user catches it under RESEND_409_FYI_ENABLED
and marks the job 'duplicate_blocked' rather than 'failed'.
"""
import json
from unittest.mock import MagicMock, patch

from email_service import ResendDuplicateBlockedError, send_email


class _MockResponse:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body

    def json(self):
        return json.loads(self._body)

    @property
    def text(self):
        return self._body

    @property
    def headers(self):
        return {}


_SEND_PATCHES = [
    patch('email_service.requests.post'),
    patch('email_service._resend_throttle'),
    patch.dict('os.environ', {'RESEND_API_KEY': 'test-key'}),
]


def _with_send_patches(resp, fn):
    with patch('email_service.requests.post', return_value=resp), \
         patch('email_service._resend_throttle'), \
         patch.dict('os.environ', {'RESEND_API_KEY': 'test-key'}):
        fn()


# ---------------------------------------------------------------------------
# email_service: ResendDuplicateBlockedError is raised for the 409 case
# ---------------------------------------------------------------------------

def test_409_invalid_idempotent_raises_duplicate_blocked():
    body = json.dumps({
        "statusCode": 409,
        "name": "invalid_idempotent_request",
        "message": "key reused with different body",
    })
    raised = []

    def _try():
        try:
            send_email('a@b.com', 'Sub', '<p>hi</p>', idempotency_key='dn-abc')
        except ResendDuplicateBlockedError as e:
            raised.append(e)

    _with_send_patches(_MockResponse(409, body), _try)
    assert raised, "should have raised ResendDuplicateBlockedError"
    assert 'duplicate-blocked' in str(raised[0]).lower()


def test_409_other_name_raises_runtime_error():
    body = json.dumps({"statusCode": 409, "name": "something_else"})
    raised = []

    def _try():
        try:
            send_email('a@b.com', 'Sub', '<p>hi</p>')
        except ResendDuplicateBlockedError:
            raised.append('dupe')
        except RuntimeError as e:
            raised.append(('rt', str(e)))

    _with_send_patches(_MockResponse(409, body), _try)
    assert raised and raised[0][0] == 'rt'
    assert 'Resend API error 409' in raised[0][1]


def test_409_malformed_json_raises_runtime_error():
    raised = []

    def _try():
        try:
            send_email('a@b.com', 'Sub', '<p>hi</p>')
        except ResendDuplicateBlockedError:
            raised.append('dupe')
        except RuntimeError as e:
            raised.append(('rt', str(e)))

    _with_send_patches(_MockResponse(409, 'not-json'), _try)
    assert raised and raised[0][0] == 'rt'
    assert 'Resend API error 409' in raised[0][1]


def test_resend_duplicate_blocked_error_is_runtime_error_subclass():
    assert issubclass(ResendDuplicateBlockedError, RuntimeError)


# ---------------------------------------------------------------------------
# main.py helpers: _is_resend_duplicate_blocked, _resend_409_fyi_enabled
# ---------------------------------------------------------------------------

def test_is_resend_duplicate_blocked_via_class():
    from main import _is_resend_duplicate_blocked
    exc = ResendDuplicateBlockedError("blocked")
    assert _is_resend_duplicate_blocked(exc) is True


def test_is_resend_duplicate_blocked_via_string():
    from main import _is_resend_duplicate_blocked
    exc = RuntimeError("Resend API error 409: ... invalid_idempotent_request ...")
    assert _is_resend_duplicate_blocked(exc) is True


def test_is_resend_duplicate_blocked_false_for_other_errors():
    from main import _is_resend_duplicate_blocked
    assert _is_resend_duplicate_blocked(RuntimeError("network timeout")) is False
    assert _is_resend_duplicate_blocked(None) is False


def test_resend_409_fyi_enabled_off_by_default(monkeypatch):
    from main import _resend_409_fyi_enabled
    monkeypatch.delenv('RESEND_409_FYI_ENABLED', raising=False)
    assert _resend_409_fyi_enabled() is False


def test_resend_409_fyi_enabled_on(monkeypatch):
    from main import _resend_409_fyi_enabled
    for val in ('1', 'true', 'yes', 'on', 'True', 'YES'):
        monkeypatch.setenv('RESEND_409_FYI_ENABLED', val)
        assert _resend_409_fyi_enabled() is True


def test_resend_409_fyi_enabled_off(monkeypatch):
    from main import _resend_409_fyi_enabled
    for val in ('0', 'false', 'off', '', 'no'):
        monkeypatch.setenv('RESEND_409_FYI_ENABLED', val)
        assert _resend_409_fyi_enabled() is False


def test_catch_up_treats_duplicate_blocked_as_delivered():
    """scheduler catch-up must treat status='duplicate_blocked' as up-to-date:
    the 409 means the FIRST send succeeded, so a catch-up re-render (fresh idem
    key) would deliver a REAL duplicate digest."""
    import inspect
    import scheduler
    src = inspect.getsource(
        scheduler.MultiUserScheduler._catch_up_missed_household_digests)
    assert "'duplicate_blocked'" in src
    assert "'success'" in src
