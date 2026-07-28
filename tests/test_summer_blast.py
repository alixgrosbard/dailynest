"""Summer camp blast: audience query + one-time sent-guard.

Audience = active (paying or trial), onboarding complete, not unsubscribed,
not already sent. Local-time gating (11am) is the processor's job, tested
separately — this layer just returns the not-yet-sent eligible pool.
"""

import datetime as _dt
import pytz


class TestSummerBlastAudience:
    def _onboarded(self, temp_db, email, gid, **extra):
        uid = temp_db.create_user(email, gid, "U")
        temp_db.update_user(uid, onboarding_complete=1, **extra)
        return uid

    def test_includes_active_onboarded_unsent(self, temp_db):
        uid = self._onboarded(temp_db, "a@x.com", "g-a")
        ids = [u["id"] for u in temp_db.get_summer_camp_blast_candidates()]
        assert uid in ids

    def test_excludes_unsubscribed(self, temp_db):
        uid = self._onboarded(temp_db, "b@x.com", "g-b")
        temp_db.mark_user_unsubscribed(uid)
        ids = [u["id"] for u in temp_db.get_summer_camp_blast_candidates()]
        assert uid not in ids

    def test_excludes_already_sent(self, temp_db):
        uid = self._onboarded(temp_db, "c@x.com", "g-c")
        temp_db.mark_summer_camp_email_sent(uid)
        ids = [u["id"] for u in temp_db.get_summer_camp_blast_candidates()]
        assert uid not in ids

    def test_excludes_inactive(self, temp_db):
        uid = self._onboarded(temp_db, "d@x.com", "g-d", is_active=0)
        ids = [u["id"] for u in temp_db.get_summer_camp_blast_candidates()]
        assert uid not in ids

    def test_excludes_not_onboarded(self, temp_db):
        uid = temp_db.create_user("e@x.com", "g-e", "E")  # onboarding_complete defaults 0
        ids = [u["id"] for u in temp_db.get_summer_camp_blast_candidates()]
        assert uid not in ids

    def test_candidate_carries_email_and_timezone(self, temp_db):
        uid = self._onboarded(temp_db, "f@x.com", "g-f", timezone="America/Los_Angeles")
        row = [u for u in temp_db.get_summer_camp_blast_candidates() if u["id"] == uid][0]
        assert row["email"] == "f@x.com"
        assert row["timezone"] == "America/Los_Angeles"

    def test_mark_sent_is_idempotent(self, temp_db):
        uid = self._onboarded(temp_db, "g@x.com", "g-g")
        temp_db.mark_summer_camp_email_sent(uid)
        first = temp_db.get_user(uid)["summer_camp_email_sent_at"]
        temp_db.mark_summer_camp_email_sent(uid)
        second = temp_db.get_user(uid)["summer_camp_email_sent_at"]
        assert first == second


class TestSummerCampEmail:
    def _user(self):
        return {"id": "u-1", "email": "mom@x.com",
                "display_name": "Sarah Lee", "timezone": "America/New_York"}

    def test_html_has_kids_profile_cta(self):
        from email_service import build_summer_camp_email
        html, _text = build_summer_camp_email(self._user())
        assert "https://dailynest.io/settings/children" in html

    def test_html_has_uploader_and_first_name_only(self):
        from email_service import build_summer_camp_email
        html, _text = build_summer_camp_email(self._user())
        assert "https://dailynest.io/upload" in html
        assert "Sarah" in html and "Sarah Lee" not in html  # first name only

    def test_html_footer_unsubscribe_is_tokenized_per_user(self):
        from email_service import build_summer_camp_email
        html, _text = build_summer_camp_email(self._user())
        assert "/unsubscribe?u=u-1&t=" in html

    def test_text_version_present_with_links(self):
        from email_service import build_summer_camp_email
        _html, text = build_summer_camp_email(self._user())
        assert text.strip()
        assert "dailynest.io/settings/children" in text

    def test_send_uses_tokenized_list_unsubscribe_header(self, monkeypatch):
        import email_service
        captured = {}
        monkeypatch.setattr(email_service, "send_email",
                            lambda **kw: captured.update(kw) or {"id": "m-1"})
        email_service.send_summer_camp_email(self._user())
        assert captured["to"] == "mom@x.com"
        assert "summer" in captured["subject"].lower()
        hdrs = captured["extra_headers"]
        assert "u-1" in hdrs["List-Unsubscribe"]
        assert hdrs["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"


class TestSummerBlastProcessor:
    # Send hour is 10am local. June 1 2026 14:00 UTC == 10:00 EDT (NY, UTC-4)
    # and 07:00 PDT (LA, UTC-7) — NY is at the send hour, LA is not.
    NY_SEND_UTC = _dt.datetime(2026, 6, 1, 14, 0, tzinfo=pytz.utc)

    def _onboarded(self, temp_db, email, gid, tz):
        uid = temp_db.create_user(email, gid, "U")
        temp_db.update_user(uid, onboarding_complete=1, timezone=tz)
        return uid

    def test_disabled_by_default_sends_nothing(self, temp_db, monkeypatch):
        monkeypatch.delenv("SUMMER_CAMP_BLAST_ENABLED", raising=False)
        # Without this, the CRM pause (default ON) makes the assertion pass
        # vacuously and this stops testing the blast flag at all.
        monkeypatch.setenv("CRM_EMAILS_PAUSED", "0")
        self._onboarded(temp_db, "a@x.com", "g-a", "America/New_York")
        from drip_scheduler import process_summer_camp_blast
        sent = []
        res = process_summer_camp_blast(
            db=temp_db, now_utc=self.NY_SEND_UTC, sender=lambda u: sent.append(u["id"]))
        assert sent == []
        assert res["sent"] == 0

    def test_sends_only_to_users_at_local_10am(self, temp_db, monkeypatch):
        monkeypatch.setenv("SUMMER_CAMP_BLAST_ENABLED", "1")
        # These tests exercise blast MECHANICS, not the 2026-07-28 CRM
        # pause (which defaults ON and would short-circuit them). Opt out
        # explicitly; tests/test_crm_email_pause.py covers the paused path.
        monkeypatch.setenv("CRM_EMAILS_PAUSED", "0")
        ny = self._onboarded(temp_db, "ny@x.com", "g-ny", "America/New_York")
        la = self._onboarded(temp_db, "la@x.com", "g-la", "America/Los_Angeles")
        from drip_scheduler import process_summer_camp_blast
        sent = []
        process_summer_camp_blast(
            db=temp_db, now_utc=self.NY_SEND_UTC, sender=lambda u: sent.append(u["id"]))
        assert ny in sent
        assert la not in sent  # LA is only 7am at this instant

    def test_marks_sent_so_a_later_tick_skips(self, temp_db, monkeypatch):
        monkeypatch.setenv("SUMMER_CAMP_BLAST_ENABLED", "1")
        # These tests exercise blast MECHANICS, not the 2026-07-28 CRM
        # pause (which defaults ON and would short-circuit them). Opt out
        # explicitly; tests/test_crm_email_pause.py covers the paused path.
        monkeypatch.setenv("CRM_EMAILS_PAUSED", "0")
        ny = self._onboarded(temp_db, "ny2@x.com", "g-ny2", "America/New_York")
        from drip_scheduler import process_summer_camp_blast
        sent = []
        process_summer_camp_blast(
            db=temp_db, now_utc=self.NY_SEND_UTC, sender=lambda u: sent.append(u["id"]))
        process_summer_camp_blast(
            db=temp_db, now_utc=self.NY_SEND_UTC, sender=lambda u: sent.append(u["id"]))
        assert sent.count(ny) == 1

    def test_send_failure_does_not_mark_sent(self, temp_db, monkeypatch):
        monkeypatch.setenv("SUMMER_CAMP_BLAST_ENABLED", "1")
        # These tests exercise blast MECHANICS, not the 2026-07-28 CRM
        # pause (which defaults ON and would short-circuit them). Opt out
        # explicitly; tests/test_crm_email_pause.py covers the paused path.
        monkeypatch.setenv("CRM_EMAILS_PAUSED", "0")
        ny = self._onboarded(temp_db, "ny3@x.com", "g-ny3", "America/New_York")
        from drip_scheduler import process_summer_camp_blast

        def boom(u):
            raise RuntimeError("resend down")
        process_summer_camp_blast(db=temp_db, now_utc=self.NY_SEND_UTC, sender=boom)
        assert temp_db.get_user(ny)["summer_camp_email_sent_at"] is None


class TestSummerBlastAdmin:
    def test_wrong_key_is_404(self, app, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "k-test")
        from web_server import admin_summer_blast
        with app.test_request_context("/admin/summer-blast",
                                      query_string={"key": "WRONG"}):
            resp = admin_summer_blast()
        assert isinstance(resp, tuple) and resp[1] == 404

    def test_dry_run_counts_audience_and_sends_nothing(self, app, temp_db, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "k-test")
        import email_service
        sent = []
        monkeypatch.setattr(email_service, "send_summer_camp_email", lambda u: sent.append(u))
        for i in range(2):
            uid = temp_db.create_user(f"d{i}@x.com", f"g-d{i}", "D")
            temp_db.update_user(uid, onboarding_complete=1)
        from web_server import admin_summer_blast
        with app.test_request_context("/admin/summer-blast",
                                      query_string={"key": "k-test", "dry": "1"}):
            resp = admin_summer_blast()
        assert resp["audience_count"] == 2
        assert sent == []

    def test_test_send_goes_to_one_address_only(self, app, temp_db, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "k-test")
        import email_service
        captured = []
        monkeypatch.setattr(email_service, "send_email",
                            lambda **kw: captured.append(kw) or {"id": "x"})
        from web_server import admin_summer_blast
        with app.test_request_context("/admin/summer-blast",
                                      query_string={"key": "k-test", "test": "founder@x.com"}):
            admin_summer_blast()
        assert len(captured) == 1
        assert captured[0]["to"] == "founder@x.com"
