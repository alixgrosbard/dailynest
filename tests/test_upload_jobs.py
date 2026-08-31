"""Flyer / calendar upload — ACK first, parse off-thread.

Saturday 2026-08-29: a mock-flyer POST /upload sat on a 2GB box that was
already near the ceiling. The one gunicorn worker got SIGKILL (exit 255)
and the parent saw Bad Gateway. These tests pin the contract: the request
thread never calls the parser, photos are accepted, image-only PDFs OCR
instead of bouncing, and picture-to-words uses llm_client.make_client.
"""
import io
import os
import sys
import time
from unittest.mock import patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import upload_jobs
import calendar_pdf_parser
import sms_media


@pytest.fixture(autouse=True)
def _clean_jobs():
    upload_jobs.reset_jobs()
    yield
    upload_jobs.reset_jobs()


def test_classify_pdf_and_photo():
    assert upload_jobs.classify_upload('flyer.PDF') == 'pdf'
    assert upload_jobs.classify_upload('mock.png') == 'image'
    assert upload_jobs.classify_upload('shot.JPG') == 'image'
    assert upload_jobs.classify_upload('x.bin') == ''
    assert upload_jobs.classify_upload('x', '', b'%PDF-1.4') == 'pdf'
    assert upload_jobs.classify_upload('x', '', b'\xff\xd8\xff') == 'image'


def test_parse_upload_image_uses_ocr_then_extract():
    seen = {}

    def _ocr(data, ctype):
        seen['ocr'] = (data, ctype)
        return 'Bake sale Friday 2026-09-04'

    def _extract(text, child_hint=None):
        seen['text'] = text
        seen['hint'] = child_hint
        return ([{'title': 'Bake sale', 'date': '2026-09-04', 'child': 'Jack'}],
                'Bake sale flyer')

    result = upload_jobs.parse_upload(
        b'not-a-real-image', 'flyer.jpg', 'image/jpeg', child_hint='Jack',
        image_ocr=_ocr, events_from_text=_extract)
    assert result['error'] is None
    assert result['events'][0]['title'] == 'Bake sale'
    assert seen['text'] == 'Bake sale Friday 2026-09-04'
    assert seen['hint'] == 'Jack'


def test_parse_upload_unreadable_photo_is_honest():
    result = upload_jobs.parse_upload(
        b'x' * 200, 'flyer.png', 'image/png',
        image_ocr=lambda *a, **k: None,
        events_from_text=lambda *a, **k: ([], ''))
    assert "couldn't read that photo" in result['error'].lower()


def test_start_job_returns_before_parse_finishes():
    started = {'n': 0}
    gate = {'go': False}

    def _slow(*_a, **_k):
        started['n'] += 1
        while not gate['go']:
            time.sleep(0.01)
        return {'events': [{'title': 'A', 'date': '2026-09-01'}],
                'calendar_label': 'A', 'error': None}

    job_id, err = upload_jobs.start_job(
        'user-1', 'cal.pdf', b'%PDF-1.4 ' + b'x' * 200,
        runner=_slow)
    assert err == ''
    assert job_id
    snap = upload_jobs.get_job(job_id, 'user-1')
    assert snap['status'] == 'pending'
    assert started['n'] in (0, 1)
    gate['go'] = True
    for _ in range(50):
        snap = upload_jobs.get_job(job_id, 'user-1')
        if snap and snap['status'] == 'done':
            break
        time.sleep(0.02)
    assert snap['status'] == 'done'
    assert snap['events'][0]['title'] == 'A'
    assert upload_jobs.get_job(job_id, 'someone-else') is None


def test_start_job_busy_when_inflight_full(monkeypatch):
    monkeypatch.setattr(upload_jobs, 'MAX_INFLIGHT', 1)
    gate = {'go': False}

    def _slow(*_a, **_k):
        while not gate['go']:
            time.sleep(0.01)
        return {'events': [], 'calendar_label': '', 'error': None}

    job_id, err = upload_jobs.start_job(
        'u', 'a.pdf', b'%PDF' + b'x' * 200, runner=_slow)
    assert err == ''
    job2, err2 = upload_jobs.start_job(
        'u', 'b.pdf', b'%PDF' + b'x' * 200, runner=_slow)
    assert err2 == 'busy'
    assert job2 == ''
    gate['go'] = True
    for _ in range(50):
        if upload_jobs.get_job(job_id, 'u').get('status') != 'pending':
            break
        time.sleep(0.02)


def test_extract_pdf_text_stops_at_page_cap():
    class _Page:
        def extract_text(self):
            return 'hello date'

    class _Reader:
        def __init__(self, *_a, **_k):
            self.pages = [_Page() for _ in range(50)]

    with patch.object(calendar_pdf_parser, 'MAX_PDF_PAGES', 3):
        with patch('pypdf.PdfReader', _Reader):
            text = calendar_pdf_parser.extract_pdf_text(b'%PDF-fake')
    # Three pages of "hello date", not fifty.
    assert text.count('hello date') == 3


def test_image_only_pdf_falls_back_to_ocr():
    class _Img:
        name = 'img.jpg'
        data = b'\xff\xd8fake'

    class _Page:
        images = [_Img()]

        def extract_text(self):
            return ''

    class _Reader:
        def __init__(self, *_a, **_k):
            self.pages = [_Page()]

    def _ocr(data, ctype):
        assert data == b'\xff\xd8fake'
        return 'Spirit week Friday 2026-09-11'

    with patch('pypdf.PdfReader', _Reader):
        with patch.object(calendar_pdf_parser, 'extract_events_from_text',
                          return_value=([{
                              'title': 'Spirit week',
                              'date': '2026-09-11',
                              'child': 'Family',
                          }], 'Spirit week')):
            result = calendar_pdf_parser.parse_calendar_pdf(
                b'%PDF-fake', ocr=_ocr)
    assert result['error'] is None
    assert result['events'][0]['title'] == 'Spirit week'


def test_ocr_image_uses_llm_client_when_no_client_passed():
    class _Resp:
        content = [type('B', (), {'type': 'text', 'text': 'Bake sale Friday'})()]

    class _Msgs:
        def create(self, **kw):
            self.kw = kw
            return _Resp()

    class _Client:
        def __init__(self):
            self.messages = _Msgs()

    fake = _Client()
    with patch.object(sms_media.llm_client, 'make_client', return_value=fake) as made:
        with patch.object(sms_media.llm_client, 'response_text',
                          return_value='Bake sale Friday'):
            out = sms_media.ocr_image(b'\xff\xd8jpeg', 'image/jpeg')
    assert out == 'Bake sale Friday'
    made.assert_called_once()
    assert fake.messages.kw['messages'][0]['content'][0]['type'] == 'image'


def test_upload_templates_render(app):
    """The waiting page 500'd live: extra_head closed, then a stray endblock.

    Compile every upload template so a broken Jinja file cannot ship again.
    """
    import web_server as ws
    with app.test_request_context('/upload'):
        wait = ws.render_template('upload_working.html', job_id='abc')
        form = ws.render_template(
            'upload.html', user={'display_name': 'Alix'},
            children=[], error=None)
        review = ws.render_template(
            'upload_review.html',
            user={'display_name': 'Alix'}, children=[],
            events=[{'title': 'Bake sale', 'date': '2026-09-04',
                     'child': 'Family', 'all_day': True}],
            events_json='[]', calendar_label='Flyer',
            filename='flyer.jpg', child_hint='Family')
    assert 'Got it. Reading it now.' in wait
    assert 'http-equiv="refresh"' in wait
    assert 'Choose a PDF or a photo' in form
    assert 'Bake sale' in review


def test_upload_post_does_not_call_parser(app, temp_db):
    """The request thread must not parse. A hung model call is a 502."""
    import web_server as ws
    from flask import session

    uid = temp_db.create_user('parent@example.com', 'g-up-1', 'Alix')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1,
                        is_active=1)
    with patch.object(upload_jobs, 'start_job',
                      return_value=('job-test', '')) as start:
        with app.test_request_context(
                '/upload', method='POST',
                data={'file': (io.BytesIO(b'%PDF-1.4 ' + b'x' * 250),
                               'cal.pdf')}):
            session['user_id'] = uid
            resp = ws.upload_calendar()
    start.assert_called_once()
    args, kwargs = start.call_args
    assert args[0] == uid
    assert args[1] == 'cal.pdf'
    assert resp.status_code in (301, 302, 303)
    assert '/upload/working/job-test' in (resp.headers.get('Location') or '')
