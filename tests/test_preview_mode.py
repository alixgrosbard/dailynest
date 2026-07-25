"""PREVIEW MODE (founder-ordered 2026-07-25).

"can we start previewing what their digests WOULD look like so we can start
finding errors before their digests start sending to them?"

A family in preview mode has their digest built EXACTLY as normal — same
scan, same parse, same render — but delivered to the review address. They
receive nothing. This is the default state for founding-member waitlist
signups until their wave opens, and it lets us find errors in a real inbox
before that family's first impression.

Safety contract under test:
  - preview redirects only the SCHEDULED path; an explicit admin send with a
    forced recipient list is never silently redirected.
  - a read error fails toward LIVE delivery, never toward silently
    withholding a paying customer's digest.
  - 'always' never expires; a dated preview expires at end of that day.
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestPreviewCrud:
    def test_default_is_live(self, temp_db):
        uid = temp_db.create_user('live@example.com', 'g-live', 'Live')
        assert temp_db.is_previewing(uid) is False

    def test_set_and_clear(self, temp_db):
        uid = temp_db.create_user('p@example.com', 'g-p', 'P')
        assert temp_db.set_preview_mode(uid)
        assert temp_db.is_previewing(uid) is True
        assert temp_db.clear_preview_mode(uid)
        assert temp_db.is_previewing(uid) is False

    def test_always_never_expires(self, temp_db):
        uid = temp_db.create_user('a@example.com', 'g-a', 'A')
        temp_db.set_preview_mode(uid, 'always')
        assert temp_db.is_previewing(uid, today_iso='2099-01-01') is True

    def test_dated_preview_expires_after_that_day(self, temp_db):
        uid = temp_db.create_user('d@example.com', 'g-d', 'D')
        temp_db.set_preview_mode(uid, '2026-09-08')
        assert temp_db.is_previewing(uid, today_iso='2026-09-08') is True
        assert temp_db.is_previewing(uid, today_iso='2026-09-09') is False

    def test_started_at_stamped_once(self, temp_db):
        uid = temp_db.create_user('s@example.com', 'g-s', 'S')
        temp_db.set_preview_mode(uid)
        with temp_db._connection() as conn:
            first = conn.execute(
                "SELECT preview_started_at FROM users WHERE id=?",
                (uid,)).fetchone()[0]
        temp_db.set_preview_mode(uid, '2026-10-01')
        with temp_db._connection() as conn:
            second = conn.execute(
                "SELECT preview_started_at FROM users WHERE id=?",
                (uid,)).fetchone()[0]
        assert first == second

    def test_missing_user_is_live_not_previewing(self, temp_db):
        # Fail-CLOSED direction: unknown id must never read as "withhold".
        assert temp_db.is_previewing('no-such-user') is False
        assert temp_db.is_previewing(None) is False

    def test_list_previewing(self, temp_db):
        u1 = temp_db.create_user('one@example.com', 'g-1', 'One')
        temp_db.create_user('two@example.com', 'g-2', 'Two')
        temp_db.set_preview_mode(u1)
        rows = temp_db.list_previewing_users()
        assert [r['email'] for r in rows] == ['one@example.com']


class TestAdminEndpoint:
    def test_auth_fail_closed(self, client, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'right')
        assert client.get('/admin/preview-mode?key=wrong').status_code == 404

    def test_list_empty(self, client, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
        d = client.get('/admin/preview-mode?key=test-admin-key-only').get_json()
        assert d['previewing_count'] == 0

    def test_dry_run_changes_nothing(self, client, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
        uid = temp_db.create_user('dry@example.com', 'g-dry', 'Dry')
        d = client.get('/admin/preview-mode?key=test-admin-key-only'
                       '&user=dry@example.com&on=1').get_json()
        assert d['dry_run'] is True
        assert temp_db.is_previewing(uid) is False

    def test_execute_on_then_go_live(self, client, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
        uid = temp_db.create_user('ex@example.com', 'g-ex', 'Ex')
        client.get('/admin/preview-mode?key=test-admin-key-only'
                   '&user=ex@example.com&on=1&execute=1')
        assert temp_db.is_previewing(uid) is True
        client.get('/admin/preview-mode?key=test-admin-key-only'
                   '&user=ex@example.com&on=0&execute=1')
        assert temp_db.is_previewing(uid) is False

    def test_bad_date_rejected(self, client, temp_db, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
        temp_db.create_user('bd@example.com', 'g-bd', 'BD')
        r = client.get('/admin/preview-mode?key=test-admin-key-only'
                       '&user=bd@example.com&on=1&until=Sept8&execute=1')
        assert r.status_code == 400


class TestRedirectContract:
    """The redirect lives in main.run_digest_for_household. Contract pinned by
    source inspection (the full household run needs Gmail + Anthropic)."""

    def _src(self):
        return open(os.path.join(os.path.dirname(__file__), '..',
                                 'main.py')).read()

    def test_redirect_only_on_scheduled_path(self):
        src = self._src()
        assert '_scheduled_recipients = not recipient_emails' in src
        assert 'if _scheduled_recipients and db.is_previewing(' in src

    def test_review_address_is_configurable(self):
        src = self._src()
        assert 'PREVIEW_REVIEW_EMAIL' in src
        assert 'NOTIFY_EMAIL' in src

    def test_redirect_logs_that_customer_gets_nothing(self):
        src = self._src()
        assert 'customer receives nothing' in src
