import json
from datetime import datetime, timedelta, timezone

import pytest
from database import Database

@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path/'held.db'))

def _user(db):
    uid=db.create_user('held@example.com','gid','Held'); db.update_user(uid,onboarding_complete=1); return uid

def _hold(db,uid,recipients,html='<html><body>ok</body></html>'):
    reason='first_letter_freeze|' + json.dumps({
        'release_at': (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(),
        'items_count': 1,
        'account_ownership': {'recipient': uid, 'rows': 0, 'owners': []},
    })
    return db.create_held_digest(uid,'held@example.com',reason,html,subject='s',text_body='t',recipients=json.dumps(recipients))

def test_claim_preflights_bad_second_envelope_before_any_send(db,monkeypatch):
    import web_server, digest_sender, email_service
    uid=_user(db); second='co@example.com'; db.add_recipient(uid,second,'Co')
    hid=_hold(db,uid,['held@example.com',second])
    monkeypatch.setenv('SECRET_KEY', 'integration-test-secret')
    real_footer=digest_sender.apply_recipient_unsubscribe_footer
    calls=[]
    def footer(html,text,base,unsub):
        calls.append(unsub)
        # The holder has no co-recipient footer, so this is the second
        # personalized envelope even though it is the first footer call.
        if len(calls) == 1:
            return html+'<div><a>See email</a></div>',text
        return real_footer(html,text,base,unsub)
    monkeypatch.setattr(digest_sender,'apply_recipient_unsubscribe_footer',footer)
    monkeypatch.setattr(email_service,'recipient_unsubscribe_enabled',lambda: True)
    monkeypatch.setattr(email_service,'signed_recipient_unsubscribe_url',
                        lambda rid, base: f'{base}/unsubscribe/{rid}')
    monkeypatch.setattr(web_server,'Database',lambda:db)
    monkeypatch.setattr(email_service,'send_email',lambda **kw: pytest.fail('provider called'))
    hold=db.get_held_digest(hid)
    result=web_server._claim_and_release_held_digest(db,hold,['held@example.com',second])
    assert result['sent']==[] and result['errors']
    persisted = db.get_held_digest(hid)
    assert persisted['status']=='held'
    state = json.loads(persisted['delivery_state'] or '{}')
    assert all(int(row.get('attempts') or 0) == 0
               for row in (state.get('recipients') or {}).values())

def test_source_freeze_cas_loss_aborts_before_send(db,monkeypatch):
    import web_server, held_source_refresh, email_service, parked_letter_edit
    uid=_user(db); hid=_hold(db,uid,['held@example.com'])
    monkeypatch.setattr(web_server,'Database',lambda:db)
    monkeypatch.setattr(parked_letter_edit,'load_rows',lambda _hid:{'parsed':{}})
    monkeypatch.setattr(held_source_refresh,'patch',lambda *a,**k: ('<html>patched</html>',{'patched':1,'sha256':'x'}))
    monkeypatch.setattr(db,'freeze_held_digest_change_notices',lambda *a,**k: False)
    monkeypatch.setattr(email_service,'send_email',lambda **kw: pytest.fail('provider called'))
    result=web_server._claim_and_release_held_digest(db,db.get_held_digest(hid),['held@example.com'])
    assert result['sent']==[] and result['errors']
    assert db.get_held_digest(hid)['status']=='held'


def test_retry_reuses_frozen_source_bytes(db, monkeypatch):
    import email_service, held_source_refresh, parked_letter_edit, web_server

    uid = _user(db)
    hid = _hold(db, uid, ['held@example.com'])
    monkeypatch.setattr(web_server, 'Database', lambda: db)
    monkeypatch.setattr(parked_letter_edit, 'load_rows', lambda _hid: {'parsed': {}})
    patch_calls = []

    def patch_source(*args, **kwargs):
        patch_calls.append(1)
        return '<html><body>patched</body></html>', {'patched': 1, 'sha256': 'frozen'}

    monkeypatch.setattr(held_source_refresh, 'patch', patch_source)
    sent_bodies = []
    attempts = []

    def fail_once(**kwargs):
        attempts.append(kwargs)
        if len(attempts) == 1:
            raise RuntimeError('provider unavailable')
        sent_bodies.append(kwargs.get('html_body'))
        return {'id': 'provider-1'}

    monkeypatch.setattr(email_service, 'send_email', fail_once)
    first = web_server._claim_and_release_held_digest(
        db, db.get_held_digest(hid), ['held@example.com'])
    assert first['sent'] == [] and first['errors']
    after_first = db.get_held_digest(hid)
    frozen = json.loads(after_first['delivery_state'])['source_control_freeze']
    assert frozen['sha256'] == 'frozen'
    # Make the retry eligible without changing its frozen bytes.
    state = json.loads(after_first['delivery_state'])
    state['recipients']['held@example.com']['attempted_at'] = (
        datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    db.freeze_held_digest_change_notices(
        hid, after_first['html'], after_first['text_body'], state,
        after_first['status'])
    second = web_server._claim_and_release_held_digest(
        db, db.get_held_digest(hid), ['held@example.com'])
    assert second['sent'] == ['held@example.com']
    assert len(patch_calls) == 1
    assert sent_bodies == ['<html><body>patched</body></html>']


def test_calendar_refresh_patches_real_parked_event_with_strict_resolver(db):
    import school_calendar
    from digest_sender import DigestSender
    from held_source_refresh import patch

    uid = _user(db)
    db.add_child(uid, 'Sam', school='North Academy')
    school_calendar.apply_dates(
        db, 'North Academy', 'North Academy',
        [{'date': '2026-09-21', 'title': 'School closed', 'kind': 'closure'}],
        source='web', feed_url='https://north.example/calendar', user_id=uid)
    event_id = 'event-calendar-1'
    db.add_pending_event(
        event_id, 'School closed', '2026-09-21 00:00',
        description='No classes', child_name='Sam', user_id=uid)
    sender = DigestSender(None, 'https://dailynest.io', db, uid)
    original = ('<div data-dn-briefing-id="event:event-calendar-1">'
                '<p>School closed</p>'
                '<span aria-disabled="true" title="Original email unavailable">'
                'See email</span></div>')
    parsed = {'events': [{
        'event_id': event_id, 'title': 'School closed',
        'description': 'No classes', 'child': 'Sam',
        'date': '2026-09-21', 'time': '12:00 AM',
    }]}
    out, stats = patch(
        original, owner_id=uid, db=db, parsed=parsed,
        calendar_builder=lambda *_args: sender._v2_school_calendar_source_url(
            db.get_pending_event(event_id)))
    assert stats['patched'] == 1
    assert 'See source' in out
    assert 'https://north.example/calendar' in out
    assert out.replace(
        '<a href="https://north.example/calendar" class="dn-quiet-link">'
        'See source</a>',
        '<span aria-disabled="true" title="Original email unavailable">'
        'See email</span>') == original
