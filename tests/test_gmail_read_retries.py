"""Gmail READS retry a dropped connection (2026-09-20).

Karyn Marciniak's 2:22pm ET pre-build read a four-page scanned PDF (four
vision calls, minutes of silence on the Gmail socket); Google closed the
idle keep-alive connection and the next Gmail call died with
BrokenPipeError [Errno 32]. Nothing retried it and the letter failed closed.

The Google client retries exactly that class (EPIPE and friends, plus 5xx)
but only when execute() is asked to via num_retries. These tests pin:
  * every Gmail READ site asks for it (list / get / attachments.get),
  * SEND does not (a retried send could double-send),
  * a request object that does not take num_retries still works,
  * the real googleapiclient HttpRequest really does retry EPIPE.
"""
import errno
import importlib.util
import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

_GMAIL_PATH = os.path.join(_ROOT, 'gmail_client.py')
_SPEC = importlib.util.spec_from_file_location('_gmail_client_real', _GMAIL_PATH)
gmail_client = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(gmail_client)


# ---- fakes -----------------------------------------------------------------

class _Req:
    """A request object that records how execute() was called."""

    def __init__(self, result, log, accepts_kwargs=True):
        self._result = result
        self._log = log
        self._accepts = accepts_kwargs

    def execute(self, *args, **kwargs):
        if not self._accepts and kwargs:
            raise TypeError(
                "execute() got an unexpected keyword argument 'num_retries'")
        self._log.append(kwargs)
        return self._result


class _Service:
    def __init__(self, log, accepts_kwargs=True):
        self.log = log
        self.accepts = accepts_kwargs
        self.message = {
            'id': 'm1', 'threadId': 't1',
            'payload': {
                'headers': [
                    {'name': 'Subject', 'value': 'Field trip'},
                    {'name': 'From', 'value': 'School <office@school.org>'},
                    {'name': 'Date', 'value': 'Sat, 20 Sep 2026 10:00:00 -0400'},
                ],
                'mimeType': 'text/plain',
                'body': {'data': ''},
            },
        }

    def users(self):
        return self

    def messages(self):
        return self

    def attachments(self):
        return self

    def list(self, **kw):
        return _Req({'messages': [{'id': 'm1'}]}, self.log, self.accepts)

    def get(self, **kw):
        if 'messageId' in kw:
            return _Req({'data': 'AAAA'}, self.log, self.accepts)
        return _Req(self.message, self.log, self.accepts)

    def send(self, **kw):
        return _Req({'id': 'sent'}, self.log, self.accepts)


def _client(service):
    c = gmail_client.GmailClient.__new__(gmail_client.GmailClient)
    c.service = service
    return c


# ---- the helper ------------------------------------------------------------

def test_execute_read_asks_the_client_library_to_retry():
    log = []
    out = gmail_client._execute_read(_Req({'ok': 1}, log))
    assert out == {'ok': 1}
    assert log == [{'num_retries': gmail_client.GMAIL_READ_RETRIES}]
    assert gmail_client.GMAIL_READ_RETRIES >= 1


def test_execute_read_falls_back_when_request_has_no_num_retries():
    log = []
    out = gmail_client._execute_read(_Req({'ok': 2}, log, accepts_kwargs=False))
    assert out == {'ok': 2}
    assert log == [{}]


def test_execute_read_does_not_swallow_other_type_errors():
    class _Boom:
        def execute(self, **kw):
            raise TypeError("unrelated")

    with pytest.raises(TypeError, match="unrelated"):
        gmail_client._execute_read(_Boom())


def test_execute_read_does_not_swallow_num_retries_type_errors_for_another_reason():
    """The fallback exists for test fakes whose execute() takes no
    kwargs at all -- not for a real caller that DOES accept num_retries
    but rejects the value for its own reason (e.g. a bad type). Both
    messages mention 'num_retries'; only the 'unexpected keyword' one
    means "this object doesn't take the argument."""
    class _Picky:
        def execute(self, **kw):
            raise TypeError("num_retries must be int, not str")

    with pytest.raises(TypeError, match="num_retries must be int"):
        gmail_client._execute_read(_Picky())


def test_list_retries_on_a_dropped_connection():
    """messages().list(), reached via GmailClient.fetch_emails(), asks
    for num_retries -- the exact call in Karyn Marciniak's failure
    class (a list page requested right after a long picture read)."""
    log = []
    c = _client(_Service(log))
    emails = c.fetch_emails(hours_back=999999)
    assert isinstance(emails, list)
    assert log, 'the list call must have gone through the real service'
    assert log[0] == {'num_retries': gmail_client.GMAIL_READ_RETRIES}


# ---- every read site goes through it --------------------------------------

def test_attachment_fetch_retries_on_a_dropped_connection():
    log = []
    c = _client(_Service(log))
    data = c._fetch_attachment_data('m1', 'a1')
    assert data == 'AAAA'
    assert log and all(
        kw == {'num_retries': gmail_client.GMAIL_READ_RETRIES} for kw in log)


def test_message_get_retries_on_a_dropped_connection():
    log = []
    c = _client(_Service(log))
    email = c._get_email_details('m1')
    assert email is not None
    assert log and log[0] == {'num_retries': gmail_client.GMAIL_READ_RETRIES}


def test_no_read_site_calls_bare_execute():
    """The only bare .execute() left in gmail_client is the SEND."""
    src = open(_GMAIL_PATH, encoding='utf-8').read()
    lines = src.splitlines()
    bare = [i for i, ln in enumerate(lines)
            if ln.strip().endswith(').execute()')]
    assert len(bare) == 1, [lines[i] for i in bare]
    send_start = next(i for i, ln in enumerate(lines)
                      if ln.startswith('    def send_email'))
    assert bare[0] > send_start


def _lines_of(relative_path):
    path = os.path.join(_ROOT, relative_path)
    with open(path, encoding='utf-8') as f:
        return f.read().splitlines()


def test_oneshot_digest_fetch_window_emails_list_page_goes_through_retry():
    """The live letter's paginated gather (_fetch_window_emails) is the
    exact site of Karyn Marciniak's failure: a Gmail list page requested
    right after a long picture read. It must go through _execute_read,
    never a bare .execute() on messages().list()."""
    lines = _lines_of('oneshot_digest.py')
    fn_start = next(i for i, ln in enumerate(lines)
                    if ln.startswith('def _fetch_window_emails('))
    fn_end = next(i for i, ln in enumerate(lines[fn_start + 1:], start=fn_start + 1)
                  if ln.startswith('def ') and not ln.startswith('    '))
    body = lines[fn_start:fn_end]

    list_call_idx = [i for i, ln in enumerate(body)
                     if 'messages().list(' in ln]
    assert list_call_idx, '_fetch_window_emails must still page messages().list'
    for idx in list_call_idx:
        # The call may span a few lines before its closing .execute()/paren.
        window = '\n'.join(body[idx:idx + 5])
        assert '_execute_read(' in window, (
            "the paginated list call must be wrapped in gmail_client's "
            "_execute_read, not called bare")
        assert not window.strip().endswith('.execute()'), (
            'found a bare .execute() on the paginated messages().list call')

    assert 'from gmail_client import' in '\n'.join(body)
    assert '_execute_read' in '\n'.join(body)


def test_roundup_corroboration_search_everywhere_asks_for_num_retries():
    """search_everywhere() runs on the live letter path via
    roundup_source and must retry a dropped connection like every other
    Gmail read."""
    lines = _lines_of('roundup_corroboration.py')
    fn_start = next(i for i, ln in enumerate(lines)
                    if ln.startswith('def search_everywhere('))
    fn_end = next(i for i, ln in enumerate(lines[fn_start + 1:], start=fn_start + 1)
                  if ln.startswith('def '))
    body = '\n'.join(lines[fn_start:fn_end])

    assert '_execute_read' in body, (
        'search_everywhere must call gmail_client._execute_read')
    assert 'includeSpamTrash=True' in body, (
        'the fix must not have dropped includeSpamTrash while wrapping the call'
    )
    fn_lines = lines[fn_start:fn_end]
    bare = [ln for ln in fn_lines if ln.strip().endswith(').execute()')]
    assert not bare, (
        'found a bare .execute() inside search_everywhere: %r' % bare)



def _real_googleapiclient_http():
    """Import the REAL googleapiclient.http even though tests/conftest.py
    installs a stub googleapiclient package. The stubs are put back
    afterwards so no other test sees the real library."""
    import importlib
    import importlib.machinery
    spec = importlib.machinery.PathFinder.find_spec('googleapiclient')
    if spec is None or not spec.submodule_search_locations:
        pytest.skip('google-api-python-client is not installed here')
    saved = {k: v for k, v in sys.modules.items()
             if k == 'googleapiclient' or k.startswith('googleapiclient.')}
    for k in saved:
        del sys.modules[k]
    try:
        return importlib.import_module('googleapiclient.http')
    except Exception as e:  # pragma: no cover - environment dependent
        pytest.skip(f'real googleapiclient.http not importable: {e!r}')
    finally:
        for k in list(sys.modules):
            if k == 'googleapiclient' or k.startswith('googleapiclient.'):
                del sys.modules[k]
        sys.modules.update(saved)


# ---- the library really retries EPIPE -------------------------------------

def test_google_client_retries_broken_pipe_when_asked():
    googleapiclient_http = _real_googleapiclient_http()
    HttpRequest = googleapiclient_http.HttpRequest

    calls = []

    class _Http:
        def request(self, uri, method='GET', body=None, headers=None, **kw):
            calls.append(uri)
            if len(calls) == 1:
                raise BrokenPipeError(errno.EPIPE, 'Broken pipe')
            resp = googleapiclient_http.httplib2.Response({'status': 200})
            return resp, b'{"ok": true}'

    req = HttpRequest(_Http(), lambda resp, content: content,
                      'https://gmail.googleapis.com/x', method='GET')
    req._sleep = lambda s: None
    req._rand = lambda: 0.0

    out = gmail_client._execute_read(req)
    assert out == b'{"ok": true}'
    assert len(calls) == 2


def test_google_client_without_retries_dies_on_broken_pipe():
    """Pins the pre-fix behaviour so the retry is not mistaken for luck."""
    googleapiclient_http = _real_googleapiclient_http()
    HttpRequest = googleapiclient_http.HttpRequest

    class _Http:
        def request(self, uri, method='GET', body=None, headers=None, **kw):
            raise BrokenPipeError(errno.EPIPE, 'Broken pipe')

    req = HttpRequest(_Http(), lambda resp, content: content,
                      'https://gmail.googleapis.com/x', method='GET')
    req._sleep = lambda s: None
    with pytest.raises(BrokenPipeError):
        req.execute()
