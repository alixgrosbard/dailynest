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
