"""Tests for the household merge-then-extract digest pipeline (Fix A).

The merge path scans every active household member's inbox via
_collect_household_raw_emails, collapses cross-inbox duplicates with
dedup_raw_emails (claude_parser), and feeds the merged corpus into the
existing per-user pipeline by way of the internal _preloaded_emails
hatch on run_digest_for_user.

Solo households (1 active member) shortcut to the legacy per-user path,
so the merge code is exercised only when a household actually has 2+
members. These tests cover both halves: the helper that builds the
merged corpus, and the orchestration that wires it through to send.
"""

import pytest


class TestCollectHouseholdRawEmails:
    """The per-member scan + merge + dedup helper."""

    def test_solo_household_returns_single_member_emails(self, temp_db, monkeypatch):
        """1-person household: one scan call, no dedup needed."""
        uid = temp_db.create_user("solo@example.com", "g-s", "Solo")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']

        scans_called = []
        import main
        monkeypatch.setattr(main, "Database", lambda: temp_db)
        # auth.get_user_credentials is imported inside the helper; patch
        # the attribute on the auth module so the import sees our fake.
        import auth
        monkeypatch.setattr(auth, "get_user_credentials", lambda uid: object())
        # Replace SmartScanner with a fake that records the user_id it
        # was constructed against and returns one synthetic email per
        # member. Tagging the message_id with the user_id makes uniqueness
        # easy to assert.

        class _FakeScanner:
            def __init__(self, *a, **kw):
                self.user_id = kw.get('user_id')

            def scan(self, hours_back=24):
                scans_called.append(self.user_id)
                return [{
                    'subject': 'Picture Day',
                    'sender': 's@x',
                    'sent_date': '2026-05-24',
                    'message_id': f'm-{self.user_id}',
                    'body': 'b',
                }]
        monkeypatch.setattr(main, "SmartScanner", _FakeScanner)
        # _build_gmail_client_from_creds touches googleapi internals; the
        # easiest path is to stub it out entirely so the helper proceeds
        # straight to scanner.scan.
        monkeypatch.setattr(main, "_build_gmail_client_from_creds",
                            lambda creds: object())

        merged, members, primary_uid, _health = main._collect_household_raw_emails(hh_id, temp_db)
        assert len(merged) == 1
        assert len(members) == 1
        assert primary_uid == uid
        assert scans_called == [uid]

    def test_paired_household_merges_and_dedups(self, temp_db, monkeypatch):
        """2-person household: both inboxes scanned, identical emails collapsed."""
        u1 = temp_db.create_user("primary@example.com", "g-p", "Primary")
        u2 = temp_db.create_user("partner@example.com", "g-pp", "Partner")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(u1)['household_id']
        temp_db.update_user(u2, household_id=hh_id, role='partner', is_active=1)

        import main
        monkeypatch.setattr(main, "Database", lambda: temp_db)
        import auth
        monkeypatch.setattr(auth, "get_user_credentials", lambda uid: object())

        # Both inboxes received the SAME school email (cc'd to both parents).
        # We return the same (subject, sender, sent_date) tuple, with only
        # message_id differing — that's what cross-inbox duplicates look
        # like in real life, and dedup_raw_emails should collapse them.

        class _FakeScanner:
            def __init__(self, *a, **kw):
                self.user_id = kw.get('user_id')

            def scan(self, hours_back=24):
                return [{
                    'subject': 'Picture Day',
                    'sender': 'school@abc.edu',
                    'sent_date': '2026-05-24',
                    'message_id': f'm-{self.user_id}',
                    'body': 'b',
                }]
        monkeypatch.setattr(main, "SmartScanner", _FakeScanner)
        monkeypatch.setattr(main, "_build_gmail_client_from_creds",
                            lambda creds: object())

        merged, members, primary_uid, _health = main._collect_household_raw_emails(hh_id, temp_db)
        assert len(merged) == 1, (
            "Both inboxes had the same email; dedup_raw_emails should collapse to 1"
        )
        assert len(members) == 2
        # fetch_active_users_for_household orders primary first.
        assert primary_uid == u1

    def test_paired_household_keeps_unique_emails(self, temp_db, monkeypatch):
        """2-person household: emails unique to one inbox are NOT lost."""
        u1 = temp_db.create_user("primary@example.com", "g-p", "Primary")
        u2 = temp_db.create_user("partner@example.com", "g-pp", "Partner")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(u1)['household_id']
        temp_db.update_user(u2, household_id=hh_id, role='partner', is_active=1)

        import main
        monkeypatch.setattr(main, "Database", lambda: temp_db)
        import auth
        monkeypatch.setattr(auth, "get_user_credentials", lambda uid: object())

        # Mom gets a PTA email. Dad gets a soccer email. Different senders
        # + subjects → dedup_raw_emails must keep both.

        class _FakeScanner:
            def __init__(self, *a, **kw):
                self.user_id = kw.get('user_id')

            def scan(self, hours_back=24):
                if self.user_id == u1:
                    return [{
                        'subject': 'PTA meeting',
                        'sender': 'pta@school.edu',
                        'sent_date': '2026-05-24',
                        'message_id': 'm1',
                        'body': 'b',
                    }]
                else:
                    return [{
                        'subject': 'Soccer practice',
                        'sender': 'coach@league.org',
                        'sent_date': '2026-05-24',
                        'message_id': 'm2',
                        'body': 'b',
                    }]
        monkeypatch.setattr(main, "SmartScanner", _FakeScanner)
        monkeypatch.setattr(main, "_build_gmail_client_from_creds",
                            lambda creds: object())

        merged, _members, _primary, _health = main._collect_household_raw_emails(hh_id, temp_db)
        subjects = sorted([e['subject'] for e in merged])
        assert subjects == ['PTA meeting', 'Soccer practice'], (
            "Household should see the union of both inboxes, not the intersection"
        )

    def test_revoked_token_skips_that_member_but_continues(self, temp_db, monkeypatch):
        """If one member's OAuth is revoked, scan continues with the other inboxes."""
        u1 = temp_db.create_user("primary@example.com", "g-p", "Primary")
        u2 = temp_db.create_user("partner@example.com", "g-pp", "Partner")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(u1)['household_id']
        temp_db.update_user(u2, household_id=hh_id, role='partner', is_active=1)

        import main
        monkeypatch.setattr(main, "Database", lambda: temp_db)

        # Partner's creds return None (revoked). Primary's return something.
        def _fake_creds(uid):
            return None if uid == u2 else object()
        import auth
        monkeypatch.setattr(auth, "get_user_credentials", _fake_creds)

        class _FakeScanner:
            def __init__(self, *a, **kw):
                self.user_id = kw.get('user_id')

            def scan(self, hours_back=24):
                return [{
                    'subject': 'PTA',
                    'sender': 'pta@x',
                    'sent_date': '2026-05-24',
                    'message_id': f'm-{self.user_id}',
                    'body': 'b',
                }]
        monkeypatch.setattr(main, "SmartScanner", _FakeScanner)
        monkeypatch.setattr(main, "_build_gmail_client_from_creds",
                            lambda creds: object())

        merged, _members, _primary, _health = main._collect_household_raw_emails(hh_id, temp_db)
        # Only primary's email; partner skipped silently (revoked).
        assert len(merged) == 1
        assert merged[0]['message_id'].endswith(u1)

    def test_one_member_scan_failure_does_not_kill_others(self, temp_db, monkeypatch):
        """If one member's scan raises mid-flight, other inboxes still contribute."""
        u1 = temp_db.create_user("primary@example.com", "g-p", "Primary")
        u2 = temp_db.create_user("partner@example.com", "g-pp", "Partner")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(u1)['household_id']
        temp_db.update_user(u2, household_id=hh_id, role='partner', is_active=1)

        import main
        monkeypatch.setattr(main, "Database", lambda: temp_db)
        import auth
        monkeypatch.setattr(auth, "get_user_credentials", lambda uid: object())

        class _FakeScanner:
            def __init__(self, *a, **kw):
                self.user_id = kw.get('user_id')

            def scan(self, hours_back=24):
                if self.user_id == u2:
                    raise RuntimeError("partner inbox transient gmail error")
                return [{
                    'subject': 'PTA',
                    'sender': 'pta@x',
                    'sent_date': '2026-05-24',
                    'message_id': f'm-{self.user_id}',
                    'body': 'b',
                }]
        monkeypatch.setattr(main, "SmartScanner", _FakeScanner)
        monkeypatch.setattr(main, "_build_gmail_client_from_creds",
                            lambda creds: object())

        merged, _members, _primary, _health = main._collect_household_raw_emails(hh_id, temp_db)
        assert len(merged) == 1
        assert merged[0]['message_id'].endswith(u1)


class TestRunDigestForHouseholdMerged:
    """End-to-end orchestration: one digest, two inboxes, recipients =
    members + co-parents (deduped)."""

    def test_paired_household_runs_one_digest_with_full_recipient_list(self, temp_db, monkeypatch):
        """The recipient list passed to run_digest_for_user must include
        both household members plus any digest_recipients (e.g. caretakers).

        This is the core product requirement of Fix A. We mock the actual
        digest content rendering (tested elsewhere in test_digest.py) and
        focus this test on the orchestration: one per-user call on the
        primary, carrying the merged corpus + the full recipient list.
        """
        u1 = temp_db.create_user("primary@example.com", "g-p", "Primary")
        u2 = temp_db.create_user("partner@example.com", "g-pp", "Partner")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(u1)['household_id']
        temp_db.update_user(u2, household_id=hh_id, role='partner', is_active=1)
        # Add a caretaker as a regular recipient on the primary's account.
        # backfill_households populates household_id on the new recipient
        # row so fetch_household_recipients picks it up.
        temp_db.add_recipient(u1, "grandma@example.com", "Grandma")
        temp_db.backfill_households()

        import main
        monkeypatch.setattr(main, "Database", lambda: temp_db)

        # Stub the scan helper to return a known corpus + the real member
        # list + the real primary_user_id.
        monkeypatch.setattr(
            main, "_collect_household_raw_emails",
            lambda hh, db, force_saturday_recap=False: (
                [{
                    'subject': 'Picture Day',
                    'sender': 's@x',
                    'sent_date': '2026-05-24',
                    'message_id': 'm1',
                    'body': 'b',
                }],
                temp_db.fetch_active_users_for_household(hh),
                u1,
                [],
            ),
        )

        # Capture the per-user call so we can assert on the recipient list
        # that was passed in. We don't run the actual pipeline here — the
        # parse/persist/send stages have their own tests in test_digest.py.
        calls = []
        monkeypatch.setattr(
            main, "run_digest_for_user",
            lambda user_id, **kw: calls.append((user_id, kw)),
        )

        main.run_digest_for_household(hh_id)

        # Exactly ONE digest run — the merged path drives a single
        # extraction + send pass against the primary user.
        assert len(calls) == 1
        primary_uid, kw = calls[0]
        assert primary_uid == u1

        # The recipient list must cover all three: both household members
        # AND the caretaker. No duplicates.
        emails = sorted([e.lower() for e in kw.get('recipient_emails') or []])
        assert "primary@example.com" in emails
        assert "partner@example.com" in emails
        assert "grandma@example.com" in emails
        assert len(emails) == len(set(emails)), "recipient list must be deduped"

        # The merged corpus must reach the per-user call.
        assert kw.get('_preloaded_emails') is not None
        assert len(kw['_preloaded_emails']) == 1

    def test_solo_household_uses_legacy_per_user_path(self, temp_db, monkeypatch):
        """For solo households, the household entry point shortcuts to
        run_digest_for_user without going through the merge helper.
        Keeps the every-day production path byte-identical to today."""
        uid = temp_db.create_user("solo@example.com", "g-s", "Solo")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']

        import main
        monkeypatch.setattr(main, "Database", lambda: temp_db)

        # If the shortcut works, _collect_household_raw_emails should NEVER
        # be called for a solo household. Raise loudly if it is.
        def _explode(*a, **kw):
            raise AssertionError(
                "_collect_household_raw_emails should not be reached for solo household"
            )
        monkeypatch.setattr(main, "_collect_household_raw_emails", _explode)

        calls = []
        monkeypatch.setattr(
            main, "run_digest_for_user",
            lambda user_id, **kw: calls.append((user_id, kw)),
        )
        main.run_digest_for_household(hh_id)
        assert len(calls) == 1
        assert calls[0][0] == uid
        # Solo path does NOT pass _preloaded_emails — that's the signal
        # the per-user function uses to take the legacy scan path.
        assert '_preloaded_emails' not in calls[0][1]
