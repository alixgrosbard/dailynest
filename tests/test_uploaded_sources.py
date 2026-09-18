"""Owner-bound encrypted retention for confirmed calendar uploads."""
import pytest


def test_upload_source_is_immutable_owner_bound_and_deletes_with_owner(
        temp_db, monkeypatch):
    monkeypatch.setenv(
        'ENCRYPTION_KEY',
        'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    owner = temp_db.create_user('upload-owner@example.com', 'upload-owner')
    other = temp_db.create_user('upload-other@example.com', 'upload-other')
    assert temp_db.save_uploaded_source(
        owner, owner, 'upload-job-123456', 'school.pdf', 'application/pdf', b'%PDF-data')
    saved = temp_db.get_uploaded_source(owner, 'upload-job-123456')
    assert saved['data'] == b'%PDF-data'
    assert saved['source_kind'] == 'user_upload'
    assert temp_db.get_uploaded_source(other, 'upload-job-123456') is None
    # A retry is idempotent and cannot replace the original bytes.
    temp_db.save_uploaded_source(
        owner, owner, 'upload-job-123456', 'school.pdf', 'application/pdf', b'%PDF-data')
    with pytest.raises(ValueError, match='different content'):
        temp_db.save_uploaded_source(
            owner, owner, 'upload-job-123456', 'changed.pdf', 'application/pdf', b'%PDF-data')
    assert temp_db.get_uploaded_source(owner, 'upload-job-123456')['data'] == b'%PDF-data'
    assert temp_db.delete_user(owner)
    assert temp_db.get_uploaded_source(owner, 'upload-job-123456') is None


def test_upload_source_roundtrips_max_size_with_detected_type(temp_db, monkeypatch):
    monkeypatch.setenv(
        'ENCRYPTION_KEY',
        'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    owner = temp_db.create_user('upload-owner@example.com', 'upload-owner')
    data = b'%PDF-' + b'x' * (10 * 1024 * 1024 - 5)
    temp_db.save_uploaded_source(
        owner, owner, 'upload-job-maxsize', 'school.bin', '', data)
    saved = temp_db.get_uploaded_source(owner, 'upload-job-maxsize')
    assert saved['data'] == data
    assert saved['content_type'] == 'application/pdf'


def test_upload_source_tampered_ciphertext_is_unavailable(temp_db, monkeypatch):
    monkeypatch.setenv(
        'ENCRYPTION_KEY',
        'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    owner = temp_db.create_user('upload-owner@example.com', 'upload-owner')
    other = temp_db.create_user('upload-other@example.com', 'upload-other')
    temp_db.save_uploaded_source(
        owner, owner, 'upload-job-tamper', 'school.pdf', 'ignored', b'%PDF-data')
    with temp_db._connection() as conn:
        conn.execute("UPDATE uploaded_sources SET encrypted_content='garbage' "
                     "WHERE user_id=?", (owner,))
    assert temp_db.get_uploaded_source(owner, 'upload-job-tamper') is None
    temp_db.save_uploaded_source(
        owner, owner, 'upload-job-tamper2', 'school.pdf', 'ignored', b'%PDF-data')
    with temp_db._connection() as conn:
        conn.execute("UPDATE uploaded_sources SET submitting_user_id=? "
                     "WHERE source_id=?", (other, 'upload-job-tamper2'))
    assert temp_db.get_uploaded_source(owner, 'upload-job-tamper2') is None


def test_partner_submitter_is_household_bound_and_revoked(temp_db, monkeypatch):
    monkeypatch.setenv(
        'ENCRYPTION_KEY',
        'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    owner = temp_db.create_user('upload-owner@example.com', 'upload-owner')
    partner = temp_db.create_user('upload-partner@example.com', 'upload-partner')
    household = temp_db.get_user(owner)['household_id']
    temp_db.update_user(partner, household_id=household, role='partner')
    source = 'upload-job-partner'
    temp_db.save_uploaded_source(
        owner, partner, source, 'school.pdf', 'ignored', b'%PDF-partner')
    assert temp_db.get_uploaded_source(owner, source) is not None
    assert temp_db.delete_user(partner)
    assert temp_db.get_uploaded_source(owner, source) is None


@pytest.mark.parametrize(('filename', 'content_type', 'data'), [
    ('x.pdf', 'text/plain', b'x'),
    ('x.pdf', 'application/pdf', b''),
    ('x.pdf', 'application/pdf', b'x' * (10 * 1024 * 1024 + 1)),
])
def test_upload_source_rejects_unsafe_artifacts(temp_db, monkeypatch,
                                                 filename, content_type, data):
    monkeypatch.setenv(
        'ENCRYPTION_KEY',
        'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    owner = temp_db.create_user('upload-owner@example.com', 'upload-owner')
    with pytest.raises(ValueError):
        temp_db.save_uploaded_source(
            owner, owner, 'upload-job-123456', filename, content_type, data)
