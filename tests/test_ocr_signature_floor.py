"""Signature-sized ATTACHED images are not sent to the paid vision reader.

An Outlook signature carries image001.png and a row of social icons (16 to 64
px, sometimes 250x90). Each used to be read on every build, and the provider
rejects many of them anyway. Only non-inline attachments are floored; inline
images keep their own window. Switch: OCR_SKIP_SIGNATURE_IMAGES (unset = on).
"""
import base64
import importlib.util
import io
from pathlib import Path

import pytest

import sms_media
from briefing_checkpoints import CheckpointContext, Checkpoints
from database import Database


def _gmail_module():
    path = Path(__file__).parents[1] / 'gmail_client.py'
    spec = importlib.util.spec_from_file_location('sig_floor_real_gmail', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _png(width, height, noisy=False):
    from PIL import Image
    import os
    im = Image.new('RGB', (width, height), (200, 30, 30))
    if noisy:
        im = Image.frombytes('RGB', (width, height),
                             os.urandom(width * height * 3))
    buf = io.BytesIO()
    im.save(buf, format='PNG')
    return buf.getvalue()


def _part(raw, filename='image001.png', declared=None):
    return {'mimeType': 'image/png', 'filename': filename,
            'body': {'data': base64.urlsafe_b64encode(raw).decode('ascii'),
                     'size': len(raw) if declared is None else declared}}


class _Recorder:
    def __init__(self):
        self.reads = []

    def __call__(self, raw, ctype, **kwargs):
        self.reads.append(len(raw))
        return sms_media.OcrOutcome(sms_media.STATUS_TEXT, text='FLYER TEXT',
                                    attempts=1)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv('OCR_SKIP_SIGNATURE_IMAGES', raising=False)
    module = _gmail_module()
    c = module.GmailClient.__new__(module.GmailClient)
    c._inline_image_ocr_enabled = lambda: True
    c._pdf_picture_ocr_enabled = lambda: True
    c._recorder = _Recorder()
    c._ocr_image_outcome = c._recorder
    return c


def test_small_icon_is_skipped_and_never_read(client):
    raw = _png(40, 40)
    label, out = client._image_part_outcome(_part(raw), 'm1')
    assert out.status == sms_media.STATUS_SKIPPED
    assert out.reason == 'signature_size'
    assert client._recorder.reads == []


def test_declared_tiny_size_skips_without_fetching_bytes(client):
    fetched = []
    client._part_image_data = lambda part, mid: fetched.append(mid) or 'x'
    part = {'mimeType': 'image/png', 'filename': 'image002.png',
            'body': {'attachmentId': 'att1', 'size': 900}}
    label, out = client._image_part_outcome(part, 'm1')
    assert out.status == sms_media.STATUS_SKIPPED
    assert out.reason == 'signature_size'
    assert fetched == []
    assert client._recorder.reads == []


def test_wide_logo_with_short_side_under_100_is_skipped(client):
    raw = _png(250, 90, noisy=True)
    assert len(raw) > 4 * 1024
    label, out = client._image_part_outcome(_part(raw), 'm1')
    assert out.status == sms_media.STATUS_SKIPPED
    assert client._recorder.reads == []


def test_real_flyer_reaches_the_paid_reader(client):
    raw = _png(600, 800, noisy=True)
    assert len(raw) > 4 * 1024
    label, out = client._image_part_outcome(_part(raw, 'flyer.png'), 'm1')
    assert out.status == sms_media.STATUS_TEXT
    assert client._recorder.reads == [len(raw)]


def test_switch_off_restores_old_behaviour(client, monkeypatch):
    monkeypatch.setenv('OCR_SKIP_SIGNATURE_IMAGES', '0')
    raw = _png(40, 40)
    label, out = client._image_part_outcome(_part(raw), 'm1')
    assert out.status == sms_media.STATUS_TEXT
    assert client._recorder.reads == [len(raw)]


def test_unreadable_bytes_of_5kb_are_not_skipped(client):
    raw = b'\x00garbage-not-an-image' * 300
    assert len(raw) >= 5 * 1024
    label, out = client._image_part_outcome(_part(raw), 'm1')
    assert out.status == sms_media.STATUS_TEXT
    assert client._recorder.reads == [len(raw)]


def test_inline_image_is_unaffected_by_the_new_floor(client):
    # A 20 KB inline image is under the inline 30 KB window, so it is skipped
    # for ITS reason (size_window), not the attachment floor; a 40 KB inline
    # image with a tiny pixel size still reaches the reader.
    small = _png(40, 40)
    part = {'mimeType': 'image/png',
            'body': {'data': base64.urlsafe_b64encode(small).decode('ascii'),
                     'size': 40 * 1024}}
    label, out = client._image_part_outcome(part, 'm1', inline=True)
    assert out.reason != 'signature_size'
    assert out.status == sms_media.STATUS_SKIPPED  # inline min-bytes window on real bytes
    big = _png(100, 100, noisy=True) + b'\0' * 32 * 1024
    part = {'mimeType': 'image/png',
            'body': {'data': base64.urlsafe_b64encode(big).decode('ascii'),
                     'size': len(big)}}
    label, out = client._image_part_outcome(part, 'm1', inline=True)
    assert out.status == sms_media.STATUS_TEXT


def test_skip_logs_once_per_message(client, capsys):
    for _ in range(5):
        client._image_part_outcome(_part(_png(20, 20)), 'm-log')
    out = capsys.readouterr().out
    assert out.count('skipped signature-size image(s) in m-log') == 1


def test_skipped_image_is_complete_with_empty_text_when_checkpointed(
        client, tmp_path):
    path = tmp_path / 'resume.db'
    Database(str(path))
    store = Checkpoints(str(path), enabled=True, lease_seconds=3600)
    claim = store.claim('family-a', '2026-11-18T11:00:00-05:00', 'daily', 1,
                        'worker', input_manifest={'mailbox': 'family-a'},
                        pipeline_version='sig-floor-test')
    assert claim.acquired
    client._briefing_checkpoint_context = CheckpointContext(
        store, claim.build_id, claim.lease_token)
    payload = {'parts': [_part(_png(40, 40))]}
    text, complete = client._extract_image_parts_checkpointed(payload, 'm1')
    assert (text, complete) == ('', True)
    assert client._recorder.reads == []
    # A second pass finds the saved completion and still reads nothing.
    text, complete = client._extract_image_parts_checkpointed(payload, 'm1')
    assert (text, complete) == ('', True)
    assert client._recorder.reads == []


def test_non_checkpointed_path_returns_empty_without_error(client):
    payload = {'parts': [_part(_png(40, 40))]}
    assert client._extract_image_attachments(payload, 'm1',
                                             _raise_errors=True) == ''
    assert client._recorder.reads == []
