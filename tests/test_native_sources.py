"""Saved originals survive mailbox loss without granting other-account access."""
import pytest

from tests.test_database_dual import db, _make_user


@pytest.fixture
def archive(db, monkeypatch):
    monkeypatch.setenv('NATIVE_SOURCE_RETENTION_ENABLED', '1')
    monkeypatch.setenv('ENCRYPTION_KEY', 'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    owner, partner, stranger = (_make_user(db) for _ in range(3))
    db.update_user(partner, household_id=db.get_user(owner)['household_id'], role='partner')
    for mailbox in (owner, partner):
        db.add_pending_event('item-' + mailbox, 'Source fact ' + mailbox, '2099-10-10',
                             user_id=owner, source_email_id='native-original',
                             source_mailbox_user_id=mailbox)
    return db, owner, partner, stranger


def save(db, owner, mailbox, source='native-original', body='Original body'):
    return db.save_native_source(owner, source, mailbox, 'Original subject',
                                 'School sender', body, '', False)


def test_native_retention_requires_explicit_enable(db, monkeypatch):
    import native_sources
    monkeypatch.delenv('NATIVE_SOURCE_RETENTION_ENABLED', raising=False)
    monkeypatch.delenv('ENCRYPTION_KEY', raising=False)
    assert not native_sources.enabled()
    assert save(db, 'unselected', 'unselected') is None


def test_native_snapshot_requires_saved_exact_item(archive):
    db, owner, partner, stranger = archive
    with pytest.raises(ValueError, match='back a saved item'):
        save(db, owner, partner, source='unselected-inbox-message')
    with pytest.raises(ValueError, match='not authorized'):
        save(db, owner, stranger)
    assert db.get_native_source(owner, 'unselected-inbox-message', partner) is None


def test_first_snapshot_is_immutable_and_mailbox_collision_is_isolated(archive):
    db, owner, partner, stranger = archive
    save(db, owner, owner, body='Primary original')
    save(db, owner, partner, body='Partner original')
    save(db, owner, partner, body='Later changed intake')
    assert db.get_native_source(owner, 'native-original', partner)['body'] == 'Partner original'
    assert db.get_native_source(owner, 'native-original', owner)['body'] == 'Primary original'
    assert db.get_native_source(stranger, 'native-original', partner) is None
    assert db.get_native_source(partner, 'native-original', partner) is None


@pytest.mark.parametrize('change', ['leave', 'inactive', 'owner_inactive'])
def test_current_membership_and_active_accounts_gate_archive_reads(archive, change):
    db, owner, partner, stranger = archive
    save(db, owner, partner)
    if change == 'leave':
        db.update_user(partner, household_id=db.get_user(stranger)['household_id'])
    else:
        db.update_user(owner if change == 'owner_inactive' else partner, is_active=0)
    assert db.get_native_source(owner, 'native-original', partner) is None


@pytest.mark.parametrize('delete_mailbox', [False, True])
def test_account_deletion_removes_archive(archive, delete_mailbox):
    db, owner, partner, _ = archive
    save(db, owner, partner)
    assert db.delete_user(partner if delete_mailbox else owner)
    assert db.get_native_source(owner, 'native-original', partner) is None
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute('SELECT COUNT(*) FROM native_email_sources')
        assert cur.fetchone()[0] == 0


def test_ciphertext_transplant_cannot_change_mailbox_binding(archive):
    db, owner, partner, _ = archive
    save(db, owner, owner)
    save(db, owner, partner)
    mark = '%s' if hasattr(db, '_dict_cursor') else '?'
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(f'UPDATE native_email_sources SET encrypted_content='
                    f'(SELECT encrypted_content FROM native_email_sources WHERE mailbox_user_id={mark}) '
                    f'WHERE mailbox_user_id={mark}', (owner, partner))
    with pytest.raises(ValueError, match='could not be verified'):
        db.get_native_source(owner, 'native-original', partner)


def test_no_key_means_no_archive_write(archive, monkeypatch):
    db, owner, partner, _ = archive
    monkeypatch.delenv('ENCRYPTION_KEY')
    with pytest.raises(ValueError, match='not configured'):
        save(db, owner, partner)
    with db._connection() as conn:
        cur=conn.cursor();cur.execute('SELECT COUNT(*) FROM native_email_sources')
        assert cur.fetchone()[0] == 0


@pytest.mark.parametrize('change', ['owner_inactive', 'partner_left', 'primary_changed'])
def test_forward_archive_read_rechecks_authorization_on_both_backends(archive, change):
    db, owner, partner, stranger = archive
    db.save_submitted_source(owner,'fwd-source',partner,'Subject','Sender','Body')
    if change=='owner_inactive':
        db.update_user(owner,is_active=0)
    elif change=='partner_left':
        db.update_user(partner,household_id=db.get_user(stranger)['household_id'])
    else:
        mark='%s' if hasattr(db,'_dict_cursor') else '?'
        household_id=db.get_user(owner)['household_id']
        with db._connection() as conn:
            cur=conn.cursor()
            cur.execute(f'UPDATE households SET primary_user_id={mark} WHERE id={mark}',(partner,household_id))
    assert db.get_submitted_source(owner,'fwd-source') is None


def test_real_encryption_and_restart_outside_suite_mock(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path
    script = '''
from database import Database
import sys
db=Database(sys.argv[1])
uid=db.create_user('native-encryption@example.com','native-encryption')
db.add_pending_event('event','Event','2099-10-10',user_id=uid,
                     source_email_id='native-message',source_mailbox_user_id=uid)
db.save_native_source(uid,'native-message',uid,'PRIVATE SUBJECT','SENDER','PRIVATE BODY')
with db._connection() as c:
    encrypted=c.execute('SELECT encrypted_content FROM native_email_sources').fetchone()[0]
assert 'PRIVATE' not in encrypted
assert encrypted.startswith('gAAAA')
reopened=Database(sys.argv[1])
assert reopened.get_native_source(uid,'native-message',uid)['body']=='PRIVATE BODY'
'''
    env=dict(os.environ, ENCRYPTION_KEY='MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=',
             NATIVE_SOURCE_RETENTION_ENABLED='1')
    result=subprocess.run([sys.executable,'-c',script,str(tmp_path/'native.db')],
                          cwd=Path(__file__).resolve().parents[1], env=env,
                          capture_output=True,text=True)
    assert result.returncode == 0, result.stderr
