"""AI hard-cap outage guard (AI_OUTAGE_GUARD_ENABLED, default OFF).

Incident 2026-08-12T21:00Z: the Anthropic account hit its monthly spend cap
and every model call raised BadRequestError 400 with "You have reached your
specified API usage limits...". Three observed failure shapes:

  1. smart_scanner failed OPEN on every classify batch — junk flooded in as
     "kid-related" (one new user: 480 'kid-related' emails in 30 days).
  2. claude_parser DROPPED_BATCH'd every batch — real school mail never
     extracted.
  3. The deterministic fallback producers minted subject-shaped junk events
     from emails the AI never vetted ("Jason, your daily digest has arrived"
     became a kid event).

These tests pin: the hard-cap signature detection, the TTL brownout state,
FLAG OFF = byte-identical legacy behavior at every touched site, and
FLAG ON + capped = classifier defers (rescannable), parser drops stay
rescannable, fallback minting fenced. The Anthropic client is always mocked;
no real API calls.
"""

import os
import sys
import time
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import ai_health
from claude_parser import ClaudeParser
from smart_scanner import SmartScanner


# The exact prod message observed during the incident (BadRequestError str()).
PROD_HARD_CAP_MSG = (
    "Error code: 400 - {'type': 'error', 'error': {'type': "
    "'invalid_request_error', 'message': 'You have reached your specified "
    "API usage limits. You will regain access on 2026-09-01.'}}"
)
QUOTA_429_MSG = (
    "Error code: 429 - {'type': 'error', 'error': {'type': "
    "'rate_limit_error', 'message': 'This request would exceed your "
    "organization''s quota for this month.'}}"
)


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    """Every test starts healthy with the flag unset."""
    ai_health.reset_for_tests()
    monkeypatch.delenv('AI_OUTAGE_GUARD_ENABLED', raising=False)
    yield
    ai_health.reset_for_tests()


# ---------------------------------------------------------------------------
# 1. Hard-cap signature detection
# ---------------------------------------------------------------------------
class TestSignature:
    def test_exact_prod_message_matches(self):
        assert ai_health.is_hard_cap_error(PROD_HARD_CAP_MSG)
        assert ai_health.is_hard_cap_error(Exception(PROD_HARD_CAP_MSG))

    def test_429_quota_variant_matches(self):
        assert ai_health.is_hard_cap_error(QUOTA_429_MSG)

    def test_credit_balance_matches(self):
        assert ai_health.is_hard_cap_error(
            "Your credit balance is too low to access the Anthropic API.")

    def test_non_cap_errors_do_not_match(self):
        # Transient errors that failing OPEN was designed for must NOT arm
        # the brownout: 529 overload, timeouts, malformed JSON, and a plain
        # per-minute rate limit (retryable, unlike a monthly quota).
        for msg in (
            "Error code: 529 - overloaded_error: Overloaded",
            "Connection timed out after 120s",
            "Expecting value: line 1 column 1 (char 0)",
            "Error code: 429 - rate_limit_error: Number of requests per "
            "minute has been exceeded, retry after 12 seconds",
        ):
            assert not ai_health.is_hard_cap_error(msg), msg
            assert not ai_health.record_hard_cap(Exception(msg)), msg
        assert not ai_health.is_hard_capped()

    def test_none_and_garbage_are_safe(self):
        assert not ai_health.is_hard_cap_error(None)
        assert not ai_health.is_hard_cap_error('')


# ---------------------------------------------------------------------------
# 2. TTL brownout state
# ---------------------------------------------------------------------------
class TestHardCapTTL:
    def test_record_then_capped_within_ttl(self):
        assert ai_health.record_hard_cap(Exception(PROD_HARD_CAP_MSG)) is True
        assert ai_health.is_hard_capped() is True
        assert ai_health.is_hard_capped(ttl_seconds=1800) is True

    def test_expired_ttl_reports_recovered(self):
        ai_health.record_hard_cap(PROD_HARD_CAP_MSG)
        # Age the recorded timestamp past the TTL.
        ai_health._last_hard_cap_ts = time.time() - 3600
        assert ai_health.is_hard_capped(ttl_seconds=1800) is False
        # A wider TTL still sees it.
        assert ai_health.is_hard_capped(ttl_seconds=7200) is True

    def test_healthy_process_not_capped(self):
        assert ai_health.is_hard_capped() is False

    def test_guard_enabled_reads_env_at_call_time(self, monkeypatch):
        assert ai_health.guard_enabled() is False
        monkeypatch.setenv('AI_OUTAGE_GUARD_ENABLED', '1')
        assert ai_health.guard_enabled() is True
        monkeypatch.setenv('AI_OUTAGE_GUARD_ENABLED', '0')
        assert ai_health.guard_enabled() is False


# ---------------------------------------------------------------------------
# Scanner harness (mirrors tests/test_smart_scanner.py)
# ---------------------------------------------------------------------------
@pytest.fixture
def scanner():
    gmail = MagicMock()
    gmail.service = MagicMock()
    with patch("smart_scanner.anthropic") as mock_anthropic_module:
        mock_client = MagicMock()
        mock_anthropic_module.Anthropic.return_value = mock_client
        s = SmartScanner(gmail_client=gmail)
        s.client = mock_client
        return s


JUNK_BATCH = [
    {"id": "j1", "sender": "digest@otherapp.com",
     "subject": "Jason, your daily digest has arrived", "snippet": "..."},
    {"id": "j2", "sender": "promo@shop.com",
     "subject": "Fwd: Troop 216 Cary Newsletter", "snippet": "..."},
]


# ---------------------------------------------------------------------------
# 3. Classifier — flag OFF byte-identical, flag ON defers
# ---------------------------------------------------------------------------
class TestClassifierGuard:
    def test_flag_off_fail_open_unchanged(self, scanner):
        """The legacy pin (mirrors test_classify_fails_open_on_api_error):
        with the flag OFF, even the exact hard-cap error still fails OPEN and
        includes the whole batch — byte-identical to today."""
        scanner.client.messages.create.side_effect = \
            Exception(PROD_HARD_CAP_MSG)
        ids = scanner._classify_emails(JUNK_BATCH)
        assert set(ids) == {"j1", "j2"}
        # Recording still happened (observability is unconditional) ...
        assert ai_health.is_hard_capped() is True
        # ... but behavior did not move.

    def test_flag_on_transient_error_still_fails_open(self, scanner,
                                                      monkeypatch):
        """A 529/timeout with the guard ON must keep today's fail-open —
        the guard only reshapes HARD-CAP failures."""
        monkeypatch.setenv('AI_OUTAGE_GUARD_ENABLED', '1')
        scanner.client.messages.create.side_effect = \
            Exception("Error code: 529 - overloaded_error: Overloaded")
        ids = scanner._classify_emails(JUNK_BATCH)
        assert set(ids) == {"j1", "j2"}

    def test_flag_on_hard_cap_defers_batch(self, scanner, monkeypatch,
                                           capsys):
        monkeypatch.setenv('AI_OUTAGE_GUARD_ENABLED', '1')
        scanner.client.messages.create.side_effect = \
            Exception(PROD_HARD_CAP_MSG)
        ids = scanner._classify_emails(JUNK_BATCH)
        # Everything in a _classify_emails batch already failed every
        # deterministic positive tier (those were auto-included upstream by
        # _keyword_pre_filter), so the correct deterministic subset is empty.
        assert ids == []
        out = capsys.readouterr().out
        assert "[ai-outage] classifier hard-capped: deferred 2 emails" in out
        # Honest capture trail — never finalized as "AI: not kid-related".
        v = getattr(scanner, '_capture_verdicts', {})
        assert v.get('j1', (None, None))[1] == 'ai_hard_capped_deferred'
        assert v.get('j2', (None, None))[1] == 'ai_hard_capped_deferred'

    def test_scan_flow_deferred_emails_not_marked_processed(
            self, scanner, monkeypatch, temp_db, capsys):
        """End-to-end scan(): under guard + hard cap, deterministic
        positive-tier emails still flow through and get marked processed;
        the deferred AI-tier emails get NO processed_emails row, so they
        stay eligible for a post-recovery rescan (the scheduled scan
        re-fetches every in-window email, and the recall/camp-lookback
        recovery paths skip only is_email_processed rows)."""
        monkeypatch.setenv('AI_OUTAGE_GUARD_ENABLED', '1')
        uid = temp_db.create_user("outage@x.com", "g-outage", "O")
        scanner.user_id = uid
        scanner.db = temp_db

        auto_email = {"id": "ok1", "sender": "news@school.org",
                      "subject": "Field trip Friday", "snippet": "..."}
        meta = [auto_email] + list(JUNK_BATCH)
        monkeypatch.setattr(scanner, '_fetch_email_metadata',
                            lambda *a, **k: meta)
        monkeypatch.setattr(scanner, '_exclude_own_emails', lambda m: m)
        # Deterministic positive tier auto-includes ok1; junk needs AI.
        monkeypatch.setattr(scanner, '_keyword_pre_filter',
                            lambda m: (['ok1'], list(JUNK_BATCH)))
        monkeypatch.setattr(
            scanner, '_fetch_full_emails',
            lambda ids: [{'id': i, 'subject': 'Field trip Friday',
                          'sender': 'news@school.org', 'body': 'b'}
                         for i in ids])
        scanner.client.messages.create.side_effect = \
            Exception(PROD_HARD_CAP_MSG)

        kept = scanner.scan(hours_back=24)
        assert [e['id'] for e in kept] == ['ok1']
        # The tier-passed email is processed as normal ...
        assert temp_db.is_email_processed('ok1', uid) is True
        # ... and the deferred junk is fully rescannable.
        assert temp_db.is_email_processed('j1', uid) is False
        assert temp_db.is_email_processed('j2', uid) is False
        assert "[ai-outage] classifier hard-capped: deferred 2 emails" \
            in capsys.readouterr().out


# ---------------------------------------------------------------------------
# 4. Parser — dropped batches stay rescannable (flag-independent), and the
#    guard adds the explicit deferral log
# ---------------------------------------------------------------------------
class TestParserDropRescan:
    def _parser(self, temp_db, uid):
        return ClaudeParser(model='claude-sonnet-4-6', user_id=uid,
                            db=temp_db)

    def _seed_processed(self, temp_db, uid):
        # scan() marks kid emails processed BEFORE the parser runs — the
        # exact state a hard-cap DROPPED_BATCH leaves behind.
        temp_db.mark_email_processed('m1', 'Permission slip',
                                     's@school.org', uid)
        temp_db.mark_email_processed('m2', 'Camp forms', 's@camp.org', uid)

    EMAILS = [
        {'id': 'm1', 'subject': 'Permission slip', 'sender': 's@school.org',
         'body': 'short'},
        {'id': 'm2', 'subject': 'Camp forms', 'sender': 's@camp.org',
         'body': 'short'},
    ]

    def test_flag_off_drop_forgets_processed_rows(self, temp_db, monkeypatch):
        """TODAY's behavior, pinned: parse_emails' end-of-run cleanup
        (claude_parser 'Finding #8') deletes every dropped gmail_id's
        processed_emails row via forget_processed_email_ids — so a
        hard-cap-dropped batch was already re-parseable pre-guard. The guard
        does not need to (and must not) change this path."""
        uid = temp_db.create_user("p1@x.com", "g-p1", "P")
        self._seed_processed(temp_db, uid)
        p = self._parser(temp_db, uid)
        monkeypatch.setattr(
            p, '_parse_batch',
            lambda batch: (_ for _ in ()).throw(Exception(PROD_HARD_CAP_MSG)))
        p.parse_emails(list(self.EMAILS))
        assert set(p._dropped_email_ids) == {'m1', 'm2'}
        assert temp_db.is_email_processed('m1', uid) is False
        assert temp_db.is_email_processed('m2', uid) is False

    def test_flag_on_drop_forgets_and_logs_deferral(self, temp_db,
                                                    monkeypatch, capsys):
        monkeypatch.setenv('AI_OUTAGE_GUARD_ENABLED', '1')
        uid = temp_db.create_user("p2@x.com", "g-p2", "P")
        self._seed_processed(temp_db, uid)
        p = self._parser(temp_db, uid)
        monkeypatch.setattr(
            p, '_parse_batch',
            lambda batch: (_ for _ in ()).throw(Exception(PROD_HARD_CAP_MSG)))
        p.parse_emails(list(self.EMAILS))
        assert temp_db.is_email_processed('m1', uid) is False
        assert temp_db.is_email_processed('m2', uid) is False
        out = capsys.readouterr().out
        assert "[ai-outage] parser hard-capped: deferred 2 emails" in out
        # The brownout state armed for the rest of the pipeline.
        assert ai_health.is_hard_capped() is True


# ---------------------------------------------------------------------------
# 5. Fallback minting fence
# ---------------------------------------------------------------------------
def _empty_results():
    return {
        'events': [], 'action_items': [], 'schedule_changes': [],
        'items_to_bring': [], 'entities': [], 'kid_profile_signals': [],
        'class_life': [], 'media_links': [], 'notable_announcements': [],
        'recap_magazine_headline': '',
    }


MINT_EMAILS = [
    {'id': 'parsed-1', 'subject': 'Soccer schedule', 'sender': 's@club.org',
     'body': 'b'},
    {'id': 'junk-1', 'subject': 'Jason, your daily digest has arrived',
     'sender': 'digest@otherapp.com', 'body': 'b'},
]

# Every deterministic producer that MINTS new events/actions from raw emails.
# recover_camp_dates_fallback is behind its own flag (default OFF) so it is
# fenced by the same _mint_emails argument but not exercised here.
_MINTING_PRODUCERS = (
    'synthesize_pdf_pointer_items',
    'synthesize_portal_pointer_items',
    'recover_party_invite_events',
    'recover_camp_guide_events',
    'recover_camp_transportation_events',
    'recover_camp_dates',
    'mark_first_sessions',
)


class TestFallbackMintingFence:
    def _run_pipeline_with_recorders(self, monkeypatch, dropped_ids):
        """Patch each minting producer with a recorder and run the real
        run_post_extraction_pipeline. Returns {producer: [email ids seen]}."""
        import claude_parser as cp
        seen = {}

        def _recorder(name):
            def _f(all_results, emails, *a, **k):
                seen[name] = [e.get('id') for e in (emails or [])]
                return []
            return _f

        for name in _MINTING_PRODUCERS:
            monkeypatch.setattr(cp, name, _recorder(name))

        p = ClaudeParser(model='claude-sonnet-4-6')
        p._dropped_email_ids = list(dropped_ids)
        p.run_post_extraction_pipeline(_empty_results(), list(MINT_EMAILS))
        return seen

    def test_flag_off_producers_see_all_emails(self, monkeypatch):
        """OFF byte-identical pin: even with an armed hard cap and dropped
        ids, every producer sees the full email list exactly as today."""
        ai_health.record_hard_cap(PROD_HARD_CAP_MSG)
        seen = self._run_pipeline_with_recorders(monkeypatch, ['junk-1'])
        for name in _MINTING_PRODUCERS:
            assert seen[name] == ['parsed-1', 'junk-1'], name

    def test_flag_on_healthy_producers_see_all_emails(self, monkeypatch):
        """ON but no active hard cap: no fence — byte-identical."""
        monkeypatch.setenv('AI_OUTAGE_GUARD_ENABLED', '1')
        seen = self._run_pipeline_with_recorders(monkeypatch, ['junk-1'])
        for name in _MINTING_PRODUCERS:
            assert seen[name] == ['parsed-1', 'junk-1'], name

    def test_flag_on_capped_fences_unparsed_emails(self, monkeypatch,
                                                   capsys):
        """ON + capped: producers only see emails a batch successfully
        parsed this run; each skipped email is logged once."""
        monkeypatch.setenv('AI_OUTAGE_GUARD_ENABLED', '1')
        ai_health.record_hard_cap(PROD_HARD_CAP_MSG)
        seen = self._run_pipeline_with_recorders(monkeypatch, ['junk-1'])
        for name in _MINTING_PRODUCERS:
            assert seen[name] == ['parsed-1'], name
        out = capsys.readouterr().out
        assert ("[ai-outage] fallback minting skipped (AI hard-capped): "
                "Jason, your daily digest has arrived") in out

    def test_flag_on_capped_no_drops_no_fence(self, monkeypatch):
        """ON + capped but every batch parsed fine (e.g. cap hit later in
        the run by another caller): nothing is fenced."""
        monkeypatch.setenv('AI_OUTAGE_GUARD_ENABLED', '1')
        ai_health.record_hard_cap(PROD_HARD_CAP_MSG)
        seen = self._run_pipeline_with_recorders(monkeypatch, [])
        for name in _MINTING_PRODUCERS:
            assert seen[name] == ['parsed-1', 'junk-1'], name


# ---------------------------------------------------------------------------
# 6. Guard code must never crash a scan (fail-open on internal errors)
# ---------------------------------------------------------------------------
class TestFailOpen:
    def test_classifier_survives_broken_ai_health(self, scanner, monkeypatch):
        """If ai_health itself explodes, the classifier falls back to
        today's fail-open — a guard bug can never cost a scan."""
        import ai_health as ah
        monkeypatch.setattr(ah, 'record_hard_cap',
                            lambda e: (_ for _ in ()).throw(RuntimeError()))
        scanner.client.messages.create.side_effect = \
            Exception(PROD_HARD_CAP_MSG)
        ids = scanner._classify_emails(JUNK_BATCH)
        assert set(ids) == {"j1", "j2"}

    def test_pipeline_survives_broken_ai_health(self, monkeypatch):
        import ai_health as ah
        monkeypatch.setenv('AI_OUTAGE_GUARD_ENABLED', '1')
        monkeypatch.setattr(ah, 'guard_enabled',
                            lambda: (_ for _ in ()).throw(RuntimeError()))
        import claude_parser as cp
        seen = {}
        for name in _MINTING_PRODUCERS:
            monkeypatch.setattr(
                cp, name,
                (lambda n: lambda all_results, emails, *a, **k:
                 seen.setdefault(n, [e.get('id') for e in (emails or [])])
                 and [])(name))
        p = ClaudeParser(model='claude-sonnet-4-6')
        p._dropped_email_ids = ['junk-1']
        p.run_post_extraction_pipeline(_empty_results(), list(MINT_EMAILS))
        # Fence failed open — full list, scan uninterrupted.
        for name in _MINTING_PRODUCERS:
            assert seen[name] == ['parsed-1', 'junk-1'], name
