"""Deliberate, single-recipient personal help. No scheduler or activation flag.

An execution manifest must freeze schema_version=1 and each action's user_id,
email, episode_id (exact reauth timestamp or preventive expiry), scope=Customer,
proposed_extra_help=true, draft(subject,body,button), send_approval=approved.
The caller must also supply exact manifest bytes SHA256, recipient and copy hash.
The existing broad private draft plan is preview input, never execution approval.
Manual admin/QA access sends must not run concurrently; they are not coordinated
by this feature. Legacy automatic reconnect ownership must remain suppressed by
an enabled permanent renewal campaign and fresh continuing-service eligibility.
"""
import hashlib
import html
import json
import uuid
from datetime import datetime,time,timedelta,timezone
from zoneinfo import ZoneInfo

import gmail_access_delivery as delivery
import gmail_renewal_outreach as automatic

CAMPAIGN='gmail_renewal_personal_help'
STEP='help_1'


def copy_sha256(draft):
    copy={key:draft.get(key) for key in ('subject','body','button')}
    return hashlib.sha256(json.dumps(copy,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def _selection(manifest_bytes,recipient):
    manifest=json.loads(manifest_bytes)
    wanted=str(recipient or '').strip().lower()
    matches=[row for row in manifest.get('actions',[]) if str(row.get('email') or '').strip().lower()==wanted]
    if not wanted or '*' in wanted or len(matches)!=1:
        raise ValueError('One exact unique recipient is required')
    row=matches[0]
    if row.get('scope')!='Customer' or not row.get('proposed_extra_help'):
        raise ValueError('Only a specifically proposed customer help action may be selected')
    draft=row.get('draft') or {}
    if not all(isinstance(draft.get(k),str) and draft[k].strip() for k in ('subject','body','button')):
        raise ValueError('Exact subject, body and button copy are required')
    if '\n' in draft['subject'] or '\r' in draft['subject'] or 'http' in draft['body'].lower():
        raise ValueError('Copy must use the app-generated renewal button, without embedded links')
    return manifest,row


def _context(db,row,now,owned_reservation=None):
    user=db.get_user_by_email_ci(row['email'])
    if not user or str(user.get('email') or '').strip().lower()!=str(row['email']).strip().lower():
        return None,['account_not_found']
    holds=[]
    if row.get('user_id') and str(row['user_id'])!=str(user['id']):holds.append('account_changed')
    if not user.get('is_active') or not user.get('onboarding_complete') or not user.get('google_id') or str(user['google_id']).startswith('pending:'):holds.append('inactive_or_incomplete')
    if user.get('email_unsubscribed_at'):holds.append('opted_out')
    if db.is_email_suppressed(user['email']):holds.append('suppressed')
    if not db.has_continuing_service_for_outreach(user['id']):holds.append('service_not_active')
    if not automatic.owns_recovery(db,user):holds.append('alternate_recovery_owner')
    try:
        zone=ZoneInfo(user.get('timezone') or '')
    except (ValueError,KeyError):
        return None,holds+['invalid_timezone']
    event=delivery.timestamp(user.get('reauth_required_at'))
    if event:
        episode=str(user['reauth_required_at'])
        expiry=event.astimezone(zone).date().isoformat()
        anchor=event
    else:
        episode=str(row.get('episode_id') or row.get('deadline') or '')
        expiry=episode
        from gmail_renewal_tracking import grant_tracking_rows
        grants=grant_tracking_rows(db)
        effective,_ = automatic._deadline_for(user,db.list_gmail_renewal_cycles(),now.astimezone(zone).date(),grants)
        if not effective or effective.isoformat()!=episode:holds.append('cycle_changed')
        try:
            datetime.fromisoformat(expiry)
        except ValueError:
            return None,holds+['cycle_unknown']
        cycle=db.get_gmail_renewal_cycle(user['id'],expiry) or {}
        sends=[automatic._renewal_send(db,user['id'],stage,datetime.fromisoformat(expiry).date()) for stage in (1,2,3)]
        anchors=[stamp for stamp in [delivery.timestamp(cycle.get('notice_received_at')),*[delivery.timestamp((s or {}).get('created_at')) for s in sends]] if stamp]
        anchor=min(anchors) if anchors else None
        if not anchor:holds.append('cycle_anchor_unknown')
        if user.get('digests_stopped_at'):holds.append('service_stopped')
    if row.get('episode_id') and row['episode_id']!=episode:holds.append('episode_changed')
    for reader in (db.get_gmail_renewal_cycle,db.get_gmail_renewal_outreach):
        proof=reader(user['id'],expiry) or {}
        completed=delivery.timestamp(proof.get('consent_completed_at'))
        if (str(proof.get('user_id'))==str(user['id']) and str(proof.get('expiry_date'))==expiry
                and completed and anchor and anchor<=completed<=now):holds.append('renewal_completed')
    local=now.astimezone(zone)
    if (automatic.next_business_day(local.date())!=local.date() or local.hour!=10 or local.minute>=automatic.SEND_MINUTE_LIMIT):holds.append('outside_local_business_send_window')
    with db._connection() as conn:
        holds.extend(filter(None,[delivery.history_hold(delivery.access_history(conn,user['id']),now)]))
        token=conn.execute('SELECT gmail_consent_completed_at FROM user_tokens WHERE user_id=?',(user['id'],)).fetchone()
        shared=conn.execute('SELECT id,send_status FROM lifecycle_sends WHERE user_id=? AND campaign=? AND step=? AND episode_id=?',(user['id'],delivery.CAMPAIGN,delivery.STEP,delivery.SLOT)).fetchone()
        if shared and shared[0]!=owned_reservation and shared[1] in ('claimed','unknown'):holds.append('access_reservation_needs_review')
    # New unbound grant metadata is a review hold, never a claim of completion.
    token_consent=delivery.timestamp(token[0]) if token else None
    if token_consent and anchor and anchor<=token_consent<=now and 'renewal_completed' not in holds:holds.append('newer_unbound_consent_needs_review')
    prior=db.get_lifecycle_send(user['id'],CAMPAIGN,STEP,episode)
    if prior:holds.append('personal_help_already_recorded')
    if not any(hold!='outside_local_business_send_window' for hold in holds):
        for offset in (0,1):
            day=local.date()+timedelta(days=offset)
            at=datetime.combine(day,time(10),zone)
            if offset==0 and local.hour==10 and local.minute<automatic.SEND_MINUTE_LIMIT:at=local
            if not now<=at.astimezone(timezone.utc)<=now+timedelta(hours=24):continue
            if event:
                planned=automatic._recovery_state(db,user,day,now)
                is_planned=planned['due_today'] and planned['stage'] and not planned['hold_reason']
            else:
                expiry_day,source=automatic._deadline_for(user,db.list_gmail_renewal_cycles(),day,grants)
                stage,timing_hold=automatic._stage_for_day(db,user,expiry_day,source,day) if expiry_day else (None,None)
                is_planned=stage and not timing_hold and not automatic._reason(db,user,expiry_day,stage,now)
            if is_planned:holds.append('approved_reminder_within_24h')
    return {'user':user,'episode_id':episode,'expiry_date':expiry,'anchor':anchor,'timezone':zone},list(dict.fromkeys(holds))


def deliver_personal_help(db,manifest_bytes,*,recipient,now=None,execute=False,
                          approved_manifest_sha256=None,approved_recipient=None,approved_copy_sha256=None):
    now=delivery.timestamp(now) or datetime.now(timezone.utc)
    manifest,row=_selection(manifest_bytes,recipient)
    digest=hashlib.sha256(manifest_bytes).hexdigest()
    copy_digest=copy_sha256(row['draft'])
    context,holds=_context(db,row,now)
    if execute:
        if manifest.get('schema_version')!=1 or row.get('send_approval')!='approved' or not row.get('user_id') or not row.get('episode_id'):holds.append('manifest_not_approved')
        if (approved_manifest_sha256!=digest or approved_copy_sha256!=copy_digest or
                str(approved_recipient or '').strip().lower()!=str(recipient).strip().lower()):holds.append('approval_hash_or_recipient_mismatch')
    result={'execute':bool(execute),'status':'held' if holds else 'preview', 'holds':list(dict.fromkeys(holds)),
            'manifest_sha256':digest,'copy_sha256':copy_digest,'recipient':recipient,
            'user_id':context['user']['id'] if context else None,
            'episode_id':context['episode_id'] if context else None,
            'subject':row['draft']['subject'],'body':row['draft']['body'],'button':row['draft']['button']}
    if not execute or holds:return result
    user=context['user']
    attempt=f"{CAMPAIGN}:{user['id']}:{context['episode_id']}:{copy_digest}"
    reservation=delivery.claim_access_send(db,user_id=user['id'],episode_id=context['episode_id'],attempt_id=attempt,now=now)
    if not reservation:
        result.update(status='held',holds=['access_reservation_unavailable'])
        return result
    claim_time=now.astimezone(timezone.utc).replace(tzinfo=None).isoformat()
    try:
        current,fresh_holds=_context(db,row,now,owned_reservation=reservation['id'])
        if fresh_holds or current['episode_id']!=context['episode_id'] or current['user']['id']!=user['id']:
            delivery.finish_access_send(db,reservation,'cancelled')
            result.update(status='held',holds=fresh_holds or ['account_or_episode_changed'])
            return result
        # A signed link callback needs a durable account/cycle target first.
        if not db.create_gmail_renewal_outreach(user['id'],context['expiry_date']):raise RuntimeError('cycle_not_saved')
        payload=json.dumps({'recipient_email':user['email'],'copy_sha256':copy_digest,'manifest_sha256':digest,'episode_id':context['episode_id']},sort_keys=True)
        claimed=db.insert_lifecycle_send_if_absent(id=uuid.uuid4().hex,user_id=user['id'],campaign=CAMPAIGN,
            step=STEP,episode_id=context['episode_id'],send_status='claimed',created_at=claim_time,
            trigger='explicit_reviewed_help',template_version='personal_help_v1',eligibility=payload)
        if not claimed:
            delivery.finish_access_send(db,reservation,'cancelled')
            result.update(status='held',holds=['personal_help_already_recorded'])
            return result
        from email_service import gmail_renewal_email,send_customer_email,signed_unsubscribe_url
        link=gmail_renewal_email(user['id'],expiry_date=context['expiry_date'])['url']
        draft=row['draft']
        text=draft['body']+'\n\n'+draft['button']+': '+link
        rendered=''.join('<p>'+html.escape(part)+'</p>' for part in draft['body'].split('\n\n'))
        rendered+='<p><a href="'+html.escape(link,quote=True)+'">'+html.escape(draft['button'])+'</a></p>'
        receipt=send_customer_email(to=user['email'],subject=draft['subject'],html_body=rendered,text_body=text,
            user_id=user['id'],unsubscribe_url=signed_unsubscribe_url(user['id']),suppressible=True,
            from_email='digest@dailynest.io',from_name='DailyNest',reply_to='hi@dailynest.io',
            idempotency_key='gmail-help:'+hashlib.sha256(attempt.encode()).hexdigest())
        message_id=receipt.get('id') if isinstance(receipt,dict) else None
        status='sent' if message_id else 'suppressed' if isinstance(receipt,dict) and receipt.get('skipped') else 'unknown'
        saved=db.update_lifecycle_send_status(user['id'],CAMPAIGN,STEP,context['episode_id'],status,
            provider_message_id=message_id,expected_created_at=claim_time)
        readback=db.get_lifecycle_send(user['id'],CAMPAIGN,STEP,context['episode_id'])
        confirmed=bool(saved and readback and readback.get('send_status')==status and readback.get('provider_message_id')==message_id)
        shared=delivery.finish_access_send(db,reservation,status if confirmed else 'unknown',provider_message_id=message_id)
        result.update(status=status if confirmed and shared else 'unknown',provider_message_id=message_id)
    except Exception:
        db.update_lifecycle_send_status(user['id'],CAMPAIGN,STEP,context['episode_id'],'unknown',expected_created_at=claim_time)
        delivery.finish_access_send(db,reservation,'unknown')
        result.update(status='unknown',holds=['provider_or_receipt_unconfirmed'])
    return result
