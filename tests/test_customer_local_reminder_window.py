from datetime import datetime, timedelta, timezone

import lifecycle
import founder_notify
import email_service
import main
import drip_scheduler


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return {"id": f"provider-{len(self.calls)}"}


def _et_clock(hour, minute=0):
    # September 18, 2026 is still daylight time in New York.
    return datetime(2026, 9, 18, hour + 4, minute, tzinfo=timezone.utc)


def _paused_user(db, email="paused@example.com", tz="America/New_York"):
    uid = db.create_user(email, "g-" + email, "Sam")
    db.update_user(uid, timezone=tz)
    db.mark_reauth_required(uid)
    return db.get_user(uid)


def test_reconnect_due_at_302_et_waits_then_sends_once_at_10(temp_db, monkeypatch):
    user = _paused_user(temp_db)
    with temp_db._connection() as conn:
        conn.execute(
            "UPDATE users SET google_id = ? WHERE id = ?",
            ("pending:paused@example.com", user["id"]),
        )
        conn.commit()
    user = temp_db.get_user(user["id"])
    episode = user["reconnect_episode_id"]
    sent_at = _et_clock(3) - timedelta(days=2)
    lifecycle.record_send(
        temp_db, user, "reconnect", "reconnect_1", episode_id=episode,
        trigger="test", send_status="sent", provider_message_id="old",
        created_at=sent_at.isoformat())
    recorder = Recorder()
    founder_calls = []
    monkeypatch.setattr(
        founder_notify, "queue_recovery_alert",
        lambda *args, **kwargs: founder_calls.append((args, kwargs)),
    )

    assert lifecycle.next_reconnect_step(
        temp_db, user, now=_et_clock(3, 2).replace(tzinfo=None)) == 2
    assert lifecycle.send_reconnect_for_user(
        temp_db, user, now=_et_clock(3, 2), sender=recorder
    ) == "outside_customer_window"
    assert recorder.calls == []
    assert founder_calls == []
    assert temp_db.get_lifecycle_send(
        user["id"], "reconnect", "reconnect_2", episode) is None

    assert lifecycle.send_reconnect_for_user(
        temp_db, user, now=_et_clock(10), sender=recorder
    ) == "sent"
    assert len(recorder.calls) == 1
    assert recorder.calls[0]["subject"] == "Your first digest is waiting on Gmail"
    assert "isn't connected" in recorder.calls[0]["text_body"]
    assert len(founder_calls) == 1

    assert lifecycle.send_reconnect_for_user(
        temp_db, user, now=_et_clock(10, 30), sender=recorder
    ) == "waiting_or_done"
    assert len(recorder.calls) == 1
    assert len(founder_calls) == 1


def test_non_gmail_waitlist_stops_an_existing_reconnect_sequence(
        temp_db, monkeypatch):
    email = 'outlook-parent@example.com'
    user = _paused_user(temp_db, email)
    with temp_db._connection() as conn:
        conn.execute(
            "UPDATE users SET google_id = ? WHERE id = ?",
            (f"pending:{email}", user["id"]),
        )
        conn.commit()
    temp_db.add_to_waitlist(email, source='provider_notify')
    user = temp_db.get_user(user['id'])
    episode = user['reconnect_episode_id']
    lifecycle.record_send(
        temp_db, user, 'reconnect', 'reconnect_1', episode_id=episode,
        trigger='test', send_status='sent', provider_message_id='old-1',
        created_at=(_et_clock(10) - timedelta(days=8)).isoformat())
    lifecycle.record_send(
        temp_db, user, 'reconnect', 'reconnect_2', episode_id=episode,
        trigger='test', send_status='sent', provider_message_id='old-2',
        created_at=(_et_clock(10) - timedelta(days=6)).isoformat())
    recorder = Recorder()
    founder_calls = []
    monkeypatch.setattr(
        founder_notify, 'queue_recovery_alert',
        lambda *args, **kwargs: founder_calls.append((args, kwargs)),
    )

    outcome = lifecycle.send_reconnect_for_user(
        temp_db, user, now=_et_clock(10), sender=recorder)

    assert outcome == 'skip_non_gmail_waitlist'
    assert recorder.calls == []
    assert founder_calls == []
    assert temp_db.get_lifecycle_send(
        user['id'], 'reconnect', 'reconnect_3', episode) is None


def test_legacy_reconnect_skips_non_gmail_waitlist(temp_db, monkeypatch):
    email = 'legacy-outlook-parent@example.com'
    user = _paused_user(temp_db, email)
    with temp_db._connection() as conn:
        conn.execute(
            "UPDATE users SET google_id = ? WHERE id = ?",
            (f"pending:{email}", user["id"]),
        )
        conn.commit()
    temp_db.add_to_waitlist(email, source='provider_notify')
    sent = []
    monkeypatch.setenv('REAUTH_RESCUE_ENABLED', '1')
    monkeypatch.delenv('CRM_MONEY_PROTECTION_ENABLED', raising=False)
    monkeypatch.setattr(
        email_service, 'send_reauth_reconnect_email',
        lambda recipient, name='': sent.append(recipient))

    main._maybe_send_reauth_email(temp_db, user['id'], now=_et_clock(10))

    assert sent == []
    assert temp_db.get_user(user['id']).get('reauth_email_sent_at') is None


def test_legacy_in_pipeline_reconnect_uses_same_window(temp_db, monkeypatch):
    user = _paused_user(temp_db, "legacy@example.com")
    sent = []
    founder_calls = []
    monkeypatch.setenv("REAUTH_RESCUE_ENABLED", "1")
    monkeypatch.delenv("CRM_MONEY_PROTECTION_ENABLED", raising=False)
    monkeypatch.setattr(email_service, "send_reauth_reconnect_email",
                        lambda email, name="": sent.append(email))
    monkeypatch.setattr(
        founder_notify, "queue_recovery_alert",
        lambda *args, **kwargs: founder_calls.append((args, kwargs)),
    )

    main._maybe_send_reauth_email(temp_db, user["id"], now=_et_clock(3, 2))
    assert sent == []
    assert founder_calls == []
    assert temp_db.get_user(user["id"]).get("reauth_email_sent_at") is None

    main._maybe_send_reauth_email(temp_db, user["id"], now=_et_clock(10))
    assert sent == ["legacy@example.com"]
    assert len(founder_calls) == 1


def test_money_protection_in_pipeline_passes_customer_clock_to_lifecycle(
        temp_db, monkeypatch):
    user = _paused_user(temp_db, "money@example.com")
    seen = []
    monkeypatch.setenv("CRM_MONEY_PROTECTION_ENABLED", "1")
    monkeypatch.setattr(lifecycle, "send_reconnect_for_user",
                        lambda db, current, now=None: seen.append(now))

    night = _et_clock(3, 2)
    main._maybe_send_reauth_email(temp_db, user["id"], now=night)
    assert seen == [lifecycle._utc_naive(night)]


def test_legacy_hourly_reconnect_uses_same_window(temp_db, monkeypatch):
    user = _paused_user(temp_db, "hourly-legacy@example.com")
    sent = []
    monkeypatch.setenv("REAUTH_RESCUE_ENABLED", "1")
    monkeypatch.delenv("CRM_MONEY_PROTECTION_ENABLED", raising=False)
    monkeypatch.setattr(email_service, "send_reauth_reconnect_email",
                        lambda email, name="": sent.append(email))
    monkeypatch.setattr(founder_notify, "queue_recovery_alert", lambda *args, **kwargs: None)

    drip_scheduler.process_reauth_rescue(temp_db, now_utc=_et_clock(3, 2))
    assert sent == []
    assert temp_db.get_user(user["id"]).get("reauth_email_sent_at") is None

    drip_scheduler.process_reauth_rescue(temp_db, now_utc=_et_clock(10))
    assert sent == ["hourly-legacy@example.com"]


def test_legacy_hourly_reconnect_skips_non_gmail_waitlist(
        temp_db, monkeypatch):
    email = 'hourly-outlook-parent@example.com'
    user = _paused_user(temp_db, email)
    with temp_db._connection() as conn:
        conn.execute(
            "UPDATE users SET google_id = ? WHERE id = ?",
            (f"pending:{email}", user["id"]),
        )
        conn.commit()
    temp_db.add_to_waitlist(email, source='provider_notify')
    sent = []
    monkeypatch.setenv('REAUTH_RESCUE_ENABLED', '1')
    monkeypatch.delenv('CRM_MONEY_PROTECTION_ENABLED', raising=False)
    monkeypatch.setattr(
        email_service, 'send_reauth_reconnect_email',
        lambda recipient, name='': sent.append(recipient))

    drip_scheduler.process_reauth_rescue(temp_db, now_utc=_et_clock(10))

    assert sent == []
    assert temp_db.get_user(user['id']).get('reauth_email_sent_at') is None


def _signup_user(db, email, *, timezone_name="America/New_York", google_id=None,
                 onboarding_complete=0):
    uid = db.create_user(email, google_id or "pending:" + email, "Sam")
    db.update_user(uid, timezone=timezone_name, onboarding_complete=onboarding_complete)
    with db._connection() as conn:
        conn.execute("UPDATE users SET created_at = ? WHERE id = ?",
                     ("2026-09-15 12:00:00", uid))
    return db.get_user(uid)


def test_signup_10_11_12_all_defer_before_window_and_send_in_window(temp_db, monkeypatch):
    monkeypatch.setattr(founder_notify, "queue_recovery_alert", lambda *args, **kwargs: None)
    pending10 = _signup_user(temp_db, "signup10@example.com")
    pending11 = _signup_user(temp_db, "signup11@example.com")
    pending12 = _signup_user(temp_db, "signup12@example.com", google_id="g-signup12")
    temp_db.upsert_user_tokens(pending12["id"], "access", "refresh")
    lifecycle.record_send(
        temp_db, pending11, "signup", "signup_10", episode_id=lifecycle.SIGNUP_EPISODE,
        trigger="test", send_status="sent", provider_message_id="old",
        created_at=(_et_clock(10) - timedelta(days=2)).isoformat())
    recorder = Recorder()

    assert lifecycle.process_incomplete_signup(
        temp_db, now=_et_clock(3, 2), sender=recorder
    ) == {}
    assert recorder.calls == []
    assert temp_db.get_lifecycle_send(
        pending10["id"], "signup", "signup_10", lifecycle.SIGNUP_EPISODE) is None
    assert temp_db.get_lifecycle_send(
        pending12["id"], "signup", "signup_12", lifecycle.SIGNUP_EPISODE) is None
    assert temp_db.get_lifecycle_send(
        pending11["id"], "signup", "signup_11", lifecycle.SIGNUP_EPISODE) is None

    result = lifecycle.process_incomplete_signup(
        temp_db, now=_et_clock(10), sender=recorder
    )
    assert result.get("sent") == 3
    assert len(recorder.calls) == 3
    for pending, step in (
            (pending10, "signup_10"),
            (pending11, "signup_11"),
            (pending12, "signup_12")):
        row = temp_db.get_lifecycle_send(
            pending["id"], "signup", step, lifecycle.SIGNUP_EPISODE)
        assert row["send_status"] == "sent"


def test_missing_and_invalid_timezone_use_new_york_fallback(temp_db):
    missing = _paused_user(temp_db, "missing-tz@example.com", tz=None)
    invalid = _paused_user(temp_db, "invalid-tz@example.com", tz="Mars/Clock")
    assert not lifecycle._is_morning_send_hour(missing.get("timezone"), _et_clock(3))
    assert not lifecycle._is_morning_send_hour(invalid.get("timezone"), _et_clock(3))
    assert lifecycle._is_morning_send_hour(missing.get("timezone"), _et_clock(10))
    assert lifecycle._is_morning_send_hour(invalid.get("timezone"), _et_clock(10))


def test_dst_clock_uses_customer_local_hour():
    nine_am_est = datetime(2026, 11, 1, 14, 0, tzinfo=timezone.utc)
    ten_am_est = datetime(2026, 11, 1, 15, 0, tzinfo=timezone.utc)
    assert not lifecycle._is_morning_send_hour("America/New_York", nine_am_est)
    assert lifecycle._is_morning_send_hour("America/New_York", ten_am_est)
