"""Renewal metadata is account-bound and independent of token refreshes."""

from database import Database


def test_corrected_google_deadline_reuses_receipt_but_new_consent_starts_new_cycle(tmp_path):
    db = Database(db_path=str(tmp_path / 'renewal.db'))
    uid = db.create_user('parent@example.com', 'google-parent')
    db.upsert_user_tokens(uid, 'access', 'refresh')
    db.insert_lifecycle_send(id='mail1', user_id=uid, campaign='gmail_renewal',
                            step='email_1', episode_id='2026-11-02',
                            send_status='sent', provider_message_id='provider1',
                            created_at='2026-10-14T14:00:00')
    assert db.find_gmail_renewal_send(uid, 'email_1', '2026-10-30')['id'] == 'mail1'
    from datetime import datetime
    assert db.record_gmail_grant_metadata(uid, 'google-parent', None,
                                         'not_reported', datetime(2026, 10, 15))
    assert db.find_gmail_renewal_send(uid, 'email_1', '2027-04-15') is None


def test_enabled_campaign_owns_existing_paid_gmail_recovery(temp_db, monkeypatch):
    import lifecycle
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    monkeypatch.setattr(lifecycle, '_non_gmail_waitlist_opt_out', lambda *args: False)
    # Exercise the real fresh-account lookup required before recovery ownership.
    db = temp_db
    uid = db.create_user('parent@example.com', 'google-parent')
    db.update_user(uid, onboarding_complete=1)
    db.update_user_billing(uid, stripe_subscription_id='sub_synthetic')
    db.mark_reauth_required(uid)
    user = db.get_user(uid)
    assert lifecycle.send_reconnect_for_user(db, user) == 'handled_by_renewal_recovery'


def test_cycle_upsert_preserves_click_and_consent(tmp_path):
    db = Database(db_path=str(tmp_path / 'renewal.db'))
    user_id = db.create_user('parent@example.com', 'google-parent')
    other_id = db.create_user('other@example.com', 'google-other')
    assert db.upsert_gmail_renewal_notice(
        user_id, '2026-10-31', 'google-message-1',
        '2026-10-01T10:00:00Z', '2026-10-02T10:00:00Z',
        deadline_verified_at='2026-10-02T10:00:00Z')
    assert db.mark_gmail_renewal_link_opened(
        other_id, '2026-10-31') is False
    assert db.mark_gmail_renewal_completed(
        other_id, '2026-10-31') is False
    assert db.mark_gmail_renewal_link_opened(
        user_id, '2026-10-31', '2026-10-03T10:00:00Z')
    assert db.mark_gmail_renewal_link_opened(
        user_id, '2026-10-31', '2026-10-04T10:00:00Z')
    assert db.mark_gmail_renewal_completed(
        user_id, '2026-10-31', '2026-10-04T11:00:00Z')
    assert db.mark_gmail_renewal_completed(
        user_id, '2026-10-31', '2026-10-04T12:00:00Z') is False

    # A repeated search must never reopen a completed cycle.
    assert db.upsert_gmail_renewal_notice(
        user_id, '2026-10-31', 'google-message-2',
        '2026-10-02T10:00:00Z', '2026-10-05T10:00:00Z')
    row = db.get_gmail_renewal_cycle(user_id, '2026-10-31')
    assert row['notice_message_id'] == 'google-message-2'
    assert row['detected_at'] == '2026-10-02T10:00:00Z'
    assert row['link_opened_at'] == '2026-10-03T10:00:00Z'
    assert row['consent_completed_at'] == '2026-10-04T11:00:00Z'
    assert row['deadline_verified_at'] == '2026-10-02T10:00:00Z'


def test_cycle_listing_and_scan_candidates(tmp_path):
    db = Database(db_path=str(tmp_path / 'renewal.db'))
    healthy = db.create_user('healthy@example.com', 'google-healthy')
    pending = db.create_user('pending@example.com', 'pending:pending')
    paused = db.create_user('paused@example.com', 'google-paused')
    stopped = db.create_user('stopped@example.com', 'google-stopped')
    no_refresh = db.create_user('no-refresh@example.com', 'google-no-refresh')
    for uid in (healthy, pending, paused, stopped):
        db.upsert_user_tokens(uid, 'access', 'refresh')
    db.upsert_user_tokens(no_refresh, 'access', None)
    with db._connection() as conn:
        conn.execute("UPDATE users SET reauth_required_at = '2026-10-01' WHERE id = ?",
                     (paused,))
        conn.execute("UPDATE users SET digests_stopped_at = '2026-10-01' WHERE id = ?",
                     (stopped,))
    assert [r['id'] for r in db.list_gmail_renewal_scan_candidates()] == [healthy]

    db.upsert_gmail_renewal_notice(
        healthy, '2026-10-31', 'm1', '2026-10-01T10:00:00Z')
    db.upsert_gmail_renewal_notice(
        healthy, '2027-04-30', 'm2', '2027-04-01T10:00:00Z')
    assert [r['expiry_date'] for r in db.list_gmail_renewal_cycles(
        due_before='2026-12-01', open_only=True)] == ['2026-10-31']
    db.mark_gmail_renewal_completed(healthy, '2026-10-31')
    assert [r['expiry_date'] for r in db.list_gmail_renewal_cycles(
        open_only=True)] == ['2027-04-30']


def test_rejects_invalid_deadline(tmp_path):
    db = Database(db_path=str(tmp_path / 'renewal.db'))
    assert db.upsert_gmail_renewal_notice(
        'user', '2026-02-30', 'm1', '2026-01-01') is False
    assert db.list_gmail_renewal_cycles() == []


def test_authenticated_deadline_can_keep_arrival_time_explicitly_unknown(tmp_path):
    db = Database(db_path=str(tmp_path / 'renewal.db'))
    uid = db.create_user('parent@example.com', 'google-parent')
    assert db.upsert_gmail_renewal_notice(uid, '2026-10-30', 'message', '')
    assert db.get_gmail_renewal_cycle(uid, '2026-10-30')['notice_received_at'] == ''
    assert not db.upsert_gmail_renewal_notice(uid, '2026-10-31', 'message2', None)


def test_projected_outreach_consent_is_separate_from_verified_notice(tmp_path):
    db = Database(db_path=str(tmp_path / 'renewal.db'))
    user_id = db.create_user('parent@example.com', 'google-parent')
    other_id = db.create_user('other@example.com', 'google-other')
    assert db.create_gmail_renewal_outreach(user_id, '2026-11-10')
    assert db.get_gmail_renewal_cycle(user_id, '2026-11-10') is None
    assert not db.mark_gmail_renewal_outreach_completed(other_id, '2026-11-10')
    assert db.mark_gmail_renewal_outreach_link_opened(user_id, '2026-11-10')
    assert db.get_gmail_renewal_outreach(user_id, '2026-11-10')['consent_completed_at'] is None
    assert db.mark_gmail_renewal_outreach_completed(user_id, '2026-11-10')
    assert db.get_gmail_renewal_outreach(user_id, '2026-11-10')['consent_completed_at']
