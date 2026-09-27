"""
Tests for FIX 2 — household-aware staleness (2026-07-07).

The QA runner's 'no digest sent recently' check keyed digest_history by
user_id only, so a partner in a paired household (whose copy is recorded under
the PRIMARY's user_id, and who receives it as a digest_recipient) was falsely
flagged as silent — the karina.rousou false alarm. Now a stale-looking partner
is treated as covered when the household primary sent within the window; a
genuinely silent primary, and solo users, still flag.
"""

from datetime import datetime

from digest_qa import run_digest_qa

NOW = datetime(2026, 6, 6, 12, 0, 0)
RECENT = "2026-06-05 12:00:00"     # 24h before NOW -> within the 36h window


class _FakeDB:
    def __init__(self, users, digests):
        self._users = users
        self._digests = digests

    def get_active_users(self):
        return self._users

    def get_user_digest_history(self, uid, limit=10):
        return self._digests.get(uid, [])[:limit]

    def get_user_children(self, uid):
        return []

    def get_week_ahead_events(self, uid):
        return []

    def get_open_action_items(self, uid, horizon_days=61):
        return []


def _run(db):
    """Run and return (stale_count, sent_body)."""
    captured = {}

    def send_fn(subject, body):
        captured["body"] = body

    summary = run_digest_qa(db, None, send_fn,
                            today_iso="2026-06-06", now_utc=NOW)
    return summary, captured.get("body", "")


class TestKarinaShapeNotFlagged:
    def test_partner_covered_by_recent_primary_is_not_flagged(self):
        # zrousou (primary) sent within the window; karina (partner, same
        # household) has NO digest_history of her own. She must not appear as
        # a silence.
        db = _FakeDB(
            users=[
                {"id": "zr", "email": "zrousou@e.com", "household_id": "h1",
                 "role": "primary", "created_at": "2025-01-01"},
                {"id": "kr", "email": "karina.rousou@e.com", "household_id": "h1",
                 "role": "partner", "created_at": "2025-01-01"},
            ],
            digests={"zr": [{"digest_content": "<html>ok</html>",
                             "sent_at": RECENT}],
                     "kr": []})   # partner has no own history
        summary, body = _run(db)
        assert summary["skipped_stale"] == 0
        assert "karina" not in body.lower()

    def test_partner_covered_when_role_blank(self):
        # A partner whose role column is empty/NULL still counts as non-primary
        # and is covered by the recent primary.
        db = _FakeDB(
            users=[
                {"id": "zr", "email": "zrousou@e.com", "household_id": "h1",
                 "role": "primary", "created_at": "2025-01-01"},
                {"id": "kr", "email": "karina.rousou@e.com", "household_id": "h1",
                 "role": "", "created_at": "2025-01-01"},
            ],
            digests={"zr": [{"digest_content": "<html>ok</html>",
                             "sent_at": RECENT}],
                     "kr": []})
        summary, _ = _run(db)
        assert summary["skipped_stale"] == 0


class TestGenuineSilencesStillFlagged:
    def test_paired_household_with_silent_primary_still_flags(self):
        # Neither primary nor partner sent recently -> this is a real silence,
        # the primary (at least) must be flagged.
        db = _FakeDB(
            users=[
                {"id": "zr", "email": "zrousou@e.com", "household_id": "h1",
                 "role": "primary", "created_at": "2025-01-01"},
                {"id": "kr", "email": "karina.rousou@e.com", "household_id": "h1",
                 "role": "partner", "created_at": "2025-01-01"},
            ],
            digests={"zr": [{"digest_content": "<html>ok</html>",
                             "sent_at": "2026-05-20 12:00:00"}],   # 2+ wks old
                     "kr": []})
        summary, body = _run(db)
        # The silent primary is flagged; the partner is still covered-by nobody
        # recent, so at least the primary surfaces.
        assert summary["skipped_stale"] >= 1
        assert "zrousou" in body.lower()

    def test_solo_silent_user_still_flagged(self):
        db = _FakeDB(
            users=[{"id": "s1", "email": "solo@e.com", "household_id": "hs",
                    "role": "primary", "created_at": "2025-01-01"}],
            digests={"s1": [{"digest_content": "<html>ok</html>",
                             "sent_at": "2026-05-20 12:00:00"}]})
        summary, body = _run(db)
        assert summary["skipped_stale"] == 1
        assert summary["sent"] is False
        assert body == ""

    def test_solo_never_sent_still_flagged(self):
        db = _FakeDB(
            users=[{"id": "s1", "email": "solo@e.com", "household_id": "hs",
                    "role": "primary", "created_at": "2025-01-01"}],
            digests={"s1": []})
        summary, _ = _run(db)
        assert summary["skipped_stale"] == 1


class TestPrimaryNotCoveredBySibling:
    def test_silent_primary_not_masked_by_recent_partner(self):
        # A primary who is silent must NOT be considered covered just because
        # the PARTNER happens to have a recent row — the primary is the account
        # that owns the household send, so its silence is real.
        db = _FakeDB(
            users=[
                {"id": "pr", "email": "primary@e.com", "household_id": "h1",
                 "role": "primary", "created_at": "2025-01-01"},
                {"id": "pa", "email": "partner@e.com", "household_id": "h1",
                 "role": "partner", "created_at": "2025-01-01"},
            ],
            digests={"pr": [{"digest_content": "<html>ok</html>",
                             "sent_at": "2026-05-20 12:00:00"}],   # silent
                     "pa": [{"digest_content": "<html>ok</html>",
                             "sent_at": RECENT}]})                 # recent
        summary, body = _run(db)
        # partner is recent (not stale); the primary is silent and flags.
        assert summary["skipped_stale"] == 1
        assert summary["sent"] is False
        assert body == ""


class TestSoloUsersUnchanged:
    def test_recent_solo_user_not_flagged(self):
        db = _FakeDB(
            users=[{"id": "s1", "email": "solo@e.com", "household_id": "hs",
                    "role": "primary", "created_at": "2025-01-01"}],
            digests={"s1": [{"digest_content": "<html>ok</html>",
                             "sent_at": RECENT}]})
        summary, _ = _run(db)
        assert summary["skipped_stale"] == 0

    def test_partner_without_household_id_flags_when_silent(self):
        # Defensive: a non-primary user with NO household_id can't be covered
        # (no household to inherit a send from) and still flags.
        db = _FakeDB(
            users=[{"id": "x", "email": "loner@e.com", "household_id": None,
                    "role": "partner", "created_at": "2025-01-01"}],
            digests={"x": []})
        summary, _ = _run(db)
        assert summary["skipped_stale"] == 1


class TestCountHouseholdMembersAccessor:
    def test_uses_db_member_count_when_present(self):
        # When the DB exposes count_household_members, a 1-member count means a
        # non-primary can't be covered even if a 'primary' row exists — belt +
        # suspenders against a mis-tagged solo account.
        class _CountDB(_FakeDB):
            def count_household_members(self, hh):
                return 1   # claims solo despite two user rows

        db = _CountDB(
            users=[
                {"id": "zr", "email": "zrousou@e.com", "household_id": "h1",
                 "role": "primary", "created_at": "2025-01-01"},
                {"id": "kr", "email": "karina.rousou@e.com", "household_id": "h1",
                 "role": "partner", "created_at": "2025-01-01"},
            ],
            digests={"zr": [{"digest_content": "<html>ok</html>",
                             "sent_at": RECENT}],
                     "kr": []})
        summary, body = _run(db)
        # count says 1 -> partner not covered -> flagged.
        assert summary["skipped_stale"] == 1
        assert "karina" in body.lower()
