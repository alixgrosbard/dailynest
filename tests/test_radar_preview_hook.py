"""main._radar_preview_hook resilience (2026-06-12 silent-failure hardening).

The hook must (a) tolerate gmail_client=None / emails=None — a digest path
that never built a Gmail client still gets a preview from the existing
store, no NameError; (b) never raise, whatever run_preview does; and
(c) run_digest_for_user must pre-bind gmail_client/emails before the scan
stage so the call site itself can never NameError.
"""

import inspect
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import main as main_mod
import radar_preview

FOUNDER = 'alixgrosbard@gmail.com'


@pytest.fixture
def founder_user(temp_db):
    temp_db.create_user(FOUNDER, 'g-hook', 'Alix Grosbard')
    return temp_db.get_user_by_email(FOUNDER)


class TestHookResilience:
    def test_hook_with_no_gmail_client_calls_run_preview_with_none(
            self, temp_db, founder_user, monkeypatch):
        calls = []

        def fake_run_preview(db, user, parsed_data, send=True, emails=None,
                             gmail_client=None, **kwargs):
            calls.append({'emails': emails, 'gmail_client': gmail_client,
                          'send': send})
            return {'resolved': {}, 'sent': True,
                    'brief': {'subject': 'x', 'bytes': 1,
                              'section_counts': {}, 'trimmed': False}}

        monkeypatch.setattr(radar_preview, 'run_preview', fake_run_preview)
        # The path where the gmail client was never built: None/None.
        main_mod._radar_preview_hook(temp_db, founder_user, {},
                                     emails=None, gmail_client=None)
        assert calls == [{'emails': None, 'gmail_client': None,
                          'send': True}]

    def test_hook_never_raises_even_when_run_preview_raises(
            self, temp_db, founder_user, monkeypatch):
        def boom(*a, **k):
            raise RuntimeError('preview blew up')

        monkeypatch.setattr(radar_preview, 'run_preview', boom)
        main_mod._radar_preview_hook(temp_db, founder_user, {},
                                     emails=[], gmail_client=None)

    def test_hook_prints_traceback_on_error_result(
            self, temp_db, founder_user, monkeypatch, capsys):
        monkeypatch.setattr(
            radar_preview, 'run_preview',
            lambda *a, **k: {'error': 'boom',
                             'traceback': 'Traceback (most recent call '
                                          'last): FakeError'})
        main_mod._radar_preview_hook(temp_db, founder_user, {},
                                     emails=[], gmail_client=None)
        out = capsys.readouterr().out
        assert 'boom' in out
        assert 'Traceback' in out

    def test_hook_skips_non_allowlisted_user(self, temp_db, monkeypatch):
        temp_db.create_user('someone@example.com', 'g-x', 'Someone')
        user = temp_db.get_user_by_email('someone@example.com')
        called = []
        monkeypatch.setattr(radar_preview, 'run_preview',
                            lambda *a, **k: called.append(1) or {})
        main_mod._radar_preview_hook(temp_db, user, {}, emails=[],
                                     gmail_client=None)
        assert called == []


class TestRunDigestPreBinding:
    def test_gmail_client_and_emails_prebound_before_scan_stage(self):
        """run_digest_for_user must bind gmail_client=None and emails=[]
        BEFORE the scan-stage branches, so a future branch that skips the
        scan can never make the preview hook NameError."""
        src = inspect.getsource(main_mod.run_digest_for_user)
        pre_bind_gc = src.find('gmail_client = None')
        pre_bind_em = src.find('emails = []')
        scan_stage = src.find('_preloaded_emails is not None')
        assert pre_bind_gc != -1, 'gmail_client = None pre-binding missing'
        assert pre_bind_em != -1, 'emails = [] pre-binding missing'
        assert scan_stage != -1
        assert pre_bind_gc < scan_stage
        assert pre_bind_em < scan_stage

    def test_hook_called_via_helper(self):
        """The inline hook block was replaced by the never-raising helper."""
        src = inspect.getsource(main_mod.run_digest_for_user)
        assert '_radar_preview_hook(' in src
