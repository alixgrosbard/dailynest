"""SSRF guards, image/zip/PDF limits and the request-body cap. No network."""
import base64
import io
import struct
import zlib
import zipfile

import pytest

import school_calendar as sc
import link_fetcher
import upload_limits


def _map(table):
    def resolve(host):
        if host not in table:
            raise OSError('no such host')
        v = table[host]
        return v if isinstance(v, list) else [v]
    return resolve


# ---------------- school_calendar._url_is_fetchable ----------------

@pytest.mark.parametrize('url', [
    'http://0177.0.0.1/a.ics', 'http://127.1/a.ics',
    'http://2130706433/a.ics', 'http://0x7f000001/a.ics',
    'http://[::ffff:127.0.0.1]/a.ics', 'http://[fd00::1]/a.ics',
    'http://100.100.100.200/a.ics', 'http://[::1]/a.ics',
    'http://169.254.169.254/latest', 'ftp://example.org/a.ics',
    'file:///etc/passwd',
])
def test_literal_forms_refused(url):
    assert sc._url_is_fetchable(url) is False


@pytest.mark.parametrize('name,addr', [
    ('169.254.169.254.nip.io', '169.254.169.254'),
    ('evil.test', '10.0.0.5'),
    ('v6.test', 'fd00::1'),
    ('mapped.test', '::ffff:127.0.0.1'),
    ('cgnat.test', '100.100.100.200'),
])
def test_names_resolving_internal_refused(monkeypatch, name, addr):
    monkeypatch.setattr(sc, '_resolve_host', _map({name: addr}))
    assert sc._url_is_fetchable('https://%s/c.ics' % name) is False


def test_any_internal_address_among_many_refuses(monkeypatch):
    monkeypatch.setattr(sc, '_resolve_host',
                        _map({'mixed.test': ['93.184.216.34', '127.0.0.1']}))
    assert sc._url_is_fetchable('https://mixed.test/') is False


def test_unresolvable_refused(monkeypatch):
    monkeypatch.setattr(sc, '_resolve_host', _map({}))
    assert sc._url_is_fetchable('https://nope.test/') is False


def test_public_name_allowed(monkeypatch):
    monkeypatch.setattr(sc, '_resolve_host', _map({'school.test': '93.184.216.34'}))
    assert sc._url_is_fetchable('https://school.test/c.ics') is True
    assert sc._url_is_fetchable('http://school.test/c.ics') is True


# ---------------- redirects ----------------

class _Resp:
    def __init__(self, status=200, headers=None, body=b''):
        self.status_code = status
        self.headers = headers or {}
        self._body = body

    def iter_content(self, chunk_size=1):
        yield self._body

    def close(self):
        pass


def _patch_requests(monkeypatch, responses):
    import requests
    calls = []

    def fake_get(url, **kw):
        calls.append((url, kw))
        return responses[url]
    monkeypatch.setattr(requests, 'get', fake_get)

    class _Session:
        def get(self, url, **kw):
            return fake_get(url, **kw)
    monkeypatch.setattr(requests, 'Session', _Session)
    return calls


def test_redirect_to_internal_refused_mid_chain(monkeypatch):
    monkeypatch.setattr(sc, '_resolve_host', _map(
        {'pub.test': '93.184.216.34', 'inner.test': '10.1.1.1'}))
    calls = _patch_requests(monkeypatch, {
        'https://pub.test/a': _Resp(302, {'Location': 'http://inner.test/secret'}),
        'http://inner.test/secret': _Resp(200, {}, b'SECRET'),
    })
    body, ctype, err = sc._default_http_get('https://pub.test/a')
    assert err == 'url_refused' and body == ''
    assert [c[0] for c in calls] == ['https://pub.test/a']
    assert calls[0][1]['allow_redirects'] is False


def test_redirect_followed_when_public(monkeypatch):
    monkeypatch.setattr(sc, '_resolve_host', _map(
        {'a.test': '93.184.216.34', 'b.test': '93.184.216.35'}))
    _patch_requests(monkeypatch, {
        'https://a.test/x': _Resp(301, {'Location': '/y'}),
        'https://a.test/y': _Resp(302, {'Location': 'https://b.test/z'}),
        'https://b.test/z': _Resp(200, {'Content-Type': 'text/calendar'},
                                  b'BEGIN:VCALENDAR'),
    })
    body, ctype, err = sc._default_http_get('https://a.test/x')
    assert (body, ctype, err) == ('BEGIN:VCALENDAR', 'text/calendar', '')


def test_redirect_cap(monkeypatch):
    monkeypatch.setattr(sc, '_resolve_host', _map({'loop.test': '93.184.216.34'}))
    calls = _patch_requests(
        monkeypatch,
        {'https://loop.test/': _Resp(302, {'Location': 'https://loop.test/'})})
    body, ctype, err = sc._default_http_get('https://loop.test/')
    assert err == 'too_many_redirects'
    assert len(calls) == sc.FETCH_MAX_REDIRECTS + 1


def test_overall_deadline(monkeypatch):
    monkeypatch.setattr(sc, '_resolve_host', _map({'slow.test': '93.184.216.34'}))
    _patch_requests(monkeypatch, {'https://slow.test/': _Resp(200, {}, b'x')})
    t = iter([0, 0, 1000, 1000, 1000, 1000])
    monkeypatch.setattr(sc.time, 'monotonic', lambda: next(t))
    body, ctype, err = sc._default_http_get('https://slow.test/')
    assert err == 'fetch_deadline'


def test_refresh_for_user_budget_keeps_stored_data():
    class DB:
        def list_school_calendars_for_user(self, uid):
            return [{'id': 1, 'status': 'active',
                     'feed_url': 'https://x.test/a.ics', 'school_key': 'k'}]

        def touch_school_calendar(self, *a, **k):
            raise AssertionError('must not touch when budget is spent')
    out = sc.refresh_for_user(DB(), 1, http_get=lambda u: ('', '', 'x'),
                              budget_seconds=-1)
    assert out == {'refreshed': 0, 'skipped': 1, 'errors': 0}


# ---------------- link_fetcher ----------------

def test_link_fetcher_refuses_aaaa_loopback(monkeypatch):
    monkeypatch.setattr(link_fetcher, '_resolve_all',
                        _map({'dual.test': ['93.184.216.34', '::1']}))
    assert link_fetcher.is_safe_url('https://dual.test/x') is False


def test_link_fetcher_refuses_v6_private_and_http(monkeypatch):
    monkeypatch.setattr(link_fetcher, '_resolve_all',
                        _map({'v6.test': 'fd00::1', 'ok.test': '93.184.216.34'}))
    assert link_fetcher.is_safe_url('https://v6.test/') is False
    assert link_fetcher.is_safe_url('http://ok.test/') is False
    assert link_fetcher.is_safe_url('https://ok.test/') is True


# ---------------- images ----------------

def _png_header_only(w, h):
    def chunk(tag, data):
        c = struct.pack('>I', len(data)) + tag + data
        return c + struct.pack('>I', zlib.crc32(tag + data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(b'\x00')) + chunk(b'IEND', b''))


def test_huge_declared_png_refused_before_load():
    assert upload_limits.image_too_big(_png_header_only(13000, 13000)) is True


def test_normal_png_not_refused():
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (100, 100)).save(buf, 'PNG')
    assert upload_limits.image_too_big(buf.getvalue()) is False


def test_ocr_skips_giant_image_without_provider_call():
    import sms_media
    raw = _png_header_only(13000, 13000)

    class Boom:
        def __getattr__(self, n):
            raise AssertionError('provider must not be called')
    out = sms_media.ocr_image_outcome(raw, 'image/png', client=Boom())
    assert out.status == sms_media.STATUS_NO_TEXT
    assert out.reason == 'image_too_large'


# ---------------- zips ----------------

def _zip_with(sizes):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        for i, n in enumerate(sizes):
            zf.writestr('f%d.xml' % i, b'0' * n)
    return buf.getvalue()


def test_zip_with_huge_declared_size_refused():
    raw = _zip_with([60 * 1024 * 1024])
    assert len(raw) < 1024 * 1024
    assert upload_limits.zip_too_big(raw, 'bomb.docx') is True


def test_zip_with_too_many_entries_refused():
    assert upload_limits.zip_too_big(_zip_with([1] * 5001)) is True


def test_small_zip_and_non_zip_ok():
    assert upload_limits.zip_too_big(_zip_with([100, 200])) is False
    assert upload_limits.zip_too_big(b'not a zip') is False


def test_link_fetcher_docx_bomb_not_parsed():
    assert link_fetcher._extract_docx(_zip_with([60 * 1024 * 1024])) == ''


# ---------------- PDFs ----------------

def test_big_pdf_skipped(monkeypatch):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location(
        'gmail_client_real_limits', Path(__file__).parents[1] / 'gmail_client.py')
    gmail_client = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gmail_client)
    cls = gmail_client.GmailClient
    assert cls._PDF_MAX_BYTES == 15 * 1024 * 1024 and cls._PDF_MAX_PAGES == 40
    client = cls.__new__(cls)
    big = base64.urlsafe_b64encode(
        b'%PDF-' + b'0' * (15 * 1024 * 1024 + 1)).decode()
    part = {'mimeType': 'application/pdf', 'filename': 'big.pdf',
            'body': {'data': big}}
    monkeypatch.setattr(client, '_collect_pdf_parts',
                        lambda p, out: out.append(part), raising=False)
    res = client._extract_pdf_text_with_status({}, 'm1')
    assert res['empty'] == 1 and res['empty_filenames'] == ['big.pdf']
    assert res['text'] == ''


# ---------------- request body cap ----------------

def test_max_content_length_and_413():
    import web_server
    assert web_server.app.config['MAX_CONTENT_LENGTH'] == 50 * 1024 * 1024
    client = web_server.app.test_client()
    resp = client.post('/billing/webhook', data=b'x' * (51 * 1024 * 1024),
                       content_type='application/octet-stream')
    assert resp.status_code == 413
    text = resp.get_data(as_text=True)
    assert 'too big' in text
    assert '—' not in text
