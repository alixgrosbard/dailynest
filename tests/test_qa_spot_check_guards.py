"""Two guards on /admin/qa/spot-check (2026-08-07).

FIX 1(a) END TO END — the regression that actually matters. Everything below
the endpoint is unit-tested in test_qa_selfcheck_reporting.py; what THIS file
pins is the wiring: when _run_all_regression_checks RAISES (Notion down, bad
NOTION_API_KEY, an API change), the founder email still reports the outage.
Pre-fix, _regression_summary swallowed the exception and returned None, which
digest_qa coerced to "0 failing" and rendered as silence — the most likely
explanation for the 2026-08-06 send carrying no self-checks section at all.

FIX 2 — the quiet-window guard. The live dailynest-digest-qa cron fires at
23:45 UTC (19:45 ET), inside the evening digest send window; the 2026-07-29
move to the quiet window was written into render.yaml and never took effect,
because a render.yaml edit ships nothing on this project. The guard therefore
lives in the ENDPOINT so it is self-enforcing regardless of the cron's
schedule: outside 02:00-08:00 UTC (minus 07:15-07:50, the in-process SQLite
backup) it returns a 200 skip. &force=1 bypasses it for on-demand runs.

The window is the COUNTED-EMPTY band, measured 2026-08-07 by converting
every active user's digest_time through their own timezone to UTC. The
01:00-10:00 band asserted in the comment at weekly_number.py:1133-1135 is
wrong at both ends: 01:00 UTC carries one send and 09:00 UTC carries one.

A 200 skip is NOT a success, and cron_digest_qa.py must exit 1 on it. This
cron fires once a day at one fixed hour, so a skip is never routine — it
always means the schedule and the window disagree. run_digest_qa is already
silent on clean nights, so if a skip also exited 0 the founder would have no
way to tell "graded, all clean" from "never graded, for 30 nights."

Both are behind default-OFF flags; OFF is proven to change nothing here.
"""

from datetime import datetime

import pytest

import digest_qa
from digest_qa import quiet_window_state


REPORT_FLAG = "QA_SELFCHECK_REPORTING_FIX"
WINDOW_FLAG = "QA_QUIET_WINDOW_GUARD"


# ==========================================================================
# FIX 1(a) — the outage survives the endpoint
# ==========================================================================

class TestRegressionOutageSurvivesTheEndpoint:

    def _run(self, client, monkeypatch, flag_on):
        """Drive /admin/qa/spot-check?sync=1 with the Notion-backed check
        runner blown up, and capture the founder email."""
        import web_server
        monkeypatch.setenv("ADMIN_KEY", "secret")
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.delenv(WINDOW_FLAG, raising=False)
        if flag_on:
            monkeypatch.setenv(REPORT_FLAG, "1")
        else:
            monkeypatch.delenv(REPORT_FLAG, raising=False)

        def _boom():
            raise RuntimeError("notion api unreachable")

        monkeypatch.setattr(web_server, "_run_all_regression_checks", _boom)

        sent = []
        import notifications
        monkeypatch.setattr(notifications, "send_alert_email",
                            lambda subject, body: sent.append((subject, body)))

        resp = client.get("/admin/qa/spot-check?key=secret&sync=1")
        return resp, sent

    def test_outage_still_emails_the_founder(self, client, monkeypatch):
        resp, sent = self._run(client, monkeypatch, flag_on=True)
        assert resp.status_code == 200
        assert len(sent) == 1, "the check system was down and nobody was told"
        subject, body = sent[0]
        assert "needs you" in subject
        assert "nothing needs you" not in subject.lower()
        assert "could not run" in body.lower()
        assert "RuntimeError: notion api unreachable" in body

    def test_outage_never_renders_as_everything_looked_right(
            self, client, monkeypatch):
        _, sent = self._run(client, monkeypatch, flag_on=True)
        body = sent[0][1]
        assert "Everything looked right" not in body

    def test_the_run_itself_still_succeeds(self, client, monkeypatch):
        # Fail-open: a dead check system must never take the QA run down
        # with it.
        resp, _ = self._run(client, monkeypatch, flag_on=True)
        assert resp.get_json()["status"] == "ok"

    def test_flag_off_reproduces_the_pre_fix_silence(self, client, monkeypatch):
        resp, sent = self._run(client, monkeypatch, flag_on=False)
        assert resp.status_code == 200
        assert sent == [], "OFF must be byte-identical to the pre-fix behavior"


# ==========================================================================
# FIX 2 — the quiet window, as a pure function
# ==========================================================================

def _at(hour, minute=0):
    return datetime(2026, 8, 7, hour, minute)


class TestQuietWindowState:

    @pytest.mark.parametrize("hour", [2, 3, 4, 5, 6])
    def test_inside_the_measured_window_is_allowed(self, hour):
        allowed, reason = quiet_window_state(_at(hour))
        assert allowed is True
        assert "quiet window" in reason

    @pytest.mark.parametrize("hour", [0, 8, 9, 10, 11, 13, 19, 22, 23])
    def test_outside_the_measured_window_is_refused(self, hour):
        allowed, reason = quiet_window_state(_at(hour))
        assert allowed is False
        assert "send window" in reason

    @pytest.mark.parametrize("hour", [1, 9])
    def test_the_hours_the_stale_comment_called_quiet_are_refused(self, hour):
        # weekly_number.py:1133-1135 asserts the quiet band is 01:00-10:00
        # UTC. Measured 2026-08-07 against every active user's digest_time
        # converted to their own timezone, BOTH ends carry a send: one user
        # at 01:00 UTC and one at 09:00 UTC. The guard uses the counted band
        # (02:00-08:00), not the comment, and this pins the difference so a
        # future session cannot "correct" it back to the comment.
        assert quiet_window_state(_at(hour))[0] is False

    def test_the_live_cron_hour_is_refused(self):
        # 23:45 UTC = the schedule the service is actually on today, and the
        # busiest hour in the fleet (20 users send at 23:00 UTC).
        allowed, reason = quiet_window_state(_at(23, 45))
        assert allowed is False
        assert "23:45" in reason

    def test_0200_boundary_is_inclusive_and_0800_is_exclusive(self):
        assert quiet_window_state(_at(2, 0))[0] is True
        assert quiet_window_state(_at(1, 59))[0] is False
        assert quiet_window_state(_at(7, 59))[0] is True
        assert quiet_window_state(_at(8, 0))[0] is False

    def test_the_backup_minute_is_blacked_out(self):
        # 07:30 UTC is the in-process SQLite backup (web_server.py:1098-1104,
        # CronTrigger(hour=7, minute=30, timezone=utc)) — same process, same
        # database file. backup_service is default OFF and _snapshot uses
        # SQLite's online backup API, so the risk is contention rather than
        # corruption; still not a minute to start a multi-minute graded run
        # in, and it is exactly the round number somebody picks by hand.
        allowed, reason = quiet_window_state(_at(7, 30))
        assert allowed is False
        assert "backup" in reason.lower()

    @pytest.mark.parametrize("minute", [15, 16, 30, 45, 49])
    def test_the_whole_blackout_range_is_refused(self, minute):
        assert quiet_window_state(_at(7, minute))[0] is False

    @pytest.mark.parametrize("minute", [0, 14, 50, 59])
    def test_the_rest_of_the_0700_hour_is_fine(self, minute):
        assert quiet_window_state(_at(7, minute))[0] is True

    def test_the_render_yaml_target_is_allowed(self):
        # 02:15 UTC — what render.yaml now documents, and the BOTTOM of the
        # band on purpose: clear of LUP 03:00, sender-bindings and
        # marketing-learn 04:00, weekly-number Monday 05:30-07:00, and the
        # 07:30 DB backup.
        assert quiet_window_state(_at(2, 15))[0] is True

    def test_the_first_draft_target_would_have_hit_the_weekly_number_run(self):
        # 06:15 UTC is INSIDE the window (this is a start check, not a
        # collision check) but sits inside the Monday weekly-number run
        # (05:30 start, 07:00 hard stop, and weekly_number.py checks that
        # stop only BETWEEN accounts). One gunicorn worker. Pinned so nobody
        # "restores" 06:15 thinking the guard would have caught it — it does
        # not, and cannot; the schedule is the only defence.
        assert quiet_window_state(_at(6, 15))[0] is True

    def test_reason_is_always_a_plain_sentence_naming_the_clock(self):
        for h, m in [(23, 45), (7, 30), (6, 15)]:
            _, reason = quiet_window_state(_at(h, m))
            assert f"{h:02d}:{m:02d}" in reason
            assert reason.endswith(".")

    def test_reads_no_env_and_no_db(self, monkeypatch):
        # Pure function of the clock: the caller owns the flag + the
        # override, so this stays trivially testable.
        monkeypatch.setenv(WINDOW_FLAG, "1")
        a = quiet_window_state(_at(23, 45))
        monkeypatch.delenv(WINDOW_FLAG, raising=False)
        assert quiet_window_state(_at(23, 45)) == a


# ==========================================================================
# FIX 2 — the guard as wired into the endpoint
# ==========================================================================

class TestQuietWindowGuardOnTheEndpoint:

    @pytest.fixture(autouse=True)
    def _stub_the_work(self, monkeypatch):
        """Never let these tests do real QA work; we're testing the gate."""
        from unittest.mock import MagicMock
        import web_server
        monkeypatch.setenv("ADMIN_KEY", "secret")
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.setattr(web_server, "Database", lambda *a, **k: MagicMock())
        self.ran = []
        monkeypatch.setattr(digest_qa, "run_digest_qa",
                            lambda *a, **k: self.ran.append(1) or {"reviewed": 0})

    def test_flag_off_runs_at_any_hour(self, client, monkeypatch):
        monkeypatch.delenv(WINDOW_FLAG, raising=False)
        resp = client.get("/admin/qa/spot-check?key=secret")
        assert resp.status_code == 202
        assert resp.get_json()["status"] == "started"

    def test_refused_outside_the_window(self, client, monkeypatch):
        monkeypatch.setenv(WINDOW_FLAG, "1")
        monkeypatch.setattr(digest_qa, "quiet_window_state",
                            lambda now=None: (False, "23:45 UTC is inside a "
                                                     "digest send window."))
        resp = client.get("/admin/qa/spot-check?key=secret")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "skipped"
        assert "send window" in data["reason"]
        assert data["window_utc"] == "02:00-08:00"
        assert "force=1" in data["override"]
        assert self.ran == [], "a refused run must not do any work"

    def test_refused_before_the_sync_path_too(self, client, monkeypatch):
        # &sync=1 pins the worker for ~8 model calls; the window applies to
        # it just as much as to the cron's async path.
        monkeypatch.setenv(WINDOW_FLAG, "1")
        monkeypatch.setattr(digest_qa, "quiet_window_state",
                            lambda now=None: (False, "nope."))
        resp = client.get("/admin/qa/spot-check?key=secret&sync=1")
        assert resp.status_code == 200
        assert resp.get_json()["status"] == "skipped"
        assert self.ran == []

    def test_allowed_inside_the_window(self, client, monkeypatch):
        monkeypatch.setenv(WINDOW_FLAG, "1")
        monkeypatch.setattr(digest_qa, "quiet_window_state",
                            lambda now=None: (True, "02:15 UTC is fine."))
        resp = client.get("/admin/qa/spot-check?key=secret")
        assert resp.status_code == 202

    @pytest.mark.parametrize("val", ["1", "true", "yes"])
    def test_force_bypasses_the_window(self, client, monkeypatch, val):
        monkeypatch.setenv(WINDOW_FLAG, "1")
        monkeypatch.setattr(digest_qa, "quiet_window_state",
                            lambda now=None: (False, "23:45 UTC is bad."))
        resp = client.get(f"/admin/qa/spot-check?key=secret&force={val}")
        assert resp.status_code == 202

    def test_force_is_logged_loudly(self, client, monkeypatch, capsys):
        monkeypatch.setenv(WINDOW_FLAG, "1")
        monkeypatch.setattr(digest_qa, "quiet_window_state",
                            lambda now=None: (False, "23:45 UTC is bad."))
        client.get("/admin/qa/spot-check?key=secret&force=1")
        out = capsys.readouterr().out
        assert "FORCE" in out and "BYPASSED" in out

    def test_a_skip_is_logged(self, client, monkeypatch, capsys):
        monkeypatch.setenv(WINDOW_FLAG, "1")
        monkeypatch.setattr(digest_qa, "quiet_window_state",
                            lambda now=None: (False, "23:45 UTC is bad."))
        client.get("/admin/qa/spot-check?key=secret")
        assert "SKIPPED (quiet-window guard)" in capsys.readouterr().out

    def test_the_guard_never_precedes_the_key_check(self, client, monkeypatch):
        # Fail-closed first: a wrong key is a 404 whatever the clock says.
        monkeypatch.setenv(WINDOW_FLAG, "1")
        monkeypatch.setattr(digest_qa, "quiet_window_state",
                            lambda now=None: (False, "nope."))
        assert client.get("/admin/qa/spot-check?key=wrong").status_code == 404

    def test_a_skip_carries_what_the_cron_needs_to_fail_loudly(
            self, client, monkeypatch):
        # INVERTED 2026-08-07. This used to assert a 200 skip "reads as
        # success to the cron" and called that correct. It is not: see
        # TestCronTreatsASkipAsFailure below. The skip body must carry the
        # fields cron_digest_qa.py keys off and prints.
        monkeypatch.setenv(WINDOW_FLAG, "1")
        monkeypatch.setattr(digest_qa, "quiet_window_state",
                            lambda now=None: (False, "23:45 UTC is bad."))
        data = client.get("/admin/qa/spot-check?key=secret").get_json()
        assert data["status"] == "skipped"
        assert data["reason"]
        assert data["window_utc"]


# ==========================================================================
# FIX 2 — a skip must turn the Render cron RED
# ==========================================================================

class _Resp:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload
        self.text = str(payload)

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class TestCronTreatsASkipAsFailure:
    """The blocker found in principal review.

    Flipping QA_QUIET_WINDOW_GUARD while the live cron still fires at 23:45
    UTC would have silently killed the nightly QA email: the endpoint 200s,
    the cron printed "Triggered OK" and exited 0, and nothing anywhere went
    red. run_digest_qa already sends nothing on a clean night, so an absent
    email is the NORMAL case — the founder could not have told "graded, all
    clean" from "never graded." A skip is never routine for a once-a-day
    fixed-hour cron; it always means the schedule and the window disagree.
    """

    def _call(self, monkeypatch, payload, status=200):
        import cron_digest_qa
        captured = {}

        class _FakeRequests:
            @staticmethod
            def get(url, params=None, timeout=None, allow_redirects=None):
                captured['url'] = url
                return _Resp(status, payload)

        monkeypatch.setitem(__import__('sys').modules, 'requests',
                            _FakeRequests)
        return cron_digest_qa._run_via_http('https://x/admin/qa/spot-check',
                                            'k')

    def test_a_skip_exits_nonzero(self, monkeypatch):
        code = self._call(monkeypatch, {
            'status': 'skipped',
            'reason': '23:45 UTC is inside a digest send window.',
            'window_utc': '02:00-08:00',
        })
        assert code == 1, "a skipped run must turn the Render cron red"

    def test_a_skip_never_prints_triggered_ok(self, monkeypatch, capsys):
        self._call(monkeypatch, {'status': 'skipped', 'reason': 'r',
                                 'window_utc': '02:00-08:00'})
        out = capsys.readouterr().out
        assert "Triggered OK" not in out
        assert "SKIPPED and therefore FAILED" in out

    def test_a_skip_names_the_reason_and_the_fix(self, monkeypatch, capsys):
        self._call(monkeypatch, {
            'status': 'skipped',
            'reason': '23:45 UTC is inside a digest send window.',
            'window_utc': '02:00-08:00',
        })
        out = capsys.readouterr().out
        assert "23:45 UTC is inside a digest send window." in out
        assert "02:00-08:00" in out
        assert "force=1" in out

    def test_a_normal_async_start_still_exits_zero(self, monkeypatch):
        assert self._call(monkeypatch,
                          {'status': 'started'}, status=202) == 0

    def test_a_normal_sync_completion_still_exits_zero(self, monkeypatch):
        assert self._call(monkeypatch,
                          {'status': 'ok', 'reviewed': 8}, status=200) == 0

    def test_an_http_error_still_exits_nonzero(self, monkeypatch):
        assert self._call(monkeypatch, {'error': 'not found'}, status=404) == 1

    def test_an_unparseable_body_is_not_read_as_a_skip(self, monkeypatch):
        # Fail-open on the SKIP detection specifically: a body we cannot
        # parse is the old "trigger worked, we just can't read it" case and
        # must keep its exit 0, not be invented into a misconfiguration.
        assert self._call(monkeypatch, ValueError("not json"), status=202) == 0
