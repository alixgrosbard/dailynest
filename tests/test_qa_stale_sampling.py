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


def _users(*emails):
    return [{"id": f"u{i}", "email": e, "created_at": "2025-01-01 00:00:00"}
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
