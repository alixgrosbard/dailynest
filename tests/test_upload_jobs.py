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
from urllib.parse import urlsplit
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


def test_start_job_enforces_process_wide_retained_byte_cap(monkeypatch):
    monkeypatch.setattr(upload_jobs, 'MAX_RETAINED_BYTES', 10)
    gate = {'go': False}

    def _slow(*_a, **_k):
        while not gate['go']:
            time.sleep(0.005)
        return {'events': [], 'calendar_label': '', 'error': None}

    first, err = upload_jobs.start_job('u', 'a.pdf', b'123456789', runner=_slow)
    assert err == ''
    second, err = upload_jobs.start_job('u', 'b.pdf', b'123', runner=_slow)
    assert err == 'busy' and second == ''
    gate['go'] = True
    for _ in range(50):
        if upload_jobs.get_job(first, 'u').get('status') != 'pending':
            break
        time.sleep(0.01)
    # Completed jobs still retain their bytes until review/TTL expiry.
    third, err = upload_jobs.start_job('u', 'c.pdf', b'12', runner=_slow)
    assert err == 'busy' and third == ''


def test_expired_pending_job_remains_counted_until_parser_finishes(monkeypatch):
    monkeypatch.setattr(upload_jobs, 'MAX_RETAINED_BYTES', 10)
    clock = {'now': 100.0}
    monkeypatch.setattr(upload_jobs.time, 'time', lambda: clock['now'])
    gate = {'go': False}

    def _slow(*_a, **_k):
        while not gate['go']:
            time.sleep(0.005)
        return {'events': [], 'calendar_label': '', 'error': None}

    first, err = upload_jobs.start_job('u', 'a.pdf', b'123456789', runner=_slow)
    assert err == ''
    clock['now'] += upload_jobs.JOB_TTL_SECONDS + 1
    second, err = upload_jobs.start_job('u', 'b.pdf', b'12', runner=_slow)
    assert (second, err) == ('', 'busy')
    gate['go'] = True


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


def test_upload_declared_oversize_rejected_before_file_access(app, temp_db):
    import web_server as ws
    uid = temp_db.create_user('oversize@example.com', 'g-oversize', 'Alix')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1, is_active=1)
    with app.test_request_context(
            '/upload', method='POST',
            environ_overrides={'CONTENT_LENGTH': str(
                upload_jobs.MAX_UPLOAD_BYTES + 256 * 1024 + 1)}):
        from flask import session
        session['user_id'] = uid
        response = ws.upload_calendar()
    assert 'over 10 MB' in response


def test_upload_file_read_is_bounded(app, temp_db, monkeypatch):
    import web_server as ws
    uid = temp_db.create_user('bounded@example.com', 'g-bounded', 'Alix')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1, is_active=1)

    class RecordingFile:
        filename = 'calendar.pdf'
        mimetype = 'application/pdf'
        def __init__(self):
            self.limit = None
        def read(self, limit=-1):
            self.limit = limit
            return b'%PDF-' + b'x' * 200
        def close(self):
            pass

    uploaded = RecordingFile()
    with app.test_request_context('/upload', method='POST'):
        from flask import session
        session['user_id'] = uid
        monkeypatch.setattr(ws.request, 'files', {'file': uploaded})
        monkeypatch.setattr(upload_jobs, 'start_job',
                            lambda *args, **kwargs: ('job-bounded', ''))
        response = ws.upload_calendar()
        monkeypatch.undo()
    assert response.status_code in (301, 302, 303)
    assert uploaded.limit == upload_jobs.MAX_UPLOAD_BYTES + 1


def test_confirm_uses_server_job_and_retries_partial_events(app, monkeypatch):
    import web_server as ws
    from flask import session

    db = ws.Database()
    monkeypatch.setenv(
        'ENCRYPTION_KEY',
        'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    uid = db.create_user('upload-confirm@example.com', 'g-up-confirm', 'Alix')
    db.update_user(uid, onboarding_complete=1, grandfathered=1, is_active=1)
    job_id = 'job-12345678'
    job = {
        'status': 'done',
        'user_id': uid,
        'filename': 'calendar.bin',
        'content_type': 'text/plain',  # forged header is ignored by storage
        'file_bytes': b'%PDF-1.7 calendar',
        'calendar_label': 'School calendar',
        'events': [
            {'title': 'First', 'date': '2099-09-01', 'child': 'Family'},
            {'title': 'Second', 'date': '2099-09-02', 'child': 'Family'},
        ],
    }
    monkeypatch.setattr(upload_jobs, 'get_job',
                        lambda requested, owner, include_bytes=False:
                        job if requested == job_id and owner == uid else None)
    original_add = ws.Database.add_pending_event
    failed = {'once': True}

    def flaky_add(self, *args, **kwargs):
        if failed['once']:
            failed['once'] = False
            raise RuntimeError('injected write failure')
        return original_add(self, *args, **kwargs)

    monkeypatch.setattr(ws.Database, 'add_pending_event', flaky_add)
    with app.test_request_context('/upload/confirm', method='POST', data={
            'job_id': job_id, 'keep': ['0', '1'],
            'events_json': '[{"title":"attacker","date":"2099-01-01"}]'}):
        session['user_id'] = uid
        first = ws.upload_calendar_confirm()
        assert first.status_code in (301, 302, 303)
    # Retry after an injected partial failure. The first exact per-index
    # identity is added once, and the second is added on the same retry.
    with app.test_request_context('/upload/confirm', method='POST', data={
            'job_id': job_id, 'keep': ['0', '1']}):
        session['user_id'] = uid
        second = ws.upload_calendar_confirm()
        assert second.status_code in (301, 302, 303)
    with db._connection() as conn:
        rows = conn.execute(
            "SELECT title,start_time,source_email_id FROM pending_events "
            "WHERE user_id=? ORDER BY start_time", (uid,)).fetchall()
    assert [(r[0], r[1]) for r in rows] == [
        ('First', '2099-09-01'), ('Second', '2099-09-02')]
    assert rows[0][2] == rows[1][2]
    assert rows[0][2].startswith('upload-')


def test_partner_confirmation_uses_primary_state_and_downloads_source(app,
                                                                      monkeypatch):
    from digest_sender import DigestSender
    import web_server as ws

    monkeypatch.setenv(
        'ENCRYPTION_KEY',
        'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    monkeypatch.setenv('SECRET_KEY', 'upload-test-secret')
    db = ws.Database()
    owner = db.create_user('primary-upload@example.com', 'g-primary-upload', 'Primary')
    partner = db.create_user('partner-upload@example.com', 'g-partner-upload', 'Partner')
    db.update_user(owner, onboarding_complete=1, grandfathered=1, is_active=1)
    db.update_user(partner, onboarding_complete=1, grandfathered=1, is_active=1)
    db.update_user(partner, household_id=db.get_user(owner)['household_id'], role='partner')
    job_id = 'job-partner1234'
    job = {'status': 'done', 'user_id': partner, 'filename': 'x.pdf',
           'content_type': 'ignored', 'file_bytes': b'%PDF-partner',
           'calendar_label': 'Shared calendar',
           'events': [{'title': 'Shared event', 'date': '2099-09-03'}]}
    monkeypatch.setattr(upload_jobs, 'get_job',
                        lambda requested, requester, include_bytes=False:
                        job if requested == job_id and requester == partner else None)
    with app.test_request_context('/upload/confirm', method='POST',
                                  data={'job_id': job_id, 'keep': ['0']}):
        from flask import session
        session['user_id'] = partner
        ws.upload_calendar_confirm()
    with db._connection() as conn:
        row = conn.execute(
            "SELECT event_id,source_email_id FROM pending_events WHERE user_id=?",
            (owner,)).fetchone()
    assert row and row[1] == 'upload-' + job_id
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=owner)
    item = {'event_id': row[0], 'source_email_id': row[1],
            'source_subject': 'Uploaded calendar'}
    url = sender._v2_source_url(row[1], item=item)
    assert sender._v2_source_link_label(item) == 'See source'
    response = app.test_client().get(urlsplit(url).path + '?' + urlsplit(url).query)
    assert response.status_code == 200
    assert response.data == b'%PDF-partner'
    db.update_user(partner, is_active=0)
    assert app.test_client().get(
        urlsplit(url).path + '?' + urlsplit(url).query).status_code == 404
    db.update_user(partner, is_active=1)
    assert app.test_client().get(
        urlsplit(url).path + '?' + urlsplit(url).query).status_code == 200


@pytest.mark.parametrize('job_mode', ['expired', 'cross-owner'])
def test_confirm_rejects_expired_or_cross_owner_job_without_items(app,
                                                                  monkeypatch,
                                                                  job_mode):
    import web_server as ws
    from flask import session

    db = ws.Database()
    owner = db.create_user('confirm-owner@example.com', 'g-confirm-owner', 'Owner')
    other = db.create_user('confirm-other@example.com', 'g-confirm-other', 'Other')
    job_id = 'job-reject1234'
    job = {'status': 'done', 'user_id': other, 'filename': 'x.pdf',
           'content_type': 'application/pdf', 'file_bytes': b'%PDF-x',
           'events': [{'title': 'Should not save', 'date': '2099-09-04'}]}
    monkeypatch.setattr(upload_jobs, 'get_job',
                        lambda requested, requester, include_bytes=False:
                        (None if job_mode == 'expired' else
                         (job if requester == other else None)))
    with app.test_request_context('/upload/confirm', method='POST',
                                  data={'job_id': job_id, 'keep': ['0']}):
        session['user_id'] = owner
        ws.upload_calendar_confirm()
    with db._connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM pending_events WHERE user_id=?",
                            (owner,)).fetchone()[0] == 0


def test_confirm_retention_failure_writes_no_items(app, monkeypatch):
    import web_server as ws
    from flask import session

    db = ws.Database()
    owner = db.create_user('retention-owner@example.com', 'g-retention-owner', 'Owner')
    job_id = 'job-retention1'
    job = {'status': 'done', 'user_id': owner, 'filename': 'x.pdf',
           'content_type': 'application/pdf', 'file_bytes': b'%PDF-x',
           'events': [{'title': 'Should not save', 'date': '2099-09-05'}]}
    monkeypatch.setattr(upload_jobs, 'get_job',
                        lambda requested, requester, include_bytes=False: job)
    monkeypatch.setattr(ws.Database, 'save_uploaded_source',
                        lambda *_args, **_kwargs: (_ for _ in ()).throw(
                            ValueError('retention unavailable')))
    with app.test_request_context('/upload/confirm', method='POST',
                                  data={'job_id': job_id, 'keep': ['0']}):
        session['user_id'] = owner
        ws.upload_calendar_confirm()
    with db._connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM pending_events WHERE user_id=?",
                            (owner,)).fetchone()[0] == 0
