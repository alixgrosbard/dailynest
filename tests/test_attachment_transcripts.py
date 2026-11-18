"""A finished picture read is reused across days (AI-cost plan, Step C).

The per-build checkpoint remembers a read for one build; the next morning's
gather fetched the same flyer bytes and paid the vision model again. These
tests pin the durable per-mailbox store (`attachment_transcripts.py`) and
the one seam every Gmail picture read goes through.
"""
import importlib.util
import os
import sqlite3
from tests.neutral_db import connect as neutral_connect
from tests.neutral_db import table_columns as neutral_table_columns
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import attachment_transcripts as att  # noqa: E402
import sms_media  # noqa: E402


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _plain_store(tmp_path, clock=None, claim_seconds=att.CLAIM_SECONDS):
    """A store with reversible 'encryption' so the tests read rows directly."""
    return att.TranscriptStore(
        str(tmp_path / 'att.db'), clock=clock,
        encrypt=lambda t: 'enc:' + t,
        decrypt=lambda b: b[4:] if b.startswith('enc:') else (_ for _ in ()).throw(ValueError('bad blob')),
        claim_seconds=claim_seconds)


def _text_outcome(text):
    return sms_media.OcrOutcome(sms_media.STATUS_TEXT, text=text, attempts=1)


RAW = b'\x89PNG fake flyer bytes ' * 50
KEY = att.content_key(RAW, 'image/png')
VER = 'ocr-v1|test-model|abc|1500'


# ---------------------------------------------------------------------------
# identity
# ---------------------------------------------------------------------------

def test_content_key_is_stable_and_type_sensitive():
    assert att.content_key(RAW, 'image/png') == att.content_key(RAW, 'IMAGE/PNG; charset=x')
    assert att.content_key(RAW, 'image/png') != att.content_key(RAW, 'image/jpeg')
    assert att.content_key(RAW, 'image/png') != att.content_key(RAW + b'x', 'image/png')


def test_extractor_version_names_model_prompt_and_cap():
    version = att.extractor_version()
    assert version.startswith('ocr-v1|')
    assert str(int(sms_media.MAX_OCR_TOKENS)) in version


def test_extractor_version_changes_when_prompt_changes(monkeypatch):
    before = att.extractor_version()
    monkeypatch.setattr(sms_media, '_OCR_PROMPT', sms_media._OCR_PROMPT + ' changed')
    assert att.extractor_version() != before


# ---------------------------------------------------------------------------
# switches
# ---------------------------------------------------------------------------

def test_reuse_is_on_by_default_and_zero_turns_it_off(monkeypatch, tmp_path):
    monkeypatch.delenv('ATTACHMENT_TRANSCRIPT_REUSE_ENABLED', raising=False)
    monkeypatch.delenv('ATTACHMENT_TRANSCRIPT_REUSE_ACCOUNTS', raising=False)
    assert att.reuse_enabled() is True
    assert att.reuse_enabled_for('u1', str(tmp_path / 'x.db')) is True
    assert isinstance(att.store_for('u1', str(tmp_path / 'x.db')),
                      att.TranscriptStore)
    for off in ('0', 'false', 'No', ' OFF '):
        monkeypatch.setenv('ATTACHMENT_TRANSCRIPT_REUSE_ENABLED', off)
        assert att.reuse_enabled() is False
        assert att.reuse_enabled_for('u1', str(tmp_path / 'x.db')) is False
        assert att.store_for('u1', str(tmp_path / 'x.db')) is None
    monkeypatch.setenv('ATTACHMENT_TRANSCRIPT_REUSE_ENABLED', '1')
    assert att.reuse_enabled() is True


def test_reuse_accounts_narrow_to_named_families(monkeypatch, tmp_path):
    from database import Database
    db = tmp_path / 'users.db'
    with Database(db_path=str(db))._connection() as conn:
        conn.execute("INSERT INTO users (id, email, google_id) VALUES ('u1', 'Alix@Example.com', 'g1')")
        conn.execute("INSERT INTO users (id, email, google_id) VALUES ('u2', 'other@example.com', 'g2')")
    monkeypatch.setenv('ATTACHMENT_TRANSCRIPT_REUSE_ENABLED', '1')
    monkeypatch.setenv('ATTACHMENT_TRANSCRIPT_REUSE_ACCOUNTS', 'alix@example.com')
    assert att.reuse_enabled_for('u1', str(db)) is True
    assert att.reuse_enabled_for('u2', str(db)) is False
    assert att.reuse_enabled_for('', str(db)) is False
    monkeypatch.delenv('ATTACHMENT_TRANSCRIPT_REUSE_ACCOUNTS')
    assert att.reuse_enabled_for('u2', str(db)) is True
    assert isinstance(att.store_for('u2', str(db)), att.TranscriptStore)


# ---------------------------------------------------------------------------
# the store protocol
# ---------------------------------------------------------------------------

def test_miss_then_complete_then_hit_counts_uses(tmp_path):
    store = _plain_store(tmp_path)
    first = store.begin('u1', KEY, VER)
    assert first.status == 'claimed' and first.token

    assert store.complete('u1', KEY, VER, 'Picture Day Oct 3', token=first.token,
                          caller='gmail_image_ocr', message_id='m1') is True

    again = store.begin('u1', KEY, VER)
    assert again.hit and again.text == 'Picture Day Oct 3'
    third = store.begin('u1', KEY, VER)
    assert third.hit

    conn = neutral_connect(store)
    row = conn.execute(
        f'SELECT status, use_count, text_chars, caller, first_message_id, '
        f'claim_token FROM {att.TABLE}').fetchone()
    conn.close()
    assert row == ('complete', 2, len('Picture Day Oct 3'), 'gmail_image_ocr', 'm1', None)


def test_stored_text_is_not_plaintext_on_disk(tmp_path):
    store = _plain_store(tmp_path)
    store.complete('u1', KEY, VER, 'Secret flyer text')
    conn = neutral_connect(store)
    blob, = conn.execute(f'SELECT text_encrypted FROM {att.TABLE}').fetchone()
    conn.close()
    assert blob == 'enc:Secret flyer text'
    assert store.lookup('u1', KEY, VER) == 'Secret flyer text'


def test_second_build_sees_busy_until_the_first_completes(tmp_path):
    store = _plain_store(tmp_path)
    winner = store.begin('u1', KEY, VER, worker='a')
    loser = store.begin('u1', KEY, VER, worker='b')
    assert winner.status == 'claimed'
    assert loser.status == 'busy' and not loser.token

    # The loser waits; nothing there yet -> None inside the bound.
    slept = []
    assert store.wait_for('u1', KEY, VER, timeout=0.05, poll=0.01,
                          sleep=slept.append) is None
    assert slept

    store.complete('u1', KEY, VER, 'done', token=winner.token)
    assert store.wait_for('u1', KEY, VER, timeout=1.0, poll=0.01,
                          sleep=lambda s: None) == 'done'


def test_expired_claim_is_taken_over(tmp_path):
    now = [datetime(2026, 9, 15, 6, 0, tzinfo=timezone.utc)]
    store = _plain_store(tmp_path, clock=lambda: now[0], claim_seconds=60)
    first = store.begin('u1', KEY, VER)
    assert first.status == 'claimed'
    assert store.begin('u1', KEY, VER).status == 'busy'
    now[0] += timedelta(seconds=61)
    second = store.begin('u1', KEY, VER)
    assert second.status == 'claimed' and second.token != first.token


def test_release_frees_a_claim_but_only_with_its_own_token(tmp_path):
    store = _plain_store(tmp_path)
    claim = store.begin('u1', KEY, VER)
    store.release('u1', KEY, VER, 'not-the-token')
    assert store.begin('u1', KEY, VER).status == 'busy'
    store.release('u1', KEY, VER, claim.token)
    assert store.begin('u1', KEY, VER).status == 'claimed'


def test_complete_never_downgrades_an_existing_complete_row(tmp_path):
    store = _plain_store(tmp_path)
    assert store.complete('u1', KEY, VER, 'first answer') is True
    assert store.complete('u1', KEY, VER, 'second answer') is False
    assert store.lookup('u1', KEY, VER) == 'first answer'


def test_complete_without_a_token_still_stores(tmp_path):
    """A build that lost the claim, waited, and read the bytes itself has a
    valid answer; the next morning should not pay for it again."""
    store = _plain_store(tmp_path)
    store.begin('u1', KEY, VER, worker='a')          # someone else's claim
    assert store.complete('u1', KEY, VER, 'read anyway') is True
    assert store.begin('u1', KEY, VER).hit


def test_complete_refuses_blank_text(tmp_path):
    store = _plain_store(tmp_path)
    assert store.complete('u1', KEY, VER, '   ') is False
    assert store.count() == 0


def test_undecryptable_or_tampered_row_is_a_miss(tmp_path):
    store = _plain_store(tmp_path)
    store.complete('u1', KEY, VER, 'real text')
    conn = neutral_connect(store)
    conn.execute(f"UPDATE {att.TABLE} SET text_encrypted = 'garbage'")
    conn.commit()
    conn.close()
    assert store.lookup('u1', KEY, VER) is None
    begun = store.begin('u1', KEY, VER)
    assert begun.status == 'claimed'           # re-claimed, will be re-read

    store2 = _plain_store(tmp_path)
    store2.complete('u2', KEY, VER, 'real text')
    conn = neutral_connect(store2)
    conn.execute(f"UPDATE {att.TABLE} SET text_sha256 = 'wrong' WHERE user_id = 'u2'")
    conn.commit()
    conn.close()
    assert store2.lookup('u2', KEY, VER) is None


def test_rows_are_scoped_to_one_mailbox(tmp_path):
    store = _plain_store(tmp_path)
    store.complete('u1', KEY, VER, 'Alix flyer')
    assert store.lookup('u2', KEY, VER) is None
    assert store.begin('u2', KEY, VER).status == 'claimed'
    assert store.delete_user('u1') == 1
    assert store.lookup('u1', KEY, VER) is None
    assert store.count('u2') == 1


def test_different_extractor_version_is_a_fresh_read(tmp_path):
    store = _plain_store(tmp_path)
    store.complete('u1', KEY, VER, 'old model text')
    assert store.begin('u1', KEY, 'ocr-v1|new-model|zzz|1500').status == 'claimed'


def test_cleanup_ages_out_unused_rows_and_dead_claims(tmp_path):
    now = [datetime(2026, 9, 15, 6, 0, tzinfo=timezone.utc)]
    store = _plain_store(tmp_path, clock=lambda: now[0], claim_seconds=60)
    store.complete('u1', KEY, VER, 'stale')
    store.complete('u1', att.content_key(b'other', 'image/png'), VER, 'fresh')
    store.begin('u1', att.content_key(b'pending', 'image/png'), VER)
    now[0] += timedelta(days=att.RETENTION_DAYS - 1)
    store.begin('u1', att.content_key(b'other', 'image/png'), VER)   # hit refreshes
    now[0] += timedelta(days=2)
    removed = store.cleanup()
    assert removed == 2                          # stale text + dead claim
    assert store.lookup('u1', att.content_key(b'other', 'image/png'), VER) == 'fresh'
    assert store.count() == 1


# ---------------------------------------------------------------------------
# the seam
# ---------------------------------------------------------------------------

def test_read_with_reuse_pays_once_then_reuses(tmp_path):
    store = _plain_store(tmp_path)
    reader = MagicMock(return_value=_text_outcome('Fall Festival Sat 10/4'))

    first = att.read_with_reuse('u1', RAW, 'image/png', reader, store=store,
                                caller='gmail_image_ocr', message_id='m1')
    assert first.status == sms_media.STATUS_TEXT
    assert reader.call_count == 1

    second = att.read_with_reuse('u1', RAW, 'image/png', reader, store=store,
                                 caller='gmail_image_ocr', message_id='m2')
    assert second.status == sms_media.STATUS_TEXT
    assert second.text == 'Fall Festival Sat 10/4'
    assert second.reason == 'reused'
    assert reader.call_count == 1               # no second paid read


def test_read_with_reuse_stores_only_complete_text(tmp_path):
    store = _plain_store(tmp_path)
    for outcome in (
        sms_media.OcrOutcome(sms_media.STATUS_NO_TEXT, attempts=1),
        sms_media.OcrOutcome(sms_media.STATUS_UNCERTAIN, text='cut off',
                             reason='truncated', attempts=1),
        sms_media.OcrOutcome(sms_media.STATUS_FAILED, reason='call_failed',
                             retryable=True, attempts=1),
    ):
        reader = MagicMock(return_value=outcome)
        got = att.read_with_reuse('u1', RAW, 'image/png', reader, store=store)
        assert got is outcome
        assert store.count() == 0                # claim released, nothing kept
        # and the very next ask is a fresh claim, not a wait on a dead claim
        assert store.begin('u1', KEY, VER).status == 'claimed'
        store.release('u1', KEY, VER, store.begin('u1', KEY, VER).token or '')
        conn = neutral_connect(store)
        conn.execute(f'DELETE FROM {att.TABLE}')
        conn.commit()
        conn.close()


def test_read_with_reuse_waits_for_a_busy_claim_then_reuses(tmp_path):
    store = _plain_store(tmp_path)
    version = att.extractor_version()
    other = store.begin('u1', KEY, version, worker='other-build')
    assert other.status == 'claimed'

    def _sleep(_seconds):
        # The other build finishes while we wait.
        store.complete('u1', KEY, version, 'from the other build',
                       token=other.token)

    reader = MagicMock()
    got = att.read_with_reuse('u1', RAW, 'image/png', reader, store=store,
                              wait_timeout=2.0, sleep=_sleep)
    assert got.text == 'from the other build' and got.reason == 'reused'
    reader.assert_not_called()


def test_read_with_reuse_reads_itself_when_the_busy_claim_never_finishes(tmp_path):
    store = _plain_store(tmp_path)
    version = att.extractor_version()
    store.begin('u1', KEY, version, worker='dead-build')
    reader = MagicMock(return_value=_text_outcome('read here'))
    got = att.read_with_reuse('u1', RAW, 'image/png', reader, store=store,
                              wait_timeout=0.0, sleep=lambda s: None)
    assert got.text == 'read here'
    reader.assert_called_once()
    # ...and the answer is kept for tomorrow even though the claim was not ours.
    assert store.lookup('u1', KEY, version) == 'read here'


def test_store_failure_falls_back_to_the_paid_read(tmp_path):
    store = _plain_store(tmp_path)
    store.begin = MagicMock(side_effect=sqlite3.OperationalError('locked'))
    store.complete = MagicMock(side_effect=sqlite3.OperationalError('locked'))
    reader = MagicMock(return_value=_text_outcome('still read'))
    got = att.read_with_reuse('u1', RAW, 'image/png', reader, store=store)
    assert got.text == 'still read'
    reader.assert_called_once()


def test_no_store_or_no_mailbox_means_plain_read(tmp_path):
    reader = MagicMock(return_value=_text_outcome('plain'))
    assert att.read_with_reuse('u1', RAW, 'image/png', reader, store=None).text == 'plain'
    store = _plain_store(tmp_path)
    assert att.read_with_reuse(None, RAW, 'image/png', reader, store=store).text == 'plain'
    assert att.read_with_reuse('u1', b'', 'image/png', reader, store=store).text == 'plain'
    assert reader.call_count == 3
    assert store.count() == 0


def test_run_cleanup_is_fail_soft(tmp_path):
    assert att.run_cleanup(str(tmp_path / 'nonexistent-dir' / 'x.db')) == 0


# ---------------------------------------------------------------------------
# database wiring
# ---------------------------------------------------------------------------

def test_table_is_created_at_boot_and_leaves_with_the_account():
    from database import Database
    assert 'attachment_transcripts' in Database.USER_ID_CLEANUP_TABLES
    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, 'boot.db')
        db = Database(db_path=db_path)
        with db._connection() as conn:
            cols = set(neutral_table_columns(conn, 'attachment_transcripts'))
    assert {'user_id', 'content_key', 'extractor_version', 'status',
            'text_encrypted', 'text_sha256', 'last_used_at'} <= cols


def test_migration_sql_mirrors_the_module_schema():
    path = os.path.join(os.path.dirname(__file__), '..', 'migrations', 'sql',
                        '0052_attachment_transcripts.sql')
    with open(path) as f:
        sql = f.read()
    for col in ('user_id TEXT NOT NULL', 'content_key TEXT NOT NULL',
                'extractor_version TEXT NOT NULL', 'text_encrypted TEXT',
                'use_count INTEGER NOT NULL DEFAULT 0',
                'PRIMARY KEY (user_id, content_key, extractor_version)',
                'idx_attachment_transcripts_last_used'):
        assert col in sql, col


def test_default_encryption_round_trips_through_token_manager(tmp_path):
    """The default codec IS token_manager's (conftest swaps Fernet for a
    round-trip fake, so the wiring is pinned by name, not by ciphertext)."""
    import token_manager
    store = att.TranscriptStore(str(tmp_path / 'enc.db'))
    with patch.object(token_manager, 'encrypt_token',
                      wraps=token_manager.encrypt_token) as enc, \
            patch.object(token_manager, 'decrypt_token',
                         wraps=token_manager.decrypt_token) as dec:
        assert store.complete('u1', KEY, VER, 'Real Fernet round trip') is True
        assert store.lookup('u1', KEY, VER) == 'Real Fernet round trip'
    enc.assert_called_once_with('Real Fernet round trip')
    assert dec.call_count == 1


# ---------------------------------------------------------------------------
# the Gmail seam and the mailbox binding
# ---------------------------------------------------------------------------

def _real_gmail_client():
    path = os.path.join(os.path.dirname(__file__), '..', 'gmail_client.py')
    spec = importlib.util.spec_from_file_location('gmail_client_real_att', path)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception as e:  # deps unavailable in this env
        pytest.skip(f"real gmail_client not importable here: {type(e).__name__}: {e}")
    return mod


def _gmail(mod, user_id=None):
    client = mod.GmailClient.__new__(mod.GmailClient)
    if user_id is not None:
        client._mailbox_user_id = user_id
    return client


def test_gmail_ocr_reuses_a_stored_read_without_a_provider_call(tmp_path, monkeypatch):
    mod = _real_gmail_client()
    store = _plain_store(tmp_path)
    monkeypatch.setattr(att, 'store_for', lambda uid, db_path=None: store)
    paid = MagicMock(return_value=_text_outcome('Meet the Teacher Sep 18 6pm'))
    monkeypatch.setattr(sms_media, 'ocr_image_outcome', paid)

    client = _gmail(mod, user_id='u1')
    first = client._ocr_image_outcome(RAW, 'image/png', allow_vision=True,
                                      message_id='m1')
    second = client._ocr_image_outcome(RAW, 'image/png', allow_vision=True,
                                       message_id='m2')
    assert first.status == sms_media.STATUS_TEXT
    assert second.status == sms_media.STATUS_TEXT
    assert second.reason == 'reused'
    assert paid.call_count == 1


def test_gmail_ocr_without_a_mailbox_never_touches_the_store(tmp_path, monkeypatch):
    mod = _real_gmail_client()
    boom = MagicMock(side_effect=AssertionError('store must not be consulted'))
    monkeypatch.setattr(att, 'store_for', boom)
    paid = MagicMock(return_value=_text_outcome('paid'))
    monkeypatch.setattr(sms_media, 'ocr_image_outcome', paid)
    client = _gmail(mod)               # no _mailbox_user_id
    got = client._ocr_image_outcome(RAW, 'image/png', allow_vision=True)
    assert got.text == 'paid'
    boom.assert_not_called()


def test_gmail_ocr_skipped_when_vision_off_even_with_a_stored_read(tmp_path, monkeypatch):
    mod = _real_gmail_client()
    store = _plain_store(tmp_path)
    store.complete('u1', KEY, att.extractor_version(), 'stored')
    monkeypatch.setattr(att, 'store_for', lambda uid, db_path=None: store)
    client = _gmail(mod, user_id='u1')
    got = client._ocr_image_outcome(RAW, 'image/png', allow_vision=False)
    assert got.status == sms_media.STATUS_SKIPPED


def test_bind_mailbox_tolerates_test_stand_ins():
    import main
    import oneshot_digest
    plain = object()
    assert main._bind_mailbox(plain, 'u1') is plain          # no attribute, no error
    holder = MagicMock()
    assert main._bind_mailbox(holder, 42)._mailbox_user_id == '42'
    assert main._bind_mailbox(MagicMock(), None)._mailbox_user_id is None
    assert oneshot_digest._bind_mailbox_user(MagicMock(), 'u9')._mailbox_user_id == 'u9'
    assert oneshot_digest._bind_mailbox_user(plain, 'u9') is plain


def test_flags_are_registered_for_admin_flags_page():
    src = open(os.path.join(os.path.dirname(__file__), '..', 'web_server.py')).read()
    assert "('ATTACHMENT_TRANSCRIPT_REUSE_ENABLED', 'killsw', None)" in src
    assert "'ATTACHMENT_TRANSCRIPT_REUSE_ACCOUNTS', 'csv'" in src
    assert "id='attachment_transcripts_cleanup'" in src
