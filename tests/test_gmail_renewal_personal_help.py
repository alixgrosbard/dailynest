"""Synthetic help approvals never contact a provider."""
import hashlib
import json
from datetime import datetime,timedelta,timezone
import pytest

NOW=datetime(2026,10,29,14,tzinfo=timezone.utc)


def prepared(db):
    uid=db.create_user('synthetic@example.com','google-synthetic')
    db.upsert_user_tokens(uid,'test-access','test-refresh')
    with db._connection() as conn:
        conn.execute("UPDATE users SET onboarding_complete=1,stripe_subscription_id='sub_test',reauth_required_at='2026-10-01T14:00:00Z' WHERE id=?",(uid,))
    for stage,at in ((1,'2026-10-01T14:00:00Z'),(2,'2026-10-15T14:00:00Z')):
        db.insert_lifecycle_send(id=f'old-{stage}',user_id=uid,campaign='gmail_renewal_recovery',step=f'recovery_{stage}',episode_id='2026-10-01T14:00:00Z',send_status='sent',provider_message_id=f'old-provider-{stage}',created_at=at)
    manifest={'schema_version':1,'actions':[{'email':'synthetic@example.com','user_id':uid,'episode_id':'2026-10-01T14:00:00Z',
        'scope':'Customer','proposed_extra_help':True,'send_approval':'approved',
        'draft':{'subject':'Synthetic help','body':'Synthetic approved body.','button':'Reconnect Gmail'}}]}
    return uid,manifest


def call(db,manifest,**kwargs):
    from gmail_renewal_personal_help import deliver_personal_help,copy_sha256
    raw=json.dumps(manifest).encode()
    return deliver_personal_help(db,raw,recipient='synthetic@example.com',now=NOW,
        approved_manifest_sha256=hashlib.sha256(raw).hexdigest(),approved_recipient='synthetic@example.com',
        approved_copy_sha256=copy_sha256(manifest['actions'][0]['draft']),**kwargs)


def test_dry_run_has_no_mutations_or_transport(temp_db,monkeypatch):
    import email_service
    uid,manifest=prepared(temp_db)
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    monkeypatch.setattr(email_service,'send_customer_email',lambda **kw:pytest.fail('dry-run sent'))
    result=call(temp_db,manifest)
    assert result['execute'] is False
    with temp_db._connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM lifecycle_sends').fetchone()[0]==2
        assert conn.execute('SELECT COUNT(*) FROM gmail_renewal_outreach').fetchone()[0]==0


def test_owned_disconnected_customer_can_send_once_with_receipts(temp_db,monkeypatch):
    import email_service
    uid,manifest=prepared(temp_db)
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    monkeypatch.setenv('SECRET_KEY','synthetic-secret')
    calls=[]
    monkeypatch.setattr(email_service,'send_customer_email',lambda **kw:calls.append(kw) or {'id':'provider-help'})
    result=call(temp_db,manifest,execute=True)
    assert result['status']=='sent'
    assert len(calls)==1 and calls[0]['idempotency_key']
    assert '/renew-gmail/' in calls[0]['html_body']
    assert call(temp_db,manifest,execute=True)['status']=='held'
    assert len(calls)==1
    row=temp_db.get_lifecycle_send(uid,'gmail_renewal_personal_help','help_1','2026-10-01T14:00:00Z')
    assert row['provider_message_id']=='provider-help'
    assert json.loads(row['eligibility'])['recipient_email']=='synthetic@example.com'


@pytest.mark.parametrize('change,reason',[('optout','opted_out'),('suppression','suppressed'),('consent','renewal_completed'),('drift','episode_changed'),('unowned','alternate_recovery_owner'),('approval','manifest_not_approved'),('recent','access_mail_within_24h')])
def test_fresh_help_gates_fail_closed(temp_db,monkeypatch,change,reason):
    uid,manifest=prepared(temp_db)
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    with temp_db._connection() as conn:
        if change=='optout':conn.execute("UPDATE users SET email_unsubscribed_at='2026-10-28' WHERE id=?",(uid,))
        if change=='suppression':conn.execute("INSERT INTO email_suppressions(email) VALUES('synthetic@example.com')")
        if change=='consent':conn.execute("INSERT INTO gmail_renewal_outreach(user_id,expiry_date,consent_completed_at) VALUES(?,'2026-10-01','2026-10-20T14:00:00Z')",(uid,))
        if change=='drift':conn.execute("UPDATE users SET reauth_required_at='2026-10-02T14:00:00Z' WHERE id=?",(uid,))
    if change=='unowned':monkeypatch.delenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED')
    if change=='approval':manifest['actions'][0]['send_approval']='DRAFT ONLY'
    if change=='recent':temp_db.insert_lifecycle_send(id='recent',user_id=uid,campaign='gmail_renewal',step='email_3',episode_id='old',send_status='sent',provider_message_id='recent-msg',created_at=(NOW-timedelta(hours=23)).isoformat())
    result=call(temp_db,manifest,execute=True)
    assert result['status']=='held' and reason in result['holds']


def test_unknown_transport_is_durable_and_never_retried(temp_db,monkeypatch):
    import email_service
    uid,manifest=prepared(temp_db)
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    monkeypatch.setenv('SECRET_KEY','synthetic-secret')
    calls=[]
    def timeout(**kw):
        calls.append(kw)
        raise TimeoutError('synthetic ambiguity')
    monkeypatch.setattr(email_service,'send_customer_email',timeout)
    assert call(temp_db,manifest,execute=True)['status']=='unknown'
    assert call(temp_db,manifest,execute=True)['status']=='held'
    assert len(calls)==1


def test_unrelated_cycle_consent_does_not_close_help(temp_db,monkeypatch):
    uid,manifest=prepared(temp_db)
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    with temp_db._connection() as conn:
        conn.execute("INSERT INTO gmail_renewal_outreach(user_id,expiry_date,consent_completed_at) VALUES(?,'2026-09-01','2026-10-20T14:00:00Z')",(uid,))
    assert 'renewal_completed' not in call(temp_db,manifest)['holds']


def test_help_history_and_callback_reach_tracker_report_and_automatic_gate(temp_db,monkeypatch):
    import email_service
    import business_report
    import gmail_renewal_outreach as automatic
    from gmail_renewal_customer_tracker import build_customer_tracker
    uid,manifest=prepared(temp_db)
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    monkeypatch.setenv('SECRET_KEY','synthetic-secret')
    monkeypatch.setattr(email_service,'send_customer_email',lambda **kw:{'id':'provider-help'})
    assert call(temp_db,manifest,execute=True)['status']=='sent'
    with temp_db._connection() as conn:
        conn.execute("INSERT INTO email_events(event_type,resend_message_id,user_id,recipient_email,occurred_at) VALUES('email.delivered','provider-help',?,'synthetic@example.com','2026-10-29T14:00:02Z')",(uid,))
    row=build_customer_tracker(temp_db,now=NOW)['rows'][0]
    message=next(m for m in row['messages'] if m['campaign']=='gmail_renewal_personal_help')
    assert message['provider_message_id']=='provider-help'
    assert message['template_version']=='personal_help_v1' and message['stage']=='help_1'
    recap=business_report._renewal_history_for_day(temp_db,NOW.date(),NOW+timedelta(hours=2))
    assert recap['accepted']==1 and recap['delivered']==1
    temp_db.mark_gmail_renewal_outreach_completed(uid,'2026-10-01')
    # Give the synthetic callback a deterministic instant newer than this episode.
    with temp_db._connection() as conn:
        conn.execute("UPDATE gmail_renewal_outreach SET consent_completed_at='2026-10-29T14:05:00Z' WHERE user_id=?",(uid,))
    state=automatic._recovery_state(temp_db,temp_db.get_user(uid),NOW.date(),NOW+timedelta(minutes=10))
    assert state['hold_reason']=='renewal_completed'


def test_approved_upcoming_reminder_takes_precedence_over_help(temp_db,monkeypatch):
    uid,manifest=prepared(temp_db)
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    with temp_db._connection() as conn:
        conn.execute("DELETE FROM lifecycle_sends WHERE user_id=? AND step='recovery_2'",(uid,))
        conn.execute("UPDATE lifecycle_sends SET created_at='2026-10-15T14:00:00Z' WHERE user_id=? AND step='recovery_1'",(uid,))
    assert 'approved_reminder_within_24h' in call(temp_db,manifest)['holds']


@pytest.mark.parametrize('at',[datetime(2026,10,31,14,tzinfo=timezone.utc),datetime(2026,11,26,15,tzinfo=timezone.utc),datetime(2026,10,29,15,tzinfo=timezone.utc)])
def test_help_time_gate_holds_weekend_holiday_and_outside_window(temp_db,monkeypatch,at):
    from gmail_renewal_personal_help import deliver_personal_help
    uid,manifest=prepared(temp_db)
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    result=deliver_personal_help(temp_db,json.dumps(manifest).encode(),recipient='synthetic@example.com',now=at)
    assert 'outside_local_business_send_window' in result['holds']


def test_frozen_preventive_cycle_drift_holds_old_draft(temp_db,monkeypatch):
    uid,manifest=prepared(temp_db)
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    with temp_db._connection() as conn:
        conn.execute('UPDATE users SET reauth_required_at=NULL WHERE id=?',(uid,))
    manifest['actions'][0]['episode_id']='2026-10-30'
    temp_db.upsert_gmail_renewal_notice(uid,'2026-11-30','newer-notice','2026-10-28')
    assert 'cycle_changed' in call(temp_db,manifest)['holds']


def test_manifest_and_copy_hash_mismatch_never_claims(temp_db,monkeypatch):
    from gmail_renewal_personal_help import deliver_personal_help
    uid,manifest=prepared(temp_db)
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    result=deliver_personal_help(temp_db,json.dumps(manifest).encode(),recipient='synthetic@example.com',now=NOW,execute=True,
        approved_manifest_sha256='wrong',approved_recipient='synthetic@example.com',approved_copy_sha256='wrong')
    assert 'approval_hash_or_recipient_mismatch' in result['holds']
    assert temp_db.get_lifecycle_send(uid,'gmail_renewal_personal_help','help_1','2026-10-01T14:00:00Z') is None


def test_optout_after_shared_claim_is_rechecked_before_provider(temp_db,monkeypatch):
    import email_service
    import gmail_access_delivery as delivery
    uid,manifest=prepared(temp_db)
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    original=delivery.claim_access_send
    def claim_then_optout(db,**kwargs):
        result=original(db,**kwargs)
        with db._connection() as conn:
            conn.execute("UPDATE users SET email_unsubscribed_at='2026-10-29' WHERE id=?",(uid,))
        return result
    monkeypatch.setattr(delivery,'claim_access_send',claim_then_optout)
    monkeypatch.setattr(email_service,'send_customer_email',lambda **kw:pytest.fail('fresh optout ignored'))
    result=call(temp_db,manifest,execute=True)
    assert result['status']=='held' and 'opted_out' in result['holds']


def test_default_cli_preview_never_constructs_database(temp_db,tmp_path,monkeypatch,capsys):
    from scripts.gmail_renewal_personal_help import main
    from database import Database
    uid,manifest=prepared(temp_db)
    path=tmp_path/'synthetic-draft.json'
    path.write_text(json.dumps(manifest))
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    monkeypatch.setattr(Database,'__init__',lambda *a,**kw:pytest.fail('preview constructed database'))
    capsys.readouterr()
    assert main(['--manifest',str(path),'--recipient','synthetic@example.com','--database-path',str(temp_db.db_path)])==0
    assert json.loads(capsys.readouterr().out)['execute'] is False


def test_partial_receipt_save_blocks_all_retry(temp_db,monkeypatch):
    import email_service
    uid,manifest=prepared(temp_db)
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    monkeypatch.setenv('SECRET_KEY','synthetic-secret')
    calls=[]
    monkeypatch.setattr(email_service,'send_customer_email',lambda **kw:calls.append(kw) or {'id':'accepted-but-not-saved'})
    monkeypatch.setattr(temp_db,'update_lifecycle_send_status',lambda *a,**kw:False)
    assert call(temp_db,manifest,execute=True)['status']=='unknown'
    assert call(temp_db,manifest,execute=True)['status']=='held'
    assert len(calls)==1


def test_non_continuing_service_and_wrong_bound_account_hold(temp_db,monkeypatch):
    uid,manifest=prepared(temp_db)
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    with temp_db._connection() as conn:
        conn.execute('UPDATE users SET stripe_subscription_id=NULL,trial_ends_at=NULL,grandfathered=0 WHERE id=?',(uid,))
    manifest['actions'][0]['user_id']='other-account'
    holds=call(temp_db,manifest,execute=True)['holds']
    assert 'service_not_active' in holds and 'account_changed' in holds


def test_signed_help_link_keeps_exact_account_and_cycle(temp_db,monkeypatch):
    import email_service
    from itsdangerous import URLSafeTimedSerializer
    import re
    uid,manifest=prepared(temp_db)
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    monkeypatch.setenv('SECRET_KEY','synthetic-secret')
    calls=[]
    monkeypatch.setattr(email_service,'send_customer_email',lambda **kw:calls.append(kw) or {'id':'provider-help'})
    assert call(temp_db,manifest,execute=True)['status']=='sent'
    token=re.search(r'/renew-gmail/([^\s]+)',calls[0]['text_body']).group(1)
    payload=URLSafeTimedSerializer('synthetic-secret',salt='gmail-renewal-v1').loads(token)
    assert payload=={'user_id':uid,'expiry_date':'2026-10-01'}


def test_read_only_postgres_adapter_preserves_static_cursor_descriptor(monkeypatch):
    import db_portable
    from scripts.gmail_renewal_personal_help import ReadOnlyDatabase
    calls=[]
    class Cursor:
        def execute(self,sql,params):calls.append((sql,params))
        def fetchone(self):return {'id':'synthetic-user','email':'synthetic@example.com'}
    class Connection:
        def cursor(self,**kwargs):
            assert 'cursor_factory' in kwargs
            return Cursor()
        def close(self):calls.append('closed')
    monkeypatch.setattr(db_portable,'is_postgres',lambda *args:True)
    monkeypatch.setattr(db_portable,'open_readonly_main',lambda *args:Connection())
    reader=ReadOnlyDatabase()
    user=reader.get_user_by_email_ci(' SYNTHETIC@example.com ')
    assert user['id']=='synthetic-user'
    assert calls[0][1]==('synthetic@example.com',)
    assert calls[-1]=='closed'
