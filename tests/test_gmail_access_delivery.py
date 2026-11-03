"""One atomic access-message reservation across automatic and help campaigns."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
import threading
import pytest

NOW=datetime(2026,10,29,14,tzinfo=timezone.utc)


def test_simultaneous_automatic_and_help_have_one_winner(temp_db):
    from gmail_access_delivery import claim_access_send
    uid=temp_db.create_user('synthetic@example.com','google-synthetic')
    barrier=threading.Barrier(2)
    def claim(kind):
        barrier.wait()
        return claim_access_send(temp_db,user_id=uid,episode_id='2026-11-08',
                                 attempt_id=kind,now=NOW)
    with ThreadPoolExecutor(2) as workers:
        results=list(workers.map(claim,['automatic:email_2','personal_help:help_1']))
    assert sum(bool(row) for row in results)==1


def test_unknown_reservation_never_times_out_into_retry(temp_db):
    from gmail_access_delivery import claim_access_send,finish_access_send
    uid=temp_db.create_user('synthetic@example.com','google-synthetic')
    claim=claim_access_send(temp_db,user_id=uid,episode_id='episode',attempt_id='automatic',now=NOW)
    assert finish_access_send(temp_db,claim,'unknown')
    assert claim_access_send(temp_db,user_id=uid,episode_id='episode',attempt_id='help',now=NOW+timedelta(days=30)) is None


@pytest.mark.parametrize('provider_response_at,last_blocked_at,first_allowed_at',[
    (datetime(2026,10,29,13,59,tzinfo=timezone.utc),
     datetime(2026,10,30,13,59,59,tzinfo=timezone.utc),
     datetime(2026,10,30,14,tzinfo=timezone.utc)),
    (datetime(2026,10,30,14,1,tzinfo=timezone.utc),
     datetime(2026,10,31,14,0,59,tzinfo=timezone.utc),
     datetime(2026,10,31,14,1,tzinfo=timezone.utc)),
],ids=['clock-before-claim','delayed-provider-response'])
def test_completed_reservation_spaces_other_campaign_but_not_same_attempt(
        temp_db,monkeypatch,provider_response_at,last_blocked_at,first_allowed_at):
    import gmail_access_delivery as delivery
    from gmail_access_delivery import claim_access_send,finish_access_send
    class AcceptedClock(datetime):
        @classmethod
        def now(cls,tz=None):
            return provider_response_at.astimezone(tz)
    monkeypatch.setattr(delivery,'datetime',AcceptedClock)
    uid=temp_db.create_user('synthetic@example.com','google-synthetic')
    claim=claim_access_send(temp_db,user_id=uid,episode_id='episode',attempt_id='automatic',now=NOW)
    assert finish_access_send(temp_db,claim,'sent',provider_message_id='synthetic-provider')
    # A delayed acceptance extends the hold; a backward clock cannot shorten it.
    assert claim_access_send(temp_db,user_id=uid,episode_id='episode',attempt_id='help',now=last_blocked_at) is None
    assert claim_access_send(temp_db,user_id=uid,episode_id='episode',attempt_id='automatic',now=NOW+timedelta(days=30)) is None
    assert claim_access_send(temp_db,user_id=uid,episode_id='episode',attempt_id='help',now=first_allowed_at)


def test_historical_uncertain_receipt_blocks_new_writer(temp_db):
    from gmail_access_delivery import claim_access_send
    uid=temp_db.create_user('synthetic@example.com','google-synthetic')
    temp_db.insert_lifecycle_send(id='synthetic',user_id=uid,campaign='gmail_renewal',
        step='email_1',episode_id='old',send_status='unknown',created_at='2026-10-01T12:00:00')
    assert claim_access_send(temp_db,user_id=uid,episode_id='new',attempt_id='help',now=NOW) is None


def test_account_reservation_serializes_different_episode_strings(temp_db):
    from gmail_access_delivery import claim_access_send
    uid=temp_db.create_user('synthetic@example.com','google-synthetic')
    assert claim_access_send(temp_db,user_id=uid,episode_id='2026-11-08',attempt_id='automatic',now=NOW)
    assert claim_access_send(temp_db,user_id=uid,episode_id='2026-10-01T14:00:00Z',attempt_id='help',now=NOW) is None


def test_real_automatic_writer_obeys_existing_help_reservation(temp_db,monkeypatch):
    import email_service
    import gmail_renewal_outreach as automatic
    from gmail_access_delivery import claim_access_send
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    uid=temp_db.create_user('synthetic@example.com','google-synthetic')
    temp_db.upsert_user_tokens(uid,'access','refresh')
    with temp_db._connection() as conn:
        conn.execute("UPDATE users SET onboarding_complete=1,stripe_subscription_id='sub_synthetic',created_at='2026-05-25' WHERE id=?",(uid,))
        conn.execute("INSERT INTO digest_history(user_id,sent_at,resend_message_id) VALUES(?,'2026-10-28T12:00:00Z','brief')",(uid,))
        conn.execute("INSERT INTO email_events(event_type,resend_message_id,user_id) VALUES('email.delivered','brief',?)",(uid,))
    monkeypatch.setattr(email_service,'send_customer_email',lambda **kw: (_ for _ in ()).throw(AssertionError('reserved account sent')))
    assert claim_access_send(temp_db,user_id=uid,episode_id='help-episode',attempt_id='help',now=NOW)
    result=automatic.send_due_renewals(temp_db,now=NOW)
    assert result['sent']==0 and result['held']>=1


@pytest.mark.parametrize('status',['claimed','unknown'])
def test_shared_uncertainty_without_campaign_receipt_is_visible_and_not_email(temp_db,monkeypatch,status):
    import email_service
    import business_report
    import gmail_renewal_outreach as automatic
    from gmail_access_delivery import claim_access_send,finish_access_send
    from gmail_renewal_customer_tracker import build_customer_tracker
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    uid=temp_db.create_user('synthetic@example.com','google-synthetic')
    temp_db.upsert_user_tokens(uid,'access','refresh')
    with temp_db._connection() as conn:
        conn.execute("UPDATE users SET onboarding_complete=1,stripe_subscription_id='sub_synthetic',created_at='2026-05-25' WHERE id=?",(uid,))
        conn.execute("INSERT INTO digest_history(user_id,sent_at,resend_message_id) VALUES(?,'2026-10-28T12:00:00Z','brief')",(uid,))
        conn.execute("INSERT INTO email_events(event_type,resend_message_id,user_id) VALUES('email.delivered','brief',?)",(uid,))
    claim=claim_access_send(temp_db,user_id=uid,episode_id='2026-11-25',attempt_id='synthetic-help',now=NOW)
    if status=='unknown':assert finish_access_send(temp_db,claim,'unknown')
    monkeypatch.setattr(email_service,'send_customer_email',lambda **kw:pytest.fail('uncertain account sent'))
    assert automatic.send_due_renewals(temp_db,now=NOW)['sent']==0
    row=build_customer_tracker(temp_db,now=NOW)['rows'][0]
    assert row['next_plan']['status']=='held'
    assert row['next_plan']['hold_reason']=='access_reservation_needs_review'
    assert 'access_reservation_needs_review' in row['eligibility_holds']
    assert row['help']['reason']=='access_reservation_needs_review'
    assert row['help']['priority']=='review'
    assert row['access_reservation']['status']==status
    assert row['messages']==[]
    queue=business_report._renewal_customer_help(temp_db,NOW)
    assert queue['items'][0]['email']=='synthetic@example.com'
    assert 'reservation' in queue['items'][0]['action'] and 'before any retry' in queue['items'][0]['action']
    recap=business_report._renewal_history_for_day(temp_db,NOW.date(),NOW)
    assert recap['accepted']==0 and recap['delivered']==0
