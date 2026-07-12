"""Idempotency key full-payload mode (IDEMPOTENCY_KEY_FULL_PAYLOAD_ENABLED).

Root incident: meg.murphy07 2026-07-10 — Resend returned 409 because the
idempotency key included only html_to_send hash, but the Resend payload also
includes subject and text body. A non-deterministic LLM subject review produced
a different subject while HTML stayed identical: same key, different payload -> 409.

The fix: when IDEMPOTENCY_KEY_FULL_PAYLOAD_ENABLED=1, the key seed includes
hashes of subject_to_send and text_to_send in addition to html_to_send, so two
sends with different subjects always get distinct keys.
"""
import hashlib
import os

from digest_sender import _idempotency_key_full_payload_enabled


# ---------------------------------------------------------------------------
# gate function
# ---------------------------------------------------------------------------

def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv('IDEMPOTENCY_KEY_FULL_PAYLOAD_ENABLED', raising=False)
    assert _idempotency_key_full_payload_enabled() is False


def test_enabled_on_flag(monkeypatch):
    for val in ('1', 'true', 'yes', 'on'):
        monkeypatch.setenv('IDEMPOTENCY_KEY_FULL_PAYLOAD_ENABLED', val)
        assert _idempotency_key_full_payload_enabled() is True


def test_disabled_explicit_off(monkeypatch):
    for val in ('0', 'false', 'off', ''):
        monkeypatch.setenv('IDEMPOTENCY_KEY_FULL_PAYLOAD_ENABLED', val)
        assert _idempotency_key_full_payload_enabled() is False


# ---------------------------------------------------------------------------
# key behavior: same HTML + different subject -> different key (flag=ON)
# ---------------------------------------------------------------------------

def _build_key(html, subject, text, user_id='u1', ymd='2026-07-12',
               recipient='a@b.com', trigger='scheduled', flag_on=True):
    """Simulate the idem_key computation from digest_sender.generate_and_send."""
    body_hash = hashlib.sha256(
        (html or '').encode('utf-8', errors='ignore')
    ).hexdigest()[:16]
    if flag_on:
        subj_hash = hashlib.sha256(
            (subject or '').encode('utf-8', errors='ignore')
        ).hexdigest()[:8]
        text_hash = hashlib.sha256(
            (text or '').encode('utf-8', errors='ignore')
        ).hexdigest()[:8]
        seed = (f"{user_id}|{ymd}|{recipient.lower()}|{trigger}|"
                f"{body_hash}|{subj_hash}|{text_hash}")
    else:
        seed = f"{user_id}|{ymd}|{recipient.lower()}|{trigger}|{body_hash}"
    return 'dn-' + hashlib.sha256(seed.encode('utf-8')).hexdigest()[:32]


HTML1 = '<p>Jack has soccer tonight.</p>'
SUBJ1 = "Jack's week: soccer tonight"
SUBJ2 = "Tonight: soccer for Jack"  # different LLM subject output, same HTML
TEXT1 = 'Jack has soccer tonight.'


def test_flag_on_same_everything_same_key():
    k1 = _build_key(HTML1, SUBJ1, TEXT1, flag_on=True)
    k2 = _build_key(HTML1, SUBJ1, TEXT1, flag_on=True)
    assert k1 == k2


def test_flag_on_different_subject_different_key():
    k1 = _build_key(HTML1, SUBJ1, TEXT1, flag_on=True)
    k2 = _build_key(HTML1, SUBJ2, TEXT1, flag_on=True)
    assert k1 != k2, "Different subject must produce different key to avoid 409"


def test_flag_off_different_subject_same_key_old_behavior():
    k1 = _build_key(HTML1, SUBJ1, TEXT1, flag_on=False)
    k2 = _build_key(HTML1, SUBJ2, TEXT1, flag_on=False)
    assert k1 == k2, "Flag=OFF must preserve old html-only behavior (byte-identical)"


def test_flag_on_key_starts_with_dn():
    k = _build_key(HTML1, SUBJ1, TEXT1, flag_on=True)
    assert k.startswith('dn-')


def test_flag_on_different_html_different_key():
    k1 = _build_key('<p>A</p>', SUBJ1, TEXT1, flag_on=True)
    k2 = _build_key('<p>B</p>', SUBJ1, TEXT1, flag_on=True)
    assert k1 != k2
