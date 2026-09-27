"""
Tests for run_digest_qa — the glue that samples sent digests, runs the
deterministic checks + AI review + fleet-wide camp coverage, and sends ONE
plain-text founder email. Reporter only; dependency-injected so it runs with
a fake DB / fake client / captured sender (no network, no real DB).
"""

from datetime import datetime

from digest_qa import run_digest_qa

# Reference "now" for the 36-hour staleness window — fixtures below use
# sent_at 2026-06-05 12:00, which is 24h before this (recent).
NOW = datetime(2026, 6, 6, 12, 0, 0)


class _FakeMsg:
    def __init__(self, text):
        self.content = [type("B", (), {"text": text})()]
        self.usage = type("U", (), {"input_tokens": 500, "output_tokens": 80})()


class _FakeClient:
    def __init__(self, text='{"findings": []}'):
        self._text = text
        self.messages = self
        self.calls = 0

    def create(self, **kwargs):
        self.calls += 1
        return _FakeMsg(self._text)


class _FakeDB:
    def __init__(self, users, digests, children, events, actions):
        self._users = users          # list of user dicts
        self._digests = digests      # {uid: [rows]}
        self._children = children    # {uid: [child dicts]}
        self._events = events        # {uid: [event dicts]}
        self._actions = actions      # {uid: [action dicts]}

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


def _make_db(**overrides):
    users = [
        {"id": "u1", "email": "alix@e.com", "created_at": "2025-01-01 00:00:00"},
        {"id": "u2", "email": "becky@e.com", "created_at": "2025-02-01 00:00:00"},
    ]
    digests = {
        "u1": [{"digest_content": "<html>Small clean digest</html>",
                "sent_at": "2026-06-05 12:00:00", "items_extracted": 2}],
        "u2": [{"digest_content": "<html>Small clean digest</html>",
                "sent_at": "2026-06-05 12:00:00", "items_extracted": 2}],
    }
    children = {"u1": [{"name": "Jack", "camp": "Ramapo"}],
                "u2": [{"name": "Mae", "camp": ""}]}
    events = {"u1": [{"child": "Jack", "title": "Ramapo Camp starts",
                      "camp_label": "Ramapo Camp", "source_sender": "info@ramapo.com"}],
              "u2": []}
    actions = {"u1": [], "u2": []}
    return _FakeDB(users,
                   overrides.get("digests", digests),
                   overrides.get("children", children),
                   overrides.get("events", events),
                   overrides.get("actions", actions))


class TestRunDigestQA:
    def test_all_clean_does_not_send(self):
        # A daily "nothing wrong" email trains a busy person to ignore the
        # thread. Stay silent when there's nothing to report.
        calls = []
        def send_fn(subject, body):
            calls.append(subject)
        summary = run_digest_qa(_make_db(), _FakeClient(), send_fn,
                                today_iso="2026-06-06", now_utc=NOW)
        assert calls == []            # nothing sent
        assert summary["sent"] is False
        assert summary["reviewed"] == 2

    def test_regression_failure_is_recorded_without_emailing_the_founder(self):
        calls = []
        def send_fn(subject, body):
            calls.append((subject, body))
        summary = run_digest_qa(
            _make_db(), _FakeClient(), send_fn, today_iso="2026-06-06", now_utc=NOW,
            regression_summary={"total": 5, "failing": 1,
                                "failing_titles": ["dupe events check"]})
        assert summary["sent"] is False
        assert calls == []
        assert summary["subject"] == "Digest check: technical review needed"

    def test_confirmed_catastrophic_problem_still_emails_once(self):
        calls = []
        client = _FakeClient(
            '{"findings":[{"severity":"catastrophic",'
            '"message":"Digest sent to the wrong family entirely"}]}')

        summary = run_digest_qa(
            _make_db(), client, lambda s, b: calls.append((s, b)),
            today_iso="2026-06-06", now_utc=NOW)

        assert summary["sent"] is True
        assert len(calls) == 1
        assert calls[0][0] == "Digest check: priority review needed"
        assert "wrong family" in calls[0][1].lower()

    def test_paired_household_coverage_not_double_counted(self):
        # Two parents in one household share kids; coverage + no-camp count
        # must be reckoned once per household, not once per parent.
        db = _FakeDB(
            users=[{"id": "p1", "email": "mom@e.com", "created_at": "2025-01-01",
                    "household_id": "h1"},
                   {"id": "p2", "email": "dad@e.com", "created_at": "2025-01-01",
                    "household_id": "h1"}],
            digests={"p1": [], "p2": []},
            children={"p1": [{"name": "Jack", "camp": "Ramapo"}],
                      "p2": [{"name": "Jack", "camp": "Ramapo"}]},
            events={"p1": [], "p2": []}, actions={"p1": [], "p2": []})
        calls = []
        run_digest_qa(db, _FakeClient(), lambda s, b: calls.append(b),
                      today_iso="2026-06-06", now_utc=NOW)
        summary = run_digest_qa(db, _FakeClient(), lambda s, b: None,
                                today_iso="2026-06-06", now_utc=NOW)
        assert summary["coverage_gaps"] == 1   # Jack's Ramapo gap counted once

    def test_routine_clip_and_camp_gap_are_recorded_without_email(self):
        db = _make_db(
            digests={"u1": [{"digest_content": "x" * 90_000,  # clips
                             "sent_at": "2026-06-05", "items_extracted": 9}],
                     "u2": [{"digest_content": "<html>ok</html>",
                             "sent_at": "2026-06-05", "items_extracted": 1}]},
            events={"u1": [], "u2": []},   # Jack's Ramapo -> no camp events ingested
        )
        sent = []
        def send_fn(subject, body):
            sent.append((subject, body))
        summary = run_digest_qa(
            db, _FakeClient(), send_fn,
            today_iso="2026-06-06", now_utc=NOW)
        assert sent == []
        assert summary["sent"] is False
        assert summary["known"] >= 1
        assert summary["coverage_gaps"] >= 1

    def test_missing_digest_history_is_skipped_not_fatal(self):
        db = _make_db(digests={"u1": [], "u2": [
            {"digest_content": "<html>ok</html>", "sent_at": "2026-06-05",
             "items_extracted": 1}]})
        def send_fn(subject, body):
            pass
        # u1 had no sent digest to review; it's skipped, run still completes.
        summary = run_digest_qa(db, _FakeClient(), send_fn, today_iso="2026-06-06", now_utc=NOW)
        assert summary["reviewed"] <= 2

    def test_runs_without_a_client(self):
        # No API key -> client None -> deterministic checks still run, no crash.
        def send_fn(subject, body):
            pass
        summary = run_digest_qa(_make_db(), None, send_fn, today_iso="2026-06-06", now_utc=NOW)
        assert summary["reviewed"] == 2


class TestGateStatsWiring:
    """run_digest_qa pulls yesterday's gate stats (db.gate_day_stats) into
    the topline; fake DBs without the accessor skip it (fail-open)."""

    def test_topline_rides_in_qa_email(self):
        class _StatsDB(_FakeDB):
            def gate_day_stats(self, day_iso=None):
                self.asked_day = day_iso
                return {"sent": 4, "alerted": 1, "held": 2, "released": 1}

        db = _StatsDB(
            users=[{"id": "u1", "email": "alix@e.com",
                    "created_at": "2025-01-01 00:00:00"}],
            digests={"u1": []},   # stale -> forces a send
            children={}, events={}, actions={})
        sent = {}
        run_digest_qa(db, None, lambda s, b: sent.update(subject=s, body=b),
                      today_iso="2026-06-06", now_utc=NOW)
        assert ("Pre-send checks: 3 of 4 sent digests had no automated alert "
                "yesterday; 2 held, 1 released.") in sent["body"]
        assert db.asked_day == "2026-06-05"   # yesterday relative to NOW

    def test_db_without_stats_accessor_is_fine(self):
        # The plain _FakeDB has no gate_day_stats — run must not crash and
        # the topline simply doesn't appear.
        sent = {}
        db = _make_db(digests={"u1": [], "u2": []})  # stale -> forces a send
        run_digest_qa(db, None, lambda s, b: sent.update(subject=s, body=b),
                      today_iso="2026-06-06", now_utc=NOW)
        assert "Pre-send checks" not in sent.get("body", "")


class TestRecallWiring:
    """run_digest_qa folds a PROACTIVE RECALL one-liner (likely-missed emails +
    camps with no mail) into the founder QA email. Fail-open for fake DBs
    without a capture_log accessor."""

    def _db_with_drops(self, dropped_rows):
        class _RecallDB(_FakeDB):
            def get_capture_log_for_user(self, uid, verdict=None, limit=200):
                rows = dropped_rows.get(uid, [])
                if verdict is not None:
                    rows = [r for r in rows if r.get("verdict") == verdict]
                return rows
        # u1 has a clean digest; a dropped camp email should be flagged.
        return _RecallDB(
            users=[{"id": "u1", "email": "alix@e.com",
                    "created_at": "2025-01-01 00:00:00"}],
            digests={"u1": [{"digest_content": "<html>ok</html>",
                             "sent_at": "2026-06-05 12:00:00",
                             "items_extracted": 1}]},
            children={"u1": [{"name": "Jack", "camp": "Ramapo Country Day Camp"}]},
            events={"u1": []}, actions={"u1": []})

    def test_recall_gap_is_tracked_without_email(self):
        dropped = {"u1": [
            {"gmail_id": "g1", "sender": "office@ramapocamp.com",
             "subject": "Summer schedule", "verdict": "dropped",
             "tier": "marketing", "reason": "promo"},
            {"gmail_id": "g2", "sender": "deals@store.com",
             "subject": "50% off", "verdict": "dropped"},
        ]}
        db = self._db_with_drops(dropped)
        sent = {}
        summary = run_digest_qa(
            db, None, lambda s, b: sent.update(subject=s, body=b),
            today_iso="2026-06-06", now_utc=NOW)
        assert summary["recall"]["likely_missed"] == 1   # only the camp one
        assert summary["sent"] is False
        assert sent == {}

    def test_db_without_capture_log_is_fine(self):
        # Plain _FakeDB has no get_capture_log_for_user — no crash, no recall.
        summary = run_digest_qa(_make_db(), None, lambda s, b: None,
                                today_iso="2026-06-06", now_utc=NOW)
        assert summary["recall"] is None


class TestDetectedCampsWiring:
    """run_digest_qa folds an INBOX-DETECTED camp summary (so coverage is
    monitored on real detection, not the empty children.camp field) into the
    founder QA email. Fail-open for fake DBs without detection accessors."""

    def _db_with_detection(self):
        class _DetDB(_FakeDB):
            def get_detected_camps(self, uid, include_dismissed=False):
                if uid == "u1":
                    return [{"domain": "mail.campminder.com",
                             "camp_name": "Ramapo Country Day Camp",
                             "confidence": 0.9}]
                return []

            def get_capture_log_for_user(self, uid, verdict=None, limit=200):
                # The detected camp's mail is being DROPPED -> a gap.
                rows = [{"gmail_id": "g1", "sender": "office@mail.campminder.com",
                         "subject": "Camp update", "verdict": "dropped"}]
                if verdict is not None:
                    rows = [r for r in rows if r.get("verdict") == verdict]
                return rows

        return _DetDB(
            users=[{"id": "u1", "email": "alix@e.com",
                    "created_at": "2025-01-01 00:00:00"}],
            digests={"u1": [{"digest_content": "<html>ok</html>",
                             "sent_at": "2026-06-05 12:00:00",
                             "items_extracted": 1}]},
            children={"u1": []},  # NO camp on file — the 99% case
            events={"u1": []}, actions={"u1": []})

    def test_detected_camp_gap_is_tracked_without_email(self):
        db = self._db_with_detection()
        sent = {}
        summary = run_digest_qa(
            db, None, lambda s, b: sent.update(subject=s, body=b),
            today_iso="2026-06-06", now_utc=NOW)
        ds = summary.get("detected_camps")
        assert ds is not None
        assert ds["detected"] >= 1
        assert ds["gaps"] >= 1
        assert summary["sent"] is False
        assert sent == {}

    def test_db_without_detection_accessor_is_fine(self):
        summary = run_digest_qa(_make_db(), None, lambda s, b: None,
                                today_iso="2026-06-06", now_utc=NOW)
        assert summary["detected_camps"] is None
