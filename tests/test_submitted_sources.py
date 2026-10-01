"""Forward originals survive extraction and obey exact ownership and deletion."""
import os
from pathlib import Path
import subprocess
import sys

import pytest
from tests.neutral_db import reopen as neutral_reopen

import forward_in
from database import Database


@pytest.fixture
def source_account(temp_db, monkeypatch):
    monkeypatch.setenv('ENCRYPTION_KEY', 'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    uid = temp_db.create_user('source-owner@example.com', 'source-owner')
    return temp_db, uid


def save(db, uid, source='fwd-original', submitter=None, **values):
    return db.save_submitted_source(uid, source, submitter or uid,
                                   values.get('subject', 'Original subject'),
                                   values.get('sender', 'School <school@example.com>'),
                                   values.get('body', 'Original body'),
                                   values.get('truncated', False))


def test_exact_owner_immutable_content_idempotency_and_restart(source_account):
    db, uid = source_account
    stranger = db.create_user('other@example.com', 'other')
    assert save(db, uid) == 'fwd-original'
    assert save(db, uid) == 'fwd-original'
    assert db.get_submitted_source(stranger, 'fwd-original') is None
    assert db.get_submitted_source(uid, 'sms-original') is None
    source = neutral_reopen(db).get_submitted_source(uid, 'fwd-original')
    assert source['source_kind'] == 'forwarded_email'
    assert source['body'] == 'Original body'
    assert source['submitting_user_id'] == uid
    with pytest.raises(ValueError, match='different content'):
        save(db, uid, body='Changed body')
    assert db.get_submitted_source(uid, 'fwd-original') == source
    with db._connection() as con:
        assert con.execute('SELECT COUNT(*) FROM submitted_sources').fetchone()[0] == 1


def test_partner_submitter_scope_and_account_cleanup(source_account):
    db, owner = source_account
    partner = db.create_user('partner@example.com', 'partner')
    outsider = db.create_user('outside@example.com', 'outside')
    household = db.get_user(owner)['household_id']
    db.update_user(partner, household_id=household, role='partner')
    save(db, owner, submitter=partner)
    assert db.get_submitted_source(owner, 'fwd-original')['submitting_user_id'] == partner
    with pytest.raises(ValueError, match='outside this household'):
        save(db, owner, source='fwd-outside', submitter=outsider)
    assert db.get_submitted_source(owner, 'fwd-outside') is None
    assert db.delete_user(partner)
    assert db.get_submitted_source(owner, 'fwd-original') is None
    save(db, owner, source='fwd-owner')
    assert db.delete_user(owner)
    assert db.get_submitted_source(owner, 'fwd-owner') is None


def test_encrypted_binding_rejects_transplant(source_account):
    db, uid = source_account
    save(db, uid, source='fwd-first')
    save(db, uid, source='fwd-second')
    with db._connection() as con:
        con.execute("UPDATE submitted_sources SET encrypted_content=(SELECT encrypted_content FROM submitted_sources WHERE source_id='fwd-first') WHERE source_id='fwd-second'")
    with pytest.raises(ValueError, match='could not be verified'):
        db.get_submitted_source(uid, 'fwd-second')


def test_save_precedes_parser_and_canonical_forward_id_overrides_writer(source_account):
    db, uid = source_account
    user = db.get_user(uid)
    email = {'subject':'Actual subject', 'sender':'Actual sender', 'body':'Actual body'}
    class Parser:
        def parse_emails(self, emails):
            assert db.get_submitted_source(uid, 'fwd-canonical')['body'] == 'Actual body'
            return {'events':[{'title':'Future outing','date':'2099-10-10','gmail_id':'wrong-mail'}],
                    'action_items':[{'task':'Return form','deadline':'2099-10-10','gmail_id':'wrong-mail'}]}
    assert forward_in.ingest_synthetic_email(db, user, uid, email, 'fwd-canonical',
                                            parser_factory=lambda *_: Parser()) == (1,1)
    with db._connection() as con:
        for table in ('pending_events','action_items'):
            source, subject = con.execute(f'SELECT source_email_id,source_subject FROM {table} WHERE user_id=?', (uid,)).fetchone()
            assert (source, subject) == ('fwd-canonical','Actual subject')


def test_missing_key_prevents_parser_and_item_persistence(source_account, monkeypatch):
    db, uid = source_account
    monkeypatch.delenv('ENCRYPTION_KEY')
    called = []
    with pytest.raises(ValueError, match='not configured'):
        forward_in.ingest_synthetic_email(db, db.get_user(uid), uid,
            {'body':'Private body'}, 'fwd-no-key', parser_factory=lambda *_: called.append(1))
    assert called == []
    with db._connection() as con:
        assert con.execute('SELECT COUNT(*) FROM submitted_sources').fetchone()[0] == 0
        assert con.execute('SELECT COUNT(*) FROM pending_events').fetchone()[0] == 0


@pytest.mark.parametrize('kind', ['event','action'])
def test_mailbox_is_explicit_and_legacy_rows_remain_unknown(source_account, kind):
    db, uid = source_account
    if kind == 'event':
        db.add_pending_event('old','Old fact','2099-10-10',user_id=uid,source_email_id='old-mail')
        db.add_pending_event('new','Separate fact','2099-10-11',user_id=uid,source_email_id='new-mail',source_mailbox_user_id=uid)
        get = db.get_pending_event
    else:
        db.add_action_item('old','Old task',uid,source_email_id='old-mail')
        db.add_action_item('new','Separate task',uid,source_email_id='new-mail',source_mailbox_user_id=uid)
        get = db.get_action_item
    assert get('old')['source_mailbox_user_id'] is None
    assert get('new')['source_mailbox_user_id'] == uid


@pytest.mark.parametrize('kind', ['event','action'])
def test_exact_controls_keep_selected_sources_mailbox(source_account, kind):
    db, uid = source_account
    row = {'source_email_id':'first-mail', 'gmail_id':'first-mail', 'source_mailbox_user_id':uid,
           'source_subject':'First source', 'child':'Kid',
           'title':'Original outing', 'task':'Return original form',
           'date':'2099-10-10', 'deadline':'2099-10-10'}
    first = db.persist_digest_control_row(uid, kind, row, 'original')
    assert first['source_mailbox_user_id'] == uid
    again = db.persist_digest_control_row(uid, kind,
        dict(row,source_email_id='different-mail',gmail_id='different-mail',source_mailbox_user_id='other-mailbox'), 'other')
    assert again['source_email_id'] == 'first-mail'
    assert again['source_mailbox_user_id'] == uid


@pytest.mark.parametrize('kind', ['event','action'])
@pytest.mark.parametrize('new_mailbox', ['verified-new-mailbox',None])
def test_quote_correction_binds_new_mailbox_or_keeps_it_unknown(source_account, kind, new_mailbox):
    from oneshot_digest import attach_source_from_store, attach_source_from_emails
    db, uid = source_account
    row = {'source_email_id':'1a23456789abcdef', 'gmail_id':'1a23456789abcdef', 'source_mailbox_user_id':'old-mailbox',
           'source_subject':'Old source', 'child':'Kid',
           'title':'Riverside soccer practice', 'task':'Return Riverside medical permission form',
           'date':'2099-10-10', 'deadline':'2099-10-10'}
    first = db.persist_digest_control_row(uid, kind, row, 'original')
    key = 'events' if kind == 'event' else 'action_items'
    quote = 'Riverside soccer practice families must return the signed medical permission form by Thursday.'
    current = {key:[dict(row,source_quote=quote)]}
    attach_source_from_store(current, open_events=[first] if kind=='event' else [],
                             open_actions=[first] if kind=='action' else [],require_exact=True)
    source = {'gmail_id':'2a23456789abcdef','subject':'Correct source',
              'sender':'coach@example.com','body':quote,
              'source_mailbox_user_id':new_mailbox}
    attach_source_from_emails(current,[source],require_subject_proof=True)
    corrected = db.persist_digest_control_row(uid,kind,current[key][0],'unused')
    assert corrected['source_email_id'] == source['gmail_id']
    assert corrected['source_mailbox_user_id'] == new_mailbox
    getter = db.get_pending_event if kind=='event' else db.get_action_item
    assert getter('original')['source_mailbox_user_id'] == new_mailbox


def test_sms_cannot_be_relabelled_as_gmail_by_parser(source_account):
    db, uid = source_account
    class Parser:
        def parse_emails(self, emails):
            return {'events':[{'title':'Texted outing','date':'2099-10-10','gmail_id':'fake-mail'}],
                    'action_items':[{'task':'Texted task','gmail_id':'fake-mail'}]}
    assert forward_in.ingest_synthetic_email(db, db.get_user(uid), uid,
        {'body':'Actual text','subject':'Text message','sender':'text'}, 'sms-real',
        parser_factory=lambda *_: Parser()) == (1,1)
    with db._connection() as con:
        for table in ('pending_events','action_items'):
            row = con.execute(f'SELECT source_email_id,source_subject FROM {table} WHERE user_id=?',(uid,)).fetchone()
            assert row == ('sms-real','Text message')
        assert con.execute('SELECT COUNT(*) FROM submitted_sources').fetchone()[0] == 0


def test_real_fernet_ciphertext_and_schema_survive_new_process(tmp_path):
    # conftest replaces Fernet with enc:plaintext. A clean process is necessary
    # to prove actual encryption rather than accidentally grade that mock.
    program = '''
import os, sqlite3, sys
from cryptography.fernet import Fernet
os.environ['ENCRYPTION_KEY'] = Fernet.generate_key().decode()
from database import Database
db=Database(sys.argv[1]); uid=db.create_user('local@example.com','local')
db.save_submitted_source(uid,'fwd-real',uid,'PRIVATE_SUBJECT','PRIVATE_SENDER','PRIVATE_BODY')
with db._connection() as con:
    cipher=con.execute('SELECT encrypted_content FROM submitted_sources').fetchone()[0]
assert 'PRIVATE_' not in cipher
assert db.get_submitted_source(uid,'fwd-real')['body']=='PRIVATE_BODY'
Database._initialized_dbs.clear()
assert Database(sys.argv[1]).get_submitted_source(uid,'fwd-real')['subject']=='PRIVATE_SUBJECT'
'''
    result = subprocess.run([sys.executable, '-c', program, str(tmp_path / 'real.db')],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
