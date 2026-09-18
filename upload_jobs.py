"""Background calendar / flyer upload jobs.

POST /upload used to parse the file on the one gunicorn worker's
request thread. A flyer sitting on a box already near 2GB got the
worker SIGKILL'd, and the parent saw Bad Gateway. Same class as the
Twilio inbound wedge: say we got it, parse off-thread, let /health
still answer.

Pending review jobs live in this process only and are gone on restart. Once
you confirm events, the original upload is retained separately as an
encrypted owner-bound source so you can open it later.
"""

from __future__ import annotations

import secrets
import threading
import time

JOB_TTL_SECONDS = 600
MAX_JOBS = 40
# Each job holds the file bytes until the parse finishes. Two at once is
# already a lot on a 2GB box.
MAX_INFLIGHT = 2
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
# Parsed jobs retain the original upload until the review is confirmed. Keep
# the process-wide cap below the worker's memory danger zone and refuse new
# uploads deterministically when it is reached.
MAX_RETAINED_BYTES = 40 * 1024 * 1024

PDF_EXTENSIONS = ('.pdf',)
IMAGE_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.gif', '.webp')

_JOBS = {}
_JOBS_LOCK = threading.Lock()
_INFLIGHT = 0
_RETAINED_BYTES = 0


def _sweep(now):
    """Caller holds _JOBS_LOCK."""
    global _RETAINED_BYTES
    for k in [k for k, j in _JOBS.items()
              if j.get('status') != 'pending'
              and now - j['created'] > JOB_TTL_SECONDS]:
        job = _JOBS.pop(k, None)
        if job is not None:
            _RETAINED_BYTES = max(
                0, _RETAINED_BYTES - len(job.get('file_bytes') or b''))


def classify_upload(filename, content_type='', data=b''):
    """Return 'pdf', 'image', or ''."""
    name = (filename or '').strip().lower()
    ctype = (content_type or '').split(';')[0].strip().lower()
    if name.endswith(PDF_EXTENSIONS) or ctype == 'application/pdf':
        return 'pdf'
    if name.endswith(IMAGE_EXTENSIONS) or ctype.startswith('image/'):
        return 'image'
    if data[:4] == b'%PDF':
        return 'pdf'
    if data[:2] == b'\xff\xd8' or data[:8] == b'\x89PNG\r\n\x1a\n':
        return 'image'
    return ''


def parse_upload(file_bytes, filename, content_type='', child_hint=None,
                 pdf_parser=None, image_ocr=None, events_from_text=None):
    """Turn uploaded bytes into the calendar parser's result dict.

    Seams are injectable so tests never call a vendor.
    """
    kind = classify_upload(filename, content_type, file_bytes)
    if kind == 'pdf':
        parse = pdf_parser
        if parse is None:
            from calendar_pdf_parser import parse_calendar_pdf
            parse = parse_calendar_pdf
        return parse(file_bytes, child_hint=child_hint)
    if kind != 'image':
        return {
            'events': [],
            'calendar_label': '',
            'error': ("That doesn't look like a PDF or a photo. "
                      "Try a calendar PDF or a picture of the flyer."),
        }
    ocr = image_ocr
    if ocr is None:
        import functools
        from sms_media import ocr_image
        ocr = functools.partial(ocr_image, caller='upload_ocr')
    ctype = (content_type or '').split(';')[0].strip().lower()
    if not ctype.startswith('image/'):
        ext = (filename or '').rsplit('.', 1)[-1].lower()
        ctype = {
            'jpg': 'image/jpeg', 'jpeg': 'image/jpeg',
            'png': 'image/png', 'gif': 'image/gif', 'webp': 'image/webp',
        }.get(ext, 'image/jpeg')
    text = ocr(file_bytes, ctype)
    if not text:
        return {
            'events': [],
            'calendar_label': '',
            'error': ("I couldn't read that photo. Try a clearer picture "
                      "of the flyer itself, or a PDF."),
        }
    extract = events_from_text
    if extract is None:
        from calendar_pdf_parser import extract_events_from_text
        extract = extract_events_from_text
    try:
        events, label = extract(text, child_hint=child_hint)
    except Exception as e:  # noqa: BLE001
        return {
            'events': [],
            'calendar_label': '',
            'error': f"AI extraction failed: {e}",
        }
    if not events:
        return {
            'events': [],
            'calendar_label': label or (filename or 'Flyer'),
            'error': ("We read the flyer but couldn't find any events "
                      "with explicit dates."),
        }
    return {
        'events': events,
        'calendar_label': label or (filename or 'Flyer'),
        'error': None,
    }


def start_job(user_id, filename, file_bytes, content_type='', child_hint=None,
              runner=None):
    """Kick the parse onto a background thread. Returns (job_id, error).

    error is 'busy' when too many parses are already in flight — an
    immediate refusal, never a wait on the request thread.
    """
    global _INFLIGHT, _RETAINED_BYTES
    now = time.time()
    with _JOBS_LOCK:
        _sweep(now)
        retained = len(file_bytes or b'')
        if (retained > MAX_UPLOAD_BYTES
                or _INFLIGHT >= MAX_INFLIGHT or len(_JOBS) >= MAX_JOBS
                or _RETAINED_BYTES + retained > MAX_RETAINED_BYTES):
            return '', 'busy'
        job_id = secrets.token_urlsafe(16)
        _JOBS[job_id] = {
            'created': now,
            'user_id': user_id,
            'filename': filename or '',
            'child_hint': child_hint,
            'status': 'pending',
            'events': [],
            'calendar_label': '',
            'error': None,
            'file_bytes': bytes(file_bytes),
            'content_type': content_type or '',
        }
        _RETAINED_BYTES += retained
        _INFLIGHT += 1

    def _work():
        global _INFLIGHT
        result = {
            'events': [],
            'calendar_label': '',
            'error': "Something went wrong reading that file. Try again.",
        }
        try:
            parse = runner or parse_upload
            result = parse(
                file_bytes, filename, content_type, child_hint)
        except Exception as e:  # noqa: BLE001
            print(f"[upload] job failed: {type(e).__name__}: {e}")
        finally:
            with _JOBS_LOCK:
                _INFLIGHT -= 1
                job = _JOBS.get(job_id)
                if job is not None:
                    job['status'] = 'error' if result.get('error') else 'done'
                    job['events'] = result.get('events') or []
                    job['calendar_label'] = result.get('calendar_label') or ''
                    job['error'] = result.get('error')

    threading.Thread(target=_work, daemon=True, name='upload-parse').start()
    return job_id, ''


def get_job(job_id, user_id, include_bytes=False):
    """Snapshot of one job. None if missing, expired, or not this user."""
    now = time.time()
    with _JOBS_LOCK:
        _sweep(now)
        job = _JOBS.get((job_id or '').strip())
        if job is None or job.get('user_id') != user_id:
            return None
        snapshot = dict(job)
        if not include_bytes:
            snapshot.pop('file_bytes', None)
        return snapshot


def reset_jobs():
    """TEST SEAM. Production never calls this."""
    global _INFLIGHT, _RETAINED_BYTES
    with _JOBS_LOCK:
        _JOBS.clear()
        _INFLIGHT = 0
        _RETAINED_BYTES = 0


def inflight_count():
    with _JOBS_LOCK:
        return _INFLIGHT
