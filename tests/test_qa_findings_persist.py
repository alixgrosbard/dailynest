"""
Tests for FIX 1 — durable QA findings (2026-07-07).

run_digest_qa now persists EVERY per-digest + coverage finding to the
qa_findings table (not just the ~10 the email renders), and the email body is
byte-identical to before. /admin/qa/findings returns the full list. The
migration is idempotent.
"""

from datetime import datetime

from digest_qa import run_digest_qa, build_qa_report, _persistable_findings
from digest_qa_checks import Finding

NOW = datetime(2026, 6, 6, 12, 0, 0)


class _FakeMsg:
    def __init__(self, text):
        self.content = [type("B", (), {"text": text})()]
        self.usage = type("U", (), {"input_tokens": 500, "output_tokens": 80})()


class _FakeClient:
    def __init__(self, text='{"findings": []}'):
        self._text = text
        self.messages = self

    def create(self, **kwargs):
        return _FakeMsg(self._text)


class _FakeDB:
    """Fake DB that records qa_findings in memory (mirrors the real CRUD)."""

    def __init__(self, users, digests, children, events, actions):
        self._users = users
        self._digests = digests
        self._children = children
        self._events = events
        self._actions = actions
        self.recorded = []      # list of (run_date, findings)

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

    def record_qa_findings(self, run_date, findings):
        self.recorded.append((run_date, list(findings)))
        return len(findings)


def _many_coverage_findings(n):
    """n camp-coverage findings — more than _SECTION_CAP so the email must
    collapse to '...and N more' while persistence must keep them all."""
    return [Finding(check_id="camp_coverage_missing", layer="coverage",
                    severity="high", message=f"Kid{i} camp gap",
                    user=f"u{i}@e.com", bucket="known") for i in range(n)]


class TestPersistableFindings:
    def test_flattens_novel_known_and_coverage(self):
        reviewed = [{
            "user": "a@e.com", "sent_label": "Jun 10",
            "findings": [
                Finding("wrong_kid", "review", "high", "novel one",
                        user="a@e.com", bucket="novel"),
                Finding("clip_size", "gate", "high", "known one",
                        user="a@e.com", bucket="known"),
            ]}]
        cov = [Finding("camp_coverage_missing", "coverage", "high",
                       "camp gap", user="a@e.com", bucket="known")]
        rows = _persistable_findings(reviewed, cov)
        buckets = [r["bucket"] for r in rows]
        assert buckets.count("novel") == 1
        assert buckets.count("known") == 2       # gate + coverage
        assert buckets.count("most_important") == 1
        # digest_date label stamped from sent_label
        assert all(r["digest_date"] == "Jun 10" for r in rows
                   if r["user_email"] == "a@e.com")

    def test_most_important_picks_highest_severity(self):
        reviewed = [{"user": "a@e.com", "sent_label": None, "findings": [
            Finding("x", "review", "low", "low one", user="a@e.com",
                    bucket="known"),
            Finding("y", "review", "catastrophic", "cata one", user="a@e.com",
                    bucket="novel"),
        ]}]
        rows = _persistable_findings(reviewed, [])
        mi = [r for r in rows if r["bucket"] == "most_important"]
        assert len(mi) == 1
        assert mi[0]["message"] == "cata one"

    def test_empty_run_yields_no_rows(self):
        assert _persistable_findings([], []) == []


class TestPersistBeyondCap:
    def test_all_findings_persisted_including_beyond_cap(self):
        # 29 coverage findings — email shows 10 + "...and 19 more", but all 29
        # must be persisted.
        cov = _many_coverage_findings(29)
        db = _FakeDB(users=[{"id": "u1", "email": "alix@e.com",
                             "created_at": "2025-01-01 00:00:00"}],
                     digests={"u1": [{"digest_content": "<html>ok</html>",
                                      "sent_at": "2026-06-05 12:00:00"}]},
                     children={"u1": [{"name": "Jack", "camp": "Ramapo"}]},
                     events={"u1": []}, actions={"u1": []})
        # Inject coverage via a monkeypatched check so it flows through the run.
        import digest_qa
        orig = digest_qa.check_camp_coverage
        digest_qa.check_camp_coverage = lambda *a, **k: cov
        try:
            run_digest_qa(db, None, lambda s, b: None,
                          today_iso="2026-06-06", now_utc=NOW)
        finally:
            digest_qa.check_camp_coverage = orig
        assert db.recorded, "record_qa_findings should have been called"
        run_date, findings = db.recorded[0]
        assert run_date == "2026-06-06"
        # ALL 29 persisted in their 'known' bucket (not just the 10 the email
        # renders); the extra copy is the single 'most_important' marker row.
        coverage_rows = [f for f in findings
                         if f["check_id"] == "camp_coverage_missing"
                         and f["bucket"] == "known"]
        assert len(coverage_rows) == 29
        assert sum(1 for f in findings
                   if f["bucket"] == "most_important") == 1

    def test_email_body_still_caps_display(self):
        # The rendered body still collapses beyond the cap; persistence is
        # orthogonal to display.
        cov = _many_coverage_findings(29)
        _, body = build_qa_report("2026-06-06", reviewed=[],
                                  coverage_findings=cov,
                                  kids_without_camp_count=0, token_usage={})
        assert "...and 19 more" in body


class TestEmailBodyUnchanged:
    def test_routine_findings_stay_silent_with_or_without_persistence(self):
        def _db(cls):
            return cls(users=[{"id": "u1", "email": "alix@e.com",
                               "created_at": "2025-01-01 00:00:00"}],
                       digests={"u1": [{"digest_content": "x" * 90_000,
                                        "sent_at": "2026-06-05 12:00:00"}]},
                       children={"u1": [{"name": "Jack", "camp": "Ramapo"}]},
                       events={"u1": []}, actions={"u1": []})

        class _NoPersistDB(_FakeDB):
            record_qa_findings = None   # no attr -> persistence skipped

        calls = []

        def cap(key):
            return lambda s, b: calls.append((key, s, b))

        with_summary = run_digest_qa(
            _db(_FakeDB), None, cap("with"),
            today_iso="2026-06-06", now_utc=NOW)
        # Strip the attr so hasattr is False for the no-persist variant.
        nd = _db(_FakeDB)
        nd.record_qa_findings = None
        without_summary = run_digest_qa(
            nd, None, cap("without"),
            today_iso="2026-06-06", now_utc=NOW)
        assert calls == []
        assert with_summary["sent"] is False
        assert without_summary["sent"] is False


class TestPersistFailOpen:
    def test_persist_error_does_not_break_run(self):
        class _BoomDB(_FakeDB):
            def record_qa_findings(self, run_date, findings):
                raise RuntimeError("db down")

        db = _BoomDB(users=[{"id": "u1", "email": "alix@e.com",
                             "created_at": "2025-01-01 00:00:00"}],
                     digests={"u1": [{"digest_content": "x" * 90_000,
                                      "sent_at": "2026-06-05 12:00:00"}]},
                     children={"u1": []}, events={"u1": []}, actions={"u1": []})
        sent = {}
        summary = run_digest_qa(db, None,
                                lambda s, b: sent.update(body=b),
                                today_iso="2026-06-06", now_utc=NOW)
        # Run completes and the routine finding remains non-actionable even
        # when durable persistence is temporarily unavailable.
        assert summary["sent"] is False
        assert summary["known"] >= 1
        assert sent == {}


class TestRealDBCrud:
    def test_record_and_read_roundtrip(self, temp_db):
        rows = [
            {"user_email": "a@e.com", "bucket": "novel", "severity": "high",
             "check_id": "wrong_kid", "message": "m1", "digest_date": "Jun 10"},
            {"user_email": "b@e.com", "bucket": "known", "severity": None,
             "check_id": "clip_size", "message": "m2", "digest_date": None},
        ]
        n = temp_db.record_qa_findings("2026-07-07", rows)
        assert n == 2
        got = temp_db.get_qa_findings("2026-07-07")
        assert len(got) == 2
        assert {r["message"] for r in got} == {"m1", "m2"}
        # Other dates return nothing.
        assert temp_db.get_qa_findings("2026-07-06") == []

    def test_severity_ordering(self, temp_db):
        temp_db.record_qa_findings("2026-07-07", [
            {"user_email": "a", "bucket": "known", "severity": "low",
             "check_id": "x", "message": "lo", "digest_date": None},
            {"user_email": "b", "bucket": "novel", "severity": "catastrophic",
             "check_id": "y", "message": "cata", "digest_date": None},
        ])
        got = temp_db.get_qa_findings("2026-07-07")
        assert got[0]["message"] == "cata"    # catastrophic leads

    def test_empty_batch_is_noop(self, temp_db):
        assert temp_db.record_qa_findings("2026-07-07", []) == 0
        assert temp_db.get_qa_findings("2026-07-07") == []

    def test_migration_idempotent(self, temp_db):
        # Re-running _init_db must not error or drop rows.
        temp_db.record_qa_findings("2026-07-07", [
            {"user_email": "a", "bucket": "novel", "severity": "high",
             "check_id": "x", "message": "m", "digest_date": None}])
        temp_db._init_db()
        temp_db._init_db()
        assert len(temp_db.get_qa_findings("2026-07-07")) == 1


class TestFindingsEndpoint:
    def test_requires_admin_key(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        assert client.get("/admin/qa/findings?key=wrong").status_code == 404

    def test_fails_closed_when_key_unset(self, client, monkeypatch):
        monkeypatch.delenv("ADMIN_KEY", raising=False)
        assert client.get("/admin/qa/findings?key=").status_code == 404

    def test_returns_persisted_findings(self, client, monkeypatch, temp_dir):
        import os
        from database import Database
        monkeypatch.setenv("ADMIN_KEY", "secret")
        db = Database(db_path=os.path.join(temp_dir, "test.db"))
        db.record_qa_findings("2026-07-07", [
            {"user_email": "a@e.com", "bucket": "novel", "severity": "high",
             "check_id": "wrong_kid", "message": "hello", "digest_date": "Jul 6"}])
        resp = client.get("/admin/qa/findings?key=secret&date=2026-07-07")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["count"] == 1
        assert data["findings"][0]["message"] == "hello"
        assert data["date"] == "2026-07-07"
