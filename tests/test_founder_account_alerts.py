"""Regression coverage for founder-only account lifecycle alerts.

These tests intentionally use the real temporary SQLite Database.  The only
double is the provider boundary, so a provider failure still exercises the
durable lifecycle queue and its retry behavior.
"""

import json
import threading
from datetime import datetime, timezone

import founder_notify as fn


def _user(db, *, email="parent@example.com", google_id="google-parent",
          display_name="Parent", **attribution):
    user_id = db.create_user(email, google_id, display_name, **attribution)
    return db.get_user(user_id)


def _set_user_fields(db, user_id, **fields):
    """Set lifecycle fields that are intentionally outside update_user's API."""
    columns = ", ".join(f"{name} = ?" for name in fields)
    with db._connection() as conn:
        conn.execute(
            f"UPDATE users SET {columns} WHERE id = ?",
            (*fields.values(), user_id),
        )


def _sender(outcomes=None):
    outcomes = list(outcomes or [{"id": "founder-message-1"}])
    calls = []

    def send(**kwargs):
        calls.append(kwargs)
        outcome = outcomes.pop(0) if outcomes else {"id": "founder-message-next"}
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    return send, calls


def _record_send(db, user_id, campaign, step, episode_id, status="sent"):
    assert db.insert_lifecycle_send(
        id=f"seed-{campaign}-{step}-{episode_id}",
        user_id=user_id,
        campaign=campaign,
        step=step,
        trigger="test",
        template_version="test",
        eligibility="seed",
        send_status=status,
        episode_id=episode_id,
    )


def test_signup_alert_is_one_founder_notice_with_truthful_pending_details(
        temp_db, monkeypatch):
    monkeypatch.setenv("ADMIN_ALERT_EMAIL", "founder@example.com")
    user = _user(
        temp_db,
        email="parent+<alert>@example.com",
        google_id="pending:signup-1",
        display_name="<Founder & Co>",
        referer_url="https://l.instagram.com/?u=https%3A%2F%2Fdailynest.io",
    )
    temp_db.add_child(user["id"], "Mat", "North Mianus School")
    sender, calls = _sender()

    assert fn.queue_signup_alert(temp_db, user["id"], sender=sender) == "sent"
    assert fn.queue_signup_alert(temp_db, user["id"], sender=sender) == "duplicate"
    assert len(calls) == 1
    assert calls[0]["to"] == "founder@example.com"

    text = calls[0]["text_body"]
    html = calls[0]["html_body"]
    assert "Gmail not connected yet" in text
    assert "Gmail connected" not in text
    assert "Mat at North Mianus School" in text
    assert "Instagram" in text
    assert "&lt;Founder &amp; Co&gt;" in html
    assert "parent+&lt;alert&gt;@example.com" in html
    assert "Mat at North Mianus School" in html


def test_signup_alert_reports_connected_when_real_tokens_exist(temp_db):
    user = _user(temp_db, google_id="google-connected")
    temp_db.upsert_user_tokens(user["id"], "access-token", "refresh-token")
    sender, calls = _sender()

    assert fn.queue_signup_alert(temp_db, user["id"], sender=sender) == "sent"
    assert "Gmail connected" in calls[0]["text_body"]
    assert "Gmail not connected yet" not in calls[0]["text_body"]
    assert "first digest" in calls[0]["text_body"]
    assert "Gmail connected" in calls[0]["html_body"]
    assert "Gmail not connected yet" not in calls[0]["html_body"]


def test_gmail_state_uses_positive_evidence_and_unknown_on_db_error(temp_db,
                                                                    monkeypatch):
    pending = _user(temp_db, email="pending@example.com", google_id="pending:p")
    assert fn.gmail_state(temp_db, pending) == "pending_never_connected"

    connected = _user(temp_db, email="connected@example.com", google_id="google:c")
    temp_db.upsert_user_tokens(connected["id"], "access", "refresh")
    assert fn.gmail_state(temp_db, connected) == "connected"

    disconnected = _user(temp_db, email="disconnected@example.com", google_id="google:d")
    temp_db.upsert_user_tokens(disconnected["id"], "access", "refresh")
    _set_user_fields(temp_db, disconnected["id"], reauth_required_at="2026-09-16T10:00:00Z")
    assert fn.gmail_state(temp_db, temp_db.get_user(disconnected["id"])) == "established_disconnected"

    original = temp_db.get_user_tokens

    def db_error(user_id):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(temp_db, "get_user_tokens", db_error)
    assert fn.gmail_state(temp_db, pending) == "unknown"
    monkeypatch.setattr(temp_db, "get_user_tokens", original)


def test_failed_signup_retry_uses_the_frozen_payload_and_same_idempotency_key(
        temp_db):
    user = _user(temp_db, google_id="pending:frozen")
    temp_db.add_child(user["id"], "Mat", "North Mianus School")
    failed_sender, first_calls = _sender([RuntimeError("provider down")])
    assert fn.queue_signup_alert(temp_db, user["id"], sender=failed_sender) == "failed"
    failed_row = temp_db.get_lifecycle_send(
        user["id"], fn.ACCOUNT_ALERT_CAMPAIGN, "signup", "signup")
    frozen_payload = json.loads(failed_row["eligibility"])
    assert failed_row["send_status"] == "failed"

    _set_user_fields(temp_db, user["id"], display_name="Changed after signup")
    temp_db.upsert_user_tokens(user["id"], "new-access", "new-refresh")
    retry_sender, retry_calls = _sender()
    assert fn.process_account_alert_retries(temp_db, sender=retry_sender) == {"sent": 1}
    sent_row = temp_db.get_lifecycle_send(
        user["id"], fn.ACCOUNT_ALERT_CAMPAIGN, "signup", "signup")
    assert json.loads(sent_row["eligibility"]) == frozen_payload
    assert first_calls[0] == retry_calls[0]
    assert first_calls[0]["idempotency_key"] == retry_calls[0]["idempotency_key"]
    assert "Gmail not connected yet" in retry_calls[0]["text_body"]


def test_recovery_alert_retry_sends_only_founder_notice_after_customer_success(
        temp_db, monkeypatch):
    """A real customer recovery send gets one customer ledger row; its
    founder receipt can fail and retry without sending to the customer again."""
    import lifecycle

    user = _user(temp_db, google_id="pending:recovery")
    _set_user_fields(temp_db, user["id"],
                     created_at="2026-09-16 10:00:00",
                     onboarding_complete=0)
    customer_sender, customer_calls = _sender()
    founder_sender, founder_calls = _sender([
        RuntimeError("founder provider down"),
        {"id": "founder-recovery-2"},
    ])
    monkeypatch.setattr(fn, "_default_sender", founder_sender)

    outcome = lifecycle.process_incomplete_signup(
        temp_db, now=datetime(2026, 9, 16, 15, 0), sender=customer_sender)
    assert outcome["sent"] == 1
    assert len(customer_calls) == 1
    customer_row = temp_db.get_lifecycle_send(
        user["id"], "signup", "signup_10", lifecycle.SIGNUP_EPISODE)
    assert customer_row["send_status"] == "sent"

    founder_rows = temp_db.list_lifecycle_sends(
        user["id"], fn.ACCOUNT_ALERT_CAMPAIGN, "recovery_signup_10_sent")
    assert founder_rows == []  # first founder attempt failed and is retryable
    assert fn.process_account_alert_retries(temp_db) == {"sent": 1}
    assert len(customer_calls) == 1
    assert len(founder_calls) == 2
    assert "submitted" in founder_calls[1]["subject"].lower()
    assert "delivery is unconfirmed" in founder_calls[1]["text_body"].lower()
    assert len(temp_db.list_lifecycle_sends(
        user["id"], fn.ACCOUNT_ALERT_CAMPAIGN,
        "recovery_signup_10_sent")) == 1


def test_concurrent_first_enqueue_freezes_one_payload_and_provider_send(temp_db):
    user = _user(temp_db, google_id="pending:race")
    barrier = threading.Barrier(2)
    sender, calls = _sender()
    results = []
    errors = []

    def enqueue(display_name, source):
        try:
            barrier.wait(timeout=5)
            results.append(fn.enqueue_account_alert(
                temp_db,
                {
                    "user_id": user["id"],
                    "kind": "signup",
                    "email": user["email"],
                    "display_name": display_name,
                    "source": source,
                    "kids": "Mat at North Mianus School",
                    "gmail_status": "pending_never_connected",
                },
                step="signup", episode_id="signup", trigger="account_created",
                sender=sender,
            ))
        except BaseException as exc:
            errors.append(exc)

    threads = [
        threading.Thread(target=enqueue, args=("First writer", "Instagram")),
        threading.Thread(target=enqueue, args=("Second writer", "Google")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    assert not errors
    assert set(results) == {"sent", "duplicate"}
    assert len(calls) == 1
    row = temp_db.get_lifecycle_send(
        user["id"], fn.ACCOUNT_ALERT_CAMPAIGN, "signup", "signup")
    payload = json.loads(row["eligibility"])
    assert payload["display_name"] in {"First writer", "Second writer"}
    assert payload["source"] in {"Instagram", "Google"}


def test_gmail_status_dedups_within_episode_and_unknown_never_claims_disconnect(
        temp_db):
    user = _user(temp_db, email="status@example.com", google_id="google:status")
    sender, calls = _sender()

    assert fn.queue_gmail_status_alert(
        temp_db, user, status="established_disconnected", episode_id="episode-1",
        sender=sender) == "sent"
    assert fn.queue_gmail_status_alert(
        temp_db, user, status="established_disconnected", episode_id="episode-1",
        sender=sender) == "duplicate"
    assert fn.queue_gmail_status_alert(
        temp_db, user, status="established_disconnected", episode_id="episode-2",
        sender=sender) == "sent"
    assert fn.queue_gmail_status_alert(
        temp_db, user, status="unknown", episode_id="episode-3", sender=sender) == "sent"

    assert len(calls) == 3
    unknown = calls[2]
    assert "unknown" in unknown["subject"].lower()
    assert "could not confirm gmail status" in unknown["text_body"].lower()
    assert "lost access" not in unknown["text_body"].lower()
    assert "gmail disconnected" not in unknown["text_body"].lower()


def test_recovery_receipts_distinguish_sent_failed_and_stopped_plan_is_truthful(
        temp_db):
    pending = _user(temp_db, email="unfinished@example.com", google_id="pending:stop")
    sender, calls = _sender()
    now = datetime(2026, 9, 16, 14, 0, tzinfo=timezone.utc)
    assert fn.queue_recovery_alert(
        temp_db, pending, recovery_step="signup_10", subject="Set up Gmail",
        result="sent", sender=sender, now=now) == "sent"
    assert fn.queue_recovery_alert(
        temp_db, pending, recovery_step="signup_11", subject="Set up Gmail again",
        result="failed", sender=sender, now=now) == "sent"
    assert " submitted " in f" {calls[0]['subject'].lower()} "
    assert " failed " in f" {calls[1]['subject'].lower()} "
    assert "requested the customer reminder" in calls[0]["text_body"].lower()
    assert "customer recovery email failed" in calls[1]["text_body"].lower()

    _record_send(temp_db, pending["id"], "signup", "signup_10", "signup")
    _record_send(temp_db, pending["id"], "signup", "signup_11", "signup")
    plan = fn.recovery_plan(temp_db, temp_db.get_user(pending["id"]),
                            "pending_never_connected")
    assert "stopped" in plan.lower()
    assert "no reminder has been sent" not in plan.lower()


def test_recovery_plan_reports_existing_reminder_for_paused_established_account(
        temp_db):
    user = _user(temp_db, email="paused@example.com", google_id="google:paused")
    _set_user_fields(
        temp_db, user["id"], reauth_required_at="2026-09-16T10:00:00Z",
        reconnect_episode_id="reconnect-episode-1",
    )
    _record_send(temp_db, user["id"], "reconnect", "reconnect_1",
                 "reconnect-episode-1")

    plan = fn.recovery_plan(
        temp_db, temp_db.get_user(user["id"]), "established_disconnected")
    assert "reminder was submitted" in plan.lower()
    assert "delivery is unconfirmed" in plan.lower()
    assert "no reminder has been sent" not in plan.lower()

    # Legacy rows can leave a pending identity paused in the reconnect
    # sequence.  The receipt must report that real reminder history even
    # though the current Gmail classifier calls this a pending signup.
    pending = _user(temp_db, email="legacy-pending@example.com",
                    google_id="pending:legacy")
    _set_user_fields(
        temp_db, pending["id"], reauth_required_at="2026-09-16T10:00:00Z",
        reconnect_episode_id="legacy-reconnect-episode",
    )
    _record_send(temp_db, pending["id"], "reconnect", "reconnect_1",
                 "legacy-reconnect-episode")
    pending_plan = fn.recovery_plan(
        temp_db, temp_db.get_user(pending["id"]), "pending_never_connected")
    assert "reminder was submitted" in pending_plan.lower()
    assert "delivery is unconfirmed" in pending_plan.lower()
    assert "no reminder has been sent" not in pending_plan.lower()


def test_recovery_plan_legacy_sent_is_terminal(temp_db, monkeypatch):
    monkeypatch.delenv("CRM_MONEY_PROTECTION_ENABLED", raising=False)
    monkeypatch.setenv("REAUTH_RESCUE_ENABLED", "1")
    user = _user(temp_db, email="legacy@example.com", google_id="google:legacy")
    _set_user_fields(temp_db, user["id"],
                     reauth_required_at="2026-09-16T10:00:00Z",
                     reauth_email_sent_at="2026-09-16T10:05:00Z")

    plan = fn.recovery_plan(
        temp_db, temp_db.get_user(user["id"]), "established_disconnected")
    assert "reminder was submitted" in plan.lower()
    assert "delivery is unconfirmed" in plan.lower()
    assert "stopped" in plan.lower()
    assert "second" not in plan.lower()
    assert "enabled" not in plan.lower()


def test_retry_queue_processes_only_explicit_founder_alert_rows(temp_db):
    user = _user(temp_db, email="historical@example.com", google_id="google:old")
    _record_send(temp_db, user["id"], "signup", "signup_10", "signup", "failed")
    _record_send(temp_db, user["id"], "reconnect", "reconnect_1", "old-episode", "failed")
    sender, calls = _sender()

    assert fn.process_account_alert_retries(temp_db, sender=sender) == {}
    assert calls == []


def test_pending_signup_is_excluded_from_reauth_rescue_but_real_google_user_is_detected(
        temp_db, monkeypatch):
    """An onboarding-complete flag cannot turn a pending identity into a
    disconnected Gmail account or trigger a founder disconnect notice."""
    import drip_scheduler

    pending = _user(temp_db, email="pending-rescue@example.com",
                    google_id="pending:rescue")
    temp_db.update_user(pending["id"], onboarding_complete=1)
    established = _user(temp_db, email="established-rescue@example.com",
                        google_id="google:rescue")
    temp_db.update_user(established["id"], onboarding_complete=1)

    found = {row["id"] for row in temp_db.get_users_with_dead_tokens()}
    assert pending["id"] not in found
    assert established["id"] in found

    founder_calls = []
    monkeypatch.setattr(
        fn, "_default_sender",
        lambda **kwargs: founder_calls.append(kwargs) or {"id": "rescue-alert"},
    )
    monkeypatch.delenv("REAUTH_RESCUE_ENABLED", raising=False)
    monkeypatch.delenv("CRM_MONEY_PROTECTION_ENABLED", raising=False)
    drip_scheduler.process_reauth_rescue(temp_db)

    assert temp_db.is_reauth_required(pending["id"]) is False
    assert temp_db.is_reauth_required(established["id"]) is True
    assert len(founder_calls) == 1
    assert founder_calls[0]["to"] != pending["email"]
    assert pending["email"] not in founder_calls[0]["text_body"]
    assert "disconnected" in founder_calls[0]["text_body"].lower()


def test_recovery_renderer_distinguishes_provider_acceptance_from_delivery():
    subject, html, text = fn.build_account_alert({
        'kind': 'recovery', 'email': 'parent@example.com',
        'recovery_step': 'Gmail setup reminder 1', 'result': 'sent',
        'action': 'DailyNest sent the customer recovery email.',
        'next_step': 'This setup reminder was sent. Follow up personally if needed.',
    })
    assert ' submitted ' in subject.lower()
    assert ' sent ' not in subject.lower()
    for body in (html, text):
        assert 'requested the customer reminder' in body.lower()
        assert 'provider' not in body.lower()
        assert 'check the' not in body.lower()
        assert 'does not establish that the customer needs a follow-up' in body.lower()
        assert 'delivery is unconfirmed' in body.lower()
        assert 'dailynest sent the customer recovery email' not in body.lower()
        assert 'this setup reminder was sent' not in body.lower()


def test_new_recovery_receipt_freezes_uncertainty_and_retains_event_identity(temp_db):
    user = _user(temp_db, google_id='pending:submitted')
    sender, calls = _sender()
    assert fn.queue_recovery_alert(
        temp_db, user, recovery_step='First Gmail setup reminder',
        event_step='signup_10', subject='Connect Gmail', result='sent',
        next_step='Nothing now. DailyNest will send the next reminder.',
        sender=sender) == 'sent'
    row = temp_db.get_lifecycle_send(user['id'], fn.ACCOUNT_ALERT_CAMPAIGN,
                                      'recovery_signup_10_sent', 'signup')
    assert row
    frozen = json.loads(row['eligibility'])
    assert frozen['result'] == 'sent'
    for body in (frozen['_html_body'], frozen['_text_body']):
        assert 'delivery is unconfirmed' in body.lower()
        assert 'nothing now' not in body.lower()
    assert fn.queue_recovery_alert(
        temp_db, user, recovery_step='First Gmail setup reminder',
        event_step='signup_10', subject='Connect Gmail', result='sent',
        sender=sender) == 'duplicate'
    assert len(calls) == 1


def test_existing_frozen_recovery_without_deadline_needs_attention(temp_db):
    user = _user(temp_db, google_id='pending:old-receipt')
    old = {'user_id': user['id'], 'kind': 'recovery', 'email': user['email'],
           'result': 'sent', '_subject': 'Historical frozen subject',
           '_html_body': '<p>Historical frozen HTML</p>',
           '_text_body': 'Historical frozen text',
           '_recipient': 'alixgrosbard@gmail.com'}
    assert temp_db.insert_lifecycle_send(
        id='old-frozen-receipt', user_id=user['id'],
        campaign=fn.ACCOUNT_ALERT_CAMPAIGN, step='recovery_signup_10_sent',
        trigger='customer_recovery_result', template_version='account-alerts-1',
        eligibility=json.dumps(old), send_status='failed', episode_id='signup')
    sender, calls = _sender()
    assert fn.process_account_alert_retries(temp_db, sender=sender) == {'needs_attention': 1}
    assert calls == []
    assert temp_db.get_lifecycle_send(
        user['id'], fn.ACCOUNT_ALERT_CAMPAIGN, 'recovery_signup_10_sent', 'signup'
    )['send_status'] == 'needs_attention'


def test_recovery_plan_reports_submission_with_delivery_unknown(temp_db):
    user = _user(temp_db, google_id='pending:plan-submitted')
    _record_send(temp_db, user['id'], 'signup', 'signup_10', 'signup')
    plan = fn.recovery_plan(temp_db, user, 'pending_never_connected')
    assert 'submitted' in plan.lower()
    assert 'delivery is unconfirmed' in plan.lower()
    assert 'was sent' not in plan.lower()


# The production change these regressions detect is replacing account-specific
# recovery ownership/history with a global enabled flag or a blanket no-mail claim.
def _recovery_account(db, *, entitled=True):
    user = _user(db, email='recovery-plan@example.com', google_id='google:plan')
    _set_user_fields(db, user['id'], onboarding_complete=1,
                     reauth_required_at='2026-10-30T01:38:00Z',
                     timezone='America/New_York', trial_ends_at='2020-01-01',
                     stripe_subscription_id='sub_test' if entitled else None)
    return db.get_user(user['id'])


def _access_receipt(db, user, *, campaign='gmail_renewal', step='email_3',
                    episode='2026-10-30', at='2026-10-28T14:00:00Z',
                    provider='access-final', status='sent'):
    assert db.insert_lifecycle_send_if_absent(
        id=f'{campaign}-{step}-{episode}', user_id=user['id'], campaign=campaign,
        step=step, episode_id=episode, send_status=status, created_at=at,
        provider_message_id=provider, template_version='oct9_v1', trigger='test')


def _access_event(db, user, *, provider='access-final', event='email.delivered',
                  recipient=None, bound=True, suffix='1'):
    with db._connection() as conn:
        conn.execute('INSERT INTO email_events(resend_event_id,resend_message_id,event_type,user_id,recipient_email,occurred_at) VALUES(?,?,?,?,?,?)',
                     (event+suffix,provider,event,user['id'] if bound else None,
                      recipient,'2026-10-28T14:00:10Z'))


def test_disconnect_plan_distinguishes_prior_preventive_delivery_and_new_recovery(
        temp_db, monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    user = _recovery_account(temp_db)
    _access_receipt(temp_db,user)
    _access_event(temp_db,user,recipient=user['email'])
    _access_event(temp_db,user,event='email.opened',recipient=user['email'])
    plan = fn.recovery_plan(temp_db,user,'established_disconnected',
                            now=datetime(2026,10,30,12,tzinfo=timezone.utc))
    assert 'preventive renewal email_3' in plan
    assert 'provider accepted' in plan and 'delivery confirmed' in plan
    assert 'reported opens: 1' in plan
    assert 'No provider-accepted reconnect for this disconnect episode' in plan
    assert 'Renewal recovery owns this account' in plan
    assert 'Oct 30, 2026' in plan and '10:00 through 10:09' in plan
    assert 'conditional' in plan and 'not a scheduled send' in plan
    assert 'No bound completion recorded for this disconnect episode' in plan
    assert 'reminders remain enabled' not in plan


def test_service_hold_explains_separate_legacy_route_and_local_window(temp_db, monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    monkeypatch.setenv('REAUTH_RESCUE_ENABLED','1')
    monkeypatch.delenv('CRM_MONEY_PROTECTION_ENABLED',raising=False)
    monkeypatch.delenv('REAUTH_RESCUE_ACCOUNTS',raising=False)
    user = _recovery_account(temp_db,entitled=False)
    monkeypatch.setattr(temp_db,'has_continuing_service_for_outreach',lambda uid:False)
    plan = fn.recovery_plan(temp_db,user,'established_disconnected',
                            now=datetime(2026,10,30,3,tzinfo=timezone.utc))
    assert 'service_not_active' in plan
    assert 'Legacy reconnect route' in plan
    assert '10:00 through 11:59' in plan
    assert 'Oct 30, 2026' in plan
    assert 'No prior access-email receipt recorded' in plan
    assert 'not a scheduled send' in plan


def test_recovery_plan_rejects_wrong_recipient_delivery_and_prior_episode_callback(
        temp_db,monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    user = _recovery_account(temp_db)
    _access_receipt(temp_db,user)
    _access_event(temp_db,user,recipient='other@example.com',bound=False)
    _access_event(temp_db,user,event='email.opened',recipient='other@example.com')
    with temp_db._connection() as conn:
        conn.execute('INSERT INTO gmail_renewal_outreach(user_id,expiry_date,consent_completed_at) VALUES(?,?,?)',
                     (user['id'],'2026-10-29','2026-10-29T23:00:00Z'))
    plan = fn.recovery_plan(temp_db,user,'established_disconnected',
                            now=datetime(2026,10,30,12,tzinfo=timezone.utc))
    assert 'delivery unmeasured' in plan and 'reported opens: unmeasured' in plan
    assert 'No bound completion recorded for this disconnect episode' in plan
    # A missing recipient remains compatible only with an exact account binding.
    _access_event(temp_db,user,recipient=None,bound=True,suffix='2')
    assert 'delivery confirmed' in fn.recovery_plan(
        temp_db,user,'established_disconnected',now=datetime(2026,10,30,12,tzinfo=timezone.utc))


def test_recovery_plan_exposes_account_reservation_and_does_not_count_it_as_email(
        temp_db,monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    user = _recovery_account(temp_db)
    _access_receipt(temp_db,user,campaign='gmail_access_reservation',step='delivery',
                    episode='account',provider=None,status='unknown')
    plan = fn.recovery_plan(temp_db,user,'established_disconnected',
                            now=datetime(2026,10,30,12,tzinfo=timezone.utc))
    assert 'access_reservation_needs_review' in plan
    assert 'No prior access-email receipt recorded' in plan
    assert 'Next recovery held' in plan


def test_recovery_plan_after_window_uses_next_business_day_and_is_read_only(
        temp_db,monkeypatch):
    from contextlib import contextmanager
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    user = _recovery_account(temp_db)
    original = temp_db._connection
    statements=[]
    @contextmanager
    def tracked():
        with original() as conn:
            conn.set_trace_callback(statements.append)
            yield conn
    monkeypatch.setattr(temp_db,'_connection',tracked)
    plan = fn.recovery_plan(temp_db,user,'established_disconnected',
                            now=datetime(2026,10,30,15,tzinfo=timezone.utc))
    assert 'Nov 2, 2026' in plan
    assert not any(sql.lstrip().upper().startswith(('INSERT','UPDATE','DELETE','CREATE','ALTER','REPLACE')) for sql in statements)


def test_new_disconnect_alert_assigns_operations_and_frozen_retry_stays_identical(
        temp_db,monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    user = _recovery_account(temp_db)
    sender,calls = _sender([RuntimeError('offline'),{'id':'retried'}])
    assert fn.queue_gmail_status_alert(temp_db,user,status='established_disconnected',sender=sender)=='failed'
    frozen=temp_db.get_lifecycle_send(user['id'],fn.ACCOUNT_ALERT_CAMPAIGN,'gmail_status',user['reauth_required_at'])
    payload=json.loads(frozen['eligibility'])
    assert 'Internal follow-up: DailyNest operations' in payload['_text_body']
    assert 'Review the account in Admin if the customer needs help' not in payload['_text_body']
    _access_receipt(temp_db,user)
    assert fn.process_account_alert_retries(temp_db,sender=sender)=={'sent':1}
    assert calls[0]==calls[1]


def test_recovery_plan_refreshes_stale_episode_and_separates_bound_callback(
        temp_db,monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    user = _recovery_account(temp_db)
    stale = dict(user)
    _access_receipt(temp_db,user,campaign='gmail_renewal_recovery',step='recovery_1',
                    episode=stale['reauth_required_at'],at='2026-10-30T02:00:00Z',provider='old-recovery')
    _set_user_fields(temp_db,user['id'],reauth_required_at='2026-10-30T11:08:03Z')
    with temp_db._connection() as conn:
        conn.execute('INSERT INTO gmail_renewal_outreach(user_id,expiry_date,consent_completed_at) VALUES(?,?,?)',
                     (user['id'],'2026-10-30','2026-10-30T11:00:00Z'))
    plan=fn.recovery_plan(temp_db,stale,'established_disconnected',
                          now=datetime(2026,10,30,12,tzinfo=timezone.utc))
    assert 'No provider-accepted reconnect for this disconnect episode' in plan
    assert 'No bound completion recorded for this disconnect episode' in plan
    # Fresh exact account/local-date completion after this marker is separate
    # positive evidence. It must not be called an open, a delivered email or Gmail read.
    with temp_db._connection() as conn:
        conn.execute('UPDATE gmail_renewal_outreach SET consent_completed_at=? WHERE user_id=?',
                     ('2026-10-30T11:15:00Z',user['id']))
    plan=fn.recovery_plan(temp_db,stale,'established_disconnected',
                          now=datetime(2026,10,30,12,tzinfo=timezone.utc))
    assert 'Bound completion recorded for this disconnect episode' in plan
    assert 'renewal_completed' in plan
    assert 'Gmail access verified' not in plan


def test_recovery_plan_read_failure_is_explicit_unknown_without_clean_history_claim(
        temp_db,monkeypatch):
    user=_recovery_account(temp_db)
    def broken(*args):raise RuntimeError('read unavailable')
    monkeypatch.setattr(temp_db,'_connection',broken)
    plan=fn.recovery_plan(temp_db,user,'established_disconnected')
    assert 'could not verify' in plan and 'operations must review' in plan
    assert 'No prior' not in plan and 'reminders remain enabled' not in plan


def test_disconnect_callers_personal_followup_hint_is_assigned_to_operations(temp_db):
    user=_recovery_account(temp_db)
    sender,calls=_sender()
    assert fn.queue_gmail_status_alert(
        temp_db,user,status='established_disconnected',sender=sender,
        next_step='Review Admin if the customer needs a personal follow-up.')=='sent'
    assert 'Internal follow-up: DailyNest operations:' in calls[0]['text_body']
    assert 'What you need to do:' not in calls[0]['text_body']
    assert 'No founder action is requested.' in calls[0]['text_body']


def test_recovery_plan_requires_verified_nonfuture_event_time(temp_db,monkeypatch):
    """Removing the event clock check would falsely confirm unmeasured evidence."""
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED','1')
    user=_recovery_account(temp_db)
    _access_receipt(temp_db,user)
    for event in ('email.delivered','email.opened','email.clicked'):
        _access_event(temp_db,user,event=event,recipient=user['email'])
    now=datetime(2026,10,30,12,tzinfo=timezone.utc)
    for unverified_at in ('bad-time',None,'','2026-10-30T12:00:01Z'):
        with temp_db._connection() as conn:
            conn.execute('UPDATE email_events SET occurred_at=?',(unverified_at,))
        plan=fn.recovery_plan(temp_db,user,'established_disconnected',now=now)
        assert 'delivery unmeasured' in plan
        assert 'delivery confirmed' not in plan
        assert 'reported opens: unmeasured' in plan
        assert 'reported link clicks: unmeasured' in plan
        assert 'provider accepted' in plan  # Durable accepted receipt is separate.
    with temp_db._connection() as conn:
        conn.execute('UPDATE email_events SET occurred_at=?',('2026-10-30T12:00:00Z',))
    plan=fn.recovery_plan(temp_db,user,'established_disconnected',now=now)
    assert 'delivery confirmed' in plan
    assert 'reported opens: 1' in plan and 'reported link clicks: 1' in plan
