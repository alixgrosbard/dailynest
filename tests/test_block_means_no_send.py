"""BLOCK_MEANS_NO_SEND (2026-09-09) — blocking a family used to only pick
the ENGINE: a blocked account (users.oneshot_blocked_at) fell through to
the legacy 1.0 pipeline and still got a letter. Founder decision: blocking
should mean NO letter at all until someone unblocks them.

Named block/unblock, not park/unpark: "park" already means the pre-write-
and-hold-until-release-time mechanism elsewhere in this codebase
(first_letter_freeze.py / overnight_hold.py) — this is a different, older
admin switch (oneshot_cutover.py) that just happened to share the word.

THE FIX: run_digest_for_user (and run_digest_for_household, which
delegates into it) checks oneshot_cutover.block_means_no_send_enabled()
plus oneshot_cutover._row_blocked(user) before any Gmail scan or parser
call and, if both are true, skips the whole run — a digest_jobs row is
still written (status='paused'), mirroring the existing digests_stopped
guard (tests/test_digests_stopped.py) this file is modeled on.

These tests pin: OFF is byte-identical to today (a blocked family still
reaches the legacy pipeline), ON blocks a blocked family's send entirely
with no scan and no parser call, an unblocked family is unaffected either
way, and the household path (both the solo shortcut and a paired
household) inherits the same behavior.
"""

import pytest


def _capture_sends(monkeypatch):
    import email_service
    sent = []

    def _fake_send(to, subject, html_body, text_body=None, extra_headers=None,
                   from_email=None, from_name=None, idempotency_key=None):
        sent.append({'to': to, 'subject': subject})
        return {'id': f'msg-{len(sent)}'}

    monkeypatch.setattr(email_service, 'send_email', _fake_send)
    return sent


# --------------------------------------------------------------- flag ---

class TestFlag:

    def test_default_off(self, monkeypatch):
        monkeypatch.delenv('BLOCK_MEANS_NO_SEND', raising=False)
        import oneshot_cutover
        assert oneshot_cutover.block_means_no_send_enabled() is False

    def test_on_values(self, monkeypatch):
        import oneshot_cutover
        for v in ('1', 'true', 'True', 'yes', 'on'):
            monkeypatch.setenv('BLOCK_MEANS_NO_SEND', v)
            assert oneshot_cutover.block_means_no_send_enabled() is True

    def test_off_values(self, monkeypatch):
        import oneshot_cutover
        for v in ('0', 'false', 'no', 'off', ''):
            monkeypatch.setenv('BLOCK_MEANS_NO_SEND', v)
            assert oneshot_cutover.block_means_no_send_enabled() is False


# --------------------------------------------------- run_digest_for_user --

class TestRunDigestForUserGate:
    """The primary guard: no scan, no parser call, no send, a job row
    recording why."""

    def _make_blocked_user(self, temp_db, email='blocked@example.com'):
        uid = temp_db.create_user(email, 'g-' + email, 'Blocked')
        temp_db.upsert_user_tokens(uid, 'access-tok', 'refresh-tok')
        import oneshot_cutover
        oneshot_cutover.block_user(temp_db, temp_db.get_user(uid),
                                   reason='test block')
        return uid

    def test_off_falls_through_to_1_0_pipeline_byte_identical(
            self, temp_db, monkeypatch):
        """OFF = today's exact behavior: a blocked user still reaches the
        legacy pipeline (proven by reaching the Gmail-credentials call,
        which is unique to the fallthrough — the 2.0 live branch never
        gets there for a blocked row either way)."""
        monkeypatch.delenv('BLOCK_MEANS_NO_SEND', raising=False)
        uid = self._make_blocked_user(temp_db)

        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        reached = {}

        def _fake_creds(user_id):
            reached['creds_called'] = True
            return None   # missing creds -> reauth-pause, handled cleanly

        monkeypatch.setattr('auth.get_user_credentials', _fake_creds)
        main.run_digest_for_user(uid)
        assert reached.get('creds_called') is True

    def test_on_blocks_send_before_any_scan(self, temp_db, monkeypatch):
        monkeypatch.setenv('BLOCK_MEANS_NO_SEND', '1')
        uid = self._make_blocked_user(temp_db)

        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        sent = _capture_sends(monkeypatch)

        def _boom_creds(user_id):
            raise AssertionError(
                'Gmail credentials were fetched — the scan stage ran '
                'despite the family being blocked')

        monkeypatch.setattr('auth.get_user_credentials', _boom_creds)

        def _boom_scanner(*a, **k):
            raise AssertionError('SmartScanner was constructed')

        monkeypatch.setattr('smart_scanner.SmartScanner', _boom_scanner)

        result = main.run_digest_for_user(uid)
        assert result is None
        assert sent == []

    def test_on_writes_a_paused_job_row(self, temp_db, monkeypatch):
        monkeypatch.setenv('BLOCK_MEANS_NO_SEND', '1')
        uid = self._make_blocked_user(temp_db)

        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        main.run_digest_for_user(uid)

        job = temp_db.get_latest_digest_job(uid)
        assert job is not None
        assert job.get('status') == 'paused'
        assert 'blocked' in (job.get('error') or '').lower()

    def test_on_but_family_not_blocked_is_unaffected(self, temp_db,
                                                      monkeypatch):
        """The flag alone does nothing to a family that isn't blocked."""
        monkeypatch.setenv('BLOCK_MEANS_NO_SEND', '1')
        uid = temp_db.create_user('plain@example.com', 'g-plain', 'Plain')
        temp_db.upsert_user_tokens(uid, 'access-tok', 'refresh-tok')

        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        reached = {}

        def _fake_creds(user_id):
            reached['creds_called'] = True
            return None

        monkeypatch.setattr('auth.get_user_credentials', _fake_creds)
        main.run_digest_for_user(uid)
        assert reached.get('creds_called') is True

    def test_off_but_family_blocked_still_reaches_pipeline_with_flag_flip(
            self, temp_db, monkeypatch):
        """A blocked family with the flag OFF is exactly like an
        unblocked family from run_digest_for_user's point of view — both
        reach the Gmail-credentials call."""
        monkeypatch.delenv('BLOCK_MEANS_NO_SEND', raising=False)
        uid = self._make_blocked_user(temp_db, 'off2@example.com')

        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        reached = {}

        def _fake_creds(user_id):
            reached['creds_called'] = True
            return None

        monkeypatch.setattr('auth.get_user_credentials', _fake_creds)
        main.run_digest_for_user(uid)
        assert reached.get('creds_called') is True

    def test_unblocking_restores_sends(self, temp_db, monkeypatch):
        monkeypatch.setenv('BLOCK_MEANS_NO_SEND', '1')
        uid = self._make_blocked_user(temp_db, 'unblock@example.com')

        import oneshot_cutover
        oneshot_cutover.unblock_user(temp_db, temp_db.get_user(uid))

        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        reached = {}

        def _fake_creds(user_id):
            reached['creds_called'] = True
            return None

        monkeypatch.setattr('auth.get_user_credentials', _fake_creds)
        main.run_digest_for_user(uid)
        assert reached.get('creds_called') is True


# --------------------------------------------------- run_digest_for_household

class TestRunDigestForHouseholdGate:
    """Solo households inherit the guard purely by delegation (no
    duplicate check needed); a paired household gets its own early check
    so the guard fires before the multi-member Gmail merge scan."""

    def test_solo_household_off_reaches_pipeline(self, temp_db, monkeypatch):
        monkeypatch.delenv('BLOCK_MEANS_NO_SEND', raising=False)
        uid = temp_db.create_user('solo1@example.com', 'g-solo1', 'Solo')
        import oneshot_cutover
        oneshot_cutover.block_user(temp_db, temp_db.get_user(uid))
        hh_id = temp_db.get_user(uid)['household_id']

        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        called = {}
        monkeypatch.setattr(
            main, 'run_digest_for_user',
            lambda user_id, **k: called.setdefault('uid', user_id))
        main.run_digest_for_household(hh_id)
        assert called.get('uid') == uid

    def test_solo_household_on_skips_and_records_why(self, temp_db,
                                                      monkeypatch):
        monkeypatch.setenv('BLOCK_MEANS_NO_SEND', '1')
        uid = temp_db.create_user('solo2@example.com', 'g-solo2', 'Solo2')
        import oneshot_cutover
        oneshot_cutover.block_user(temp_db, temp_db.get_user(uid))
        hh_id = temp_db.get_user(uid)['household_id']

        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        sent = _capture_sends(monkeypatch)
        assert main.run_digest_for_household(hh_id) is None
        assert sent == []
        job = temp_db.get_latest_digest_job(uid)
        assert job is not None
        assert job.get('status') == 'paused'
        assert 'blocked' in (job.get('error') or '').lower()

    def test_unblocked_household_unaffected_by_flag(self, temp_db,
                                                     monkeypatch):
        monkeypatch.setenv('BLOCK_MEANS_NO_SEND', '1')
        uid = temp_db.create_user('go2@example.com', 'g-go2', 'Go2')
        hh_id = temp_db.get_user(uid)['household_id']

        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        called = {}
        monkeypatch.setattr(
            main, 'run_digest_for_user',
            lambda user_id, **k: called.setdefault('uid', user_id))
        main.run_digest_for_household(hh_id)
        assert called.get('uid') == uid

    def test_paired_household_on_skips_before_the_member_scan(
            self, temp_db, monkeypatch):
        """A paired (2+ member) household scans every member's inbox
        before delegating to run_digest_for_user — so the household-level
        guard must fire BEFORE that scan, not rely on the per-user guard
        alone."""
        monkeypatch.setenv('BLOCK_MEANS_NO_SEND', '1')
        import oneshot_cutover

        primary_uid = temp_db.create_user(
            'primary@example.com', 'g-primary', 'Primary')
        hh_id = temp_db.get_user(primary_uid)['household_id']
        partner_uid = temp_db.create_user(
            'partner@example.com', 'g-partner', 'Partner')
        temp_db.update_user(partner_uid, household_id=hh_id, role='partner')
        oneshot_cutover.block_user(temp_db, temp_db.get_user(primary_uid))

        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        sent = _capture_sends(monkeypatch)

        def _boom_collect(*a, **k):
            raise AssertionError(
                '_collect_household_raw_emails ran — the paired-household '
                'inbox merge scan happened despite the primary being '
                'blocked')

        monkeypatch.setattr(main, '_collect_household_raw_emails',
                            _boom_collect)

        result = main.run_digest_for_household(hh_id)
        assert result is None
        assert sent == []
        job = temp_db.get_latest_digest_job(primary_uid)
        assert job is not None
        assert job.get('status') == 'paused'
        assert 'blocked' in (job.get('error') or '').lower()

    def test_paired_household_off_reaches_the_member_scan(
            self, temp_db, monkeypatch):
        """OFF = byte-identical: a paired household with a blocked
        primary still reaches the merge-scan stage exactly as it does
        today."""
        monkeypatch.delenv('BLOCK_MEANS_NO_SEND', raising=False)
        import oneshot_cutover

        primary_uid = temp_db.create_user(
            'primaryB@example.com', 'g-primaryB', 'PrimaryB')
        hh_id = temp_db.get_user(primary_uid)['household_id']
        partner_uid = temp_db.create_user(
            'partnerB@example.com', 'g-partnerB', 'PartnerB')
        temp_db.update_user(partner_uid, household_id=hh_id, role='partner')
        oneshot_cutover.block_user(temp_db, temp_db.get_user(primary_uid))

        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        reached = {}

        def _fake_collect(*a, **k):
            reached['collect_called'] = True
            raise RuntimeError('stop here — proof the scan was reached')

        monkeypatch.setattr(main, '_collect_household_raw_emails',
                            _fake_collect)

        with pytest.raises(RuntimeError):
            main.run_digest_for_household(hh_id)
        assert reached.get('collect_called') is True
