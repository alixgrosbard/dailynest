"""Tests for the per-inbox health disclosure (Amendment C2).

The disclosure tells a paired household when one member's Gmail inbox could not
be scanned, instead of shipping an all-clear digest over a coverage hole. It is
dark behind INBOX_HEALTH_DISCLOSURE_ENABLED (default OFF): flag OFF must be
byte-identical to the prior silent-skip behavior.

Network-free: the collection path is exercised by stubbing the scanner + creds,
and the render helper is called directly (that's the single call digest_sender
makes), so no Gmail/Anthropic/Resend calls happen.
"""

import pytest

import inbox_health


# ---------------------------------------------------------------------------
# The render helper (what digest_sender calls) — flag gating + copy shape.
# ---------------------------------------------------------------------------

class TestDisclosureRenderHelper:
    def test_flag_off_renders_nothing_even_with_failures(self, monkeypatch):
        monkeypatch.delenv('INBOX_HEALTH_DISCLOSURE_ENABLED', raising=False)
        failures = [{'first_name': 'Jordan', 'email': 'j@x',
                     'last_success_at': '2026-07-14 09:00:00'}]
        assert inbox_health.build_disclosure_html(failures) == ''

    def test_flag_on_no_failures_renders_nothing(self, monkeypatch):
        monkeypatch.setenv('INBOX_HEALTH_DISCLOSURE_ENABLED', '1')
        assert inbox_health.build_disclosure_html([]) == ''
        assert inbox_health.build_disclosure_html(None) == ''

    def test_flag_on_with_failure_renders_line(self, monkeypatch):
        monkeypatch.setenv('INBOX_HEALTH_DISCLOSURE_ENABLED', '1')
        failures = [{'first_name': 'Jordan', 'email': 'j@x',
                     'last_success_at': None}]
        html = inbox_health.build_disclosure_html(failures)
        assert "Jordan's inbox" in html
        assert 'Reconnect it from the dashboard.' in html
        # Brand voice: no em-dashes, no exclamation points.
        assert '—' not in html
        assert '!' not in html

    def test_dateless_variant_when_no_timestamp(self):
        line = inbox_health.build_disclosure_line(
            {'first_name': 'Sam', 'last_success_at': None})
        assert line == ("We couldn't check Sam's inbox this time. "
                        "Reconnect it from the dashboard.")

    def test_dated_variant_names_weekday(self):
        # A recent-past date inside the week window names the weekday.
        line = inbox_health.build_disclosure_line(
            {'first_name': 'Sam', 'last_success_at': '2020-01-01 08:00:00'})
        # Older than two weeks -> month/day phrasing, still no exclamation.
        assert "Sam's inbox" in line
        assert '(last checked' in line
        assert '!' not in line

    def test_generic_who_when_no_name(self, monkeypatch):
        monkeypatch.setenv('INBOX_HEALTH_DISCLOSURE_ENABLED', '1')
        html = inbox_health.build_disclosure_html(
            [{'first_name': '', 'last_success_at': None}])
        assert 'one of the inboxes' in html


class TestFirstNameFor:
    def test_uses_first_token_of_display_name(self):
        assert inbox_health.first_name_for('Jordan Kaufman', 'j@x.com') == 'Jordan'

    def test_falls_back_to_email_local_part(self):
        assert inbox_health.first_name_for('', 'sam@example.com') == 'sam'

    def test_empty_when_both_missing(self):
        assert inbox_health.first_name_for('', '') == ''


# ---------------------------------------------------------------------------
# The collection path — flag OFF unchanged; flag ON records the failure; solo
# household never records anything.
# ---------------------------------------------------------------------------

class TestCollectionRecordsFailures:
    def _paired_household(self, temp_db):
        u1 = temp_db.create_user('primary@example.com', 'g-p', 'Primary Parent')
        u2 = temp_db.create_user('partner@example.com', 'g-pp', 'Jordan Kaufman')
        temp_db.backfill_households()
        hh_id = temp_db.get_user(u1)['household_id']
        temp_db.update_user(u2, household_id=hh_id, role='partner', is_active=1)
        return hh_id, u1, u2

    def _stub_scans(self, monkeypatch, temp_db, dead_uids):
        """One member (in dead_uids) has no creds; the rest scan fine."""
        import main
        import auth
        monkeypatch.setattr(main, 'Database', lambda: temp_db)
        monkeypatch.setattr(
            auth, 'get_user_credentials',
            lambda uid: None if uid in dead_uids else object())
        monkeypatch.setattr(main, '_build_gmail_client_from_creds',
                            lambda creds: object())

        class _FakeScanner:
            def __init__(self, *a, **kw):
                self.user_id = kw.get('user_id')

            def scan(self, hours_back=24):
                # Distinct subject per member so dedup_raw_emails does NOT
                # collapse them — lets "all healthy" assert both were scanned.
                return [{
                    'subject': f'Picture Day {self.user_id}', 'sender': 's@x',
                    'sent_date': '2026-05-24',
                    'message_id': f'm-{self.user_id}', 'body': 'b',
                }]
        monkeypatch.setattr(main, 'SmartScanner', _FakeScanner)
        return main

    def test_flag_off_records_no_failures(self, temp_db, monkeypatch):
        monkeypatch.delenv('INBOX_HEALTH_DISCLOSURE_ENABLED', raising=False)
        hh_id, u1, u2 = self._paired_household(temp_db)
        main = self._stub_scans(monkeypatch, temp_db, dead_uids={u2})

        merged, members, primary_uid, health = \
            main._collect_household_raw_emails(hh_id, temp_db)

        # Only u1 scanned (u2 skipped for dead creds), but flag OFF means the
        # skip is undisclosed — byte-identical to prior behavior.
        assert len(merged) == 1
        assert health == []

    def test_flag_on_records_failed_member(self, temp_db, monkeypatch):
        monkeypatch.setenv('INBOX_HEALTH_DISCLOSURE_ENABLED', '1')
        hh_id, u1, u2 = self._paired_household(temp_db)
        main = self._stub_scans(monkeypatch, temp_db, dead_uids={u2})

        merged, members, primary_uid, health = \
            main._collect_household_raw_emails(hh_id, temp_db)

        assert len(merged) == 1  # u1 still scanned
        assert len(health) == 1
        assert health[0]['first_name'] == 'Jordan'
        assert health[0]['email'] == 'partner@example.com'

    def test_flag_on_all_healthy_records_nothing(self, temp_db, monkeypatch):
        monkeypatch.setenv('INBOX_HEALTH_DISCLOSURE_ENABLED', '1')
        hh_id, u1, u2 = self._paired_household(temp_db)
        main = self._stub_scans(monkeypatch, temp_db, dead_uids=set())

        merged, members, primary_uid, health = \
            main._collect_household_raw_emails(hh_id, temp_db)

        assert len(merged) == 2  # both scanned
        assert health == []

    def test_solo_household_records_nothing_even_flag_on(self, temp_db, monkeypatch):
        monkeypatch.setenv('INBOX_HEALTH_DISCLOSURE_ENABLED', '1')
        uid = temp_db.create_user('solo@example.com', 'g-s', 'Solo Parent')
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        main = self._stub_scans(monkeypatch, temp_db, dead_uids=set())

        merged, members, primary_uid, health = \
            main._collect_household_raw_emails(hh_id, temp_db)

        assert health == []
