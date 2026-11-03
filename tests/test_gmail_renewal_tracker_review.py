"""Regression evidence for the independent review of the private tracker."""
from contextlib import contextmanager
from datetime import date, datetime, timezone
from types import SimpleNamespace
import sqlite3
import threading

import pytest

NOW = datetime(2026,10,26,13,tzinfo=timezone.utc)


def account(db):
    uid = db.create_user('synthetic@example.com','google-synthetic')
    db.upsert_user_tokens(uid,'test-access','test-refresh')
    with db._connection() as conn:
        conn.execute("UPDATE users SET onboarding_complete=1,created_at='2026-05-10',stripe_subscription_id='sub_synthetic' WHERE id=?",(uid,))
        conn.execute("INSERT INTO digest_history(user_id,sent_at,resend_message_id) VALUES(?, '2026-10-25T12:00:00Z','brief')",(uid,))
        conn.execute("INSERT INTO email_events(resend_message_id,event_type,user_id,occurred_at) VALUES('brief','email.delivered',?,'2026-10-25T12:00:01Z')",(uid,))
    return uid


def test_sqlite_source_stays_on_one_snapshot_during_concurrent_callback(temp_db,monkeypatch):
    import gmail_renewal_customer_tracker as tracker
    uid=account(temp_db)
    with temp_db._connection() as conn:
        conn.execute("UPDATE users SET reauth_required_at='2026-10-20T12:00:00Z' WHERE id=?",(uid,))
        conn.execute("INSERT INTO gmail_renewal_outreach(user_id,expiry_date) VALUES(?, '2026-10-20')",(uid,))
    original_read=tracker._read
    callback_done=[]
    def read_then_callback(conn,sql):
        result=original_read(conn,sql)
        if 'AS billing_entitled' in sql:
            def callback():
                with sqlite3.connect(temp_db.db_path,timeout=2) as writer:
                    writer.execute("UPDATE users SET reauth_required_at=NULL WHERE id=?",(uid,))
                    writer.execute("UPDATE user_tokens SET gmail_consent_completed_at='2026-10-26T12:00:00Z',gmail_grant_status='not_reported' WHERE user_id=?",(uid,))
                    writer.execute("UPDATE gmail_renewal_outreach SET consent_completed_at='2026-10-26T12:00:00Z' WHERE user_id=?",(uid,))
                callback_done.append(True)
            thread=threading.Thread(target=callback)
            thread.start()
            thread.join(timeout=5)
            assert not thread.is_alive() and callback_done
        return result
    monkeypatch.setattr(tracker,'_read',read_then_callback)
    source=tracker.load_customer_tracker_source(temp_db)
    assert source['users'][0]['reauth_required_at']=='2026-10-20T12:00:00Z'
    assert source['tokens'][0]['gmail_consent_completed_at'] is None
    assert source['outreach'][0]['consent_completed_at'] is None
    with temp_db._connection() as conn:
        assert conn.execute("SELECT reauth_required_at FROM users WHERE id=?",(uid,)).fetchone()[0] is None


def test_sqlite_loader_reuses_caller_transaction_without_commit_or_rollback(temp_db):
    from gmail_renewal_customer_tracker import load_customer_tracker_source
    uid=account(temp_db)
    conn=sqlite3.connect(temp_db.db_path)
    conn.execute('BEGIN')
    conn.execute("UPDATE users SET display_name='caller uncommitted' WHERE id=?",(uid,))
    @contextmanager
    def connection():
        yield conn
    try:
        source=load_customer_tracker_source(SimpleNamespace(_connection=connection))
        assert conn.in_transaction
        assert source['users'][0]['display_name']=='caller uncommitted'
        with sqlite3.connect(temp_db.db_path) as other:
            assert other.execute('SELECT display_name FROM users WHERE id=?',(uid,)).fetchone()[0]!='caller uncommitted'
    finally:
        conn.rollback()
        conn.close()


@pytest.mark.parametrize('autocommit',[True,False])
def test_postgres_idle_snapshot_begins_repeatable_read_read_only(autocommit):
    from gmail_renewal_customer_tracker import _begin_consistent_read
    executed=[]
    conn=SimpleNamespace(autocommit=autocommit,get_transaction_status=lambda:0,
                         execute=lambda sql:executed.append(sql))
    _begin_consistent_read(conn,'postgres')
    assert len(executed)==1
    assert 'REPEATABLE READ' in executed[0] and 'READ ONLY' in executed[0]
    assert executed[0].startswith('BEGIN' if autocommit else 'SET TRANSACTION')


@pytest.mark.parametrize('isolation,accepted',[('repeatable read',True),('serializable',True),('read committed',False)])
def test_postgres_existing_transaction_never_committed_or_weakened(isolation,accepted):
    from gmail_renewal_customer_tracker import _begin_consistent_read
    executed=[]
    def execute(sql):
        executed.append(sql)
        return SimpleNamespace(fetchone=lambda:(isolation,))
    conn=SimpleNamespace(get_transaction_status=lambda:2,execute=execute)
    if accepted:
        _begin_consistent_read(conn,'postgres')
    else:
        with pytest.raises(RuntimeError,match='consistent'):
            _begin_consistent_read(conn,'postgres')
    assert executed==['SHOW transaction_isolation']


def test_requested_forecast_cycle_matches_actual_sender_but_current_risk_stays(temp_db,monkeypatch):
    import gmail_renewal_customer_tracker as tracker
    import gmail_renewal_outreach as sender
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    uid=account(temp_db)
    temp_db.upsert_gmail_renewal_notice(uid,'2026-10-28','early','2026-10-01')
    temp_db.upsert_gmail_renewal_notice(uid,'2026-11-30','later','2026-10-20')
    current=tracker.build_customer_tracker(temp_db,now=NOW)['rows'][0]
    future=tracker.build_customer_tracker(temp_db,now=NOW,target_day='2026-11-03')['rows'][0]
    preview=next(row for row in sender.preview_renewal_sends(temp_db,date(2026,11,3),now=NOW) if row['user_id']==uid)
    assert future['deadline']==current['deadline']
    assert future['help']==current['help']
    assert future['next_plan']['episode_id']==preview['deadline']=='2026-11-30'
    assert future['next_plan']['local_send_at']==preview['local_send_at']
    assert future['next_plan']['hold_reason']==preview['hold_reason']


def event_source(user_id=None,recipient=None):
    return {'users':[{'id':'u1','email':' Parent@Example.com ','google_id':'g1',
        'timezone':'America/New_York','is_active':1,'onboarding_complete':1,'service_eligible':1,
        'created_at':'2026-05-10'}], 'tokens':[{'user_id':'u1','has_refresh_token':1}],
        'sends':[{'user_id':'u1','campaign':'gmail_renewal','step':'email_1','episode_id':'2026-11-10',
                  'send_status':'sent','provider_message_id':'m1','created_at':'2026-10-14T14:00:00Z'}],
        'events':[{'resend_message_id':'m1','event_type':kind,'user_id':user_id,
                   'recipient_email':recipient,'occurred_at':'2026-10-14T14:01:00Z'}
                  for kind in ('email.delivered','email.opened','email.clicked')]}


@pytest.mark.parametrize('user_id,recipient,accepted',[
    (None,'wrong@example.com',False),('u1','wrong@example.com',False),
    ('wrong','parent@example.com',False),(None,None,False),
    ('u1',None,True),(None,'parent@example.com',True),('u1',' PARENT@example.COM ',True)])
def test_message_events_require_consistent_recipient_and_account(user_id,recipient,accepted):
    from gmail_renewal_customer_tracker import build_customer_tracker,_Snapshot
    data=event_source(user_id,recipient)
    row=build_customer_tracker(data,now=NOW)['rows'][0]
    message=row['messages'][0]
    assert (message['provider_delivery']['status']=='email.delivered') is accepted
    assert message['engagement']['reported_opens']==(1 if accepted else None)
    assert message['engagement']['reported_all_link_clicks']==(1 if accepted else None)
    assert _Snapshot(data).gmail_renewal_engagement('u1','2026-11-10')['opened'] is accepted


def test_loader_includes_event_recipient_and_rejects_wrong_briefing_delivery(temp_db):
    from gmail_renewal_customer_tracker import load_customer_tracker_source
    uid=account(temp_db)
    with temp_db._connection() as conn:
        conn.execute("UPDATE email_events SET user_id=NULL,recipient_email='wrong@example.com' WHERE resend_message_id='brief'")
        conn.execute("INSERT INTO lifecycle_sends(id,user_id,campaign,step,send_status,provider_message_id,episode_id,created_at) VALUES('s1',?,'gmail_renewal','email_1','sent','m1','2026-11-10','2026-10-14')",(uid,))
        conn.execute("INSERT INTO email_events(resend_message_id,event_type,recipient_email) VALUES('m1','email.opened','wrong@example.com')")
    source=load_customer_tracker_source(temp_db)
    assert source['events'][0]['recipient_email']=='wrong@example.com'
    assert source['deliveries']==[]


def test_historical_recovery_date_only_button_is_unknown_not_attributed(temp_db):
    import business_report as br
    uid=account(temp_db)
    with temp_db._connection() as conn:
        conn.execute("INSERT INTO lifecycle_sends(id,user_id,campaign,step,send_status,provider_message_id,episode_id,created_at) VALUES('recovery',?,'gmail_renewal_recovery','recovery_1','sent','recover-msg','2026-10-20T17:00:00Z','2026-10-20T17:01:00Z')",(uid,))
        # Date-only visit may belong to a different same-day recovery link.
        conn.execute("INSERT INTO gmail_renewal_outreach(user_id,expiry_date,link_opened_at) VALUES(?,'2026-10-20','2026-10-20T17:05:00Z')",(uid,))
    result=br._renewal_history_for_day(temp_db,date(2026,10,20),datetime(2026,10,21,13,tzinfo=timezone.utc))
    assert result['accepted']==1
    assert result['button_visits']==0
    assert result['recovery_button_visits'] is None
    assert 'recovery renewal-button visits are unmeasured' in ' '.join(br._renewal_yesterday_lines(result)).lower()


def test_snapshot_adapter_keeps_recovery_date_only_visit_unknown():
    from gmail_renewal_customer_tracker import _Snapshot
    data=event_source('u1','parent@example.com')
    data['outreach']=[{'user_id':'u1','expiry_date':'2026-10-20','link_opened_at':'2026-10-20T17:05:00Z'}]
    result=_Snapshot(data).gmail_renewal_engagement('u1','2026-10-20',
        campaign='gmail_renewal_recovery',episode_id='2026-10-20T17:00:00Z')
    assert result['clicked'] is None


@pytest.mark.parametrize('completed_via',[None,'outreach','notice','token'])
def test_final_receipt_help_survives_corrected_deadline_until_bound_completion(temp_db,monkeypatch,completed_via):
    import gmail_renewal_customer_tracker as tracker
    import business_report as br
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    uid=account(temp_db)
    with temp_db._connection() as conn:
        for stage,at in ((1,'2026-09-23T14:00:00Z'),(2,'2026-10-08T14:00:00Z'),(3,'2026-10-22T14:00:00Z')):
            conn.execute("INSERT INTO lifecycle_sends(id,user_id,campaign,step,send_status,provider_message_id,episode_id,created_at) VALUES(?,?,'gmail_renewal',?,'sent',?,'2026-10-24',?)",(f's{stage}',uid,f'email_{stage}',f'm{stage}',at))
        conn.execute("INSERT INTO gmail_renewal_outreach(user_id,expiry_date) VALUES(?,'2026-10-24')",(uid,))
    temp_db.upsert_gmail_renewal_notice(uid,'2026-11-23','corrected-google-notice','2026-10-24')
    with temp_db._connection() as conn:
        if completed_via=='outreach':
            conn.execute("UPDATE gmail_renewal_outreach SET consent_completed_at='2026-10-23T15:00:00Z' WHERE user_id=?",(uid,))
        elif completed_via=='notice':
            conn.execute("UPDATE gmail_renewal_cycles SET consent_completed_at='2026-10-25T15:00:00Z' WHERE user_id=?",(uid,))
        elif completed_via=='token':
            conn.execute("UPDATE user_tokens SET gmail_consent_completed_at='2026-10-23T15:00:00Z',gmail_grant_status='not_reported' WHERE user_id=?",(uid,))
    current=tracker.build_customer_tracker(temp_db,now=NOW)['rows'][0]
    weekend=tracker.build_customer_tracker(temp_db,now=NOW,target_day='2026-11-07')['rows'][0]
    assert current['help']==weekend['help']
    queue=br._renewal_customer_help(temp_db,NOW)
    if completed_via is None:
        assert current['deadline']['date']=='2026-11-23'
        assert current['help']['priority']=='review'
        assert current['help']['reason']=='personal_help_needed'
        assert current['help']['due_at']=='2026-10-22T14:00:00Z'
        assert queue['items'][0]['action']=='Reminder sequence is finished; offer personal help.'
        assert 'expired' not in queue['items'][0]['action'].lower()
    else:
        assert current['help']['reason']!='personal_help_needed'
        assert not any('Reminder sequence is finished' in item['action'] for item in queue['items'])


@pytest.mark.parametrize('observed,old_deadline,next_business_day',[
    (datetime(2026,10,28,15,tzinfo=timezone.utc),'2026-10-28',date(2026,10,29)),
    (datetime(2026,10,31,13,tzinfo=timezone.utc),'2026-10-31',date(2026,11,2)),
])
def test_default_next_action_selects_cycle_at_next_business_window(temp_db,monkeypatch,observed,old_deadline,next_business_day):
    import gmail_renewal_customer_tracker as tracker
    import gmail_renewal_outreach as sender
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    uid=account(temp_db)
    temp_db.upsert_gmail_renewal_notice(uid,old_deadline,'early-notice','2026-10-01')
    temp_db.upsert_gmail_renewal_notice(uid,'2026-11-30','later-notice','2026-10-20')
    default=tracker.build_customer_tracker(temp_db,now=observed)['rows'][0]
    explicit=tracker.build_customer_tracker(temp_db,now=observed,target_day=next_business_day)['rows'][0]
    assert default['deadline']['date']==old_deadline
    assert default['help']==explicit['help']
    assert default['next_plan']['episode_id']=='2026-11-30'
    assert default['next_plan']==explicit['next_plan']
    assert sender.preview_renewal_sends(temp_db,next_business_day,now=observed)==[]
    planned_day=date.fromisoformat(default['next_plan']['local_send_at'][:10])
    preview=next(row for row in sender.preview_renewal_sends(temp_db,planned_day,now=observed)
                 if row['user_id']==uid)
    assert default['next_plan']['deadline']==preview['deadline']
    assert default['next_plan']['stage']==preview['stage']
    assert default['next_plan']['local_send_at']==preview['local_send_at']
    assert default['next_plan']['hold_reason']==preview['hold_reason']
