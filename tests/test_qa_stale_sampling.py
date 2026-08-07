"""
Fix A (2026-06-11): the daily Spot-Check sampled each user's LATEST
digest_history row with no recency check, so paused/failing accounts fed
13-day-old digests into the founder report — defects that were already fixed
got re-flagged as today's "Most important" finding.

Under test:
- Only digests sent within the last 36 hours (digest_history.sent_at) are
  content-reviewed.
- Users with no recent digest are EXCLUDED from review and listed in a
  dedicated "No digest sent recently (worth checking why)" section with their
  last sent date — that staleness is itself the signal.
- Every per-user finding line carries the sampled digest's sent date.
- The report header says how many were sampled vs skipped as stale.
"""

from datetime import datetime, timedelta

from digest_qa_checks import Finding
from digest_qa import (
    MAX_DIGEST_AGE_HOURS,
    _known_silence_reason,
    build_qa_report,
    digest_date_label,
    is_recent_digest,
    run_digest_qa,
)

NOW = datetime(2026, 6, 11, 12, 0, 0)
RECENT = (NOW - timedelta(hours=6)).strftime("%Y-%m-%d %H:%M:%S")     # Jun 11
YESTERDAY = (NOW - timedelta(hours=30)).strftime("%Y-%m-%d %H:%M:%S")  # Jun 10
STALE = "2026-05-29 11:00:00"                                          # 13 days old

# Big enough to trip the deterministic clip check, so a finding (and thus a
# founder email) exists without any AI client.
OVERSIZED_HTML = "<html>" + ("x" * 90_000) + "</html>"


class _FakeDB:
    def __init__(self, users, digests, children=None, events=None, actions=None):
        self._users = users
        self._digests = digests
        self._children = children or {}
        self._events = events or {}
        self._actions = actions or {}

    def get_active_users(self):
        return self._users

    def get_user_digest_history(self, uid, limit=10):
        return self._digests.get(uid, [])[:limit]

    def get_user_children(self, uid):
        return self._children.get(uid, [])

    def get_week_ahead_events(self, uid):
        return self._events.get(uid, [])

    def get_open_action_items(self, uid, horizon_days=61):
        return self._actions.get(uid, [])

    def household_is_onboarded(self, household_id):
        """Minimal stand-in for the real scheduler-readiness gate
        (database.py:household_is_onboarded): onboarded if any member of
        the household has BOTH onboarding_complete and a connected inbox
        (fixtures mark this with '_has_tokens'), or if any member has any
        prior digest_history row at all."""
        members = [u for u in self._users if u.get('household_id') == household_id]
        if any(u.get('onboarding_complete') and u.get('_has_tokens')
               for u in members):
            return True
        return any(self._digests.get(u.get('id')) for u in members)


def _users(*emails):
    # onboarding_complete=1: these fixtures represent established test
    # accounts (the pre-existing behavior these tests pin), not new/stalled
    # signups -- see TestKnownSilenceReasons below for that case explicitly.
    return [{"id": f"u{i}", "email": e, "created_at": "2025-01-01 00:00:00",
             "onboarding_complete": 1}
            for i, e in enumerate(emails, start=1)]


class TestIsRecentDigest:
    def test_within_window_is_recent(self):
        assert is_recent_digest(RECENT, NOW) is True

    def test_just_inside_36_hours(self):
        sent = (NOW - timedelta(hours=35)).strftime("%Y-%m-%d %H:%M:%S")
        assert is_recent_digest(sent, NOW) is True

    def test_just_past_36_hours_is_stale(self):
        sent = (NOW - timedelta(hours=37)).strftime("%Y-%m-%d %H:%M:%S")
        assert is_recent_digest(sent, NOW) is False

    def test_thirteen_days_old_is_stale(self):
        assert is_recent_digest(STALE, NOW) is False

    def test_missing_or_garbage_sent_at_is_stale(self):
        assert is_recent_digest(None, NOW) is False
        assert is_recent_digest("", NOW) is False
        assert is_recent_digest("not-a-date", NOW) is False

    def test_iso_t_separator_parses(self):
        assert is_recent_digest(RECENT.replace(" ", "T"), NOW) is True

    def test_window_constant_is_36_hours(self):
        assert MAX_DIGEST_AGE_HOURS == 36


class TestDigestDateLabel:
    def test_human_label(self):
        assert digest_date_label("2026-05-29 11:00:00") == "May 29"

    def test_unparseable_falls_back(self):
        assert digest_date_label("garbage") == "unknown date"


class TestStaleSampling:
    def test_stale_latest_digest_is_not_reviewed(self):
        # heather's latest digest is 13 days old — its (already-fixed) defects
        # must not contaminate today's report.
        db = _FakeDB(
            users=_users("alix@e.com", "heather.carraway@e.com"),
            digests={
                "u1": [{"digest_content": OVERSIZED_HTML, "sent_at": RECENT}],
                "u2": [{"digest_content": OVERSIZED_HTML, "sent_at": STALE}],
            })
        sent = {}
        summary = run_digest_qa(
            db, None, lambda s, b: sent.update(subject=s, body=b),
            today_iso="2026-06-11", now_utc=NOW)
        assert summary["reviewed"] == 1
        assert summary["skipped_stale"] == 1
        # heather appears ONLY in the stale section, never as a finding.
        assert "No digest sent recently" in sent["body"]
        assert "heather.carraway" in sent["body"]
        assert "May 29" in sent["body"]

    def test_user_with_no_digest_ever_listed_as_never(self):
        db = _FakeDB(
            users=_users("alix@e.com", "newbie@e.com"),
            digests={"u1": [{"digest_content": OVERSIZED_HTML,
                             "sent_at": RECENT}]})
        sent = {}
        run_digest_qa(db, None, lambda s, b: sent.update(subject=s, body=b),
                      today_iso="2026-06-11", now_utc=NOW)
        assert "newbie" in sent["body"]
        assert "never" in sent["body"].lower()

    def test_finding_lines_carry_the_digest_sent_date(self):
        db = _FakeDB(
            users=_users("becky@e.com"),
            digests={"u1": [{"digest_content": OVERSIZED_HTML,
                             "sent_at": YESTERDAY}]})
        sent = {}
        run_digest_qa(db, None, lambda s, b: sent.update(subject=s, body=b),
                      today_iso="2026-06-11", now_utc=NOW)
        assert "(digest of Jun 10)" in sent["body"]

    def test_header_counts_sampled_vs_skipped_stale(self):
        db = _FakeDB(
            users=_users("a@e.com", "b@e.com", "c@e.com"),
            digests={
                "u1": [{"digest_content": OVERSIZED_HTML, "sent_at": RECENT}],
                "u2": [{"digest_content": "<html>old</html>", "sent_at": STALE}],
                # u3: never sent
            })
        sent = {}
        run_digest_qa(db, None, lambda s, b: sent.update(subject=s, body=b),
                      today_iso="2026-06-11", now_utc=NOW)
        body = sent["body"]
        assert "Read 1 digest" in body
        assert "Skipped 2" in body

    def test_stale_accounts_alone_trigger_a_send(self):
        # "heather hasn't gotten a digest since May 29?!" is itself the
        # signal — it must reach the founder even with zero content findings.
        db = _FakeDB(
            users=_users("ok@e.com", "heather@e.com"),
            digests={
                "u1": [{"digest_content": "<html>small and clean</html>",
                        "sent_at": RECENT}],
                "u2": [{"digest_content": "<html>old</html>", "sent_at": STALE}],
            })
        sent = {}
        summary = run_digest_qa(
            db, None, lambda s, b: sent.update(subject=s, body=b),
            today_iso="2026-06-11", now_utc=NOW)
        assert summary["sent"] is True
        # 2026-07-31: subject wording changed from "N accounts with no recent
        # digest" to the needs-you split. heather has a real last_sent date
        # (STALE, not never-sent), so this stays routine - "nothing needs
        # you" - and heather still surfaces in the Details stale-accounts
        # list, which is what this test actually pins: the send still
        # happens on stale-alone with zero content findings.
        assert "nothing needs you" in sent["subject"].lower()
        assert "heather" in sent["body"]

    def test_no_stale_section_when_everyone_is_recent(self):
        db = _FakeDB(
            users=_users("a@e.com"),
            digests={"u1": [{"digest_content": OVERSIZED_HTML,
                             "sent_at": RECENT}]})
        sent = {}
        run_digest_qa(db, None, lambda s, b: sent.update(subject=s, body=b),
                      today_iso="2026-06-11", now_utc=NOW)
        assert "No digest sent recently" not in sent["body"]

    def test_all_recent_and_clean_stays_silent(self):
        db = _FakeDB(
            users=_users("a@e.com"),
            digests={"u1": [{"digest_content": "<html>clean</html>",
                             "sent_at": RECENT}]})
        calls = []
        summary = run_digest_qa(db, None, lambda s, b: calls.append(s),
                                today_iso="2026-06-11", now_utc=NOW)
        assert calls == []
        assert summary["sent"] is False


class TestBuildQaReportStale:
    def test_stale_list_is_volume_capped(self):
        stale = [{"user": f"user{i}@e.com", "last_sent": "May 29"}
                 for i in range(20)]
        _, body = build_qa_report(
            "2026-06-11", reviewed=[], coverage_findings=[],
            kids_without_camp_count=0,
            token_usage={"input_tokens": 0, "output_tokens": 0},
            stale_users=stale)
        assert "No digest sent recently" in body
        assert body.count("user1") < 20
        assert "more" in body.lower()

    def test_date_stamp_uses_reviewed_sent_label(self):
        f = Finding(check_id="x", layer="review", severity="high",
                    message="dupes in Coming up", user="becky@e.com",
                    bucket="known")
        reviewed = [{"user": "becky@e.com", "item_count": 3,
                     "findings": [f], "sent_label": "Jun 10"}]
        _, body = build_qa_report(
            "2026-06-11", reviewed, coverage_findings=[],
            kids_without_camp_count=0,
            token_usage={"input_tokens": 0, "output_tokens": 0})
        assert "becky: dupes in Coming up (digest of Jun 10)" in body


class TestKnownSilenceReasons:
    """Founder, 2026-08-06: 'Some of these people haven't received them for
    a reason.' A silent account isn't automatically an unexplained one --
    still onboarding, deliberately paused, or in founder-preview mode all
    explain a missing digest and must never reach the report, action-item
    or Details.

    The onboarding-readiness check deliberately reuses
    database.py:household_is_onboarded (the SAME gate the real scheduler
    uses) rather than a bare onboarding_complete flag -- that flag alone is
    documented as unreliable on its own, and a connected, fully-onboarded
    account with zero digests ever is exactly the class of bug this report
    exists to catch (the Morgan first-digest incident); it must never be
    silently exempted."""

    TODAY = "2026-06-11"

    def test_paused_user_is_exempt(self):
        u = {"pause_until": "2026-06-20"}
        assert _known_silence_reason(u, None, self.TODAY) == "paused"

    def test_pause_resuming_today_is_still_exempt(self):
        u = {"pause_until": "2026-06-11"}
        assert _known_silence_reason(u, None, self.TODAY) == "paused"

    def test_pause_that_already_lapsed_is_not_exempt(self):
        u = {"pause_until": "2026-06-01"}
        assert _known_silence_reason(u, None, self.TODAY) is None

    def test_previewing_always_is_exempt(self):
        u = {"preview_until": "always"}
        assert _known_silence_reason(u, None, self.TODAY) == "previewing"

    def test_previewing_future_date_is_exempt(self):
        u = {"preview_until": "2026-07-01"}
        assert _known_silence_reason(u, None, self.TODAY) == "previewing"

    def test_no_db_never_exempts_on_onboarding(self):
        """Without a db handle there's no way to check real readiness --
        fail open to 'not exempt' rather than guess."""
        u = {"household_id": "h1"}
        assert _known_silence_reason(u, None, self.TODAY) is None

    def test_not_onboarded_household_is_exempt(self):
        db = _FakeDB(
            users=[{"id": "u1", "household_id": "h1",
                    "onboarding_complete": 0}],
            digests={})
        u = {"household_id": "h1"}
        assert (_known_silence_reason(u, None, self.TODAY, db=db)
                == "not_yet_onboarded")

    def test_onboarded_household_is_not_exempt(self):
        db = _FakeDB(
            users=[{"id": "u1", "household_id": "h1",
                    "onboarding_complete": 1, "_has_tokens": True}],
            digests={})
        u = {"household_id": "h1"}
        assert _known_silence_reason(u, None, self.TODAY, db=db) is None

    def test_onboarding_complete_without_tokens_is_still_exempt(self):
        """onboarding_complete=1 alone isn't proof of readiness -- a
        connected Gmail is also required, matching the real scheduler gate."""
        db = _FakeDB(
            users=[{"id": "u1", "household_id": "h1",
                    "onboarding_complete": 1}],  # no _has_tokens
            digests={})
        u = {"household_id": "h1"}
        assert (_known_silence_reason(u, None, self.TODAY, db=db)
                == "not_yet_onboarded")

    def test_no_household_id_never_exempts(self):
        """Can't verify readiness without a household -- fail open."""
        db = _FakeDB(users=[], digests={})
        u = {}
        assert _known_silence_reason(u, None, self.TODAY, db=db) is None

    def test_readiness_check_does_not_exempt_a_stale_history(self):
        """A user who finished onboarding, got digests before, then stalled
        must still be flagged -- the exemption only covers the never-sent
        case (row is None), not a real regression."""
        db = _FakeDB(
            users=[{"id": "u1", "household_id": "h1",
                    "onboarding_complete": 0}],
            digests={})
        u = {"household_id": "h1"}
        row = {"sent_at": "2026-05-01 00:00:00"}
        assert _known_silence_reason(u, row, self.TODAY, db=db) is None

    def test_household_is_onboarded_error_fails_open(self):
        class _BrokenDB(_FakeDB):
            def household_is_onboarded(self, household_id):
                raise RuntimeError("db down")

        db = _BrokenDB(users=[], digests={})
        u = {"household_id": "h1"}
        assert _known_silence_reason(u, None, self.TODAY, db=db) is None

    def test_paused_user_omitted_from_report_entirely(self):
        db = _FakeDB(
            users=[{"id": "u1", "email": "vacation@e.com",
                    "created_at": "2025-01-01", "onboarding_complete": 1,
                    "_has_tokens": True, "household_id": "h1",
                    "pause_until": "2026-06-20"}],
            digests={})
        sent = {}
        summary = run_digest_qa(
            db, None, lambda s, b: sent.update(subject=s, body=b),
            today_iso="2026-06-11", now_utc=NOW)
        assert summary["skipped_stale"] == 0
        assert summary["sent"] is False
        assert sent == {}

    def test_incomplete_onboarding_user_omitted_from_report_entirely(self):
        db = _FakeDB(
            users=[{"id": "u1", "email": "midsignup@e.com",
                    "created_at": "2026-06-10", "onboarding_complete": 0,
                    "household_id": "h1"}],
            digests={})
        sent = {}
        summary = run_digest_qa(
            db, None, lambda s, b: sent.update(subject=s, body=b),
            today_iso="2026-06-11", now_utc=NOW)
        assert summary["skipped_stale"] == 0
        assert summary["sent"] is False
        assert sent == {}

    def test_completed_onboarding_never_sent_still_flagged(self):
        """The exemption is scoped -- a genuinely broken account (finished
        onboarding, connected Gmail, still never got a digest) must still
        surface. This is the Morgan-class incident the report must catch."""
        db = _FakeDB(
            users=[{"id": "u1", "email": "broken@e.com",
                    "created_at": "2025-01-01", "onboarding_complete": 1,
                    "_has_tokens": True, "household_id": "h1"}],
            digests={})
        sent = {}
        summary = run_digest_qa(
            db, None, lambda s, b: sent.update(subject=s, body=b),
            today_iso="2026-06-11", now_utc=NOW)
        assert summary["skipped_stale"] == 1
        assert "broken" in sent["body"]
        assert "never" in sent["body"].lower()
