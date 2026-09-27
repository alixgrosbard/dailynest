from datetime import datetime, timezone

import lifecycle


NIGHT_ET = datetime(2026, 9, 18, 7, 2, tzinfo=timezone.utc)   # 3:02am ET
TEN_ET = datetime(2026, 9, 18, 14, 0, tzinfo=timezone.utc)    # 10:00am ET
SEVEN_LA = datetime(2026, 9, 18, 14, 0, tzinfo=timezone.utc)  # 7:00am LA
TEN_LA = datetime(2026, 9, 18, 17, 0, tzinfo=timezone.utc)    # 10:00am LA


def _user(db, email="parent@example.com", timezone_name="America/New_York"):
    uid = db.create_user(email, f"google-{email}", "Parent")
    db.update_user(uid, timezone=timezone_name)
    with db._connection() as conn:
        conn.execute(
            "UPDATE users SET reauth_required_at = ? WHERE id = ?",
            ("2026-09-17 12:00:00", uid),
        )
        conn.commit()
    return db.get_user(uid)


def _sender(calls):
    def send(**kwargs):
        calls.append(kwargs)
        return {"id": f"provider-{len(calls)}"}
    return send


def test_send_lifecycle_customer_window_claims_only_during_local_morning(temp_db):
    user = _user(temp_db, email="window@example.com")
    guarded = (
        ("reconnect", "reconnect_1"),
        ("reconnect", "reconnect_2"),
        ("reconnect", "reconnect_3"),
        ("signup", "signup_10"),
        ("signup", "signup_11"),
        ("signup", "signup_12"),
        ("founder_checkin", "checkin"),
        ("trial", "trial_14_no_card"),
        ("payment_failure", "payment_22"),
    )

    for index, (campaign, step) in enumerate(guarded):
        calls = []
        episode = f"episode-{index}"
        outcome = lifecycle._send_lifecycle(
            temp_db, user, campaign, step, episode_id=episode,
            trigger="test", subject="Test reminder", html_body="<p>Test</p>",
            text_body="Test", sender=_sender(calls), now=NIGHT_ET)
        assert outcome == "outside_customer_window"
        assert calls == []
        assert temp_db.get_lifecycle_send(
            user["id"], campaign, step, episode) is None

    for index, (campaign, step) in enumerate(guarded):
        calls = []
        episode = f"episode-{index}"
        outcome = lifecycle._send_lifecycle(
            temp_db, user, campaign, step, episode_id=episode,
            trigger="test", subject="Test reminder", html_body="<p>Test</p>",
            text_body="Test", sender=_sender(calls), now=TEN_ET)
        assert outcome == "sent"
        assert len(calls) == 1
        duplicate = lifecycle._send_lifecycle(
            temp_db, user, campaign, step, episode_id=episode,
            trigger="test", subject="Changed", html_body="<p>Changed</p>",
            text_body="Changed", sender=_sender(calls), now=TEN_ET)
        assert duplicate == "duplicate"
        assert len(calls) == 1


def test_real_selectors_preserve_customer_timezone_and_processor_uses_it(
        temp_db, monkeypatch):
    import founder_notify

    user = _user(temp_db, email="la@example.com", timezone_name="America/Los_Angeles")
    paused = temp_db.get_reauth_paused_users()
    eligible = temp_db.get_reauth_email_eligible_users()
    assert next(row for row in paused if row["id"] == user["id"])["timezone"] == "America/Los_Angeles"
    assert next(row for row in eligible if row["id"] == user["id"])["timezone"] == "America/Los_Angeles"

    temp_db.set_payment_dunning(user["id"], "sub-la")
    dunning = temp_db.list_open_payment_dunning()
    assert next(row for row in dunning if row["id"] == user["id"])["timezone"] == "America/Los_Angeles"

    calls = []
    founder_calls = []
    monkeypatch.setattr(
        founder_notify, "queue_recovery_alert",
        lambda *args, **kwargs: founder_calls.append((args, kwargs)),
    )
    assert lifecycle.process_reconnect_sequence(
        temp_db, now=SEVEN_LA, sender=_sender(calls)
    ) == {"outside_customer_window": 1}
    assert calls == []
    assert founder_calls == []
    assert lifecycle.process_reconnect_sequence(
        temp_db, now=TEN_LA, sender=_sender(calls)
    ) == {"sent": 1}
    assert len(calls) == 1
    assert len(founder_calls) == 1


def test_payment_21_23_and_cancellation_are_immediate_at_night(temp_db, monkeypatch):
    monkeypatch.setenv("CRM_MONEY_PROTECTION_ENABLED", "1")
    monkeypatch.setattr(lifecycle, "_now", lambda: NIGHT_ET.replace(tzinfo=None))
    user = _user(temp_db, email="billing@example.com")
    calls = []
    sender = _sender(calls)
    invoice = {"subscription": "sub-night", "next_payment_attempt": None}
    assert lifecycle.on_invoice_payment_failed(
        temp_db, user, invoice, sender=sender) == "sent"
    assert len(calls) == 2
    assert "payment" in calls[0]["text_body"].lower()
    assert "payment" in calls[1]["text_body"].lower()

    cancel = lifecycle.on_subscription_cancelled(
        temp_db, user, {"id": "cancel-night", "cancel_at": 0}, sender=sender)
    assert cancel == "sent"
    assert len(calls) == 3
    assert "cancel" in calls[2]["subject"].lower()


def test_legacy_reauth_fallback_does_not_send_at_night_after_money_error(
        temp_db, monkeypatch):
    import email_service
    import main

    user = _user(temp_db, email="fallback@example.com")
    monkeypatch.setenv("REAUTH_RESCUE_ENABLED", "1")
    monkeypatch.setattr(email_service, "reauth_rescue_allows", lambda email: True)
    monkeypatch.setattr(lifecycle, "money_protection_enabled", lambda: True)

    def money_path_fails(*args, **kwargs):
        raise RuntimeError("money-protection unavailable")

    monkeypatch.setattr(lifecycle, "send_reconnect_for_user", money_path_fails)
    legacy_calls = []
    monkeypatch.setattr(
        email_service, "send_reauth_reconnect_email",
        lambda *args, **kwargs: legacy_calls.append((args, kwargs)),
    )

    main._maybe_send_reauth_email(temp_db, user["id"], now=NIGHT_ET)
    assert legacy_calls == []
