"""Advisory coherence-review pass (#31): founder-gated, fail-open, no-op for
everyone else, and it NEVER mutates the digest. v1 logs '[coherence] WARN ...'
and returns a founder-only HTML comment for observability."""
import datetime as _dt
import sys
import types

import pytest

from digest_sender import DigestSender

FOUNDER = 'alixgrosbard@gmail.com'
OTHER = 'someone@else.com'


def _sender(email):
    s = DigestSender(None, "https://dailynest.io", None, user_id=None)
    s._cached_user_email = email
    s._v2_now_local = lambda: _dt.datetime(2026, 5, 30, 20, 15)
    s._v2_last_buckets = (
        [],                                                   # schedule_changes
        [],                                                   # actions
        [{'title': 'Morning Assembly', 'date': '2026-05-30 09:00', 'child': 'Jack'}],
        [],                                                   # coming_up
    )
    return s


class _FakeResp:
    def __init__(self, text):
        self.content = [types.SimpleNamespace(text=text)]


def _install_fake_anthropic(monkeypatch, *, returns=None, raises=False):
    calls = {'n': 0}

    class _FakeClient:
        def __init__(self, *a, **k):
            pass

        @property
        def messages(self):
            outer = self

            class _M:
                def create(self2, *a, **k):
                    calls['n'] += 1
                    if raises:
                        raise RuntimeError("boom")
                    return _FakeResp(returns or '{"issues":[]}')
            return _M()

    fake_mod = types.ModuleType('anthropic')
    fake_mod.Anthropic = _FakeClient
    monkeypatch.setitem(sys.modules, 'anthropic', fake_mod)
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key')
    return calls


def test_gated_off_for_nonfounder_makes_no_call(monkeypatch):
    calls = _install_fake_anthropic(monkeypatch, returns='{"issues":[]}')
    out = _sender(OTHER)._v2_coherence_review("DailyNest: anything")
    assert out == ''
    assert calls['n'] == 0  # never reached the model


def test_noop_when_no_api_key(monkeypatch):
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    out = _sender(FOUNDER)._v2_coherence_review("DailyNest: anything")
    assert out == ''


def test_fail_open_on_model_error(monkeypatch):
    _install_fake_anthropic(monkeypatch, raises=True)
    out = _sender(FOUNDER)._v2_coherence_review("DailyNest: anything")
    assert out == ''  # exception swallowed, no-op


def test_ok_comment_when_no_issues(monkeypatch):
    _install_fake_anthropic(monkeypatch, returns='{"issues":[]}')
    out = _sender(FOUNDER)._v2_coherence_review("DailyNest: quiet day")
    assert out == "<!-- coherence: ok -->"


def test_logs_and_comments_on_issue(monkeypatch, capsys):
    _install_fake_anthropic(monkeypatch, returns=(
        '{"issues":[{"severity":"warn","where":"today",'
        '"what":"Morning Assembly at 09:00 already passed (now 20:15)",'
        '"suggestion":"move to Earlier today"}]}'))
    out = _sender(FOUNDER)._v2_coherence_review("DailyNest: Morning Assembly today.")
    assert out.startswith("<!-- coherence:")
    assert "already passed" in out
    logged = capsys.readouterr().out
    assert "[coherence] WARN" in logged


# ---------------------------------------------------------------------------
# COHERENCE_FINDINGS_PERSISTED (2026-08-10): the same computed issues also
# land in qa_findings when the flag is on, so they reach the founder's
# existing repair queue / morning report instead of only an invisible
# HTML comment.
# ---------------------------------------------------------------------------

class _FakeDB:
    def __init__(self):
        self.calls = []

    def record_qa_findings(self, run_date, findings):
        self.calls.append((run_date, findings))
        return len(findings)


def _sender_with_db(email, db):
    s = _sender(email)
    s.db = db
    return s


ISSUE_RESPONSE = (
    '{"issues":[{"severity":"warn","where":"today",'
    '"what":"Morning Assembly at 09:00 already passed (now 20:15)",'
    '"suggestion":"move to Earlier today"}]}')


def test_persist_flag_default_off(monkeypatch):
    monkeypatch.delenv('COHERENCE_FINDINGS_PERSISTED', raising=False)
    import digest_sender as ds
    assert ds._coherence_findings_persist_enabled() is False


def test_persist_flag_truthy_values(monkeypatch):
    import digest_sender as ds
    for v in ('1', 'true', 'yes', 'on'):
        monkeypatch.setenv('COHERENCE_FINDINGS_PERSISTED', v)
        assert ds._coherence_findings_persist_enabled() is True


def test_off_never_writes_to_db(monkeypatch):
    monkeypatch.delenv('COHERENCE_FINDINGS_PERSISTED', raising=False)
    _install_fake_anthropic(monkeypatch, returns=ISSUE_RESPONSE)
    db = _FakeDB()
    out = _sender_with_db(FOUNDER, db)._v2_coherence_review("DailyNest: today.")
    assert out.startswith("<!-- coherence:")   # unchanged behavior
    assert db.calls == []                      # but nothing persisted


def test_on_writes_one_row_per_issue(monkeypatch):
    monkeypatch.setenv('COHERENCE_FINDINGS_PERSISTED', '1')
    _install_fake_anthropic(monkeypatch, returns=ISSUE_RESPONSE)
    db = _FakeDB()
    out = _sender_with_db(FOUNDER, db)._v2_coherence_review("DailyNest: today.")
    assert out.startswith("<!-- coherence:")    # HTML comment unchanged too
    assert len(db.calls) == 1
    run_date, findings = db.calls[0]
    assert run_date == '2026-05-30'
    assert len(findings) == 1
    f = findings[0]
    assert f['user_email'] == FOUNDER
    assert f['check_id'] == 'coherence_review'
    assert f['severity'] == 'high'              # warn -> high
    assert 'already passed' in f['message']
    assert f['digest_date'] == 'May 30'


def test_on_but_no_issues_writes_nothing(monkeypatch):
    monkeypatch.setenv('COHERENCE_FINDINGS_PERSISTED', '1')
    _install_fake_anthropic(monkeypatch, returns='{"issues":[]}')
    db = _FakeDB()
    _sender_with_db(FOUNDER, db)._v2_coherence_review("DailyNest: quiet day.")
    assert db.calls == []


def test_on_but_nonfounder_never_reaches_persist(monkeypatch):
    # The email allowlist gate runs FIRST and is unchanged by this flag.
    monkeypatch.setenv('COHERENCE_FINDINGS_PERSISTED', '1')
    calls = _install_fake_anthropic(monkeypatch, returns=ISSUE_RESPONSE)
    db = _FakeDB()
    out = _sender_with_db(OTHER, db)._v2_coherence_review("DailyNest: today.")
    assert out == ''
    assert calls['n'] == 0
    assert db.calls == []


def test_on_db_write_failure_is_non_fatal(monkeypatch, capsys):
    monkeypatch.setenv('COHERENCE_FINDINGS_PERSISTED', '1')
    _install_fake_anthropic(monkeypatch, returns=ISSUE_RESPONSE)

    class _BoomDB:
        def record_qa_findings(self, *a, **k):
            raise RuntimeError("db unavailable")

    out = _sender_with_db(FOUNDER, _BoomDB())._v2_coherence_review("DailyNest: today.")
    assert out.startswith("<!-- coherence:")    # still returns normally
    logged = capsys.readouterr().out
    assert "[coherence] persist skipped" in logged


def test_severity_info_maps_to_low(monkeypatch):
    monkeypatch.setenv('COHERENCE_FINDINGS_PERSISTED', '1')
    _install_fake_anthropic(monkeypatch, returns=(
        '{"issues":[{"severity":"info","where":"other",'
        '"what":"minor detail","suggestion":""}]}'))
    db = _FakeDB()
    _sender_with_db(FOUNDER, db)._v2_coherence_review("DailyNest: today.")
    assert db.calls[0][1][0]['severity'] == 'low'
