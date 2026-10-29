"""Shared, fail-closed access-mail reservation. Uses the existing lifecycle table.

The account-wide slot is deliberately stronger than campaign/episode uniqueness:
renewal, recovery and personal-help writers serialize even across corrected dates.
A claimed or uncertain result never expires into an automatic retry.
"""
import json
import uuid
from datetime import datetime,timedelta,timezone

import db_portable

CAMPAIGN='gmail_access_reservation'
STEP='delivery'
SLOT='account'
ACCESS_CAMPAIGNS=('gmail_renewal','gmail_renewal_recovery','gmail_renewal_personal_help','reconnect')


def timestamp(value):
    if not value:
        return None
    try:
        stamp=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp
    except (ValueError,TypeError,OverflowError):
        return None


def access_history(conn,user_id):
    cursor=conn.execute("""SELECT s.send_status,s.provider_message_id,s.created_at,
        (SELECT MAX(e.occurred_at) FROM email_events e JOIN users u ON u.id=s.user_id
         WHERE e.resend_message_id=s.provider_message_id AND e.event_type='email.sent'
           AND (e.user_id IS NULL OR e.user_id=s.user_id)
           AND (LOWER(TRIM(e.recipient_email))=LOWER(TRIM(u.email))
                OR (NULLIF(TRIM(e.recipient_email),'') IS NULL AND e.user_id=s.user_id))) AS provider_sent_at
        FROM lifecycle_sends s WHERE s.user_id=?
          AND s.campaign IN ('gmail_renewal','gmail_renewal_recovery','gmail_renewal_personal_help','reconnect')""",(user_id,))
    keys=[column[0] for column in cursor.description]
    return [dict(zip(keys,row)) for row in cursor.fetchall()]


def history_hold(rows,now):
    for row in rows:
        status=row.get('send_status')
        if status in ('claimed','unknown','queued') or status=='sent' and not row.get('provider_message_id'):
            return 'access_send_needs_review'
        if status=='sent':
            stamps=[stamp for stamp in (timestamp(row.get('created_at')),timestamp(row.get('provider_sent_at'))) if stamp]
            if not stamps:
                return 'access_send_time_unknown'
            if now-max(stamps)<timedelta(hours=24):
                return 'access_mail_within_24h'
    return None


def claim_access_send(db,*,user_id,episode_id,attempt_id,now):
    """Atomically reserve the account, retaining the exact episode/attempt.

    This function is mutating and is only used by deliberately executing writers.
    Preview never calls it. Transaction/record read failures propagate closed.
    """
    now=timestamp(now)
    if not now or not user_id or not episode_id or not attempt_id:
        raise ValueError('account, episode, attempt and aware time are required')
    claim_id=uuid.uuid4().hex
    at=now.astimezone(timezone.utc).replace(tzinfo=None).isoformat()
    payload=json.dumps({'episode_id':str(episode_id),'attempt_id':str(attempt_id)},sort_keys=True)
    with db._connection() as conn:
        db_portable.begin_write(conn,key='gmail-access:'+str(user_id))
        if history_hold(access_history(conn,user_id),now):
            return None
        old=conn.execute("SELECT id,send_status,created_at,eligibility FROM lifecycle_sends WHERE user_id=? AND campaign=? AND step=? AND episode_id=?",(user_id,CAMPAIGN,STEP,SLOT)).fetchone()
        if old:
            try:
                previous=json.loads(old[3])
            except (TypeError,ValueError):
                return None
            if old[1] not in ('sent','cancelled','suppressed'):
                return None
            if old[1]=='sent' and (previous.get('attempt_id')==str(attempt_id) or not timestamp(old[2]) or now-timestamp(old[2])<timedelta(hours=24)):
                return None
            conn.execute("UPDATE lifecycle_sends SET id=?,send_status='claimed',created_at=?,eligibility=?,provider_message_id=NULL WHERE user_id=? AND campaign=? AND step=? AND episode_id=?",(claim_id,at,payload,user_id,CAMPAIGN,STEP,SLOT))
        else:
            conn.execute("INSERT INTO lifecycle_sends(id,user_id,campaign,step,episode_id,send_status,created_at,eligibility) VALUES(?,?,?,?,?,'claimed',?,?)",(claim_id,user_id,CAMPAIGN,STEP,SLOT,at,payload))
    return {'id':claim_id,'user_id':user_id,'created_at':at,'episode_id':str(episode_id),'attempt_id':str(attempt_id)}


def finish_access_send(db,claim,status,provider_message_id=None):
    if status not in ('sent','unknown','suppressed','cancelled'):
        raise ValueError('invalid access reservation outcome')
    with db._connection() as conn:
        # Spacing starts no earlier than the accepted provider response,
        # not the earlier request claim. Exact provider sent events can extend it.
        accepted_at=max(timestamp(claim['created_at']),datetime.now(timezone.utc)) if status=='sent' else timestamp(claim['created_at'])
        at=accepted_at.astimezone(timezone.utc).replace(tzinfo=None).isoformat()
        cursor=conn.execute("UPDATE lifecycle_sends SET send_status=?,provider_message_id=?,created_at=? WHERE id=? AND user_id=? AND campaign=? AND step=? AND episode_id=? AND created_at=? AND send_status='claimed'",(status,provider_message_id,at,claim['id'],claim['user_id'],CAMPAIGN,STEP,SLOT,claim['created_at']))
        row=conn.execute('SELECT send_status,provider_message_id FROM lifecycle_sends WHERE id=?',(claim['id'],)).fetchone()
        return bool(cursor.rowcount==1 and row and row[0]==status and row[1]==provider_message_id)
